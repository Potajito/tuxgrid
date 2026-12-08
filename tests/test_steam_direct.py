import os
from pathlib import Path
import subprocess
import sys

from sim_launcher.profile import Command, Step, Readiness
from sim_launcher.steam_profile import SteamProfile, SteamProfileStore


def test_steam_play_runs_saved_profile_chain(tmp_path):
    config = tmp_path / "config"
    profile_path = config / "sim-launcher" / "steam-profile.json"
    markers = tmp_path / "events"
    record = "import pathlib,sys,time; p=pathlib.Path(sys.argv[1]); p.open('a').write(sys.argv[2]+'\\n'); time.sleep(float(sys.argv[3]))"
    step = lambda name: Step(name, Command(sys.executable, ("-c", record, str(markers), name, "0.3")), readiness=Readiness("delay", 0.15))
    profile = SteamProfile("test", "123", before=(step("before"),), after=(step("after"),), environment={"TEST_EMPTY": ""})
    SteamProfileStore(profile_path).save(profile)
    env = dict(os.environ, XDG_CONFIG_HOME=str(config), SteamAppId="123", PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    game = "import pathlib,sys,time; pathlib.Path(sys.argv[1]).open('a').write('game\\n'); time.sleep(.5); sys.exit(7)"
    result = subprocess.run([sys.executable, "-m", "sim_launcher.steam_bridge", "--socket", str(tmp_path / "runtime" / "bridge.sock"), "--", sys.executable, "-c", game, str(markers)], env=env, timeout=10)
    assert result.returncode == 7
    events = markers.read_text().splitlines()
    assert sorted(events) == ["after", "before", "game"]
    assert events.index("before") < events.index("game")


def test_ambiguous_profiles_pass_through(tmp_path, monkeypatch):
    from sim_launcher.profile_repo import SteamProfileRepository
    from sim_launcher.steam_direct import matching_profile
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    repo = SteamProfileRepository()
    repo.save_profile(SteamProfile("one", "123"))
    repo.save_profile(SteamProfile("two", "123"))
    assert matching_profile("123") is None


def test_required_companion_failure_does_not_start_game(tmp_path):
    config = tmp_path / "config"
    profile = SteamProfile("test", "123", before=(Step("missing", Command(str(tmp_path / "missing"))),))
    SteamProfileStore(config / "sim-launcher" / "steam-profile.json").save(profile)
    env = dict(os.environ, XDG_CONFIG_HOME=str(config), SteamAppId="123", PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    marker = tmp_path / "game"
    result = subprocess.run([sys.executable, "-m", "sim_launcher.steam_bridge", "--socket", str(tmp_path / "runtime" / "bridge.sock"), "--", sys.executable, "-c", "from pathlib import Path; Path(__import__('sys').argv[1]).touch()", str(marker)], env=env, capture_output=True, timeout=10)
    assert result.returncode == 1
    assert not marker.exists()
    assert b"session failed" in result.stderr


def test_steam_play_cleans_up_owned_companion_after_game_exits(tmp_path):
    config = tmp_path / "config"
    pidfile = tmp_path / "pid"
    companion = "import os,sys,time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(30)"
    step = Step("companion", Command(sys.executable, ("-c", companion, str(pidfile))),
                readiness=Readiness("path", str(pidfile)), stop_on_end=True)
    SteamProfileStore(config / "sim-launcher" / "steam-profile.json").save(SteamProfile("test", "123", before=(step,)))
    env = dict(os.environ, XDG_CONFIG_HOME=str(config), SteamAppId="123", PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    result = subprocess.run([sys.executable, "-m", "sim_launcher.steam_bridge", "--socket", str(tmp_path / "runtime" / "bridge.sock"), "--", sys.executable, "-c", "pass"], env=env, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert not Path('/proc', pidfile.read_text()).exists()


def test_steam_play_cleans_up_group_after_companion_wrapper_exits(tmp_path):
    config = tmp_path / "config"
    ready = tmp_path / "ready"
    stopped = tmp_path / "stopped"
    child = (
        "import pathlib,signal,sys,time; "
        "signal.signal(signal.SIGTERM, lambda *_: (pathlib.Path(sys.argv[2]).touch(), sys.exit(0))); "
        "pathlib.Path(sys.argv[1]).touch(); time.sleep(30)"
    )
    wrapper = ("import pathlib,subprocess,sys,time; "
               "subprocess.Popen([sys.executable, '-c', sys.argv[1], *sys.argv[2:]]); "
               "p=pathlib.Path(sys.argv[2]); "
               "exec('while not p.exists():\\n time.sleep(.01)')")
    step = Step("companion", Command(sys.executable, ("-c", wrapper, child, str(ready), str(stopped))),
                readiness=Readiness("path", str(ready)), stop_on_end=True)
    SteamProfileStore(config / "sim-launcher" / "steam-profile.json").save(
        SteamProfile("test", "123", before=(step,)))
    env = dict(os.environ, XDG_CONFIG_HOME=str(config), SteamAppId="123",
               PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    result = subprocess.run([sys.executable, "-m", "sim_launcher.steam_bridge", "--socket",
                             str(tmp_path / "runtime" / "bridge.sock"), "--", sys.executable,
                             "-c", "import time; time.sleep(.2)"], env=env, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert stopped.exists()
