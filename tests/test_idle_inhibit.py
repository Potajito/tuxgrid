from __future__ import annotations

import os
import socket
import struct
import threading
import pytest

from tuxgrid.idle_inhibit import IdleInhibitor, _DBusConnection, _resolve_bus_addresses


def _align(offset: int, boundary: int) -> int:
    rem = offset % boundary
    return offset if rem == 0 else offset + (boundary - rem)


def _pad_to(buf: bytearray, boundary: int) -> None:
    pad = (-len(buf)) % boundary
    if pad:
        buf.extend(b"\x00" * pad)


def _read_string(data: bytes, pos: int) -> tuple[str, int]:
    pos = _align(pos, 4)
    slen = struct.unpack_from("<I", data, pos)[0]
    pos += 4
    val = data[pos : pos + slen].decode("utf-8")
    return val, pos + slen + 1


def _parse_dbus_message(sock: socket.socket, buf: bytearray) -> tuple[int, int, dict[int, object], bytes]:
    def read_exact(n: int) -> bytes:
        while len(buf) < n:
            chunk = sock.recv(4096)
            if not chunk:
                raise EOFError("client closed")
            buf.extend(chunk)
        out = bytes(buf[:n])
        del buf[:n]
        return out

    head = read_exact(16)
    endian = "<" if chr(head[0]) == "l" else ">"
    _, msg_type, _, _, body_len, serial = struct.unpack(f"{endian}BBBBII", head[:12])
    fields_len = struct.unpack(f"{endian}I", head[12:16])[0]
    pad = (-(16 + fields_len)) % 8
    payload = read_exact(fields_len + pad + body_len)
    fields_bytes = payload[:fields_len]
    body_bytes = payload[fields_len + pad :]
    fields = _DBusConnection._parse_header_fields(fields_bytes, endian)
    return msg_type, serial, fields, body_bytes


def _build_dbus_message(
    msg_type: int,
    serial: int,
    *,
    reply_serial: int | None = None,
    error_name: str | None = None,
    path: str | None = None,
    interface: str | None = None,
    member: str | None = None,
    signature: str = "",
    body: bytes = b"",
) -> bytes:
    fields = bytearray()

    def add_field(code: int, sig: str, value: object) -> None:
        _pad_to(fields, 8)
        fields.append(code)
        sig_b = sig.encode("ascii")
        fields.append(len(sig_b))
        fields.extend(sig_b)
        fields.append(0)
        if sig in ("o", "s"):
            _DBusConnection._marshal_string(fields, str(value))
        elif sig == "g":
            vb = str(value).encode("ascii")
            fields.append(len(vb))
            fields.extend(vb)
            fields.append(0)
        elif sig == "u":
            _pad_to(fields, 4)
            fields.extend(struct.pack("<I", int(value)))  # type: ignore[arg-type]

    if path is not None:
        add_field(1, "o", path)
    if interface is not None:
        add_field(2, "s", interface)
    if member is not None:
        add_field(3, "s", member)
    if error_name is not None:
        add_field(4, "s", error_name)
    if reply_serial is not None:
        add_field(5, "u", reply_serial)
    if signature:
        add_field(8, "g", signature)

    msg = bytearray(struct.pack("<BBBBII", ord("l"), msg_type, 0, 1, len(body), serial))
    msg.extend(struct.pack("<I", len(fields)))
    msg.extend(fields)
    _pad_to(msg, 8)
    msg.extend(body)
    return bytes(msg)


def _decode_body(signature: str, body: bytes) -> tuple[object, ...]:
    if not signature:
        return ()
    if signature == "ss":
        a, pos = _read_string(body, 0)
        b, _ = _read_string(body, pos)
        return (a, b)
    if signature == "u":
        return (struct.unpack_from("<I", body, 0)[0],)
    if signature == "susu":
        a, pos = _read_string(body, 0)
        pos = _align(pos, 4)
        b = struct.unpack_from("<I", body, pos)[0]
        c, pos = _read_string(body, pos + 4)
        pos = _align(pos, 4)
        d = struct.unpack_from("<I", body, pos)[0]
        return (a, b, c, d)
    if signature == "sua{sv}":
        a, pos = _read_string(body, 0)
        pos = _align(pos, 4)
        b = struct.unpack_from("<I", body, pos)[0]
        pos += 4
        pos = _align(pos, 4)
        arr_len = struct.unpack_from("<I", body, pos)[0]
        pos += 4
        pos = _align(pos, 8)
        arr_start = pos
        entries: dict[str, object] = {}
        while pos < arr_start + arr_len:
            pos = _align(pos, 8)
            k, pos = _read_string(body, pos)
            v_sig_len = body[pos]
            v_sig = body[pos + 1 : pos + 1 + v_sig_len].decode("ascii")
            pos += 1 + v_sig_len + 1
            if v_sig == "s":
                v, pos = _read_string(body, pos)
            elif v_sig in ("u", "b"):
                pos = _align(pos, 4)
                v = struct.unpack_from("<I", body, pos)[0]
                pos += 4
            else:
                break
            entries[k] = v
        return (a, b, entries)
    return (body,)


class _MockDBusServer:
    """Minimal Unix-socket D-Bus daemon for testing IdleInhibitor."""

    def __init__(self, sock_path: str, *, supported: set[str], emit_signals: bool = True) -> None:
        self.sock_path = sock_path
        self.supported = supported
        self.emit_signals = emit_signals
        self.calls: list[tuple[str, str, tuple[object, ...]]] = []
        self.disconnect_seen = threading.Event()
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._srv.bind(sock_path)
        self._srv.listen(4)
        self._srv.settimeout(0.1)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._next_cookie = 100
        self._next_serial = 1

    def __enter__(self) -> _MockDBusServer:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)
        try:
            self._srv.close()
        except OSError:
            pass

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._srv.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn: socket.socket) -> None:
        buf = bytearray()
        try:
            conn.settimeout(1.0)
            while b"BEGIN\r\n" not in buf:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                buf.extend(chunk)
                if b"\r\n" in buf and b"BEGIN\r\n" not in buf:
                    idx = buf.find(b"\r\n")
                    line = bytes(buf[:idx])
                    del buf[: idx + 2]
                    if line.lstrip(b"\x00").startswith(b"AUTH EXTERNAL "):
                        conn.sendall(b"OK 0123456789abcdef\r\n")
            begin_idx = buf.find(b"BEGIN\r\n")
            if begin_idx != -1:
                del buf[: begin_idx + len(b"BEGIN\r\n")]

            while not self._stop.is_set():
                try:
                    _msg_type, serial, fields, body = _parse_dbus_message(conn, buf)
                except (EOFError, TimeoutError, OSError):
                    break
                dest = str(fields.get(6, ""))
                iface = str(fields.get(2, ""))
                member = str(fields.get(3, ""))
                sig = str(fields.get(8, ""))
                args = _decode_body(sig, body)
                self.calls.append((iface, member, args))

                if iface == "org.freedesktop.DBus" and member == "Hello":
                    if self.emit_signals:
                        sig_body = bytearray()
                        _DBusConnection._marshal_string(sig_body, ":1.42")
                        conn.sendall(
                            _build_dbus_message(
                                4,
                                self._next_serial,
                                path="/org/freedesktop/DBus",
                                interface="org.freedesktop.DBus",
                                member="NameAcquired",
                                signature="s",
                                body=bytes(sig_body),
                            )
                        )
                        self._next_serial += 1
                    ret_body = bytearray()
                    _DBusConnection._marshal_string(ret_body, ":1.42")
                    conn.sendall(
                        _build_dbus_message(
                            2,
                            self._next_serial,
                            reply_serial=serial,
                            signature="s",
                            body=bytes(ret_body),
                        )
                    )
                    self._next_serial += 1
                    continue

                if dest in self.supported or iface in self.supported:
                    if member == "Inhibit" and iface == "org.freedesktop.portal.Inhibit":
                        req_path = "/org/freedesktop/portal/desktop/request/1_42/t1"
                        ret = bytearray()
                        _DBusConnection._marshal_string(ret, req_path)
                        conn.sendall(
                            _build_dbus_message(
                                2,
                                self._next_serial,
                                reply_serial=serial,
                                signature="o",
                                body=bytes(ret),
                            )
                        )
                    elif member == "Inhibit":
                        self._next_cookie += 1
                        ret = struct.pack("<I", self._next_cookie)
                        conn.sendall(
                            _build_dbus_message(
                                2,
                                self._next_serial,
                                reply_serial=serial,
                                signature="u",
                                body=ret,
                            )
                        )
                    else:
                        conn.sendall(
                            _build_dbus_message(
                                2,
                                self._next_serial,
                                reply_serial=serial,
                            )
                        )
                    self._next_serial += 1
                else:
                    err_body = bytearray()
                    _DBusConnection._marshal_string(err_body, f"{dest} unavailable")
                    conn.sendall(
                        _build_dbus_message(
                            3,
                            self._next_serial,
                            reply_serial=serial,
                            error_name="org.freedesktop.DBus.Error.ServiceUnknown",
                            signature="s",
                            body=bytes(err_body),
                        )
                    )
                    self._next_serial += 1
        finally:
            self.disconnect_seen.set()
            try:
                conn.close()
            except OSError:
                pass


def test_resolve_bus_addresses_parsing_and_fallback(tmp_path, monkeypatch):
    addrs = _resolve_bus_addresses("tcp:host=127.0.0.1;unix:path=/tmp/my%20bus;unix:abstract=/tmp/dbus-abc")
    assert addrs == [("path", "/tmp/my bus"), ("abstract", b"\x00/tmp/dbus-abc")]

    sock_file = tmp_path / "bus"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(sock_file))
    try:
        monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        assert _resolve_bus_addresses() == [("path", str(sock_file))]
    finally:
        srv.close()


def test_freedesktop_screensaver_and_powermanagement_acquire_and_release(tmp_path):
    sock_path = str(tmp_path / "dbus.sock")
    supported = {"org.freedesktop.ScreenSaver", "org.freedesktop.PowerManagement.Inhibit"}
    with _MockDBusServer(sock_path, supported=supported, emit_signals=True) as srv:
        inhibitor = IdleInhibitor(
            app_name="TuxGrid Test",
            reason="Driving iRacing",
            bus_address=f"unix:path={sock_path}",
        )
        assert inhibitor.acquire() is True
        assert inhibitor.is_active is True
        assert inhibitor.active_backends == (
            "org.freedesktop.ScreenSaver",
            "org.freedesktop.PowerManagement.Inhibit",
        )
        # Idempotent acquire does not re-inhibit
        assert inhibitor.acquire() is True
        inhibitor.release()
        assert inhibitor.is_active is False
        # Idempotent release is safe
        inhibitor.release()
        assert srv.disconnect_seen.wait(1.0)

    assert ("org.freedesktop.ScreenSaver", "Inhibit", ("TuxGrid Test", "Driving iRacing")) in srv.calls
    assert ("org.freedesktop.PowerManagement.Inhibit", "Inhibit", ("TuxGrid Test", "Driving iRacing")) in srv.calls
    assert ("org.freedesktop.ScreenSaver", "UnInhibit", (101,)) in srv.calls
    assert ("org.freedesktop.PowerManagement.Inhibit", "UnInhibit", (102,)) in srv.calls
    # GNOME and Portal fallbacks were not called because freedesktop succeeded
    assert not any(iface in ("org.gnome.SessionManager", "org.freedesktop.portal.Inhibit") for iface, _, _ in srv.calls)


def test_gnome_session_manager_fallback_and_lowercase_uninhibit(tmp_path):
    sock_path = str(tmp_path / "dbus.sock")
    with _MockDBusServer(sock_path, supported={"org.gnome.SessionManager"}) as srv:
        with IdleInhibitor(reason="Sim session", bus_address=f"unix:path={sock_path}") as inhibitor:
            assert inhibitor.is_active is True
            assert inhibitor.active_backends == ("org.gnome.SessionManager",)
        assert inhibitor.is_active is False

    assert ("org.gnome.SessionManager", "Inhibit", ("TuxGrid Sim Launcher", 0, "Sim session", 12)) in srv.calls
    assert ("org.gnome.SessionManager", "Uninhibit", (101,)) in srv.calls


def test_portal_fallback_and_request_close(tmp_path):
    sock_path = str(tmp_path / "dbus.sock")
    with _MockDBusServer(sock_path, supported={"org.freedesktop.portal.Desktop"}) as srv:
        inhibitor = IdleInhibitor(reason="Portal test", bus_address=f"unix:path={sock_path}")
        assert inhibitor.acquire() is True
        assert inhibitor.active_backends == ("org.freedesktop.portal.Inhibit",)
        inhibitor.release()

    assert (
        "org.freedesktop.portal.Inhibit",
        "Inhibit",
        ("", 12, {"reason": "Portal test"}),
    ) in srv.calls
    assert ("org.freedesktop.portal.Request", "Close", ()) in srv.calls


def test_unreachable_or_empty_bus_fails_gracefully(tmp_path, monkeypatch):
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))

    no_bus = IdleInhibitor(timeout=0.2)
    assert no_bus.acquire() is False
    assert no_bus.is_active is False
    assert no_bus.last_error

    missing = IdleInhibitor(bus_address=f"unix:path={tmp_path / 'missing.sock'}", timeout=0.2)
    assert missing.acquire() is False
    assert missing.is_active is False
    assert missing.last_error
    missing.release()
