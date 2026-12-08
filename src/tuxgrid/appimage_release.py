"""Update metadata and release files for the TuxGrid Sim Launcher AppImage.

Gear Lever, AppImageUpdate and compatible update managers read a
``gh-releases-zsync`` string from the AppImage's ``.upd_info`` section, select
the release asset matching its filename glob, and expect the AppImage under the
same name without ``.zsync``. Gear Lever reports an update when the control
file's ``SHA-1`` differs from the whole-file SHA-1 of the installed AppImage,
and shows ``X-AppImage-Version`` from the desktop entry as the installed version.
"""

from __future__ import annotations

from pathlib import Path
import hashlib
import re
import shutil
import subprocess

from . import appimage_manager
from .versioning import Version

TRANSPORT = "gh-releases-zsync"
RELEASE_CHANNEL = "latest"
APPIMAGE_GLOB = "TuxGrid-*-x86_64.AppImage"
ZSYNC_GLOB = f"{APPIMAGE_GLOB}.zsync"

_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_GITHUB_REMOTE = re.compile(
    r"(?:git@github\.com:|ssh://git@github\.com/|https?://(?:[^/@]+@)?github\.com/)"
    r"(.+?)(?:\.git)?/?"
)
_ZSYNC_SHA1 = re.compile(r"SHA-1:\s*([0-9a-f]{40})")
# Gear Lever's own extraction from the readelf output of .upd_info.
_GEAR_LEVER_UPDATE_INFORMATION = re.compile(r"gh-releases-zsync\|.*(.zsync)")


class ReleaseMetadataError(ValueError):
    """Release metadata was given in a form that cannot describe a release."""


def appimage_name(version: str) -> str:
    """Release asset name for ``version``."""
    parsed = Version.parse(version)
    if parsed is None:
        raise ReleaseMetadataError(f"invalid release version: {version!r}")
    return APPIMAGE_GLOB.replace("*", parsed.string)


def github_repository_from_remote(url: str) -> str | None:
    """``owner/repository`` of a github.com remote, or ``None`` for any other host."""
    match = _GITHUB_REMOTE.fullmatch(url.strip())
    if match and _REPOSITORY.fullmatch(match.group(1)):
        return match.group(1)
    return None


def release_repository(
    *,
    override: str | None = None,
    github_repository: str | None = None,
    origin_url: str | None = None,
) -> str | None:
    """``owner/repository`` of the GitHub releases that distribute the AppImage.

    An explicit ``override`` wins, then ``github_repository`` as Actions provides
    it, then the checkout's ``origin_url``. ``None`` means that no GitHub
    repository is known to publish this build.
    """
    repository = (override or github_repository or "").strip()
    if not repository:
        return github_repository_from_remote(origin_url or "")
    if not _REPOSITORY.fullmatch(repository):
        raise ReleaseMetadataError(f"expected owner/repository, got {repository!r}")
    return repository


def update_information(repository: str, version: str) -> str:
    """The string to embed in an AppImage of ``version`` released by ``repository``."""
    if not _REPOSITORY.fullmatch(repository):
        raise ReleaseMetadataError(f"expected owner/repository, got {repository!r}")
    owner, name = repository.split("/", 1)
    return "|".join((TRANSPORT, owner, name, RELEASE_CHANNEL, ZSYNC_GLOB))


def zsync_sha1(path: Path) -> str | None:
    """``SHA-1`` from a zsync control file's header, read the way Gear Lever reads it."""
    with path.open("rb") as stream:
        header = stream.read(4096)
    match = _ZSYNC_SHA1.search(header.split(b"\n\n", 1)[0].decode("ascii", errors="replace"))
    return match.group(1) if match else None


def _file_sha1(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def gear_lever_update_information(appimage: Path) -> str | None:
    """Update information taken from ``readelf`` the same way Gear Lever takes it.

    ``None`` also when ``readelf`` is not installed.
    """
    readelf = shutil.which("readelf")
    if readelf is None:
        return None
    output = subprocess.run(
        [readelf, "--string-dump=.upd_info", "--wide", str(appimage)],
        check=False, capture_output=True, text=True, errors="replace", timeout=60,
    ).stdout
    match = _GEAR_LEVER_UPDATE_INFORMATION.search(output.replace("\n", " ") + " ")
    return match[0].strip() if match else None


def _desktop_entry_keys(path: Path) -> dict[str, list[str]]:
    keys: dict[str, list[str]] = {}
    group = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("["):
            group = line
        elif group == "[Desktop Entry]" and "=" in line:
            key, value = line.split("=", 1)
            keys.setdefault(key.strip(), []).append(value)
    return keys


def release_problems(
    appimage: Path, zsync: Path, desktop: Path, *, repository: str, version: str
) -> list[str]:
    """Reasons an update manager could not use this release; empty when it can."""
    parsed = Version.parse(version)
    if parsed is None:
        raise ReleaseMetadataError(f"invalid release version: {version!r}")
    version = parsed.string
    expected = update_information(repository, version)
    problems: list[str] = []

    if appimage.name != appimage_name(version):
        problems.append(f"{appimage} is not named {appimage_name(version)}")
    try:
        embedded = appimage_manager.embedded_update_information(appimage)
    except appimage_manager.AppImageError as exc:
        embedded = None
        problems.append(f"{appimage}: {exc}")
    if embedded != expected:
        problems.append(f"{appimage}: update information is {embedded!r}, expected {expected!r}")
    if shutil.which("readelf") is not None:
        seen = gear_lever_update_information(appimage)
        if seen != expected:
            problems.append(f"{appimage}: readelf shows {seen!r} in .upd_info, expected {expected!r}")

    try:
        digest = zsync_sha1(zsync)
    except OSError as exc:
        digest = None
        problems.append(f"{zsync}: cannot read the zsync control file: {exc}")
    if digest is not None and digest != _file_sha1(appimage):
        problems.append(f"{zsync}: SHA-1 {digest} does not match {appimage}")

    try:
        keys = _desktop_entry_keys(desktop)
    except OSError as exc:
        problems.append(f"{desktop}: cannot read the desktop entry: {exc}")
    else:
        for key, value in (("X-AppImage-Version", version), ("X-AppUpdate-Info", expected)):
            if keys.get(key) != [value]:
                problems.append(
                    f"{desktop}: expected one {key}={value} line in [Desktop Entry], "
                    f"found {keys.get(key, [])}"
                )
    return problems
