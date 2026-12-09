import asyncio
import bz2
import contextlib
import http.server
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import urllib.parse

import pytest

from tuxgrid.profile import Command, Profile, Step, Readiness
from tuxgrid.steam_direct import DirectSteamSession
from tuxgrid.steam_profile import SteamProfile, SteamProfileStore, TradingPaintsConfig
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


def test_steam_play_runs_saved_profile_chain(tmp_path):
    config = tmp_path / "config"
    profile_path = config / "tuxgrid" / "steam-profile.json"
    markers = tmp_path / "events"
    record = "import pathlib,sys,time; p=pathlib.Path(sys.argv[1]); p.open('a').write(sys.argv[2]+'\\n'); time.sleep(float(sys.argv[3]))"
    step = lambda name: Step(name, Command(sys.executable, ("-c", record, str(markers), name, "0.3")), readiness=Readiness("delay", 0.15))
    profile = SteamProfile("test", "123", before=(step("before"),), after=(step("after"),), environment={"TEST_EMPTY": ""})
    SteamProfileStore(profile_path).save(profile)
    env = dict(os.environ, XDG_CONFIG_HOME=str(config), SteamAppId="123", PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    game = "import pathlib,sys,time; pathlib.Path(sys.argv[1]).open('a').write('game\\n'); time.sleep(.5); sys.exit(7)"
    result = subprocess.run([sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", str(tmp_path / "runtime" / "bridge.sock"), "--", sys.executable, "-c", game, str(markers)], env=env, timeout=10)
    assert result.returncode == 7
    events = markers.read_text().splitlines()
    assert sorted(events) == ["after", "before", "game"]
    assert events.index("before") < events.index("game")


def test_ambiguous_profiles_pass_through(tmp_path, monkeypatch):
    from tuxgrid.profile_repo import SteamProfileRepository
    from tuxgrid.steam_direct import matching_profile
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    repo = SteamProfileRepository()
    repo.save_profile(SteamProfile("one", "123"))
    repo.save_profile(SteamProfile("two", "123"))
    assert matching_profile("123") is None


def test_required_companion_failure_does_not_start_game(tmp_path):
    config = tmp_path / "config"
    profile = SteamProfile("test", "123", before=(Step("missing", Command(str(tmp_path / "missing"))),))
    SteamProfileStore(config / "tuxgrid" / "steam-profile.json").save(profile)
    env = dict(os.environ, XDG_CONFIG_HOME=str(config), SteamAppId="123", PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    marker = tmp_path / "game"
    result = subprocess.run([sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", str(tmp_path / "runtime" / "bridge.sock"), "--", sys.executable, "-c", "from pathlib import Path; Path(__import__('sys').argv[1]).touch()", str(marker)], env=env, capture_output=True, timeout=10)
    assert result.returncode == 1
    assert not marker.exists()
    assert b"session failed" in result.stderr


def test_steam_play_cleans_up_owned_companion_after_game_exits(tmp_path):
    config = tmp_path / "config"
    pidfile = tmp_path / "pid"
    companion = "import os,sys,time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(30)"
    step = Step("companion", Command(sys.executable, ("-c", companion, str(pidfile))),
                readiness=Readiness("path", str(pidfile)), stop_on_end=True)
    SteamProfileStore(config / "tuxgrid" / "steam-profile.json").save(SteamProfile("test", "123", before=(step,)))
    env = dict(os.environ, XDG_CONFIG_HOME=str(config), SteamAppId="123", PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    result = subprocess.run([sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", str(tmp_path / "runtime" / "bridge.sock"), "--", sys.executable, "-c", "pass"], env=env, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert not Path('/proc', pidfile.read_text()).exists()


def test_steam_play_cleans_up_group_after_companion_wrapper_exits(tmp_path):
    config = tmp_path / "config"
    ready = tmp_path / "ready"
    stopped = tmp_path / "stopped"
    child = (
        "import pathlib,signal,sys,time; "
        "signal.signal(signal.SIGTERM, lambda *_: (pathlib.Path(sys.argv[2]).touch(), sys.exit(0))); "
        "pathlib.Path(sys.argv[1]).touch(); time.sleep(30)"
    )
    wrapper = ("import pathlib,subprocess,sys,time; "
               "subprocess.Popen([sys.executable, '-c', sys.argv[1], *sys.argv[2:]]); "
               "p=pathlib.Path(sys.argv[2]); "
               "exec('while not p.exists():\\n time.sleep(.01)')")
    step = Step("companion", Command(sys.executable, ("-c", wrapper, child, str(ready), str(stopped))),
                readiness=Readiness("path", str(ready)), stop_on_end=True)
    SteamProfileStore(config / "tuxgrid" / "steam-profile.json").save(
        SteamProfile("test", "123", before=(step,)))
    env = dict(os.environ, XDG_CONFIG_HOME=str(config), SteamAppId="123",
               PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    result = subprocess.run([sys.executable, "-m", "tuxgrid.steam_bridge", "--socket",
                             str(tmp_path / "runtime" / "bridge.sock"), "--", sys.executable,
                             "-c", "import time; time.sleep(.2)"], env=env, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert stopped.exists()


def _direct_cstr(value: str, length: int) -> bytes:
    return value.encode("latin-1", errors="replace")[: length - 1].ljust(length, b"\x00")


def _direct_write_tick(image: bytearray, tick: int) -> None:
    newest_tick = tick + 1
    for i in range(3):
        buf_offset = struct.unpack_from("<i", image, HEADER_SIZE + i * 16 + 4)[0]
        slot_tick = newest_tick - i
        struct.pack_into("<iii", image, HEADER_SIZE + i * 16, slot_tick, buf_offset, slot_tick)
        struct.pack_into(VAR_TYPE_MAP[5], image, buf_offset, slot_tick / 60.0)
    struct.pack_into("<i", image, 40, newest_tick)
    struct.pack_into("<B", image, 44, (tick + 1) % 3)


def _direct_build_image(tick: int) -> bytearray:
    session_yaml = (
        "---\n"
        "WeekendInfo:\n"
        " Encoding: ISO_8859_1\n"
        " TrackName: road america\n"
        " SeriesID: 139\n"
        " SessionID: 7\n"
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
        _direct_cstr("SessionTime", 32),
        _direct_cstr("SessionTime", 64),
        _direct_cstr("s", 32),
    )
    image[session_info_offset : session_info_offset + session_info_len] = session_yaml
    for i in range(num_buf):
        struct.pack_into("<iii", image, HEADER_SIZE + i * 16, 0, buffers_offset + i * buf_len, 0)
    _direct_write_tick(image, tick)
    return image


@contextlib.contextmanager
def _direct_mock_server():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/fetch_user.php":
                body = (
                    f"<TP><Car><file>http://127.0.0.1:{server.server_port}/car.tga.bz2</file>"
                    f"<directory>mx5 mx52016</directory><type>car</type></Car>"
                    f"<Car><file>http://127.0.0.1:{server.server_port}/helmet.tga</file>"
                    f"<directory></directory><type>helmet</type></Car></TP>"
                ).encode("utf-8")
            elif parsed.path.endswith(".bz2"):
                body = bz2.compress(b"DIRECT_CAR")
            else:
                body = b"DIRECT_HELMET"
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


def test_direct_steam_session_trading_paints_lifecycle_and_cleanup(tmp_path):
    paint_dir = tmp_path / "paint"
    car_dir = paint_dir / "mx5 mx52016"
    car_dir.mkdir(parents=True)
    preserved = car_dir / "car_101.tga"
    preserved.write_bytes(b"EXISTING_LOCAL_PAINT")
    shm_path = tmp_path / "irsdk_mirror"
    ready = tmp_path / "game-ready"

    with _direct_mock_server() as base_url:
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
            name="iRacing Direct",
            app_id="266410",
            trading_paints=TradingPaintsConfig(
                enabled=True,
                clean_up_on_exit=True,
                preserve_existing_paints=True,
                paint_dir=str(paint_dir),
                shm_path=str(shm_path),
            ),
        )
        session = DirectSteamSession(
            Profile(profile.name, Command("steam")),
            trading_paints_service_factory=factory,
        )
        game_script = (
            "import pathlib, sys, time; "
            "pathlib.Path(sys.argv[1]).touch(); "
            "time.sleep(0.35)"
        )

        async def exercise():
            task = asyncio.create_task(
                session.run_steam_command(
                    [sys.executable, "-c", game_script, str(ready)],
                    dict(os.environ),
                    profile,
                )
            )
            async with asyncio.timeout(3):
                while not ready.exists():
                    await asyncio.sleep(0.01)
            image = _direct_build_image(1)
            shm_path.write_bytes(image)
            await asyncio.sleep(0.05)
            _direct_write_tick(image, 2)
            shm_path.write_bytes(image)
            async with asyncio.timeout(3):
                while not (paint_dir / "helmet_101.tga").is_file():
                    await asyncio.sleep(0.02)
            assert preserved.read_bytes() == b"EXISTING_LOCAL_PAINT"
            assert await asyncio.wait_for(task, 3) == 0

        asyncio.run(exercise())

    assert preserved.read_bytes() == b"EXISTING_LOCAL_PAINT"
    assert not (paint_dir / "helmet_101.tga").exists()
    assert any("SYNCED 1 PAINTS" in line for line in session.diagnostics)
    assert any("cleaned up" in line.lower() for line in session.diagnostics)


def test_direct_steam_session_trading_paints_keeps_paints_and_cleans_on_cancel(tmp_path):
    paint_dir = tmp_path / "paint"
    paint_dir.mkdir(parents=True)
    shm_path = tmp_path / "irsdk_mirror"

    with _direct_mock_server() as base_url:
        def factory(pdir, **kwargs):
            client = TradingPaintsClient(base_url=base_url, allow_http=True)
            return TradingPaintsService(
                pdir,
                poll_interval=0.02,
                disconnect_debounce_seconds=0.05,
                client=client,
                **kwargs,
            )

        # 1. clean_up_on_exit=False keeps paints
        profile_keep = SteamProfile(
            name="iRacing Keep",
            app_id="266410",
            trading_paints=TradingPaintsConfig(
                enabled=True,
                clean_up_on_exit=False,
                paint_dir=str(paint_dir),
                shm_path=str(shm_path),
            ),
        )
        session_keep = DirectSteamSession(
            Profile(profile_keep.name, Command("steam")),
            trading_paints_service_factory=factory,
        )

        async def run_keep():
            task = asyncio.create_task(
                session_keep.run_steam_command(
                    [sys.executable, "-c", "import time; time.sleep(0.3)"],
                    dict(os.environ),
                    profile_keep,
                )
            )
            await asyncio.sleep(0.05)
            image = _direct_build_image(1)
            shm_path.write_bytes(image)
            await asyncio.sleep(0.05)
            _direct_write_tick(image, 2)
            shm_path.write_bytes(image)
            async with asyncio.timeout(3):
                while not (paint_dir / "mx5 mx52016" / "car_101.tga").is_file():
                    await asyncio.sleep(0.02)
            assert await asyncio.wait_for(task, 3) == 0

        asyncio.run(run_keep())
        assert (paint_dir / "mx5 mx52016" / "car_101.tga").is_file()

        # 2. Cancellation guarantees cleanup when clean_up_on_exit=True
        shm_path.unlink()
        paint_file = paint_dir / "mx5 mx52016" / "car_101.tga"
        paint_file.unlink()
        profile_cancel = SteamProfile(
            name="iRacing Cancel",
            app_id="266410",
            trading_paints=TradingPaintsConfig(
                enabled=True,
                clean_up_on_exit=True,
                paint_dir=str(paint_dir),
                shm_path=str(shm_path),
            ),
        )
        session_cancel = DirectSteamSession(
            Profile(profile_cancel.name, Command("steam")),
            trading_paints_service_factory=factory,
        )

        async def run_cancel():
            task = asyncio.create_task(
                session_cancel.run_steam_command(
                    [sys.executable, "-c", "import time; time.sleep(10)"],
                    dict(os.environ),
                    profile_cancel,
                )
            )
            await asyncio.sleep(0.05)
            image = _direct_build_image(3)
            shm_path.write_bytes(image)
            await asyncio.sleep(0.05)
            _direct_write_tick(image, 4)
            shm_path.write_bytes(image)
            async with asyncio.timeout(3):
                while not paint_file.is_file():
                    await asyncio.sleep(0.02)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(run_cancel())
        assert not paint_file.exists()


def test_steam_bridge_direct_launch_starts_trading_paints_and_exits_cleanly(tmp_path):
    config = tmp_path / "config"
    paint_dir = tmp_path / "paint"
    paint_dir.mkdir()
    shm_path = tmp_path / "absent_irsdk_mirror"
    profile = SteamProfile(
        name="iRacing Direct Subprocess",
        app_id="266410",
        trading_paints=TradingPaintsConfig(
            enabled=True,
            paint_dir=str(paint_dir),
            shm_path=str(shm_path),
        ),
    )
    SteamProfileStore(config / "tuxgrid" / "steam-profile.json").save(profile)
    env = dict(
        os.environ,
        XDG_CONFIG_HOME=str(config),
        SteamAppId="266410",
        PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"),
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "tuxgrid.steam_bridge",
            "--socket",
            str(tmp_path / "runtime" / "bridge.sock"),
            "--",
            sys.executable,
            "-c",
            "import time; time.sleep(0.1); raise SystemExit(3)",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 3, result.stderr
    assert "Trading Paints started" in result.stderr


def test_direct_steam_session_acquires_and_releases_idle_inhibitor(tmp_path):
    events: list[str] = []

    class _FakeInhibitor:
        def __init__(self, *, reason: str = "") -> None:
            self.reason = reason
            self.active_backends = ("org.freedesktop.ScreenSaver",)
            self.last_error = None

        def acquire(self) -> bool:
            events.append(f"acquire:{self.reason}")
            return True

        def release(self) -> None:
            events.append("release")

    profile = SteamProfile(name="iRacing Direct", app_id="266410", inhibit_screensaver=True)
    session = DirectSteamSession(
        Profile(profile.name, Command("steam")),
        idle_inhibitor_factory=lambda **kw: _FakeInhibitor(**kw),
    )
    rc = asyncio.run(
        session.run_steam_command(
            [sys.executable, "-c", "import time; time.sleep(0.05)"],
            dict(os.environ),
            profile,
        )
    )
    assert rc == 0
    assert events == ["acquire:Simulator session active: iRacing Direct", "release"]
    assert any("Desktop idle/screensaver inhibition active" in d for d in session.diagnostics)

    # Disabled profile does not acquire
    events.clear()
    disabled_profile = SteamProfile(name="iRacing Off", app_id="266410", inhibit_screensaver=False)
    disabled_session = DirectSteamSession(
        Profile(disabled_profile.name, Command("steam")),
        idle_inhibitor_factory=lambda **kw: _FakeInhibitor(**kw),
    )
    rc2 = asyncio.run(
        disabled_session.run_steam_command(
            [sys.executable, "-c", "pass"],
            dict(os.environ),
            disabled_profile,
        )
    )
    assert rc2 == 0
    assert events == []


def test_direct_steam_session_wires_trading_paints_reload_callback(tmp_path):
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
            await asyncio.sleep(0.05)

    for mode in ("auto", "manual"):
        profile = SteamProfile(
            name=f"iRacing {mode}",
            app_id="266410",
            trading_paints=TradingPaintsConfig(
                enabled=True,
                paint_dir=str(paint_dir),
                shm_path=str(tmp_path / "absent_mirror"),
                reload_textures=mode,
            ),
        )
        session = DirectSteamSession(
            Profile(profile.name, Command("steam")),
            trading_paints_service_factory=_FakeService,
        )
        rc = asyncio.run(
            session.run_steam_command(
                [sys.executable, "-c", "import time; time.sleep(0.05)"],
                dict(os.environ),
                profile,
            )
        )
        assert rc == 0
        assert captured[-1]["reload_callback"] is not None
