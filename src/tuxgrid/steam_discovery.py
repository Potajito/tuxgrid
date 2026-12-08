"""Steam game and library discovery for Linux.

Discovers all installed Steam games (both Proton/Wine and Linux-native titles)
by parsing Steam library configurations (libraryfolders.vdf) and application
manifests (appmanifest_<appid>.acf) across native, Flatpak, Snap, and custom
library folders.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import re
from typing import Any, Iterable

KNOWN_TOOL_APP_IDS: frozenset[str] = frozenset({
    "228980",   # Steamworks Common Redistributables
    "1070560",  # Steam Linux Runtime 3.0 (sniper)
    "1391110",  # Steam Linux Runtime 2.0 (soldier)
    "1628350",  # Steam Linux Runtime 1.0 (scout)
    "894820",   # Proton 3.7
    "961940",   # Proton 3.16
    "1054830",  # Proton 4.2
    "1113280",  # Proton 4.11
    "1245040",  # Proton 5.0
    "1420170",  # Proton 5.13
    "1580130",  # Proton 6.3
    "1887720",  # Proton 7.0
    "2348590",  # Proton 8.0
    "2805730",  # Proton 9.0
    "1493710",  # Proton Experimental
    "2180100",  # Proton Hotfix
    "250820",   # SteamVR
})

_TOOL_NAME_PREFIXES = (
    "steam linux runtime",
    "proton ",
    "steamworks common redistributables",
    "steamvr",
    "steam controller config",
)


@dataclass(frozen=True)
class SteamGame:
    """Represents an installed Steam application."""
    app_id: str
    name: str
    install_dir: str = ""
    library_path: str = ""
    is_tool: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def is_known_tool(app_id: str, name: str) -> bool:
    """Return True if the title represents a Steam tool or runtime rather than a game."""
    if app_id in KNOWN_TOOL_APP_IDS:
        return True
    lower = name.strip().lower()
    return any(lower.startswith(prefix) for prefix in _TOOL_NAME_PREFIXES)


def tokenize_vdf(text: str) -> list[str]:
    """Tokenize Valve KeyValues VDF/ACF text into a list of strings and braces."""
    pattern = re.compile(r"//[^\n]*|(\"(?:\\.|[^\"\\])*\")|(\{|\})|([^\s\"{}]+)")
    tokens: list[str] = []
    for match in pattern.finditer(text):
        if match.group(0).startswith("//"):
            continue
        m_quoted = match.group(1)
        m_brace = match.group(2)
        m_bare = match.group(3)
        if m_quoted is not None:
            val = m_quoted[1:-1].replace('\\"', '"').replace("\\\\", "\\")
            tokens.append(val)
        elif m_brace is not None:
            tokens.append(m_brace)
        elif m_bare is not None:
            tokens.append(m_bare)
    return tokens


def parse_vdf_mapping(tokens: list[str], start: int = 0) -> tuple[dict[str, Any], int]:
    """Parse tokens into a nested dictionary mapping."""
    res: dict[str, Any] = {}
    idx = start
    while idx < len(tokens):
        token = tokens[idx]
        idx += 1
        if token == "}":
            return res, idx

        key = token
        if idx >= len(tokens):
            break

        val_token = tokens[idx]
        if val_token == "{":
            nested, idx = parse_vdf_mapping(tokens, idx + 1)
            # Handle potential duplicate keys (e.g. repeated apps)
            if key in res and isinstance(res[key], dict):
                res[key].update(nested)
            else:
                res[key] = nested
        else:
            idx += 1
            res[key] = val_token
    return res, idx


def parse_vdf(text: str) -> dict[str, Any]:
    """Parse Valve KeyValues VDF text into a Python dictionary."""
    tokens = tokenize_vdf(text)
    res, _ = parse_vdf_mapping(tokens, 0)
    return res


def default_steam_roots() -> list[Path]:
    """Return list of standard Steam root directories on Linux."""
    roots: list[Path] = []

    # Environment variables
    for env_var in ("STEAM_BASE_FOLDER", "STEAM_DIR", "STEAM_HOME"):
        val = os.environ.get(env_var)
        if val:
            roots.append(Path(val).expanduser())

    home = Path.home()
    candidates = [
        # Standard native Steam paths
        home / ".local" / "share" / "Steam",
        home / ".steam" / "steam",
        home / ".steam" / "root",
        # Flatpak Steam
        home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
        home / ".var" / "app" / "com.valvesoftware.Steam" / ".steam" / "steam",
        # Snap Steam
        home / "snap" / "steam" / "common" / ".local" / "share" / "Steam",
        home / "snap" / "steam" / "common" / ".steam" / "steam",
    ]

    seen = set()
    for cand in candidates:
        try:
            resolved = cand.resolve()
            if resolved.is_dir() and resolved not in seen:
                seen.add(resolved)
                roots.append(resolved)
        except (OSError, PermissionError):
            pass
    return roots


def find_library_folders(steam_roots: Iterable[Path]) -> list[Path]:
    """Extract all Steam library folders by parsing libraryfolders.vdf from the given Steam roots."""
    library_paths: list[Path] = []
    seen: set[Path] = set()

    for root in steam_roots:
        try:
            resolved_root = root.resolve()
            if resolved_root not in seen and resolved_root.is_dir():
                seen.add(resolved_root)
                library_paths.append(resolved_root)
        except (OSError, PermissionError):
            continue

        vdf_candidates = [
            root / "steamapps" / "libraryfolders.vdf",
            root / "config" / "libraryfolders.vdf",
            root / "libraryfolders.vdf",
        ]

        for vdf_file in vdf_candidates:
            if not vdf_file.is_file():
                continue
            try:
                text = vdf_file.read_text(encoding="utf-8", errors="replace")
                data = parse_vdf(text)
                folders_data = data.get("libraryfolders") or data.get("LibraryFolders") or {}
                if isinstance(folders_data, dict):
                    for k, val in folders_data.items():
                        path_str = ""
                        if isinstance(val, dict):
                            path_str = val.get("path", "")
                        elif isinstance(val, str):
                            path_str = val
                        if path_str:
                            p = Path(path_str).expanduser()
                            try:
                                resolved = p.resolve()
                                if resolved.is_dir() and resolved not in seen:
                                    seen.add(resolved)
                                    library_paths.append(resolved)
                            except (OSError, PermissionError):
                                pass
            except (OSError, PermissionError, ValueError):
                continue

    return library_paths


def parse_app_manifest(manifest_path: Path) -> SteamGame | None:
    """Parse a single appmanifest_<appid>.acf file into a SteamGame object."""
    try:
        text = manifest_path.read_text(encoding="utf-8", errors="replace")
        data = parse_vdf(text)
        app_state = data.get("AppState") or data
        if not isinstance(app_state, dict):
            return None

        app_id = str(app_state.get("appid", "")).strip()
        if not app_id:
            m = re.search(r"appmanifest_(\d+)\.acf$", manifest_path.name)
            if m:
                app_id = m.group(1)

        if not app_id:
            return None

        name = str(app_state.get("name", "")).strip()
        if not name:
            name = f"Steam App {app_id}"

        install_dir = str(app_state.get("installdir", "")).strip()
        lib_path = str(manifest_path.parent.parent) if manifest_path.parent.name == "steamapps" else str(manifest_path.parent)

        return SteamGame(
            app_id=app_id,
            name=name,
            install_dir=install_dir,
            library_path=lib_path,
            is_tool=is_known_tool(app_id, name),
        )
    except (OSError, PermissionError, ValueError):
        return None


def discover_steam_games(extra_steam_paths: list[Path] | None = None,
                         include_default_roots: bool = True) -> list[SteamGame]:
    """Discover all installed Steam games (both Proton and native) across all detected libraries.

    Returns a sorted list of SteamGame objects (games first, then tools; alphabetically by name).
    """
    roots = default_steam_roots() if include_default_roots else []
    if extra_steam_paths:
        roots.extend(extra_steam_paths)

    libraries = find_library_folders(roots)
    if extra_steam_paths:
        for p in extra_steam_paths:
            try:
                resolved = p.resolve()
                if resolved.is_dir() and resolved not in libraries:
                    libraries.append(resolved)
            except (OSError, PermissionError):
                pass

    games_by_id: dict[str, SteamGame] = {}

    for lib in libraries:
        steamapps_dir = lib / "steamapps" if (lib / "steamapps").is_dir() else lib
        try:
            for manifest_file in steamapps_dir.glob("appmanifest_*.acf"):
                game = parse_app_manifest(manifest_file)
                if game and game.app_id not in games_by_id:
                    games_by_id[game.app_id] = game
        except (OSError, PermissionError):
            continue

    # Sort: games first, tools second; case-insensitive alphabetical by name
    sorted_games = sorted(
        games_by_id.values(),
        key=lambda g: (1 if g.is_tool else 0, g.name.lower(), g.app_id)
    )
    return sorted_games
