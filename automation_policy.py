"""Durable, fail-closed automation policy for SocialAI Zero.

The policy is data, never a credential store. It records the standing
authorization, free-tier provider restrictions, bounded retry/budget limits,
eligibility gates, publishing destinations and scheduler cadence. Invalid or
paid-capable configurations are rejected before any stage can run.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import automation_sessions

BASE_DIR = Path.home() / "SocialAI-Zero"
DEFAULT_POLICY_PATH = BASE_DIR / "automation_policy.json"
SCHEMA_VERSION = 2
PREVIOUS_SCHEMA_VERSION = 1
PREVIOUS_MAX_POSTS_PER_DAY = 2

ALLOWED_IMAGE_PROVIDER = "cloudflare_workers_ai"
ALLOWED_IMAGE_MODEL = "@cf/black-forest-labs/flux-1-schnell"
ALLOWED_GEMINI_MODEL = "gemini-3.5-flash-lite"
MAX_IMAGE_GENERATIONS_PER_DAY = 4
MAX_POSTS_PER_DAY = 3
DESTINATIONS = ("Randomly Wired", "wiredrandomly")


def default_policy():
    """Return the conservative policy matching the standing authorization."""
    return {
        "schema_version": SCHEMA_VERSION,
        "authorization": {
            "routine_ai": True,
            "evidence_verification": True,
            "image_generation": True,
            "publishing": True,
            "scheduler": True,
            "source": "USER_STANDING_AUTHORIZATION_2026-11-26",
        },
        "providers": {
            "gemini_model": ALLOWED_GEMINI_MODEL,
            "image_provider": ALLOWED_IMAGE_PROVIDER,
            "image_model": ALLOWED_IMAGE_MODEL,
            "paid_usage_allowed": False,
            "alternative_providers_allowed": False,
        },
        "limits": {
            "http_attempts_per_request": 3,
            "parse_retries": 0,
            "logical_evidence_requests_per_resume": 1,
            "image_generations_per_day": MAX_IMAGE_GENERATIONS_PER_DAY,
            "posts_per_day": MAX_POSTS_PER_DAY,
            "stage_attempts": 2,
        },
        "gates": {
            "require_capture_verified": True,
            "require_research_completed": True,
            "require_source_binding": True,
            "require_evidence_verified": True,
            "require_approval": True,
            "require_caption": True,
            "require_exact_image_attachment": True,
            "require_duplicate_prevention": True,
            "fail_closed": True,
        },
        "destinations": list(DESTINATIONS),
        "scheduler": {
            "enabled": True,
            "timezone": "Asia/Dhaka",
            "fallback_times": ["08:00", "20:00"],
            "target_posts": MAX_POSTS_PER_DAY,
            "sessions": automation_sessions.default_sessions(),
            "skip_when_no_eligible_candidate": True,
        },
        "storage": {
            "candidates": "output/trends/captured_posts.json",
            "orchestrator_state": "output/analysis/production_orchestrator_state.json",
            "scheduler_state": "output/analysis/automation_scheduler_state.json",
            "publishing_records": "output/publishing/publishing_records.json",
        },
        "exception_handling": {
            "provider_unavailable": "SKIP_STAGE",
            "malformed_response": "FAIL_CANDIDATE_STAGE",
            "gate_failure": "BLOCK_CANDIDATE",
            "uncertain_publication": "REQUIRE_RECONCILIATION",
        },
    }


def _require_mapping(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"Policy {label} must be an object.")
    return value


def validate_policy(policy, *, schema_version=None, max_posts=None,
                    require_sessions=True):
    """Validate a policy without mutating it. Returns a normalized copy.

    The migration path supplies the v1 constants explicitly; every other
    caller validates the current v2 policy and its three-session registry.
    """
    policy = _require_mapping(policy, "root")
    schema_version = SCHEMA_VERSION if schema_version is None else schema_version
    max_posts = MAX_POSTS_PER_DAY if max_posts is None else max_posts
    if policy.get("schema_version") != schema_version:
        raise ValueError("Unsupported automation policy schema_version.")

    required = (
        "authorization", "providers", "limits", "gates", "destinations",
        "scheduler", "storage", "exception_handling",
    )
    for key in required:
        if key != "destinations":
            _require_mapping(policy.get(key), key)
    if not isinstance(policy["destinations"], list):
        raise ValueError("Policy destinations must be a list.")

    defaults = default_policy()
    for section in (
        "authorization", "providers", "gates", "storage", "exception_handling",
    ):
        if policy[section] != defaults[section]:
            raise ValueError(f"Policy {section} differs from the authorized baseline.")
    if policy["scheduler"]["timezone"] != defaults["scheduler"]["timezone"]:
        raise ValueError("Scheduler timezone differs from the authorized baseline.")
    if policy["scheduler"]["skip_when_no_eligible_candidate"] is not True:
        raise ValueError("Scheduler must skip when no eligible candidate exists.")

    providers = policy["providers"]
    if providers.get("paid_usage_allowed") is not False:
        raise ValueError("Paid usage is not permitted in the free-tier policy.")
    if providers.get("alternative_providers_allowed") is not False:
        raise ValueError("Alternative image providers are not permitted.")
    if providers.get("image_provider") != ALLOWED_IMAGE_PROVIDER:
        raise ValueError("Active image provider must be Cloudflare Workers AI.")
    if providers.get("image_model") != ALLOWED_IMAGE_MODEL:
        raise ValueError("Active image model does not match the approved free model.")
    if providers.get("gemini_model") != ALLOWED_GEMINI_MODEL:
        raise ValueError("Active Gemini model does not match the configured model.")

    limits = policy["limits"]
    image_limit = limits.get("image_generations_per_day")
    posts_limit = limits.get("posts_per_day")
    if (
        not isinstance(image_limit, int)
        or isinstance(image_limit, bool)
        or not 0 <= image_limit <= MAX_IMAGE_GENERATIONS_PER_DAY
    ):
        raise ValueError("Image generation limit must be 0-4 per day.")
    if (
        not isinstance(posts_limit, int)
        or isinstance(posts_limit, bool)
        or not 0 <= posts_limit <= max_posts
    ):
        raise ValueError(f"Posts-per-day limit must be 0-{max_posts}.")

    if limits.get("parse_retries") not in (0,):
        raise ValueError("Parse retries must remain disabled.")
    stage_attempts = limits.get("stage_attempts")
    if (
        not isinstance(stage_attempts, int)
        or isinstance(stage_attempts, bool)
        or not 1 <= stage_attempts <= 2
    ):
        raise ValueError("Stage attempts must be 1 or 2.")
    if (
        limits.get("http_attempts_per_request") != 3
        or limits.get("logical_evidence_requests_per_resume") != 1
    ):
        raise ValueError("Bounded retry settings cannot be changed.")

    gates = policy["gates"]
    for key in (
        "require_capture_verified", "require_research_completed",
        "require_source_binding", "require_evidence_verified",
        "require_approval", "require_caption",
        "require_exact_image_attachment", "require_duplicate_prevention",
        "fail_closed",
    ):
        if gates.get(key) is not True:
            raise ValueError(f"Required gate {key} cannot be disabled.")

    if list(policy["destinations"]) != list(DESTINATIONS):
        raise ValueError("Publishing destinations must remain the configured accounts.")

    scheduler = policy["scheduler"]
    if scheduler.get("target_posts") != max_posts:
        raise ValueError(f"Scheduler target must be {max_posts} posts per day.")
    if scheduler.get("enabled") is not True:
        raise ValueError("The scheduler cannot be disabled by policy.")
    if scheduler.get("fallback_times") != ["08:00", "20:00"]:
        raise ValueError("Scheduler fallback windows must remain 08:00 and 20:00.")
    if require_sessions:
        try:
            automation_sessions.validate_sessions(scheduler.get("sessions"))
        except ValueError as error:
            raise ValueError(f"Scheduler sessions invalid: {error}") from error

    return json.loads(json.dumps(policy))


def validate_v1_policy(policy):
    """Validate a pre-migration v1 policy without changing it."""
    return validate_policy(
        policy, schema_version=PREVIOUS_SCHEMA_VERSION,
        max_posts=PREVIOUS_MAX_POSTS_PER_DAY, require_sessions=False,
    )


def policy_fingerprint(policy):
    """Canonical hash used by the orchestrator and migration audit."""
    canonical = json.dumps(
        policy, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    import hashlib
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def migrate_policy(policy):
    """Apply the explicit, authorized v1 -> v2 policy migration in memory."""
    previous = validate_v1_policy(policy)
    migrated = json.loads(json.dumps(previous))
    migrated["schema_version"] = SCHEMA_VERSION
    migrated["limits"]["posts_per_day"] = MAX_POSTS_PER_DAY
    migrated["scheduler"]["target_posts"] = MAX_POSTS_PER_DAY
    migrated["scheduler"]["sessions"] = automation_sessions.default_sessions()
    return validate_policy(migrated)


def load_policy(path=None):
    """Load and validate a persisted policy file."""
    policy_path = Path(path) if path is not None else DEFAULT_POLICY_PATH
    try:
        policy = json.loads(policy_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"Could not read automation policy: {error}") from error
    return validate_policy(policy)


def create_default_policy(path=None):
    """Persist the default policy once; never overwrite an existing policy."""
    policy_path = Path(path) if path is not None else DEFAULT_POLICY_PATH
    if policy_path.exists():
        return load_policy(policy_path)
    policy = validate_policy(default_policy())
    policy_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(policy, indent=2, ensure_ascii=False) + "\n"
    try:
        handle = os.open(
            str(policy_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644
        )
    except FileExistsError:
        return load_policy(policy_path)
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    return policy


def policy_environment(policy):
    """Return process environment values implied by the policy."""
    policy = validate_policy(policy)
    authorization = policy["authorization"]
    publishing = authorization.get("publishing") is True
    return {
        "PUBLISHING_ENABLED": "1" if publishing else "0",
        "PUBLISHING_DRY_RUN": "0" if publishing else "1",
        "SOCIALAI_SCHEDULE_TZ": str(policy["scheduler"]["timezone"]),
        "SOCIALAI_SCHEDULE_FALLBACK_TIMES": ",".join(
            policy["scheduler"]["fallback_times"]
        ),
        "SOCIALAI_SCHEDULE_SESSIONS": json.dumps(
            policy["scheduler"]["sessions"], sort_keys=True
        ),
    }
