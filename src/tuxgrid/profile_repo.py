"""Repository for managing multiple versioned Steam profiles safely.

Profiles are stored in a dedicated user-private directory ($XDG_CONFIG_HOME/tuxgrid/profiles/),
while preserving backward-compatibility with the default legacy single profile ($XDG_CONFIG_HOME/tuxgrid/steam-profile.json).
"""
from __future__ import annotations

from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any

from .profile import (Command, Step, Wrapper, _object, _unique_keys,
                      _write_document, default_profile_path)
from .steam_profile import (SteamProfile, SteamProfileStore, _read_steam_profile,
                            validate_steam_profile)


def default_profiles_directory() -> Path:
    """Default directory for storing multiple profiles."""
    return default_profile_path().parent / "profiles"


def sanitize_filename(name: str) -> str:
    """Create a safe filesystem stem from a profile name."""
    clean = re.sub(r"[^\w\s-]", "", name).strip().lower()
    clean = re.sub(r"[-\s]+", "-", clean)
    return clean or "profile"


class SteamProfileRepository:
    """Manages a collection of Steam profiles, persisting each as a version 1 JSON document."""

    def __init__(self, profiles_dir: str | os.PathLike[str] | None = None,
                 legacy_file: str | os.PathLike[str] | None = None):
        self.profiles_dir = Path(profiles_dir) if profiles_dir is not None else default_profiles_directory()
        self.legacy_store = SteamProfileStore(legacy_file)

    def _ensure_dir(self) -> None:
        if not self.profiles_dir.exists():
            self.profiles_dir.mkdir(parents=True, mode=0o700, exist_ok=True)

    def list_profiles(self) -> list[dict[str, Any]]:
        """List all discovered profiles with id, name, and file path."""
        profiles = []
        seen_ids = set()

        # Check profiles directory
        if self.profiles_dir.is_dir():
            for entry in sorted(self.profiles_dir.iterdir()):
                if entry.is_file() and entry.suffix == ".json" and not entry.name.startswith("."):
                    profile_id = entry.stem
                    try:
                        profile = self.load_profile(profile_id)
                        profiles.append({
                            "id": profile_id,
                            "name": profile.name,
                            "app_id": profile.app_id,
                            "path": str(entry),
                            "is_legacy": False,
                        })
                        seen_ids.add(profile_id)
                    except (OSError, ValueError):
                        # Invalid or corrupted file; list it with warning info
                        profiles.append({
                            "id": profile_id,
                            "name": f"{profile_id} (Corrupted/Invalid)",
                            "app_id": "",
                            "path": str(entry),
                            "is_legacy": False,
                            "corrupted": True,
                        })
                        seen_ids.add(profile_id)

        # Check legacy steam-profile.json
        if self.legacy_store.path.is_file():
            legacy_id = "default"
            if legacy_id not in seen_ids:
                try:
                    profile = self.legacy_store.load()
                    profiles.insert(0, {
                        "id": legacy_id,
                        "name": profile.name or "Default Profile",
                        "app_id": profile.app_id,
                        "path": str(self.legacy_store.path),
                        "is_legacy": True,
                    })
                except (OSError, ValueError):
                    profiles.insert(0, {
                        "id": legacy_id,
                        "name": "Default Profile (Corrupted/Invalid)",
                        "app_id": "",
                        "path": str(self.legacy_store.path),
                        "is_legacy": True,
                        "corrupted": True,
                    })

        return profiles

    def profile_path(self, profile_id: str) -> Path:
        if profile_id == "default":
            return self.legacy_store.path
        return self.profiles_dir / f"{profile_id}.json"

    def load_profile(self, profile_id: str) -> SteamProfile:
        path = self.profile_path(profile_id)
        if not path.is_file():
            raise FileNotFoundError(f"Profile not found: {profile_id}")
        with path.open("r", encoding="utf-8") as stream:
            document = json.load(stream, object_pairs_hook=_unique_keys)
        data = _object(document, {"version", "kind", "profile"}, {"version", "kind", "profile"}, "document")
        if type(data["version"]) is not int or data["version"] != 1 or data["kind"] != "steam":
            raise ValueError(f"unsupported Steam profile document in {path}")
        return _read_steam_profile(data["profile"])

    def save_profile(self, profile: SteamProfile, profile_id: str | None = None) -> str:
        """Save a profile. If profile_id is not given, derive one from profile.name."""
        validate_steam_profile(profile)
        self._ensure_dir()

        if profile_id is None:
            base_id = sanitize_filename(profile.name)
            profile_id = base_id
            counter = 1
            while (self.profiles_dir / f"{profile_id}.json").exists():
                profile_id = f"{base_id}-{counter}"
                counter += 1

        target_path = self.profile_path(profile_id)
        # If writing to legacy store
        if profile_id == "default" and target_path == self.legacy_store.path:
            self.legacy_store.save(profile)
            return "default"

        _write_document(target_path, {"version": 1, "kind": "steam", "profile": asdict(profile)})
        return profile_id

    def create_profile(self, name: str, app_id: str = "266410") -> tuple[str, SteamProfile]:
        """Create and save a new profile with defaults."""
        profile = SteamProfile(name=name, app_id=app_id)
        profile_id = self.save_profile(profile)
        return profile_id, profile

    def duplicate_profile(self, source_id: str, new_name: str | None = None) -> tuple[str, SteamProfile]:
        """Duplicate an existing profile with a new name and ID."""
        source = self.load_profile(source_id)
        copy_name = new_name or f"{source.name} (Copy)"
        new_profile = SteamProfile(
            name=copy_name,
            app_id=source.app_id,
            environment=dict(source.environment),
            wrappers=tuple(source.wrappers),
            before=tuple(source.before),
            after=tuple(source.after),
            steam_executable=source.steam_executable,
            request_timeout=source.request_timeout,
            clean_up_on_exit=source.clean_up_on_exit,
            inhibit_screensaver=source.inhibit_screensaver,
            trading_paints=source.trading_paints,
        )
        new_id = self.save_profile(new_profile)
        return new_id, new_profile

    def delete_profile(self, profile_id: str) -> bool:
        """Delete a profile file safely."""
        if profile_id == "default":
            # For legacy default file, remove it if it exists
            if self.legacy_store.path.is_file():
                self.legacy_store.path.unlink()
                return True
            return False

        path = self.profiles_dir / f"{profile_id}.json"
        if path.is_file():
            path.unlink()
            return True
        return False
