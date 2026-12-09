"""Automated verification of UI style guide rules and visual consistency.

Enforces rules codified in docs/ui-style-guide.md:
1. Strict zero emojis in QML and Python UI files.
2. Mandatory use of custom Sim* controls (SimButton, SimComboBox, SimTabBar, SimTabButton).
3. Dialog contentItem framing rules (no anchors.fill: parent on Dialog contentItems).
4. No bare QMessageBox calls in application UI (custom styled dialogs only).
5. Branding and official vector icon synchronization.
6. Minimum window geometry and Basic QQuickStyle enforcement.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication
from PySide6.QtQuickControls2 import QQuickStyle

from tuxgrid.profile_repo import SteamProfileRepository
from tuxgrid.ui import MainWindow


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])

QML_DIR = Path(__file__).resolve().parent.parent / "src" / "tuxgrid" / "qml"
SRC_DIR = Path(__file__).resolve().parent.parent / "src" / "tuxgrid"
APPIMAGE_DIR = Path(__file__).resolve().parent.parent / "packaging" / "appimage"

# Comprehensive Unicode regex covering emojis, pictographs, transport, and emoticons
EMOJI_PATTERN = re.compile(
    r"[\U0001F300-\U0001FAFF"  # Miscellaneous Symbols and Pictographs, Supplemental Symbols
    r"\U00002700-\U000027BF"  # Dingbats
    r"\U0001F600-\U0001F64F"  # Emoticons
    r"\U0001F680-\U0001F6FF]"  # Transport and Map Symbols
)

# Standard unstyled controls that should not be directly instantiated in views/dialogs
RAW_CONTROL_PATTERNS = [
    (re.compile(r"(^|[^a-zA-Z0-9])Button\s*\{"), "SimButton"),
    (re.compile(r"(^|[^a-zA-Z0-9])ComboBox\s*\{"), "SimComboBox"),
    (re.compile(r"(^|[^a-zA-Z0-9])TabBar\s*\{"), "SimTabBar"),
    (re.compile(r"(^|[^a-zA-Z0-9])TabButton\s*\{"), "SimTabButton"),
]

# Definition files that are allowed to wrap standard controls
COMPONENT_DEF_FILES = {
    "SimButton.qml",
    "SimComboBox.qml",
    "SimTabBar.qml",
    "SimTabButton.qml",
}


def test_style_guide_no_emojis_in_qml_or_ui_files():
    """Verify zero emojis exist anywhere in QML or Python UI files."""
    violations: list[str] = []

    files_to_check = list(QML_DIR.glob("*.qml")) + list(SRC_DIR.rglob("*.py"))
    for file_path in files_to_check:
        content = file_path.read_text(encoding="utf-8", errors="ignore")
        for line_no, line in enumerate(content.splitlines(), start=1):
            matches = EMOJI_PATTERN.findall(line)
            if matches:
                violations.append(
                    f"{file_path.name}:{line_no} contains emoji(s) {matches}: {line.strip()}"
                )

    assert not violations, f"Emoji violations found:\n" + "\n".join(violations)


def test_style_guide_custom_components_enforced():
    """Verify that views and dialogs use Sim* components rather than bare standard controls."""
    violations: list[str] = []

    for qml_path in QML_DIR.glob("*.qml"):
        if qml_path.name in COMPONENT_DEF_FILES:
            continue

        content = qml_path.read_text(encoding="utf-8")
        for line_no, line in enumerate(content.splitlines(), start=1):
            # Skip comments
            trimmed = line.strip()
            if trimmed.startswith("//") or trimmed.startswith("/*"):
                continue

            for pattern, replacement in RAW_CONTROL_PATTERNS:
                if pattern.search(line):
                    violations.append(
                        f"{qml_path.name}:{line_no} uses raw control instead of {replacement}: {line.strip()}"
                    )

    assert not violations, f"Raw control violations found:\n" + "\n".join(violations)


def test_style_guide_dialog_framing_rules():
    """Verify dialogs with custom headers/footers avoid anchors.fill: parent on contentItem."""
    violations: list[str] = []

    for qml_path in QML_DIR.glob("*Dialog.qml"):
        content = qml_path.read_text(encoding="utf-8")
        # Check if dialog has header or footer
        has_custom_chrome = "header:" in content or "footer:" in content

        if has_custom_chrome:
            # contentItem must not have anchors.fill: parent
            if re.search(r"contentItem\s*:[^\{]*\{[^}]*anchors\.fill\s*:\s*parent", content):
                violations.append(
                    f"{qml_path.name}: Dialog contentItem uses anchors.fill: parent, which clips behind header/footer"
                )

    assert not violations, f"Dialog framing violations found:\n" + "\n".join(violations)


def test_style_guide_no_unrendered_qmessagebox():
    """Verify ui.py uses custom styled QDialogs instead of unstyled QMessageBox."""
    ui_py = SRC_DIR / "ui.py"
    content = ui_py.read_text(encoding="utf-8")

    assert "from PySide6.QtWidgets import QMessageBox" not in content
    assert "QMessageBox." not in content


def test_style_guide_official_icon_synchronized():
    """Verify official vector icon is synchronized between QML and packaging."""
    qml_icon = QML_DIR / "tuxgrid.svg"
    appimage_icon = APPIMAGE_DIR / "tuxgrid.svg"

    assert qml_icon.is_file(), f"Missing {qml_icon}"
    assert appimage_icon.is_file(), f"Missing {appimage_icon}"

    assert qml_icon.read_bytes() == appimage_icon.read_bytes(), (
        "Icons in src/tuxgrid/qml/ and packaging/appimage/ must be byte-for-byte identical"
    )


def test_style_guide_runtime_styling_and_geometry(tmp_path, qt_app):
    """Verify runtime QQuickStyle is 'Basic', minimum window size is maintained, and dialogs load cleanly."""
    repo = SteamProfileRepository(profiles_dir=tmp_path / "profiles")
    window = MainWindow(store=repo.legacy_store, repo=repo)

    assert QQuickStyle.name() == "Basic"

    # Verify minimum bounds
    window.resize(850, 680)
    qt_app.processEvents()
    assert window.width() >= 850
    assert window.height() >= 680
    assert not window.windowIcon().isNull()
    assert not window.widget.errors()

    # Open wizard and verify offscreen instantiation without QML warnings
    window.widget.engine().evaluate("configWizardDialog.openWizard()")
    qt_app.processEvents()
    assert not window.widget.errors()

    window.close()
