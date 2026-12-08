import asyncio
import os
from pathlib import Path
import sys

import pytest

from tuxgrid.profile import Command, Readiness, Step
from tuxgrid.steam_session import SteamSession


CONFIG = {"environment": {}, "wrappers": []}


def companion(tmp_path):
    marker = tmp_path / "ready"
    code = "import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch(); time.sleep(60)"
    return Step("companion", Command(sys.executable, ("-c", code, str(marker))),
                Readiness("path", str(marker), 2), stop_on_end=True)


def fake_steam(tmp_path, monkeypatch):
    path = tmp_path / "steam"
    path.write_text('#!' + sys.executable + '\nimport os,sys\nos.environ["SteamAppId"] = "1"\nos.execv(sys.executable, [sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", ' + repr(str(tmp_path / "s")) + ', "--", sys.executable, "-c", "pass"])\n')
    path.chmod(0o700)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    return str(path)


async def wait_state(session, state):
    async def wait():
        while session.state != state:
            await asyncio.sleep(0.01)
    await asyncio.wait_for(wait(), 3)


def test_bridge_exit_requires_manual_confirmation_before_cleanup(tmp_path, monkeypatch):
    steam = fake_steam(tmp_path, monkeypatch)
    session = SteamSession("test", "1", CONFIG, tmp_path / "s", before=(companion(tmp_path),), steam_executable=steam, ttl=2)
    async def exercise():
        task = asyncio.create_task(session.run())
        try:
            await wait_state(session, "uncertain")
            assert session.launch_result.state == "acknowledged"
            assert session.lifetime_observation == "bridge_exited"
            assert session._owned[0][0].returncode is None
            assert not task.done()
            session.end_session()
            assert await asyncio.wait_for(task, 2) == "finished"
            assert session._owned[0][0].returncode is not None
        finally:
            if not task.done():
                session.end_session()
                await task
    asyncio.run(exercise())


def test_bridge_exit_with_auto_cleanup_cleans_companions_automatically(tmp_path, monkeypatch):
    steam = fake_steam(tmp_path, monkeypatch)
    session = SteamSession("test", "1", CONFIG, tmp_path / "s", before=(companion(tmp_path),),
                           steam_executable=steam, ttl=2, auto_cleanup=True)
    async def exercise():
        task = asyncio.create_task(session.run())
        try:
            assert await asyncio.wait_for(task, 3) == "finished"
            assert session.launch_result.state == "acknowledged"
            assert session.lifetime_observation == "bridge_exited"
            assert session._owned[0][0].returncode is not None
            assert session.state == "finished"
        finally:
            if not task.done():
                session.end_session()
                await task
    asyncio.run(exercise())


def test_cancel_after_steam_handoff_keeps_companion_until_manual_end(tmp_path):
    session = SteamSession("test", "1", CONFIG, tmp_path / "s", before=(companion(tmp_path),), steam_executable="/bin/true", ttl=2)
    async def exercise():
        task = asyncio.create_task(session.run())
        try:
            while session._launch is None or not session._launch.steam_request_issued:
                await asyncio.sleep(0.01)
            session.cancel()
            await wait_state(session, "uncertain")
            assert session._owned[0][0].returncode is None
            session.end_session()
            assert await asyncio.wait_for(task, 2) == "cancelled"
            assert session._owned[0][0].returncode is not None
        finally:
            if not task.done():
                session.end_session()
                await task
    asyncio.run(exercise())


def test_required_failure_before_steam_cleans_owned_processes(tmp_path):
    failing = Step("fail", Command(str(tmp_path / "missing")))
    session = SteamSession("test", "1", CONFIG, tmp_path / "s", before=(companion(tmp_path), failing), steam_executable="/bin/true")
    assert asyncio.run(session.run()) == "failed"
    assert session._launch is None
    assert session._owned[0][0].returncode is not None


def test_external_task_cancellation_after_handoff_does_not_cleanup(tmp_path):
    session = SteamSession("test", "1", CONFIG, tmp_path / "s", before=(companion(tmp_path),), steam_executable="/bin/true", ttl=2)
    async def exercise():
        task = asyncio.create_task(session.run())
        while session._launch is None or not session._launch.steam_request_issued:
            await asyncio.sleep(0.01)
        task.cancel()
        try:
            with pytest.raises(asyncio.CancelledError):
                await task
            assert session.state == "uncertain"
            assert session._owned[0][0].returncode is None
            session.end_session()
            await asyncio.sleep(.05)
            # The cancelled run is gone; end_session() cannot resume cleanup.
            assert session._owned[0][0].returncode is None
            from tuxgrid.steam_session_lock import SteamSessionBusy, SteamSessionLock
            lock = SteamSessionLock(tmp_path, "1")
            try:
                with pytest.raises(SteamSessionBusy):
                    await session.confirm_end_and_cleanup_after_interruption()
                assert session._owned[0][0].returncode is None
            finally:
                lock.close()
            await session.confirm_end_and_cleanup_after_interruption()
            assert session._owned[0][0].returncode is not None
            assert session.state == "cancelled"
            with pytest.raises(RuntimeError):
                await session.confirm_end_and_cleanup_after_interruption()
        finally:
            process = session._owned[0][0]
            if process.returncode is None:
                process.kill()
                await process.wait()
    asyncio.run(exercise())


def test_after_companion_and_existing_marker_respect_cleanup_policy(tmp_path, monkeypatch):
    marker = tmp_path / "existing"
    marker.touch()
    skipped = Step("existing", Command(str(tmp_path / "must-not-start")), existing_path=str(marker), stop_on_end=True)
    after_marker = tmp_path / "after-ready"
    after = Step("after", Command(sys.executable, ("-c", "import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch(); time.sleep(60)", str(after_marker))),
                 Readiness("path", str(after_marker), 2), stop_on_end=True)
    steam = tmp_path / "steam"
    steam.write_text('#!' + sys.executable + '\nimport os,sys\nos.environ["SteamAppId"] = "1"\nos.execv(sys.executable, [sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", ' + repr(str(tmp_path / "s")) + ', "--", sys.executable, "-c", "import time; time.sleep(3)"])\n')
    steam.chmod(0o700)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    session = SteamSession("test", "1", CONFIG, tmp_path / "s", before=(skipped,), after=(after,), steam_executable=str(steam), ttl=2)
    async def exercise():
        task = asyncio.create_task(session.run())
        try:
            await wait_state(session, "awaiting_end_confirmation")
            assert [(r.name, r.state) for r in session.results] == [("existing", "existing"), ("steam", "acknowledged"), ("after", "ready")]
            assert session._owned[0][0].returncode is None
            session.end_session()
            assert await task == "finished"
            assert session._owned[0][0].returncode is not None
        finally:
            if not task.done():
                session.end_session()
                await task
    asyncio.run(exercise())


def test_after_required_failure_waits_for_confirmation(tmp_path, monkeypatch):
    steam = tmp_path / "steam"
    steam.write_text('#!' + sys.executable + '\nimport os,sys\nos.environ["SteamAppId"] = "1"\nos.execv(sys.executable, [sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", ' + repr(str(tmp_path / "s")) + ', "--", sys.executable, "-c", "import time; time.sleep(3)"])\n')
    steam.chmod(0o700)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    after = Step("fail", Command(str(tmp_path / "missing")))
    session = SteamSession("test", "1", CONFIG, tmp_path / "s", before=(companion(tmp_path),), after=(after,), steam_executable=str(steam), ttl=2)
    async def exercise():
        task = asyncio.create_task(session.run())
        try:
            await wait_state(session, "uncertain")
            assert session._owned[0][0].returncode is None
            session.end_session()
            assert await task == "failed"
            assert session._owned[0][0].returncode is not None
        finally:
            if not task.done():
                session.end_session()
                await task
    asyncio.run(exercise())


def test_duplicate_session_does_not_start_companions(tmp_path):
    first = SteamSession("first", "1", CONFIG, tmp_path / "s1", before=(companion(tmp_path),), steam_executable="/bin/true", ttl=2)
    second_marker = tmp_path / "second-started"
    second_step = Step("second", Command(sys.executable, ("-c", "import pathlib,sys; pathlib.Path(sys.argv[1]).touch()", str(second_marker))))
    second = SteamSession("second", "1", CONFIG, tmp_path / "s2", before=(second_step,), steam_executable="/bin/true", ttl=2)
    async def exercise():
        task = asyncio.create_task(first.run())
        try:
            while first._launch is None or not first._launch.steam_request_issued:
                await asyncio.sleep(.01)
            assert await second.run() == "failed"
            assert not second_marker.exists()
            assert any("already active" in line for line in second.diagnostics)
            first.cancel()
            await wait_state(first, "uncertain")
            retry = SteamSession("retry", "1", CONFIG, tmp_path / "s3", before=(second_step,), steam_executable="/bin/true")
            assert await retry.run() == "failed"
            assert not second_marker.exists()
            assert any("already active" in line for line in retry.diagnostics)
            first.end_session()
            assert await task == "cancelled"
        finally:
            if not task.done():
                first.end_session()
                await task
    asyncio.run(exercise())
