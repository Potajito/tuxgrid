"""Observe the bridge process, without inferring simulator readiness or exit."""
from __future__ import annotations

import asyncio
import os


class BridgeLifetime:
    """Own an optional pidfd and allow the user to end observation manually.

    A bridge exit is only a candidate session signal. Processes can detach or
    outlive wrappers, and a quick exit can also mean exec failed. This object
    never signals any process. Use close() when finished to release the pidfd.
    """
    def __init__(self, process_fd: int | None):
        self._fd = process_fd
        self._manual_end = asyncio.Event()
        self._closed = False
        self._waiting = False

    @property
    def tracking_available(self) -> bool:
        return self._fd is not None and not self._closed

    def end_manually(self) -> None:
        """Stop observation; call from the event-loop thread."""
        self._manual_end.set()

    async def wait(self) -> str:
        """Return 'bridge_exited', 'manual_end', or 'monitor_lost'."""
        if self._closed:
            raise RuntimeError("lifetime observer is closed")
        if self._waiting:
            raise RuntimeError("lifetime observer already has a waiter")
        self._waiting = True
        loop = asyncio.get_running_loop()
        exited = loop.create_future()
        fd = self._fd
        manual = asyncio.create_task(self._manual_end.wait())
        try:
            if fd is not None:
                try:
                    loop.add_reader(fd, lambda: not exited.done() and exited.set_result(None))
                except (OSError, ValueError, NotImplementedError):
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    self._fd = None
                    fd = None
                    return "monitor_lost"
            done, _ = await asyncio.wait((manual, exited), return_when=asyncio.FIRST_COMPLETED)
            return "manual_end" if manual in done else "bridge_exited"
        finally:
            if fd is not None:
                loop.remove_reader(fd)
            if not manual.done():
                manual.cancel()
            await asyncio.gather(manual, return_exceptions=True)
            if not exited.done():
                exited.cancel()
            self._waiting = False

    def close(self) -> None:
        """Release the handle after wait() has completed or been cancelled."""
        if self._waiting:
            raise RuntimeError("end and await the lifetime observer before closing")
        if not self._closed:
            if self._fd is not None:
                os.close(self._fd)
                self._fd = None
            self._closed = True
