import asyncio
import os
from pathlib import Path
import sys

import pytest

from tuxgrid.steam_adapter import SteamLaunch


CONFIG = {"environment": {}, "wrappers": []}


def test_fake_steam_reaches_bridge(tmp_path):
    fake_steam = tmp_path / "steam"
    fake_steam.write_text('#!' + sys.executable + '\nimport os,sys\nos.environ["SteamAppId"] = sys.argv[1].rsplit("/", 1)[-1]\nos.execv(sys.executable, [sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", ' + repr(str(tmp_path / "socket")) + ', "--", sys.executable, "-c", "pass"])\n')
    fake_steam.chmod(0o700)
    old = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    try:
        launch = SteamLaunch("266410", CONFIG, tmp_path / "socket", steam_executable=str(fake_steam), ttl=2)
        result = asyncio.run(launch.run())
    finally:
        if old is None:
            os.environ.pop("PYTHONPATH", None)
        else:
            os.environ["PYTHONPATH"] = old
    assert result.state == "acknowledged"
    assert result.lifetime is not None
    result.lifetime.close()
    assert result.request_id == launch.request.request_id
    assert not (tmp_path / "socket").exists()


def test_timeout_and_cancellation_do_not_claim_game_running(tmp_path):
    async def run():
        launch = SteamLaunch("1", CONFIG, tmp_path / "s", steam_executable="/bin/true", ttl=0.08)
        result = await launch.run()
        assert result.state == "uncertain"
        launch = SteamLaunch("1", CONFIG, tmp_path / "s", steam_executable="/bin/true", ttl=2)
        task = asyncio.create_task(launch.run())
        await asyncio.sleep(0.05)
        launch.cancel()
        assert (await task).state == "uncertain"
    asyncio.run(run())


def test_missing_steam_executable_cleans_up_socket(tmp_path):
    launch = SteamLaunch("1", CONFIG, tmp_path / "s", steam_executable=str(tmp_path / "missing"))
    with pytest.raises(FileNotFoundError):
        asyncio.run(launch.run())
    assert not (tmp_path / "s").exists()


def test_expired_before_run_does_not_start_steam(tmp_path):
    launch = SteamLaunch("1", CONFIG, tmp_path / "s", steam_executable=str(tmp_path / "missing"), ttl=1)
    launch.request._deadline = 0
    assert asyncio.run(launch.run()).state == "expired"
    assert not (tmp_path / "s").exists()


@pytest.mark.parametrize("mode", ["expiry", "cancel"])
def test_delayed_bridge_can_still_run_fallback(tmp_path, monkeypatch, mode):
    import json
    import time

    marker = tmp_path / "marker"
    fallback = tmp_path / "fallback.json"
    fallback.write_text(json.dumps(CONFIG))
    steam = tmp_path / "steam"
    steam.write_text('#!' + sys.executable + '\nimport os,sys,time\ntime.sleep(0.3)\nos.environ["SteamAppId"] = "1"\nos.execv(sys.executable, [sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", ' + repr(str(tmp_path / "s")) + ', "--fallback", ' + repr(str(fallback)) + ', "--", sys.executable, "-c", ' + repr('from pathlib import Path; Path(' + repr(str(marker)) + ').touch()') + '])\n')
    steam.chmod(0o700)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    launch = SteamLaunch("1", CONFIG, tmp_path / "s", steam_executable=str(steam), ttl=0.08 if mode == "expiry" else 2)
    async def run():
        task = asyncio.create_task(launch.run())
        if mode == "cancel":
            await asyncio.sleep(0.05)
            launch.cancel()
        return await task
    assert asyncio.run(run()).state == "uncertain"
    deadline = time.monotonic() + 3
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert marker.exists()


def test_unavailable_pidfd_has_manual_end(tmp_path, monkeypatch):
    import tuxgrid.steam_broker as broker_module
    fake_steam = tmp_path / "steam"
    fake_steam.write_text('#!' + sys.executable + '\nimport os,sys\nos.environ["SteamAppId"] = "1"\nos.execv(sys.executable, [sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", ' + repr(str(tmp_path / "s")) + ', "--", sys.executable, "-c", "pass"])\n')
    fake_steam.chmod(0o700)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    def unavailable(*args):
        raise OSError("pidfd unavailable")
    monkeypatch.setattr(broker_module.os, "pidfd_open", unavailable)
    async def run():
        result = await SteamLaunch("1", CONFIG, tmp_path / "s", steam_executable=str(fake_steam), ttl=2).run()
        assert result.state == "acknowledged"
        assert not result.lifetime.tracking_available
        result.lifetime.end_manually()
        assert await result.lifetime.wait() == "manual_end"
        result.lifetime.close()
    asyncio.run(run())


def test_adapter_tracks_bridge_across_exec(tmp_path, monkeypatch):
    if not hasattr(os, "pidfd_open"):
        pytest.skip("pidfds unavailable")
    fake_steam = tmp_path / "steam"
    fake_steam.write_text('#!' + sys.executable + '\nimport os,sys\nos.environ["SteamAppId"] = "1"\nos.execv(sys.executable, [sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", ' + repr(str(tmp_path / "s")) + ', "--", sys.executable, "-c", "import time; time.sleep(0.3)"])\n')
    fake_steam.chmod(0o700)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    async def run():
        result = await SteamLaunch("1", CONFIG, tmp_path / "s", steam_executable=str(fake_steam), ttl=2).run()
        assert result.state == "acknowledged"
        assert result.lifetime.tracking_available
        assert await asyncio.wait_for(result.lifetime.wait(), 3) == "bridge_exited"
        result.lifetime.close()
    asyncio.run(run())


def test_failed_steam_request_reports_exit_without_claiming_definitive_failure(tmp_path):
    result = asyncio.run(SteamLaunch("1", CONFIG, tmp_path / "s", steam_executable="/bin/false", ttl=0.1).run())
    assert result.state == "uncertain"
    assert result.steam_request_exit_code == 1


def test_direct_adapters_for_same_app_cannot_overlap(tmp_path):
    from tuxgrid.steam_session_lock import SteamSessionBusy
    async def exercise():
        first = SteamLaunch("1", CONFIG, tmp_path / "one", steam_executable="/bin/true", ttl=2)
        task = asyncio.create_task(first.run())
        try:
            while not first.steam_request_issued:
                await asyncio.sleep(.01)
            second = SteamLaunch("1", CONFIG, tmp_path / "two", steam_executable="/bin/true", ttl=2)
            with pytest.raises(SteamSessionBusy):
                await second.run()
            assert not second.steam_request_issued
            first.cancel()
            assert (await task).state == "uncertain"
        finally:
            if not task.done():
                first.cancel()
                await task
    asyncio.run(exercise())
