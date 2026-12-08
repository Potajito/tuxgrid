"""Preserve host library and Qt paths for applications launched by the GUI."""
import os
import sys

original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
if original is None:
    os.environ.pop("LD_LIBRARY_PATH", None)
else:
    os.environ["LD_LIBRARY_PATH"] = original

# PyInstaller's Qt hook runs next and replaces these paths. Save their original
# values, including the distinction between an empty value and an unset one.
sys._tuxgrid_qt_environment = {
    key: os.environ.get(key) for key in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH")
}
