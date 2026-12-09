"""Session runner coordinating SteamSession in an asyncio background thread.

Provides thread-safe Qt signals for state changes, step progress, diagnostics,
and clean termination without blocking the Qt event loop.
"""
from __future__ import annotations

import asyncio
from collections import deque
import datetime
import os
from pathlib import Path
import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal, Slot

from .profile import Step
from .session import StepResult
from .steam_profile import SteamProfile, TradingPaintsConfig, validate_steam_profile
from .steam_session import SteamSession
from .trading_paints.service import TradingPaintsService, TradingPaintsStatus


def default_socket_path() -> Path:
    """Return a secure, user-private socket path for the Steam broker."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime and os.path.isabs(runtime):
        base = Path(runtime) / "tuxgrid"
    else:
        state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
        base = Path(state) / "tuxgrid"
    base.mkdir(parents=True, mode=0o700, exist_ok=True)
    try:
        os.chmod(base, 0o700)
    except OSError:
        pass
    return base / "bridge.sock"


class _ObservableDeque(deque):
    def __init__(self, *args, on_append: Callable[[str], None] | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._on_append = on_append

    def append(self, x: str) -> None:
        super().append(x)
        if self._on_append:
            self._on_append(x)


class ObservableSteamSession(SteamSession):
    """SteamSession with hooks to stream state and step updates to the UI."""

    @classmethod
    def from_profile_observable(
        cls,
        profile: SteamProfile,
        socket_path: str | os.PathLike[str],
        *,
        on_state: Callable[[str], None] | None = None,
        on_step: Callable[[str, str, str], None] | None = None,
        on_diagnostic: Callable[[str], None] | None = None,
        on_trading_paints_status: Callable[[TradingPaintsStatus], None] | None = None,
        terminate_timeout: float = 2.0,
        auto_cleanup: bool | None = None,
        inhibit_screensaver: bool | None = None,
        trading_paints_service_factory: Callable[..., TradingPaintsService] | None = None,
        idle_inhibitor_factory: Callable[..., Any] | None = None,
    ) -> ObservableSteamSession:
        validate_steam_profile(profile)
        cleanup = profile.clean_up_on_exit if auto_cleanup is None else auto_cleanup
        inhibit = profile.inhibit_screensaver if inhibit_screensaver is None else inhibit_screensaver
        session = cls(
            profile.name,
            profile.app_id,
            profile.bridge_configuration(),
            socket_path,
            before=profile.before,
            after=profile.after,
            steam_executable=profile.steam_executable,
            ttl=profile.request_timeout,
            terminate_timeout=terminate_timeout,
            on_state=on_state,
            on_step=on_step,
            on_diagnostic=on_diagnostic,
            on_trading_paints_status=on_trading_paints_status,
            auto_cleanup=cleanup,
            inhibit_screensaver=inhibit,
            trading_paints=profile.trading_paints,
            trading_paints_service_factory=trading_paints_service_factory,
            idle_inhibitor_factory=idle_inhibitor_factory,
        )
        return session

    def __init__(
        self,
        name: str,
        app_id: str,
        configuration: dict[str, Any],
        socket_path: str | os.PathLike[str],
        *,
        before: tuple[Step, ...] = (),
        after: tuple[Step, ...] = (),
        steam_executable: str = "steam",
        ttl: float = 30.0,
        terminate_timeout: float = 2.0,
        on_state: Callable[[str], None] | None = None,
        on_step: Callable[[str, str, str], None] | None = None,
        on_diagnostic: Callable[[str], None] | None = None,
        on_trading_paints_status: Callable[[TradingPaintsStatus], None] | None = None,
        auto_cleanup: bool = False,
        inhibit_screensaver: bool = False,
        trading_paints: TradingPaintsConfig | None = None,
        trading_paints_service_factory: Callable[..., TradingPaintsService] | None = None,
        idle_inhibitor_factory: Callable[..., Any] | None = None,
    ):
        super().__init__(
            name,
            app_id,
            configuration,
            socket_path,
            before=before,
            after=after,
            steam_executable=steam_executable,
            ttl=ttl,
            terminate_timeout=terminate_timeout,
            auto_cleanup=auto_cleanup,
            inhibit_screensaver=inhibit_screensaver,
            trading_paints=trading_paints,
            trading_paints_service_factory=trading_paints_service_factory,
            idle_inhibitor_factory=idle_inhibitor_factory,
        )
        self._on_state = on_state
        self._on_step = on_step
        self._on_diagnostic = on_diagnostic
        self._on_trading_paints_status_cb = on_trading_paints_status
        # Wrap diagnostics with our notification deque
        self.diagnostics = _ObservableDeque(maxlen=200, on_append=self._on_diagnostic)

    def _state(self, state: str) -> None:
        super()._state(state)
        if self._on_state:
            self._on_state(state)

    def _notify_step(self, name: str, status: str, detail: str) -> None:
        if self._on_step:
            self._on_step(name, status, detail)

    def _on_trading_paints_status(self, status: TradingPaintsStatus) -> None:
        super()._on_trading_paints_status(status)
        if self._on_trading_paints_status_cb:
            self._on_trading_paints_status_cb(status)

    async def _step(self, step: Step) -> None:
        self._notify_step(step.name, "running", "Step executing...")
        try:
            await super()._step(step)
            # Find status in self.results
            found = False
            for res in reversed(self.results):
                if res.name == step.name:
                    detail = res.detail or "Process started and ready"
                    self._notify_step(step.name, res.state, detail)
                    found = True
                    break
            if not found:
                self._notify_step(step.name, "success", "Completed")
        except Exception as exc:
            self._notify_step(step.name, "failed", str(exc))
            raise


STATE_DESCRIPTIONS: dict[str, str] = {
    "idle": "Simulator is not running",
    "preflight": "Verifying profile prerequisites and files...",
    "starting": "Starting pre-launch companion applications...",
    "waiting_bridge": "Waiting for Steam bridge handoff...",
    "acknowledged": "Steam bridge accepted launch request; starting simulator...",
    "awaiting_end_confirmation": "Simulator is active. When done playing, confirm end session to clean up companions.",
    "uncertain": "Steam request was issued, but state is uncertain. Check Steam/game window, then confirm end session.",
    "stopping": "Shutting down owned companion applications...",
    "finished": "Session completed successfully and companion apps were stopped.",
    "cancelled": "Session was cancelled.",
    "failed": "Session failed.",
}


class SessionRunner(QObject):
    """QObject managing the lifecycle of an asynchronous Steam session."""

    stateChanged = Signal(str, str)         # state, description
    stepUpdated = Signal(str, str, str)     # step_name, status, detail
    diagnosticLogged = Signal(str)          # timestamped log message
    tradingPaintsStatusChanged = Signal(str, str, int, int, int)  # state, message, downloaded, skipped, errors
    sessionFinished = Signal(str)           # final outcome

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._session: ObservableSteamSession | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._current_state = "idle"
        self._is_active = False

    @property
    def is_active(self) -> bool:
        return self._is_active

    @property
    def state(self) -> str:
        return self._current_state

    def _emit_state(self, state: str) -> None:
        self._current_state = state
        desc = STATE_DESCRIPTIONS.get(state, f"Status: {state}")
        self.stateChanged.emit(state, desc)

    def _emit_diagnostic(self, message: str) -> None:
        now = datetime.datetime.now().strftime("%H:%M:%S")
        self.diagnosticLogged.emit(f"[{now}] {message}")

    def _emit_step(self, name: str, status: str, detail: str) -> None:
        self.stepUpdated.emit(name, status, detail)

    def _emit_trading_paints_status(self, status: TradingPaintsStatus) -> None:
        self.tradingPaintsStatusChanged.emit(
            status.state,
            status.message,
            status.downloaded_count,
            status.skipped_count,
            status.error_count,
        )

    def launch(self, profile: SteamProfile, socket_path: str | os.PathLike[str] | None = None,
               auto_cleanup: bool | None = None, *,
               trading_paints_service_factory: Callable[..., TradingPaintsService] | None = None,
               idle_inhibitor_factory: Callable[..., Any] | None = None) -> None:
        """Launch a Steam session in a dedicated background thread with its own asyncio loop."""
        if self._is_active:
            raise RuntimeError("A session is already running")

        validate_steam_profile(profile)
        sock = Path(socket_path) if socket_path is not None else default_socket_path()
        cleanup = profile.clean_up_on_exit if auto_cleanup is None else auto_cleanup

        self._is_active = True
        self._emit_state("preflight")
        self._emit_diagnostic(f"Preparing session for profile: '{profile.name}' (App ID: {profile.app_id})")

        def run_thread():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop

            try:
                self._session = ObservableSteamSession.from_profile_observable(
                    profile,
                    sock,
                    on_state=self._emit_state,
                    on_step=self._emit_step,
                    on_diagnostic=self._emit_diagnostic,
                    on_trading_paints_status=self._emit_trading_paints_status,
                    auto_cleanup=cleanup,
                    inhibit_screensaver=profile.inhibit_screensaver,
                    trading_paints_service_factory=trading_paints_service_factory,
                    idle_inhibitor_factory=idle_inhibitor_factory,
                )

                self._emit_diagnostic(f"Using broker socket: {sock}")
                outcome = loop.run_until_complete(self._session.run())
                self._emit_diagnostic(f"Session finished with outcome: {outcome}")
            except Exception as exc:
                outcome = "failed"
                self._emit_diagnostic(f"Session error: {type(exc).__name__}: {exc}")
                self._emit_state("failed")
            finally:
                loop.close()
                self._loop = None
                self._session = None
                self._is_active = False
                self.sessionFinished.emit(outcome)

        self._thread = threading.Thread(target=run_thread, daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        """Request cancellation of the startup sequence."""
        if not self._is_active or self._loop is None or self._session is None:
            return
        self._emit_diagnostic("User requested session cancellation")
        self._loop.call_soon_threadsafe(self._session.cancel)

    def end_session(self) -> None:
        """Confirm that the game has ended and owned companions may be cleaned up."""
        if not self._is_active or self._loop is None or self._session is None:
            return
        self._emit_diagnostic("User confirmed end of session; cleaning up owned companion processes")
        self._loop.call_soon_threadsafe(self._session.end_session)

    def wait_until_finished(self, timeout: float = 10.0) -> None:
        """Wait for the session thread to finish (used during testing or shutdown)."""
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
