#!/usr/bin/env python3
"""CLI entry point to compose and verify TuxGrid Sim Launcher AppImage release metadata."""

import argparse
import os
from pathlib import Path
import subprocess
import sys

# Ensure src is in python path
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root / "src"))

from tuxgrid import appimage_release
from tuxgrid.appimage_release import ReleaseMetadataError


def origin_url() -> str | None:
    """Origin remote of the checkout, supplied by a build container or read with Git."""
    supplied = os.environ.get("TUXGRID_ORIGIN_URL", "").strip()
    if supplied:
        return supplied
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "remote", "get-url", "origin"],
            check=True, capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def repository() -> str | None:
    return appimage_release.release_repository(
        override=os.environ.get("TUXGRID_RELEASE_REPOSITORY"),
        github_repository=os.environ.get("GITHUB_REPOSITORY"),
        origin_url=origin_url(),
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compose and verify the update metadata of an AppImage release."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    update_info = commands.add_parser(
        "update-info", help="print the update information to embed in an AppImage"
    )
    update_info.add_argument("version", help="release version of the AppImage")
    commands.add_parser(
        "repository", help="print owner/repository of the releases, if known"
    )
    verify = commands.add_parser(
        "verify", help="check a built AppImage, its .zsync file and its desktop entry"
    )
    verify.add_argument("appimage", type=Path)
    verify.add_argument("zsync", type=Path)
    verify.add_argument("desktop", type=Path)
    verify.add_argument(
        "--repository", default=os.environ.get("GITHUB_REPOSITORY"),
        help="owner/repository publishing the release (default: GITHUB_REPOSITORY)",
    )
    verify.add_argument("--version", required=True, help="release version of the AppImage")

    args = parser.parse_args()
    try:
        if args.command == "update-info":
            # Reject a version that cannot name an asset even when no repository is known.
            appimage_release.appimage_name(args.version)
            resolved = repository()
            if resolved is not None:
                print(appimage_release.update_information(resolved, args.version))
        elif args.command == "repository":
            resolved = repository()
            if resolved is not None:
                print(resolved)
        else:
            if not args.repository:
                parser.error("verify needs --repository or GITHUB_REPOSITORY")
            problems = appimage_release.release_problems(
                args.appimage, args.zsync, args.desktop,
                repository=args.repository, version=args.version,
            )
            for problem in problems:
                print(f"FAIL: {problem}")
            if problems:
                return 1
            print(f"Verified {args.appimage.name}: update information, zsync SHA-1 and "
                  f"desktop entry match {args.repository} release {args.version}")
    except ReleaseMetadataError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
