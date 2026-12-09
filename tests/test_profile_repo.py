import json
import pytest

from tuxgrid.profile import Wrapper, Command, Step, Readiness
from tuxgrid.steam_profile import SteamProfile, SteamProfileStore, TradingPaintsConfig
from tuxgrid.profile_repo import SteamProfileRepository, sanitize_filename


def test_sanitize_filename():
    assert sanitize_filename("iRacing 2026") == "iracing-2026"
    assert sanitize_filename("My Super Cool Profile!!") == "my-super-cool-profile"
    assert sanitize_filename("   ") == "profile"


def test_repository_discovers_legacy_and_directory_profiles(tmp_path):
    legacy = tmp_path / "steam-profile.json"
    legacy_store = SteamProfileStore(legacy)
    legacy_profile = SteamProfile(name="Legacy iRacing", app_id="266410")
    legacy_store.save(legacy_profile)

    profiles_dir = tmp_path / "profiles"
    repo = SteamProfileRepository(profiles_dir=profiles_dir, legacy_file=legacy)

    profiles = repo.list_profiles()
    assert len(profiles) == 1
    assert profiles[0]["id"] == "default"
    assert profiles[0]["name"] == "Legacy iRacing"
    assert profiles[0]["is_legacy"] is True

    # Add a new profile
    p2_id, _ = repo.create_profile("Assetto Corsa", app_id="244210")
    profiles = repo.list_profiles()
    assert len(profiles) == 2
    ids = [p["id"] for p in profiles]
    assert "default" in ids
    assert p2_id in ids

    # Load both profiles
    loaded_legacy = repo.load_profile("default")
    assert loaded_legacy.name == "Legacy iRacing"

    loaded_p2 = repo.load_profile(p2_id)
    assert loaded_p2.name == "Assetto Corsa"
    assert loaded_p2.app_id == "244210"


def test_repository_duplicate_and_delete(tmp_path):
    repo = SteamProfileRepository(profiles_dir=tmp_path / "profiles",
                                  legacy_file=tmp_path / "steam-profile.json")
    orig_id, _ = repo.create_profile("Base Profile", "123")
    dup_id, dup_profile = repo.duplicate_profile(orig_id, "Custom Copy")
    assert dup_profile.name == "Custom Copy"
    assert dup_profile.app_id == "123"

    assert len(repo.list_profiles()) == 2
    assert repo.delete_profile(orig_id) is True
    assert len(repo.list_profiles()) == 1
    assert repo.list_profiles()[0]["id"] == dup_id


def test_repository_save_and_update(tmp_path):
    repo = SteamProfileRepository(profiles_dir=tmp_path / "profiles",
                                  legacy_file=tmp_path / "steam-profile.json")
    pid, p = repo.create_profile("Update Me", "100")
    updated = SteamProfile(
        name="Updated Name",
        app_id="100",
        wrappers=(Wrapper("/usr/bin/bwrap", ("--dev-bind", "/", "/")),),
    )
    repo.save_profile(updated, profile_id=pid)

    reloaded = repo.load_profile(pid)
    assert reloaded.name == "Updated Name"
    assert len(reloaded.wrappers) == 1


def test_repository_duplicate_preserves_trading_paints_and_cleanup(tmp_path):
    repo = SteamProfileRepository(
        profiles_dir=tmp_path / "profiles",
        legacy_file=tmp_path / "steam-profile.json",
    )
    tp = TradingPaintsConfig(
        enabled=True,
        clean_up_on_exit=False,
        preserve_existing_paints=False,
        paint_dir="/custom/paint",
        shm_path="/dev/shm/custom_irsdk",
        reload_textures="auto",
        override_detection=True,
    )
    orig = SteamProfile(
        name="iRacing Main",
        app_id="266410",
        clean_up_on_exit=False,
        inhibit_screensaver=False,
        trading_paints=tp,
    )
    orig_id = repo.save_profile(orig)
    dup_id, dup = repo.duplicate_profile(orig_id, "iRacing League")

    assert dup.clean_up_on_exit is False
    assert dup.inhibit_screensaver is False
    assert dup.trading_paints == tp
    reloaded_dup = repo.load_profile(dup_id)
    assert reloaded_dup.clean_up_on_exit is False
    assert reloaded_dup.inhibit_screensaver is False
    assert reloaded_dup.trading_paints == tp
