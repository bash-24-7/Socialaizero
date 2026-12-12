"""Resumable, durable production orchestration for SocialAI Zero.

This module does not replace existing implementations. It adds a per-stage
durable ledger around them, enforces the persistent automation policy, and
connects the scheduler to the full workflow. Every stage is idempotent: a
completed stage is not repeated, a failed stage blocks downstream work, and
an interrupted stage is marked recoverable rather than silently retried.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import importlib
import inspect
import json
import os
import re
import stat
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import automation_policy
import candidate_store
import logical_day
from image import image_generator
from publishing import dry_run_guard, records_store

BASE_DIR = Path.home() / "SocialAI-Zero"
DEFAULT_STATE_PATH = BASE_DIR / "output" / "analysis" / "production_orchestrator_state.json"
# A distinct token per orchestrator process prevents two concurrent triggers
# from executing the same durable scheduler run twice.
_PROCESS_CLAIM_TOKEN = f"orchestrator-{os.getpid()}-{uuid.uuid4().hex[:16]}"

DISCOVERY_STAGE = "discover_capture"
CANDIDATE_STAGES = (
    "ai_review", "research", "evidence", "content_and_image", "export_media",
    "publish", "verify",
)
STAGE_ORDER = (DISCOVERY_STAGE,) + CANDIDATE_STAGES
REQUIRED_GATE_STAGES = frozenset(
    {"ai_review", "research", "evidence", "content_and_image", "export_media"}
)
EXCLUDED_FIXTURE_IDS = {"c1"}
REMOTE_CODESPACES_STAGES = frozenset(
    {"content_and_image", "export_media", "publish", "verify"}
)


def _remote_codespaces_stage(env, stage):
    backend = (
        str(env.get("VIDEO_REMOTE_BACKEND") or env.get("CODESPACE_VIDEO_BACKEND", "opencode"))
        .strip().lower()
        if isinstance(env, dict) else ""
    )
    return (
        isinstance(env, dict)
        and env.get("REMOTE_VIDEO_ENABLED") == "1"
        and backend in ("opencode", "kaggle")
        and stage in REMOTE_CODESPACES_STAGES
    )

# Completed-stage reuse is bound to the candidate fields each stage actually
# consumes.  The older identity-only hash cannot notice evidence, research,
# review, approval, or generated-assifact changes.  These mappings deliberately
# include upstream stage outputs while excluding the current stage's own
# output fields, so a stage does not invalidate itself.
_STAGE_INPUT_FIELDS = {
    "ai_review": (
        "candidate_id", "fingerprint", "post_url", "author", "author_handle",
        "text", "title", "topic", "source_type", "publisher_domain",
        "candidate_claim_sha256", "categories", "matched_terms",
        "relevance_score", "captured_at", "metrics",
    ),
    "research": (
        "candidate_id", "fingerprint", "post_url", "author", "text",
        "candidate_claim_sha256", "ai_review_status", "ai_review",
    ),
    "evidence": (
        "candidate_id", "fingerprint", "post_url", "text",
        "candidate_claim_sha256", "ai_review_status", "ai_review",
        "research_report", "research_report_sha256", "research_status",
        "research_candidate_id", "research_sources_count",
    ),
    "content_and_image": (
        "candidate_id", "fingerprint", "post_url", "author", "text", "title",
        "topic", "audience", "candidate_claim_sha256", "ai_review_status",
        "ai_review", "research_report", "research_report_sha256",
        "research_status", "research_candidate_id", "evidence_verification",
        "evidence_verification_status", "evidence_verdict", "capture_status",
        "stitch_status", "completeness", "show_more", "capture_evidence",
        "image_evidence",
    ),
    "export_media": (
        "candidate_id", "candidate_claim_sha256", "research_report_sha256",
        "generated_content_path", "generated_image_path",
        "content_generation_status",
        "image_generation_status", "content_paths", "content_approval_status",
        "evidence_verdict", "evidence_verification_status",
    ),
    "publish": (
        "candidate_id", "fingerprint", "post_url", "text",
        "candidate_claim_sha256", "ai_review_status", "ai_review",
        "research_report", "research_report_sha256", "research_status",
        "evidence_verification",
        "evidence_verification_status", "evidence_verdict",
        "content_approval_status", "content_approval",
        "content_generation_status", "generated_content_path",
        "generated_image_path", "image_generation_status", "content_paths",
    ),
    "verify": (
        "candidate_id", "fingerprint", "post_url", "text",
        "candidate_claim_sha256", "research_report_sha256",
        "content_approval_status", "evidence_verdict",
        "evidence_verification_status", "content_generation_status",
        "generated_content_path", "generated_image_path",
    ),
}

STATUS_PENDING = "PENDING"
STATUS_RUNNING = "RUNNING"
STATUS_COMPLETED = "COMPLETED"
STATUS_SKIPPED = "SKIPPED"
STATUS_DEFERRED = "DEFERRED"
STATUS_FAILED = "FAILED"
STATUS_BLOCKED = "BLOCKED"
STATUS_INTERRUPTED = "INTERRUPTED"
STATUS_UNCERTAIN = "UNCERTAIN"

_COMPLETED_ALIASES = {"COMPLETED", "OK", "SUCCESS", "VERIFIED", "PUBLISHED"}
_SKIPPED_ALIASES = {"SKIPPED", "NO_ELIGIBLE_TOPIC", "NO_CLAIMABLE_TRIGGER"}
_FAILED_ALIASES = {"FAILED", "ERROR", "BLOCKED", "REJECTED"}
_UNCERTAIN_ALIASES = {
    "UNCERTAIN", "UNCERTAIN_RESULT", "UNRESOLVED_SUBMISSION",
    "PUBLISH_UNCERTAIN", "SHARE_UNCERTAIN", "PUBLISH_RESULT_UNCERTAIN",
    "UNRESOLVED", "PARTIAL_PUBLICATION", "PUBLISHING_IN_PROGRESS",
    "UNCERTAIN_PUBLICATION",
}


class BudgetExhausted(RuntimeError):
    """Raised when the free-tier daily operation budget is exhausted."""


STATE_ERROR_INITIALIZED_FILE_MISSING = (
    "ORCHESTRATOR_STATE_INITIALIZED_FILE_MISSING"
)
STATE_ERROR_INVALID_MARKER = "ORCHESTRATOR_STATE_INITIALIZATION_MARKER_INVALID"
STATE_ERROR_MARKER_WRITE_FAILED = (
    "ORCHESTRATOR_STATE_INITIALIZATION_MARKER_WRITE_FAILED"
)


class OrchestratorStateError(ValueError):
    """A durable orchestrator-state safety invariant was violated."""

    def __init__(self, error_code, message):
        self.error_code = str(error_code)
        super().__init__(f"{self.error_code}: {message}")


class PublishingLedgerUnavailable(RuntimeError):
    """The protected publishing-record ledger cannot prove the daily cap."""

    error_code = "PUBLISHING_RECORDS_UNAVAILABLE"


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _finished_at_after(started_at):
    """Capture a completion instant strictly after the cycle start."""
    finished_at = _now_iso()
    try:
        started = datetime.fromisoformat(
            str(started_at).replace("Z", "+00:00")
        )
        finished = datetime.fromisoformat(
            str(finished_at).replace("Z", "+00:00")
        )
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        if finished.tzinfo is None:
            finished = finished.replace(tzinfo=timezone.utc)
        if finished <= started:
            finished = started + timedelta(microseconds=1)
            return finished.isoformat()
    except (TypeError, ValueError):
        pass
    return finished_at


def _today():
    return date.today().isoformat()


def _policy_timezone(context):
    policy = context.get("policy") if isinstance(context.get("policy"), dict) else {}
    scheduler = policy.get("scheduler") if isinstance(policy.get("scheduler"), dict) else {}
    return str(
        scheduler.get("timezone") or logical_day.DEFAULT_TIMEZONE
    )


def _day_from_context(context):
    """Return the canonical policy-timezone logical day for quota accounting."""
    return logical_day.logical_day(
        context.get("now"), _policy_timezone(context)
    )


def _sha256_file(path):
    path = Path(path)
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_text(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _stable_hash(value):
    """Deterministic digest of a structured evidence artifact."""
    canonical = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        default=str,
    )
    return _sha256_text(canonical)


def _failed_checks(checks):
    """Return checks that explicitly report a blocking failure."""
    failed = []
    for check in checks if isinstance(checks, (list, tuple)) else []:
        if not isinstance(check, dict):
            continue
        status = str(check.get("status") or "").strip().upper()
        if (
            check.get("passed") is False
            or status in {"FAIL", "FAILED", "ERROR", "BLOCKED", "INVALID"}
        ):
            failed.append(check)
    return failed


def _structured_success(result, *, positive_keys, statuses):
    """Interpret an offline gate result without trusting contradictory flags.

    A result is accepted only when it carries an explicit positive signal,
    or every supplied check passes. Any explicit error or failed check wins.
    """
    if result is True:
        return True
    if not isinstance(result, dict):
        return False
    if (
        result.get("error_code") or result.get("error_class")
        or result.get("reason_code")
        or _failed_checks(result.get("checks"))
    ):
        return False
    if any(result.get(key) is True for key in positive_keys):
        return True
    if str(result.get("status") or "").strip().upper() in statuses:
        return True
    checks = result.get("checks")
    if isinstance(checks, (list, tuple)) and checks and all(
        isinstance(check, dict)
        and (
            check.get("passed") is True
            or str(check.get("status") or "").strip().upper()
            in {"PASS", "PASSED", "OK", "VERIFIED", "RELEASED"}
        )
        for check in checks
    ):
        return True
    return False


def _gate_summary(result, *, positive_keys, statuses, label):
    """Normalize a gate result into portable refs/details for the ledger."""
    ok = _structured_success(result, positive_keys=positive_keys, statuses=statuses)
    status = label if ok else "INVALID"
    if isinstance(result, dict):
        error_code = (
            result.get("error_code") or result.get("error_class")
            or result.get("reason_code")
        )
    else:
        error_code = None
    if error_code and ok:
        ok = False
        status = "INVALID"
    summary = (
        result.get("summary") or result.get("reason") or result.get("message")
        if isinstance(result, dict) else None
    ) or status
    refs = {
        "status": status,
        "summary": summary,
        "checks": result.get("checks") if isinstance(result, dict) else None,
    }
    if isinstance(result, dict) and result.get("candidate_store_sha256"):
        refs["candidate_store_sha256"] = result["candidate_store_sha256"]
    details = dict(refs)
    details["ok"] = ok
    if error_code:
        details["error_code"] = error_code
    if isinstance(result, dict):
        for key in ("result", "event", "lifecycle_event", "released"):
            if key in result:
                details[key] = result.get(key)
    return ok, refs, details


def _atomic_write_json(path, data):
    """Durable write; callers must hold the records lock for the transaction."""
    records_store.atomic_durable_write_json(path, data)


def _policy_fingerprint(policy):
    return automation_policy.policy_fingerprint(policy)


def _candidate_identity_hash(record):
    """Stable hash of identity fields, not mutable stage status fields."""
    if not isinstance(record, dict):
        return None
    identity = {
        key: record.get(key)
        for key in (
            "candidate_id", "candidate_claim_sha256", "fingerprint",
            "post_url", "status_id", "author_handle", "text",
        )
        if record.get(key) is not None
    }
    return _sha256_text(json.dumps(identity, sort_keys=True, default=str))


def _candidate_stage_input_hash(record, stage):
    """Hash the mutable candidate fields consumed by one stage.

    A stage-specific fingerprint prevents stale completion from being reused
    after its evidence or upstream output changed.  It also avoids treating a
    stage's own output mutation as an input change.
    """
    if not isinstance(record, dict):
        return None
    fields = _STAGE_INPUT_FIELDS.get(stage)
    if not fields:
        return _candidate_identity_hash(record)
    consumed = {
        field: record.get(field)
        for field in fields
        if field in record
    }
    return _sha256_text(json.dumps(consumed, sort_keys=True, default=str))


class OrchestratorState:
    """Durable candidate/stage ledger with immutable stage snapshots."""

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else DEFAULT_STATE_PATH

    @staticmethod
    def _empty():
        return {
            "schema_version": 1,
            "policy_sha256": None,
            "candidates": {},
            "daily_usage": {},
            "updated_at": _now_iso(),
        }

    def initialization_marker_path(self):
        """Return the durable marker proving this state was initialized."""
        return self.path.with_name(self.path.name + ".initialized")

    def _marker_stat(self):
        marker = self.initialization_marker_path()
        try:
            target_stat = marker.lstat()
        except FileNotFoundError:
            return None
        except OSError as error:
            raise OrchestratorStateError(
                STATE_ERROR_INVALID_MARKER,
                f"Initialization marker cannot be inspected: {error}",
            ) from error
        if stat.S_ISLNK(target_stat.st_mode) or not stat.S_ISREG(
            target_stat.st_mode
        ):
            raise OrchestratorStateError(
                STATE_ERROR_INVALID_MARKER,
                "Initialization marker must be a regular, non-symlink file.",
            )
        return target_stat

    def _create_initialization_marker(self):
        """Create the owner-only marker durably, without following links."""
        marker = self.initialization_marker_path()
        records_store.ensure_private_directory(marker.parent)
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = None
        try:
            descriptor = os.open(marker, flags, 0o600)
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                descriptor = None
                stream.write(
                    "SocialAI Zero production orchestrator state initialized\n"
                )
                stream.flush()
                os.fsync(stream.fileno())
            directory_fd = os.open(
                marker.parent, os.O_RDONLY | os.O_DIRECTORY
            )
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except FileExistsError:
            # A concurrent backfill won the race. Its target must still be a
            # regular, non-symlink file.
            self._marker_stat()
        except OSError as error:
            raise OrchestratorStateError(
                STATE_ERROR_MARKER_WRITE_FAILED,
                f"Initialization marker cannot be created durably: {error}",
            ) from error
        except BaseException:
            if descriptor is not None:
                os.close(descriptor)
            raise

    def _ensure_initialization_marker(self):
        if self._marker_stat() is None:
            self._create_initialization_marker()

    def _load(self):
        marker_stat = self._marker_stat()
        if not self.path.exists():
            if marker_stat is not None:
                raise OrchestratorStateError(
                    STATE_ERROR_INITIALIZED_FILE_MISSING,
                    "Previously initialized orchestrator state is missing.",
                )
            return self._empty()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise ValueError(f"Orchestrator state unreadable: {error}") from error
        if (
            not isinstance(data, dict)
            or data.get("schema_version") != 1
            or not isinstance(data.get("candidates"), dict)
            or not isinstance(data.get("daily_usage"), dict)
        ):
            raise ValueError("Orchestrator state has an invalid schema.")
        if marker_stat is None:
            # Existing valid installations predate the marker. Backfill only
            # the marker; never rewrite or normalize the state contents.
            self._create_initialization_marker()
        return copy.deepcopy(data)

    @contextlib.contextmanager
    def _locked(self):
        with records_store.records_lock(self.path):
            yield

    def snapshot(self):
        return self._load()

    def save(self, data):
        """Write state and its durable initialization marker."""
        _atomic_write_json(self.path, data)
        self._ensure_initialization_marker()

    def set_policy_fingerprint(self, fingerprint):
        with self._locked():
            data = self._load()
            existing = data.get("policy_sha256")
            if existing and existing != fingerprint:
                raise ValueError(
                    "POLICY_CHANGED: stored checkpoints belong to a different policy."
                )
            data["policy_sha256"] = fingerprint
            data["updated_at"] = _now_iso()
            self.save(data)

    def migrate_policy_fingerprint(self, expected_stored, new_fingerprint,
                                   migration_id, authorization_source):
        """Explicitly rebaseline a checkpoint under an authorized migration.

        Historical candidate stages, stage input hashes and daily counters are
        preserved byte-for-byte; only the current policy pointer is updated.
        """
        with self._locked():
            data = self._load()
            existing = data.get("policy_sha256")
            if existing != expected_stored:
                raise ValueError(
                    "POLICY_CHANGED: checkpoint changed before migration replay."
                )
            data["policy_sha256"] = new_fingerprint
            data["policy_migration"] = {
                "migration_id": migration_id,
                "previous_policy_fingerprint": existing,
                "new_policy_fingerprint": new_fingerprint,
                "authorization_source": authorization_source,
                "migrated_at": _now_iso(),
                "historical_stages_preserved": True,
                "daily_usage_preserved": copy.deepcopy(data.get("daily_usage") or {}),
            }
            data["updated_at"] = _now_iso()
            self.save(data)
            return copy.deepcopy(data)

    @staticmethod
    def _pending(candidate_id, stage):
        return {
            "candidate_id": candidate_id,
            "stage": stage,
            "status": STATUS_PENDING,
            "attempts": 0,
            "input_refs": {},
            "input_hashes": {},
            "output_refs": {},
            "output_hashes": {},
            "provider": None,
            "model": None,
            "started_at": None,
            "finished_at": None,
            "error_class": None,
            "recovery_status": None,
            "details": {},
        }

    def stage(self, candidate_id, stage):
        data = self._load()
        candidate = data["candidates"].get(candidate_id) or {}
        record = candidate.get(stage)
        return copy.deepcopy(record) if isinstance(record, dict) else self._pending(
            candidate_id, stage
        )

    def record_stage(
        self, candidate_id, stage, status, *, attempts=None, input_refs=None,
        input_hashes=None, output_refs=None, output_hashes=None, provider=None,
        model=None, error_class=None, recovery_status=None, details=None,
    ):
        with self._locked():
            data = self._load()
            candidate = data["candidates"].setdefault(candidate_id, {})
            previous = candidate.get(stage)
            record = copy.deepcopy(previous) if isinstance(previous, dict) else self._pending(
                candidate_id, stage
            )
            if attempts is None:
                attempts = record["attempts"]
                if status in (STATUS_RUNNING, STATUS_COMPLETED, STATUS_FAILED):
                    attempts += 1
            record.update({
                "candidate_id": candidate_id,
                "stage": stage,
                "status": status,
                "attempts": int(attempts),
                "input_refs": dict(input_refs or record.get("input_refs") or {}),
                "input_hashes": dict(input_hashes or record.get("input_hashes") or {}),
                "output_refs": dict(output_refs or record.get("output_refs") or {}),
                "output_hashes": dict(output_hashes or record.get("output_hashes") or {}),
                "provider": provider,
                "model": model,
                "error_class": error_class,
                "recovery_status": recovery_status,
                "details": copy.deepcopy(details or {}),
            })
            if status == STATUS_RUNNING:
                record["started_at"] = _now_iso()
                record["finished_at"] = None
            elif status == STATUS_DEFERRED:
                # A deferral is explicitly non-terminal. In particular, a
                # dry-run publication must remain eligible for a later,
                # separately authorized live attempt.
                record["started_at"] = None
                record["finished_at"] = None
            elif status in (
                STATUS_COMPLETED, STATUS_SKIPPED, STATUS_FAILED,
                STATUS_BLOCKED, STATUS_INTERRUPTED, STATUS_UNCERTAIN,
            ):
                if not record.get("started_at"):
                    record["started_at"] = _now_iso()
                record["finished_at"] = _now_iso()
            candidate[stage] = record
            data["updated_at"] = _now_iso()
            self.save(data)
            return copy.deepcopy(record)

    def recover_interrupted(self):
        with self._locked():
            data = self._load()
            changed = 0
            for candidate in data["candidates"].values():
                if not isinstance(candidate, dict):
                    continue
                for stage, record in candidate.items():
                    if not isinstance(record, dict) or record.get("status") != STATUS_RUNNING:
                        continue
                    if stage == "publish":
                        record["status"] = STATUS_BLOCKED
                        record["recovery_status"] = "RECONCILE_REQUIRED"
                        record["error_class"] = "UNCERTAIN_PUBLICATION"
                    else:
                        record["status"] = STATUS_INTERRUPTED
                        record["recovery_status"] = "RECOVERABLE"
                    record["finished_at"] = _now_iso()
                    changed += 1
            if changed:
                data["updated_at"] = _now_iso()
                self.save(data)
            return changed

    def daily_usage(self, day=None):
        day = day or _today()
        return dict(self._load()["daily_usage"].get(day) or {})

    def reserve_daily_usage(
        self, resource, limit, day=None, *, external_usage=0,
    ):
        """Atomically reserve one unit with an optional external baseline."""
        day = day or _today()
        try:
            external_count = int(external_usage)
        except (TypeError, ValueError) as error:
            raise ValueError("External daily usage must be an integer.") from error
        if external_count < 0:
            raise ValueError("External daily usage cannot be negative.")
        with self._locked():
            data = self._load()
            usage = data["daily_usage"].setdefault(day, {})
            current = int(usage.get(resource, 0))
            if current + external_count >= int(limit):
                return False
            usage[resource] = current + 1
            data["updated_at"] = _now_iso()
            self.save(data)
            return True

    def refund_daily_usage(self, resource, day=None):
        """Return a tentatively reserved slot when no publication succeeded."""
        day = day or _today()
        with self._locked():
            data = self._load()
            usage = data["daily_usage"].get(day)
            if not isinstance(usage, dict):
                return False
            current = int(usage.get(resource, 0))
            if current < 1:
                return False
            if current == 1:
                del usage[resource]
                if not usage:
                    data["daily_usage"].pop(day, None)
            else:
                usage[resource] = current - 1
            data["updated_at"] = _now_iso()
            self.save(data)
            return True

    def daily_image_count(self, day=None):
        return int(self.daily_usage(day).get("image_generations", 0))

    def increment_daily_image(self, day=None):
        self.reserve_daily_usage(
            "image_generations",
            int(automation_policy.default_policy()["limits"]["image_generations_per_day"]),
            day,
        )
        return self.daily_image_count(day)


class ImageBudgetGuard:
    """Enforce the daily Cloudflare generation cap before each request."""

    def __init__(self, policy, state, now=None):
        self.limit = int(policy["limits"]["image_generations_per_day"])
        self.state = state
        timezone_name = _policy_timezone({"policy": policy})
        self.day = logical_day.logical_day(now, timezone_name)
        self._generate = image_generator.generate_image

    def generate(self, prompt, candidate_id=None):
        if not self.state.reserve_daily_usage("image_generations", self.limit, self.day):
            raise BudgetExhausted(
                f"Daily image budget exhausted ({self.limit} generations)."
            )
        return self._generate(prompt, candidate_id=candidate_id)


def _normalize_stage_result(result):
    if not isinstance(result, dict):
        return {
            "status": STATUS_FAILED, "error_class": "INVALID_STAGE_RESULT",
            "output_refs": {}, "output_hashes": {}, "details": {},
        }
    raw_status = str(result.get("status", "")).strip().upper()
    success = result.get("success")
    if raw_status == STATUS_DEFERRED:
        # A deferral is an explicit, safe retry decision.  It must not be
        # collapsed into FAILED (which is terminal) or into an uncertain
        # post-publish outcome.
        return {
            "status": STATUS_DEFERRED,
            "error_class": (
                result.get("error_class") or result.get("error_code")
                or "STAGE_DEFERRED"
            ),
            "provider": result.get("provider"),
            "model": result.get("model"),
            "output_refs": copy.deepcopy(result.get("output_refs") or {}),
            "output_hashes": copy.deepcopy(result.get("output_hashes") or {}),
            "details": copy.deepcopy({k: v for k, v in result.items() if k not in {
                "status", "error_class", "error_code", "provider", "model",
                "output_refs", "output_hashes",
            }}),
        }
    if raw_status in _UNCERTAIN_ALIASES:
        # Uncertainty is stronger than a contradictory success/failure flag:
        # an ambiguous publisher outcome must never be normalized into a
        # retryable failure. Reconciliation is required before another tap.
        return {
            "status": STATUS_UNCERTAIN,
            "error_class": (
                result.get("error_class") or result.get("error_code")
                or "UNCERTAIN_STAGE_RESULT"
            ),
            "provider": result.get("provider"),
            "model": result.get("model"),
            "output_refs": copy.deepcopy(result.get("output_refs") or {}),
            "output_hashes": copy.deepcopy(result.get("output_hashes") or {}),
            "details": copy.deepcopy({k: v for k, v in result.items() if k not in {
                "status", "error_class", "error_code", "provider", "model",
                "output_refs", "output_hashes",
            }}),
        }
    if success is False:
        return {
            "status": STATUS_FAILED,
            "error_class": "CONTRADICTORY_STAGE_RESULT"
            if raw_status in _COMPLETED_ALIASES
            else (result.get("error_class") or result.get("error_code") or "STAGE_FAILED"),
            "provider": result.get("provider"),
            "model": result.get("model"),
            "output_refs": {},
            "output_hashes": {},
            "details": {"reported_status": raw_status, "success": False},
        }
    if success is True and raw_status in _FAILED_ALIASES:
        return {
            "status": STATUS_FAILED,
            "error_class": "CONTRADICTORY_STAGE_RESULT",
            "provider": result.get("provider"),
            "model": result.get("model"),
            "output_refs": {},
            "output_hashes": {},
            "details": {"reported_status": raw_status, "success": True},
        }
    if success is True:
        raw_status = "COMPLETED"
    if raw_status in _COMPLETED_ALIASES:
        status = STATUS_COMPLETED
    elif raw_status in _SKIPPED_ALIASES:
        status = STATUS_SKIPPED
    elif raw_status in _FAILED_ALIASES:
        status = STATUS_FAILED
    else:
        status = STATUS_FAILED
    return {
        "status": status,
        "error_class": result.get("error_class") or result.get("error_code"),
        "provider": result.get("provider"),
        "model": result.get("model"),
        "output_refs": copy.deepcopy(result.get("output_refs") or {}),
        "output_hashes": copy.deepcopy(result.get("output_hashes") or {}),
        "details": copy.deepcopy({k: v for k, v in result.items() if k not in {
            "status", "error_class", "error_code", "provider", "model",
            "output_refs", "output_hashes",
        }}),
    }


def _effective_environment(policy, env=None):
    # Policy defaults < ambient environment < explicit caller environment.
    # The policy-owned scheduler path cannot be redirected by ambient config,
    # but an explicit env may relocate it for isolated tests.
    policy_env = automation_policy.policy_environment(policy)
    base = dict(policy_env)
    base.update(os.environ)
    # Remote-video enablement flags may live only in the private secrets
    # file; the stage gates below read env while the coordinator itself
    # already falls back to secrets. Fill gaps from secrets, never
    # override an explicitly provided environment value.
    try:
        import secrets_loader

        for _name in ("REMOTE_VIDEO_ENABLED", "VIDEO_REMOTE_BACKEND"):
            if not base.get(_name):
                _value = secrets_loader.get_secret(_name)
                if _value:
                    base[_name] = _value
    except Exception:
        pass
    base["SOCIALAI_SCHEDULE_STATE_PATH"] = str(
        Path(BASE_DIR) / policy["storage"]["scheduler_state"]
    )
    if env is not None:
        base.update({str(k): str(v) for k, v in env.items()})
    # The policy is the authorization floor. Environment may tighten live
    # publishing, never loosen it.
    #
    # CRITICAL: PUBLISHING_ENABLED=1 alone is NOT sufficient for live
    # publishing. An explicit live-publishing authorization marker
    # (SOCIALAI_LIVE_PUBLISHING_AUTHORIZED=1) must also be present. This
    # prevents a misconfigured .env file from silently authorizing live
    # publishing without deliberate operator action.
    if (
        policy_env["PUBLISHING_ENABLED"] != "1"
        or policy_env["PUBLISHING_DRY_RUN"] != "0"
    ):
        base["PUBLISHING_ENABLED"] = "0"
        base["PUBLISHING_DRY_RUN"] = "1"
    # Second gate: even if policy and .env both say PUBLISHING_ENABLED=1,
    # require an explicit authorization marker before live publishing is
    # permitted. Without it, force dry-run.
    if base.get("PUBLISHING_ENABLED") == "1":
        if base.get("SOCIALAI_LIVE_PUBLISHING_AUTHORIZED") != "1":
            base["PUBLISHING_ENABLED"] = "0"
            base["PUBLISHING_DRY_RUN"] = "1"
    return base


def _candidate_ids_from_records(records):
    """Return unique, non-fixture candidate IDs from one store snapshot."""
    candidate_ids = []
    seen = set()
    for record in records or []:
        if not isinstance(record, dict):
            continue
        candidate_id = record.get("candidate_id")
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            continue
        candidate_id = candidate_id.strip()
        if candidate_id in seen:
            raise ValueError(
                f"Candidate file contains duplicate candidate id: {candidate_id}"
            )
        seen.add(candidate_id)
        if candidate_id not in EXCLUDED_FIXTURE_IDS:
            candidate_ids.append(candidate_id)
    return candidate_ids


def _read_candidate_ids(candidate_file):
    """Return unique candidate IDs from one locked store snapshot."""
    if not Path(candidate_file).is_file():
        raise FileNotFoundError(f"Candidate file not found: {candidate_file}")
    try:
        records, _digest = candidate_store.load_candidates_snapshot(candidate_file)
    except candidate_store.CandidateStoreError as error:
        raise ValueError(f"Candidate file unreadable: {error}") from error
    return _candidate_ids_from_records(records)


def _candidate_record_snapshot(candidate_file, candidate_id):
    """Return one candidate and its exact store digest from one locked read."""
    if not Path(candidate_file).is_file():
        raise FileNotFoundError(f"Candidate file not found: {candidate_file}")
    try:
        return candidate_store.get_candidate_snapshot(candidate_file, candidate_id)
    except candidate_store.CandidateStoreError as error:
        raise ValueError(f"Candidate file unreadable: {error}") from error


def _candidate_record(candidate_file, candidate_id):
    """Return one candidate from the shared locked candidate store."""
    record, _digest = _candidate_record_snapshot(candidate_file, candidate_id)
    return record


def _mark_remaining_blocked(state, candidate_id, from_stage, error_class):
    index = STAGE_ORDER.index(from_stage) + 1 if from_stage in STAGE_ORDER else 0
    for stage in STAGE_ORDER[index:]:
        if stage == DISCOVERY_STAGE:
            continue
        current = state.stage(candidate_id, stage)
        if current["status"] in (STATUS_COMPLETED, STATUS_SKIPPED):
            continue
        state.record_stage(
            candidate_id, stage, STATUS_BLOCKED, attempts=current["attempts"],
            error_class=error_class,
            details={"reason": "UPSTREAM_STAGE_FAILED"},
        )


def _invalidate_from(state, candidate_id, from_stage, error_class):
    """Reset a stale stage and block every downstream stage until re-run."""
    index = STAGE_ORDER.index(from_stage) if from_stage in STAGE_ORDER else 0
    stages = [stage for stage in STAGE_ORDER[index:] if stage != DISCOVERY_STAGE]
    for offset, stage in enumerate(stages):
        current = state.stage(candidate_id, stage)
        if offset == 0:
            state.record_stage(
                candidate_id, stage, STATUS_PENDING, attempts=0,
                input_refs={}, input_hashes={}, output_refs={}, output_hashes={},
                details={"reason": error_class},
            )
        else:
            state.record_stage(
                candidate_id, stage, STATUS_BLOCKED, attempts=current["attempts"],
                error_class=error_class,
                details={"reason": "STALE_UPSTREAM_INPUT"},
            )


def _execute_stage(state, candidate_id, stage, runner, context):
    previous = state.stage(candidate_id, stage)
    attempts = previous["attempts"] + 1
    state.record_stage(
        candidate_id, stage, STATUS_RUNNING, attempts=attempts,
        input_refs=context.get("input_refs"),
        input_hashes=context.get("input_hashes"),
    )
    try:
        raw = runner(context)
    except Exception as error:
        raw = {
            "status": STATUS_FAILED,
            "error_class": type(error).__name__,
            "details": {"reason": "STAGE_EXCEPTION"},
        }
    outcome = _normalize_stage_result(raw)
    state.record_stage(
        candidate_id, stage, outcome["status"], attempts=attempts,
        input_refs=context.get("input_refs"),
        input_hashes=context.get("input_hashes"),
        output_refs=outcome["output_refs"],
        output_hashes=outcome["output_hashes"],
        provider=outcome["provider"],
        model=outcome["model"],
        error_class=outcome["error_class"],
        details=outcome["details"],
    )
    return outcome


def run_cycle(
    *, policy_path=None, state_path=None, candidate_file=None,
    candidate_ids=None, stage_runners=None, env=None, now=None,
    cycle_key=None,
):
    """Run one resumable production cycle using the durable policy."""
    policy = automation_policy.load_policy(policy_path)
    resolved_state = Path(state_path) if state_path is not None else (
        BASE_DIR / policy["storage"]["orchestrator_state"]
    )
    resolved_candidates = Path(candidate_file) if candidate_file is not None else (
        BASE_DIR / policy["storage"]["candidates"]
    )
    state = OrchestratorState(resolved_state)
    interrupted = state.recover_interrupted()
    effective_env = _effective_environment(policy, env)
    runners = dict(stage_runners or default_stage_runners())
    missing = [stage for stage in STAGE_ORDER if stage not in runners]
    if missing:
        raise ValueError(f"Missing stage runners: {', '.join(missing)}")

    summary = {
        "status": STATUS_COMPLETED,
        "candidate_file": str(resolved_candidates),
        "candidate_file_sha256": None,
        "policy_schema_version": policy["schema_version"],
        "publish_stage": "NOT_RUN",
        "candidates": {},
        "interrupted_recovered": interrupted,
        "recorded_at": _now_iso(),
    }
    try:
        state.set_policy_fingerprint(_policy_fingerprint(policy))
    except OrchestratorStateError:
        raise
    except ValueError:
        summary["status"] = STATUS_BLOCKED
        summary["error_class"] = "POLICY_CHANGED"
        return summary

    with mock.patch.dict(os.environ, effective_env, clear=False):
        discovery_key = "__cycle__:" + str(cycle_key or "manual")
        global_context = {
            "candidate_id": discovery_key,
            "policy": policy,
            "state": state,
            "env": effective_env,
            "candidate_file": resolved_candidates,
            "candidate": None,
            "now": now,
            "input_refs": {"candidate_file": str(resolved_candidates)},
            "input_hashes": {
                "candidate_file": None,
                "policy": _policy_fingerprint(policy),
            },
        }
        discovery = state.stage(discovery_key, DISCOVERY_STAGE)
        if discovery["status"] == STATUS_COMPLETED:
            discovery_outcome = {"status": STATUS_COMPLETED}
        else:
            discovery_outcome = _execute_stage(
                state, discovery_key, DISCOVERY_STAGE,
                runners[DISCOVERY_STAGE], global_context,
            )
        summary["discovery"] = discovery_outcome
        summary["discovery_key"] = discovery_key
        if discovery_outcome["status"] == STATUS_SKIPPED:
            summary["status"] = STATUS_SKIPPED
            return summary
        if discovery_outcome["status"] != STATUS_COMPLETED:
            summary["status"] = STATUS_BLOCKED
            return summary

        try:
            # Selection, duplicate detection and the recorded store digest all
            # come from one locked snapshot.  A later stage may update the
            # store, but it never reinterprets this selection snapshot.
            records, candidate_file_digest = (
                candidate_store.load_candidates_snapshot(resolved_candidates)
            )
            if candidate_ids is not None:
                ids = [str(cid).strip() for cid in candidate_ids if str(cid).strip()]
                if len(ids) != len(set(ids)):
                    raise ValueError("Duplicate candidate IDs were requested.")
            else:
                ids = _candidate_ids_from_records(records)
            summary["candidate_file_sha256"] = candidate_file_digest
            global_context["input_hashes"]["candidate_file"] = (
                candidate_file_digest
            )
        except (OSError, ValueError, candidate_store.CandidateStoreError):
            summary["status"] = STATUS_BLOCKED
            summary["error_class"] = "CANDIDATE_STORE_UNREADABLE"
            if candidate_ids is not None:
                for requested_id in candidate_ids:
                    requested = str(requested_id or "").strip()
                    if requested:
                        summary["candidates"][requested] = {
                            "status": STATUS_BLOCKED,
                            "error_class": "CANDIDATE_STORE_UNREADABLE",
                        }
            return summary
        max_attempts = int(policy["limits"]["stage_attempts"])
        live_publishing = dry_run_guard.is_publishing_enabled()

        for candidate_id in ids:
            try:
                candidate, _candidate_digest = _candidate_record_snapshot(
                    resolved_candidates, candidate_id
                )
            except (OSError, ValueError):
                summary["status"] = STATUS_BLOCKED
                summary["candidates"][candidate_id] = {
                    "status": STATUS_BLOCKED,
                    "error_class": "CANDIDATE_STORE_UNREADABLE",
                }
                continue
            if not isinstance(candidate, dict):
                summary["status"] = STATUS_BLOCKED
                summary["candidates"][candidate_id] = {
                    "status": STATUS_BLOCKED,
                    "error_class": "CANDIDATE_NOT_FOUND",
                }
                continue
            identity_hash = _candidate_identity_hash(candidate)
            stages = {}
            blocked = False
            for stage in CANDIDATE_STAGES:
                # Refresh the candidate and its digest from one locked read at
                # the stage boundary.  Earlier stages may have atomically
                # updated generation fields in this same store.
                try:
                    candidate, stage_candidate_digest = (
                        _candidate_record_snapshot(resolved_candidates, candidate_id)
                    )
                except (OSError, ValueError):
                    summary["status"] = STATUS_BLOCKED
                    summary["candidates"][candidate_id] = {
                        "status": STATUS_BLOCKED,
                        "error_class": "CANDIDATE_STORE_UNREADABLE",
                    }
                    blocked = True
                    break
                if not isinstance(candidate, dict):
                    summary["status"] = STATUS_BLOCKED
                    summary["candidates"][candidate_id] = {
                        "status": STATUS_BLOCKED,
                        "error_class": "CANDIDATE_NOT_FOUND",
                    }
                    blocked = True
                    break
                identity_hash = _candidate_identity_hash(candidate)
                stage_input_hash = _candidate_stage_input_hash(candidate, stage)
                record = state.stage(candidate_id, stage)
                details = record.get("details") or {}
                legacy_dry_run_reason = None
                if stage == "publish" and record["status"] == STATUS_SKIPPED:
                    if details.get("reason") == "DRY_RUN_PUBLISHING_DISABLED":
                        legacy_dry_run_reason = "DRY_RUN_PUBLISHING_DISABLED"
                elif stage == "verify" and record["status"] == STATUS_SKIPPED:
                    if details.get("reason") == "PUBLISH_STAGE_SKIPPED":
                        legacy_dry_run_reason = "PUBLISH_STAGE_DEFERRED"
                if legacy_dry_run_reason is not None:
                    # Older ledgers represented a dry-run publish as SKIPPED,
                    # which made a later authorized live retry impossible.
                    # Convert that terminal marker to a non-terminal deferral.
                    state.record_stage(
                        candidate_id, stage, STATUS_DEFERRED,
                        attempts=record["attempts"],
                        provider=record.get("provider"),
                        model=record.get("model"),
                        details={
                            **details,
                            "reason": legacy_dry_run_reason,
                            "deferred": True,
                            "migrated_from_terminal_skip": True,
                        },
                    )
                    record = state.stage(candidate_id, stage)
                stored_hashes = record.get("input_hashes") or {}
                stored_hash = stored_hashes.get("candidate")
                stored_stage_hash = stored_hashes.get("candidate_stage")
                if record["status"] in (STATUS_COMPLETED, STATUS_SKIPPED):
                    input_changed = False
                    if stored_stage_hash and stage_input_hash:
                        input_changed = stored_stage_hash != stage_input_hash
                    elif stored_hash and identity_hash:
                        # Backward compatibility for ledgers created before
                        # stage-specific candidate fingerprints existed.
                        input_changed = stored_hash != identity_hash
                    if input_changed:
                        _invalidate_from(
                            state, candidate_id, stage, "INPUT_CHANGED"
                        )
                        stages[stage] = STATUS_PENDING
                        blocked = True
                        break
                    stages[stage] = record["status"]
                    continue
                if stage == "publish" and record["status"] in (
                    STATUS_RUNNING, STATUS_INTERRUPTED, STATUS_FAILED,
                    STATUS_BLOCKED, STATUS_UNCERTAIN,
                ):
                    _mark_remaining_blocked(
                        state, candidate_id, stage, "RECONCILE_REQUIRED"
                    )
                    stages[stage] = STATUS_BLOCKED
                    blocked = True
                    break
                # A BLOCKED record reaching this point is a stale downstream
                # mark from a previous cycle: this loop only advances past
                # upstream stages that completed/skipped/deferred in this
                # pass. Treating it as terminal would poison the candidate
                # forever after a transient upstream failure, so fall
                # through and execute the stage. (The publish-stage
                # reconciliation guard above remains fail-closed.)
                if (
                    record["status"] in (STATUS_FAILED, STATUS_INTERRUPTED)
                    and record["attempts"] >= max_attempts
                ):
                    _mark_remaining_blocked(
                        state, candidate_id, stage, "STAGE_ATTEMPT_LIMIT"
                    )
                    stages[stage] = record["status"]
                    blocked = True
                    break
                publish_is_deferred = (
                    stage == "verify"
                    and state.stage(candidate_id, "publish")["status"]
                    == STATUS_DEFERRED
                )
                if (
                    (stage == "publish" and not live_publishing)
                    or publish_is_deferred
                ):
                    reason = (
                        "DRY_RUN_PUBLISHING_DISABLED"
                        if stage == "publish"
                        else "PUBLISH_STAGE_DEFERRED"
                    )
                    state.record_stage(
                        candidate_id, stage, STATUS_DEFERRED,
                        attempts=record["attempts"],
                        details={"reason": reason, "deferred": True},
                    )
                    if stage == "publish":
                        # Keep the historical summary token for callers while
                        # making the durable stage explicitly non-terminal.
                        summary["publish_stage"] = "SKIPPED_DRY_RUN"
                        summary["publish_stage_state"] = STATUS_DEFERRED
                    stages[stage] = STATUS_DEFERRED
                    continue
                if _remote_codespaces_stage(global_context["env"], stage):
                    state.record_stage(
                        candidate_id, stage, STATUS_DEFERRED,
                        attempts=record["attempts"],
                        details={
                            "reason": "REMOTE_CODESPACES_PRODUCTION",
                            "deferred": True,
                        },
                    )
                    stages[stage] = STATUS_DEFERRED
                    continue
                context = dict(global_context)
                context.update({
                    "candidate_id": candidate_id,
                    "candidate": candidate,
                    "input_refs": {
                        "candidate_file": str(resolved_candidates),
                        "candidate_id": candidate_id,
                    },
                    "input_hashes": {
                        "candidate_file": stage_candidate_digest,
                        "candidate": identity_hash,
                        "candidate_stage": stage_input_hash,
                        "policy": _policy_fingerprint(policy),
                    },
                })
                outcome = _execute_stage(
                    state, candidate_id, stage, runners[stage], context
                )
                if (
                    stage in REQUIRED_GATE_STAGES
                    and outcome["status"] == STATUS_SKIPPED
                ):
                    outcome["status"] = STATUS_FAILED
                    outcome["error_class"] = "REQUIRED_GATE_SKIPPED"
                    state.record_stage(
                        candidate_id, stage, STATUS_FAILED,
                        attempts=record["attempts"] + 1,
                        input_refs=context["input_refs"],
                        input_hashes=context["input_hashes"],
                        error_class="REQUIRED_GATE_SKIPPED",
                        details=outcome["details"],
                    )
                stages[stage] = outcome["status"]
                if outcome["status"] not in (STATUS_COMPLETED, STATUS_SKIPPED):
                    _mark_remaining_blocked(
                        state, candidate_id, stage,
                        outcome["error_class"] or "STAGE_FAILED",
                    )
                    blocked = True
                    break
            summary["candidates"][candidate_id] = {
                "status": STATUS_BLOCKED if blocked else STATUS_COMPLETED,
                "stages": stages,
            }
            if blocked:
                summary["status"] = STATUS_BLOCKED
        # Keep the digest of the exact locked snapshot used for candidate
        # selection.  Stage-level records carry their own post-update digest.
        summary["candidate_file_sha256"] = candidate_file_digest
        return summary


def _discover_capture(context):
    """Run bounded fresh international discovery, then capture.

    Fresh topics are persisted by ``fresh_topic_discovery`` into the normal
    inventory path used by ``topic_discovery.select_topic``. Trend selection
    keeps its transparent six-component scoring; no metric is fabricated and
    no viral outcome is claimed.
    """
    import automation_runner
    import fresh_topic_discovery

    fresh = fresh_topic_discovery.discover(
        root=BASE_DIR, now=context["now"], env=context["env"]
    )
    result = automation_runner.run_automated_session(
        env=context["env"], now=context["now"]
    )
    accepted = (
        (fresh.get("topics") or fresh.get("accepted") or [])
        if isinstance(fresh, dict) else []
    )
    rejected = fresh.get("rejected") if isinstance(fresh, dict) else []
    health = (
        (fresh.get("source_health") or fresh.get("health") or [])
        if isinstance(fresh, dict) else []
    )
    return {
        "status": result.get("status"),
        "output_refs": {
            "eligible_candidate_ids": result.get("eligible_candidate_ids", []),
        },
        "details": {
            "collection_report": result.get("collection_report", {}),
            "fresh_discovery": {
                "accepted": len(accepted) if isinstance(accepted, list) else 0,
                "rejected": len(rejected) if isinstance(rejected, list) else 0,
                "sources_checked": len(health) if isinstance(health, list) else 0,
                "record_file": fresh_topic_discovery.FRESH_TOPICS_FILE,
            },
            "trend_scoring": (
                "topic_discovery._score_candidate: six transparent "
                "components (relevance, freshness, interest, audience, "
                "diversity, coverage) plus a weighted total; "
                "no viral outcome is guaranteed."
            ),
        },
    }


def _review(context):
    from ai import trend_reviewer as reviewer

    candidate_file = Path(context["candidate_file"])
    with mock.patch.object(reviewer, "CANDIDATE_FILE", candidate_file):
        reviewer.review_pending_candidates(
            target_candidate_id=context["candidate_id"]
        )
    record, candidate_digest = _candidate_record_snapshot(
        candidate_file, context["candidate_id"]
    )
    if not isinstance(record, dict):
        return {
            "status": STATUS_FAILED,
            "error_class": "AI_REVIEW_NOT_COMPLETED",
            "output_refs": {"candidate_id": context["candidate_id"]},
            "output_hashes": {"candidate_file": candidate_digest},
        }
    if record.get("ai_review_status") in (None, "PENDING", "AI_REVIEW_ERROR"):
        # An errored review is not a completed stage: fail so the
        # orchestrator retries (bounded by stage attempts) instead of
        # caching COMPLETED over a candidate research will never accept.
        return {
            "status": STATUS_FAILED,
            "error_class": "AI_REVIEW_NOT_COMPLETED",
            "output_refs": {"candidate_id": context["candidate_id"]},
            "output_hashes": {"candidate_file": candidate_digest},
        }
    return {
        "status": STATUS_COMPLETED,
        "output_refs": {
            "ai_review_id": record.get("ai_review_id"),
            "ai_review_status": record.get("ai_review_status"),
        },
        "output_hashes": {"candidate_file": candidate_digest},
    }


def _research(context):
    from research import research_coordinator as coordinator

    candidate_file = Path(context["candidate_file"])
    with mock.patch.object(coordinator, "CANDIDATE_FILE", candidate_file):
        coordinator.research_candidates(
            target_candidate_id=context["candidate_id"]
        )
    record, candidate_digest = _candidate_record_snapshot(
        candidate_file, context["candidate_id"]
    )
    record = record if isinstance(record, dict) else {}
    report = record.get("research_report")
    if (
        record.get("research_status") != "COMPLETED"
        or record.get("research_candidate_id") != context["candidate_id"]
    ):
        return {
            "status": STATUS_FAILED,
            "error_class": "RESEARCH_NOT_COMPLETED",
            "output_refs": {"research_report": report},
            "output_hashes": {
                "candidate_file": candidate_digest,
                "report": _sha256_file(report) if report else None,
            },
        }
    return {
        "status": STATUS_COMPLETED,
        "output_refs": {"research_report": report},
        "output_hashes": {
            "candidate_file": candidate_digest,
            "report": _sha256_file(report) if report else None,
        },
    }


def _evidence(context):
    from research import evidence_verifier as verifier

    candidate_file = Path(context["candidate_file"])
    with mock.patch.object(verifier, "CANDIDATE_FILE", candidate_file):
        verifier.run_verification(
            target_candidate_id=context["candidate_id"]
        )
    record, candidate_digest = _candidate_record_snapshot(
        candidate_file, context["candidate_id"]
    )
    record = record if isinstance(record, dict) else {}
    verdict = verifier.validate_evidence_for_candidate(record)
    if not verdict.get("ok"):
        return {
            "status": STATUS_FAILED,
            "error_class": verdict.get("error_code") or "EVIDENCE_NOT_VERIFIED",
            "provider": "gemini",
            "model": context["policy"]["providers"]["gemini_model"],
            "output_refs": {"candidate_file": str(candidate_file)},
            "output_hashes": {"candidate_file": candidate_digest},
            "details": {"reasons": verdict.get("reasons", [])},
        }
    return {
        "status": STATUS_COMPLETED,
        "provider": "gemini",
        "model": context["policy"]["providers"]["gemini_model"],
        "output_refs": {
            "verdict": record.get("evidence_verdict"),
            "report": record.get("evidence_report_path"),
        },
        "output_hashes": {"candidate_file": candidate_digest},
    }


def _content_and_image(context):
    """Connect the existing strategy, engagement, generation and quality gates.

    The orchestrator never rewrites prompts or captions. It supplies only
    verified facts to the existing strategy/generator seams, injects the
    budget-guarded image generator, and records the resulting artifacts.
    """
    import content_strategy
    from ai import content_generator as generator
    from publishing import caption_quality
    from publishing import meta_business_suite_caption as caption_mod

    candidate_file = Path(context["candidate_file"])
    source, candidate_digest = _candidate_record_snapshot(
        candidate_file, context["candidate_id"]
    )
    source = source if isinstance(source, dict) else {}
    verified_facts = []
    quality_context = getattr(caption_mod, "_quality_context", None)
    if callable(quality_context):
        try:
            _verified_strategy, verified_facts = quality_context(source)
        except Exception:
            verified_facts = []
    if not isinstance(verified_facts, list):
        verified_facts = []
    if not source.get("evidence_verdict") == "VERIFIED_FOR_CONTENT":
        verified_facts = []

    # The strategy is derived from the same verified facts the existing
    # generator consumes; unverified source wording never reaches generation.
    strategy = content_strategy.classify_story({
        "title": source.get("title") or source.get("topic") or "",
        "text": source.get("text") or "",
        "facts": verified_facts,
        "verified": bool(verified_facts),
    })
    if not isinstance(strategy, dict):
        strategy = {}
    if verified_facts:
        strategy = dict(strategy)
        strategy["key_facts"] = verified_facts
    engagement = content_strategy.engagement_plan(strategy)
    if not isinstance(engagement, list):
        engagement = []

    eligible = getattr(content_strategy, "is_eligible_for_generation", None)
    if callable(eligible) and not eligible(strategy):
        return {
            "status": STATUS_FAILED,
            "error_class": "STRATEGY_NOT_PUBLICATION_READY",
            "output_refs": {
                "candidate_file": str(candidate_file),
                "strategy": strategy,
                "engagement_plan": engagement,
            },
            "output_hashes": {
                "candidate_file": candidate_digest,
                "strategy": _stable_hash(strategy),
                "engagement_plan": _stable_hash(engagement),
            },
            "details": {
                "reason": "Only verified, publication-ready facts reach generation."
            },
        }

    candidate_refs = {"candidate_file": str(candidate_file)}
    candidate_hashes = {"candidate_file": candidate_digest}
    base_refs = {
        **candidate_refs,
        "strategy": strategy,
        "engagement_plan": engagement,
    }
    base_hashes = {
        **candidate_hashes,
        "strategy": _stable_hash(strategy),
        "engagement_plan": _stable_hash(engagement),
    }

    guard = ImageBudgetGuard(
        context["policy"], context["state"], now=context["now"]
    )
    with mock.patch.object(generator, "CANDIDATE_FILE", candidate_file):
        generator.generate_approved_content(
            require_verification=True,
            image_generator_fn=guard.generate,
            target_candidate_id=context["candidate_id"],
        )

    # Content quality validation: enforce the six-section contract before
    # proceeding. Never rewrite content; only reject non-conforming output.
    # Reload the record and digest together after the generator's atomic
    # candidate-store patch so the stage evidence describes the same bytes.
    record, candidate_digest = _candidate_record_snapshot(
        candidate_file, context["candidate_id"]
    )
    record = record if isinstance(record, dict) else {}
    current_hashes = {**base_hashes, "candidate_file": candidate_digest}
    content_path = record.get("generated_content_path")
    if content_path:
        from ai import content_writer as content_writer_mod
        try:
            content_text = Path(content_path).read_text(encoding="utf-8")
            quality = content_writer_mod.validate_generated_content(content_text)
        except Exception:
            quality = {"ok": False, "reasons": ["content_read_failed"]}
        if not quality.get("ok"):
            return {
                "status": STATUS_FAILED,
                "error_class": "CONTENT_QUALITY_FAILED",
                "output_refs": {
                    **base_refs,
                    "content_path": content_path,
                },
                "output_hashes": {
                    **current_hashes,
                    "content_validation": _stable_hash(quality),
                },
                "details": {"reasons": quality.get("reasons", [])},
            }

    if record.get("content_generation_status") != "COMPLETED":
        return {
            "status": STATUS_FAILED,
            "error_class": record.get("content_approval_status")
            or "CONTENT_NOT_COMPLETED",
            "output_refs": base_refs,
            "output_hashes": current_hashes,
        }

    # The generated content must still be bound to the claim, research and
    # evidence revisions that produced it.  Content that was generated from a
    # different revision, or whose bytes changed after the content stage,
    # never reaches the publish stage.
    provenance_check = getattr(generator, "content_provenance", None)
    if callable(provenance_check):
        try:
            provenance = provenance_check(record)
        except Exception:
            provenance = {"matches": False, "reasons": ["PROVENANCE_CHECK_FAILED"]}
        if not isinstance(provenance, dict) or not provenance.get("matches"):
            reasons = (
                provenance.get("reasons")
                if isinstance(provenance, dict)
                else ["PROVENANCE_CHECK_FAILED"]
            )
            return {
                "status": STATUS_FAILED,
                "error_class": "CONTENT_PROVENANCE_MISMATCH",
                "output_refs": {
                    **base_refs,
                    "content_path": record.get("generated_content_path"),
                },
                "output_hashes": {
                    **current_hashes,
                    "content": _sha256_file(
                        record.get("generated_content_path")
                    ) if record.get("generated_content_path") else None,
                },
                "details": {"reasons": list(reasons or [])},
            }

    if record.get("image_generation_status") in ("ERROR", "NO_PROMPT"):
        return {
            "status": STATUS_FAILED,
            "error_class": record.get("image_generation_status"),
            "output_refs": base_refs,
            "output_hashes": current_hashes,
        }

    content_path = record.get("generated_content_path")
    image_path = record.get("generated_image_path")
    image_hash = _sha256_file(image_path) if image_path else None
    selection = None
    select_caption = getattr(caption_mod, "select_caption", None)
    if callable(select_caption):
        try:
            selection = select_caption(record)
        except Exception as error:
            selection = {
                "success": False,
                "error_code": type(error).__name__,
                "error": str(error)[:300],
            }
    if not isinstance(selection, dict) or not selection.get("success"):
        failure = selection if isinstance(selection, dict) else {}
        return {
            "status": STATUS_FAILED,
            "error_class": failure.get("error_code") or "CAPTION_NOT_SELECTED",
            "output_refs": {
                **base_refs,
                "content_path": content_path,
                "image_path": image_path,
                "caption_validation": failure,
            },
            "output_hashes": {
                **current_hashes,
                "content": _sha256_file(content_path) if content_path else None,
                "image": image_hash,
                "caption_validation": _stable_hash(failure),
            },
        }

    caption = selection.get("caption")
    validate_final = getattr(caption_quality, "validate_final_caption", None)
    if callable(validate_final):
        try:
            caption_validation = validate_final(caption, strategy, verified_facts)
        except Exception as error:
            caption_validation = {
                "ok": False,
                "reasons": [type(error).__name__],
                "error": str(error)[:300],
            }
    else:
        caption_validation = selection.get("quality") or {
            "ok": False, "reasons": ["CAPTION_VALIDATOR_UNAVAILABLE"]
        }
    if not isinstance(caption_validation, dict):
        caption_validation = {"ok": False, "reasons": ["INVALID_CAPTION_VALIDATION"]}
    caption_hash = _sha256_text(caption) if caption else None
    refs = {
        **base_refs,
        "content_path": content_path,
        "image_path": image_path,
        "caption_artifact": content_path,
        "caption_sha256": caption_hash,
        "caption_validation": caption_validation,
        "image_generation": {
            "status": record.get("image_generation_status"),
            "path": image_path,
        },
    }
    hashes = {
        **current_hashes,
        "content": _sha256_file(content_path) if content_path else None,
        "image": image_hash,
        "caption_validation": _stable_hash(caption_validation),
        "image_generation": image_hash,
    }
    if not caption_validation.get("ok"):
        return {
            "status": STATUS_FAILED,
            "error_class": "CAPTION_QUALITY_FAILED",
            "output_refs": refs,
            "output_hashes": hashes,
            "details": {"reasons": caption_validation.get("reasons") or []},
        }
    _env = context.get("env") or {}
    _kimi = str(_env.get("SOCIALAI_CONTENT_PROVIDER") or "gemini").strip().lower() == "kimi"
    return {
        "status": STATUS_COMPLETED,
        "provider": "kimi" if _kimi else "gemini",
        "model": (_env.get("KIMI_MODEL") or "kimi-k3.1-pro") if _kimi else (context.get("policy") or {}).get("providers", {}).get(
            "gemini_model"
        ),
        "output_refs": refs,
        "output_hashes": hashes,
    }


def _export_media(context):
    import media_indexer
    import mbs_media_picker
    import shared_image_export

    candidate_file = Path(context["candidate_file"])
    record, candidate_digest = _candidate_record_snapshot(
        candidate_file, context["candidate_id"]
    )
    record = record if isinstance(record, dict) else {}
    import image_evidence

    media_ok, media_reasons = image_evidence.image_evidence_gate(record)
    if not media_ok:
        return {
            "status": STATUS_FAILED,
            "error_class": "UNVERIFIED_IMAGE_EVIDENCE",
            "output_refs": {"candidate_file": str(candidate_file)},
            "output_hashes": {"candidate_file": candidate_digest},
            "details": {"reasons": media_reasons},
        }
    image_path = record.get("generated_image_path")
    if not image_path:
        return {
            "status": STATUS_FAILED,
            "error_class": "NO_GENERATED_IMAGE",
            "output_refs": {"candidate_file": str(candidate_file)},
            "output_hashes": {"candidate_file": candidate_digest},
        }
    if not Path(image_path).is_absolute():
        image_path = str(BASE_DIR / image_path)
    exported = shared_image_export.export_shared_image(
        image_path, identity=context["candidate_id"], candidate=record
    )
    refs = {
        "private_path": exported.get("private_path"),
        "shared_path": exported.get("shared_path"),
    }
    if not exported.get("ok"):
        return {
            "status": STATUS_FAILED,
            "error_class": "SHARED_EXPORT_FAILED",
            "output_refs": refs,
            "details": {"reason": "EXPORT_VALIDATION_FAILED"},
        }
    index_status, index_info = media_indexer.index_and_verify(
        exported["shared_path"], candidate=record
    )
    if index_status != media_indexer.STATUS_INDEXED:
        return {
            "status": STATUS_FAILED,
            "error_class": index_status,
            "output_refs": {**refs, "media_indexing": index_info},
            "output_hashes": {"shared_image": exported.get("sha256")},
            "details": {"index": index_info},
        }
    ok, picker_info, reason = mbs_media_picker.verify_shared_image(
        exported["shared_path"],
        expected_sha256=exported.get("sha256"),
        expected_dimensions=(exported.get("width"), exported.get("height")),
    )
    if not ok:
        return {
            "status": STATUS_FAILED,
            "error_class": "SHARED_IMAGE_IDENTITY_UNVERIFIED",
            "output_refs": refs,
            "output_hashes": {"shared_image": exported.get("sha256")},
            "details": {"reason": reason, "picker": picker_info},
        }
    return {
        "status": STATUS_COMPLETED,
        "output_refs": {
            **refs,
            "filename": Path(exported["shared_path"]).name,
            "dimensions": [exported["width"], exported["height"]],
            "media_indexing": index_info,
        },
        "output_hashes": {"shared_image": exported["sha256"]},
        "details": {"index": index_info, "picker": picker_info},
    }


def _normalized_field_name(name):
    return "".join(char for char in str(name).lower() if char.isalnum())


def _match_preflight_field(name, values):
    """Map a dataclass field name onto the offline context values."""
    target = _normalized_field_name(name)
    for key in values:
        if _normalized_field_name(key) == target:
            return key
    tokens = {
        token for token in re.split(r"[^a-z0-9]+", str(name).lower()) if token
    }
    for key in values:
        key_tokens = {
            token for token in re.split(r"[^a-z0-9]+", str(key).lower()) if token
        }
        if tokens and tokens <= key_tokens:
            return key
    return None


def _preflight_timestamp(value):
    """Best-effort conversion of a context timestamp for freshness checks."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        return value.timestamp()
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _call_preflight_validator(
    validator, preflight_context, policy, now,
    *, require_identity_evidence=False,
):
    """Call the validator in static-only mode with legacy-seam compatibility."""
    requested = {
        "policy": policy,
        "now": now,
        "require_identity_evidence": require_identity_evidence,
    }
    try:
        signature = inspect.signature(validator)
    except (TypeError, ValueError):
        signature = None

    if signature is not None:
        parameters = signature.parameters
        accepts_any_keyword = any(
            parameter.kind == inspect.Parameter.VAR_KEYWORD
            for parameter in parameters.values()
        )
        kwargs = {}
        for name, value in requested.items():
            parameter = parameters.get(name)
            if accepts_any_keyword or (
                parameter is not None
                and parameter.kind in (
                    inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    inspect.Parameter.KEYWORD_ONLY,
                )
            ):
                kwargs[name] = value
        return validator(preflight_context, **kwargs)

    # Opaque callables are uncommon, but injected validators may still reject
    # the new keyword. Retry only for an explicit unexpected-keyword error;
    # never mask a TypeError raised by validator logic.
    try:
        return validator(preflight_context, **requested)
    except TypeError as error:
        message = str(error)
        if "unexpected keyword argument" not in message:
            raise
    try:
        return validator(preflight_context, policy=policy)
    except TypeError as error:
        if "unexpected keyword argument" not in str(error):
            raise
    return validator(preflight_context)


def _build_preflight_context(context, candidate, candidate_file):
    """Build the candidate-specific OFFLINE preflight context.

    Field names are resolved defensively from the validator's dataclass so a
    mock or a future seam rename cannot be silently misinterpreted.
    """
    preflight = importlib.import_module("publishing.live_caption_preflight")
    cls = getattr(preflight, "CandidatePreflightContext", None)
    candidate = candidate if isinstance(candidate, dict) else {}
    policy = context.get("policy") if isinstance(context.get("policy"), dict) else {}
    candidate_id = context.get("candidate_id") or candidate.get("candidate_id")
    store_path = (
        candidate_file or context.get("candidate_file")
        or candidate.get("candidate_store_path") or candidate.get("candidate_file")
    )
    content_path = candidate.get("generated_content_path") or candidate.get(
        "content_path"
    )
    image_path = candidate.get("generated_image_path") or candidate.get("image_path")
    content_paths = candidate.get("content_paths")
    if not content_path and isinstance(content_paths, dict):
        content_path = content_paths.get("full_content")
    caption_artifact = (
        candidate.get("caption_artifact") or candidate.get("caption_path")
        or content_path
    )
    caption_hash = (
        candidate.get("caption_sha256") or candidate.get("expected_caption_sha256")
        or candidate.get("expected_caption_hash")
        or (_sha256_file(caption_artifact) if caption_artifact else None)
    )
    export_refs = {}
    export_hashes = {}
    content_refs = {}
    content_hashes = {}
    state = context.get("state")
    if state is not None and candidate_id:
        for stage_name, refs, hashes in (
            ("export_media", export_refs, export_hashes),
            ("content_and_image", content_refs, content_hashes),
        ):
            try:
                record = state.stage(candidate_id, stage_name)
            except Exception:
                record = None
            if isinstance(record, dict):
                refs.update(record.get("output_refs") or {})
                hashes.update(record.get("output_hashes") or {})
    if not caption_hash:
        # content_hashes["caption_validation"] is a hash of the validation
        # object, not of the caption artifact. Never substitute it here.
        caption_hash = content_refs.get("caption_sha256")
    image_hash = (
        candidate.get("expected_image_sha256")
        or candidate.get("image_sha256")
        or candidate.get("generated_image_sha256")
        or export_hashes.get("shared_image")
        or export_hashes.get("image")
        or (_sha256_file(image_path) if image_path else None)
    )
    destinations = (
        policy.get("destinations") or candidate.get("destinations") or []
    )
    identity_evidence = (
        candidate.get("fresh_identity_evidence")
        or candidate.get("identity_evidence")
        or context.get("fresh_identity_evidence")
    )
    # The candidate's generic ``fingerprint`` is a content fingerprint and
    # must never be treated as an MBS identity binding. Static preflight uses
    # the canonical authorized identity unless an explicit identity-only field
    # was supplied. Pre-device identity evidence is deferred to the publisher.
    fingerprint = (
        candidate.get("expected_fingerprint")
        or candidate.get("identity_fingerprint")
        or candidate.get("mbs_fingerprint")
        or context.get("expected_fingerprint")
        or context.get("identity_fingerprint")
        or context.get("mbs_fingerprint")
    )
    if not fingerprint:
        from publishing import mbs_identity

        try:
            fingerprint = mbs_identity.expected_fingerprint()
        except Exception:
            # Leaving the fingerprint unset makes the static validator fail
            # closed; never fall back to the candidate's content fingerprint.
            fingerprint = None
    if not isinstance(identity_evidence, dict) or not identity_evidence:
        identity_evidence = {
            "status": "PENDING_LIVE_VERIFICATION",
            "source": "OFFLINE_PREFLIGHT_CONTEXT",
            "candidate_id": candidate_id,
            "verified": False,
        }
    # The secure preflight writer permits evidence only beneath the
    # repository's output/evidence root.  Keep explicit context/candidate
    # overrides, but never derive the default from the candidate store's
    # parent (normally output/trends), which is outside that safe root.
    result_dir = (
        context.get("result_dir")
        or candidate.get("result_dir")
        or (Path(BASE_DIR) / "output" / "evidence" / "preflight")
    )
    values = {
        "candidate_id": candidate_id,
        "candidate_store_path": str(store_path) if store_path else None,
        "candidate_file": str(store_path) if store_path else None,
        "candidate_store_file": str(store_path) if store_path else None,
        "content_path": content_path,
        "generated_content_path": content_path,
        "image_path": image_path,
        "generated_image_path": image_path,
        "expected_image_sha256": image_hash,
        "image_sha256": image_hash,
        "caption_artifact": caption_artifact,
        "caption_path": caption_artifact,
        "caption_sha256": caption_hash,
        "expected_caption_sha256": caption_hash,
        "expected_caption_hash": caption_hash,
        "authorized_destinations": list(destinations),
        "destinations": list(destinations),
        "expected_fingerprint": fingerprint,
        "fresh_identity_evidence": identity_evidence,
        "identity_evidence": identity_evidence,
        "fresh_identity_evidence_placeholder": identity_evidence,
        "result_dir": str(result_dir) if result_dir else None,
        "policy": policy,
        "now": context.get("now"),
    }
    fields = getattr(cls, "__dataclass_fields__", None)
    if isinstance(fields, dict):
        kwargs = {}
        for name in fields:
            source_key = _match_preflight_field(name, values)
            kwargs[name] = values[source_key] if source_key else None
    else:
        kwargs = {
            key: values[key] for key in (
                "candidate_id", "candidate_store_path", "content_path",
                "image_path", "caption_artifact", "caption_sha256",
                "authorized_destinations", "expected_fingerprint",
                "fresh_identity_evidence",
            )
        }
    if callable(cls):
        try:
            return cls(**kwargs)
        except TypeError:
            try:
                return cls(**values)
            except TypeError:
                return values
    return values


def _published_auto_publish_count(day, timezone_name):
    """Count terminal auto-publish records on the canonical logical day."""
    from publishing.meta_business_suite_publisher import (
        PUBLISH_OPERATION,
        PUBLISHING_RECORDS_FILE,
        STATUS_PUBLISHED,
        load_publishing_records,
    )

    records_path = Path(PUBLISHING_RECORDS_FILE)
    try:
        target_stat = records_path.lstat()
    except OSError as error:
        raise PublishingLedgerUnavailable(
            "Durable publishing records are missing or inaccessible."
        ) from error
    if stat.S_ISLNK(target_stat.st_mode) or not stat.S_ISREG(
        target_stat.st_mode
    ):
        raise PublishingLedgerUnavailable(
            "Durable publishing records must be a regular, non-symlink file."
        )
    try:
        records = load_publishing_records()
    except Exception as error:
        raise PublishingLedgerUnavailable(
            "Durable publishing records could not be loaded."
        ) from error
    if not isinstance(records, list):
        raise PublishingLedgerUnavailable(
            "Durable publishing records returned an invalid ledger."
        )
    count = 0
    for record in records:
        if not isinstance(record, dict):
            continue
        if record.get("operation") != PUBLISH_OPERATION:
            continue
        if str(record.get("status") or "").strip().upper() != STATUS_PUBLISHED:
            continue
        if logical_day.record_logical_day(record, timezone_name) == day:
            count += 1
    return count


def _publish(context):
    import automation_scheduler
    from publishing import live_publish_limit
    from publishing import publication_capability as capability_mod
    from publishing.meta_business_suite_attachment import (
        canonicalize_attachment_identity,
        normalize_attachment_identity,
    )
    from publishing.meta_business_suite_publisher import (
        ERROR_PUBLISH_RECONCILIATION_REQUIRED,
        PUBLISHING_RECORDS_FILE,
        STATUS_PUBLISHED,
        STATUS_UNCERTAIN as PUBLISHER_STATUS_UNCERTAIN,
        has_unresolved_attempt,
        is_published,
        publish_candidate,
    )
    from publishing import mbs_identity
    from publishing import meta_business_suite_publisher as publisher_mod

    candidate_id = context["candidate_id"]
    env = context["env"]
    if not dry_run_guard.is_publishing_enabled(environ=env):
        return {"status": STATUS_SKIPPED, "details": {"reason": "DRY_RUN"}}
    if env.get("MEDIA_MODE") == "video":
        from video.remote.publishing import ready_package_for_candidate
        package = ready_package_for_candidate(BASE_DIR / "output" / "video_production", candidate_id)
        if package is None:
            return {"status": STATUS_DEFERRED, "error_class": "REMOTE_VIDEO_NOT_READY",
                    "details": {"reason": "Candidate-specific verified video package is required."}}
        if env.get("MBS_VIDEO_UI_VERIFIED") != "1":
            return {"status": STATUS_DEFERRED, "error_class": "MBS_VIDEO_DRY_RUN_REQUIRED",
                    "details": {"reason": "Legacy image publishing is never reused as video proof."}}

    # OFFLINE, candidate-specific context validation happens before the
    # reservation, the scheduler gate and every Android interaction. The
    # actual live MBS preflight stays inside the publisher after reservation.
    try:
        preflight = importlib.import_module("publishing.live_caption_preflight")
    except Exception:
        preflight = None
    validator = getattr(preflight, "validate_preflight_context", None)
    if not callable(validator):
        return {
            "status": STATUS_DEFERRED,
            "error_class": "LIVE_PREFLIGHT_CONTEXT_UNAVAILABLE",
            "details": {
                "error_code": "PREFLIGHT_VALIDATOR_UNAVAILABLE",
                "reason": "Offline preflight validator is unavailable.",
                "retryable": True,
                "retry_class": "TRANSIENT",
            },
        }
    try:
        preflight_context = _build_preflight_context(
            context, context.get("candidate"), context.get("candidate_file")
        )
        validation = _call_preflight_validator(
            validator, preflight_context, context.get("policy"),
            _preflight_timestamp(context.get("now")),
            require_identity_evidence=False,
        )
    except Exception as error:
        validation = {
            "ok": False,
            "error_code": type(error).__name__,
            "error": str(error)[:300],
            "transient": True,
        }
    validation_ok, validation_refs, validation_details = _gate_summary(
        validation,
        positive_keys=("ok", "valid", "passed", "success"),
        statuses=("VALID", "PASSED", "VERIFIED", "OK", "COMPLETED"),
        label="VALID",
    )
    if not validation_ok:
        transient = bool(
            isinstance(validation, dict) and validation.get("transient")
        )
        return {
            "status": STATUS_DEFERRED if transient else STATUS_BLOCKED,
            "error_class": (
                "LIVE_PREFLIGHT_CONTEXT_UNAVAILABLE"
                if transient
                else "LIVE_PREFLIGHT_CONTEXT_INVALID"
            ),
            "output_refs": {"preflight_validation": validation_refs},
            "details": {
                "error_code": validation_details.get("error_code")
                or "LIVE_PREFLIGHT_CONTEXT_INVALID",
                "checks": validation_details.get("checks"),
                "preflight_validation": validation_details,
                "retryable": transient,
                "retry_class": (
                    "TRANSIENT" if transient else "DEFINITIVE_PRE_ANDROID"
                ),
            },
        }

    def with_preflight(result):
        if not isinstance(result, dict):
            result = {"status": STATUS_FAILED}
        enriched = dict(result)
        enriched["output_refs"] = {
            **(result.get("output_refs") or {}),
            "preflight_validation": validation_refs,
        }
        enriched["details"] = {
            **(result.get("details") or {}),
            "preflight_validation": validation_details,
        }
        return enriched

    authorization = {
        "eligible": True,
        "status": STATUS_COMPLETED,
        "candidate_id": candidate_id,
        "source": "ORCHESTRATOR_GATES_PASSED",
    }
    if not automation_scheduler.should_publish(authorization, env=env):
        return with_preflight({
            "status": STATUS_BLOCKED,
            "error_class": "PUBLISH_NOT_AUTHORIZED",
        })
    reservation = live_publish_limit.get_reservation(
        records_file=PUBLISHING_RECORDS_FILE
    )
    if reservation is not None:
        return with_preflight({
            "status": STATUS_BLOCKED,
            "error_class": "LIVE_PUBLISH_RESERVATION_ACTIVE",
            "output_refs": {"reservation": reservation},
            "details": {
                "retryable": False,
                "retry_class": "DEFINITIVE_PRE_ANDROID",
                "reason": (
                    "An active live-publish reservation must be reconciled "
                    "before another attempt; do not blind-retry."
                ),
            },
        })
    quota_day = _day_from_context(context)
    timezone_name = _policy_timezone(context)
    try:
        external_published_today = _published_auto_publish_count(
            quota_day, timezone_name
        )
    except PublishingLedgerUnavailable as error:
        return with_preflight({
            "status": STATUS_DEFERRED,
            "error_class": PublishingLedgerUnavailable.error_code,
            "details": {
                "reason": str(error),
                "logical_day": quota_day,
                "retryable": True,
                "retry_class": "TRANSIENT",
            },
        })
    if is_published(candidate_id):
        return with_preflight({
            "status": STATUS_SKIPPED,
            "details": {"reason": "ALREADY_PUBLISHED"},
        })
    if has_unresolved_attempt(candidate_id):
        return with_preflight({
            "status": STATUS_BLOCKED,
            "error_class": "UNRESOLVED_PUBLICATION_ATTEMPT",
        })
    export = context["state"].stage(candidate_id, "export_media")
    if export["status"] != STATUS_COMPLETED:
        return with_preflight({
            "status": STATUS_BLOCKED,
            "error_class": "EXPORT_GATE_NOT_COMPLETED",
        })
    refs = export.get("output_refs") or {}
    hashes = export.get("output_hashes") or {}
    declared_identity = normalize_attachment_identity({
        "filename": refs.get("filename"),
        "sha256": hashes.get("shared_image"),
        "dimensions": refs.get("dimensions"),
        "export_path": refs.get("shared_path"),
    })
    if declared_identity is None:
        return with_preflight({
            "status": STATUS_BLOCKED,
            "error_class": "ATTACHMENT_IDENTITY_INVALID",
        })
    identity = canonicalize_attachment_identity(declared_identity)
    if identity is None:
        return with_preflight({
            "status": STATUS_BLOCKED,
            "error_class": "SHARED_IMAGE_CHANGED_OR_MISSING",
        })
    validated_store_sha256 = validation_refs.get("candidate_store_sha256")
    if (
        not isinstance(validated_store_sha256, str)
        or len(validated_store_sha256) != 64
    ):
        return with_preflight({
            "status": STATUS_BLOCKED,
            "error_class": "LIVE_PREFLIGHT_STORE_DIGEST_MISSING",
            "details": {
                "retryable": False,
                "retry_class": "DEFINITIVE_PRE_ANDROID",
            },
        })
    validated_record = validation.get("record") if isinstance(
        validation, dict
    ) else None
    if (
        not isinstance(validated_record, dict)
        or validated_record.get("candidate_id") != candidate_id
    ):
        # The capability must bind the exact candidate record from the same
        # locked store snapshot that produced the validated digest. Falling
        # back to a separately supplied context record would permit a partial
        # or mixed-snapshot binding.
        return with_preflight({
            "status": STATUS_BLOCKED,
            "error_class": "LIVE_PREFLIGHT_RECORD_MISSING",
            "details": {
                "retryable": False,
                "retry_class": "DEFINITIVE_PRE_ANDROID",
            },
        })
    try:
        canonical_capability_policy = capability_mod.current_policy_binding()
    except capability_mod.PublicationCapabilityError as error:
        return with_preflight({
            "status": STATUS_DEFERRED,
            "error_class": "PUBLICATION_CAPABILITY_UNAVAILABLE",
            "details": {
                "error_code": getattr(
                    error, "error_code", type(error).__name__
                ),
                "retryable": True,
                "retry_class": "TRANSIENT",
            },
        })
    capability_policy_fingerprint = canonical_capability_policy[
        "policy_fingerprint"
    ]
    capability_logical_day = canonical_capability_policy["logical_day"]
    context_policy_fingerprint = automation_policy.policy_fingerprint(
        context["policy"]
    )
    if context_policy_fingerprint != capability_policy_fingerprint:
        # The orchestrator's authorization policy and the canonical policy
        # re-read by the capability layer must be identical. A caller cannot
        # authorize against one policy revision and bind another.
        return with_preflight({
            "status": STATUS_BLOCKED,
            "error_class": "PUBLICATION_POLICY_MISMATCH",
            "details": {
                "retryable": False,
                "retry_class": "DEFINITIVE_PRE_ANDROID",
            },
        })
    try:
        publication_binding = publisher_mod.build_publication_binding(
            validated_record,
            validated_store_sha256,
        )
    except Exception as error:
        return with_preflight({
            "status": STATUS_BLOCKED,
            "error_class": "PUBLICATION_BINDING_INVALID",
            "details": {
                "error_code": getattr(
                    error, "error_code", type(error).__name__
                ),
                "retryable": False,
                "retry_class": "DEFINITIVE_PRE_ANDROID",
            },
        })

    if not context["state"].reserve_daily_usage(
        "posts", int(context["policy"]["limits"]["posts_per_day"]),
        quota_day,
        external_usage=external_published_today,
    ):
        return with_preflight({
            "status": STATUS_BLOCKED,
            "error_class": "DAILY_POST_LIMIT",
            "details": {
                "retryable": False,
                "retry_class": "DEFINITIVE_PRE_ANDROID",
                "logical_day": quota_day,
            },
        })

    # The trusted orchestrator is the only production issuer.  Issue one
    # opaque, short-lived capability after the static preflight, quota and
    # exact attachment checks have all succeeded.  The raw value is passed
    # directly to the publisher and is never persisted or included in the
    # stage result.
    capability_state_path = capability_mod.state_path_for(
        PUBLISHING_RECORDS_FILE
    )
    try:
        issued = capability_mod.issue_capability(
            candidate_id=candidate_id,
            candidate_claim_sha256=publication_binding[
                "candidate_claim_sha256"
            ],
            candidate_store_sha256=publication_binding[
                "candidate_store_sha256"
            ],
            caption_sha256=publication_binding["caption_sha256"],
            content_sha256=publication_binding["content_sha256"],
            evidence_research_sha256=publication_binding[
                "evidence_research_sha256"
            ],
            authorized_destinations=publication_binding[
                "authorized_destinations"
            ],
            policy_fingerprint=capability_policy_fingerprint,
            logical_day=capability_logical_day,
            attachment_identity=identity,
            expected_mbs_fingerprint=mbs_identity.expected_fingerprint(),
            state_path=capability_state_path,
            records_file=PUBLISHING_RECORDS_FILE,
            # Expiry and the policy logical day both use the canonical
            # capability clock/policy. The scheduler context remains useful
            # for quota accounting, but it cannot authorize a different
            # capability policy revision or logical day.
            now=None,
        )
    except capability_mod.PublicationCapabilityError as error:
        # No Android action occurred, so the tentative daily slot can be
        # released without weakening duplicate protection.
        context["state"].refund_daily_usage("posts", quota_day)
        capability_error = getattr(error, "error_code", None) or (
            capability_mod.ERROR_CAPABILITY_UNAVAILABLE
        )
        capability_retryable = capability_error in {
            capability_mod.ERROR_CAPABILITY_UNAVAILABLE,
            capability_mod.ERROR_CAPABILITY_ALREADY_ISSUED,
        }
        return with_preflight({
            "status": STATUS_DEFERRED if capability_retryable else STATUS_BLOCKED,
            "error_class": "PUBLICATION_CAPABILITY_UNAVAILABLE",
            "details": {
                "error_code": capability_error,
                "retryable": capability_retryable,
                "retry_class": (
                    "TRANSIENT"
                    if capability_retryable
                    else "DEFINITIVE_PRE_ANDROID"
                ),
            },
        })
    capability_lifecycle = {
        "capability_id": issued.get("capability_id"),
        "status": issued.get("status"),
        "issued_at": issued.get("issued_at"),
        "expires_at": issued.get("expires_at"),
        "logical_day": issued.get("logical_day"),
    }
    result = publish_candidate(
        candidate_id, require_verification=True,
        attachment_identity=identity,
        publication_capability=issued.get("capability"),
        publication_capability_state_path=capability_state_path,
        publication_policy_fingerprint=capability_policy_fingerprint,
        publication_logical_day=capability_logical_day,
        expected_candidate_store_sha256=validated_store_sha256,
    )
    # Record only non-secret lifecycle metadata.  The raw capability and its
    # digest never enter the stage result, logs or reconciliation records.
    try:
        capability_lifecycle.update(
            capability_mod.capability_state_status(
                issued.get("capability"),
                state_path=capability_state_path,
                now=None,
            )
        )
    except capability_mod.PublicationCapabilityError:
        capability_lifecycle["status"] = "UNAVAILABLE"
    normalized = result if isinstance(result, dict) else {"status": STATUS_FAILED}
    normalized = dict(normalized)
    normalized["details"] = {
        **(normalized.get("details") or {}),
        "publication_capability": capability_lifecycle,
    }
    outcome = str(normalized.get("status") or "").strip().upper()
    publish_attempted = normalized.get("publish_attempted")

    if outcome == STATUS_DEFERRED:
        # A deferral is safe to retry only when the publisher explicitly
        # marked the refusal transient. Never let an ambiguous or incomplete
        # deferral become a blind retry.
        explicitly_retryable = normalized.get("retryable") is True
        normalized = dict(normalized)
        normalized["status"] = (
            STATUS_DEFERRED if explicitly_retryable else STATUS_BLOCKED
        )
        normalized["retryable"] = explicitly_retryable
        normalized["details"] = {
            **(normalized.get("details") or {}),
            "retryable": explicitly_retryable,
            "retry_class": (
                "TRANSIENT" if explicitly_retryable
                else "DEFINITIVE_PRE_ANDROID"
            ),
        }
        outcome = normalized["status"]

    # Another live process already owns this candidate.  This is not a
    # transient refusal that may be blind-retried: preserve the publisher's
    # refusal as a non-retryable block and wait for that process to finish.
    if outcome == "PUBLISHING_IN_PROGRESS":
        normalized = dict(normalized)
        normalized["status"] = STATUS_BLOCKED
        normalized["success"] = False
        normalized["retryable"] = False
        normalized["details"] = {
            **(normalized.get("details") or {}),
            "retryable": False,
            "retry_class": "DEFINITIVE_PRE_ANDROID",
            "reason": "A live publish attempt is already in progress.",
        }
        outcome = STATUS_BLOCKED
        reconciliation_required = False
    else:
        reconciliation_required = outcome in _UNCERTAIN_ALIASES

    # The publisher already distinguishes a post-tap failure with
    # ``publish_attempted=True``. Such a failure is ambiguous: the final
    # Publish action may have reached the platform. Preserve the publisher's
    # existing uncertainty taxonomy and require reconciliation instead of
    # exposing a retryable FAILED result.
    successful_publish = (
        outcome == STATUS_PUBLISHED and normalized.get("success") is True
    )
    if publish_attempted is True and not successful_publish:
        reconciliation_required = True
    if reconciliation_required:
        original_error = (
            normalized.get("error_code") or normalized.get("error_class")
        )
        normalized = dict(normalized)
        normalized["status"] = PUBLISHER_STATUS_UNCERTAIN
        normalized["success"] = False
        normalized["error_code"] = ERROR_PUBLISH_RECONCILIATION_REQUIRED
        normalized["reconciliation_required"] = True
        normalized["retryable"] = False
        normalized["details"] = {
            **(normalized.get("details") or {}),
            "original_error_code": original_error,
            "publish_attempted": publish_attempted,
            "retryable": False,
        }
        outcome = PUBLISHER_STATUS_UNCERTAIN

    # A definitive failure before the final Publish action is safe to retry
    # only when the publisher explicitly says it is retryable and the durable
    # ledger contains no unresolved attempt.  A capability-binding mutation
    # after attachment is marked non-retryable by the publisher and therefore
    # remains a hard failure rather than becoming a blind retry.
    if (
        not reconciliation_required
        and publish_attempted is False
        and outcome == "FAILED"
        and normalized.get("retryable") is True
    ):
        try:
            unresolved = bool(has_unresolved_attempt(candidate_id))
        except Exception:
            unresolved = True
        if unresolved:
            reconciliation_required = True
            normalized = dict(normalized)
            normalized["status"] = PUBLISHER_STATUS_UNCERTAIN
            normalized["success"] = False
            normalized["error_code"] = ERROR_PUBLISH_RECONCILIATION_REQUIRED
            normalized["reconciliation_required"] = True
            normalized["retryable"] = False
            normalized["details"] = {
                **(normalized.get("details") or {}),
                "publish_attempted": False,
                "unresolved_ledger_entry": True,
                "retryable": False,
            }
            outcome = PUBLISHER_STATUS_UNCERTAIN
        else:
            normalized = dict(normalized)
            normalized["status"] = STATUS_DEFERRED
            normalized["success"] = False
            normalized["details"] = {
                **(normalized.get("details") or {}),
                "retryable": True,
                "retry_class": "TRANSIENT",
                "publish_attempted": False,
            }
            outcome = STATUS_DEFERRED

    # The slot was reserved BEFORE the Android interaction so concurrent
    # triggers cannot double-publish. Refund only when the publisher gives
    # explicit proof that the final Publish action was not attempted. A
    # missing proof, an uncertain result, or any post-tap outcome consumes
    # the tentative slot until reconciliation.
    definitively_not_attempted = publish_attempted is False
    if (
        definitively_not_attempted
        and not reconciliation_required
        and outcome in {
            "FAILED", "BLOCKED", "DEFERRED", "SKIPPED",
            "NO_ELIGIBLE_CANDIDATE",
        }
    ):
        context["state"].refund_daily_usage(
            "posts", quota_day
        )
        normalized = dict(normalized)
        normalized["daily_slot_refunded"] = True
    return with_preflight(normalized)


def _verify_publication(context):
    """Require independent reconciliation, not just a PUBLISHED record."""
    from publishing import publish_reconciliation as reconciliation

    candidate_id = context["candidate_id"]
    latest = reconciliation.latest_for_candidate(candidate_id)
    if not isinstance(latest, dict):
        return {
            "status": STATUS_BLOCKED,
            "error_class": "NO_RECONCILIATION_RECORD",
        }
    destinations = latest.get("destinations")
    verified = (
        latest.get("final_status") == reconciliation.FINAL_RECONCILED
        and isinstance(destinations, list)
        and bool(destinations)
        and all(
            isinstance(item, dict)
            and item.get("status") == reconciliation.DESTINATION_VERIFIED
            for item in destinations
        )
        and (latest.get("transaction") or {}).get("status")
        == reconciliation.TXN_RECONCILED
    )
    if not verified:
        return {
            "status": STATUS_BLOCKED,
            "error_class": "POST_VERIFICATION_INCOMPLETE",
            "details": {
                "final_status": latest.get("final_status"),
                "reconciliation_id": latest.get("reconciliation_id"),
                "destination_statuses": [
                    item.get("status") for item in destinations or []
                    if isinstance(item, dict)
                ],
                "transaction_status": (latest.get("transaction") or {}).get("status"),
            },
        }
    # Independent verification succeeded. Release the candidate's consumed
    # slot through the reconciled, proof-bearing path. This never calls the
    # human-only reconcile_reservation(confirm=True) API.
    from publishing import live_publish_limit
    from publishing.meta_business_suite_publisher import PUBLISHING_RECORDS_FILE

    release_fn = getattr(
        live_publish_limit, "release_reconciled_reservation", None
    )
    if not callable(release_fn):
        return {
            "status": STATUS_BLOCKED,
            "error_class": "RESERVATION_RELEASE_FAILED",
            "details": {
                "error_code": "RELEASE_SEAM_UNAVAILABLE",
                "checks": [],
            },
        }
    try:
        release = release_fn(
            candidate_id,
            records_file=PUBLISHING_RECORDS_FILE,
            reconciliation_id=latest.get("reconciliation_id"),
            # The release API's expected_fingerprint is the MBS identity
            # fingerprint, not the content fingerprint. Let it compute the
            # authorized value when the reconciliation record does not carry
            # one explicitly.
            expected_fingerprint=latest.get("expected_fingerprint"),
            policy=context.get("policy"),
            now=context.get("now"),
        )
    except Exception as error:
        release = {
            "released": False,
            "error_code": type(error).__name__,
            "error": str(error)[:300],
            "checks": [],
        }
    release_ok, release_refs, release_details = _gate_summary(
        release,
        positive_keys=("released", "idempotent", "ok", "success", "valid"),
        statuses=("RELEASED", "COMPLETED", "VERIFIED", "OK"),
        label="RELEASED",
    )
    # A reconciled publication with no active slot is a completed no-op, not
    # a failed release proof. Any other error code still fails closed.
    if (
        not release_ok
        and isinstance(release, dict)
        and release.get("error_code")
        == getattr(live_publish_limit, "ERROR_NO_RESERVATION", "NO_RESERVATION")
        and not release.get("released")
    ):
        release_ok = True
        release_refs = {
            "status": "NOT_APPLICABLE",
            "summary": "NO_ACTIVE_RESERVATION",
            "checks": release.get("checks"),
        }
        release_details = {
            **release_refs,
            "ok": True,
            "error_code": None,
        }
    release_refs["reservation_release"] = release if isinstance(release, dict) else {
        "released": False, "error": str(release)[:300]
    }
    release_details["checks"] = (
        release.get("checks") if isinstance(release, dict) else []
    )
    if not release_ok:
        return {
            "status": STATUS_BLOCKED,
            "error_class": "RESERVATION_RELEASE_FAILED",
            "output_refs": {"reservation_release": release_refs["reservation_release"]},
            "details": {
                "error_code": release_details.get("error_code")
                or "RESERVATION_RELEASE_FAILED",
                "checks": release_details.get("checks") or [],
                "reservation_release": release_details,
            },
        }
    return {
        "status": STATUS_COMPLETED,
        "output_refs": {
            "post_reference": latest.get("post_reference"),
            "platforms": latest.get("platforms")
            or ["Facebook Page", "Instagram Business"],
            "reconciliation_id": latest.get("reconciliation_id"),
            "reconciliation_path": str(
                reconciliation.reconciliation_path_for()
            ),
            "reservation_release": release_refs["reservation_release"],
        },
        "output_hashes": {"reservation_release": _stable_hash(release_refs)},
        "details": {"reservation_release": release_details},
    }


def default_stage_runners():
    """Return the real stage implementations bound to the existing modules."""
    return {
        DISCOVERY_STAGE: _discover_capture,
        "ai_review": _review,
        "research": _research,
        "evidence": _evidence,
        "content_and_image": _content_and_image,
        "export_media": _export_media,
        "publish": _publish,
        "verify": _verify_publication,
    }


def _released_lifecycle_event(candidate_id=None):
    """Find a durable RELEASED_FROM_ACTIVE_SLOT event, if one exists.

    Read-only. A successful release unlinks the active slot, so scheduler
    reporting must consult the append-only lifecycle audit rather than treating
    an absent slot as a release failure. Corrupt or unreadable audit state
    returns None and the caller fails closed.
    """
    from publishing import live_publish_limit
    from publishing.meta_business_suite_publisher import PUBLISHING_RECORDS_FILE

    released = getattr(
        live_publish_limit, "LIFECYCLE_EVENT_RELEASED", "RELEASED_FROM_ACTIVE_SLOT"
    )
    try:
        path = live_publish_limit.lifecycle_path_for(PUBLISHING_RECORDS_FILE)
        raw = path.read_text(encoding="utf-8")
        try:
            decoded = json.loads(raw)
            if isinstance(decoded, dict):
                entries = [decoded]
            elif isinstance(decoded, list):
                entries = decoded
            else:
                return None
        except ValueError:
            entries = [
                json.loads(line)
                for line in raw.splitlines()
                if line.strip()
            ]
        matches = [
            entry for entry in entries
            if isinstance(entry, dict)
            and entry.get("event_type") == released
            and (candidate_id is None or entry.get("candidate_id") == candidate_id)
        ]
        return matches[-1] if matches else None
    except (OSError, ValueError, TypeError):
        return None


def _scheduler_reservation_report(candidate_id=None):
    """Read-only reservation status for scheduler gate reporting."""
    from publishing import live_publish_limit

    try:
        reservation = live_publish_limit.get_reservation()
    except Exception as error:
        return {
            "reservation": None,
            "status": None,
            "release_status": None,
            "error_code": type(error).__name__,
            "error": str(error)[:300],
            "gate": {
                "gate": "reservation_release_status",
                "status": "FAIL",
                "detail": {"error_code": type(error).__name__},
            },
        }
    released = getattr(
        live_publish_limit, "LIFECYCLE_EVENT_RELEASED", "RELEASED_FROM_ACTIVE_SLOT"
    )
    if reservation is None:
        event = _released_lifecycle_event(candidate_id)
        detail = {
            "reservation": None,
            "status": "NO_ACTIVE_RESERVATION_RELEASED" if event else None,
            "candidate_id": (
                event.get("candidate_id") if isinstance(event, dict) else candidate_id
            ),
            "release_status": released if event else None,
            "lifecycle_event": event,
        }
        passed = bool(event)
    else:
        detail = {
            "reservation": reservation,
            "status": reservation.get("status") if isinstance(reservation, dict) else None,
            "candidate_id": (
                reservation.get("candidate_id")
                if isinstance(reservation, dict) else None
            ),
            "release_status": (
                reservation.get("release_status")
                if isinstance(reservation, dict) else None
            ),
        }
        passed = (
            isinstance(reservation, dict)
            and detail["status"] == "COMPLETED"
            and detail["release_status"] == released
        )
    detail["gate"] = {
        "gate": "reservation_release_status",
        "status": "PASS" if passed else "FAIL",
        "detail": {
            "status": detail["status"],
            "release_status": detail["release_status"],
        },
    }
    return detail


def _with_scheduler_report(outcome):
    """Make explicit that a scheduled cycle is not a scheduler activation."""
    result = dict(outcome) if isinstance(outcome, dict) else {"result": outcome}
    result.setdefault("scheduler_activated", False)
    result.setdefault(
        "note",
        "run_scheduled_cycle does not activate the scheduler; it only runs "
        "one already-due cycle after all gates pass.",
    )
    return result


def run_scheduled_cycle(
    *, day=None, now=None, env=None, policy_path=None, cycle_kwargs=None,
    run_id=None, claim_authorization=None, require_claim_authorization=True,
):
    """Claim at most one due scheduler trigger and run one full cycle.

    ``run_id`` may target one specific durable trigger. The supervisor uses
    this to guarantee it never executes an older catch-up trigger; every
    production gate is still re-evaluated below before any device action.
    Production scheduled claims require a supervisor-issued claim
    authorization; direct unprotected claims fail closed.
    """
    return _with_scheduler_report(
        _run_scheduled_cycle_impl(
            day=day, now=now, env=env, policy_path=policy_path,
            cycle_kwargs=cycle_kwargs, run_id=run_id,
            claim_authorization=claim_authorization,
            require_claim_authorization=require_claim_authorization,
        )
    )


def _run_scheduled_cycle_impl(
    *, day=None, now=None, env=None, policy_path=None, cycle_kwargs=None,
    run_id=None, claim_authorization=None, require_claim_authorization=True,
):
    policy = automation_policy.load_policy(policy_path)
    effective_env = _effective_environment(policy, env)
    import automation_scheduler

    if policy["authorization"].get("scheduler") is not True:
        return {"claimed": False, "error_code": "SCHEDULER_NOT_AUTHORIZED"}

    # The scheduler may not activate merely because a manual submission was
    # made. It requires an independently reconciled publication and all
    # duplicate, daily-limit and scheduler preconditions to pass.
    from publishing import publish_reconciliation as reconciliation
    from publishing.meta_business_suite_publisher import (
        load_publishing_records,
    )

    latest = reconciliation.latest()
    try:
        scheduler_state = automation_scheduler._load_state(
            automation_scheduler._config(effective_env)["state_path"]
        )
    except Exception as error:
        return {
            "claimed": False,
            "error_code": "SCHEDULER_STATE_UNAVAILABLE",
            "error": str(error)[:300],
        }
    activation = reconciliation.scheduler_activation_gate(
        candidate_id=(latest or {}).get("candidate_id"),
        policy=policy,
        records=load_publishing_records(),
        scheduler_state=scheduler_state,
        reconciliation_record=latest,
        env=effective_env,
        now=now,
    )
    if not activation.get("allowed"):
        reservation_detail = _scheduler_reservation_report(
            (latest or {}).get("candidate_id")
        )
        gates = list(activation.get("gates") or [])
        if reservation_detail.get("gate"):
            gates.append(reservation_detail["gate"])
        return {
            "claimed": False,
            "error_code": activation.get("error_code")
            or "RECONCILIATION_NOT_VERIFIED",
            "gates": gates,
            "reservation": {
                key: value for key, value in reservation_detail.items()
                if key != "gate"
            },
        }

    automation_scheduler.recover_missed(now=now, env=effective_env)
    if automation_scheduler.configured_sessions(env=effective_env):
        automation_scheduler.plan_sessions(
            day=day, env=effective_env,
            post_target=policy["limits"]["posts_per_day"],
        )
    else:
        automation_scheduler.plan_day(day=day, env=effective_env)
    target_day = str(day or _day_from_context({"now": now}))
    due = [
        run for run in automation_scheduler.next_due_runs(
            now=now, env=effective_env
        )
        if run.get("day") == target_day
    ]
    if not due:
        return {"claimed": False, "error_code": "NO_DUE_TRIGGER"}
    if run_id is not None:
        targeted = [item for item in due if item.get("run_id") == run_id]
        if not targeted:
            return {
                "claimed": False,
                "error_code": "RUN_NOT_DUE",
                "run_id": run_id,
            }
        run = targeted[0]
    else:
        run = due[0]
    claim = automation_scheduler.claim_run(
        run, now=now, env=effective_env, claim_token=_PROCESS_CLAIM_TOKEN,
        claim_authorization=claim_authorization,
        require_claim_authorization=require_claim_authorization,
    )
    if not claim.get("claimed"):
        return {
            "claimed": False,
            "run_id": claim.get("run_id"),
            "error_code": claim.get("error_code"),
        }
    # An idempotent success means this exact run is already owned by an active
    # caller. Do not execute/finalize it a second time; that would violate the
    # one-execution-per-trigger and no-overlap invariants.
    if claim.get("idempotent"):
        return {
            "claimed": True,
            "idempotent": True,
            "run_id": claim["run_id"],
            "error_code": "ALREADY_CLAIMED_BY_ACTIVE_CALLER",
        }
    started = now if isinstance(now, str) else _now_iso()
    kwargs = dict(cycle_kwargs or {})
    kwargs["env"] = effective_env
    kwargs.setdefault("cycle_key", claim["run_id"])
    try:
        result = run_cycle(**kwargs)
    except Exception as error:
        result = {
            "status": STATUS_FAILED,
            "error_class": type(error).__name__,
        }
    scheduler_result = dict(result)
    if scheduler_result.get("status") in (STATUS_BLOCKED, STATUS_FAILED):
        scheduler_result["status"] = STATUS_FAILED
    # Capture completion only after the cycle (including its exception path)
    # has actually returned. The scheduler must never receive a fabricated
    # finished_at equal to started_at.
    finished = _finished_at_after(started)
    automation_scheduler.record_run(
        claim["run_id"],
        started_at=started,
        finished_at=finished,
        result=scheduler_result,
        env=effective_env,
    )
    return {
        "claimed": True,
        "run_id": claim["run_id"],
        "status": result.get("status"),
        "result": result,
    }


def _cli(argv=None):
    import argparse

    parser = argparse.ArgumentParser(
        description="Run one resumable, policy-enforced SocialAI Zero cycle."
    )
    parser.add_argument("--policy", default=None)
    parser.add_argument("--state", default=None)
    parser.add_argument("--candidate-file", default=None)
    parser.add_argument("--candidate-id", action="append", default=None)
    parser.add_argument("--scheduled", action="store_true")
    parser.add_argument("--day", default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    env = dict(os.environ)
    if args.dry_run:
        env["PUBLISHING_DRY_RUN"] = "1"
    if args.scheduled:
        outcome = run_scheduled_cycle(
            day=args.day, env=env, policy_path=args.policy,
            cycle_kwargs={
                "policy_path": args.policy,
                "state_path": args.state,
                "candidate_file": args.candidate_file,
                "candidate_ids": args.candidate_id,
            },
        )
    else:
        outcome = run_cycle(
            policy_path=args.policy,
            state_path=args.state,
            candidate_file=args.candidate_file,
            candidate_ids=args.candidate_id,
            env=env,
        )
    print(json.dumps(outcome, indent=2, ensure_ascii=False, default=str))
    status = outcome.get("status")
    return 0 if status in (STATUS_COMPLETED, STATUS_SKIPPED) else 1


if __name__ == "__main__":
    raise SystemExit(_cli())
