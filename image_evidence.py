"""Verified, post-scoped image-attachment evidence for X posts (XML-first).

Attachment detection uses Android accessibility XML metadata only (no OCR,
clipboard, or guessed provenance). An image is accepted only when the target
post's verified region/container proves that the original XML node belongs to
that exact post. Screenshots come from the same collection capture as the
hierarchy and are bound by paths, SHA-256 values, and a reproducible capture
signature. Every failure is explicit: VALIDATED, REJECTED, or UNVERIFIED.
"""

import hashlib
import re
import uuid
from pathlib import Path
from xml.etree import ElementTree

from xml_automation import XMLNode, is_image_attachment_node


VALIDATION_VALIDATED = "VALIDATED"
VALIDATION_REJECTED = "REJECTED"
VALIDATION_UNVERIFIED = "UNVERIFIED"

ASSOCIATION_COMMON_ANCESTOR = "common_ancestor"
ASSOCIATION_VALIDATED_REGION = "validated_region"
ASSOCIATION_NONE = "none"

_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
_HANDLE_RE = re.compile(r"@[A-Za-z0-9_]+")
_VIEWPORT_HEIGHT = 2000
_VIEWPORT_WIDTH = 1000


class ImageEvidenceError(RuntimeError):
    """Raised when an attachment crop/evidence cannot be validated."""


def _norm(value):
    return " ".join(str(value or "").strip().lower().split())


def _element_bounds(element):
    if element is None:
        return None
    match = _BOUNDS_RE.search(element.get("bounds", "") or "")
    if not match:
        return None
    return [int(value) for value in match.groups()]


def _is_viewport_bounds(bounds, viewport=None):
    """A full-screen wrapper is not post-container evidence.

    ``viewport`` is the captured screenshot's ``(width, height)``. When it is
    unavailable, the legacy display-size constants remain a conservative
    fallback; they must never be treated as proof of a post container.
    """
    if not bounds or len(bounds) != 4:
        return True
    width, height = viewport if viewport else (_VIEWPORT_WIDTH, _VIEWPORT_HEIGHT)
    return (
        bounds[0] <= 0
        and bounds[1] <= 0
        and bounds[2] >= width
        and bounds[3] >= height
    )


def _hierarchy_records(hierarchy_xml):
    """Parse original XML nodes with ancestry and raw attributes preserved."""
    if not isinstance(hierarchy_xml, str) or not hierarchy_xml.strip():
        return []
    try:
        root = ElementTree.fromstring(hierarchy_xml)
    except ElementTree.ParseError:
        return []
    if root.tag != "hierarchy":
        return []
    parents = {
        child: parent for parent in root.iter() for child in list(parent)
    }
    records = []
    for document_index, element in enumerate(root.iter("node")):
        bounds = _element_bounds(element)
        if bounds is None:
            continue
        attributes = dict(element.attrib)
        node = XMLNode(
            text=attributes.get("text", ""),
            desc=attributes.get("content-desc", ""),
            resource_id=attributes.get("resource-id", ""),
            left=bounds[0], top=bounds[1], right=bounds[2], bottom=bounds[3],
            clickable=attributes.get("clickable", ""),
            focusable=attributes.get("focusable", ""),
            enabled=attributes.get("enabled", "true"),
            selected=attributes.get("selected", ""),
            scrollable=attributes.get("scrollable", ""),
            checked=attributes.get("checked", ""),
            password=attributes.get("password", ""),
            index=attributes.get("index", ""),
            package=attributes.get("package", ""),
            class_name=attributes.get("class", ""),
        )
        ancestors = []
        current = element
        while current in parents:
            current = parents[current]
            if current.tag != "node":
                continue
            ancestors.append({
                "element": current,
                "bounds": _element_bounds(current),
                "attributes": dict(current.attrib),
            })
        records.append({
            "element": element,
            "node": node,
            "bounds": bounds,
            "attributes": attributes,
            "ancestors": ancestors,
            "document_index": document_index,
        })
    return records


def _author_handle(post):
    if not isinstance(post, dict):
        return ""
    handle = str(post.get("author_handle") or "").strip().lower()
    if handle:
        return handle
    author = str(post.get("author") or post.get("handle") or "")
    match = _HANDLE_RE.search(author)
    return match.group(0).lower() if match else ""


def _record_handles(record):
    text = f"{record['node'].text} {record['node'].desc}"
    return {match.lower() for match in _HANDLE_RE.findall(text)}


def _region_from(post, region):
    candidate = region if isinstance(region, dict) else (
        post.get("screen_region") if isinstance(post, dict) else None
    )
    if not isinstance(candidate, dict):
        return None
    try:
        return {
            "top": int(candidate["top"]),
            "bottom": int(candidate["bottom"]),
        }
    except (KeyError, TypeError, ValueError):
        return None


def _select_author(records, post, region):
    handle = _author_handle(post)
    if not handle:
        return None, ["missing target author handle"]
    matches = []
    for record in records:
        if handle not in _record_handles(record):
            continue
        if record["node"].top < region["top"] - 2:
            continue
        if record["node"].top > region["bottom"]:
            continue
        matches.append(record)
    exact = [
        record for record in matches
        if _norm(record["node"].text) == handle
        or _norm(record["node"].desc) == handle
    ]
    if len(exact) == 1:
        return exact[0], []
    if len(matches) == 1:
        return matches[0], []
    if not matches:
        return None, ["target author handle not found in verified region"]
    return None, ["ambiguous target author handle in verified region"]


def _derive_boundary(records, author, region, supplied):
    if isinstance(supplied, dict) and supplied.get("top") is not None:
        try:
            return {
                "top": int(supplied["top"]),
                "handle": supplied.get("handle"),
                "source": supplied.get("source") or "provided",
            }
        except (TypeError, ValueError):
            return None
    candidates = []
    for record in records:
        if record is author:
            continue
        if record["node"].top <= author["node"].bottom:
            continue
        if record["node"].top > region["bottom"] + 250:
            continue
        handles = set(_record_handles(record))
        handles -= set(_HANDLE_RE.findall(str(author["node"].text).lower()))
        for handle in sorted(handles):
            candidates.append({
                "top": record["node"].top,
                "handle": handle,
                "source": "hierarchy",
            })
    if not candidates:
        return None
    return min(candidates, key=lambda item: item["top"])


def _body_records(records, author, region, boundary_top, post):
    expected = _norm(post.get("text") if isinstance(post, dict) else None)
    body = []
    for record in records:
        if record is author:
            continue
        text = str(record["node"].text or "").strip()
        if not text:
            continue
        if record["node"].top <= author["node"].bottom:
            continue
        if record["node"].top < region["top"] or record["node"].top >= region["bottom"]:
            continue
        if boundary_top is not None and record["node"].top >= boundary_top:
            continue
        if _record_handles(record) or text.startswith("·"):
            continue
        lowered = text.lower()
        if "show more" in lowered or "view more" in lowered:
            continue
        if expected and len(expected) >= 20:
            if _norm(text)[:20] not in expected and expected[:20] not in _norm(text):
                continue
        body.append(record)
    return body


def _contains(bounds, other):
    return (
        bounds is not None and other is not None
        and bounds[0] <= other[0]
        and bounds[1] <= other[1]
        and bounds[2] >= other[2]
        and bounds[3] >= other[3]
    )


def _other_author_inside(records, author, bounds):
    handle = _author_handle({})
    target = _author_handle(author.get("post") or {})
    for record in records:
        if record is author:
            continue
        if not _contains(bounds, record["bounds"]):
            continue
        if _record_handles(record) - {target, handle}:
            return True
    return False


def _resolve_target(records, post, region, supplied_boundary, viewport=None):
    """Resolve the author, body, boundary, and container for one post."""
    reasons = []
    if not records:
        return None, ["empty or malformed hierarchy XML"]
    if region is None:
        return None, ["missing validated target post region"]
    author, why = _select_author(records, post, region)
    if author is None:
        return None, why
    boundary = _derive_boundary(records, author, region, supplied_boundary)
    boundary_top = boundary.get("top") if boundary else None
    if boundary_top is not None and boundary_top <= author["node"].bottom:
        return None, ["next-author boundary precedes the target author"]
    body = _body_records(records, author, region, boundary_top, post)
    if not body:
        return None, ["target post body cannot be located in the hierarchy"]
    body_bottom = max(record["node"].bottom for record in body)

    limit = region["bottom"] + 2
    if boundary_top is not None:
        limit = min(limit, boundary_top + 2)
    candidates = []
    for ancestor in author["ancestors"]:
        bounds = ancestor["bounds"]
        if bounds is None or _is_viewport_bounds(bounds, viewport):
            continue
        if bounds[1] > region["top"] or bounds[3] < author["node"].bottom:
            continue
        if bounds[3] < body_bottom or bounds[3] > limit:
            continue
        if _other_author_inside(records, author, bounds):
            continue
        if not all(_contains(bounds, rec["bounds"]) for rec in body):
            continue
        candidates.append(ancestor)
    method = ASSOCIATION_COMMON_ANCESTOR
    container = min(
        candidates,
        key=lambda item: (item["bounds"][2] - item["bounds"][0])
        * (item["bounds"][3] - item["bounds"][1]),
        default=None,
    )
    if container is None:
        # Explicit-region fallback is allowed only when the validated region
        # itself contains the author and all text, is not viewport-sized, and
        # no adjacent author can be inside it.
        viewport_width = viewport[0] if viewport else 1080
        region_bounds = [
            0, region["top"], viewport_width, min(region["bottom"], limit)
        ]
        if (
            _is_viewport_bounds(region_bounds, viewport)
            or region_bounds[1] > author["node"].top
            or region_bounds[3] < body_bottom
            or _other_author_inside(records, author, region_bounds)
        ):
            return None, ["missing or ambiguous target post container"]
        # Explicit bounds are never enough by themselves: the author, body,
        # and image must still share a real non-viewport XML subtree.
        shared = min(
            (
                ancestor for ancestor in author["ancestors"]
                if not _is_viewport_bounds(ancestor["bounds"], viewport)
                and _contains(ancestor["bounds"], author["bounds"])
                and all(
                    _contains(ancestor["bounds"], item["bounds"])
                    for item in body
                )
            ),
            key=lambda item: (
                (item["bounds"][2] - item["bounds"][0])
                * (item["bounds"][3] - item["bounds"][1])
            ),
            default=None,
        )
        if shared is None:
            return None, ["missing or ambiguous target post container"]
        container = {
            "bounds": region_bounds,
            "attributes": {},
            "element": shared["element"],
        }
        method = ASSOCIATION_VALIDATED_REGION

    container_attrs = dict(container.get("attributes") or {})
    container_element = container.get("element")
    ancestor_path = []
    if container_element is not None:
        start = next(
            (
                index for index, item in enumerate(author["ancestors"])
                if item["element"] is container_element
            ),
            len(author["ancestors"]),
        )
        ancestor_path = [
            {
                "bounds": list(item["bounds"]) if item["bounds"] else None,
                "class": item["attributes"].get("class"),
                "resource_id": item["attributes"].get("resource-id"),
                "index": item["attributes"].get("index"),
            }
            for item in author["ancestors"][start:]
        ]
    proof = {
        "method": method,
        "status": "SAME_POST_CONTAINER",
        "bounds": list(container["bounds"]),
        "raw_bounds": container_attrs.get("bounds"),
        "resource_id": container_attrs.get("resource-id"),
        "class": container_attrs.get("class"),
        "node_index": container_attrs.get("index"),
        "document_index": container.get("document_index"),
        "ancestor_path": ancestor_path,
        "region": dict(region),
        "evidence_source": "hierarchy",
        "boundary_top": boundary_top,
        "boundary_handle": boundary.get("handle") if boundary else None,
        "boundary_source": boundary.get("source") if boundary else None,
        "author_handle": _author_handle(post),
        "author_bounds": list(author["bounds"]),
        "body_bounds": [list(record["bounds"]) for record in body],
        "container_attributes": container_attrs,
        "viewport": list(viewport) if viewport else None,
    }
    if reasons:
        return None, reasons
    return {
        "author": author,
        "body": body,
        "body_bottom": body_bottom,
        "container": container,
        "boundary": boundary,
        "method": method,
        "proof": proof,
    }, []


def _is_author_avatar(record, author, post):
    node = record["node"]
    author_text = _norm(post.get("author")) if isinstance(post, dict) else ""
    desc = _norm(node.desc or node.text)
    lowered = " ".join([
        node.resource_id, node.desc, node.text, node.class_name
    ]).lower()
    if "avatar" in lowered or ("profile" in lowered and "image" in lowered):
        return True
    is_image = "image" in node.class_name.lower()
    if desc and desc in author_text.split() and is_image:
        return True
    # The X avatar column sits immediately left of the author handle row.
    if (
        is_image
        and node.right <= author["node"].left + 10
        and abs(node.top - author["node"].top) <= 40
    ):
        return True
    return False


def _dedupe_key(record):
    """Identity of the original XML node, ignoring serializer `index` noise."""
    attributes = {
        key: value for key, value in record["attributes"].items()
        if key not in {"index", "document_index"}
    }
    return (
        tuple(record["bounds"]),
        _norm(record["node"].text),
        _norm(record["node"].desc),
        record["node"].resource_id,
        record["node"].class_name,
        record["node"].package,
        tuple(sorted(attributes.items())),
    )


def evaluate_attachment_nodes(hierarchy_xml, post=None, *, region=None,
                              boundary=None, viewport=None):
    """Return one explicit decision per unique image-like XML node.

    Decisions carry the original node and attributes; only nodes proved to be
    inside the target post's verified container are VALIDATED.
    """
    post = post if isinstance(post, dict) else {}
    records = _hierarchy_records(hierarchy_xml)
    if not records:
        return []
    explicit_region = _region_from(post, region)
    target, why = _resolve_target(
        records, post, explicit_region, boundary, viewport
    )
    image_like = []
    for record in records:
        ok, _reason = is_image_attachment_node(record["node"])
        if ok:
            image_like.append(record)

    decisions = []
    seen = {}
    for record in image_like:
        key = _dedupe_key(record)
        if key in seen:
            seen[key]["duplicate_count"] += 1
            continue
        reasons = []
        association = ASSOCIATION_NONE
        proof = None
        if target is None:
            validation = VALIDATION_UNVERIFIED if not explicit_region else VALIDATION_REJECTED
            reasons.extend(why or ["target post association is not proven"])
        else:
            reasons = list(why)
            bounds = record["bounds"]
            container = target["container"]["bounds"]
            container_element = target["container"].get("element")
            in_target_subtree = (
                container_element is None
                or any(
                    ancestor["element"] is container_element
                    for ancestor in record["ancestors"]
                )
            )
            if _is_author_avatar(record, target["author"], post):
                reasons.append("author avatar is not post media")
            elif target["boundary"] and bounds[1] >= target["boundary"]["top"]:
                reasons.append("attachment node at or below next-author boundary")
            elif not _contains(container, bounds):
                reasons.append("attachment node outside target post container")
            elif not in_target_subtree:
                reasons.append("attachment node outside target post XML subtree")
            elif explicit_region and (
                bounds[1] < explicit_region["top"]
                or bounds[3] > explicit_region["bottom"]
            ):
                reasons.append("attachment node outside validated post region")
            else:
                association = target["method"]
                proof = dict(target["proof"])
                boundary_note = ""
                if target["boundary"]:
                    boundary_note = (
                        "; below next-author boundary "
                        f"{target['boundary']['top']}"
                    )
                reasons.append(
                    f"attachment node inside verified {association} bounds "
                    f"{container} within post region "
                    f"{target['proof']['region']}{boundary_note}"
                )
            validation = (
                VALIDATION_VALIDATED if association != ASSOCIATION_NONE
                else VALIDATION_REJECTED
            )
        decision = {
            "node": record["node"],
            "attributes": dict(record["attributes"]),
            "bounds": list(record["bounds"]),
            "validation": validation,
            "association": association,
            "association_proof": proof,
            "reasons": reasons,
            "duplicate_count": 1,
            "document_index": record["document_index"],
        }
        seen[key] = decision
        decisions.append(decision)
    return decisions


def find_attachment_nodes(hierarchy_xml, post=None, *, region=None,
                          boundary=None, viewport=None):
    """Return ``(node, decision)`` pairs validated to the target post only."""
    decisions = evaluate_attachment_nodes(
        hierarchy_xml, post, region=region, boundary=boundary,
        viewport=viewport,
    )
    return [
        (decision["node"], decision)
        for decision in decisions
        if decision["validation"] == VALIDATION_VALIDATED
    ]


def _capture_signature(session):
    """Bind hierarchy, screenshot, label, and capture session into one digest."""
    if not isinstance(session, dict):
        return None
    required = (
        "hierarchy_path", "hierarchy_sha256",
        "screenshot_path", "screenshot_sha256",
    )
    if any(not session.get(key) for key in required):
        return None
    parts = [
        str(session.get("capture_session_id") or session.get("id") or ""),
        str(session.get("capture_label") or ""),
        str(session["hierarchy_path"]),
        str(session["hierarchy_sha256"]),
        str(session["screenshot_path"]),
        str(session["screenshot_sha256"]),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def image_dimensions(path):
    """Return the validated screenshot's ``(width, height)``."""
    return _validate_image(Path(path))


def _validate_image(path):
    """Validate a PNG/JPEG/GIF via PIL without decoding pixels aggressively."""
    try:
        from PIL import Image
    except ImportError as error:
        raise ImageEvidenceError(
            "PIL is required for image evidence validation."
        ) from error
    try:
        with Image.open(path) as image:
            width, height = image.size
            image.verify()
    except Exception as error:
        raise ImageEvidenceError(
            f"invalid image file {path}: {error}"
        ) from error
    return width, height


def _detect_mime(path):
    with open(path, "rb") as handle:
        header = handle.read(12)
    if header[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if header[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if header[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if header[:2] == b"BM":
        return "image/bmp"
    if header[:4] in (b"II*\x00", b"MM\x00*"):
        return "image/tiff"
    return None


def crop_to_bounds(screenshot_path, bounds, out_dir, name,
                    margin_px=2, min_area_px=100):
    """Crop a screenshot to verified XML bounds.

    bounds: (left, top, right, bottom). The crop is shrunk by margin_px and
    validated against the screen display size; small/zero crops are rejected.
    Returns (path, metadata_dict).
    """
    screenshot = Path(screenshot_path)
    if not screenshot.is_file():
        raise ImageEvidenceError(f"screenshot missing: {screenshot}")
    left, top, right, bottom = bounds
    width, height = _validate_image(screenshot)
    if right <= left or bottom <= top:
        raise ImageEvidenceError(f"invalid bounds: {bounds}")
    if left < 0 or top < 0 or right > width or bottom > height:
        raise ImageEvidenceError(
            f"bounds outside screenshot {width}x{height}: {bounds}"
        )
    crop_left = max(0, left + margin_px)
    crop_top = max(0, top + margin_px)
    crop_right = min(width, right - margin_px)
    crop_bottom = min(height, bottom - margin_px)
    if crop_right <= crop_left or crop_bottom <= crop_top:
        crop_left, crop_top, crop_right, crop_bottom = (
            max(0, left), max(0, top), min(width, right), min(height, bottom)
        )
    if crop_right - crop_left <= 0 or crop_bottom - crop_top <= 0:
        raise ImageEvidenceError(f"crop collapses to zero: {bounds}")
    crop_area = (crop_right - crop_left) * (crop_bottom - crop_top)
    if crop_area < min_area_px:
        raise ImageEvidenceError(
            f"crop area below minimum ({min_area_px}): {crop_area} at {bounds}"
        )
    try:
        from PIL import Image
    except ImportError as error:
        raise ImageEvidenceError("PIL required.") from error
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name))[:80] or "image"
    out_path = out_dir / f"{safe_name}_{uuid.uuid4().hex[:8]}.png"
    try:
        with Image.open(screenshot) as image:
            cropped = image.crop((crop_left, crop_top, crop_right, crop_bottom))
            cropped.load()
            cropped.save(out_path, format="PNG")
    except Exception as error:
        raise ImageEvidenceError(
            f"crop save failed: {error}"
        ) from error
    crop_w, crop_h = _validate_image(out_path)
    digest = hashlib.sha256(out_path.read_bytes()).hexdigest()
    meta = {
        "path": str(out_path),
        "mime_type": "image/png",
        "width": crop_w,
        "height": crop_h,
        "source_bounds": list(bounds),
        "effective_bounds": [crop_left, crop_top, crop_right, crop_bottom],
        "margin_px": margin_px,
        "sha256": digest,
        "detected_mime": _detect_mime(out_path),
        "validated": True,
    }
    if meta["detected_mime"] != "image/png":
        raise ImageEvidenceError(
            f"crop MIME mismatch: {meta['detected_mime']}"
        )
    return out_path, meta


def build_image_evidence_record(post, node, crop_path, meta, session,
                                decision=None, attributes=None):
    """Assemble a traceable image-evidence record with explicit validation."""
    post = post if isinstance(post, dict) else {}
    session = session if isinstance(session, dict) else {}
    decision = decision if isinstance(decision, dict) else {}
    reasons = list(decision.get("reasons") or [])
    validation = decision.get("validation") or VALIDATION_UNVERIFIED
    association = (
        decision.get("association") or ASSOCIATION_NONE
        if validation == VALIDATION_VALIDATED else ASSOCIATION_NONE
    )
    candidate_id = post.get("candidate_id")
    fingerprint = post.get("fingerprint")
    if not candidate_id or not fingerprint:
        validation = VALIDATION_UNVERIFIED
        reasons.append("missing candidate identity or fingerprint")
    signature = _capture_signature(session)
    if not signature:
        validation = VALIDATION_UNVERIFIED
        reasons.append("incomplete hierarchy/screenshot capture provenance")
    if validation != VALIDATION_VALIDATED:
        association = ASSOCIATION_NONE
    association_proof = (
        dict(decision.get("association_proof") or {})
        if validation == VALIDATION_VALIDATED else None
    )
    node_dict = node.normalized()
    raw_attributes = dict(attributes or decision.get("attributes") or {})
    node_dict["attributes"] = raw_attributes
    return {
        "id": f"image_{session.get('id', 'session')}_{uuid.uuid4().hex[:8]}",
        "post_id": candidate_id,
        "candidate_id": candidate_id,
        "fingerprint": fingerprint,
        "author": post.get("author"),
        "author_handle": _author_handle(post),
        "capture_session": session.get("id"),
        "capture_session_id": session.get("capture_session_id") or session.get("id"),
        "capture_label": session.get("capture_label"),
        "capture_session_start": session.get("started_at"),
        "hierarchy_path": session.get("hierarchy_path"),
        "hierarchy_sha256": session.get("hierarchy_sha256"),
        "screenshot_path": session.get("screenshot_path"),
        "screenshot_sha256": session.get("screenshot_sha256"),
        "capture_signature": signature,
        "capture_correspondence": {
            "capture_label": session.get("capture_label"),
            "capture_session_id": session.get("capture_session_id") or session.get("id"),
            "signature": signature,
            "viewport": (
                list(session["viewport"])
                if session.get("viewport") else None
            ),
            "verified": bool(signature),
        },
        "node": node_dict,
        "crop": meta,
        "association": association,
        "association_proof": association_proof,
        "duplicate_count": int(decision.get("duplicate_count") or 1),
        "validation": validation,
        "reasons": reasons,
    }


def _sha256_file(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def is_verified_image_evidence(record, post=None):
    """Re-check every provenance requirement without trusting stored labels."""
    reasons = []
    if not isinstance(record, dict):
        return False, ["missing image-evidence record"]
    if record.get("validation") != VALIDATION_VALIDATED:
        reasons.append("image evidence is not VALIDATED")
    if record.get("association") not in {
        ASSOCIATION_COMMON_ANCESTOR, ASSOCIATION_VALIDATED_REGION
    }:
        reasons.append("missing verified association method")
    if isinstance(post, dict):
        expected_id = post.get("candidate_id")
        expected_fp = post.get("fingerprint")
        if expected_id and record.get("post_id") != expected_id:
            reasons.append("candidate identity mismatch")
        if expected_fp and record.get("fingerprint") != expected_fp:
            reasons.append("candidate fingerprint mismatch")
    if not record.get("post_id") or not record.get("fingerprint"):
        reasons.append("missing candidate identity/fingerprint")

    hierarchy_path = record.get("hierarchy_path")
    screenshot_path = record.get("screenshot_path")
    if not hierarchy_path or not record.get("hierarchy_sha256"):
        reasons.append("missing hierarchy path or SHA-256")
    elif _sha256_file(hierarchy_path) != record["hierarchy_sha256"]:
        reasons.append("hierarchy SHA-256 mismatch")
    if not screenshot_path or not record.get("screenshot_sha256"):
        reasons.append("missing screenshot path or SHA-256")
    elif _sha256_file(screenshot_path) != record["screenshot_sha256"]:
        reasons.append("screenshot SHA-256 mismatch")
    actual_viewport = None
    if screenshot_path:
        try:
            actual_viewport = image_dimensions(screenshot_path)
        except Exception as error:
            reasons.append(
                f"screenshot viewport unavailable: {type(error).__name__}"
            )

    expected_signature = _capture_signature(record)
    if not expected_signature or expected_signature != record.get("capture_signature"):
        reasons.append("hierarchy/screenshot capture correspondence mismatch")
    correspondence = record.get("capture_correspondence") or {}
    if correspondence.get("signature") != record.get("capture_signature"):
        reasons.append("capture correspondence signature mismatch")

    node = record.get("node") or {}
    bounds = node.get("bounds")
    if (
        not isinstance(bounds, list) or len(bounds) != 4
        or not all(isinstance(value, int) for value in bounds)
    ):
        reasons.append("missing original attachment-node bounds")
    attributes = node.get("attributes")
    if not isinstance(attributes, dict) or not attributes.get("bounds"):
        reasons.append("missing original XML-node attributes")
    elif bounds and attributes.get("bounds") != (
        f"[{bounds[0]},{bounds[1]}][{bounds[2]},{bounds[3]}]"
    ):
        reasons.append("node attributes/bounds mismatch")

    proof = record.get("association_proof") or {}
    if not proof.get("bounds") or not proof.get("region"):
        reasons.append("missing target post association proof")
    elif proof.get("status") != "SAME_POST_CONTAINER":
        reasons.append("association proof is not SAME_POST_CONTAINER")
    proof_viewport = proof.get("viewport")
    if not proof_viewport:
        reasons.append("missing screenshot viewport in association proof")
    elif actual_viewport and list(proof_viewport) != list(actual_viewport):
        reasons.append("association proof viewport does not match screenshot")
    if not any(
        "inside verified" in str(item).lower()
        for item in (record.get("reasons") or [])
    ):
        reasons.append("missing reproducible acceptance reason")

    # Re-derive association from the exact hierarchy file named by this
    # record. A stored proof label alone is never authority.
    if hierarchy_path and bounds and proof.get("bounds"):
        try:
            hierarchy_xml = Path(hierarchy_path).read_text(encoding="utf-8")
            comparison_post = dict(post) if isinstance(post, dict) else {}
            # Callers may bind identity only (export/index list mode). Fill the
            # association context from the record itself, but never override
            # identity values the caller supplied.
            for key, value in (
                ("candidate_id", record.get("post_id")),
                ("fingerprint", record.get("fingerprint")),
                ("author", record.get("author")),
                ("author_handle", record.get("author_handle")),
            ):
                comparison_post.setdefault(key, value)
            # The association proof pins the exact screen region used by the
            # capture. A later full-post expansion may update the candidate's
            # screen_region; that must not invalidate original media proof.
            comparison_post["screen_region"] = dict(
                proof.get("region")
                or comparison_post.get("screen_region")
                or {}
            )
            recheck = evaluate_attachment_nodes(
                hierarchy_xml, comparison_post,
                boundary={
                    "top": proof.get("boundary_top"),
                    "handle": proof.get("boundary_handle"),
                    "source": proof.get("boundary_source"),
                } if proof.get("boundary_top") is not None else None,
                viewport=tuple(actual_viewport) if actual_viewport else (
                    tuple(proof_viewport) if proof_viewport else None
                ),
            )
            revalidated = any(
                item["validation"] == VALIDATION_VALIDATED
                and item["bounds"] == bounds
                and item["association"] == record.get("association")
                and (item["association_proof"] or {}).get("bounds")
                == proof.get("bounds")
                for item in recheck
            )
        except (OSError, UnicodeError, ValueError, TypeError):
            revalidated = False
        if not revalidated:
            reasons.append("hierarchy association recheck failed")

    crop = record.get("crop") or {}
    if crop.get("validated") is not True or not crop.get("sha256"):
        reasons.append("crop validation/SHA-256 missing")
    elif crop.get("path") and _sha256_file(crop["path"]) != crop["sha256"]:
        reasons.append("crop SHA-256 mismatch")

    return not reasons, reasons


def image_evidence_gate(candidate):
    """Fail closed when a candidate carries any invalid image evidence."""
    if not isinstance(candidate, dict):
        return False, ["missing candidate record"]
    records = candidate.get("image_evidence") or []
    if not records:
        return True, []
    if not isinstance(records, list):
        return False, ["malformed image_evidence"]
    reasons = []
    for index, record in enumerate(records):
        ok, why = is_verified_image_evidence(record, candidate)
        if not ok:
            reasons.append(f"image_evidence[{index}]: {'; '.join(why)}")
    return not reasons, reasons
