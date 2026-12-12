"""Thin CLI wrapper for candidate-parameterized live caption preflight.

This entrypoint performs no hardcoded candidate selection. A context JSON is
mandatory. It stops before Next/Review/Publish/Share and never creates a
publishing reservation or modifies publishing records.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from xml.etree import ElementTree

from android_control import _run_device_command, capture_ui_hierarchy
from publishing import autox_visual_identity as avi
from publishing import dry_run_guard
from publishing import meta_business_suite_attachment as attachment
from publishing.live_caption_preflight import (
    CandidatePreflightContext,
    DEFAULT_MAX_IDENTITY_AGE_SECONDS,
    UnsafeReportPathError,
    run_preflight,
    validate_report_destination,
)


def sha256(path):
    path = Path(path)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def _ui_nodes_with_class(hierarchy_xml):
    """Parse trusted Android hierarchy nodes with their class attribute.

    ``post_detector._parse_hierarchy_nodes`` intentionally omits ``class``
    because post extraction does not need it. Visual selectors do, so parse
    the same fail-closed XML contract here instead of guessing from text.
    """
    if not isinstance(hierarchy_xml, str) or not hierarchy_xml.strip():
        return []
    try:
        root = ElementTree.fromstring(hierarchy_xml)
    except ElementTree.ParseError:
        return []
    if root.tag != "hierarchy":
        return []
    nodes = []
    for element in root.iter("node"):
        match = _BOUNDS_RE.search(element.get("bounds", ""))
        if not match:
            continue
        left, top, right, bottom = (int(value) for value in match.groups())
        nodes.append({
            "class": element.get("class", ""),
            "left": left,
            "top": top,
            "right": right,
            "bottom": bottom,
        })
    return nodes


def _preview_bounds_from_hierarchy(hierarchy_xml):
    nodes = _ui_nodes_with_class(hierarchy_xml)
    candidates = []
    for node in nodes:
        cls = str(node.get("class") or "")
        bounds = [node.get("left"), node.get("top"), node.get("right"), node.get("bottom")]
        if any(not isinstance(v, int) for v in bounds):
            continue
        left, top, right, bottom = bounds
        width = right - left
        height = bottom - top
        if "ImageView" in cls and width >= 500 and height >= 500:
            candidates.append((width * height, [left, top, right, bottom]))
    if not candidates:
        return None
    return max(candidates, key=lambda item: item[0])[1]


def _dismiss_keyboard():
    for _ in range(4):
        try:
            shown = _run_device_command("dumpsys input_method | grep -i mInputShown", timeout=15)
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
        shown = _run_device_command("dumpsys input_method | grep -i mInputShown", timeout=15)
    except Exception:
        return False
    return "minputshown=true" not in str(shown).lower()


def _fresh_preview_verification(image_path):
    screenshot = attachment.capture_screenshot()
    hierarchy_xml = capture_ui_hierarchy()
    bounds = _preview_bounds_from_hierarchy(hierarchy_xml)
    words = attachment.get_ocr_words(screenshot)
    request = {
        "screenshot": str(screenshot),
        "screenshot_sha256": sha256(screenshot),
        "captured_at": time.time(),
        "preview": {"id": "live-preview", "bounds": bounds} if bounds else None,
    }
    match = avi.match_preview(request, image_path, sha256(image_path))
    return {
        "screenshot": str(screenshot),
        "screenshot_sha256": sha256(screenshot),
        "hierarchy_sha256": hashlib.sha256(hierarchy_xml.encode()).hexdigest(),
        "bounds": bounds,
        "words": words,
        "match": match,
    }


def _composer_list_bounds(hierarchy_xml):
    for node in _ui_nodes_with_class(hierarchy_xml):
        cls = str(node.get("class") or "")
        if "RecyclerView" not in cls:
            continue
        bounds = [node.get("left"), node.get("top"), node.get("right"), node.get("bottom")]
        if all(isinstance(v, int) for v in bounds):
            return bounds
    return None


def _scroll_composer(direction, list_bounds, distance):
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
    _run_device_command(f"input swipe {center_x} {start_y} {center_x} {end_y} 500", timeout=30)
    time.sleep(0.6)
    return [center_x, start_y, center_x, end_y]


def _scroll_composer_edge(direction, list_bounds, distance):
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
    _run_device_command(f"input swipe {x} {start_y} {x} {end_y} 500", timeout=30)
    time.sleep(0.6)
    return [x, start_y, x, end_y]


def _stabilize_preview(image_path, max_attempts=5):
    attempts = []
    _dismiss_keyboard()
    evidence = _fresh_preview_verification(image_path)
    for attempt in range(max_attempts):
        match = evidence["match"]
        score = float((match.get("best") or {}).get("score") or 0.0)
        if match.get("status") == "PREVIEW_VERIFIED" and score >= avi.MATCH_THRESHOLD:
            return {"verified": True, "evidence": evidence, "scroll_attempts": attempts}
        bounds = evidence.get("bounds")
        list_bounds = _composer_list_bounds(capture_ui_hierarchy())
        if not list_bounds:
            break
        if not bounds:
            gesture = _scroll_composer_edge("up", list_bounds, 700)
            attempts.append({"attempt": attempt + 1, "direction": "up", "gesture": gesture, "distance": 700, "bounds_before": None, "score_before": 0.0, "reason": "preview_node_absent"})
            evidence = _fresh_preview_verification(image_path)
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
        attempts.append({"attempt": attempt + 1, "direction": direction, "gesture": gesture, "distance": distance, "bounds_before": bounds, "score_before": score})
        evidence = _fresh_preview_verification(image_path)
    return {"verified": False, "evidence": evidence, "scroll_attempts": attempts}


def _caption_entry_reached_exact_check(entry):
    if not isinstance(entry, dict):
        return False
    if entry.get("success") is True:
        return True
    return entry.get("error_code") in frozenset({"CAPTION_MISMATCH"})


_EMPTY_CAPTION_MARKERS = (
    "write something",
    "write a post",
    "what's on your mind",
    "add a caption",
)


def _verify_empty_caption_field(caption, hierarchy_xml):
    from publishing import meta_business_suite_publisher as publisher

    nodes = publisher._parse_hierarchy_nodes(hierarchy_xml or "")
    observed = []
    for node in nodes:
        resource_id = str(node.get("resource-id") or node.get("resourceId") or "").lower()
        cls = str(node.get("class") or "")
        text = str(node.get("text") or "").strip()
        if not text:
            continue
        is_caption_field = "caption" in resource_id or "composer_input" in resource_id or "EditText" in cls or "AutoCompleteTextView" in cls
        if is_caption_field:
            observed.append(text)
    normalized = [re.sub(r"\s+", " ", item).strip().lower() for item in observed]
    placeholder_only = all(any(marker in item for marker in _EMPTY_CAPTION_MARKERS) for item in normalized)
    no_caption = all(re.sub(r"\s+", " ", item).strip() != re.sub(r"\s+", " ", caption).strip() for item in observed)
    no_hashtags = not any(token.startswith("#") for item in observed for token in item.split())
    return {
        "verified": bool(observed) and placeholder_only and no_caption and no_hashtags,
        "observed_fields": observed,
        "placeholder_only": placeholder_only,
        "no_existing_caption": no_caption,
        "no_hashtags": no_hashtags,
    }


def _load_context(path: Path) -> CandidatePreflightContext:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("context JSON must be an object")
    required = [
        "candidate_id", "candidate_store_path", "content_path", "image_path",
        "expected_image_sha256", "caption_path", "expected_caption_sha256",
        "destinations", "expected_fingerprint", "identity_evidence", "result_dir",
    ]
    missing = [k for k in required if k not in data]
    if missing:
        raise ValueError(f"missing context fields: {', '.join(missing)}")
    base = path.parent
    def rp(v):
        p = Path(str(v))
        return p if p.is_absolute() else (base / p).resolve()
    destinations = data["destinations"]
    if not isinstance(destinations, list) or not all(isinstance(d, str) for d in destinations):
        raise ValueError("destinations must be a list of strings")
    identity_evidence = data["identity_evidence"]
    if not isinstance(identity_evidence, dict):
        raise ValueError("identity_evidence must be an object")
    result_dir = data["result_dir"]
    if not isinstance(result_dir, str) or not result_dir.strip():
        raise ValueError("result_dir must be a non-empty path string")
    ie = dict(identity_evidence)
    if "screenshot" in ie:
        ie["screenshot"] = str(rp(ie["screenshot"]))
    return CandidatePreflightContext(
        candidate_id=str(data["candidate_id"]),
        candidate_store_path=rp(data["candidate_store_path"]),
        content_path=rp(data["content_path"]),
        image_path=rp(data["image_path"]),
        expected_image_sha256=str(data["expected_image_sha256"]),
        caption_path=rp(data["caption_path"]),
        expected_caption_sha256=str(data["expected_caption_sha256"]),
        destinations=tuple(destinations),
        expected_fingerprint=str(data["expected_fingerprint"]),
        identity_evidence=ie,
        # Relative result directories are resolved against the trusted
        # evidence root by the writer; do not anchor them to an arbitrary
        # context-file parent here.
        result_dir=Path(result_dir),
    )


def _context_schema() -> dict:
    return {
        "required": {
            "candidate_id": "string",
            "candidate_store_path": "path",
            "content_path": "path",
            "image_path": "path",
            "expected_image_sha256": "sha256 hex",
            "caption_path": "path",
            "expected_caption_sha256": "sha256 hex",
            "destinations": ["Randomly Wired", "wiredrandomly"],
            "expected_fingerprint": "mbsid1:...",
            "identity_evidence": {"screenshot": "path", "hierarchy_xml": "xml string", "captured_at": "unix seconds"},
            "result_dir": "path (absolute or relative to output/evidence)",
        }
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Candidate-parameterized live caption preflight")
    parser.add_argument("--context-json", help="Path to explicit candidate context JSON")
    parser.add_argument("--max-identity-age-seconds", type=int, default=DEFAULT_MAX_IDENTITY_AGE_SECONDS)
    parser.add_argument("--print-context-schema", action="store_true")
    args = parser.parse_args(argv)

    if args.print_context_schema:
        print(json.dumps(_context_schema(), indent=2))
        return 0
    if not args.context_json:
        parser.error("--context-json is required")

    try:
        context = _load_context(Path(args.context_json))
    except (OSError, TypeError, ValueError) as error:
        print(f"live-caption-preflight: invalid context: {error}", file=sys.stderr)
        return 2

    # Validate the evidence destination before the dry-run guard or any device
    # work.  An unsafe context must fail closed with an actionable message.
    try:
        validate_report_destination(context)
    except UnsafeReportPathError as error:
        print(
            f"live-caption-preflight: unsafe report destination: {error}",
            file=sys.stderr,
        )
        return 2
    except OSError as error:
        print(
            "live-caption-preflight: report destination is not accessible: "
            f"{error}",
            file=sys.stderr,
        )
        return 2

    dry_run_guard.assert_publish_action_allowed(action="live_caption_preflight")
    try:
        report = run_preflight(context, deps=None)
    except UnsafeReportPathError as error:
        print(
            f"live-caption-preflight: unsafe report destination: {error}",
            file=sys.stderr,
        )
        return 2
    print(json.dumps(report, indent=2, default=str))
    return 0 if report.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
