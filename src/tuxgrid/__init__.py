"""Headless core for simulator launch sessions."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess

_version_file = Path(__file__).with_name("_build_version.txt")


def _source_version() -> str:
    checkout = Path(__file__).resolve().parents[2]
    if (checkout / ".git").exists():
        try:
            tag = subprocess.run(
                ["git", "describe", "--tags", "--match", "v[0-9]*", "--abbrev=0"],
                cwd=checkout, check=True, capture_output=True, text=True, timeout=2,
            ).stdout.strip()
            if re.fullmatch(r"v[0-9]+\.[0-9]+(?:\.[0-9]+)?", tag):
                return tag[1:]
        except (OSError, subprocess.SubprocessError):
            pass
    return "0.8"


__version__ = os.environ.get("TUXGRID_VERSION") or (
    _version_file.read_text(encoding="utf-8").strip() if _version_file.is_file() else _source_version()
)
