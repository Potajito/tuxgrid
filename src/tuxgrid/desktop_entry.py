"""Parser and utilities for XDG Desktop Entry (.desktop) files."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shlex
from typing import Any


def _unescape_desktop_string(s: str) -> str:
    """Unescape an XDG desktop entry string value (\\s, \\n, \\t, \\r, \\\\)."""
    def repl(m: re.Match[str]) -> str:
        c = m.group(1)
        if c == "\\":
            return "\\"
        elif c == "s":
            return " "
        elif c == "n":
            return "\n"
        elif c == "t":
            return "\t"
        elif c == "r":
            return "\r"
        return m.group(0)

    return re.sub(r"\\([\\sntr])", repl, s)


def _parse_exec_command(exec_line: str) -> tuple[str, list[str], dict[str, str]]:
    """Parse an Exec line into (executable, args, env_vars), unwrapping /usr/bin/env if present.
    
    Adheres to the XDG Desktop Entry Specification for unescaping string values and arguments.
    """
    unescaped = _unescape_desktop_string(exec_line)
    try:
        tokens = shlex.split(unescaped)
    except Exception:
        tokens = unescaped.split()

    # Remove field codes defined by Desktop Entry Specification:
    # %f, %F, %u, %U, %d, %D, %n, %N, %i, %c, %k, %v, %m
    cleaned = [t for t in tokens if not re.match(r"^%[a-zA-Z]$", t)]
    if not cleaned:
        return "", [], {}

    env_vars: dict[str, str] = {}
    executable = cleaned[0]
    args = cleaned[1:]

    # If the command starts with env, unwrap environment variable assignments
    if executable in ("env", "/usr/bin/env", "/bin/env") and len(cleaned) > 1:
        idx = 1
        while idx < len(cleaned):
            token = cleaned[idx]
            if "=" in token and not token.startswith("-"):
                k, v = token.split("=", 1)
                env_vars[k] = v
                idx += 1
            elif token.startswith("-"):
                if token in ("-u", "--unset") and idx + 1 < len(cleaned):
                    idx += 2
                else:
                    idx += 1
            else:
                break
        if idx < len(cleaned):
            executable = cleaned[idx]
            args = cleaned[idx + 1:]

    return executable, args, env_vars


def parse_desktop_entry(path_or_file: str | Path) -> dict[str, Any]:
    """Parse an XDG .desktop file and extract its core execution metadata.

    Returns a dict with:
      - name: Human-readable name from Name=
      - executable: Primary executable command from Exec=
      - args: List of default arguments from Exec= (field codes stripped)
      - cwd: Working directory from Path= (or empty string)
      - terminal: Boolean whether Terminal=true
      - icon: Icon identifier or path from Icon=
      - comment: Description from Comment= or GenericName=
      - type: Desktop entry type (usually Application)
      - no_display: Boolean whether NoDisplay=true
      - hidden: Boolean whether Hidden=true
      - env: Dict of environment variables set via env
      - desktop_file: String path to the .desktop file
      - filename: Basename of the .desktop file
    """
    path = Path(path_or_file).expanduser()
    result: dict[str, Any] = {
        "name": "",
        "executable": "",
        "args": [],
        "cwd": "",
        "terminal": False,
        "icon": "",
        "comment": "",
        "type": "",
        "no_display": False,
        "hidden": False,
        "env": {},
        "desktop_file": str(path),
        "filename": path.name,
    }

    if not path.is_file():
        return result

    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return result

    in_desktop_entry = False
    exec_line = ""

    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            # We only parse the main [Desktop Entry] section
            in_desktop_entry = (line == "[Desktop Entry]")
            continue
        if not in_desktop_entry or "=" not in line:
            continue

        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()

        if key == "Name" and not result["name"]:
            result["name"] = _unescape_desktop_string(val)
        elif key == "Exec" and not exec_line:
            exec_line = val
        elif key == "Path" and not result["cwd"]:
            result["cwd"] = _unescape_desktop_string(val)
        elif key == "Terminal":
            result["terminal"] = val.lower() in ("true", "1", "yes")
        elif key == "Icon" and not result["icon"]:
            result["icon"] = _unescape_desktop_string(val)
        elif key == "Comment" and not result["comment"]:
            result["comment"] = _unescape_desktop_string(val)
        elif key == "GenericName" and not result["comment"]:
            result["comment"] = _unescape_desktop_string(val)
        elif key == "Type" and not result["type"]:
            result["type"] = val
        elif key == "NoDisplay":
            result["no_display"] = val.lower() in ("true", "1", "yes")
        elif key == "Hidden":
            result["hidden"] = val.lower() in ("true", "1", "yes")

    if exec_line:
        executable, args, env_vars = _parse_exec_command(exec_line)
        result["executable"] = executable
        result["args"] = args
        result["env"] = env_vars

    if not result["name"]:
        result["name"] = path.stem

    return result


def get_user_applications_dir() -> Path:
    """Return the user's applications directory based on XDG specifications."""
    xdg_data = os.environ.get("XDG_DATA_HOME")
    if xdg_data:
        p = Path(xdg_data) / "applications"
        if p.is_dir():
            return p
    home_app = Path.home() / ".local" / "share" / "applications"
    if home_app.is_dir():
        return home_app
    for parent in Path.home().parents:
        fallback = parent / ".local" / "share" / "applications"
        if fallback.is_dir():
            return fallback
    return home_app


def discover_desktop_entries(directory: str | Path | None = None) -> list[dict[str, Any]]:
    """Scan an applications directory (defaulting to user's ~/.local/share/applications)
    and return parsed application metadata for all valid displayable desktop entries.
    """
    app_dir = Path(directory).expanduser() if directory else get_user_applications_dir()
    if not app_dir.is_dir():
        return []

    entries: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    for path in sorted(app_dir.rglob("*.desktop")):
        try:
            if not path.is_file():
                continue
        except OSError:
            continue

        real_str = str(path.resolve()) if path.is_symlink() else str(path)
        if real_str in seen_paths:
            continue
        seen_paths.add(real_str)

        parsed = parse_desktop_entry(path)
        if not parsed.get("executable"):
            continue
        if parsed.get("type") and parsed["type"] != "Application":
            continue
        if parsed.get("no_display") or parsed.get("hidden"):
            continue
        name = parsed.get("name", "").strip()
        if not name:
            name = path.stem
            parsed["name"] = name
        if name.lower().startswith("uninstall"):
            continue

        entries.append(parsed)

    entries.sort(key=lambda x: x["name"].lower())
    return entries

