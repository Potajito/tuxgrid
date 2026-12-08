import os
from pathlib import Path
import subprocess
import sys

import pytest

from tuxgrid.steam_session_lock import SteamSessionBusy, SteamSessionLock


def test_locks_same_app_across_processes_and_keeps_file(tmp_path):
    lock = SteamSessionLock(tmp_path, "266410")
    path = tmp_path / "session-266410.lock"
    original = path.stat().st_ino
    code = ('from pathlib import Path\nfrom tuxgrid.steam_session_lock import SteamSessionLock, SteamSessionBusy\n'
            'import sys\ntry: SteamSessionLock(Path(sys.argv[1]), "266410")\n'
            'except SteamSessionBusy: sys.exit(17)\nsys.exit(0)\n')
    env = os.environ.copy()
    env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1] / 'src')
    try:
        result = subprocess.run([sys.executable, '-c', code, str(tmp_path)], env=env, timeout=5)
        assert result.returncode == 17
        other = SteamSessionLock(tmp_path, "1")
        other.close()
    finally:
        lock.close()
    assert path.exists() and path.stat().st_ino == original
    result = subprocess.run([sys.executable, '-c', code, str(tmp_path)], env=env, timeout=5)
    assert result.returncode == 0
    assert path.stat().st_ino == original


def test_rejects_symlink_nonprivate_file_and_directory(tmp_path):
    path = tmp_path / 'session-1.lock'
    victim = tmp_path / 'victim'
    victim.write_text('unchanged')
    path.symlink_to(victim)
    with pytest.raises(OSError):
        SteamSessionLock(tmp_path, '1')
    assert victim.read_text() == 'unchanged'
    path.unlink()
    path.write_text('')
    path.chmod(0o644)
    with pytest.raises(ValueError):
        SteamSessionLock(tmp_path, '1')
    path.unlink()
    tmp_path.chmod(0o755)
    with pytest.raises(ValueError):
        SteamSessionLock(tmp_path, '1')
