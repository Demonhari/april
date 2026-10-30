"""Owner-only process lock shared by APRIL and its updater."""
from __future__ import annotations

import fcntl
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def owner_application_lock(home: Path) -> Iterator[None]:
    """Keep app launch and replacement mutually exclusive."""
    if home.is_symlink():
        raise RuntimeError("Symlinked APRIL application home is prohibited.")
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    if home.stat().st_uid != os.getuid():
        raise RuntimeError("Unexpected APRIL application-home owner.")
    home.chmod(0o700)
    lock_path = home / "application.lock"
    if lock_path.is_symlink():
        raise RuntimeError("Symlinked APRIL application lock is prohibited.")
    descriptor_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor_fd, "a+") as descriptor:
        metadata = os.fstat(descriptor.fileno())
        if metadata.st_uid != os.getuid() or metadata.st_nlink != 1:
            raise RuntimeError("Unsafe APRIL application lock ownership or hardlink.")
        os.fchmod(descriptor.fileno(), 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError(
                "APRIL is already running or being updated; quit it first."
            ) from exc
        try:
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
