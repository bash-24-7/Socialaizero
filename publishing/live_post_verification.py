"""Read-only, independent verification of an already-published post.

This module never drives a device or records a result. It extracts evidence
from an observation supplied by the caller (hierarchy nodes, OCR words,
screenshot path and hashes) and fails closed whenever a gate is missing.
"""

from __future__ import annotations

import hashlib
import re
import time
from xml.etree import ElementTree
from pathlib import Path

import android_control
from post_detector import _parse_hierarchy_nodes
from publishing import autox_visual_identity as avi
from publishing import live_caption_verification as lcv
from publishing import mbs_identity as mbs
from publishing import meta_business_suite_attachment as attachment

EXPECTED_DESTINATIONS = {
    "Facebook Page": "Randomly Wired",
    "Instagram Business": "wiredrandomly",
}
DESTINATION_VERIFIED = "VERIFIED"
DESTINATION_UNKNOWN = "UNKNOWN"

POST_ID_RE = re.compile(
    r"(?:https?://[^\s\"'<>]*?facebook\.com/[^/\s\"'<>]+/"
    r"(?:posts|photos|captured_content)/|instagram\.com/(?:p|reel)/)"
    r"(?P<url_id>[A-Za-z0-9_-]{8,})|(?<!\d)(?P<bare_id>\d{15,})(?!\d)",
    re.IGNORECASE,
)
TRANSACTION_RE = re.compile(
    r"\b(?:transaction(?:\s*(?:id|number|reference))?|tx(?:n|id)?)"
    r"\s*[:#=\-]?\s*(?P<id>[A-Za-z0-9][A-Za-z0-9_\-]{5,})\b",
    re.IGNORECASE,
)
TIMESTAMP_RE = re.compile(
    r"\b(?:just\s+now|"
    r"\d{1,3}\s+(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|"
    r"months?|years?)\s+ago|[A-Z][a-z]{2}\s+\d{1,2}(?:,\s*\d{4})?|"
    r"\d{1,2}:\d{2}\s*(?:AM|PM)?|\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2})\b",
    re.IGNORECASE,
)

_BOUNDS_RE = re.compile(
    r"\[\s*(-?\d+)\s*,\s*(-?\d+)\s*\]\s*\[\s*(-?\d+)\s*,\s*(-?\d+)\s*\]"
)
_PUBLISH_MARKERS = (
    "published", "posted", "success", "your post", "is live", "live now",
    "shared successfully",
)
_CARD_MARKERS = (
    "post_card", "postcard", "post-card", "post_item", "postitem",
    "post_container", "feed_post",
)
_ROLE_CONTEXT = {
    "Facebook Page": (mbs.PAGE_CONTEXT, mbs.INSTAGRAM_CONTEXT),
    "Instagram Business": (mbs.INSTAGRAM_CONTEXT, ()),
}
_CAPTION_STATUSES = ("CAPTION_EXACT_MATCH", "CAPTION_EXACT_MATCH_PARAGRAPHS")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _word_text(word):
    return str(word.get("text") or "") if isinstance(word, dict) else str(word or "")


def _texts(nodes):
    texts = []
    for node in nodes or []:
        if isinstance(node, dict):
            texts.extend((str(node.get("text") or ""), str(node.get("desc") or "")))
    return texts


def _copy_evidence(source, destination, *, binary=False):
    """Copy one captured artifact into a stable file; return (path, sha256)."""
    try:
        if binary:
            raw = Path(source).read_bytes()
        else:
            if not isinstance(source, str) or not source.strip():
                return None, None
            raw = source.encode("utf-8")
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        return str(target), _sha(raw)
    except (OSError, TypeError, ValueError):
        return None, None


def capture_post_observation(*, evidence_dir, prefix="published",
                             capture_screenshot=None, capture_hierarchy=None,
                             get_words=None, get_activity=None, now=None):
    """Copy caller-captured artifacts into evidence_dir; never drive a device."""
    capture_screenshot = capture_screenshot or attachment.capture_screenshot
    capture_hierarchy = capture_hierarchy or android_control.capture_ui_hierarchy
    get_words = get_words or attachment.get_ocr_words
    get_activity = get_activity or attachment.get_foreground_activity
    try:
        captured_at = float((now or time.time)())
    except Exception:
        captured_at = None
    observation = {
        "screenshot": None, "screenshot_sha256": None,
        "hierarchy": None, "hierarchy_xml": None, "hierarchy_sha256": None,
        "captured_at": captured_at, "words": [], "activity": None,
    }
    try:
        screenshot = capture_screenshot()
    except Exception:
        screenshot = None
    if screenshot:
        path, digest = _copy_evidence(
            screenshot, Path(evidence_dir) / f"{prefix}_screenshot.png", binary=True)
        observation["screenshot"], observation["screenshot_sha256"] = path, digest
    try:
        xml = capture_hierarchy()
    except Exception:
        xml = None
    if isinstance(xml, str) and xml.strip():
        path, digest = _copy_evidence(
            xml, Path(evidence_dir) / f"{prefix}_hierarchy.xml")
        observation["hierarchy"], observation["hierarchy_xml"] = path, xml
        observation["hierarchy_sha256"] = digest
    try:
        words = get_words(observation["screenshot"])
    except Exception:
        words = []
    observation["words"] = words if isinstance(words, list) else []
    try:
        observation["activity"] = get_activity()
    except Exception:
        pass
    return observation


def _identity_nodes(nodes):
    """Copy nodes into the shape mbs_identity helpers expect."""
    enriched = []
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        copy = dict(node)
        copy.setdefault("text", "")
        copy.setdefault("desc", "")
        copy["resource_id"] = copy.get("resource_id") or copy.get("id") or ""
        copy["selected"] = bool(copy.get("selected"))
        copy["checked"] = bool(copy.get("checked"))
        copy["enabled"] = bool(copy.get("enabled", True))
        enriched.append(copy)
    return enriched


def _enriched_nodes(nodes, xml=None):
    """Add class/resource-id from XML when callers pass flat parsed nodes."""
    enriched = _identity_nodes(nodes)
    if not isinstance(xml, str) or not xml.strip():
        return enriched
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return enriched
    if root.tag != "hierarchy":
        return enriched
    metadata = {}
    for element in root.iter("node"):
        match = _BOUNDS_RE.search(element.get("bounds", ""))
        if not match:
            continue
        key = tuple(int(value) for value in match.groups())
        metadata[key] = (
            str(element.get("class") or ""), str(element.get("resource-id") or ""))
    for node in enriched:
        key = tuple(node.get(name) for name in ("left", "top", "right", "bottom"))
        if key in metadata:
            cls, resource_id = metadata[key]
            if not node.get("class"):
                node["class"] = cls
            if not node.get("resource_id"):
                node["resource_id"] = resource_id
    return enriched


def _post_publish_context(nodes, words=None):
    texts = _texts(nodes) + [_word_text(word) for word in (words or [])]
    return any(
        any(marker in mbs._norm(text) for marker in _PUBLISH_MARKERS)
        for text in texts
    )


def _combined_header(nodes, expected):
    names = [expected.get("Facebook Page"), expected.get("Instagram Business")]
    if not all(isinstance(name, str) and name for name in names):
        return None
    separator = r"(?:\s*,\s*|\s+and\s+|\s*[|/]\s*)"
    pattern = re.compile(
        "^" + separator.join(re.escape(mbs._norm(name)) for name in names) + "$",
        re.IGNORECASE,
    )
    for node in nodes:
        for raw in (node.get("text"), node.get("desc")):
            if pattern.fullmatch(mbs._norm(raw)):
                return node
    return None


def extract_destination_identity(nodes, words=None, *, expected=EXPECTED_DESTINATIONS):
    """Verify destinations from role-labelled hierarchy nodes only."""
    identity_nodes = _identity_nodes(nodes)
    ocr_texts = [mbs._norm(_word_text(word)) for word in (words or [])]
    combined = (_combined_header(identity_nodes, expected)
                if _post_publish_context(nodes, words) else None)
    result = {}
    for platform, name in expected.items():
        target = mbs._norm(name)
        ocr_hit = bool(target) and any(target in text for text in ocr_texts)
        entry = {
            "status": DESTINATION_UNKNOWN, "observed_name": None, "node": None,
            "source": None, "reason_code": "DESTINATION_NOT_VISIBLE",
        }
        role_node = combined
        if role_node is None:
            context, exclude = _ROLE_CONTEXT.get(
                platform, (tuple(str(platform).lower().split()), ()))
            candidates, matching = mbs._role_candidates(
                identity_nodes, tuple(context), tuple(exclude))
            if candidates:
                observed = next(iter(candidates))
                if len(candidates) == 1 and observed == target:
                    role_node = matching[0][0]
                    entry["observed_name"] = name
                else:
                    entry.update(
                        observed_name=observed, source="hierarchy",
                        reason_code="DESTINATION_MISMATCH",
                    )
        if role_node is not None:
            entry.update(
                status=DESTINATION_VERIFIED, observed_name=name, node=role_node,
                source="hierarchy+ocr" if ocr_hit else "hierarchy", reason_code=None,
            )
        elif entry["reason_code"] == "DESTINATION_NOT_VISIBLE":
            entry["reason_code"] = "OCR_ONLY_EVIDENCE" if ocr_hit else "DESTINATION_NOT_VISIBLE"
            entry["source"] = "ocr-only" if ocr_hit else None
        result[platform] = entry
    return result


def _post_card(nodes):
    cards = []
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        context = mbs._norm(" ".join(
            str(node.get(key) or "")
            for key in ("resource_id", "class", "class_name", "type")))
        if any(marker in context for marker in _CARD_MARKERS):
            cards.append(node)
    return cards


def _post_match(text):
    match = POST_ID_RE.search(str(text or ""))
    if not match:
        return None, None, None
    permalink = None
    if "http" in match.group(0).lower():
        url = re.search(r"https?://[^\s\"'<>]+", str(text))
        if url:
            permalink = url.group(0).rstrip(".,;)")
    return match.group("url_id") or match.group("bare_id"), permalink, match.group(0)


def extract_post_identity(nodes, words=None):
    """Find a hierarchy-backed post id/URL; OCR alone never verifies it."""
    result = {
        "status": "UNKNOWN", "post_id": None, "permalink": None,
        "source": None, "raw": None, "reason_code": None,
    }
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        for raw in (node.get("text"), node.get("desc")):
            post_id, permalink, matched = _post_match(raw)
            if post_id:
                result.update(status="FOUND", post_id=post_id, permalink=permalink,
                              source="hierarchy", raw=matched)
                return result
    for word in words or []:
        _, _, matched = _post_match(_word_text(word))
        if matched:
            result.update(source="ocr", raw=matched,
                          reason_code="OCR_ONLY_EVIDENCE")
            return result
    result["reason_code"] = (
        "POST_ID_NOT_VISIBLE" if len(_post_card(nodes)) == 1
        else "POST_ID_NOT_FOUND"
    )
    return result


def _caption_like(text, parts):
    if "\n\n" in text:
        return True
    return any(
        text == part or (len(text) >= 8 and (part.startswith(text) or text.startswith(part)))
        for part in parts
    )


def extract_visible_caption(nodes, expected_caption):
    """Accept an exact node or ordered, verbatim paragraph nodes."""
    if not isinstance(nodes, (list, tuple)) or not nodes:
        return {"status": "CAPTION_HIERARCHY_UNAVAILABLE"}
    expected = lcv._normalize(expected_caption)
    if not expected:
        return {"status": "CAPTION_NOT_EXACTLY_VISIBLE"}
    observed = []
    for node in nodes:
        if not isinstance(node, dict):
            continue
        for raw in (node.get("text"), node.get("desc")):
            text = lcv._normalize(raw)
            if text:
                observed.append(text)
    if expected in observed:
        return {"status": "CAPTION_EXACT_MATCH"}
    parts = [part for part in expected.split("\n\n") if part]
    if len(parts) > 1:
        index = 0
        for text in observed:
            if text == parts[index]:
                index += 1
                if index == len(parts):
                    return {"status": "CAPTION_EXACT_MATCH_PARAGRAPHS"}
                continue
            if _caption_like(text, parts):
                break
    return {"status": "CAPTION_NOT_EXACTLY_VISIBLE"}


def _image_bounds(nodes):
    """Return the post image region, not full-screen containers or icons.

    Published post screens expose the image as a square ``ImageView`` with a
    content thumbnail. The detail screen also has a full-page ``ImageView``
    background and small platform icons; selecting by raw area previously
    matched that background and produced a false negative. Only square-like
    nodes at least 80px per side can be the expected post image.
    """
    candidates = []
    for node in nodes or []:
        cls = str(node.get("class") or node.get("class_name") or node.get("type") or "")
        if "ImageView" not in cls:
            continue
        try:
            left, top, right, bottom = (int(node[key]) for key in
                                        ("left", "top", "right", "bottom"))
        except (KeyError, TypeError, ValueError):
            continue
        width, height = right - left, bottom - top
        if width < 80 or height < 80:
            continue
        aspect = width / height
        if aspect < 0.75 or aspect > 1.33:
            continue
        candidates.append((width * height, [left, top, right, bottom]))
    return max(candidates)[1] if candidates else None


def extract_image_association(observation, nodes, *, expected_image_path,
                              expected_image_sha256):
    """Verify the published image preview using the injected visual matcher."""
    observation = observation if isinstance(observation, dict) else {}
    result = {
        "status": "UNKNOWN", "reason_code": None, "score": None, "bounds": None,
        "expected_sha256": str(expected_image_sha256 or ""),
        "screenshot_sha256": str(observation.get("screenshot_sha256") or ""),
    }
    if not (observation.get("screenshot") and result["screenshot_sha256"]
            and result["expected_sha256"] and observation.get("hierarchy_sha256")):
        result["reason_code"] = "EVIDENCE_HASH_MISSING"
        return result
    if not isinstance(observation.get("captured_at"), (int, float)):
        result["reason_code"] = "STALE_SCREENSHOT"
        return result
    eligible = _enriched_nodes(nodes, observation.get("hierarchy_xml"))
    bounds = _image_bounds(eligible)
    result["bounds"] = bounds
    if bounds is None:
        result["reason_code"] = "IMAGE_BOUNDS_MISSING"
        return result
    request = {
        "screenshot": observation["screenshot"],
        "screenshot_sha256": observation["screenshot_sha256"],
        "captured_at": observation["captured_at"],
        "preview": {"id": "published-post", "bounds": bounds},
    }
    try:
        match = avi.match_preview(request, expected_image_path, expected_image_sha256)
    except Exception:
        result["reason_code"] = "IMAGE_MATCH_UNAVAILABLE"
        return result
    if not isinstance(match, dict):
        result["reason_code"] = "IMAGE_NOT_VERIFIED"
        return result
    score = match.get("score")
    if score is None:
        score = (match.get("best") or {}).get("score")
    try:
        result["score"] = float(score) if score is not None else None
    except (TypeError, ValueError):
        result["score"] = None
    status = match.get("status")
    if status != "PREVIEW_VERIFIED":
        result["reason_code"] = status if isinstance(status, str) and status else "IMAGE_NOT_VERIFIED"
        return result
    if result["score"] is None or result["score"] < avi.MATCH_THRESHOLD:
        result["reason_code"] = "IMAGE_SCORE_BELOW_THRESHOLD"
        return result
    result["status"] = "MATCHED"
    return result


def extract_timestamp(nodes, words=None):
    """Extract a visible timestamp, preferring hierarchy over OCR."""
    result = {"status": "UNKNOWN", "value": None, "source": None, "node": None}
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        for raw in (node.get("text"), node.get("desc")):
            match = TIMESTAMP_RE.search(str(raw or ""))
            if match:
                result.update(status="FOUND", value=match.group(0).strip(),
                              source="hierarchy", node=node)
                return result
    for word in words or []:
        match = TIMESTAMP_RE.search(_word_text(word))
        if match:
            result.update(status="FOUND", value=match.group(0).strip(), source="ocr")
            return result
    return result


def extract_transaction(nodes, words=None):
    """Extract a visible transaction reference, preferring hierarchy over OCR."""
    result = {"status": "UNKNOWN", "id": None, "source": None, "raw": None}
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        for raw in (node.get("text"), node.get("desc")):
            match = TRANSACTION_RE.search(str(raw or ""))
            if match:
                result.update(status="FOUND", id=match.group("id"),
                              source="hierarchy", raw=match.group(0).strip())
                return result
    for word in words or []:
        match = TRANSACTION_RE.search(_word_text(word))
        if match:
            result.update(status="FOUND", id=match.group("id"),
                          source="ocr", raw=match.group(0).strip())
            return result
    return result


def _screen_confirmation(nodes, words=None):
    for node in nodes or []:
        if isinstance(node, dict) and any(
            any(marker in mbs._norm(raw) for marker in _PUBLISH_MARKERS)
            for raw in (node.get("text"), node.get("desc"))
        ):
            return {"observed": True, "source": "hierarchy", "role": "corroboration_only"}
    if any(any(marker in mbs._norm(_word_text(word)) for marker in _PUBLISH_MARKERS)
           for word in (words or [])):
        return {"observed": True, "source": "ocr", "role": "corroboration_only"}
    return {"observed": False, "source": None, "role": "corroboration_only"}


def verify_published_destinations(observation, *, caption, image_path, image_sha256,
                                  expected_fingerprint=None):
    """Combine independent evidence gates; only all-gates-pass verifies."""
    observation = observation if isinstance(observation, dict) else {}
    xml = observation.get("hierarchy_xml")
    parsed = _parse_hierarchy_nodes(xml)
    if not isinstance(xml, str) or not xml.strip():
        hierarchy_parse = {"status": "UNAVAILABLE", "node_count": 0}
    elif parsed:
        hierarchy_parse = {"status": "OK", "node_count": len(parsed)}
    else:
        hierarchy_parse = {"status": "UNREADABLE", "node_count": 0}
    nodes = _enriched_nodes(parsed, xml)
    words = observation.get("words") if isinstance(observation.get("words"), list) else []

    destinations = extract_destination_identity(nodes, words)
    post = extract_post_identity(nodes, words)
    caption_result = extract_visible_caption(nodes, caption)
    image = extract_image_association(
        observation, nodes, expected_image_path=image_path,
        expected_image_sha256=image_sha256)
    timestamp = extract_timestamp(nodes, words)
    transaction = extract_transaction(nodes, words)
    confirmation = _screen_confirmation(nodes, words)
    cards = _post_card(nodes)
    post_associated = (
        post["status"] == "FOUND"
        or (len(cards) == 1 and post["reason_code"] == "POST_ID_NOT_VISIBLE")
    )
    hashes_ok = all(observation.get(key) for key in (
        "screenshot", "screenshot_sha256", "hierarchy", "hierarchy_sha256"))

    fingerprint_ok, fingerprint_reason = True, None
    if expected_fingerprint is not None:
        try:
            identity = mbs.verify_publish_identity(
                words, hierarchy_xml=xml, screen="review")
            fingerprint_ok = (identity["verified"]
                              and identity["fingerprint"] == expected_fingerprint)
            fingerprint_reason = "FINGERPRINT_MISMATCH"
        except Exception:
            fingerprint_ok, fingerprint_reason = False, "IDENTITY_CHECK_UNAVAILABLE"

    caption_ok = caption_result["status"] in _CAPTION_STATUSES
    image_ok = image["status"] == "MATCHED"
    confirmation_only = confirmation["observed"] and not (
        any(entry["status"] == DESTINATION_VERIFIED for entry in destinations.values())
        or caption_ok or image_ok or post_associated
    )
    failures = []
    if confirmation_only:
        failures.append("CONFIRMATION_ONLY")
    if not hashes_ok:
        failures.append("EVIDENCE_HASH_MISSING")
    if not fingerprint_ok:
        failures.append(fingerprint_reason)
    for entry in destinations.values():
        if entry["status"] != DESTINATION_VERIFIED:
            failures.append(entry["reason_code"] or "DESTINATION_UNKNOWN")
    if not post_associated:
        failures.append("POST_CARD_NOT_ASSOCIATED")
    if not caption_ok:
        failures.append(caption_result["status"])
    if not image_ok:
        failures.append(image["reason_code"] or "IMAGE_NOT_VERIFIED")
    status = DESTINATION_UNKNOWN if failures else DESTINATION_VERIFIED
    reason = failures[0] if failures else None

    evidence = {key: observation.get(key) for key in (
        "screenshot", "screenshot_sha256", "hierarchy", "hierarchy_sha256",
        "captured_at")}
    entries = [{
        "platform": platform,
        "expected_identity": EXPECTED_DESTINATIONS.get(platform),
        "status": status,
        "reason_code": reason,
        "destination_identity": destinations[platform],
        "post_identity": post,
        "caption": caption_result,
        "image": image,
        "timestamp": timestamp,
        "transaction": transaction,
        "screen_confirmation": confirmation,
        "evidence": evidence,
    } for platform in destinations]
    return {
        "destinations": entries,
        "all_verified": bool(entries) and all(
            entry["status"] == DESTINATION_VERIFIED for entry in entries),
        "hierarchy_parse": hierarchy_parse,
    }
