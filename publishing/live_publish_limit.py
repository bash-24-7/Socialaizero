"""Durable, fail-closed global one-post live publishing limit (G1).

For a future explicitly authorized live-test run, at most ONE candidate
may cross the live publishing boundary. The limit is a durable
reservation written BEFORE any Android publishing interaction:

- The first ``reserve_live_publish`` call creates the reservation under
  an exclusive cross-process flock; concurrent invocations cannot bypass
  it (exactly one winner).
- Any existing reservation blocks every later attempt, regardless of its
  outcome status. A failure or uncertain result NEVER silently releases
  the reservation: only an explicit, confirmed human reconciliation
  (``reconcile_reservation(confirm=True)``) frees the slot, and the
  previous reservation is archived to a history file first.
- Missing state means a fresh installation (first reservation allowed).
  Corrupt or unreadable state fails closed and is preserved untouched.
- Dry-run code paths simply never call ``reserve_live_publish``; they
  cannot consume the live reservation.

Lock ordering across the publishing subsystem: per-candidate lock ->
records lock OR live-limit lock. The records lock and the live-limit
lock are never held at the same time (no deadlock).

The reservation file lives beside the publishing records so test
isolation that relocates the records file also relocates the limit.
"""

import contextlib
import fcntl
import hashlib
import importlib
import json
import logging
import os
import time
from datetime import date, datetime, timezone
from pathlib import Path

import logical_day
from ai.content_writer import BASE_DIR
from publishing import records_store

DEFAULT_RECORDS_FILE = BASE_DIR / "output" / "publishing" / "publishing_records.json"

STATUS_RESERVED = "RESERVED"
STATUS_COMPLETED = "COMPLETED"
STATUS_UNCERTAIN = "UNCERTAIN"
STATUS_FAILED_UNRESOLVED = "FAILED_UNRESOLVED"

ERROR_ALREADY_RESERVED = "LIVE_LIMIT_ALREADY_RESERVED"
ERROR_STATE_UNAVAILABLE = "LIVE_LIMIT_STATE_UNAVAILABLE"
ERROR_LOCK_UNAVAILABLE = "LIVE_LIMIT_LOCK_UNAVAILABLE"
ERROR_INVALID_CANDIDATE = "LIVE_LIMIT_INVALID_CANDIDATE"

# Proof-gated release lifecycle. This is deliberately a separate, stricter
# path than reconcile_reservation(confirm=True): it may only free an active
# slot when independent, durable publication proof exists.
LIFECYCLE_EVENT_RELEASED = "RELEASED_FROM_ACTIVE_SLOT"

ERROR_RELEASE_PROOF_FAILED = "RELEASE_PROOF_FAILED"
ERROR_CANDIDATE_MISMATCH = "CANDIDATE_MISMATCH"
ERROR_NO_RESERVATION = "NO_RESERVATION"
ERROR_RESERVATION_NOT_COMPLETED = "RESERVATION_NOT_COMPLETED"
ERROR_UNRESOLVED_SUBMISSION = "UNRESOLVED_SUBMISSION"
ERROR_UNCERTAIN_RESULT = "UNCERTAIN_RESULT"
ERROR_PARTIAL_PUBLICATION = "PARTIAL_PUBLICATION"
ERROR_DESTINATION_VERIFICATION_MISSING = "DESTINATION_VERIFICATION_MISSING"
ERROR_IDENTITY_FINGERPRINT_MISMATCH = "IDENTITY_FINGERPRINT_MISMATCH"
ERROR_POLICY_MISMATCH = "POLICY_MISMATCH"
ERROR_RECORDS_INCONSISTENT = "RECORDS_INCONSISTENT"
ERROR_DUPLICATE_PROTECTION_FAILED = "DUPLICATE_PROTECTION_FAILED"
ERROR_DAILY_LIMIT_REACHED = "DAILY_LIMIT_REACHED"
ERROR_RECONCILIATION_MISMATCH = "RECONCILIATION_MISMATCH"
ERROR_STATE_UNAVAILABLE = "STATE_UNAVAILABLE"
ERROR_LOCK_UNAVAILABLE = "LOCK_UNAVAILABLE"

LIVE_LIMIT_LOCK_TIMEOUT = 10.0
_LOCK_POLL_INTERVAL = 0.05

_log = logging.getLogger(__name__)


def reservation_path_for(records_file):
    records_file = Path(records_file)
    return records_file.with_name("live_publish_reservation.json")


def reservation_history_path_for(records_file):
    records_file = Path(records_file)
    return records_file.with_name("live_publish_reservation_history.json")


def lock_path_for(records_file):
    records_file = Path(records_file)
    return records_file.parent / "locks" / "live_publish.lock"


@contextlib.contextmanager
def _limit_lock(records_file, timeout=None):
    """Bounded exclusive cross-process lock; fails closed on timeout."""
    if timeout is None:
        timeout = LIVE_LIMIT_LOCK_TIMEOUT
    path = lock_path_for(records_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+", encoding="utf-8")
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        "Could not acquire the live publish limit lock "
                        f"within {timeout}s."
                    ) from None
                time.sleep(_LOCK_POLL_INTERVAL)
        yield
    finally:
        handle.close()


def _load_state(path):
    """Return the reservation dict, None when absent.

    Raises ValueError on corrupt/unreadable state (fail closed; the file
    is never rewritten by the caller in that case).
    """
    if not path.exists():
        return None
    if not path.is_file():
        raise ValueError("Reservation path is not a regular file.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"Reservation state unreadable: {error}") from error
    if not isinstance(data, dict):
        raise ValueError("Reservation state is not a valid reservation.")
    candidate_id = data.get("candidate_id")
    if not isinstance(candidate_id, str) or not candidate_id.strip():
        raise ValueError("Reservation state is not a valid reservation.")
    return data


def _write_state(path, state):
    """Atomic durable write via the shared persistence layer."""
    records_store.atomic_durable_write_json(path, state)


def get_reservation(records_file=None):
    """Read-only view of the current reservation (None when absent).

    Raises ValueError on corrupt state so callers can fail closed.
    """
    if records_file is None:
        records_file = DEFAULT_RECORDS_FILE
    return _load_state(reservation_path_for(records_file))


def reserve_live_publish(candidate_id, *, records_file=None, lock_timeout=None):
    """Durably reserve the single live publishing slot for candidate_id.

    Returns {"reserved": bool, "error_code": str | None, ...}. Must be
    called BEFORE any Android publishing interaction. Any existing
    reservation (any status) blocks the attempt; corrupt state and lock
    timeouts fail closed. Never raises for ordinary contention.
    """
    if records_file is None:
        records_file = DEFAULT_RECORDS_FILE
    if not isinstance(candidate_id, str) or not candidate_id.strip():
        return {"reserved": False, "error_code": ERROR_INVALID_CANDIDATE}

    path = reservation_path_for(records_file)
    try:
        with _limit_lock(records_file, timeout=lock_timeout):
            try:
                state = _load_state(path)
            except ValueError as error:
                _log.warning("Live limit state unavailable: %s", error)
                return {
                    "reserved": False,
                    "error_code": ERROR_STATE_UNAVAILABLE,
                }
            if state is not None:
                return {
                    "reserved": False,
                    "error_code": ERROR_ALREADY_RESERVED,
                    "reservation": state,
                }
            state = {
                "candidate_id": candidate_id,
                "status": STATUS_RESERVED,
                "reserved_at": datetime.now(timezone.utc).isoformat(),
                "outcome_at": None,
                "notes": [],
            }
            try:
                _write_state(path, state)
            except OSError as error:
                _log.warning("Could not persist live reservation: %s", error)
                return {
                    "reserved": False,
                    "error_code": ERROR_STATE_UNAVAILABLE,
                }
            return {"reserved": True, "error_code": None, "reservation": state}
    except TimeoutError:
        return {"reserved": False, "error_code": ERROR_LOCK_UNAVAILABLE}
    except OSError as error:
        _log.warning("Live limit lock unavailable: %s", error)
        return {"reserved": False, "error_code": ERROR_LOCK_UNAVAILABLE}


def mark_outcome(candidate_id, status, *, records_file=None, note=None):
    """Record the outcome of the reserved attempt. Never releases the slot.

    COMPLETED, UNCERTAIN and FAILED_UNRESOLVED all keep blocking future
    reservations; only explicit confirmed reconciliation frees the slot.
    Returns True when the outcome was durably recorded.
    """
    if records_file is None:
        records_file = DEFAULT_RECORDS_FILE
    if status not in (STATUS_COMPLETED, STATUS_UNCERTAIN, STATUS_FAILED_UNRESOLVED):
        return False
    path = reservation_path_for(records_file)
    try:
        with _limit_lock(records_file):
            try:
                state = _load_state(path)
            except ValueError:
                return False
            if state is None or state.get("candidate_id") != candidate_id:
                return False
            state["status"] = status
            state["outcome_at"] = datetime.now(timezone.utc).isoformat()
            if note:
                state.setdefault("notes", []).append(str(note)[:500])
            try:
                _write_state(path, state)
            except OSError:
                return False
            return True
    except (TimeoutError, OSError):
        return False


def reconcile_reservation(candidate_id, *, records_file=None, confirm=False):
    """Explicit human-authorized reconciliation of a consumed slot.

    Requires ``confirm=True`` AND the exact reserved candidate_id. The
    old reservation is appended to a durable history file before the
    slot is cleared. No automatic code path calls this function.
    """
    if records_file is None:
        records_file = DEFAULT_RECORDS_FILE
    if confirm is not True:
        return {"reconciled": False, "error_code": "CONFIRMATION_REQUIRED"}
    path = reservation_path_for(records_file)
    try:
        with _limit_lock(records_file):
            try:
                state = _load_state(path)
            except ValueError:
                return {"reconciled": False, "error_code": ERROR_STATE_UNAVAILABLE}
            if state is None:
                return {"reconciled": False, "error_code": "NO_RESERVATION"}
            if state.get("candidate_id") != candidate_id:
                return {"reconciled": False, "error_code": "CANDIDATE_MISMATCH"}
            history_path = reservation_history_path_for(records_file)
            try:
                history = []
                if history_path.is_file():
                    loaded = json.loads(history_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, list):
                        history = loaded
                state["reconciled_at"] = datetime.now(timezone.utc).isoformat()
                # If the history write succeeded but unlink failed, a retry
                # must not archive the same reservation a second time.
                already_archived = bool(
                    history
                    and history[-1].get("candidate_id") == state.get("candidate_id")
                    and history[-1].get("reserved_at") == state.get("reserved_at")
                )
                if not already_archived:
                    history.append(state)
                    _write_state(history_path, history)
                path.unlink()
            except (OSError, ValueError):
                return {"reconciled": False, "error_code": ERROR_STATE_UNAVAILABLE}
            return {"reconciled": True, "error_code": None}
    except (TimeoutError, OSError):
        return {"reconciled": False, "error_code": ERROR_LOCK_UNAVAILABLE}


# ---------------------------------------------------------------------------
# Proof-gated reservation release (lifecycle repair)
#
# A COMPLETED reservation can only be released when independent reconciliation
# proof exists. This function never turns reconcile_reservation() into a
# generic unlock: every gate below must pass before the active slot is unlinked.
# Record reads happen BEFORE the live-limit lock is taken (the records lock and
# the live-limit lock must never be held together); the live-limit lock covers
# the final state re-check, both audit appends and the unlink.
# ---------------------------------------------------------------------------

_UNRESOLVED_STATUSES = frozenset({"PUBLISHING_IN_PROGRESS", "IN_PROGRESS"})
_UNCERTAIN_STATUSES = frozenset(
    {"PUBLISH_RESULT_UNCERTAIN", "UNCERTAIN", "UNKNOWN"}
)
_PARTIAL_STATUSES = frozenset({"PARTIAL", "PARTIAL_PUBLICATION", "PARTIAL_RESULT"})
_TERMINAL_STATUSES = frozenset({"PUBLISHED", "FAILED"})


def lifecycle_path_for(records_file):
    """Path of the append-only reservation lifecycle event log."""
    return Path(records_file).with_name("live_publish_lifecycle.json")


def _check(name, passed, detail=None):
    return {
        "name": name,
        "passed": bool(passed),
        "detail": detail if isinstance(detail, dict) else {"value": detail},
    }


def _result_base(records_file):
    history_path = reservation_history_path_for(records_file)
    lifecycle_path = lifecycle_path_for(records_file)
    return {
        "released": False,
        "idempotent": False,
        "error_code": None,
        "reason_code": None,
        "reservation": None,
        "reconciliation_id": None,
        "lifecycle_event_id": None,
        "checks": [],
        "history_path": str(history_path),
        "lifecycle_path": str(lifecycle_path),
    }


def _fail(result, error_code, checks=None, reservation=None, detail=None):
    result["released"] = False
    result["error_code"] = error_code
    result["reason_code"] = error_code
    if checks is not None:
        result["checks"] = list(checks)
    if reservation is not None:
        result["reservation"] = reservation
    if detail:
        result["checks"].append(_check("failure_detail", False, detail))
    return result


def _succeed(
    result,
    *,
    released,
    idempotent,
    reservation,
    reconciliation_id,
    lifecycle_event_id,
    checks,
):
    result["released"] = bool(released)
    result["idempotent"] = bool(idempotent)
    result["error_code"] = None
    result["reason_code"] = None
    result["reservation"] = reservation
    result["reconciliation_id"] = reconciliation_id
    result["lifecycle_event_id"] = lifecycle_event_id
    result["checks"] = list(checks)
    return result


def _read_json_list(path):
    """Strictly read a JSON list of objects; raise ValueError when unusable."""
    path = Path(path)
    if not path.exists():
        return []
    if not path.is_file():
        raise ValueError(f"{path} is not a regular file.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"{path} is unreadable: {error}") from error
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise ValueError(f"{path} is not a list of records.")
    return data


def _read_audit_entries(path):
    """Read append-only audit lines (or a legacy JSON list) without mutating."""
    path = Path(path)
    if not path.exists():
        return []
    if not path.is_file():
        raise ValueError(f"{path} is not a regular file.")
    text = path.read_text(encoding="utf-8")
    stripped = text.strip()
    if not stripped:
        return []
    if stripped.startswith("["):
        return _read_json_list(path)
    entries = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError as error:
            raise ValueError(f"{path} has a corrupt audit line: {error}") from error
        if not isinstance(item, dict):
            raise ValueError(f"{path} has a non-object audit line.")
        entries.append(item)
    return entries


def _atomic_append_text(path, line):
    """Durably append one line while preserving every existing byte."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_bytes() if path.exists() else b""
    if existing and not existing.endswith(b"\n"):
        existing += b"\n"
    payload = existing + line.encode("utf-8")
    temporary = path.with_suffix(".json.tmp")
    try:
        with open(temporary, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except BaseException:
        if temporary.exists():
            temporary.unlink()
        raise


def _append_audit(path, entry):
    """Append one audit entry; migrate legacy JSON lists to JSON lines."""
    path = Path(path)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if text.strip().startswith("["):
        entries = _read_json_list(path)
        entries.append(entry)
        records_store.atomic_durable_write_json(path, entries)
        return
    # One JSON object per line keeps every previously written byte a prefix.
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    _atomic_append_text(path, line)


def _status(value):
    return str(value or "").strip().upper()


def _today_string(now, timezone_name=None):
    """Return the canonical policy-timezone logical day."""
    return logical_day.logical_day(now, timezone_name)


def _released_at(now):
    if isinstance(now, datetime):
        value = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(now, date):
        return datetime(now.year, now.month, now.day, tzinfo=timezone.utc).isoformat()
    if isinstance(now, str) and now:
        return now
    return datetime.now(timezone.utc).isoformat()


def _event_id(candidate_id, reconciliation_id, reserved_at, released_at):
    material = json.dumps(
        [candidate_id, reconciliation_id, reserved_at, released_at],
        sort_keys=True,
        separators=(",", ":"),
    )
    return "lifecycle_" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]


def _publisher_has_unresolved(candidate_id, records_file):
    """Consult the publisher with its records global redirected, never mutated."""
    publisher = importlib.import_module("publishing.meta_business_suite_publisher")
    original = publisher.PUBLISHING_RECORDS_FILE
    publisher.PUBLISHING_RECORDS_FILE = Path(records_file)
    try:
        return bool(publisher.has_unresolved_attempt(candidate_id))
    except Exception:
        # Unreadable publishing records must never be treated as resolved.
        return True
    finally:
        publisher.PUBLISHING_RECORDS_FILE = original


def _lifecycle_key(index_record):
    """Order publishing records like the publisher's lifecycle states."""
    index, record = index_record
    status = _status(record.get("status"))
    if status in _TERMINAL_STATUSES:
        rank = 3
    elif status == "PUBLISHING_IN_PROGRESS":
        rank = 1
    else:
        # UNCERTAIN, UNKNOWN and any future status stay blocking.
        rank = 4
    attempt_at = str(record.get("attempt_at") or "")
    return (1 if attempt_at else 0, attempt_at, rank, index)


def _local_unresolved(records, candidate_id):
    """Find unresolved submission states not superseded by a terminal result."""
    entries = [
        (index, record)
        for index, record in enumerate(records)
        if record.get("candidate_id") == candidate_id
        and record.get("operation") == "auto_publish"
    ]
    terminals = [
        entry for entry in entries
        if _status(entry[1].get("status")) in _TERMINAL_STATUSES
    ]
    baseline = max(terminals, key=_lifecycle_key) if terminals else None
    baseline_key = _lifecycle_key(baseline) if baseline else None
    unresolved = []
    for entry in entries:
        status = _status(entry[1].get("status"))
        if status not in _UNRESOLVED_STATUSES | _UNCERTAIN_STATUSES | _PARTIAL_STATUSES:
            continue
        if baseline_key is not None and _lifecycle_key(entry) < baseline_key:
            # A later PUBLISHED/FAILED terminal record resolved this attempt.
            continue
        unresolved.append(entry[1])
    return unresolved


def _unresolved_error(unresolved, publisher_unresolved):
    statuses = {_status(record.get("status")) for record in unresolved}
    if statuses & _PARTIAL_STATUSES:
        return ERROR_PARTIAL_PUBLICATION
    if statuses & _UNCERTAIN_STATUSES:
        return ERROR_UNCERTAIN_RESULT
    if statuses or publisher_unresolved:
        return ERROR_UNRESOLVED_SUBMISSION
    return None


def _prior_release(events, history, candidate_id, reconciliation_id, reserved_at=None):
    """Return matching archive/event pairs from completed release audit trails."""
    archive = [
        entry for entry in history
        if entry.get("candidate_id") == candidate_id
        and (reconciliation_id is None or entry.get("reconciliation_id") == reconciliation_id)
        and (reserved_at is None or entry.get("reserved_at") == reserved_at)
    ]
    event = [
        entry for entry in events
        if entry.get("event_type") == LIFECYCLE_EVENT_RELEASED
        and entry.get("candidate_id") == candidate_id
        and (reconciliation_id is None or entry.get("reconciliation_id") == reconciliation_id)
        and (reserved_at is None or entry.get("reserved_at") == reserved_at)
    ]
    return {
        "archive": archive[-1] if archive else None,
        "event": event[-1] if event else None,
        "complete": bool(archive and event),
    }


def _absent_slot_result(result, candidate_id, reconciliation_id, history, events):
    prior = _prior_release(events, history, candidate_id, reconciliation_id)
    if prior["complete"]:
        return _succeed(
            result,
            released=False,
            idempotent=True,
            reservation=prior["archive"],
            reconciliation_id=prior["archive"].get("reconciliation_id"),
            lifecycle_event_id=prior["event"].get("lifecycle_event_id"),
            checks=[
                _check(
                    "prior_release_event",
                    True,
                    {
                        "event_type": LIFECYCLE_EVENT_RELEASED,
                        "reconciliation_id": prior["archive"].get("reconciliation_id"),
                    },
                )
            ],
        )
    if prior["archive"] or prior["event"]:
        # Half an audit trail is inconsistent state; never guess.
        return _fail(result, ERROR_STATE_UNAVAILABLE)
    return _fail(
        result,
        ERROR_NO_RESERVATION,
        checks=[_check("active_reservation", False, {"candidate_id": candidate_id})],
    )


def release_reconciled_reservation(
    candidate_id,
    *,
    records_file=None,
    reconciliation_id=None,
    expected_fingerprint=None,
    policy=None,
    now=None,
    lock_timeout=None,
):
    """Release an active COMPLETED reservation only with full release proof.

    The proof gates are evaluated before the live-limit lock is taken, so no
    records lock is ever held together with the live-limit lock. The lock then
    covers the final state re-check, both append-only audit writes and the
    unlink of the active slot. Returns a result dict; contention, corrupt state
    and failed proof all fail closed without mutating anything.
    """
    if records_file is None:
        records_file = DEFAULT_RECORDS_FILE
    records_file = Path(records_file)
    result = _result_base(records_file)

    if not isinstance(candidate_id, str) or not candidate_id.strip():
        return _fail(result, ERROR_CANDIDATE_MISMATCH)
    if reconciliation_id is not None and (
        not isinstance(reconciliation_id, str) or not reconciliation_id.strip()
    ):
        return _fail(result, ERROR_RECONCILIATION_MISMATCH)

    reservation_path = reservation_path_for(records_file)
    history_path = reservation_history_path_for(records_file)
    lifecycle_path = lifecycle_path_for(records_file)

    try:
        history = _read_audit_entries(history_path)
        events = _read_audit_entries(lifecycle_path)
    except (OSError, ValueError) as error:
        _log.warning("Release lifecycle audit unavailable: %s", error)
        return _fail(result, ERROR_STATE_UNAVAILABLE)
    try:
        reservation = _load_state(reservation_path)
    except ValueError as error:
        _log.warning("Reservation state unavailable during release: %s", error)
        return _fail(result, ERROR_STATE_UNAVAILABLE)

    if reservation is None:
        return _absent_slot_result(
            result, candidate_id, reconciliation_id, history, events
        )

    result["reservation"] = reservation
    checks = []

    def gate(name, passed, detail, error_code):
        checks.append(_check(name, passed, detail))
        if not passed and result["error_code"] is None:
            result["error_code"] = error_code
            result["reason_code"] = error_code
        return bool(passed)

    gate(
        "candidate_match",
        reservation.get("candidate_id") == candidate_id,
        {"expected": candidate_id, "actual": reservation.get("candidate_id")},
        ERROR_CANDIDATE_MISMATCH,
    )
    gate(
        "reservation_completed",
        _status(reservation.get("status")) == STATUS_COMPLETED,
        {"status": reservation.get("status")},
        ERROR_RESERVATION_NOT_COMPLETED,
    )

    try:
        recon_module = importlib.import_module("publishing.publish_reconciliation")
        identity_module = importlib.import_module("publishing.mbs_identity")
        policy_module = importlib.import_module("automation_policy")
    except Exception as error:  # pragma: no cover - import failure only
        _log.warning("Release proof dependencies unavailable: %s", error)
        return _fail(result, ERROR_STATE_UNAVAILABLE, checks=checks)

    try:
        reconciliation_records = _read_json_list(
            recon_module.reconciliation_path_for(records_file)
        )
        publishing_records = _read_json_list(records_file)
    except (OSError, ValueError) as error:
        _log.warning("Release proof records unavailable: %s", error)
        return _fail(result, ERROR_RECORDS_INCONSISTENT, checks=checks)

    if reconciliation_id is None:
        selected = recon_module.latest_for_candidate(
            candidate_id, records_file=records_file
        )
        if selected is None:
            for record in reversed(reconciliation_records):
                if record.get("candidate_id") == candidate_id:
                    selected = record
                    break
    else:
        selected = None
        for record in reversed(reconciliation_records):
            if record.get("reconciliation_id") == reconciliation_id:
                selected = record
                break
    if not isinstance(selected, dict):
        selected = {}

    selected_id = selected.get("reconciliation_id")
    if isinstance(selected_id, str) and selected_id:
        result["reconciliation_id"] = selected_id
    elif reconciliation_id:
        result["reconciliation_id"] = reconciliation_id

    gate(
        "reconciliation_candidate",
        selected.get("candidate_id") == candidate_id,
        {
            "expected": candidate_id,
            "actual": selected.get("candidate_id"),
            "reconciliation_id": selected_id,
        },
        ERROR_RECONCILIATION_MISMATCH,
    )
    if reconciliation_id:
        gate(
            "reconciliation_id_match",
            selected.get("reconciliation_id") == reconciliation_id,
            {"expected": reconciliation_id, "actual": selected_id},
            ERROR_RECONCILIATION_MISMATCH,
        )
    gate(
        "reconciliation_operation",
        selected.get("operation") == recon_module.PUBLISH_OPERATION,
        {"operation": selected.get("operation")},
        ERROR_RECONCILIATION_MISMATCH,
    )

    final_status = _status(selected.get("final_status"))
    gate(
        "reconciliation_verified",
        final_status == recon_module.FINAL_RECONCILED,
        {"final_status": final_status},
        (
            ERROR_PARTIAL_PUBLICATION
            if final_status == recon_module.FINAL_PARTIAL
            else ERROR_RECONCILIATION_MISMATCH
        ),
    )

    transaction = selected.get("transaction")
    if not isinstance(transaction, dict):
        transaction = {}
    contradiction = bool(
        transaction.get("contradiction")
        or transaction.get("contradiction_flag")
        or _status(transaction.get("status")) == "CONTRADICTED"
        or _status(selected.get("final_status")) == recon_module.FINAL_CONTRADICTED
    )
    gate(
        "transaction_reconciled",
        not contradiction
        and _status(transaction.get("status")) == recon_module.TXN_RECONCILED,
        {"status": transaction.get("status"), "contradiction": contradiction},
        ERROR_RECONCILIATION_MISMATCH,
    )

    destinations = selected.get("destinations")
    destinations = destinations if isinstance(destinations, list) else []
    verified = bool(destinations) and all(
        isinstance(destination, dict)
        and _status(
            destination.get("status")
            if destination.get("status") is not None
            else destination.get("verification")
        )
        == recon_module.DESTINATION_VERIFIED
        for destination in destinations
    )
    gate(
        "destinations_verified",
        verified,
        {
            "destinations": [
                {
                    "expected_identity": (
                        destination.get("expected_identity")
                        if isinstance(destination, dict)
                        else None
                    ),
                    "status": (
                        destination.get("status")
                        if isinstance(destination, dict)
                        else None
                    ),
                }
                for destination in destinations
            ]
        },
        ERROR_DESTINATION_VERIFICATION_MISSING,
    )

    if policy is None:
        try:
            policy = policy_module.load_policy()
        except (OSError, ValueError, TypeError) as error:
            _log.warning("Release policy unavailable: %s", error)
            policy = {}
    if not isinstance(policy, dict):
        policy = {}
    policy_destinations = policy.get("destinations")
    allowed_destinations = ["Randomly Wired", "wiredrandomly"]
    policy_ok = (
        isinstance(policy_destinations, list)
        and list(policy_destinations) == allowed_destinations
    )
    gate(
        "policy_destinations",
        policy_ok,
        {"destinations": policy_destinations},
        ERROR_POLICY_MISMATCH,
    )
    observed_identities = {
        destination.get("expected_identity")
        for destination in destinations
        if isinstance(destination, dict)
    }
    gate(
        "authorized_identities",
        observed_identities == set(allowed_destinations),
        {
            "expected": allowed_destinations,
            "observed": sorted(map(str, observed_identities)),
        },
        ERROR_POLICY_MISMATCH,
    )

    required_fingerprint = (
        identity_module._fingerprint(identity_module.EXPECTED_IDENTITY)
        if expected_fingerprint is None
        else expected_fingerprint
    )
    fingerprint_ok = (
        isinstance(required_fingerprint, str)
        and bool(required_fingerprint)
        and selected.get("expected_fingerprint") == required_fingerprint
    )
    gate(
        "identity_fingerprint",
        fingerprint_ok,
        {
            "expected": required_fingerprint,
            "actual": selected.get("expected_fingerprint"),
        },
        ERROR_IDENTITY_FINGERPRINT_MISMATCH,
    )

    caption_sha = selected.get("caption_sha256")
    image_sha = selected.get("image_sha256")
    content_fingerprint = selected.get("content_fingerprint")
    hashes_ok = all(
        isinstance(value, str) and bool(value)
        for value in (caption_sha, image_sha, content_fingerprint)
    )
    gate(
        "reconciliation_content_hashes",
        hashes_ok,
        {
            "caption_sha256": caption_sha,
            "image_sha256": image_sha,
            "content_fingerprint": content_fingerprint,
        },
        ERROR_RECORDS_INCONSISTENT,
    )

    publisher_unresolved = _publisher_has_unresolved(candidate_id, records_file)
    unresolved = _local_unresolved(publishing_records, candidate_id)
    unresolved_error = _unresolved_error(unresolved, publisher_unresolved)
    gate(
        "no_unresolved_submission",
        unresolved_error is None,
        {
            "publisher_has_unresolved": publisher_unresolved,
            "unresolved_records": [
                {
                    "attempt_at": record.get("attempt_at"),
                    "status": record.get("status"),
                    "error_code": record.get("error_code"),
                }
                for record in unresolved
            ],
        },
        unresolved_error or ERROR_UNRESOLVED_SUBMISSION,
    )

    matching = [
        record for record in publishing_records
        if record.get("candidate_id") == candidate_id
        and record.get("operation") == recon_module.PUBLISH_OPERATION
        and _status(record.get("status")) == "PUBLISHED"
        and record.get("caption_sha256") == caption_sha
        and record.get("image_sha256") == image_sha
        and record.get("content_fingerprint") == content_fingerprint
    ]
    gate(
        "published_record_match",
        len(matching) == 1,
        {
            "candidate_id": candidate_id,
            "caption_sha256": caption_sha,
            "image_sha256": image_sha,
            "content_fingerprint": content_fingerprint,
            "matches": len(matching),
        },
        ERROR_RECORDS_INCONSISTENT,
    )

    duplicates = [
        record for record in publishing_records
        if record.get("operation") == recon_module.PUBLISH_OPERATION
        and _status(record.get("status")) == "PUBLISHED"
        and record.get("content_fingerprint") == content_fingerprint
        and not any(record is match for match in matching)
    ]
    gate(
        "duplicate_protection",
        bool(content_fingerprint) and not duplicates,
        {
            "content_fingerprint": content_fingerprint,
            "other_published_matches": len(duplicates),
        },
        ERROR_DUPLICATE_PROTECTION_FAILED,
    )

    limit_value = (policy.get("limits") or {}).get("posts_per_day")
    limit_valid = (
        isinstance(limit_value, int)
        and not isinstance(limit_value, bool)
        and limit_value >= 0
    )
    policy_timezone = (policy.get("scheduler") or {}).get("timezone")
    today = _today_string(now, policy_timezone)
    published_days = [
        logical_day.record_logical_day(record, policy_timezone)
        for record in publishing_records
        if record.get("operation") == recon_module.PUBLISH_OPERATION
        and _status(record.get("status")) == "PUBLISHED"
    ]
    invalid_published_timestamps = sum(
        1 for value in published_days if value is None
    )
    published_today = sum(1 for value in published_days if value == today)
    # The candidate's own reconciled PUBLISHED record is included in
    # ``published_today``. The final release of a verified slot must therefore
    # permit counts up to and including the authorized limit; anything above
    # the limit indicates a violated cap and must never free a slot.
    gate(
        "daily_limit",
        limit_valid
        and invalid_published_timestamps == 0
        and published_today <= limit_value,
        {
            "day": today,
            "timezone": policy_timezone,
            "published_today": published_today,
            "invalid_published_timestamps": invalid_published_timestamps,
            "limit": limit_value,
        },
        ERROR_DAILY_LIMIT_REACHED if limit_valid else ERROR_POLICY_MISMATCH,
    )

    if any(not check["passed"] for check in checks) and result["error_code"] is None:
        # No gate may fail silently: an unclassified failure is still a proof
        # failure and never permits the slot to be freed.
        result["error_code"] = ERROR_RELEASE_PROOF_FAILED
        result["reason_code"] = ERROR_RELEASE_PROOF_FAILED
    if result["error_code"] is not None:
        _log.warning(
            "Release proof failed for %s: %s", candidate_id, result["error_code"]
        )
        return _fail(result, result["error_code"], checks=checks)

    # Proof passed. Everything below runs under the existing live-limit lock.
    try:
        with _limit_lock(records_file, timeout=lock_timeout):
            try:
                current = _load_state(reservation_path)
            except ValueError as error:
                _log.warning("Reservation changed into corrupt state: %s", error)
                return _fail(result, ERROR_STATE_UNAVAILABLE, checks=checks)
            if current is None:
                history_now = _read_audit_entries(history_path)
                events_now = _read_audit_entries(lifecycle_path)
                return _absent_slot_result(
                    result,
                    candidate_id,
                    result["reconciliation_id"],
                    history_now,
                    events_now,
                )
            if current != reservation:
                return _fail(
                    result,
                    ERROR_STATE_UNAVAILABLE,
                    checks=checks,
                    detail={"reason": "reservation_changed_during_proof"},
                )

            history_now = _read_audit_entries(history_path)
            events_now = _read_audit_entries(lifecycle_path)
            prior = _prior_release(
                events_now,
                history_now,
                candidate_id,
                result["reconciliation_id"],
                reserved_at=current.get("reserved_at"),
            )
            released_at = _released_at(now)
            prior_ids = [
                entry.get("lifecycle_event_id")
                for entry in (prior["archive"], prior["event"])
                if isinstance(entry, dict)
            ]
            event_id = next(
                (item for item in prior_ids if isinstance(item, str) and item), None
            )
            if not event_id:
                event_id = _event_id(
                    candidate_id,
                    result["reconciliation_id"],
                    current.get("reserved_at"),
                    released_at,
                )
            archived = dict(current)
            archived.update(
                {
                    "released_at": released_at,
                    "reconciliation_id": result["reconciliation_id"],
                    "lifecycle_event_id": event_id,
                    "release_checks": {
                        "released": True,
                        "reconciliation_id": result["reconciliation_id"],
                        "checks": [
                            {"name": check["name"], "passed": check["passed"]}
                            for check in checks
                        ],
                    },
                }
            )
            event = {
                "event_type": LIFECYCLE_EVENT_RELEASED,
                "lifecycle_event_id": event_id,
                "candidate_id": candidate_id,
                "reconciliation_id": result["reconciliation_id"],
                "reserved_at": current.get("reserved_at"),
                "released_at": released_at,
                "reservation": archived,
            }

            try:
                if not prior["archive"]:
                    _append_audit(history_path, archived)
                if not prior["event"]:
                    _append_audit(lifecycle_path, event)
            except (OSError, ValueError) as error:
                _log.warning("Could not append release audit: %s", error)
                checks.append(_check("audit_appended", False, {"error": str(error)}))
                return _fail(result, ERROR_STATE_UNAVAILABLE, checks=checks)

            try:
                reservation_path.unlink()
            except OSError as error:
                # The append-only trail is durable; a retry sees the matching
                # archive/event and only finishes the unlink.
                _log.warning("Could not unlink released reservation: %s", error)
                checks.append(
                    _check("active_slot_unlinked", False, {"error": str(error)})
                )
                return _fail(result, ERROR_STATE_UNAVAILABLE, checks=checks)

            checks.append(
                _check(
                    "audit_appended",
                    True,
                    {
                        "history_entries": len(history_now) + (0 if prior["archive"] else 1),
                        "lifecycle_events": len(events_now) + (0 if prior["event"] else 1),
                        "already_recorded": prior["complete"],
                    },
                )
            )
            checks.append(_check("active_slot_unlinked", True))
            return _succeed(
                result,
                released=True,
                idempotent=prior["complete"],
                reservation=archived,
                reconciliation_id=result["reconciliation_id"],
                lifecycle_event_id=event_id,
                checks=checks,
            )
    except (TimeoutError, OSError) as error:
        _log.warning("Live limit lock unavailable during release: %s", error)
        return _fail(result, ERROR_LOCK_UNAVAILABLE, checks=checks)