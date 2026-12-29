# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Cross-platform advisory file locking (POSIX fcntl.flock + Windows msvcrt.locking)."""

from __future__ import annotations

import errno
import os
from pathlib import Path
import sys
from typing import Optional

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows
    _fcntl = None  # type: ignore[assignment]

try:
    import msvcrt as _msvcrt
except ImportError:  # pragma: no cover - POSIX
    _msvcrt = None  # type: ignore[assignment]


def acquire_file_lock(fd: int, *, nonblocking: bool = False) -> None:
    """Acquire an exclusive advisory lock on open file descriptor ``fd``."""
    if _fcntl is not None:
        flags = _fcntl.LOCK_EX | (_fcntl.LOCK_NB if nonblocking else 0)
        _fcntl.flock(fd, flags)
        return
    if _msvcrt is not None:
        mode = _msvcrt.LK_NBLCK if nonblocking else _msvcrt.LK_LOCK
        pos: Optional[int] = None
        try:
            pos = os.lseek(fd, 0, os.SEEK_CUR)
            os.lseek(fd, 0, os.SEEK_SET)
        except OSError:
            pos = None
        try:
            _msvcrt.locking(fd, mode, 1)
        except OSError as exc:
            if nonblocking and exc.errno in (errno.EACCES, errno.EDEADLK, errno.EAGAIN):
                raise BlockingIOError(exc.errno, exc.strerror) from exc
            raise
        finally:
            if pos is not None:
                try:
                    os.lseek(fd, pos, os.SEEK_SET)
                except OSError:
                    pass


def release_file_lock(fd: int) -> None:
    """Release an advisory lock previously acquired on ``fd``."""
    if _fcntl is not None:
        _fcntl.flock(fd, _fcntl.LOCK_UN)
        return
    if _msvcrt is not None:
        pos: Optional[int] = None
        try:
            pos = os.lseek(fd, 0, os.SEEK_CUR)
            os.lseek(fd, 0, os.SEEK_SET)
        except OSError:
            pos = None
        try:
            _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            if pos is not None:
                try:
                    os.lseek(fd, pos, os.SEEK_SET)
                except OSError:
                    pass


def is_lock_file_held(lock_file: Path) -> bool:
    """Probe whether another process holds an exclusive lock on ``lock_file`` without keeping it."""
    try:
        if not lock_file.is_file():
            return False
    except OSError:
        return False
    fd = -1
    open_flags = os.O_RDONLY if sys.platform != "win32" else getattr(os, "O_RDWR", os.O_RDONLY)
    try:
        fd = os.open(str(lock_file), open_flags)
        try:
            acquire_file_lock(fd, nonblocking=True)
            release_file_lock(fd)
            return False
        except BlockingIOError:
            return True
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES):
                return True
            return False
    except PermissionError:
        return sys.platform == "win32"
    except OSError:
        return False
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


__all__ = [
    "acquire_file_lock",
    "is_lock_file_held",
    "release_file_lock",
]
