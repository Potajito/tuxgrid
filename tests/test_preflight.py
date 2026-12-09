import os
from pathlib import Path
import pytest

from tuxgrid.profile import Command, Readiness, Step, Wrapper
from tuxgrid.steam_profile import SteamProfile, TradingPaintsConfig
from tuxgrid.preflight import run_preflight, PreflightReport


def test_preflight_valid_profile_passes(tmp_path):
    # Create fake executable
    fake_exe = tmp_path / "fake-app"
    fake_exe.write_text("#!/bin/sh\nexit 0\n")
    fake_exe.chmod(0o755)

    fake_steam = tmp_path / "fake-steam"
    fake_steam.write_text("#!/bin/sh\nexit 0\n")
    fake_steam.chmod(0o755)

    profile = SteamProfile(
        name="Valid Profile",
        app_id="266410",
        steam_executable=str(fake_steam),
        wrappers=(Wrapper(str(fake_exe), ("--arg1",)),),
        before=(Step("setup", Command(str(fake_exe)), Readiness("started"), required=True),),
    )

    report = run_preflight(profile)
    assert not report.has_errors
    assert report.status in ("pass", "warning")


def test_preflight_detects_missing_steam_and_missing_wrapper(tmp_path):
    profile = SteamProfile(
        name="Broken Profile",
        app_id="266410",
        steam_executable=str(tmp_path / "nonexistent-steam"),
        wrappers=(Wrapper(str(tmp_path / "nonexistent-wrapper")),),
    )

    report = run_preflight(profile)
    assert report.has_errors
    assert report.status == "error"
    categories = [item.category for item in report.items if item.level == "error"]
    assert "Steam" in categories
    assert "Wrappers" in categories


def test_preflight_inspects_bwrap_hosts_bind(tmp_path):
    hosts_file = tmp_path / "hosts"
    # hosts_file not created yet
    profile = SteamProfile(
        name="iRacing bwrap",
        app_id="266410",
        steam_executable="python3",  # python3 exists in test env
        wrappers=(Wrapper("bwrap", ("--dev-bind", "/", "/", "--ro-bind", str(hosts_file), "/etc/hosts", "--")),),
    )

    report = run_preflight(profile)
    assert report.has_errors
    errors = [item for item in report.items if item.level == "error"]
    assert any("bwrap bound source does not exist" in e.message for e in errors)

    # Now create hosts file
    hosts_file.write_text("127.0.0.1 localhost\n")
    report2 = run_preflight(profile)
    # Check that bubblewrap bind is now verified
    infos = [item for item in report2.items if item.category == "Bubblewrap"]
    assert any("bwrap binding verified" in i.message for i in infos)


def test_preflight_companion_required_vs_optional(tmp_path):
    fake_steam = tmp_path / "steam"
    fake_steam.write_text("#!/bin/sh\nexit 0\n")
    fake_steam.chmod(0o755)

    missing_app = str(tmp_path / "missing-app")
    profile = SteamProfile(
        name="Companion test",
        app_id="123",
        steam_executable=str(fake_steam),
        before=(
            Step("opt", Command(missing_app), required=False),
            Step("req", Command(missing_app), required=True),
        ),
    )

    report = run_preflight(profile)
    assert report.has_errors
    levels = {item.message: item.level for item in report.items if "companion" in item.message}
    # One is warning (optional), one is error (required)
    opt_key = [k for k in levels if "'opt'" in k][0]
    req_key = [k for k in levels if "'req'" in k][0]
    assert levels[opt_key] == "warning"
    assert levels[req_key] == "error"


def _fake_steam_exe(tmp_path: Path) -> str:
    fake_steam = tmp_path / "steam"
    fake_steam.write_text("#!/bin/sh\nexit 0\n")
    fake_steam.chmod(0o755)
    return str(fake_steam)


def test_preflight_trading_paints_disabled_emits_no_tp_items(tmp_path):
    profile = SteamProfile(
        name="iRacing No TP",
        app_id="266410",
        steam_executable=_fake_steam_exe(tmp_path),
        trading_paints=TradingPaintsConfig(enabled=False),
    )
    report = run_preflight(profile)
    assert not any(item.category == "Trading Paints" for item in report.items)


def test_preflight_trading_paints_valid_writable_dir_and_present_shm(tmp_path, monkeypatch):
    from tuxgrid.trading_paints.reloader import ReloadSupportInspection

    paint_dir = tmp_path / "paint"
    paint_dir.mkdir()
    shm_file = tmp_path / "irsdk_mirror"
    shm_file.write_bytes(b"\x00" * 64)
    monkeypatch.setattr("tuxgrid.preflight.has_system_ca_bundle", lambda: True)
    monkeypatch.setattr(
        "tuxgrid.preflight.inspect_reload_support",
        lambda **_kw: ReloadSupportInspection(
            helper_exe=tmp_path / "tuxgrid-irsdk-reload.exe",
            wineprefix=tmp_path / "pfx",
            wine_executable=tmp_path / "wine",
            ready=True,
            reason="Ready (/proton/bin/wine)",
        ),
    )

    profile = SteamProfile(
        name="iRacing TP",
        app_id="266410",
        steam_executable=_fake_steam_exe(tmp_path),
        trading_paints=TradingPaintsConfig(
            enabled=True,
            paint_dir=str(paint_dir),
            shm_path=str(shm_file),
        ),
    )
    report = run_preflight(profile)
    tp_items = [item for item in report.items if item.category == "Trading Paints"]
    assert len(tp_items) == 4
    assert all(item.level == "info" for item in tp_items)
    assert any("writable" in item.message for item in tp_items)
    assert any("IRSDK mirror detected" in item.message for item in tp_items)
    assert any("TLS CA bundle available" in item.message for item in tp_items)
    assert any("Automatic in-sim ReloadTextures ready" in item.message for item in tp_items)


def test_preflight_trading_paints_paint_dir_errors_and_advisory_shm(tmp_path, monkeypatch):
    monkeypatch.setattr("tuxgrid.preflight.has_system_ca_bundle", lambda: True)
    steam_exe = _fake_steam_exe(tmp_path)

    # Missing paint_dir + absent shm_path (with existing parent -> advisory info)
    missing_dir = tmp_path / "missing-paint"
    absent_shm = tmp_path / "irsdk_mirror"
    profile_missing = SteamProfile(
        name="Missing Paint",
        app_id="266410",
        steam_executable=steam_exe,
        trading_paints=TradingPaintsConfig(
            enabled=True,
            paint_dir=str(missing_dir),
            shm_path=str(absent_shm),
        ),
    )
    report_missing = run_preflight(profile_missing)
    tp_items = [item for item in report_missing.items if item.category == "Trading Paints"]
    assert any(item.level == "error" and "does not exist" in item.message for item in tp_items)
    assert any(item.level == "info" and "not present yet" in item.message for item in tp_items)
    assert not absent_shm.exists()  # Never created by preflight

    # Paint path is a regular file instead of directory + shm parent missing -> warning
    not_a_dir = tmp_path / "paint-file"
    not_a_dir.write_text("not a dir")
    missing_shm_parent = tmp_path / "no-such-dir" / "irsdk_mirror"
    report_file = run_preflight(
        SteamProfile(
            name="File Paint",
            app_id="266410",
            steam_executable=steam_exe,
            trading_paints=TradingPaintsConfig(
                enabled=True,
                paint_dir=str(not_a_dir),
                shm_path=str(missing_shm_parent),
            ),
        )
    )
    tp_file_items = [item for item in report_file.items if item.category == "Trading Paints"]
    assert any(item.level == "error" and "not a directory" in item.message for item in tp_file_items)
    assert any(item.level == "warning" and "Parent directory" in item.message for item in tp_file_items)

    # Unresolved paint_dir
    monkeypatch.setattr("tuxgrid.preflight.resolve_profile_paint_dir", lambda _p: None)
    report_unresolved = run_preflight(profile_missing)
    assert any(
        item.category == "Trading Paints" and item.level == "error" and "Could not resolve" in item.message
        for item in report_unresolved.items
    )


def test_preflight_trading_paints_unwritable_dir_and_missing_ca_bundle(tmp_path, monkeypatch):
    if os.geteuid() == 0:
        pytest.skip("root bypasses directory write permission checks")
    paint_dir = tmp_path / "ro-paint"
    paint_dir.mkdir()
    paint_dir.chmod(0o555)
    try:
        shm_dir = tmp_path / "shm-is-dir"
        shm_dir.mkdir()
        monkeypatch.setattr("tuxgrid.preflight.has_system_ca_bundle", lambda: False)

        profile = SteamProfile(
            name="RO Paint",
            app_id="266410",
            steam_executable=_fake_steam_exe(tmp_path),
            trading_paints=TradingPaintsConfig(
                enabled=True,
                paint_dir=str(paint_dir),
                shm_path=str(shm_dir),
            ),
        )
        report = run_preflight(profile)
        tp_items = [item for item in report.items if item.category == "Trading Paints"]
        assert any(item.level == "error" and "not writable" in item.message for item in tp_items)
        assert any(item.level == "warning" and "not a regular file" in item.message for item in tp_items)
        assert any(item.level == "error" and "No system TLS CA bundle" in item.message for item in tp_items)
    finally:
        paint_dir.chmod(0o755)


def test_preflight_trading_paints_non_iracing_app_id_and_override(tmp_path, monkeypatch):
    paint_dir = tmp_path / "paint"
    paint_dir.mkdir()
    monkeypatch.setattr("tuxgrid.preflight.has_system_ca_bundle", lambda: True)
    steam_exe = _fake_steam_exe(tmp_path)

    report_warn = run_preflight(
        SteamProfile(
            name="AC with TP",
            app_id="244210",
            steam_executable=steam_exe,
            trading_paints=TradingPaintsConfig(
                enabled=True,
                paint_dir=str(paint_dir),
                override_detection=False,
            ),
        )
    )
    tp_warn = [item for item in report_warn.items if item.category == "Trading Paints"]
    assert len(tp_warn) == 1
    assert tp_warn[0].level == "warning"
    assert "non-iRacing App ID" in tp_warn[0].message

    report_override = run_preflight(
        SteamProfile(
            name="Non-Steam iRacing",
            app_id="244210",
            steam_executable=steam_exe,
            trading_paints=TradingPaintsConfig(
                enabled=True,
                paint_dir=str(paint_dir),
                shm_path=str(tmp_path / "irsdk_mirror"),
                override_detection=True,
            ),
        )
    )
    tp_override = [item for item in report_override.items if item.category == "Trading Paints"]
    assert not any(item.level == "error" for item in tp_override)
    assert any(item.level == "info" and "writable" in item.message for item in tp_override)


def test_preflight_trading_paints_reload_textures_advisory(tmp_path, monkeypatch):
    from tuxgrid.trading_paints.reloader import ReloadSupportInspection

    paint_dir = tmp_path / "paint"
    paint_dir.mkdir()
    monkeypatch.setattr("tuxgrid.preflight.has_system_ca_bundle", lambda: True)
    steam_exe = _fake_steam_exe(tmp_path)

    # Auto mode ready -> info
    monkeypatch.setattr(
        "tuxgrid.preflight.inspect_reload_support",
        lambda **_kw: ReloadSupportInspection(
            helper_exe=tmp_path / "tuxgrid-irsdk-reload.exe",
            wineprefix=tmp_path / "pfx",
            wine_executable=tmp_path / "wine",
            ready=True,
            reason="Ready (/proton/bin/wine)",
        ),
    )
    report_ready = run_preflight(
        SteamProfile(
            name="iRacing Auto Reload Ready",
            app_id="266410",
            steam_executable=steam_exe,
            trading_paints=TradingPaintsConfig(
                enabled=True,
                paint_dir=str(paint_dir),
                shm_path=str(tmp_path / "irsdk_mirror"),
                reload_textures="auto",
            ),
        )
    )
    tp_ready = [item for item in report_ready.items if item.category == "Trading Paints"]
    assert any(item.level == "info" and "Automatic in-sim ReloadTextures ready" in item.message for item in tp_ready)
    assert not any(item.level == "warning" for item in tp_ready)

    # Auto mode unavailable -> advisory warning (never blocking error)
    monkeypatch.setattr(
        "tuxgrid.preflight.inspect_reload_support",
        lambda **_kw: ReloadSupportInspection(
            helper_exe=tmp_path / "tuxgrid-irsdk-reload.exe",
            wineprefix=tmp_path / "pfx",
            wine_executable=None,
            ready=False,
            reason="matching Proton wine binary could not be resolved",
        ),
    )
    report_warn = run_preflight(
        SteamProfile(
            name="iRacing Auto Reload Missing Wine",
            app_id="266410",
            steam_executable=steam_exe,
            trading_paints=TradingPaintsConfig(
                enabled=True,
                paint_dir=str(paint_dir),
                shm_path=str(tmp_path / "irsdk_mirror"),
                reload_textures="auto",
            ),
        )
    )
    tp_warn = [item for item in report_warn.items if item.category == "Trading Paints"]
    assert any(
        item.level == "warning" and "Automatic in-sim ReloadTextures unavailable" in item.message
        for item in tp_warn
    )
    assert not any(item.level == "error" for item in tp_warn)

    # Legacy reload_textures="manual" profile still checks automatic reload readiness
    monkeypatch.setattr(
        "tuxgrid.preflight.inspect_reload_support",
        lambda **_kw: ReloadSupportInspection(
            helper_exe=tmp_path / "tuxgrid-irsdk-reload.exe",
            wineprefix=tmp_path / "pfx",
            wine_executable=tmp_path / "wine",
            ready=True,
            reason="Ready (/proton/bin/wine)",
        ),
    )
    report_legacy = run_preflight(
        SteamProfile(
            name="iRacing Legacy Manual Field",
            app_id="266410",
            steam_executable=steam_exe,
            trading_paints=TradingPaintsConfig(
                enabled=True,
                paint_dir=str(paint_dir),
                shm_path=str(tmp_path / "irsdk_mirror"),
                reload_textures="manual",
            ),
        )
    )
    tp_legacy = [item for item in report_legacy.items if item.category == "Trading Paints"]
    assert any(
        item.level == "info" and "Automatic in-sim ReloadTextures ready" in item.message
        for item in tp_legacy
    )
