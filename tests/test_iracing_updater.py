"""Tests for the iRacing updater helper and Proton prefix service recovery."""
from __future__ import annotations

import os
from pathlib import Path
import signal
import threading
import time
from typing import Any

import pytest

from tuxgrid.iracing_updater import (
    IRACING_STEAM_APP_ID,
    SERVICE_START_AUTO,
    SERVICE_START_DEMAND,
    IracingUpdaterInspection,
    build_updater_command,
    build_updater_environment,
    find_running_iracing_processes,
    inspect_iracing_updater,
    parse_latest_updater_log,
    read_iracing_service_start,
    resolve_proton_executable,
    resolve_runtime_entry_point,
    run_iracing_updater,
    set_iracing_service_start,
    stop_iracing_service_processes,
)
from tuxgrid.steam_discovery import SteamGame


def _make_executable(path: Path, content: str = "#!/bin/sh\nexit 0\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)
    return path


def _sample_system_reg(start_hex: str = "00000002", *, crlf: bool = False) -> str:
    eol = "\r\n" if crlf else "\n"
    lines = [
        "WINE REGISTRY Version 2",
        "",
        "[System\\\\ControlSet001\\\\Services\\\\Eventlog\\\\Application\\\\iRacingService] 1795124224",
        '"EventMessageFile"=str(2):"\\"S:\\\\steamapps\\\\common\\\\iRacing\\\\iRacingService64.exe\\""',
        '"Start"=dword:00000009',
        "",
        "[System\\\\ControlSet001\\\\Services\\\\iRacingService] 1795124224",
        "#time=1dd786e1e7765b2",
        '"DisplayName"="iRacing.com Helper Service"',
        '"ImagePath"=str(2):"\\"S:\\\\steamapps\\\\common\\\\iRacing\\\\iRacingService64.exe\\""',
        f'"Start"=dword:{start_hex}',
        '"Type"=dword:00000010',
        "",
        "[System\\\\ControlSet001\\\\Services\\\\iRacingService\\\\Parameters] 1795124224",
        '"Start"=dword:00000007',
        "",
    ]
    return eol.join(lines)


def test_read_and_set_iracing_service_start_preserves_other_sections_and_crlf(tmp_path):
    reg = tmp_path / "system.reg"
    reg.write_bytes(_sample_system_reg("00000002", crlf=True).encode("utf-8"))
    reg.chmod(0o640)

    assert read_iracing_service_start(reg) == 2

    prev = set_iracing_service_start(reg, SERVICE_START_DEMAND)
    assert prev == 2
    assert read_iracing_service_start(reg) == 3
    assert (reg.stat().st_mode & 0o777) == 0o640

    raw = reg.read_bytes()
    assert b"\r\n" in raw
    # Eventlog and Parameters sections must remain untouched
    assert b'"Start"=dword:00000009\r\n' in raw
    assert b'"Start"=dword:00000007\r\n' in raw
    assert b'"Start"=dword:00000003\r\n' in raw

    # Restore back to 2
    assert set_iracing_service_start(reg, SERVICE_START_AUTO) == 3
    assert read_iracing_service_start(reg) == 2


def test_set_iracing_service_start_missing_section_returns_none_without_edit(tmp_path):
    reg = tmp_path / "system.reg"
    original = '[System\\\\ControlSet001\\\\Services\\\\Other]\n"Start"=dword:00000002\n'
    reg.write_text(original, encoding="utf-8")

    assert read_iracing_service_start(reg) is None
    assert set_iracing_service_start(reg, SERVICE_START_DEMAND) is None
    assert reg.read_text(encoding="utf-8") == original


def test_resolve_proton_from_config_vdf_and_config_info(tmp_path):
    steam_root = tmp_path / "steam"
    (steam_root / "config").mkdir(parents=True)
    compat_tools = steam_root / "compatibilitytools.d"

    proton_a = _make_executable(compat_tools / "lapzero-iracing-custom" / "proton")
    (compat_tools / "alias-dir").mkdir(parents=True)
    (compat_tools / "alias-dir" / "compatibilitytool.vdf").write_text(
        '"compatibilitytools" { "compat_tools" { "AliasProton" { "install_path" "../lapzero-iracing-custom" } } }',
        encoding="utf-8",
    )

    (steam_root / "config" / "config.vdf").write_text(
        '"InstallConfigStore" { "Software" { "Valve" { "Steam" { "CompatToolMapping" { '
        '"266410" { "name" "AliasProton" "config" "" "priority" "250" } } } } } }',
        encoding="utf-8",
    )

    found = resolve_proton_executable(
        IRACING_STEAM_APP_ID,
        steam_roots=[steam_root],
        steam_games=[],
    )
    assert found == proton_a.resolve()

    # Fallback to compatdata/266410/config_info when config.vdf has no mapping
    (steam_root / "config" / "config.vdf").write_text('"InstallConfigStore" {}', encoding="utf-8")
    compat_data = tmp_path / "compatdata" / "266410"
    compat_data.mkdir(parents=True)
    proton_b = _make_executable(tmp_path / "other-proton" / "proton")
    (compat_data / "config_info").write_text(
        f"Custom-11\n{proton_b.parent}/files/share/fonts/\n{proton_b.parent}/files/lib/\n",
        encoding="utf-8",
    )
    assert resolve_proton_executable(
        IRACING_STEAM_APP_ID,
        compat_data_path=compat_data,
        steam_roots=[steam_root],
        steam_games=[],
    ) == proton_b


def test_resolve_runtime_entry_point_from_toolmanifest(tmp_path):
    proton = _make_executable(tmp_path / "proton-dir" / "proton")
    (proton.parent / "toolmanifest.vdf").write_text(
        '"manifest" { "version" "2" "require_tool_appid" "4183110" }',
        encoding="utf-8",
    )
    lib = tmp_path / "SteamLibrary"
    entry = _make_executable(lib / "steamapps" / "common" / "SteamLinuxRuntime_4" / "_v2-entry-point")
    games = [
        SteamGame(
            app_id="4183110",
            name="Steam Linux Runtime 4.0",
            install_dir="SteamLinuxRuntime_4",
            library_path=str(lib),
            is_tool=True,
        )
    ]
    assert resolve_runtime_entry_point(proton, steam_games=games) == entry


def test_parse_latest_updater_log_recognizes_error_and_success(tmp_path):
    pfx = tmp_path / "pfx"
    logs_dir = pfx / "drive_c" / "users" / "steamuser" / "Documents" / "iRacing" / "logs"
    logs_dir.mkdir(parents=True)

    err_log = logs_dir / "updater_2026.12.08_20.46.54_2236.txt"
    err_log.write_text(
        "STATUS: Stopping iRacingService...\n"
        "ERROR: USS::Stop() Failed to stop service iRacingService, dwCurrentState is <3>\n"
        "ERROR: USS::Install() Could not create service iRacingService <1073>\n"
        "UpdateState: Switched to State_Error\n",
        encoding="utf-8",
    )
    os.utime(err_log, (1000.0, 1000.0))

    path, summary, ok = parse_latest_updater_log(pfx)
    assert path == err_log
    assert ok is False
    assert summary is not None and "1073" in summary

    # Newer log with clean completion
    ok_log = logs_dir / "updater_2026.12.08_21.00.00_3000.txt"
    ok_log.write_text(
        "STATUS: Updating...\n"
        "UpdateState: Switched to State_Done\n",
        encoding="utf-8",
    )
    os.utime(ok_log, (2000.0, 2000.0))

    path2, summary2, ok2 = parse_latest_updater_log(pfx, min_mtime=1500.0)
    assert path2 == ok_log
    assert ok2 is True
    assert summary2 is not None and "State_Done" in summary2


def test_find_and_stop_iracing_processes_with_fake_proc(tmp_path):
    uid = os.getuid()
    proc_root = tmp_path / "proc"
    proc_root.mkdir()

    def _add_proc(pid: int, cmdline: bytes, comm: str) -> None:
        p = proc_root / str(pid)
        p.mkdir()
        (p / "cmdline").write_bytes(cmdline)
        (p / "comm").write_text(comm, encoding="utf-8")

    _add_proc(101, b"S:\\steamapps\\common\\iRacing\\iRacingService64.exe\x00", "iRacingService6")
    _add_proc(102, b"S:\\steamapps\\common\\iRacing\\ui\\iRacingUI.exe\x00", "iRacingUI.exe")
    _add_proc(103, b"/usr/bin/steam\x00", "steam")

    assert find_running_iracing_processes(service_only=False, proc_root=proc_root, uid=uid) == (101, 102)
    assert find_running_iracing_processes(service_only=True, proc_root=proc_root, uid=uid) == (101,)

    signals_sent: list[tuple[int, int]] = []

    def fake_kill(pid: int, sig: int) -> None:
        signals_sent.append((pid, sig))
        if sig == signal.SIGKILL:
            # Simulate process exiting on SIGKILL
            (proc_root / str(pid) / "cmdline").unlink(missing_ok=True)
            (proc_root / str(pid) / "comm").unlink(missing_ok=True)

    clock = [0.0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(dt: float) -> None:
        clock[0] += dt

    stopped, errors = stop_iracing_service_processes(
        timeout=0.2,
        proc_root=proc_root,
        uid=uid,
        kill_fn=fake_kill,
        monotonic=fake_monotonic,
        sleep_fn=fake_sleep,
    )
    assert errors == []
    assert stopped == [101]
    assert (101, signal.SIGTERM) in signals_sent
    assert (101, signal.SIGKILL) in signals_sent
    assert all(pid == 101 for pid, _ in signals_sent)


def test_build_updater_command_and_sanitized_env(tmp_path):
    proton = _make_executable(tmp_path / "proton" / "proton")
    runtime = _make_executable(tmp_path / "slr" / "_v2-entry-point")
    updater = _make_executable(tmp_path / "iRacing" / "updater" / "iRacingUpdater.exe")
    compat = tmp_path / "compatdata" / "266410"
    compat.mkdir(parents=True)

    inspection = IracingUpdaterInspection(
        app_id="266410",
        install_dir=tmp_path / "iRacing",
        library_path=tmp_path / "SteamLibrary",
        updater_exe=updater,
        compat_data_path=compat,
        proton_path=proton,
        runtime_entry_point=runtime,
        steam_client_path=tmp_path / "Steam",
        ready=True,
    )

    cmd = build_updater_command(inspection, autoinstall=True)
    assert cmd == [
        str(runtime),
        "--verb=waitforexitandrun",
        "--",
        str(proton),
        "waitforexitandrun",
        str(updater),
        "-autoinstall",
    ]
    cmd_no_auto = build_updater_command(
        IracingUpdaterInspection(updater_exe=updater, proton_path=proton),
        autoinstall=False,
    )
    assert cmd_no_auto == [str(proton), "waitforexitandrun", str(updater)]

    env = build_updater_environment(
        inspection,
        base_env={
            "APPDIR": "/tmp/.mount_TuxGridXYZ",
            "PYTHONHOME": "/tmp/.mount_TuxGridXYZ/usr",
            "PYTHONPATH": "/tmp/.mount_TuxGridXYZ/usr/lib",
            "QT_PLUGIN_PATH": "/tmp/.mount_TuxGridXYZ/plugins",
            "QML2_IMPORT_PATH": "/tmp/.mount_TuxGridXYZ/qml",
            "LD_PRELOAD": "/some/overlay.so",
            "LD_LIBRARY_PATH": "/tmp/.mount_TuxGridXYZ/usr/lib:/usr/lib64",
            "PATH": "/usr/bin",
        },
    )
    for dropped in ("PYTHONHOME", "PYTHONPATH", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "LD_PRELOAD"):
        assert dropped not in env
    assert env["LD_LIBRARY_PATH"] == "/usr/lib64"
    assert env["STEAM_COMPAT_DATA_PATH"] == str(compat)
    assert env["STEAM_COMPAT_CLIENT_INSTALL_PATH"] == str(tmp_path / "Steam")
    assert env["STEAM_COMPAT_INSTALL_PATH"] == str(tmp_path / "iRacing")
    assert env["STEAM_COMPAT_APP_ID"] == "266410"
    assert env["SteamAppId"] == "266410"
    assert env["SteamGameId"] == "266410"


class _FakePipe:
    def __init__(self, lines: list[str]):
        self._lines = lines

    def __iter__(self):
        return iter(self._lines)


class _FakePopen:
    def __init__(
        self,
        lines: list[str],
        returncode: int = 0,
        *,
        on_start: Any = None,
        block_until_killed: bool = False,
    ):
        self.stdout = _FakePipe(lines)
        self._returncode = returncode
        self._on_start = on_start
        self._block = block_until_killed
        self.pid = 999999
        self._polled = 0

    def __call__(self, *args, **kwargs):
        if self._on_start is not None:
            self._on_start()
        return self

    def poll(self):
        if self._block:
            return None
        self._polled += 1
        return self._returncode if self._polled >= 1 else None

    def terminate(self):
        self._block = False
        self._returncode = -15

    def kill(self):
        self._block = False
        self._returncode = -9

    def wait(self, timeout=None):
        self._block = False
        return self._returncode


def _setup_fake_prefix(tmp_path: Path) -> tuple[IracingUpdaterInspection, Path, Path]:
    lib = tmp_path / "SteamLibrary"
    install_dir = lib / "steamapps" / "common" / "iRacing"
    updater = _make_executable(install_dir / "updater" / "iRacingUpdater.exe", "MZ")
    compat = lib / "steamapps" / "compatdata" / "266410"
    pfx = compat / "pfx"
    logs_dir = pfx / "drive_c" / "users" / "steamuser" / "Documents" / "iRacing" / "logs"
    logs_dir.mkdir(parents=True)
    system_reg = pfx / "system.reg"
    system_reg.write_text(_sample_system_reg("00000002"), encoding="utf-8")

    steam_root = tmp_path / "Steam"
    proton = _make_executable(steam_root / "compatibilitytools.d" / "lapzero" / "proton")
    (steam_root / "config").mkdir(parents=True)
    (steam_root / "config" / "config.vdf").write_text(
        '"InstallConfigStore" { "Software" { "Valve" { "Steam" { "CompatToolMapping" { '
        '"266410" { "name" "lapzero" } } } } } }',
        encoding="utf-8",
    )
    games = [
        SteamGame(
            app_id="266410",
            name="iRacing",
            install_dir="iRacing",
            library_path=str(lib),
        )
    ]
    inspection = inspect_iracing_updater(
        steam_roots=[steam_root],
        steam_games=games,
        proc_root=tmp_path / "empty_proc",
    )
    return inspection, system_reg, logs_dir


def test_run_iracing_updater_switches_to_manual_and_restores(tmp_path):
    inspection, system_reg, logs_dir = _setup_fake_prefix(tmp_path)
    assert inspection.ready is True
    assert inspection.service_start_type == 2

    observed_during_run: list[int | None] = []
    logs: list[str] = []

    def _on_start():
        observed_during_run.append(read_iracing_service_start(system_reg))
        log_file = logs_dir / "updater_2026.12.08_21.05.00_1111.txt"
        log_file.write_text("UpdateState: Switched to State_Done\n", encoding="utf-8")

    fake_proc = _FakePopen(["Updating...", "Done"], returncode=0, on_start=_on_start)
    result = run_iracing_updater(
        inspection,
        on_log=logs.append,
        popen_factory=fake_proc,
        proc_root=tmp_path / "empty_proc",
    )

    assert observed_during_run == [SERVICE_START_DEMAND]
    assert result.ok is True
    assert result.previous_service_start == SERVICE_START_AUTO
    assert result.final_service_start == SERVICE_START_AUTO
    assert result.restored_service_start is True
    assert read_iracing_service_start(system_reg) == SERVICE_START_AUTO
    assert any("Restored iRacingService Start=2" in line for line in logs)


def test_run_iracing_updater_keeps_reinstalled_service_start_2(tmp_path):
    inspection, system_reg, logs_dir = _setup_fake_prefix(tmp_path)

    def _on_start():
        # Simulate USS::Install() rewriting Start=2 during the update
        set_iracing_service_start(system_reg, SERVICE_START_AUTO)
        (logs_dir / "updater_2026.12.08_21.06.00_2222.txt").write_text(
            "UpdateState: Switched to State_Done\n", encoding="utf-8"
        )

    fake_proc = _FakePopen(["Reinstalled service"], returncode=0, on_start=_on_start)
    result = run_iracing_updater(
        inspection,
        popen_factory=fake_proc,
        proc_root=tmp_path / "empty_proc",
    )

    assert result.ok is True
    assert result.final_service_start == SERVICE_START_AUTO
    assert result.restored_service_start is False


def test_run_iracing_updater_refuses_when_iracing_process_running(tmp_path):
    inspection, system_reg, _ = _setup_fake_prefix(tmp_path)
    proc_root = tmp_path / "proc"
    pid_dir = proc_root / "4242"
    pid_dir.mkdir(parents=True)
    (pid_dir / "cmdline").write_bytes(b"iRacingService64.exe\x00")

    called = False

    def _should_not_run(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("Popen should not be called when iRacing processes are active")

    result = run_iracing_updater(
        inspection,
        popen_factory=_should_not_run,
        proc_root=proc_root,
    )
    assert called is False
    assert result.ok is False
    assert "4242" in result.message
    assert read_iracing_service_start(system_reg) == SERVICE_START_AUTO


def test_run_iracing_updater_detects_log_failure_even_with_zero_exit_code(tmp_path):
    inspection, system_reg, logs_dir = _setup_fake_prefix(tmp_path)

    def _on_start():
        (logs_dir / "updater_2026.12.08_21.07.00_3333.txt").write_text(
            "ERROR: USS::Stop() Failed to stop service iRacingService, dwCurrentState is <3>\n"
            "ERROR: USS::Install() Could not create service iRacingService <1073>\n"
            "UpdateState: Switched to State_Error\n",
            encoding="utf-8",
        )

    fake_proc = _FakePopen(["error"], returncode=0, on_start=_on_start)
    result = run_iracing_updater(
        inspection,
        popen_factory=fake_proc,
        proc_root=tmp_path / "empty_proc",
    )
    assert result.ok is False
    assert "1073" in result.message
    assert read_iracing_service_start(system_reg) == SERVICE_START_AUTO


def test_run_iracing_updater_cancellation_restores_service_start(tmp_path, monkeypatch):
    inspection, system_reg, _ = _setup_fake_prefix(tmp_path)
    cancel_event = threading.Event()
    cancel_event.set()

    fake_proc = _FakePopen([], block_until_killed=True)
    # Prevent os.killpg from failing on fake pid 999999 by falling back cleanly
    monkeypatch.setattr(os, "killpg", lambda pid, sig: fake_proc.terminate())

    result = run_iracing_updater(
        inspection,
        cancel_event=cancel_event,
        popen_factory=fake_proc,
        proc_root=tmp_path / "empty_proc",
    )
    assert result.ok is False
    assert result.cancelled is True
    assert result.restored_service_start is True
    assert read_iracing_service_start(system_reg) == SERVICE_START_AUTO
