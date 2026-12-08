import asyncio
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

from tuxgrid.profile import Command, Profile, Readiness, Step, Wrapper
from tuxgrid.session import Session


def command(code, *args, env=None):
    return Command(sys.executable, ("-c", code, *map(str, args)), env=env or {})


def test_complete_session_preserves_argv_environment_and_wrapper_order(tmp_path, monkeypatch):
    monkeypatch.setenv("REMOVE_ME", "present")
    output = tmp_path / "out.json"
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text("import os,sys\nwith open(sys.argv[1], 'a') as f: f.write(sys.argv[2])\nos.execvp(sys.argv[3], sys.argv[3:])\n")
    order = tmp_path / "order"
    code = "import json,os,sys; json.dump([sys.argv[2:],os.environ.get('EMPTY'), 'REMOVE_ME' in os.environ],open(sys.argv[1],'w'))"
    profile = Profile("test", command(code, output, "space value", "$literal", env={"EMPTY": "", "REMOVE_ME": None}),
                      wrappers=(Wrapper(sys.executable, (str(wrapper), str(order), "A")), Wrapper(sys.executable, (str(wrapper), str(order), "B"))))
    session = Session(profile)
    assert asyncio.run(session.run()) == "finished"
    assert json.loads(output.read_text()) == [["space value", "$literal"], "", False]
    assert order.read_text() == "AB"
    assert session.history == ["idle", "preflight", "starting", "running", "stopping", "finished"]


def test_required_and_optional_failure():
    bad = Step("bad", Command("/definitely/missing/simulator-test"), required=False)
    profile = Profile("test", command("pass"), before=(bad,))
    session = Session(profile)
    assert asyncio.run(session.run()) == "finished"
    assert session.results[0].state == "failed"
    required = Step("bad", bad.command, required=True)
    session = Session(Profile("test", command("raise SystemExit(8)"), before=(required,)))
    assert asyncio.run(session.run()) == "failed"
    assert [x.name for x in session.results] == ["bad"]


def test_timeout_and_owned_cleanup(tmp_path):
    pidfile = tmp_path / "pid"
    child = command("import os,sys,time; open(sys.argv[1],'w').write(str(os.getpid())); time.sleep(60)", pidfile)
    step = Step("wait", child, readiness=Readiness("path", str(tmp_path / "missing"), 0.3), stop_on_end=True)
    session = Session(Profile("test", command("pass"), before=(step,)), terminate_timeout=0.5)
    assert asyncio.run(session.run()) == "failed"
    assert "timed out" in session.results[0].detail
    pid = int(pidfile.read_text())
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        pass
    else:
        raise AssertionError("owned child survived cleanup")


def test_descendant_and_process_group_cleanup(tmp_path):
    parent_pidfile = tmp_path / "parent_pid"
    child_pidfile = tmp_path / "child_pid"
    ready_marker = tmp_path / "ready"
    script = (
        "import os, sys, subprocess, time\n"
        "with open(sys.argv[1], 'w') as f: f.write(str(os.getpid()))\n"
        "p = subprocess.Popen([sys.executable, '-c', "
        "'import os, sys, time; open(sys.argv[1], \"w\").write(str(os.getpid())); time.sleep(60)', "
        "sys.argv[2]])\n"
        "with open(sys.argv[3], 'w') as f: f.write('ready')\n"
        "p.wait()\n"
    )
    cmd = command(script, parent_pidfile, child_pidfile, ready_marker)
    step = Step("wrapper_app", cmd, readiness=Readiness("path", str(ready_marker), 2.0), stop_on_end=True)
    sim = command("import time; time.sleep(0.1)")
    session = Session(Profile("test", sim, before=(step,)), terminate_timeout=0.5)
    assert asyncio.run(session.run()) == "finished"
    assert session.results[0].state == "ready"
    assert "ready" in session.results[0].detail

    parent_pid = int(parent_pidfile.read_text())
    child_pid = int(child_pidfile.read_text())
    for p in (parent_pid, child_pid):
        try:
            os.kill(p, 0)
        except ProcessLookupError:
            pass
        else:
            raise AssertionError(f"Process {p} survived cleanup")


def test_existing_marker_and_cancellation(tmp_path):
    marker = tmp_path / "existing"
    marker.touch()
    untouched = tmp_path / "started"
    skipped = Step("existing", command("import sys; open(sys.argv[1],'w').close()", untouched), existing_path=str(marker), stop_on_end=True)
    waiting = Step("waiting", command("import time; time.sleep(60)"), readiness=Readiness("delay", 20.0, 30.0), stop_on_end=True)
    session = Session(Profile("test", command("pass"), before=(skipped, waiting)), terminate_timeout=0.5)

    async def exercise():
        task = asyncio.create_task(session.run())
        while not session._owned:
            await asyncio.sleep(0.01)
        session.cancel()
        assert await asyncio.wait_for(task, 2) == "cancelled"

    asyncio.run(exercise())
    assert session.results[0].state == "existing"
    assert not untouched.exists()
    assert session._owned[0][0].returncode is not None


def test_opted_out_child_survives_cancellation(tmp_path):
    pidfile = tmp_path / "pid"
    child = command("import os,sys,time; open(sys.argv[1],'w').write(str(os.getpid())); time.sleep(60)", pidfile)
    session = Session(Profile("test", child, simulator_stop_on_end=False))

    async def exercise():
        task = asyncio.create_task(session.run())
        while not pidfile.exists():
            await asyncio.sleep(0.01)
        pid = int(pidfile.read_text())
        try:
            session.cancel()
            assert await asyncio.wait_for(task, 2) == "cancelled"
            os.kill(pid, 0)
        finally:
            os.kill(pid, signal.SIGKILL)
            await session._owned[0][0].wait()

    asyncio.run(exercise())


def test_child_exit_before_readiness_is_failure(tmp_path):
    step = Step("short", command("pass"), Readiness("path", str(tmp_path / "never"), 2))
    session = Session(Profile("test", command("pass"), before=(step,)))
    assert asyncio.run(session.run()) == "failed"
    assert "exited before readiness" in session.results[0].detail


def test_complete_sequence_with_before_and_after(tmp_path):
    marker = tmp_path / "ready"
    before = Step("before", command("import sys,time; open(sys.argv[1],'w').close(); time.sleep(60)", marker), Readiness("path", str(marker), 2), stop_on_end=True)
    after = Step("after", command("import time; time.sleep(60)"), Readiness("delay", 0.05, 2), stop_on_end=True)
    simulator = command("import time; time.sleep(0.3)")
    session = Session(Profile("test", simulator, before=(before,), after=(after,)), terminate_timeout=0.5)
    assert asyncio.run(session.run()) == "finished"
    assert [(r.name, r.state) for r in session.results] == [("before", "ready"), ("simulator", "started"), ("after", "ready")]
    assert all(process.returncode is not None for process, _ in session._owned)


def test_simulator_exit_interrupts_after_startup(tmp_path):
    after = Step("slow", command("import time; time.sleep(60)"), Readiness("path", str(tmp_path / "never"), 5), stop_on_end=True)
    session = Session(Profile("test", command("import time; time.sleep(0.1)"), after=(after,)), terminate_timeout=0.5)
    assert asyncio.run(session.run()) == "failed"
    assert any("exited during startup" in message for message in session.diagnostics)
    assert all(process.returncode is not None for process, _ in session._owned)


def test_process_group_cleanup_when_wrapper_exits_early(tmp_path):
    child_pidfile = tmp_path / "child_pid"
    ready_marker = tmp_path / "ready"
    wrapper_script = (
        "import os, sys, subprocess, time\n"
        "p = subprocess.Popen([sys.executable, '-c', "
        "'import os, sys, time; open(sys.argv[1], \"w\").write(str(os.getpid())); time.sleep(60)', "
        "sys.argv[1]])\n"
        "with open(sys.argv[2], 'w') as f: f.write('ready')\n"
        "# Wrapper exits immediately while child continues in same process group\n"
        "sys.exit(0)\n"
    )
    cmd = command(wrapper_script, child_pidfile, ready_marker)
    step = Step("wrapper_app", cmd, readiness=Readiness("path", str(ready_marker), 2.0), stop_on_end=True)
    sim = command("import time; time.sleep(0.2)")
    session = Session(Profile("test", sim, before=(step,)), terminate_timeout=0.5)
    assert asyncio.run(session.run()) == "finished"
    assert session.results[0].state == "ready"

    # Wrapper process itself exited with code 0 before simulator ended
    wrapper_process = session._owned[0][0]
    assert wrapper_process.returncode == 0

    # Lingering child in process group MUST have been cleaned up by _cleanup
    child_pid = int(child_pidfile.read_text())
    try:
        os.kill(child_pid, 0)
    except ProcessLookupError:
        pass
    else:
        os.kill(child_pid, signal.SIGKILL)
        raise AssertionError(f"Child process {child_pid} survived wrapper exit cleanup")


def test_detect_wineprefix_from_lsu_wrapper(tmp_path):
    from tuxgrid.session import _detect_wineprefix

    lsu_dir = tmp_path / "linux-simracing-utils"
    bin_dir = lsu_dir / "bin"
    pfx_drive_c = lsu_dir / "pfx" / "drive_c"
    bin_dir.mkdir(parents=True)
    pfx_drive_c.mkdir(parents=True)
    wrapper = bin_dir / "lsu-launch-wrapper"
    wrapper.touch()

    # When cwd is None and env is empty, should detect wineprefix from wrapper path
    detected = _detect_wineprefix(os.getpid(), None, {}, executable=str(wrapper))
    assert detected == str(lsu_dir / "pfx")


def test_stop_wineprefix_cleans_wineserver_and_pidfile(tmp_path):
    from tuxgrid.session import _stop_wineprefix

    pfx_dir = tmp_path / "pfx"
    bin_dir = tmp_path / "bin"
    pfx_dir.mkdir(parents=True)
    bin_dir.mkdir(parents=True)

    # Spawn a dummy process to act as winehub and record PID in winehub.pid
    sub = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    winehub_pidfile = pfx_dir / "winehub.pid"
    winehub_pidfile.write_text(str(sub.pid))

    # Create dummy wineserver executable that writes invocation args
    wineserver_log = tmp_path / "wineserver.log"
    fake_wineserver = bin_dir / "wineserver"
    fake_wineserver.write_text(f"""#!/usr/bin/env bash
echo "$@" >> "{wineserver_log}"
""")
    fake_wineserver.chmod(0o755)

    _stop_wineprefix(str(pfx_dir), executable=str(bin_dir / "fake_wrapper"), force=False)

    # Verify fake wineserver was called with -k and -w
    assert wineserver_log.exists()
    log_content = wineserver_log.read_text()
    assert "-k" in log_content
    assert "-w" in log_content

    # Verify winehub.pid process was terminated and file removed
    assert not winehub_pidfile.exists()
    try:
        sub.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        sub.kill()
        raise AssertionError("Winehub process survived _stop_wineprefix")


def test_find_pids_for_wineprefix_matching(tmp_path):
    from tuxgrid.session import _find_pids_for_wineprefix

    pfx_dir = tmp_path / "test_pfx"
    pfx_dir.mkdir()

    env = os.environ.copy()
    env["WINEPREFIX"] = str(pfx_dir)
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], env=env)
    try:
        found = _find_pids_for_wineprefix(str(pfx_dir))
        assert proc.pid in found
    finally:
        proc.kill()
        proc.wait()
