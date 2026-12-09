"""Core helper for running the iRacing updater safely under Linux/Proton.

Resolves the Proton ``iRacingService`` stop-hang (``dwCurrentState <3>`` /
``USS::Install() Could not create service iRacingService <1073>``) by
inspecting the iRacing Steam prefix, optionally switching ``iRacingService``
from auto-start (2) to demand/manual start (3) in ``system.reg`` for the
duration of the updater run, and invoking ``iRacingUpdater.exe`` inside the
same Proton prefix and Steam Linux Runtime container.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import threading
import time
from typing import Any

from .steam_discovery import (
    SteamGame,
    default_steam_roots,
    discover_steam_games,
    find_library_folders,
    parse_vdf,
)

IRACING_STEAM_APP_ID = "266410"

SERVICE_START_AUTO = 2
SERVICE_START_DEMAND = 3
SERVICE_START_DISABLED = 4

IRACING_PROCESS_NAMES: tuple[str, ...] = (
    "iRacingService64.exe",
    "iRacingService.exe",
    "iRacingUI.exe",
    "iRacingUpdater.exe",
)

IRACING_SERVICE_PROCESS_NAMES: tuple[str, ...] = (
    "iRacingService64.exe",
    "iRacingService.exe",
)

_SECTION_RE = re.compile(r"^\s*\[(.+?)\](?:\s+\d+)?\s*$")
_IRACING_SERVICE_SECTION_RE = re.compile(
    r"^\[System\\{1,2}ControlSet\d+\\{1,2}Services\\{1,2}iRacingService\](?:\s+\d+)?\s*$",
    re.IGNORECASE,
)
_START_DWORD_RE = re.compile(r'^(\s*"Start"\s*=\s*dword:)([0-9a-fA-F]+)(\r?\n?)$', re.IGNORECASE)
_APPIMAGE_ENV_UNSET = (
    "PYTHONHOME",
    "PYTHONPATH",
    "QT_PLUGIN_PATH",
    "QML2_IMPORT_PATH",
    "LD_PRELOAD",
)


@dataclass(frozen=True)
class IracingUpdaterInspection:
    """Read-only inspection of the local iRacing installation and Proton prefix."""

    app_id: str = IRACING_STEAM_APP_ID
    install_dir: Path | None = None
    library_path: Path | None = None
    updater_exe: Path | None = None
    compat_data_path: Path | None = None
    system_reg_path: Path | None = None
    proton_path: Path | None = None
    runtime_entry_point: Path | None = None
    steam_client_path: Path | None = None
    service_start_type: int | None = None
    pending_packages: tuple[str, ...] = ()
    last_log_path: Path | None = None
    last_log_summary: str | None = None
    running_iracing_pids: tuple[int, ...] = ()
    running_service_pids: tuple[int, ...] = ()
    issues: tuple[str, ...] = ()
    ready: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Return a QML/QVariant-safe dictionary representation."""
        return {
            "app_id": self.app_id,
            "install_dir": str(self.install_dir) if self.install_dir else "",
            "library_path": str(self.library_path) if self.library_path else "",
            "updater_exe": str(self.updater_exe) if self.updater_exe else "",
            "compat_data_path": str(self.compat_data_path) if self.compat_data_path else "",
            "system_reg_path": str(self.system_reg_path) if self.system_reg_path else "",
            "proton_path": str(self.proton_path) if self.proton_path else "",
            "runtime_entry_point": str(self.runtime_entry_point) if self.runtime_entry_point else "",
            "steam_client_path": str(self.steam_client_path) if self.steam_client_path else "",
            "service_start_type": self.service_start_type if self.service_start_type is not None else -1,
            "service_start_label": format_service_start_type(self.service_start_type),
            "pending_packages": list(self.pending_packages),
            "last_log_path": str(self.last_log_path) if self.last_log_path else "",
            "last_log_summary": self.last_log_summary or "",
            "running_iracing_pids": list(self.running_iracing_pids),
            "running_service_pids": list(self.running_service_pids),
            "issues": list(self.issues),
            "ready": self.ready,
        }


@dataclass(frozen=True)
class IracingUpdaterResult:
    """Outcome of a single iRacing updater invocation."""

    ok: bool
    exit_code: int | None
    cancelled: bool
    command: tuple[str, ...]
    previous_service_start: int | None
    final_service_start: int | None
    restored_service_start: bool
    log_summary: str | None
    log_path: Path | None
    message: str

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON/QVariant-safe dictionary representation."""
        data = asdict(self)
        data["command"] = list(self.command)
        data["log_path"] = str(self.log_path) if self.log_path else ""
        return data


def format_service_start_type(start_type: int | None) -> str:
    """Return a human-readable label for a Windows service Start DWORD."""
    if start_type == SERVICE_START_AUTO:
        return "Automatic (2)"
    if start_type == SERVICE_START_DEMAND:
        return "Manual (3)"
    if start_type == SERVICE_START_DISABLED:
        return "Disabled (4)"
    if start_type is None:
        return "Unknown / Not registered"
    return f"Custom ({start_type})"


def _split_eol(line: str) -> tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n"):
        return line[:-1], "\n"
    return line, ""


def read_iracing_service_start(system_reg_path: Path) -> int | None:
    """Read the ``Start`` DWORD from ``[System\\ControlSetNNN\\Services\\iRacingService]``."""
    if not system_reg_path.is_file():
        return None
    in_section = False
    try:
        with open(system_reg_path, "r", encoding="utf-8", errors="surrogateescape", newline="") as handle:
            for raw_line in handle:
                line, _ = _split_eol(raw_line)
                if line.lstrip().startswith("["):
                    in_section = bool(_IRACING_SERVICE_SECTION_RE.match(line))
                    continue
                if in_section:
                    match = _START_DWORD_RE.match(line)
                    if match:
                        return int(match.group(2), 16)
    except OSError:
        return None
    return None


def set_iracing_service_start(system_reg_path: Path, start_value: int) -> int | None:
    """Atomically update ``Start`` in ``[System\\ControlSetNNN\\Services\\iRacingService]``.

    Returns the previous integer value, or ``None`` (without modifying the file)
    when the target section or ``Start`` key is absent.
    """
    if start_value < 0 or start_value > 0xFFFFFFFF:
        raise ValueError(f"Invalid Windows service Start value: {start_value}")
    if not system_reg_path.is_file():
        return None

    with open(system_reg_path, "r", encoding="utf-8", errors="surrogateescape", newline="") as handle:
        lines = handle.readlines()

    previous: int | None = None
    in_section = False
    updated_lines: list[str] = []

    for raw_line in lines:
        body, eol = _split_eol(raw_line)
        if body.lstrip().startswith("["):
            in_section = bool(_IRACING_SERVICE_SECTION_RE.match(body))
            updated_lines.append(raw_line)
            continue

        if in_section:
            match = _START_DWORD_RE.match(body)
            if match:
                if previous is None:
                    previous = int(match.group(2), 16)
                updated_lines.append(f"{match.group(1)}{start_value:08x}{eol}")
                continue
        updated_lines.append(raw_line)

    if previous is None:
        return None

    if previous == start_value:
        return previous

    mode = os.stat(system_reg_path).st_mode & 0o777
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            errors="surrogateescape",
            newline="",
            dir=system_reg_path.parent,
            prefix=".system.reg.tmp.",
            delete=False,
        ) as tmp_file:
            tmp_path = tmp_file.name
            tmp_file.writelines(updated_lines)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, system_reg_path)
    except Exception:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise

    return previous


def _lookup_case_insensitive(mapping: Mapping[str, Any], *keys: str) -> Any:
    current: Any = mapping
    for target in keys:
        if not isinstance(current, Mapping):
            return None
        if target in current:
            current = current[target]
            continue
        target_lower = target.lower()
        matched = None
        for k, v in current.items():
            if isinstance(k, str) and k.lower() == target_lower:
                matched = v
                break
        if matched is None:
            return None
        current = matched
    return current


def _read_compat_tool_name(steam_roots: Sequence[Path], app_id: str) -> str | None:
    for root in steam_roots:
        config_vdf = root / "config" / "config.vdf"
        if not config_vdf.is_file():
            continue
        try:
            data = parse_vdf(config_vdf.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        mapping = _lookup_case_insensitive(
            data, "InstallConfigStore", "Software", "Valve", "Steam", "CompatToolMapping"
        )
        if not isinstance(mapping, Mapping):
            continue
        for key in (app_id, "0"):
            entry = mapping.get(key)
            if isinstance(entry, Mapping):
                name = str(entry.get("name", "")).strip()
                if name:
                    return name
    return None


def _compatibility_tools_dirs(steam_roots: Sequence[Path]) -> list[Path]:
    candidates: list[Path] = []
    for root in steam_roots:
        candidates.append(root / "compatibilitytools.d")
    home = Path.home()
    candidates.extend([
        home / ".steam" / "root" / "compatibilitytools.d",
        home / ".local" / "share" / "Steam" / "compatibilitytools.d",
        Path("/usr/share/steam/compatibilitytools.d"),
        Path("/usr/local/share/steam/compatibilitytools.d"),
    ])
    dirs: list[Path] = []
    seen: set[Path] = set()
    for cand in candidates:
        try:
            resolved = cand.resolve()
            if resolved.is_dir() and resolved not in seen:
                seen.add(resolved)
                dirs.append(resolved)
        except OSError:
            continue
    return dirs


def _normalize_tool_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def _is_executable_file(path: Path) -> bool:
    try:
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False


def _resolve_proton_from_tool_name(
    tool_name: str,
    steam_roots: Sequence[Path],
    steam_games: Sequence[SteamGame],
) -> Path | None:
    if not tool_name:
        return None

    for tools_dir in _compatibility_tools_dirs(steam_roots):
        direct = tools_dir / tool_name / "proton"
        if _is_executable_file(direct):
            return direct

        try:
            entries = sorted(tools_dir.iterdir())
        except OSError:
            entries = []
        for entry in entries:
            if not entry.is_dir():
                continue
            vdf_path = entry / "compatibilitytool.vdf"
            if not vdf_path.is_file():
                continue
            try:
                vdf_data = parse_vdf(vdf_path.read_text(encoding="utf-8", errors="replace"))
            except (OSError, ValueError):
                continue
            tools_map = _lookup_case_insensitive(vdf_data, "compatibilitytools", "compat_tools")
            if isinstance(tools_map, Mapping):
                tool_entry = _lookup_case_insensitive(tools_map, tool_name)
                if isinstance(tool_entry, Mapping):
                    rel_install = str(tool_entry.get("install_path", ".")).strip() or "."
                    cand = (entry / rel_install / "proton").resolve()
                    if _is_executable_file(cand):
                        return cand

    norm_target = _normalize_tool_name(tool_name)
    for game in steam_games:
        if not game.library_path or not game.install_dir:
            continue
        if _normalize_tool_name(game.name) == norm_target or _normalize_tool_name(game.install_dir) == norm_target:
            lib = Path(game.library_path)
            steamapps = lib if lib.name == "steamapps" else lib / "steamapps"
            cand = steamapps / "common" / game.install_dir / "proton"
            if _is_executable_file(cand):
                return cand

    for lib in find_library_folders(steam_roots):
        steamapps = lib if lib.name == "steamapps" else lib / "steamapps"
        common = steamapps / "common"
        if not common.is_dir():
            continue
        try:
            for sub in sorted(common.iterdir()):
                if not sub.is_dir():
                    continue
                if _normalize_tool_name(sub.name) == norm_target:
                    cand = sub / "proton"
                    if _is_executable_file(cand):
                        return cand
        except OSError:
            continue

    return None


def _resolve_proton_from_config_info(compat_data_path: Path | None) -> Path | None:
    if compat_data_path is None:
        return None
    config_info = compat_data_path / "config_info"
    if not config_info.is_file():
        return None
    try:
        lines = config_info.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None

    for raw in lines:
        line = raw.strip()
        if "/files/" not in line:
            continue
        prefix_part = line.split("/files/", 1)[0]
        if not prefix_part:
            continue
        cand = Path(prefix_part) / "proton"
        if _is_executable_file(cand):
            return cand
    return None


def resolve_proton_executable(
    app_id: str = IRACING_STEAM_APP_ID,
    *,
    proton_path_override: str | os.PathLike[str] | None = None,
    compat_data_path: Path | None = None,
    steam_roots: Sequence[Path] | None = None,
    steam_games: Sequence[SteamGame] | None = None,
) -> Path | None:
    """Resolve the Proton ``proton`` executable for ``app_id``."""
    if proton_path_override is not None:
        raw = os.fspath(proton_path_override).strip()
        if raw:
            p = Path(raw).expanduser()
            if p.is_dir():
                p = p / "proton"
            return p if _is_executable_file(p) else None

    roots = list(steam_roots) if steam_roots is not None else default_steam_roots()
    games = list(steam_games) if steam_games is not None else discover_steam_games()

    tool_name = _read_compat_tool_name(roots, app_id)
    if tool_name:
        resolved = _resolve_proton_from_tool_name(tool_name, roots, games)
        if resolved is not None:
            return resolved

    return _resolve_proton_from_config_info(compat_data_path)


def resolve_runtime_entry_point(
    proton_path: Path,
    *,
    steam_games: Sequence[SteamGame] | None = None,
) -> Path | None:
    """Resolve the Steam Linux Runtime ``_v2-entry-point`` required by ``proton_path``."""
    toolmanifest = proton_path.parent / "toolmanifest.vdf"
    if not toolmanifest.is_file():
        return None
    try:
        data = parse_vdf(toolmanifest.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    req_appid = _lookup_case_insensitive(data, "manifest", "require_tool_appid")
    if not req_appid:
        return None
    req_appid_str = str(req_appid).strip()
    if not req_appid_str:
        return None

    games = list(steam_games) if steam_games is not None else discover_steam_games()
    for game in games:
        if game.app_id == req_appid_str and game.library_path and game.install_dir:
            lib = Path(game.library_path)
            steamapps = lib if lib.name == "steamapps" else lib / "steamapps"
            entry = steamapps / "common" / game.install_dir / "_v2-entry-point"
            if _is_executable_file(entry):
                return entry
    return None


def _updater_logs_dirs(pfx_dir: Path) -> list[Path]:
    users_dir = pfx_dir / "drive_c" / "users"
    candidates: list[Path] = [users_dir / "steamuser" / "Documents" / "iRacing" / "logs"]
    if users_dir.is_dir():
        try:
            for sub in sorted(users_dir.iterdir()):
                if sub.is_dir() and sub.name.lower() not in ("steamuser", "public"):
                    candidates.append(sub / "Documents" / "iRacing" / "logs")
        except OSError:
            pass
    return [d for d in candidates if d.is_dir()]


def parse_latest_updater_log(
    pfx_dir: Path,
    *,
    min_mtime: float | None = None,
) -> tuple[Path | None, str | None, bool | None]:
    """Parse the newest ``updater_*.txt`` log inside ``pfx_dir``.

    Returns ``(log_path, summary, ok)`` where ``ok`` is ``True`` on clean
    completion, ``False`` on explicit updater error/timeout, or ``None`` if
    inconclusive or no log exists.
    """
    if not pfx_dir.is_dir():
        return None, None, None

    log_candidates: list[tuple[float, str, Path]] = []
    for logs_dir in _updater_logs_dirs(pfx_dir):
        try:
            for entry in logs_dir.glob("updater_*.txt"):
                try:
                    st = entry.stat()
                except OSError:
                    continue
                if min_mtime is not None and st.st_mtime < min_mtime:
                    continue
                log_candidates.append((st.st_mtime, entry.name, entry))
        except OSError:
            continue

    if not log_candidates:
        return None, None, None

    log_candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    latest_path = log_candidates[0][2]

    try:
        lines = latest_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return latest_path, None, None

    dw_state_line = ""
    err_1073_line = ""
    explicit_error_line = ""
    success_line = ""
    last_status_line = ""

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("STATUS:") or line.startswith("UpdateState:"):
            last_status_line = line
        if "Failed to stop service iRacingService" in line or "dwCurrentState is <3>" in line:
            dw_state_line = line
        if "Could not create service iRacingService" in line:
            err_1073_line = line
        if (
            "State_Error" in line
            or "State_TimedOut" in line
            or "BAD return value" in line
            or line.startswith("ERROR:")
        ):
            explicit_error_line = line
        if (
            "State_Done" in line
            or "State_Complete" in line
            or "Nothing to update" in line
            or "All updates complete" in line
            or "GOOD return value" in line
        ):
            success_line = line

    if dw_state_line and err_1073_line:
        return (
            latest_path,
            "Failed to stop iRacingService (dwCurrentState <3> / error 1073).",
            False,
        )
    if err_1073_line:
        return latest_path, err_1073_line, False
    if dw_state_line:
        return latest_path, dw_state_line, False
    if explicit_error_line:
        return latest_path, explicit_error_line, False
    if success_line:
        return latest_path, success_line, True
    return latest_path, (last_status_line or None), None


def _cmdline_basenames(raw_cmdline: bytes) -> set[str]:
    names: set[str] = set()
    for part in raw_cmdline.split(b"\x00"):
        if not part:
            continue
        text = part.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        # Handle both Linux forward slashes and Windows backslashes
        token = text.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if token:
            names.add(token)
    return names


def find_running_iracing_processes(
    *,
    service_only: bool = False,
    proc_root: Path = Path("/proc"),
    uid: int | None = None,
) -> tuple[int, ...]:
    """Return user-owned PIDs matching iRacing executables via ``proc_root``."""
    if not proc_root.is_dir():
        return ()

    target_uid = os.getuid() if uid is None else uid
    current_pid = os.getpid()
    targets = {
        name.lower()
        for name in (IRACING_SERVICE_PROCESS_NAMES if service_only else IRACING_PROCESS_NAMES)
    }
    matched: list[int] = []

    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return ()

    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == current_pid:
            continue
        try:
            st = entry.stat()
            if st.st_uid != target_uid:
                continue
        except OSError:
            continue

        tokens: set[str] = set()
        try:
            cmdline_bytes = (entry / "cmdline").read_bytes()
            tokens.update(_cmdline_basenames(cmdline_bytes))
        except OSError:
            pass
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="replace").strip().lower()
            if comm:
                tokens.add(comm)
        except OSError:
            pass

        if tokens & targets:
            matched.append(pid)

    matched.sort()
    return tuple(matched)


def stop_iracing_service_processes(
    *,
    timeout: float = 2.0,
    proc_root: Path = Path("/proc"),
    uid: int | None = None,
    kill_fn: Callable[[int, int], None] = os.kill,
    monotonic: Callable[[], float] = time.monotonic,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[list[int], list[str]]:
    """Explicitly terminate user-owned ``iRacingService`` / ``iRacingService64.exe`` processes."""
    pids = list(find_running_iracing_processes(service_only=True, proc_root=proc_root, uid=uid))
    if not pids:
        return [], []

    stopped: list[int] = []
    errors: list[str] = []

    for pid in pids:
        try:
            kill_fn(pid, signal.SIGTERM)
            stopped.append(pid)
        except ProcessLookupError:
            stopped.append(pid)
        except OSError as exc:
            errors.append(f"PID {pid}: {exc}")

    deadline = monotonic() + max(0.0, timeout)
    remaining = list(stopped)
    while remaining and monotonic() < deadline:
        still_alive = set(find_running_iracing_processes(service_only=True, proc_root=proc_root, uid=uid))
        remaining = [pid for pid in remaining if pid in still_alive]
        if not remaining:
            break
        sleep_fn(0.1)

    if remaining:
        for pid in remaining:
            try:
                kill_fn(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError as exc:
                errors.append(f"PID {pid} (SIGKILL): {exc}")

    return stopped, errors


def _clean_override(value: str | os.PathLike[str] | None) -> Path | None:
    if value is None:
        return None
    raw = os.fspath(value).strip()
    if not raw:
        return None
    return Path(raw).expanduser()


def _detect_steam_client_path(steam_roots: Sequence[Path], profile: Any = None) -> Path | None:
    env = getattr(profile, "environment", None) if profile is not None else None
    if isinstance(env, Mapping):
        raw = env.get("STEAM_COMPAT_CLIENT_INSTALL_PATH")
        if isinstance(raw, str) and raw.strip():
            cand = Path(raw.strip()).expanduser()
            if cand.is_dir():
                return cand
    for root in steam_roots:
        if root.is_dir():
            return root
    return None


def _resolve_compat_data_from_profile(profile: Any) -> Path | None:
    env = getattr(profile, "environment", None) if profile is not None else None
    if isinstance(env, Mapping):
        raw = env.get("STEAM_COMPAT_DATA_PATH")
        if isinstance(raw, str) and raw.strip():
            return Path(raw.strip()).expanduser()
    return None


def inspect_iracing_updater(
    *,
    profile: Any = None,
    app_id: str = IRACING_STEAM_APP_ID,
    updater_exe: str | os.PathLike[str] | None = None,
    compat_data_path: str | os.PathLike[str] | None = None,
    proton_path: str | os.PathLike[str] | None = None,
    steam_client_path: str | os.PathLike[str] | None = None,
    steam_roots: Sequence[Path] | None = None,
    steam_games: Sequence[SteamGame] | None = None,
    proc_root: Path = Path("/proc"),
) -> IracingUpdaterInspection:
    """Inspect the local iRacing install, Proton prefix, service state, and logs."""
    roots = list(steam_roots) if steam_roots is not None else default_steam_roots()
    games = list(steam_games) if steam_games is not None else discover_steam_games()

    target_app_id = app_id.strip() if isinstance(app_id, str) and app_id.strip() else IRACING_STEAM_APP_ID

    install_dir: Path | None = None
    library_path: Path | None = None
    for game in games:
        if game.app_id == target_app_id and game.library_path:
            library_path = Path(game.library_path).expanduser()
            steamapps = library_path if library_path.name == "steamapps" else library_path / "steamapps"
            if game.install_dir:
                install_dir = steamapps / "common" / game.install_dir
            break

    override_updater = _clean_override(updater_exe)
    resolved_updater: Path | None = override_updater
    if resolved_updater is None and install_dir is not None:
        cand = install_dir / "updater" / "iRacingUpdater.exe"
        if cand.is_file():
            resolved_updater = cand
    if resolved_updater is not None and install_dir is None:
        # Derive install_dir from .../iRacing/updater/iRacingUpdater.exe
        if resolved_updater.parent.name.lower() == "updater":
            install_dir = resolved_updater.parent.parent
        else:
            install_dir = resolved_updater.parent

    resolved_compat = _clean_override(compat_data_path) or _resolve_compat_data_from_profile(profile)
    if resolved_compat is None and library_path is not None:
        steamapps = library_path if library_path.name == "steamapps" else library_path / "steamapps"
        cand_compat = steamapps / "compatdata" / target_app_id
        if cand_compat.is_dir():
            resolved_compat = cand_compat

    pfx_dir = (resolved_compat / "pfx") if resolved_compat is not None else None
    system_reg_path = (pfx_dir / "system.reg") if pfx_dir is not None else None
    if system_reg_path is not None and not system_reg_path.is_file():
        system_reg_path = None

    resolved_proton = resolve_proton_executable(
        target_app_id,
        proton_path_override=proton_path,
        compat_data_path=resolved_compat,
        steam_roots=roots,
        steam_games=games,
    )
    runtime_entry = (
        resolve_runtime_entry_point(resolved_proton, steam_games=games)
        if resolved_proton is not None
        else None
    )

    resolved_steam_client = _clean_override(steam_client_path) or _detect_steam_client_path(roots, profile)

    service_start_type = (
        read_iracing_service_start(system_reg_path)
        if system_reg_path is not None
        else None
    )

    pending_packages: list[str] = []
    if install_dir is not None:
        updates_dir = install_dir / "downloads" / "updates"
        if updates_dir.is_dir():
            try:
                pending_packages = sorted(p.name for p in updates_dir.glob("*.pkg") if p.is_file())
            except OSError:
                pending_packages = []

    last_log_path, last_log_summary, _ = (
        parse_latest_updater_log(pfx_dir) if pfx_dir is not None else (None, None, None)
    )

    running_all = find_running_iracing_processes(service_only=False, proc_root=proc_root)
    running_service = find_running_iracing_processes(service_only=True, proc_root=proc_root)

    issues: list[str] = []
    if resolved_updater is None or not resolved_updater.is_file():
        issues.append("iRacingUpdater.exe was not found.")
    if resolved_compat is None or not resolved_compat.is_dir():
        issues.append("iRacing Proton compatdata prefix was not found.")
    if resolved_proton is None or not _is_executable_file(resolved_proton):
        issues.append("Proton executable could not be resolved for iRacing.")
    if running_all:
        issues.append(
            f"iRacing processes are currently running (PIDs: {', '.join(str(p) for p in running_all)}). "
            "Close iRacing or stop the hung service before running the updater."
        )

    ready = (
        resolved_updater is not None
        and resolved_updater.is_file()
        and resolved_compat is not None
        and resolved_compat.is_dir()
        and resolved_proton is not None
        and _is_executable_file(resolved_proton)
    )

    return IracingUpdaterInspection(
        app_id=target_app_id,
        install_dir=install_dir,
        library_path=library_path,
        updater_exe=resolved_updater,
        compat_data_path=resolved_compat,
        system_reg_path=system_reg_path,
        proton_path=resolved_proton,
        runtime_entry_point=runtime_entry,
        steam_client_path=resolved_steam_client,
        service_start_type=service_start_type,
        pending_packages=tuple(pending_packages),
        last_log_path=last_log_path,
        last_log_summary=last_log_summary,
        running_iracing_pids=running_all,
        running_service_pids=running_service,
        issues=tuple(issues),
        ready=ready,
    )


def build_updater_command(
    inspection: IracingUpdaterInspection,
    *,
    autoinstall: bool = True,
) -> list[str]:
    """Build the argument list to run ``iRacingUpdater.exe`` via Proton."""
    if inspection.proton_path is None:
        raise ValueError("Proton executable is required to build the updater command")
    if inspection.updater_exe is None:
        raise ValueError("iRacingUpdater.exe path is required to build the updater command")

    cmd: list[str] = []
    if inspection.runtime_entry_point is not None:
        cmd.extend([
            str(inspection.runtime_entry_point),
            "--verb=waitforexitandrun",
            "--",
        ])
    cmd.extend([
        str(inspection.proton_path),
        "waitforexitandrun",
        str(inspection.updater_exe),
    ])
    if autoinstall:
        cmd.append("-autoinstall")
    return cmd


def build_updater_environment(
    inspection: IracingUpdaterInspection,
    *,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a sanitized environment dictionary for launching Proton outside TuxGrid's bundle."""
    env = dict(os.environ if base_env is None else base_env)

    appdir = env.get("APPDIR", "")
    meipass = env.get("_MEIPASS", "")

    for key in _APPIMAGE_ENV_UNSET:
        env.pop(key, None)

    if "LD_LIBRARY_PATH" in env:
        bundled_prefixes = tuple(p for p in (appdir, meipass) if p)
        parts = [seg for seg in env["LD_LIBRARY_PATH"].split(os.pathsep) if seg]
        kept: list[str] = []
        removed = False
        for seg in parts:
            if (bundled_prefixes and any(seg.startswith(pref) for pref in bundled_prefixes)) or (
                "/tmp/.mount_" in seg
            ):
                removed = True
            else:
                kept.append(seg)
        if removed:
            if kept:
                env["LD_LIBRARY_PATH"] = os.pathsep.join(kept)
            else:
                env.pop("LD_LIBRARY_PATH", None)

    if inspection.steam_client_path is not None:
        env["STEAM_COMPAT_CLIENT_INSTALL_PATH"] = str(inspection.steam_client_path)
    if inspection.compat_data_path is not None:
        env["STEAM_COMPAT_DATA_PATH"] = str(inspection.compat_data_path)
    if inspection.install_dir is not None:
        env["STEAM_COMPAT_INSTALL_PATH"] = str(inspection.install_dir)
    if inspection.library_path is not None:
        lib_str = str(inspection.library_path)
        existing_libs = [s for s in env.get("STEAM_COMPAT_LIBRARY_PATHS", "").split(":") if s]
        if lib_str not in existing_libs:
            existing_libs.insert(0, lib_str)
        env["STEAM_COMPAT_LIBRARY_PATHS"] = ":".join(existing_libs)

    env["STEAM_COMPAT_APP_ID"] = inspection.app_id
    env["SteamAppId"] = inspection.app_id
    env["SteamGameId"] = inspection.app_id
    return env


def _terminate_process_group(proc: Any, log: Callable[[str], None]) -> None:
    pid = getattr(proc, "pid", None)
    try:
        if isinstance(pid, int) and pid > 0 and hasattr(os, "killpg"):
            os.killpg(pid, signal.SIGTERM)
        else:
            proc.terminate()
    except ProcessLookupError:
        return
    except OSError:
        try:
            proc.terminate()
        except Exception:
            pass

    try:
        proc.wait(timeout=3.0)
        return
    except Exception:
        pass

    log("Updater did not stop after SIGTERM; sending SIGKILL.")
    try:
        if isinstance(pid, int) and pid > 0 and hasattr(os, "killpg"):
            os.killpg(pid, signal.SIGKILL)
        else:
            proc.kill()
    except ProcessLookupError:
        return
    except OSError:
        try:
            proc.kill()
        except Exception:
            pass


def run_iracing_updater(
    inspection: IracingUpdaterInspection,
    *,
    autoinstall: bool = True,
    switch_service_to_manual: bool = True,
    on_log: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
    popen_factory: Callable[..., Any] = subprocess.Popen,
    proc_root: Path = Path("/proc"),
) -> IracingUpdaterResult:
    """Execute ``iRacingUpdater.exe`` safely inside the inspected Proton prefix."""

    def log(msg: str) -> None:
        if on_log is not None:
            on_log(msg)

    if inspection.updater_exe is None or not inspection.updater_exe.is_file():
        return IracingUpdaterResult(
            ok=False,
            exit_code=None,
            cancelled=False,
            command=(),
            previous_service_start=inspection.service_start_type,
            final_service_start=inspection.service_start_type,
            restored_service_start=False,
            log_summary=None,
            log_path=None,
            message="iRacingUpdater.exe was not found.",
        )
    if inspection.compat_data_path is None or not inspection.compat_data_path.is_dir():
        return IracingUpdaterResult(
            ok=False,
            exit_code=None,
            cancelled=False,
            command=(),
            previous_service_start=inspection.service_start_type,
            final_service_start=inspection.service_start_type,
            restored_service_start=False,
            log_summary=None,
            log_path=None,
            message="iRacing Proton compatdata prefix was not found.",
        )
    if inspection.proton_path is None or not _is_executable_file(inspection.proton_path):
        return IracingUpdaterResult(
            ok=False,
            exit_code=None,
            cancelled=False,
            command=(),
            previous_service_start=inspection.service_start_type,
            final_service_start=inspection.service_start_type,
            restored_service_start=False,
            log_summary=None,
            log_path=None,
            message="Proton executable was not found.",
        )

    running = find_running_iracing_processes(service_only=False, proc_root=proc_root)
    if running:
        pid_list = ", ".join(str(p) for p in running)
        msg = (
            f"Refusing to start updater while iRacing processes are running (PIDs: {pid_list}). "
            "Close iRacing or use 'Stop Hung Service' first."
        )
        log(msg)
        return IracingUpdaterResult(
            ok=False,
            exit_code=None,
            cancelled=False,
            command=(),
            previous_service_start=inspection.service_start_type,
            final_service_start=inspection.service_start_type,
            restored_service_start=False,
            log_summary=None,
            log_path=None,
            message=msg,
        )

    cmd = build_updater_command(inspection, autoinstall=autoinstall)
    env = build_updater_environment(inspection)
    system_reg_path = inspection.system_reg_path
    if system_reg_path is None and (inspection.compat_data_path / "pfx" / "system.reg").is_file():
        system_reg_path = inspection.compat_data_path / "pfx" / "system.reg"

    previous_start: int | None = None
    changed_service_start = False
    if switch_service_to_manual and system_reg_path is not None and system_reg_path.is_file():
        previous_start = read_iracing_service_start(system_reg_path)
        if previous_start == SERVICE_START_AUTO:
            set_iracing_service_start(system_reg_path, SERVICE_START_DEMAND)
            changed_service_start = True
            log("Temporarily set iRacingService Start=3 (manual) in system.reg to avoid dwCurrentState <3> hang.")
    elif system_reg_path is not None and system_reg_path.is_file():
        previous_start = read_iracing_service_start(system_reg_path)

    started_at = time.time()
    exit_code: int | None = None
    cancelled = False
    restored_service_start = False
    final_start = previous_start
    launch_error: str | None = None

    try:
        log(f"Launching iRacing updater: {' '.join(cmd)}")
        proc = popen_factory(
            cmd,
            cwd=str(inspection.updater_exe.parent),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )

        def _drain_stdout() -> None:
            pipe = getattr(proc, "stdout", None)
            if pipe is None:
                return
            try:
                for line in pipe:
                    stripped = line.rstrip("\r\n")
                    if stripped:
                        log(stripped)
            except OSError:
                pass

        reader = threading.Thread(target=_drain_stdout, daemon=True)
        reader.start()

        while True:
            rc = proc.poll()
            if rc is not None:
                exit_code = int(rc)
                break
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                log("Cancellation requested; stopping iRacing updater process group...")
                _terminate_process_group(proc, log)
                rc_after = proc.poll()
                exit_code = int(rc_after) if rc_after is not None else None
                break
            time.sleep(0.1)

        reader.join(timeout=2.0)
    except Exception as exc:
        launch_error = str(exc)
        log(f"Failed to run iRacing updater: {exc}")
    finally:
        if changed_service_start and system_reg_path is not None and system_reg_path.is_file():
            final_start = read_iracing_service_start(system_reg_path)
            if final_start == SERVICE_START_DEMAND:
                set_iracing_service_start(system_reg_path, SERVICE_START_AUTO)
                final_start = SERVICE_START_AUTO
                restored_service_start = True
                log("Restored iRacingService Start=2 (auto) in system.reg.")
            elif final_start == SERVICE_START_AUTO:
                log("iRacing updater reinstalled iRacingService with Start=2 (auto).")

    if not changed_service_start and system_reg_path is not None and system_reg_path.is_file():
        final_start = read_iracing_service_start(system_reg_path)

    pfx_dir = inspection.compat_data_path / "pfx"
    log_path, log_summary, log_ok = parse_latest_updater_log(pfx_dir, min_mtime=started_at - 1.0)

    if cancelled:
        ok = False
        message = "iRacing updater was cancelled."
    elif launch_error is not None:
        ok = False
        message = f"Failed to run iRacing updater: {launch_error}"
    elif log_ok is False:
        ok = False
        message = log_summary or f"iRacing updater failed (exit code {exit_code})."
    elif exit_code != 0:
        ok = False
        message = log_summary or f"iRacing updater exited with status {exit_code}."
    else:
        ok = True
        message = log_summary or "iRacing updater completed."

    return IracingUpdaterResult(
        ok=ok,
        exit_code=exit_code,
        cancelled=cancelled,
        command=tuple(cmd),
        previous_service_start=previous_start,
        final_service_start=final_start,
        restored_service_start=restored_service_start,
        log_summary=log_summary,
        log_path=log_path,
        message=message,
    )
