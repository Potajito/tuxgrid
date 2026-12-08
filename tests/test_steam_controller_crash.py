"""Exercise real controller death without involving Steam or real companions."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest

from tuxgrid.steam_bridge import launch
from tuxgrid.steam_broker import SteamBroker
from tuxgrid.steam_request import SteamRequest
from tuxgrid.steam_session_lock import SteamSessionLock


def wait_for(path, controller):
    deadline = time.monotonic() + 5
    while not path.exists():
        if controller.poll() is not None:
            raise AssertionError(f"controller exited early: {controller.stderr.read()}")
        if time.monotonic() >= deadline:
            raise AssertionError(f"timed out waiting for {path.name}")
        time.sleep(.02)


def test_controller_crash_leaves_companion_and_stale_socket_without_consuming_request(tmp_path):
    pidfile = tmp_path / 'companion.pid'
    ready = tmp_path / 'issued'
    socket_path = tmp_path / 'broker.sock'
    source = Path(__file__).resolve().parents[1] / 'src'
    code = '''import asyncio,os,sys
from pathlib import Path
from tuxgrid.profile import Command,Readiness,Step
from tuxgrid.steam_session import SteamSession
root=Path(sys.argv[1]); pidfile=root/'companion.pid'
child="import os,sys,time; open(sys.argv[1],'w').write(str(os.getpid())); time.sleep(60)"
step=Step('companion',Command(sys.executable,('-c',child,str(pidfile))),Readiness('path',str(pidfile),4),stop_on_end=True)
session=SteamSession('test','1',{'environment':{},'wrappers':[]},root/'broker.sock',before=(step,),steam_executable='/bin/true',ttl=60)
async def main():
 task=asyncio.create_task(session.run())
 while session._launch is None or not session._launch.steam_request_issued: await asyncio.sleep(.01)
 (root/'issued').touch()
 await task
asyncio.run(main())
'''
    env = os.environ.copy()
    env['PYTHONPATH'] = str(source)
    controller = subprocess.Popen([sys.executable, '-c', code, str(tmp_path)], env=env, stderr=subprocess.PIPE)
    companion_pid = None
    try:
        wait_for(ready, controller)
        companion_pid = int(pidfile.read_text())
        assert socket_path.is_socket()
        controller.kill()
        controller.wait(timeout=5)
        os.kill(companion_pid, 0)  # No automatic cleanup on controller death.
        assert socket_path.is_socket()  # A filesystem socket is not auto-unlinked on SIGKILL.
        executed = []
        launch(['fake-game', 'space arg'], str(socket_path),
               {'environment': {'TEST_FALLBACK': 'yes'}, 'wrappers': []}, environment={},
               exec_fn=lambda path, args, environ: executed.append((path, args, environ)))
        assert executed == [('fake-game', ['fake-game', 'space arg'], {'TEST_FALLBACK': 'yes'})]
        request = SteamRequest('1', {'environment': {}, 'wrappers': []}, 5)
        with pytest.raises(OSError):
            SteamBroker(socket_path, request)
        assert socket_path.is_socket()  # Refuse to remove the stale path automatically.
        lock = SteamSessionLock(tmp_path, '1')  # Kernel releases flock on process death.
        lock.close()
    finally:
        if controller.poll() is None:
            controller.kill()
            controller.wait(timeout=5)
        if companion_pid is None and pidfile.exists():
            companion_pid = int(pidfile.read_text())
        if companion_pid is not None:
            try:
                os.kill(companion_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if controller.stderr:
            controller.stderr.close()


def test_controller_crash_after_ack_does_not_signal_game_or_companion(tmp_path):
    source = Path(__file__).resolve().parents[1] / 'src'
    socket_path = tmp_path / 'broker.sock'
    game_pidfile = tmp_path / 'game.pid'
    companion_pidfile = tmp_path / 'companion.pid'
    fake_steam = tmp_path / 'fake-steam'
    game = "import os,sys,time; open(sys.argv[1],'w').write(str(os.getpid())); time.sleep(60)"
    fake_steam.write_text('#!' + sys.executable + '\nimport os,sys\nos.environ["SteamAppId"]="1"\nos.execv(sys.executable,[sys.executable,"-m","tuxgrid.steam_bridge","--socket",' + repr(str(socket_path)) + ',"--",sys.executable,"-c",' + repr(game) + ',' + repr(str(game_pidfile)) + '])\n')
    fake_steam.chmod(0o700)
    code = '''import asyncio,sys
from pathlib import Path
from tuxgrid.profile import Command,Readiness,Step
from tuxgrid.steam_session import SteamSession
root=Path(sys.argv[1]); pidfile=root/'companion.pid'
child="import os,sys,time; open(sys.argv[1],'w').write(str(os.getpid())); time.sleep(60)"
step=Step('companion',Command(sys.executable,('-c',child,str(pidfile))),Readiness('path',str(pidfile),4),stop_on_end=True)
session=SteamSession('test','1',{'environment':{},'wrappers':[]},root/'broker.sock',before=(step,),steam_executable=str(root/'fake-steam'),ttl=10)
async def main():
 task=asyncio.create_task(session.run())
 while session.state!='awaiting_end_confirmation':
  if task.done(): raise RuntimeError('session stopped early')
  await asyncio.sleep(.01)
 (root/'acknowledged').touch()
 await task
asyncio.run(main())
'''
    env = os.environ.copy()
    env['PYTHONPATH'] = str(source)
    controller = subprocess.Popen([sys.executable, '-c', code, str(tmp_path)], env=env, stderr=subprocess.PIPE)
    pids = []
    try:
        wait_for(tmp_path / 'acknowledged', controller)
        wait_for(game_pidfile, controller)
        pids = [int(companion_pidfile.read_text()), int(game_pidfile.read_text())]
        controller.kill()
        controller.wait(timeout=5)
        for pid in pids:
            os.kill(pid, 0)
        assert not socket_path.exists()  # Normal handoff had already closed the broker.
    finally:
        if controller.poll() is None:
            controller.kill()
            controller.wait(timeout=5)
        if not pids:
            for path in (companion_pidfile, game_pidfile):
                if path.exists():
                    pids.append(int(path.read_text()))
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if controller.stderr:
            controller.stderr.close()
