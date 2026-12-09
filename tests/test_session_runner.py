import bz2
import contextlib
import http.server
import os
import struct
import sys
import threading
import time
import urllib.parse
import pytest

from PySide6.QtWidgets import QApplication

from tuxgrid.profile import Command, Readiness, Step
from tuxgrid.steam_profile import SteamProfile, TradingPaintsConfig
from tuxgrid.session_runner import SessionRunner
from tuxgrid.trading_paints.client import TradingPaintsClient
from tuxgrid.trading_paints.irsdk.irsdk_data import (
    MEMMAP_FILE_SIZE,
    STATUS_CONNECTED,
    VAR_TYPE_MAP,
)
from tuxgrid.trading_paints.irsdk.irsdk_mmap import (
    HEADER_FMT,
    HEADER_SIZE,
    VARHEADER_FMT,
    VARHEADER_SIZE,
)
from tuxgrid.trading_paints.service import TradingPaintsService


@pytest.fixture(scope="module")
def qt_core():
    return QApplication.instance() or QApplication([])


def test_session_runner_lifecycle_signals_and_manual_end(tmp_path, qt_core):
    socket_path = tmp_path / "broker.sock"
    fake_steam = tmp_path / "fake-steam"
    fake_steam.write_text("#!/bin/sh\nexit 0\n")
    fake_steam.chmod(0o755)

    profile = SteamProfile(
        name="Test Runner",
        app_id="123",
        steam_executable=str(fake_steam),
        request_timeout=0.5,
    )

    runner = SessionRunner()
    states = []
    diagnostics = []
    finished = []

    runner.stateChanged.connect(lambda s, d: states.append(s))
    runner.diagnosticLogged.connect(lambda d: diagnostics.append(d))
    runner.sessionFinished.connect(lambda o: finished.append(o))

    runner.launch(profile, socket_path=socket_path)
    assert runner.is_active is True

    # Wait until state transitions to uncertain (since Steam was invoked but broker expired)
    for _ in range(50):
        qt_core.processEvents()
        time.sleep(0.05)
        if "uncertain" in states:
            break

    assert "uncertain" in states

    # User confirms end of session
    runner.end_session()
    runner.wait_until_finished(timeout=5.0)

    for _ in range(10):
        qt_core.processEvents()
        time.sleep(0.01)

    assert runner.is_active is False
    assert len(finished) == 1
    assert finished[0] == "failed"


def test_session_runner_cancel_before_steam_invoked(tmp_path, qt_core):
    socket_path = tmp_path / "broker.sock"
    fake_steam = tmp_path / "steam"
    fake_steam.write_text("#!/bin/sh\nexit 0\n")
    fake_steam.chmod(0o755)

    # Step with sleep command so it is running during cancellation
    profile = SteamProfile(
        name="Cancel Test",
        app_id="123",
        steam_executable=str(fake_steam),
        before=(Step("companion", Command("sleep", ("10",)), readiness=Readiness("delay", 10.0, timeout=10.0), stop_on_end=True),),
        request_timeout=5.0,
    )

    runner = SessionRunner()
    states = []
    finished = []
    runner.stateChanged.connect(lambda s, d: states.append(s))
    runner.sessionFinished.connect(lambda o: finished.append(o))

    runner.launch(profile, socket_path=socket_path)
    time.sleep(0.1)
    runner.cancel()
    runner.wait_until_finished(timeout=5.0)

    for _ in range(10):
        qt_core.processEvents()
        time.sleep(0.01)

    assert runner.is_active is False
    assert len(finished) == 1
    assert finished[0] == "cancelled"


def _runner_cstr(value: str, length: int) -> bytes:
    return value.encode("latin-1", errors="replace")[: length - 1].ljust(length, b"\x00")


def _runner_write_tick(image: bytearray, tick: int) -> None:
    newest_tick = tick + 1
    for i in range(3):
        buf_offset = struct.unpack_from("<i", image, HEADER_SIZE + i * 16 + 4)[0]
        slot_tick = newest_tick - i
        struct.pack_into("<iii", image, HEADER_SIZE + i * 16, slot_tick, buf_offset, slot_tick)
        struct.pack_into(VAR_TYPE_MAP[5], image, buf_offset, slot_tick / 60.0)
    struct.pack_into("<i", image, 40, newest_tick)
    struct.pack_into("<B", image, 44, (tick + 1) % 3)


def _runner_build_image(tick: int) -> bytearray:
    session_yaml = (
        "---\n"
        "WeekendInfo:\n"
        " Encoding: ISO_8859_1\n"
        " TrackName: monza\n"
        " SeriesID: 139\n"
        " SessionID: 42\n"
        " SubSessionID: 0\n"
        " LeagueID: 0\n"
        " TeamRacing: 0\n"
        "DriverInfo:\n"
        " DriverCarIdx: 0\n"
        " DriverUserID: 101\n"
        " Drivers:\n"
        " - CarIdx: 0\n"
        "   UserName: User 101\n"
        "   UserID: 101\n"
        "   TeamID: 0\n"
        '   CarNumber: "003"\n'
        "   CarPath: mx5 mx52016\n"
        "   CarIsPaceCar: 0\n"
    ).encode("cp1252") + b"\x00" * 16
    num_vars = 1
    num_buf = 3
    buf_len = 64
    var_header_offset = 144
    session_info_offset = var_header_offset + num_vars * VARHEADER_SIZE
    session_info_len = len(session_yaml)
    buffers_offset = (session_info_offset + session_info_len + 15) & ~15
    image = bytearray(MEMMAP_FILE_SIZE)
    struct.pack_into(
        HEADER_FMT,
        image,
        0,
        2,
        STATUS_CONNECTED,
        60,
        1,
        session_info_len,
        session_info_offset,
        num_vars,
        var_header_offset,
        num_buf,
        buf_len,
        0,
        0,
    )
    struct.pack_into(
        VARHEADER_FMT,
        image,
        var_header_offset,
        5,
        0,
        1,
        0,
        _runner_cstr("SessionTime", 32),
        _runner_cstr("SessionTime", 64),
        _runner_cstr("s", 32),
    )
    image[session_info_offset : session_info_offset + session_info_len] = session_yaml
    for i in range(num_buf):
        struct.pack_into("<iii", image, HEADER_SIZE + i * 16, 0, buffers_offset + i * buf_len, 0)
    _runner_write_tick(image, tick)
    return image


@contextlib.contextmanager
def _runner_mock_server():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/fetch_user.php":
                body = (
                    f"<TP><Car><file>http://127.0.0.1:{server.server_port}/car.tga.bz2</file>"
                    f"<directory>mx5 mx52016</directory><type>car</type></Car></TP>"
                ).encode("utf-8")
            else:
                body = bz2.compress(b"RUNNER_CAR")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def test_session_runner_streams_trading_paints_signals_and_cleans_up(tmp_path, qt_core):
    paint_dir = tmp_path / "paint"
    paint_dir.mkdir()
    shm_path = tmp_path / "irsdk_mirror"
    fake_steam = tmp_path / "fake-steam"
    fake_steam.write_text("#!/bin/sh\nexit 0\n")
    fake_steam.chmod(0o755)

    with _runner_mock_server() as base_url:
        def factory(pdir, **kwargs):
            client = TradingPaintsClient(base_url=base_url, allow_http=True)
            return TradingPaintsService(
                pdir,
                poll_interval=0.02,
                disconnect_debounce_seconds=0.05,
                client=client,
                **kwargs,
            )

        profile = SteamProfile(
            name="iRacing Runner",
            app_id="266410",
            steam_executable=str(fake_steam),
            request_timeout=0.3,
            trading_paints=TradingPaintsConfig(
                enabled=True,
                clean_up_on_exit=True,
                paint_dir=str(paint_dir),
                shm_path=str(shm_path),
            ),
        )
        runner = SessionRunner()
        states: list[str] = []
        steps: list[tuple[str, str, str]] = []
        diagnostics: list[str] = []
        tp_statuses: list[tuple[str, str, int, int, int]] = []
        finished: list[str] = []

        runner.stateChanged.connect(lambda s, _d: states.append(s))
        runner.stepUpdated.connect(lambda n, s, d: steps.append((n, s, d)))
        runner.diagnosticLogged.connect(diagnostics.append)
        runner.tradingPaintsStatusChanged.connect(
            lambda st, msg, dl, sk, er: tp_statuses.append((st, msg, dl, sk, er))
        )
        runner.sessionFinished.connect(finished.append)

        runner.launch(profile, socket_path=tmp_path / "broker.sock", trading_paints_service_factory=factory)

        for _ in range(60):
            qt_core.processEvents()
            time.sleep(0.03)
            if "uncertain" in states:
                break
        assert "uncertain" in states

        image = _runner_build_image(1)
        shm_path.write_bytes(image)
        time.sleep(0.05)
        _runner_write_tick(image, 2)
        shm_path.write_bytes(image)

        target_paint = paint_dir / "mx5 mx52016" / "car_101.tga"
        for _ in range(60):
            qt_core.processEvents()
            time.sleep(0.03)
            if target_paint.is_file():
                break
        assert target_paint.is_file()

        runner.end_session()
        runner.wait_until_finished(timeout=5.0)
        for _ in range(15):
            qt_core.processEvents()
            time.sleep(0.01)

    assert finished == ["failed"]
    assert not target_paint.exists()
    assert any(n == "Trading Paints" and "WAITING FOR IRSDK" in d for n, _s, d in steps)
    assert any(n == "Trading Paints" and "SYNCED 1 PAINTS" in d for n, _s, d in steps)
    assert any(n == "Trading Paints" and "CLEANED UP" in d for n, _s, d in steps)
    assert any(st == "synced" and dl == 1 for st, _msg, dl, _sk, _er in tp_statuses)
    assert any("Trading Paints" in line for line in diagnostics)


def test_session_runner_acquires_and_releases_idle_inhibitor(tmp_path, qt_core):
    import time

    events: list[str] = []

    class _FakeInhibitor:
        def __init__(self, *, reason: str = "") -> None:
            self.active_backends = ("org.freedesktop.ScreenSaver",)
            self.last_error = None
            self.reason = reason

        def acquire(self) -> bool:
            events.append("acquire")
            return True

        def release(self) -> None:
            events.append("release")

    fake_steam = tmp_path / "steam"
    fake_steam.write_text("#!/bin/sh\nexit 0\n")
    fake_steam.chmod(0o700)

    profile = SteamProfile(
        name="iRacing Runner",
        app_id="266410",
        steam_executable=str(fake_steam),
        request_timeout=0.3,
        inhibit_screensaver=True,
    )
    runner = SessionRunner()
    states: list[str] = []
    diagnostics: list[str] = []
    runner.stateChanged.connect(lambda st, _desc: states.append(st))
    runner.diagnosticLogged.connect(diagnostics.append)

    runner.launch(
        profile,
        socket_path=tmp_path / "broker.sock",
        idle_inhibitor_factory=lambda **kw: _FakeInhibitor(**kw),
    )
    for _ in range(80):
        qt_core.processEvents()
        if "uncertain" in states:
            break
        time.sleep(0.02)
    assert "uncertain" in states
    assert events == ["acquire"]

    runner.end_session()
    runner.wait_until_finished(timeout=5.0)
    for _ in range(15):
        qt_core.processEvents()
        time.sleep(0.01)

    assert events == ["acquire", "release"]
    assert any("Desktop idle/screensaver inhibition active" in line for line in diagnostics)
    assert any("Desktop idle/screensaver inhibition released" in line for line in diagnostics)
