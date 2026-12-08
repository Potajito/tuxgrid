from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest

from appimage_fixture import make_appimage
from tuxgrid import appimage_manager as manager
from tuxgrid import appimage_release as release

REPOSITORY = "Potajito/tuxgrid"
ORIGIN = "https://github.com/Potajito/tuxgrid.git"
INFORMATION = "gh-releases-zsync|Potajito|tuxgrid|latest|TuxGrid-*-x86_64.AppImage.zsync"
CLI = Path(__file__).resolve().parents[1] / "tools" / "appimage_release.py"


def zsync_file(path: Path, appimage: Path, sha1: str | None = None) -> Path:
    """Write a control file with the header zsyncmake writes for ``appimage``."""
    digest = sha1 or hashlib.sha1(appimage.read_bytes()).hexdigest()
    path.write_bytes(
        f"zsync: 0.6.2\nFilename: {appimage.name}\nMtime: Thu, 01 Jan 1970 00:00:00 +0000\n"
        f"Blocksize: 2048\nLength: {appimage.stat().st_size}\nHash-Lengths: 2,2,4\n"
        f"URL: {appimage.name}\nSHA-1: {digest}\n\n".encode() + os.urandom(64)
    )
    return path


def desktop_entry(path: Path, lines: list[str]) -> Path:
    path.write_text(
        "[Desktop Entry]\nType=Application\nName=TuxGrid Sim Launcher\nExec=tuxgrid\n"
        + "".join(f"{line}\n" for line in lines)
    )
    return path


@pytest.fixture
def release_files(tmp_path):
    """An AppImage, its control file and its desktop entry that agree with each other."""
    appimage = make_appimage(tmp_path / release.appimage_name("0.7"), INFORMATION)
    zsync = zsync_file(tmp_path / f"{appimage.name}.zsync", appimage)
    desktop = desktop_entry(tmp_path / "tuxgrid.desktop", [
        "X-AppImage-Version=0.7", f"X-AppUpdate-Info={INFORMATION}",
    ])
    return appimage, zsync, desktop


def problems(files, **changes):
    options = dict(repository=REPOSITORY, version="0.7")
    options.update(changes)
    return release.release_problems(*files, **options)


def test_update_information_names_the_control_file_by_glob():
    assert release.update_information(REPOSITORY, "0.7") == INFORMATION
    assert release.ZSYNC_GLOB == "TuxGrid-*-x86_64.AppImage.zsync"


@pytest.mark.parametrize("version", ["0.7", "v0.7", "0.7.1"])
def test_appimage_name_is_the_glob_with_the_version(version):
    assert release.appimage_name(version) == f"TuxGrid-{version.lstrip('v')}-x86_64.AppImage"


@pytest.mark.parametrize("version", ["latest", "", "0.7-beta"])
def test_appimage_name_rejects_versions_that_are_not_release_numbers(version):
    with pytest.raises(release.ReleaseMetadataError):
        release.appimage_name(version)


def test_embedded_information_parses_as_the_companion_updater_reads_it(tmp_path):
    image = make_appimage(tmp_path / release.appimage_name("0.7"), INFORMATION)

    assert manager.embedded_update_information(image) == INFORMATION
    assert manager.inspect_appimage(image).embedded_github == manager.GithubUpdateConfig(
        REPOSITORY, "TuxGrid-*-x86_64.AppImage", False, "latest"
    )


def test_embedded_information_is_none_without_the_section(tmp_path):
    image = make_appimage(tmp_path / "TuxGrid-0.7-x86_64.AppImage")

    assert manager.embedded_update_information(image) is None


@pytest.mark.parametrize("url,expected", [
    ("https://github.com/Potajito/tuxgrid.git", REPOSITORY),
    ("https://github.com/Potajito/tuxgrid", REPOSITORY),
    ("git@github.com:Potajito/tuxgrid.git", REPOSITORY),
    ("ssh://git@github.com/Potajito/tuxgrid.git", REPOSITORY),
    ("https://user:token@github.com/Potajito/tuxgrid.git", REPOSITORY),
    ("https://gitlab.com/Potajito/tuxgrid.git", None),
    ("https://github.com/Potajito", None),
    ("", None),
])
def test_github_repository_from_remote(url, expected):
    assert release.github_repository_from_remote(url) == expected


@pytest.mark.parametrize("override,github_repository,origin_url,expected", [
    ("fork/launcher", "actions/repo", ORIGIN, "fork/launcher"),
    ("", "actions/repo", ORIGIN, "actions/repo"),
    (None, "actions/repo", "https://gitlab.com/Potajito/tuxgrid.git", "actions/repo"),
    (None, None, ORIGIN, REPOSITORY),
    (None, None, "https://gitlab.com/Potajito/tuxgrid.git", None),
    (None, None, None, None),
])
def test_release_repository_prefers_override_then_actions_then_origin(
    override, github_repository, origin_url, expected
):
    result = release.release_repository(
        override=override, github_repository=github_repository, origin_url=origin_url
    )

    assert result == expected


@pytest.mark.parametrize("repository", [
    "https://github.com/Potajito/tuxgrid", "Potajito", "two words/repo", "owner/repo/extra",
])
def test_release_repository_rejects_anything_but_owner_and_name(repository):
    with pytest.raises(release.ReleaseMetadataError):
        release.release_repository(override=repository)
    with pytest.raises(release.ReleaseMetadataError):
        release.update_information(repository, "0.7")


def test_zsync_sha1_reads_the_header_before_the_checksum_data(release_files):
    appimage, zsync, _ = release_files

    assert release.zsync_sha1(zsync) == hashlib.sha1(appimage.read_bytes()).hexdigest()
    zsync.write_bytes(b"zsync: 0.6.2\nSHA-1: 0123456789abcdef0123456789abcdef01234567\n\n" + os.urandom(64))
    assert release.zsync_sha1(zsync) == "0123456789abcdef0123456789abcdef01234567"
    zsync.write_bytes(b"zsync: 0.6.2\nSHA-1: not-a-digest\n\n")
    assert release.zsync_sha1(zsync) is None


def test_consistent_release_has_no_problems(release_files):
    assert problems(release_files) == []


def replace_appimage(release_files, tmp_path, information: str | None) -> Path:
    """Swap the release AppImage for one embedding ``information``, keeping the control file valid."""
    appimage, zsync, _ = release_files
    replacement = make_appimage(tmp_path / "replacement.AppImage", information)
    replacement.replace(appimage)
    zsync_file(zsync, appimage)
    return appimage


def test_problems_report_missing_update_information(release_files, tmp_path):
    appimage = replace_appimage(release_files, tmp_path, None)

    reported = problems(release_files)

    # Both the project's own reader and, when installed, readelf notice the loss.
    assert len(reported) == (2 if shutil.which("readelf") else 1)
    assert all(problem.startswith(f"{appimage}: ") and "None" in problem for problem in reported)


def test_problems_report_another_release_source(release_files, tmp_path):
    other = release.update_information("someone/else", "0.7")
    replace_appimage(release_files, tmp_path, other)

    reported = problems(release_files)

    assert len(reported) == (2 if shutil.which("readelf") else 1)
    assert all(f"{other!r}" in problem for problem in reported)


def test_problems_report_a_control_file_for_other_bytes(release_files):
    appimage, zsync, _ = release_files
    zsync_file(zsync, appimage, sha1="0" * 40)

    reported = problems(release_files)

    assert reported == [f"{zsync}: SHA-1 {'0' * 40} does not match {appimage}"]


def test_problems_report_a_missing_control_file(release_files):
    _, zsync, _ = release_files
    zsync.unlink()

    reported = problems(release_files)

    assert len(reported) == 1
    assert "cannot read the zsync control file" in reported[0]


def test_problems_report_desktop_keys_that_are_missing_or_duplicated(release_files):
    _, _, desktop = release_files

    desktop_entry(desktop, ["X-AppImage-Version=0.7"])
    assert sum("X-AppUpdate-Info=" in problem for problem in problems(release_files)) == 1

    desktop_entry(desktop, ["X-AppImage-Version=0.7", "X-AppImage-Version=0.8", f"X-AppUpdate-Info={INFORMATION}"])
    assert sum("X-AppImage-Version=0.7" in problem for problem in problems(release_files)) == 1

    desktop_entry(desktop, [f"X-AppUpdate-Info={INFORMATION}", "[Desktop Action launch]", "Name=Launch",
                            "X-AppImage-Version=0.7"])
    assert sum("X-AppImage-Version=0.7" in problem for problem in problems(release_files)) == 1


def test_problems_report_a_file_name_that_disagrees_with_the_version(release_files):
    appimage, _, _ = release_files
    renamed = appimage.with_name(release.appimage_name("0.8"))
    appimage.replace(renamed)

    reported = problems((renamed, release_files[1], release_files[2]))

    assert any(f"{renamed} is not named {release.appimage_name('0.7')}" in problem for problem in reported)


def test_problems_reject_a_version_that_is_not_a_release_number(release_files):
    with pytest.raises(release.ReleaseMetadataError):
        problems(release_files, version="latest")


@pytest.mark.skipif(shutil.which("readelf") is None, reason="readelf is not installed")
def test_gear_lever_reads_the_update_information_from_readelf(release_files, tmp_path):
    appimage = release_files[0]

    assert release.gear_lever_update_information(appimage) == INFORMATION
    assert release.gear_lever_update_information(make_appimage(tmp_path / "plain.AppImage")) is None


def fake_git(tmp_path: Path, answer: str = "", status: int = 0) -> Path:
    """Return a directory holding a ``git`` that answers every request alike."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "git").write_text(
        f"#!/bin/sh\nprintf '%s' {shlex.quote(answer)}\nexit {status}\n"
    )
    (bin_dir / "git").chmod(0o755)
    return bin_dir


def run_cli(*arguments, env=None, path: Path | None = None):
    environment = {key: value for key, value in os.environ.items()
                   if key not in {"TUXGRID_RELEASE_REPOSITORY", "TUXGRID_ORIGIN_URL",
                                  "GITHUB_REPOSITORY"}}
    if path is not None:
        environment["PATH"] = f"{path}{os.pathsep}{environment.get('PATH', '')}"
    environment.update(env or {})
    return subprocess.run(
        [sys.executable, str(CLI), *map(str, arguments)], env=environment,
        capture_output=True, text=True, timeout=120,
    )


def test_cli_update_info_comes_from_the_origin_remote(tmp_path):
    bin_dir = fake_git(tmp_path, "https://github.com/Potajito/tuxgrid.git\n")

    result = run_cli("update-info", "0.7", path=bin_dir)

    assert (result.returncode, result.stdout.strip()) == (0, INFORMATION)
    assert run_cli("repository", path=bin_dir).stdout.strip() == REPOSITORY


def test_cli_update_info_prefers_actions_and_explicit_settings(tmp_path):
    bin_dir = fake_git(tmp_path, "https://gitlab.com/Potajito/tuxgrid.git\n")
    actions = {"GITHUB_REPOSITORY": "actions/repo"}
    explicit = {**actions, "TUXGRID_RELEASE_REPOSITORY": "fork/launcher"}

    assert run_cli("update-info", "0.7", env=actions, path=bin_dir).stdout.strip() == (
        "gh-releases-zsync|actions|repo|latest|TuxGrid-*-x86_64.AppImage.zsync"
    )
    assert run_cli("repository", env=explicit, path=bin_dir).stdout.strip() == "fork/launcher"


def test_cli_update_info_is_empty_without_a_github_repository(tmp_path):
    bin_dir = fake_git(tmp_path, "https://gitlab.com/Potajito/tuxgrid.git\n")

    assert run_cli("update-info", "0.7", path=bin_dir).stdout == ""
    assert run_cli("repository", path=bin_dir).stdout == ""


def test_cli_uses_the_remote_handed_over_by_a_build_container(tmp_path):
    bin_dir = fake_git(tmp_path, "fatal: not a git repository", status=128)
    handed_over = {"TUXGRID_ORIGIN_URL": "git@github.com:Potajito/tuxgrid.git"}

    result = run_cli("update-info", "0.7", env=handed_over, path=bin_dir)

    assert result.stdout.strip() == INFORMATION


def test_cli_reports_settings_that_cannot_name_a_release(tmp_path):
    bin_dir = fake_git(tmp_path)

    invalid_repository = run_cli("update-info", "0.7", env={"TUXGRID_RELEASE_REPOSITORY": "Potajito"}, path=bin_dir)
    invalid_version = run_cli("update-info", "latest", path=bin_dir)

    assert (invalid_repository.returncode, invalid_repository.stdout) == (2, "")
    assert "expected owner/repository, got 'Potajito'" in invalid_repository.stderr
    assert invalid_version.returncode == 2
    assert "invalid release version" in invalid_version.stderr


def test_cli_verify_accepts_a_consistent_release(release_files):
    result = run_cli("verify", *release_files, "--repository", REPOSITORY, "--version", "0.7")

    assert result.returncode == 0, result.stderr
    assert "Verified TuxGrid-0.7-x86_64.AppImage" in result.stdout


def test_cli_verify_takes_the_repository_from_actions(release_files):
    result = run_cli("verify", *release_files, "--version", "0.7",
                     env={"GITHUB_REPOSITORY": REPOSITORY})

    assert result.returncode == 0, result.stderr


def test_cli_verify_lists_what_blocks_a_release(release_files):
    _, zsync, _ = release_files
    zsync.unlink()

    result = run_cli("verify", *release_files, "--repository", "someone/else", "--version", "0.7")

    assert result.returncode == 1
    assert "FAIL: " in result.stdout
    assert "cannot read the zsync control file" in result.stdout
    assert f"update information is {INFORMATION!r}, expected" in result.stdout


def test_cli_verify_needs_a_repository(release_files):
    result = run_cli("verify", *release_files, "--version", "0.7")

    assert result.returncode == 2
    assert "--repository" in result.stderr


@pytest.mark.skipif(shutil.which("readelf") is None, reason="readelf is not installed")
def test_cli_verify_checks_what_readelf_shows(release_files, tmp_path):
    appimage, _, _ = release_files
    make_appimage(tmp_path / "plain.AppImage").replace(appimage)

    result = run_cli("verify", *release_files, "--repository", REPOSITORY, "--version", "0.7")

    assert result.returncode == 1
    assert "readelf shows None" in result.stdout
