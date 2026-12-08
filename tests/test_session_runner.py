import os
import sys
import time
import pytest

from PySide6.QtWidgets import QApplication

from tuxgrid.profile import Command, Readiness, Step
from tuxgrid.steam_profile import SteamProfile
from tuxgrid.session_runner import SessionRunner


@pytest.fixture(scope="module")
def qt_core():
    return QApplication.instance() or QApplication([])


def test_session_runner_lifecycle_signals_and_manual_end(tmp_path, qt_core):
    socket_path = tmp_path / "broker.sock"
    fake_steam = tmp_path / "fake-steam"
    fake_steam.write_text("#!/bin/sh\nexit 0\n")
    fake_steam.chmod(0o755)

    profile = SteamProfile(
        name="Test Runner",
        app_id="123",
        steam_executable=str(fake_steam),
        request_timeout=0.5,
    )

    runner = SessionRunner()
    states = []
    diagnostics = []
    finished = []

    runner.stateChanged.connect(lambda s, d: states.append(s))
    runner.diagnosticLogged.connect(lambda d: diagnostics.append(d))
    runner.sessionFinished.connect(lambda o: finished.append(o))

    runner.launch(profile, socket_path=socket_path)
    assert runner.is_active is True

    # Wait until state transitions to uncertain (since Steam was invoked but broker expired)
    for _ in range(50):
        qt_core.processEvents()
        time.sleep(0.05)
        if "uncertain" in states:
            break

    assert "uncertain" in states

    # User confirms end of session
    runner.end_session()
    runner.wait_until_finished(timeout=5.0)

    for _ in range(10):
        qt_core.processEvents()
        time.sleep(0.01)

    assert runner.is_active is False
    assert len(finished) == 1
    assert finished[0] == "failed"


def test_session_runner_cancel_before_steam_invoked(tmp_path, qt_core):
    socket_path = tmp_path / "broker.sock"
    fake_steam = tmp_path / "steam"
    fake_steam.write_text("#!/bin/sh\nexit 0\n")
    fake_steam.chmod(0o755)

    # Step with sleep command so it is running during cancellation
    profile = SteamProfile(
        name="Cancel Test",
        app_id="123",
        steam_executable=str(fake_steam),
        before=(Step("companion", Command("sleep", ("10",)), readiness=Readiness("delay", 10.0, timeout=10.0), stop_on_end=True),),
        request_timeout=5.0,
    )

    runner = SessionRunner()
    states = []
    finished = []
    runner.stateChanged.connect(lambda s, d: states.append(s))
    runner.sessionFinished.connect(lambda o: finished.append(o))

    runner.launch(profile, socket_path=socket_path)
    time.sleep(0.1)
    runner.cancel()
    runner.wait_until_finished(timeout=5.0)

    for _ in range(10):
        qt_core.processEvents()
        time.sleep(0.01)

    assert runner.is_active is False
    assert len(finished) == 1
    assert finished[0] == "cancelled"
