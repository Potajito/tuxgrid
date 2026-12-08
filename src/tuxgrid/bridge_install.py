#!/usr/bin/env python3
"""Install a host bridge to a private root with an atomic, rollbackable link."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
import venv

RELEASE = re.compile(r"[0-9a-f]{32}\Z")


def _private_directory(path: Path) -> None:
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(f"directory must be private and owned by this user: {path}")


def _link_target(release_id: str) -> Path:
    if not RELEASE.fullmatch(release_id):
        raise ValueError("invalid release ID")
    return Path("releases") / release_id / "bin" / "tuxgrid-bridge"


def _verify_existing_link(root: Path) -> None:
    link = root / "bridge"
    if not (link.exists() or link.is_symlink()):
        return
    if not link.is_symlink():
        raise FileExistsError(f"refusing to replace unmanaged path: {link}")
    target = Path(os.readlink(link))
    parts = target.parts
    if len(parts) != 4 or parts[0] != "releases" or parts[2:] != ("bin", "tuxgrid-bridge") or not RELEASE.fullmatch(parts[1]):
        raise FileExistsError(f"refusing to replace unmanaged symlink: {link}")


@contextmanager
def _install_lock(root: Path):
    lock = root / ".install.lock"
    fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
    try:
        yield
    finally:
        os.close(fd)
        lock.unlink()


def _smoke(bridge: Path) -> None:
    # Exercise argument preservation without relying on the installer's Python.
    # In an AppImage the installer itself may be running as a frozen executable.
    printf = shutil.which("printf")
    if not printf:
        raise RuntimeError("could not find printf for bridge smoke test")
    environment = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "LD_LIBRARY_PATH", "LD_PRELOAD",
                "QT_PLUGIN_PATH", "QML2_IMPORT_PATH"):
        environment.pop(key, None)
    with tempfile.TemporaryDirectory(prefix="tuxgrid-smoke-") as tmp:
        result = subprocess.run([str(bridge), "--socket", str(Path(tmp) / "absent"), "--",
                                 printf, "%s\\n", "a b", ""],
                                cwd=tmp, env=environment, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        if result.returncode or result.stdout != b"a b\n\n":
            raise RuntimeError("installed bridge smoke test failed")


def _activate(root: Path, release_id: str) -> None:
    _verify_existing_link(root)
    target = _link_target(release_id)
    executable = root / target
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError("release bridge is missing or not executable")
    _smoke(executable)
    temporary = root / (".bridge-" + uuid.uuid4().hex)
    try:
        os.symlink(str(target), temporary)
        os.replace(temporary, root / "bridge")
    finally:
        if temporary.is_symlink():
            temporary.unlink()


def install(root: Path, source: Path) -> str:
    if not root.is_absolute() or not source.is_absolute():
        raise ValueError("root and source must be absolute")
    if sys.version_info < (3, 13):
        raise RuntimeError("Python 3.13 or newer is required")
    _private_directory(root)
    _private_directory(root / "releases")
    with _install_lock(root):
        _verify_existing_link(root)
        release_id = uuid.uuid4().hex
        release_dir = root / "releases" / release_id
        release_dir.mkdir(mode=0o700)
        try:
            venv.EnvBuilder(with_pip=True).create(release_dir)
            environment = os.environ.copy()
            environment.pop("PYTHONPATH", None)
            environment.pop("PYTHONHOME", None)
            subprocess.run([str(release_dir / "bin" / "python"), "-m", "pip", "install", "--no-deps", str(source)],
                           check=True, env=environment, stdin=subprocess.DEVNULL)
            _activate(root, release_id)
        except BaseException:
            # If interrupted immediately after the atomic switch, removing the
            # release would leave the stable bridge link dangling.
            link = root / "bridge"
            if not (link.is_symlink() and os.readlink(link) == str(_link_target(release_id))):
                shutil.rmtree(release_dir)
            raise
    return release_id


def install_bundled(root: Path, bridge_source: Path) -> str:
    """Install a self-contained bridge executable shipped beside the AppImage."""
    if not root.is_absolute() or not bridge_source.is_absolute():
        raise ValueError("root and bundled bridge path must be absolute")
    if not bridge_source.is_file() or not os.access(bridge_source, os.X_OK):
        raise ValueError(f"bundled bridge is missing or not executable: {bridge_source}")
    _private_directory(root)
    _private_directory(root / "releases")
    with _install_lock(root):
        _verify_existing_link(root)
        release_id = uuid.uuid4().hex
        release_dir = root / "releases" / release_id
        binary_dir = release_dir / "bin"
        binary_dir.mkdir(parents=True, mode=0o700)
        try:
            installed_bridge = binary_dir / "tuxgrid-bridge"
            shutil.copyfile(bridge_source, installed_bridge)
            installed_bridge.chmod(0o700)
            _activate(root, release_id)
        except BaseException:
            # The active link may already have switched if an interruption
            # happened after os.replace in _activate.
            link = root / "bridge"
            if not (link.is_symlink() and os.readlink(link) == str(_link_target(release_id))):
                shutil.rmtree(release_dir)
            raise
    return release_id


def rollback(root: Path, release_id: str) -> None:
    if not root.is_absolute():
        raise ValueError("root must be absolute")
    _private_directory(root)
    _private_directory(root / "releases")
    with _install_lock(root):
        _activate(root, release_id)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    default_data = os.environ.get("XDG_DATA_HOME")
    data_dir = Path(default_data) if default_data and os.path.isabs(default_data) else Path.home() / ".local/share"
    parser.add_argument("--root", type=Path, default=data_dir / "tuxgrid", help="private host install directory")
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[2], help="local source checkout")
    parser.add_argument("--rollback", metavar="RELEASE_ID", help="reactivate a retained release")
    args = parser.parse_args()
    try:
        if args.rollback:
            rollback(args.root, args.rollback)
            release_id = args.rollback
        else:
            release_id = install(args.root, args.source)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"bridge installation failed: {error}\n")
    print(f"Bridge: {args.root / 'bridge'}\nRelease: {release_id}")
    print("Steam launch options and fallback configuration were not changed.")


if __name__ == "__main__":
    main()
