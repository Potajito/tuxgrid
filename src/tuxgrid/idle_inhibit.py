"""Pure-Python D-Bus session idle/screensaver inhibitor with zero external deps.

Holds an open Unix-socket D-Bus connection for the lifetime of a simulator
session so desktop environments (KDE Plasma, GNOME, XFCE, MATE, Cinnamon, etc.)
pause screen locking and DPMS display sleep even when input comes only from
wheels, pedals, or gamepads. Closing the socket or releasing the inhibitor
automatically drops all acquired inhibitions.
"""
from __future__ import annotations

import os
import socket
import stat
import struct
from typing import Any
from urllib.parse import unquote

DEFAULT_APP_NAME = "TuxGrid Sim Launcher"

_MSG_METHOD_CALL = 1
_MSG_METHOD_RETURN = 2
_MSG_ERROR = 3

_FIELD_PATH = 1
_FIELD_INTERFACE = 2
_FIELD_MEMBER = 3
_FIELD_ERROR_NAME = 4
_FIELD_REPLY_SERIAL = 5
_FIELD_DESTINATION = 6
_FIELD_SIGNATURE = 8

# org.gnome.SessionManager / org.freedesktop.portal.Inhibit flags:
# 4 = suspend, 8 = idle (prevent screen lock / DPMS)
_INHIBIT_SUSPEND_AND_IDLE = 12


class _DBusError(RuntimeError):
    """Raised when a D-Bus call fails at the transport or protocol layer."""


def _align(offset: int, boundary: int) -> int:
    rem = offset % boundary
    return offset if rem == 0 else offset + (boundary - rem)


def _pad_to(buf: bytearray, boundary: int) -> None:
    pad = (-len(buf)) % boundary
    if pad:
        buf.extend(b"\x00" * pad)


def _resolve_bus_addresses(bus_address: str | None = None) -> list[tuple[str, str | bytes]]:
    """Parse D-Bus Unix socket addresses from explicit string, env, or runtime dir."""
    raw = bus_address if bus_address is not None else os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
    addresses: list[tuple[str, str | bytes]] = []
    if raw:
        for entry in raw.split(";"):
            entry = entry.strip()
            if not entry.startswith("unix:"):
                continue
            params: dict[str, str] = {}
            for part in entry[len("unix:") :].split(","):
                if "=" in part:
                    k, v = part.split("=", 1)
                    params[k.strip()] = unquote(v.strip())
            if "path" in params and params["path"]:
                addresses.append(("path", params["path"]))
            elif "abstract" in params and params["abstract"]:
                addresses.append(("abstract", b"\x00" + params["abstract"].encode("utf-8")))
        return addresses

    runtime_dir = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if runtime_dir:
        candidate = os.path.join(runtime_dir, "bus")
        try:
            mode = os.stat(candidate).st_mode
        except OSError:
            mode = 0
        if stat.S_ISSOCK(mode):
            addresses.append(("path", candidate))
    return addresses


class _DBusConnection:
    """Minimal synchronous D-Bus 1.0 Unix-socket client (little-endian)."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._recv_buf = bytearray()
        self._serial = 0

    @classmethod
    def connect(
        cls,
        *,
        bus_address: str | None = None,
        timeout: float = 1.0,
    ) -> _DBusConnection:
        targets = _resolve_bus_addresses(bus_address)
        if not targets:
            raise _DBusError("No session D-Bus Unix socket address available")
        last_exc: Exception | None = None
        for kind, addr in targets:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                sock.settimeout(timeout)
                sock.connect(addr)
                conn = cls(sock)
                conn._authenticate()
                return conn
            except Exception as exc:
                last_exc = exc
                try:
                    sock.close()
                except OSError:
                    pass
        raise _DBusError(f"Failed to connect to session D-Bus ({kind}): {last_exc}") from last_exc

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass

    def _read_exact(self, n: int) -> bytes:
        while len(self._recv_buf) < n:
            chunk = self._sock.recv(max(4096, n - len(self._recv_buf)))
            if not chunk:
                raise _DBusError("D-Bus connection closed unexpectedly")
            self._recv_buf.extend(chunk)
        out = bytes(self._recv_buf[:n])
        del self._recv_buf[:n]
        return out

    def _read_line(self) -> bytes:
        while True:
            idx = self._recv_buf.find(b"\r\n")
            if idx != -1:
                line = bytes(self._recv_buf[:idx])
                del self._recv_buf[: idx + 2]
                return line
            chunk = self._sock.recv(4096)
            if not chunk:
                raise _DBusError("D-Bus connection closed during SASL handshake")
            self._recv_buf.extend(chunk)

    def _authenticate(self) -> None:
        uid_hex = str(os.geteuid()).encode("ascii").hex().encode("ascii")
        self._sock.sendall(b"\x00AUTH EXTERNAL " + uid_hex + b"\r\n")
        reply = self._read_line()
        if not reply.startswith(b"OK "):
            raise _DBusError(f"D-Bus SASL authentication failed: {reply!r}")
        self._sock.sendall(b"BEGIN\r\n")

    def _next_serial(self) -> int:
        self._serial += 1
        return self._serial

    @staticmethod
    def _marshal_string(buf: bytearray, text: str) -> None:
        encoded = text.encode("utf-8")
        _pad_to(buf, 4)
        buf.extend(struct.pack("<I", len(encoded)))
        buf.extend(encoded)
        buf.append(0)

    @classmethod
    def _marshal_body(cls, signature: str, args: tuple[Any, ...]) -> bytes:
        if not signature:
            return b""
        buf = bytearray()
        if signature == "ss":
            cls._marshal_string(buf, str(args[0]))
            cls._marshal_string(buf, str(args[1]))
        elif signature == "u":
            _pad_to(buf, 4)
            buf.extend(struct.pack("<I", int(args[0])))
        elif signature == "susu":
            cls._marshal_string(buf, str(args[0]))
            _pad_to(buf, 4)
            buf.extend(struct.pack("<I", int(args[1])))
            cls._marshal_string(buf, str(args[2]))
            _pad_to(buf, 4)
            buf.extend(struct.pack("<I", int(args[3])))
        elif signature == "sua{sv}":
            cls._marshal_string(buf, str(args[0]))
            _pad_to(buf, 4)
            buf.extend(struct.pack("<I", int(args[1])))
            mapping: dict[str, Any] = dict(args[2])
            dict_buf = bytearray()
            for key, val in mapping.items():
                _pad_to(dict_buf, 8)
                cls._marshal_string(dict_buf, str(key))
                if isinstance(val, bool):
                    dict_buf.extend(b"\x01b\x00")
                    _pad_to(dict_buf, 4)
                    dict_buf.extend(struct.pack("<I", 1 if val else 0))
                elif isinstance(val, int):
                    dict_buf.extend(b"\x01u\x00")
                    _pad_to(dict_buf, 4)
                    dict_buf.extend(struct.pack("<I", val))
                else:
                    dict_buf.extend(b"\x01s\x00")
                    cls._marshal_string(dict_buf, str(val))
            _pad_to(buf, 4)
            buf.extend(struct.pack("<I", len(dict_buf)))
            _pad_to(buf, 8)
            buf.extend(dict_buf)
        else:
            raise _DBusError(f"Unsupported D-Bus signature: {signature!r}")
        return bytes(buf)

    @classmethod
    def _marshal_header_fields(
        cls,
        *,
        path: str,
        interface: str,
        member: str,
        destination: str,
        signature: str,
    ) -> bytes:
        fields = bytearray()

        def add_field(code: int, sig: str, value: str) -> None:
            _pad_to(fields, 8)
            fields.append(code)
            sig_bytes = sig.encode("ascii")
            fields.append(len(sig_bytes))
            fields.extend(sig_bytes)
            fields.append(0)
            if sig in ("o", "s"):
                cls._marshal_string(fields, value)
            elif sig == "g":
                val_bytes = value.encode("ascii")
                fields.append(len(val_bytes))
                fields.extend(val_bytes)
                fields.append(0)
            else:
                raise _DBusError(f"Unsupported header field signature {sig!r}")

        add_field(_FIELD_PATH, "o", path)
        add_field(_FIELD_INTERFACE, "s", interface)
        add_field(_FIELD_MEMBER, "s", member)
        add_field(_FIELD_DESTINATION, "s", destination)
        if signature:
            add_field(_FIELD_SIGNATURE, "g", signature)
        return bytes(fields)

    @staticmethod
    def _parse_header_fields(fields_bytes: bytes, endian: str) -> dict[int, Any]:
        fields: dict[int, Any] = {}
        pos = 0
        total = len(fields_bytes)
        while pos < total:
            pos = _align(pos, 8)
            if pos >= total:
                break
            code = fields_bytes[pos]
            pos += 1
            sig_len = fields_bytes[pos]
            pos += 1
            sig = fields_bytes[pos : pos + sig_len].decode("ascii")
            pos += sig_len + 1
            if sig in ("o", "s"):
                pos = _align(pos, 4)
                slen = struct.unpack_from(f"{endian}I", fields_bytes, pos)[0]
                pos += 4
                val: Any = fields_bytes[pos : pos + slen].decode("utf-8", errors="replace")
                pos += slen + 1
            elif sig == "g":
                glen = fields_bytes[pos]
                pos += 1
                val = fields_bytes[pos : pos + glen].decode("ascii", errors="replace")
                pos += glen + 1
            elif sig in ("u", "i", "b"):
                pos = _align(pos, 4)
                fmt = f"{endian}{'I' if sig != 'i' else 'i'}"
                val = struct.unpack_from(fmt, fields_bytes, pos)[0]
                pos += 4
            elif sig == "y":
                val = fields_bytes[pos]
                pos += 1
            elif sig in ("n", "q"):
                pos = _align(pos, 2)
                fmt = f"{endian}{'H' if sig == 'q' else 'h'}"
                val = struct.unpack_from(fmt, fields_bytes, pos)[0]
                pos += 2
            elif sig in ("t", "x", "d"):
                pos = _align(pos, 8)
                fmt = f"{endian}{'Q' if sig == 't' else ('q' if sig == 'x' else 'd')}"
                val = struct.unpack_from(fmt, fields_bytes, pos)[0]
                pos += 8
            else:
                break
            fields[code] = val
        return fields

    @staticmethod
    def _parse_body(body_bytes: bytes, signature: str, endian: str) -> Any:
        if not signature:
            return None
        if signature == "u":
            return struct.unpack_from(f"{endian}I", body_bytes, 0)[0]
        if signature in ("s", "o"):
            slen = struct.unpack_from(f"{endian}I", body_bytes, 0)[0]
            return body_bytes[4 : 4 + slen].decode("utf-8", errors="replace")
        if signature == "b":
            return bool(struct.unpack_from(f"{endian}I", body_bytes, 0)[0])
        return body_bytes

    def _read_message(self) -> tuple[int, dict[int, Any], Any]:
        header_head = self._read_exact(16)
        endian_char = chr(header_head[0])
        if endian_char == "l":
            endian = "<"
        elif endian_char == "B":
            endian = ">"
        else:
            raise _DBusError(f"Invalid D-Bus endianness byte: {header_head[0]!r}")
        _, msg_type, _flags, version, body_len, _serial = struct.unpack(
            f"{endian}BBBBII", header_head[:12]
        )
        if version != 1:
            raise _DBusError(f"Unsupported D-Bus protocol version: {version}")
        fields_len = struct.unpack(f"{endian}I", header_head[12:16])[0]
        header_pad = (- (16 + fields_len)) % 8
        payload = self._read_exact(fields_len + header_pad + body_len)
        fields_bytes = payload[:fields_len]
        body_bytes = payload[fields_len + header_pad :]
        fields = self._parse_header_fields(fields_bytes, endian)
        body_sig = fields.get(_FIELD_SIGNATURE, "")
        body = self._parse_body(body_bytes, body_sig, endian)
        return msg_type, fields, body

    def call(
        self,
        *,
        destination: str,
        path: str,
        interface: str,
        member: str,
        signature: str = "",
        args: tuple[Any, ...] = (),
    ) -> Any:
        serial = self._next_serial()
        body_bytes = self._marshal_body(signature, args)
        fields_bytes = self._marshal_header_fields(
            path=path,
            interface=interface,
            member=member,
            destination=destination,
            signature=signature,
        )
        msg = bytearray(struct.pack("<BBBBII", ord("l"), _MSG_METHOD_CALL, 0, 1, len(body_bytes), serial))
        msg.extend(struct.pack("<I", len(fields_bytes)))
        msg.extend(fields_bytes)
        _pad_to(msg, 8)
        msg.extend(body_bytes)
        self._sock.sendall(bytes(msg))

        while True:
            msg_type, fields, body = self._read_message()
            reply_serial = fields.get(_FIELD_REPLY_SERIAL)
            if reply_serial != serial:
                continue
            if msg_type == _MSG_METHOD_RETURN:
                return body
            if msg_type == _MSG_ERROR:
                err_name = fields.get(_FIELD_ERROR_NAME, "org.freedesktop.DBus.Error.Failed")
                detail = body if isinstance(body, str) else ""
                raise _DBusError(f"{err_name}: {detail}" if detail else err_name)


class IdleInhibitor:
    """Acquire and release desktop idle/screensaver/DPMS inhibitions over D-Bus."""

    def __init__(
        self,
        *,
        app_name: str = DEFAULT_APP_NAME,
        reason: str = "Simulator session active",
        bus_address: str | None = None,
        timeout: float = 1.0,
    ) -> None:
        self.app_name = app_name
        self.reason = reason
        self._bus_address = bus_address
        self._timeout = timeout
        self._conn: _DBusConnection | None = None
        self._handles: list[tuple[str, Any]] = []
        self.last_error: str | None = None

    @property
    def is_active(self) -> bool:
        return self._conn is not None and bool(self._handles)

    @property
    def active_backends(self) -> tuple[str, ...]:
        return tuple(backend for backend, _ in self._handles)

    def acquire(self) -> bool:
        """Acquire desktop idle inhibitions. Never raises; returns True if >=1 succeeded."""
        if self.is_active:
            return True
        self.release()
        self.last_error = None
        try:
            conn = _DBusConnection.connect(bus_address=self._bus_address, timeout=self._timeout)
        except Exception as exc:
            self.last_error = str(exc)
            return False

        errors: list[str] = []
        handles: list[tuple[str, Any]] = []
        try:
            conn.call(
                destination="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus",
                member="Hello",
            )

            # 1. Freedesktop ScreenSaver + PowerManagement (KDE Plasma, XFCE, MATE, Cinnamon, LXQt)
            for service, path, iface in (
                ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver"),
                (
                    "org.freedesktop.PowerManagement.Inhibit",
                    "/org/freedesktop/PowerManagement/Inhibit",
                    "org.freedesktop.PowerManagement.Inhibit",
                ),
            ):
                try:
                    cookie = conn.call(
                        destination=service,
                        path=path,
                        interface=iface,
                        member="Inhibit",
                        signature="ss",
                        args=(self.app_name, self.reason),
                    )
                    handles.append((service, int(cookie)))
                except Exception as exc:
                    errors.append(f"{service}: {exc}")

            # 2. GNOME SessionManager fallback
            if not handles:
                try:
                    cookie = conn.call(
                        destination="org.gnome.SessionManager",
                        path="/org/gnome/SessionManager",
                        interface="org.gnome.SessionManager",
                        member="Inhibit",
                        signature="susu",
                        args=(self.app_name, 0, self.reason, _INHIBIT_SUSPEND_AND_IDLE),
                    )
                    handles.append(("org.gnome.SessionManager", int(cookie)))
                except Exception as exc:
                    errors.append(f"org.gnome.SessionManager: {exc}")

            # 3. XDG Desktop Portal fallback
            if not handles:
                try:
                    request_path = conn.call(
                        destination="org.freedesktop.portal.Desktop",
                        path="/org/freedesktop/portal/desktop",
                        interface="org.freedesktop.portal.Inhibit",
                        member="Inhibit",
                        signature="sua{sv}",
                        args=("", _INHIBIT_SUSPEND_AND_IDLE, {"reason": self.reason}),
                    )
                    handles.append(("org.freedesktop.portal.Inhibit", str(request_path)))
                except Exception as exc:
                    errors.append(f"org.freedesktop.portal.Inhibit: {exc}")
        except Exception as exc:
            errors.append(str(exc))

        if not handles:
            conn.close()
            self.last_error = "; ".join(errors) if errors else "No idle inhibit backend available"
            return False

        self._conn = conn
        self._handles = handles
        return True

    def release(self) -> None:
        """Best-effort release of all active inhibitions and close the D-Bus socket."""
        conn = self._conn
        handles = list(self._handles)
        self._conn = None
        self._handles = []
        if conn is None:
            return
        try:
            for backend, token in reversed(handles):
                try:
                    if backend == "org.freedesktop.ScreenSaver":
                        conn.call(
                            destination="org.freedesktop.ScreenSaver",
                            path="/org/freedesktop/ScreenSaver",
                            interface="org.freedesktop.ScreenSaver",
                            member="UnInhibit",
                            signature="u",
                            args=(int(token),),
                        )
                    elif backend == "org.freedesktop.PowerManagement.Inhibit":
                        conn.call(
                            destination="org.freedesktop.PowerManagement.Inhibit",
                            path="/org/freedesktop/PowerManagement/Inhibit",
                            interface="org.freedesktop.PowerManagement.Inhibit",
                            member="UnInhibit",
                            signature="u",
                            args=(int(token),),
                        )
                    elif backend == "org.gnome.SessionManager":
                        conn.call(
                            destination="org.gnome.SessionManager",
                            path="/org/gnome/SessionManager",
                            interface="org.gnome.SessionManager",
                            member="Uninhibit",
                            signature="u",
                            args=(int(token),),
                        )
                    elif backend == "org.freedesktop.portal.Inhibit":
                        conn.call(
                            destination="org.freedesktop.portal.Desktop",
                            path=str(token),
                            interface="org.freedesktop.portal.Request",
                            member="Close",
                        )
                except Exception:
                    pass
        finally:
            conn.close()

    def __enter__(self) -> IdleInhibitor:
        self.acquire()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()
