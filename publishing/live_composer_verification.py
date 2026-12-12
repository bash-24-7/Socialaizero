"""Device-free verification of a live MBS composer preview and caption.

These helpers consume evidence that has already been captured: screenshot
paths, UI hierarchy XML, OCR words and a visual-identity decision. They only
read and copy evidence files; they never initiate device input or change any
publishing state.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import time
from pathlib import Path
from xml.etree import ElementTree

import android_control
from post_detector import _parse_hierarchy_nodes
from publishing import autox_visual_identity as avi
from publishing import live_caption_verification as lcv
from publishing import meta_business_suite_attachment as attachment

CAPTION_ENTRY_OCR_ONLY_ERRORS = frozenset({"CAPTION_MISMATCH"})
PREVIEW_MIN_DIMENSION = 500

SCREENSHOT_UNAVAILABLE = "SCREENSHOT_UNAVAILABLE"
HIERARCHY_UNAVAILABLE = "HIERARCHY_UNAVAILABLE"
PREVIEW_NOT_VERIFIED = "PREVIEW_NOT_VERIFIED"

_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
_DEFAULT_EVIDENCE_DIR = Path("output/evidence/live_composer_verification")
_STABLE_SCREENSHOT = "preview_screenshot.png"
_STABLE_HIERARCHY = "preview_hierarchy.xml"


def _sha256(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except (OSError, TypeError, ValueError):
        return None


def caption_entry_reached_exact_check(entry):
    """True only when the exact hierarchy caption check may still decide."""
    if not isinstance(entry, dict):
        return False
    return entry.get("success") is True or (
        entry.get("error_code") in CAPTION_ENTRY_OCR_ONLY_ERRORS
    )


def preview_bounds_from_hierarchy(hierarchy_xml, min_dimension=PREVIEW_MIN_DIMENSION):
    """Largest >=min_dimension ImageView bounds, or None when unavailable."""
    try:
        minimum = int(min_dimension)
        nodes = _parse_hierarchy_nodes(hierarchy_xml)
    except Exception:
        return None
    if not nodes:
        return None

    accepted = set()
    parser_imageviews = set()
    for node in nodes:
        if not isinstance(node, dict):
            continue
        bounds = None
        if all(key in node for key in ("left", "top", "right", "bottom")):
            try:
                bounds = tuple(
                    int(node[key]) for key in ("left", "top", "right", "bottom")
                )
            except (TypeError, ValueError):
                bounds = None
        if bounds is None:
            match = _BOUNDS_RE.search(str(node.get("bounds") or ""))
            if match:
                bounds = tuple(int(value) for value in match.groups())
        if bounds is None:
            continue
        accepted.add(bounds)
        if "ImageView" in str(node.get("class") or ""):
            parser_imageviews.add(bounds)
    if not accepted:
        return None

    try:
        root = ElementTree.fromstring(hierarchy_xml)
    except (ElementTree.ParseError, TypeError):
        return None
    if root.tag != "hierarchy":
        return None

    candidates = []
    for element in root.iter("node"):
        match = _BOUNDS_RE.search(str(element.get("bounds") or ""))
        if not match:
            continue
        bounds = tuple(int(value) for value in match.groups())
        if bounds not in accepted:
            continue
        if ("ImageView" not in str(element.get("class") or "")
                and bounds not in parser_imageviews):
            continue
        left, top, right, bottom = bounds
        width, height = right - left, bottom - top
        if width <= 0 or height <= 0:
            continue
        if width >= minimum and height >= minimum:
            candidates.append((width * height, [left, top, right, bottom]))
    if not candidates:
        return None
    return max(candidates, key=lambda item: item[0])[1]


def _hierarchy_text(value):
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if isinstance(value, Path):
        try:
            return value.read_text(encoding="utf-8")
        except OSError:
            return None
    return value if isinstance(value, str) else None


def _unavailable(error_code, captured_at, hierarchy_xml=""):
    return {
        "status": "PREVIEW_NOT_VERIFIED",
        "screenshot": "",
        "screenshot_sha256": "",
        "hierarchy": "",
        "hierarchy_xml": hierarchy_xml or "",
        "hierarchy_sha256": "",
        "bounds": None,
        "captured_at": captured_at,
        "words": [],
        "match": {},
        "error_code": error_code,
    }


def _best_score(match):
    best = match.get("best")
    if not isinstance(best, dict):
        best = match.get("match") or match.get("preview")
    if not isinstance(best, dict):
        return 0.0
    try:
        return float(best.get("score") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _match_error_code(match):
    status = match.get("status")
    if isinstance(status, str) and status and status != "PREVIEW_VERIFIED":
        return status
    return PREVIEW_NOT_VERIFIED


def capture_preview_observation(image_path, *, evidence_dir=None,
                                capture_screenshot=None, capture_hierarchy=None,
                                get_words=None, now=None,
                                hierarchy_attempts=3):
    """Copy captured preview evidence to stable files and verify the image.

    Screenshot and hierarchy are captured together on each bounded attempt so
    a transient Shizuku timeout cannot pair stale evidence. A consistently
    unavailable hierarchy still fails closed.
    """
    now = now if now is not None else time.time
    capture_screenshot = (
        capture_screenshot if capture_screenshot is not None
        else attachment.capture_screenshot
    )
    capture_hierarchy = (
        capture_hierarchy if capture_hierarchy is not None
        else android_control.capture_ui_hierarchy
    )
    get_words = (
        get_words if get_words is not None else attachment.get_ocr_words
    )
    try:
        captured_at = float(now())
    except (TypeError, ValueError):
        captured_at = 0.0

    attempts = max(1, int(hierarchy_attempts))
    screenshot_path = None
    hierarchy_xml = None
    for attempt in range(attempts):
        try:
            source = capture_screenshot()
        except Exception:
            source = None
        candidate_path = Path(source) if source else None
        if candidate_path is not None and candidate_path.is_file():
            screenshot_path = candidate_path
        else:
            screenshot_path = None
        try:
            hierarchy_xml = _hierarchy_text(capture_hierarchy())
        except Exception:
            hierarchy_xml = None
        if screenshot_path is not None and hierarchy_xml and hierarchy_xml.strip():
            break
        hierarchy_xml = None
        if attempt + 1 < attempts:
            time.sleep(0.25)
    if screenshot_path is None:
        return _unavailable(SCREENSHOT_UNAVAILABLE, captured_at)
    if not hierarchy_xml or not hierarchy_xml.strip():
        return _unavailable(HIERARCHY_UNAVAILABLE, captured_at)

    evidence = Path(evidence_dir) if evidence_dir else _DEFAULT_EVIDENCE_DIR
    try:
        evidence.mkdir(parents=True, exist_ok=True)
        stable_screenshot = evidence / _STABLE_SCREENSHOT
        stable_hierarchy = evidence / _STABLE_HIERARCHY
        shutil.copyfile(screenshot_path, stable_screenshot)
        stable_hierarchy.write_text(hierarchy_xml, encoding="utf-8")
    except OSError:
        return _unavailable(SCREENSHOT_UNAVAILABLE, captured_at, hierarchy_xml)

    screenshot_sha256 = _sha256(stable_screenshot)
    hierarchy_sha256 = hashlib.sha256(stable_hierarchy.read_bytes()).hexdigest()
    bounds = preview_bounds_from_hierarchy(hierarchy_xml)
    try:
        words = list(get_words(str(stable_screenshot)) or [])
    except Exception:
        words = []

    request = {
        "screenshot": str(stable_screenshot),
        "screenshot_sha256": screenshot_sha256,
        "captured_at": captured_at,
        "preview": (
            {"id": "live-preview", "bounds": bounds} if bounds else None
        ),
    }
    try:
        match = avi.match_preview(request, image_path, _sha256(image_path))
    except Exception as error:
        match = {
            "status": "PREVIEW_NOT_VERIFIED", "error": str(error)[:200],
        }
    if not isinstance(match, dict):
        match = {"status": "PREVIEW_NOT_VERIFIED"}

    verified = (
        match.get("status") == "PREVIEW_VERIFIED"
        and _best_score(match) >= avi.MATCH_THRESHOLD
    )
    return {
        "status": "PREVIEW_VERIFIED" if verified else "PREVIEW_NOT_VERIFIED",
        "screenshot": str(stable_screenshot),
        "screenshot_sha256": screenshot_sha256,
        "hierarchy": str(stable_hierarchy),
        "hierarchy_xml": hierarchy_xml,
        "hierarchy_sha256": hierarchy_sha256,
        "bounds": bounds,
        "captured_at": captured_at,
        "words": words,
        "match": match,
        "error_code": None if verified else _match_error_code(match),
    }


def _observation_hash_mismatch(observation):
    for hash_key, path_key in (
        ("screenshot_sha256", "screenshot"),
        ("hierarchy_sha256", "hierarchy"),
    ):
        expected = observation.get(hash_key)
        path = observation.get(path_key)
        if not expected or not path:
            continue
        candidate = Path(path)
        if not candidate.is_file():
            continue
        if _sha256(candidate) != str(expected).lower():
            return True
    return False


def verify_composer_match(*, caption, hierarchy_xml, words, preview_observation,
                          image_sha256, error_code_prefix=""):
    """Require exact displayed caption and independently verified preview."""
    caption_result = lcv.verify_displayed_caption(caption, hierarchy_xml, words)
    preview = (
        dict(preview_observation)
        if isinstance(preview_observation, dict) else {}
    )

    def finish(success, error_code=None):
        if error_code and error_code_prefix:
            error_code = f"{error_code_prefix}{error_code}"
        return {
            "success": success,
            "error_code": None if success else error_code,
            "caption": caption_result,
            "preview": preview,
        }

    if caption_result.get("status") != "CAPTION_EXACT_MATCH":
        return finish(
            False, caption_result.get("status") or "CAPTION_NOT_EXACTLY_VISIBLE"
        )

    if preview.get("status") != "PREVIEW_VERIFIED":
        return finish(False, preview.get("error_code") or PREVIEW_NOT_VERIFIED)

    preview_error = preview.get("error_code") or PREVIEW_NOT_VERIFIED
    if _observation_hash_mismatch(preview):
        return finish(False, preview_error)

    match = preview.get("match") if isinstance(preview.get("match"), dict) else {}
    expected_sha256 = (
        preview.get("image_sha256") or preview.get("expected_sha256")
        or match.get("expected_sha256")
    )
    if (
        expected_sha256 and image_sha256
        and str(expected_sha256).lower() != str(image_sha256).lower()
    ):
        return finish(False, preview_error)
    return finish(True)
