from __future__ import annotations

import asyncio
import bz2
import http.server
import os
from pathlib import Path
import struct
import threading
import time
import urllib.parse
import uuid

from tuxgrid.trading_paints.client import TradingPaintsClient
from tuxgrid.trading_paints.irsdk.irsdk_data import (
    MEMMAP_FILE_SIZE,
    STATUS_CONNECTED,
    VAR_TYPE_MAP,
)
from tuxgrid.trading_paints.irsdk.irsdk_mmap import (
    DISK_SUBHEADER_FMT,
    DISK_SUBHEADER_OFFSET,
    DISK_SUBHEADER_SIZE,
    HEADER_FMT,
    HEADER_SIZE,
    IBTReader,
    VARHEADER_FMT,
    VARHEADER_SIZE,
    VAR_BUFFER_FMT,
)
from tuxgrid.trading_paints.service import TradingPaintsService, TradingPaintsStatus

_STATUS_OFFSET = 4
_SESSION_INFO_UPDATE_OFFSET = 12
_SESSION_INFO_LEN_OFFSET = 16
_CUR_BUF_TICK_OFFSET = 40
_CUR_BUF_OFFSET = 44
_RING_SLOTS = 3
_MAX_YAML_RESERVE = 64 * 1024


def _align16(value: int) -> int:
    return (value + 15) & ~15


def _cstr(value: str, length: int) -> bytes:
    return value.encode("latin-1", errors="replace")[: length - 1].ljust(length, b"\x00")


def _sample_yaml(
    *,
    session_id: int,
    sub_session_id: int,
    track_name: str,
    series_id: int = 139,
    league_id: int = 0,
    team_racing: int = 0,
    driver_user_id: int = 540207,
    driver_car_idx: int = 11,
    drivers: list[tuple[int, int, int, str, str, int, str]],
) -> bytes:
    lines = [
        "---",
        "WeekendInfo:",
        " Encoding: ISO_8859_1",
        f" TrackName: {track_name}",
        f" SeriesID: {series_id}",
        f" SessionID: {session_id}",
        f" SubSessionID: {sub_session_id}",
        f" LeagueID: {league_id}",
        f" TeamRacing: {team_racing}",
        "DriverInfo:",
        f" DriverCarIdx: {driver_car_idx}",
        f" DriverUserID: {driver_user_id}",
        " Drivers:",
    ]
    for car_idx, uid, tid, num, car_path, pace, user_name in drivers:
        lines.extend(
            [
                f" - CarIdx: {car_idx}",
                f"   UserName: {user_name}",
                f"   UserID: {uid}",
                f"   TeamID: {tid}",
                f'   CarNumber: "{num}"',
                f"   CarPath: {car_path}",
                f"   CarIsPaceCar: {pace}",
            ]
        )
    return ("\n".join(lines) + "\n").encode("cp1252") + b"\x00" * 16


def _build_ibt_bytes(
    session_yaml: bytes,
    *,
    num_records: int = 8,
    session_info_update: int = 1,
    tick_rate: int = 60,
) -> bytes:
    """Construct a valid minimal ``.ibt`` telemetry file readable by ``IBTReader``."""
    num_vars = 1
    buf_len = 16
    var_header_offset = DISK_SUBHEADER_OFFSET + DISK_SUBHEADER_SIZE
    session_info_offset = var_header_offset + num_vars * VARHEADER_SIZE
    session_info_len = len(session_yaml)
    stream_offset = _align16(session_info_offset + session_info_len)

    total_size = stream_offset + num_records * buf_len
    blob = bytearray(total_size)

    struct.pack_into(
        HEADER_FMT,
        blob,
        0,
        2,
        STATUS_CONNECTED,
        tick_rate,
        session_info_update,
        session_info_len,
        session_info_offset,
        num_vars,
        var_header_offset,
        1,
        buf_len,
        0,
        0,
    )
    struct.pack_into(VAR_BUFFER_FMT, blob, HEADER_SIZE, 0, stream_offset, 0)
    struct.pack_into(
        DISK_SUBHEADER_FMT,
        blob,
        DISK_SUBHEADER_OFFSET,
        0,
        0.0,
        num_records / float(tick_rate),
        0,
        num_records,
    )
    struct.pack_into(
        VARHEADER_FMT,
        blob,
        var_header_offset,
        5,  # irsdk_double
        0,
        1,
        0,
        _cstr("SessionTime", 32),
        _cstr("SessionTime", 64),
        _cstr("s", 32),
    )
    blob[session_info_offset : session_info_offset + session_info_len] = session_yaml

    for idx in range(num_records):
        rec_offset = stream_offset + idx * buf_len
        struct.pack_into(VAR_TYPE_MAP[5], blob, rec_offset, idx / float(tick_rate))
    return bytes(blob)


def _private_mirror_path(tmp_path: Path) -> Path:
    shm_dir = Path("/dev/shm")
    if shm_dir.is_dir() and os.access(shm_dir, os.W_OK | os.X_OK):
        return shm_dir / f"tuxgrid_test_{os.getpid()}_{uuid.uuid4().hex[:8]}_irsdk_mirror"
    return tmp_path / "irsdk_mirror"


class _IBTShmReplayer:
    """Clean-room .ibt-to-SHM replayer driving ``MMapControl`` in tests."""

    def __init__(self, ibt_path: Path, mirror_path: Path) -> None:
        self._mirror_path = mirror_path
        self._lock = threading.Lock()
        self._tick = 0
        self._record_index = 0
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        raw_ibt = ibt_path.read_bytes()
        with IBTReader(ibt_path) as reader:
            hdr = reader.header
            self._buf_len = hdr.buf_len
            self._num_vars = hdr.num_vars
            self._tick_rate = hdr.tick_rate
            self._record_count = reader.record_count
            self._stream_offset = hdr.var_buf[0].buf_offset

            self._var_header_offset = DISK_SUBHEADER_OFFSET + DISK_SUBHEADER_SIZE
            self._session_info_offset = self._var_header_offset + self._num_vars * VARHEADER_SIZE
            yaml_capacity = max(hdr.session_info_len, _MAX_YAML_RESERVE)
            self._buffers_offset = _align16(self._session_info_offset + yaml_capacity)
            if self._buffers_offset + _RING_SLOTS * self._buf_len > MEMMAP_FILE_SIZE:
                raise ValueError("replayed image exceeds MEMMAP_FILE_SIZE")

            self._records = [
                raw_ibt[
                    self._stream_offset + i * self._buf_len : self._stream_offset
                    + (i + 1) * self._buf_len
                ]
                for i in range(self._record_count)
            ]

            image = bytearray(MEMMAP_FILE_SIZE)
            vh_bytes = self._num_vars * VARHEADER_SIZE
            image[self._var_header_offset : self._var_header_offset + vh_bytes] = raw_ibt[
                hdr.var_header_offset : hdr.var_header_offset + vh_bytes
            ]
            yaml_raw = reader.session_info_raw()
            image[self._session_info_offset : self._session_info_offset + len(yaml_raw)] = yaml_raw

            struct.pack_into(
                HEADER_FMT,
                image,
                0,
                hdr.version,
                STATUS_CONNECTED,
                hdr.tick_rate,
                hdr.session_info_update,
                len(yaml_raw),
                self._session_info_offset,
                hdr.num_vars,
                self._var_header_offset,
                _RING_SLOTS,
                self._buf_len,
                0,
                0,
            )
            for slot in range(_RING_SLOTS):
                struct.pack_into(
                    VAR_BUFFER_FMT,
                    image,
                    HEADER_SIZE + slot * 16,
                    0,
                    self._buffers_offset + slot * self._buf_len,
                    0,
                )
            self._image = image

    @property
    def mirror_path(self) -> Path:
        return self._mirror_path

    def _flush_image(self) -> None:
        if not self._mirror_path.exists():
            fd = os.open(self._mirror_path, os.O_CREAT | os.O_RDWR, 0o644)
            try:
                os.ftruncate(fd, MEMMAP_FILE_SIZE)
            finally:
                os.close(fd)
        with open(self._mirror_path, "r+b") as fh:
            fh.seek(0)
            fh.write(self._image)

    def _advance_frame_locked(self) -> None:
        self._tick += 1
        slot = (self._tick - 1) % _RING_SLOTS
        offset = self._buffers_offset + slot * self._buf_len
        rec = self._records[self._record_index % len(self._records)]
        self._record_index += 1
        self._image[offset : offset + self._buf_len] = rec
        struct.pack_into(
            VAR_BUFFER_FMT, self._image, HEADER_SIZE + slot * 16, self._tick, offset, self._tick
        )
        struct.pack_into("<i", self._image, _CUR_BUF_TICK_OFFSET, self._tick)
        struct.pack_into("<B", self._image, _CUR_BUF_OFFSET, (slot + 1) % _RING_SLOTS)

    def write_static(self, *, frames: int = 2) -> None:
        """Write an initial mirror snapshot with fixed tick(s) to simulate a stale file."""
        with self._lock:
            for _ in range(frames):
                self._advance_frame_locked()
            self._flush_image()

    def publish_next(self) -> None:
        with self._lock:
            self._advance_frame_locked()
            self._flush_image()

    def update_session_yaml(self, new_yaml: bytes, session_info_update: int) -> None:
        max_len = self._buffers_offset - self._session_info_offset
        if len(new_yaml) > max_len:
            raise ValueError("updated YAML exceeds reserved capacity")
        with self._lock:
            self._image[
                self._session_info_offset : self._session_info_offset + max_len
            ] = b"\x00" * max_len
            self._image[
                self._session_info_offset : self._session_info_offset + len(new_yaml)
            ] = new_yaml
            struct.pack_into("<i", self._image, _SESSION_INFO_UPDATE_OFFSET, session_info_update)
            struct.pack_into("<i", self._image, _SESSION_INFO_LEN_OFFSET, len(new_yaml))
            self._advance_frame_locked()
            self._flush_image()

    def start(self, interval: float = 0.015) -> None:
        if self._thread is not None:
            return
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                self.publish_next()
                self._stop_event.wait(interval)

        self._thread = threading.Thread(target=_loop, daemon=True)
        self._thread.start()

    def disconnect(self, *, unlink: bool = False) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        with self._lock:
            status = struct.unpack_from("<i", self._image, _STATUS_OFFSET)[0]
            struct.pack_into("<i", self._image, _STATUS_OFFSET, status & ~STATUS_CONNECTED)
            if unlink:
                self._mirror_path.unlink(missing_ok=True)
            elif self._mirror_path.exists():
                self._flush_image()

    def close(self) -> None:
        self.disconnect(unlink=True)


async def _wait_until(predicate, *, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("Timed out waiting for expected replay condition")


def test_ibt_replay_individual_test_drive_end_to_end(tmp_path):
    ibt_path = tmp_path / "test_drive.ibt"
    initial_yaml = _sample_yaml(
        session_id=0,
        sub_session_id=0,
        track_name="brandshatch grandprix",
        team_racing=0,
        driver_user_id=540207,
        driver_car_idx=11,
        drivers=[
            (0, -1, 0, "0", "safety pc", 1, "Pace Car"),
            (1, 0, 0, "1", "mx5 mx52016", 0, "Invalid User"),
            (11, 540207, 0, "003", "mx5 mx52016", 0, "Pablo López"),
        ],
    )
    ibt_bytes = _build_ibt_bytes(initial_yaml, num_records=8, session_info_update=1)
    ibt_path.write_bytes(ibt_bytes)

    with IBTReader(ibt_path) as reader:
        assert reader.record_count == 8
        assert reader.session_info_raw() == initial_yaml

    paint_dir = tmp_path / "paint"
    mx5_dir = paint_dir / "mx5 mx52016"
    mx5_dir.mkdir(parents=True)
    preserved_car = mx5_dir / "car_540207.tga"
    preserved_car.write_bytes(b"USER_LOCAL_MX5")

    mirror_path = _private_mirror_path(tmp_path)
    replayer = _IBTShmReplayer(ibt_path, mirror_path)

    requests: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            requests.append(self.path)
            if parsed.path == "/fetch_user.php":
                uid = urllib.parse.parse_qs(parsed.query)["user"][0]
                if uid == "540207":
                    body = (
                        f"<TP>"
                        f"<Car><file>http://127.0.0.1:{server.server_port}/assets/car_540207.tga.bz2</file>"
                        f"<directory>mx5 mx52016</directory><type>car</type></Car>"
                        f"<Car><file>http://127.0.0.1:{server.server_port}/assets/spec_540207.mip.bz2</file>"
                        f"<directory>mx5 mx52016</directory><type>car_spec</type></Car>"
                        f"<Car><file>http://127.0.0.1:{server.server_port}/assets/helmet_540207.tga</file>"
                        f"<directory></directory><type>helmet</type></Car>"
                        f"</TP>"
                    ).encode("utf-8")
                else:
                    body = (
                        f"<TP>"
                        f"<Car><file>http://127.0.0.1:{server.server_port}/assets/car_{uid}.tga.bz2</file>"
                        f"<directory>mx5 mx52016</directory><type>car</type></Car>"
                        f"<Car><file>http://127.0.0.1:{server.server_port}/assets/helmet_{uid}.tga</file>"
                        f"<directory></directory><type>helmet</type></Car>"
                        f"</TP>"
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
    http_thread = threading.Thread(target=server.serve_forever, daemon=True)
    http_thread.start()

    try:
        reloads: list[tuple[Path, ...]] = []
        statuses: list[TradingPaintsStatus] = []
        client = TradingPaintsClient(
            base_url=f"http://127.0.0.1:{server.server_port}",
            allow_http=True,
        )
        service = TradingPaintsService(
            paint_dir,
            shm_path=mirror_path,
            clean_up_on_exit=True,
            preserve_existing_paints=True,
            poll_interval=0.02,
            disconnect_debounce_seconds=0.08,
            client=client,
            on_status=statuses.append,
            reload_callback=lambda paths: reloads.append(paths),
        )

        async def scenario():
            # 1. Write stale static mirror from .ibt -> service must stay armed/idle with 0 HTTP hits
            replayer.write_static(frames=2)
            task = asyncio.create_task(service.run())
            try:
                await asyncio.sleep(0.12)
                assert requests == []
                assert service.last_status is not None
                assert service.last_status.state == "waiting_for_irsdk"

                # 2. Start live .ibt replay -> syncs 540207 spec+helmet while preserving local car_540207.tga
                replayer.start(interval=0.015)
                await _wait_until(
                    lambda: (mx5_dir / "car_spec_540207.mip").is_file()
                    and (paint_dir / "helmet_540207.tga").is_file()
                )
                assert preserved_car.read_bytes() == b"USER_LOCAL_MX5"
                assert (
                    mx5_dir / "car_spec_540207.mip"
                ).read_bytes() == b"BZ2:/assets/spec_540207.mip.bz2"
                assert (
                    paint_dir / "helmet_540207.tga"
                ).read_bytes() == b"RAW:/assets/helmet_540207.tga"
                assert len(reloads) == 1

                # 3. Mid-session joiner in Test Drive (SessionID=0, SubSessionID=0)
                joiner_yaml = _sample_yaml(
                    session_id=0,
                    sub_session_id=0,
                    track_name="brandshatch grandprix",
                    team_racing=0,
                    driver_user_id=540207,
                    driver_car_idx=11,
                    drivers=[
                        (0, -1, 0, "0", "safety pc", 1, "Pace Car"),
                        (11, 540207, 0, "003", "mx5 mx52016", 0, "Pablo López"),
                        (12, 416787, 0, "07", "mx5 mx52016", 0, "Late Joiner"),
                    ],
                )
                replayer.update_session_yaml(joiner_yaml, session_info_update=2)
                await _wait_until(
                    lambda: (mx5_dir / "car_416787.tga").is_file()
                    and (paint_dir / "helmet_416787.tga").is_file()
                )
                assert (
                    mx5_dir / "car_416787.tga"
                ).read_bytes() == b"BZ2:/assets/car_416787.tga.bz2"
                assert len(reloads) == 2

                # 4. Disconnect and unlink private mirror -> debounce cleans up owned paints
                replayer.disconnect(unlink=True)
                await _wait_until(
                    lambda: not (mx5_dir / "car_spec_540207.mip").exists()
                    and not (mx5_dir / "car_416787.tga").exists()
                    and not (paint_dir / "helmet_540207.tga").exists()
                    and not (paint_dir / "helmet_416787.tga").exists()
                )
                assert preserved_car.read_bytes() == b"USER_LOCAL_MX5"
            finally:
                service.stop()
                await task

        asyncio.run(scenario())
        assert not mirror_path.exists()
        assert any(s.state == "cleaned_up" for s in statuses)
    finally:
        replayer.close()
        server.shutdown()
        server.server_close()


def test_ibt_replay_team_session_end_to_end(tmp_path):
    ibt_path = tmp_path / "team_session.ibt"
    team_yaml = _sample_yaml(
        session_id=8001,
        sub_session_id=9002,
        track_name="spa up",
        series_id=444,
        league_id=12,
        team_racing=1,
        driver_user_id=540207,
        driver_car_idx=11,
        drivers=[
            (11, 540207, 77, "003", "mx5 mx52016", 0, "Team Driver"),
        ],
    )
    ibt_path.write_bytes(_build_ibt_bytes(team_yaml, num_records=8, session_info_update=1))

    paint_dir = tmp_path / "paint"
    paint_dir.mkdir(parents=True)
    mirror_path = _private_mirror_path(tmp_path)
    replayer = _IBTShmReplayer(ibt_path, mirror_path)
    posted_forms: list[dict[str, list[str]]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            posted_forms.append(urllib.parse.parse_qs(raw))
            body = (
                f"<TP>"
                f"<Car><file>http://127.0.0.1:{server.server_port}/a/car.tga.bz2</file>"
                f"<directory>mx5 mx52016</directory><type>car</type><userid>540207</userid><teamid>77</teamid></Car>"
                f"<Car><file>http://127.0.0.1:{server.server_port}/a/decal.tga</file>"
                f"<directory>mx5 mx52016</directory><type>car_decal</type><userid>540207</userid><teamid>77</teamid></Car>"
                f"<Car><file>http://127.0.0.1:{server.server_port}/a/num.tga.bz2</file>"
                f"<directory>mx5 mx52016</directory><type>car_num</type><userid>540207</userid><teamid>77</teamid></Car>"
                f"<Car><file>http://127.0.0.1:{server.server_port}/a/spec.mip.bz2</file>"
                f"<directory>mx5 mx52016</directory><type>car_spec</type><userid>540207</userid><teamid>77</teamid></Car>"
                f"<Car><file>http://127.0.0.1:{server.server_port}/a/suit.tga</file>"
                f"<directory></directory><type>suit</type><userid>540207</userid><teamid>77</teamid></Car>"
                f"<Car><file>http://127.0.0.1:{server.server_port}/a/helmet.tga.bz2</file>"
                f"<directory></directory><type>helmet</type><userid>540207</userid><teamid>77</teamid></Car>"
                f"</TP>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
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
    http_thread = threading.Thread(target=server.serve_forever, daemon=True)
    http_thread.start()

    try:
        client = TradingPaintsClient(
            base_url=f"http://127.0.0.1:{server.server_port}",
            allow_http=True,
        )
        service = TradingPaintsService(
            paint_dir,
            shm_path=mirror_path,
            clean_up_on_exit=True,
            preserve_existing_paints=True,
            poll_interval=0.02,
            disconnect_debounce_seconds=0.08,
            client=client,
        )

        expected_files = [
            paint_dir / "mx5 mx52016" / "car_team_77.tga",
            paint_dir / "mx5 mx52016" / "decal_team_77.tga",
            paint_dir / "mx5 mx52016" / "car_num_team_77.tga",
            paint_dir / "mx5 mx52016" / "car_spec_team_77.mip",
            paint_dir / "suit_team_77.tga",
            paint_dir / "helmet_540207.tga",
        ]

        async def scenario():
            task = asyncio.create_task(service.run())
            try:
                replayer.start(interval=0.015)
                await _wait_until(lambda: all(p.is_file() for p in expected_files))
                assert posted_forms == [
                    {
                        "list": ["540207=mx5 mx52016=77=003"],
                        "series": ["444"],
                        "league": ["12"],
                        "team": ["1"],
                        "user": ["540207"],
                    }
                ]
                assert (
                    paint_dir / "mx5 mx52016" / "car_team_77.tga"
                ).read_bytes() == b"BZ2:/a/car.tga.bz2"
                assert (
                    paint_dir / "mx5 mx52016" / "decal_team_77.tga"
                ).read_bytes() == b"RAW:/a/decal.tga"
                assert (
                    paint_dir / "mx5 mx52016" / "car_num_team_77.tga"
                ).read_bytes() == b"BZ2:/a/num.tga.bz2"
                assert (
                    paint_dir / "mx5 mx52016" / "car_spec_team_77.mip"
                ).read_bytes() == b"BZ2:/a/spec.mip.bz2"
                assert (paint_dir / "suit_team_77.tga").read_bytes() == b"RAW:/a/suit.tga"
                assert (paint_dir / "helmet_540207.tga").read_bytes() == b"BZ2:/a/helmet.tga.bz2"
            finally:
                service.stop()
                await task

        asyncio.run(scenario())
        assert all(not p.exists() for p in expected_files)
        replayer.close()
        assert not mirror_path.exists()
    finally:
        replayer.close()
        server.shutdown()
        server.server_close()
