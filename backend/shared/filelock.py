"""A lock file that works on macOS, Linux and Windows."""

from __future__ import annotations

import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

if sys.platform == "win32":
    import msvcrt

    def _lock(fd: int) -> None:
        # LK_LOCK gives up after ten tries a second apart, so wait as long as flock would.
        while True:
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                time.sleep(0.02)

    def _unlock(fd: int) -> None:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


@contextmanager
def locked(path: Path) -> Iterator[None]:
    with open(path, "a+b") as lock_file:
        lock_file.seek(0)  # Windows locks from the current position
        _lock(lock_file.fileno())
        try:
            yield
        finally:
            lock_file.seek(0)
            _unlock(lock_file.fileno())


def replace_file(source: str | Path, target: Path) -> None:
    """os.replace, but on Windows wait for someone who is just reading the target."""
    attempts = 40 if sys.platform == "win32" else 1
    for attempt in range(attempts):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.05)
