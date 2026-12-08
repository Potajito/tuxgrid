import asyncio
import json
from pathlib import Path
import sys

import pytest

from tuxgrid.profile import Command, Profile, ProfileStore, Readiness, Step, Wrapper
from tuxgrid.steam_profile import SteamProfile, SteamProfileStore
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
