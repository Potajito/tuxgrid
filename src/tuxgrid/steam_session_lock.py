"""A per-user, per-app live-session lock; no crash recovery is implied."""
from __future__ import annotations

import fcntl
import os
from pathlib import Path
import stat


class SteamSessionBusy(RuntimeError):
    """Another cooperating controller owns this app's session lock."""


class SteamSessionLock:
    """Hold a flock until closed. The regular lock file is intentionally retained."""
    def __init__(self, runtime_directory: Path, app_id: str):
        if not isinstance(app_id, str) or not app_id.isascii() or not app_id.isdecimal():
            raise ValueError("app ID must contain ASCII digits")
        if not runtime_directory.is_absolute():
            raise ValueError("runtime directory must be absolute")
        parent = runtime_directory.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
            raise ValueError("runtime directory must be private and owned by this user")
        path = runtime_directory / f"session-{app_id}.lock"
        flags = os.O_RDWR | os.O_CREAT | os.O_CLOEXEC
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(path, flags, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("session lock must be a private regular file owned by this user")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise SteamSessionBusy(f"a session for app {app_id} is already active") from exc
        except BaseException:
            os.close(fd)
            raise
        self._fd: int | None = fd
        self.runtime_directory = runtime_directory
        self.app_id = app_id

    def matches(self, runtime_directory: Path, app_id: str) -> bool:
        return self._fd is not None and self.runtime_directory == runtime_directory and self.app_id == app_id

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
