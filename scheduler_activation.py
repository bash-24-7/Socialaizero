"""Durable three-session scheduler activation with fail-closed gates.

Activation records that the authorized sessions and policy are durably
installed. It never launches a cycle, touches a device, or relaxes a gate.
When any gate fails, no activation record is persisted and the exact blocker
is returned.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import automation_policy
import automation_scheduler as scheduler
import automation_sessions
import policy_migration
import production_orchestrator as orchestrator
from publishing import publish_reconciliation as reconciliation
from publishing import records_store
from publishing.meta_business_suite_publisher import load_publishing_records


DEFAULT_ACTIVATION_PATH = (
    automation_policy.BASE_DIR / "output" / "analysis" / "scheduler_activation_report.json"
)

AUTHORIZATION_MODEL_VERSION = 1
_AUTHORIZATION_MODEL_SPEC = {
    "authorization_model": "expiring_authorization_record_and_explicit_boot_intent",
    "authorization_record_schema_version": 1,
    "boot_intent_required": True,
    "combination": "all_required",
    "live_publishing_authorized": False,
    "model_version": AUTHORIZATION_MODEL_VERSION,
}
AUTHORIZATION_MODEL_FINGERPRINT = hashlib.sha256(
    json.dumps(
        _AUTHORIZATION_MODEL_SPEC,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
).hexdigest()
ERROR_AUTHORIZATION_MODEL_STALE = (
    "SCHEDULER_ACTIVATION_AUTHORIZATION_MODEL_STALE"
)


def _blocked(report, code, detail):
    report["allowed"] = False
    report["error_code"] = code
    report["blockers"].append({"error_code": code, "detail": detail})
    return report


def _write_private_json(path, payload):
    """Atomically persist one owner-only activation artifact."""
    path = Path(path)
    with records_store.records_lock(path):
        records_store.atomic_durable_write_json(path, payload)


def _persist_activation(activation, state_path):
    """Persist scheduler state and its activation record atomically.

    ``automation_scheduler`` remains the owner of scheduler-state semantics,
    but this durable transaction deliberately uses the hardened shared writer
    so the state file is always mode 0600 and its directories are 0700,
    independent of the ambient umask.
    """
    state_path = Path(state_path)
    records_store.ensure_private_directory(state_path.parent)
    lock_path = state_path.parent / "locks" / "automation_scheduler.lock"
    records_store.ensure_private_directory(lock_path.parent)
    # Pre-create the scheduler lock as owner-only before the scheduler opens
    # it; the scheduler's lock helper intentionally remains unchanged.
    with records_store.open_private_lock_file(lock_path):
        pass

    with scheduler._state_lock(state_path):
        state = scheduler._load_state(state_path)
        existing = state.get("activation")
        if (
            existing
            and existing.get("policy_sha256") != activation.get("policy_sha256")
        ):
            raise scheduler.SchedulerError("ACTIVATION_POLICY_CHANGED")
        state["activation"] = json.loads(json.dumps(activation))
        state["activation"].setdefault(
            "activated_at", scheduler._utcnow().isoformat()
        )
        state["updated_at"] = scheduler._utcnow().isoformat()
        records_store.atomic_durable_write_json(state_path, state)
        return json.loads(json.dumps(state["activation"]))


def evaluate(*, env=None, policy_path=None, now=None):
    """Evaluate every activation gate without writing durable state."""
    report = {
        "schema_version": 2,
        "allowed": False,
        "error_code": None,
        "blockers": [],
        "gates": [],
        "authorization_model_version": AUTHORIZATION_MODEL_VERSION,
        "authorization_model_fingerprint": AUTHORIZATION_MODEL_FINGERPRINT,
    }
    policy = automation_policy.load_policy(policy_path)

    scheduler_state_path = automation_policy.BASE_DIR / policy["storage"]["scheduler_state"]
    state = scheduler._load_state(scheduler_state_path)
    existing_activation = state.get("activation")
    if existing_activation is None:
        authorization_model_detail = {
            "activation_present": False,
            "expected_version": AUTHORIZATION_MODEL_VERSION,
            "expected_fingerprint": AUTHORIZATION_MODEL_FINGERPRINT,
            "actual_version": None,
            "actual_fingerprint": None,
            "stale": False,
        }
    else:
        if isinstance(existing_activation, dict):
            actual_version = existing_activation.get("authorization_model_version")
            actual_fingerprint = existing_activation.get(
                "authorization_model_fingerprint"
            )
        else:
            actual_version = None
            actual_fingerprint = None
        stale = (
            actual_version != AUTHORIZATION_MODEL_VERSION
            or actual_fingerprint != AUTHORIZATION_MODEL_FINGERPRINT
        )
        authorization_model_detail = {
            "activation_present": True,
            "expected_version": AUTHORIZATION_MODEL_VERSION,
            "expected_fingerprint": AUTHORIZATION_MODEL_FINGERPRINT,
            "actual_version": actual_version,
            "actual_fingerprint": actual_fingerprint,
            "stale": stale,
        }
    report["gates"].append({
        "gate": "scheduler_activation_authorization_model",
        "status": "FAIL" if authorization_model_detail["stale"] else "PASS",
        "detail": authorization_model_detail,
    })
    if authorization_model_detail["stale"]:
        return _blocked(
            report,
            ERROR_AUTHORIZATION_MODEL_STALE,
            authorization_model_detail,
        )

    migrations = []
    audit_path = policy_migration.DEFAULT_AUDIT_PATH
    if audit_path.is_file():
        try:
            migrations = json.loads(audit_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            migrations = []
    activated_migration = any(
        isinstance(item, dict)
        and item.get("previous_policy_version") == policy_migration.PREVIOUS_POLICY_VERSION
        and item.get("new_policy_version") == policy_migration.NEW_POLICY_VERSION
        and item.get("previous_daily_limit") == policy_migration.PREVIOUS_DAILY_LIMIT
        and item.get("new_daily_limit") == policy_migration.NEW_DAILY_LIMIT
        and item.get("authorization_source") == policy_migration.AUTHORIZATION_SOURCE
        for item in migrations if isinstance(item, dict)
    )
    migration_gate = activated_migration and policy["schema_version"] == 2
    report["gates"].append({
        "gate": "policy_migration", "status": "PASS" if migration_gate else "FAIL",
        "detail": {
            "schema_version": policy["schema_version"],
            "posts_per_day": policy["limits"]["posts_per_day"],
            "sessions": [item["session_id"] for item in policy["scheduler"]["sessions"]],
            "migration_audited": activated_migration,
        },
    })
    if not migration_gate:
        return _blocked(report, "POLICY_MIGRATION_NOT_AUDITED",
                        report["gates"][-1]["detail"])

    configured = state.get("sessions") or []
    sessions_gate = (
        len(configured) == 3
        and [item.get("session_id") for item in configured]
        == list(automation_sessions.SESSION_IDS)
    )
    report["gates"].append({
        "gate": "three_sessions_persisted",
        "status": "PASS" if sessions_gate else "FAIL",
        "detail": {"sessions": [item.get("session_id") for item in configured]},
    })
    if not sessions_gate:
        return _blocked(report, "SESSIONS_NOT_PERSISTED",
                        report["gates"][-1]["detail"])

    orchestrator_state_path = (
        automation_policy.BASE_DIR / policy["storage"]["orchestrator_state"]
    )
    orchestrator_state = orchestrator.OrchestratorState(orchestrator_state_path).snapshot()
    fingerprint = automation_policy.policy_fingerprint(policy)
    fingerprint_gate = orchestrator_state.get("policy_sha256") == fingerprint
    report["gates"].append({
        "gate": "orchestrator_policy_fingerprint",
        "status": "PASS" if fingerprint_gate else "FAIL",
        "detail": {"expected": fingerprint,
                   "actual": orchestrator_state.get("policy_sha256")},
    })
    if not fingerprint_gate:
        return _blocked(report, "POLICY_CHANGED", report["gates"][-1]["detail"])

    latest = reconciliation.latest()
    gate = reconciliation.scheduler_activation_gate(
        candidate_id=(latest or {}).get("candidate_id"),
        policy=policy,
        records=load_publishing_records(),
        scheduler_state=state,
        reconciliation_record=latest,
        env=env,
        now=now,
    )
    report["gates"].extend(gate["gates"])
    if not gate["allowed"]:
        return _blocked(report, gate["error_code"], gate["gates"])

    report["allowed"] = True
    report["error_code"] = None
    report["policy_sha256"] = fingerprint
    return report


def activate(*, env=None, policy_path=None, now=None, report_path=None):
    """Persist activation only when every gate passes; otherwise report why."""
    report = evaluate(env=env, policy_path=policy_path, now=now)
    report_path = Path(report_path) if report_path is not None else DEFAULT_ACTIVATION_PATH
    _write_private_json(report_path, report)
    if not report["allowed"]:
        return report
    policy = automation_policy.load_policy(policy_path)
    state_path = automation_policy.BASE_DIR / policy["storage"]["scheduler_state"]
    activation = _persist_activation({
        "schema_version": 2,
        "authorization_model_version": AUTHORIZATION_MODEL_VERSION,
        "authorization_model_fingerprint": AUTHORIZATION_MODEL_FINGERPRINT,
        "policy_sha256": report["policy_sha256"],
        "sessions": automation_sessions.default_sessions(),
        "posts_per_day": automation_policy.MAX_POSTS_PER_DAY,
        "evaluation": report,
    }, state_path=state_path)
    report["activation"] = activation
    _write_private_json(report_path, report)
    return report


if __name__ == "__main__":
    print(json.dumps(activate(), indent=2, ensure_ascii=False))
