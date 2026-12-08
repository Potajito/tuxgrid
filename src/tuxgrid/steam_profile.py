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

    def bridge_configuration(self) -> dict[str, Any]:
        return validate_configuration({"environment": self.environment,
                                       "wrappers": [[w.executable, *w.args] for w in self.wrappers]})


def validate_steam_profile(profile: SteamProfile) -> None:
    if not isinstance(profile, SteamProfile):
        raise ValueError("profile must be a SteamProfile")
    if not isinstance(profile.app_id, str) or not profile.app_id.isascii() or not profile.app_id.isdecimal():
        raise ValueError("app ID must contain ASCII digits")
    _string(profile.steam_executable, "steam_executable")
    _positive_number(profile.request_timeout, "request_timeout")
    if type(profile.clean_up_on_exit) is not bool:
        raise ValueError("clean_up_on_exit must be boolean")
    validate_profile(Profile(profile.name, Command("steam"), before=profile.before,
                             after=profile.after, wrappers=profile.wrappers))
    profile.bridge_configuration()


def _read_steam_profile(value: Any) -> SteamProfile:
    fields = {"name", "app_id", "environment", "wrappers", "before", "after", "steam_executable", "request_timeout", "clean_up_on_exit"}
    data = dict(_object(value, fields, {"name", "app_id"}, "Steam profile"))
    # Reuse the version 1 direct profile reader for normalized steps/wrappers.
    common = _read_profile({"name": data["name"], "simulator": {"executable": "steam"},
                            "before": data.get("before", []), "after": data.get("after", []),
                            "wrappers": data.get("wrappers", [])})
    data.update(before=common.before, after=common.after, wrappers=common.wrappers)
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
