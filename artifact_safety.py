"""Small, shared helpers for safe artifact paths and atomic writes.

Research reports and generated content are untrusted, candidate-influenced
artifacts.  This module keeps their filesystem boundary deliberately narrow:

* paths must remain inside an explicit root after canonical resolution;
* symlink components are rejected rather than followed;
* files are opened with ``O_NOFOLLOW`` and must be regular files;
* writes use a unique same-directory temporary file, ``fsync``, and an atomic
  replacement instead of a predictable ``.tmp`` pathname.

The helpers intentionally do not provide a general "safe path" abstraction for
untrusted URLs or command arguments.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import stat
import tempfile
import time
from pathlib import Path

DEFAULT_LOCK_TIMEOUT = 10.0
_LOCK_POLL_INTERVAL = 0.05
_PRIVATE_FILE_MODE = 0o600
_PRIVATE_DIRECTORY_MODE = 0o700


class ArtifactPathError(ValueError):
    """Raised when an artifact path violates its containment boundary."""


class ArtifactLockTimeout(TimeoutError):
    """Raised when an artifact lock cannot be acquired within its timeout."""


def _absolute_without_final_resolve(path) -> Path:
    raw = Path(path).expanduser()
    if not raw.is_absolute():
        raw = Path.cwd() / raw
    return Path(os.path.abspath(os.fspath(raw)))


def _reject_symlink_components(path: Path, root: Path) -> None:
    """Reject a symlink at the target or below ``root``."""
    current = path
    while True:
        try:
            if current.is_symlink():
                raise ArtifactPathError(
                    f"Artifact path contains a symlink: {current}"
                )
        except OSError as error:
            raise ArtifactPathError(
                f"Artifact path cannot be inspected: {current}"
            ) from error
        if current == root or current.parent == current:
            break
        current = current.parent


def resolve_within(path, base_dir, *, require_regular=False):
    """Return a canonical path contained by ``base_dir``.

    The final path and every component below the canonical root must not be a
    symlink.  Parent traversal and symlink escapes therefore fail closed.
    """
    raw = _absolute_without_final_resolve(path)
    try:
        root = Path(base_dir).resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ArtifactPathError(
            f"Artifact root cannot be resolved: {base_dir}"
        ) from error
    try:
        resolved = raw.resolve(strict=False)
    except (OSError, RuntimeError) as error:
        raise ArtifactPathError(
            f"Artifact path cannot be resolved: {path}"
        ) from error
    if not resolved.is_relative_to(root):
        raise ArtifactPathError(
            f"Artifact path escapes its allowed root: {path}"
        )

    # Inspect the unresolved path from the canonical root downward.  A
    # symlink that resolves within the root is still rejected.
    relative = raw.relative_to(root) if raw.is_relative_to(root) else None
    if relative is None:
        # The raw spelling may contain ``..`` while the resolved target is
        # inside the root.  Walk from the root using the resolved components
        # and reject any symlink at the target itself.
        current = resolved
        while current != root and current.parent != current:
            if current.is_symlink():
                raise ArtifactPathError(
                    f"Artifact path contains a symlink: {current}"
                )
            current = current.parent
    else:
        current = raw
        _reject_symlink_components(current, root)

    if require_regular:
        try:
            mode = resolved.stat().st_mode
        except OSError as error:
            raise ArtifactPathError(
                f"Artifact file cannot be inspected: {path}"
            ) from error
        if not stat.S_ISREG(mode):
            raise ArtifactPathError(
                f"Artifact path is not a regular file: {path}"
            )
    return resolved


def read_bytes_within(path, base_dir, *, max_bytes=None):
    """Read one regular file without following its final symlink."""
    resolved = resolve_within(path, base_dir, require_regular=True)
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(str(resolved), flags)
    except OSError as error:
        raise ArtifactPathError(
            f"Artifact file cannot be opened safely: {path}"
        ) from error
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise ArtifactPathError(
                f"Artifact path is not a regular file: {path}"
            )
        if max_bytes is not None and opened.st_size > max_bytes:
            raise ArtifactPathError(
                f"Artifact file exceeds the allowed size: {path}"
            )
        chunks = []
        total = 0
        while True:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if max_bytes is not None and total > max_bytes:
                raise ArtifactPathError(
                    f"Artifact file exceeds the allowed size: {path}"
                )
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def atomic_write_bytes(path, payload, base_dir, *, mode=_PRIVATE_FILE_MODE):
    """Atomically write bytes inside ``base_dir`` using a unique temp file."""
    if not isinstance(payload, (bytes, bytearray)):
        raise TypeError("Artifact payload must be bytes.")
    target = _absolute_without_final_resolve(path)
    root_path = Path(base_dir).expanduser()
    if not root_path.is_absolute():
        root_path = Path.cwd() / root_path
    root_path = Path(os.path.abspath(os.fspath(root_path)))
    try:
        root_path.mkdir(parents=True, exist_ok=True, mode=_PRIVATE_DIRECTORY_MODE)
        os.chmod(root_path, _PRIVATE_DIRECTORY_MODE)
    except OSError as error:
        raise ArtifactPathError(
            f"Artifact root cannot be prepared: {root_path}"
        ) from error
    resolved = resolve_within(target, root_path, require_regular=False)
    if resolved.exists() and resolved.is_symlink():
        raise ArtifactPathError(
            f"Artifact target is a symlink: {path}"
        )

    parent = resolved.parent
    try:
        parent.mkdir(parents=True, exist_ok=True, mode=_PRIVATE_DIRECTORY_MODE)
        os.chmod(parent, _PRIVATE_DIRECTORY_MODE)
    except OSError as error:
        raise ArtifactPathError(
            f"Artifact directory cannot be prepared: {parent}"
        ) from error
    # Re-resolve after directory creation to catch a symlink swap.
    parent = resolve_within(parent, base_dir)
    if parent.is_symlink():
        raise ArtifactPathError(
            f"Artifact directory is a symlink: {parent}"
        )

    descriptor = None
    temporary = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{resolved.name}.",
            suffix=".tmp",
            dir=os.fspath(parent),
        )
        temporary = Path(temporary_name)
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = None
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, resolved)
        temporary = None
        try:
            directory_descriptor = os.open(parent, os.O_RDONLY)
            try:
                os.fsync(directory_descriptor)
            finally:
                os.close(directory_descriptor)
        except OSError:
            pass
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    return resolved


def atomic_write_text(path, text, base_dir, *, mode=_PRIVATE_FILE_MODE):
    """Atomically write UTF-8 text inside ``base_dir``."""
    if not isinstance(text, str):
        raise TypeError("Artifact text must be a string.")
    return atomic_write_bytes(
        path,
        text.encode("utf-8"),
        base_dir,
        mode=mode,
    )


@contextlib.contextmanager
def artifact_lock(path, timeout=None):
    """Acquire a bounded cross-process lock for one artifact family."""
    if timeout is None:
        timeout = DEFAULT_LOCK_TIMEOUT
    try:
        timeout = float(timeout)
    except (TypeError, ValueError) as error:
        raise ValueError("Artifact lock timeout must be numeric.") from error
    if timeout < 0:
        raise ValueError("Artifact lock timeout cannot be negative.")

    lock_path = Path(path).expanduser()
    lock_path.parent.mkdir(parents=True, exist_ok=True, mode=_PRIVATE_DIRECTORY_MODE)
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(lock_path, flags, _PRIVATE_FILE_MODE)
    try:
        os.fchmod(descriptor, _PRIVATE_FILE_MODE)
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as error:
                if time.monotonic() >= deadline:
                    raise ArtifactLockTimeout(
                        f"Could not acquire artifact lock within {timeout}s."
                    ) from error
                time.sleep(_LOCK_POLL_INTERVAL)
        yield
    finally:
        os.close(descriptor)
