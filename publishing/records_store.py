"""Shared durable, fail-closed persistence helpers for publishing records.

This is the single implementation of the two primitives every publishing
reader/writer must use:

- :func:`records_lock` — a bounded cross-process ``flock`` guarding a whole
  read-modify-write transaction. Failure to acquire fails closed.
- :func:`atomic_durable_write_json` — same-directory temporary file, flush +
  fsync of its contents, atomic replace, then fsync of the parent directory
  so the rename survives a power loss. Readers never see a partial file.

Callers hold ``records_lock(records_path)`` for the entire transaction that
includes an :func:`atomic_durable_write_json(records_path, ...)` call. The
OS releases the flock automatically if a holder dies, so a crash cannot
leave a permanent lock. No network, device or publishing action occurs here.
"""

import contextlib
import fcntl
import json
import os
import stat
import time
from pathlib import Path

DEFAULT_RECORDS_LOCK_TIMEOUT = 10.0
_LOCK_POLL_INTERVAL = 0.05
_PRIVATE_FILE_MODE = 0o600
_PRIVATE_DIRECTORY_MODE = 0o700


def ensure_private_directory(path):
    """Create a private directory and enforce owner-only permissions."""
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True, mode=_PRIVATE_DIRECTORY_MODE)
    try:
        os.chmod(directory, _PRIVATE_DIRECTORY_MODE)
    except OSError:
        # Some Android filesystems do not support chmod. The caller still
        # receives an explicit file-mode guarantee below where supported.
        pass
    return directory


def open_private_lock_file(path):
    """Open a new or existing lock file without following a symlink."""
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, _PRIVATE_FILE_MODE)
    try:
        os.fchmod(descriptor, _PRIVATE_FILE_MODE)
    except OSError:
        os.close(descriptor)
        raise
    return os.fdopen(descriptor, "a+", encoding="utf-8")


def records_lock_path_for(records_path):
    """Return the lock file guarding read-modify-write on ``records_path``.

    The path deliberately matches the publishing publisher's convention
    (``<parent>/locks/publishing_records.lock``) so readers, writers and the
    publisher all contend on the very same kernel lock.
    """
    return Path(records_path).parent / "locks" / "publishing_records.lock"


@contextlib.contextmanager
def records_lock(records_path, timeout=None):
    """Exclusive cross-process lock for a records transaction.

    Acquisition is bounded (``DEFAULT_RECORDS_LOCK_TIMEOUT`` by default) and
    fails closed with :class:`TimeoutError` (an ``OSError`` subclass) when
    the deadline expires — a transaction never proceeds without the lock.
    """
    if timeout is None:
        timeout = DEFAULT_RECORDS_LOCK_TIMEOUT
    lock_path = records_lock_path_for(records_path)
    ensure_private_directory(lock_path.parent)
    try:
        handle = open_private_lock_file(lock_path)
    except OSError as error:
        raise OSError(
            f"Publishing records lock is unavailable: {lock_path}"
        ) from error
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        "Could not acquire the publishing records lock "
                        f"within {timeout}s."
                    ) from None
                time.sleep(_LOCK_POLL_INTERVAL)
        yield
    finally:
        handle.close()


def atomic_durable_write_json(path, data):
    """Durably replace ``path`` with owner-only JSON.

    Writes a same-directory temporary file, flushes and fsyncs its contents,
    atomically renames it over ``path``, then fsyncs the parent directory.
    The target and temporary files are explicitly mode ``0600`` and the
    containing directory is mode ``0700`` regardless of the ambient umask.
    Symlinks and other non-regular targets are rejected rather than followed.
    On any error the temporary file is removed and the original is left
    untouched. Callers must hold :func:`records_lock` for the transaction.
    """
    path = Path(path)
    ensure_private_directory(path.parent)
    try:
        target_stat = path.lstat()
    except FileNotFoundError:
        target_stat = None
    if target_stat is not None and not stat.S_ISREG(target_stat.st_mode):
        raise OSError(f"Publishing state target is not a regular file: {path}")

    temporary = path.with_suffix(".json.tmp")
    try:
        temporary_stat = temporary.lstat()
    except FileNotFoundError:
        temporary_stat = None
    if temporary_stat is not None:
        if not stat.S_ISREG(temporary_stat.st_mode):
            raise OSError(
                f"Publishing state temporary path is not a regular file: {temporary}"
            )
        temporary.unlink()

    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = None
    try:
        descriptor = os.open(temporary, flags, _PRIVATE_FILE_MODE)
        os.fchmod(descriptor, _PRIVATE_FILE_MODE)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            descriptor = None
            stream.write(json.dumps(data, indent=2, ensure_ascii=False))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        try:
            os.chmod(path, _PRIVATE_FILE_MODE)
        except OSError:
            pass
        # The file fsync above covers contents only; fsync the directory so
        # the rename itself is durable after a power loss.
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except BaseException:
        if descriptor is not None:
            os.close(descriptor)
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass
        raise
