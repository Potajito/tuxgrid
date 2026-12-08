"""Check the host-to-container AppImage build handoff."""
from pathlib import Path
import shutil
import subprocess

import pytest


WRAPPER = Path(__file__).resolve().parents[1] / "build_appimage_distrobox.sh"
ORIGIN = "git@github.com:owner/repo.git"
# A Git that answers the two questions the wrapper asks; an empty $TEST_ORIGIN
# stands for a checkout without an origin remote.
GIT_ANSWERS = """#!/bin/sh
case "$*" in
  *describe*) printf 'v0.5\\n' ;;
  *'remote get-url origin'*) printf '%s\\n' "$TEST_ORIGIN" ;;
  *) exit 1 ;;
esac
"""


def run_wrapper(tmp_path, *, launcher="distrobox", origin=None, **settings):
    """Run the wrapper over a checkout whose build fails; return the container arguments."""
    repo = tmp_path / "repo"
    (repo / "tools").mkdir(parents=True)
    (repo / "tools" / "build_appimage.sh").write_text("#!/bin/sh\nexit 0\n")
    (repo / "build_appimage_distrobox.sh").write_bytes(WRAPPER.read_bytes())
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "git").write_text(GIT_ANSWERS)
    (fake_bin / "distrobox").write_text(
        '#!/bin/sh\nprintf \'%s\\n\' "$@" > "$TEST_BUILD_ARGS"\nexit 42\n'
    )
    (fake_bin / "podman").write_text(
        '#!/bin/sh\ntouch "$TEST_PODMAN_CALLED"\nprintf \'%s\\n\' "$@" > "$TEST_BUILD_ARGS.podman"\nexit 42\n'
    )
    for command in fake_bin.iterdir():
        command.chmod(0o755)
    if launcher == "podman":
        (fake_bin / "distrobox").unlink()
    # Only what the wrapper and the fakes call, so that no real distrobox or
    # podman on the machine can be reached.
    system = tmp_path / "system"
    system.mkdir()
    for program in ("bash", "dirname", "touch"):
        (system / program).symlink_to(shutil.which(program))
    env = {
        "PATH": f"{fake_bin}:{system}",
        "TEST_BUILD_ARGS": str(tmp_path / "args"),
        "TEST_PODMAN_CALLED": str(tmp_path / "podman-called"),
        "TEST_ORIGIN": origin or "",
        **settings,
    }

    result = subprocess.run(["bash", str(repo / "build_appimage_distrobox.sh")], env=env, check=False)

    assert result.returncode == 42
    return (tmp_path / ("args.podman" if launcher == "podman" else "args")).read_text().splitlines()


@pytest.mark.parametrize("override,expected", [(None, "0.5"), ("2.3", "2.3")])
def test_build_passes_version_and_does_not_retry_failed_build(tmp_path, override, expected):
    settings = {} if override is None else {"TUXGRID_BUILD_VERSION": override}

    args = run_wrapper(tmp_path, origin=ORIGIN, **settings)

    assert f"TUXGRID_BUILD_VERSION={expected}" in args
    assert f"TUXGRID_ORIGIN_URL={ORIGIN}" in args
    assert args[-1].endswith("/tools/build_appimage.sh")
    assert not (tmp_path / "podman-called").exists()


def test_build_passes_no_origin_remote_when_the_checkout_has_none(tmp_path):
    args = run_wrapper(tmp_path)

    assert "TUXGRID_BUILD_VERSION=0.5" in args
    assert [arg for arg in args if arg.startswith("TUXGRID_ORIGIN_URL=")] == []


def test_build_passes_an_explicit_repository_instead_of_the_origin_remote(tmp_path):
    args = run_wrapper(tmp_path, origin=ORIGIN, TUXGRID_RELEASE_REPOSITORY="fork/launcher")

    assert "TUXGRID_RELEASE_REPOSITORY=fork/launcher" in args
    assert [arg for arg in args if arg.startswith("TUXGRID_ORIGIN_URL=")] == []


def test_podman_path_receives_the_same_environment(tmp_path):
    args = run_wrapper(tmp_path, launcher="podman", origin=ORIGIN)

    assert "TUXGRID_BUILD_VERSION=0.5" in args
    assert f"TUXGRID_ORIGIN_URL={ORIGIN}" in args
    assert args[args.index("TUXGRID_BUILD_VERSION=0.5") - 1] == "--env"
    assert args[args.index(f"TUXGRID_ORIGIN_URL={ORIGIN}") - 1] == "--env"
    assert (tmp_path / "podman-called").exists()
