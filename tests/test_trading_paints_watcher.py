from __future__ import annotations

from pathlib import Path
import struct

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
from tuxgrid.trading_paints.watcher import IRSDKSessionWatcher


def _cstr(value: str, length: int) -> bytes:
    return value.encode("latin-1", errors="replace")[: length - 1].ljust(length, b"\x00")


def _build_irsdk_image(
    session_yaml: bytes,
    *,
    tick: int = 1,
    connected: bool = True,
    session_info_update: int = 1,
) -> bytearray:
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
        STATUS_CONNECTED if connected else 0,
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
        struct.pack_into(
            "<iii",
            image,
            HEADER_SIZE + i * 16,
            0,
            buffers_offset + i * buf_len,
            0,
        )
    _write_tick(image, tick)
    return image


def _write_tick(image: bytearray, tick: int) -> None:
    num_buf = 3
    newest_tick = tick + 1
    for i in range(num_buf):
        buf_offset = struct.unpack_from("<i", image, HEADER_SIZE + i * 16 + 4)[0]
        slot_tick = newest_tick - i
        struct.pack_into(
            "<iii", image, HEADER_SIZE + i * 16, slot_tick, buf_offset, slot_tick
        )
        struct.pack_into(VAR_TYPE_MAP[5], image, buf_offset, slot_tick / 60.0)
    struct.pack_into("<i", image, 40, newest_tick)
    struct.pack_into("<B", image, 44, (tick + 1) % num_buf)


def _sample_yaml(
    *,
    session_id: int = 0,
    sub_session_id: int = 0,
    track_name: str = "brandshatch grandprix",
    team_racing: int = 0,
    driver_user_id: int = 540207,
    driver_car_idx: int = 11,
    drivers: list[tuple[int, int, int, str, str, int]] | None = None,
) -> bytes:
    if drivers is None:
        drivers = [(11, 540207, 0, "003", "mx5 mx52016", 0)]
    lines = [
        "---",
        "WeekendInfo:",
        " Encoding: ISO_8859_1",
        f" TrackName: {track_name}",
        " SeriesID: 139",
        f" SessionID: {session_id}",
        f" SubSessionID: {sub_session_id}",
        " LeagueID: 0",
        f" TeamRacing: {team_racing}",
        "DriverInfo:",
        f" DriverCarIdx: {driver_car_idx}",
        f" DriverUserID: {driver_user_id}",
        " Drivers:",
    ]
    for car_idx, uid, tid, num, car_path, pace in drivers:
        lines.extend(
            [
                f" - CarIdx: {car_idx}",
                f"   UserName: Driver {uid}",
                f"   UserID: {uid}",
                f"   TeamID: {tid}",
                f'   CarNumber: "{num}"',
                f"   CarPath: {car_path}",
                f"   CarIsPaceCar: {pace}",
            ]
        )
    return ("\n".join(lines) + "\n").encode("cp1252") + b"\x00" * 16


def test_missing_and_stale_mirror_arming_gate(tmp_path):
    shm_path = tmp_path / "irsdk_mirror"
    watcher = IRSDKSessionWatcher(shm_path)
    try:
        # Missing mirror file is never created and stays idle
        assert watcher.poll().kind == "idle"
        assert not shm_path.exists()

        # Leftover stale mirror file on disk does not advance ticks -> remains idle
        image = _build_irsdk_image(_sample_yaml(), tick=10)
        shm_path.write_bytes(image)
        assert watcher.poll().kind == "idle"
        assert watcher.poll().kind == "idle"
        assert watcher.active_session is None

        # Once ticks advance, watcher transitions to session_started
        _write_tick(image, tick=11)
        shm_path.write_bytes(image)
        event = watcher.poll()
        assert event.kind == "session_started"
        assert event.snapshot is not None
        assert event.snapshot.session_id == 0
        assert event.snapshot.sub_session_id == 0
        assert event.snapshot.driver_user_id == 540207
        assert len(event.new_drivers) == 1
        assert event.new_drivers[0].car_number == "003"
        assert event.new_drivers[0].car_path == "mx5 mx52016"
    finally:
        watcher.close()


def test_skips_pace_car_and_invalid_users_and_tracks_joiners_and_car_swaps(tmp_path):
    shm_path = tmp_path / "irsdk_mirror"
    watcher = IRSDKSessionWatcher(shm_path)
    try:
        yaml1 = _sample_yaml(
            session_id=0,
            sub_session_id=0,
            track_name="tsukuba 2kfull",
            driver_user_id=540207,
            driver_car_idx=2,
            drivers=[
                (0, -1, 0, "0", "safety pc", 1),
                (1, 0, 0, "1", "mx5 mx52016", 0),
                (2, 540207, 0, "003", "mx5 mx52016", 0),
            ],
        )
        image = _build_irsdk_image(yaml1, tick=1, session_info_update=1)
        shm_path.write_bytes(image)
        assert watcher.poll().kind == "idle"  # arm

        _write_tick(image, tick=2)
        shm_path.write_bytes(image)
        started = watcher.poll()
        assert started.kind == "session_started"
        assert [d.user_id for d in started.new_drivers] == [540207]

        # Mid-session joiner + Test Drive car swap (same SessionID=0, SubSessionID=0)
        yaml2 = _sample_yaml(
            session_id=0,
            sub_session_id=0,
            track_name="tsukuba 2kfull",
            driver_user_id=540207,
            driver_car_idx=2,
            drivers=[
                (0, -1, 0, "0", "safety pc", 1),
                (2, 540207, 0, "003", "porsche9922cup", 0),
                (3, 416787, 0, "1", "mx5 mx52016", 0),
            ],
        )
        image = _build_irsdk_image(yaml2, tick=3, session_info_update=2)
        shm_path.write_bytes(image)
        added = watcher.poll()
        assert added.kind == "drivers_added"
        assert [(d.user_id, d.car_path) for d in added.new_drivers] == [
            (540207, "porsche9922cup"),
            (416787, "mx5 mx52016"),
        ]

        # Session switch (new SessionID / TrackName)
        yaml3 = _sample_yaml(
            session_id=999,
            sub_session_id=888,
            track_name="spa up",
            driver_user_id=540207,
            driver_car_idx=0,
            drivers=[(0, 540207, 77, "64", "porsche9922cup", 0)],
        )
        image = _build_irsdk_image(yaml3, tick=4, session_info_update=3)
        shm_path.write_bytes(image)
        changed = watcher.poll()
        assert changed.kind == "session_changed"
        assert changed.previous_session_key == (0, 0, "tsukuba 2kfull")
        assert changed.snapshot is not None
        assert changed.snapshot.session_key == (999, 888, "spa up")
    finally:
        watcher.close()


def test_disconnect_glitch_debounce_and_rearm(tmp_path):
    now = [100.0]
    shm_path = tmp_path / "irsdk_mirror"
    watcher = IRSDKSessionWatcher(
        shm_path, disconnect_debounce_seconds=5.0, clock=lambda: now[0]
    )
    try:
        image = _build_irsdk_image(_sample_yaml(), tick=1)
        shm_path.write_bytes(image)
        assert watcher.poll().kind == "idle"
        _write_tick(image, tick=2)
        shm_path.write_bytes(image)
        assert watcher.poll().kind == "session_started"

        # Transient zeroed/disconnected glitch for 4.0s (< 5.0s) must NOT end session
        glitched = bytearray(len(image))
        shm_path.write_bytes(glitched)
        now[0] = 101.0
        assert watcher.poll().kind == "idle"
        now[0] = 104.9
        assert watcher.poll().kind == "idle"
        assert watcher.active_session is not None

        # Bridge recovers before 5s
        _write_tick(image, tick=3)
        shm_path.write_bytes(image)
        now[0] = 105.0
        assert watcher.poll().kind == "idle"
        assert watcher.active_session is not None

        # Sustained disconnect >= 5.0s ends session and resets arming
        disconnected = _build_irsdk_image(_sample_yaml(), tick=4, connected=False)
        shm_path.write_bytes(disconnected)
        now[0] = 110.0
        assert watcher.poll().kind == "idle"
        now[0] = 114.9
        assert watcher.poll().kind == "idle"
        now[0] = 115.0
        ended = watcher.poll()
        assert ended.kind == "session_ended"
        assert ended.previous_session_key == (0, 0, "brandshatch grandprix")
        assert watcher.active_session is None

        # Reappearing static file must re-arm before emitting session_started again
        static_again = _build_irsdk_image(_sample_yaml(), tick=50, connected=True)
        shm_path.write_bytes(static_again)
        now[0] = 116.0
        assert watcher.poll().kind == "idle"
        _write_tick(static_again, tick=51)
        shm_path.write_bytes(static_again)
        assert watcher.poll().kind == "session_started"
    finally:
        watcher.close()


def test_stalled_ticks_debounce_and_unlinked_mirror_file(tmp_path):
    now = [200.0]
    shm_path = tmp_path / "irsdk_mirror"
    watcher = IRSDKSessionWatcher(
        shm_path, disconnect_debounce_seconds=5.0, clock=lambda: now[0]
    )
    try:
        image = _build_irsdk_image(_sample_yaml(), tick=1, connected=True)
        shm_path.write_bytes(image)
        assert watcher.poll().kind == "idle"
        _write_tick(image, tick=2)
        shm_path.write_bytes(image)
        assert watcher.poll().kind == "session_started"

        # Stop advancing ticks while connected=True for 4.9s -> must stay active
        now[0] = 201.0
        assert watcher.poll().kind == "idle"
        now[0] = 205.9
        assert watcher.poll().kind == "idle"
        assert watcher.active_session is not None

        # Tick advances at 205.95 -> resets debounce window
        _write_tick(image, tick=3)
        shm_path.write_bytes(image)
        now[0] = 205.95
        assert watcher.poll().kind == "idle"
        assert watcher.active_session is not None

        # Sustained stalled ticks >= 5.0s -> ends session and resets arming
        now[0] = 210.0
        assert watcher.poll().kind == "idle"
        now[0] = 214.9
        assert watcher.poll().kind == "idle"
        now[0] = 215.0
        ended = watcher.poll()
        assert ended.kind == "session_ended"
        assert watcher.active_session is None

        # Re-arm and start, then unlink mirror file -> debounce 5s then session_ended
        image2 = _build_irsdk_image(_sample_yaml(), tick=10, connected=True)
        shm_path.write_bytes(image2)
        now[0] = 220.0
        assert watcher.poll().kind == "idle"
        _write_tick(image2, tick=11)
        shm_path.write_bytes(image2)
        assert watcher.poll().kind == "session_started"

        shm_path.unlink()
        now[0] = 221.0
        assert watcher.poll().kind == "idle"
        now[0] = 225.9
        assert watcher.poll().kind == "idle"
        now[0] = 226.0
        ended_unlinked = watcher.poll()
        assert ended_unlinked.kind == "session_ended"
        assert watcher.active_session is None
    finally:
        watcher.close()


def test_driver_user_id_precedence_and_car_idx_fallback(tmp_path):
    shm_path = tmp_path / "irsdk_mirror"
    watcher = IRSDKSessionWatcher(shm_path)
    try:
        # Explicit DriverUserID takes precedence even if DriverCarIdx differs
        yaml_explicit = _sample_yaml(
            session_id=1,
            sub_session_id=2,
            driver_user_id=540207,
            driver_car_idx=99,
            drivers=[
                (11, 111111, 0, "003", "mx5 mx52016", 0),
                (99, 222222, 0, "07", "mx5 mx52016", 0),
            ],
        )
        image = _build_irsdk_image(yaml_explicit, tick=1, session_info_update=1)
        shm_path.write_bytes(image)
        assert watcher.poll().kind == "idle"
        _write_tick(image, tick=2)
        shm_path.write_bytes(image)
        ev1 = watcher.poll()
        assert ev1.kind == "session_started"
        assert ev1.snapshot is not None
        assert ev1.snapshot.driver_user_id == 540207

        # When DriverUserID is 0/omitted, fall back to DriverCarIdx lookup
        yaml_fallback = _sample_yaml(
            session_id=2,
            sub_session_id=3,
            driver_user_id=0,
            driver_car_idx=11,
            drivers=[
                (11, 540207, 0, "003", "mx5 mx52016", 0),
                (12, 333333, 0, "12", "mx5 mx52016", 0),
            ],
        )
        image2 = _build_irsdk_image(yaml_fallback, tick=3, session_info_update=2)
        shm_path.write_bytes(image2)
        ev2 = watcher.poll()
        assert ev2.kind == "session_changed"
        assert ev2.snapshot is not None
        assert ev2.snapshot.driver_user_id == 540207
    finally:
        watcher.close()


def test_ok_to_reload_textures_property(tmp_path):
    shm_path = tmp_path / "irsdk_mirror"
    watcher = IRSDKSessionWatcher(shm_path)
    try:
        # Absent / no active session -> None
        assert watcher.ok_to_reload_textures is None

        # Image without OkToReloadTextures variable -> None even when active
        yaml_bytes = _sample_yaml(session_id=1, sub_session_id=1)
        image_no_var = _build_irsdk_image(yaml_bytes, tick=1, session_info_update=1)
        shm_path.write_bytes(image_no_var)
        assert watcher.poll().kind == "idle"
        _write_tick(image_no_var, tick=2)
        shm_path.write_bytes(image_no_var)
        assert watcher.poll().kind == "session_started"
        assert watcher.ok_to_reload_textures is None
        watcher.close()

        # Image exposing OkToReloadTextures variable -> tracks False / True live
        num_vars = 2
        num_buf = 3
        buf_len = 64
        var_header_offset = 144
        session_info_offset = var_header_offset + num_vars * VARHEADER_SIZE
        session_info_len = len(yaml_bytes)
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
            _cstr("SessionTime", 32),
            _cstr("SessionTime", 64),
            _cstr("s", 32),
        )
        struct.pack_into(
            VARHEADER_FMT,
            image,
            var_header_offset + VARHEADER_SIZE,
            1,
            8,
            1,
            0,
            _cstr("OkToReloadTextures", 32),
            _cstr("OkToReloadTextures", 64),
            _cstr("", 32),
        )
        image[session_info_offset : session_info_offset + session_info_len] = yaml_bytes

        def write_slots(tick: int, ok_val: bool) -> None:
            newest_tick = tick + 1
            for i in range(num_buf):
                buf_offset = buffers_offset + i * buf_len
                slot_tick = newest_tick - i
                struct.pack_into(
                    "<iii",
                    image,
                    HEADER_SIZE + i * 16,
                    slot_tick,
                    buf_offset,
                    slot_tick,
                )
                struct.pack_into(VAR_TYPE_MAP[5], image, buf_offset, slot_tick / 60.0)
                struct.pack_into(VAR_TYPE_MAP[1], image, buf_offset + 8, ok_val)
            struct.pack_into("<i", image, 40, newest_tick)
            struct.pack_into("<B", image, 44, (tick + 1) % num_buf)

        write_slots(1, False)
        shm_path.write_bytes(image)
        assert watcher.poll().kind == "idle"  # arming
        write_slots(2, False)
        shm_path.write_bytes(image)
        assert watcher.poll().kind == "session_started"
        assert watcher.ok_to_reload_textures is False

        write_slots(3, True)
        shm_path.write_bytes(image)
        assert watcher.poll().kind == "idle"
        assert watcher.ok_to_reload_textures is True
    finally:
        watcher.close()
