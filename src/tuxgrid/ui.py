"""Desktop UI for TuxGrid Sim Launcher using PySide6 and QtQuick.

Provides a rich, motorsport-inspired QtQuick interface for profile management,
companion apps, simulator wrappers, system preflight checks, guided Steam setup,
and real-time session orchestration without blocking the Qt event loop.
"""
from __future__ import annotations

from dataclasses import asdict
import json
import logging
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from typing import Any

logger = logging.getLogger(__name__)

from PySide6.QtCore import Property, QObject, QRunnable, QThreadPool, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QHBoxLayout,
                               QLabel, QLineEdit, QMainWindow,
                               QPushButton, QPlainTextEdit, QVBoxLayout)

from . import __version__

from .bridge_install import install as install_bridge_from_source
from .bridge_install import install_bundled as install_bundled_bridge
from .desktop_entry import discover_desktop_entries, parse_desktop_entry
from .preflight import PreflightReport, run_preflight
from .profile import Command, Readiness, Step, Wrapper
from .profile_repo import SteamProfileRepository
from .session_runner import SessionRunner, default_socket_path
from .steam_discovery import SteamGame, discover_steam_games
from .steam_profile import SteamProfile, SteamProfileStore, _read_steam_profile, validate_steam_profile
from .steam_setup import prepare_steam_setup, preview_steam_setup


class _BridgeInstallSignals(QObject):
    finished = Signal(bool, str)


class _BridgeInstallTask(QRunnable):
    def __init__(self, root: Path, bundle_path: Path | None, source_path: Path | None):
        super().__init__()
        self.root = root
        self.bundle_path = bundle_path
        self.source_path = source_path
        self.signals = _BridgeInstallSignals()

    @Slot()
    def run(self) -> None:
        try:
            if self.bundle_path is not None:
                install_bundled_bridge(self.root, self.bundle_path)
            elif self.source_path is not None:
                install_bridge_from_source(self.root, self.source_path)
            else:
                raise RuntimeError("No bridge installer is available in this build")
            self.signals.finished.emit(True, str(self.root / "bridge"))
        except Exception as exc:
            self.signals.finished.emit(False, str(exc))


class _AppImageTaskSignals(QObject):
    finished = Signal(object, str)


class _AppImageTask(QRunnable):
    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.signals = _AppImageTaskSignals()

    @Slot()
    def run(self):
        try:
            self.signals.finished.emit(self.operation(), "")
        except Exception as exc:
            self.signals.finished.emit(None, str(exc))


def _qt_to_kdialog_filter(filter_str: str) -> str:
    if not filter_str:
        return "*"
    entries = [f.strip() for f in filter_str.split(";;") if f.strip()]
    k_parts = []
    for entry in entries:
        m = re.match(r"^(.*?)\s*\((.*?)\)$", entry)
        if m:
            desc = m.group(1).strip()
            patterns = m.group(2).strip()
            k_parts.append(f"{patterns} | {desc}")
        else:
            k_parts.append(entry)
    return "\n".join(k_parts)


class ConfirmDiscardDialog(QDialog):
    """Modal dialog matching dark motorsport QtQuick aesthetics for unsaved changes."""

    def __init__(self, parent=None, profile_name=""):
        super().__init__(parent)
        self.setWindowTitle("Unsaved Changes")
        self.setModal(True)
        self.setFixedSize(480, 190)
        self.setStyleSheet("""
            QDialog {
                background-color: #141722;
                border: 1px solid #282d40;
                border-radius: 8px;
            }
            QLabel#titleText {
                color: #00b4d8;
                font-size: 16px;
                font-weight: bold;
            }
            QLabel#descText {
                color: #cbd5e1;
                font-size: 14px;
            }
            QPushButton {
                font-size: 13px;
                font-weight: bold;
                border-radius: 4px;
                padding: 7px 16px;
                min-width: 90px;
            }
            QPushButton#cancelBtn {
                background-color: #1e2233;
                color: #f8fafc;
                border: 1px solid #2c3147;
            }
            QPushButton#cancelBtn:hover {
                background-color: #272d42;
                border-color: #3b425f;
            }
            QPushButton#discardBtn {
                background-color: #b91c1c;
                color: #ffffff;
                border: 1px solid #dc2626;
            }
            QPushButton#discardBtn:hover {
                background-color: #dc2626;
            }
            QPushButton#saveBtn {
                background-color: #00b4d8;
                color: #0b1120;
                border: 1px solid #38bdf8;
            }
            QPushButton#saveBtn:hover {
                background-color: #38bdf8;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        title = QLabel("Unsaved Changes")
        title.setObjectName("titleText")
        layout.addWidget(title)

        msg = f"You have unsaved changes in profile '{profile_name}'. What would you like to do?" if profile_name else "You have unsaved changes. What would you like to do?"
        desc = QLabel(msg)
        desc.setObjectName("descText")
        desc.setWordWrap(True)
        layout.addWidget(desc)

        layout.addStretch()

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setObjectName("cancelBtn")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        btn_row.addStretch()

        discard_btn = QPushButton("Discard Changes")
        discard_btn.setObjectName("discardBtn")
        discard_btn.clicked.connect(lambda: self.done(2))
        btn_row.addWidget(discard_btn)

        save_btn = QPushButton("Save Changes")
        save_btn.setObjectName("saveBtn")
        save_btn.clicked.connect(lambda: self.done(1))
        btn_row.addWidget(save_btn)

        layout.addLayout(btn_row)


class ActiveSessionCloseDialog(QDialog):
    """Modal dialog matching dark motorsport aesthetics for active session warning."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Active Simulator Session")
        self.setModal(True)
        self.setFixedSize(480, 190)
        self.setStyleSheet("""
            QDialog {
                background-color: #141722;
                border: 1px solid #282d40;
                border-radius: 8px;
            }
            QLabel#titleText {
                color: #f59e0b;
                font-size: 16px;
                font-weight: bold;
            }
            QLabel#descText {
                color: #cbd5e1;
                font-size: 14px;
            }
            QPushButton {
                font-size: 13px;
                font-weight: bold;
                border-radius: 4px;
                padding: 7px 16px;
                min-width: 90px;
            }
            QPushButton#cancelBtn {
                background-color: #1e2233;
                color: #f8fafc;
                border: 1px solid #2c3147;
            }
            QPushButton#cancelBtn:hover {
                background-color: #272d42;
                border-color: #3b425f;
            }
            QPushButton#stopBtn {
                background-color: #b91c1c;
                color: #ffffff;
                border: 1px solid #dc2626;
            }
            QPushButton#stopBtn:hover {
                background-color: #dc2626;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        title = QLabel("Active Simulator Session")
        title.setObjectName("titleText")
        layout.addWidget(title)

        desc = QLabel("A simulator session is currently active. Closing the window will attempt to stop it.\n\nDo you want to stop the session and close?")
        desc.setObjectName("descText")
        desc.setWordWrap(True)
        layout.addWidget(desc)

        layout.addStretch()

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.setObjectName("cancelBtn")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        btn_row.addStretch()

        stop_btn = QPushButton("Stop & Close")
        stop_btn.setObjectName("stopBtn")
        stop_btn.clicked.connect(self.accept)
        btn_row.addWidget(stop_btn)

        layout.addLayout(btn_row)


class MainWindow(QMainWindow):
    """Main desktop application window hosting the QtQuick interface and backend orchestration."""

    # QtQuick reactive signals
    profilesListChanged = Signal()
    currentProfileIndexChanged = Signal()
    currentProfileChanged = Signal()
    isDirtyChanged = Signal(bool)
    statusMessageChanged = Signal(str)
    sessionActiveChanged = Signal(bool)
    sessionStateChanged = Signal(str, str)
    sessionStepsChanged = Signal()
    sessionLogsChanged = Signal()
    preflightChanged = Signal()
    setupPathsChanged = Signal()
    steamGamesChanged = Signal()
    bridgeInstallationChanged = Signal()
    managedAppImageFinished = Signal(str, str, bool, str, bool)
    # source path, managed path, ok, message, needs an update source from the user
    appImageAdopted = Signal(str, str, bool, str, bool)

    def __init__(self, store: SteamProfileStore | None = None,
                 repo: SteamProfileRepository | None = None):
        super().__init__()
        self.store = store or SteamProfileStore()
        self.repo = repo or SteamProfileRepository(legacy_file=self.store.path)

        self._loading = False
        self._dirty = False
        self._status_text = ""
        self._profiles: list[dict[str, Any]] = []
        self._current_profile_id = "default"
        self._current_profile = SteamProfile("", "")
        self._clean_up_on_exit = True
        self._steam_games: list[SteamGame] = []

        # Session runner
        self._runner = SessionRunner(self)
        self._runner.stateChanged.connect(self._on_session_state_changed)
        self._runner.stepUpdated.connect(self._on_session_step_updated)
        self._runner.diagnosticLogged.connect(self._on_session_diagnostic_logged)
        self._runner.sessionFinished.connect(self._on_session_finished)

        self._session_steps: list[dict[str, str]] = []
        self._session_logs: list[str] = []
        self._preflight_report = PreflightReport([])
        self._preflight_status = "none"

        # Setup paths
        self._bridge_path = self._find_default_bridge()
        self._socket_path = str(default_socket_path())
        self._bridge_installing = False
        self._bridge_install_status = ""
        self._bridge_install_task: _BridgeInstallTask | None = None
        self._appimage_task = None
        self._appimage_candidate = None

        # Compatibility helper widgets (for existing tests and headless headless queries)
        self.version = __version__
        self.version_tag = f"v{__version__}" if not __version__.startswith("v") else __version__
        self.version_label = QLabel(self.version_tag)
        self.status = QLabel()
        self.name = QLineEdit()
        self.app_id = QLineEdit()
        self.steam_executable = QLineEdit()
        self.request_timeout = QLineEdit()
        self.editors: dict[str, QPlainTextEdit] = {
            "environment": QPlainTextEdit(),
            "wrappers": QPlainTextEdit(),
            "before": QPlainTextEdit(),
            "after": QPlainTextEdit(),
        }

        # Track changes in compatibility widgets
        for widget in (self.name, self.app_id, self.steam_executable, self.request_timeout):
            widget.textChanged.connect(self._mark_dirty)
        for editor in self.editors.values():
            editor.textChanged.connect(self._mark_dirty)

        self.setWindowTitle("TuxGrid Sim Launcher")
        icon_path = Path(__file__).parent / "qml" / "tuxgrid.svg"
        if not icon_path.exists():
            icon_path = Path(__file__).parent.parent.parent / "packaging" / "appimage" / "tuxgrid.svg"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        QQuickStyle.setStyle("Basic")
        self.resize(1020, 800)
        self.setMinimumSize(850, 680)

        # Discover installed Steam games and refresh profiles
        self.refreshSteamGames()
        self.refresh_profiles()

        # Embed QtQuick view
        self.widget = QQuickWidget(self)
        self.widget.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
        self.widget.rootContext().setContextProperty("controller", self)
        self.widget.engine().rootContext().setContextProperty("controller", self)

        qml_path = Path(__file__).parent / "qml" / "Main.qml"
        if qml_path.exists():
            self.widget.setSource(QUrl.fromLocalFile(str(qml_path)))
            if self.widget.errors():
                err_msgs = "\n".join(e.toString() for e in self.widget.errors())
                print(f"QML load errors:\n{err_msgs}", file=sys.stderr)
        self.setCentralWidget(self.widget)

    def _find_default_bridge(self) -> str:
        data_home = os.environ.get("XDG_DATA_HOME")
        base = Path(data_home) if data_home and os.path.isabs(data_home) else Path.home() / ".local/share"
        candidate = base / "tuxgrid" / "bridge"
        return str(candidate)

    def _find_bundled_bridge(self) -> Path | None:
        if getattr(sys, "frozen", False):
            candidate = Path(sys.executable).absolute().parent / "tuxgrid-bridge"
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate
        return None

    def _source_checkout(self) -> Path | None:
        if getattr(sys, "frozen", False):
            return None
        candidate = Path(__file__).resolve().parents[2]
        if (candidate / "pyproject.toml").is_file():
            return candidate
        return None

    def _bridge_is_installed(self) -> bool:
        path = Path(self._bridge_path)
        return path.is_file() and os.access(path, os.X_OK)

    def _mark_dirty(self) -> None:
        if not self._loading:
            self._dirty = True
            self.isDirtyChanged.emit(True)

    def refresh_profiles(self) -> None:
        self._profiles = self.repo.list_profiles()
        if not self._profiles:
            # Try to load existing legacy file or initialize an empty default
            self._current_profile_id = "default"
            try:
                loaded = self.store.load()
                self.load_profile(loaded)
                self.status.setText(f"Loaded {self.store.path}")
                self._status_text = f"Loaded {self.store.path}"
            except FileNotFoundError:
                empty = SteamProfile("Default Profile", "266410")
                self.load_profile(empty)
                self.status.setText("No saved Steam profile. Enter a profile or use the iRacing template.")
                self._status_text = "No saved Steam profile."
            except (OSError, ValueError) as error:
                empty = SteamProfile("", "")
                self.load_profile(empty)
                self.status.setText(f"Could not load profile: {error}. The existing file is preserved.")
                self._status_text = f"Could not load profile: {error}"
            self._profiles = [{
                "id": "default",
                "name": self.name.text() or "Default Profile",
                "app_id": self.app_id.text(),
                "is_legacy": True,
            }]
        else:
            # Load the first profile
            target_id = self._profiles[0]["id"]
            self._current_profile_id = target_id
            try:
                prof = self.repo.load_profile(target_id)
                self.load_profile(prof)
                self._status_text = f"Loaded profile '{prof.name}'"
                self.status.setText(self._status_text)
            except Exception as exc:
                self.load_profile(SteamProfile("", ""))
                self._status_text = f"Error loading profile: {exc}"
                self.status.setText(self._status_text)

        self.profilesListChanged.emit()
        self.currentProfileIndexChanged.emit()

    def load_profile(self, profile: SteamProfile) -> None:
        """Load a profile into compatibility widgets and QtQuick models."""
        self._loading = True
        try:
            self._current_profile = profile
            self._clean_up_on_exit = getattr(profile, "clean_up_on_exit", True)
            self.name.setText(profile.name)
            self.app_id.setText(profile.app_id)
            self.steam_executable.setText(profile.steam_executable)
            self.request_timeout.setText(str(profile.request_timeout))
            data = asdict(profile)
            for key, editor in self.editors.items():
                editor.setPlainText(json.dumps(data[key], indent=2, ensure_ascii=False))
        finally:
            self._loading = False
        self._dirty = False
        self.isDirtyChanged.emit(False)
        self.currentProfileChanged.emit()
        self.setupPathsChanged.emit()

    def profile_from_fields(self) -> SteamProfile:
        """Construct a validated SteamProfile from the current field contents."""
        data = {key: json.loads(editor.toPlainText()) for key, editor in self.editors.items()}
        data.update(
            name=self.name.text(),
            app_id=self.app_id.text(),
            steam_executable=self.steam_executable.text(),
            request_timeout=float(self.request_timeout.text()),
            clean_up_on_exit=self._clean_up_on_exit,
        )
        return _read_steam_profile(data)

    def _write_fallback_json(self, profile: SteamProfile) -> None:
        """Write baseline fallback configuration for the Steam bridge."""
        try:
            target_path = Path(self._socket_path).parent / "fallback.json"
            target_path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            content = json.dumps(
                profile.bridge_configuration(),
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            ) + "\n"
            temp_path = target_path.with_name(f".{target_path.name}.tmp.{os.getpid()}")
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_CLOEXEC
            fd = os.open(temp_path, flags, 0o600)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(content.encode("utf-8"))
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temp_path, target_path)
            except BaseException:
                try:
                    temp_path.unlink()
                except OSError:
                    pass
                raise
        except Exception as exc:
            logger.warning("Could not write fallback configuration: %s", exc)

    def save_profile(self) -> bool:
        """Save the active profile to persistent storage."""
        try:
            profile = self.profile_from_fields()
            self._current_profile = profile
            self.repo.save_profile(profile, profile_id=self._current_profile_id)
            # If current profile is legacy, store.save was called by repo
        except (ValueError, TypeError, OSError) as error:
            msg = f"Profile not saved: {error}"
            self.status.setText(msg)
            self._status_text = msg
            self.statusMessageChanged.emit(msg)
            return False

        self._dirty = False
        self.isDirtyChanged.emit(False)
        self._write_fallback_json(profile)
        msg = f"Saved profile '{profile.name}'. System paths and Steam setup have not been checked."
        self.status.setText(msg)
        self._status_text = msg
        self.statusMessageChanged.emit(msg)
        self.refresh_profiles()
        return True

    def apply_iracing_template(self, hosts_path: str, wrapper_path: str) -> None:
        """Apply the reference iRacing environment and wrapper chain."""
        if not hosts_path or not wrapper_path:
            raise ValueError("Select both the hosts file and irFFB wrapper")
        profile = SteamProfile(
            "iRacing", "266410",
            {"RADV_PERFMODE": "high", "DXVK_ASYNC": "1", "PROTON_LOG": "1",
             "WINEDEBUG": "+timestamp,fixme-all", "LD_PRELOAD": ""},
            (Wrapper("bwrap", ("--dev-bind", "/", "/", "--ro-bind", hosts_path,
                               "/etc/hosts", "--")), Wrapper(wrapper_path)),
        )
        self.load_profile(profile)
        self._dirty = True
        self.isDirtyChanged.emit(True)
        msg = "Template loaded. Add companion commands and review all settings before saving."
        self.status.setText(msg)
        self._status_text = msg
        self.statusMessageChanged.emit(msg)

    # --- QtQuick Properties ---

    @Property(str, constant=True)
    def appVersion(self) -> str:
        return __version__

    @Property(str, constant=True)
    def appVersionTag(self) -> str:
        return f"v{__version__}" if not __version__.startswith("v") else __version__

    @property
    def app_version(self) -> str:
        return __version__

    @Property("QVariantList", notify=profilesListChanged)
    def profilesList(self) -> list[dict[str, Any]]:
        return self._profiles

    @Property(int, notify=currentProfileIndexChanged)
    def currentProfileIndex(self) -> int:
        for idx, p in enumerate(self._profiles):
            if p["id"] == self._current_profile_id:
                return idx
        return 0

    @Property(str, notify=currentProfileChanged)
    def currentProfileId(self) -> str:
        return self._current_profile_id

    @Property(str, notify=currentProfileChanged)
    def currentProfileName(self) -> str:
        return self.name.text()

    @Property(str, notify=currentProfileChanged)
    def currentProfileAppId(self) -> str:
        return self.app_id.text()

    @Property(str, notify=currentProfileChanged)
    def currentProfileSteamExe(self) -> str:
        return self.steam_executable.text()

    @Property(float, notify=currentProfileChanged)
    def currentProfileTimeout(self) -> float:
        try:
            return float(self.request_timeout.text())
        except ValueError:
            return 30.0

    @Property(bool, notify=currentProfileChanged)
    def currentProfileCleanUpOnExit(self) -> bool:
        return self._clean_up_on_exit

    @Property("QVariantList", notify=currentProfileChanged)
    def currentProfileWrappers(self) -> list[dict[str, Any]]:
        try:
            return [{"executable": w.executable, "args": list(w.args)} for w in self._current_profile.wrappers]
        except Exception:
            return []

    @Property("QVariantList", notify=currentProfileChanged)
    def currentProfileBefore(self) -> list[dict[str, Any]]:
        return [self._step_to_dict(s) for s in self._current_profile.before]

    @Property("QVariantList", notify=currentProfileChanged)
    def currentProfileAfter(self) -> list[dict[str, Any]]:
        return [self._step_to_dict(s) for s in self._current_profile.after]

    @Property("QVariantList", notify=currentProfileChanged)
    def currentProfileCompanions(self) -> list[dict[str, Any]]:
        res: list[dict[str, Any]] = []
        for idx, s in enumerate(self._current_profile.before):
            d = self._step_to_dict(s)
            d["stage"] = "before"
            d["stage_label"] = "Pre-launch"
            d["stage_index"] = idx
            d["global_index"] = len(res)
            res.append(d)
        for idx, s in enumerate(self._current_profile.after):
            d = self._step_to_dict(s)
            d["stage"] = "after"
            d["stage_label"] = "Post-launch"
            d["stage_index"] = idx
            d["global_index"] = len(res)
            res.append(d)
        return res

    @Property("QVariantList", notify=steamGamesChanged)
    def steamGamesList(self) -> list[dict[str, Any]]:
        return [g.to_dict() for g in self._steam_games]

    @Property("QVariantList", constant=True)
    def recommendedEnvVars(self) -> list[dict[str, str]]:
        return [
            {"key": "RADV_PERFMODE", "value": "high", "desc": "AMD Radeon Vulkan performance mode (prevents GPU downclocking)"},
            {"key": "DXVK_ASYNC", "value": "1", "desc": "Enable DXVK asynchronous pipeline compilation (reduces stutter)"},
            {"key": "PROTON_ENABLE_WAYLAND", "value": "1", "desc": "Run game on native Wayland instead of XWayland (Wine/Proton Wayland driver)"},
            {"key": "PROTON_LOG", "value": "1", "desc": "Write Proton runtime debug log to ~/steam-<appid>.log"},
            {"key": "WINEDEBUG", "value": "+timestamp,fixme-all", "desc": "Clean Wine log timestamps without fixme spam"},
            {"key": "LD_PRELOAD", "value": "", "desc": "Clear host LD_PRELOAD to avoid Proton library conflicts"},
            {"key": "MANGOHUD", "value": "1", "desc": "Enable MangoHud performance and telemetry overlay"},
            {"key": "PROTON_ENABLE_NVAPI", "value": "1", "desc": "Enable NVIDIA NVAPI (DLSS & Reflex in Proton)"},
            {"key": "WINE_FULLSCREEN_FSR", "value": "1", "desc": "Enable AMD FidelityFX Super Resolution upscaling"},
            {"key": "DXVK_FRAME_RATE", "value": "0", "desc": "Disable DXVK internal frame rate limiter"},
        ]

    def _step_to_dict(self, step: Step) -> dict[str, Any]:
        return {
            "name": step.name,
            "command_executable": step.command.executable,
            "command_args": list(step.command.args),
            "command_cwd": step.command.cwd,
            "readiness_kind": step.readiness.kind,
            "readiness_value": step.readiness.value,
            "readiness_timeout": step.readiness.timeout,
            "required": step.required,
            "stop_on_end": step.stop_on_end,
            "existing_path": step.existing_path,
        }

    @Property("QVariantList", notify=currentProfileChanged)
    def currentProfileEnv(self) -> list[dict[str, Any]]:
        res = []
        for k, v in self._current_profile.environment.items():
            res.append({
                "key": k,
                "value": "" if v is None else v,
                "is_unset": v is None,
            })
        return res

    @Property(str, notify=currentProfileChanged)
    def currentProfileJson(self) -> str:
        try:
            return json.dumps(asdict(self._current_profile), indent=2, ensure_ascii=False)
        except Exception:
            return ""

    @Property(bool, notify=isDirtyChanged)
    def isDirty(self) -> bool:
        return self._dirty

    @Property(str, notify=statusMessageChanged)
    def statusMessage(self) -> str:
        return self._status_text

    @Property(bool, notify=sessionActiveChanged)
    def sessionActive(self) -> bool:
        return self._runner.is_active

    @Property(str, notify=sessionStateChanged)
    def sessionState(self) -> str:
        return self._runner.state

    @Property(str, notify=sessionStateChanged)
    def sessionStateDesc(self) -> str:
        from .session_runner import STATE_DESCRIPTIONS
        return STATE_DESCRIPTIONS.get(self._runner.state, "")

    @Property("QVariantList", notify=sessionStepsChanged)
    def sessionSteps(self) -> list[dict[str, str]]:
        return self._session_steps

    @Property("QStringList", notify=sessionLogsChanged)
    def sessionLogs(self) -> list[str]:
        return self._session_logs

    @Property(str, notify=preflightChanged)
    def preflightStatus(self) -> str:
        return self._preflight_status

    @Property(str, notify=preflightChanged)
    def preflightSummary(self) -> str:
        return self._preflight_report.summary if self._preflight_status != "none" else ""

    @Property("QVariantList", notify=preflightChanged)
    def preflightItems(self) -> list[dict[str, str]]:
        return [item.to_dict() for item in self._preflight_report.items]

    @Property(str, notify=setupPathsChanged)
    def bridgePath(self) -> str:
        return self._bridge_path

    @Property(bool, notify=bridgeInstallationChanged)
    def bridgeInstalled(self) -> bool:
        return self._bridge_is_installed()

    @Property(bool, notify=bridgeInstallationChanged)
    def bridgeInstalling(self) -> bool:
        return self._bridge_installing

    @Property(str, notify=bridgeInstallationChanged)
    def bridgeInstallStatus(self) -> str:
        return self._bridge_install_status

    @Property(str, notify=setupPathsChanged)
    def socketPath(self) -> str:
        return self._socket_path

    @Property(str, notify=setupPathsChanged)
    def steamLaunchOptions(self) -> str:
        try:
            profile = self.profile_from_fields()
            preview = preview_steam_setup(
                profile,
                bridge_path=self._bridge_path,
                socket_path=self._socket_path,
                fallback_path=str(Path(self._socket_path).parent / "fallback.json"),
            )
            return preview.steam_launch_options
        except Exception as exc:
            return f"(Configure bridge & socket to generate: {exc})"

    # --- QtQuick Slots / Actions ---

    @Slot(str)
    def loadProfileById(self, profile_id: str) -> None:
        if self._dirty and profile_id != self._current_profile_id:
            if not self._confirm_discard():
                return
        try:
            prof = self.repo.load_profile(profile_id)
            self._current_profile_id = profile_id
            self.load_profile(prof)
            self._status_text = f"Loaded profile '{prof.name}'"
            self.status.setText(self._status_text)
            self.currentProfileIndexChanged.emit()
        except Exception as exc:
            self._status_text = f"Error loading profile: {exc}"
            self.status.setText(self._status_text)
        self.statusMessageChanged.emit(self._status_text)

    @Slot(result=bool)
    def saveCurrentProfile(self) -> bool:
        return self.save_profile()

    @Slot(str)
    def newProfile(self, name: str) -> None:
        pid, prof = self.repo.create_profile(name or "New Profile")
        self._current_profile_id = pid
        self.load_profile(prof)
        self.refresh_profiles()

    @Slot(str)
    def duplicateCurrentProfile(self, custom_name: str) -> None:
        try:
            pid, prof = self.repo.duplicate_profile(self._current_profile_id, custom_name or None)
            self._current_profile_id = pid
            self.load_profile(prof)
            self.refresh_profiles()
        except Exception as exc:
            self._status_text = f"Error duplicating profile: {exc}"
            self.statusMessageChanged.emit(self._status_text)

    @Slot()
    def deleteCurrentProfile(self) -> None:
        if self.repo.delete_profile(self._current_profile_id):
            self._status_text = "Profile deleted"
            self.refresh_profiles()

    @Slot(str, str, str)
    def applyIracingTemplate(self, hosts_path: str, wrapper_path: str, name: str = "iRacing") -> None:
        try:
            self.apply_iracing_template(hosts_path, wrapper_path)
            if name:
                self.name.setText(name)
        except Exception as exc:
            self._status_text = f"Template error: {exc}"
            self.statusMessageChanged.emit(self._status_text)

    @Slot(str, str, str, float)
    def updateGeneral(self, name: str, app_id: str, steam_exe: str, timeout: float) -> None:
        self.name.setText(name)
        self.app_id.setText(app_id)
        self.steam_executable.setText(steam_exe)
        self.request_timeout.setText(str(timeout))
        try:
            self._current_profile = self.profile_from_fields()
        except Exception:
            pass
        self._mark_dirty()
        self.setupPathsChanged.emit()

    @Slot(bool)
    def updateCleanUpOnExit(self, enabled: bool) -> None:
        self._clean_up_on_exit = enabled
        try:
            self._current_profile = self.profile_from_fields()
        except Exception:
            pass
        self._mark_dirty()
        self.currentProfileChanged.emit()

    @Slot(str, "QVariantMap")
    def addCompanionStep(self, target: str, data: dict[str, Any]) -> None:
        step = self._dict_to_step(data)
        if target == "before":
            new_steps = self._current_profile.before + (step,)
            self._current_profile = SteamProfile(
                self._current_profile.name, self._current_profile.app_id,
                self._current_profile.environment, self._current_profile.wrappers,
                before=new_steps, after=self._current_profile.after,
                steam_executable=self._current_profile.steam_executable,
                request_timeout=self._current_profile.request_timeout,
            )
            self.editors["before"].setPlainText(json.dumps([asdict(s) for s in new_steps], indent=2))
        else:
            new_steps = self._current_profile.after + (step,)
            self._current_profile = SteamProfile(
                self._current_profile.name, self._current_profile.app_id,
                self._current_profile.environment, self._current_profile.wrappers,
                before=self._current_profile.before, after=new_steps,
                steam_executable=self._current_profile.steam_executable,
                request_timeout=self._current_profile.request_timeout,
            )
            self.editors["after"].setPlainText(json.dumps([asdict(s) for s in new_steps], indent=2))
        self._mark_dirty()
        self.currentProfileChanged.emit()

    @Slot(str, int, "QVariantMap")
    def updateCompanionStep(self, target: str, index: int, data: dict[str, Any]) -> None:
        step = self._dict_to_step(data)
        if target == "before":
            steps = list(self._current_profile.before)
            if 0 <= index < len(steps):
                steps[index] = step
                self._current_profile = SteamProfile(
                    self._current_profile.name, self._current_profile.app_id,
                    self._current_profile.environment, self._current_profile.wrappers,
                    before=tuple(steps), after=self._current_profile.after,
                    steam_executable=self._current_profile.steam_executable,
                    request_timeout=self._current_profile.request_timeout,
                )
                self.editors["before"].setPlainText(json.dumps([asdict(s) for s in steps], indent=2))
        else:
            steps = list(self._current_profile.after)
            if 0 <= index < len(steps):
                steps[index] = step
                self._current_profile = SteamProfile(
                    self._current_profile.name, self._current_profile.app_id,
                    self._current_profile.environment, self._current_profile.wrappers,
                    before=self._current_profile.before, after=tuple(steps),
                    steam_executable=self._current_profile.steam_executable,
                    request_timeout=self._current_profile.request_timeout,
                )
                self.editors["after"].setPlainText(json.dumps([asdict(s) for s in steps], indent=2))
        self._mark_dirty()
        self.currentProfileChanged.emit()

    @Slot(str, int)
    def removeCompanionStep(self, target: str, index: int) -> None:
        if target == "before":
            steps = list(self._current_profile.before)
            if 0 <= index < len(steps):
                steps.pop(index)
                self._current_profile = SteamProfile(
                    self._current_profile.name, self._current_profile.app_id,
                    self._current_profile.environment, self._current_profile.wrappers,
                    before=tuple(steps), after=self._current_profile.after,
                    steam_executable=self._current_profile.steam_executable,
                    request_timeout=self._current_profile.request_timeout,
                )
                self.editors["before"].setPlainText(json.dumps([asdict(s) for s in steps], indent=2))
        else:
            steps = list(self._current_profile.after)
            if 0 <= index < len(steps):
                steps.pop(index)
                self._current_profile = SteamProfile(
                    self._current_profile.name, self._current_profile.app_id,
                    self._current_profile.environment, self._current_profile.wrappers,
                    before=self._current_profile.before, after=tuple(steps),
                    steam_executable=self._current_profile.steam_executable,
                    request_timeout=self._current_profile.request_timeout,
                )
                self.editors["after"].setPlainText(json.dumps([asdict(s) for s in steps], indent=2))
        self._mark_dirty()
        self.currentProfileChanged.emit()

    @Slot(str, "QVariantMap")
    def addCompanion(self, stage: str, data: dict[str, Any]) -> None:
        self.addCompanionStep(stage, data)

    @Slot(str, int, str, "QVariantMap")
    def updateCompanion(self, stage: str, index: int, new_stage: str, data: dict[str, Any]) -> None:
        if stage == new_stage:
            self.updateCompanionStep(stage, index, data)
        else:
            self.removeCompanionStep(stage, index)
            self.addCompanionStep(new_stage, data)

    @Slot(str, int)
    def removeCompanion(self, stage: str, index: int) -> None:
        self.removeCompanionStep(stage, index)

    @Slot(str, int, int)
    def moveCompanionStep(self, stage: str, index: int, direction: int) -> None:
        target = index + direction
        if stage == "before":
            steps = list(self._current_profile.before)
            if 0 <= index < len(steps) and 0 <= target < len(steps):
                steps[index], steps[target] = steps[target], steps[index]
                self._current_profile = SteamProfile(
                    self._current_profile.name, self._current_profile.app_id,
                    self._current_profile.environment, self._current_profile.wrappers,
                    before=tuple(steps), after=self._current_profile.after,
                    steam_executable=self._current_profile.steam_executable,
                    request_timeout=self._current_profile.request_timeout,
                )
                self.editors["before"].setPlainText(json.dumps([asdict(s) for s in steps], indent=2))
                self._mark_dirty()
                self.currentProfileChanged.emit()
        elif stage == "after":
            steps = list(self._current_profile.after)
            if 0 <= index < len(steps) and 0 <= target < len(steps):
                steps[index], steps[target] = steps[target], steps[index]
                self._current_profile = SteamProfile(
                    self._current_profile.name, self._current_profile.app_id,
                    self._current_profile.environment, self._current_profile.wrappers,
                    before=self._current_profile.before, after=tuple(steps),
                    steam_executable=self._current_profile.steam_executable,
                    request_timeout=self._current_profile.request_timeout,
                )
                self.editors["after"].setPlainText(json.dumps([asdict(s) for s in steps], indent=2))
                self._mark_dirty()
                self.currentProfileChanged.emit()

    @Slot(int, int)
    def moveCompanionInUnifiedList(self, global_index: int, direction: int) -> None:
        before_list = list(self._current_profile.before)
        after_list = list(self._current_profile.after)
        n_before = len(before_list)
        n_after = len(after_list)
        total = n_before + n_after
        target_global = global_index + direction
        if not (0 <= global_index < total and 0 <= target_global < total):
            return

        if direction < 0:
            if global_index < n_before:
                before_list[global_index], before_list[target_global] = before_list[target_global], before_list[global_index]
            elif global_index == n_before:
                # Top item in after moves to bottom of before
                item = after_list.pop(0)
                before_list.append(item)
            else:
                idx = global_index - n_before
                t_idx = target_global - n_before
                after_list[idx], after_list[t_idx] = after_list[t_idx], after_list[idx]
        else:
            if global_index < n_before - 1:
                before_list[global_index], before_list[target_global] = before_list[target_global], before_list[global_index]
            elif global_index == n_before - 1:
                # Bottom item in before moves to top of after
                item = before_list.pop()
                after_list.insert(0, item)
            else:
                idx = global_index - n_before
                t_idx = target_global - n_before
                after_list[idx], after_list[t_idx] = after_list[t_idx], after_list[idx]

        self._current_profile = SteamProfile(
            self._current_profile.name, self._current_profile.app_id,
            self._current_profile.environment, self._current_profile.wrappers,
            before=tuple(before_list), after=tuple(after_list),
            steam_executable=self._current_profile.steam_executable,
            request_timeout=self._current_profile.request_timeout,
        )
        self.editors["before"].setPlainText(json.dumps([asdict(s) for s in before_list], indent=2))
        self.editors["after"].setPlainText(json.dumps([asdict(s) for s in after_list], indent=2))
        self._mark_dirty()
        self.currentProfileChanged.emit()

    @Slot(str, int)
    def toggleCompanionStage(self, stage: str, index: int) -> None:
        before_list = list(self._current_profile.before)
        after_list = list(self._current_profile.after)
        if stage == "before" and 0 <= index < len(before_list):
            item = before_list.pop(index)
            after_list.append(item)
        elif stage == "after" and 0 <= index < len(after_list):
            item = after_list.pop(index)
            before_list.append(item)
        else:
            return

        self._current_profile = SteamProfile(
            self._current_profile.name, self._current_profile.app_id,
            self._current_profile.environment, self._current_profile.wrappers,
            before=tuple(before_list), after=tuple(after_list),
            steam_executable=self._current_profile.steam_executable,
            request_timeout=self._current_profile.request_timeout,
        )
        self.editors["before"].setPlainText(json.dumps([asdict(s) for s in before_list], indent=2))
        self.editors["after"].setPlainText(json.dumps([asdict(s) for s in after_list], indent=2))
        self._mark_dirty()
        self.currentProfileChanged.emit()

    @Slot(str, result="QVariantMap")
    def parseDesktopFile(self, path: str) -> dict[str, Any]:
        return parse_desktop_entry(path)

    @Slot(result="QVariantList")
    def getKnownApplications(self) -> list[dict[str, Any]]:
        return discover_desktop_entries()

    @Slot(str, result="QVariantList")
    def getKnownApplicationsFromDir(self, directory: str) -> list[dict[str, Any]]:
        return discover_desktop_entries(directory or None)

    @Slot(str, result=str)
    def deriveCompanionName(self, executable: str) -> str:
        text = (executable or "").strip()
        if not text:
            return ""
        if text.endswith(".desktop"):
            parsed = parse_desktop_entry(text)
            if parsed.get("name"):
                return parsed["name"]
            return Path(text).stem
        parts = text.split()
        if parts and parts[0] == "flatpak" and len(parts) >= 3 and parts[1] == "run":
            app_id = parts[2]
            return app_id.split(".")[-1]
        raw = parts[0] if parts else text
        stem = Path(raw).name
        if stem.lower().endswith(".appimage"):
            from .appimage_manager import suggest_appimage_name
            return suggest_appimage_name(stem)
        for ext in (".exe", ".bin", ".sh"):
            if stem.endswith(ext):
                return stem[:-len(ext)]
        return stem

    def _dict_to_step(self, data: dict[str, Any]) -> Step:
        cmd = Command(
            executable=data.get("command_executable", ""),
            args=tuple(data.get("command_args", [])),
            cwd=data.get("command_cwd") or None,
        )
        readiness = Readiness(
            kind=data.get("readiness_kind", "started"),
            value=data.get("readiness_value"),
            timeout=float(data.get("readiness_timeout", 30.0)),
        )
        return Step(
            name=data.get("name", "Companion"),
            command=cmd,
            readiness=readiness,
            required=bool(data.get("required", True)),
            stop_on_end=bool(data.get("stop_on_end", False)),
            existing_path=data.get("existing_path") or None,
        )

    @Slot("QVariantMap")
    def addWrapper(self, data: dict[str, Any]) -> None:
        wrapper = Wrapper(executable=data.get("executable", ""), args=tuple(data.get("args", [])))
        wrappers = self._current_profile.wrappers + (wrapper,)
        self._current_profile = SteamProfile(
            self._current_profile.name, self._current_profile.app_id,
            self._current_profile.environment, wrappers=wrappers,
            before=self._current_profile.before, after=self._current_profile.after,
            steam_executable=self._current_profile.steam_executable,
            request_timeout=self._current_profile.request_timeout,
        )
        self.editors["wrappers"].setPlainText(json.dumps([[w.executable, *w.args] for w in wrappers], indent=2))
        self._mark_dirty()
        self.currentProfileChanged.emit()
        self.setupPathsChanged.emit()

    @Slot(int, "QVariantMap")
    def updateWrapper(self, index: int, data: dict[str, Any]) -> None:
        wrappers = list(self._current_profile.wrappers)
        if 0 <= index < len(wrappers):
            wrappers[index] = Wrapper(executable=data.get("executable", ""), args=tuple(data.get("args", [])))
            self._current_profile = SteamProfile(
                self._current_profile.name, self._current_profile.app_id,
                self._current_profile.environment, wrappers=tuple(wrappers),
                before=self._current_profile.before, after=self._current_profile.after,
                steam_executable=self._current_profile.steam_executable,
                request_timeout=self._current_profile.request_timeout,
            )
            self.editors["wrappers"].setPlainText(json.dumps([[w.executable, *w.args] for w in wrappers], indent=2))
            self._mark_dirty()
            self.currentProfileChanged.emit()
            self.setupPathsChanged.emit()

    @Slot(int)
    def removeWrapper(self, index: int) -> None:
        wrappers = list(self._current_profile.wrappers)
        if 0 <= index < len(wrappers):
            wrappers.pop(index)
            self._current_profile = SteamProfile(
                self._current_profile.name, self._current_profile.app_id,
                self._current_profile.environment, wrappers=tuple(wrappers),
                before=self._current_profile.before, after=self._current_profile.after,
                steam_executable=self._current_profile.steam_executable,
                request_timeout=self._current_profile.request_timeout,
            )
            self.editors["wrappers"].setPlainText(json.dumps([[w.executable, *w.args] for w in wrappers], indent=2))
            self._mark_dirty()
            self.currentProfileChanged.emit()
            self.setupPathsChanged.emit()

    @Slot(int, int)
    def moveWrapperStep(self, index: int, direction: int) -> None:
        wrappers = list(self._current_profile.wrappers)
        target = index + direction
        if 0 <= index < len(wrappers) and 0 <= target < len(wrappers):
            wrappers[index], wrappers[target] = wrappers[target], wrappers[index]
            self._current_profile = SteamProfile(
                self._current_profile.name, self._current_profile.app_id,
                self._current_profile.environment, wrappers=tuple(wrappers),
                before=self._current_profile.before, after=self._current_profile.after,
                steam_executable=self._current_profile.steam_executable,
                request_timeout=self._current_profile.request_timeout,
            )
            self.editors["wrappers"].setPlainText(json.dumps([[w.executable, *w.args] for w in wrappers], indent=2))
            self._mark_dirty()
            self.currentProfileChanged.emit()
            self.setupPathsChanged.emit()

    @Slot(str, str)
    def addEnvVar(self, key: str, value: str) -> None:
        env = dict(self._current_profile.environment)
        env[key] = value
        self._current_profile = SteamProfile(
            self._current_profile.name, self._current_profile.app_id,
            environment=env, wrappers=self._current_profile.wrappers,
            before=self._current_profile.before, after=self._current_profile.after,
            steam_executable=self._current_profile.steam_executable,
            request_timeout=self._current_profile.request_timeout,
        )
        self.editors["environment"].setPlainText(json.dumps(env, indent=2))
        self._mark_dirty()
        self.currentProfileChanged.emit()

    @Slot(str, str)
    def applyEnvPreset(self, key: str, value: str) -> None:
        self.addEnvVar(key, value)

    @Slot(int, str)
    def updateEnvKey(self, index: int, new_key: str) -> None:
        items = list(self._current_profile.environment.items())
        if 0 <= index < len(items) and new_key:
            old_key, val = items[index]
            new_env = {}
            for i, (k, v) in enumerate(items):
                new_env[new_key if i == index else k] = v
            self._current_profile = SteamProfile(
                self._current_profile.name, self._current_profile.app_id,
                environment=new_env, wrappers=self._current_profile.wrappers,
                before=self._current_profile.before, after=self._current_profile.after,
                steam_executable=self._current_profile.steam_executable,
                request_timeout=self._current_profile.request_timeout,
            )
            self.editors["environment"].setPlainText(json.dumps(new_env, indent=2))
            self._mark_dirty()
            self.currentProfileChanged.emit()

    @Slot(int, str, bool)
    def updateEnvValue(self, index: int, val: str, is_unset: bool) -> None:
        items = list(self._current_profile.environment.items())
        if 0 <= index < len(items):
            key, _ = items[index]
            new_env = dict(self._current_profile.environment)
            new_env[key] = None if is_unset else val
            self._current_profile = SteamProfile(
                self._current_profile.name, self._current_profile.app_id,
                environment=new_env, wrappers=self._current_profile.wrappers,
                before=self._current_profile.before, after=self._current_profile.after,
                steam_executable=self._current_profile.steam_executable,
                request_timeout=self._current_profile.request_timeout,
            )
            self.editors["environment"].setPlainText(json.dumps(new_env, indent=2))
            self._mark_dirty()
            self.currentProfileChanged.emit()

    @Slot(int)
    def removeEnvVar(self, index: int) -> None:
        items = list(self._current_profile.environment.items())
        if 0 <= index < len(items):
            key, _ = items[index]
            new_env = dict(self._current_profile.environment)
            new_env.pop(key, None)
            self._current_profile = SteamProfile(
                self._current_profile.name, self._current_profile.app_id,
                environment=new_env, wrappers=self._current_profile.wrappers,
                before=self._current_profile.before, after=self._current_profile.after,
                steam_executable=self._current_profile.steam_executable,
                request_timeout=self._current_profile.request_timeout,
            )
            self.editors["environment"].setPlainText(json.dumps(new_env, indent=2))
            self._mark_dirty()
            self.currentProfileChanged.emit()

    @Slot(str, result=bool)
    def setProfileJson(self, json_str: str) -> bool:
        try:
            data = json.loads(json_str)
            prof = _read_steam_profile(data)
            self.load_profile(prof)
            self._mark_dirty()
            self._status_text = "JSON applied successfully"
            self.statusMessageChanged.emit(self._status_text)
            return True
        except Exception as exc:
            self._status_text = f"Invalid JSON: {exc}"
            self.statusMessageChanged.emit(self._status_text)
            return False

    @Slot()
    def refreshSteamGames(self) -> None:
        try:
            self._steam_games = discover_steam_games()
        except Exception:
            self._steam_games = []
        self.steamGamesChanged.emit()

    @Slot("QVariantMap", result=str)
    def createProfileFromWizard(self, data: dict[str, Any]) -> str:
        name = str(data.get("name") or "New Profile").strip()
        app_id = str(data.get("app_id") or "").strip()
        steam_exe = str(data.get("steam_executable") or "").strip() or "steam"
        try:
            timeout = float(data.get("request_timeout") or 30.0)
        except (ValueError, TypeError):
            timeout = 30.0

        # Environment
        env: dict[str, str | None] = {}
        raw_env = data.get("environment")
        if isinstance(raw_env, list):
            for item in raw_env:
                k = str(item.get("key", "")).strip()
                if not k:
                    continue
                if item.get("is_unset", False):
                    env[k] = None
                else:
                    env[k] = str(item.get("value", ""))
        elif isinstance(raw_env, dict):
            env = raw_env

        # Wrappers
        wrappers: list[Wrapper] = []
        for w in data.get("wrappers", []):
            exe = str(w.get("executable", "")).strip()
            if exe:
                args = tuple(w.get("args") or [])
                wrappers.append(Wrapper(executable=exe, args=args))

        # Before steps
        before: list[Step] = []
        for s in data.get("before", []):
            before.append(self._dict_to_step(s))

        # After steps
        after: list[Step] = []
        for s in data.get("after", []):
            after.append(self._dict_to_step(s))

        profile = SteamProfile(
            name=name,
            app_id=app_id,
            environment=env,
            wrappers=tuple(wrappers),
            before=tuple(before),
            after=tuple(after),
            steam_executable=steam_exe,
            request_timeout=timeout,
        )

        pid, _ = self.repo.create_profile(name)
        self.repo.save_profile(profile, profile_id=pid)
        self._current_profile_id = pid
        self.load_profile(profile)
        self.refresh_profiles()
        msg = f"Profile '{profile.name}' created successfully from Wizard."
        self._status_text = msg
        self.status.setText(msg)
        self.statusMessageChanged.emit(msg)
        return pid

    @Slot()
    def runPreflight(self) -> None:
        try:
            profile = self.profile_from_fields()
            self._preflight_report = run_preflight(
                profile,
                socket_path=self._socket_path,
                bridge_path=self._bridge_path,
            )
            self._preflight_status = self._preflight_report.status
            self.preflightChanged.emit()
        except Exception as exc:
            self._status_text = f"Preflight error: {exc}"
            self.statusMessageChanged.emit(self._status_text)

    # --- Session Controls ---

    @Slot()
    def launchSession(self) -> None:
        if self._runner.is_active:
            return
        if self._appimage_task is not None:
            self._status_text = "Wait for the AppImage operation to finish before launching."
            self.statusMessageChanged.emit(self._status_text)
            return

        try:
            profile = self.profile_from_fields()
        except Exception as exc:
            self._status_text = f"Cannot launch invalid profile: {exc}"
            self.statusMessageChanged.emit(self._status_text)
            return

        # Preflight check before launch
        report = run_preflight(profile, socket_path=self._socket_path, bridge_path=self._bridge_path)
        if report.has_errors:
            self._preflight_report = report
            self._preflight_status = report.status
            self.preflightChanged.emit()
            self._status_text = f"Launch aborted: {report.summary}"
            self.statusMessageChanged.emit(self._status_text)
            return

        # Initialize steps for progress view
        self._session_steps = []
        for step in profile.before:
            self._session_steps.append({"name": step.name, "status": "pending", "detail": "Waiting..."})
        self._session_steps.append({"name": "Steam Bridge Handoff", "status": "pending", "detail": "Awaiting bridge connection..."})
        for step in profile.after:
            self._session_steps.append({"name": step.name, "status": "pending", "detail": "Waiting for game start..."})

        self._write_fallback_json(profile)
        self.sessionStepsChanged.emit()
        self.sessionActiveChanged.emit(True)

        try:
            self._runner.launch(profile, socket_path=self._socket_path, auto_cleanup=profile.clean_up_on_exit)
        except Exception as exc:
            self._status_text = f"Launch failed: {exc}"
            self.statusMessageChanged.emit(self._status_text)

    @Slot()
    def cancelSession(self) -> None:
        self._runner.cancel()

    @Slot()
    def endSession(self) -> None:
        self._runner.end_session()

    @Slot()
    def clearLogs(self) -> None:
        self._session_logs = []
        self.sessionLogsChanged.emit()

    def _on_session_state_changed(self, state: str, desc: str) -> None:
        self.sessionStateChanged.emit(state, desc)
        # Mark Steam step as acknowledged when reached
        if state in ("acknowledged", "awaiting_end_confirmation"):
            for step in self._session_steps:
                if step["name"] == "Steam Bridge Handoff":
                    step["status"] = "success"
                    step["detail"] = "Bridge accepted request"
            self.sessionStepsChanged.emit()

    def _on_session_step_updated(self, name: str, status: str, detail: str) -> None:
        found = False
        for step in self._session_steps:
            if step["name"] == name:
                step["status"] = status
                step["detail"] = detail
                found = True
                break
        if not found:
            self._session_steps.append({"name": name, "status": status, "detail": detail})
        self.sessionStepsChanged.emit()

    def _on_session_diagnostic_logged(self, msg: str) -> None:
        self._session_logs.append(msg)
        self.sessionLogsChanged.emit()

    def _on_session_finished(self, outcome: str) -> None:
        self.sessionActiveChanged.emit(False)
        self._status_text = f"Session finished: {outcome}"
        self.statusMessageChanged.emit(self._status_text)

    # --- Setup Tools ---

    @Slot(str)
    def setBridgePath(self, path: str) -> None:
        self._bridge_path = path
        self.setupPathsChanged.emit()
        self.bridgeInstallationChanged.emit()

    @Slot(str)
    def setSocketPath(self, path: str) -> None:
        self._socket_path = path
        self.setupPathsChanged.emit()

    @Slot()
    def resetSocketPath(self) -> None:
        self._socket_path = str(default_socket_path())
        self.setupPathsChanged.emit()

    @Slot(result=str)
    def detectBridge(self) -> str:
        found = self._find_default_bridge()
        if Path(found).is_file() and os.access(found, os.X_OK):
            self._bridge_path = found
            self.setupPathsChanged.emit()
            self.bridgeInstallationChanged.emit()
            return found
        return ""

    @Slot()
    def installBridge(self) -> None:
        if self._bridge_installing:
            return
        self._bridge_installing = True
        self._bridge_install_status = "Installing the Steam bridge..."
        self.bridgeInstallationChanged.emit()

        default_bridge = Path(self._find_default_bridge())
        bundle_path = self._find_bundled_bridge()
        source_path = None if bundle_path is not None else self._source_checkout()
        task = _BridgeInstallTask(default_bridge.parent, bundle_path, source_path)
        task.signals.finished.connect(self._on_bridge_install_finished)
        self._bridge_install_task = task
        QThreadPool.globalInstance().start(task)

    @Slot(bool, str)
    def _on_bridge_install_finished(self, success: bool, detail: str) -> None:
        self._bridge_installing = False
        self._bridge_install_task = None
        if success:
            self._bridge_path = detail
            self._bridge_install_status = f"Bridge installed at {detail}"
            self.setupPathsChanged.emit()
        else:
            self._bridge_install_status = f"Bridge installation failed: {detail}"
        self.bridgeInstallationChanged.emit()

    @Slot(str)
    def copyToClipboard(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)

    @Slot(str, result="QVariantList")
    def splitArguments(self, text: str) -> list[str]:
        if not text or not text.strip():
            return []
        try:
            return shlex.split(text.strip())
        except ValueError:
            try:
                return shlex.split(text.strip() + '"')
            except ValueError:
                return text.strip().split()

    @Slot("QVariantList", result=str)
    def joinArguments(self, args: Any) -> str:
        if not args:
            return ""
        if isinstance(args, str):
            return args
        cleaned: list[str] = []
        for a in args:
            if a is not None:
                cleaned.append(str(a))
        return shlex.join(cleaned)

    @staticmethod
    def _appimage_config(data):
        from .appimage_manager import GithubUpdateConfig
        repo = str(data.get("repo", "")).strip()
        pattern = str(data.get("pattern", "")).strip()
        if not repo:
            return None
        if not pattern:
            raise ValueError("Enter an asset pattern for the GitHub repository.")
        return GithubUpdateConfig(repo, pattern, bool(data.get("prerelease", False)),
                                  str(data.get("release", "latest")).strip() or "latest")

    @Slot(str, result="QVariantMap")
    def inspectManagedAppImage(self, path):
        from .appimage_manager import (
            inspect_appimage, is_managed_appimage, load_github_config, suggest_appimage_name,
        )
        try:
            info = inspect_appimage(Path(path))
            managed = is_managed_appimage(Path(path))
            config = load_github_config(Path(path)) if managed else info.embedded_github
            name = suggest_appimage_name(Path(path).name)
            result = {"managed": managed, "name": name}
            if config:
                result.update(repo=config.repository, pattern=config.asset_pattern,
                              prerelease=config.allow_prereleases, release=config.release)
            elif not managed:
                filename = Path(path).name
                suggested = re.sub(r"(?i)(?<=-)(?:v?\d+(?:\.\d+)+(?:[.-]?(?:alpha|beta|rc)\d*)?)(?=[-_.])", "*", filename, count=1)
                if suggested != filename:
                    result["pattern"] = suggested
            return result
        except Exception as exc:
            return {"error": str(exc), "managed": False}

    @Slot(str, str, "QVariantMap", result=bool)
    def importManagedAppImage(self, path, name, data):
        from .appimage_manager import install_managed_appimage, save_github_config
        try:
            config = self._appimage_config(data)
            def do_import():
                target = install_managed_appimage(Path(path), name)
                if config:
                    try:
                        save_github_config(target, config)
                    except Exception as exc:
                        return (target, str(exc))
                return (target, "")
            return self._start_appimage_task(path, "import", do_import)
        except Exception as exc:
            self.managedAppImageFinished.emit(path, "import", False, str(exc), False)
            return False

    @Slot(str, result=bool)
    def adoptAppImage(self, path):
        """Copy a selected AppImage to a managed stable path and enable updates.

        The update source comes from the update information embedded in the
        AppImage. Nothing happens for files that are already managed or that are
        not AppImages. The result arrives as ``appImageAdopted``.
        """
        from .appimage_manager import (
            inspect_appimage, install_managed_appimage, is_managed_appimage, save_github_config,
            suggest_appimage_name,
        )
        source = Path(path).expanduser()
        if source.suffix.lower() != ".appimage" or not source.is_file():
            return False
        try:
            if is_managed_appimage(source):
                return False
        except Exception:
            pass

        def do_adopt():
            inspection = inspect_appimage(source)
            target = install_managed_appimage(source, suggest_appimage_name(source.name))
            config = inspection.embedded_github
            if config is not None:
                save_github_config(target, config)
            return (target, config is not None)

        started = self._start_appimage_task(str(source), "adopt", do_adopt)
        if not started:
            self.appImageAdopted.emit(
                str(source), "", False,
                "Wait for the running session or AppImage operation to finish before "
                "importing this AppImage.", False,
            )
        return started

    @Slot(str, "QVariantMap", result=bool)
    def saveManagedAppImageSource(self, path, data):
        from .appimage_manager import save_github_config
        try:
            config = self._appimage_config(data)
            self._appimage_candidate = None
            return self._start_appimage_task(path, "save", lambda: save_github_config(Path(path), config))
        except Exception as exc:
            self.managedAppImageFinished.emit(path, "save", False, str(exc), False)
            return False

    def _start_appimage_task(self, path, kind, operation):
        if self._appimage_task is not None or self._runner.is_active:
            return False
        task = _AppImageTask(operation)
        self._appimage_task = task
        self._appimage_task_path = path
        self._appimage_task_kind = kind
        task.signals.finished.connect(self._appimage_task_finished)
        QThreadPool.globalInstance().start(task)
        return True

    @Slot(str, "QVariantMap", result=bool)
    def checkManagedAppImage(self, path, data):
        from .appimage_manager import check_github_update, load_github_config
        try:
            config = self._appimage_config(data)
            if config is None or config != load_github_config(Path(path)):
                raise ValueError("Save a GitHub repository and asset pattern before checking.")
            self._appimage_candidate = None
            return self._start_appimage_task(path, "check", lambda: check_github_update(Path(path), config))
        except Exception as exc:
            self.managedAppImageFinished.emit(path, "check", False, str(exc), False)
            return False

    @Slot(str, result=bool)
    def updateManagedAppImage(self, path):
        from .appimage_manager import update_managed_appimage
        if not self._appimage_candidate or self._appimage_candidate[0] != path:
            return False
        candidate = self._appimage_candidate[1]
        return self._start_appimage_task(path, "update", lambda: update_managed_appimage(Path(path), candidate))

    @Slot(object, str)
    def _appimage_task_finished(self, result, error):
        path, kind = self._appimage_task_path, self._appimage_task_kind
        self._appimage_task = None
        available = False
        if kind == "adopt":
            source = path
            if error:
                if "already exists" in error:
                    error += " Use Manage AppImage to select the existing managed copy."
                self.appImageAdopted.emit(source, "", False, error, False)
                return
            target, has_source = result
            if has_source:
                message = "Imported to a managed path. Updates from GitHub are configured."
            else:
                message = ("Imported to a managed path. No GitHub update source is embedded in "
                           "this AppImage; add one or leave it blank.")
            self.appImageAdopted.emit(source, str(target), True, message, not has_source)
            return
        if error:
            message = error
        elif kind == "import":
            path, source_error = str(result[0]), result[1]
            message = "Imported. Save the profile to use this path."
            if source_error:
                message += f" Update source was not saved: {source_error}"
        elif kind == "save":
            message = "Update source saved."
        elif kind == "check":
            if result is None or result.installed_match is True:
                message = "The installed AppImage matches the available release."
            else:
                self._appimage_candidate = (path, result)
                available = True
                match = "Installed version could not be determined. " if result.installed_match is None else ""
                message = f"{match}Available: {result.tag_name} — {result.asset_name} ({result.size} bytes)."
        elif kind == "rollback":
            self._appimage_candidate = None
            message = "Previous AppImage restored."
        else:
            self._appimage_candidate = None
            message = "Update installed. The previous version can be restored."
        self.managedAppImageFinished.emit(path, kind, not bool(error), message, available)

    @Slot(str, result=bool)
    def rollbackManagedAppImage(self, path):
        from .appimage_manager import rollback_managed_appimage
        return self._start_appimage_task(path, "rollback", lambda: rollback_managed_appimage(Path(path)))

    @Slot(str, str, result=str)
    def browseFile(self, title: str, filter_str: str) -> str:
        # Check for KDE session and kdialog first for full-featured native KDE file picker
        if shutil.which("kdialog") and ("KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "") or os.environ.get("KDE_SESSION_VERSION")):
            try:
                cmd = ["kdialog", "--title", title, "--getopenfilename", str(Path.home())]
                kde_filter = _qt_to_kdialog_filter(filter_str)
                if kde_filter:
                    cmd.append(kde_filter)
                try:
                    win_id = int(self.winId())
                    if win_id:
                        cmd.extend(["--attach", str(win_id)])
                except Exception:
                    pass
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if proc.returncode == 0 and proc.stdout.strip():
                    return proc.stdout.strip()
                if proc.returncode != 0:
                    return ""
            except Exception:
                pass

        if shutil.which("zenity") and ("GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "")):
            try:
                cmd = ["zenity", "--file-selection", "--title", title]
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if proc.returncode == 0 and proc.stdout.strip():
                    return proc.stdout.strip()
                if proc.returncode != 0:
                    return ""
            except Exception:
                pass

        path, _ = QFileDialog.getOpenFileName(self, title, "", filter_str)
        return path or ""

    @Slot(str, result=str)
    def browseDirectory(self, title: str) -> str:
        if shutil.which("kdialog") and ("KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "") or os.environ.get("KDE_SESSION_VERSION")):
            try:
                cmd = ["kdialog", "--title", title, "--getexistingdirectory", str(Path.home())]
                try:
                    win_id = int(self.winId())
                    if win_id:
                        cmd.extend(["--attach", str(win_id)])
                except Exception:
                    pass
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if proc.returncode == 0 and proc.stdout.strip():
                    return proc.stdout.strip()
                if proc.returncode != 0:
                    return ""
            except Exception:
                pass

        if shutil.which("zenity") and ("GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "")):
            try:
                cmd = ["zenity", "--file-selection", "--directory", "--title", title]
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if proc.returncode == 0 and proc.stdout.strip():
                    return proc.stdout.strip()
                if proc.returncode != 0:
                    return ""
            except Exception:
                pass

        path = QFileDialog.getExistingDirectory(self, title)
        return path or ""

    @Slot(str, str, result=str)
    def generateReviewBundle(self, directory: str, original_options: str) -> str:
        try:
            profile = self.profile_from_fields()
            preview = prepare_steam_setup(
                profile,
                bridge_path=self._bridge_path,
                socket_path=self._socket_path,
                directory=directory,
                original_options=original_options.encode("utf-8"),
            )
            msg = f"Review bundle created at {directory}"
            self._status_text = msg
            self.statusMessageChanged.emit(msg)
            return msg
        except Exception as exc:
            msg = f"Failed to create review bundle: {exc}"
            self._status_text = msg
            self.statusMessageChanged.emit(msg)
            return msg

    def _confirm_discard(self) -> bool:
        if not self._dirty:
            return True
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return True
        dlg = ConfirmDiscardDialog(self, self._current_profile.name or self._current_profile_id)
        code = dlg.exec()
        if code == 1:
            return self.save_profile()
        elif code == 2:
            return True
        return False

    def closeEvent(self, event):
        if self._bridge_installing:
            self._bridge_install_status = "Bridge installation is still running. Close the window when it finishes."
            self.bridgeInstallationChanged.emit()
            event.ignore()
            return
        if self._runner.is_active:
            if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
                dlg = ActiveSessionCloseDialog(self)
                if dlg.exec() != QDialog.DialogCode.Accepted:
                    event.ignore()
                    return
            self._runner.end_session()
            self._runner.wait_until_finished(timeout=10.0)

        if self._confirm_discard():
            event.accept()
        else:
            event.ignore()


def main():
    os.environ.setdefault("QT_USE_PORTAL", "1")
    QQuickStyle.setStyle("Basic")
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("tuxgrid")
    app.setApplicationDisplayName("TuxGrid Sim Launcher")
    app.setDesktopFileName("tuxgrid")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
