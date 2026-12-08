import os
from pathlib import Path
import pytest

from tuxgrid.profile import Command, Readiness, Step, Wrapper
from tuxgrid.steam_profile import SteamProfile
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
