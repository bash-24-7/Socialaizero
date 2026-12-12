"""Shared, locked persistence for the candidate store.

The candidate store is a JSON list shared by collection, trend review,
research, evidence verification, and content generation.  Those stages can
run in different processes, so a read followed by an unlocked whole-file
write can silently lose another process' updates.

This module provides the single persistence boundary used by those stages:

* one bounded, cross-process ``flock`` per candidate-store directory;
* fail-closed reads for corrupt, non-list, or malformed stores;
* same-directory, atomic replacement with an owner-only temporary file;
* read-modify-write transactions that re-read the current store while the
  lock is held, preventing lost updates.

A failed transaction never replaces the live store.  In particular, invalid
JSON, a JSON object instead of a list, malformed entries, serialization
errors, and replace errors leave the original bytes untouched.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
import time
from copy import deepcopy
from pathlib import Path

DEFAULT_LOCK_TIMEOUT = 10.0
_LOCK_POLL_INTERVAL = 0.05
_PRIVATE_FILE_MODE = 0o600
_PRIVATE_DIRECTORY_MODE = 0o700
_LOCK_FILE_NAME = "candidate_store.lock"


class CandidateStoreError(RuntimeError):
    """Raised when a candidate store cannot be safely read or updated."""


class CandidateStoreFormatError(CandidateStoreError, ValueError):
    """Raised when an existing candidate store has an invalid shape."""


class CandidateStoreUnavailable(CandidateStoreError, TimeoutError):
    """Raised when the shared candidate-store lock cannot be acquired."""


REMOVE = object()
"""Sentinel accepted by field-removal APIs (not JSON serializable)."""


def _canonical_path(path) -> Path:
    """Return an absolute path without following a final symlink.

    Parent symlinks are resolved so aliases to the same directory share one
    lock.  The final component is intentionally not resolved: a symlink used
    as the store must be rejected rather than followed.
    """
    raw = Path(path).expanduser()
    if not raw.is_absolute():
        raw = Path.cwd() / raw
    raw = Path(os.path.abspath(os.fspath(raw)))
    try:
        parent = raw.parent.resolve(strict=False)
    except (OSError, RuntimeError):
        parent = raw.parent
    return parent / raw.name


def candidate_lock_path(path) -> Path:
    """Return the one shared lock path guarding ``path``."""
    return _canonical_path(path).parent / "locks" / _LOCK_FILE_NAME


# Compatibility aliases with the naming convention used by other stores.
lock_path_for = candidate_lock_path
candidate_store_lock_path = candidate_lock_path


def _ensure_private_directory(path) -> Path:
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True, mode=_PRIVATE_DIRECTORY_MODE)
    try:
        os.chmod(directory, _PRIVATE_DIRECTORY_MODE)
    except OSError:
        # Some Android filesystems do not implement chmod.  The lock and
        # store files still receive an explicit owner-only mode below.
        pass
    return directory


def _open_private_lock_file(path):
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


@contextlib.contextmanager
def candidate_store_lock(path, timeout=None):
    """Acquire the bounded exclusive inter-process candidate-store lock.

    The kernel releases the lock if a holder exits or crashes.  Failure to
    acquire it fails closed with :class:`CandidateStoreUnavailable`; no
    unlocked fallback exists.
    """
    if timeout is None:
        timeout = DEFAULT_LOCK_TIMEOUT
    try:
        timeout = float(timeout)
    except (TypeError, ValueError) as error:
        raise ValueError("Candidate-store lock timeout must be numeric.") from error
    if timeout < 0:
        raise ValueError("Candidate-store lock timeout cannot be negative.")

    lock_path = candidate_lock_path(path)
    _ensure_private_directory(lock_path.parent)
    try:
        handle = _open_private_lock_file(lock_path)
    except OSError as error:
        raise CandidateStoreUnavailable(
            f"Candidate-store lock is unavailable: {lock_path}"
        ) from error

    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as error:
                if time.monotonic() >= deadline:
                    raise CandidateStoreUnavailable(
                        "Could not acquire the candidate-store lock within "
                        f"{timeout}s."
                    ) from error
                time.sleep(_LOCK_POLL_INTERVAL)
        yield
    finally:
        # Closing the descriptor releases flock, including on exceptions.
        handle.close()


# Short aliases for callers that prefer the generic spellings.
candidate_lock = candidate_store_lock
locked_candidate_store = candidate_store_lock
lock = candidate_store_lock


def _validate_candidate_records(records, path=None):
    if not isinstance(records, list):
        suffix = f": {path}" if path is not None else ""
        raise CandidateStoreFormatError(
            f"Candidate store must contain a JSON list{suffix}."
        )
    suffix = f": {path}" if path is not None else ""
    seen_ids = {}
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise CandidateStoreFormatError(
                "Candidate store contains a non-object record"
                f"{suffix} (index {index})."
            )
        if "candidate_id" not in record:
            # Legacy records without an identifier are backfilled by the
            # persistence boundary; they cannot collide with an explicit ID.
            continue
        candidate_id = record.get("candidate_id")
        if not _valid_candidate_id(candidate_id):
            raise CandidateStoreFormatError(
                "Candidate store contains a record with an invalid candidate_id"
                f"{suffix} (index {index})."
            )
        normalized = candidate_id.strip()
        if normalized in seen_ids:
            raise CandidateStoreFormatError(
                "Candidate store contains duplicate candidate_id"
                f"{suffix} ({normalized!r} at indexes "
                f"{seen_ids[normalized]} and {index})."
            )
        seen_ids[normalized] = index
    return records


def _reject_nonstandard_constant(value):
    raise ValueError(f"Non-standard JSON constant: {value}")


def _read_candidates_unlocked(path, *, missing_ok=True, include_digest=False):
    path = _canonical_path(path)
    try:
        path_stat = path.lstat()
    except FileNotFoundError:
        if missing_ok:
            return ([], None) if include_digest else []
        raise
    except OSError as error:
        raise CandidateStoreError(
            f"Candidate store is unreadable: {path}"
        ) from error

    if not stat.S_ISREG(path_stat.st_mode):
        raise CandidateStoreError(
            f"Candidate store target is not a regular file: {path}"
        )

    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise CandidateStoreError(
            f"Candidate store cannot be opened safely: {path}"
        ) from error
    try:
        opened_stat = os.fstat(descriptor)
        if not stat.S_ISREG(opened_stat.st_mode):
            raise CandidateStoreError(
                f"Candidate store target is not a regular file: {path}"
            )
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = -1
            raw_bytes = stream.read()
    except CandidateStoreError:
        raise
    except (OSError, UnicodeError) as error:
        raise CandidateStoreError(
            f"Candidate store cannot be read safely: {path}"
        ) from error
    finally:
        if descriptor != -1:
            os.close(descriptor)

    try:
        raw = raw_bytes.decode("utf-8")
    except UnicodeError as error:
        raise CandidateStoreFormatError(
            f"Candidate store is not valid UTF-8: {path}"
        ) from error

    try:
        records = json.loads(raw, parse_constant=_reject_nonstandard_constant)
    except (json.JSONDecodeError, ValueError) as error:
        raise CandidateStoreFormatError(
            f"Candidate store contains invalid JSON: {path}"
        ) from error
    records = _validate_candidate_records(records, path)
    if include_digest:
        # The digest covers the exact stored bytes.  Hashing the decoded text
        # would collapse CRLF and LF stores onto one digest and would no
        # longer prove which bytes a downstream stage inspected.
        return records, hashlib.sha256(raw_bytes).hexdigest()
    return records


def load_candidates(path, *, missing_ok=True):
    """Load and validate candidates under the shared lock.

    A missing store is an empty store when ``missing_ok`` is true.  Existing
    corrupt, non-list, or malformed stores raise and are never modified.
    """
    with candidate_store_lock(path):
        try:
            return _read_candidates_unlocked(path, missing_ok=missing_ok)
        except FileNotFoundError:
            raise


def load_candidates_snapshot(path, *, missing_ok=True):
    """Return one locked candidate snapshot and its exact file digest.

    Both values are captured while the shared candidate-store lock is held,
    so callers can bind stage evidence to the same bytes they inspected.
    """
    with candidate_store_lock(path):
        try:
            return _read_candidates_unlocked(
                path, missing_ok=missing_ok, include_digest=True
            )
        except FileNotFoundError:
            raise


# Read aliases retained for convenient use by stage modules.
read_candidates = load_candidates
load_candidate_store = load_candidates
read_candidate_store = load_candidates


def _serialize_candidates(records, path=None):
    _validate_candidate_records(records, path)
    try:
        return json.dumps(
            records,
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as error:
        raise CandidateStoreFormatError(
            "Candidate store contains data that cannot be serialized safely."
        ) from error


def _atomic_write_candidates_unlocked(path, records):
    """Atomically write while the caller holds the candidate-store lock."""
    path = _canonical_path(path)
    serialized = _serialize_candidates(records, path)

    try:
        target_stat = path.lstat()
    except FileNotFoundError:
        target_stat = None
    except OSError as error:
        raise CandidateStoreError(
            f"Candidate store target cannot be inspected: {path}"
        ) from error
    if target_stat is not None and not stat.S_ISREG(target_stat.st_mode):
        raise CandidateStoreError(
            f"Candidate store target is not a regular file: {path}"
        )

    parent = _ensure_private_directory(path.parent)
    descriptor = None
    temporary = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=os.fspath(parent),
        )
        temporary = Path(temporary_name)
        os.fchmod(descriptor, _PRIVATE_FILE_MODE)
        # Write the exact UTF-8 bytes so the on-disk digest is reproducible
        # and never depends on platform newline translation.
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = None
            stream.write(serialized.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None

        # The rename is already committed.  A directory fsync is best-effort
        # because reporting failure after os.replace() would incorrectly tell
        # the caller that the original bytes were preserved.
        directory_flags = os.O_RDONLY
        if hasattr(os, "O_DIRECTORY"):
            directory_flags |= os.O_DIRECTORY
        try:
            directory_descriptor = os.open(parent, directory_flags)
            try:
                os.fsync(directory_descriptor)
            finally:
                os.close(directory_descriptor)
        except OSError:
            pass
    except BaseException:
        if descriptor is not None:
            os.close(descriptor)
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass
        raise


def write_candidates(path, records):
    """Atomically replace a candidate store under the shared lock.

    This is the compatibility/full-replacement primitive.  Concurrent
    read-modify-write callers should use :func:`mutate_candidates`,
    :func:`merge_candidates`, or :func:`patch_candidate` instead.
    """
    _validate_candidate_records(records, path)
    with candidate_store_lock(path):
        # Validate the current store before replacing it.  A corrupt or
        # non-list store is evidence, not an empty file to overwrite.
        current_records = _read_candidates_unlocked(path, missing_ok=True)
        for record in records:
            current_index = find_candidate_index(current_records, record)
            if current_index is None:
                continue
            current = current_records[current_index]
            _reject_claim_mutation(
                current,
                record,
                source="candidate store replacement",
            )
            if (
                current.get("candidate_claim_sha256") is not None
                and record.get("candidate_claim_sha256") is None
            ):
                record["candidate_claim_sha256"] = current[
                    "candidate_claim_sha256"
                ]
        for record in records:
            _bind_record_claim(record)
        _atomic_write_candidates_unlocked(path, records)


# Persistence aliases.
save_candidates = write_candidates
atomic_write_candidates = write_candidates
write_candidate_store = write_candidates


def mutate_candidates(path, mutator):
    """Run a locked read-modify-write transaction on the candidate store.

    ``mutator`` receives the current list and may mutate it in place.  Its
    return value is passed through unchanged.  The current list is read only
    after the lock is acquired, so concurrent additions cannot be lost.  If
    the callback raises or persistence fails, the original store bytes are
    left untouched.
    """
    if not callable(mutator):
        raise TypeError("Candidate-store mutator must be callable.")

    with candidate_store_lock(path):
        records = _read_candidates_unlocked(path, missing_ok=True)
        original = deepcopy(records)
        result = mutator(records)
        _validate_candidate_records(records, path)
        for record in records:
            current_index = find_candidate_index(original, record)
            if current_index is not None:
                current = original[current_index]
                _reject_claim_mutation(
                    current,
                    record,
                    source="candidate store mutation",
                )
                if (
                    current.get("candidate_claim_sha256") is not None
                    and record.get("candidate_claim_sha256") is None
                ):
                    raise CandidateStoreFormatError(
                        "Cannot remove a bound candidate claim digest."
                    )
            # Every persistence boundary binds complete legacy candidates and
            # re-verifies already-bound claims.  This makes the claim digest a
            # property of the stored bytes rather than an optional field that
            # a later stage might forget to add.
            _bind_record_claim(record)
        if records != original:
            _atomic_write_candidates_unlocked(path, records)
        return result


def compute_candidate_id(author, text) -> str:
    """Return the stable candidate ID for an author/text identity."""
    identity = json.dumps(
        [str(author or ""), str(text or "")],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return "cand_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]


def _valid_candidate_id(value):
    return isinstance(value, str) and bool(value.strip())


# The canonical claim binding covers the exact captured identity as well as
# the text.  Stage/status fields are intentionally excluded so research,
# evidence, and generation state may advance without changing the claim.
CANDIDATE_CLAIM_FIELDS = (
    "candidate_id",
    "author",
    "author_handle",
    "text",
    "post_url",
    "source_url",
    "url",
    "status_id",
    "platform",
    "platform_domain",
    "publisher_domain",
    "fingerprint",
)

# Once a candidate is bound, every field covered by the digest is immutable.
# This includes optional identity fields: adding a URL or publisher domain
# after binding would otherwise change the claim digest while leaving the
# recorded digest stale.
IMMUTABLE_CLAIM_FIELDS = CANDIDATE_CLAIM_FIELDS + (
    "candidate_claim_sha256",
)

_CLAIM_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")


def _normalized_claim_value(value):
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def candidate_claim_binding(record):
    """Return the canonical, digest-only binding for one captured claim."""
    if not isinstance(record, dict):
        raise CandidateStoreFormatError(
            "Candidate claim binding requires an object."
        )
    return {
        field: _normalized_claim_value(record.get(field))
        for field in CANDIDATE_CLAIM_FIELDS
    }


def candidate_claim_sha256(record):
    """Return the SHA-256 digest of the exact captured candidate claim."""
    binding = candidate_claim_binding(record)
    serialized = json.dumps(
        binding,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _valid_claim_digest(value):
    return isinstance(value, str) and bool(_CLAIM_DIGEST_RE.fullmatch(value))


def candidate_claim_identity_complete(record):
    """Return whether a record has the minimum captured claim identity."""
    if not isinstance(record, dict):
        return False
    return all(
        isinstance(record.get(field), str) and bool(record.get(field).strip())
        for field in ("candidate_id", "author", "text")
    )


def bind_candidate_claim(record, *, require_complete=False):
    """Populate or verify one candidate's canonical claim digest.

    A missing digest is populated only when the captured identity is
    complete.  An existing digest is never trusted: it must exactly match a
    freshly computed digest of the current canonical claim fields.
    """
    if not isinstance(record, dict):
        raise CandidateStoreFormatError(
            "Candidate claim binding requires an object."
        )

    expected = candidate_claim_sha256(record)
    recorded = record.get("candidate_claim_sha256")
    if recorded is not None:
        if not _valid_claim_digest(recorded) or recorded != expected:
            raise CandidateStoreFormatError(
                "Candidate claim digest does not match the captured claim."
            )
        return expected

    if not candidate_claim_identity_complete(record):
        if require_complete:
            raise CandidateStoreFormatError(
                "Candidate claim identity is incomplete."
            )
        return None

    record["candidate_claim_sha256"] = expected
    return expected


def _reject_claim_mutation(current, updates, *, source="candidate update"):
    """Fail closed when a stage tries to rewrite an immutable claim field."""
    if not isinstance(current, dict) or not isinstance(updates, dict):
        return
    recorded = current.get("candidate_claim_sha256")
    if recorded is None:
        return
    if not _valid_claim_digest(recorded):
        raise CandidateStoreFormatError(
            f"Stored candidate claim digest is invalid through {source}."
        )
    for field in IMMUTABLE_CLAIM_FIELDS:
        if field not in updates:
            continue
        existing = current.get(field)
        incoming = updates.get(field)
        if incoming != existing:
            raise CandidateStoreFormatError(
                f"Cannot change immutable candidate {field} through {source}."
            )


def _bind_record_claim(record):
    """Populate a missing digest when possible and verify an existing one."""
    return bind_candidate_claim(record)


def _identity_tuple(record):
    if not isinstance(record, dict):
        return None
    author = record.get("author")
    text = record.get("text")
    if not (
        isinstance(author, str)
        and author.strip()
        and isinstance(text, str)
        and text.strip()
    ):
        return None
    return author, text


def candidate_identity(record):
    """Return the stable lookup identity for a candidate record."""
    identity = _identity_tuple(record)
    if identity is None:
        return None
    return "identity", identity[0], identity[1]


def find_candidate_index(records, target):
    """Find a target candidate by ID first, then by author/text identity."""
    if not isinstance(records, list):
        raise CandidateStoreFormatError("Candidate records must be a list.")
    if isinstance(target, str):
        target = {"candidate_id": target}
    if not isinstance(target, dict):
        return None

    target_id = target.get("candidate_id")
    if _valid_candidate_id(target_id):
        wanted = target_id.strip()
        for index, record in enumerate(records):
            if not isinstance(record, dict):
                continue
            current_id = record.get("candidate_id")
            if _valid_candidate_id(current_id) and current_id.strip() == wanted:
                return index

    identity = _identity_tuple(target)
    if identity is None:
        return None
    for index, record in enumerate(records):
        if isinstance(record, dict) and _identity_tuple(record) == identity:
            return index
    return None


def get_candidate(path, target):
    """Return a current candidate by ID or author/text identity."""
    with candidate_store_lock(path):
        records = _read_candidates_unlocked(path, missing_ok=True)
        index = find_candidate_index(records, target)
        if index is None:
            return None
        return deepcopy(records[index])


def get_candidate_snapshot(path, target):
    """Return one candidate and the exact store digest from one locked read.

    The candidate fields and digest therefore describe the same bytes even if
    another process updates the store immediately after this call returns.
    """
    with candidate_store_lock(path):
        records, digest = _read_candidates_unlocked(
            path, missing_ok=True, include_digest=True
        )
        index = find_candidate_index(records, target)
        if index is None:
            return None, digest
        return deepcopy(records[index]), digest


def ensure_candidate_claim_binding(path, target):
    """Bind one legacy candidate to its current claim before downstream use.

    The operation is compare-and-set inside the shared store lock.  It
    returns the locked candidate and canonical claim digest.  Existing
    digests are verified but never rewritten.
    """
    with candidate_store_lock(path):
        records = _read_candidates_unlocked(path, missing_ok=True)
        index = find_candidate_index(records, target)
        if index is None:
            return None, None
        current = records[index]
        recorded = current.get("candidate_claim_sha256")
        digest = bind_candidate_claim(current, require_complete=True)

        # A locked write is also the durable backfill boundary.  Bind every
        # other complete legacy candidate in the same atomic replacement so
        # no later stage can consume an unbound record from this store.
        changed = False
        for record in records:
            before = record.get("candidate_claim_sha256")
            _bind_record_claim(record)
            if before is None and record.get("candidate_claim_sha256") is not None:
                changed = True
        if recorded is None or changed:
            _atomic_write_candidates_unlocked(path, records)
        return deepcopy(current), digest


def backfill_candidate_claim_digests(path):
    """Populate missing claim digests for complete legacy candidates.

    Existing IDs and claims are not changed.  A stored digest that does not
    match its candidate is treated as corruption and fails without changing
    the store.
    """
    assigned = []

    def apply(records):
        for index, record in enumerate(records):
            if not isinstance(record, dict):
                continue
            recorded = record.get("candidate_claim_sha256")
            digest = bind_candidate_claim(record)
            if digest is None:
                continue
            if recorded is None:
                assigned.append({
                    "index": index,
                    "candidate_claim_sha256": digest,
                })
        return assigned

    return mutate_candidates(path, apply)


def merge_candidates(path, candidates, *, add_missing=False):
    """Merge candidate dictionaries into the current store without lost updates.

    Existing records are matched by candidate ID first and author/text second.
    Existing valid candidate IDs are preserved.  Unknown incoming records are
    ignored unless ``add_missing`` is true.
    """
    if not isinstance(candidates, list):
        raise CandidateStoreFormatError("Candidates to merge must be a list.")
    for candidate in candidates:
        if not isinstance(candidate, dict):
            raise CandidateStoreFormatError(
                "Candidates to merge must contain only objects."
            )

    updated = 0

    def apply(records):
        nonlocal updated
        for incoming in candidates:
            index = find_candidate_index(records, incoming)
            if index is None:
                if add_missing:
                    records.append(deepcopy(incoming))
                    updated += 1
                continue
            current = records[index]
            merged = dict(current)
            _reject_claim_mutation(
                current,
                incoming,
                source="candidate merge",
            )
            merged.update(deepcopy(incoming))
            current_id = current.get("candidate_id")
            if _valid_candidate_id(current_id):
                merged["candidate_id"] = current_id
            _bind_record_claim(merged)
            records[index] = merged
            updated += 1
        return updated

    return mutate_candidates(path, apply)


def append_candidates(path, candidates):
    """Append candidates that are not already present in the current store."""
    if not isinstance(candidates, list):
        raise CandidateStoreFormatError("Candidates to append must be a list.")

    added = 0

    def apply(records):
        nonlocal added
        for incoming in candidates:
            if not isinstance(incoming, dict):
                raise CandidateStoreFormatError(
                    "Candidates to append must contain only objects."
                )
            if find_candidate_index(records, incoming) is not None:
                continue
            candidate = deepcopy(incoming)
            _bind_record_claim(candidate)
            records.append(candidate)
            added += 1
        return added

    return mutate_candidates(path, apply)


def upsert_candidate(path, candidate):
    """Insert or merge one candidate in a locked transaction."""
    return merge_candidates(path, [candidate], add_missing=True)


def patch_candidate(
    path,
    target,
    updates=None,
    *,
    remove=(),
    expected=None,
    add_missing=False,
):
    """Patch only the fields owned by one stage, without replacing the store.

    ``target`` identifies an existing record by candidate ID or author/text.
    ``updates`` is a mapping of fields to write.  ``remove`` names fields to
    delete.  ``expected`` optionally supplies compare-and-set field values;
    when they no longer match, no update is made and ``None`` is returned.

    Unknown records are ignored unless ``add_missing`` is explicitly true.
    The returned value is the updated record, or ``None`` when no record was
    changed.
    """
    if updates is None:
        updates = {}
    if not isinstance(updates, dict):
        raise TypeError("Candidate-store updates must be a mapping.")
    if isinstance(remove, str):
        remove = (remove,)
    remove = tuple(remove or ())
    if expected is not None and not isinstance(expected, dict):
        raise TypeError("Candidate-store expected values must be a mapping.")

    result = None

    def apply(records):
        nonlocal result
        index = find_candidate_index(records, target)
        if index is None:
            if not add_missing:
                return None
            if not isinstance(target, dict):
                return None
            merged = deepcopy(target)
            current_id = merged.get("candidate_id")
        else:
            current = records[index]
            if expected is not None:
                for field, wanted in expected.items():
                    if current.get(field) != wanted:
                        return None
            merged = dict(current)
            current_id = current.get("candidate_id")

        if index is not None:
            _reject_claim_mutation(
                current,
                updates,
                source="candidate patch",
            )
            if current.get("candidate_claim_sha256") is not None:
                forbidden_removals = set(remove).intersection(
                    IMMUTABLE_CLAIM_FIELDS
                )
                if forbidden_removals:
                    raise CandidateStoreFormatError(
                        "Cannot remove bound candidate claim field(s): "
                        + ", ".join(sorted(forbidden_removals))
                    )
        merged.update(deepcopy(updates))
        for field in remove:
            merged.pop(field, None)

        # A valid ID already in the store is authoritative.  If the stored
        # record is legacy and the target supplies an ID, retain that ID.
        if _valid_candidate_id(current_id):
            merged["candidate_id"] = current_id
        elif isinstance(target, dict):
            target_id = target.get("candidate_id")
            if _valid_candidate_id(target_id):
                merged.setdefault("candidate_id", target_id)

        if index is None:
            records.append(merged)
        else:
            records[index] = merged
        _bind_record_claim(merged)
        result = deepcopy(merged)
        return result

    mutate_candidates(path, apply)
    return result


# Compatibility spellings used by some callers.
update_candidate = patch_candidate
update_candidate_store = patch_candidate
