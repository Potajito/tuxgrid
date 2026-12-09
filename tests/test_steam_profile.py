import asyncio
import json
from pathlib import Path
import sys

import pytest

from tuxgrid.profile import Command, Profile, ProfileStore, Readiness, Step, Wrapper
from tuxgrid.steam_profile import SteamProfile, SteamProfileStore, TradingPaintsConfig
from tuxgrid.steam_session import SteamSession


def example():
    return SteamProfile("iRacing", "266410", {"EMPTY": "", "UNSET": None},
                        (Wrapper("outer", ("--x y",)), Wrapper("inner")),
                        (Step("wheel", Command("app", ("x y",)), Readiness("delay", 0.1, 2), stop_on_end=True),),
                        (Step("hud", Command("hud"), required=False),), "/custom/steam", 45)


def test_independent_round_trip_and_old_profile_preserved(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    direct = ProfileStore()
    direct.save(Profile("direct", Command("game", ("x y",))))
    original = direct.path.read_bytes()
    steam = SteamProfileStore()
    steam.save(example())
    assert steam.load() == example()
    assert steam.path.stat().st_mode & 0o777 == 0o600
    assert direct.path.read_bytes() == original
    assert direct.load() == Profile("direct", Command("game", ("x y",)))
    steam.save(example())
    assert steam.load() == example()
    assert direct.path.read_bytes() == original


@pytest.mark.parametrize("content", [
    '{broken',
    '{"version":2,"kind":"steam","profile":{}}',
    '{"version":1,"kind":"steam","kind":"other","profile":{}}',
    '{"version":1,"kind":"steam","profile":{"name":"x","app_id":"1","future":true}}',
    '{"version":1,"profile":{"name":"direct","simulator":{"executable":"game"}}}',
])
def test_save_does_not_overwrite_invalid_foreign_or_new_data(tmp_path, content):
    path = tmp_path / "p.json"
    path.write_text(content)
    with pytest.raises((ValueError, json.JSONDecodeError)):
        SteamProfileStore(path).save(example())
    assert path.read_text() == content


@pytest.mark.parametrize("profile", [
    SteamProfile("x", "１２"), SteamProfile("x", ""), SteamProfile("x", "1", {"A=B": "x"}),
    SteamProfile("x", "1", wrappers=(Wrapper("", ()),)),
    SteamProfile("x", "1", request_timeout=float("nan")),
    SteamProfile("x", "1", inhibit_screensaver="yes"),  # type: ignore[arg-type]
])
def test_invalid_profile_rejected_without_creating_file(tmp_path, profile):
    store = SteamProfileStore(tmp_path / "p.json")
    with pytest.raises(ValueError):
        store.save(profile)
    assert not store.path.exists()


def test_loaded_profile_drives_session_with_fake_steam(tmp_path, monkeypatch):
    marker = tmp_path / "result"
    fake = tmp_path / "steam"
    code = "import os,pathlib,sys; pathlib.Path(sys.argv[1]).write_text(os.environ['EMPTY'])"
    fake.write_text('#!' + sys.executable + '\nimport os,sys\nos.environ["SteamAppId"] = "1"\nos.execv(sys.executable, [sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", ' + repr(str(tmp_path / "s")) + ', "--", sys.executable, "-c", ' + repr(code) + ', ' + repr(str(marker)) + '])\n')
    fake.chmod(0o700)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    store = SteamProfileStore(tmp_path / "profile")
    store.save(SteamProfile("test", "1", {"EMPTY": ""}, steam_executable=str(fake), request_timeout=2, clean_up_on_exit=False))
    session = SteamSession.from_profile(store.load(), tmp_path / "s")
    async def run():
        task = asyncio.create_task(session.run())
        try:
            async with asyncio.timeout(3):
                while session.state != "uncertain":
                    await asyncio.sleep(0.01)
            assert marker.read_text() == ""
            session.end_session()
            assert await task == "finished"
        finally:
            if not task.done():
                session.end_session()
                await task
    asyncio.run(run())


def test_loaded_profile_auto_cleanup_on_sim_end(tmp_path, monkeypatch):
    marker = tmp_path / "result"
    fake = tmp_path / "steam"
    code = "import os,pathlib,sys; pathlib.Path(sys.argv[1]).write_text(os.environ['EMPTY'])"
    fake.write_text('#!' + sys.executable + '\nimport os,sys\nos.environ["SteamAppId"] = "1"\nos.execv(sys.executable, [sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", ' + repr(str(tmp_path / "s")) + ', "--", sys.executable, "-c", ' + repr(code) + ', ' + repr(str(marker)) + '])\n')
    fake.chmod(0o700)
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    store = SteamProfileStore(tmp_path / "profile_auto")
    store.save(SteamProfile("test_auto", "1", {"EMPTY": ""}, steam_executable=str(fake), request_timeout=2, clean_up_on_exit=True))
    session = SteamSession.from_profile(store.load(), tmp_path / "s")
    async def run():
        task = asyncio.create_task(session.run())
        try:
            assert await asyncio.wait_for(task, 3) == "finished"
            assert marker.read_text() == ""
            assert session.state == "finished"
        finally:
            if not task.done():
                session.end_session()
                await task
    asyncio.run(run())


def test_old_direct_writer_cannot_overwrite_new_steam_document(tmp_path):
    path = tmp_path / "profile.json"
    SteamProfileStore(path).save(example())
    original = path.read_bytes()
    with pytest.raises(ValueError):
        ProfileStore(path).save(Profile("old", Command("game")))
    assert path.read_bytes() == original


def test_v1_profile_without_trading_paints_loads_with_defaults(tmp_path):
    path = tmp_path / "v1-legacy.json"
    v1_doc = {
        "version": 1,
        "kind": "steam",
        "profile": {
            "name": "Legacy iRacing",
            "app_id": "266410",
            "environment": {"STEAM_COMPAT_DATA_PATH": "/tmp/compat"},
            "wrappers": [],
            "before": [],
            "after": [],
            "steam_executable": "steam",
            "request_timeout": 30.0,
            "clean_up_on_exit": True,
        },
    }
    path.write_text(json.dumps(v1_doc), encoding="utf-8")
    loaded = SteamProfileStore(path).load()
    assert loaded.inhibit_screensaver is True
    assert loaded.trading_paints == TradingPaintsConfig(
        enabled=False,
        clean_up_on_exit=True,
        preserve_existing_paints=True,
        paint_dir=None,
        shm_path=None,
        reload_textures="auto",
        override_detection=False,
    )


def test_trading_paints_round_trip_and_partial_json_defaults(tmp_path):
    path = tmp_path / "tp.json"
    custom = SteamProfile(
        name="iRacing TP",
        app_id="266410",
        trading_paints=TradingPaintsConfig(
            enabled=True,
            clean_up_on_exit=False,
            preserve_existing_paints=False,
            paint_dir="/custom/paint",
            shm_path="/dev/shm/custom_mirror",
            reload_textures="auto",
            override_detection=True,
        ),
    )
    store = SteamProfileStore(path)
    store.save(custom)
    assert store.load() == custom

    partial_path = tmp_path / "tp-partial.json"
    partial_path.write_text(
        json.dumps(
            {
                "version": 1,
                "kind": "steam",
                "profile": {
                    "name": "Partial TP",
                    "app_id": "266410",
                    "trading_paints": {"enabled": True},
                },
            }
        ),
        encoding="utf-8",
    )
    loaded_partial = SteamProfileStore(partial_path).load()
    assert loaded_partial.trading_paints == TradingPaintsConfig(enabled=True)


@pytest.mark.parametrize(
    "config",
    [
        TradingPaintsConfig(enabled=1),  # type: ignore[arg-type]
        TradingPaintsConfig(clean_up_on_exit="yes"),  # type: ignore[arg-type]
        TradingPaintsConfig(preserve_existing_paints=None),  # type: ignore[arg-type]
        TradingPaintsConfig(override_detection=0),  # type: ignore[arg-type]
        TradingPaintsConfig(paint_dir=""),
        TradingPaintsConfig(paint_dir="   "),
        TradingPaintsConfig(paint_dir="bad\x00dir"),
        TradingPaintsConfig(shm_path=""),
        TradingPaintsConfig(shm_path="   "),
        TradingPaintsConfig(shm_path="bad\x00shm"),
        TradingPaintsConfig(reload_textures="invalid"),
    ],
)
def test_invalid_trading_paints_config_rejected(tmp_path, config):
    store = SteamProfileStore(tmp_path / "bad-tp.json")
    with pytest.raises(ValueError):
        store.save(SteamProfile("bad", "266410", trading_paints=config))
    assert not store.path.exists()


@pytest.mark.parametrize(
    "tp_payload",
    [
        None,
        [],
        {"unknown_key": True},
        {"enabled": "true"},
        {"reload_textures": "automatic"},
    ],
)
def test_invalid_trading_paints_json_rejected(tmp_path, tp_payload):
    path = tmp_path / "bad-tp-json.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "kind": "steam",
                "profile": {
                    "name": "Bad JSON",
                    "app_id": "266410",
                    "trading_paints": tp_payload,
                },
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        SteamProfileStore(path).load()


def test_inhibit_screensaver_round_trip_and_invalid_json(tmp_path):
    path = tmp_path / "inhibit.json"
    store = SteamProfileStore(path)
    profile = SteamProfile("iRacing", "266410", inhibit_screensaver=False)
    store.save(profile)
    loaded = store.load()
    assert loaded.inhibit_screensaver is False

    bad_path = tmp_path / "bad-inhibit.json"
    bad_path.write_text(
        json.dumps(
            {
                "version": 1,
                "kind": "steam",
                "profile": {
                    "name": "Bad",
                    "app_id": "266410",
                    "inhibit_screensaver": "true",
                },
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="inhibit_screensaver must be boolean"):
        SteamProfileStore(bad_path).load()
