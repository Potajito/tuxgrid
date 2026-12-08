"""Offscreen checks for the bridge install controls and controller state."""
import os
from pathlib import Path
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMetaObject, QObject
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication
import pytest

from tuxgrid import ui as ui_module
from tuxgrid.profile_repo import SteamProfileRepository
from tuxgrid.ui import MainWindow


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


def make_window(tmp_path, monkeypatch):
    default_bridge = tmp_path / "data" / "tuxgrid" / "bridge"
    monkeypatch.setattr(MainWindow, "_find_default_bridge", lambda _self: str(default_bridge))
    repo = SteamProfileRepository(profiles_dir=tmp_path / "profiles")
    window = MainWindow(store=repo.legacy_store, repo=repo)
    bundle = tmp_path / "appimage" / "tuxgrid-bridge"
    bundle.parent.mkdir()
    bundle.write_bytes(b"bundled bridge")
    bundle.chmod(0o755)
    monkeypatch.setattr(window, "_find_bundled_bridge", lambda: bundle)
    return window, default_bridge, bundle


def wait_for_install(window, qt_app):
    deadline = time.monotonic() + 5
    while window.bridgeInstalling and time.monotonic() < deadline:
        qt_app.processEvents()
        time.sleep(0.01)
    qt_app.processEvents()
    assert not window.bridgeInstalling, "bridge installation did not finish"


def fake_install(root, source):
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    installed = root / "releases" / "test" / "bin" / "tuxgrid-bridge"
    installed.parent.mkdir(parents=True, mode=0o700)
    installed.write_bytes(source.read_bytes())
    installed.chmod(0o700)
    (root / "bridge").symlink_to(Path("releases") / "test" / "bin" / "tuxgrid-bridge")


@pytest.mark.parametrize("button_name", ["installBridgeWarningButton", "installBridgeSetupButton"])
def test_bridge_install_buttons_start_install_and_update_path(tmp_path, monkeypatch, qt_app, button_name):
    window, default_bridge, bundle = make_window(tmp_path, monkeypatch)
    calls = []

    def install(root, source):
        calls.append((root, source))
        fake_install(root, source)

    monkeypatch.setattr(ui_module, "install_bundled_bridge", install)
    button = window.widget.rootObject().findChild(QObject, button_name)
    assert button is not None
    assert QMetaObject.invokeMethod(button, "click")
    wait_for_install(window, qt_app)

    assert len(calls) == 1
    assert calls[0] == (default_bridge.parent, bundle)
    assert window.bridgePath == str(default_bridge)
    assert window.bridgeInstalled is True
    assert "installed" in window.bridgeInstallStatus.lower()
    window.close()


def test_bridge_install_failure_is_exposed_to_qml(tmp_path, monkeypatch, qt_app):
    window, _default_bridge, _bundle = make_window(tmp_path, monkeypatch)

    def fail(_root, _source):
        raise PermissionError("private install directory is not writable")

    monkeypatch.setattr(ui_module, "install_bundled_bridge", fail)
    button = window.widget.rootObject().findChild(QObject, "installBridgeWarningButton")
    assert button is not None
    assert QMetaObject.invokeMethod(button, "click")
    wait_for_install(window, qt_app)

    assert window.bridgeInstalled is False
    assert "failed" in window.bridgeInstallStatus.lower()
    assert "not writable" in window.bridgeInstallStatus
    window.close()


def test_bridge_installed_tracks_configured_path_and_close_waits_for_install(tmp_path, monkeypatch, qt_app):
    window, _default_bridge, _bundle = make_window(tmp_path, monkeypatch)
    executable = tmp_path / "custom-bridge"
    executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    executable.chmod(0o700)
    window.setBridgePath(str(executable))
    assert window.bridgeInstalled is True

    executable.chmod(0o600)
    window.setBridgePath(str(executable))
    assert window.bridgeInstalled is False

    window._bridge_installing = True
    event = QCloseEvent()
    window.closeEvent(event)
    assert event.isAccepted() is False
    assert "still running" in window.bridgeInstallStatus
    window._bridge_installing = False
    window.close()
