"""Conservative companion orchestration around a Steam bridge handoff.

Bridge acknowledgment and process exit are observations, not proof of game
readiness or completion. After Steam is invoked, cleanup requires a deliberate
manual end; this controller never terminates Steam or the bridge.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
import os
from pathlib import Path
from typing import Any

from .idle_inhibit import IdleInhibitor
from .profile import Command, Profile, Step
from .session import Session, SessionCancelled, StepFailure, StepResult
from .steam_adapter import SteamLaunch
from .steam_profile import SteamProfile, TradingPaintsConfig, validate_steam_profile
from .steam_session_lock import SteamSessionBusy, SteamSessionLock
from .trading_paints import (
    IRSDKTextureReloader,
    ReloadCallback,
    TradingPaintsService,
    TradingPaintsStatus,
    default_shm_path,
    find_reload_helper_exe,
    is_iracing_app_id,
    resolve_paint_dir,
)

TRADING_PAINTS_STEP_NAME = "Trading Paints"


def format_trading_paints_status(status: TradingPaintsStatus) -> tuple[str, str]:
    """Map TradingPaintsStatus into an ASCII-only (step_status, detail) tuple."""
    if status.state == "waiting_for_irsdk":
        return "running", status.message or "WAITING FOR IRSDK"
    if status.state == "syncing":
        return "running", status.message or "SYNCING PAINTS"
    if status.state == "synced":
        extras: list[str] = []
        if status.skipped_count > 0:
            extras.append(f"{status.skipped_count} preserved")
        if status.error_count > 0:
            extras.append(f"{status.error_count} error(s)")
        detail = f"SYNCED {status.downloaded_count} PAINTS"
        if extras:
            detail = f"{detail} ({', '.join(extras)})"
        return "ready", detail
    if status.state == "cleaned_up":
        return "success", status.message or "CLEANED UP"
    return "running", status.message or status.state.upper()


class TradingPaintsController:
    """Headless lifecycle wrapper running TradingPaintsService alongside a session."""

    def __init__(
        self,
        *,
        app_id: str,
        config: TradingPaintsConfig,
        environment: Mapping[str, str | None] | None = None,
        on_status: Callable[[TradingPaintsStatus], None] | None = None,
        on_step: Callable[[str, str, str], None] | None = None,
        on_diagnostic: Callable[[str], None] | None = None,
        service_factory: Callable[..., TradingPaintsService] | None = None,
        reload_callback: ReloadCallback | None = None,
    ) -> None:
        self._app_id = app_id
        self._config = config
        self._environment = dict(environment) if environment is not None else {}
        self._on_status = on_status
        self._on_step = on_step
        self._on_diagnostic = on_diagnostic
        self._service_factory = service_factory
        self._reload_callback = reload_callback
        self.last_status: TradingPaintsStatus | None = None
        self._service: TradingPaintsService | None = None
        self._task: asyncio.Task[None] | None = None

    def _emit_diagnostic(self, message: str) -> None:
        if self._on_diagnostic is not None:
            try:
                self._on_diagnostic(message)
            except Exception:
                pass

    def _emit_step(self, status: str, detail: str) -> None:
        if self._on_step is not None:
            try:
                self._on_step(TRADING_PAINTS_STEP_NAME, status, detail)
            except Exception:
                pass

    def _handle_status(self, status: TradingPaintsStatus) -> None:
        self.last_status = status
        step_status, detail = format_trading_paints_status(status)
        self._emit_step(step_status, detail)
        if status.state in ("waiting_for_irsdk", "synced"):
            self._emit_diagnostic(f"Trading Paints: {detail}")
        if self._on_status is not None:
            try:
                self._on_status(status)
            except Exception:
                pass

    async def _run_service(self) -> None:
        assert self._service is not None
        try:
            await self._service.run()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            message = f"Trading Paints error: {exc}"
            self._emit_diagnostic(message)
            self._emit_step("failed", message)

    def start(self) -> bool:
        """Start TradingPaintsService if enabled and applicable for this profile."""
        if not self._config.enabled:
            return False
        if not (is_iracing_app_id(self._app_id) or self._config.override_detection):
            self._emit_diagnostic(
                f"Trading Paints skipped for non-iRacing App ID {self._app_id!r} "
                "(override_detection is disabled)"
            )
            self._emit_step("skipped", "Skipped (non-iRacing App ID)")
            return False

        try:
            paint_dir = resolve_paint_dir(
                paint_dir_override=self._config.paint_dir,
                environment=self._environment,
                app_id=self._app_id,
            )
        except ValueError as exc:
            msg = f"Invalid Trading Paints paint_dir: {exc}"
            self._emit_diagnostic(msg)
            self._emit_step("failed", msg)
            return False

        if paint_dir is None:
            msg = "Trading Paints could not resolve iRacing paint directory"
            self._emit_diagnostic(msg)
            self._emit_step("failed", msg)
            return False

        shm_path = (
            Path(self._config.shm_path).expanduser()
            if self._config.shm_path
            else default_shm_path()
        )

        reload_cb = self._reload_callback
        if reload_cb is None:
            if find_reload_helper_exe() is None:
                self._emit_diagnostic(
                    "Trading Paints automatic ReloadTextures helper not found; "
                    "use manual Ctrl+R in iRacing if needed"
                )
            reloader = IRSDKTextureReloader(
                app_id=self._app_id,
                paint_dir=paint_dir,
                environment=self._environment,
                on_diagnostic=self._emit_diagnostic,
            )
            reload_cb = reloader.reload

        factory = self._service_factory or TradingPaintsService
        self._service = factory(
            paint_dir,
            shm_path=shm_path,
            clean_up_on_exit=self._config.clean_up_on_exit,
            preserve_existing_paints=self._config.preserve_existing_paints,
            on_status=self._handle_status,
            on_diagnostic=self._emit_diagnostic,
            reload_callback=reload_cb,
        )
        self._emit_diagnostic(
            f"Trading Paints started (paint_dir={paint_dir}, shm_path={shm_path})"
        )
        self._task = asyncio.create_task(self._run_service())
        return True

    async def stop(self) -> None:
        """Stop the background service and guarantee cleanup if configured."""
        service = self._service
        task = self._task
        if service is None and task is None:
            return
        try:
            if service is not None:
                service.stop()
            if task is not None:
                if not task.done():
                    try:
                        await asyncio.wait_for(asyncio.shield(task), timeout=1.0)
                    except (TimeoutError, asyncio.CancelledError):
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                else:
                    await asyncio.gather(task, return_exceptions=True)
        finally:
            self._task = None
            if service is not None:
                try:
                    if self._config.clean_up_on_exit and service.paint_manager.owned_files:
                        removed = service.paint_manager.cleanup()
                        if removed > 0:
                            status = TradingPaintsStatus(
                                state="cleaned_up",
                                message=f"CLEANED UP {removed} PAINTS",
                            )
                            self.last_status = status
                            self._emit_diagnostic(
                                f"Trading Paints cleaned up {removed} paint(s) on shutdown"
                            )
                            self._emit_step("success", status.message)
                            if self._on_status is not None:
                                try:
                                    self._on_status(status)
                                except Exception:
                                    pass
                finally:
                    try:
                        service.watcher.close()
                    except Exception:
                        pass
                if self.last_status is None or self.last_status.state != "cleaned_up":
                    final_detail = (
                        "CLEANED UP"
                        if self._config.clean_up_on_exit
                        else "STOPPED (PAINTS KEPT)"
                    )
                    self._emit_step("success", final_detail)
            self._service = None


class SteamSession(Session):
    """A one-shot session; cancel() and end_session() have distinct meanings.

    cancel() cancels startup but cannot withdraw a Steam request. end_session()
    is an explicit user confirmation that cleanup may proceed. Call both from
    the owning event loop and await run() before closing that loop.
    """
    @classmethod
    def from_profile(cls, profile: SteamProfile, socket_path: str | os.PathLike[str],
                     *, terminate_timeout: float = 2.0, auto_cleanup: bool | None = None,
                     inhibit_screensaver: bool | None = None,
                     trading_paints_service_factory: Callable[..., TradingPaintsService] | None = None,
                     idle_inhibitor_factory: Callable[..., Any] | None = None) -> SteamSession:
        validate_steam_profile(profile)
        cleanup = profile.clean_up_on_exit if auto_cleanup is None else auto_cleanup
        inhibit = profile.inhibit_screensaver if inhibit_screensaver is None else inhibit_screensaver
        return cls(profile.name, profile.app_id, profile.bridge_configuration(), socket_path,
                   before=profile.before, after=profile.after,
                   steam_executable=profile.steam_executable, ttl=profile.request_timeout,
                   terminate_timeout=terminate_timeout, auto_cleanup=cleanup,
                   inhibit_screensaver=inhibit,
                   trading_paints=profile.trading_paints,
                   trading_paints_service_factory=trading_paints_service_factory,
                   idle_inhibitor_factory=idle_inhibitor_factory)

    def __init__(self, name: str, app_id: str, configuration: dict[str, Any],
                 socket_path: str | os.PathLike[str], *, before: tuple[Step, ...] = (),
                 after: tuple[Step, ...] = (), steam_executable: str = "steam",
                 ttl: float = 30.0, terminate_timeout: float = 2.0, auto_cleanup: bool = False,
                 inhibit_screensaver: bool = False,
                 trading_paints: TradingPaintsConfig | None = None,
                 trading_paints_service_factory: Callable[..., TradingPaintsService] | None = None,
                 idle_inhibitor_factory: Callable[..., Any] | None = None):
        # Reuse direct-session step validation and ownership-limited cleanup.
        super().__init__(Profile(name, Command("steam"), before=before, after=after),
                         terminate_timeout=terminate_timeout)
        self.app_id = app_id
        self.configuration = configuration
        self.socket_path = Path(socket_path)
        self.steam_executable = steam_executable
        self.ttl = ttl
        self._auto_cleanup = auto_cleanup
        self._inhibit_screensaver = inhibit_screensaver
        self._idle_inhibitor_factory = idle_inhibitor_factory
        self._idle_inhibitor: Any | None = None
        self.trading_paints = trading_paints if trading_paints is not None else TradingPaintsConfig()
        self._trading_paints_service_factory = trading_paints_service_factory
        self.trading_paints_status: TradingPaintsStatus | None = None
        self._trading_paints_controller: TradingPaintsController | None = None
        self._launch: SteamLaunch | None = None
        self._manual_end = asyncio.Event()
        self.launch_result = None
        self.lifetime_observation: str | None = None
        self._owner_loop: asyncio.AbstractEventLoop | None = None
        self._recovery_available = False
        self._run_finished = False

    def _notify_step(self, name: str, status: str, detail: str) -> None:
        pass

    def _on_trading_paints_status(self, status: TradingPaintsStatus) -> None:
        self.trading_paints_status = status

    def _start_trading_paints(self) -> None:
        if not self.trading_paints.enabled:
            return
        controller = TradingPaintsController(
            app_id=self.app_id,
            config=self.trading_paints,
            environment=self.configuration.get("environment"),
            on_status=self._on_trading_paints_status,
            on_step=self._notify_step,
            on_diagnostic=lambda msg: self.diagnostics.append(msg),
            service_factory=self._trading_paints_service_factory,
        )
        if controller.start():
            self._trading_paints_controller = controller

    async def _stop_trading_paints(self) -> None:
        controller = self._trading_paints_controller
        if controller is not None:
            self._trading_paints_controller = None
            await controller.stop()

    def _start_idle_inhibitor(self) -> None:
        if not self._inhibit_screensaver or self._idle_inhibitor is not None:
            return
        factory = self._idle_inhibitor_factory or IdleInhibitor
        inhibitor = factory(reason=f"Simulator session active: {self.profile.name}")
        try:
            acquired = bool(inhibitor.acquire())
        except Exception as exc:
            self.diagnostics.append(f"Desktop idle/screensaver inhibition unavailable: {exc}")
            return
        if acquired:
            self._idle_inhibitor = inhibitor
            backends = getattr(inhibitor, "active_backends", ())
            suffix = f" ({', '.join(backends)})" if backends else ""
            self.diagnostics.append(f"Desktop idle/screensaver inhibition active{suffix}")
        else:
            detail = getattr(inhibitor, "last_error", None) or "no supported D-Bus backend"
            self.diagnostics.append(f"Desktop idle/screensaver inhibition unavailable: {detail}")

    def _stop_idle_inhibitor(self) -> None:
        inhibitor = self._idle_inhibitor
        if inhibitor is None:
            return
        self._idle_inhibitor = None
        try:
            inhibitor.release()
            self.diagnostics.append("Desktop idle/screensaver inhibition released")
        except Exception:
            pass

    def cancel(self) -> None:
        super().cancel()
        if self._launch is not None:
            self._launch.cancel()

    def end_session(self) -> None:
        """Confirm the session can end and configured owned children can stop."""
        self._manual_end.set()
        self.cancel()

    async def confirm_end_and_cleanup_after_interruption(self) -> None:
        """After checking the game has ended, clean owned children from an interrupted run.

        This only works in the same live process and event loop that owns the
        children; it cannot adopt processes from a crashed controller.
        """
        if not self._run_finished or not self._recovery_available:
            raise RuntimeError("no interrupted session is available for recovery")
        if asyncio.get_running_loop() is not self._owner_loop:
            raise RuntimeError("recovery must run on the session's original event loop")
        lock = SteamSessionLock(self.socket_path.parent, self.app_id)
        try:
            self._state("stopping")
            self._stop_idle_inhibitor()
            await self._stop_trading_paints()
            await self._cleanup()
            self._recovery_available = False
            self._state("cancelled")
        finally:
            lock.close()

    async def _wait_manual_end(self, reason: str) -> None:
        self.diagnostics.append(reason)
        self._state("uncertain")
        await self._manual_end.wait()

    async def _after_steam_step(self, step: Step, observer: asyncio.Task) -> None:
        task = asyncio.create_task(self._step(step))
        try:
            done, _ = await asyncio.wait((task, observer), return_when=asyncio.FIRST_COMPLETED)
            if observer in done:
                self.lifetime_observation = observer.result()
                raise StepFailure("Bridge observation ended during companion startup")
            await task
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def run(self) -> str:
        if self._used:
            raise RuntimeError("Session instances can only run once")
        self._used = True
        self._owner_loop = asyncio.get_running_loop()
        outcome = "failed"
        observer = None
        lifetime = None
        session_lock = None
        try:
            self._state("preflight")
            if self._cancel.is_set():
                raise SessionCancelled()
            session_lock = SteamSessionLock(self.socket_path.parent, self.app_id)
            self._state("starting")
            for step in self.profile.before:
                await self._step(step)
            if self._cancel.is_set():
                raise SessionCancelled()
            self._start_trading_paints()
            self._start_idle_inhibitor()
            self._launch = SteamLaunch(self.app_id, self.configuration, self.socket_path,
                                       steam_executable=self.steam_executable, ttl=self.ttl,
                                       _session_lock=session_lock)
            self.launch_result = await self._launch.run()
            if self.launch_result.state != "acknowledged":
                if self._launch.steam_request_issued:
                    was_cancelled = self._cancel.is_set()
                    await self._wait_manual_end("Steam launch outcome is uncertain; check Steam before ending the session")
                    outcome = "cancelled" if was_cancelled else "failed"
                else:
                    outcome = "cancelled" if self.launch_result.state == "cancelled" else "failed"
                return outcome
            lifetime = self.launch_result.lifetime
            self.results.append(StepResult("steam", "acknowledged", "Bridge accepted the request; game readiness is unknown"))
            observer = asyncio.create_task(lifetime.wait())
            if not lifetime.tracking_available:
                self.diagnostics.append("Bridge process tracking unavailable; manual end is required")
            for step in self.profile.after:
                await self._after_steam_step(step, observer)
            self._state("awaiting_end_confirmation")
            done = asyncio.create_task(self._manual_end.wait())
            cancelled = asyncio.create_task(self._cancel.wait())
            try:
                completed, _ = await asyncio.wait((observer, done, cancelled), return_when=asyncio.FIRST_COMPLETED)
                if observer in completed:
                    self.lifetime_observation = observer.result()
                    if self.lifetime_observation == "bridge_exited":
                        if self._auto_cleanup:
                            self.diagnostics.append("Bridge observation ended; automatically cleaning up owned companion applications")
                        elif not self._manual_end.is_set():
                            await self._wait_manual_end("Bridge observation ended; confirm the game has ended before cleanup")
                    elif not self._manual_end.is_set():
                        await self._wait_manual_end("Bridge observation ended; confirm the game has ended before cleanup")
                elif not self._manual_end.is_set():
                    outcome = "cancelled"
                    await self._wait_manual_end("Steam cannot be stopped safely by this launcher; confirm session end before cleanup")
            finally:
                for task in (done, cancelled):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(done, cancelled, return_exceptions=True)
            if outcome != "cancelled":
                outcome = "finished"
        except SessionCancelled:
            if self._launch is not None and self._launch.steam_request_issued:
                await self._wait_manual_end("Startup was cancelled after requesting Steam; confirm session end before cleanup")
                outcome = "cancelled"
            else:
                outcome = "cancelled"
        except (StepFailure, OSError, ValueError, SteamSessionBusy) as error:
            self.diagnostics.append(f"Session failed: {type(error).__name__}: {error}")
            if self._launch is not None and self._launch.steam_request_issued:
                await self._wait_manual_end("Check Steam and confirm session end before cleanup")
                outcome = "failed"
            else:
                outcome = "failed"
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            try:
                self._stop_idle_inhibitor()
                await self._stop_trading_paints()
                if observer is not None:
                    if not observer.done():
                        observer.cancel()
                    await asyncio.gather(observer, return_exceptions=True)
                if lifetime is not None:
                    lifetime.close()
                if (self._launch is None or not self._launch.steam_request_issued or
                        self._manual_end.is_set() or
                        (self.lifetime_observation == "bridge_exited" and self._auto_cleanup)):
                    self._state("stopping")
                    await self._cleanup()
                    self._state(outcome)
                else:
                    # External task cancellation/crash is not a user confirmation.
                    self._state("uncertain")
                    self._recovery_available = True
            finally:
                if session_lock is not None:
                    session_lock.close()
                self._run_finished = True
        return outcome
