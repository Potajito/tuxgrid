from __future__ import annotations

from pathlib import Path

from tuxgrid.trading_paints.irsdk import irsdk_data, irsdk_mmap, irsdk_yaml


def test_vendored_irsdk_license_and_constants():
    irsdk_dir = Path(irsdk_data.__file__).parent
    license_file = irsdk_dir / "License.txt"
    assert license_file.is_file()
    assert "MIT License" in license_file.read_text(encoding="utf-8")
    assert irsdk_data.MEMMAP_FILE_SIZE == 1164 * 1024
    assert irsdk_data.DEFAULT_MIRROR_NAME == "irsdk_mirror"
    assert hasattr(irsdk_mmap, "MMapControl")


def test_vendored_yaml_parses_cp1252_spaces_and_leading_zero_car_numbers():
    raw_yaml = (
        "---\n"
        "WeekendInfo:\n"
        " Encoding: ISO_8859_1\n"
        " TrackName: brandshatch grandprix\n"
        " SessionID: 0\n"
        " SubSessionID: 0\n"
        " TeamRacing: 0\n"
        "DriverInfo:\n"
        " DriverCarIdx: 0\n"
        " DriverUserID: 540207\n"
        " Drivers:\n"
        " - CarIdx: 0\n"
        "   UserName: Pablo López Cardona\n"
        "   UserID: 540207\n"
        "   TeamID: 0\n"
        '   CarNumber: "003"\n'
        "   CarPath: mx5 mx52016\n"
        "   CarIsPaceCar: 0\n"
    ).encode("cp1252") + b"\x00" * 16

    parsed = irsdk_yaml.parse_session_info(raw_yaml)
    assert parsed is not None
    assert parsed["WeekendInfo"]["TrackName"] == "brandshatch grandprix"
    assert parsed["DriverInfo"]["DriverUserID"] == 540207
    driver = parsed["DriverInfo"]["Drivers"][0]
    assert driver["UserName"] == "Pablo López Cardona"
    assert driver["CarNumber"] == "003"
    assert isinstance(driver["CarNumber"], str)
    assert driver["CarPath"] == "mx5 mx52016"


def test_vendored_yaml_parses_utf8_legacy_signature():
    raw_yaml = (
        "---\n"
        "WeekendInfo:\n"
        " Encoding: UTF8\n"
        " TrackName: tsukuba 2kfull\n"
        "DriverInfo:\n"
        " DriverUserID: 540207\n"
        " Drivers:\n"
        " - CarIdx: 0\n"
        "   UserName: Test Driver\n"
        "   UserID: 540207\n"
        '   CarNumber: "07"\n'
        "   CarPath: mx5 mx52016\n"
    ).encode("utf-8") + b"\x00" * 8

    parsed = irsdk_yaml.parse_session_info(raw_yaml)
    assert parsed is not None
    assert irsdk_yaml.is_utf8_encoded(raw_yaml) is True
    assert parsed["DriverInfo"]["Drivers"][0]["CarNumber"] == "07"
