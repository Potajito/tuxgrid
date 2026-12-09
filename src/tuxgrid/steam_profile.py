"""A separately stored, versioned Steam profile; direct profiles stay untouched."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
from typing import Any

from .profile import (Command, Profile, Step, Wrapper, _object, _positive_number,
                      _read_profile, _string, _unique_keys, _write_document,
                      default_profile_path, validate_profile)
from .steam_bridge import validate_configuration


VALID_RELOAD_TEXTURES_MODES: frozenset[str] = frozenset({"manual", "auto"})


@dataclass(frozen=True)
class TradingPaintsConfig:
    """Per-profile configuration for native Trading Paints integration."""

    enabled: bool = False
    clean_up_on_exit: bool = True
    preserve_existing_paints: bool = True
    paint_dir: str | None = None
    shm_path: str | None = None
    reload_textures: str = "auto"
    override_detection: bool = False


@dataclass(frozen=True)
class SteamProfile:
    name: str
    app_id: str
    environment: dict[str, str | None] = field(default_factory=dict)
    wrappers: tuple[Wrapper, ...] = ()
    before: tuple[Step, ...] = ()
    after: tuple[Step, ...] = ()
    steam_executable: str = "steam"
    request_timeout: float = 30.0
    clean_up_on_exit: bool = True
    inhibit_screensaver: bool = True
    trading_paints: TradingPaintsConfig = field(default_factory=TradingPaintsConfig)

    def bridge_configuration(self) -> dict[str, Any]:
        return validate_configuration({"environment": self.environment,
                                       "wrappers": [[w.executable, *w.args] for w in self.wrappers]})


def validate_trading_paints_config(config: TradingPaintsConfig) -> None:
    """Validate Trading Paints profile settings without probing the filesystem."""
    if not isinstance(config, TradingPaintsConfig):
        raise ValueError("trading_paints must be a TradingPaintsConfig")
    for field_name in ("enabled", "clean_up_on_exit", "preserve_existing_paints", "override_detection"):
        if type(getattr(config, field_name)) is not bool:
            raise ValueError(f"trading_paints.{field_name} must be boolean")
    for path_field in ("paint_dir", "shm_path"):
        value = getattr(config, path_field)
        if value is not None:
            _string(value, f"trading_paints.{path_field}")
            if not value.strip():
                raise ValueError(f"trading_paints.{path_field} must not be whitespace-only")
    if not isinstance(config.reload_textures, str) or config.reload_textures not in VALID_RELOAD_TEXTURES_MODES:
        raise ValueError("trading_paints.reload_textures must be 'manual' or 'auto'")


def validate_steam_profile(profile: SteamProfile) -> None:
    if not isinstance(profile, SteamProfile):
        raise ValueError("profile must be a SteamProfile")
    if not isinstance(profile.app_id, str) or not profile.app_id.isascii() or not profile.app_id.isdecimal():
        raise ValueError("app ID must contain ASCII digits")
    _string(profile.steam_executable, "steam_executable")
    _positive_number(profile.request_timeout, "request_timeout")
    if type(profile.clean_up_on_exit) is not bool:
        raise ValueError("clean_up_on_exit must be boolean")
    if type(profile.inhibit_screensaver) is not bool:
        raise ValueError("inhibit_screensaver must be boolean")
    validate_trading_paints_config(profile.trading_paints)
    validate_profile(Profile(profile.name, Command("steam"), before=profile.before,
                             after=profile.after, wrappers=profile.wrappers))
    profile.bridge_configuration()


def _read_trading_paints(value: Any) -> TradingPaintsConfig:
    fields = {
        "enabled",
        "clean_up_on_exit",
        "preserve_existing_paints",
        "paint_dir",
        "shm_path",
        "reload_textures",
        "override_detection",
    }
    data = dict(_object(value, fields, set(), "trading_paints"))
    config = TradingPaintsConfig(**data)
    validate_trading_paints_config(config)
    return config


def _read_steam_profile(value: Any) -> SteamProfile:
    fields = {
        "name",
        "app_id",
        "environment",
        "wrappers",
        "before",
        "after",
        "steam_executable",
        "request_timeout",
        "clean_up_on_exit",
        "inhibit_screensaver",
        "trading_paints",
    }
    data = dict(_object(value, fields, {"name", "app_id"}, "Steam profile"))
    # Reuse the version 1 direct profile reader for normalized steps/wrappers.
    common = _read_profile({"name": data["name"], "simulator": {"executable": "steam"},
                            "before": data.get("before", []), "after": data.get("after", []),
                            "wrappers": data.get("wrappers", [])})
    data.update(before=common.before, after=common.after, wrappers=common.wrappers)
    if "trading_paints" in data:
        data["trading_paints"] = _read_trading_paints(data["trading_paints"])
    profile = SteamProfile(**data)
    validate_steam_profile(profile)
    return profile


class SteamProfileStore:
    """One Steam profile in a separate file, rejecting unknown or invalid data."""
    def __init__(self, path: str | os.PathLike[str] | None = None):
        self.path = Path(path) if path is not None else default_profile_path().with_name("steam-profile.json")

    def load(self) -> SteamProfile:
        with self.path.open("r", encoding="utf-8") as stream:
            document = json.load(stream, object_pairs_hook=_unique_keys)
        data = _object(document, {"version", "kind", "profile"}, {"version", "kind", "profile"}, "document")
        if type(data["version"]) is not int or data["version"] != 1 or data["kind"] != "steam":
            raise ValueError("unsupported Steam profile document")
        return _read_steam_profile(data["profile"])

    def save(self, profile: SteamProfile) -> None:
        validate_steam_profile(profile)
        if self.path.exists() or self.path.is_symlink():
            self.load()
        _write_document(self.path, {"version": 1, "kind": "steam", "profile": asdict(profile)})
