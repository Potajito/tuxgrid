"""Conservative companion orchestration around a Steam bridge handoff.

Bridge acknowledgment and process exit are observations, not proof of game
readiness or completion. After Steam is invoked, cleanup requires a deliberate
manual end; this controller never terminates Steam or the bridge.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from .profile import Command, Profile, Step
from .session import Session, SessionCancelled, StepFailure, StepResult
from .steam_adapter import SteamLaunch
from .steam_profile import SteamProfile, validate_steam_profile
from .steam_session_lock import SteamSessionBusy, SteamSessionLock


class SteamSession(Session):
    """A one-shot session; cancel() and end_session() have distinct meanings.

    cancel() cancels startup but cannot withdraw a Steam request. end_session()
    is an explicit user confirmation that cleanup may proceed. Call both from
    the owning event loop and await run() before closing that loop.
    """
    @classmethod
    def from_profile(cls, profile: SteamProfile, socket_path: str | os.PathLike[str],
                     *, terminate_timeout: float = 2.0, auto_cleanup: bool | None = None) -> SteamSession:
        validate_steam_profile(profile)
        cleanup = profile.clean_up_on_exit if auto_cleanup is None else auto_cleanup
        return cls(profile.name, profile.app_id, profile.bridge_configuration(), socket_path,
                   before=profile.before, after=profile.after,
                   steam_executable=profile.steam_executable, ttl=profile.request_timeout,
                   terminate_timeout=terminate_timeout, auto_cleanup=cleanup)

    def __init__(self, name: str, app_id: str, configuration: dict[str, Any],
                 socket_path: str | os.PathLike[str], *, before: tuple[Step, ...] = (),
                 after: tuple[Step, ...] = (), steam_executable: str = "steam",
                 ttl: float = 30.0, terminate_timeout: float = 2.0, auto_cleanup: bool = False):
        # Reuse direct-session step validation and ownership-limited cleanup.
        super().__init__(Profile(name, Command("steam"), before=before, after=after),
                         terminate_timeout=terminate_timeout)
        self.app_id = app_id
        self.configuration = configuration
        self.socket_path = Path(socket_path)
        self.steam_executable = steam_executable
        self.ttl = ttl
        self._auto_cleanup = auto_cleanup
        self._launch: SteamLaunch | None = None
        self._manual_end = asyncio.Event()
        self.launch_result = None
        self.lifetime_observation: str | None = None
        self._owner_loop: asyncio.AbstractEventLoop | None = None
        self._recovery_available = False
        self._run_finished = False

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
