"""One run per library at a time: a lock the operating system holds on a file.

The system drops the lock when the process ends, however it ends, so a file left by a
killed run stops nobody. The process id in the file is only for the message: ids are
reused, so an id alone cannot tell whether the run is still alive.

Such locks are not always seen by another computer on a network drive, nor between
Windows and WSL, and versions before 1.1.0 hold none. The file therefore names the system
that wrote it, and only a file of this same system is taken over.
"""

import contextlib
import errno
import logging
import os
import platform
import re
import sys
import time

from .paths import check_regular

logger = logging.getLogger(__name__)

LOCK_NAME = ".humble-lock"
HELD = {errno.EACCES, errno.EAGAIN, errno.EDEADLK}
# Windows keeps others from reading a locked byte: lock one far behind the process id
LOCKED_BYTE = 1 << 20
OWNER = re.compile(r"([0-9]{1,10})(?: (\S{1,200}))?")  # "<process id> <system>"


class LibraryLocked(Exception):
    pass


def _this_system():
    return "-".join(f"{sys.platform} {platform.node()}".split())


def _try_lock(fd):
    """OSError with an errno in HELD when another process has the lock."""
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, LOCKED_BYTE, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


class Lock:
    def __init__(self, library):
        self.path = os.path.join(library, LOCK_NAME)
        self.fd = None

    def __enter__(self):
        for tries_left in reversed(range(40)):
            try:
                if self._acquire(last=not tries_left):
                    return self
            except PermissionError:
                # Windows: the file cannot be opened while a run that ends removes it
                if not tries_left:
                    raise
            time.sleep(0.05)
        raise LibraryLocked("Other runs keep starting and ending on this library")

    def _acquire(self, last):
        """False when the file was removed by a run that just ended, or was created by
        one that has not written its name yet: try again."""
        check_regular(self.path)
        flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd, created = (
                os.open(self.path, flags | os.O_CREAT | os.O_EXCL, 0o666),
                True,
            )
        except FileExistsError:
            try:
                fd, created = os.open(self.path, flags), False
            except FileNotFoundError:
                return False
        try:
            if created:
                # before the lock: a run that looks in between must not find it empty,
                # it would wait for a name while this one is refused and gone
                self._write(fd)
            try:
                _try_lock(fd)
            except OSError as e:
                if e.errno in HELD:
                    raise LibraryLocked(
                        f"Another run (process {self._owner(fd)}) is working on this "
                        "library. Wait until it ends, then start again"
                    ) from None
                # some network drives have no locks: then the file itself is the lock
                if not created:
                    raise self._unknown(fd) from None
            if not created:
                text = self._read(fd)
                if not text and not last:
                    os.close(fd)
                    return False
                owner = OWNER.fullmatch(text)
                if text and not (owner and owner[2] == _this_system()):
                    raise self._unknown(fd)
            if os.name != "nt" and not self._still_there(fd):
                os.close(fd)
                return False
            self._write(fd)
        except BaseException:
            with contextlib.suppress(OSError):
                os.close(fd)
            raise
        self.fd = fd
        return True

    def _still_there(self, fd):
        try:
            return os.path.samestat(os.fstat(fd), os.lstat(self.path))
        except FileNotFoundError:
            return False

    @staticmethod
    def _write(fd):
        os.lseek(fd, 0, os.SEEK_SET)
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()} {_this_system()}".encode())

    @staticmethod
    def _read(fd):
        os.lseek(fd, 0, os.SEEK_SET)
        return os.read(fd, 1000).decode("utf-8", "replace")

    def _owner(self, fd):
        m = OWNER.fullmatch(self._read(fd))
        return "?" if not m else f"{m[1]} on {m[2]}" if m[2] else m[1]

    def _unknown(self, fd):
        return LibraryLocked(
            f"{self.path} belongs to a run (process {self._owner(fd)}) on another "
            "system or of an older version, or this drive has no locks: whether it is "
            "still active cannot be told from here. If it is not, delete the file"
        )

    def __exit__(self, *exc):
        if os.name == "nt":  # an open file cannot be removed
            os.close(self.fd)
            # another run may have opened it by now: then it is that run's file
            with contextlib.suppress(FileNotFoundError, PermissionError):
                os.remove(self.path)
        else:  # removed while locked, so that nobody can lock it in between
            try:
                os.remove(self.path)
            except FileNotFoundError:
                pass
            except OSError as e:  # must not hide how the run went
                logger.warning("The lock file stays behind: %s", e)
            finally:
                with contextlib.suppress(OSError):
                    os.close(self.fd)
