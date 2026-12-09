"""IRSDK shared-memory session watcher with arming gate and glitch debounce."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import os
from pathlib import Path
import time
from typing import Any, Literal

from .iracing import default_shm_path
from .irsdk.irsdk_mmap import MMapControl

SessionKey = tuple[int, int, str]
WatchEventKind = Literal[
    "idle",
    "session_started",
    "drivers_added",
    "session_changed",
    "session_ended",
]


@dataclass(frozen=True)
class DriverEntry:
    """One active driver/car entry extracted from IRSDK DriverInfo."""

    car_idx: int
    user_id: int
    team_id: int
    car_number: str
    car_path: str
    user_name: str = ""
    team_name: str = ""
    is_spectator: bool = False

    @property
    def sync_key(self) -> tuple[int, int, str]:
        """Deduplication key across session info updates and car swaps."""
        return (self.user_id, self.team_id, self.car_path.lower())


@dataclass(frozen=True)
class SessionSnapshot:
    """Normalized WeekendInfo + DriverInfo state for Trading Paints sync."""

    session_id: int
    sub_session_id: int
    track_name: str
    series_id: int
    league_id: int
    team_racing: bool
    driver_user_id: int
    session_info_update: int
    drivers: tuple[DriverEntry, ...]

    @property
    def session_key(self) -> SessionKey:
        """Composite key distinguishing active sessions including Test Drive."""
        return (self.session_id, self.sub_session_id, self.track_name)


@dataclass(frozen=True)
class WatchEvent:
    """Result emitted by a single IRSDKSessionWatcher.poll() call."""

    kind: WatchEventKind
    snapshot: SessionSnapshot | None
    new_drivers: tuple[DriverEntry, ...] = ()
    previous_session_key: SessionKey | None = None


def _coerce_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return default
        try:
            return int(stripped)
        except ValueError:
            return default
    return default


def _coerce_car_number(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value)


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return False


def extract_session_snapshot(
    session_info: Mapping[str, Any] | None,
    session_info_update: int,
) -> SessionSnapshot | None:
    """Extract a ``SessionSnapshot`` from parsed IRSDK session-info YAML."""
    if not isinstance(session_info, Mapping):
        return None
    weekend = session_info.get("WeekendInfo")
    driver_info = session_info.get("DriverInfo")
    if not isinstance(weekend, Mapping) or not isinstance(driver_info, Mapping):
        return None

    session_id = _coerce_int(weekend.get("SessionID"), default=0)
    sub_session_id = _coerce_int(weekend.get("SubSessionID"), default=0)
    raw_track = weekend.get("TrackName")
    track_name = raw_track.strip() if isinstance(raw_track, str) else ""
    series_id = _coerce_int(weekend.get("SeriesID"), default=0)
    league_id = _coerce_int(weekend.get("LeagueID"), default=0)
    team_racing = _coerce_bool(weekend.get("TeamRacing"))

    raw_drivers = driver_info.get("Drivers")
    drivers: list[DriverEntry] = []
    if isinstance(raw_drivers, list):
        for raw_entry in raw_drivers:
            if not isinstance(raw_entry, Mapping):
                continue
            if _coerce_bool(raw_entry.get("CarIsPaceCar")):
                continue
            user_id = _coerce_int(raw_entry.get("UserID"), default=0)
            if user_id <= 0:
                continue
            raw_car_path = raw_entry.get("CarPath")
            car_path = raw_car_path.strip() if isinstance(raw_car_path, str) else ""
            if not car_path:
                continue
            car_idx = _coerce_int(raw_entry.get("CarIdx"), default=-1)
            team_id = max(0, _coerce_int(raw_entry.get("TeamID"), default=0))
            car_number = _coerce_car_number(raw_entry.get("CarNumber"))
            raw_user_name = raw_entry.get("UserName")
            user_name = raw_user_name.strip() if isinstance(raw_user_name, str) else ""
            raw_team_name = raw_entry.get("TeamName")
            team_name = raw_team_name.strip() if isinstance(raw_team_name, str) else ""
            is_spectator = _coerce_bool(raw_entry.get("IsSpectator"))
            drivers.append(
                DriverEntry(
                    car_idx=car_idx,
                    user_id=user_id,
                    team_id=team_id,
                    car_number=car_number,
                    car_path=car_path,
                    user_name=user_name,
                    team_name=team_name,
                    is_spectator=is_spectator,
                )
            )

    if not track_name and not drivers and session_id == 0 and sub_session_id == 0:
        return None

    driver_user_id = _coerce_int(driver_info.get("DriverUserID"), default=0)
    if driver_user_id <= 0:
        driver_car_idx = _coerce_int(driver_info.get("DriverCarIdx"), default=-1)
        if driver_car_idx >= 0:
            for entry in drivers:
                if entry.car_idx == driver_car_idx:
                    driver_user_id = entry.user_id
                    break

    return SessionSnapshot(
        session_id=session_id,
        sub_session_id=sub_session_id,
        track_name=track_name,
        series_id=series_id,
        league_id=league_id,
        team_racing=team_racing,
        driver_user_id=max(0, driver_user_id),
        session_info_update=session_info_update,
        drivers=tuple(drivers),
    )


class _PathMMapControl(MMapControl):
    """MMapControl supporting an arbitrary mirror file path without modifying vendor code."""

    def __init__(self, shm_path: str | os.PathLike[str]) -> None:
        super().__init__()
        self._mmap_path = os.fspath(shm_path)
        self._open_stat: tuple[int, int] | None = None

    def create(self) -> bool:
        created = super().create()
        if created and self._file is not None and self._open_stat is None:
            try:
                st = os.fstat(self._file.fileno())
                self._open_stat = (st.st_dev, st.st_ino)
            except OSError:
                self._open_stat = None
        return created

    def _close_handles(self) -> None:
        self._open_stat = None
        if self._mmap_buffer is not None:
            try:
                self._mmap_buffer.close()
            except BufferError:
                pass
        super()._close_handles()

    def file_replaced_or_missing(self) -> bool:
        """Return True if an open mirror file was unlinked or replaced on disk."""
        if self._mmap_buffer is None or self._open_stat is None:
            return False
        try:
            st = os.stat(self._mmap_path)
        except OSError:
            return True
        return (st.st_dev, st.st_ino) != self._open_stat


class IRSDKSessionWatcher:
    """Watches an IRSDK mirror file with tick arming, debounce, and delta tracking."""

    def __init__(
        self,
        shm_path: str | os.PathLike[str] | None = None,
        *,
        disconnect_debounce_seconds: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
        mmap_control: MMapControl | None = None,
    ) -> None:
        if disconnect_debounce_seconds < 0:
            raise ValueError("disconnect_debounce_seconds must be non-negative")
        resolved_path = Path(shm_path) if shm_path is not None else default_shm_path()
        self._shm_path = resolved_path
        self._disconnect_debounce_seconds = float(disconnect_debounce_seconds)
        self._clock = clock
        self._mmap: MMapControl = (
            mmap_control if mmap_control is not None else _PathMMapControl(resolved_path)
        )
        self._active_session: SessionKey | None = None
        self._last_snapshot: SessionSnapshot | None = None
        self._last_session_info_update: int | None = None
        self._seen_entries: set[tuple[int, int, str]] = set()
        self._disconnect_started_at: float | None = None

    @property
    def shm_path(self) -> Path:
        return self._shm_path

    @property
    def active_session(self) -> SessionKey | None:
        return self._active_session

    @property
    def last_snapshot(self) -> SessionSnapshot | None:
        return self._last_snapshot

    @property
    def ok_to_reload_textures(self) -> bool | None:
        """Return ``OkToReloadTextures`` from live IRSDK telemetry, or ``None`` if absent."""
        if self._active_session is None:
            return None
        value = self._mmap.get_var("OkToReloadTextures")
        if value is None:
            return None
        return bool(value)

    def close(self) -> None:
        """Close underlying shared memory handles and reset session state."""
        self._mmap.close()
        self._reset_session_state()

    def _reset_session_state(self) -> None:
        self._active_session = None
        self._last_snapshot = None
        self._last_session_info_update = None
        self._seen_entries.clear()
        self._disconnect_started_at = None

    def poll(self) -> WatchEvent:
        """Poll the IRSDK mirror once without blocking or modifying the file."""
        if isinstance(self._mmap, _PathMMapControl) and self._mmap.file_replaced_or_missing():
            self._mmap.close()

        updated = self._mmap.update()
        if not updated:
            if self._active_session is None:
                return WatchEvent("idle", None)
            now = self._clock()
            if self._disconnect_started_at is None:
                self._disconnect_started_at = now
            if now - self._disconnect_started_at >= self._disconnect_debounce_seconds:
                prev_key = self._active_session
                self._mmap.close()
                self._reset_session_state()
                return WatchEvent(
                    "session_ended",
                    None,
                    previous_session_key=prev_key,
                )
            return WatchEvent("idle", self._last_snapshot)

        # Live tick observed: clear any pending disconnect/glitch debounce window.
        self._disconnect_started_at = None
        update_counter = self._mmap.session_info_update
        if (
            self._last_session_info_update is not None
            and update_counter == self._last_session_info_update
        ):
            return WatchEvent("idle", self._last_snapshot)

        snapshot = extract_session_snapshot(self._mmap.session_info(), update_counter)
        if snapshot is None:
            return WatchEvent("idle", self._last_snapshot)

        self._last_session_info_update = update_counter
        self._last_snapshot = snapshot

        if self._active_session is None:
            self._active_session = snapshot.session_key
            self._seen_entries = {driver.sync_key for driver in snapshot.drivers}
            return WatchEvent(
                "session_started",
                snapshot,
                new_drivers=snapshot.drivers,
            )

        if snapshot.session_key != self._active_session:
            prev_key = self._active_session
            self._active_session = snapshot.session_key
            self._seen_entries = {driver.sync_key for driver in snapshot.drivers}
            return WatchEvent(
                "session_changed",
                snapshot,
                new_drivers=snapshot.drivers,
                previous_session_key=prev_key,
            )

        new_drivers = tuple(
            driver
            for driver in snapshot.drivers
            if driver.sync_key not in self._seen_entries
        )
        if not new_drivers:
            return WatchEvent("idle", snapshot)

        self._seen_entries.update(driver.sync_key for driver in new_drivers)
        return WatchEvent(
            "drivers_added",
            snapshot,
            new_drivers=new_drivers,
        )
