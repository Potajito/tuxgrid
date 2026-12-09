"""Run a saved profile when Steam starts the bridge without a pending request."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
import os
from pathlib import Path
import signal
import sys
import threading
from typing import Any

from .idle_inhibit import IdleInhibitor
from .profile import Command, Profile
from .profile_repo import SteamProfileRepository
from .session import Session, StepFailure
from .steam_profile import SteamProfile
from .steam_session import TradingPaintsController
from .steam_session_lock import SteamSessionLock
from .trading_paints.service import TradingPaintsStatus


def matching_profile(app_id: str | None) -> SteamProfile | None:
    """Select only an unambiguous, valid saved profile for Steam's app ID."""
    if not app_id or not app_id.isascii() or not app_id.isdecimal():
        return None
    repository = SteamProfileRepository()
    entries = repository.list_profiles()
    if any(entry.get("corrupted") for entry in entries):
        return None
    matches = [entry for entry in entries if entry["app_id"] == app_id]
    if len(matches) != 1:
        return None
    try:
        return repository.load_profile(matches[0]["id"])
    except (OSError, ValueError):
        return None


class DirectSteamSession(Session):
    """Keep Steam's bridge alive while it owns the configured companion children."""

    def __init__(
        self,
        profile: Profile,
        *,
        terminate_timeout: float = 2.0,
        trading_paints_service_factory: Callable[..., Any] | None = None,
        idle_inhibitor_factory: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__(profile, terminate_timeout=terminate_timeout)
        self._trading_paints_service_factory = trading_paints_service_factory
        self._idle_inhibitor_factory = idle_inhibitor_factory
        self.trading_paints_status: TradingPaintsStatus | None = None

    def _on_trading_paints_status(self, status: TradingPaintsStatus) -> None:
        self.trading_paints_status = status

    def _on_trading_paints_diagnostic(self, message: str) -> None:
        self.diagnostics.append(message)
        print(f"tuxgrid-bridge: {message}", file=sys.stderr)

    async def cleanup_children(self) -> None:
        # Only signal children we started, never other processes sharing a Wine prefix.
        for process, stop in reversed(self._owned):
            if not stop:
                continue
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                continue
            # The wrapper can exit before its children, so waiting for the
            # wrapper alone says nothing about the rest of its process group.
            deadline = asyncio.get_running_loop().time() + self.terminate_timeout
            while asyncio.get_running_loop().time() < deadline:
                try:
                    os.killpg(process.pid, 0)
                except ProcessLookupError:
                    break
                await asyncio.sleep(0.05)
            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if process.returncode is None:
                await process.wait()

    async def run_steam_command(self, command: list[str], environment: dict[str, str],
                                profile: SteamProfile) -> int:
        game = None
        tp_controller: TradingPaintsController | None = None
        idle_inhibitor: Any | None = None
        loop = asyncio.get_running_loop()
        current_task = asyncio.current_task()
        sigterm_registered = False
        if threading.current_thread() is threading.main_thread() and current_task is not None:
            try:
                loop.add_signal_handler(signal.SIGTERM, current_task.cancel)
                sigterm_registered = True
            except (NotImplementedError, RuntimeError):
                sigterm_registered = False
        try:
            for step in profile.before:
                await self._step(step)
            game = await asyncio.create_subprocess_exec(*command, env=environment)
            if profile.inhibit_screensaver:
                factory = self._idle_inhibitor_factory or IdleInhibitor
                candidate = factory(reason=f"Simulator session active: {profile.name}")
                try:
                    acquired = bool(candidate.acquire())
                except Exception as exc:
                    self._on_trading_paints_diagnostic(
                        f"Desktop idle/screensaver inhibition unavailable: {exc}"
                    )
                else:
                    if acquired:
                        idle_inhibitor = candidate
                        backends = getattr(candidate, "active_backends", ())
                        suffix = f" ({', '.join(backends)})" if backends else ""
                        self._on_trading_paints_diagnostic(
                            f"Desktop idle/screensaver inhibition active{suffix}"
                        )
                    else:
                        detail = getattr(candidate, "last_error", None) or "no supported D-Bus backend"
                        self._on_trading_paints_diagnostic(
                            f"Desktop idle/screensaver inhibition unavailable: {detail}"
                        )
            if profile.trading_paints.enabled:
                tp_controller = TradingPaintsController(
                    app_id=profile.app_id,
                    config=profile.trading_paints,
                    environment=environment,
                    on_status=self._on_trading_paints_status,
                    on_diagnostic=self._on_trading_paints_diagnostic,
                    service_factory=self._trading_paints_service_factory,
                )
                if not tp_controller.start():
                    tp_controller = None
            game_wait = asyncio.create_task(game.wait())
            try:
                for step in profile.after:
                    task = asyncio.create_task(self._step(step))
                    try:
                        done, _ = await asyncio.wait((task, game_wait), return_when=asyncio.FIRST_COMPLETED)
                        if game_wait in done:
                            break
                        await task
                    except StepFailure as error:
                        print(f"tuxgrid-bridge: companion startup failed: {error}", file=sys.stderr)
                        break
                    finally:
                        if not task.done():
                            task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                return await game_wait
            finally:
                if not game_wait.done():
                    game_wait.cancel()
                await asyncio.gather(game_wait, return_exceptions=True)
        except (StepFailure, OSError, ValueError) as error:
            print(f"tuxgrid-bridge: session failed: {error}", file=sys.stderr)
            return 1
        finally:
            if sigterm_registered:
                try:
                    loop.remove_signal_handler(signal.SIGTERM)
                except (NotImplementedError, RuntimeError):
                    pass
            if idle_inhibitor is not None:
                try:
                    idle_inhibitor.release()
                except Exception:
                    pass
            if tp_controller is not None:
                await tp_controller.stop()
            # Game process exit is only a candidate lifetime signal, as in the UI.
            if game is None or (game.returncode is not None and profile.clean_up_on_exit):
                await self.cleanup_children()


def run(profile: SteamProfile, command: list[str], environment: dict[str, str],
        socket_path: str) -> int:
    directory = Path(socket_path).parent
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = SteamSessionLock(directory, profile.app_id)
    try:
        session = DirectSteamSession(Profile(profile.name, Command("steam"),
                                             before=profile.before, after=profile.after))
        try:
            return asyncio.run(session.run_steam_command(command, environment, profile))
        except asyncio.CancelledError:
            return 128 + signal.SIGTERM
        except KeyboardInterrupt:
            return 128 + signal.SIGINT
    finally:
        lock.close()
