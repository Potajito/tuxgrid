import json
import shlex

import pytest

from tuxgrid.profile import Wrapper
from tuxgrid.steam_profile import SteamProfile
from tuxgrid.steam_setup import preview_steam_setup


def test_preview_preserves_baseline_and_quotes_host_paths():
    profile = SteamProfile("race", "266410", {"LD_PRELOAD": "", "UNSET": None},
                           (Wrapper("bwrap", ("--ro-bind", "/hosts path", "/etc/hosts", "--")), Wrapper("wrapper")))
    result = preview_steam_setup(profile, bridge_path="/path with spaces/bridge", socket_path="/run/user/1000/it's.sock", fallback_path="/config/$HOME file")
    assert shlex.split(result.steam_launch_options) == ["/path with spaces/bridge", "--socket", "/run/user/1000/it's.sock", "--fallback", "/config/$HOME file", "--", "%command%"]
    assert json.loads(result.fallback_json) == {"environment": {"LD_PRELOAD": "", "UNSET": None}, "wrappers": [["bwrap", "--ro-bind", "/hosts path", "/etc/hosts", "--"], ["wrapper"]]}


@pytest.mark.parametrize("path", ["relative", "/tmp/bad\npath", "/tmp/%command%", "/tmp/a\0b"])
def test_preview_rejects_unsafe_paths(path):
    with pytest.raises(ValueError):
        preview_steam_setup(SteamProfile("x", "1"), bridge_path=path, socket_path="/tmp/s", fallback_path="/tmp/f")


def test_prepare_review_bundle_preserves_exact_original_and_never_overwrites(tmp_path):
    from tuxgrid.steam_setup import prepare_steam_setup
    profile = SteamProfile("race", "1", {"EMPTY": ""}, (Wrapper("outer", ("a b",)),))
    directory = tmp_path / "bundle"
    original = b'ENV="" original wrapper %command%\r\n'
    preview = prepare_steam_setup(profile, bridge_path="/opt/bridge", socket_path="/run/user/1/s", directory=str(directory), original_options=original)
    assert (directory / "original-options.txt").read_bytes() == original
    assert (directory / "steam-options.txt").read_text().strip() == preview.steam_launch_options
    assert json.loads((directory / "fallback.json").read_text()) == {"environment": {"EMPTY": ""}, "wrappers": [["outer", "a b"]]}
    assert directory.stat().st_mode & 0o777 == 0o700
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in directory.iterdir())
    assert (directory / "READY").exists()
    with pytest.raises(FileExistsError):
        prepare_steam_setup(profile, bridge_path="/opt/bridge", socket_path="/run/user/1/s", directory=str(directory), original_options=b"replace")
    assert (directory / "original-options.txt").read_bytes() == original


def test_setup_bundle_refuses_existing_symlink_and_insecure_parent(tmp_path):
    from tuxgrid.steam_setup import prepare_steam_setup
    profile = SteamProfile("race", "1")
    target = tmp_path / "existing"
    target.symlink_to(tmp_path / "other")
    with pytest.raises(FileExistsError):
        prepare_steam_setup(profile, bridge_path="/b", socket_path="/s", directory=str(target), original_options=b"")
    tmp_path.chmod(0o755)
    with pytest.raises(ValueError):
        prepare_steam_setup(profile, bridge_path="/b", socket_path="/s", directory=str(tmp_path / "new"), original_options=b"")


def test_setup_partial_write_does_not_mark_ready(tmp_path, monkeypatch):
    import tuxgrid.steam_setup as setup
    real_open = setup.os.open
    def failing(path, *args, **kwargs):
        if str(path).endswith("fallback.json"):
            raise OSError("simulated disk failure")
        return real_open(path, *args, **kwargs)
    monkeypatch.setattr(setup.os, "open", failing)
    directory = tmp_path / "bundle"
    with pytest.raises(OSError):
        setup.prepare_steam_setup(SteamProfile("race", "1"), bridge_path="/b", socket_path="/s", directory=str(directory), original_options=b"keep")
    assert (directory / "original-options.txt").read_bytes() == b"keep"
    assert not (directory / "READY").exists()


def test_setup_cli_creates_reviewable_bundle(tmp_path):
    import os
    from pathlib import Path
    import subprocess
    import sys
    from tuxgrid.steam_profile import SteamProfileStore

    profile = tmp_path / "profile.json"
    SteamProfileStore(profile).save(SteamProfile("race", "1", {"LD_PRELOAD": ""}))
    original = tmp_path / "current.txt"
    original.write_bytes(b"MY_ENV=1 original %command%")
    output = tmp_path / "bundle"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    result = subprocess.run([sys.executable, "-m", "tuxgrid.steam_setup", "--profile", str(profile),
                             "--bridge", "/path with space/bridge", "--socket", "/run/user/1000/s",
                             "--directory", str(output), "--original-options-file", str(original)],
                            env=env, text=True, capture_output=True, check=True)
    assert "Compare the backup" in result.stdout
    assert (output / "original-options.txt").read_bytes() == original.read_bytes()
    assert (output / "READY").exists()


def test_preview_rejects_fallback_larger_than_bridge_accepts():
    profile = SteamProfile("race", "1", {"LARGE": "x" * 65536})
    with pytest.raises(ValueError, match="too large"):
        preview_steam_setup(profile, bridge_path="/b", socket_path="/s", fallback_path="/f")
