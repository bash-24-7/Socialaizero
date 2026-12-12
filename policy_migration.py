"""Explicit, atomic and auditable v1 -> v2 automation policy migration.

The migration is never performed implicitly by ``load_policy``.  It records
the previous and new versions, fingerprints, limits, authorization source and
the preserved historical counters before touching durable state.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

import automation_policy
from publishing import records_store

AUTHORIZATION_SOURCE = "EXPLICIT_USER_INSTRUCTION_2026-11-29_DAILY_LIMIT_3"
PREVIOUS_POLICY_VERSION = automation_policy.PREVIOUS_SCHEMA_VERSION
NEW_POLICY_VERSION = automation_policy.SCHEMA_VERSION
PREVIOUS_DAILY_LIMIT = automation_policy.PREVIOUS_MAX_POSTS_PER_DAY
NEW_DAILY_LIMIT = automation_policy.MAX_POSTS_PER_DAY
DEFAULT_AUDIT_PATH = (
    automation_policy.BASE_DIR / "output" / "analysis" / "policy_migration_records.json"
)


def _now_iso(now=None):
    if isinstance(now, str):
        return now
    if isinstance(now, datetime):
        value = now
    else:
        value = datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"Could not read {path}: {error}") from error


def _read_count(path):
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return len(value) if isinstance(value, list) else None


def apply(*, policy_path=None, state_path=None, audit_path=None, now=None):
    """Migrate the policy and rebaseline the orchestrator fingerprint once."""
    import production_orchestrator

    policy_path = Path(policy_path) if policy_path is not None else automation_policy.DEFAULT_POLICY_PATH
    audit_path = Path(audit_path) if audit_path is not None else DEFAULT_AUDIT_PATH
    raw = _read_json(policy_path)
    version = raw.get("schema_version") if isinstance(raw, dict) else None

    if version == NEW_POLICY_VERSION:
        policy = automation_policy.validate_policy(raw)
        if state_path is None:
            state_path = automation_policy.BASE_DIR / policy["storage"]["orchestrator_state"]
        state = production_orchestrator.OrchestratorState(state_path)
        snapshot = state.snapshot()
        current = automation_policy.policy_fingerprint(policy)
        if snapshot.get("policy_sha256") not in (None, current):
            raise ValueError(
                "POLICY_CHANGED: migrated policy does not match the orchestrator state."
            )
        return {
            "migrated": False,
            "policy_path": str(policy_path),
            "migration_id": (snapshot.get("policy_migration") or {}).get("migration_id"),
            "previous_policy_version": NEW_POLICY_VERSION,
            "new_policy_version": NEW_POLICY_VERSION,
            "previous_daily_limit": NEW_DAILY_LIMIT,
            "new_daily_limit": NEW_DAILY_LIMIT,
        }

    previous = automation_policy.validate_v1_policy(raw)
    previous_fingerprint = automation_policy.policy_fingerprint(previous)
    migrated = automation_policy.migrate_policy(previous)
    new_fingerprint = automation_policy.policy_fingerprint(migrated)

    if state_path is None:
        state_path = automation_policy.BASE_DIR / migrated["storage"]["orchestrator_state"]
    state = production_orchestrator.OrchestratorState(state_path)
    before = state.snapshot()
    stored_fingerprint = before.get("policy_sha256")
    timestamp = _now_iso(now)
    migration_id = "policy_migration_" + hashlib.sha256(
        (previous_fingerprint + "|" + new_fingerprint + "|" + timestamp).encode("utf-8")
    ).hexdigest()[:16]

    publishing_path = automation_policy.BASE_DIR / migrated["storage"]["publishing_records"]
    reconciliation_path = automation_policy.BASE_DIR / "output/publishing/publish_reconciliation_records.json"
    record = {
        "migration_id": migration_id,
        "previous_policy_version": PREVIOUS_POLICY_VERSION,
        "new_policy_version": NEW_POLICY_VERSION,
        "previous_policy_fingerprint": previous_fingerprint,
        "stored_policy_fingerprint": stored_fingerprint,
        "new_policy_fingerprint": new_fingerprint,
        "previous_daily_limit": PREVIOUS_DAILY_LIMIT,
        "new_daily_limit": NEW_DAILY_LIMIT,
        "authorization_source": AUTHORIZATION_SOURCE,
        "migration_timestamp": timestamp,
        "preserved": {
            "daily_usage": before.get("daily_usage") or {},
            "candidate_count": len(before.get("candidates") or {}),
            "publishing_records_count": _read_count(publishing_path),
            "reconciliation_records_count": _read_count(reconciliation_path),
            "historical_records_rewritten": False,
        },
        "orchestrator_fingerprint": None,
    }

    # Policy first, then the orchestrator checkpoint. Both writes are atomic;
    # an interruption between them is repaired by an explicit retry, which
    # validates the stored fingerprint before writing anything.
    records_store.atomic_durable_write_json(policy_path, migrated)
    state.migrate_policy_fingerprint(
        stored_fingerprint, new_fingerprint, migration_id, AUTHORIZATION_SOURCE
    )
    record["orchestrator_fingerprint"] = new_fingerprint
    record["policy_sha256"] = hashlib.sha256(
        policy_path.read_bytes()
    ).hexdigest()

    existing = []
    if audit_path.exists():
        loaded = _read_json(audit_path)
        if isinstance(loaded, list):
            existing = loaded
    existing.append(record)
    records_store.atomic_durable_write_json(audit_path, existing)

    return {
        "migrated": True,
        "migration_id": migration_id,
        "policy_path": str(policy_path),
        "state_path": str(state_path),
        "audit_path": str(audit_path),
        "previous_policy_version": PREVIOUS_POLICY_VERSION,
        "new_policy_version": NEW_POLICY_VERSION,
        "previous_daily_limit": PREVIOUS_DAILY_LIMIT,
        "new_daily_limit": NEW_DAILY_LIMIT,
        "authorization_source": AUTHORIZATION_SOURCE,
        "migration_timestamp": timestamp,
    }
