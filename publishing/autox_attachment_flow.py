"""Fail-closed AutoX attachment orchestration.

The AutoX.js script is a bounded UI executor. This Python module owns the
phase sequence, visual matching, account identity check, evidence assembly and
the final fail-closed validation. It never enters a caption or publishes.
"""

import atexit
import hashlib
import time
import uuid
from pathlib import Path

from publishing import autox_visual_identity as avi
from publishing import dry_run_guard
from publishing import live_composer_verification as composer_gates
from publishing import meta_business_suite_attachment as mbs_attachment
from publishing.autox_mbs_picker import (
    AutoXBridge,
    AutoXBridgeError,
    MBS_COMPOSER_ACTIVITIES,
    MBS_PICKER_ACTIVITIES,
    MBS_ROOT_ACTIVITIES,
    PICKER_COMMAND,
    PICKER_SOURCE,
    build_picker_request,
    canonical_activity_component,
    canonical_export_path,
    restricted_prepare,
    validate_result,
)


# AutoX screen captures on this device can occasionally take ~35s (the grid
# screenshot during live verification did). This only allows the bounded
# executor time to report a step; every evidence gate remains unchanged.
DEFAULT_STEP_TIMEOUT_SECONDS = 90.0
DEFAULT_FLOW_TIMEOUT_SECONDS = 600.0
MAX_SWIPES = 8
DEFAULT_HANDOFF_TIMEOUT_SECONDS = 20.0
DEFAULT_HANDOFF_POLL_SECONDS = 0.5
AUTOX_ATTACHMENT_ACTION = "autox_attachment"

MBS_PACKAGE_MARKER = "com.facebook.pages.app"
HANDOFF_COMPOSER_MARKERS = (
    "new post",
    "photo/video",
    "write something",
    "randomly wired",
)


class AttachmentFlowError(RuntimeError):
    """Raised for an internal orchestration error."""


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _local_device_path(value):
    """Translate a device /sdcard path to the Termux-visible shared path."""
    if not isinstance(value, str):
        return value
    if value.startswith("/sdcard/"):
        return Path.home() / "storage" / "shared" / value[len("/sdcard/"):]
    return value


def _hash_if_available(value):
    path = _local_device_path(value)
    try:
        if isinstance(path, (str, Path)) and path and Path(path).is_file():
            return _sha256(path)
    except (OSError, TypeError, ValueError):
        return None
    return None


def _verified_screenshot_digest(result, path):
    """Return the signed digest after matching it to the current file bytes."""
    supplied = result.get("screenshot_sha256") if isinstance(result, dict) else None
    if not isinstance(supplied, str) or len(supplied) != 64:
        raise AttachmentFlowError("SCREENSHOT_HASH_MISSING")
    try:
        int(supplied, 16)
    except (TypeError, ValueError) as error:
        raise AttachmentFlowError("SCREENSHOT_HASH_MISSING") from error
    computed = _hash_if_available(path)
    if computed is None:
        raise AttachmentFlowError("SCREENSHOT_EVIDENCE_MISSING")
    if supplied.lower() != computed:
        raise AttachmentFlowError("SCREENSHOT_HASH_MISMATCH")
    return computed


def _fail(code, sequence, **extra):
    result = {
        "ok": False,
        "allow_caption_entry": False,
        "status": "FAILED",
        "error_code": code,
        "sequence": list(sequence),
        "validated": None,
    }
    result.update(extra)
    return result


def _activity_class(activity):
    """Return the exact class portion of one normalized activity component."""
    component = canonical_activity_component(activity)
    if not component:
        return ""
    package, activity_class = component.split("/", 1)
    if package != MBS_PACKAGE_MARKER:
        return ""
    return activity_class


def _activity_ok(activity, allowed_classes):
    """Return whether one activity is an exact reviewed MBS class."""
    return _activity_class(activity) in frozenset(allowed_classes)


def _live_thumbnail_matches(thumbnails, thumbnail_id, bounds):
    """Return whether the current grid still exposes the exact signed target."""
    if not isinstance(thumbnail_id, str) or not thumbnail_id:
        return False
    try:
        expected_bounds = [int(part) for part in bounds]
    except (TypeError, ValueError):
        return False
    if len(expected_bounds) != 4:
        return False
    for thumbnail in thumbnails or []:
        if not isinstance(thumbnail, dict):
            continue
        if thumbnail.get("id") != thumbnail_id:
            continue
        try:
            live_bounds = [int(part) for part in thumbnail.get("bounds") or []]
        except (TypeError, ValueError):
            continue
        if live_bounds == expected_bounds:
            return True
    return False


def _album_dropdown_bounds(screenshot):
    """Derive the picker's Gallery dropdown bounds from OCR, fail-closed."""
    words = mbs_attachment.get_ocr_words(_local_device_path(screenshot))
    matches = [
        word for word in words
        if str(word.get("text") or "").strip().lower() == "gallery"
    ]
    if len(matches) != 1:
        return None
    word = matches[0]
    try:
        left = int(word["left"])
        top = int(word["top"])
        right = int(word["left"]) + int(word["width"])
        bottom = int(word["top"]) + int(word["height"])
    except (KeyError, TypeError, ValueError):
        return None
    # The "Gallery" label itself is not tappable; the dropdown arrow just to
    # its right is. Target a bounded strip immediately after the label.
    bounds = [right + 15, top, right + 60, bottom]
    if any(value < 0 for value in bounds):
        return None
    return bounds


def _handoff_activity_error(activity):
    """Fail-closed classification of the foreground activity after AutoX."""
    activity_class = _activity_class(activity)
    if not activity_class:
        # Termux, the launcher, AutoX itself and any unrelated app.
        return "AUTOX_HANDOFF_FOREIGN_SCREEN"
    if activity_class not in MBS_COMPOSER_ACTIVITIES:
        return "AUTOX_HANDOFF_NOT_COMPOSER"
    return None


def _handoff_hierarchy_is_composer(hierarchy_xml):
    """Require MBS package and a composer marker in the live hierarchy."""
    value = str(hierarchy_xml or "").lower()
    if MBS_PACKAGE_MARKER not in value:
        return False
    return any(marker in value for marker in HANDOFF_COMPOSER_MARKERS)


def _handoff_match_score(observation):
    match = observation.get("match") if isinstance(observation, dict) else None
    if not isinstance(match, dict):
        return None
    for key in ("preview", "best"):
        entry = match.get(key)
        if isinstance(entry, dict) and entry.get("score") is not None:
            try:
                return float(entry["score"])
            except (TypeError, ValueError):
                return None
    return None


def _release_autox_handoff(bridge, request_id):
    """Release the held AutoX executor; never raises into caller cleanup."""
    try:
        bridge.write_control(request_id, "handoff_release", phase="FINAL")
        return True
    except Exception:
        return False


def _stop_autox_handoff(bridge, request_id):
    """Release a held executor after a failed handoff."""
    try:
        bridge.write_control(request_id, "stop", phase="STOP")
    except Exception:
        pass


def _cleanup_bridge_script(bridge, request_id):
    """Remove the request's unique staged script without masking flow errors."""
    cleanup = getattr(bridge, "cleanup_staged_script", None)
    if not callable(cleanup):
        return False
    try:
        return bool(cleanup(request_id))
    except Exception:
        return False


def _verify_mbs_handoff(*, image_path, foreground_reader,
                        preview_observation_builder, timeout, poll_interval,
                        clock, sleeper, evidence_dir, action_guard=None):
    """Boundedly require MBS composer foreground plus an independent match."""
    started_at = float(clock())
    deadline = started_at + max(0.0, float(timeout))
    attempts = []
    last_error = "AUTOX_HANDOFF_TIMEOUT"
    last_detail = None

    while True:
        elapsed = float(clock()) - started_at
        if elapsed >= max(0.0, float(timeout)):
            return {
                "verified": False,
                "error_code": last_error,
                "last_error_code": last_error,
                "last_detail": last_detail,
                "timed_out": True,
                "elapsed_seconds": round(elapsed, 3),
                "attempts": attempts,
            }

        attempt = len(attempts) + 1
        try:
            if action_guard is not None:
                _authorize_phase(action_guard, "HANDOFF_FOREGROUND")
            activity = foreground_reader()
        except AttachmentFlowError as error:
            return {
                "verified": False,
                "error_code": str(error),
                "last_error_code": str(error),
                "last_detail": None,
                "timed_out": False,
                "elapsed_seconds": round(elapsed, 3),
                "attempts": attempts,
            }
        except Exception as error:
            last_error = "AUTOX_HANDOFF_TRANSPORT_FAILURE"
            last_detail = {
                "error": f"{type(error).__name__}: {str(error)[:200]}",
            }
            attempts.append({
                "attempt": attempt, "error_code": last_error,
                "elapsed_seconds": round(elapsed, 3),
            })
            sleeper(poll_interval)
            continue

        activity_error = _handoff_activity_error(activity)
        if activity_error:
            last_error = activity_error
            last_detail = {"activity": str(activity)}
            attempts.append({
                "attempt": attempt, "error_code": activity_error,
                "activity": str(activity),
                "elapsed_seconds": round(elapsed, 3),
            })
            sleeper(poll_interval)
            continue

        try:
            if action_guard is not None:
                _authorize_phase(action_guard, "HANDOFF_PREVIEW")
            observation = preview_observation_builder(
                Path(evidence_dir) / f"attempt_{attempt}"
            )
        except AttachmentFlowError as error:
            return {
                "verified": False,
                "error_code": str(error),
                "last_error_code": str(error),
                "last_detail": {"activity": str(activity)},
                "timed_out": False,
                "elapsed_seconds": round(elapsed, 3),
                "attempts": attempts,
            }
        except Exception as error:
            last_error = "AUTOX_HANDOFF_TRANSPORT_FAILURE"
            last_detail = {
                "activity": str(activity),
                "error": f"{type(error).__name__}: {str(error)[:200]}",
            }
            attempts.append({
                "attempt": attempt, "error_code": last_error,
                "elapsed_seconds": round(elapsed, 3),
            })
            sleeper(poll_interval)
            continue

        if not isinstance(observation, dict):
            observation = {}
        if not _handoff_hierarchy_is_composer(observation.get("hierarchy_xml")):
            last_error = "AUTOX_HANDOFF_NOT_COMPOSER"
            last_detail = {
                "activity": str(activity),
                "hierarchy_sha256": observation.get("hierarchy_sha256"),
            }
            attempts.append({
                "attempt": attempt, "error_code": last_error,
                "elapsed_seconds": round(elapsed, 3),
            })
            sleeper(poll_interval)
            continue

        handoff_screenshot = observation.get("screenshot")
        computed_handoff_sha256 = _hash_if_available(handoff_screenshot)
        supplied_handoff_sha256 = observation.get("screenshot_sha256")
        if computed_handoff_sha256 is None:
            last_error = "AUTOX_HANDOFF_SCREENSHOT_MISSING"
        elif (
            not isinstance(supplied_handoff_sha256, str)
            or supplied_handoff_sha256.lower() != computed_handoff_sha256
        ):
            last_error = "AUTOX_HANDOFF_SCREENSHOT_HASH_MISMATCH"
        else:
            last_error = None
        if last_error is not None:
            last_detail = {
                "activity": str(activity),
                "screenshot": handoff_screenshot,
            }
            attempts.append({
                "attempt": attempt, "error_code": last_error,
                "elapsed_seconds": round(elapsed, 3),
            })
            sleeper(poll_interval)
            continue

        score = _handoff_match_score(observation)
        status = observation.get("status")
        if status != "PREVIEW_VERIFIED":
            last_error = "AUTOX_HANDOFF_PREVIEW_NOT_VERIFIED"
        elif score is None or score + 1e-9 < avi.MATCH_THRESHOLD:
            last_error = "AUTOX_HANDOFF_PREVIEW_MISMATCH"
        else:
            return {
                "verified": True,
                "error_code": None,
                "activity": str(activity),
                "match_score": score,
                "screenshot": observation.get("screenshot"),
                "screenshot_sha256": computed_handoff_sha256,
                "hierarchy": observation.get("hierarchy"),
                "hierarchy_sha256": observation.get("hierarchy_sha256"),
                "bounds": observation.get("bounds"),
                "match": observation.get("match"),
                "elapsed_seconds": round(elapsed, 3),
                "attempts": attempts,
            }

        last_detail = {
            "activity": str(activity),
            "status": status,
            "match_score": score,
        }
        attempts.append({
            "attempt": attempt, "error_code": last_error,
            "elapsed_seconds": round(elapsed, 3),
        })
        sleeper(poll_interval)


def _default_attachment_guard(action=AUTOX_ATTACHMENT_ACTION):
    authorization = dry_run_guard.assert_publish_action_allowed(action=action)
    return {**authorization, "action": action}


def _authorize_attachment_action(action_guard):
    """Require an exact live-action authorization before any device work."""
    if not callable(action_guard):
        raise AttachmentFlowError("AUTOX_ACTION_GUARD_REQUIRED")
    try:
        authorization = action_guard(action=AUTOX_ATTACHMENT_ACTION)
    except dry_run_guard.PublishingSafetyError as error:
        raise AttachmentFlowError("AUTOX_ACTION_GUARD_REQUIRED") from error
    except TypeError as error:
        raise AttachmentFlowError("AUTOX_ACTION_GUARD_INVALID") from error
    if not isinstance(authorization, dict):
        raise AttachmentFlowError("AUTOX_ACTION_GUARD_INVALID")
    if (
        authorization.get("publishing_enabled") is not True
        or authorization.get("dry_run") is not False
        or authorization.get("live_authorized") is not True
        or authorization.get("action") != AUTOX_ATTACHMENT_ACTION
    ):
        raise AttachmentFlowError("AUTOX_ACTION_GUARD_INVALID")
    return authorization


def _authorize_phase(action_guard, phase):
    """Re-check the exact injected authorization immediately before a phase."""
    # ``phase`` is intentionally not returned or persisted in evidence.
    _authorize_attachment_action(action_guard)
    return True


def _write_guarded_control(guard, bridge, request_id, action, phase, **kwargs):
    """Authorize and issue one exact semantic UI control."""
    _authorize_phase(guard, phase)
    return bridge.write_control(
        request_id,
        action,
        phase=phase,
        **kwargs,
    )


def attach_image_with_autox(candidate, image_path, *, identity_verifier,
                            bridge=None, device_runner=None,
                            expected_candidate_id=None,
                            expected_fingerprint=None,
                            attachment_identity=None,
                            max_album_swipes=MAX_SWIPES,
                            max_grid_swipes=MAX_SWIPES,
                            step_timeout=DEFAULT_STEP_TIMEOUT_SECONDS,
                            timeout=DEFAULT_FLOW_TIMEOUT_SECONDS,
                            handoff_timeout=DEFAULT_HANDOFF_TIMEOUT_SECONDS,
                            handoff_poll_interval=DEFAULT_HANDOFF_POLL_SECONDS,
                            foreground_reader=None,
                            preview_observation_builder=None,
                            clock=None,
                            sleeper=None,
                            handoff_evidence_dir=None,
                            release_on_exit=True,
                            action_guard=None):
    """Attach the exact prepared image using AutoX.js, without publishing.

    ``identity_verifier`` must be supplied by the caller. It is invoked at the
    composer with keyword arguments ``screenshot`` and ``screen`` and must
    return a dict containing ``verified``. Python owns this gate; AutoX never
    decides account identity.
    """
    if not isinstance(candidate, dict):
        return _fail("INVALID_CANDIDATE", [])
    image_path = Path(image_path)
    if not image_path.is_file():
        return _fail("IMAGE_NOT_FOUND", [])
    if not callable(identity_verifier):
        return _fail("IDENTITY_VERIFIER_REQUIRED", [])

    guard = action_guard or _default_attachment_guard
    try:
        _authorize_attachment_action(guard)
    except AttachmentFlowError as error:
        return _fail(str(error), [])

    private_sha256 = _sha256(image_path)
    bound_identity = mbs_attachment.normalize_attachment_identity(
        attachment_identity
    )
    if not isinstance(bound_identity, dict):
        return _fail("ATTACHMENT_IDENTITY_REQUIRED", [])
    dimensions = bound_identity.get("dimensions")
    if not dimensions:
        return _fail("ATTACHMENT_DIMENSIONS_REQUIRED", [])
    export_path = Path(str(bound_identity.get("export_path") or ""))
    expected_filename = str(bound_identity.get("filename") or "")
    if not expected_filename or export_path.name != expected_filename:
        return _fail("ATTACHMENT_FILENAME_MISMATCH", [])
    if not export_path.is_file():
        return _fail("SHARED_IMAGE_REQUIRED", [])
    if _sha256(export_path) != str(bound_identity.get("sha256") or "").lower():
        return _fail("ATTACHMENT_HASH_MISMATCH", [])
    if private_sha256 != str(bound_identity.get("sha256") or "").lower():
        # The capability-bound exported attachment must be byte-identical to
        # the candidate's private generated image.  Never let the picker
        # choose a different export than the one the orchestrator authorized.
        return _fail("ATTACHMENT_SOURCE_MISMATCH", [])

    try:
        _authorize_phase(guard, "MEDIASTORE_PREPARATION")
    except AttachmentFlowError as error:
        return _fail(str(error), [])
    prepared = restricted_prepare({
        "operation": "register_mediastore",
        "shared_path": str(export_path),
        "candidate": candidate,
        "expected_candidate_id": expected_candidate_id,
        "expected_fingerprint": expected_fingerprint,
        "width": dimensions[0],
        "height": dimensions[1],
        "mime_type": (
            "image/jpeg"
            if export_path.suffix.lower() in {".jpg", ".jpeg"}
            else "image/png"
        ),
        "sha256": str(bound_identity.get("sha256") or "").lower(),
    }, device_runner=device_runner)
    if not isinstance(prepared, dict) or not prepared.get("ok"):
        code = prepared.get("error_code") if isinstance(prepared, dict) else None
        return _fail(code or "IMAGE_PREPARATION_FAILED", [], prepared=prepared)
    bound_canonical_path = canonical_export_path(expected_filename)
    prepared_canonical_path = str(
        prepared.get("canonical_export_path") or prepared.get("shared_path") or ""
    )
    if prepared_canonical_path != bound_canonical_path:
        return _fail("MEDIASTORE_EXPORT_PATH_MISMATCH", [], prepared=prepared)
    if str(prepared.get("sha256") or "").lower() != str(bound_identity.get("sha256") or "").lower():
        return _fail("MEDIASTORE_HASH_MISMATCH", [], prepared=prepared)
    try:
        prepared_dimensions = [
            int(prepared.get("width")),
            int(prepared.get("height")),
        ]
    except (TypeError, ValueError):
        return _fail("MEDIASTORE_DIMENSION_MISMATCH", [], prepared=prepared)
    if prepared_dimensions != [int(dimensions[0]), int(dimensions[1])]:
        return _fail("MEDIASTORE_DIMENSION_MISMATCH", [], prepared=prepared)
    prepared = {
        **prepared,
        "image_prepared": True,
        "mediastore_verified": True,
        "sha256": str(bound_identity.get("sha256") or "").lower(),
        "width": int(dimensions[0]),
        "height": int(dimensions[1]),
        "shared_path": bound_canonical_path,
        "canonical_export_path": bound_canonical_path,
        "filename": expected_filename,
        "export": {
            "ok": True,
            "private_path": str(image_path),
            "shared_path": bound_canonical_path,
            "source_path": str(export_path),
            "canonical_export_path": bound_canonical_path,
            "filename": expected_filename,
            "sha256": str(bound_identity.get("sha256") or "").lower(),
            "width": int(dimensions[0]),
            "height": int(dimensions[1]),
        },
    }

    bridge = bridge or AutoXBridge(device_runner=device_runner)
    request_id = uuid.uuid4().hex
    foreground_reader = foreground_reader or mbs_attachment.get_foreground_activity
    clock = clock or time.monotonic
    sleeper = sleeper or time.sleep
    handoff_dir = (
        Path(handoff_evidence_dir) if handoff_evidence_dir is not None
        else Path("output/evidence/autox_handoff") / request_id
    )
    if preview_observation_builder is None:
        def preview_observation_builder(evidence_dir):
            return composer_gates.capture_preview_observation(
                image_path, evidence_dir=evidence_dir
            )
    sequence = ["IMAGE_PREPARED", "MEDIASTORE_VERIFIED"]
    request = build_picker_request(
        request_id,
        operation="attach_image",
        album=avi.EXPECTED_ALBUM,
        canonical_export_path=bound_canonical_path,
        expected_filename=expected_filename,
        expected_sha256=str(bound_identity.get("sha256") or "").lower(),
        expected_dimensions=[prepared.get("width"), prepared.get("height")],
        prepared_sequence=list(sequence),
        max_album_swipes=int(max_album_swipes),
        max_grid_swipes=int(max_grid_swipes),
    )
    try:
        _authorize_phase(guard, "AUTOX_LAUNCH")
        bridge.start(request)
    except AttachmentFlowError as error:
        return _fail(str(error), sequence)
    except Exception as error:
        return _fail("AUTOX_LAUNCH_FAILED", sequence, error=str(error)[:500])

    try:
        _authorize_phase(guard, "MEDIA_PROJECTION")
        # MediaProjection consent can appear a few seconds after the script
        # launch intent. Keep the approval window long enough to catch it;
        # a script that remains blocked still fails closed at step timeout.
        bridge.approve_media_projection(timeout=45.0)
    except AttachmentFlowError as error:
        _cleanup_bridge_script(bridge, request_id)
        return _fail(str(error), sequence)
    except Exception as error:
        # A missing prompt is fine (permission may already be granted), but a
        # Shizuku/hierarchy/ambiguous-button failure must never be ignored.
        _cleanup_bridge_script(bridge, request_id)
        return _fail(
            "MEDIA_PROJECTION_APPROVAL_FAILED", sequence,
            error=str(error)[:500],
        )

    album_swipes = 0
    grid_swipes = 0
    match_evidence = None
    preview_evidence = None
    selection_evidence = {}
    identity_evidence = {}
    picker_screenshot = None
    picker_screenshot_sha256 = None
    composer_screenshot = None
    composer_screenshot_sha256 = None
    last_step = 0
    deadline = time.monotonic() + float(timeout)

    try:
        while time.monotonic() < deadline:
            try:
                result = bridge.wait_for_step(
                    request_id, last_step,
                    timeout=step_timeout, poll_interval=0.1,
                )
            except AutoXBridgeError as error:
                return _fail(str(error), sequence, error=str(error)[:500])
            except Exception as error:
                return _fail("AUTOX_STEP_TIMEOUT", sequence, error=str(error)[:500])
            last_step = int(result.get("step") or last_step)
            stage = result.get("stage")
            if result.get("error_code") or stage == "FAILED":
                return _fail(
                    str(result.get("error_code") or "AUTOX_FLOW_FAILED"),
                    sequence, autox_result=result,
                )

            if stage == "AUTOX_READY":
                _write_guarded_control(
                    guard, bridge, request_id, "continue", "AUTOX_READY"
                )
                continue

            if stage == "MBS_READY":
                if not _activity_ok(
                    result.get("activity"), MBS_ROOT_ACTIVITIES
                ):
                    return _fail("MBS_NOT_LAUNCHED", sequence, autox_result=result)
                sequence.append("MBS_LAUNCHED")
                _write_guarded_control(
                    guard, bridge, request_id, "continue", "MBS_READY"
                )
                continue

            if stage == "COMPOSER_READY":
                if not _activity_ok(
                    result.get("activity"), MBS_COMPOSER_ACTIVITIES
                ):
                    return _fail("UNEXPECTED_SCREEN", sequence, autox_result=result)
                try:
                    _verified_screenshot_digest(
                        result, result.get("screenshot")
                    )
                except AttachmentFlowError as error:
                    return _fail(str(error), sequence)
                try:
                    _authorize_phase(guard, "COMPOSER_IDENTITY")
                    identity = identity_verifier(
                        screenshot=_local_device_path(result.get("screenshot")),
                        screen="composer",
                    )
                except AttachmentFlowError as error:
                    return _fail(str(error), sequence)
                except Exception as error:
                    return _fail("IDENTITY_CHECK_FAILED", sequence, error=str(error)[:500])
                if not isinstance(identity, dict) or not identity.get("verified"):
                    code = identity.get("error_code") if isinstance(identity, dict) else None
                    return _fail(code or "IDENTITY_NOT_VERIFIED", sequence, identity=identity)
                identity_evidence = dict(identity)
                _write_guarded_control(
                    guard, bridge, request_id, "continue", "COMPOSER_READY"
                )
                continue

            if stage == "PICKER_READY":
                if not _activity_ok(
                    result.get("activity"), MBS_PICKER_ACTIVITIES
                ):
                    return _fail("PICKER_NOT_OPENED", sequence, autox_result=result)
                sequence.append("PICKER_OPENED")
                try:
                    _verified_screenshot_digest(
                        result, result.get("screenshot")
                    )
                except AttachmentFlowError as error:
                    return _fail(str(error), sequence)
                # The Gallery dropdown is visible to OCR but not exposed to
                # AutoX accessibility. Python owns the OCR-derived bounds and
                # hands AutoX a bounded tap action.
                bounds = _album_dropdown_bounds(result.get("screenshot"))
                if bounds is None:
                    return _fail(
                        "ALBUM_DROPDOWN_NOT_FOUND", sequence, autox_result=result
                    )
                _write_guarded_control(
                    guard,
                    bridge,
                    request_id,
                    "tap_bounds",
                    "PICKER_READY",
                    semantic="album_dropdown",
                    bounds=bounds,
                )
                continue

            if stage == "ALBUM_DROPDOWN_READY":
                if "ALBUM_DROPDOWN_OPENED" not in sequence:
                    sequence.append("ALBUM_DROPDOWN_OPENED")
                candidates = result.get("album_candidates") or []
                target = next(
                    (item for item in candidates
                     if isinstance(item, dict) and item.get("text") == avi.EXPECTED_ALBUM),
                    None,
                )
                if target is not None:
                    _write_guarded_control(
                        guard,
                        bridge,
                        request_id,
                        "tap_text",
                        "ALBUM_DROPDOWN_READY",
                        semantic="album_select",
                        text=avi.EXPECTED_ALBUM,
                    )
                    continue
                if album_swipes >= int(max_album_swipes):
                    return _fail("ALBUM_NOT_FOUND", sequence, autox_result=result)
                album_swipes += 1
                # Keep the swipe inside the album popup (x 41..617, y 1323..1887).
                # A swipe starting below the popup dismisses it and leaves the
                # grid thumbnails masquerading as album candidates.
                _write_guarded_control(
                    guard,
                    bridge,
                    request_id,
                    "swipe_album",
                    "ALBUM_DROPDOWN_READY",
                    direction="up",
                    start=(320, 1780),
                    end=(320, 1420),
                )
                continue

            if stage == "ALBUM_SELECTED":
                if result.get("album") != avi.EXPECTED_ALBUM:
                    return _fail("WRONG_ALBUM", sequence, autox_result=result)
                sequence.append("SOCIALAI_ZERO_ALBUM_SELECTED")
                _write_guarded_control(
                    guard, bridge, request_id, "continue", "ALBUM_SELECTED"
                )
                continue

            if stage == "GRID_OBSERVATION":
                thumbnails = result.get("thumbnails") or []
                screenshot = result.get("screenshot")
                try:
                    picker_screenshot_sha256 = _verified_screenshot_digest(
                        result, screenshot
                    )
                except AttachmentFlowError as error:
                    return _fail(str(error), sequence)
                picker_screenshot = screenshot or picker_screenshot
                match_request = {
                    "request_id": request_id,
                    "source": avi.EXPECTED_ALBUM,
                    "screenshot": _local_device_path(screenshot),
                    "screenshot_sha256": picker_screenshot_sha256,
                    "captured_at": result.get("captured_at"),
                    "thumbnails": thumbnails,
                }
                match = avi.match_thumbnails(
                    match_request, image_path, private_sha256,
                )
                status = match.get("status")
                best = None
                evidence_status = None
                if status == "UNIQUE_MATCH":
                    best = match.get("best") or match.get("match") or {}
                    evidence_status = "UNIQUE_MATCH"
                elif status == "AMBIGUOUS":
                    # Repeated exports can leave byte-identical copies of the same
                    # generated image in the album. Resolve only when every
                    # high-scoring candidate is proven to be that same image and
                    # one copy is identifiable as this run's export; otherwise
                    # keep failing closed.
                    resolved = avi.resolve_duplicate_cluster(match_request, match)
                    if resolved.get("status") == "DUPLICATE_CLUSTER_RESOLVED":
                        best = resolved["best"]
                        evidence_status = "DUPLICATE_CLUSTER_RESOLVED"
                        match["duplicate_resolution"] = resolved
                    else:
                        return _fail(
                            "AMBIGUOUS_THUMBNAIL", sequence, match=match,
                            duplicate_resolution=resolved,
                        )
                if best is not None:
                    thumbnail_id = best.get("id")
                    thumbnail_bounds = best.get("bounds")
                    if not _live_thumbnail_matches(
                        thumbnails, thumbnail_id, thumbnail_bounds
                    ):
                        return _fail(
                            "LIVE_THUMBNAIL_CHANGED", sequence,
                            match=match, autox_result=result,
                        )
                    runner = match.get("runner_up") or {}
                    match_evidence = {
                        "status": evidence_status,
                        "bounds": thumbnail_bounds,
                        "score": best.get("score"),
                        "runner_up_score": runner.get("score", 0.0),
                        "thumbnail_id": thumbnail_id,
                        "candidates": match.get("candidates"),
                        "duplicate_resolution": match.get("duplicate_resolution"),
                    }
                    sequence.append("EXPECTED_IMAGE_FOUND")
                    _write_guarded_control(
                        guard,
                        bridge,
                        request_id,
                        "select_bounds",
                        "GRID_OBSERVATION",
                        semantic="image_select",
                        bounds=thumbnail_bounds,
                        thumbnail_id=thumbnail_id,
                    )
                    continue
                if status in {"STALE_SCREENSHOT", "SCREENSHOT_HASH_MISMATCH", "INVALID_THUMBNAIL_BOUNDS"}:
                    return _fail(status, sequence, match=match)
                if grid_swipes >= int(max_grid_swipes):
                    return _fail("EXPECTED_IMAGE_NOT_FOUND", sequence, match=match)
                grid_swipes += 1
                _write_guarded_control(
                    guard,
                    bridge,
                    request_id,
                    "swipe_grid",
                    "GRID_OBSERVATION",
                    direction="up",
                    start=(540, 2000),
                    end=(540, 1450),
                )
                continue

            if stage == "IMAGE_SELECTED":
                selection = result.get("selection") or {}
                # A tap dispatch is not an observed selected state.  Keep the
                # evidence explicit and wait for the confirm/composer return
                # plus the independent exact preview.
                if selection.get("tapped") is not True:
                    return _fail("EXPECTED_IMAGE_NOT_SELECTED", sequence, autox_result=result)
                selection_evidence.update(selection)
                if "EXPECTED_IMAGE_TAPPED" not in sequence:
                    sequence.append("EXPECTED_IMAGE_TAPPED")
                _write_guarded_control(
                    guard,
                    bridge,
                    request_id,
                    "confirm",
                    "IMAGE_SELECTED",
                    semantic="picker_done",
                )
                continue

            if stage == "CONFIRMED":
                confirmed_selection = result.get("selection") or {}
                selection_evidence.update(confirmed_selection)
                if (
                    confirmed_selection.get("confirmed") is not True
                    or confirmed_selection.get("returned_to_composer") is not True
                ):
                    return _fail("EXPECTED_IMAGE_NOT_SELECTED", sequence, autox_result=result)
                # The tap dispatch alone is not a selected-state claim.  The
                # Python-owned sequence marker is appended only after the
                # executor confirms the picker action and returns to the MBS
                # composer; the exact preview remains a separate later gate.
                if "EXPECTED_IMAGE_SELECTED" not in sequence:
                    sequence.append("EXPECTED_IMAGE_SELECTED")
                _write_guarded_control(
                    guard, bridge, request_id, "continue", "CONFIRMED"
                )
                continue

            if stage == "COMPOSER_PREVIEW":
                preview = result.get("preview")
                screenshot = result.get("screenshot")
                try:
                    composer_screenshot_sha256 = _verified_screenshot_digest(
                        result, screenshot
                    )
                except AttachmentFlowError as error:
                    return _fail(str(error), sequence)
                composer_screenshot = screenshot or composer_screenshot
                preview_request = {
                    "request_id": request_id,
                    "source": avi.EXPECTED_ALBUM,
                    "screenshot": _local_device_path(screenshot),
                    "screenshot_sha256": composer_screenshot_sha256,
                    "captured_at": result.get("captured_at"),
                    "preview": preview,
                }
                preview_match = avi.match_preview(
                    preview_request, image_path, private_sha256,
                )
                if preview_match.get("status") != "PREVIEW_VERIFIED":
                    return _fail("COMPOSER_PREVIEW_NOT_VERIFIED", sequence, preview_match=preview_match)
                best = preview_match.get("preview") or {}
                preview_evidence = {
                    "verified": True,
                    "score": best.get("score"),
                    "bounds": best.get("bounds"),
                    "bounds_source": "AutoX composer observation",
                }
                sequence.append("IMAGE_ATTACHMENT_VERIFIED")
                _write_guarded_control(
                    guard,
                    bridge,
                    request_id,
                    "finish",
                    "COMPOSER_PREVIEW",
                )
                continue

            if stage == "FINAL":
                signed_result = dict(result)
                final = {
                    key: value for key, value in result.items()
                    if key not in {"signature", "signature_version"}
                }
                selection_evidence.update(final.get("selection") or {})
                screenshots = dict(final.get("screenshots") or {})
                if picker_screenshot:
                    screenshots["picker"] = picker_screenshot
                if composer_screenshot:
                    screenshots["composer"] = composer_screenshot
                supplied_hashes = dict(final.get("screenshot_hashes") or {})
                retained_hashes = {
                    "picker": picker_screenshot_sha256,
                    "composer": composer_screenshot_sha256,
                }
                final_signed_digest = final.get("screenshot_sha256")
                if (
                    not isinstance(final_signed_digest, str)
                    or len(final_signed_digest) != 64
                ):
                    _stop_autox_handoff(bridge, request_id)
                    return _fail(
                        "SCREENSHOT_HASH_MISSING", sequence,
                        autox_result=signed_result,
                    )
                if (
                    composer_screenshot_sha256 is not None
                    and final_signed_digest.lower()
                    != composer_screenshot_sha256
                ):
                    _stop_autox_handoff(bridge, request_id)
                    return _fail(
                        "SCREENSHOT_HASH_MISMATCH", sequence,
                        screenshot_key="composer",
                    )
                screenshot_hashes = {}
                for key, path in screenshots.items():
                    computed = _hash_if_available(path)
                    if computed is None:
                        _stop_autox_handoff(bridge, request_id)
                        return _fail(
                            "SCREENSHOT_EVIDENCE_MISSING", sequence,
                            screenshot_key=key, screenshot=path,
                        )
                    supplied = supplied_hashes.get(key)
                    retained = retained_hashes.get(key)
                    if (
                        not isinstance(supplied, str)
                        or len(supplied) != 64
                        or supplied.lower() != computed
                    ):
                        _stop_autox_handoff(bridge, request_id)
                        return _fail(
                            "SCREENSHOT_HASH_MISMATCH", sequence,
                            screenshot_key=key, screenshot=path,
                        )
                    if (
                        retained is not None
                        and retained.lower() != computed
                    ):
                        _stop_autox_handoff(bridge, request_id)
                        return _fail(
                            "SCREENSHOT_HASH_MISMATCH", sequence,
                            screenshot_key=key, screenshot=path,
                        )
                    screenshot_hashes[key] = computed
                if not all(screenshots.get(key) for key in ("picker", "composer")):
                    _stop_autox_handoff(bridge, request_id)
                    return _fail(
                        "SCREENSHOT_EVIDENCE_MISSING", sequence,
                        autox_result=signed_result,
                    )
                if any(
                    retained_hashes.get(key) is None
                    for key in ("picker", "composer")
                ):
                    _stop_autox_handoff(bridge, request_id)
                    return _fail(
                        "SCREENSHOT_HASH_MISSING", sequence,
                        autox_result=signed_result,
                    )
                final.update({
                    "request_id": request_id,
                    "source": PICKER_SOURCE,
                    "command": PICKER_COMMAND,
                    "guard": request["guard"],
                    "canonical_export_path": request["canonical_export_path"],
                    "expected_filename": request["expected_filename"],
                    "expected_sha256": request["expected_sha256"],
                    "expected_dimensions": request["expected_dimensions"],
                    "sequence": list(sequence),
                    "album": avi.EXPECTED_ALBUM,
                    "screenshots": screenshots,
                    "screenshot_hashes": screenshot_hashes,
                    "match": match_evidence or final.get("match"),
                    "selection": {
                        "tapped": selection_evidence.get("tapped") is True,
                        "selected": selection_evidence.get("selected") is True,
                        "confirmed": selection_evidence.get("confirmed") is True,
                        "returned_to_composer": selection_evidence.get("returned_to_composer") is True,
                    },
                    "preview": preview_evidence or final.get("preview"),
                    "executor_result": signed_result,
                    "error_code": None,
                })
                validated = validate_result(
                    final,
                    request_id=request_id,
                    expected_guard=request["guard"],
                )
                if not validated["ok"]:
                    # FINAL already put the script into its handoff hold, so a
                    # failed validation must release that held executor too.
                    _stop_autox_handoff(bridge, request_id)
                    return _fail(
                        validated["status"], sequence,
                        validated=validated, autox_result=final,
                    )

                # FINAL only says the AutoX executor finished its UI work. The
                # handoff gate independently requires the resumed MBS composer in
                # the foreground and a fresh exact-image preview match. AutoX is
                # held alive by the JS script until Python releases it.
                handoff = _verify_mbs_handoff(
                    image_path=image_path,
                    foreground_reader=foreground_reader,
                    preview_observation_builder=preview_observation_builder,
                    timeout=handoff_timeout,
                    poll_interval=handoff_poll_interval,
                    clock=clock,
                    sleeper=sleeper,
                    evidence_dir=handoff_dir,
                    action_guard=guard,
                )
                if not handoff.get("verified"):
                    _stop_autox_handoff(bridge, request_id)
                    return _fail(
                        handoff.get("error_code") or "AUTOX_HANDOFF_FAILED",
                        sequence,
                        handoff=handoff,
                        validated=validated,
                        autox_result=final,
                    )

                sequence.append("MBS_HANDOFF_VERIFIED")
                if release_on_exit:
                    atexit.register(_release_autox_handoff, bridge, request_id)
                return {
                    "ok": True,
                    "allow_caption_entry": True,
                    "status": "IMAGE_ATTACHMENT_VERIFIED",
                    "error_code": None,
                    "sequence": list(sequence),
                    "request_id": request_id,
                    "prepared": prepared,
                    "visual_match": match_evidence,
                    "preview": preview_evidence,
                    "handoff": handoff,
                    "validated": validated,
                    "identity": identity_evidence,
                    "autox_result": final,
                }

            return _fail("UNKNOWN_AUTOX_STAGE", sequence, stage=stage, autox_result=result)

        return _fail("AUTOX_FLOW_TIMEOUT", sequence)
    except AttachmentFlowError as error:
        return _fail(str(error), sequence)
    finally:
        # AutoX removes the staged script immediately after reading it.  This
        # is the flow-completion fallback for launch/read failures and for
        # Android shared-storage implementations that deny JS removal.
        _cleanup_bridge_script(bridge, request_id)


__all__ = ["AttachmentFlowError", "attach_image_with_autox"]
