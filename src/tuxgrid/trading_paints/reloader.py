"""Host-invoked Proton/Wine IRSDK BroadcastReloadTextures helper."""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import os
from pathlib import Path
import signal
import stat
import sys
from typing import Any

from ..iracing_updater import _APPIMAGE_ENV_UNSET, resolve_proton_executable
from ..steam_discovery import SteamGame, discover_steam_games
from .iracing import IRACING_STEAM_APP_ID

DEFAULT_RELOAD_HELPER_NAME = "tuxgrid-irsdk-reload.exe"
DEFAULT_RELOAD_TIMEOUT = 5.0

_SYNC_ENV_KEYS: tuple[str, ...] = (
    "WINEFSYNC",
    "WINEESYNC",
    "WINENTSYNC",
    "WINE_NTSYNC",
    "WINEARCH",
    "WINEDLLPATH",
)
_DISPLAY_ENV_KEYS: tuple[str, ...] = ("DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR")


@dataclass(frozen=True)
class ActiveWineserver:
    """Running wineserver or live server socket bound to a target Wine prefix."""

    pid: int | None
    wineserver_exe: Path | None
    wine_executable: Path | None
    wineprefix: Path
    environ: Mapping[str, str]
    socket_path: Path | None


@dataclass(frozen=True)
class ReloadSupportInspection:
    """Read-only summary of automatic ReloadTextures readiness."""

    helper_exe: Path | None
    wineprefix: Path | None
    wine_executable: Path | None
    ready: bool
    reason: str


def _is_executable_file(path: Path | None) -> bool:
    if path is None:
        return False
    try:
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False


def _clean_path(value: str | os.PathLike[str] | None) -> Path | None:
    if value is None:
        return None
    raw = os.fspath(value).strip()
    if not raw or "\0" in raw:
        return None
    return Path(raw).expanduser()


def find_reload_helper_exe(
    override: str | os.PathLike[str] | None = None,
) -> Path | None:
    """Locate the compiled ``tuxgrid-irsdk-reload.exe`` Win32 helper."""
    explicit = _clean_path(override)
    if explicit is not None:
        return explicit if explicit.is_file() else None

    candidates: list[Path] = [
        Path(__file__).resolve().parent / "bin" / DEFAULT_RELOAD_HELPER_NAME,
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if isinstance(meipass, str) and meipass.strip():
        candidates.append(
            Path(meipass) / "tuxgrid" / "trading_paints" / "bin" / DEFAULT_RELOAD_HELPER_NAME
        )

    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def derive_wineprefix_from_paint_dir(
    paint_dir: str | os.PathLike[str] | None,
) -> Path | None:
    """Extract the Wine prefix directory from a path inside ``drive_c``."""
    cleaned = _clean_path(paint_dir)
    if cleaned is None:
        return None
    for candidate in (cleaned, *cleaned.parents):
        if candidate.name.lower() == "drive_c":
            parent = candidate.parent
            if parent != candidate:
                return parent
    return None


def resolve_wineprefix(
    *,
    wineprefix_override: str | os.PathLike[str] | None = None,
    environment: Mapping[str, str | None] | None = None,
    paint_dir: str | os.PathLike[str] | None = None,
    app_id: str = IRACING_STEAM_APP_ID,
    steam_games: Sequence[SteamGame] | None = None,
    extra_steam_paths: list[Path] | None = None,
    include_default_steam_roots: bool = True,
) -> Path | None:
    """Resolve the target iRacing Wine prefix (``pfx``) directory."""
    explicit = _clean_path(wineprefix_override)
    if explicit is not None:
        return explicit

    env = environment or {}
    env_prefix = _clean_path(env.get("WINEPREFIX"))
    if env_prefix is not None:
        return env_prefix

    compat_data = _clean_path(env.get("STEAM_COMPAT_DATA_PATH"))
    if compat_data is not None:
        return compat_data / "pfx"

    from_paint = derive_wineprefix_from_paint_dir(paint_dir)
    if from_paint is not None:
        return from_paint

    games = (
        list(steam_games)
        if steam_games is not None
        else discover_steam_games(
            extra_steam_paths=extra_steam_paths,
            include_default_roots=include_default_steam_roots,
        )
    )
    target_app_id = app_id.strip() if isinstance(app_id, str) and app_id.strip() else IRACING_STEAM_APP_ID
    for game in games:
        if game.app_id == target_app_id and game.library_path:
            lib = Path(game.library_path).expanduser()
            steamapps = lib if lib.name == "steamapps" else lib / "steamapps"
            return steamapps / "compatdata" / target_app_id / "pfx"
    return None


def _stat_identity(path: Path) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def wineserver_socket_path(
    wineprefix: str | os.PathLike[str],
    *,
    uid: int | None = None,
    tmp_root: Path = Path("/tmp"),
) -> Path | None:
    """Compute the expected Wine server Unix socket path for ``wineprefix``."""
    prefix_path = _clean_path(wineprefix)
    if prefix_path is None:
        return None
    identity = _stat_identity(prefix_path)
    if identity is None:
        return None
    st_dev, st_ino = identity
    target_uid = os.getuid() if uid is None else uid
    return Path(tmp_root) / f".wine-{target_uid}" / f"server-{st_dev:x}-{st_ino:x}" / "socket"


def _is_socket(path: Path | None) -> bool:
    if path is None:
        return False
    try:
        return stat.S_ISSOCK(os.stat(path).st_mode)
    except OSError:
        return False


def _parse_proc_environ(raw: bytes) -> dict[str, str]:
    env: dict[str, str] = {}
    for entry in raw.split(b"\x00"):
        if not entry or b"=" not in entry:
            continue
        raw_key, raw_val = entry.split(b"=", 1)
        key = raw_key.decode("utf-8", errors="replace")
        val = raw_val.decode("utf-8", errors="replace")
        if key:
            env[key] = val
    return env


def _parse_proc_cmdline(raw: bytes) -> list[str]:
    return [
        part.decode("utf-8", errors="replace")
        for part in raw.split(b"\x00")
        if part
    ]


def _sibling_wine_binary(wineserver_exe: Path | None) -> Path | None:
    if wineserver_exe is None:
        return None
    for candidate_dir in (wineserver_exe.parent, wineserver_exe.resolve().parent):
        for name in ("wine", "wine64"):
            cand = candidate_dir / name
            if _is_executable_file(cand):
                return cand
    return None


def find_active_wineserver(
    wineprefix: str | os.PathLike[str],
    *,
    proc_root: Path = Path("/proc"),
    uid: int | None = None,
    tmp_root: Path = Path("/tmp"),
) -> ActiveWineserver | None:
    """Return an active ``wineserver`` or live socket matching ``wineprefix``, or ``None``."""
    prefix_path = _clean_path(wineprefix)
    if prefix_path is None:
        return None
    target_identity = _stat_identity(prefix_path)
    if target_identity is None:
        return None

    target_uid = os.getuid() if uid is None else uid
    sock_path = wineserver_socket_path(prefix_path, uid=target_uid, tmp_root=tmp_root)
    live_sock = sock_path if _is_socket(sock_path) else None

    if proc_root.is_dir():
        try:
            entries = sorted(proc_root.iterdir(), key=lambda p: int(p.name) if p.name.isdigit() else 0)
        except OSError:
            entries = []

        for entry in entries:
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            try:
                if entry.stat().st_uid != target_uid:
                    continue
            except OSError:
                continue

            cmdline: list[str] = []
            try:
                cmdline = _parse_proc_cmdline((entry / "cmdline").read_bytes())
            except OSError:
                pass
            comm = ""
            try:
                comm = (entry / "comm").read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                pass

            argv0_name = Path(cmdline[0]).name.lower() if cmdline else ""
            if comm.lower() != "wineserver" and argv0_name != "wineserver":
                continue

            try:
                proc_env = _parse_proc_environ((entry / "environ").read_bytes())
            except OSError:
                continue

            raw_proc_prefix = proc_env.get("WINEPREFIX")
            proc_prefix = _clean_path(raw_proc_prefix)
            if proc_prefix is None:
                continue
            if _stat_identity(proc_prefix) != target_identity:
                continue

            wineserver_exe: Path | None = None
            if cmdline:
                argv0_path = Path(cmdline[0]).expanduser()
                if argv0_path.is_absolute():
                    try:
                        resolved = argv0_path.resolve()
                        if resolved.is_file():
                            wineserver_exe = resolved
                    except OSError:
                        if argv0_path.is_file():
                            wineserver_exe = argv0_path
            if wineserver_exe is None:
                try:
                    exe_link = os.readlink(entry / "exe")
                    if exe_link:
                        wineserver_exe = Path(exe_link)
                except OSError:
                    pass

            wine_exe = _sibling_wine_binary(wineserver_exe)
            return ActiveWineserver(
                pid=pid,
                wineserver_exe=wineserver_exe,
                wine_executable=wine_exe,
                wineprefix=prefix_path,
                environ=proc_env,
                socket_path=live_sock,
            )

    if live_sock is not None:
        return ActiveWineserver(
            pid=None,
            wineserver_exe=None,
            wine_executable=None,
            wineprefix=prefix_path,
            environ={},
            socket_path=live_sock,
        )
    return None


def resolve_proton_wine_binary(proton_path: str | os.PathLike[str] | None) -> Path | None:
    """Resolve ``files/bin/wine`` (or ``dist/bin/wine``) for a Proton tool path."""
    cleaned = _clean_path(proton_path)
    if cleaned is None:
        return None
    proton_dir = cleaned.parent if cleaned.is_file() else cleaned
    for subdir in ("files", "dist"):
        for binary in ("wine", "wine64"):
            cand = proton_dir / subdir / "bin" / binary
            if _is_executable_file(cand):
                return cand
    return None


def resolve_wine_executable(
    *,
    app_id: str = IRACING_STEAM_APP_ID,
    wineprefix: Path | None = None,
    environment: Mapping[str, str | None] | None = None,
    active_wineserver: ActiveWineserver | None = None,
    wine_override: str | os.PathLike[str] | None = None,
    steam_roots: Sequence[Path] | None = None,
    steam_games: Sequence[SteamGame] | None = None,
) -> Path | None:
    """Resolve the matching Proton ``wine`` executable without falling back to system Wine."""
    if active_wineserver is not None and _is_executable_file(active_wineserver.wine_executable):
        return active_wineserver.wine_executable

    explicit = _clean_path(wine_override)
    if _is_executable_file(explicit):
        return explicit

    compat_data_path: Path | None = None
    if wineprefix is not None:
        compat_data_path = wineprefix.parent if wineprefix.name == "pfx" else wineprefix

    proton_exe = resolve_proton_executable(
        app_id,
        compat_data_path=compat_data_path,
        steam_roots=steam_roots,
        steam_games=steam_games,
    )
    proton_wine = resolve_proton_wine_binary(proton_exe)
    if _is_executable_file(proton_wine):
        return proton_wine

    env = environment or {}
    env_wine = _clean_path(env.get("WINE"))
    if _is_executable_file(env_wine):
        return env_wine

    return None


def build_reload_environment(
    wineprefix: Path,
    *,
    wine_executable: Path | None = None,
    active_wineserver: ActiveWineserver | None = None,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a sanitized environment matching the live Proton ``wineserver``."""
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

    env["WINEPREFIX"] = str(wineprefix)
    env["WINEDEBUG"] = "-all"
    env["WINEDLLOVERRIDES"] = "mscoree,mshtml="
    if wineprefix.name == "pfx":
        env["STEAM_COMPAT_DATA_PATH"] = str(wineprefix.parent)

    server_env = active_wineserver.environ if active_wineserver is not None else {}
    if server_env:
        for key in _SYNC_ENV_KEYS:
            if key in server_env:
                env[key] = server_env[key]
            else:
                env.pop(key, None)
        for key in _DISPLAY_ENV_KEYS:
            if not env.get(key) and server_env.get(key):
                env[key] = server_env[key]
    elif "WINEDLLPATH" not in env and wine_executable is not None:
        wine_root = wine_executable.parent.parent
        dll_dirs = [
            str(cand)
            for cand in (wine_root / "lib" / "wine", wine_root / "lib64" / "wine")
            if cand.is_dir()
        ]
        if dll_dirs:
            env["WINEDLLPATH"] = os.pathsep.join(dll_dirs)

    return env


def inspect_reload_support(
    *,
    app_id: str = IRACING_STEAM_APP_ID,
    paint_dir: str | os.PathLike[str] | None = None,
    environment: Mapping[str, str | None] | None = None,
    wineprefix_override: str | os.PathLike[str] | None = None,
    wine_override: str | os.PathLike[str] | None = None,
    helper_override: str | os.PathLike[str] | None = None,
    steam_roots: Sequence[Path] | None = None,
    steam_games: Sequence[SteamGame] | None = None,
) -> ReloadSupportInspection:
    """Inspect automatic ReloadTextures readiness without launching any processes."""
    helper_exe = find_reload_helper_exe(helper_override)
    wineprefix = resolve_wineprefix(
        wineprefix_override=wineprefix_override,
        environment=environment,
        paint_dir=paint_dir,
        app_id=app_id,
        steam_games=steam_games,
    )
    wine_exe = resolve_wine_executable(
        app_id=app_id,
        wineprefix=wineprefix,
        environment=environment,
        wine_override=wine_override,
        steam_roots=steam_roots,
        steam_games=steam_games,
    )

    if helper_exe is None:
        return ReloadSupportInspection(
            helper_exe=None,
            wineprefix=wineprefix,
            wine_executable=wine_exe,
            ready=False,
            reason=f"{DEFAULT_RELOAD_HELPER_NAME} helper binary was not found",
        )
    if wineprefix is None:
        return ReloadSupportInspection(
            helper_exe=helper_exe,
            wineprefix=None,
            wine_executable=wine_exe,
            ready=False,
            reason="iRacing Wine prefix could not be resolved",
        )
    if wine_exe is None:
        return ReloadSupportInspection(
            helper_exe=helper_exe,
            wineprefix=wineprefix,
            wine_executable=None,
            ready=False,
            reason="matching Proton wine binary could not be resolved",
        )
    return ReloadSupportInspection(
        helper_exe=helper_exe,
        wineprefix=wineprefix,
        wine_executable=wine_exe,
        ready=True,
        reason=f"Ready ({wine_exe})",
    )


class IRSDKTextureReloader:
    """Invokes ``tuxgrid-irsdk-reload.exe`` inside the active iRacing Proton prefix."""

    def __init__(
        self,
        *,
        app_id: str = IRACING_STEAM_APP_ID,
        paint_dir: str | os.PathLike[str] | None = None,
        environment: Mapping[str, str | None] | None = None,
        wineprefix: str | os.PathLike[str] | None = None,
        wine_executable: str | os.PathLike[str] | None = None,
        helper_exe: str | os.PathLike[str] | None = None,
        timeout: float = DEFAULT_RELOAD_TIMEOUT,
        proc_root: Path = Path("/proc"),
        tmp_root: Path = Path("/tmp"),
        uid: int | None = None,
        steam_roots: Sequence[Path] | None = None,
        steam_games: Sequence[SteamGame] | None = None,
        on_diagnostic: Callable[[str], None] | None = None,
        subprocess_exec: Callable[..., Any] | None = None,
    ) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self._app_id = app_id
        self._paint_dir = paint_dir
        self._environment = dict(environment) if environment is not None else {}
        self._wineprefix_override = wineprefix
        self._wine_override = wine_executable
        self._helper_override = helper_exe
        self._timeout = float(timeout)
        self._proc_root = proc_root
        self._tmp_root = tmp_root
        self._uid = uid
        self._steam_roots = list(steam_roots) if steam_roots is not None else None
        self._steam_games = list(steam_games) if steam_games is not None else None
        self._on_diagnostic = on_diagnostic
        self._subprocess_exec = subprocess_exec or asyncio.create_subprocess_exec
        self._lock = asyncio.Lock()

    def _emit_diagnostic(self, message: str) -> None:
        if self._on_diagnostic is not None:
            try:
                self._on_diagnostic(message)
            except Exception:
                pass

    @staticmethod
    def _kill_process_group(proc: Any) -> None:
        pid = getattr(proc, "pid", None)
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

    async def reload(
        self,
        written_paths: Sequence[Path] = (),
        *,
        car_idx: int | None = None,
    ) -> bool:
        """Broadcast ``irsdk_BroadcastReloadTextures`` to the active iRacing prefix."""
        del written_paths  # Batch trigger reloads via --all or explicit --car-idx.
        async with self._lock:
            helper = find_reload_helper_exe(self._helper_override)
            if helper is None:
                self._emit_diagnostic(
                    "Trading Paints automatic ReloadTextures skipped: "
                    f"{DEFAULT_RELOAD_HELPER_NAME} not found (use Ctrl+R in iRacing if needed)"
                )
                return False

            prefix = resolve_wineprefix(
                wineprefix_override=self._wineprefix_override,
                environment=self._environment,
                paint_dir=self._paint_dir,
                app_id=self._app_id,
                steam_games=self._steam_games,
            )
            if prefix is None:
                self._emit_diagnostic(
                    "Trading Paints automatic ReloadTextures skipped: "
                    "could not resolve iRacing Wine prefix (use Ctrl+R in iRacing if needed)"
                )
                return False

            active_server = find_active_wineserver(
                prefix,
                proc_root=self._proc_root,
                uid=self._uid,
                tmp_root=self._tmp_root,
            )
            if active_server is None:
                self._emit_diagnostic(
                    f"Trading Paints automatic ReloadTextures skipped: no active wineserver for {prefix} "
                    "(use Ctrl+R in iRacing if needed)"
                )
                return False

            wine_exe = resolve_wine_executable(
                app_id=self._app_id,
                wineprefix=prefix,
                environment=self._environment,
                active_wineserver=active_server,
                wine_override=self._wine_override,
                steam_roots=self._steam_roots,
                steam_games=self._steam_games,
            )
            if wine_exe is None:
                self._emit_diagnostic(
                    "Trading Paints automatic ReloadTextures skipped: "
                    "matching Proton wine binary not found (use Ctrl+R in iRacing if needed)"
                )
                return False

            env = build_reload_environment(
                prefix,
                wine_executable=wine_exe,
                active_wineserver=active_server,
            )
            args = (
                ["--car-idx", str(int(car_idx))]
                if car_idx is not None and int(car_idx) >= 0
                else ["--all"]
            )
            cmd = [str(wine_exe), str(helper), *args]

            proc: Any = None
            try:
                proc = await self._subprocess_exec(
                    *cmd,
                    env=env,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,
                )
                _stdout, stderr = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=self._timeout,
                )
            except asyncio.CancelledError:
                if proc is not None and getattr(proc, "returncode", None) is None:
                    self._kill_process_group(proc)
                    try:
                        await proc.communicate()
                    except Exception:
                        pass
                raise
            except TimeoutError:
                if proc is not None:
                    self._kill_process_group(proc)
                    try:
                        await proc.communicate()
                    except Exception:
                        pass
                self._emit_diagnostic(
                    f"Trading Paints automatic ReloadTextures timed out after {self._timeout:.1f}s "
                    "(use Ctrl+R in iRacing if needed)"
                )
                return False
            except OSError as exc:
                self._emit_diagnostic(
                    f"Trading Paints automatic ReloadTextures failed to launch: {exc} "
                    "(use Ctrl+R in iRacing if needed)"
                )
                return False

            rc = getattr(proc, "returncode", None)
            if rc != 0:
                err_text = ""
                if isinstance(stderr, (bytes, bytearray)):
                    err_text = stderr.decode("utf-8", errors="replace").strip()
                elif isinstance(stderr, str):
                    err_text = stderr.strip()
                suffix = f": {err_text.splitlines()[-1]}" if err_text else ""
                self._emit_diagnostic(
                    f"Trading Paints automatic ReloadTextures exited with status {rc}{suffix} "
                    "(use Ctrl+R in iRacing if needed)"
                )
                return False

            self._emit_diagnostic("Trading Paints triggered automatic ReloadTextures in iRacing")
            return True
