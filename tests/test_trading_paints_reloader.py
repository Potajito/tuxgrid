from __future__ import annotations

import asyncio
import os
from pathlib import Path
import socket
import struct
import sys

import pytest

from tuxgrid.steam_discovery import SteamGame
from tuxgrid.trading_paints.reloader import (
    DEFAULT_RELOAD_HELPER_NAME,
    ActiveWineserver,
    IRSDKTextureReloader,
    build_reload_environment,
    derive_wineprefix_from_paint_dir,
    find_active_wineserver,
    find_reload_helper_exe,
    inspect_reload_support,
    resolve_proton_wine_binary,
    resolve_wine_executable,
    resolve_wineprefix,
    wineserver_socket_path,
)


def _make_executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _make_fake_proc_wineserver(
    proc_root: Path,
    *,
    pid: int,
    uid: int,
    cmdline: list[str],
    environ: dict[str, str],
    comm: str = "wineserver",
) -> None:
    proc_dir = proc_root / str(pid)
    proc_dir.mkdir(parents=True, exist_ok=True)
    os.chown(proc_dir, uid, os.getgid()) if hasattr(os, "chown") and os.geteuid() == 0 else None
    (proc_dir / "comm").write_text(comm + "\n", encoding="utf-8")
    (proc_dir / "cmdline").write_bytes(b"\x00".join(arg.encode("utf-8") for arg in cmdline) + b"\x00")
    (proc_dir / "environ").write_bytes(
        b"\x00".join(f"{k}={v}".encode("utf-8") for k, v in environ.items()) + b"\x00"
    )


def test_find_reload_helper_exe_finds_bundled_pe32plus_gui_binary(tmp_path, monkeypatch):
    helper = find_reload_helper_exe()
    assert helper is not None
    assert helper.name == DEFAULT_RELOAD_HELPER_NAME
    assert helper.is_file()

    data = helper.read_bytes()
    assert data[:2] == b"MZ"
    pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[pe_offset : pe_offset + 4] == b"PE\x00\x00"
    machine = struct.unpack_from("<H", data, pe_offset + 4)[0]
    assert machine == 0x8664  # x86_64
    optional_magic = struct.unpack_from("<H", data, pe_offset + 24)[0]
    assert optional_magic == 0x20B  # PE32+
    subsystem = struct.unpack_from("<H", data, pe_offset + 24 + 68)[0]
    assert subsystem == 2  # IMAGE_SUBSYSTEM_WINDOWS_GUI

    # _MEIPASS lookup works when frozen
    meipass_root = tmp_path / "meipass"
    frozen_exe = meipass_root / "tuxgrid" / "trading_paints" / "bin" / DEFAULT_RELOAD_HELPER_NAME
    frozen_exe.parent.mkdir(parents=True, exist_ok=True)
    frozen_exe.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass_root), raising=False)
    assert find_reload_helper_exe(override=frozen_exe) == frozen_exe
    assert find_reload_helper_exe(override=tmp_path / "missing.exe") is None


def test_derive_and_resolve_wineprefix_precedence(tmp_path):
    explicit = tmp_path / "explicit-pfx"
    env_pfx = tmp_path / "env-pfx"
    compat_dir = tmp_path / "compat"
    paint_dir = tmp_path / "from-paint" / "pfx" / "drive_c" / "users" / "steamuser" / "Documents" / "iRacing" / "paint"
    paint_dir.mkdir(parents=True)

    assert derive_wineprefix_from_paint_dir(paint_dir) == tmp_path / "from-paint" / "pfx"
    assert derive_wineprefix_from_paint_dir(tmp_path / "no-drive-c") is None

    assert (
        resolve_wineprefix(
            wineprefix_override=explicit,
            environment={"WINEPREFIX": str(env_pfx), "STEAM_COMPAT_DATA_PATH": str(compat_dir)},
            paint_dir=paint_dir,
            steam_games=[],
        )
        == explicit
    )
    assert (
        resolve_wineprefix(
            environment={"WINEPREFIX": str(env_pfx), "STEAM_COMPAT_DATA_PATH": str(compat_dir)},
            paint_dir=paint_dir,
            steam_games=[],
        )
        == env_pfx
    )
    assert (
        resolve_wineprefix(
            environment={"STEAM_COMPAT_DATA_PATH": str(compat_dir)},
            paint_dir=paint_dir,
            steam_games=[],
        )
        == compat_dir / "pfx"
    )
    assert resolve_wineprefix(paint_dir=paint_dir, steam_games=[]) == tmp_path / "from-paint" / "pfx"

    lib_path = tmp_path / "SteamLibrary"
    game = SteamGame(app_id="266410", name="iRacing", library_path=lib_path, install_dir="iRacing")
    assert resolve_wineprefix(steam_games=[game]) == lib_path / "steamapps" / "compatdata" / "266410" / "pfx"


def test_find_active_wineserver_handles_symlinks_relative_paths_and_inactive_prefix(tmp_path):
    real_pfx = tmp_path / "real" / "compatdata" / "266410" / "pfx"
    real_pfx.mkdir(parents=True)
    symlink_root = tmp_path / "var_link"
    symlink_root.symlink_to(tmp_path / "real")
    alias_pfx = symlink_root / "compatdata" / "266410" / "pfx"

    other_pfx = tmp_path / "other" / "pfx"
    other_pfx.mkdir(parents=True)

    proton_files = tmp_path / "proton" / "files"
    wine_bin = _make_executable(proton_files / "bin" / "wine")
    wineserver_bin = _make_executable(proton_files / "bin" / "wineserver")
    rel_wineserver = str(proton_files / "lib" / "wine" / ".." / ".." / "bin" / "wineserver")

    proc_root = tmp_path / "proc"
    tmp_root = tmp_path / "tmp"
    uid = os.getuid()

    # Inactive when neither proc wineserver nor socket exists
    assert find_active_wineserver(real_pfx, proc_root=proc_root, uid=uid, tmp_root=tmp_root) is None

    # Unrelated prefix wineserver is ignored
    _make_fake_proc_wineserver(
        proc_root,
        pid=101,
        uid=uid,
        cmdline=[str(wineserver_bin)],
        environ={"WINEPREFIX": str(other_pfx)},
    )
    assert find_active_wineserver(real_pfx, proc_root=proc_root, uid=uid, tmp_root=tmp_root) is None

    # Matching wineserver with symlinked prefix + Proton relative cmdline + socket
    sock_path = wineserver_socket_path(real_pfx, uid=uid, tmp_root=tmp_root)
    assert sock_path is not None
    sock_path.parent.mkdir(parents=True, exist_ok=True)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.bind(str(sock_path))
        _make_fake_proc_wineserver(
            proc_root,
            pid=202,
            uid=uid,
            cmdline=[rel_wineserver],
            environ={
                "WINEPREFIX": str(alias_pfx) + "/",
                "WINEFSYNC": "1",
                "WINEDLLPATH": str(proton_files / "lib" / "wine"),
                "DISPLAY": ":0",
            },
        )
        active = find_active_wineserver(real_pfx, proc_root=proc_root, uid=uid, tmp_root=tmp_root)
        assert active is not None
        assert active.pid == 202
        assert active.wine_executable == wine_bin.resolve()
        assert active.socket_path == sock_path
        assert active.environ["WINEFSYNC"] == "1"
    finally:
        sock.close()


def test_build_reload_environment_sanitizes_and_syncs_wineserver_env(tmp_path):
    pfx = tmp_path / "compatdata" / "266410" / "pfx"
    pfx.mkdir(parents=True)
    wine_bin = _make_executable(tmp_path / "proton" / "files" / "bin" / "wine")
    (tmp_path / "proton" / "files" / "lib" / "wine").mkdir(parents=True)

    active = ActiveWineserver(
        pid=303,
        wineserver_exe=tmp_path / "proton" / "files" / "bin" / "wineserver",
        wine_executable=wine_bin,
        wineprefix=pfx,
        environ={
            "WINEFSYNC": "1",
            "WINEARCH": "win64",
            "WINEDLLPATH": "/proton/lib/wine",
            "DISPLAY": ":0",
            "WAYLAND_DISPLAY": "wayland-1",
            "XDG_RUNTIME_DIR": "/run/user/1000",
        },
        socket_path=None,
    )
    base_env = {
        "APPDIR": "/tmp/.mount_TuxGridXYZ",
        "_MEIPASS": "/tmp/_MEI123",
        "PYTHONHOME": "/tmp/.mount_TuxGridXYZ/usr",
        "PYTHONPATH": "/tmp/.mount_TuxGridXYZ/lib",
        "QT_PLUGIN_PATH": "/tmp/.mount_TuxGridXYZ/plugins",
        "QML2_IMPORT_PATH": "/tmp/.mount_TuxGridXYZ/qml",
        "LD_PRELOAD": "/usr/lib/libfoo.so",
        "LD_LIBRARY_PATH": "/tmp/.mount_TuxGridXYZ/usr/lib:/usr/lib64:/tmp/.mount_other/lib",
        "WINEESYNC": "1",  # Must be popped because active server uses WINEFSYNC, not WINEESYNC
        "PATH": "/usr/bin",
    }

    built = build_reload_environment(
        pfx,
        wine_executable=wine_bin,
        active_wineserver=active,
        base_env=base_env,
    )
    for stripped in ("PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "LD_PRELOAD"):
        assert stripped not in built
    assert built["LD_LIBRARY_PATH"] == "/usr/lib64"
    assert built["WINEPREFIX"] == str(pfx)
    assert built["STEAM_COMPAT_DATA_PATH"] == str(pfx.parent)
    assert built["WINEDEBUG"] == "-all"
    assert built["WINEDLLOVERRIDES"] == "mscoree,mshtml="
    assert built["WINEFSYNC"] == "1"
    assert "WINEESYNC" not in built
    assert built["WINEDLLPATH"] == "/proton/lib/wine"
    assert built["DISPLAY"] == ":0"
    assert built["WAYLAND_DISPLAY"] == "wayland-1"


def test_resolve_wine_executable_proton_and_never_system_wine(tmp_path, monkeypatch):
    proton_root = tmp_path / "GE-Proton"
    proton_script = _make_executable(proton_root / "proton")
    dist_wine = _make_executable(proton_root / "dist" / "bin" / "wine")
    assert resolve_proton_wine_binary(proton_script) == dist_wine

    files_wine = _make_executable(proton_root / "files" / "bin" / "wine")
    assert resolve_proton_wine_binary(proton_script) == files_wine

    # When no Proton or active wineserver exists, never fall back to /usr/bin/wine
    monkeypatch.setattr("tuxgrid.trading_paints.reloader.resolve_proton_executable", lambda *_a, **_kw: None)
    assert resolve_wine_executable(app_id="266410", steam_roots=[], steam_games=[]) is None

    monkeypatch.setattr("tuxgrid.trading_paints.reloader.resolve_proton_executable", lambda *_a, **_kw: proton_script)
    assert resolve_wine_executable(app_id="266410", steam_roots=[], steam_games=[]) == files_wine


def test_reloader_async_execution_states(tmp_path):
    pfx = tmp_path / "compatdata" / "266410" / "pfx"
    pfx.mkdir(parents=True)
    wine_bin = _make_executable(tmp_path / "proton" / "files" / "bin" / "wine")
    wineserver_bin = _make_executable(tmp_path / "proton" / "files" / "bin" / "wineserver")
    helper_exe = tmp_path / "tuxgrid-irsdk-reload.exe"
    helper_exe.write_bytes(b"MZ")

    proc_root = tmp_path / "proc"
    tmp_root = tmp_path / "tmp"
    uid = os.getuid()

    # 1. Inactive prefix skips cleanly without invoking subprocess_exec
    called: list[tuple[tuple[str, ...], dict[str, str]]] = []

    async def fail_if_called(*_cmd, **_kw):
        raise AssertionError("subprocess_exec must not run when wineserver is inactive")

    reloader_inactive = IRSDKTextureReloader(
        wineprefix=pfx,
        wine_executable=wine_bin,
        helper_exe=helper_exe,
        proc_root=proc_root,
        tmp_root=tmp_root,
        uid=uid,
        subprocess_exec=fail_if_called,
    )
    diags_inactive: list[str] = []
    reloader_inactive._on_diagnostic = diags_inactive.append
    assert asyncio.run(reloader_inactive.reload([tmp_path / "car_1.tga"])) is False
    assert any("no active wineserver" in d for d in diags_inactive)

    # Activate wineserver in mock /proc
    _make_fake_proc_wineserver(
        proc_root,
        pid=404,
        uid=uid,
        cmdline=[str(wineserver_bin)],
        environ={"WINEPREFIX": str(pfx), "WINEFSYNC": "1"},
    )

    class _FakeProc:
        def __init__(self, returncode: int = 0, stderr: bytes = b"", hang: bool = False) -> None:
            self.pid = None
            self.returncode = None if hang else returncode
            self._final_rc = returncode
            self._stderr = stderr
            self._hang = hang
            self.killed = False

        async def communicate(self):
            if self._hang and not self.killed:
                await asyncio.sleep(1.0)
            self.returncode = self._final_rc
            return b"", self._stderr

        def kill(self):
            self.killed = True
            self._final_rc = -9
            self.returncode = -9

    # 2. Success path (--all by default, --car-idx when specified)
    async def ok_exec(*cmd, **kwargs):
        called.append((cmd, kwargs["env"]))
        return _FakeProc(returncode=0)

    diags_ok: list[str] = []
    reloader_ok = IRSDKTextureReloader(
        wineprefix=pfx,
        helper_exe=helper_exe,
        proc_root=proc_root,
        tmp_root=tmp_root,
        uid=uid,
        on_diagnostic=diags_ok.append,
        subprocess_exec=ok_exec,
    )
    assert asyncio.run(reloader_ok.reload([tmp_path / "car_1.tga"])) is True
    assert called[-1][0] == (str(wine_bin), str(helper_exe), "--all")
    assert called[-1][1]["WINEPREFIX"] == str(pfx)
    assert asyncio.run(reloader_ok.reload([tmp_path / "car_1.tga"], car_idx=7)) is True
    assert called[-1][0] == (str(wine_bin), str(helper_exe), "--car-idx", "7")
    assert any("triggered automatic ReloadTextures" in d for d in diags_ok)

    # 3. Non-zero exit code reports diagnostic with Ctrl+R fallback
    async def err_exec(*_cmd, **_kw):
        return _FakeProc(returncode=3, stderr=b"wine: broadcast failed\n")

    diags_err: list[str] = []
    reloader_err = IRSDKTextureReloader(
        wineprefix=pfx,
        helper_exe=helper_exe,
        proc_root=proc_root,
        tmp_root=tmp_root,
        uid=uid,
        on_diagnostic=diags_err.append,
        subprocess_exec=err_exec,
    )
    assert asyncio.run(reloader_err.reload([tmp_path / "car_1.tga"])) is False
    assert any("exited with status 3" in d and "Ctrl+R" in d for d in diags_err)

    # 4. Timeout kills hung process and reports Ctrl+R fallback
    hang_procs: list[_FakeProc] = []

    async def hang_exec(*_cmd, **_kw):
        p = _FakeProc(hang=True)
        hang_procs.append(p)
        return p

    diags_timeout: list[str] = []
    reloader_timeout = IRSDKTextureReloader(
        wineprefix=pfx,
        helper_exe=helper_exe,
        timeout=0.05,
        proc_root=proc_root,
        tmp_root=tmp_root,
        uid=uid,
        on_diagnostic=diags_timeout.append,
        subprocess_exec=hang_exec,
    )
    assert asyncio.run(reloader_timeout.reload([tmp_path / "car_1.tga"])) is False
    assert hang_procs and hang_procs[0].killed is True
    assert any("timed out" in d and "Ctrl+R" in d for d in diags_timeout)


def test_inspect_reload_support_ready_and_missing(tmp_path):
    pfx = tmp_path / "compatdata" / "266410" / "pfx"
    pfx.mkdir(parents=True)
    wine_bin = _make_executable(tmp_path / "proton" / "files" / "bin" / "wine")

    ready = inspect_reload_support(
        wineprefix_override=pfx,
        wine_override=wine_bin,
    )
    assert ready.ready is True
    assert ready.helper_exe is not None
    assert ready.wineprefix == pfx
    assert ready.wine_executable == wine_bin

    missing_helper = inspect_reload_support(
        wineprefix_override=pfx,
        wine_override=wine_bin,
        helper_override=tmp_path / "nope.exe",
    )
    assert missing_helper.ready is False
    assert "helper binary" in missing_helper.reason

    missing_wine = inspect_reload_support(
        wineprefix_override=pfx,
        steam_roots=[],
        steam_games=[],
    )
    assert missing_wine.ready is False
    assert "wine binary" in missing_wine.reason
