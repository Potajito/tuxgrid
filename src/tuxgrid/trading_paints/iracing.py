"""iRacing simulator detection and paint directory resolution for Linux/Proton."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import getpass
import os
from pathlib import Path
from typing import Any

from ..steam_discovery import SteamGame, discover_steam_games
from .irsdk.irsdk_data import DEFAULT_MIRROR_NAME

IRACING_STEAM_APP_ID = "266410"
IRACING_PAINT_SUBPATH = Path("Documents") / "iRacing" / "paint"


def default_shm_path() -> Path:
    """Return the default /dev/shm IRSDK mirror file path."""
    return Path("/dev/shm") / DEFAULT_MIRROR_NAME


def is_iracing_app_id(app_id: str | None) -> bool:
    """Return True when the Steam App ID matches iRacing."""
    return isinstance(app_id, str) and app_id.strip() == IRACING_STEAM_APP_ID


def is_iracing_profile(profile: Any, *, explicit_override: bool = False) -> bool:
    """Detect whether a profile targets iRacing, with optional explicit override.

    Accepts a Steam App ID string, a mapping with ``app_id``, or a profile
    object with ``app_id``. An explicit opt-in override (either passed as
    ``explicit_override=True`` or ``profile.trading_paints.override_detection``)
    allows non-Steam Wine/Proton iRacing profiles without treating
    ``enabled=True`` alone as overriding a non-iRacing App ID.
    """
    if explicit_override:
        return True
    if isinstance(profile, str):
        return is_iracing_app_id(profile)
    if isinstance(profile, Mapping):
        if bool(profile.get("override_detection", False)):
            return True
        tp = profile.get("trading_paints")
        if isinstance(tp, Mapping) and bool(tp.get("override_detection", False)):
            return True
        if getattr(tp, "override_detection", False) is True:
            return True
        app_id = profile.get("app_id")
        return is_iracing_app_id(app_id if isinstance(app_id, str) else None)
    if profile is None:
        return False
    tp = getattr(profile, "trading_paints", None)
    if getattr(tp, "override_detection", False) is True:
        return True
    app_id = getattr(profile, "app_id", None)
    return is_iracing_app_id(app_id if isinstance(app_id, str) else None)


def _clean_path_value(value: str | os.PathLike[str] | None, label: str) -> Path | None:
    if value is None:
        return None
    raw = os.fspath(value)
    if not isinstance(raw, str):
        raise ValueError(f"{label} must be a path string")
    if "\0" in raw:
        raise ValueError(f"{label} must not contain NUL")
    stripped = raw.strip()
    if not stripped:
        return None
    return Path(stripped).expanduser()


def _resolve_host_username(host_username: str | None) -> str | None:
    if host_username is not None:
        cleaned = host_username.strip()
        return cleaned or None
    env_user = os.environ.get("USER", "").strip()
    if env_user:
        return env_user
    try:
        user = getpass.getuser().strip()
        return user or None
    except Exception:
        return None


def _wineprefix_paint_dir(prefix: Path, host_username: str | None) -> Path:
    usernames: list[str] = ["steamuser"]
    resolved_host = _resolve_host_username(host_username)
    if resolved_host and resolved_host not in usernames:
        usernames.append(resolved_host)

    candidates = [
        prefix / "drive_c" / "users" / user / IRACING_PAINT_SUBPATH
        for user in usernames
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    for user, candidate in zip(usernames, candidates):
        if (prefix / "drive_c" / "users" / user).is_dir():
            return candidate
    return candidates[0]


def resolve_paint_dir(
    *,
    paint_dir_override: str | os.PathLike[str] | None = None,
    environment: Mapping[str, str | None] | None = None,
    app_id: str = IRACING_STEAM_APP_ID,
    steam_games: Sequence[SteamGame] | None = None,
    extra_steam_paths: list[Path] | None = None,
    include_default_steam_roots: bool = True,
    host_username: str | None = None,
) -> Path | None:
    """Resolve the target iRacing ``paint`` directory in precedence order.

    Resolution order:
    1. Explicit ``paint_dir_override``
    2. Profile ``STEAM_COMPAT_DATA_PATH`` / ``WINEPREFIX`` environment variables
    3. Steam library discovery for ``app_id`` (default ``"266410"``)
    """
    override = _clean_path_value(paint_dir_override, "paint_dir")
    if override is not None:
        return override

    env = environment or {}
    compat_data = _clean_path_value(env.get("STEAM_COMPAT_DATA_PATH"), "STEAM_COMPAT_DATA_PATH")
    if compat_data is not None:
        return compat_data / "pfx" / "drive_c" / "users" / "steamuser" / IRACING_PAINT_SUBPATH

    wineprefix = _clean_path_value(env.get("WINEPREFIX"), "WINEPREFIX")
    if wineprefix is not None:
        return _wineprefix_paint_dir(wineprefix, host_username)

    games = (
        list(steam_games)
        if steam_games is not None
        else discover_steam_games(
            extra_steam_paths=extra_steam_paths,
            include_default_roots=include_default_steam_roots,
        )
    )
    target_app_id = app_id.strip() if isinstance(app_id, str) else IRACING_STEAM_APP_ID
    for game in games:
        if game.app_id == target_app_id and game.library_path:
            lib = Path(game.library_path).expanduser()
            steamapps = lib if lib.name == "steamapps" else lib / "steamapps"
            return (
                steamapps
                / "compatdata"
                / target_app_id
                / "pfx"
                / "drive_c"
                / "users"
                / "steamuser"
                / IRACING_PAINT_SUBPATH
            )
    return None


def resolve_profile_paint_dir(profile: Any, **kwargs: Any) -> Path | None:
    """Resolve the target iRacing ``paint`` directory from a profile object."""
    if profile is None:
        return resolve_paint_dir(**kwargs)

    if isinstance(profile, Mapping):
        tp = profile.get("trading_paints")
        paint_dir_override = tp.get("paint_dir") if isinstance(tp, Mapping) else getattr(tp, "paint_dir", None)
        environment = profile.get("environment")
        app_id = profile.get("app_id", IRACING_STEAM_APP_ID)
    else:
        tp = getattr(profile, "trading_paints", None)
        paint_dir_override = getattr(tp, "paint_dir", None) if tp is not None else None
        environment = getattr(profile, "environment", None)
        app_id = getattr(profile, "app_id", IRACING_STEAM_APP_ID)

    return resolve_paint_dir(
        paint_dir_override=paint_dir_override,
        environment=environment,
        app_id=app_id if isinstance(app_id, str) and app_id.strip() else IRACING_STEAM_APP_ID,
        **kwargs,
    )
