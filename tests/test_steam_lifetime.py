import asyncio
import os
import subprocess
import sys

import pytest

from tuxgrid.steam_lifetime import BridgeLifetime


def test_pidfd_tracks_process_and_releases_handle():
    if not hasattr(os, "pidfd_open"):
        pytest.skip("pidfds unavailable")
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.15)"])
    try:
        observer = BridgeLifetime(os.pidfd_open(child.pid))
        async def observe():
            assert observer.tracking_available
            assert await asyncio.wait_for(observer.wait(), 3) == "bridge_exited"
        asyncio.run(observe())
        observer.close()
        assert not observer.tracking_available
    finally:
        child.wait(timeout=3)


def test_manual_end_without_pidfd_and_cancellation():
    async def observe():
        observer = BridgeLifetime(None)
        assert not observer.tracking_available
        task = asyncio.create_task(observer.wait())
        await asyncio.sleep(0)
        observer.end_manually()
        assert await asyncio.wait_for(task, 1) == "manual_end"
        observer.close()
        with pytest.raises(RuntimeError):
            await observer.wait()
        observer = BridgeLifetime(None)
        task = asyncio.create_task(observer.wait())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        observer.close()
    asyncio.run(observe())


def test_lost_monitor_requires_manual_end(monkeypatch):
    async def exercise():
        read_fd, write_fd = os.pipe()
        observer = BridgeLifetime(read_fd)
        loop = asyncio.get_running_loop()
        original = loop.add_reader
        def fail(*_args):
            raise OSError('monitor unavailable')
        monkeypatch.setattr(loop, 'add_reader', fail)
        try:
            assert await observer.wait() == 'monitor_lost'
            assert not observer.tracking_available
            observer.end_manually()
            assert await observer.wait() == 'manual_end'
        finally:
            monkeypatch.setattr(loop, 'add_reader', original)
            observer.close()
            os.close(write_fd)
    asyncio.run(exercise())
