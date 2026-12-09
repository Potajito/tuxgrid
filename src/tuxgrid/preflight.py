"""Preflight verification for simulator profiles and companion prerequisites.

Probes executables, wrappers, bubblewrap bindings, and companion readiness devices
without starting any processes or altering system state.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
from typing import Any

from .desktop_entry import parse_desktop_entry
from .http_tls import has_system_ca_bundle
from .steam_profile import SteamProfile, validate_steam_profile
from .trading_paints.iracing import (
    default_shm_path,
    is_iracing_profile,
    resolve_profile_paint_dir,
)
from .trading_paints.reloader import inspect_reload_support


@dataclass(frozen=True)
class PreflightItem:
    level: str  # "info", "warning", "error"
    category: str
    message: str
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "level": self.level,
            "category": self.category,
            "message": self.message,
            "detail": self.detail,
        }


@dataclass
class PreflightReport:
    items: list[PreflightItem]

    @property
    def has_errors(self) -> bool:
        return any(item.level == "error" for item in self.items)

    @property
    def has_warnings(self) -> bool:
        return any(item.level == "warning" for item in self.items)

    @property
    def status(self) -> str:
        if self.has_errors:
            return "error"
        if self.has_warnings:
            return "warning"
        return "pass"

    @property
    def summary(self) -> str:
        errors = sum(1 for item in self.items if item.level == "error")
        warnings = sum(1 for item in self.items if item.level == "warning")
        if errors > 0:
            return f"Preflight check failed: {errors} error(s), {warnings} warning(s)"
        if warnings > 0:
            return f"Preflight passed with {warnings} warning(s)"
        return "All preflight checks passed successfully"

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "summary": self.summary,
            "has_errors": self.has_errors,
            "has_warnings": self.has_warnings,
            "items": [item.to_dict() for item in self.items],
        }


def _check_executable(executable: str) -> tuple[bool, str]:
    """Check if an executable is reachable and executable."""
    if not executable:
        return False, "Executable path is empty"
    if executable.endswith(".desktop"):
        path = Path(executable).expanduser()
        if not path.exists():
            return False, f"Desktop file does not exist: {executable}"
        if not path.is_file():
            return False, f"Path is not a regular file: {executable}"
        parsed = parse_desktop_entry(path)
        if not parsed.get("executable"):
            return False, f"Desktop file missing valid Exec command: {executable}"
        target_ok, target_detail = _check_executable(parsed["executable"])
        if not target_ok:
            return False, f"Desktop entry '{parsed.get('name', path.stem)}' target error: {target_detail}"
        return True, f"Desktop app '{parsed.get('name', path.stem)}' ({target_detail})"
    if "/" in executable or executable.startswith("."):
        path = Path(executable).expanduser()
        if not path.exists():
            return False, f"File does not exist: {executable}"
        if not path.is_file():
            return False, f"Path is not a regular file: {executable}"
        if not os.access(path, os.X_OK):
            return False, f"File is not executable: {executable}"
        return True, str(path.resolve())
    resolved = shutil.which(executable)
    if resolved is None:
        return False, f"Executable '{executable}' not found in PATH"
    return True, resolved


def run_preflight(profile: SteamProfile, *, socket_path: str | None = None,
                  bridge_path: str | None = None) -> PreflightReport:
    """Run all preflight checks on a profile and return a comprehensive report."""
    items: list[PreflightItem] = []

    # 1. Basic profile structure validation
    try:
        validate_steam_profile(profile)
        items.append(PreflightItem("info", "Profile", f"Profile '{profile.name}' schema is valid"))
    except ValueError as exc:
        items.append(PreflightItem("error", "Profile", f"Profile schema error: {exc}"))
        return PreflightReport(items)

    # 2. Steam App ID check
    if not profile.app_id.isascii() or not profile.app_id.isdecimal():
        items.append(PreflightItem("error", "Steam", f"Steam app ID '{profile.app_id}' must be ASCII digits"))
    else:
        items.append(PreflightItem("info", "Steam", f"Steam app ID: {profile.app_id}"))

    # 3. Steam executable check
    ok, detail = _check_executable(profile.steam_executable)
    if not ok:
        items.append(PreflightItem("error", "Steam", f"Steam client executable error: {detail}"))
    else:
        items.append(PreflightItem("info", "Steam", f"Steam executable resolved: {detail}"))

    # 4. Simulator Wrappers
    for idx, wrapper in enumerate(profile.wrappers):
        pos = idx + 1
        ok, detail = _check_executable(wrapper.executable)
        if not ok:
            items.append(PreflightItem("error", "Wrappers",
                                       f"Wrapper #{pos} '{wrapper.executable}' failed check", detail))
        else:
            items.append(PreflightItem("info", "Wrappers",
                                       f"Wrapper #{pos} '{wrapper.executable}' found ({detail})"))

        # Bubblewrap inspection
        base_name = Path(wrapper.executable).name
        if base_name in ("bwrap", "bubblewrap"):
            args = list(wrapper.args)
            for i, arg in enumerate(args):
                if arg in ("--ro-bind", "--bind", "--dev-bind") and i + 2 < len(args):
                    src_path = args[i + 1]
                    dst_path = args[i + 2]
                    src = Path(src_path)
                    if not src.exists():
                        items.append(PreflightItem("error", "Bubblewrap",
                                                   f"bwrap bound source does not exist: {src_path}",
                                                   f"Mapped to {dst_path} in wrapper #{pos}"))
                    elif not os.access(src, os.R_OK):
                        items.append(PreflightItem("error", "Bubblewrap",
                                                   f"bwrap bound source is not readable: {src_path}",
                                                   f"Mapped to {dst_path} in wrapper #{pos}"))
                    else:
                        items.append(PreflightItem("info", "Bubblewrap",
                                                   f"bwrap binding verified: {src_path} -> {dst_path}"))

    # 5. Companion steps (Before & After)
    for group_name, steps in (("Before Steam", profile.before), ("After Bridge", profile.after)):
        for step in steps:
            req_label = "required" if step.required else "optional"
            ok, detail = _check_executable(step.command.executable)
            if not ok:
                level = "error" if step.required else "warning"
                items.append(PreflightItem(level, "Companions",
                                           f"{group_name} companion '{step.name}' ({req_label}) executable check failed",
                                           detail))
            else:
                items.append(PreflightItem("info", "Companions",
                                           f"{group_name} companion '{step.name}' executable resolved: {detail}"))

            # Existing presence marker check
            if step.existing_path:
                marker = Path(step.existing_path)
                if marker.exists():
                    items.append(PreflightItem("info", "Companions",
                                               f"Presence marker '{step.existing_path}' detected for '{step.name}'",
                                               "Step will be skipped as existing application is present"))
                else:
                    items.append(PreflightItem("info", "Companions",
                                               f"Presence marker '{step.existing_path}' not present; '{step.name}' will launch"))

            # Readiness checks
            if step.readiness.kind == "path":
                rpath_str = str(step.readiness.value)
                rpath = Path(rpath_str)
                if rpath.exists():
                    items.append(PreflightItem("info", "Readiness",
                                               f"Readiness path for '{step.name}' already exists: {rpath_str}"))
                else:
                    parent = rpath.parent
                    if not parent.exists():
                        items.append(PreflightItem("warning", "Readiness",
                                                   f"Parent directory of readiness path '{rpath_str}' does not exist",
                                                   f"Step '{step.name}' waits up to {step.readiness.timeout}s for it"))
                    else:
                        items.append(PreflightItem("info", "Readiness",
                                                   f"Step '{step.name}' will wait up to {step.readiness.timeout}s for '{rpath_str}' to appear"))
            elif step.readiness.kind == "delay":
                items.append(PreflightItem("info", "Readiness",
                                           f"Step '{step.name}' uses a fixed readiness delay of {step.readiness.value}s"))

    # 6. Bridge installation check
    bridge_check_path = bridge_path
    if bridge_check_path is None:
        data_home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
        bridge_check_path = str(Path(data_home) / "tuxgrid" / "bridge")

    b_ok, b_detail = _check_executable(bridge_check_path)
    if not b_ok:
        items.append(PreflightItem("warning", "Steam Bridge",
                                   f"Bridge executable not found or not executable at {bridge_check_path}",
                                   "If not installed yet, see Guided Setup / Bridge Installation"))
    else:
        items.append(PreflightItem("info", "Steam Bridge",
                                   f"Bridge executable found: {b_detail}"))

    # 7. Socket parent directory check
    if socket_path:
        sock_parent = Path(socket_path).parent
        if sock_parent.exists():
            st = sock_parent.stat()
            if st.st_mode & 0o077:
                items.append(PreflightItem("error", "Socket",
                                           f"Socket parent directory '{sock_parent}' has insecure permissions ({oct(st.st_mode & 0o777)})",
                                           "Must be mode 0700 (accessible only by owner)"))
            else:
                items.append(PreflightItem("info", "Socket",
                                           f"Socket directory '{sock_parent}' is private (mode {oct(st.st_mode & 0o777)})"))
        else:
            items.append(PreflightItem("info", "Socket",
                                       f"Socket directory '{sock_parent}' will be created before launch"))

    # 8. Trading Paints checks
    if profile.trading_paints.enabled:
        if not is_iracing_profile(profile):
            items.append(
                PreflightItem(
                    "warning",
                    "Trading Paints",
                    f"Trading Paints is enabled on non-iRacing App ID '{profile.app_id}' without override",
                    "Enable override_detection or use iRacing App ID 266410 to activate Trading Paints",
                )
            )
        else:
            resolved_paint_dir: Path | None = None
            try:
                paint_dir = resolve_profile_paint_dir(profile)
                resolved_paint_dir = paint_dir
            except ValueError as exc:
                items.append(
                    PreflightItem(
                        "error",
                        "Trading Paints",
                        f"Invalid Trading Paints directory configuration: {exc}",
                    )
                )
            else:
                if paint_dir is None:
                    items.append(
                        PreflightItem(
                            "error",
                            "Trading Paints",
                            "Could not resolve iRacing paint directory",
                            "Configure paint_dir, set STEAM_COMPAT_DATA_PATH/WINEPREFIX, or ensure iRacing is installed in Steam",
                        )
                    )
                elif not paint_dir.exists():
                    items.append(
                        PreflightItem(
                            "error",
                            "Trading Paints",
                            f"Trading Paints directory does not exist: {paint_dir}",
                            "Launch iRacing once or specify an existing paint directory override",
                        )
                    )
                elif not paint_dir.is_dir():
                    items.append(
                        PreflightItem(
                            "error",
                            "Trading Paints",
                            f"Trading Paints path is not a directory: {paint_dir}",
                        )
                    )
                elif not os.access(paint_dir, os.W_OK | os.X_OK):
                    items.append(
                        PreflightItem(
                            "error",
                            "Trading Paints",
                            f"Trading Paints directory is not writable: {paint_dir}",
                        )
                    )
                else:
                    items.append(
                        PreflightItem(
                            "info",
                            "Trading Paints",
                            f"Trading Paints directory is writable: {paint_dir}",
                        )
                    )

            # Advisory IRSDK shared-memory mirror check (strictly read-only).
            shm_path = (
                Path(profile.trading_paints.shm_path).expanduser()
                if profile.trading_paints.shm_path
                else default_shm_path()
            )
            if shm_path.exists():
                if not shm_path.is_file():
                    items.append(
                        PreflightItem(
                            "warning",
                            "Trading Paints",
                            f"IRSDK mirror path is not a regular file: {shm_path}",
                        )
                    )
                elif not os.access(shm_path, os.R_OK):
                    items.append(
                        PreflightItem(
                            "warning",
                            "Trading Paints",
                            f"IRSDK mirror file is not readable: {shm_path}",
                        )
                    )
                else:
                    items.append(
                        PreflightItem(
                            "info",
                            "Trading Paints",
                            f"IRSDK mirror detected: {shm_path}",
                            "Trading Paints will arm and wait for live iRacing ticks",
                        )
                    )
            elif not shm_path.parent.exists():
                items.append(
                    PreflightItem(
                        "warning",
                        "Trading Paints",
                        f"Parent directory of IRSDK mirror path does not exist: {shm_path}",
                        "Verify shm_path override or ensure the IRSDK bridge directory exists",
                    )
                )
            else:
                items.append(
                    PreflightItem(
                        "info",
                        "Trading Paints",
                        f"IRSDK mirror not present yet: {shm_path}",
                        "Advisory: mirror is typically created when iRacing or winehub starts",
                    )
                )

            if has_system_ca_bundle():
                items.append(
                    PreflightItem(
                        "info",
                        "Trading Paints",
                        "System TLS CA bundle available for Trading Paints HTTPS requests",
                    )
                )
            else:
                items.append(
                    PreflightItem(
                        "error",
                        "Trading Paints",
                        "No system TLS CA bundle found for Trading Paints HTTPS requests",
                        "Install system ca-certificates or set SSL_CERT_FILE / SSL_CERT_DIR",
                    )
                )

            reload_info = inspect_reload_support(
                app_id=profile.app_id,
                paint_dir=resolved_paint_dir,
                environment=profile.environment,
            )
            if reload_info.ready:
                items.append(
                    PreflightItem(
                        "info",
                        "Trading Paints",
                        "Automatic in-sim ReloadTextures ready",
                        reload_info.reason,
                    )
                )
            else:
                items.append(
                    PreflightItem(
                        "warning",
                        "Trading Paints",
                        f"Automatic in-sim ReloadTextures unavailable: {reload_info.reason}",
                        "Advisory: paints will still download; press Ctrl+R inside iRacing if a reload is needed",
                    )
                )

    return PreflightReport(items)
