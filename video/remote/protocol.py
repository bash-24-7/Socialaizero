"""Versioned remote-job envelopes, authorization signatures, and state rules."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import uuid
from datetime import datetime, timedelta, timezone

SCHEMA_VERSION = 1
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
STATES = frozenset({
    "CREATED", "QUEUED", "STARTING_WORKER", "KIMI_ANALYSIS", "ASSET_RESEARCH",
    "ASSET_GENERATION", "AUDIO_GENERATION", "RENDERING", "VALIDATING",
    "KIMI_REVIEW", "PACKAGING", "COMPLETED", "FAILED", "RETRY_REQUIRED",
    "REVIEW_REQUIRED", "CANCELLED",
})
TERMINAL_STATES = frozenset({"COMPLETED", "FAILED", "REVIEW_REQUIRED", "CANCELLED"})
TRANSITIONS = {
    "CREATED": {"QUEUED", "FAILED", "CANCELLED"},
    "QUEUED": {"STARTING_WORKER", "REVIEW_REQUIRED", "FAILED", "CANCELLED"},
    "STARTING_WORKER": {"KIMI_ANALYSIS", "RETRY_REQUIRED", "FAILED", "CANCELLED"},
    "KIMI_ANALYSIS": {"ASSET_RESEARCH", "RETRY_REQUIRED", "REVIEW_REQUIRED", "FAILED", "CANCELLED"},
    "ASSET_RESEARCH": {"ASSET_GENERATION", "AUDIO_GENERATION", "RETRY_REQUIRED", "REVIEW_REQUIRED", "FAILED", "CANCELLED"},
    "ASSET_GENERATION": {"AUDIO_GENERATION", "RETRY_REQUIRED", "REVIEW_REQUIRED", "FAILED", "CANCELLED"},
    "AUDIO_GENERATION": {"RENDERING", "RETRY_REQUIRED", "REVIEW_REQUIRED", "FAILED", "CANCELLED"},
    "RENDERING": {"VALIDATING", "RETRY_REQUIRED", "REVIEW_REQUIRED", "FAILED", "CANCELLED"},
    "VALIDATING": {"KIMI_REVIEW", "PACKAGING", "RETRY_REQUIRED", "REVIEW_REQUIRED", "FAILED", "CANCELLED"},
    "KIMI_REVIEW": {"RENDERING", "PACKAGING", "RETRY_REQUIRED", "REVIEW_REQUIRED", "FAILED", "CANCELLED"},
    "PACKAGING": {"COMPLETED", "RETRY_REQUIRED", "FAILED", "CANCELLED"},
    "RETRY_REQUIRED": {"QUEUED", "REVIEW_REQUIRED", "FAILED", "CANCELLED"},
    "COMPLETED": set(), "FAILED": set(), "REVIEW_REQUIRED": set(), "CANCELLED": set(),
}
SECRET_KEY_RE = re.compile(
    r"(^|_)(api_?key|access_?key|secret|token|password|authorization|credential|cookie)(s)?$",
    re.IGNORECASE,
)


class JobProtocolError(ValueError):
    pass


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _identifier(value, field):
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise JobProtocolError(f"{field}_invalid")
    return value


def _iso(value):
    if not isinstance(value, str):
        raise JobProtocolError("timestamp_invalid")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise JobProtocolError("timestamp_invalid") from error
    if parsed.tzinfo is None:
        raise JobProtocolError("timestamp_timezone_required")
    return parsed


def _reject_secret_fields(value, path="job"):
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise JobProtocolError("job_key_invalid")
            if SECRET_KEY_RE.search(key):
                raise JobProtocolError(f"secret_field_forbidden:{path}.{key}")
            _reject_secret_fields(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _reject_secret_fields(item, f"{path}[{index}]")


def compute_idempotency_key(candidate_id, evidence, phone_content, initial_brief, settings):
    _identifier(candidate_id, "candidate_id")
    return hashlib.sha256(canonical_json({
        "candidate_id": candidate_id, "evidence": evidence,
        "phone_content": phone_content, "initial_brief": initial_brief,
        "production_settings": settings, "schema_version": SCHEMA_VERSION,
    })).hexdigest()


def create_job_envelope(
    candidate_id, evidence_package, phone_content, initial_brief,
    production_settings, signing_key, *, job_id=None, now=None, ttl_seconds=86400,
):
    _identifier(candidate_id, "candidate_id")
    job_id = job_id or f"job_{uuid.uuid4().hex}"
    _identifier(job_id, "job_id")
    now = now or datetime.now(timezone.utc)
    if not 300 <= int(ttl_seconds) <= 7 * 86400:
        raise JobProtocolError("job_ttl_invalid")
    settings = dict(production_settings or {})
    settings.setdefault("duration_seconds", 35)
    settings.update({"width": 1080, "height": 1920, "fps": 30, "format": "mp4"})
    idempotency = compute_idempotency_key(
        candidate_id, evidence_package, phone_content, initial_brief, settings,
    )
    body = {
        "schema_version": SCHEMA_VERSION, "job_id": job_id, "candidate_id": candidate_id,
        "created_at": now.isoformat(), "expires_at": (now + timedelta(seconds=int(ttl_seconds))).isoformat(),
        "idempotency_key": idempotency, "evidence_package": evidence_package,
        "phone_content": phone_content, "initial_brief": initial_brief,
        "production_settings": settings,
    }
    validate_job_body(body)
    signature = hmac.new(signing_key.encode("utf-8"), canonical_json(body), hashlib.sha256).hexdigest()
    return {"job": body, "signature": {"algorithm": "HMAC-SHA256", "value": signature}}


def validate_job_body(body):
    if not isinstance(body, dict):
        raise JobProtocolError("job_type_invalid")
    required = {
        "schema_version", "job_id", "candidate_id", "created_at", "expires_at",
        "idempotency_key", "evidence_package", "phone_content", "initial_brief",
        "production_settings",
    }
    if set(body) != required:
        raise JobProtocolError("job_fields_invalid")
    if body["schema_version"] != SCHEMA_VERSION:
        raise JobProtocolError("schema_version_unsupported")
    _identifier(body["job_id"], "job_id")
    _identifier(body["candidate_id"], "candidate_id")
    if _iso(body["expires_at"]) <= _iso(body["created_at"]):
        raise JobProtocolError("job_expiry_invalid")
    if not re.fullmatch(r"[0-9a-f]{64}", body["idempotency_key"]):
        raise JobProtocolError("idempotency_key_invalid")
    for field in ("evidence_package", "phone_content", "initial_brief", "production_settings"):
        if not isinstance(body[field], dict):
            raise JobProtocolError(f"{field}_type_invalid")
    expected = compute_idempotency_key(
        body["candidate_id"], body["evidence_package"], body["phone_content"],
        body["initial_brief"], body["production_settings"],
    )
    if not hmac.compare_digest(expected, body["idempotency_key"]):
        raise JobProtocolError("idempotency_key_mismatch")
    settings = body["production_settings"]
    if (settings.get("width"), settings.get("height"), settings.get("fps"), settings.get("format")) != (1080, 1920, 30, "mp4"):
        raise JobProtocolError("production_settings_invalid")
    duration = settings.get("duration_seconds")
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 25 <= duration <= 45:
        raise JobProtocolError("production_duration_invalid")
    _reject_secret_fields(body)


def verify_job_envelope(envelope, signing_key, *, now=None):
    if not isinstance(envelope, dict) or set(envelope) != {"job", "signature"}:
        raise JobProtocolError("envelope_invalid")
    body = envelope["job"]
    validate_job_body(body)
    signature = envelope["signature"]
    if not isinstance(signature, dict) or signature.get("algorithm") != "HMAC-SHA256" or not isinstance(signature.get("value"), str):
        raise JobProtocolError("signature_invalid")
    expected = hmac.new(signing_key.encode("utf-8"), canonical_json(body), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature["value"]):
        raise JobProtocolError("signature_mismatch")
    if _iso(body["expires_at"]) <= (now or datetime.now(timezone.utc)):
        raise JobProtocolError("job_expired")
    return body


def validate_transition(current, target):
    if current not in STATES or target not in STATES:
        raise JobProtocolError("job_state_invalid")
    if target not in TRANSITIONS[current]:
        raise JobProtocolError(f"illegal_job_transition:{current}->{target}")
    return target

