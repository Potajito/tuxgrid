"""Offscreen tests for the desktop Steam profile editor and QtQuick UI."""
import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication
import pytest

from tuxgrid.profile import Command, Readiness, Step, Wrapper
from tuxgrid.profile_repo import SteamProfileRepository
from tuxgrid.steam_profile import SteamProfile, SteamProfileStore, TradingPaintsConfig
from tuxgrid.ui import MainWindow


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


def complete_profile() -> SteamProfile:
    return SteamProfile(
        name="Test iRacing",
        app_id="266410",
        environment={"EMPTY_VALUE": "", "REMOVE_ME": None, "RADV_PERFMODE": "high"},
        wrappers=(
            Wrapper("/usr/bin/bwrap", ("--ro-bind", "/path with spaces/hosts", "/etc/hosts", "--")),
            Wrapper("/home/user/bin/irffb-proton", ("--mode", "wheel with spaces")),
        ),
        before=(Step("wheel setup", Command("/opt/wheel setup", ("--device", "wheel 1"), env={"EMPTY_ARG": ""}),
                     Readiness("path", "/dev/input/irffb", 12), required=True, stop_on_end=True),),
        after=(Step("telemetry", Command("/opt/telemetry", ("--profile", "road course")),
                    Readiness("delay", 0.25, 5), required=False, stop_on_end=False),),
        steam_executable="/usr/bin/steam-client",
        request_timeout=42,
    )


def test_editor_round_trips_full_profile_and_argument_boundaries(tmp_path, qt_app):
    store = SteamProfileStore(tmp_path / "steam-profile.json")
    window = MainWindow(store=store)
    expected = complete_profile()

    window.load_profile(expected)
    assert window.profile_from_fields() == expected
    window.save_profile()

    assert store.load() == expected
    window.close()


def test_iracing_template_uses_supplied_host_paths(tmp_path, qt_app):
    store = SteamProfileStore(tmp_path / "steam-profile.json")
    window = MainWindow(store=store)
    hosts = str(tmp_path / "machine config" / "hosts")
    irffb = str(tmp_path / "machine tools" / "irffb-proton")

    window.apply_iracing_template(hosts_path=hosts, wrapper_path=irffb)
    profile = window.profile_from_fields()

    assert profile.app_id == "266410"
    assert hosts in [arg for wrapper in profile.wrappers for arg in wrapper.args]
    assert irffb in [wrapper.executable for wrapper in profile.wrappers]
    # Empty and unset values are distinct in the profile template as well.
    assert profile.environment.get("LD_PRELOAD", object()) == ""
    assert profile.environment.get("WINEDEBUG") == "+timestamp,fixme-all"
    # The template is intentionally marked as a change, which normally asks
    # before discarding it on window close.
    window._dirty = False
    window.close()


@pytest.mark.parametrize("invalid_document", [
    "{truncated",
    '{"version":2,"kind":"steam","profile":{}}\n',
    '{"version":1,"kind":"steam","profile":{"name":"old","app_id":"1","new_field":true}}\n',
])
def test_editor_save_preserves_invalid_or_newer_profile_file(tmp_path, qt_app, invalid_document):
    path = tmp_path / "steam-profile.json"
    path.write_text(invalid_document, encoding="utf-8")
    store = SteamProfileStore(path)
    window = MainWindow(store=store)
    window.load_profile(complete_profile())

    assert window.save_profile() is False
    assert "not saved" in window.status.text().lower()
    assert path.read_text(encoding="utf-8") == invalid_document
    window.close()


def test_ui_profile_list_create_duplicate_delete(tmp_path, qt_app):
    repo = SteamProfileRepository(profiles_dir=tmp_path / "profiles",
                                  legacy_file=tmp_path / "steam-profile.json")
    window = MainWindow(store=repo.legacy_store, repo=repo)

    # Initial profile list has default
    assert len(window.profilesList) >= 1

    # Create new profile
    window.newProfile("Assetto Corsa")
    assert window.currentProfileName == "Assetto Corsa"
    assert any(p["name"] == "Assetto Corsa" for p in window.profilesList)

    # Duplicate profile
    window.duplicateCurrentProfile("Assetto Corsa (Alt)")
    assert window.currentProfileName == "Assetto Corsa (Alt)"

    # Delete duplicate
    window.deleteCurrentProfile()
    assert not any(p["name"] == "Assetto Corsa (Alt)" for p in window.profilesList)
    window.close()


def test_ui_companion_and_wrapper_controls(tmp_path, qt_app):
    store = SteamProfileStore(tmp_path / "steam-profile.json")
    window = MainWindow(store=store)

    # Add companion before
    step_data = {
        "name": "TinyPedal",
        "command_executable": "/usr/bin/tinypedal",
        "command_args": ["--port", "8080"],
        "readiness_kind": "delay",
        "readiness_value": 1.5,
        "readiness_timeout": 15.0,
        "required": True,
        "stop_on_end": True,
    }
    window.addCompanionStep("before", step_data)
    assert len(window.currentProfileBefore) == 1
    assert window.currentProfileBefore[0]["name"] == "TinyPedal"

    # Update companion
    step_data["name"] = "TinyPedal Updated"
    window.updateCompanionStep("before", 0, step_data)
    assert window.currentProfileBefore[0]["name"] == "TinyPedal Updated"

    # Add wrapper
    w_data = {"executable": "/usr/bin/bwrap", "args": ["--dev-bind", "/", "/"]}
    window.addWrapper(w_data)
    assert len(window.currentProfileWrappers) == 1
    assert window.currentProfileWrappers[0]["executable"] == "/usr/bin/bwrap"

    # Remove wrapper
    window.removeWrapper(0)
    assert len(window.currentProfileWrappers) == 0

    # Remove companion
    window.removeCompanionStep("before", 0)
    assert len(window.currentProfileBefore) == 0
    window.close()


def test_ui_environment_controls(tmp_path, qt_app):
    store = SteamProfileStore(tmp_path / "steam-profile.json")
    window = MainWindow(store=store)

    window.addEnvVar("RADV_PERFMODE", "high")
    assert any(e["key"] == "RADV_PERFMODE" and e["value"] == "high" for e in window.currentProfileEnv)

    # Update to unset
    idx = [i for i, e in enumerate(window.currentProfileEnv) if e["key"] == "RADV_PERFMODE"][0]
    window.updateEnvValue(idx, "", True)
    assert window.currentProfileEnv[idx]["is_unset"] is True

    # Remove
    window.removeEnvVar(idx)
    assert not any(e["key"] == "RADV_PERFMODE" for e in window.currentProfileEnv)
    window.close()


def test_ui_preflight_and_setup_review_bundle(tmp_path, qt_app):
    store = SteamProfileStore(tmp_path / "steam-profile.json")
    window = MainWindow(store=store)
    window.load_profile(complete_profile())

    # Run preflight
    window.runPreflight()
    assert window.preflightStatus in ("pass", "warning", "error")
    assert len(window.preflightItems) > 0

    # Check generated launch options
    options = window.steamLaunchOptions
    assert "--socket" in options
    assert "%command%" in options

    # Create review bundle
    bundle_dir = tmp_path / "review-bundle"
    msg = window.generateReviewBundle(str(bundle_dir), "ORIGINAL_OPTIONS %command%")
    assert "Review bundle created" in msg
    assert (bundle_dir / "READY").exists()
    assert (bundle_dir / "original-options.txt").read_text() == "ORIGINAL_OPTIONS %command%"
    window.close()


def test_ui_derive_companion_name(tmp_path, qt_app):
    store = SteamProfileStore(tmp_path / "steam-profile.json")
    window = MainWindow(store=store)

    assert window.deriveCompanionName("/usr/bin/tinypedal") == "tinypedal"
    assert window.deriveCompanionName("/home/user/Applications/SimHub.AppImage") == "SimHub"
    assert window.deriveCompanionName("flatpak run com.obsproject.Studio") == "Studio"
    assert window.deriveCompanionName("/opt/crewchief/CrewChiefV4.exe") == "CrewChiefV4"
    assert window.deriveCompanionName("") == ""
    window.close()


def test_ui_merged_companions_controls_and_reordering(tmp_path, qt_app):
    store = SteamProfileStore(tmp_path / "steam-profile.json")
    window = MainWindow(store=store)

    # Add pre-launch companion
    window.addCompanion("before", {
        "name": "TinyPedal",
        "command_executable": "/usr/bin/tinypedal",
        "command_args": ["--port", "8080"],
    })
    # Add post-launch companion
    window.addCompanion("after", {
        "name": "SimHub",
        "command_executable": "/usr/bin/simhub",
        "command_args": [],
    })

    comps = window.currentProfileCompanions
    assert len(comps) == 2
    assert comps[0]["name"] == "TinyPedal"
    assert comps[0]["stage"] == "before"
    assert comps[1]["name"] == "SimHub"
    assert comps[1]["stage"] == "after"

    # Toggle stage of TinyPedal to "after"
    window.toggleCompanionStage("before", 0)
    comps = window.currentProfileCompanions
    assert len(comps) == 2
    assert comps[0]["name"] == "SimHub"
    assert comps[0]["stage"] == "after"
    assert comps[1]["name"] == "TinyPedal"
    assert comps[1]["stage"] == "after"

    # Update companion and switch stage back to "before"
    window.updateCompanion("after", 1, "before", {
        "name": "TinyPedal (Pre)",
        "command_executable": "/usr/bin/tinypedal",
        "command_args": ["--tray"],
    })
    comps = window.currentProfileCompanions
    assert len(comps) == 2
    assert comps[0]["name"] == "TinyPedal (Pre)"
    assert comps[0]["stage"] == "before"
    assert comps[1]["name"] == "SimHub"
    assert comps[1]["stage"] == "after"

    # Reorder in unified list: move SimHub up from after into before
    window.moveCompanionInUnifiedList(1, -1)
    comps = window.currentProfileCompanions
    assert len(comps) == 2
    assert comps[0]["name"] == "TinyPedal (Pre)"
    assert comps[0]["stage"] == "before"
    assert comps[1]["name"] == "SimHub"
    assert comps[1]["stage"] == "before"

    # Remove companion
    window.removeCompanion("before", 0)
    assert len(window.currentProfileCompanions) == 1
    window.close()


def test_ui_wrapper_reordering(tmp_path, qt_app):
    store = SteamProfileStore(tmp_path / "steam-profile.json")
    window = MainWindow(store=store)

    window.addWrapper({"executable": "/usr/bin/bwrap", "args": ["--dev-bind", "/", "/"]})
    window.addWrapper({"executable": "/opt/irffb-proton", "args": ["--mode", "wheel"]})

    assert len(window.currentProfileWrappers) == 2
    assert window.currentProfileWrappers[0]["executable"] == "/usr/bin/bwrap"
    assert window.currentProfileWrappers[1]["executable"] == "/opt/irffb-proton"

    # Reorder wrappers: move bwrap down
    window.moveWrapperStep(0, 1)
    assert window.currentProfileWrappers[0]["executable"] == "/opt/irffb-proton"
    assert window.currentProfileWrappers[1]["executable"] == "/usr/bin/bwrap"

    # Move bwrap back up
    window.moveWrapperStep(1, -1)
    assert window.currentProfileWrappers[0]["executable"] == "/usr/bin/bwrap"
    assert window.currentProfileWrappers[1]["executable"] == "/opt/irffb-proton"
    window.close()


def test_ui_recommended_env_presets(tmp_path, qt_app):
    store = SteamProfileStore(tmp_path / "steam-profile.json")
    window = MainWindow(store=store)

    recommended = window.recommendedEnvVars
    assert len(recommended) >= 5
    radv = [r for r in recommended if r["key"] == "RADV_PERFMODE"][0]
    assert radv["value"] == "high"

    wayland = [r for r in recommended if r["key"] == "PROTON_ENABLE_WAYLAND"][0]
    assert wayland["value"] == "1"

    # Apply preset
    window.applyEnvPreset(radv["key"], radv["value"])
    assert any(e["key"] == "RADV_PERFMODE" and e["value"] == "high" for e in window.currentProfileEnv)
    window.applyEnvPreset(wayland["key"], wayland["value"])
    assert any(e["key"] == "PROTON_ENABLE_WAYLAND" and e["value"] == "1" for e in window.currentProfileEnv)
    window.close()


def test_ui_create_profile_from_wizard(tmp_path, qt_app):
    repo = SteamProfileRepository(profiles_dir=tmp_path / "profiles",
                                  legacy_file=tmp_path / "steam-profile.json")
    window = MainWindow(store=repo.legacy_store, repo=repo)

    wizard_payload = {
        "name": "Wizard iRacing",
        "app_id": "266410",
        "steam_executable": "",
        "request_timeout": 45.0,
        "wrappers": [
            {"executable": "/usr/bin/bwrap", "args": ["--ro-bind", "/etc/hosts", "/etc/hosts"]},
            {"executable": "/opt/irffb-proton", "args": []},
        ],
        "before": [
            {
                "name": "TinyPedal",
                "command_executable": "/usr/bin/tinypedal",
                "command_args": ["--tray"],
                "readiness_kind": "delay",
                "readiness_value": 1.0,
                "readiness_timeout": 10.0,
                "required": True,
                "stop_on_end": True,
            }
        ],
        "after": [
            {
                "name": "SimHub",
                "command_executable": "/usr/bin/simhub",
                "command_args": [],
                "readiness_kind": "started",
                "readiness_timeout": 20.0,
                "required": False,
                "stop_on_end": True,
            }
        ],
        "environment": [
            {"key": "RADV_PERFMODE", "value": "high", "is_unset": False},
            {"key": "LD_PRELOAD", "value": "", "is_unset": False},
            {"key": "REMOVED_VAR", "value": "", "is_unset": True},
        ],
    }

    pid = window.createProfileFromWizard(wizard_payload)
    assert pid is not None
    assert window.currentProfileName == "Wizard iRacing"
    assert window.currentProfileAppId == "266410"
    assert window.currentProfileTimeout == 45.0

    # Wrappers check
    assert len(window.currentProfileWrappers) == 2
    assert window.currentProfileWrappers[0]["executable"] == "/usr/bin/bwrap"

    # Companions check
    comps = window.currentProfileCompanions
    assert len(comps) == 2
    assert comps[0]["name"] == "TinyPedal"
    assert comps[0]["stage"] == "before"
    assert comps[1]["name"] == "SimHub"
    assert comps[1]["stage"] == "after"

    # Environment check: LD_PRELOAD is empty string, REMOVED_VAR is None (unset)
    env = window.profile_from_fields().environment
    assert env.get("RADV_PERFMODE") == "high"
    assert env.get("LD_PRELOAD") == ""
    assert env.get("REMOVED_VAR") is None

    # Verify repository saved it
    saved_profile = repo.load_profile(pid)
    assert saved_profile.name == "Wizard iRacing"
    assert saved_profile.app_id == "266410"
    assert len(saved_profile.before) == 1
    assert len(saved_profile.after) == 1
    assert len(saved_profile.wrappers) == 2
    window.close()


def test_ui_window_icon_and_qml_components(tmp_path, qt_app):
    repo = SteamProfileRepository(profiles_dir=tmp_path / "profiles")
    window = MainWindow(store=repo.legacy_store, repo=repo)
    assert not window.windowIcon().isNull()
    assert not window.widget.errors()

    # Verify at minimum window size (850, 680)
    window.resize(850, 680)
    qt_app.processEvents()

    # Switch across main tabs
    for idx in range(4):
        window.widget.engine().evaluate(f"mainStack.currentIndex = {idx}")
        qt_app.processEvents()
        assert not window.widget.errors()

    window.close()


def test_ui_environment_tab_geometry_and_styling(tmp_path, qt_app):
    from PySide6.QtQuick import QQuickItem
    repo = SteamProfileRepository(profiles_dir=tmp_path / "profiles")
    window = MainWindow(store=repo.legacy_store, repo=repo)
    window.resize(850, 680)
    qt_app.processEvents()

    # Navigate to Profiles -> Environment subtab
    window.widget.engine().evaluate("mainStack.currentIndex = 1; editorTabs.currentIndex = 3")
    qt_app.processEvents()
    assert not window.widget.errors()

    # Verify no visible item outside flickables exceeds window width (850)
    root = window.widget.rootObject()
    items = [c for c in root.findChildren(QQuickItem) if c.isVisible() and c.width() > 850]
    for it in items:
        p = it.parentItem()
        in_flick = False
        while p:
            if "Flickable" in p.metaObject().className() or "ScrollView" in p.metaObject().className():
                in_flick = True
                break
            p = p.parentItem()
        assert in_flick, f"Visible item outside scroll view exceeds window width: {it}"

    window.close()


def test_ui_desktop_file_support(tmp_path, qt_app):
    desktop_file = tmp_path / "crewchief.desktop"
    desktop_file.write_text("""[Desktop Entry]
Name=Crew Chief V4
Exec=/opt/crewchief/CrewChiefV4.exe --mode=race %u
Icon=crewchief
""")
    window = MainWindow()
    parsed = window.parseDesktopFile(str(desktop_file))
    assert parsed["name"] == "Crew Chief V4"
    assert parsed["executable"] == "/opt/crewchief/CrewChiefV4.exe"
    assert parsed["args"] == ["--mode=race"]

    derived = window.deriveCompanionName(str(desktop_file))
    assert derived == "Crew Chief V4"
    window.close()


def test_ui_qt_to_kdialog_filter():
    from tuxgrid.ui import _qt_to_kdialog_filter
    q_filter = "Desktop Applications (*.desktop);;All Files (*)"
    res = _qt_to_kdialog_filter(q_filter)
    assert "*.desktop | Desktop Applications" in res
    assert "* | All Files" in res


def test_ui_confirm_discard_dialog_dark_styling(qt_app):
    from tuxgrid.ui import ConfirmDiscardDialog
    dlg = ConfirmDiscardDialog(None, "Test Profile")
    assert dlg.windowTitle() == "Unsaved Changes"
    assert "background-color: #141722" in dlg.styleSheet()
    assert "color: #00b4d8" in dlg.styleSheet()
    dlg.close()


def test_ui_known_applications_discovery(tmp_path, qt_app):
    window = MainWindow()
    # Test with custom tmp_path containing desktop entries
    app1 = tmp_path / "tinypedal.desktop"
    app1.write_text("""[Desktop Entry]
Type=Application
Name=TinyPedal
Comment=Overlay for Racing Simulator
Exec=env DESKTOPINTEGRATION=1 /opt/tinypedal.appimage --tray
Icon=tinypedal
""")
    app2 = tmp_path / "crewchief.desktop"
    app2.write_text("""[Desktop Entry]
Type=Application
Name=Crew Chief V4
Exec=/opt/crewchief/CrewChiefV4.exe
Path=/opt/crewchief
""")
    apps = window.getKnownApplicationsFromDir(str(tmp_path))
    assert len(apps) == 2
    assert apps[0]["name"] == "Crew Chief V4"
    assert apps[0]["executable"] == "/opt/crewchief/CrewChiefV4.exe"
    assert apps[0]["cwd"] == "/opt/crewchief"
    assert apps[1]["name"] == "TinyPedal"
    assert apps[1]["executable"] == "/opt/tinypedal.appimage"
    assert apps[1]["args"] == ["--tray"]
    assert apps[1]["env"] == {"DESKTOPINTEGRATION": "1"}

    # Also verify default getKnownApplications() returns a list
    installed = window.getKnownApplications()
    assert isinstance(installed, list)
    window.close()


def test_ui_known_apps_dialog_and_companion_integration(tmp_path, qt_app):
    from PySide6.QtQml import QQmlComponent
    from PySide6.QtCore import QUrl

    repo = SteamProfileRepository(profiles_dir=tmp_path / "profiles")
    window = MainWindow(store=repo.legacy_store, repo=repo)
    engine = window.widget.engine()

    # Verify no QML load errors in main window with KnownAppsDialog instantiated
    assert not window.widget.errors()

    # Test CompanionDialog openForAddWithApp
    comp_comp = QQmlComponent(engine, QUrl(str(Path(__file__).resolve().parent.parent / "src" / "tuxgrid" / "qml" / "CompanionDialog.qml")))
    comp_dlg = comp_comp.create()
    assert comp_dlg is not None

    test_app = {
        "name": "TinyPedal",
        "executable": "/home/user/AppImages/tinypedal.appimage",
        "args": ["--tray", "--port", "8080"],
        "cwd": "/home/user",
    }
    comp_dlg.openForAddWithApp("before", test_app)
    assert comp_dlg.property("stepName") == "TinyPedal"
    assert comp_dlg.property("executable") == "/home/user/AppImages/tinypedal.appimage"
    assert comp_dlg.property("args") == "--tray --port 8080"
    assert comp_dlg.property("cwd") == "/home/user"
    assert comp_dlg.property("selectedStage") == "before"

    # Test KnownAppsDialog component, filtering, and selection
    known_comp = QQmlComponent(engine, QUrl(str(Path(__file__).resolve().parent.parent / "src" / "tuxgrid" / "qml" / "KnownAppsDialog.qml")))
    known_dlg = known_comp.create()
    assert known_dlg is not None

    apps = [
        {"name": "TinyPedal", "executable": "/opt/tinypedal.appimage", "comment": "Telemetry overlay", "filename": "tinypedal.desktop"},
        {"name": "Crew Chief V4", "executable": "/opt/crewchief.exe", "comment": "Spotter", "filename": "crewchief.desktop"},
        {"name": "Discord", "executable": "flatpak run com.discordapp.Discord", "comment": "Chat", "filename": "discord.desktop"},
    ]
    known_dlg.setProperty("allApps", apps)
    known_dlg.updateFilter()

    # Search filter
    known_dlg.setProperty("searchText", "crew")
    known_dlg.updateFilter()
    val = known_dlg.property("filteredModel")
    filtered = val.toVariant() if hasattr(val, "toVariant") else val
    assert len(filtered) == 1
    assert filtered[0]["name"] == "Crew Chief V4"

    # Selection through chooseApp emits appSelected signal
    chosen = []
    known_dlg.appSelected.connect(lambda app: chosen.append(app.toVariant() if hasattr(app, "toVariant") else app))
    known_dlg.chooseApp(filtered[0])
    assert len(chosen) == 1
    assert chosen[0]["name"] == "Crew Chief V4"
    assert chosen[0]["executable"] == "/opt/crewchief.exe"

    window.close()


def test_ui_split_and_join_arguments(tmp_path, qt_app):
    repo = SteamProfileRepository(profiles_dir=tmp_path / "profiles")
    window = MainWindow(store=repo.legacy_store, repo=repo)

    args = ["--flag", "C:\\Program Files\\App\\app.exe", "simple"]
    joined = window.joinArguments(args)
    # The path with spaces should be quoted
    assert "'C:\\Program Files\\App\\app.exe'" in joined or '"C:\\Program Files\\App\\app.exe"' in joined

    split_back = window.splitArguments(joined)
    assert split_back == args

    # Empty and whitespace handling
    assert window.splitArguments("") == []
    assert window.splitArguments("   ") == []
    assert window.joinArguments([]) == ""

    # Unclosed quote fallback
    fallback_split = window.splitArguments('arg1 "unclosed quote')
    assert "arg1" in fallback_split

    window.close()


def test_ui_clean_up_on_exit_property_and_save(tmp_path, qt_app):
    repo = SteamProfileRepository(profiles_dir=tmp_path / "profiles")
    window = MainWindow(store=repo.legacy_store, repo=repo)

    # Initial profile defaults clean_up_on_exit to True
    assert window.currentProfileCleanUpOnExit is True

    # Toggle to False
    window.updateCleanUpOnExit(False)
    assert window.currentProfileCleanUpOnExit is False
    assert window.isDirty is True

    # Save profile and verify persistence
    window.save_profile()
    assert window.isDirty is False

    # Reload from repo
    loaded = repo.load_profile(window.currentProfileId)
    assert loaded.clean_up_on_exit is False

    # Toggle back to True
    window.updateCleanUpOnExit(True)
    assert window.currentProfileCleanUpOnExit is True
    window.save_profile()
    assert repo.load_profile(window.currentProfileId).clean_up_on_exit is True

    window.close()


def test_ui_header_version_display(tmp_path, qt_app):
    from tuxgrid import __version__
    repo = SteamProfileRepository(profiles_dir=tmp_path / "profiles")
    window = MainWindow(store=repo.legacy_store, repo=repo)

    # Core window properties
    assert window.appVersion == __version__
    assert window.appVersionTag == f"v{__version__}"
    assert window.version == __version__
    assert window.version_tag == f"v{__version__}"
    assert window.version_label.text() == f"v{__version__}"
    assert not window.widget.errors()

    # QML header brand layout inspection
    root = window.widget.rootObject()
    version_item = root.findChild(QObject, "versionText")
    assert version_item is not None
    assert version_item.property("text") == f"v{__version__}"
    assert version_item.property("versionNumber") == __version__

    window.close()


def test_ui_header_version_environment_override(monkeypatch, tmp_path, qt_app):
    monkeypatch.setenv("TUXGRID_VERSION", "0.9")
    import importlib
    import tuxgrid
    import tuxgrid.ui
    importlib.reload(tuxgrid)
    importlib.reload(tuxgrid.ui)

    repo = tuxgrid.profile_repo.SteamProfileRepository(profiles_dir=tmp_path / "profiles")
    window = tuxgrid.ui.MainWindow(store=repo.legacy_store, repo=repo)

    try:
        assert window.appVersion == "0.9"
        assert window.appVersionTag == "v0.9"
        root = window.widget.rootObject()
        version_item = root.findChild(QObject, "versionText")
        assert version_item is not None
        assert version_item.property("text") == "v0.9"
        assert version_item.property("versionNumber") == "0.9"
    finally:
        window.close()
        monkeypatch.delenv("TUXGRID_VERSION", raising=False)
        importlib.reload(tuxgrid)
        importlib.reload(tuxgrid.ui)





def test_managed_appimage_import_and_update_work_off_ui_thread(tmp_path, qt_app, monkeypatch):
    import time
    from tuxgrid import appimage_manager as manager

    store = SteamProfileStore(tmp_path / "steam-profile.json")
    window = MainWindow(store=store)
    source = tmp_path / "irFFB-0.1-x86_64.AppImage"
    source.write_bytes(b"source")
    target = tmp_path / "irFFB.AppImage"
    config_data = {"repo": "owner/irffb", "pattern": "irFFB-*-x86_64.AppImage", "prerelease": False, "release": "latest"}
    configs = {}

    def install(path, name):
        assert path == source and name == "irFFB"
        target.write_bytes(b"imported")
        return target

    monkeypatch.setattr(manager, "install_managed_appimage", install)
    monkeypatch.setattr(manager, "save_github_config", lambda path, config: configs.update({path: config}))
    monkeypatch.setattr(manager, "load_github_config", lambda path: configs.get(path))
    candidate = manager.GithubUpdate(123, "irFFB-0.2-x86_64.AppImage", "v0.2", None,
                                     "https://github.com/owner/irffb/releases/download/v0.2/file", 42, None, None)
    monkeypatch.setattr(manager, "check_github_update", lambda path, config: candidate)
    installed = []
    monkeypatch.setattr(manager, "update_managed_appimage", lambda path, update: installed.append((path, update)))
    events = []
    window.managedAppImageFinished.connect(lambda *args: events.append(args))

    def finish():
        deadline = time.monotonic() + 5
        while window._appimage_task is not None and time.monotonic() < deadline:
            qt_app.processEvents()
            time.sleep(0.005)
        qt_app.processEvents()
        assert window._appimage_task is None

    assert window.importManagedAppImage(str(source), "irFFB", config_data)
    finish()
    assert events[-1][:3] == (str(target), "import", True)
    assert window.checkManagedAppImage(str(target), config_data)
    finish()
    assert events[-1][2] and events[-1][4]
    assert "v0.2" in events[-1][3]
    assert window.updateManagedAppImage(str(target))
    finish()
    assert installed == [(target, candidate)]
    assert events[-1][:3] == (str(target), "update", True)
    assert not window.widget.errors()
    window.close()


def test_adopt_appimage_manages_selected_file_and_enables_embedded_updates(tmp_path, qt_app, monkeypatch):
    import time
    from appimage_fixture import make_appimage
    from tuxgrid import appimage_manager as manager

    store = SteamProfileStore(tmp_path / "steam-profile.json")
    window = MainWindow(store=store)
    managed_dir = tmp_path / "managed"
    monkeypatch.setattr(manager, "_default_managed_dir", lambda: managed_dir)
    events = []
    window.appImageAdopted.connect(lambda *args: events.append(args))

    def finish():
        deadline = time.monotonic() + 5
        while window._appimage_task is not None and time.monotonic() < deadline:
            qt_app.processEvents()
            time.sleep(0.005)
        qt_app.processEvents()
        assert window._appimage_task is None
        assert window.widget.errors() == []

    assert window.deriveCompanionName("/home/user/Downloads/irFFB-0.3-x86_64(2).AppImage") == "irFFB"
    assert window.deriveCompanionName("/home/user/Downloads/SimHub.AppImage") == "SimHub"
    assert window.deriveCompanionName("/opt/tools/CrewChiefV4.exe") == "CrewChiefV4"

    assert not window.adoptAppImage(str(tmp_path / "tool.sh"))
    plain = tmp_path / "plain.AppImage"
    plain.write_bytes(b"not an appimage")
    assert window.adoptAppImage(str(plain))
    finish()
    assert events[-1][2] is False and events[-1][4] is False
    assert "not an ELF AppImage" in events[-1][3]
    assert not managed_dir.exists()

    with_source = make_appimage(
        tmp_path / "irFFB-0.3-x86_64(2).AppImage",
        "gh-releases-zsync|owner|irffb|latest|irFFB-*-x86_64.AppImage.zsync",
    )
    assert window.adoptAppImage(str(with_source))
    finish()
    source, managed, ok, message, needs_source = events[-1]
    assert (source, ok, needs_source) == (str(with_source.resolve()), True, False)
    assert managed == str(managed_dir / "irFFB.AppImage")
    assert Path(managed).read_bytes() == with_source.read_bytes()
    assert os.access(managed, os.X_OK)
    assert manager.load_github_config(managed) == manager.GithubUpdateConfig(
        "owner/irffb", "irFFB-*-x86_64.AppImage", False, "latest"
    )
    info = window.inspectManagedAppImage(managed)
    assert info["managed"] and info["name"] == "irFFB" and info["repo"] == "owner/irffb"

    # Selecting the same file again, or the managed copy itself, keeps the stable path.
    assert window.adoptAppImage(str(with_source))
    finish()
    assert events[-1][1] == managed and events[-1][2]
    assert not window.adoptAppImage(managed)
    finish()

    without_source = make_appimage(tmp_path / "SimHub-2.0.11-linux-x86_64.AppImage")
    assert window.adoptAppImage(str(without_source))
    finish()
    assert events[-1][1] == str(managed_dir / "SimHub.AppImage")
    assert events[-1][4] is True and "No GitHub update source" in events[-1][3]
    assert manager.load_github_config(events[-1][1]) is None

    (tmp_path / "elsewhere").mkdir()
    different_build = make_appimage(
        tmp_path / "elsewhere" / "irFFB-0.4-x86_64.AppImage",
        "gh-releases-zsync|owner|irffb|latest|irFFB-0.4-x86_64.AppImage",
    )
    assert window.adoptAppImage(str(different_build))
    finish()
    assert events[-1][2] is False and "Manage AppImage" in events[-1][3]
    assert Path(managed).read_bytes() == with_source.read_bytes()

    window._appimage_task = object()
    assert not window.adoptAppImage(str(different_build))
    assert events[-1][2] is False and "Wait for the running session" in events[-1][3]
    window._appimage_task = None
    window.close()


def _qml_object_with_property(root, name):
    """The QML-declared object, ``root`` included, that has a property ``name``."""
    if root.metaObject().indexOfProperty(name) >= 0:
        return root
    for child in root.children():
        found = _qml_object_with_property(child, name)
        if found is not None:
            return found
    return None


def test_companion_dialog_and_wizard_adopt_selected_appimages(tmp_path, qt_app, monkeypatch):
    import time
    from appimage_fixture import make_appimage
    from tuxgrid import appimage_manager as manager

    repo = SteamProfileRepository(profiles_dir=tmp_path / "profiles")
    window = MainWindow(store=repo.legacy_store, repo=repo)
    managed_dir = tmp_path / "managed"
    monkeypatch.setattr(manager, "_default_managed_dir", lambda: managed_dir)
    assert not window.widget.errors()

    def pump():
        for _ in range(5):
            qt_app.processEvents()
            time.sleep(0.005)
        assert window.widget.errors() == []

    root = window.widget.rootObject()
    managed_dialog = _qml_object_with_property(root, "onPathSelected")
    wizard = _qml_object_with_property(root, "lastAutoCompanionName")
    companion = _qml_object_with_property(root, "lastAutoName")
    wizard_binary = next(
        child for child in wizard.findChildren(QObject)
        if child.property("placeholderText") == "Executable, AppImage, .desktop, or Flatpak command"
    )

    def select(dialog, path):
        """Run what the Browse button runs for a picked file; return whether an import ran."""
        dialog.adoptAppImage(str(path))
        ran = bool(dialog.property("adopting"))
        deadline = time.monotonic() + 5
        while dialog.property("adopting") and time.monotonic() < deadline:
            pump()
        assert not dialog.property("adopting")
        return ran

    def fields(dialog):
        if dialog is companion:
            return companion.property("executable"), companion.property("stepName")
        return wizard_binary.property("text"), None

    for dialog in (companion, wizard):
        if dialog is companion:
            companion.openForAdd("before")
        else:
            wizard.openWizard()
        pump()
        assert dialog.property("visible")
        assert not select(dialog, managed_dir / "missing.AppImage")

        with_source = make_appimage(
            tmp_path / "irFFB-0.3-x86_64(2).AppImage",
            "gh-releases-zsync|owner|irffb|latest|irFFB-*-x86_64.AppImage.zsync",
        )
        assert select(dialog, with_source)
        executable, name = fields(dialog)
        assert executable == str(managed_dir / "irFFB.AppImage")
        if dialog is companion:
            assert name == "irFFB"
        assert dialog.property("appImageNote").endswith("Updates from GitHub are configured.")
        assert not managed_dialog.property("visible")

        without_source = make_appimage(tmp_path / "SimHub-2.0.11-linux-x86_64.AppImage")
        assert select(dialog, without_source)
        assert fields(dialog)[0] == str(managed_dir / "SimHub.AppImage")
        # Without an embedded source the manager opens so the user can add one.
        assert managed_dialog.property("visible")
        managed_dialog.close()
        pump()

        plain = tmp_path / "plain.AppImage"
        plain.write_bytes(b"not an appimage")
        assert select(dialog, plain)
        assert "not an ELF AppImage" in dialog.property("appImageNote")
        assert fields(dialog)[0] == str(managed_dir / "SimHub.AppImage")
        assert not managed_dialog.property("visible")

        # A file that is already managed is used as is, without another copy.
        assert not select(dialog, managed_dir / "irFFB.AppImage")
        dialog.close()
        pump()

    assert sorted(path.name for path in managed_dir.iterdir()) == [
        "SimHub.AppImage", "SimHub.AppImage.tuxgrid.json",
        "irFFB.AppImage", "irFFB.AppImage.tuxgrid.json",
    ]
    window.close()


def test_ui_trading_paints_reactive_visibility(tmp_path, qt_app):
    repo = SteamProfileRepository(
        profiles_dir=tmp_path / "profiles",
        legacy_file=tmp_path / "steam-profile.json",
    )
    window = MainWindow(store=repo.legacy_store, repo=repo)
    window.resize(850, 680)
    root = window.widget.rootObject()
    main_stack = root.findChild(QObject, "mainStack")
    editor_tabs = root.findChild(QObject, "editorTabs")
    assert main_stack is not None
    assert editor_tabs is not None
    main_stack.setProperty("currentIndex", 1)
    editor_tabs.setProperty("currentIndex", 0)
    qt_app.processEvents()
    assert not window.widget.errors()

    tp_card = root.findChild(QObject, "tradingPaintsCard")
    tp_override_section = root.findChild(QObject, "tradingPaintsOverrideSection")
    assert tp_card is not None
    assert tp_override_section is not None

    # Default profile starts with iRacing App ID 266410
    assert window.currentProfileAppId == "266410"
    assert window.isCurrentProfileIracing is True
    assert window.tradingPaintsVisible is True
    assert tp_card.property("visible") is True
    assert tp_override_section.property("visible") is False
    assert tp_card.property("width") <= 850

    # Switching away from 266410 immediately hides iRacing Trading Paints controls
    window.updateGeneral("Assetto Corsa", "244210", "steam", 30.0)
    qt_app.processEvents()
    assert window.isCurrentProfileIracing is False
    assert window.tradingPaintsVisible is False
    assert tp_card.property("visible") is False
    assert tp_override_section.property("visible") is True

    # Explicit opt-in override reveals Trading Paints for non-Steam iRacing profiles
    window.setTradingPaintsOverrideDetection(True)
    qt_app.processEvents()
    assert window.tradingPaintsOverrideDetection is True
    assert window.tradingPaintsVisible is True
    assert tp_card.property("visible") is True
    assert tp_override_section.property("visible") is True

    # Switching back to 266410 restores auto-detected state
    window.updateGeneral("iRacing", "266410", "steam", 30.0)
    qt_app.processEvents()
    assert window.isCurrentProfileIracing is True
    assert window.tradingPaintsVisible is True
    assert tp_card.property("visible") is True
    assert tp_override_section.property("visible") is False
    assert not window.widget.errors()

    window._dirty = False
    window.close()


def test_ui_trading_paints_round_trip_and_preservation(tmp_path, qt_app, monkeypatch):
    repo = SteamProfileRepository(
        profiles_dir=tmp_path / "profiles",
        legacy_file=tmp_path / "steam-profile.json",
    )
    window = MainWindow(store=repo.legacy_store, repo=repo)
    window.load_profile(SteamProfile("iRacing", "266410"))

    # Auto-detected paint directory preview resolves from STEAM_COMPAT_DATA_PATH
    compat_dir = tmp_path / "compatdata" / "266410"
    window.addEnvVar("STEAM_COMPAT_DATA_PATH", str(compat_dir))
    expected_auto = str(
        compat_dir / "pfx" / "drive_c" / "users" / "steamuser" / "Documents" / "iRacing" / "paint"
    )
    assert window.tradingPaintsResolvedPaintDir == expected_auto
    assert window.previewTradingPaintsDir() == expected_auto

    window._dirty = False
    window.setTradingPaintsEnabled(True)
    assert window.isDirty is True
    assert window.tradingPaintsEnabled is True

    window.setTradingPaintsCleanUpOnExit(False)
    window.setTradingPaintsPreserveExisting(False)
    assert window.tradingPaintsCleanUpOnExit is False
    assert window.tradingPaintsPreserveExisting is False

    root = window.widget.rootObject()
    assert root.findChild(QObject, "tradingPaintsAutoReloadCheck") is None

    custom_paint = tmp_path / "custom paints"
    monkeypatch.setattr(window, "browseDirectory", lambda title: str(custom_paint))
    assert window.browseTradingPaintsDir() == str(custom_paint)
    assert window.tradingPaintsPaintDir == str(custom_paint)
    assert window.tradingPaintsResolvedPaintDir == str(custom_paint)

    custom_shm = tmp_path / "irsdk_mirror"
    window.setTradingPaintsShmPath(str(custom_shm))
    assert window.tradingPaintsShmPath == str(custom_shm)

    # Companion, wrapper, and env edits preserve Trading Paints config
    window.addCompanion("before", {
        "name": "CrewChief",
        "command_executable": "/usr/bin/crewchief",
        "command_args": [],
    })
    window.addWrapper({"executable": "/usr/bin/gamemoderun", "args": []})
    window.addEnvVar("RADV_PERFMODE", "high")

    built = window.profile_from_fields()
    expected_tp = TradingPaintsConfig(
        enabled=True,
        clean_up_on_exit=False,
        preserve_existing_paints=False,
        paint_dir=str(custom_paint),
        shm_path=str(custom_shm),
        reload_textures="auto",
        override_detection=False,
    )
    assert built.trading_paints == expected_tp

    assert window.save_profile() is True
    assert window.isDirty is False
    loaded = repo.load_profile(window.currentProfileId)
    assert loaded.trading_paints == expected_tp

    # Duplicating preserves Trading Paints config
    window.duplicateCurrentProfile("iRacing Copy")
    assert window.tradingPaintsEnabled is True
    assert window.tradingPaintsCleanUpOnExit is False
    assert window.tradingPaintsPreserveExisting is False
    assert window.tradingPaintsPaintDir == str(custom_paint)
    assert window.tradingPaintsShmPath == str(custom_shm)

    # Clearing path overrides returns to None / auto-detected preview
    window.setTradingPaintsPaintDir("   ")
    window.setTradingPaintsShmPath("")
    assert window.tradingPaintsPaintDir == ""
    assert window.tradingPaintsShmPath == ""
    assert window.tradingPaintsResolvedPaintDir == expected_auto
    cleared = window.profile_from_fields()
    assert cleared.trading_paints.paint_dir is None
    assert cleared.trading_paints.shm_path is None

    window._dirty = False
    window.close()


def test_ui_trading_paints_wizard_and_template(tmp_path, qt_app):
    repo = SteamProfileRepository(
        profiles_dir=tmp_path / "profiles",
        legacy_file=tmp_path / "steam-profile.json",
    )
    window = MainWindow(store=repo.legacy_store, repo=repo)
    assert not window.widget.errors()

    root = window.widget.rootObject()
    wizard = root.findChild(QObject, "configWizardDialog")
    assert wizard is not None
    wizard.openWizard()
    qt_app.processEvents()

    wiz_tp_box = wizard.findChild(QObject, "wizardTradingPaintsBox")
    wiz_tp_check = wizard.findChild(QObject, "wizardTradingPaintsCheck")
    assert wiz_tp_box is not None
    assert wiz_tp_check is not None

    # Hidden until iRacing (266410) is selected
    assert wiz_tp_box.property("visible") is False
    wizard.setProperty("selectedAppId", "266410")
    qt_app.processEvents()
    assert wiz_tp_box.property("visible") is True
    assert wizard.property("enableTradingPaints") is False

    # Hidden again when switching to non-iRacing App ID
    wizard.setProperty("selectedAppId", "805550")
    qt_app.processEvents()
    assert wiz_tp_box.property("visible") is False
    wizard.close()
    qt_app.processEvents()

    # Wizard creation persists Trading Paints settings
    pid = window.createProfileFromWizard({
        "name": "Wizard iRacing TP",
        "app_id": "266410",
        "trading_paints": {
            "enabled": True,
            "clean_up_on_exit": True,
            "preserve_existing_paints": True,
            "paint_dir": "",
            "shm_path": None,
            "reload_textures": "manual",
            "override_detection": False,
        },
    })
    saved = repo.load_profile(pid)
    assert saved.trading_paints.enabled is True
    assert saved.trading_paints.paint_dir is None
    assert window.tradingPaintsEnabled is True

    # TemplateDialog exposes Trading Paints toggle (off by default) and preserves 3/4-arg calls
    tpl_dlg = root.findChild(QObject, "templateDialog")
    assert tpl_dlg is not None
    tpl_dlg.openTemplate()
    qt_app.processEvents()
    assert tpl_dlg.property("enableTradingPaints") is False
    tpl_dlg.close()
    qt_app.processEvents()

    hosts = str(tmp_path / "hosts")
    wrapper = str(tmp_path / "irffb-proton")
    window.applyIracingTemplate(hosts, wrapper, "iRacing Base")
    assert window.tradingPaintsEnabled is False
    window.applyIracingTemplate(hosts, wrapper, "iRacing With TP", True)
    assert window.currentProfileName == "iRacing With TP"
    assert window.tradingPaintsEnabled is True
    assert window.profile_from_fields().trading_paints.enabled is True

    window._dirty = False
    window.close()


def test_ui_trading_paints_session_pipeline(tmp_path, qt_app, monkeypatch):
    from tuxgrid.preflight import PreflightItem, PreflightReport
    import tuxgrid.ui as ui_mod

    repo = SteamProfileRepository(
        profiles_dir=tmp_path / "profiles",
        legacy_file=tmp_path / "steam-profile.json",
    )
    window = MainWindow(store=repo.legacy_store, repo=repo)
    window.resize(850, 680)
    window.load_profile(
        SteamProfile(
            name="iRacing TP",
            app_id="266410",
            trading_paints=TradingPaintsConfig(enabled=True),
        )
    )
    qt_app.processEvents()

    launched = []
    monkeypatch.setattr(
        ui_mod,
        "run_preflight",
        lambda profile, **kwargs: PreflightReport([PreflightItem("info", "Profile", "OK")]),
    )
    monkeypatch.setattr(
        window._runner,
        "launch",
        lambda profile, **kwargs: launched.append(profile),
    )

    window.launchSession()
    qt_app.processEvents()
    assert len(launched) == 1

    steps = window.sessionSteps
    names = [s["name"] for s in steps]
    assert names == ["Trading Paints", "Steam Bridge Handoff"]
    assert steps[0]["status"] == "pending"

    # Live status transitions from SessionRunner
    window._runner.tradingPaintsStatusChanged.emit("waiting_for_irsdk", "WAITING FOR IRSDK", 0, 0, 0)
    qt_app.processEvents()
    tp_step = next(s for s in window.sessionSteps if s["name"] == "Trading Paints")
    assert tp_step["status"] == "running"
    assert tp_step["detail"] == "WAITING FOR IRSDK"

    window._runner.tradingPaintsStatusChanged.emit("synced", "SYNCED 4 PAINTS", 4, 1, 0)
    qt_app.processEvents()
    tp_step = next(s for s in window.sessionSteps if s["name"] == "Trading Paints")
    assert tp_step["status"] == "ready"
    assert tp_step["detail"] == "SYNCED 4 PAINTS (1 preserved)"

    window._runner.tradingPaintsStatusChanged.emit("cleaned_up", "CLEANED UP 4 PAINTS", 0, 0, 0)
    qt_app.processEvents()
    tp_step = next(s for s in window.sessionSteps if s["name"] == "Trading Paints")
    assert tp_step["status"] == "success"
    assert tp_step["detail"] == "CLEANED UP 4 PAINTS"

    # Skipped and failed states render cleanly in pipeline + diagnostics
    window._runner.stepUpdated.emit("Trading Paints", "skipped", "Skipped (non-iRacing App ID)")
    qt_app.processEvents()
    tp_step = next(s for s in window.sessionSteps if s["name"] == "Trading Paints")
    assert tp_step["status"] == "skipped"

    window._runner.stepUpdated.emit("Trading Paints", "failed", "Could not resolve paint directory")
    qt_app.processEvents()
    tp_step = next(s for s in window.sessionSteps if s["name"] == "Trading Paints")
    assert tp_step["status"] == "failed"

    window._runner.diagnosticLogged.emit("[12:00:00] Trading Paints: SYNCED 4 PAINTS")
    qt_app.processEvents()
    assert any("SYNCED 4 PAINTS" in line for line in window.sessionLogs)

    root = window.widget.rootObject()
    pipeline_card = root.findChild(QObject, "stepPipelineCard")
    assert pipeline_card is not None
    assert pipeline_card.property("visible") is True
    assert not window.widget.errors()

    window._dirty = False
    window.close()


def test_ui_iracing_updater_dialog_and_slots(tmp_path, qt_app, monkeypatch):
    from tuxgrid.iracing_updater import IracingUpdaterInspection, IracingUpdaterResult
    import tuxgrid.ui as ui_mod

    repo = SteamProfileRepository(
        profiles_dir=tmp_path / "profiles",
        legacy_file=tmp_path / "steam-profile.json",
    )
    window = MainWindow(store=repo.legacy_store, repo=repo)
    window.resize(850, 680)
    qt_app.processEvents()

    fake_updater = tmp_path / "iRacingUpdater.exe"
    fake_updater.write_text("MZ", encoding="utf-8")
    fake_compat = tmp_path / "compatdata" / "266410"
    fake_compat.mkdir(parents=True)
    fake_proton = tmp_path / "proton"
    fake_proton.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_proton.chmod(0o755)

    fake_inspection = IracingUpdaterInspection(
        app_id="266410",
        install_dir=tmp_path,
        library_path=tmp_path,
        updater_exe=fake_updater,
        compat_data_path=fake_compat,
        proton_path=fake_proton,
        service_start_type=2,
        pending_packages=("system_2026.12.08.01.pkg",),
        last_log_summary="Failed to stop iRacingService (dwCurrentState <3> / error 1073).",
        ready=True,
    )

    monkeypatch.setattr(ui_mod, "inspect_iracing_updater", lambda **kwargs: fake_inspection)
    monkeypatch.setattr(ui_mod, "stop_iracing_service_processes", lambda **kwargs: ([1234], []))

    def fake_run(inspection, *, on_log=None, **kwargs):
        if on_log:
            on_log("Simulated updater line")
        return IracingUpdaterResult(
            ok=True,
            exit_code=0,
            cancelled=False,
            command=("proton", "waitforexitandrun", str(fake_updater), "-autoinstall"),
            previous_service_start=2,
            final_service_start=2,
            restored_service_start=True,
            log_summary="UpdateState: Switched to State_Done",
            log_path=None,
            message="UpdateState: Switched to State_Done",
        )

    monkeypatch.setattr(ui_mod, "run_iracing_updater", fake_run)

    root = window.widget.rootObject()
    session_btn = root.findChild(QObject, "iracingUpdaterButton")
    setup_btn = root.findChild(QObject, "setupIracingUpdaterButton")
    dialog = root.findChild(QObject, "iracingUpdaterDialog")
    assert session_btn is not None
    assert setup_btn is not None
    assert dialog is not None

    # Hidden on non-iRacing profile, visible on iRacing (266410)
    window.load_profile(SteamProfile(name="Other Sim", app_id="805550"))
    qt_app.processEvents()
    assert session_btn.property("visible") is False

    window.load_profile(SteamProfile(name="iRacing", app_id="266410"))
    qt_app.processEvents()
    assert session_btn.property("visible") is True

    # Open dialog and verify inspected fields + zero QML errors
    dialog.openHelper()
    qt_app.processEvents()
    assert not window.widget.errors()
    assert dialog.property("inspectionReady") is True
    assert dialog.property("serviceStartType") == 2

    # Stop Hung Service slot logs and returns ok
    stop_res = window.stopHungIracingService()
    assert stop_res["ok"] is True
    assert stop_res["stopped"] == [1234]
    assert any("PID 1234" in line for line in window.iracingUpdaterLogs)

    # Run updater via controller slot and wait for QThreadPool completion
    finished_events = []
    window.iracingUpdaterFinished.connect(lambda ok, msg: finished_events.append((ok, msg)))
    started = window.runIracingUpdater("", "", "", True, True)
    assert started is True
    for _ in range(50):
        qt_app.processEvents()
        if finished_events:
            break
        import time
        time.sleep(0.02)

    assert finished_events == [(True, "UpdateState: Switched to State_Done")]
    assert window.iracingUpdaterRunning is False
    assert any("Simulated updater line" in line for line in window.iracingUpdaterLogs)
    assert any("[iRacing Updater] Simulated updater line" in line for line in window.sessionLogs)

    dialog.close()
    qt_app.processEvents()
    window._dirty = False
    window.close()


def test_ui_inhibit_screensaver_property_and_save(tmp_path, qt_app):
    from PySide6.QtCore import QObject

    repo = SteamProfileRepository(profiles_dir=tmp_path / "profiles")
    window = MainWindow(store=repo.legacy_store, repo=repo)
    qt_app.processEvents()

    root = window.widget.rootObject()
    assert root is not None
    profile_check = root.findChild(QObject, "inhibitScreensaverCheck")
    session_check = root.findChild(QObject, "sessionInhibitScreensaverCheck")
    assert profile_check is not None
    assert session_check is not None

    # Defaults to True
    assert window.currentProfileInhibitScreensaver is True
    assert profile_check.property("checked") is True
    assert session_check.property("checked") is True

    # Toggle to False and save
    window.updateInhibitScreensaver(False)
    qt_app.processEvents()
    assert window.currentProfileInhibitScreensaver is False
    assert profile_check.property("checked") is False
    assert session_check.property("checked") is False
    assert window.isDirty is True

    window.save_profile()
    assert window.isDirty is False
    loaded = repo.load_profile(window.currentProfileId)
    assert loaded.inhibit_screensaver is False

    # Reload via UI and toggle back to True
    window.load_profile(loaded)
    qt_app.processEvents()
    assert window.currentProfileInhibitScreensaver is False
    window.updateInhibitScreensaver(True)
    window.save_profile()
    assert repo.load_profile(window.currentProfileId).inhibit_screensaver is True

    window.close()
