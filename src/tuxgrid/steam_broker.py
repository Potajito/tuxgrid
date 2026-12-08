"""Private, one-request Unix socket broker for the Steam bridge.

The socket is never substituted for an existing path. The owner must keep this
object alive until delivery settles and inspect request.state before cleanup.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import socket
import stat
import struct
import threading
from .steam_bridge import encode_message, read_message
from .steam_request import SteamRequest


class SteamBroker:
    """Serve a request until closed, with bounded concurrent clients.

    Only same-UID peers are accepted. Same-user applications are not a strong
    security boundary, and a manual launch of the app can claim the request.
    """
    def __init__(self, path: str | os.PathLike[str], request: SteamRequest, *, timeout: float = 1.0):
        self.path = Path(path)
        if not self.path.is_absolute():
            raise ValueError("socket path must be absolute")
        parent = self.path.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
            raise ValueError("socket directory must be private and owned by this user")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be positive")
        # Fail before binding if the serialized response cannot fit.
        encode_message({"version": 1, "status": "committed", "request_id": request.request_id,
                        "configuration": request.configuration_snapshot()})
        self.request = request
        self.timeout = timeout
        self._stop = threading.Event()
        self._slots = threading.BoundedSemaphore(16)
        self._threads: set[threading.Thread] = set()
        self._threads_lock = threading.Lock()
        self._process_fd: int | None = None
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self._socket.bind(str(self.path))
            self._identity = (self.path.lstat().st_dev, self.path.lstat().st_ino)
            os.chmod(self.path, 0o600)
            self._socket.listen(16)
            self._socket.settimeout(0.1)
        except BaseException:
            self._socket.close()
            if hasattr(self, "_identity"):
                self._unlink_own_socket()
            raise
        self._server: threading.Thread | None = None

    def _unlink_own_socket(self) -> None:
        try:
            st = self.path.lstat()
            if stat.S_ISSOCK(st.st_mode) and st.st_uid == os.getuid() and (st.st_dev, st.st_ino) == self._identity:
                self.path.unlink()
        except FileNotFoundError:
            pass

    def start(self) -> None:
        if self._server is not None or self._stop.is_set():
            raise RuntimeError("broker already started or closed")
        self._server = threading.Thread(target=self._serve, name="steam-broker", daemon=True)
        self._server.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._socket.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            if not self._slots.acquire(blocking=False):
                conn.close()
                continue
            thread = threading.Thread(target=self._handle, args=(conn,), daemon=True)
            with self._threads_lock:
                self._threads.add(thread)
            thread.start()

    def _handle(self, conn: socket.socket) -> None:
        committed = False
        try:
            with conn:
                conn.settimeout(self.timeout)
                pid, uid, _gid = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if uid != os.getuid():
                    return
                message = read_message(conn)
                if (not isinstance(message, dict) or set(message) != {"version", "app_id"}
                        or type(message["version"]) is not int or message["version"] != 1
                        or not (message["app_id"] is None or isinstance(message["app_id"], str))):
                    return
                result = self.request.claim(message["app_id"])
                if result is None:
                    conn.sendall(encode_message({"version": 1, "status": "pass"}))
                    return
                committed = True
                # Retain the authenticated peer's identity across exec.
                try:
                    self._process_fd = os.pidfd_open(pid, 0)
                except (AttributeError, OSError):
                    self._process_fd = None
                conn.sendall(encode_message({"version": 1, "status": "committed", **result}))
                ack = read_message(conn)
                if ack != {"version": 1, "ack": result["request_id"]} or type(ack.get("version")) is not int:
                    raise ValueError("invalid acknowledgment")
                if not self.request.acknowledge(result["request_id"]):
                    raise ValueError("acknowledgment too late")
                conn.sendall(encode_message({"version": 1, "status": "acknowledged", "request_id": result["request_id"]}))
                committed = False
        except (OSError, ValueError, UnicodeError, json.JSONDecodeError, AttributeError):
            if committed:
                self.request.delivery_failed()
        finally:
            with self._threads_lock:
                self._threads.discard(threading.current_thread())
            self._slots.release()

    def close(self, *, take_process_handle: bool = False) -> int | None:
        self.request.cancel()
        self._stop.set()
        self._socket.close()
        if self._server is not None:
            self._server.join()
        with self._threads_lock:
            threads = list(self._threads)
        for thread in threads:
            thread.join()
        self._unlink_own_socket()
        process_fd, self._process_fd = self._process_fd, None
        if process_fd is not None and (not take_process_handle or self.request.state != "acknowledged"):
            os.close(process_fd)
            return None
        return process_fd

    def __enter__(self) -> SteamBroker:
        self.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()
