"""Generate reviewable Steam bridge setup text without changing user files."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
import shlex

from .steam_profile import SteamProfile, validate_steam_profile
from .steam_bridge import MESSAGE_LIMIT


@dataclass(frozen=True)
class SteamSetupPreview:
    steam_launch_options: str
    fallback_json: str


def preview_steam_setup(profile: SteamProfile, *, bridge_path: str, socket_path: str,
                        fallback_path: str) -> SteamSetupPreview:
    """Build launch options and fallback JSON; caller must review and install them.

    Paths are host paths and must be stable and visible to Steam. The caller is
    responsible for private storage and verifying the copied options in Steam.
    """
    validate_steam_profile(profile)
    for label, path in (("bridge", bridge_path), ("socket", socket_path), ("fallback", fallback_path)):
        if (not isinstance(path, str) or not os.path.isabs(path) or "\0" in path
                or "\n" in path or "\r" in path or "%command%" in path):
            raise ValueError(f"{label} must be an absolute single-line path without %command%")
    options = shlex.join([bridge_path, "--socket", socket_path, "--fallback", fallback_path, "--"])
    fallback = json.dumps(profile.bridge_configuration(), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if len(fallback.encode("utf-8")) > MESSAGE_LIMIT:
        raise ValueError("fallback configuration is too large for the bridge")
    return SteamSetupPreview(options + " %command%", fallback)


def prepare_steam_setup(profile: SteamProfile, *, bridge_path: str, socket_path: str,
                        directory: str, original_options: bytes) -> SteamSetupPreview:
    """Create a private, new review bundle without touching Steam or existing files.

    The supplied original bytes are backed up exactly. The generated fallback
    reflects the profile, which the caller must compare with those options.
    An interrupted write can leave an incomplete directory; READY is created
    last, and the caller can inspect or remove the directory before retrying.
    """
    import stat
    from pathlib import Path

    if not isinstance(directory, str) or not os.path.isabs(directory) or "\0" in directory:
        raise ValueError("setup directory must be an absolute path")
    if not isinstance(original_options, bytes) or len(original_options) > 65536:
        raise ValueError("original options must be bytes of at most 65536 bytes")
    target = Path(directory)
    parent = target.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        raise ValueError("setup parent must be private and owned by this user")
    preview = preview_steam_setup(profile, bridge_path=bridge_path, socket_path=socket_path,
                                  fallback_path=str(target / "fallback.json"))
    # mkdir refuses both existing directories and symlinks; do not alter them.
    target.mkdir(mode=0o700)
    documents = (
        ("original-options.txt", original_options),
        ("fallback.json", preview.fallback_json.encode("utf-8")),
        ("steam-options.txt", (preview.steam_launch_options + "\n").encode("utf-8")),
        ("READY", b"Review the backup, fallback and new options before changing Steam.\n"),
    )
    for name, content in documents:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(target / name, flags, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    return preview


def main(argv: list[str] | None = None) -> int:
    import argparse
    from pathlib import Path
    from .steam_profile import SteamProfileStore

    parser = argparse.ArgumentParser(description="Prepare a new review bundle; never edits Steam settings")
    parser.add_argument("--profile", required=True, help="saved Steam profile JSON")
    parser.add_argument("--bridge", required=True, help="absolute installed bridge path")
    parser.add_argument("--socket", required=True, help="absolute private broker socket path")
    parser.add_argument("--directory", required=True, help="new directory under a private parent")
    parser.add_argument("--original-options-file", required=True, help="file containing the exact current Steam options")
    args = parser.parse_args(argv)
    try:
        with Path(args.original_options_file).open("rb") as stream:
            original = stream.read(65537)
        preview = prepare_steam_setup(SteamProfileStore(args.profile).load(), bridge_path=args.bridge,
                                      socket_path=args.socket, directory=args.directory,
                                      original_options=original)
    except (OSError, ValueError) as error:
        parser.exit(1, f"setup preparation failed: {error}\n")
    print(f"Review bundle: {args.directory}")
    print("Compare the backup and fallback before copying these options into Steam:")
    print(preview.steam_launch_options)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
