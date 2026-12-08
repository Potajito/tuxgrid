"""Request a Steam launch and report bridge delivery, not game readiness.

This one-shot adapter does not track game lifetime or manage companions. An
acknowledged request may still fail to exec or start the game.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import threading
import time
from typing import Any

from .steam_broker import SteamBroker
from .steam_lifetime import BridgeLifetime
from .steam_request import SteamRequest
from .steam_session_lock import SteamSessionLock


@dataclass(frozen=True)
class SteamLaunchResult:
    state: str
    request_id: str
    lifetime: BridgeLifetime | None = None
    steam_request_exit_code: int | None = None


class SteamLaunch:
    """Arm one broker, request Steam to launch the app, and await the handshake.

    Cancellation is effective only before the broker commits a claim. Once
    committed, a missing acknowledgment is uncertain; callers must not infer
    game state or perform automatic cleanup from this result.
    """
    def __init__(self, app_id: str, configuration: dict[str, Any], socket_path: str | os.PathLike[str],
                 *, steam_executable: str = "steam", ttl: float = 30.0,
                 _session_lock: SteamSessionLock | None = None):
        self.request = SteamRequest(app_id, configuration, ttl)
        if not isinstance(steam_executable, str) or not steam_executable or "\0" in steam_executable:
            raise ValueError("invalid Steam executable")
        self.socket_path = Path(socket_path)
        self.steam_executable = steam_executable
        self.ttl = ttl
        self._cancel = asyncio.Event()
        self._used = False
        self.steam_request_issued = False
        self._session_lock = _session_lock

    def cancel(self) -> None:
        """Request cancellation from the event-loop thread."""
        self._cancel.set()
        self.request.cancel()

    async def run(self) -> SteamLaunchResult:
        if self._used:
            raise RuntimeError("SteamLaunch instances can only run once")
        self._used = True
        if self._cancel.is_set():
            return SteamLaunchResult("cancelled", self.request.request_id)
        if self.request.state == "expired":
            return SteamLaunchResult("expired", self.request.request_id)
        owns_lock = self._session_lock is None
        lock = self._session_lock or SteamSessionLock(self.socket_path.parent, self.request.app_id)
        if not lock.matches(self.socket_path.parent, self.request.app_id):
            raise ValueError("session lock does not match the app and runtime directory")
        try:
            return await self._run_with_lock()
        finally:
            if owns_lock:
                lock.close()

    async def _run_with_lock(self) -> SteamLaunchResult:
        broker = SteamBroker(self.socket_path, self.request)
        issued = False
        process = None
        completed = False
        process_fd = None
        try:
            broker.start()
            if self._cancel.is_set():
                self.request.cancel()
            elif self.request.state == "pending":
                # This is a handoff request, not the simulator process. Never
                # terminate it on cancellation; Steam may already be running.
                try:
                    process = subprocess.Popen(
                        [self.steam_executable, f"steam://rungameid/{self.request.app_id}"],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        close_fds=True,
                    )
                    issued = True
                    self.steam_request_issued = True
                except OSError:
                    self.request.cancel()
                    raise
                threading.Thread(target=process.wait, daemon=True, name="steam-request-reaper").start()
            deadline = time.monotonic() + self.ttl
            while self.request.state not in ("acknowledged", "uncertain", "expired", "cancelled"):
                if self._cancel.is_set() or time.monotonic() >= deadline:
                    self.request.cancel()
                    break
                await asyncio.sleep(0.02)
            completed = True
        finally:
            # The broker joins bounded client handlers before the final state is
            # read, so a partially delivered claim cannot be reported cancelled.
            close_task = asyncio.create_task(asyncio.to_thread(broker.close, take_process_handle=completed))
            try:
                process_fd = await asyncio.shield(close_task)
            except asyncio.CancelledError:
                process_fd = await close_task
                if process_fd is not None:
                    os.close(process_fd)
                raise
        state = self.request.state
        if state == "committed":
            self.request.delivery_failed()
            state = "uncertain"
        if issued and state in ("cancelled", "expired"):
            # The Steam request cannot be withdrawn. A delayed bridge may use
            # fallback after the broker is gone and still launch the game.
            state = "uncertain"
        lifetime = BridgeLifetime(process_fd) if state == "acknowledged" else None
        return SteamLaunchResult(state, self.request.request_id, lifetime,
                                 process.poll() if process is not None else None)
