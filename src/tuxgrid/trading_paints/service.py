"""Service coordinator tying IRSDK session watching to Trading Paints downloads."""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
import inspect
import os
from pathlib import Path
from typing import Any

from .client import PaintAsset, TradingPaintsClient
from .paint_manager import PaintManager, PaintManagerError
from .watcher import DriverEntry, IRSDKSessionWatcher, SessionSnapshot, WatchEvent


@dataclass(frozen=True)
class TradingPaintsStatus:
    """Status snapshot emitted to UI or session diagnostics (strictly no emojis)."""

    state: str
    message: str
    downloaded_count: int = 0
    skipped_count: int = 0
    error_count: int = 0


StatusCallback = Callable[[TradingPaintsStatus], None]
DiagnosticCallback = Callable[[str], None]
ReloadCallback = Callable[[tuple[Path, ...]], Any]


class TradingPaintsService:
    """Coordinates IRSDK polling, paint downloads, reload hooks, and cleanup."""

    def __init__(
        self,
        paint_dir: str | os.PathLike[str],
        *,
        shm_path: str | os.PathLike[str] | None = None,
        clean_up_on_exit: bool = True,
        preserve_existing_paints: bool = True,
        poll_interval: float = 1.0,
        disconnect_debounce_seconds: float = 5.0,
        client: TradingPaintsClient | None = None,
        watcher: IRSDKSessionWatcher | None = None,
        paint_manager: PaintManager | None = None,
        on_status: StatusCallback | None = None,
        on_diagnostic: DiagnosticCallback | None = None,
        reload_callback: ReloadCallback | None = None,
    ) -> None:
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive")
        self._paint_dir = Path(paint_dir)
        self._clean_up_on_exit = bool(clean_up_on_exit)
        self._poll_interval = float(poll_interval)
        self._client = client if client is not None else TradingPaintsClient()
        self._watcher = (
            watcher
            if watcher is not None
            else IRSDKSessionWatcher(
                shm_path,
                disconnect_debounce_seconds=disconnect_debounce_seconds,
            )
        )
        self._paint_manager = (
            paint_manager
            if paint_manager is not None
            else PaintManager(
                self._paint_dir,
                preserve_existing_paints=preserve_existing_paints,
            )
        )
        self._on_status = on_status
        self._on_diagnostic = on_diagnostic
        self._reload_callback = reload_callback
        self._stop_event = asyncio.Event()
        self._stop_requested = False
        self._downloaded_count = 0
        self._skipped_count = 0
        self._error_count = 0
        self._last_status: TradingPaintsStatus | None = None
        self._pending_reload_paths: list[Path] = []
        self._reload_deferred_logged = False

    @property
    def last_status(self) -> TradingPaintsStatus | None:
        return self._last_status

    @property
    def paint_manager(self) -> PaintManager:
        return self._paint_manager

    @property
    def watcher(self) -> IRSDKSessionWatcher:
        return self._watcher

    def stop(self) -> None:
        """Signal the service loop to stop promptly."""
        self._stop_requested = True
        self._stop_event.set()

    def _emit_status(self, state: str, message: str) -> None:
        status = TradingPaintsStatus(
            state=state,
            message=message,
            downloaded_count=self._downloaded_count,
            skipped_count=self._skipped_count,
            error_count=self._error_count,
        )
        self._last_status = status
        if self._on_status is not None:
            try:
                self._on_status(status)
            except Exception as exc:
                self._emit_diagnostic(f"Trading Paints status callback error: {exc}")

    def _emit_diagnostic(self, message: str) -> None:
        if self._on_diagnostic is not None:
            try:
                self._on_diagnostic(message)
            except Exception:
                pass

    def _reset_counters(self) -> None:
        self._downloaded_count = 0
        self._skipped_count = 0
        self._error_count = 0

    def _clear_pending_reload(self) -> None:
        self._pending_reload_paths.clear()
        self._reload_deferred_logged = False

    def _queue_reload(self, written_paths: Sequence[Path]) -> None:
        if self._reload_callback is None or not written_paths:
            return
        seen = set(self._pending_reload_paths)
        for path in written_paths:
            if path not in seen:
                seen.add(path)
                self._pending_reload_paths.append(path)

    async def _flush_pending_reload(self) -> None:
        if not self._pending_reload_paths or self._reload_callback is None:
            return
        ok_to_reload = getattr(self._watcher, "ok_to_reload_textures", None)
        if ok_to_reload is False:
            if not self._reload_deferred_logged:
                self._reload_deferred_logged = True
                self._emit_diagnostic(
                    "Trading Paints waiting for iRacing OkToReloadTextures before reloading paints"
                )
            return
        paths = tuple(self._pending_reload_paths)
        self._clear_pending_reload()
        await self._invoke_reload(paths)

    async def _invoke_reload(self, written_paths: tuple[Path, ...]) -> None:
        if not written_paths or self._reload_callback is None:
            return
        try:
            result = self._reload_callback(written_paths)
            if inspect.isawaitable(result):
                await result
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._emit_diagnostic(f"Trading Paints reload callback error: {exc}")

    async def _sync_drivers(
        self, snapshot: SessionSnapshot, drivers: Sequence[DriverEntry]
    ) -> None:
        if not drivers:
            return
        self._emit_status("syncing", "SYNCING PAINTS")
        fetch_result = await self._client.fetch_session_assets(snapshot, drivers)
        for err in fetch_result.errors:
            self._error_count += 1
            self._emit_diagnostic(f"Trading Paints fetch error: {err}")

        to_download: list[PaintAsset] = []
        for asset in fetch_result.assets:
            try:
                if self._paint_manager.should_skip(asset):
                    self._skipped_count += 1
                    continue
            except PaintManagerError as exc:
                self._error_count += 1
                self._emit_diagnostic(f"Trading Paints path rejected: {exc}")
                continue
            to_download.append(asset)

        written_paths: list[Path] = []
        if to_download:
            payloads = await asyncio.gather(
                *(self._client.download_paint(asset.file_url) for asset in to_download),
                return_exceptions=True,
            )
            for asset, payload in zip(to_download, payloads):
                if isinstance(payload, BaseException):
                    if isinstance(payload, asyncio.CancelledError):
                        raise payload
                    self._error_count += 1
                    self._emit_diagnostic(
                        f"Trading Paints download error ({asset.paint_type} user={asset.user_id}): {payload}"
                    )
                    continue
                try:
                    install_result = self._paint_manager.install_paint(asset, payload)
                except PaintManagerError as exc:
                    self._error_count += 1
                    self._emit_diagnostic(
                        f"Trading Paints install error ({asset.paint_type} user={asset.user_id}): {exc}"
                    )
                    continue
                if install_result.status == "written":
                    self._downloaded_count += 1
                    written_paths.append(install_result.path)
                else:
                    self._skipped_count += 1

        self._emit_status("synced", f"SYNCED {self._downloaded_count} PAINTS")
        if written_paths:
            self._queue_reload(written_paths)
            await self._flush_pending_reload()

    async def poll_once(self) -> WatchEvent:
        """Execute a single non-blocking IRSDK poll and process any session delta."""
        event = self._watcher.poll()
        if event.kind == "session_started" and event.snapshot is not None:
            self._reset_counters()
            self._emit_diagnostic(
                f"Trading Paints detected iRacing session {event.snapshot.session_key}"
            )
            await self._sync_drivers(event.snapshot, event.new_drivers)
        elif event.kind == "session_changed" and event.snapshot is not None:
            self._clear_pending_reload()
            if self._clean_up_on_exit:
                removed = self._paint_manager.cleanup()
                if removed > 0:
                    self._emit_diagnostic(
                        f"Trading Paints cleaned up {removed} paint(s) on session change"
                    )
            self._reset_counters()
            self._emit_diagnostic(
                f"Trading Paints switched to session {event.snapshot.session_key}"
            )
            await self._sync_drivers(event.snapshot, event.new_drivers)
        elif event.kind == "drivers_added" and event.snapshot is not None:
            await self._sync_drivers(event.snapshot, event.new_drivers)
        elif event.kind == "session_ended":
            self._clear_pending_reload()
            if self._clean_up_on_exit:
                removed = self._paint_manager.cleanup()
                self._emit_status("cleaned_up", f"CLEANED UP {removed} PAINTS")
                self._emit_diagnostic(
                    f"Trading Paints cleaned up {removed} paint(s) after session exit"
                )
            self._reset_counters()
            self._emit_status("waiting_for_irsdk", "WAITING FOR IRSDK")
        elif (
            event.kind == "idle"
            and self._watcher.active_session is not None
            and self._pending_reload_paths
        ):
            await self._flush_pending_reload()
        return event

    async def run(self) -> None:
        """Run the polling loop until stopped or cancelled, cleaning up on exit."""
        self._emit_status("waiting_for_irsdk", "WAITING FOR IRSDK")
        try:
            while not self._stop_requested and not self._stop_event.is_set():
                await self.poll_once()
                if self._stop_requested or self._stop_event.is_set():
                    break
                try:
                    await asyncio.wait_for(
                        self._stop_event.wait(), timeout=self._poll_interval
                    )
                except TimeoutError:
                    continue
        finally:
            self._clear_pending_reload()
            self._watcher.close()
            if self._clean_up_on_exit:
                removed = self._paint_manager.cleanup()
                if removed > 0:
                    self._emit_status("cleaned_up", f"CLEANED UP {removed} PAINTS")
                    self._emit_diagnostic(
                        f"Trading Paints cleaned up {removed} paint(s) on service shutdown"
                    )
