from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from tuxgrid.steam_discovery import SteamGame
from tuxgrid.trading_paints.iracing import (
    IRACING_PAINT_SUBPATH,
    IRACING_STEAM_APP_ID,
    default_shm_path,
    is_iracing_app_id,
    is_iracing_profile,
    resolve_paint_dir,
    resolve_profile_paint_dir,
)


@dataclass
class _DummyTPConfig:
    enabled: bool = False
    override_detection: bool = False
    paint_dir: str | None = None


@dataclass
class _DummyProfile:
    app_id: str
    environment: dict[str, str | None]
    trading_paints: _DummyTPConfig | None = None


def test_iracing_detection_helpers():
    assert default_shm_path() == Path("/dev/shm/irsdk_mirror")
    assert is_iracing_app_id("266410") is True
    assert is_iracing_app_id(" 266410 ") is True
    assert is_iracing_app_id("244210") is False
    assert is_iracing_app_id(None) is False

    assert is_iracing_profile(_DummyProfile("266410", {})) is True
    # enabled=True alone does not override a non-iRacing app_id
    assert (
        is_iracing_profile(
            _DummyProfile("244210", {}, _DummyTPConfig(enabled=True, override_detection=False))
        )
        is False
    )
    assert (
        is_iracing_profile(
            _DummyProfile("244210", {}, _DummyTPConfig(enabled=True, override_detection=True))
        )
        is True
    )
    assert is_iracing_profile({"app_id": "244210"}, explicit_override=True) is True


def test_resolve_paint_dir_precedence(tmp_path):
    override_dir = tmp_path / "custom_paint"
    compat_dir = tmp_path / "compat"
    wine_dir = tmp_path / "wine"
    steam_lib = tmp_path / "SteamLibrary"

    games = [
        SteamGame(
            app_id=IRACING_STEAM_APP_ID,
            name="iRacing",
            install_dir="iRacing",
            library_path=str(steam_lib),
        )
    ]

    # 1. Explicit override wins over everything
    assert (
        resolve_paint_dir(
            paint_dir_override=override_dir,
            environment={
                "STEAM_COMPAT_DATA_PATH": str(compat_dir),
                "WINEPREFIX": str(wine_dir),
            },
            steam_games=games,
        )
        == override_dir
    )

    # 2a. STEAM_COMPAT_DATA_PATH wins over WINEPREFIX and Steam discovery
    assert (
        resolve_paint_dir(
            environment={
                "STEAM_COMPAT_DATA_PATH": str(compat_dir),
                "WINEPREFIX": str(wine_dir),
            },
            steam_games=games,
        )
        == compat_dir / "pfx" / "drive_c" / "users" / "steamuser" / IRACING_PAINT_SUBPATH
    )

    # 2b. Empty/None STEAM_COMPAT_DATA_PATH falls through to WINEPREFIX
    host_paint = wine_dir / "drive_c" / "users" / "pablo" / IRACING_PAINT_SUBPATH
    host_paint.mkdir(parents=True)
    assert (
        resolve_paint_dir(
            environment={
                "STEAM_COMPAT_DATA_PATH": "",
                "WINEPREFIX": str(wine_dir),
            },
            steam_games=games,
            host_username="pablo",
        )
        == host_paint
    )

    # 3. Steam library discovery fallback
    assert (
        resolve_paint_dir(
            environment={},
            steam_games=games,
        )
        == steam_lib
        / "steamapps"
        / "compatdata"
        / IRACING_STEAM_APP_ID
        / "pfx"
        / "drive_c"
        / "users"
        / "steamuser"
        / IRACING_PAINT_SUBPATH
    )

    # 4. Unresolved returns None
    assert (
        resolve_paint_dir(
            environment={},
            steam_games=[],
            include_default_steam_roots=False,
        )
        is None
    )


def test_resolve_profile_paint_dir_and_nul_validation(tmp_path):
    profile = _DummyProfile(
        app_id="266410",
        environment={"STEAM_COMPAT_DATA_PATH": str(tmp_path / "compat")},
        trading_paints=_DummyTPConfig(enabled=True, paint_dir=None),
    )
    assert (
        resolve_profile_paint_dir(profile, steam_games=[])
        == tmp_path / "compat" / "pfx" / "drive_c" / "users" / "steamuser" / IRACING_PAINT_SUBPATH
    )

    with pytest.raises(ValueError, match="NUL"):
        resolve_paint_dir(paint_dir_override="bad\x00path", steam_games=[])
