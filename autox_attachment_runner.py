"""Attachment-only AutoX verification runner.

This entrypoint prepares the exact candidate image, drives the AutoX MBS
picker flow, verifies the composer preview, and exits. It never enters a
caption, taps Next/Publish, reserves a live post, or changes scheduler state.

A real publish is still gated by the normal publisher after full acceptance.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

from publishing import dry_run_guard
from publishing import meta_business_suite_attachment as attachment
from publishing import meta_business_suite_caption as caption_mod
from publishing.autox_attachment_flow import (
    AUTOX_ATTACHMENT_ACTION,
    attach_image_with_autox,
)
from publishing.autox_mbs_picker import (
    detect_environment,
    load_api_probe,
    restricted_prepare,
)
from publishing.mbs_identity import verify_publish_identity
from android_control import capture_ui_hierarchy
from ai.content_writer import BASE_DIR


DEFAULT_CANDIDATE_ID = "cand_c77325cc680c5bb000b1a38e11fc7a8d"


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _identity_verifier(screenshot, screen):
    screenshot_path = str(screenshot) if screenshot else None
    words = attachment.get_ocr_words(screenshot_path) if screenshot_path else []
    try:
        hierarchy_xml = capture_ui_hierarchy()
    except Exception:
        hierarchy_xml = None
    return verify_publish_identity(words, hierarchy_xml=hierarchy_xml, screen=screen)


def _export_attachment_identity(record, image_path, candidate_id):
    """Export the exact private candidate and return its capability identity."""
    prepared = restricted_prepare({
        "operation": "export_shared_image",
        "private_path": str(image_path),
        "candidate": record,
        "expected_candidate_id": candidate_id,
        "expected_fingerprint": record.get("fingerprint"),
    })
    exported = prepared.get("export") if isinstance(prepared, dict) else None
    if not isinstance(prepared, dict) or not prepared.get("ok") or not isinstance(exported, dict):
        error = prepared.get("error_code") if isinstance(prepared, dict) else None
        if not error and isinstance(exported, dict):
            error = exported.get("error")
        raise ValueError(error or "IMAGE_EXPORT_FAILED")
    shared_path = exported.get("shared_path")
    identity = attachment.normalize_attachment_identity({
        "filename": Path(shared_path).name if shared_path else None,
        "sha256": exported.get("sha256"),
        "dimensions": [exported.get("width"), exported.get("height")],
        "export_path": shared_path,
    })
    if identity is None:
        raise ValueError("ATTACHMENT_IDENTITY_INVALID")
    return identity


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate_id", nargs="?", default=DEFAULT_CANDIDATE_ID)
    args = parser.parse_args(argv)

    # There is deliberately no bypass for attachment-only device work.  The
    # same explicit live-action guard protects preparation, accessibility and
    # MediaProjection handling; this runner still never publishes.
    try:
        authorization = dry_run_guard.assert_publish_action_allowed(
            action=AUTOX_ATTACHMENT_ACTION
        )
    except dry_run_guard.PublishingSafetyError as error:
        print(json.dumps({
            "ok": False,
            "error_code": "PUBLISH_BLOCKED_BY_CONFIG",
            "error": str(error),
            "note": "Attachment-only verification also requires explicit device-action authorization.",
        }, indent=2))
        return 2

    # The bridge stages and hash-verifies a unique per-request script.  The
    # historical fixed shared-storage copy is intentionally not installed or
    # executed by this runner.
    record = caption_mod.load_candidate_by_id(args.candidate_id)
    if record is None:
        print(json.dumps({"ok": False, "error_code": "CANDIDATE_NOT_FOUND"}, indent=2))
        return 3
    try:
        image_path = attachment.normalize_candidate_image_path(
            record, record.get("generated_image_path")
        )
    except ValueError as error:
        print(json.dumps({"ok": False, "error_code": error.args[0]}, indent=2))
        return 4

    try:
        attachment_identity = _export_attachment_identity(
            record,
            image_path,
            args.candidate_id,
        )
    except (OSError, TypeError, ValueError) as error:
        print(json.dumps({
            "ok": False,
            "error_code": "ATTACHMENT_EXPORT_FAILED",
            "error": str(error)[:500],
            "published": False,
        }, indent=2))
        return 5

    def _bound_action_guard(action=AUTOX_ATTACHMENT_ACTION):
        if action != AUTOX_ATTACHMENT_ACTION:
            raise dry_run_guard.PublishingSafetyError(
                f"unexpected attachment action: {action}"
            )
        # Re-read the fail-closed configuration for every device phase. The
        # initial check is not a reusable capability token.
        current = dry_run_guard.assert_publish_action_allowed(action=action)
        return {**current, "action": action}

    result = attach_image_with_autox(
        record,
        image_path,
        identity_verifier=_identity_verifier,
        expected_candidate_id=args.candidate_id,
        expected_fingerprint=record.get("fingerprint"),
        attachment_identity=attachment_identity,
        action_guard=_bound_action_guard,
    )
    result["image_sha256"] = _sha256(image_path) if image_path.is_file() else None
    try:
        _bound_action_guard()
        result["autox_environment"] = detect_environment(api_probe=load_api_probe())
    except dry_run_guard.PublishingSafetyError as error:
        result["autox_environment"] = {
            "ok": False,
            "errors": ["AUTOX_ACTION_GUARD_INVALID"],
        }
        result["error_code"] = "AUTOX_ACTION_GUARD_INVALID"
        result["ok"] = False
        result["allow_caption_entry"] = False
        result["guard_error"] = str(error)[:200]
    result["published"] = False
    print(json.dumps(result, indent=2, default=str))
    return 0 if result.get("ok") else 5


if __name__ == "__main__":
    sys.exit(main())
