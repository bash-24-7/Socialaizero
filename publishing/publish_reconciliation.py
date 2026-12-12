"""Durable publish reconciliation records and scheduler activation gates.

This module is deliberately read-only with respect to the live publishing
boundary. It writes only its own reconciliation records file, computes
fingerprints and checks gates from injected/loaded state. It never creates a
reservation, never clears one and never performs an Android or network
publish action.

All persistence goes through :mod:`publishing.records_store`, so concurrent
writers cannot lose append-only history. Corrupt or unreadable state always
fails closed.
"""

import hashlib
import importlib
import json
import re
import stat
from datetime import date, datetime, timezone
from pathlib import Path

import logical_day
from ai import content_writer
from publishing import dry_run_guard
from publishing import live_publish_limit
from publishing import records_store

SCHEMA_VERSION = 1

FINAL_RECONCILED = "RECONCILED"
FINAL_PARTIAL = "PARTIAL"
FINAL_UNVERIFIED = "UNVERIFIED"
FINAL_CONTRADICTED = "CONTRADICTED"
FINAL_UNRECONCILED = "UNRECONCILED"
FINAL_NOT_PUBLISHED = "NOT_PUBLISHED"

TXN_RECONCILED = "RECONCILED"
TXN_UNRECONCILED = "UNRECONCILED"

DESTINATION_VERIFIED = "VERIFIED"
DESTINATION_UNKNOWN = "UNKNOWN"

PUBLISH_OPERATION = "auto_publish"

_RECONCILIATION_FILENAME = "publish_reconciliation_records.json"
_EXPECTED_DESTINATIONS = ["Randomly Wired", "wiredrandomly"]

ERROR_RECORDS_UNAVAILABLE = "RECONCILIATION_RECORDS_UNAVAILABLE"
ERROR_LOCK_UNAVAILABLE = "RECONCILIATION_LOCK_UNAVAILABLE"
ERROR_RECORDS_INVALID_JSON = "RECONCILIATION_RECORDS_INVALID_JSON"
ERROR_RECORDS_INVALID_SHAPE = "RECONCILIATION_RECORDS_INVALID_SHAPE"

ERROR_NOT_VERIFIED = "RECONCILIATION_NOT_VERIFIED"
ERROR_IDEMPOTENCY = "PUBLISH_IDEMPOTENCY_FAILED"
ERROR_DUPLICATE = "DUPLICATE_PUBLISHED_CONTENT"
ERROR_DAILY_LIMIT = "DAILY_LIMIT_REACHED"
ERROR_SCHEDULER_UNAUTHORIZED = "SCHEDULER_NOT_AUTHORIZED"
ERROR_LIVE_CONFIG = "LIVE_PUBLISH_CONFIG_DISABLED"
ERROR_SCHEDULER_PRECONDITIONS = "SCHEDULER_PRECONDITIONS_FAILED"
ERROR_SCHEDULER_STATE_UNAVAILABLE = "SCHEDULER_STATE_UNAVAILABLE"
ERROR_ACTIVE_RESERVATION = "ACTIVE_RESERVATION_PRESENT"
ERROR_RESERVATION_STATE_UNAVAILABLE = "RESERVATION_STATE_UNAVAILABLE"

REASON_NO_PUBLISHED_MATCH = "PUBLISHED_RECORD_NOT_MATCHED"
REASON_LATER_UNRESOLVED = "LATER_UNRESOLVED_ATTEMPT"
REASON_RESERVATION_INCOMPLETE = "RESERVATION_NOT_COMPLETED"

_STATUS_PUBLISHED = "PUBLISHED"
_UNRESOLVED_STATUSES = frozenset(
    {
        "PUBLISHING_IN_PROGRESS",
        "IN_PROGRESS",
        "PUBLISH_RESULT_UNCERTAIN",
        "UNCERTAIN",
    }
)


class ReconciliationRecordsError(RuntimeError):
    """Raised when durable reconciliation records cannot be read safely.

    The exception carries a stable, secret-free error code and path. A
    missing file is a legitimate empty history; an existing but unreadable,
    malformed, or ambiguously shaped file is never converted into that empty
    history.
    """

    def __init__(self, path, *, error_code=ERROR_RECORDS_UNAVAILABLE, reason=None):
        self.path = str(path)
        self.error_code = str(error_code)
        self.reason = str(reason or error_code)
        super().__init__(f"{self.error_code}: {self.path}")


def _publisher_module():
    """Import the publisher lazily to avoid an import cycle at startup."""
    return importlib.import_module("publishing.meta_business_suite_publisher")


def _sha256_text(value):
    if value is None:
        return None
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def _file_sha256(path):
    if not path:
        return None
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except (OSError, ValueError, TypeError):
        return None


def _content_fingerprint(caption, image_path):
    """Prefer the publisher's fingerprint; use a local digest if unavailable."""
    try:
        fingerprint = _publisher_module()._content_fingerprint(caption, image_path)
        if isinstance(fingerprint, str) and fingerprint:
            return fingerprint
    except Exception:
        # A missing/heavy import must not prevent a reconciliation record.
        pass
    parts = f"{_sha256_text(caption) or ''}|{_file_sha256(image_path) or ''}"
    return hashlib.sha256(parts.encode("utf-8")).hexdigest()


def _destination_status(destination):
    if isinstance(destination, dict):
        value = destination.get("status")
        if value is None:
            value = destination.get("verification")
    else:
        value = destination
    if value is None:
        return DESTINATION_UNKNOWN
    return str(value).strip().upper()


def _transaction_status(transaction):
    if not isinstance(transaction, dict):
        return ""
    return str(transaction.get("status") or "").strip().upper()


def _transaction_contradicts(transaction):
    if not isinstance(transaction, dict):
        return False
    if bool(transaction.get("contradiction")) or bool(
        transaction.get("contradiction_flag")
    ):
        return True
    return _transaction_status(transaction) == "CONTRADICTED"


def reconciliation_path_for(records_file=None):
    """Path of the append-only reconciliation records file."""
    if records_file is None:
        return (
            Path(content_writer.BASE_DIR)
            / "output"
            / "publishing"
            / _RECONCILIATION_FILENAME
        )
    return Path(records_file).parent / _RECONCILIATION_FILENAME


def evidence_dir_for(candidate_id, publish_attempt_at, *, records_file=None):
    """Filesystem-safe directory for evidence about one publish attempt."""
    safe = content_writer.safe_candidate_directory_name(candidate_id)
    if not safe:
        digest = hashlib.sha256(str(candidate_id).encode("utf-8")).hexdigest()[:32]
        safe = f"candidate_{digest}"
    stamp = re.sub(r"[^A-Za-z0-9_-]+", "-", str(publish_attempt_at or "")).strip("-")
    if not stamp:
        stamp = "unknown"
    return (
        reconciliation_path_for(records_file).parent
        / "reconciliation"
        / safe
        / stamp
    )


def classify_final(*, publish_outcome, destinations, transaction):
    """Classify the final reconciliation status from observed evidence."""
    outcome = str(publish_outcome or "").strip().upper()
    if "FAILED" in outcome:
        return FINAL_NOT_PUBLISHED
    if "UNCERTAIN" in outcome:
        return FINAL_UNRECONCILED
    if _transaction_contradicts(transaction):
        return FINAL_CONTRADICTED

    statuses = [_destination_status(destination) for destination in destinations or []]
    transaction_status = _transaction_status(transaction)
    if statuses and all(s == DESTINATION_VERIFIED for s in statuses):
        if transaction_status == TXN_RECONCILED:
            return FINAL_RECONCILED
    if any(s == DESTINATION_VERIFIED for s in statuses) and any(
        s == DESTINATION_UNKNOWN for s in statuses
    ):
        return FINAL_PARTIAL
    if statuses and all(s == DESTINATION_UNKNOWN for s in statuses):
        return FINAL_UNVERIFIED
    return FINAL_UNRECONCILED


def build_record(
    *,
    candidate_id,
    publish_attempt_at,
    publish_outcome,
    post_reference,
    caption,
    image_path,
    destinations,
    transaction,
    scheduler_activation=None,
    evidence=None,
    expected_fingerprint=None,
    publish_result=None,
):
    """Build one deterministic, append-only reconciliation record."""
    caption_sha = _sha256_text(caption) if caption else None
    image_sha = _file_sha256(image_path)
    fingerprint = _content_fingerprint(caption, image_path)
    destination_values = list(destinations) if isinstance(destinations, (list, tuple)) else []
    transaction_value = dict(transaction) if isinstance(transaction, dict) else {}

    id_material = json.dumps(
        [
            str(candidate_id),
            str(publish_attempt_at),
            caption_sha,
            image_sha,
            [_destination_status(destination) for destination in destination_values],
        ],
        sort_keys=True,
        separators=(",", ":"),
    )
    reconciliation_id = "recon_" + hashlib.sha256(
        id_material.encode("utf-8")
    ).hexdigest()[:24]

    record = {
        "schema_version": SCHEMA_VERSION,
        "reconciliation_id": reconciliation_id,
        "candidate_id": candidate_id,
        "operation": PUBLISH_OPERATION,
        "publish_attempt_at": publish_attempt_at,
        "reconciled_at": datetime.now(timezone.utc).isoformat(),
        "publish_outcome": publish_outcome,
        "post_reference": post_reference,
        "caption_sha256": caption_sha,
        "caption_length": len(caption) if isinstance(caption, str) else None,
        "image_sha256": image_sha,
        "content_fingerprint": fingerprint,
        "expected_fingerprint": expected_fingerprint,
        "destinations": destination_values,
        "transaction": transaction_value,
        "final_status": classify_final(
            publish_outcome=publish_outcome,
            destinations=destination_values,
            transaction=transaction_value,
        ),
        "scheduler_activation": scheduler_activation,
        "evidence": evidence,
        "notes": [],
    }
    if publish_result is not None:
        record["publish_result"] = publish_result
    return record


def _read_records_unlocked(path):
    """Read a reconciliation records list; fail closed when unusable."""
    path = Path(path)
    try:
        path_stat = path.lstat()
    except FileNotFoundError:
        return []
    except OSError as error:
        raise ReconciliationRecordsError(
            path,
            error_code=ERROR_RECORDS_UNAVAILABLE,
            reason="STAT_FAILED",
        ) from error
    if not stat.S_ISREG(path_stat.st_mode):
        raise ReconciliationRecordsError(
            path,
            error_code=ERROR_RECORDS_INVALID_SHAPE,
            reason="NOT_A_REGULAR_FILE",
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as error:
        raise ReconciliationRecordsError(
            path,
            error_code=ERROR_RECORDS_UNAVAILABLE,
            reason="READ_FAILED",
        ) from error
    except ValueError as error:
        raise ReconciliationRecordsError(
            path,
            error_code=ERROR_RECORDS_INVALID_JSON,
            reason="INVALID_JSON",
        ) from error
    if not isinstance(data, list):
        raise ReconciliationRecordsError(
            path,
            error_code=ERROR_RECORDS_INVALID_SHAPE,
            reason="NOT_A_LIST",
        )
    if any(not isinstance(item, dict) for item in data):
        raise ReconciliationRecordsError(
            path,
            error_code=ERROR_RECORDS_INVALID_SHAPE,
            reason="NON_RECORD_ENTRY",
        )
    return data


def _unavailable_result(path):
    return {
        "written": False,
        "path": str(path),
        "error_code": ERROR_RECORDS_UNAVAILABLE,
    }


def _lock_unavailable_result(path):
    return {
        "written": False,
        "path": str(path),
        "error_code": ERROR_LOCK_UNAVAILABLE,
    }


def append_record(record, *, records_file=None):
    """Durably append one reconciliation record under the shared lock."""
    path = reconciliation_path_for(records_file)
    try:
        with records_store.records_lock(path):
            try:
                records = _read_records_unlocked(path)
            except (OSError, ValueError, TypeError, ReconciliationRecordsError):
                return _unavailable_result(path)
            records.append(record)
            try:
                records_store.atomic_durable_write_json(path, records)
            except (OSError, ValueError, TypeError):
                return _unavailable_result(path)
    except (TimeoutError, OSError):
        return _lock_unavailable_result(path)
    return {"written": True, "path": str(path), "error_code": None}


def load_records(*, records_file=None):
    """Read all reconciliation records, failing closed with explicit errors.

    A missing file is an empty history. An existing file that cannot be read,
    parsed, or validated raises :class:`ReconciliationRecordsError`; it is
    never silently converted into an empty (and therefore falsely successful)
    history.
    """
    path = reconciliation_path_for(records_file)
    try:
        with records_store.records_lock(path):
            return _read_records_unlocked(path)
    except ReconciliationRecordsError:
        raise
    except (TimeoutError, OSError) as error:
        raise ReconciliationRecordsError(
            path,
            error_code=ERROR_LOCK_UNAVAILABLE,
            reason="LOCK_UNAVAILABLE",
        ) from error
    except (ValueError, TypeError) as error:
        raise ReconciliationRecordsError(
            path,
            error_code=ERROR_RECORDS_UNAVAILABLE,
            reason="READ_FAILED",
        ) from error


def latest(*, records_file=None):
    """Return the most recently appended reconciliation record, if any."""
    records = load_records(records_file=records_file)
    for record in reversed(records):
        if isinstance(record, dict):
            return record
    return None


def latest_for_candidate(candidate_id, *, records_file=None):
    """Return the last reconciliation record for one candidate, if any."""
    for record in reversed(load_records(records_file=records_file)):
        if isinstance(record, dict) and record.get("candidate_id") == candidate_id:
            return record
    return None


def _matching_published(
    records, candidate_id, caption_sha, image_sha, content_fingerprint
):
    """Published auto_publish records matching all recorded content hashes."""
    matches = []
    for record in records:
        if not isinstance(record, dict):
            continue
        if record.get("candidate_id") != candidate_id:
            continue
        if record.get("operation") != PUBLISH_OPERATION:
            continue
        if record.get("status") != _STATUS_PUBLISHED:
            continue
        if record.get("caption_sha256") != caption_sha:
            continue
        if record.get("image_sha256") != image_sha:
            continue
        if record.get("content_fingerprint") != content_fingerprint:
            continue
        matches.append(record)
    return matches


def _later_unresolved(records, candidate_id, baseline):
    """Find an unresolved attempt dated after the baseline published record."""
    baseline_at = str((baseline or {}).get("attempt_at") or "")
    for record in records:
        if not isinstance(record, dict):
            continue
        if record.get("candidate_id") != candidate_id:
            continue
        if record.get("operation") != PUBLISH_OPERATION:
            continue
        if str(record.get("status") or "").strip().upper() not in _UNRESOLVED_STATUSES:
            continue
        if baseline is None:
            return record
        if str(record.get("attempt_at") or "") > baseline_at:
            return record
    return None


def transaction_status(
    candidate_id,
    *,
    caption,
    image_path,
    records_file=None,
    publisher_records=None,
    reservation=None,
):
    """Check the durable evidence that one candidate really was published."""
    caption_sha = _sha256_text(caption) if caption else None
    image_sha = _file_sha256(image_path)
    fingerprint = _content_fingerprint(caption, image_path)

    if publisher_records is None:
        try:
            publisher_records = _publisher_module().load_publishing_records()
        except Exception:
            publisher_records = []
    if not isinstance(publisher_records, list):
        publisher_records = []

    if reservation is None:
        try:
            reservation = live_publish_limit.get_reservation(records_file=records_file)
        except Exception:
            reservation = None

    published = _matching_published(
        publisher_records, candidate_id, caption_sha, image_sha, fingerprint
    )
    matched = published[0] if published else None
    later = _later_unresolved(publisher_records, candidate_id, matched)
    reservation_ok = (
        isinstance(reservation, dict)
        and reservation.get("candidate_id") == candidate_id
        and str(reservation.get("status") or "").strip().upper()
        == live_publish_limit.STATUS_COMPLETED
    )

    checks = [
        {
            "name": "published_record_match",
            "passed": matched is not None,
            "detail": {
                "candidate_id": candidate_id,
                "caption_sha256": caption_sha,
                "image_sha256": image_sha,
                "content_fingerprint": fingerprint,
                "matches": len(published),
            },
        },
        {
            "name": "no_unresolved_attempt",
            "passed": later is None,
            "detail": {
                "later_attempt": later,
                "baseline_attempt_at": (matched or {}).get("attempt_at"),
            },
        },
        {
            "name": "reservation_completed",
            "passed": reservation_ok,
            "detail": {
                "candidate_id": candidate_id,
                "status": reservation.get("status") if isinstance(reservation, dict) else None,
            },
        },
    ]

    reason_code = None
    if matched is None:
        reason_code = REASON_NO_PUBLISHED_MATCH
    elif later is not None:
        reason_code = REASON_LATER_UNRESOLVED
    elif not reservation_ok:
        reason_code = REASON_RESERVATION_INCOMPLETE

    return {
        "status": TXN_RECONCILED if reason_code is None else TXN_UNRECONCILED,
        "reason_code": reason_code,
        "publishing_record": matched,
        "reservation": reservation,
        "checks": checks,
    }


def _today_string(now=None, timezone_name=None):
    """Return the canonical policy-timezone logical day."""
    return logical_day.logical_day(now, timezone_name)


def scheduler_activation_gate(
    *,
    candidate_id,
    policy,
    records,
    scheduler_state,
    reconciliation_record=None,
    records_file=None,
    env=None,
    now=None,
    reservation=None,
):
    """Evaluate every gate required before a scheduler may activate posting."""
    if not isinstance(policy, dict):
        policy = {}
    if not isinstance(records, list):
        records = []

    if reconciliation_record is None:
        try:
            reconciliation_record = latest_for_candidate(
                candidate_id, records_file=records_file
            )
        except ReconciliationRecordsError as error:
            return {
                "allowed": False,
                "error_code": error.error_code,
                "gates": [
                    {
                        "gate": "reconciliation_records_readable",
                        "status": "FAIL",
                        "detail": {
                            "error_code": error.error_code,
                            "reason": error.reason,
                        },
                    }
                ],
            }
    if not isinstance(reconciliation_record, dict):
        reconciliation_record = {}

    reservation_state_available = True
    if reservation is None:
        try:
            reservation = live_publish_limit.get_reservation()
        except Exception:
            # An unreadable or corrupt reservation is not equivalent to an
            # absent reservation. Preserve the failure as a distinct gate.
            reservation = None
            reservation_state_available = False

    destinations = reconciliation_record.get("destinations")
    if not isinstance(destinations, (list, tuple)):
        destinations = []
    transaction = reconciliation_record.get("transaction")
    fingerprint = reconciliation_record.get("content_fingerprint") or (
        reconciliation_record.get("expected_fingerprint")
    )
    published = [
        record
        for record in records
        if isinstance(record, dict) and record.get("status") == _STATUS_PUBLISHED
    ]
    matched = _matching_published(
        records,
        candidate_id,
        reconciliation_record.get("caption_sha256"),
        reconciliation_record.get("image_sha256"),
        fingerprint,
    )[:1]
    matched_record = matched[0] if matched else None
    later = _later_unresolved(records, candidate_id, matched_record)

    policy_timezone = (policy.get("scheduler") or {}).get("timezone")
    today = _today_string(now, policy_timezone)
    published_days = [
        logical_day.record_logical_day(record, policy_timezone)
        for record in published
    ]
    invalid_published_timestamps = sum(
        1 for value in published_days if value is None
    )
    published_today = sum(1 for value in published_days if value == today)
    limit = (policy.get("limits") or {}).get("posts_per_day")
    limit_ok = isinstance(limit, int) and not isinstance(limit, bool)

    authorization = policy.get("authorization") or {}
    scheduler_policy = policy.get("scheduler") or {}
    authorized = (
        authorization.get("scheduler") is True
        and scheduler_policy.get("enabled") is True
        and list(policy.get("destinations") or []) == _EXPECTED_DESTINATIONS
    )

    try:
        live_config = dry_run_guard.read_publish_config(environ=env)
    except Exception:
        live_config = {
            "publishing_enabled": False,
            "dry_run": True,
            "live_authorized": False,
            "requested_enabled": False,
            "requested_dry_run": True,
            "config_error": "CONFIG_UNAVAILABLE",
        }
    live_config_ok = bool(live_config.get("publishing_enabled"))
    live_config_detail = {
        "enabled": bool(live_config.get("requested_enabled")),
        "dry_run": bool(live_config.get("requested_dry_run")),
        "live_authorized": bool(live_config.get("live_authorized")),
        "config_error": live_config.get("config_error"),
    }

    scheduler_state_available = (
        isinstance(scheduler_state, dict)
        and isinstance(scheduler_state.get("runs"), dict)
        and "active_run_id" in scheduler_state
        and scheduler_state.get("initialized", True) is not False
    )
    runs = (
        scheduler_state.get("runs")
        if scheduler_state_available
        else {}
    )
    stale_claim = any(
        isinstance(run, dict)
        and str(run.get("status") or "").strip().upper() == "CLAIMED"
        and not run.get("finished_at")
        for run in runs.values()
    )
    uncertain_claim = any(
        isinstance(run, dict)
        and (
            run.get("uncertain") is True
            or str(run.get("status") or "").strip().upper()
            in {
                "UNCERTAIN",
                "UNRESOLVED",
                "UNRESOLVED_SUBMISSION",
                "PUBLISH_RESULT_UNCERTAIN",
                "UNCERTAIN_PUBLICATION",
                "UNRESOLVED_PUBLICATION",
            }
        )
        and not run.get("finished_at")
        for run in runs.values()
    )
    active_run = (
        scheduler_state.get("active_run_id")
        if scheduler_state_available
        else None
    )
    scheduler_ready = (
        scheduler_state_available
        and active_run in (None, "")
        and not stale_claim
        and not uncertain_claim
    )

    duplicates = [
        record
        for record in published
        if record is not matched_record
        and record.get("content_fingerprint") == fingerprint
    ]

    verified = (
        reconciliation_record.get("final_status") == FINAL_RECONCILED
        and _transaction_status(transaction) == TXN_RECONCILED
        and bool(destinations)
        and all(_destination_status(d) == DESTINATION_VERIFIED for d in destinations)
    )
    idempotent = matched_record is not None and later is None
    no_duplicates = bool(fingerprint) and not duplicates
    within_limit = (
        limit_ok
        and invalid_published_timestamps == 0
        and published_today < limit
    )
    no_reservation = reservation_state_available and reservation is None

    definitions = [
        (
            "reconciliation_verified",
            verified,
            {
                "final_status": reconciliation_record.get("final_status"),
                "destinations": destinations,
                "transaction": transaction,
            },
            ERROR_NOT_VERIFIED,
        ),
        (
            "publish_idempotency",
            idempotent,
            {
                "matching_published": matched_record,
                "later_unresolved": later,
            },
            ERROR_IDEMPOTENCY,
        ),
        (
            "duplicate_protection",
            no_duplicates,
            {
                "content_fingerprint": fingerprint,
                "other_published_matches": len(duplicates),
            },
            ERROR_DUPLICATE,
        ),
        (
            "daily_limit",
            within_limit,
            {
                "day": today,
                "timezone": policy_timezone,
                "published_today": published_today,
                "invalid_published_timestamps": invalid_published_timestamps,
                "limit": limit,
            },
            ERROR_DAILY_LIMIT,
        ),
        (
            "scheduler_authorized",
            authorized,
            {
                "scheduler": authorization.get("scheduler"),
                "enabled": scheduler_policy.get("enabled"),
                "destinations": policy.get("destinations"),
            },
            ERROR_SCHEDULER_UNAUTHORIZED,
        ),
        (
            "live_publish_config",
            live_config_ok,
            live_config_detail,
            ERROR_LIVE_CONFIG,
        ),
        (
            "scheduler_preconditions",
            scheduler_ready,
            {
                "state_available": scheduler_state_available,
                "initialized": (
                    scheduler_state.get("initialized", True)
                    if isinstance(scheduler_state, dict)
                    else False
                ),
                "active_run_id": active_run,
                "stale_claimed_runs": stale_claim,
                "uncertain_runs": uncertain_claim,
            },
            (
                ERROR_SCHEDULER_PRECONDITIONS
                if scheduler_state_available
                else ERROR_SCHEDULER_STATE_UNAVAILABLE
            ),
        ),
        (
            "no_active_reservation",
            no_reservation,
            {
                "reservation_present": reservation is not None,
                "reservation_state_available": reservation_state_available,
            },
            (
                ERROR_ACTIVE_RESERVATION
                if reservation_state_available
                else ERROR_RESERVATION_STATE_UNAVAILABLE
            ),
        ),
    ]

    gates = [
        {
            "gate": name,
            "status": "PASS" if passed else "FAIL",
            "detail": detail,
        }
        for name, passed, detail, _ in definitions
    ]
    error_code = next(
        (code for _, passed, _, code in definitions if not passed), None
    )
    return {
        "allowed": error_code is None,
        "error_code": error_code,
        "gates": gates,
    }
