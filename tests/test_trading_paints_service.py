from __future__ import annotations

import asyncio
import bz2
import http.server
import struct
import threading
import urllib.parse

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
from tuxgrid.trading_paints.service import TradingPaintsService, TradingPaintsStatus


def _cstr(value: str, length: int) -> bytes:
    return value.encode("latin-1", errors="replace")[: length - 1].ljust(length, b"\x00")


def _build_image(session_yaml: bytes, *, tick: int, session_info_update: int) -> bytearray:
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
        session_info_update,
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
        _cstr("SessionTime", 32),
        _cstr("SessionTime", 64),
        _cstr("s", 32),
    )
    image[session_info_offset : session_info_offset + session_info_len] = session_yaml
    for i in range(num_buf):
        struct.pack_into("<iii", image, HEADER_SIZE + i * 16, 0, buffers_offset + i * buf_len, 0)
    _write_tick(image, tick)
    return image


def _write_tick(image: bytearray, tick: int) -> None:
    newest_tick = tick + 1
    for i in range(3):
        buf_offset = struct.unpack_from("<i", image, HEADER_SIZE + i * 16 + 4)[0]
        slot_tick = newest_tick - i
        struct.pack_into("<iii", image, HEADER_SIZE + i * 16, slot_tick, buf_offset, slot_tick)
        struct.pack_into(VAR_TYPE_MAP[5], image, buf_offset, slot_tick / 60.0)
    struct.pack_into("<i", image, 40, newest_tick)
    struct.pack_into("<B", image, 44, (tick + 1) % 3)


def _session_yaml(session_id: int, track_name: str, drivers: list[tuple[int, int, str, str]]) -> bytes:
    lines = [
        "---",
        "WeekendInfo:",
        " Encoding: ISO_8859_1",
        f" TrackName: {track_name}",
        " SeriesID: 139",
        f" SessionID: {session_id}",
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
    return ("\n".join(lines) + "\n").encode("cp1252") + b"\x00" * 16


def test_trading_paints_service_end_to_end_lifecycle(tmp_path):
    paint_dir = tmp_path / "paint"
    existing_dir = paint_dir / "mx5 mx52016"
    existing_dir.mkdir(parents=True)
    preserved_file = existing_dir / "car_101.tga"
    preserved_file.write_bytes(b"LOCAL_PRESERVED_PAINT")

    shm_path = tmp_path / "irsdk_mirror"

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
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path.endswith(".bz2"):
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
        statuses: list[TradingPaintsStatus] = []
        diagnostics: list[str] = []
        reloads: list[tuple] = []

        client = TradingPaintsClient(
            base_url=f"http://127.0.0.1:{server.server_port}",
            allow_http=True,
        )
        service = TradingPaintsService(
            paint_dir,
            shm_path=shm_path,
            clean_up_on_exit=True,
            preserve_existing_paints=True,
            poll_interval=0.05,
            disconnect_debounce_seconds=0.05,
            client=client,
            on_status=statuses.append,
            on_diagnostic=diagnostics.append,
            reload_callback=lambda paths: reloads.append(paths),
        )

        async def scenario():
            # 1. Start polling while mirror file is absent -> waiting_for_irsdk
            assert (await service.poll_once()).kind == "idle"

            # 2. Write session 1 and advance tick -> arms then syncs (preserving 101 car)
            yaml1 = _session_yaml(0, "tsukuba 2kfull", [(0, 101, "003", "mx5 mx52016")])
            image = _build_image(yaml1, tick=1, session_info_update=1)
            shm_path.write_bytes(image)
            assert (await service.poll_once()).kind == "idle"  # arming

            _write_tick(image, tick=2)
            shm_path.write_bytes(image)
            ev_start = await service.poll_once()
            assert ev_start.kind == "session_started"
            assert preserved_file.read_bytes() == b"LOCAL_PRESERVED_PAINT"
            assert (paint_dir / "helmet_101.tga").read_bytes() == b"RAW:/assets/helmet_101.tga"
            assert len(reloads) == 1

            # 3. Mid-session joiner 102 -> incremental download
            yaml2 = _session_yaml(
                0,
                "tsukuba 2kfull",
                [(0, 101, "003", "mx5 mx52016"), (1, 102, "12", "mx5 mx52016")],
            )
            image = _build_image(yaml2, tick=3, session_info_update=2)
            shm_path.write_bytes(image)
            ev_add = await service.poll_once()
            assert ev_add.kind == "drivers_added"
            assert (existing_dir / "car_102.tga").read_bytes() == b"BZ2:/assets/102.tga.bz2"
            assert (paint_dir / "helmet_102.tga").read_bytes() == b"RAW:/assets/helmet_102.tga"
            assert len(reloads) == 2

            # 4. Run loop briefly, then disconnect and let debounce clean up owned paints
            shm_path.write_bytes(bytearray(len(image)))
            run_task = asyncio.create_task(service.run())
            await asyncio.sleep(0.18)
            service.stop()
            await run_task

        asyncio.run(scenario())

        assert preserved_file.read_bytes() == b"LOCAL_PRESERVED_PAINT"
        assert not (existing_dir / "car_102.tga").exists()
        assert not (paint_dir / "helmet_101.tga").exists()
        assert not (paint_dir / "helmet_102.tga").exists()
        assert any(s.state == "waiting_for_irsdk" for s in statuses)
        assert any(s.state == "synced" for s in statuses)
        assert any(s.state == "cleaned_up" for s in statuses)
        assert all(s.message.isascii() for s in statuses)
        assert diagnostics
    finally:
        server.shutdown()
        server.server_close()


def test_trading_paints_service_cleans_up_on_cancellation(tmp_path):
    paint_dir = tmp_path / "paint"
    paint_dir.mkdir()
    shm_path = tmp_path / "irsdk_mirror"

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/fetch_user.php":
                body = (
                    f"<TP><Car><file>http://127.0.0.1:{server.server_port}/c.tga</file>"
                    f"<directory>mx5 mx52016</directory><type>car</type></Car></TP>"
                ).encode("utf-8")
            else:
                body = b"CAR-DATA"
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
        client = TradingPaintsClient(
            base_url=f"http://127.0.0.1:{server.server_port}", allow_http=True
        )
        service = TradingPaintsService(
            paint_dir, shm_path=shm_path, poll_interval=0.05, client=client
        )

        async def run_and_cancel():
            yaml1 = _session_yaml(5, "spa", [(0, 101, "64", "mx5 mx52016")])
            image = _build_image(yaml1, tick=1, session_info_update=1)
            shm_path.write_bytes(image)
            await service.poll_once()
            _write_tick(image, tick=2)
            shm_path.write_bytes(image)
            await service.poll_once()
            assert (paint_dir / "mx5 mx52016" / "car_101.tga").is_file()

            task = asyncio.create_task(service.run())
            await asyncio.sleep(0.05)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        asyncio.run(run_and_cancel())
        assert not (paint_dir / "mx5 mx52016" / "car_101.tga").exists()
    finally:
        server.shutdown()
        server.server_close()


def test_trading_paints_service_rejects_path_traversal_and_continues(tmp_path):
    paint_dir = tmp_path / "paint"
    paint_dir.mkdir()
    outside_target = tmp_path / "escape" / "car_101.tga"
    shm_path = tmp_path / "irsdk_mirror"

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/fetch_user.php":
                body = (
                    f"<TP>"
                    f"<Car><file>http://127.0.0.1:{server.server_port}/bad.tga</file>"
                    f"<directory>../escape</directory><type>car</type></Car>"
                    f"<Car><file>http://127.0.0.1:{server.server_port}/good.tga</file>"
                    f"<directory>mx5 mx52016</directory><type>car</type></Car>"
                    f"</TP>"
                ).encode("utf-8")
            else:
                body = b"PAINT-DATA"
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
        diagnostics: list[str] = []
        client = TradingPaintsClient(
            base_url=f"http://127.0.0.1:{server.server_port}", allow_http=True
        )
        service = TradingPaintsService(
            paint_dir,
            shm_path=shm_path,
            poll_interval=0.05,
            client=client,
            on_diagnostic=diagnostics.append,
        )

        # client.filter_individual_assets matches CarPath == directory, so drive a team session
        # where fetch.php returns assets directly with directory from XML.
        async def scenario():
            lines = [
                "---",
                "WeekendInfo:",
                " Encoding: ISO_8859_1",
                " TrackName: spa",
                " SeriesID: 139",
                " SessionID: 10",
                " SubSessionID: 20",
                " LeagueID: 0",
                " TeamRacing: 1",
                "DriverInfo:",
                " DriverCarIdx: 0",
                " DriverUserID: 101",
                " Drivers:",
                " - CarIdx: 0",
                "   UserName: User 101",
                "   UserID: 101",
                "   TeamID: 0",
                '   CarNumber: "003"',
                "   CarPath: mx5 mx52016",
                "   CarIsPaceCar: 0",
            ]
            yaml_bytes = ("\n".join(lines) + "\n").encode("cp1252") + b"\x00" * 16
            image = _build_image(yaml_bytes, tick=1, session_info_update=1)
            shm_path.write_bytes(image)
            assert (await service.poll_once()).kind == "idle"
            _write_tick(image, tick=2)
            shm_path.write_bytes(image)

            # Serve POST /fetch.php with both traversal and valid asset
            ev = await service.poll_once()
            assert ev.kind == "session_started"

        # Add do_POST handler dynamically before running
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            body = (
                f"<TP>"
                f"<Car><file>http://127.0.0.1:{server.server_port}/bad.tga</file>"
                f"<directory>../escape</directory><type>car</type><userid>101</userid><teamid>0</teamid></Car>"
                f"<Car><file>http://127.0.0.1:{server.server_port}/good.tga</file>"
                f"<directory>mx5 mx52016</directory><type>car</type><userid>101</userid><teamid>0</teamid></Car>"
                f"</TP>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        Handler.do_POST = do_POST  # type: ignore[attr-defined]
        asyncio.run(scenario())

        assert not outside_target.exists()
        assert not (tmp_path / "escape").exists()
        assert service.last_status is not None
        assert service.last_status.error_count >= 1
        assert any("path rejected" in msg for msg in diagnostics)
        valid_paint = paint_dir / "mx5 mx52016" / "car_101.tga"
        assert valid_paint.read_bytes() == b"PAINT-DATA"
        assert service.paint_manager.cleanup() == 1
        assert not valid_paint.exists()
    finally:
        server.shutdown()
        server.server_close()


def test_trading_paints_service_session_change_cleanup_and_keep_on_exit(tmp_path):
    paint_dir = tmp_path / "paint"
    car_dir = paint_dir / "mx5 mx52016"
    car_dir.mkdir(parents=True)
    preserved = car_dir / "car_999.tga"
    preserved.write_bytes(b"KEEP_ME")
    shm_path = tmp_path / "irsdk_mirror"

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/fetch_user.php":
                uid = urllib.parse.parse_qs(parsed.query)["user"][0]
                body = (
                    f"<TP><Car><file>http://127.0.0.1:{server.server_port}/p/{uid}.tga</file>"
                    f"<directory>mx5 mx52016</directory><type>car</type></Car></TP>"
                ).encode("utf-8")
            else:
                body = f"DATA:{parsed.path}".encode("utf-8")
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
        client = TradingPaintsClient(
            base_url=f"http://127.0.0.1:{server.server_port}", allow_http=True
        )
        service = TradingPaintsService(
            paint_dir,
            shm_path=shm_path,
            clean_up_on_exit=True,
            preserve_existing_paints=True,
            poll_interval=0.05,
            client=client,
        )

        async def test_session_change():
            yaml1 = _session_yaml(1, "tsukuba", [(0, 101, "003", "mx5 mx52016")])
            img1 = _build_image(yaml1, tick=1, session_info_update=1)
            shm_path.write_bytes(img1)
            await service.poll_once()
            _write_tick(img1, tick=2)
            shm_path.write_bytes(img1)
            assert (await service.poll_once()).kind == "session_started"
            assert (car_dir / "car_101.tga").is_file()

            yaml2 = _session_yaml(2, "spa", [(0, 202, "07", "mx5 mx52016")])
            img2 = _build_image(yaml2, tick=3, session_info_update=2)
            shm_path.write_bytes(img2)
            ev2 = await service.poll_once()
            assert ev2.kind == "session_changed"
            assert not (car_dir / "car_101.tga").exists()
            assert (car_dir / "car_202.tga").is_file()
            assert preserved.read_bytes() == b"KEEP_ME"

        asyncio.run(test_session_change())

        # Now verify clean_up_on_exit=False retains paints after session_ended and run() exit
        paint_dir_keep = tmp_path / "paint_keep"
        paint_dir_keep.mkdir()
        shm_keep = tmp_path / "irsdk_mirror_keep"
        service_keep = TradingPaintsService(
            paint_dir_keep,
            shm_path=shm_keep,
            clean_up_on_exit=False,
            poll_interval=0.02,
            disconnect_debounce_seconds=0.05,
            client=client,
        )

        async def test_keep_on_exit():
            yaml1 = _session_yaml(10, "monza", [(0, 303, "12", "mx5 mx52016")])
            img = _build_image(yaml1, tick=1, session_info_update=1)
            shm_keep.write_bytes(img)
            await service_keep.poll_once()
            _write_tick(img, tick=2)
            shm_keep.write_bytes(img)
            assert (await service_keep.poll_once()).kind == "session_started"
            assert (paint_dir_keep / "mx5 mx52016" / "car_303.tga").is_file()

            shm_keep.write_bytes(bytearray(len(img)))
            task = asyncio.create_task(service_keep.run())
            await asyncio.sleep(0.12)
            service_keep.stop()
            await task

        asyncio.run(test_keep_on_exit())
        assert (paint_dir_keep / "mx5 mx52016" / "car_303.tga").read_bytes() == b"DATA:/p/303.tga"
    finally:
        server.shutdown()
        server.server_close()


def test_trading_paints_service_defers_reload_until_ok_to_reload_textures(tmp_path):
    from tuxgrid.trading_paints.watcher import DriverEntry, SessionSnapshot, WatchEvent

    paint_dir = tmp_path / "paint"
    paint_dir.mkdir()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/fetch_user.php":
                body = (
                    f"<TP><Car><file>http://127.0.0.1:{server.server_port}/car.tga</file>"
                    f"<directory>mx5 mx52016</directory><type>car</type></Car></TP>"
                ).encode("utf-8")
            else:
                body = b"CAR-TGA-BYTES"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    class _GateWatcher:
        def __init__(self) -> None:
            self.active_session = None
            self.ok_to_reload_textures: bool | None = False
            self.events: list[WatchEvent] = []

        def poll(self) -> WatchEvent:
            ev = self.events.pop(0)
            if ev.kind in ("session_started", "session_changed") and ev.snapshot is not None:
                self.active_session = ev.snapshot.session_key
            elif ev.kind == "session_ended":
                self.active_session = None
            return ev

        def close(self) -> None:
            self.active_session = None

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        driver = DriverEntry(
            car_idx=0,
            user_id=101,
            team_id=0,
            car_number="003",
            car_path="mx5 mx52016",
        )
        snap = SessionSnapshot(
            session_id=1,
            sub_session_id=2,
            track_name="tsukuba",
            series_id=0,
            league_id=0,
            team_racing=False,
            driver_user_id=101,
            session_info_update=1,
            drivers=(driver,),
        )
        watcher = _GateWatcher()
        watcher.events = [
            WatchEvent("session_started", snap, new_drivers=(driver,)),
            WatchEvent("idle", snap),
            WatchEvent("idle", snap),
            WatchEvent("session_ended", None, previous_session_key=snap.session_key),
        ]
        reloads: list[tuple] = []
        diagnostics: list[str] = []
        client = TradingPaintsClient(
            base_url=f"http://127.0.0.1:{server.server_port}", allow_http=True
        )
        service = TradingPaintsService(
            paint_dir,
            client=client,
            watcher=watcher,  # type: ignore[arg-type]
            on_diagnostic=diagnostics.append,
            reload_callback=lambda paths: reloads.append(paths),
        )

        async def scenario():
            # 1. session_started writes paint while OkToReloadTextures=False -> deferred
            await service.poll_once()
            assert (paint_dir / "mx5 mx52016" / "car_101.tga").is_file()
            assert reloads == []

            # 2. Still False on next idle poll -> remains deferred (diagnostic logged once)
            await service.poll_once()
            assert reloads == []
            assert sum("OkToReloadTextures" in d for d in diagnostics) == 1

            # 3. Turns True on subsequent idle poll -> flushes deferred reload
            watcher.ok_to_reload_textures = True
            await service.poll_once()
            assert len(reloads) == 1
            assert reloads[0] == (paint_dir / "mx5 mx52016" / "car_101.tga",)

            await service.poll_once()  # session_ended

        asyncio.run(scenario())
    finally:
        server.shutdown()
        server.server_close()
