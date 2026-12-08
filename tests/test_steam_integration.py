"""Exercise a separate bridge process with a real Unix broker and fake game."""
import json
import os
from pathlib import Path
import subprocess
import sys

from tuxgrid.steam_broker import SteamBroker
from tuxgrid.steam_request import SteamRequest


def run_bridge(socket_path, output, fallback=None):
    fake = "import json,os,sys;open(sys.argv[1], 'w').write(json.dumps({'argv':sys.argv[2:], 'empty':os.environ.get('EMPTY'), 'removed':'REMOVE' in os.environ}))"
    command = [sys.executable, "-m", "tuxgrid.steam_bridge", "--socket", str(socket_path)]
    if fallback:
        command.extend(["--fallback", str(fallback)])
    command.extend(["--", sys.executable, "-c", fake, str(output), "space argument", "", "$literal"])
    env = os.environ.copy()
    env.update({"SteamAppId": "266410", "REMOVE": "original",
                "XDG_CONFIG_HOME": str(socket_path.parent / "empty-config"),
                "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")})
    return subprocess.run(command, env=env, capture_output=True, timeout=5)


def test_bridge_and_broker_deliver_configuration(tmp_path):
    output = tmp_path / "result.json"
    # Executable wrapper retains each argument rather than parsing a shell string.
    wrapper = tmp_path / "wrapper"
    wrapper.write_text('#!' + sys.executable + '\nimport os,sys\nos.execvp(sys.argv[1],sys.argv[1:])\n')
    wrapper.chmod(0o700)
    config = {"environment": {"EMPTY": "", "REMOVE": None}, "wrappers": [[str(wrapper)]]}
    request = SteamRequest("266410", config, 5)
    with SteamBroker(tmp_path / "socket", request):
        result = run_bridge(tmp_path / "socket", output)
    assert result.returncode == 0, result.stderr
    assert request.state == "acknowledged"
    assert json.loads(output.read_text()) == {"argv": ["space argument", "", "$literal"], "empty": "", "removed": False}


def test_bridge_unavailable_or_no_match_uses_fallback(tmp_path):
    fallback = tmp_path / "fallback.json"
    fallback.write_text(json.dumps({"environment": {"EMPTY": "baseline"}, "wrappers": []}))
    output = tmp_path / "result.json"
    result = run_bridge(tmp_path / "absent", output, fallback)
    assert result.returncode == 0, result.stderr
    assert json.loads(output.read_text())["empty"] == "baseline"
    request = SteamRequest("9", {"environment": {}, "wrappers": []}, 5)
    with SteamBroker(tmp_path / "socket", request):
        result = run_bridge(tmp_path / "socket", output, fallback)
        assert result.returncode == 0, result.stderr
        assert request.state == "pending"
    assert json.loads(output.read_text())["empty"] == "baseline"
