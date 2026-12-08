"""Run a saved profile when Steam starts the bridge without a pending request."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import signal
import sys

from .profile import Command, Profile
from .profile_repo import SteamProfileRepository
from .session import Session, StepFailure
from .steam_profile import SteamProfile
from .steam_session_lock import SteamSessionLock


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
        try:
            for step in profile.before:
                await self._step(step)
            game = await asyncio.create_subprocess_exec(*command, env=environment)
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
                        print(f"sim-launcher-bridge: companion startup failed: {error}", file=sys.stderr)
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
            print(f"sim-launcher-bridge: session failed: {error}", file=sys.stderr)
            return 1
        finally:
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
        return asyncio.run(session.run_steam_command(command, environment, profile))
    finally:
        lock.close()
