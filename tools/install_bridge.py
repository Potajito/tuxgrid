#!/usr/bin/env python3
"""Install the TuxGrid Sim Launcher host bridge from a source checkout."""
from __future__ import annotations

from pathlib import Path
import sys

# Keep this command usable directly from an uninstalled source checkout.
_source_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_source_root / "src"))
from tuxgrid.bridge_install import main  # noqa: E402


if __name__ == "__main__":
    main()
