from __future__ import annotations

from pathlib import Path
import pytest

from tuxgrid.steam_discovery import (
    SteamGame,
    discover_steam_games,
    find_library_folders,
    is_known_tool,
    parse_app_manifest,
    parse_vdf,
    tokenize_vdf,
)

SAMPLE_LIBRARYFOLDERS_VDF = """
// Steam library folders configuration
"libraryfolders"
{
	"0"
	{
		"path"		"/fake/steam/root"
		"label"		""
		"apps"
		{
			"228980"		"12345"
			"266410"		"67890"
		}
	}
	"1"
	{
		"path"		"/fake/extra/library"
		"label"		"FastDrive"
		"apps"
		{
			"1070560"		"11111"
			"570"		"22222"
		}
	}
}
"""

SAMPLE_LEGACY_LIBRARYFOLDERS_VDF = """
"LibraryFolders"
{
	"TimeNextStatsReport"		"12345678"
	"1"		"/fake/legacy/one"
	"2"		"/fake/legacy/two"
}
"""

SAMPLE_MANIFEST_IRACING = """
"AppState"
{
	"appid"		"266410"
	"Universe"		"1"
	"name"		"iRacing"
	"StateFlags"		"4"
	"installdir"		"iRacing"
	"LastUpdated"		"1700000000"
}
"""

SAMPLE_MANIFEST_DOTA2_NATIVE = """
// Dota 2 is a native Linux game without Proton compatdata
"AppState"
{
	"appid"		"570"
	"Universe"		"1"
	"name"		"Dota 2"
	"StateFlags"		"4"
	"installdir"		"dota 2 beta"
}
"""

SAMPLE_MANIFEST_RUNTIME = """
"AppState"
{
	"appid"		"1070560"
	"Universe"		"1"
	"name"		"Steam Linux Runtime 3.0 (sniper)"
	"installdir"		"SteamLinuxRuntime_sniper"
}
"""


def test_tokenize_vdf():
    tokens = tokenize_vdf(SAMPLE_LIBRARYFOLDERS_VDF)
    assert "libraryfolders" in tokens
    assert "{" in tokens
    assert "}" in tokens
    assert "/fake/steam/root" in tokens
    assert "266410" in tokens


def test_parse_vdf_structure():
    data = parse_vdf(SAMPLE_LIBRARYFOLDERS_VDF)
    folders = data.get("libraryfolders", {})
    assert "0" in folders
    assert folders["0"]["path"] == "/fake/steam/root"
    assert folders["0"]["apps"]["266410"] == "67890"
    assert folders["1"]["path"] == "/fake/extra/library"


def test_is_known_tool():
    assert is_known_tool("228980", "Steamworks Common Redistributables") is True
    assert is_known_tool("1070560", "Steam Linux Runtime 3.0 (sniper)") is True
    assert is_known_tool("1493710", "Proton Experimental") is True
    assert is_known_tool("999999", "Proton 9.0 (Beta)") is True
    assert is_known_tool("266410", "iRacing") is False
    assert is_known_tool("570", "Dota 2") is False
    assert is_known_tool("244210", "Assetto Corsa") is False


def test_parse_app_manifest_proton_and_native(tmp_path: Path):
    manifest_iracing = tmp_path / "appmanifest_266410.acf"
    manifest_iracing.write_text(SAMPLE_MANIFEST_IRACING, encoding="utf-8")

    manifest_dota = tmp_path / "appmanifest_570.acf"
    manifest_dota.write_text(SAMPLE_MANIFEST_DOTA2_NATIVE, encoding="utf-8")

    manifest_tool = tmp_path / "appmanifest_1070560.acf"
    manifest_tool.write_text(SAMPLE_MANIFEST_RUNTIME, encoding="utf-8")

    game1 = parse_app_manifest(manifest_iracing)
    assert game1 is not None
    assert game1.app_id == "266410"
    assert game1.name == "iRacing"
    assert game1.install_dir == "iRacing"
    assert game1.is_tool is False

    game2 = parse_app_manifest(manifest_dota)
    assert game2 is not None
    assert game2.app_id == "570"
    assert game2.name == "Dota 2"
    assert game2.is_tool is False

    tool = parse_app_manifest(manifest_tool)
    assert tool is not None
    assert tool.app_id == "1070560"
    assert tool.name == "Steam Linux Runtime 3.0 (sniper)"
    assert tool.is_tool is True


def test_find_library_folders(tmp_path: Path):
    steam_root = tmp_path / "steam_root"
    steamapps = steam_root / "steamapps"
    steamapps.mkdir(parents=True)

    extra_lib = tmp_path / "extra_lib"
    extra_lib.mkdir(parents=True)

    vdf_content = f"""
    "libraryfolders"
    {{
        "0"
        {{
            "path" "{steam_root}"
        }}
        "1"
        {{
            "path" "{extra_lib}"
        }}
    }}
    """
    (steamapps / "libraryfolders.vdf").write_text(vdf_content, encoding="utf-8")

    libs = find_library_folders([steam_root])
    resolved_libs = [p.resolve() for p in libs]
    assert steam_root.resolve() in resolved_libs
    assert extra_lib.resolve() in resolved_libs


def test_find_legacy_library_folders(tmp_path: Path):
    steam_root = tmp_path / "steam_root"
    steamapps = steam_root / "steamapps"
    steamapps.mkdir(parents=True)

    extra_lib1 = tmp_path / "legacy1"
    extra_lib1.mkdir(parents=True)
    extra_lib2 = tmp_path / "legacy2"
    extra_lib2.mkdir(parents=True)

    vdf_content = f"""
    "LibraryFolders"
    {{
        "1" "{extra_lib1}"
        "2" "{extra_lib2}"
    }}
    """
    (steamapps / "libraryfolders.vdf").write_text(vdf_content, encoding="utf-8")

    libs = find_library_folders([steam_root])
    resolved_libs = [p.resolve() for p in libs]
    assert steam_root.resolve() in resolved_libs
    assert extra_lib1.resolve() in resolved_libs
    assert extra_lib2.resolve() in resolved_libs


def test_discover_steam_games_includes_native_and_proton(tmp_path: Path):
    lib1 = tmp_path / "lib1"
    lib1_apps = lib1 / "steamapps"
    lib1_apps.mkdir(parents=True)

    lib2 = tmp_path / "lib2"
    lib2_apps = lib2 / "steamapps"
    lib2_apps.mkdir(parents=True)

    # Manifests
    (lib1_apps / "appmanifest_266410.acf").write_text(SAMPLE_MANIFEST_IRACING, encoding="utf-8")
    (lib1_apps / "appmanifest_1070560.acf").write_text(SAMPLE_MANIFEST_RUNTIME, encoding="utf-8")
    (lib2_apps / "appmanifest_570.acf").write_text(SAMPLE_MANIFEST_DOTA2_NATIVE, encoding="utf-8")

    # Put a libraryfolders.vdf in lib1 pointing to lib2
    vdf = f"""
    "libraryfolders"
    {{
        "0" {{ "path" "{lib1}" }}
        "1" {{ "path" "{lib2}" }}
    }}
    """
    (lib1_apps / "libraryfolders.vdf").write_text(vdf, encoding="utf-8")

    games = discover_steam_games(extra_steam_paths=[lib1], include_default_roots=False)
    # Expect 3 items: Dota 2, iRacing, Steam Linux Runtime
    assert len(games) == 3

    names = [g.name for g in games]
    # Games sorted first alphabetically: Dota 2, iRacing, then tools: Steam Linux Runtime
    assert names == ["Dota 2", "iRacing", "Steam Linux Runtime 3.0 (sniper)"]

    assert games[0].is_tool is False
    assert games[1].is_tool is False
    assert games[2].is_tool is True
