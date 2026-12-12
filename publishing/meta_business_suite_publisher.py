"""Automatic Meta Business Suite publishing workflow (production).

Publishes approved, fully-generated candidates into the Meta Business
Suite Android app (com.facebook.pages.app). Flow:

1. Launch the app; open the New post composer (tap "Create post" on Home
   when present) and verify the authorized Page/Instagram identity.
2. Attach the candidate's generated image first: select and verify the
   SocialAI-Zero album, match the exact image, confirm the unique picker
   Done footer, and require the composer activity to return.
3. Enter the candidate's generated caption (existing caption module).
4. Verify the caption and the attached image in the composer.
5. Tap "Next" and verify the review screen appears.
6. Confirm the post still matches the candidate.
7. Tap the final Publish control exactly once, then refresh the MBS Content
   section, match exactly one candidate card, and require independently
   observed destination identities before reconciliation.

Hard boundaries:
- Threads is never involved; the app cross-posts automatically to the
  Facebook Page and Instagram Business account.
- No Meta API calls; no candidate-record modifications; no image rewrites.
- Durable idempotency: publishing_records.json prevents duplicate submits.
- Fail-closed records: missing or corrupt records block automatic
  publishing (PUBLISHING_RECORDS_UNAVAILABLE); ambiguous final controls
  are rejected (PUBLISH_CONTROL_AMBIGUOUS) instead of tapped.
- Per-candidate publishing locks: a concurrent attempt for the same
  candidate gets PUBLISHING_IN_PROGRESS without any Android actions.
- Uncertain publish results block automatic retries
  (PUBLISH_RECONCILIATION_REQUIRED).
"""

import contextlib
import fcntl
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import stat
import time
from datetime import date, datetime, timezone
from pathlib import Path
from xml.etree import ElementTree

import automation_policy
import candidate_store
import post_detector
import logical_day
from ai.content_approval import check_content_approval
from ai.content_generator import CANDIDATE_FILE
from ai.content_writer import BASE_DIR, safe_candidate_directory_name
from android_control import _run_device_command, capture_ui_hierarchy
from publishing import dry_run_guard
from publishing import mbs_identity as identity_mod
from publishing import live_publish_limit
from publishing import publication_capability as capability_mod
from publishing import records_store
from publishing import autox_attachment_flow as autox_flow
from publishing import autox_visual_identity as avi
from publishing import live_composer_verification as composer_gates
from publishing import mbs_content_verification as content_gates
from publishing import meta_business_suite_attachment as attachment
from publishing import meta_business_suite_caption as caption_mod
from publishing import publish_reconciliation as reconciliation
from publishing.meta_business_suite_android import (
    DEFAULT_PACKAGE as META_BUSINESS_SUITE_PACKAGE,
    launch_meta_business_suite,
)
from publishing.mbs_identity import verify_publish_identity
from research.evidence_verifier import validate_evidence_for_candidate

PUBLISHING_RECORDS_FILE = BASE_DIR / "output" / "publishing" / "publishing_records.json"
PUBLISH_OPERATION = "auto_publish"
EXPECTED_PLATFORMS = ["Facebook Page", "Instagram Business"]

# Screen states.
STATE_APP_HOME = "APP_HOME"
STATE_NEW_POST_COMPOSER = "NEW_POST_COMPOSER"
STATE_CAPTION_ENTERED = "CAPTION_ENTERED"
STATE_IMAGE_PICKER = "IMAGE_PICKER"
STATE_IMAGE_ATTACHED = "IMAGE_ATTACHED"
STATE_COMPOSER_VERIFIED = "COMPOSER_VERIFIED"
STATE_NEXT_SCREEN = "NEXT_SCREEN"
STATE_FINAL_REVIEW = "FINAL_REVIEW"
STATE_PUBLISHING = "PUBLISHING"
STATE_PUBLISHED = "PUBLISHED"
STATE_FAILED = "FAILED"
STATE_UNKNOWN_SCREEN = "UNKNOWN_SCREEN"

# Publishing statuses.
STATUS_PUBLISHED = "PUBLISHED"
STATUS_UNCERTAIN = "PUBLISH_RESULT_UNCERTAIN"
STATUS_FAILED = "FAILED"
STATUS_DEFERRED = "DEFERRED"
STATUS_IN_PROGRESS = "PUBLISHING_IN_PROGRESS"

ERROR_PUBLISHING_RECORDS_UNAVAILABLE = "PUBLISHING_RECORDS_UNAVAILABLE"
ERROR_PUBLISH_CONTROL_AMBIGUOUS = "PUBLISH_CONTROL_AMBIGUOUS"
ERROR_PUBLISH_RECONCILIATION_REQUIRED = "PUBLISH_RECONCILIATION_REQUIRED"
ERROR_PUBLISHING_IN_PROGRESS = "PUBLISHING_IN_PROGRESS"
ERROR_PUBLISH_LOCK_UNAVAILABLE = "PUBLISH_LOCK_UNAVAILABLE"
ERROR_POST_VERIFICATION_INCOMPLETE = "POST_VERIFICATION_INCOMPLETE"
ERROR_POST_VERIFICATION_CONTRADICTED = "POST_VERIFICATION_CONTRADICTED"
ERROR_RECONCILIATION_WRITE_FAILED = "RECONCILIATION_WRITE_FAILED"
ERROR_CONTENT_STATUS_UNCERTAIN = "CONTENT_STATUS_UNCERTAIN"
ERROR_CONTENT_CARD_NOT_VISIBLE = "CONTENT_CARD_NOT_VISIBLE"
ERROR_CONTENT_STATUS_SCHEDULED = "CONTENT_STATUS_SCHEDULED"
ERROR_CONTENT_STATUS_DRAFT = "CONTENT_STATUS_DRAFT"
ERROR_CONTENT_STATUS_FAILED = "CONTENT_STATUS_FAILED"
ERROR_CONTENT_DESTINATIONS_UNCONFIRMED = "CONTENT_DESTINATIONS_UNCONFIRMED"
ERROR_ACTION_SCOPED_TAP_UNAVAILABLE = "ACTION_SCOPED_TAP_UNAVAILABLE"
ERROR_PUBLISH_CONTROL_LABEL_INVALID = "PUBLISH_CONTROL_LABEL_INVALID"
ERROR_PUBLICATION_CAPABILITY_REQUIRED = (
    capability_mod.ERROR_CAPABILITY_REQUIRED
)
ERROR_PUBLICATION_CAPABILITY_INVALID = capability_mod.ERROR_CAPABILITY_INVALID
ERROR_PUBLICATION_CAPABILITY_EXPIRED = capability_mod.ERROR_CAPABILITY_EXPIRED
ERROR_PUBLICATION_CAPABILITY_REPLAYED = capability_mod.ERROR_CAPABILITY_REPLAYED
ERROR_PUBLICATION_CAPABILITY_MISMATCH = capability_mod.ERROR_CAPABILITY_MISMATCH
ERROR_PUBLICATION_CAPABILITY_UNAVAILABLE = (
    capability_mod.ERROR_CAPABILITY_UNAVAILABLE
)


def _bounded_float_env(name, default, minimum, maximum, environ=None):
    """Read one bounded float from the environment, failing safe."""
    environ = os.environ if environ is None else environ
    try:
        value = float(environ.get(name, default))
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value):
        return default
    return min(max(value, minimum), maximum)


def content_status_timing(environ=None):
    """Bounded, configurable refresh window for the Content-section check."""
    return (
        _bounded_float_env(
            "MBS_CONTENT_STATUS_TIMEOUT_SECONDS", 12.0, 1.0, 60.0, environ
        ),
        _bounded_float_env(
            "MBS_CONTENT_STATUS_INTERVAL_SECONDS", 2.0, 0.25, 10.0, environ
        ),
    )


CONTENT_STATUS_TIMEOUT_SECONDS, CONTENT_STATUS_INTERVAL_SECONDS = (
    content_status_timing()
)

_log = logging.getLogger(__name__)


class PublishingInProgress(RuntimeError):
    """Another process holds the publishing lock for this candidate."""


class PublishingRecordsUnavailable(RuntimeError):
    """The durable publishing records are missing, unreadable, or corrupt."""

APP_HOME_MARKERS = [
    "create post", "create a post", "reel", "story", "advertise", "inbox",
    "randomly wired",
]
COMPOSER_MARKERS = ["write something", "write", "photo/video"]
FINAL_REVIEW_MARKERS = ["publish", "share", "schedule", "preview", "review"]
PUBLISHED_MARKERS = [
    "published", "success", "your post", "post is now live", "live now",
]
NEXT_BUTTON_MARKERS = ["next"]
# Final-review action labels are exact.  Substring matching was unsafe because
# words such as "publisher" or "publishing" could be mistaken for the final
# irreversible control.
PUBLISH_CONTROL_MARKERS = ["publish", "post", "share"]
CREATE_POST_MARKERS = ["create post"]

REQUIRED_RESEARCH_STATUSES = {"COMPLETED", "COMPLETED_PENDING_VERIFICATION"}

def _contains(words, markers):
    for word in words:
        text = str(word.get("text", "")).lower()
        if any(marker in text for marker in markers):
            return True
    return False


REVIEW_ACTIVITY = "BizComposerSettingActivity"


def identify_screen(words, activity=None):
    """Identify the current composer screen from OCR words.

    ``activity`` is an optional structural signal from the foreground window.
    MBS shows "write"/"Share" hints on both the composer and the final review
    screen, so OCR alone can misclassify either one. When supplied, a known
    review or composer activity is decisive (unless the app reports a
    published confirmation). Callers that do not supply it keep the original
    OCR-only behavior.
    """
    if activity:
        activity = str(activity)
        if REVIEW_ACTIVITY in activity and not _contains(
            words, PUBLISHED_MARKERS
        ):
            return STATE_FINAL_REVIEW
        if attachment.COMPOSER_ACTIVITY in activity:
            return STATE_NEW_POST_COMPOSER
    if _contains(words, COMPOSER_MARKERS):
        return STATE_NEW_POST_COMPOSER
    if _contains(words, APP_HOME_MARKERS):
        return STATE_APP_HOME
    if _contains(words, FINAL_REVIEW_MARKERS):
        return STATE_FINAL_REVIEW
    if _contains(words, PUBLISHED_MARKERS):
        return STATE_PUBLISHED
    # OCR may miss the composer placeholder. Fall back to the hierarchy,
    # which still exposes the screen's text nodes.  Every node is inspected
    # on its own: unrelated nodes are never concatenated, so a marker can
    # never be assembled across two unrelated fields.
    try:
        from android_control import capture_ui_hierarchy
        from post_detector import _parse_hierarchy_nodes

        xml = capture_ui_hierarchy()
        node_texts = [
            str(node.get("text") or "").strip().lower()
            for node in _parse_hierarchy_nodes(xml)
        ]
    except Exception:
        node_texts = []
    node_texts = [text for text in node_texts if text]
    if node_texts:
        if any(
            any(marker in text for marker in ("write something", "new post", "photo/video"))
            for text in node_texts
        ):
            return STATE_NEW_POST_COMPOSER
        if any(
            any(marker in text for marker in ("published", "your post is live"))
            for text in node_texts
        ):
            return STATE_PUBLISHED
        if any(
            any(marker in text for marker in ("publish", "share", "schedule", "preview"))
            for text in node_texts
        ):
            return STATE_FINAL_REVIEW
    return STATE_UNKNOWN_SCREEN


def _find_control(words, markers, confidence_min=60):
    matches = []
    for word in words:
        text = str(word.get("text", "")).lower()
        if not text:
            continue
        confidence = word.get("confidence") or 0.0
        if confidence < confidence_min:
            continue
        for marker in markers:
            if marker in text:
                control = dict(word)
                control["center_x"] = (
                    (word.get("left") or 0) + (word.get("width") or 0) / 2
                )
                control["center_y"] = (
                    (word.get("top") or 0) + (word.get("height") or 0) / 2
                )
                matches.append(control)
                break
    return matches


def identify_create_post_control(words):
    """Identify the Home screen's exact create-post control (if present)."""
    controls = [
        control for control in _find_control(words, CREATE_POST_MARKERS)
        if " ".join(str(control.get("text") or "").split()).casefold()
        == "create post"
    ]
    return controls[0] if len(controls) == 1 else None


def identify_next_button(words):
    """Identify the composer's Next control from OCR words (exact label).

    OCR carries no enabled/clickable evidence: the accessibility
    hierarchy (see detect_next_button) is the authority on whether the
    Next control is actually tappable.
    """
    for control in _find_control(words, NEXT_BUTTON_MARKERS):
        if str(control.get("text", "")).strip().lower() == "next":
            return control
    return None


NEXT_FOUND_ENABLED = "NEXT_FOUND_ENABLED"
NEXT_FOUND_DISABLED = "NEXT_FOUND_DISABLED"
NEXT_NOT_FOUND = "NEXT_NOT_FOUND"
NEXT_AMBIGUOUS = "NEXT_AMBIGUOUS"
NEXT_HIERARCHY_UNAVAILABLE = "NEXT_HIERARCHY_UNAVAILABLE"
NEXT_BUTTON_DISABLED = "NEXT_BUTTON_DISABLED"
NEXT_BUTTON_AMBIGUOUS = "NEXT_BUTTON_AMBIGUOUS"

NEXT_COORDINATE_MATCH_TOLERANCE = 15.0
NEXT_HIERARCHY_BOUNDS_RE = re.compile(
    r"^\[\s*(-?\d+)\s*,\s*(-?\d+)\s*\]\s*\[\s*(-?\d+)\s*,\s*(-?\d+)\s*\]$"
)


def _parse_bounds(bounds):
    """Parse Android hierarchy bounds ("[left,top][right,bottom]")."""
    if not isinstance(bounds, str):
        return None
    match = NEXT_HIERARCHY_BOUNDS_RE.fullmatch(bounds.strip())
    if not match:
        return None
    left, top, right, bottom = (int(value) for value in match.groups())
    if right <= left or bottom <= top:
        return None
    return {"left": left, "top": top, "right": right, "bottom": bottom}


def _attr_bool(node, name, default=False):
    value = node.attrib.get(name)
    if value is None:
        return default
    return str(value).strip().lower() in ("true", "1", "yes")


def _parse_hierarchy_tree(hierarchy_xml):
    """Parse UI-hierarchy XML into ``(root, nodes, parents)``."""
    if not isinstance(hierarchy_xml, str) or not hierarchy_xml.strip():
        raise ValueError("Empty Android UI hierarchy XML.")
    root = ElementTree.fromstring(hierarchy_xml.encode("utf-8"))
    if root.tag != "hierarchy":
        raise ValueError(f"Unexpected hierarchy root element: {root.tag!r}")
    nodes = list(root.iter())
    parents = {
        child: parent
        for parent in nodes
        for child in list(parent)
    }
    return root, nodes, parents


def _parse_hierarchy_nodes(hierarchy_xml):
    """Parse UI-hierarchy XML into a list of ElementTree nodes."""
    return _parse_hierarchy_tree(hierarchy_xml)[1]


def _nearest_clickable_ancestor(node, parents):
    """Walk up the hierarchy to the closest clickable ancestor."""
    parent = parents.get(node)
    while parent is not None:
        if _attr_bool(parent, "clickable"):
            return parent
        parent = parents.get(parent)
    return None


def _bounds_contain(outer, inner):
    """Return True when ``outer`` bounds fully contain ``inner`` bounds."""
    return (
        outer["left"] <= inner["left"]
        and outer["top"] <= inner["top"]
        and outer["right"] >= inner["right"]
        and outer["bottom"] >= inner["bottom"]
    )


def _next_label(node):
    """Return the node's normalized label when it is exactly "next"."""
    for key in ("text", "content-desc"):
        value = str(node.attrib.get(key) or "").strip().lower()
        if value == "next":
            return value
    return None


def _is_button_like(node):
    """Return True for classes that are clickable-capable controls."""
    class_name = str(node.attrib.get("class") or "").lower()
    if "button" in class_name:
        return True
    resource_id = str(node.attrib.get("resource-id") or "").lower()
    return "button" in resource_id


def _next_control_from_node(node, bounds):
    """Build a conservative Next control dict from a hierarchy node."""
    return {
        "text": str(node.attrib.get("text") or ""),
        "resource_id": str(node.attrib.get("resource-id") or ""),
        "class": str(node.attrib.get("class") or ""),
        "content_desc": str(node.attrib.get("content-desc") or ""),
        "package": str(node.attrib.get("package") or ""),
        "bounds": str(node.attrib.get("bounds") or ""),
        "left": bounds["left"],
        "top": bounds["top"],
        "right": bounds["right"],
        "bottom": bounds["bottom"],
        "width": bounds["right"] - bounds["left"],
        "height": bounds["bottom"] - bounds["top"],
        "center_x": (bounds["left"] + bounds["right"]) / 2,
        "center_y": (bounds["top"] + bounds["bottom"]) / 2,
        "enabled": _attr_bool(node, "enabled"),
        "clickable": _attr_bool(node, "clickable"),
        "source": "hierarchy",
    }


def _controls_match(ocr_control, hierarchy_control):
    """Return True when OCR and hierarchy agree on the Next center."""
    if not isinstance(ocr_control, dict):
        return False
    try:
        return (
            abs(float(ocr_control.get("center_x") or 0)
                - float(hierarchy_control.get("center_x") or 0))
            <= NEXT_COORDINATE_MATCH_TOLERANCE
            and abs(float(ocr_control.get("center_y") or 0)
                    - float(hierarchy_control.get("center_y") or 0))
            <= NEXT_COORDINATE_MATCH_TOLERANCE
        )
    except (TypeError, ValueError):
        return False


def _next_result(status, error_code, control, *, ocr_detected=False,
                 source=None, candidate_count=0):
    return {
        "status": status,
        "error_code": error_code,
        "control": control,
        "source": source,
        "ocr_detected": ocr_detected,
        "candidate_count": candidate_count,
    }


def detect_next_button(words=None, hierarchy_xml=None):
    """Conservative Next detection: OCR first, hierarchy fallback.

    Returns a dict with keys:
    - status: NEXT_FOUND_ENABLED | NEXT_FOUND_DISABLED | NEXT_NOT_FOUND |
      NEXT_AMBIGUOUS | NEXT_HIERARCHY_UNAVAILABLE
    - error_code: matching error code, or None when enabled.
    - control: the hierarchy-derived Next control when found.
    - source: "ocr+hierarchy" when OCR and hierarchy agree, else
      "hierarchy" (or None when disabled/ambiguous/not found).
    - ocr_detected: whether OCR identified an exact "next" label.
    - candidate_count: number of ambiguous candidates (0 otherwise).

    Conservative rules:
    - OCR alone is never accepted as "enabled": when the hierarchy
      confirms a clickable Next, the control is enabled; when the
      hierarchy reports a disabled or non-clickable Next, tapping is
      refused.
    - Only exact label matches ("next") are accepted, never substrings.
    - Foreign-package nodes are ignored; ambiguous or malformed evidence
      fails closed (NEXT_AMBIGUOUS / NEXT_HIERARCHY_UNAVAILABLE).
    - Hierarchy capture or parse failures fail closed:
      NEXT_HIERARCHY_UNAVAILABLE.
    """
    ocr_control = identify_next_button(words) if words else None
    if hierarchy_xml is None:
        try:
            hierarchy_xml = capture_ui_hierarchy()
        except Exception as error:
            _log.warning("Next hierarchy capture failed: %s", error)
            return _next_result(
                NEXT_HIERARCHY_UNAVAILABLE,
                "NEXT_HIERARCHY_UNAVAILABLE",
                None,
                ocr_detected=ocr_control is not None,
            )
    try:
        _root, nodes, parents = _parse_hierarchy_tree(hierarchy_xml)
    except Exception as error:
        _log.warning("Next hierarchy parse failed: %s", error)
        return _next_result(
            NEXT_HIERARCHY_UNAVAILABLE,
            "NEXT_HIERARCHY_UNAVAILABLE",
            None,
            ocr_detected=ocr_control is not None,
        )

    candidates = []
    disabled_candidates = []
    malformed = False
    resolved_ancestors = set()
    for node in nodes:
        if _next_label(node) is None:
            continue
        bounds = _parse_bounds(node.attrib.get("bounds"))
        if bounds is None:
            # A labeled Next node with unusable bounds is malformed
            # evidence: fail closed rather than guess.
            malformed = True
            continue
        package = str(node.attrib.get("package") or "")
        if package and package != META_BUSINESS_SUITE_PACKAGE:
            continue

        control_node, control_bounds = node, bounds
        if not _attr_bool(node, "clickable") and not _is_button_like(node):
            # MBS renders "Next" as a non-clickable label inside a
            # clickable Button. Resolve only the closest clickable
            # ancestor that actually contains the label; a bare label
            # with no such ancestor stays non-actionable.
            ancestor = _nearest_clickable_ancestor(node, parents)
            if ancestor is None:
                continue
            ancestor_package = str(ancestor.attrib.get("package") or "")
            if (
                ancestor_package
                and ancestor_package != META_BUSINESS_SUITE_PACKAGE
            ):
                continue
            ancestor_bounds = _parse_bounds(ancestor.attrib.get("bounds"))
            if ancestor_bounds is None:
                malformed = True
                continue
            if not _bounds_contain(ancestor_bounds, bounds):
                malformed = True
                continue
            if id(ancestor) in resolved_ancestors:
                continue
            resolved_ancestors.add(id(ancestor))
            control_node, control_bounds = ancestor, ancestor_bounds

        control = _next_control_from_node(control_node, control_bounds)
        clickable = _attr_bool(control_node, "clickable")
        enabled = _attr_bool(control_node, "enabled", default=True)
        if clickable and enabled:
            candidates.append(control)
        elif clickable or _is_button_like(control_node):
            disabled_candidates.append(control)

    if len(candidates) > 1 or (
        not candidates and len(disabled_candidates) > 1
    ):
        return _next_result(
            NEXT_AMBIGUOUS,
            "NEXT_BUTTON_AMBIGUOUS",
            None,
            ocr_detected=ocr_control is not None,
            candidate_count=max(len(candidates), len(disabled_candidates)),
        )
    if candidates:
        control = candidates[0]
        source = (
            "ocr+hierarchy"
            if _controls_match(ocr_control, control)
            else "hierarchy"
        )
        return _next_result(
            NEXT_FOUND_ENABLED,
            None,
            control,
            ocr_detected=ocr_control is not None,
            source=source,
        )
    if disabled_candidates:
        return _next_result(
            NEXT_FOUND_DISABLED,
            "NEXT_BUTTON_DISABLED",
            disabled_candidates[0],
            ocr_detected=ocr_control is not None,
            source="hierarchy",
        )
    if malformed:
        return _next_result(
            NEXT_HIERARCHY_UNAVAILABLE,
            "NEXT_HIERARCHY_UNAVAILABLE",
            None,
            ocr_detected=ocr_control is not None,
        )
    return _next_result(
        NEXT_NOT_FOUND,
        "NEXT_BUTTON_NOT_FOUND",
        None,
        ocr_detected=ocr_control is not None,
        source="hierarchy",
    )


PUBLISH_CONTROL_MAX_WORDS = 3
PUBLISH_CONTROL_MAX_WORD_LEN = 12
NON_ACTION_CONTROL_LABELS = {"review", "preview", "schedule"}


def _is_plausible_publish_control(control):
    """Return True only when the OCR word could be a final publish button.

    Conservative rules: short single-action labels only, never navigation
    labels, and anything longer than a button label is rejected.
    """
    text = str(control.get("text", "")).strip()
    tokens = [
        part.strip(".,;:!\"'()[]{}") for part in text.lower().split()
    ]
    tokens = [token for token in tokens if token]
    if not tokens or len(tokens) > PUBLISH_CONTROL_MAX_WORDS:
        return False
    if any(len(token) > PUBLISH_CONTROL_MAX_WORD_LEN for token in tokens):
        return False
    if any(token in NON_ACTION_CONTROL_LABELS for token in tokens):
        return False
    return True


def _center_in_region(control, region, tolerance=20.0):
    """Return True when an OCR control center lies in a hierarchy region."""
    if not isinstance(region, dict) or not all(
        key in region for key in ("left", "top", "right", "bottom")
    ):
        return True
    try:
        x = float(control.get("center_x") or 0)
        y = float(control.get("center_y") or 0)
        left = float(region["left"]) - tolerance
        top = float(region["top"]) - tolerance
        right = float(region["right"]) + tolerance
        bottom = float(region["bottom"]) + tolerance
    except (TypeError, ValueError):
        return False
    return left <= x <= right and top <= y <= bottom


def find_publish_control_candidates(words, caption=None, activity=None,
                                    region=None):
    """Return plausible final publish controls on the final review screen.

    Conservative detection: the independently identified final review
    screen must be confirmed first; matches that are part of the caption
    content, clearly navigation labels, unrelated controls, or anything
    that does not look like a final publish button are rejected. When
    ``region`` is supplied by the hierarchy authority, only OCR centers
    within that exact control area are accepted. Callers treat multiple
    candidates as ambiguity and must not tap.
    """
    if identify_screen(words, activity=activity) != STATE_FINAL_REVIEW:
        return []
    caption_text = ""
    if isinstance(caption, str) and caption.strip():
        caption_text = re.sub(r"[^a-z0-9]+", " ", caption.lower())
    candidates = []
    for control in _find_control(words, PUBLISH_CONTROL_MARKERS):
        # Final action labels are exact.  Do not accept a word merely because
        # it contains "publish" (for example "publisher" or "publishing").
        label = " ".join(
            str(control.get("text", "")).strip().lower().split()
        )
        if label not in PUBLISH_CONTROL_MARKERS:
            continue
        if not _is_plausible_publish_control(control):
            continue
        text = label
        if caption_text and text and text in caption_text:
            # Detected text is part of the caption content.
            continue
        if not _center_in_region(control, region):
            # Review screens also contain "Customize Facebook post" and
            # caption words. OCR is corroboration only, so it must agree
            # spatially with the unique hierarchy control.
            continue
        candidates.append(control)
    return candidates


def identify_publish_control(words, activity=None):
    """Return the unique plausible final publish control, or None.

    Returns None when the final review screen is not identified, when no
    plausible control exists, or when multiple plausible controls exist
    (ambiguity — inspect with find_publish_control_candidates).
    """
    candidates = find_publish_control_candidates(words, activity=activity)
    return candidates[0] if len(candidates) == 1 else None


# Exact, short action labels only. Navigation labels (review/preview/
# schedule) and caption text are never considered publish controls.
_PUBLISH_ACTION_LABELS = {"publish", "post", "share"}


def _publish_result(verified, error_code, control=None, **evidence):
    return {
        "verified": verified,
        "error_code": error_code,
        "control": control,
        "evidence": evidence,
    }


def _clickable_ancestor_for_label(nodes, label_index, bounds, package):
    """Find the nearest clickable MBS ancestor that contains a label node.

    MBS renders the final "Publish" label as a non-clickable child of a
    clickable Button. Hierarchy order is pre-order, so an ancestor appears
    before its label; among containing, clickable, enabled ancestors the
    smallest area is the nearest one. Returns None when no such ancestor
    exists, so the caller fails closed.
    """
    label_area = ((bounds["right"] - bounds["left"])
                  * (bounds["bottom"] - bounds["top"]))
    best = None
    best_area = None
    for ancestor in nodes[:label_index]:
        attrib = ancestor.attrib
        if str(attrib.get("package") or "") != package:
            continue
        class_name = str(attrib.get("class") or "").lower()
        resource_id = str(attrib.get("resource-id") or "").lower()
        if "dialog" in class_name or "dialog" in resource_id:
            continue
        if not (
            _attr_bool(ancestor, "enabled")
            and _attr_bool(ancestor, "clickable")
        ):
            continue
        outer = _parse_bounds(attrib.get("bounds"))
        if outer is None or not (
            outer["left"] <= bounds["left"]
            and outer["top"] <= bounds["top"]
            and outer["right"] >= bounds["right"]
            and outer["bottom"] >= bounds["bottom"]
        ):
            continue
        area = ((outer["right"] - outer["left"])
                * (outer["bottom"] - outer["top"]))
        if area <= label_area:
            continue
        if best_area is None or area < best_area:
            best, best_area = ancestor, area
    return best


def verify_publish_control(words, hierarchy_xml, caption=None,
                           expected_package=META_BUSINESS_SUITE_PACKAGE,
                           activity=None):
    """Multi-source verification of the final Publish control (Phase 2C).

    UI hierarchy is authoritative for identity, bounds, enabled and
    clickable state; OCR is corroborating evidence only. Any ambiguity,
    missing/malformed attribute, foreign package, dialog, or disagreement
    fails closed. Returns a dict with ``verified``, ``error_code``,
    ``control`` and ``evidence``.
    """
    if identify_screen(words, activity=activity) != STATE_FINAL_REVIEW:
        return _publish_result(False, "UNEXPECTED_SCREEN")
    try:
        nodes = _parse_hierarchy_nodes(hierarchy_xml)
    except (ValueError, ElementTree.ParseError, TypeError):
        return _publish_result(False, "PUBLISH_HIERARCHY_UNAVAILABLE")

    caption_text = ""
    if isinstance(caption, str) and caption.strip():
        caption_text = re.sub(r"[^a-z0-9]+", " ", caption.lower())

    controls = []
    foreign = 0
    disabled = 0
    not_clickable = 0
    malformed = 0
    for node_index, node in enumerate(nodes):
        class_name = str(node.attrib.get("class") or "").lower()
        resource_id = str(node.attrib.get("resource-id") or "").lower()
        if "dialog" in class_name or "dialog" in resource_id:
            return _publish_result(False, "UNEXPECTED_DIALOG")
        label = ""
        for key in ("text", "content-desc"):
            value = str(node.attrib.get(key) or "").strip().lower()
            if value in _PUBLISH_ACTION_LABELS:
                label = value
                break
        if not label:
            continue
        if caption_text and label in caption_text:
            continue
        package = str(node.attrib.get("package") or "")
        if package != expected_package:
            foreign += 1
            continue
        bounds = _parse_bounds(node.attrib.get("bounds"))
        if bounds is None:
            malformed += 1
            continue
        if not _attr_bool(node, "enabled"):
            disabled += 1
            continue
        control_node = node
        if not _attr_bool(node, "clickable"):
            # MBS may render the action label as a non-clickable child of a
            # clickable Button. Resolve the nearest containing ancestor and
            # require it to be enabled, clickable and in the same package.
            ancestor = _clickable_ancestor_for_label(
                nodes, node_index, bounds, expected_package
            )
            if ancestor is None:
                not_clickable += 1
                continue
            control_node = ancestor
            bounds = _parse_bounds(ancestor.attrib.get("bounds"))
            if bounds is None:
                malformed += 1
                continue
        control = _next_control_from_node(control_node, bounds)
        control["source"] = "hierarchy"
        if control_node is not node:
            control["label_node"] = {
                "text": str(node.attrib.get("text") or ""),
                "content_desc": str(node.attrib.get("content-desc") or ""),
                "class": str(node.attrib.get("class") or ""),
                "bounds": str(node.attrib.get("bounds") or ""),
            }
        controls.append(control)

    evidence = {
        "hierarchy_controls": len(controls),
        "foreign_controls": foreign,
        "disabled_controls": disabled,
        "non_clickable_controls": not_clickable,
        "malformed_nodes": malformed,
    }
    if foreign:
        return _publish_result(False, "PUBLISH_CONTROL_FOREIGN_PACKAGE",
                               **evidence)
    if disabled:
        return _publish_result(False, "PUBLISH_CONTROL_DISABLED", **evidence)
    if not_clickable:
        return _publish_result(
            False, "PUBLISH_CONTROL_NOT_CLICKABLE", **evidence
        )
    if len(controls) != 1:
        error = (
            "PUBLISH_CONTROL_AMBIGUOUS" if len(controls) > 1
            else "PUBLISH_CONTROL_NOT_FOUND"
        )
        return _publish_result(False, error, **evidence)

    ocr_all = find_publish_control_candidates(
        words, caption=caption, activity=activity
    )
    ocr_candidates = [
        candidate for candidate in ocr_all
        if _center_in_region(candidate, controls[0])
    ]
    evidence["ocr_candidates_total"] = len(ocr_all)
    evidence["ocr_candidates"] = len(ocr_candidates)
    if ocr_all and not ocr_candidates:
        return _publish_result(
            False, "PUBLISH_OCR_HIERARCHY_DISAGREEMENT", **evidence
        )
    if len(ocr_candidates) != 1:
        error = (
            "PUBLISH_CONTROL_AMBIGUOUS" if len(ocr_candidates) > 1
            else "PUBLISH_CONTROL_NOT_FOUND"
        )
        return _publish_result(False, error, **evidence)
    if not _controls_match(ocr_candidates[0], controls[0]):
        return _publish_result(
            False, "PUBLISH_OCR_HIERARCHY_DISAGREEMENT", **evidence
        )
    evidence["source"] = "hierarchy+ocr"
    return _publish_result(True, None, controls[0], **evidence)


def verify_review_identity(words, hierarchy_xml, baseline, activity):
    """Verify identity on MBS's final review screen.

    MBS renders only the authorized Page name on the review screen; the
    Instagram handle was verified on the composer immediately before Next.
    The full verifier is tried first. When the app omits the combined
    destination header, a strictly bounded path is accepted: the foreground
    review activity, exactly one authorized Page-name hierarchy node, the
    already-verified composer fingerprint, and no conflicting OCR identity.
    Any other result fails closed.
    """
    def result(verified, mode, error_code=None, fingerprint=None, evidence=None):
        return {
            "verified": verified,
            "mode": mode,
            "error_code": error_code,
            "fingerprint": fingerprint,
            "evidence": evidence or {},
        }

    full = verify_publish_identity(
        words, hierarchy_xml=hierarchy_xml, screen="review", baseline=baseline
    )
    if full.get("verified"):
        return result(
            True, "full", fingerprint=full.get("fingerprint"),
            evidence=full.get("evidence"),
        )
    if full.get("error_code") != identity_mod.ERROR_ACCOUNT_NOT_VERIFIED:
        return result(
            False, "full", error_code=full.get("error_code"),
            fingerprint=full.get("fingerprint"), evidence=full.get("evidence"),
        )

    evidence = {"full_verifier_error": full.get("error_code")}
    if not activity or REVIEW_ACTIVITY not in str(activity):
        return result(False, "review_page", "REVIEW_ACTIVITY_NOT_VISIBLE",
                      full.get("fingerprint"), evidence)
    expected = identity_mod.EXPECTED_IDENTITY
    authorized_fingerprint = identity_mod._fingerprint(expected)
    if baseline != authorized_fingerprint:
        return result(False, "review_page", "IDENTITY_CHANGED",
                      full.get("fingerprint"), evidence)
    root, nodes = identity_mod._parse_hierarchy(hierarchy_xml)
    if root is None or not nodes:
        return result(False, "review_page", "HIERARCHY_UNREADABLE",
                      full.get("fingerprint"), evidence)
    if identity_mod._foreign_package(root, nodes, expected["package"]):
        return result(False, "review_page", "FOREIGN_PACKAGE",
                      full.get("fingerprint"), evidence)
    page_norm = identity_mod._norm(expected["page"])
    page_nodes = [
        node for node in nodes
        if page_norm in (
            identity_mod._norm(node.get("text")),
            identity_mod._norm(node.get("desc")),
        )
    ]
    if len(page_nodes) != 1:
        return result(False, "review_page", "PAGE_NOT_SELECTED",
                      full.get("fingerprint"), evidence)
    review_context = any(
        any(
            marker in identity_mod._node_context(node)
            for marker in identity_mod.REVIEW_CONTEXT
        )
        for node in nodes
    )
    if not review_context:
        return result(False, "review_page", "REVIEW_IDENTITY_NOT_VISIBLE",
                      full.get("fingerprint"), evidence)
    if identity_mod._ocr_conflict(words, expected):
        return result(False, "review_page", "OCR_CONFLICT",
                      full.get("fingerprint"), evidence)
    evidence.update({
        "page_node": identity_mod._node_summary(page_nodes[0]),
        "activity": str(activity),
        "package": expected["package"],
    })
    return result(True, "review_page", fingerprint=baseline, evidence=evidence)


def _wait_for_composer(max_seconds=10):
    """Wait for the app to show OCR-able screen words (loading delays)."""
    deadline = time.monotonic() + max_seconds
    while True:
        words = attachment.get_ocr_words(attachment.capture_screenshot())
        if words:
            return words
        if time.monotonic() >= deadline:
            return None
        time.sleep(1)


def _composer_edit_active_with_retry(max_attempts=3, delay_seconds=0.5):
    """Re-sample the structural composer gate across brief focus transitions.

    Picker handoff and keyboard dismissal can make a single foreground-activity
    read transiently miss the verified composer. Re-sample a bounded number of
    times; a persistent miss still fails closed before any Next/Publish tap.
    """
    for attempt in range(max_attempts):
        if attachment.is_composer_edit_active():
            return True
        if attempt + 1 < max_attempts:
            time.sleep(delay_seconds)
    return False


def load_candidate_records():
    """Return candidate records from one locked, fail-closed store read.

    A missing store is an empty store.  An existing corrupt, non-list, or
    malformed store raises :class:`candidate_store.CandidateStoreError` so a
    legacy caller cannot silently treat damaged evidence as no candidates.
    """
    try:
        records, _digest = candidate_store.load_candidates_snapshot(CANDIDATE_FILE)
    except FileNotFoundError:
        return []
    return records


def check_eligibility(candidate, require_verification=None):
    """Check production-publishing eligibility gates (read-only).

    Returns {"eligible": bool, "error_code": str | None, "candidate_id": ...}
    plus caption/image details when eligible. Never modifies candidate
    records, review statuses, or research fields.
    """
    candidate_id = (
        candidate.get("candidate_id") if isinstance(candidate, dict) else None
    )
    result = {
        "eligible": False,
        "error_code": None,
        "candidate_id": candidate_id,
    }

    if not isinstance(candidate, dict) or not safe_candidate_directory_name(
        candidate_id
    ):
        result["error_code"] = "INVALID_CANDIDATE"
        return result

    # Full-post capture integrity (Phase 7): a candidate carrying capture
    # evidence must have a verified/complete capture before publishing.
    # Fields absent on legacy records remain governed by the extraction and
    # completeness gates below.
    capture_status = candidate.get("capture_status")
    stitch_status = candidate.get("stitch_status")
    if stitch_status != "STITCH_VERIFIED":
        result["error_code"] = "CANDIDATE_STITCH_UNVERIFIED"
        return result
    if not post_detector.capture_is_verified(candidate):
        result["error_code"] = "CANDIDATE_CAPTURE_INCOMPLETE"
        return result

    # Media association is independent of text-capture proof. A candidate
    # carrying image evidence must prove every record before any generated
    # image can reach MBS attachment or publishing preflight.
    try:
        from image_evidence import image_evidence_gate

        media_ok, media_reasons = image_evidence_gate(candidate)
    except Exception as error:
        media_ok, media_reasons = False, [str(error)[:300]]
    if not media_ok:
        result["error_code"] = "UNVERIFIED_IMAGE_EVIDENCE"
        result["reasons"] = media_reasons
        return result

    approval = check_content_approval(
        candidate, require_verification=require_verification
    )
    if not approval["approved"]:
        result["error_code"] = "CANDIDATE_REJECTED"
        result["approval"] = approval
        return result

    # Independent, executable evidence gate at the publishing boundary.
    # This re-checks freshness, independence, report integrity and candidate
    # binding; it does not trust the approval layer's verdict display.
    try:
        evidence_gate = validate_evidence_for_candidate(candidate)
    except Exception as error:
        # A verifier failure is a pre-publish refusal, never an uncertain
        # post-tap outcome that could be misattributed after reservation.
        result["error_code"] = "EVIDENCE_GATE_ERROR"
        result["error"] = str(error)[:500]
        return result
    if not evidence_gate["ok"]:
        result["error_code"] = "CANDIDATE_REJECTED"
        result["approval"] = approval
        result["evidence_error_code"] = evidence_gate["error_code"]
        result["evidence_reasons"] = evidence_gate["reasons"]
        return result

    if candidate.get("research_status") not in REQUIRED_RESEARCH_STATUSES:
        result["error_code"] = "CANDIDATE_RESEARCH_INCOMPLETE"
        return result

    evidence_status = candidate.get("evidence_verification_status")
    if evidence_status and evidence_status != "COMPLETED":
        result["error_code"] = "CANDIDATE_EVIDENCE_INCOMPLETE"
        return result

    if candidate.get("content_generation_status") != "COMPLETED":
        result["error_code"] = "CANDIDATE_CONTENT_NOT_COMPLETE"
        return result

    caption_result = caption_mod.select_caption(candidate)
    if not caption_result["success"]:
        result["error_code"] = caption_result["error_code"]
        result["caption_result"] = caption_result
        return result

    try:
        image_path = attachment.validate_candidate_image(candidate)
    except ValueError as error:
        result["error_code"] = error.args[0]
        return result

    content_fingerprint = _content_fingerprint(
        caption_result["caption"], image_path
    )
    if content_fingerprint is not None:
        for record in load_publishing_records():
            if (
                record.get("status") == STATUS_PUBLISHED
                and record.get("content_fingerprint") == content_fingerprint
            ):
                result["error_code"] = "ALREADY_PUBLISHED_BY_CONTENT"
                result["content_fingerprint"] = content_fingerprint
                return result

    result.update(
        {
            "eligible": True,
            "caption": caption_result["caption"],
            "caption_source": caption_result["caption_source"],
            "image_path": str(image_path),
        }
    )
    return result


def _sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _file_sha256(path):
    if not path:
        return None
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _content_fingerprint(caption, image_path):
    """Stable fingerprint of caption+image for content-level dedup.

    Returns None when the caption is unavailable (dedup then relies on
    the candidate_id check only).
    """
    if not caption:
        return None
    parts = [_sha256_text(caption), _file_sha256(image_path) or ""]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def load_publishing_records():
    """Public reader: always takes the shared cross-process records lock."""
    with _records_lock():
        return _read_records_unlocked()


def _read_records_unlocked():
    """Return the durable publishing records, failing closed.

    Caller must already hold ``_records_lock``. A missing file with no
    initialization marker is a new installation and returns []. A file that
    exists but cannot be read or parsed, or a previously initialized
    installation whose records file is now missing or corrupt, raises
    PublishingRecordsUnavailable — never "nothing has been published".
    Existing installations are backfilled with a durable, owner-only marker
    while the records lock is held; marker failures fail closed.
    """
    path = PUBLISHING_RECORDS_FILE
    if path.exists():
        try:
            target_stat = path.lstat()
        except OSError as error:
            raise PublishingRecordsUnavailable(
                ERROR_PUBLISHING_RECORDS_UNAVAILABLE
            ) from error
        if stat.S_ISLNK(target_stat.st_mode) or not stat.S_ISREG(
            target_stat.st_mode
        ):
            raise PublishingRecordsUnavailable(
                ERROR_PUBLISHING_RECORDS_UNAVAILABLE
            )
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            # ValueError covers JSONDecodeError and UnicodeDecodeError.
            raise PublishingRecordsUnavailable(
                ERROR_PUBLISHING_RECORDS_UNAVAILABLE
            ) from error
        if not isinstance(data, list):
            raise PublishingRecordsUnavailable(
                ERROR_PUBLISHING_RECORDS_UNAVAILABLE
            )
        _mark_records_initialized()
        return [record for record in data if isinstance(record, dict)]
    if _records_marker_stat() is not None:
        raise PublishingRecordsUnavailable(ERROR_PUBLISHING_RECORDS_UNAVAILABLE)
    return []


def _records_marker_path():
    """Path of the marker proving the records file was initialized."""
    return PUBLISHING_RECORDS_FILE.with_name(
        PUBLISHING_RECORDS_FILE.name + ".initialized"
    )


def _records_marker_stat():
    """Return the marker stat, rejecting symlinks and non-regular files."""
    marker = _records_marker_path()
    try:
        target_stat = marker.lstat()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise PublishingRecordsUnavailable(
            ERROR_PUBLISHING_RECORDS_UNAVAILABLE
        ) from error
    if stat.S_ISLNK(target_stat.st_mode) or not stat.S_ISREG(
        target_stat.st_mode
    ):
        raise PublishingRecordsUnavailable(
            ERROR_PUBLISHING_RECORDS_UNAVAILABLE
        )
    return target_stat


# Bounded cross-process lock acquisition for records transactions (G2).
RECORDS_LOCK_TIMEOUT = 10.0
_RECORDS_LOCK_POLL_INTERVAL = 0.05


def _records_lock_path_for(records_path):
    """Lock file guarding read-modify-write transactions on records_path."""
    return Path(records_path).parent / "locks" / "publishing_records.lock"


def _records_lock_path():
    return _records_lock_path_for(PUBLISHING_RECORDS_FILE)


@contextlib.contextmanager
def _records_lock(timeout=None):
    """Shared cross-process records lock (delegates to records_store)."""
    if timeout is None:
        timeout = RECORDS_LOCK_TIMEOUT
    try:
        with records_store.records_lock(PUBLISHING_RECORDS_FILE, timeout=timeout):
            yield
    except (TimeoutError, OSError) as error:
        raise PublishingRecordsUnavailable(
            ERROR_PUBLISHING_RECORDS_UNAVAILABLE
        ) from error


def _write_publishing_records(records):
    """Durable, atomically replaced records write (shared implementation)."""
    records_store.atomic_durable_write_json(
        PUBLISHING_RECORDS_FILE, records
    )


def _mark_records_initialized():
    """Durably create/validate the owner-only records-initialization marker.

    This is intentionally fail-closed.  A marker that cannot be created is
    not an optional audit detail: it is the proof that distinguishes a new
    installation from a previously initialized ledger whose file disappeared.
    The caller holds ``_records_lock`` for the whole transaction.
    """
    marker = _records_marker_path()
    if _records_marker_stat() is not None:
        return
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
            stream.write("publishing_records.json initialized\n")
            stream.flush()
            os.fsync(stream.fileno())
        directory_fd = os.open(marker.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except FileExistsError:
        _records_marker_stat()
    except OSError as error:
        raise PublishingRecordsUnavailable(
            ERROR_PUBLISHING_RECORDS_UNAVAILABLE
        ) from error
    except BaseException:
        if descriptor is not None:
            os.close(descriptor)
        raise


def _ensure_publishing_records_file():
    """Fail closed unless the durable publishing records are safe to use.

    Distinguishes a genuinely new installation (no records file and no
    initialization marker) from a previously initialized installation
    whose records are now missing or corrupt. Returns the current records.
    """
    path = PUBLISHING_RECORDS_FILE
    # The existence check + initialization is a read-modify-write
    # transaction: two processes must not both initialize (G2).
    with _records_lock():
        if path.is_file() and not path.is_symlink():
            return _read_records_unlocked()
        if path.exists() or _records_marker_stat() is not None:
            raise PublishingRecordsUnavailable(
                ERROR_PUBLISHING_RECORDS_UNAVAILABLE
            )
        # Genuinely new installation: create the durable proof first.  If the
        # records write then fails, the marker intentionally makes the next
        # read fail closed instead of treating the ledger as new.
        _mark_records_initialized()
        _write_publishing_records([])
        return []


def is_published(candidate_id, operation=PUBLISH_OPERATION):
    """Durably check whether this candidate was already published."""
    return any(
        record.get("candidate_id") == candidate_id
        and record.get("operation") == operation
        and record.get("status") == STATUS_PUBLISHED
        for record in load_publishing_records()
    )


def _record_publishing(
    candidate_id,
    status,
    error_code=None,
    error=None,
    post_reference=None,
    caption=None,
    image_path=None,
    attempt_at=None,
    publish_attempted=None,
):
    entry = {
        "candidate_id": candidate_id,
        "operation": PUBLISH_OPERATION,
        "platforms": list(EXPECTED_PLATFORMS),
        "attempt_at": attempt_at or datetime.now(timezone.utc).isoformat(),
        "status": status,
        "error_code": error_code,
        "error": error[:500] if isinstance(error, str) else None,
        "post_reference": post_reference,
        "caption_sha256": _sha256_text(caption) if caption else None,
        "caption_length": len(caption) if caption else None,
        "image_sha256": _file_sha256(image_path),
        "content_fingerprint": _content_fingerprint(caption, image_path),
        "publish_attempted": publish_attempted,
        "notes": [],
    }
    try:
        # Complete read-modify-write transaction under the cross-process
        # records lock (G2): concurrent processes cannot lose updates.
        with _records_lock():
            records = _read_records_unlocked()
            records.append(entry)
            _write_publishing_records(records)
    except PublishingRecordsUnavailable as error:
        _log.warning(
            "Publishing records unavailable; not recording %s for %s: %s",
            status, candidate_id, error,
        )
        return False
    except OSError as error:
        _log.warning(
            "Could not write publishing records for %s: %s",
            candidate_id, error,
        )
        return False
    return True


def has_uncertain_attempt(candidate_id):
    """Return True when an unresolved publish attempt exists.

    Historical semantics (used by tests): any record with status
    PUBLISH_RESULT_UNCERTAIN. The publishing gate uses the stricter
    has_unresolved_attempt() instead.
    """
    return any(
        record.get("candidate_id") == candidate_id
        and record.get("operation") == PUBLISH_OPERATION
        and record.get("status") == STATUS_UNCERTAIN
        for record in load_publishing_records()
    )


def _attempt_lifecycle_rank(status):
    """Rank terminal transitions above reservations at the same timestamp.

    Historical records have no monotonic event id. A reservation and its
    terminal outcome are deliberately written with the same ``attempt_at``
    so they cannot be mistaken for two attempts. Status rank makes that
    terminal transition win regardless of file order, while UNKNOWN and
    uncertain outcomes continue to block retries.
    """
    if status in (STATUS_FAILED, STATUS_PUBLISHED):
        return 3
    if status == STATUS_IN_PROGRESS:
        return 1
    # UNCERTAIN, UNKNOWN and any future non-terminal status stay blocking.
    return 4


def has_unresolved_attempt(candidate_id):
    """Return True when the latest durable lifecycle state is unresolved.

    Records are ordered by ``attempt_at`` first. When a reservation and its
    terminal outcome share that timestamp, a status rank resolves the tie:
    FAILED/PUBLISHED supersede PUBLISHING_IN_PROGRESS, while
    PUBLISH_RESULT_UNCERTAIN (and any unknown status) never become a safe
    retry. File order is only a final tie-breaker, so reversing historical
    records cannot change the answer.
    """
    records = [
        (index, record)
        for index, record in enumerate(load_publishing_records())
        if record.get("candidate_id") == candidate_id
        and record.get("operation") == PUBLISH_OPERATION
    ]
    if not records:
        return False

    def lifecycle_key(item):
        index, record = item
        attempt_at = str(record.get("attempt_at") or "")
        return (
            1 if attempt_at else 0,
            attempt_at,
            _attempt_lifecycle_rank(record.get("status")),
            index,
        )

    _index, latest = max(records, key=lifecycle_key)
    return latest.get("status") not in (STATUS_FAILED, STATUS_PUBLISHED)


def _lock_directory():
    """Directory holding per-candidate publish lock files."""
    return PUBLISHING_RECORDS_FILE.parent / "locks"


def _lock_path_for(candidate_id):
    safe = safe_candidate_directory_name(candidate_id)
    if not safe:
        digest = hashlib.sha256(
            str(candidate_id).encode("utf-8")
        ).hexdigest()[:32]
        safe = f"candidate_{digest}"
    return _lock_directory() / f"{safe}.lock"


def _acquire_candidate_lock(candidate_id):
    """Acquire an exclusive, non-blocking lock for this candidate.

    The OS releases flock automatically when the holder dies, so a stale
    lock file never blocks a live process and a live holder is never
    silently replaced. Returns the open lock file handle (close it when
    done). Raises PublishingInProgress when the lock cannot be acquired.
    """
    lock_path = _lock_path_for(candidate_id)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise PublishingInProgress(
            f"Publishing already in progress for {candidate_id}."
        ) from None
    return handle


# These failures occur before the irreversible final Publish action and are
# safe to retry with a newly issued capability.  Identity mismatches,
# capability-binding failures, ambiguous controls, and every post-Publish
# outcome are deliberately absent: those states require correction or
# reconciliation rather than a blind retry.
_TRANSIENT_PRE_PUBLISH_ERROR_CODES = frozenset({
    "APP_LAUNCH_FAILED",
    "APP_NOT_READY",
    "OCR_FAILED",
    "CREATE_POST_CONTROL_NOT_FOUND",
    "ANDROID_COMMAND_FAILED",
    "UNEXPECTED_SCREEN",
    "PHOTO_VIDEO_CONTROL_NOT_FOUND",
    "IMAGE_NOT_ACCESSIBLE",
    "IMAGE_PICKER_FAILED",
    "PREVIEW_NOT_VERIFIED",
    "NEXT_BUTTON_NOT_FOUND",
    "NEXT_BUTTON_DISABLED",
    "NEXT_HIERARCHY_UNAVAILABLE",
    "AUTOX_FLOW_TIMEOUT",
    "AUTOX_STEP_TIMEOUT",
    "AUTOX_HANDOFF_TIMEOUT",
    "AUTOX_HANDOFF_TRANSPORT_FAILURE",
    "AUTOX_LAUNCH_FAILED",
    "PICKER_NOT_OPENED",
})


def _pre_publish_failure_status(error_code):
    """Return ``DEFERRED`` only for known, safely retryable refusals."""
    return (
        STATUS_DEFERRED
        if str(error_code or "") in _TRANSIENT_PRE_PUBLISH_ERROR_CODES
        else STATUS_FAILED
    )


def _fail(candidate_id, status, error_code=None, **extra):
    """Return a safe failure and persist its non-ambiguous ledger state.

    A pre-Publish transient refusal is exposed as ``DEFERRED`` while the
    candidate ledger records a terminal ``FAILED`` transition.  Once the
    final Publish action was attempted, the outcome is always uncertain and
    remains blocking until reconciliation.
    """
    publish_attempted = extra.get("publish_attempted", False)
    extra.setdefault("publish_attempted", publish_attempted)
    extra.setdefault(
        "retryable",
        bool(status == STATUS_DEFERRED and publish_attempted is False),
    )
    ledger_status = status
    if publish_attempted is True and status not in {
        STATUS_PUBLISHED, STATUS_UNCERTAIN,
    }:
        ledger_status = STATUS_UNCERTAIN
        status = STATUS_UNCERTAIN
        extra["retryable"] = False
    elif status == STATUS_DEFERRED:
        # A deferral is not a terminal candidate outcome.  Persist a resolved
        # FAILED transition so the next separately-authorized attempt is not
        # blocked by stale attempt history.
        ledger_status = STATUS_FAILED
    _record_publishing(
        candidate_id,
        ledger_status,
        error_code=error_code,
        error=extra.get("error"),
        post_reference=extra.get("post_reference"),
        caption=extra.get("caption"),
        image_path=extra.get("image_path"),
        attempt_at=extra.get("attempt_at"),
        publish_attempted=publish_attempted,
    )
    result = {
        "success": False,
        "status": status,
        "candidate_id": candidate_id,
        "error_code": error_code,
    }
    result.update(extra)
    return result


def _autox_identity_verifier(screenshot, screen):
    """Python-owned identity gate for the AutoX attachment executor."""
    words = attachment.get_ocr_words(str(screenshot) if screenshot else None)
    try:
        hierarchy_xml = capture_ui_hierarchy()
    except Exception:
        hierarchy_xml = None
    return verify_publish_identity(words, hierarchy_xml=hierarchy_xml, screen=screen)


def autox_attachment_enabled():
    """Opt-in switch: the AutoX path never activates implicitly."""
    return os.environ.get("MBS_USE_AUTOX_ATTACHMENT", "").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _dismiss_keyboard():
    """Dismiss a visible soft keyboard without touching submit controls."""
    for _ in range(4):
        try:
            shown = _run_device_command(
                "dumpsys input_method | grep -i mInputShown", timeout=15
            )
        except Exception:
            return False
        if "minputshown=true" not in str(shown).lower():
            return True
        try:
            _run_device_command("input keyevent 4", timeout=15)
        except Exception:
            return False
        time.sleep(0.4)
    try:
        shown = _run_device_command(
            "dumpsys input_method | grep -i mInputShown", timeout=15
        )
    except Exception:
        return False
    return "minputshown=true" not in str(shown).lower()


def _composer_list_bounds(hierarchy_xml):
    """Bounds of the scrollable composer list, excluding fixed controls."""
    if not isinstance(hierarchy_xml, str) or not hierarchy_xml.strip():
        return None
    for node in _parse_hierarchy_nodes(hierarchy_xml):
        attrs = node.attrib
        if "RecyclerView" not in str(attrs.get("class") or ""):
            continue
        match = re.search(
            r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]",
            str(attrs.get("bounds") or ""),
        )
        if match:
            return [int(value) for value in match.groups()]
    return None


def _scroll_composer(direction, list_bounds, distance):
    """Scroll only inside the composer's RecyclerView; never tap a control."""
    left, top, right, bottom = list_bounds
    center_x = (left + right) // 2
    center_y = (top + bottom) // 2
    delta = max(80, min(int(distance), (bottom - top) - 100))
    if direction == "up":
        start_y, end_y = center_y + delta // 2, center_y - delta // 2
    elif direction == "down":
        start_y, end_y = center_y - delta // 2, center_y + delta // 2
    else:
        raise ValueError("unsupported scroll direction")
    if not (top < start_y < bottom and top < end_y < bottom):
        raise ValueError("scroll points outside composer list")
    _run_device_command(
        f"input swipe {center_x} {start_y} {center_x} {end_y} 500", timeout=30
    )
    time.sleep(0.6)
    return [center_x, start_y, center_x, end_y]


def _scroll_composer_edge(direction, list_bounds, distance):
    """Scroll the composer list from its left margin, outside the text field.

    A centre scroll can change the caption EditText's internal offset, so the
    hierarchy exposes only visible lines. The narrow margin inside the
    RecyclerView belongs to the list, not the EditText, and is the safe way to
    reveal the attached preview.
    """
    left, top, right, bottom = list_bounds
    if right - left < 12:
        raise ValueError("composer list is too narrow for an edge scroll")
    x = left + 6
    center_y = (top + bottom) // 2
    delta = max(80, min(int(distance), (bottom - top) - 100))
    if direction == "up":
        start_y, end_y = center_y + delta // 2, center_y - delta // 2
    elif direction == "down":
        start_y, end_y = center_y - delta // 2, center_y + delta // 2
    else:
        raise ValueError("unsupported scroll direction")
    if not (top < start_y < bottom and top < end_y < bottom):
        raise ValueError("scroll points outside composer list")
    _run_device_command(
        f"input swipe {x} {start_y} {x} {end_y} 500", timeout=30
    )
    time.sleep(0.6)
    return [x, start_y, x, end_y]


def _stabilize_composer_preview(image_path, evidence_dir, max_attempts=5):
    """Reveal a clipped or absent preview with bounded list-only edge scrolls.

    This mirrors the already-verified preflight behavior: a visible keyboard
    is dismissed only when confirmed shown, and the preview is square, so its
    visible-height shortfall determines the scroll distance. No header, footer
    or submission control is touched.
    """
    evidence_dir = Path(evidence_dir)
    _dismiss_keyboard()
    observation = composer_gates.capture_preview_observation(
        image_path, evidence_dir=evidence_dir / "preview_initial"
    )
    attempts = []
    for attempt in range(max_attempts):
        match = observation.get("match") or {}
        score = float((match.get("best") or {}).get("score") or 0.0)
        if observation.get("status") == "PREVIEW_VERIFIED" and score >= avi.MATCH_THRESHOLD:
            break
        bounds = observation.get("bounds")
        hierarchy_xml = observation.get("hierarchy_xml")
        list_bounds = _composer_list_bounds(hierarchy_xml)
        if not list_bounds:
            break
        if not bounds:
            # The expanded caption can hide the preview node completely. It
            # sits below the caption in the same list, so reveal it with an
            # upward edge scroll before giving up.
            gesture = _scroll_composer_edge("up", list_bounds, 700)
            attempts.append({
                "attempt": attempt + 1,
                "direction": "up",
                "gesture": gesture,
                "distance": 700,
                "bounds_before": None,
                "score_before": score,
                "reason": "preview_node_absent",
            })
            observation = composer_gates.capture_preview_observation(
                image_path, evidence_dir=evidence_dir / f"preview_attempt_{attempt + 1}"
            )
            continue
        width = bounds[2] - bounds[0]
        height = bounds[3] - bounds[1]
        if height >= width - 2:
            break
        if bounds[3] >= list_bounds[3] - 20:
            direction = "up"
        elif bounds[1] <= list_bounds[1] + 20:
            direction = "down"
        else:
            break
        distance = max(0, width - height) + 20
        gesture = _scroll_composer_edge(direction, list_bounds, distance)
        attempts.append({
            "attempt": attempt + 1,
            "direction": direction,
            "gesture": gesture,
            "distance": distance,
            "bounds_before": bounds,
            "score_before": score,
        })
        observation = composer_gates.capture_preview_observation(
            image_path, evidence_dir=evidence_dir / f"preview_attempt_{attempt + 1}"
        )
    result = dict(observation)
    result["scroll_attempts"] = attempts
    return result


def confirm_post_matches_candidate(
    words,
    record,
    eligibility,
    *,
    hierarchy_xml,
    preview_observation,
    image_path,
):
    """Confirm the composer/review still matches the eligible candidate."""
    result = composer_gates.verify_composer_match(
        caption=eligibility["caption"],
        hierarchy_xml=hierarchy_xml,
        words=words,
        preview_observation=preview_observation,
        image_sha256=_file_sha256(image_path),
    )
    return {
        "success": bool(result.get("success")),
        "error_code": result.get("error_code") if not result.get("success") else None,
        "details": result,
        "record_candidate_id": record.get("candidate_id") if isinstance(record, dict) else None,
    }


def _observed_content_destinations(classification):
    """Return destinations observed on the exact MBS Content card.

    The pre-publication authorization baseline is never treated as
    post-publication evidence.  A destination is VERIFIED only when the
    Content-card classifier independently observed its exact role-labelled
    identity in hierarchy.  Missing, ambiguous or mismatched observations
    remain UNKNOWN and therefore cannot reconcile a publication.
    """
    identities = {
        "Facebook Page": identity_mod.EXPECTED_FACEBOOK_PAGE_NAME,
        "Instagram Business": identity_mod.EXPECTED_INSTAGRAM_BUSINESS_NAME,
    }
    observed = (
        classification.get("destinations")
        if isinstance(classification, dict)
        else None
    )
    observed = observed if isinstance(observed, dict) else {}
    destinations = []
    for platform in EXPECTED_PLATFORMS:
        entry = observed.get(platform)
        entry = entry if isinstance(entry, dict) else {}
        observed_name = " ".join(
            str(entry.get("observed_name") or "").split()
        ).strip()
        expected_name = " ".join(str(identities[platform]).split()).strip()
        verified = (
            str(entry.get("status") or "").strip().upper()
            == reconciliation.DESTINATION_VERIFIED
            and str(entry.get("source") or "").strip().lower() == "hierarchy"
            and bool(observed_name)
            and observed_name.casefold() == expected_name.casefold()
        )
        destinations.append({
            "platform": platform,
            "expected_identity": identities[platform],
            "destination_identity": {
                "status": (
                    reconciliation.DESTINATION_VERIFIED
                    if verified else reconciliation.DESTINATION_UNKNOWN
                ),
                "observed_name": (
                    entry.get("observed_name") if verified else None
                ),
            },
            "status": (
                reconciliation.DESTINATION_VERIFIED
                if verified else reconciliation.DESTINATION_UNKNOWN
            ),
            "reason_code": (
                None
                if verified
                else (
                    entry.get("reason_code")
                    or (
                        "DESTINATION_MISMATCH"
                        if observed_name
                        else "DESTINATION_NOT_VISIBLE"
                    )
                )
            ),
            "verification_source": (
                "MBS_CONTENT_CARD" if verified else None
            ),
        })
    return destinations


def _settle_live_limit(candidate_id, result=None, exception=None):
    """Record the outcome of this candidate's global live reservation (G1).

    Only acts when this candidate currently holds the RESERVED slot.
    The outcome never releases the slot: COMPLETED, UNCERTAIN and
    FAILED_UNRESOLVED all keep blocking future attempts until an
    explicit confirmed reconciliation. An unexpected exception after
    the reservation is treated as UNCERTAIN (fail closed).
    """
    try:
        state = live_publish_limit.get_reservation(
            records_file=PUBLISHING_RECORDS_FILE
        )
    except (ValueError, OSError):
        return
    if (
        not state
        or state.get("candidate_id") != candidate_id
        or state.get("status") != live_publish_limit.STATUS_RESERVED
    ):
        return
    if exception is not None:
        status = live_publish_limit.STATUS_UNCERTAIN
        note = f"{type(exception).__name__}: {exception}"
    elif (
        result.get("success")
        and result.get("status") == STATUS_PUBLISHED
        and (result.get("reconciliation") or {}).get("final_status")
        == reconciliation.FINAL_RECONCILED
    ):
        status = live_publish_limit.STATUS_COMPLETED
        note = result.get("error_code")
    elif result.get("publish_attempted") or result.get("status") == STATUS_UNCERTAIN:
        status = live_publish_limit.STATUS_UNCERTAIN
        note = result.get("error_code")
    else:
        status = live_publish_limit.STATUS_FAILED_UNRESOLVED
        note = result.get("error_code")
    live_publish_limit.mark_outcome(
        candidate_id,
        status,
        records_file=PUBLISHING_RECORDS_FILE,
        note=note,
    )


def _current_capability_policy_binding():
    """Return the current canonical policy fingerprint and logical day."""
    try:
        binding = capability_mod.current_policy_binding()
        return (
            binding["policy_fingerprint"],
            binding["logical_day"],
        )
    except capability_mod.PublicationCapabilityError:
        raise
    except Exception as error:
        raise capability_mod.PublicationCapabilityError(
            capability_mod.ERROR_CAPABILITY_UNAVAILABLE
        ) from error


def _capability_rejection(candidate_id, error):
    """Normalize a capability rejection without exposing capability material."""
    error_code = getattr(error, "error_code", None) or (
        capability_mod.ERROR_CAPABILITY_UNAVAILABLE
    )
    definitive = {
        capability_mod.ERROR_CAPABILITY_INVALID,
        capability_mod.ERROR_CAPABILITY_REQUIRED,
        capability_mod.ERROR_CAPABILITY_REPLAYED,
        capability_mod.ERROR_CAPABILITY_NOT_CONSUMED,
        capability_mod.ERROR_CAPABILITY_MISMATCH,
        capability_mod.ERROR_CAPABILITY_INVALID_BINDING,
    }
    retryable = error_code not in definitive
    return {
        "success": False,
        "status": STATUS_FAILED if not retryable else STATUS_DEFERRED,
        "candidate_id": candidate_id,
        "error_code": error_code,
        "publish_attempted": False,
        "retryable": retryable,
        "note": (
            "The publication capability was rejected before any Android "
            "publishing action."
        ),
    }


def _normalized_capability_attachment(identity):
    """Return the exact current identity of the capability-bound attachment.

    The shared strict canonicalizer resolves the path, verifies the regular
    file, filename, bytes, SHA-256, and dimensions.  It is deliberately the
    same helper used by the capability issuer and verifier.
    """
    return attachment.canonicalize_attachment_identity(identity)


def _require_current_capability_attachment(identity, expected):
    """Fail closed if the bound export changed since capability issuance."""
    current = _normalized_capability_attachment(identity)
    if not isinstance(current, dict) or current != expected:
        raise capability_mod.PublicationCapabilityError(
            capability_mod.ERROR_CAPABILITY_MISMATCH
        )
    return current


def _capability_binding(policy_fingerprint=None, logical_day=None):
    """Return the exact policy/day binding used by a capability operation.

    The production orchestrator supplies both values used when issuing the
    capability.  Omitting either value is a partial bind and fails closed.
    A fully supplied policy value is still compared with the current
    canonical policy; it is never trusted as the policy authority.
    """
    if policy_fingerprint is None or logical_day is None:
        raise capability_mod.PublicationCapabilityError(
            capability_mod.ERROR_CAPABILITY_INVALID_BINDING
        )
    current_fingerprint, current_day = _current_capability_policy_binding()
    supplied = str(policy_fingerprint).strip().lower()
    if supplied != current_fingerprint:
        raise capability_mod.PublicationCapabilityError(
            capability_mod.ERROR_CAPABILITY_MISMATCH
        )
    supplied_day = str(logical_day).strip()
    try:
        date.fromisoformat(supplied_day)
    except (TypeError, ValueError) as error:
        raise capability_mod.PublicationCapabilityError(
            capability_mod.ERROR_CAPABILITY_INVALID_BINDING
        ) from error
    if supplied_day != current_day:
        raise capability_mod.PublicationCapabilityError(
            capability_mod.ERROR_CAPABILITY_MISMATCH
        )
    return supplied, supplied_day


def _candidate_content_digest(record):
    """Return the SHA-256 digest of the candidate's generated content bytes."""
    content_path = caption_mod._resolve_content_path(record)
    if not content_path:
        return None
    return _file_sha256(content_path)


def _candidate_revision_digest(record):
    """Return the canonical publication-relevant revision of one candidate.

    The revision covers the target candidate only: its claim, research and
    evidence binding, the generated content bytes and the generation
    provenance.  An unrelated change to another candidate in the same store
    never changes it.
    """
    content_sha256 = _candidate_content_digest(record)
    if not content_sha256:
        raise capability_mod.PublicationCapabilityError(
            capability_mod.ERROR_CAPABILITY_INVALID_BINDING
        )
    return capability_mod.candidate_publication_revision_digest(
        record, content_sha256=content_sha256
    )


def build_publication_binding(record, candidate_store_sha256, caption=None):
    """Build the canonical digest-only publication binding for a candidate.

    The same helper is used by the orchestrator at issuance and by the
    publisher at every irreversible-action checkpoint.  Raw caption and
    evidence/research content are hashed and are never returned in the
    binding.

    ``candidate_store_sha256`` is the observed whole-store digest.  It is
    diagnostic only: the strict binding carries the canonical
    publication-relevant revision of the *target* candidate, so an unrelated
    store change cannot invalidate an issued capability while any
    publication-relevant mutation of the target candidate does.
    """
    if not isinstance(record, dict):
        raise capability_mod.PublicationCapabilityError(
            capability_mod.ERROR_CAPABILITY_INVALID_BINDING
        )
    if caption is None:
        caption_result = caption_mod.select_caption(record)
        if not caption_result.get("success"):
            raise capability_mod.PublicationCapabilityError(
                capability_mod.ERROR_CAPABILITY_MISMATCH
            )
        caption = caption_result.get("caption")
    if not isinstance(caption, str) or not caption:
        raise capability_mod.PublicationCapabilityError(
            capability_mod.ERROR_CAPABILITY_INVALID_BINDING
        )

    content_sha256 = _candidate_content_digest(record)
    if not content_sha256:
        raise capability_mod.PublicationCapabilityError(
            capability_mod.ERROR_CAPABILITY_INVALID_BINDING
        )
    try:
        current = capability_mod.current_policy_binding()
        candidate_claim_sha256 = candidate_store.candidate_claim_sha256(record)
        if record.get("candidate_claim_sha256") != candidate_claim_sha256:
            raise capability_mod.PublicationCapabilityError(
                capability_mod.ERROR_CAPABILITY_MISMATCH
            )
        evidence_research_sha256 = (
            capability_mod.candidate_evidence_research_digest(record)
        )
        revision_sha256 = _candidate_revision_digest(record)
    except capability_mod.PublicationCapabilityError:
        raise
    except Exception as error:
        raise capability_mod.PublicationCapabilityError(
            capability_mod.ERROR_CAPABILITY_UNAVAILABLE
        ) from error
    return {
        "candidate_claim_sha256": str(candidate_claim_sha256).lower(),
        # The strict, candidate-scoped publication revision.  It is carried
        # in the historical ``candidate_store_sha256`` slot so existing
        # issuers keep forwarding one immutable binding value.
        "candidate_store_sha256": str(revision_sha256).lower(),
        "candidate_revision_sha256": str(revision_sha256).lower(),
        # Diagnostic only: the observed whole-store digest is never part of
        # the strict capability binding.
        "candidate_store_observed_sha256": str(
            candidate_store_sha256 or ""
        ).lower(),
        "caption_sha256": _sha256_text(caption),
        "content_sha256": content_sha256,
        "evidence_research_sha256": evidence_research_sha256,
        "authorized_destinations": list(
            current["authorized_destinations"]
        ),
    }


def _read_current_publication_binding(candidate_id, expected_store_sha256=None):
    """Re-read the current candidate revision and its bindings.

    ``expected_store_sha256`` is the observed whole-store digest and is
    diagnostic only.  The strict comparison happens through the capability
    binding, which carries the canonical publication-relevant revision of
    the target candidate.
    """
    record, store_sha256 = caption_mod.load_candidate_snapshot_by_id(
        candidate_id
    )
    if (
        not isinstance(record, dict)
        or record.get("candidate_id") != candidate_id
        or not store_sha256
    ):
        raise capability_mod.PublicationCapabilityError(
            capability_mod.ERROR_CAPABILITY_MISMATCH
        )
    try:
        return build_publication_binding(record, store_sha256)
    except capability_mod.PublicationCapabilityError:
        raise
    except Exception as error:
        raise capability_mod.PublicationCapabilityError(
            capability_mod.ERROR_CAPABILITY_MISMATCH
        ) from error


def _capability_consume(
    capability, *, candidate_id, attachment_identity, binding, state_path=None,
    policy_fingerprint=None, logical_day=None, expected_attachment=None,
):
    """Consume the one-shot capability using its exact issue-time binding."""
    policy_fingerprint, logical_day = _capability_binding(
        policy_fingerprint, logical_day
    )
    current_attachment = _require_current_capability_attachment(
        attachment_identity, expected_attachment
    )
    return capability_mod.consume_capability(
        capability,
        candidate_id=candidate_id,
        candidate_claim_sha256=binding["candidate_claim_sha256"],
        candidate_store_sha256=binding["candidate_store_sha256"],
        caption_sha256=binding["caption_sha256"],
        content_sha256=binding["content_sha256"],
        evidence_research_sha256=binding["evidence_research_sha256"],
        authorized_destinations=binding["authorized_destinations"],
        policy_fingerprint=policy_fingerprint,
        logical_day=logical_day,
        attachment_identity=current_attachment,
        expected_mbs_fingerprint=identity_mod.expected_fingerprint(),
        candidate_revision_sha256=binding["candidate_revision_sha256"],
        state_path=state_path,
        records_file=PUBLISHING_RECORDS_FILE,
    )


def _capability_verify(
    capability, *, candidate_id, attachment_identity, binding, state_path=None,
    policy_fingerprint=None, logical_day=None, expected_attachment=None,
):
    """Re-verify the consumed capability for the same live attempt."""
    policy_fingerprint, logical_day = _capability_binding(
        policy_fingerprint, logical_day
    )
    current_attachment = _require_current_capability_attachment(
        attachment_identity, expected_attachment
    )
    return capability_mod.verify_consumed_capability(
        capability,
        candidate_id=candidate_id,
        candidate_claim_sha256=binding["candidate_claim_sha256"],
        candidate_store_sha256=binding["candidate_store_sha256"],
        caption_sha256=binding["caption_sha256"],
        content_sha256=binding["content_sha256"],
        evidence_research_sha256=binding["evidence_research_sha256"],
        authorized_destinations=binding["authorized_destinations"],
        policy_fingerprint=policy_fingerprint,
        logical_day=logical_day,
        attachment_identity=current_attachment,
        expected_mbs_fingerprint=identity_mod.expected_fingerprint(),
        candidate_revision_sha256=binding["candidate_revision_sha256"],
        state_path=state_path,
        records_file=PUBLISHING_RECORDS_FILE,
    )


def _scoped_control(control, *, action_label):
    """Attach exact hierarchy-backed action evidence to a scoped control."""
    scoped = dict(control or {})
    if str(scoped.get("action_label") or "").strip().lower() == action_label:
        return scoped
    for key in ("text", "content_desc", "content-desc", "desc"):
        value = str(scoped.get(key) or "").strip().lower()
        if value == action_label:
            scoped["action_label"] = action_label
            return scoped
    label_node = scoped.get("label_node")
    if isinstance(label_node, dict):
        for key in ("text", "content_desc", "content-desc", "desc"):
            value = str(label_node.get(key) or "").strip().lower()
            if value == action_label:
                scoped["action_label"] = action_label
                return scoped
    return scoped


# Publication actions use their own exact, screen-scoped registry.  The
# attachment module intentionally contains no authorization for Next/Publish;
# keeping these rules here prevents image-picker code from acquiring a
# submission capability by accident.
ACTION_CREATE_POST = "CREATE_POST"
ACTION_COMPOSER_NEXT = "COMPOSER_NEXT"
ACTION_FINAL_PUBLISH = "FINAL_PUBLISH"

SCREEN_APP_HOME = "APP_HOME"
SCREEN_COMPOSER = "NEW_POST_COMPOSER"
SCREEN_FINAL_REVIEW = "FINAL_REVIEW"

_PUBLICATION_ACTION_RULES = {
    ACTION_CREATE_POST: {
        "labels": frozenset({"Create post"}),
        "screens": frozenset({SCREEN_APP_HOME}),
    },
    ACTION_COMPOSER_NEXT: {
        "labels": frozenset({"Next"}),
        "screens": frozenset({SCREEN_COMPOSER}),
    },
    ACTION_FINAL_PUBLISH: {
        "labels": frozenset({"Publish", "Post", "Share"}),
        "screens": frozenset({SCREEN_FINAL_REVIEW}),
    },
}


def _action_label(control):
    """Return the exact visible label carried by a scoped control."""
    if not isinstance(control, dict):
        return None
    for key in ("action_label", "text", "content_desc", "content-desc", "desc"):
        value = control.get(key)
        if value is None:
            continue
        label = " ".join(str(value).split()).strip()
        if label:
            return label
    label_node = control.get("label_node")
    if isinstance(label_node, dict):
        for key in ("text", "content_desc", "content-desc", "desc"):
            value = label_node.get(key)
            if value is None:
                continue
            label = " ".join(str(value).split()).strip()
            if label:
                return label
    return None


def _authorize_scoped_tap(control, *, intent, screen, label):
    """Authorize one exact publication tap without a generic-tap fallback."""
    rules = _PUBLICATION_ACTION_RULES.get(intent)
    if rules is None:
        raise RuntimeError(ERROR_ACTION_SCOPED_TAP_UNAVAILABLE)
    supplied = " ".join(str(label or "").split()).strip()
    allowed = {
        " ".join(str(value).split()).strip().casefold(): value
        for value in rules["labels"]
    }
    if supplied.casefold() not in allowed:
        raise RuntimeError(ERROR_ACTION_SCOPED_TAP_UNAVAILABLE)
    canonical = allowed[supplied.casefold()]
    if screen not in rules["screens"]:
        raise RuntimeError(ERROR_ACTION_SCOPED_TAP_UNAVAILABLE)
    scoped = _scoped_control(
        control, action_label=canonical.casefold()
    )
    observed = _action_label(scoped)
    if not observed or observed.casefold() != canonical.casefold():
        raise RuntimeError(ERROR_ACTION_SCOPED_TAP_UNAVAILABLE)
    for coordinate in ("center_x", "center_y"):
        value = scoped.get(coordinate)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise RuntimeError(ERROR_ACTION_SCOPED_TAP_UNAVAILABLE)
    return scoped, canonical


def _execute_scoped_tap(control, *, intent, screen, label):
    """Execute one already-authorized, exact publication tap."""
    scoped, canonical = _authorize_scoped_tap(
        control, intent=intent, screen=screen, label=label
    )
    dry_run_guard.assert_publish_action_allowed(
        action=f"authorized_{intent.lower()}"
    )
    x = scoped["center_x"]
    y = scoped["center_y"]
    _run_device_command(f"input tap {x} {y}", timeout=15)
    time.sleep(1.0)
    return scoped


def publish_candidate(candidate_id, *, require_verification=None,
                      attachment_identity=None,
                      publication_capability=None,
                      publication_capability_state_path=None,
                      publication_policy_fingerprint=None,
                      publication_logical_day=None,
                      expected_candidate_store_sha256=None):
    """Publish an eligible candidate into the Meta Business Suite.

    Returns a structured result. Failure codes include CANDIDATE_NOT_FOUND,
    eligibility codes (CANDIDATE_REJECTED, CANDIDATE_RESEARCH_INCOMPLETE,
    CANDIDATE_EVIDENCE_INCOMPLETE, CANDIDATE_CONTENT_NOT_COMPLETE, caption
    codes, IMAGE_NOT_FOUND / IMAGE_EMPTY / IMAGE_NOT_OPENABLE /
    IMAGE_NOT_IN_CANDIDATE_DIR), APP_LAUNCH_FAILED, APP_NOT_READY,
    OCR_FAILED, CREATE_POST_CONTROL_NOT_FOUND, UNEXPECTED_SCREEN,
    IMAGE_NOT_ACCESSIBLE, ATTACHMENT_NOT_VERIFIED, IMAGE_PICKER_FAILED,
    NEXT_BUTTON_NOT_FOUND, NEXT_FOUND_DISABLED, NEXT_BUTTON_DISABLED,
    NEXT_BUTTON_AMBIGUOUS, NEXT_HIERARCHY_UNAVAILABLE,
    PUBLISH_CONTROL_NOT_FOUND,
    PUBLISH_CONTROL_AMBIGUOUS, PUBLISHING_IN_PROGRESS,
    CONTENT_STATUS_UNCERTAIN, CONTENT_CARD_NOT_VISIBLE,
    CONTENT_STATUS_SCHEDULED, CONTENT_STATUS_DRAFT, CONTENT_STATUS_FAILED,
    PUBLISH_RECONCILIATION_REQUIRED, PUBLISHING_RECORDS_UNAVAILABLE,
    PUBLISH_LOCK_UNAVAILABLE, and UNEXPECTED_ERROR.
    """
    candidate_id = candidate_id if isinstance(candidate_id, str) else None
    lock = None
    try:
        # Per-candidate coordination: the lock is acquired before the
        # eligibility/idempotency sequence and held through the final
        # publish attempt and the outcome recording; other candidates
        # proceed independently.
        lock = _acquire_candidate_lock(candidate_id)
    except PublishingInProgress:
        return {
            "success": False,
            "status": STATUS_IN_PROGRESS,
            "error_code": ERROR_PUBLISHING_IN_PROGRESS,
            "candidate_id": candidate_id,
            "publish_attempted": False,
            "retryable": False,
            "note": (
                "Another process is already publishing this candidate; "
                "no Android actions were taken."
            ),
        }
    except OSError:
        return {
            "success": False,
            "status": STATUS_FAILED,
            "error_code": ERROR_PUBLISH_LOCK_UNAVAILABLE,
            "candidate_id": candidate_id,
        }
    try:
        result = _publish_candidate_flow(
            candidate_id, require_verification=require_verification,
            attachment_identity=attachment_identity,
            publication_capability=publication_capability,
            publication_capability_state_path=publication_capability_state_path,
            publication_policy_fingerprint=publication_policy_fingerprint,
            publication_logical_day=publication_logical_day,
            expected_candidate_store_sha256=expected_candidate_store_sha256,
        )
        _settle_live_limit(candidate_id, result=result)
        return result
    except dry_run_guard.PublishingSafetyError as error:
        # No reservation, record or Android action may result from a
        # dry-run/malformed configuration. This is a clean refusal, not an
        # uncertain publish attempt.
        return {
            "success": False,
            "status": STATUS_FAILED,
            "error_code": "PUBLISH_BLOCKED_BY_CONFIG",
            "candidate_id": candidate_id,
            "publish_attempted": False,
            "retryable": True,
            "error": str(error)[:500],
        }
    except PublishingRecordsUnavailable:
        result = {
            "success": False,
            "status": STATUS_FAILED,
            "error_code": ERROR_PUBLISHING_RECORDS_UNAVAILABLE,
            "candidate_id": candidate_id,
        }
        _settle_live_limit(candidate_id, result=result)
        return result
    except Exception as error:
        # An unexpected exception after the final Publish tap must not
        # become retryable: the durable IN_PROGRESS reservation stays
        # the latest record (no new FAILED is appended).
        _settle_live_limit(candidate_id, exception=error)
        try:
            unresolved = has_unresolved_attempt(candidate_id)
        except Exception:
            unresolved = False
        if unresolved:
            return {
                "success": False,
                "status": STATUS_UNCERTAIN,
                "error_code": ERROR_PUBLISH_RECONCILIATION_REQUIRED,
                "candidate_id": candidate_id,
                "error": str(error)[:500],
                "note": (
                    "An unexpected error occurred after the final "
                    "Publish action; the attempt remains unresolved and "
                    "must be reconciled before any retry."
                ),
            }
        raise
    finally:
        if lock is not None:
            lock.close()


def _publish_candidate_flow(candidate_id, *, require_verification=None,
                            attachment_identity=None,
                            publication_capability=None,
                            publication_capability_state_path=None,
                            publication_policy_fingerprint=None,
                            publication_logical_day=None,
                            expected_candidate_store_sha256=None):
    """Publish flow; called by publish_candidate while holding the lock."""
    # Earliest possible production guard: a dry-run or malformed config must
    # never reach records, reservations or any Android interaction.
    dry_run_guard.assert_publish_action_allowed(action="publish_flow")
    try:
        _ensure_publishing_records_file()
    except PublishingRecordsUnavailable:
        return {
            "success": False,
            "status": STATUS_FAILED,
            "error_code": ERROR_PUBLISHING_RECORDS_UNAVAILABLE,
            "candidate_id": candidate_id,
        }
    record, candidate_store_digest = (
        caption_mod.load_candidate_snapshot_by_id(candidate_id)
        if candidate_id else (None, None)
    )
    if record is None:
        return _fail(candidate_id, STATUS_FAILED, "CANDIDATE_NOT_FOUND")

    # A previous in-progress/uncertain attempt is blocking before any new
    # capability can be considered.  This ledger-only check performs no
    # attachment or device work and prevents a blind retry.
    if has_unresolved_attempt(candidate_id):
        return {
            "success": False,
            "status": STATUS_UNCERTAIN,
            "error_code": ERROR_PUBLISH_RECONCILIATION_REQUIRED,
            "candidate_id": candidate_id,
            "publish_attempted": False,
            "retryable": False,
            "note": (
                "A previous publish attempt is unresolved (in progress "
                "or uncertain result); the outcome must be reconciled "
                "before any retry."
            ),
        }

    # Capability and locked-store checks deliberately precede eligibility and
    # attachment inspection.  A direct caller cannot partially bind a live
    # publication and cannot cause file/device work with an unbound attempt.
    if not publication_capability:
        return _capability_rejection(
            candidate_id,
            capability_mod.PublicationCapabilityError(
                capability_mod.ERROR_CAPABILITY_REQUIRED
            ),
        )
    try:
        capability_mod._validate_token(publication_capability)
        _capability_binding(
            publication_policy_fingerprint, publication_logical_day
        )
    except capability_mod.PublicationCapabilityError as error:
        return _capability_rejection(candidate_id, error)
    if not expected_candidate_store_sha256:
        return {
            "success": False,
            "status": STATUS_FAILED,
            "error_code": "CANDIDATE_STORE_BINDING_REQUIRED",
            "candidate_id": candidate_id,
            "publish_attempted": False,
            "retryable": False,
        }
    # The whole candidate-store digest is diagnostic only: an unrelated
    # change to another candidate must not invalidate this attempt.  The
    # strict binding is the canonical publication-relevant revision of the
    # target candidate, compared here against the revision bound into the
    # capability before any eligibility, attachment or device work.
    try:
        bound_candidate = capability_mod.capability_bound_candidate(
            publication_capability,
            state_path=publication_capability_state_path,
            records_file=PUBLISHING_RECORDS_FILE,
        )
    except capability_mod.PublicationCapabilityError as error:
        return _capability_rejection(candidate_id, error)
    if bound_candidate.get("candidate_id") != candidate_id:
        return _capability_rejection(
            candidate_id,
            capability_mod.PublicationCapabilityError(
                capability_mod.ERROR_CAPABILITY_MISMATCH
            ),
        )
    try:
        current_revision = _candidate_revision_digest(record)
    except capability_mod.PublicationCapabilityError as error:
        return _capability_rejection(candidate_id, error)
    if current_revision != bound_candidate.get("candidate_revision_sha256"):
        return _fail(
            candidate_id,
            STATUS_FAILED,
            "CANDIDATE_STORE_CHANGED",
            publish_attempted=False,
            retryable=False,
            note=(
                "The target candidate's publication-relevant revision "
                "changed after the capability was issued."
            ),
        )

    # The attachment is also a mandatory capability binding.  Validate it
    # before candidate eligibility so a partially-bound direct caller cannot
    # trigger candidate-image inspection or any device work.
    bound_attachment = _normalized_capability_attachment(attachment_identity)
    if bound_attachment is None:
        return _fail(
            candidate_id,
            STATUS_FAILED,
            "ATTACHMENT_IDENTITY_INVALID",
            publish_attempted=False,
            retryable=False,
        )

    eligibility = check_eligibility(
        record, require_verification=require_verification
    )
    if not eligibility["eligible"]:
        return _fail(
            candidate_id,
            STATUS_FAILED,
            eligibility["error_code"],
            eligibility=eligibility,
            caption=eligibility.get("caption"),
            image_path=eligibility.get("image_path"),
            retryable=False,
        )

    if is_published(candidate_id):
        return {
            "success": True,
            "already_published": True,
            "status": STATUS_PUBLISHED,
            "candidate_id": candidate_id,
        }

    caption = eligibility["caption"]
    # One canonical image-path contract across eligibility, picker matching
    # and attachment verification (Phase 4). str and Path are both accepted
    # here; downstream helpers always receive a validated Path.
    image_path = attachment.normalize_candidate_image_path(
        record, eligibility["image_path"]
    )

    # Consume the capability exactly once before any Android interaction. The
    # same consumed capability is re-verified before caption entry, Next, and
    # final Publish.
    try:
        initial_binding = build_publication_binding(
            record, candidate_store_digest, caption=caption
        )
        _capability_consume(
            publication_capability,
            candidate_id=candidate_id,
            attachment_identity=bound_attachment,
            expected_attachment=bound_attachment,
            binding=initial_binding,
            state_path=publication_capability_state_path,
            policy_fingerprint=publication_policy_fingerprint,
            logical_day=publication_logical_day,
        )
    except capability_mod.PublicationCapabilityError as error:
        return _capability_rejection(candidate_id, error)

    # G1: durable global one-post reservation BEFORE any Android
    # interaction. Any existing reservation (any outcome status) blocks
    # this attempt; failures never silently release the slot. Dry-run
    # paths never reach this live flow.
    reservation = live_publish_limit.reserve_live_publish(
        candidate_id, records_file=PUBLISHING_RECORDS_FILE
    )
    if not reservation["reserved"]:
        return _fail(
            candidate_id,
            STATUS_FAILED,
            reservation["error_code"],
            note=(
                "The global one-post live publishing limit blocks this "
                "attempt; no Android actions were taken. Reconcile the "
                "active reservation before another attempt."
            ),
            publish_attempted=False,
            retryable=False,
        )

    publish_attempt_at = datetime.now(timezone.utc).isoformat()
    evidence_dir = reconciliation.evidence_dir_for(
        candidate_id, publish_attempt_at,
        records_file=PUBLISHING_RECORDS_FILE,
    )

    # Durable pre-publish reservation: append the IN_PROGRESS record
    # before the first Android interaction so a crash after the final
    # Publish tap (or before launch) cannot make the attempt look like
    # nothing was tried. The reservation uses the same atomic
    # persistence as the final outcome records.
    if not _record_publishing(
        candidate_id,
        STATUS_IN_PROGRESS,
        error_code="PUBLISH_RESERVED",
        caption=caption,
        image_path=image_path,
        attempt_at=publish_attempt_at,
    ):
        # Without the durable reservation, continue nothing.
        return {
            "success": False,
            "status": STATUS_FAILED,
            "error_code": ERROR_PUBLISHING_RECORDS_UNAVAILABLE,
            "candidate_id": candidate_id,
        }
    publish_attempted = False

    # 3/4. AutoX attachment path (opt-in). It performs its own MBS launch,
    # composer identity gate, picker selection and preview verification, and
    # stops before any caption or publish action.
    if autox_attachment_enabled():
        autox_attachment = autox_flow.attach_image_with_autox(
            record,
            image_path,
            identity_verifier=_autox_identity_verifier,
            expected_candidate_id=candidate_id,
            expected_fingerprint=record.get("fingerprint"),
            attachment_identity=bound_attachment,
        )
        if not autox_attachment.get("ok"):
            error_code = (
                autox_attachment.get("error_code") or "AUTOX_ATTACHMENT_FAILED"
            )
            return _fail(
                candidate_id,
                _pre_publish_failure_status(error_code),
                error_code,
                caption=caption, image_path=image_path,
                autox_attachment=autox_attachment,
            )
        # The handoff gate is authoritative: no caption or publish control is
        # allowed unless the resumed MBS composer was independently verified.
        if not autox_attachment.get("allow_caption_entry"):
            error_code = (
                autox_attachment.get("error_code") or "AUTOX_HANDOVERIFY_FAILED"
            )
            return _fail(
                candidate_id,
                _pre_publish_failure_status(error_code),
                error_code,
                caption=caption, image_path=image_path,
                autox_attachment=autox_attachment,
            )
        identity_fingerprint = (autox_attachment.get("identity") or {}).get("fingerprint")
        if not identity_fingerprint:
            return _fail(
                candidate_id, STATUS_FAILED, "IDENTITY_NOT_VERIFIED",
                caption=caption, image_path=image_path,
                autox_attachment=autox_attachment,
            )
        state = STATE_IMAGE_ATTACHED
        photo_control = None
        attachment_evidence = autox_attachment.get("autox_result") or {}
        words = attachment.get_ocr_words(attachment.capture_screenshot())
        preview_observation = _stabilize_composer_preview(
            image_path, evidence_dir
        )
        if preview_observation.get("status") != "PREVIEW_VERIFIED":
            return _fail(
                candidate_id, STATUS_DEFERRED,
                preview_observation.get("error_code") or "PREVIEW_NOT_VERIFIED",
                caption=caption, image_path=image_path,
                preview_observation=preview_observation,
                attempt_at=publish_attempt_at,
            )
    else:
        # 1. Launch the app and open the New post composer.
        try:
            launch_meta_business_suite()
        except Exception as error:
            return _fail(
                candidate_id, _pre_publish_failure_status("APP_LAUNCH_FAILED"), "APP_LAUNCH_FAILED",
                error=str(error)[:500], caption=caption, image_path=image_path,
            )

        try:
            words = _wait_for_composer()
        except Exception as error:
            return _fail(
                candidate_id, _pre_publish_failure_status("OCR_FAILED"), "OCR_FAILED",
                error=str(error)[:500], caption=caption, image_path=image_path,
            )
        if words is None:
            return _fail(
                candidate_id, _pre_publish_failure_status("APP_NOT_READY"), "APP_NOT_READY",
                caption=caption, image_path=image_path,
            )
        state = identify_screen(words)
        if state == STATE_APP_HOME:
            create_control = identify_create_post_control(words)
            if create_control is None:
                return _fail(
                    candidate_id, _pre_publish_failure_status("CREATE_POST_CONTROL_NOT_FOUND"), "CREATE_POST_CONTROL_NOT_FOUND",
                    caption=caption, image_path=image_path,
                )
            try:
                _execute_scoped_tap(
                    create_control,
                    intent=ACTION_CREATE_POST,
                    screen=SCREEN_APP_HOME,
                    label="Create post",
                )
            except Exception as error:
                return _fail(
                    candidate_id, _pre_publish_failure_status("ANDROID_COMMAND_FAILED"), "ANDROID_COMMAND_FAILED",
                    error=str(error)[:500], caption=caption, image_path=image_path,
                )
            try:
                words = _wait_for_composer()
            except Exception as error:
                return _fail(
                    candidate_id, _pre_publish_failure_status("OCR_FAILED"), "OCR_FAILED",
                    error=str(error)[:500], caption=caption, image_path=image_path,
                )
            if words is None:
                return _fail(
                    candidate_id, _pre_publish_failure_status("APP_NOT_READY"), "APP_NOT_READY",
                    caption=caption, image_path=image_path,
                )
            state = identify_screen(words)
        if state != STATE_NEW_POST_COMPOSER:
            return _fail(
                candidate_id, _pre_publish_failure_status("UNEXPECTED_SCREEN"), "UNEXPECTED_SCREEN",
                state=state, caption=caption, image_path=image_path,
            )

        # 2. Positive account/Page/Instagram identity at the composer (before
        # any image or caption work).
        try:
            words = attachment.get_ocr_words(attachment.capture_screenshot())
            composer_identity = verify_publish_identity(
                words, hierarchy_xml=capture_ui_hierarchy(), screen="composer"
            )
        except Exception as error:
            return _fail(
                candidate_id, STATUS_FAILED, "IDENTITY_CHECK_FAILED",
                error=str(error)[:500], caption=caption, image_path=image_path,
            )
        if not composer_identity.get("verified"):
            return _fail(
                candidate_id, STATUS_FAILED,
                composer_identity.get("error_code") or "IDENTITY_NOT_VERIFIED",
                caption=caption, image_path=image_path,
                identity=composer_identity.get("evidence"),
            )
        identity_fingerprint = composer_identity.get("fingerprint")

        # 3. Locate the Photo/video control (visible before caption entry).
        photo_control = attachment.identify_photo_video_control(words)
        if photo_control is None:
            try:
                xml = capture_ui_hierarchy()
            except Exception:
                xml = None
            photo_control = (
                attachment.identify_photo_video_control_from_hierarchy(xml)
            )
        if photo_control is None:
            return _fail(
                candidate_id, _pre_publish_failure_status("PHOTO_VIDEO_CONTROL_NOT_FOUND"), "PHOTO_VIDEO_CONTROL_NOT_FOUND",
                caption=caption, image_path=image_path,
            )

        # 4. Attach the candidate image BEFORE caption entry (image-first).
        try:
            picker = attachment.open_media_picker(photo_control)
            picker_words = attachment.get_ocr_words(picker["screenshot"])
            match = attachment.find_generated_image_in_picker(
                picker_words, record, image_path,
                attachment_identity=bound_attachment,
            )
            if not match or not match.get("center_x") or not match.get("center_y"):
                return _fail(
                    candidate_id, _pre_publish_failure_status("IMAGE_NOT_ACCESSIBLE"), "IMAGE_NOT_ACCESSIBLE",
                    evidence=picker.get("controls"), caption=caption,
                    image_path=image_path,
                )
            attachment.select_image(match)
            state = STATE_IMAGE_ATTACHED
            composer_words = attachment.get_ocr_words(
                attachment.capture_screenshot()
            )
            # OCR attachment markers are corroboration only. The visual
            # preview check below is authoritative for image identity.
            attachment_evidence = attachment.verify_attachment(
                composer_words, record, image_path,
                attachment_identity=bound_attachment,
            )
            preview_observation = _stabilize_composer_preview(
                image_path, evidence_dir
            )
            if preview_observation.get("status") != "PREVIEW_VERIFIED":
                return _fail(
                    candidate_id,
                    _pre_publish_failure_status(
                        preview_observation.get("error_code")
                        or "PREVIEW_NOT_VERIFIED"
                    ),
                    preview_observation.get("error_code") or "PREVIEW_NOT_VERIFIED",
                    caption=caption, image_path=image_path,
                    attachment_evidence=attachment_evidence,
                    preview_observation=preview_observation,
                    attempt_at=publish_attempt_at,
                )
        except ValueError as error:
            return _fail(
                candidate_id, STATUS_FAILED, error.args[0],
                caption=caption, image_path=image_path,
            )
        except Exception as error:
            return _fail(
                candidate_id, _pre_publish_failure_status("IMAGE_PICKER_FAILED"), "IMAGE_PICKER_FAILED",
                error=str(error)[:500], caption=caption, image_path=image_path,
            )

    # 5. Re-verify the already-consumed capability before the first content
    # mutation (caption entry).  A missing, expired, replayed or rebound
    # capability stops before any caption text reaches the composer.
    try:
        checkpoint_binding = _read_current_publication_binding(
            candidate_id, expected_candidate_store_sha256
        )
        _capability_verify(
            publication_capability,
            candidate_id=candidate_id,
            attachment_identity=bound_attachment,
            expected_attachment=bound_attachment,
            binding=checkpoint_binding,
            state_path=publication_capability_state_path,
            policy_fingerprint=publication_policy_fingerprint,
            logical_day=publication_logical_day,
        )
    except capability_mod.PublicationCapabilityError as error:
        return _fail(
            candidate_id,
            STATUS_FAILED,
            getattr(error, "error_code", None)
            or capability_mod.ERROR_CAPABILITY_UNAVAILABLE,
            caption=caption, image_path=image_path,
            publish_attempted=False,
            retryable=False,
        )

    # 6. Only now enter the caption (after image attachment verified). An
    # OCR-only CAPTION_MISMATCH is allowed through to the hierarchy check,
    # exactly as in the verified live preflight; real entry failures stop.
    caption_result = caption_mod.enter_caption_in_composer(
        caption, post_entry=_dismiss_keyboard
    )
    if not composer_gates.caption_entry_reached_exact_check(caption_result):
        return _fail(
            candidate_id, STATUS_FAILED,
            caption_result.get("error_code") or "CAPTION_ENTRY_FAILED",
            caption=caption, image_path=image_path,
            caption_entry=caption_result,
            attempt_at=publish_attempt_at,
        )
    state = STATE_CAPTION_ENTERED
    _dismiss_keyboard()
    time.sleep(0.5)

    # Capture the caption hierarchy before any preview-revealing scroll.
    # Android can truncate/concatenate hierarchy text once the caption field
    # is scrolled, so the exact-caption gate must use this pre-scroll state.
    caption_hierarchy = capture_ui_hierarchy()

    # 6. Re-establish the preview after the longer caption may have clipped
    # it. The exact-caption gate uses the pre-scroll hierarchy captured above.
    preview_observation = _stabilize_composer_preview(
        image_path, evidence_dir
    )
    if preview_observation.get("status") != "PREVIEW_VERIFIED":
        return _fail(
            candidate_id,
            _pre_publish_failure_status(
                preview_observation.get("error_code")
                or "PREVIEW_NOT_VERIFIED"
            ),
            preview_observation.get("error_code") or "PREVIEW_NOT_VERIFIED",
            caption=caption, image_path=image_path,
            preview_observation=preview_observation,
            attempt_at=publish_attempt_at,
        )
    try:
        words = attachment.get_ocr_words(attachment.capture_screenshot())
        composer_hierarchy = capture_ui_hierarchy()
        composer_identity_after_caption = verify_publish_identity(
            words, hierarchy_xml=composer_hierarchy, screen="composer",
            baseline=identity_fingerprint,
        )
        if not composer_identity_after_caption.get("verified"):
            return _fail(
                candidate_id, STATUS_FAILED,
                composer_identity_after_caption.get("error_code")
                or "IDENTITY_NOT_VERIFIED",
                caption=caption, image_path=image_path,
                identity=composer_identity_after_caption.get("evidence"),
                attempt_at=publish_attempt_at,
            )
        # The composer exposes a "Share" hint, so OCR word matching can
        # misclassify it as FINAL_REVIEW once the caption replaces the
        # "write something" placeholder. Use the focused activity instead:
        # it is a structural, content-independent proof that caption entry
        # did not navigate away from the verified composer.
        if not _composer_edit_active_with_retry():
            return _fail(
                candidate_id, _pre_publish_failure_status("UNEXPECTED_SCREEN"), "UNEXPECTED_SCREEN",
                state=STATE_UNKNOWN_SCREEN, caption=caption,
                image_path=image_path, attempt_at=publish_attempt_at,
            )
        state = STATE_COMPOSER_VERIFIED
    except Exception as error:
        return _fail(
            candidate_id, _pre_publish_failure_status("OCR_FAILED"), "OCR_FAILED",
            error=str(error)[:500], caption=caption, image_path=image_path,
            attempt_at=publish_attempt_at,
        )

    confirm = confirm_post_matches_candidate(
        words,
        record,
        eligibility,
        hierarchy_xml=caption_hierarchy,
        preview_observation=preview_observation,
        image_path=image_path,
    )
    if not confirm["success"]:
        return _fail(
            candidate_id, STATUS_FAILED, confirm["error_code"],
            caption=caption, image_path=image_path,
            confirmation=confirm,
            attempt_at=publish_attempt_at,
        )

    # Re-read and compare the locked candidate revision and every
    # content/evidence/destination/policy binding before locating or tapping
    # Next.  The checkpoint precedes both the control lookup and its tap.
    try:
        checkpoint_binding = _read_current_publication_binding(
            candidate_id, expected_candidate_store_sha256
        )
        _capability_verify(
            publication_capability,
            candidate_id=candidate_id,
            attachment_identity=bound_attachment,
            expected_attachment=bound_attachment,
            binding=checkpoint_binding,
            state_path=publication_capability_state_path,
            policy_fingerprint=publication_policy_fingerprint,
            logical_day=publication_logical_day,
        )
    except capability_mod.PublicationCapabilityError as error:
        return _fail(
            candidate_id,
            STATUS_FAILED,
            getattr(error, "error_code", None)
            or capability_mod.ERROR_CAPABILITY_UNAVAILABLE,
            caption=caption, image_path=image_path,
            publish_attempted=False,
            retryable=False,
        )

    # 8. Locate the exact Next control only after the binding checkpoint.
    words = attachment.get_ocr_words(attachment.capture_screenshot())
    next_detection = detect_next_button(words)
    if next_detection["status"] != NEXT_FOUND_ENABLED:
        return _fail(
            candidate_id,
            _pre_publish_failure_status(next_detection["error_code"]),
            next_detection["error_code"],
            caption=caption, image_path=image_path,
            next_detection=next_detection,
        )
    next_control = next_detection["control"]
    if not (
        next_control.get("enabled") and next_control.get("clickable")
    ):
        # Defense in depth: never tap without hierarchy evidence of an
        # enabled, clickable Next control.
        return _fail(
            candidate_id, _pre_publish_failure_status("NEXT_BUTTON_NOT_FOUND"), "NEXT_BUTTON_NOT_FOUND",
            caption=caption, image_path=image_path,
            next_detection=next_detection,
        )
    try:
        _execute_scoped_tap(
            next_control,
            intent=ACTION_COMPOSER_NEXT,
            screen=SCREEN_COMPOSER,
            label="Next",
        )
    except Exception as error:
        return _fail(
            candidate_id, _pre_publish_failure_status("ANDROID_COMMAND_FAILED"), "ANDROID_COMMAND_FAILED",
            error=str(error)[:500], caption=caption, image_path=image_path,
        )
    words = attachment.get_ocr_words(attachment.capture_screenshot())
    review_activity = attachment.get_foreground_activity()
    state = identify_screen(words, activity=review_activity)
    if state != STATE_FINAL_REVIEW:
        return _fail(
            candidate_id, _pre_publish_failure_status("UNEXPECTED_SCREEN"), "UNEXPECTED_SCREEN", state=state,
            activity=review_activity, caption=caption, image_path=image_path,
        )

    # 6b. Re-verify identity on the final review screen against the composer
    # evidence. A silent account/Page/destination change stops the publish.
    try:
        final_hierarchy = capture_ui_hierarchy()
    except Exception as error:
        return _fail(
            candidate_id, STATUS_FAILED, "IDENTITY_CHECK_FAILED",
            error=str(error)[:500], caption=caption, image_path=image_path,
        )
    try:
        review_identity = verify_review_identity(
            words, hierarchy_xml=final_hierarchy,
            baseline=identity_fingerprint,
            activity=attachment.get_foreground_activity(),
        )
    except Exception as error:
        return _fail(
            candidate_id, STATUS_FAILED, "IDENTITY_CHECK_FAILED",
            error=str(error)[:500], caption=caption, image_path=image_path,
        )
    if not review_identity.get("verified"):
        return _fail(
            candidate_id, STATUS_FAILED,
            review_identity.get("error_code") or "IDENTITY_NOT_VERIFIED",
            caption=caption, image_path=image_path,
            identity=review_identity.get("evidence"),
        )

    # 7. Confirm the post still matches the candidate on the review screen.
    review_preview = _stabilize_composer_preview(image_path, evidence_dir)
    if review_preview.get("status") != "PREVIEW_VERIFIED":
        return _fail(
            candidate_id, STATUS_FAILED,
            review_preview.get("error_code") or "PREVIEW_NOT_VERIFIED",
            caption=caption, image_path=image_path,
            preview_observation=review_preview,
            attempt_at=publish_attempt_at,
        )
    confirm = confirm_post_matches_candidate(
        words,
        record,
        eligibility,
        hierarchy_xml=final_hierarchy,
        preview_observation=review_preview,
        image_path=image_path,
    )
    if not confirm["success"]:
        return _fail(
            candidate_id, STATUS_FAILED, confirm["error_code"],
            caption=caption, image_path=image_path,
            confirmation=confirm,
            attempt_at=publish_attempt_at,
        )

    # 8. Hierarchy-authoritative final Publish verification with OCR
    # corroboration. Any ambiguity, missing attribute or disagreement stops
    # before the irreversible action (Phase 2C).
    publish_verification = verify_publish_control(
        words, final_hierarchy, caption=caption,
        activity=attachment.get_foreground_activity(),
    )
    if not publish_verification["verified"]:
        return _fail(
            candidate_id, STATUS_FAILED,
            publish_verification["error_code"] or "PUBLISH_CONTROL_NOT_FOUND",
            caption=caption, image_path=image_path,
            publish_verification=publish_verification,
        )
    publish_control = publish_verification["control"]
    # Re-verify the consumed capability immediately before the irreversible
    # final Publish action.  No elapsed time or unrelated state can replace
    # this candidate/policy/day/attachment/MBS binding check.
    try:
        checkpoint_binding = _read_current_publication_binding(
            candidate_id, expected_candidate_store_sha256
        )
        _capability_verify(
            publication_capability,
            candidate_id=candidate_id,
            attachment_identity=bound_attachment,
            expected_attachment=bound_attachment,
            binding=checkpoint_binding,
            state_path=publication_capability_state_path,
            policy_fingerprint=publication_policy_fingerprint,
            logical_day=publication_logical_day,
        )
    except capability_mod.PublicationCapabilityError as error:
        return _fail(
            candidate_id,
            STATUS_FAILED,
            getattr(error, "error_code", None)
            or capability_mod.ERROR_CAPABILITY_UNAVAILABLE,
            caption=caption, image_path=image_path,
            publish_attempted=False,
            retryable=False,
        )
    state = STATE_PUBLISHING
    publish_attempted = True
    # Last-line production guard: no real Publish device command may be
    # issued in dry-run mode or on malformed configuration. Keep it outside
    # the tap try/except so a safety refusal is never relabelled as an
    # Android command failure.
    dry_run_guard.assert_publish_action_allowed(action="final_publish")
    try:
        _execute_scoped_tap(
            publish_control,
            intent=ACTION_FINAL_PUBLISH,
            screen=SCREEN_FINAL_REVIEW,
            label=_action_label(publish_control),
        )
    except Exception as error:
        # The final Publish action was attempted but its outcome is
        # unknown. Never append a resolving FAILED record here: the
        # durable IN_PROGRESS reservation stays the latest record, so
        # later runs require reconciliation instead of re-tapping
        # Publish (post-tap uncertainty must not become retryable).
        return {
            "success": False,
            "status": STATUS_UNCERTAIN,
            "candidate_id": candidate_id,
            "error_code": "ANDROID_COMMAND_FAILED",
            "error": str(error)[:500],
            "caption": caption,
            "image_path": image_path,
            "publish_attempted": True,
            "retryable": False,
            "reconciliation_required": True,
            "note": (
                "The final Publish action was attempted but the result "
                "is unknown; the attempt remains unresolved and must be "
                "reconciled before any retry."
            ),
        }

    # 9. Refresh MBS Content and read only the exact candidate card's status.
    # This is the single post-submission status check. There is no second
    # Publish/Share tap, no account or media-viewer screen, no Business-assets
    # check, no post-ID/permalink extraction and no thumbnail scoring.
    content_result = content_gates.verify_publication_in_content_section(
        candidate_id,
        caption=caption,
        expected_caption_sha256=hashlib.sha256(
            caption.encode("utf-8")
        ).hexdigest(),
        expected_destinations=[
            identity_mod.EXPECTED_FACEBOOK_PAGE_NAME,
            identity_mod.EXPECTED_INSTAGRAM_BUSINESS_NAME,
        ],
        evidence_dir=evidence_dir,
        timeout=CONTENT_STATUS_TIMEOUT_SECONDS,
        interval=CONTENT_STATUS_INTERVAL_SECONDS,
    )
    if not isinstance(content_result, dict):
        content_result = {"status": content_gates.PUBLISH_RESULT_UNCERTAIN}
    content_status = content_result.get("status")
    reason_code = content_result.get("reason_code")
    observation = content_result.get("observation")
    if not isinstance(observation, dict):
        observation = {}
    content_observation = {
        "screenshot": observation.get("screenshot"),
        "screenshot_sha256": observation.get("screenshot_sha256"),
        "hierarchy": observation.get("hierarchy"),
        "hierarchy_xml": observation.get("hierarchy_xml"),
        "hierarchy_sha256": observation.get("hierarchy_sha256"),
        "captured_at": observation.get("captured_at"),
        "activity": observation.get("activity"),
    }
    content_check = {
        "status": content_status,
        "reason_code": reason_code,
        "classification": content_result.get("classification"),
        "attempts": content_result.get("attempts"),
        "refresh_count": content_result.get("refresh_count"),
        "navigation_taps": content_result.get("navigation_taps") or [],
    }
    evidence = {
        "evidence_dir": str(evidence_dir),
        "composer_preview": {
            "screenshot": preview_observation.get("screenshot"),
            "screenshot_sha256": preview_observation.get("screenshot_sha256"),
            "hierarchy": preview_observation.get("hierarchy"),
            "hierarchy_sha256": preview_observation.get("hierarchy_sha256"),
            "scroll_attempts": preview_observation.get("scroll_attempts") or [],
        },
        "review_preview": {
            "screenshot": review_preview.get("screenshot"),
            "screenshot_sha256": review_preview.get("screenshot_sha256"),
            "hierarchy": review_preview.get("hierarchy"),
            "hierarchy_sha256": review_preview.get("hierarchy_sha256"),
        },
        "content_observation": content_observation,
        "content_status": content_check,
    }

    destinations = _observed_content_destinations(
        content_result.get("classification")
    )
    destinations_confirmed = bool(destinations) and all(
        item.get("status") == reconciliation.DESTINATION_VERIFIED
        for item in destinations
    )
    published = (
        content_status == content_gates.PUBLISHED and destinations_confirmed
    )
    if content_status == content_gates.PUBLISHED and not published:
        # A Published status without both exact role-labelled destinations is
        # not a reconciled publication.  Keep the durable attempt unresolved
        # and never append a terminal PUBLISHED record.
        publish_outcome = STATUS_UNCERTAIN
        error_code = ERROR_CONTENT_DESTINATIONS_UNCONFIRMED
    elif published:
        publish_outcome = STATUS_PUBLISHED
        error_code = None
    elif content_status == content_gates.SCHEDULED:
        publish_outcome = STATUS_UNCERTAIN
        error_code = ERROR_CONTENT_STATUS_SCHEDULED
        destinations = []
    elif content_status == content_gates.NOT_PUBLISHED:
        publish_outcome = STATUS_FAILED
        error_code = ERROR_CONTENT_STATUS_DRAFT
        destinations = []
    elif content_status == content_gates.FAILED:
        publish_outcome = STATUS_FAILED
        error_code = ERROR_CONTENT_STATUS_FAILED
        destinations = []
    elif content_status == content_gates.PUBLISHED_UNCONFIRMED:
        publish_outcome = STATUS_UNCERTAIN
        error_code = ERROR_CONTENT_STATUS_UNCERTAIN
        destinations = _observed_content_destinations(
            content_result.get("classification")
        )
    elif content_status == content_gates.NOT_VISIBLE_UNCONFIRMED:
        publish_outcome = STATUS_UNCERTAIN
        error_code = ERROR_CONTENT_CARD_NOT_VISIBLE
        destinations = []
    else:
        publish_outcome = STATUS_UNCERTAIN
        error_code = ERROR_CONTENT_STATUS_UNCERTAIN
        destinations = []

    post_reference = None
    if published:
        # The terminal PUBLISHED record and completed reservation must exist
        # before reconciliation evaluates the durable transaction.
        _record_publishing(
            candidate_id,
            STATUS_PUBLISHED,
            post_reference=post_reference,
            caption=caption,
            image_path=image_path,
            attempt_at=publish_attempt_at,
        )
        live_publish_limit.mark_outcome(
            candidate_id,
            live_publish_limit.STATUS_COMPLETED,
            records_file=PUBLISHING_RECORDS_FILE,
            note="MBS Content card confirmed Published",
        )
    transaction = reconciliation.transaction_status(
        candidate_id,
        caption=caption,
        image_path=image_path,
        records_file=PUBLISHING_RECORDS_FILE,
    )
    artifact = reconciliation.build_record(
        candidate_id=candidate_id,
        publish_attempt_at=publish_attempt_at,
        publish_outcome=publish_outcome,
        post_reference=post_reference,
        caption=caption,
        image_path=image_path,
        destinations=destinations,
        transaction=transaction,
        evidence=evidence,
        expected_fingerprint=identity_fingerprint,
        publish_result={
            "status": publish_outcome,
            "content_status": content_status,
            "platforms": list(EXPECTED_PLATFORMS),
        },
    )
    appended = reconciliation.append_record(
        artifact, records_file=PUBLISHING_RECORDS_FILE
    )
    final_status = artifact.get("final_status") or reconciliation.classify_final(
        publish_outcome=publish_outcome,
        destinations=destinations,
        transaction=transaction,
    )

    if published:
        success = (
            (transaction.get("status") == reconciliation.TXN_RECONCILED)
            and bool(appended.get("written"))
            and final_status == reconciliation.FINAL_RECONCILED
        )
        if not success:
            # Keep duplicate protection but block scheduler activation if the
            # reconciliation artifact or transaction could not be finalized.
            live_publish_limit.mark_outcome(
                candidate_id,
                live_publish_limit.STATUS_UNCERTAIN,
                records_file=PUBLISHING_RECORDS_FILE,
                note="Content status or reconciliation incomplete",
            )
            error_code = ERROR_POST_VERIFICATION_INCOMPLETE
        result = {
            "success": success,
            "status": STATUS_PUBLISHED if success else STATUS_UNCERTAIN,
            "candidate_id": candidate_id,
            "post_reference": post_reference,
            "content_status": content_status,
            "content_check": content_check,
            "platforms": list(EXPECTED_PLATFORMS),
            "destinations": destinations,
            "publish_attempted": True,
            "reconciliation": {
                "reconciliation_id": artifact.get("reconciliation_id"),
                "final_status": final_status,
                "artifact_path": appended.get("path"),
                "written": bool(appended.get("written")),
                "error_code": appended.get("error_code"),
            },
        }
        if error_code:
            result["error_code"] = error_code
        return result

    extra = {
        "post_reference": post_reference,
        "content_status": content_status,
        "content_check": content_check,
        "caption": caption,
        "image_path": image_path,
        "publish_attempted": True,
        "destinations": destinations,
        "reconciliation": {
            "reconciliation_id": artifact.get("reconciliation_id"),
            "final_status": final_status,
            "artifact_path": appended.get("path"),
            "written": bool(appended.get("written")),
            "error_code": appended.get("error_code"),
        },
    }
    return _fail(
        candidate_id, publish_outcome, error_code,
        attempt_at=publish_attempt_at, **extra,
    )


def publish_eligible_candidates():
    """Legacy compatibility path; live publication still requires a capability.

    This helper intentionally cannot issue or supply an orchestrator capability.
    Every candidate therefore reaches ``publish_candidate`` without one and
    fails closed before attachment inspection or Android work.  The function
    is retained only for callers that need explicit per-candidate refusal
    evidence.
    """
    summary = []
    try:
        records = load_candidate_records()
    except candidate_store.CandidateStoreError:
        return [{
            "success": False,
            "status": STATUS_FAILED,
            "error_code": "CANDIDATE_STORE_UNREADABLE",
            "candidate_id": None,
            "publish_attempted": False,
            "retryable": False,
        }]
    for record in records:
        candidate_id = record.get("candidate_id")
        if not candidate_id:
            continue
        try:
            result = publish_candidate(candidate_id)
        except Exception as error:
            result = _fail(
                candidate_id, STATUS_FAILED, "UNEXPECTED_ERROR",
                error=str(error)[:500],
            )
        summary.append(result)
    return summary


def assert_no_publishing_actions():
    """Test helper: assert only publish_candidate may tap the publish control."""
    import inspect

    module = __import__(__name__, fromlist=[__name__])
    allowed = {
        "publish_candidate",
        "_publish_candidate_flow",
        "identify_publish_control",
        "assert_no_publishing_actions",
    }
    for name, member in inspect.getmembers(module, inspect.isfunction):
        if getattr(member, "__module__", None) != module.__name__:
            continue
        if name in allowed:
            continue
        source = inspect.getsource(member)
        if "identify_publish_control" in source or (
            "tap(" in source and "STATUS_PUBLISHED" in source
        ):
            raise AssertionError(
                f"Publishing action found in function {name!r} — only "
                "publish_candidate may tap the final publish control."
            )
