"""Versioned, validated profiles for direct-command sessions.

Profiles contain data only: no shell expansion or automatic execution occurs here.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any


@dataclass(frozen=True)
class Command:
    executable: str
    args: tuple[str, ...] = ()
    cwd: str | None = None
    # None means remove the variable; "" is an explicitly empty value.
    env: dict[str, str | None] = field(default_factory=dict)


@dataclass(frozen=True)
class Wrapper:
    executable: str
    args: tuple[str, ...] = ()


@dataclass(frozen=True)
class Readiness:
    kind: str = "started"
    value: str | float | None = None
    timeout: float = 30.0


@dataclass(frozen=True)
class Step:
    name: str
    command: Command
    readiness: Readiness = field(default_factory=Readiness)
    required: bool = True
    stop_on_end: bool = False
    existing_path: str | None = None


@dataclass(frozen=True)
class Profile:
    name: str
    simulator: Command
    before: tuple[Step, ...] = ()
    after: tuple[Step, ...] = ()
    wrappers: tuple[Wrapper, ...] = ()
    simulator_stop_on_end: bool = False


def _string(value: Any, label: str, *, empty: bool = False) -> None:
    if not isinstance(value, str) or '\0' in value or (not empty and not value):
        raise ValueError(f"{label} must be {'a' if empty else 'a nonempty'} string without NUL")


def _args(value: Any, label: str) -> None:
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{label} must be an argument list")
    for item in value:
        _string(item, label, empty=True)


def _command(command: Any, label: str) -> None:
    if not isinstance(command, Command):
        raise ValueError(f"{label} must be a command")
    _string(command.executable, f"{label}.executable")
    _args(command.args, f"{label}.args")
    if command.cwd is not None:
        _string(command.cwd, f"{label}.cwd")
    if not isinstance(command.env, dict):
        raise ValueError(f"{label}.env must be a mapping")
    for key, value in command.env.items():
        _string(key, f"{label}.env key")
        if '=' in key:
            raise ValueError(f"{label}.env key must not contain =")
        if value is not None:
            _string(value, f"{label}.env value", empty=True)


def _positive_number(value: Any, label: str, *, zero: bool = False) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or (value < 0 if zero else value <= 0):
        raise ValueError(f"{label} must be a finite {'nonnegative' if zero else 'positive'} number")


def validate_profile(profile: Profile) -> None:
    """Reject invalid profile structure without probing the user's system."""
    if not isinstance(profile, Profile):
        raise ValueError("profile must be a Profile")
    _string(profile.name, "profile.name")
    _command(profile.simulator, "simulator")
    if type(profile.simulator_stop_on_end) is not bool:
        raise ValueError("simulator_stop_on_end must be boolean")
    if not isinstance(profile.wrappers, (tuple, list)):
        raise ValueError("wrappers must be a list")
    for wrapper in profile.wrappers:
        if not isinstance(wrapper, Wrapper):
            raise ValueError("wrapper must be a Wrapper")
        _string(wrapper.executable, "wrapper.executable")
        _args(wrapper.args, "wrapper.args")
    for group_name in ("before", "after"):
        group = getattr(profile, group_name)
        if not isinstance(group, (tuple, list)):
            raise ValueError(f"{group_name} must be a list")
        for step in group:
            if not isinstance(step, Step):
                raise ValueError("step must be a Step")
            _string(step.name, "step.name")
            _command(step.command, f"step {step.name}.command")
            if type(step.required) is not bool or type(step.stop_on_end) is not bool:
                raise ValueError("step policies must be boolean")
            if step.existing_path is not None:
                _string(step.existing_path, "step.existing_path")
            r = step.readiness
            if not isinstance(r, Readiness) or r.kind not in ("started", "path", "delay"):
                raise ValueError("readiness kind must be started, path, or delay")
            _positive_number(r.timeout, "readiness.timeout")
            if r.kind == "started" and r.value is not None:
                raise ValueError("started readiness has no value")
            if r.kind == "path":
                _string(r.value, "readiness.value")
            if r.kind == "delay":
                _positive_number(r.value, "readiness.value", zero=True)


def _object(data: Any, keys: set[str], required: set[str], label: str) -> dict[str, Any]:
    if not isinstance(data, dict) or set(data) - keys or required - set(data):
        raise ValueError(f"invalid {label}: missing or unknown fields")
    return data


def _read_command(data: Any) -> Command:
    d = _object(data, {"executable", "args", "cwd", "env"}, {"executable"}, "command")
    return Command(**d)


def _read_step(data: Any) -> Step:
    d = dict(_object(data, {"name", "command", "readiness", "required", "stop_on_end", "existing_path"}, {"name", "command"}, "step"))
    d["command"] = _read_command(d["command"])
    if "readiness" in d:
        d["readiness"] = Readiness(**_object(d["readiness"], {"kind", "value", "timeout"}, set(), "readiness"))
    return Step(**d)


def _read_profile(data: Any) -> Profile:
    d = dict(_object(data, {"name", "simulator", "before", "after", "wrappers", "simulator_stop_on_end"}, {"name", "simulator"}, "profile"))
    d["simulator"] = _read_command(d["simulator"])
    for key in ("before", "after", "wrappers"):
        if key in d:
            if not isinstance(d[key], list):
                raise ValueError(f"{key} must be a list")
            if key == "wrappers":
                d[key] = tuple(Wrapper(**_object(w, {"executable", "args"}, {"executable"}, "wrapper")) for w in d[key])
            else:
                d[key] = tuple(_read_step(s) for s in d[key])
    # Normalize argument arrays for equality and an immutable sequence API.
    def normalize_command(c: Command) -> Command:
        if not isinstance(c.args, (list, tuple)):
            raise ValueError("command args must be a list")
        return Command(c.executable, tuple(c.args), c.cwd, c.env)
    d["simulator"] = normalize_command(d["simulator"])
    for key in ("before", "after"):
        if key in d:
            d[key] = tuple(Step(s.name, normalize_command(s.command), s.readiness, s.required, s.stop_on_end, s.existing_path) for s in d[key])
    if "wrappers" in d:
        for w in d["wrappers"]:
            if not isinstance(w.args, (list, tuple)):
                raise ValueError("wrapper args must be a list")
        d["wrappers"] = tuple(Wrapper(w.executable, tuple(w.args)) for w in d["wrappers"])
    profile = Profile(**d)
    validate_profile(profile)
    return profile


def default_profile_path() -> Path:
    """Default per-user profile path; callers can choose a different path."""
    base = os.environ.get("XDG_CONFIG_HOME")
    if not base or not os.path.isabs(base):
        base = str(Path.home() / ".config")
    return Path(base) / "tuxgrid" / "profile.json"


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


class ProfileStore:
    """A single versioned JSON profile, atomically replaced after validation.

    Unknown and invalid files cannot be overwritten through this API. They are
    left intact for recovery or a future version of the application.
    """
    def __init__(self, path: str | os.PathLike[str] | None = None):
        self.path = Path(path) if path is not None else default_profile_path()

    def load(self) -> Profile:
        with self.path.open("r", encoding="utf-8") as f:
            data = json.load(f, object_pairs_hook=_unique_keys)
        data = _object(data, {"version", "profile"}, {"version", "profile"}, "document")
        if type(data["version"]) is not int or data["version"] != 1:
            raise ValueError("unsupported profile version")
        return _read_profile(data["profile"])

    def save(self, profile: Profile) -> None:
        validate_profile(profile)
        # Never silently replace unreadable, invalid, or newer-format data.
        if self.path.exists() or self.path.is_symlink():
            self.load()
        _write_document(self.path, {"version": 1, "profile": asdict(profile)})


def _write_document(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    fd, temp = tempfile.mkstemp(prefix=".profile-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
