"""Compatibility coordinator for the retired direct Meta Graph publisher.

The canonical production publication path is the Meta Business Suite Android
workflow in :mod:`publishing.meta_business_suite_publisher`. The historical
Graph coordinator could bypass that path's exact-image, reservation, identity,
and reconciliation controls, so live Graph publication is retired.

This module remains callable for safe compatibility checks and dry-run status
inspection. A live request fails closed before credentials, HTTP, the durable
live reservation, or the candidate store are touched. The low-level Graph
publisher wrappers are separately quarantined in ``facebook_publisher.py`` and
``instagram_publisher.py``.
"""

import json
import stat
from pathlib import Path

import candidate_store
import post_detector
from ai import content_generator
from ai import content_writer
from publishing import dry_run_guard
from publishing import live_publish_limit  # Retained for compatibility/test seams.
from secrets_loader import load_public_environment

BASE_DIR = Path.home() / "SocialAI-Zero"
# Retained for compatibility with isolated-test path redirection. Credential
# resolution itself is owned by :mod:`secrets_loader`.
ENV_FILE = BASE_DIR / ".env"
load_public_environment()

LEGACY_GRAPH_ERROR_CODE = "LEGACY_GRAPH_PUBLISHING_DISABLED"
_LEGACY_GRAPH_ERROR = (
    "Direct Meta Graph API publishing is disabled; use the Meta Business "
    "Suite Android publisher."
)


def is_publishing_enabled():
    """Return the shared guard's fail-closed live-publish state."""
    return dry_run_guard.is_publishing_enabled()


def is_dry_run():
    """Return the shared guard's fail-closed dry-run state."""
    return dry_run_guard.is_dry_run()


class CandidateStoreError(RuntimeError):
    """Raised when a candidate store cannot be safely read or updated."""


def _load_candidate_store(path):
    """Read a candidate store without ever replacing invalid evidence.

    A missing store is a valid empty store. An existing store must be a
    regular, non-symlink JSON list whose entries are candidate objects.
    Corrupt or ambiguous-shaped stores fail closed and remain byte-for-byte
    untouched.
    """
    path = Path(path)
    try:
        target_stat = path.lstat()
    except FileNotFoundError:
        return []
    except OSError as error:
        raise CandidateStoreError(
            f"Candidate store is unreadable: {path}"
        ) from error
    if not stat.S_ISREG(target_stat.st_mode):
        raise CandidateStoreError(
            f"Candidate store target is not a regular file: {path}"
        )
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise CandidateStoreError(
            f"Candidate store contains invalid JSON: {path}"
        ) from error
    if not isinstance(loaded, list):
        raise CandidateStoreError(
            f"Candidate store is not a JSON list: {path}"
        )
    if any(not isinstance(record, dict) for record in loaded):
        raise CandidateStoreError(
            f"Candidate store contains a non-object record: {path}"
        )
    return loaded


def _atomic_save_candidate(candidate):
    """Persist one candidate update with a locked compare-and-set patch.

    The candidate store owns every write:

    * only the fields that actually changed are patched, so a whole-record
      overwrite can never discard unrelated evidence;
    * the patch is compare-and-set against the values that were read, so a
      concurrent change aborts the update instead of silently winning;
    * the shared candidate-store lock is used, never the publishing-records
      lock; and
    * a candidate that is not in the store is never created.
    """
    if not isinstance(candidate, dict):
        raise CandidateStoreError("Candidate must be a dictionary.")
    candidate_id = candidate.get("candidate_id")
    if not candidate_id:
        raise CandidateStoreError("Candidate has no candidate_id.")

    path = Path(content_generator.CANDIDATE_FILE)
    try:
        current = candidate_store.get_candidate(path, candidate_id)
    except candidate_store.CandidateStoreError as error:
        raise CandidateStoreError(str(error)) from error
    if current is None:
        raise CandidateStoreError(
            "Candidate is not in the store and is never created: "
            f"{candidate_id}"
        )

    # The captured claim is immutable: it is never patched and a different
    # claim digest is refused instead of being silently ignored.
    supplied_claim = candidate.get("candidate_claim_sha256")
    stored_claim = current.get("candidate_claim_sha256")
    if (
        supplied_claim is not None
        and stored_claim is not None
        and supplied_claim != stored_claim
    ):
        raise CandidateStoreError(
            "Candidate claim digest cannot be changed by a status update."
        )

    updates = {
        field: value
        for field, value in candidate.items()
        if field != "candidate_id"
        and field != "candidate_claim_sha256"
        and current.get(field) != value
    }
    if not updates:
        return current

    expected = {field: current.get(field) for field in updates}
    try:
        updated = candidate_store.patch_candidate(
            path,
            candidate_id,
            updates,
            expected=expected,
            add_missing=False,
        )
    except candidate_store.CandidateStoreError as error:
        raise CandidateStoreError(str(error)) from error
    if updated is None:
        raise CandidateStoreError(
            "Candidate changed concurrently; the status update was aborted."
        )
    return updated


def _set_platform_status(candidate, platform, status, post_id=None, error=None):
    prefix = platform
    candidate[f"{prefix}_publishing_status"] = status
    if post_id is None:
        candidate.pop(f"{prefix}_post_id", None)
    else:
        candidate[f"{prefix}_post_id"] = post_id
    if error is None:
        candidate.pop(f"{prefix}_publishing_error", None)
    else:
        candidate[f"{prefix}_publishing_error"] = error


def _manifest_updates(candidate, platform, status, post_id=None, error=None):
    prefix = platform
    updates = {f"{prefix}_publishing_status": status}
    if post_id is not None:
        updates[f"{prefix}_post_id"] = post_id
    if error is not None:
        updates[f"{prefix}_publishing_error"] = error
    return updates


def _update_candidate_and_manifest(candidate, platform, status, post_id=None, error=None):
    """Persist a candidate status without mutating a manifest before the store.

    The candidate store is validated and durably replaced first. A corrupt
    store therefore raises before a related manifest can be changed.
    """
    _set_platform_status(
        candidate, platform, status, post_id=post_id, error=error
    )
    _atomic_save_candidate(candidate)
    if candidate.get("candidate_id"):
        content_writer.update_content_manifest(
            candidate["candidate_id"],
            platform_updates=_manifest_updates(
                candidate, platform, status, post_id=post_id, error=error
            ),
        )


def _platform_error(result, error_text, error_code=None, reasons=None):
    for platform in ("facebook", "instagram"):
        error = {"status": "ERROR", "error": error_text}
        if reasons is not None:
            error["reasons"] = reasons
        result[platform] = error
    if error_code is not None:
        result["error_code"] = error_code
    return result


def publish_candidate(candidate, public_url_resolver=None, dry_run=None, retry_uncertain=False):
    """Inspect one candidate without selecting the retired Graph publisher.

    ``public_url_resolver`` and ``retry_uncertain`` remain accepted for API
    compatibility. They cannot enable publication. If the shared guard
    positively authorizes a live operation, this compatibility path returns
    ``LEGACY_GRAPH_PUBLISHING_DISABLED`` before any side effect. The canonical
    MBS publisher must be used instead.
    """
    del public_url_resolver, retry_uncertain
    if not isinstance(candidate, dict):
        raise TypeError("Candidate must be a dictionary.")

    candidate_id = candidate.get("candidate_id")
    if not candidate_id:
        raise ValueError("Candidate has no candidate_id.")

    if dry_run is None:
        dry_run = is_dry_run()

    result = {
        "candidate_id": candidate_id,
        "facebook": {
            "status": candidate.get("facebook_publishing_status", "NOT_STARTED")
        },
        "instagram": {
            "status": candidate.get("instagram_publishing_status", "NOT_STARTED")
        },
    }

    # A live request is rejected before candidate/credential/media work and,
    # critically, before a reservation or any durable write. There is no
    # environment value that turns this compatibility path into a second
    # production publisher.
    if is_publishing_enabled() and not dry_run:
        for platform in ("facebook", "instagram"):
            result[platform] = {
                "status": "DISABLED",
                "error": _LEGACY_GRAPH_ERROR,
            }
        result["error_code"] = LEGACY_GRAPH_ERROR_CODE
        return result

    # Defence-in-depth eligibility checks remain useful in dry-run mode.
    validation_status = candidate.get("validation_status")
    completeness = candidate.get("completeness")
    if (
        (validation_status is not None and validation_status != "VALID")
        or (completeness is not None and completeness != "COMPLETE")
    ):
        error_text = (
            "Candidate extraction is not publishable: "
            f"validation_status={validation_status!r}, "
            f"completeness={completeness!r}."
        )
        return _platform_error(
            result, error_text, "CANDIDATE_EXTRACTION_INCOMPLETE"
        )

    capture_status = candidate.get("capture_status")
    stitch_status = candidate.get("stitch_status")
    if stitch_status != "STITCH_VERIFIED":
        error_text = (
            f"Candidate stitch status is {stitch_status!r}; publishing blocked."
        )
        return _platform_error(
            result, error_text, "CANDIDATE_STITCH_UNVERIFIED"
        )
    if not post_detector.capture_is_verified(candidate):
        error_text = (
            f"Candidate capture status is {capture_status!r}; "
            "publishing blocked."
        )
        return _platform_error(
            result, error_text, "CANDIDATE_CAPTURE_INCOMPLETE"
        )

    try:
        from image_evidence import image_evidence_gate

        media_ok, media_reasons = image_evidence_gate(candidate)
    except Exception as error:
        media_ok, media_reasons = False, [str(error)[:300]]
    if not media_ok:
        error_text = "Candidate image evidence is unverified or rejected."
        return _platform_error(
            result,
            error_text,
            "UNVERIFIED_IMAGE_EVIDENCE",
            reasons=media_reasons,
        )

    default_status = "DRY_RUN" if dry_run else "DISABLED"
    for platform in ("facebook", "instagram"):
        status = candidate.get(f"{platform}_publishing_status")
        if status in (None, "", "NOT_STARTED"):
            status = default_status
            _set_platform_status(candidate, platform, status)
        result[platform] = {"status": status}

    # Persist both compatibility statuses in one durable transaction. A
    # corrupt store raises CandidateStoreError and is preserved untouched.
    _atomic_save_candidate(candidate)
    if candidate_id:
        platform_updates = {}
        for platform in ("facebook", "instagram"):
            platform_updates.update(
                _manifest_updates(
                    candidate,
                    platform,
                    candidate.get(f"{platform}_publishing_status", default_status),
                )
            )
        content_writer.update_content_manifest(
            candidate_id,
            platform_updates=platform_updates,
        )
    return result
