import asyncio
import bz2
import contextlib
import http.server
import os
from pathlib import Path
import struct
import sys
import threading
import urllib.parse

import pytest

from tuxgrid.profile import Command, Readiness, Step
from tuxgrid.steam_profile import SteamProfile, TradingPaintsConfig
from tuxgrid.steam_session import SteamSession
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


CONFIG = {"environment": {}, "wrappers": []}


def companion(tmp_path):
    marker = tmp_path / "ready"
    code = "import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch(); time.sleep(60)"
    return Step("companion", Command(sys.executable, ("-c", code, str(marker))),
                Readiness("path", str(marker), 2), stop_on_end=True)


def fake_steam(tmp_path, monkeypatch):
    path = tmp_path / "steam"
    path.write_text('#!' + sys.executable + '\nimport os,sys\nos.environ["SteamAppId"] = "1"\nos.execv(sys.executable, [sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", ' + repr(str(tmp_path / "s")) + ', "--", sys.executable, "-c", "pass"])\n')
    path.chmod(0o700)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    return str(path)


async def wait_state(session, state):
    async def wait():
        while session.state != state:
            await asyncio.sleep(0.01)
    await asyncio.wait_for(wait(), 3)


def test_bridge_exit_requires_manual_confirmation_before_cleanup(tmp_path, monkeypatch):
    steam = fake_steam(tmp_path, monkeypatch)
    session = SteamSession("test", "1", CONFIG, tmp_path / "s", before=(companion(tmp_path),), steam_executable=steam, ttl=2)
    async def exercise():
        task = asyncio.create_task(session.run())
        try:
            await wait_state(session, "uncertain")
            assert session.launch_result.state == "acknowledged"
            assert session.lifetime_observation == "bridge_exited"
            assert session._owned[0][0].returncode is None
            assert not task.done()
            session.end_session()
            assert await asyncio.wait_for(task, 2) == "finished"
            assert session._owned[0][0].returncode is not None
        finally:
            if not task.done():
                session.end_session()
                await task
    asyncio.run(exercise())


def test_bridge_exit_with_auto_cleanup_cleans_companions_automatically(tmp_path, monkeypatch):
    steam = fake_steam(tmp_path, monkeypatch)
    session = SteamSession("test", "1", CONFIG, tmp_path / "s", before=(companion(tmp_path),),
                           steam_executable=steam, ttl=2, auto_cleanup=True)
    async def exercise():
        task = asyncio.create_task(session.run())
        try:
            assert await asyncio.wait_for(task, 3) == "finished"
            assert session.launch_result.state == "acknowledged"
            assert session.lifetime_observation == "bridge_exited"
            assert session._owned[0][0].returncode is not None
            assert session.state == "finished"
        finally:
            if not task.done():
                session.end_session()
                await task
    asyncio.run(exercise())


def test_cancel_after_steam_handoff_keeps_companion_until_manual_end(tmp_path):
    session = SteamSession("test", "1", CONFIG, tmp_path / "s", before=(companion(tmp_path),), steam_executable="/bin/true", ttl=2)
    async def exercise():
        task = asyncio.create_task(session.run())
        try:
            while session._launch is None or not session._launch.steam_request_issued:
                await asyncio.sleep(0.01)
            session.cancel()
            await wait_state(session, "uncertain")
            assert session._owned[0][0].returncode is None
            session.end_session()
            assert await asyncio.wait_for(task, 2) == "cancelled"
            assert session._owned[0][0].returncode is not None
        finally:
            if not task.done():
                session.end_session()
                await task
    asyncio.run(exercise())


def test_required_failure_before_steam_cleans_owned_processes(tmp_path):
    failing = Step("fail", Command(str(tmp_path / "missing")))
    session = SteamSession("test", "1", CONFIG, tmp_path / "s", before=(companion(tmp_path), failing), steam_executable="/bin/true")
    assert asyncio.run(session.run()) == "failed"
    assert session._launch is None
    assert session._owned[0][0].returncode is not None


def test_external_task_cancellation_after_handoff_does_not_cleanup(tmp_path):
    session = SteamSession("test", "1", CONFIG, tmp_path / "s", before=(companion(tmp_path),), steam_executable="/bin/true", ttl=2)
    async def exercise():
        task = asyncio.create_task(session.run())
        while session._launch is None or not session._launch.steam_request_issued:
            await asyncio.sleep(0.01)
        task.cancel()
        try:
            with pytest.raises(asyncio.CancelledError):
                await task
            assert session.state == "uncertain"
            assert session._owned[0][0].returncode is None
            session.end_session()
            await asyncio.sleep(.05)
            # The cancelled run is gone; end_session() cannot resume cleanup.
            assert session._owned[0][0].returncode is None
            from tuxgrid.steam_session_lock import SteamSessionBusy, SteamSessionLock
            lock = SteamSessionLock(tmp_path, "1")
            try:
                with pytest.raises(SteamSessionBusy):
                    await session.confirm_end_and_cleanup_after_interruption()
                assert session._owned[0][0].returncode is None
            finally:
                lock.close()
            await session.confirm_end_and_cleanup_after_interruption()
            assert session._owned[0][0].returncode is not None
            assert session.state == "cancelled"
            with pytest.raises(RuntimeError):
                await session.confirm_end_and_cleanup_after_interruption()
        finally:
            process = session._owned[0][0]
            if process.returncode is None:
                process.kill()
                await process.wait()
    asyncio.run(exercise())


def test_after_companion_and_existing_marker_respect_cleanup_policy(tmp_path, monkeypatch):
    marker = tmp_path / "existing"
    marker.touch()
    skipped = Step("existing", Command(str(tmp_path / "must-not-start")), existing_path=str(marker), stop_on_end=True)
    after_marker = tmp_path / "after-ready"
    after = Step("after", Command(sys.executable, ("-c", "import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch(); time.sleep(60)", str(after_marker))),
                 Readiness("path", str(after_marker), 2), stop_on_end=True)
    steam = tmp_path / "steam"
    steam.write_text('#!' + sys.executable + '\nimport os,sys\nos.environ["SteamAppId"] = "1"\nos.execv(sys.executable, [sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", ' + repr(str(tmp_path / "s")) + ', "--", sys.executable, "-c", "import time; time.sleep(3)"])\n')
    steam.chmod(0o700)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    session = SteamSession("test", "1", CONFIG, tmp_path / "s", before=(skipped,), after=(after,), steam_executable=str(steam), ttl=2)
    async def exercise():
        task = asyncio.create_task(session.run())
        try:
            await wait_state(session, "awaiting_end_confirmation")
            assert [(r.name, r.state) for r in session.results] == [("existing", "existing"), ("steam", "acknowledged"), ("after", "ready")]
            assert session._owned[0][0].returncode is None
            session.end_session()
            assert await task == "finished"
            assert session._owned[0][0].returncode is not None
        finally:
            if not task.done():
                session.end_session()
                await task
    asyncio.run(exercise())


def test_after_required_failure_waits_for_confirmation(tmp_path, monkeypatch):
    steam = tmp_path / "steam"
    steam.write_text('#!' + sys.executable + '\nimport os,sys\nos.environ["SteamAppId"] = "1"\nos.execv(sys.executable, [sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", ' + repr(str(tmp_path / "s")) + ', "--", sys.executable, "-c", "import time; time.sleep(3)"])\n')
    steam.chmod(0o700)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    after = Step("fail", Command(str(tmp_path / "missing")))
    session = SteamSession("test", "1", CONFIG, tmp_path / "s", before=(companion(tmp_path),), after=(after,), steam_executable=str(steam), ttl=2)
    async def exercise():
        task = asyncio.create_task(session.run())
        try:
            await wait_state(session, "uncertain")
            assert session._owned[0][0].returncode is None
            session.end_session()
            assert await task == "failed"
            assert session._owned[0][0].returncode is not None
        finally:
            if not task.done():
                session.end_session()
                await task
    asyncio.run(exercise())


def test_duplicate_session_does_not_start_companions(tmp_path):
    first = SteamSession("first", "1", CONFIG, tmp_path / "s1", before=(companion(tmp_path),), steam_executable="/bin/true", ttl=2)
    second_marker = tmp_path / "second-started"
    second_step = Step("second", Command(sys.executable, ("-c", "import pathlib,sys; pathlib.Path(sys.argv[1]).touch()", str(second_marker))))
    second = SteamSession("second", "1", CONFIG, tmp_path / "s2", before=(second_step,), steam_executable="/bin/true", ttl=2)
    async def exercise():
        task = asyncio.create_task(first.run())
        try:
            while first._launch is None or not first._launch.steam_request_issued:
                await asyncio.sleep(.01)
            assert await second.run() == "failed"
            assert not second_marker.exists()
            assert any("already active" in line for line in second.diagnostics)
            first.cancel()
            await wait_state(first, "uncertain")
            retry = SteamSession("retry", "1", CONFIG, tmp_path / "s3", before=(second_step,), steam_executable="/bin/true")
            assert await retry.run() == "failed"
            assert not second_marker.exists()
            assert any("already active" in line for line in retry.diagnostics)
            first.end_session()
            assert await task == "cancelled"
        finally:
            if not task.done():
                first.end_session()
                await task
    asyncio.run(exercise())


def _tp_cstr(value: str, length: int) -> bytes:
    return value.encode("latin-1", errors="replace")[: length - 1].ljust(length, b"\x00")


def _tp_write_tick(image: bytearray, tick: int) -> None:
    newest_tick = tick + 1
    for i in range(3):
        buf_offset = struct.unpack_from("<i", image, HEADER_SIZE + i * 16 + 4)[0]
        slot_tick = newest_tick - i
        struct.pack_into("<iii", image, HEADER_SIZE + i * 16, slot_tick, buf_offset, slot_tick)
        struct.pack_into(VAR_TYPE_MAP[5], image, buf_offset, slot_tick / 60.0)
    struct.pack_into("<i", image, 40, newest_tick)
    struct.pack_into("<B", image, 44, (tick + 1) % 3)


def _tp_build_image(tick: int, drivers: list[tuple[int, int, str, str]]) -> bytearray:
    lines = [
        "---",
        "WeekendInfo:",
        " Encoding: ISO_8859_1",
        " TrackName: spa",
        " SeriesID: 139",
        " SessionID: 10",
        " SubSessionID: 0",
        " LeagueID: 0",
        " TeamRacing: 0",
        "DriverInfo:",
        " DriverCarIdx: 0",
        " DriverUserID: 101",
        " Drivers:",
    ]
    for car_idx, uid, num, car_path in drivers:
        lines.extend(
            [
                f" - CarIdx: {car_idx}",
                f"   UserName: User {uid}",
                f"   UserID: {uid}",
                "   TeamID: 0",
                f'   CarNumber: "{num}"',
                f"   CarPath: {car_path}",
                "   CarIsPaceCar: 0",
            ]
        )
    session_yaml = ("\n".join(lines) + "\n").encode("cp1252") + b"\x00" * 16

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
        _tp_cstr("SessionTime", 32),
        _tp_cstr("SessionTime", 64),
        _tp_cstr("s", 32),
    )
    image[session_info_offset : session_info_offset + session_info_len] = session_yaml
    for i in range(num_buf):
        struct.pack_into("<iii", image, HEADER_SIZE + i * 16, 0, buffers_offset + i * buf_len, 0)
    _tp_write_tick(image, tick)
    return image


@contextlib.contextmanager
def _tp_mock_server():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/fetch_user.php":
                uid = urllib.parse.parse_qs(parsed.query)["user"][0]
                body = (
                    f"<TP><Car><file>http://127.0.0.1:{server.server_port}/assets/{uid}.tga.bz2</file>"
                    f"<directory>mx5 mx52016</directory><type>car</type></Car>"
                    f"<Car><file>http://127.0.0.1:{server.server_port}/assets/helmet_{uid}.tga</file>"
                    f"<directory></directory><type>helmet</type></Car></TP>"
                ).encode("utf-8")
            elif parsed.path.endswith(".bz2"):
                body = bz2.compress(f"BZ2:{parsed.path}".encode("utf-8"))
            else:
                body = f"RAW:{parsed.path}".encode("utf-8")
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


def _tp_factory(base_url: str):
    def factory(paint_dir, **kwargs):
        client = TradingPaintsClient(base_url=base_url, allow_http=True)
        return TradingPaintsService(
            paint_dir,
            poll_interval=0.02,
            disconnect_debounce_seconds=0.05,
            client=client,
            **kwargs,
        )
    return factory


def _fake_holding_steam(tmp_path: Path, monkeypatch, hold_seconds: float = 5.0) -> str:
    path = tmp_path / "steam-hold"
    path.write_text(
        "#!" + sys.executable + "\n"
        "import os, sys\n"
        'os.environ["SteamAppId"] = "266410"\n'
        "os.execv(sys.executable, [sys.executable, '-m', 'tuxgrid.steam_bridge', '--socket', "
        + repr(str(tmp_path / "s"))
        + f", '--', sys.executable, '-c', 'import time; time.sleep({hold_seconds})'])\n"
    )
    path.chmod(0o700)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    return str(path)


def test_steam_session_trading_paints_sync_and_manual_end_cleanup(tmp_path, monkeypatch):
    paint_dir = tmp_path / "paint"
    car_dir = paint_dir / "mx5 mx52016"
    car_dir.mkdir(parents=True)
    preserved = car_dir / "car_101.tga"
    preserved.write_bytes(b"LOCAL_PAINT")
    shm_path = tmp_path / "irsdk_mirror"

    steam = _fake_holding_steam(tmp_path, monkeypatch, hold_seconds=5.0)
    with _tp_mock_server() as base_url:
        profile = SteamProfile(
            name="iRacing TP",
            app_id="266410",
            steam_executable=steam,
            request_timeout=2.0,
            clean_up_on_exit=False,
            trading_paints=TradingPaintsConfig(
                enabled=True,
                clean_up_on_exit=True,
                preserve_existing_paints=True,
                paint_dir=str(paint_dir),
                shm_path=str(shm_path),
            ),
        )
        session = SteamSession.from_profile(
            profile,
            tmp_path / "s",
            trading_paints_service_factory=_tp_factory(base_url),
        )

        async def exercise():
            task = asyncio.create_task(session.run())
            try:
                await wait_state(session, "awaiting_end_confirmation")
                image = _tp_build_image(1, [(0, 101, "003", "mx5 mx52016"), (1, 102, "12", "mx5 mx52016")])
                shm_path.write_bytes(image)
                await asyncio.sleep(0.06)
                _tp_write_tick(image, 2)
                shm_path.write_bytes(image)
                async with asyncio.timeout(3):
                    while not (car_dir / "car_102.tga").is_file():
                        await asyncio.sleep(0.02)
                assert preserved.read_bytes() == b"LOCAL_PAINT"
                assert (paint_dir / "helmet_101.tga").is_file()
                assert (paint_dir / "helmet_102.tga").is_file()
                session.end_session()
                assert await asyncio.wait_for(task, 3) == "finished"
            finally:
                if not task.done():
                    session.end_session()
                    await task

        asyncio.run(exercise())

    assert preserved.read_bytes() == b"LOCAL_PAINT"
    assert not (car_dir / "car_102.tga").exists()
    assert not (paint_dir / "helmet_101.tga").exists()
    assert not (paint_dir / "helmet_102.tga").exists()
    assert any("SYNCED" in line for line in session.diagnostics)
    assert any("cleaned up" in line.lower() for line in session.diagnostics)


def test_steam_session_trading_paints_auto_cleanup_and_keep_when_disabled(tmp_path, monkeypatch):
    paint_dir = tmp_path / "paint"
    paint_dir.mkdir(parents=True)
    shm_path = tmp_path / "irsdk_mirror"
    steam = _fake_holding_steam(tmp_path, monkeypatch, hold_seconds=0.3)

    with _tp_mock_server() as base_url:
        # 1. Auto-cleanup removes downloaded paints when game/bridge exits
        profile_clean = SteamProfile(
            name="iRacing Auto Clean",
            app_id="266410",
            steam_executable=steam,
            request_timeout=2.0,
            clean_up_on_exit=True,
            trading_paints=TradingPaintsConfig(
                enabled=True,
                clean_up_on_exit=True,
                paint_dir=str(paint_dir),
                shm_path=str(shm_path),
            ),
        )
        session_clean = SteamSession.from_profile(
            profile_clean,
            tmp_path / "s",
            trading_paints_service_factory=_tp_factory(base_url),
        )

        async def run_auto():
            task = asyncio.create_task(session_clean.run())
            try:
                await wait_state(session_clean, "awaiting_end_confirmation")
                image = _tp_build_image(1, [(0, 101, "003", "mx5 mx52016")])
                shm_path.write_bytes(image)
                await asyncio.sleep(0.05)
                _tp_write_tick(image, 2)
                shm_path.write_bytes(image)
                assert await asyncio.wait_for(task, 3) == "finished"
            finally:
                if not task.done():
                    session_clean.end_session()
                    await task

        asyncio.run(run_auto())
        assert not (paint_dir / "mx5 mx52016" / "car_101.tga").exists()

        # 2. clean_up_on_exit=False keeps downloaded paints on exit
        profile_keep = SteamProfile(
            name="iRacing Keep",
            app_id="266410",
            steam_executable=steam,
            request_timeout=2.0,
            clean_up_on_exit=True,
            trading_paints=TradingPaintsConfig(
                enabled=True,
                clean_up_on_exit=False,
                paint_dir=str(paint_dir),
                shm_path=str(shm_path),
            ),
        )
        session_keep = SteamSession.from_profile(
            profile_keep,
            tmp_path / "s",
            trading_paints_service_factory=_tp_factory(base_url),
        )

        async def run_keep():
            task = asyncio.create_task(session_keep.run())
            try:
                await wait_state(session_keep, "awaiting_end_confirmation")
                image = _tp_build_image(3, [(0, 101, "003", "mx5 mx52016")])
                shm_path.write_bytes(image)
                await asyncio.sleep(0.05)
                _tp_write_tick(image, 4)
                shm_path.write_bytes(image)
                async with asyncio.timeout(3):
                    while not (paint_dir / "mx5 mx52016" / "car_101.tga").is_file():
                        await asyncio.sleep(0.02)
                assert await asyncio.wait_for(task, 3) == "finished"
            finally:
                if not task.done():
                    session_keep.end_session()
                    await task

        asyncio.run(run_keep())
        assert (paint_dir / "mx5 mx52016" / "car_101.tga").is_file()


def test_steam_session_trading_paints_cleans_up_on_external_task_cancel(tmp_path):
    paint_dir = tmp_path / "paint"
    paint_dir.mkdir(parents=True)
    shm_path = tmp_path / "irsdk_mirror"

    with _tp_mock_server() as base_url:
        profile = SteamProfile(
            name="iRacing Cancel",
            app_id="266410",
            steam_executable="/bin/true",
            request_timeout=5.0,
            trading_paints=TradingPaintsConfig(
                enabled=True,
                clean_up_on_exit=True,
                paint_dir=str(paint_dir),
                shm_path=str(shm_path),
            ),
        )
        session = SteamSession.from_profile(
            profile,
            tmp_path / "s",
            trading_paints_service_factory=_tp_factory(base_url),
        )

        async def exercise():
            task = asyncio.create_task(session.run())
            while session._launch is None or not session._launch.steam_request_issued:
                await asyncio.sleep(0.01)
            image = _tp_build_image(1, [(0, 101, "003", "mx5 mx52016")])
            shm_path.write_bytes(image)
            await asyncio.sleep(0.05)
            _tp_write_tick(image, 2)
            shm_path.write_bytes(image)
            async with asyncio.timeout(3):
                while not (paint_dir / "mx5 mx52016" / "car_101.tga").is_file():
                    await asyncio.sleep(0.02)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(exercise())
    assert not (paint_dir / "mx5 mx52016" / "car_101.tga").exists()


def test_steam_session_trading_paints_non_iracing_skip_and_override(tmp_path):
    paint_dir = tmp_path / "paint"
    paint_dir.mkdir(parents=True)
    shm_path = tmp_path / "irsdk_mirror"
    steps: list[tuple[str, str, str]] = []

    with _tp_mock_server() as base_url:
        # Without override_detection -> skipped
        skip_profile = SteamProfile(
            name="Non-iRacing",
            app_id="244210",
            steam_executable="/bin/true",
            request_timeout=0.1,
            trading_paints=TradingPaintsConfig(
                enabled=True,
                paint_dir=str(paint_dir),
                shm_path=str(shm_path),
                override_detection=False,
            ),
        )
        skip_session = SteamSession.from_profile(
            skip_profile,
            tmp_path / "s1",
            trading_paints_service_factory=_tp_factory(base_url),
        )
        skip_session._notify_step = lambda n, s, d: steps.append((n, s, d))

        async def run_skip():
            task = asyncio.create_task(skip_session.run())
            await wait_state(skip_session, "uncertain")
            assert skip_session._trading_paints_controller is None
            skip_session.end_session()
            await task

        asyncio.run(run_skip())
        assert ("Trading Paints", "skipped", "Skipped (non-iRacing App ID)") in steps

        # With override_detection=True -> starts and syncs
        override_profile = SteamProfile(
            name="Non-Steam iRacing",
            app_id="244210",
            steam_executable="/bin/true",
            request_timeout=0.5,
            trading_paints=TradingPaintsConfig(
                enabled=True,
                paint_dir=str(paint_dir),
                shm_path=str(shm_path),
                override_detection=True,
            ),
        )
        override_session = SteamSession.from_profile(
            override_profile,
            tmp_path / "s2",
            trading_paints_service_factory=_tp_factory(base_url),
        )

        async def run_override():
            task = asyncio.create_task(override_session.run())
            await wait_state(override_session, "uncertain")
            assert override_session._trading_paints_controller is not None
            image = _tp_build_image(1, [(0, 101, "003", "mx5 mx52016")])
            shm_path.write_bytes(image)
            await asyncio.sleep(0.05)
            _tp_write_tick(image, 2)
            shm_path.write_bytes(image)
            async with asyncio.timeout(3):
                while not (paint_dir / "mx5 mx52016" / "car_101.tga").is_file():
                    await asyncio.sleep(0.02)
            override_session.end_session()
            await task

        asyncio.run(run_override())
        assert not (paint_dir / "mx5 mx52016" / "car_101.tga").exists()


def test_trading_paints_controller_wires_always_on_reload(tmp_path):
    from tuxgrid.steam_session import TradingPaintsController

    paint_dir = tmp_path / "paint"
    paint_dir.mkdir()
    captured: list[dict] = []

    class _FakeService:
        def __init__(self, _paint_dir, **kwargs):
            captured.append(kwargs)
            self.paint_manager = type("PM", (), {"owned_files": set()})()
            self.watcher = type("W", (), {"close": lambda self: None})()

        def stop(self):
            pass

        async def run(self):
            return

    async def exercise():
        ctrl_auto = TradingPaintsController(
            app_id="266410",
            config=TradingPaintsConfig(
                enabled=True,
                paint_dir=str(paint_dir),
                reload_textures="auto",
            ),
            service_factory=_FakeService,
        )
        assert ctrl_auto.start() is True
        assert captured[-1]["reload_callback"] is not None
        await ctrl_auto.stop()

        # Legacy profiles saved with reload_textures="manual" also auto-reload
        ctrl_legacy = TradingPaintsController(
            app_id="266410",
            config=TradingPaintsConfig(
                enabled=True,
                paint_dir=str(paint_dir),
                reload_textures="manual",
            ),
            service_factory=_FakeService,
        )
        assert ctrl_legacy.start() is True
        assert captured[-1]["reload_callback"] is not None
        await ctrl_legacy.stop()

        custom_cb = lambda _paths: None
        ctrl_injected = TradingPaintsController(
            app_id="266410",
            config=TradingPaintsConfig(
                enabled=True,
                paint_dir=str(paint_dir),
            ),
            service_factory=_FakeService,
            reload_callback=custom_cb,
        )
        assert ctrl_injected.start() is True
        assert captured[-1]["reload_callback"] is custom_cb
        await ctrl_injected.stop()

    asyncio.run(exercise())


def test_steam_session_idle_inhibitor_lifecycle_and_disable(tmp_path):
    class _FakeInhibitor:
        def __init__(self, *, reason: str = "", should_acquire: bool = True) -> None:
            self.reason = reason
            self.should_acquire = should_acquire
            self.active_backends = ("org.freedesktop.ScreenSaver", "org.freedesktop.PowerManagement.Inhibit")
            self.last_error = "mock unavailable" if not should_acquire else None
            self.acquired_count = 0
            self.released_count = 0

        def acquire(self) -> bool:
            self.acquired_count += 1
            return self.should_acquire

        def release(self) -> None:
            self.released_count += 1

    created: list[_FakeInhibitor] = []

    def factory(**kwargs):
        inst = _FakeInhibitor(**kwargs)
        created.append(inst)
        return inst

    fake_steam = tmp_path / "steam"
    fake_steam.write_text("#!/bin/sh\nexit 0\n")
    fake_steam.chmod(0o700)

    enabled_profile = SteamProfile(
        name="iRacing",
        app_id="266410",
        steam_executable=str(fake_steam),
        request_timeout=0.3,
        inhibit_screensaver=True,
    )
    session = SteamSession.from_profile(
        enabled_profile,
        tmp_path / "s1",
        idle_inhibitor_factory=factory,
    )

    async def run_enabled():
        task = asyncio.create_task(session.run())
        await wait_state(session, "uncertain")
        assert len(created) == 1
        assert created[0].acquired_count == 1
        assert created[0].released_count == 0
        assert "iRacing" in created[0].reason
        session.end_session()
        await task

    asyncio.run(run_enabled())
    assert created[0].released_count == 1
    assert any("Desktop idle/screensaver inhibition active" in line for line in session.diagnostics)
    assert any("Desktop idle/screensaver inhibition released" in line for line in session.diagnostics)

    # Disabled profile does not invoke inhibitor factory
    disabled_profile = SteamProfile(
        name="iRacing No Inhibit",
        app_id="266410",
        steam_executable=str(fake_steam),
        request_timeout=0.3,
        inhibit_screensaver=False,
    )
    disabled_session = SteamSession.from_profile(
        disabled_profile,
        tmp_path / "s2",
        idle_inhibitor_factory=factory,
    )

    async def run_disabled():
        task = asyncio.create_task(disabled_session.run())
        await wait_state(disabled_session, "uncertain")
        disabled_session.end_session()
        await task

    asyncio.run(run_disabled())
    assert len(created) == 1
