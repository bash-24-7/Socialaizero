"""Capture, verify and stitch a full X post from overlapping screenshots.

No device calls or OCR are performed at import time. ``capture_screen``,
``scroll``, ``extract_words``, ``capture_hierarchy`` and ``expand`` are
injectable so callers (and tests) supply the evidence. Screenshots that are
actually captured are copied byte-for-byte into a work directory and never
modified; stitching is a separate derived artifact built only from
confidently matched OCR/text anchors.

Statuses
--------
CAPTURE_FAILED, CAPTURE_IN_PROGRESS, CAPTURE_COMPLETE_SINGLE_SCREEN,
CAPTURE_COMPLETE_MULTISCREEN, STITCH_VERIFIED, STITCH_UNVERIFIED, TRUNCATED,
NEEDS_REVIEW. The top-level ``status`` holds the strongest claim we can prove;
``capture_status`` and ``stitch_status`` carry the component outcomes.

Completion rules
----------------
A post is never promoted from screen count or scroll success alone. Promotion
requires the beginning and the verified end of the post, a verified overlap
between every adjacent screen, no missing/duplicated sections, no adjacent
post inside the captured region, and a full text obtained from the hierarchy
(``capture["text"]``). A collapsed ``Show more`` post must be expanded once
through the injected expander; before expansion the collapsed screens are
preserved as immutable evidence.
"""

import difflib
import hashlib
import re
import tempfile
from pathlib import Path
from xml.etree import ElementTree

from PIL import Image


CAPTURE_IN_PROGRESS = "CAPTURE_IN_PROGRESS"
CAPTURE_COMPLETE_SINGLE_SCREEN = "CAPTURE_COMPLETE_SINGLE_SCREEN"
CAPTURE_COMPLETE_MULTISCREEN = "CAPTURE_COMPLETE_MULTISCREEN"
CAPTURE_COMPLETE_VERIFIED = "CAPTURE_COMPLETE_VERIFIED"
STITCH_VERIFIED = "STITCH_VERIFIED"
STITCH_UNVERIFIED = "STITCH_UNVERIFIED"
TRUNCATED = "TRUNCATED"
NEEDS_REVIEW = "NEEDS_REVIEW"
CAPTURE_FAILED = "CAPTURE_FAILED"

BOUNDARY_POST = "post_boundary"
BOUNDARY_END_MARKER = "end_marker_captured"
BOUNDARY_NO_FURTHER = "no_further_content"
CONTINUITY_LOST = "continuity_lost"

_ANCHOR_SIMILARITY = 0.82
_PREV_ANCHOR_MIN_RATIO = 0.25
_NEXT_ANCHOR_MAX_RATIO = 0.45
_ANCHOR_MARGIN = 6
_LINE_TOLERANCE = 22
_MIN_ANCHOR_CHARS = 20
_MAX_EDGE_SKEW = 4
_HANDLE_RE = re.compile(r"@[A-Za-z][A-Za-z0-9_]{0,30}")
_AGE_RE = re.compile(
    r"(?:^|\s)[·•\-]?\s*\d+(?:\.\d+)?\s*[smhdw]\b", re.IGNORECASE
)
_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
_MULTI_HIERARCHY_SOURCE = "hierarchy-multi-node"
_HIERARCHY_MORE_RE = re.compile(r"\b(?:show|view)\s+more\b", re.IGNORECASE)
_HIERARCHY_ENGAGEMENT_DESCS = {
    "reply", "repost", "like", "impressions",
}


class _CaptureError(RuntimeError):
    pass


class _HashMismatch(_CaptureError):
    pass


class _DimensionMismatch(_CaptureError):
    pass


def _default_capture_screen():
    from android_control import capture_screen
    return capture_screen()


def _default_scroll(*args, **kwargs):
    from android_control import scroll_x_results
    return scroll_x_results(*args, **kwargs)


def _default_extract_words(path):
    from post_detector import extract_words
    return extract_words(path)


def _prepare_dir(temp_dir):
    if temp_dir is None:
        return Path(tempfile.mkdtemp(prefix="full_post_"))
    path = Path(temp_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _normalized(text):
    return " ".join(re.findall(r"[a-z0-9]+", str(text).lower()))


def _lines_from_words(words):
    """Group OCR words into lines using the same geometry as post_detector."""
    if not isinstance(words, (list, tuple)):
        raise _CaptureError("extract_words returned non-list data")
    ordered = sorted(
        words,
        key=lambda w: (float(w.get("top", 0)), float(w.get("left", 0))),
    )
    groups = []
    for word in ordered:
        if not isinstance(word, dict) or "text" not in word:
            raise _CaptureError("malformed OCR word")
        target = None
        for candidate in reversed(groups[-4:]):
            if abs(candidate["top"] - float(word.get("top", 0))) <= _LINE_TOLERANCE:
                target = candidate
                break
        if target is None:
            target = {"top": float(word.get("top", 0)), "words": []}
            groups.append(target)
        target["words"].append(word)

    lines = []
    for group in groups:
        group["words"].sort(key=lambda w: float(w.get("left", 0)))
        tops = [float(w.get("top", 0)) for w in group["words"]]
        bottoms = [
            float(w.get("top", 0)) + float(w.get("height", 0))
            for w in group["words"]
        ]
        lines.append({
            "top": min(tops),
            "bottom": max(bottoms),
            "height": max(bottoms) - min(tops),
            "text": " ".join(str(w.get("text", "")).strip()
                             for w in group["words"] if str(w.get("text", "")).strip()),
            "words": group["words"],
        })
    return sorted(lines, key=lambda line: line["top"])


def _line_similarity(first, second):
    a = _normalized(first.get("text", ""))
    b = _normalized(second.get("text", ""))
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _confident_line(line, threshold=60):
    words = [
        word for word in line.get("words", [])
        if _normalized(word.get("text", ""))
    ]
    if not words:
        words = list(line.get("words", []))
    if not words:
        return False
    return all(
        float(w.get("confidence", 0)) >= threshold for w in words
    )


def _confident_pair(first, second):
    return _confident_line(first) and _confident_line(second)


def _author_handles(post):
    values = [post.get("author_handle"), post.get("author")]
    values.extend(post.get("authors") or [])
    quoted = post.get("quoted_post") or {}
    if isinstance(quoted, dict):
        values.extend([quoted.get("author_handle"), quoted.get("author")])
    handles = set()
    for value in values:
        for handle in _HANDLE_RE.findall(str(value or "")):
            handles.add(handle.lower())
    return handles


def _header_handle(line):
    """Return the handle when a line looks like an X post header.

    Live OCR renders headers as ``Name @handle · age`` (sometimes the name
    or the middle dot is lost). Requiring both a handle and an age token is
    deliberately conservative: body mentions such as ``Replying to
    @RohanArun`` carry no age and must not become boundaries/contamination.
    """
    text = str(line.get("text", "") or "").strip()
    if not text:
        return None
    handles = _HANDLE_RE.findall(text)
    if not handles:
        return None
    if not _AGE_RE.search(text):
        return None
    return handles[0]


def _is_edge_line(line, height, margin=24):
    """True for OCR lines clipped by the top/bottom of the viewport."""
    return (
        float(line.get("top", 0)) < margin
        or float(line.get("bottom", 0)) > float(height) - margin
    )


def _find_overlap(prev_lines, next_lines, prev_height, next_height, min_lines,
                  max_edge_skew=_MAX_EDGE_SKEW):
    """Find a suffix of prev matching a prefix of next, with geometry proof.

    A small number of clipped lines at the bottom of ``prev`` (or the top of
    ``next``) may be skipped. Live evidence: the previous screen ended with a
    partially visible next-post header that OCR could not match, which made a
    perfectly valid overlap fail and forced ``STITCH_UNVERIFIED``.
    """
    prev = [line for line in prev_lines if line["text"].strip()]
    nxt = [line for line in next_lines if line["text"].strip()]
    if len(prev) < min_lines or len(nxt) <= min_lines:
        return None

    for end_prev in range(len(prev), min_lines - 1, -1):
        skipped_prev = len(prev) - end_prev
        if skipped_prev > max_edge_skew:
            break
        for start_next in range(0, min(3, max(1, len(nxt) - min_lines + 1))):
            skipped_next = start_next
            if skipped_next > max_edge_skew:
                continue
            max_lines = min(end_prev, len(nxt) - start_next)
            for count in range(max_lines, min_lines - 1, -1):
                prev_slice = prev[end_prev - count:end_prev]
                next_slice = nxt[start_next:start_next + count]
                scores = [
                    _line_similarity(a, b)
                    for a, b in zip(prev_slice, next_slice)
                ]
                if min(scores) < _ANCHOR_SIMILARITY:
                    continue
                if not all(
                    _confident_pair(a, b)
                    for a, b in zip(prev_slice, next_slice)
                ):
                    continue
                if sum(len(line["text"]) for line in prev_slice) < _MIN_ANCHOR_CHARS:
                    continue

                # Geometry proof: the repeated text must sit near the bottom
                # of the earlier screen and near the top of the later screen.
                if prev_slice[-1]["top"] < prev_height * _PREV_ANCHOR_MIN_RATIO:
                    continue
                if next_slice[0]["top"] > next_height * _NEXT_ANCHOR_MAX_RATIO:
                    continue

                after = start_next + count
                if after >= len(nxt):
                    # No proven "first new line" -> cannot crop safely.
                    continue

                scroll_delta = (
                    float(prev_slice[0]["top"])
                    - float(next_slice[0]["top"])
                )
                if scroll_delta < 0 or scroll_delta > prev_height * 0.95:
                    continue

                cut_y = max(0, nxt[after]["top"] - _ANCHOR_MARGIN)
                bottom_y = min(
                    prev_height,
                    prev_slice[-1]["bottom"] + _ANCHOR_MARGIN,
                )
                if bottom_y <= 0 or cut_y >= next_height:
                    continue
                if cut_y >= next_height - _ANCHOR_MARGIN:
                    continue

                return {
                    "count": count,
                    "start_next": start_next,
                    "skipped_prev": skipped_prev,
                    "skipped_next": skipped_next,
                    "scores": scores,
                    "matched_text": " | ".join(
                        line["text"] for line in prev_slice
                    ),
                    "cut_y": cut_y,
                    "bottom_y": bottom_y,
                    "scroll_delta": scroll_delta,
                }
    return None


def _matches_post_tail(prefix, post):
    known = _normalized(post.get("text", ""))
    candidate = _normalized(prefix)
    if not known or not candidate:
        return False
    if known.endswith(candidate):
        return True
    known_tokens = known.split()
    candidate_tokens = candidate.split()
    count = min(len(candidate_tokens), 10)
    if count < 3:
        return False
    first = " ".join(known_tokens[-count:])
    second = " ".join(candidate_tokens[-count:])
    return difflib.SequenceMatcher(None, first, second).ratio() >= 0.80


def _control_from_line(line, post):
    """Return an exact Show more control from a post line, or None.

    X renders long posts with the expansion control inside the post's text
    node (``... a new Lean 4 Show more``). The hierarchy exposes no separate
    bounds for it, so the OCR word boxes are the only safe tap target. The
    trailing two tokens must be exactly ``show`` ``more`` and the preceding
    text must match the known post tail; that proves this is the selected
    post's control, not a preceding post's control.
    """
    text = str(line.get("text", "") or "").strip()
    words = [
        w for w in line.get("words", [])
        if str(w.get("text", "")).strip()
    ]
    tokens = [str(w.get("text", "")).strip().lower() for w in words]
    if not tokens:
        return None
    if not _confident_line(line, threshold=70):
        return None

    if len(tokens) == 2 and tokens == ["show", "more"]:
        show, more = words
        return {
            "text": "Show more",
            "source": "ocr-standalone",
            "line_text": text,
            "left": int(min(show.get("left", 0), more.get("left", 0))),
            "top": int(min(show.get("top", 0), more.get("top", 0))),
            "right": int(max(
                show.get("left", 0) + show.get("width", 0),
                more.get("left", 0) + more.get("width", 0),
            )),
            "bottom": int(max(
                show.get("top", 0) + show.get("height", 0),
                more.get("top", 0) + more.get("height", 0),
            )),
            "confidence": min(
                float(w.get("confidence", 0)) for w in words
            ),
        }

    if len(tokens) >= 3 and tokens[-2:] == ["show", "more"]:
        prefix = " ".join(tokens[:-2])
        if not _matches_post_tail(prefix, post):
            return None
        show, more = words[-2], words[-1]
        return {
            "text": "Show more",
            "source": "ocr-inline",
            "line_text": text,
            "left": int(min(show.get("left", 0), more.get("left", 0))),
            "top": int(min(show.get("top", 0), more.get("top", 0))),
            "right": int(max(
                show.get("left", 0) + show.get("width", 0),
                more.get("left", 0) + more.get("width", 0),
            )),
            "bottom": int(max(
                show.get("top", 0) + show.get("height", 0),
                more.get("top", 0) + more.get("height", 0),
            )),
            "confidence": min(
                float(w.get("confidence", 0)) for w in words[-2:]
            ),
        }
    return None


def _scan_controls(lines, post, state, start=0, end=None, height=None):
    """Detect the exact Show more control, and reject View more / ambiguity.

    Only the exact tokens are accepted. Ordinary prose containing the word
    ``more`` (e.g. a post sentence) is not an expansion control and must not
    become ``NEEDS_REVIEW``; live evidence showed that bug producing two
    false "ambiguous expansion control" reasons.
    """
    if end is None:
        end = len(lines)
    for line in lines[start:end]:
        normalized = _normalized(line["text"])
        words = [w for w in line["words"] if str(w.get("text", "")).strip()]
        tokens = [str(w.get("text", "")).strip().lower() for w in words]

        if normalized == "view more" or "view more" in normalized:
            state["review_reasons"].append(
                "View more expansion control detected; never expanded"
            )
            state["ambiguous_control"] = "View more"
            continue

        control = _control_from_line(line, post)
        if control is not None:
            state["show_more_detected"] = True
            if not state["control_handled"] and state.get("pending_control") is None:
                hint = post.get("show_more")
                if (
                    isinstance(hint, dict)
                    and hint.get("tap_available") is not False
                    and all(
                        key in hint
                        for key in ("left", "top", "right", "bottom")
                    )
                ):
                    control = dict(control)
                    control.update({
                        "left": int(hint["left"]),
                        "top": int(hint["top"]),
                        "right": int(hint["right"]),
                        "bottom": int(hint["bottom"]),
                        "source": "hierarchy",
                    })
                    if "center_x" in hint and "center_y" in hint:
                        control["center_x"] = int(hint["center_x"])
                        control["center_y"] = int(hint["center_y"])
                state["pending_control"] = control
            continue

        if normalized in {"show", "more"} and len(tokens) == 1:
            state["review_reasons"].append(
                "ambiguous expansion control; never expanded"
            )
            state["ambiguous_control"] = normalized or "ambiguous"
    return state


def _markers(post):
    text = str(post.get("text", "") or "")
    text_lines = [line.strip() for line in text.splitlines() if line.strip()]
    beginning = post.get("expected_beginning")
    middle = post.get("expected_middle")
    end = post.get("expected_end")
    if not beginning:
        beginning = text_lines[0] if text_lines else ""
    if not middle:
        middle = text_lines[len(text_lines) // 2] if text_lines else ""
    if not end:
        end = text_lines[-1] if text_lines else ""
    if len(text_lines) == 1 and len(text_lines[0]) > 80:
        # A hierarchy text node can carry the whole post as one line. Slice
        # fixed windows so beginning/middle/end stay independently testable.
        normalized = " ".join(text_lines[0].split())
        if not post.get("expected_beginning"):
            beginning = normalized[:80]
        if not post.get("expected_middle"):
            center = len(normalized) // 2
            middle = normalized[max(0, center - 40):center + 40]
        if not post.get("expected_end"):
            end = normalized[-80:]
    return beginning, middle, end


def _short_anchor(text, limit=36):
    normalized = _normalized(text)
    if not normalized:
        return ""
    return normalized[-limit:] if len(normalized) > limit else normalized


def _marker_fragment(marker, position, limit=24):
    normalized = _normalized(marker)
    if not normalized:
        return ""
    if len(normalized) <= limit:
        return normalized
    if position == "start":
        return normalized[:limit]
    if position == "end":
        return normalized[-limit:]
    center = len(normalized) // 2
    return normalized[max(0, center - limit // 2):center + limit // 2]


def _line_has_marker(line, marker):
    anchor = _short_anchor(marker)
    return bool(anchor) and anchor in _normalized(line.get("text", ""))


def _text_has_marker(lines, marker):
    return any(_line_has_marker(line, marker) for line in lines)


def _combined_text(lines):
    return _normalized(" ".join(
        str(line.get("text", "")) for line in lines
    ))


def _coverage(screens, post, regions, canonical_text=None, end_proven=False):
    coverage_post = post
    if canonical_text:
        coverage_post = dict(post)
        coverage_post["text"] = canonical_text
        coverage_post.pop("expected_beginning", None)
        coverage_post.pop("expected_middle", None)
        coverage_post.pop("expected_end", None)
    beginning, middle, end = _markers(coverage_post)
    if not screens or not regions or len(screens) != len(regions):
        return {"beginning": False, "middle": False, "end": False}

    def region_lines(index):
        region = regions[index]
        return screens[index]["lines"][region["start"]:region["end"]]

    first_text = _combined_text(region_lines(0))
    all_text = _combined_text([
        line
        for index in range(len(screens))
        for line in region_lines(index)
    ])
    last_text = _combined_text(region_lines(len(screens) - 1))

    beginning_ok = bool(
        _marker_fragment(beginning, "start")
    ) and _marker_fragment(beginning, "start") in first_text
    if not beginning_ok and regions:
        # When OCR misses the beginning but the trusted hierarchy anchored
        # the region at the selected post, recognize the beginning.
        region = regions[0]
        screen = screens[0]["lines"]
        if (
            region.get("anchor_source") == "hierarchy"
            and region["start"] < len(screen)
        ):
            beginning_ok = True
    return {
        "beginning": beginning_ok,
        "middle": bool(
            _marker_fragment(middle, "middle")
        ) and _marker_fragment(middle, "middle") in all_text,
        "end": bool(
            _marker_fragment(end, "end")
        ) and _marker_fragment(end, "end") in last_text,
    }


def _find_contamination(screens, post, regions, canonical_text=None):
    """Find other posts inside the captured post regions only.

    Posts above the selected header and below the next-post boundary are not
    contamination. The selected author's own handle, legitimate body mentions
    (``Replying to @someone``) and quoted-post authors are allowed. Only a
    header-like different author inside the captured region, or a different
    handle after the proven text end, is contamination.
    """
    allowed = _author_handles(post)
    quoted = post.get("quoted_post") or {}
    if isinstance(quoted, dict):
        allowed.update(_author_handles(quoted))

    coverage_post = post
    if canonical_text:
        coverage_post = dict(post)
        coverage_post["text"] = canonical_text
        coverage_post.pop("expected_beginning", None)
        coverage_post.pop("expected_middle", None)
        coverage_post.pop("expected_end", None)
    end_marker = _markers(coverage_post)[2]

    found = set()
    for screen, region in zip(screens, regions):
        region_lines = screen["lines"][region["start"]:region["end"]]
        end_index = len(region_lines)
        if end_marker:
            for index, line in enumerate(region_lines):
                if _line_has_marker(line, end_marker):
                    end_index = index + 1
                    break
        for index, line in enumerate(region_lines):
            handles = _HANDLE_RE.findall(line["text"])
            if not handles:
                continue
            header = _header_handle(line)
            if header is not None:
                if header.lower() not in allowed:
                    found.add(header)
                continue
            if index >= end_index:
                for handle in handles:
                    if handle.lower() not in allowed:
                        found.add(handle)
    return sorted(found)


def _boundary_contradicted(lines, boundary_top, end_marker):
    """True when the selected post's end text is below a supposed boundary.

    A different-author header that appears *before* the post's own end line
    is not an adjacent post boundary; it is content inside the capture and
    must be reviewed as contamination.
    """
    if boundary_top is None or not end_marker:
        return False
    for line in lines:
        if float(line.get("top", 0)) < float(boundary_top) - 2:
            continue
        if _line_has_marker(line, end_marker):
            return True
    return False


def _region_for_screen(lines, post, *, first, boundary_top, height,
                       end_marker=None):
    """Line-index and pixel bounds of the selected post on one screen."""
    allowed = _author_handles(post)
    start = 0
    anchor_source = None
    if first:
        for index, line in enumerate(lines):
            handle = _header_handle(line)
            if handle is not None and handle.lower() in allowed:
                start = index
                anchor_source = "ocr"
                break
        else:
            beginning = _markers(post)[0]
            for index, line in enumerate(lines):
                if _line_has_marker(line, beginning):
                    start = index
                    anchor_source = "ocr"
                    break
        if start == 0:
            # Live-device failure mode: OCR cannot see the post's header or
            # beginning, but the trusted hierarchy already proved where the
            # selected post starts on this screen. Use that as the anchor;
            # never anchor on a different author's header.
            trusted_top = (post.get("screen_region") or {}).get("top")
            hierarchy_start = None
            if isinstance(trusted_top, (int, float)) and allowed:
                for index, line in enumerate(lines):
                    if float(line["top"]) >= float(trusted_top) - _ANCHOR_MARGIN:
                        hierarchy_start = index
                        break
            if hierarchy_start is not None:
                start = hierarchy_start
                header = _header_handle(lines[start])
                if header is None or header.lower() in allowed:
                    anchor_source = "hierarchy"

    if _boundary_contradicted(lines, boundary_top, end_marker):
        boundary_top = None

    end = len(lines)
    if boundary_top is not None:
        for index, line in enumerate(lines):
            if float(line["top"]) >= float(boundary_top) - 2:
                end = index
                break
    else:
        for index in range(start + 1, len(lines)):
            handle = _header_handle(lines[index])
            if handle is None or handle.lower() in allowed:
                continue
            if _boundary_contradicted(
                lines[index:], lines[index]["top"], end_marker
            ):
                # This header precedes the selected post's own end line, so
                # it is contamination, not the next-post boundary.
                continue
            end = index
            boundary_top = float(lines[index]["top"])
            break

    top_y = 0
    if start < len(lines):
        top_y = max(0, float(lines[start]["top"]) - _ANCHOR_MARGIN)
    bottom_y = float(height)
    if boundary_top is not None:
        bottom_y = max(top_y, float(boundary_top) - _ANCHOR_MARGIN)
    return {
        "start": start,
        "end": end,
        "top": int(top_y),
        "bottom": int(bottom_y),
        "anchor_source": anchor_source,
        "boundary_top": (
            int(boundary_top) if boundary_top is not None else None
        ),
    }


def _hierarchy_nodes(xml):
    if not isinstance(xml, str) or not xml.strip():
        return []
    try:
        root = ElementTree.fromstring(xml)
    except (ElementTree.ParseError, ValueError):
        return []
    nodes = []
    for element in root.iter("node"):
        match = _BOUNDS_RE.search(element.get("bounds", "") or "")
        if not match:
            continue
        left, top, right, bottom = (int(value) for value in match.groups())
        nodes.append({
            "text": element.get("text", "") or "",
            "top": top,
            "bottom": bottom,
            "left": left,
            "right": right,
        })
    return nodes


def _canonical_from_hierarchy(xml, post):
    """Return the full post text when the hierarchy proves expansion.

    Only a text node that starts with the known post beginning and is longer
    than the known (possibly collapsed) text is accepted. A node that still
    ends with ``Show more`` is rejected, so the collapsed body can never be
    mistaken for the full post.
    """
    known = _normalized(post.get("text", ""))
    if not known:
        return None
    prefix = known[:60]
    best = None
    for node in _hierarchy_nodes(xml):
        text = node["text"].strip()
        if len(text) < len(str(post.get("text", "") or "").strip()):
            continue
        normalized = _normalized(text)
        if not normalized:
            continue
        if not normalized.startswith(prefix):
            similarity = difflib.SequenceMatcher(
                None, prefix, normalized[:60]
            ).ratio()
            if similarity < 0.80:
                continue
        if re.search(r"\b(?:show|view)\s+more\s*$", text, re.IGNORECASE):
            continue
        if best is None or len(text) > len(best["text"]):
            best = {
                "text": text,
                "top": node["top"],
                "bottom": node["bottom"],
                "source": "hierarchy",
            }
    return best


def _multi_failure(reasons, **updates):
    """Build a uniform fail-closed multi-node proof result."""
    result = {
        "verified": False,
        "reasons": list(reasons),
        "text": None,
        "text_sha256": None,
        "source": _MULTI_HIERARCHY_SOURCE,
        "nodes": [],
        "duplicates": [],
        "association": None,
        "boundary": None,
        "top": None,
        "bottom": None,
    }
    result.update(updates)
    return result


def _hierarchy_records(xml):
    """Parse original hierarchy elements with ancestry and provenance."""
    if not isinstance(xml, str) or not xml.strip():
        return None
    try:
        root = ElementTree.fromstring(xml)
    except (ElementTree.ParseError, ValueError):
        return None
    if root.tag != "hierarchy":
        return None
    parents = {
        child: parent for parent in root.iter() for child in list(parent)
    }
    records = []
    for document_index, element in enumerate(root.iter("node")):
        match = _BOUNDS_RE.search(element.get("bounds", "") or "")
        if not match:
            continue
        left, top, right, bottom = (int(value) for value in match.groups())
        try:
            sibling_index = int(element.get("index", "0"))
        except (TypeError, ValueError):
            sibling_index = document_index
        ancestors = []
        current = parents.get(element)
        while current is not None:
            ancestors.append(current)
            current = parents.get(current)
        records.append({
            "element": element,
            "document_index": document_index,
            "xml_index": document_index,
            "sibling_index": sibling_index,
            "text": element.get("text", "") or "",
            "desc": element.get("content-desc", "") or "",
            "resource_id": element.get("resource-id", "") or "",
            "class": element.get("class", "") or "",
            "left": left,
            "top": top,
            "right": right,
            "bottom": bottom,
            "bounds": [left, top, right, bottom],
            "ancestors": ancestors,
        })
    return records


def _public_hierarchy_node(record):
    """Copy provenance without live ElementTree objects."""
    return {
        "text": record["text"],
        "desc": record["desc"],
        "resource_id": record["resource_id"],
        "class": record["class"],
        "left": record["left"],
        "top": record["top"],
        "right": record["right"],
        "bottom": record["bottom"],
        "bounds": list(record["bounds"]),
        "xml_index": record["xml_index"],
        "document_index": record["document_index"],
        "sibling_index": record["sibling_index"],
        "duplicate_count": int(record.get("duplicate_count", 1)),
    }


def _element_bounds(element):
    if element is None:
        return None
    match = _BOUNDS_RE.search(element.get("bounds", "") or "")
    if not match:
        return None
    return [int(value) for value in match.groups()]


def _is_viewport_container(ancestor, bounds):
    """Reject the root or a full-screen wrapper as post association."""
    if ancestor is None or ancestor.tag == "hierarchy" or bounds is None:
        return True
    return (
        bounds[0] <= 0
        and bounds[1] <= 0
        and bounds[2] >= 1080
        and bounds[3] >= 2000
    )


def _more_control_reason(records, region_top, region_bottom):
    """Reject unresolved controls only inside the candidate's region."""
    for record in records:
        if record["top"] < region_top - 2:
            continue
        if record["top"] > region_bottom + 2:
            continue
        for raw in (record["text"], record["desc"]):
            value = str(raw or "").strip().lower()
            if not value:
                continue
            if value in {"show", "more"}:
                return "ambiguous more control in hierarchy"
            if _HIERARCHY_MORE_RE.search(value):
                return "unresolved show/view more control in hierarchy"
    return None


def _is_engagement_count(records, record):
    for other in records:
        label = str(other["desc"] or "").strip().lower()
        if label not in _HIERARCHY_ENGAGEMENT_DESCS:
            continue
        same_row = abs(other["top"] - record["top"]) <= 12
        adjacent = (
            record["left"] >= other["right"] - 5
            and record["left"] <= other["right"] + 130
        )
        if same_row and adjacent:
            return True
    return False


def _body_records(records, author, region_top, region_bottom, allowed):
    body = []
    for record in records:
        text = str(record["text"] or "").strip()
        if not text:
            continue
        if record["top"] <= author["bottom"]:
            continue
        if record["top"] < region_top or record["top"] >= region_bottom:
            continue
        if text.lower() in allowed or text.startswith("·"):
            continue
        if _HANDLE_RE.fullmatch(text) or _is_engagement_count(records, record):
            continue
        body.append(record)
    return body


def _common_ancestor(records):
    if not records:
        return None
    for ancestor in records[0]["ancestors"]:
        if all(ancestor in record["ancestors"] for record in records[1:]):
            return ancestor
    return None


def _record_associated(record, author, explicit_region):
    """True when a record belongs to the author's proven post region."""
    if isinstance(explicit_region, dict):
        try:
            region_top = int(explicit_region["top"])
            region_bottom = int(explicit_region["bottom"])
        except (KeyError, TypeError, ValueError):
            pass
        else:
            return (
                region_top <= author["top"]
                and region_top <= record["top"]
                and record["bottom"] <= region_bottom
            )
    ancestor = _common_ancestor([author, record])
    bounds = _element_bounds(ancestor) if ancestor is not None else None
    return (
        not _is_viewport_container(ancestor, bounds)
        and bounds[1] <= author["top"]
        and bounds[3] >= record["bottom"]
    )


def _post_association(records, author, body, explicit_region, region_bottom):
    """Return proven common-ancestor or explicitly validated region evidence."""
    max_bottom = max(record["bottom"] for record in body)
    ancestor = _common_ancestor([author] + body)
    bounds = _element_bounds(ancestor) if ancestor is not None else None
    if (
        not _is_viewport_container(ancestor, bounds)
        and bounds[1] <= author["top"]
        and bounds[3] >= max_bottom
        and bounds[3] <= region_bottom + 2
    ):
        return {
            "type": "common_ancestor",
            "bounds": bounds,
            "resource_id": ancestor.get("resource-id", "") or "",
        }
    if isinstance(explicit_region, dict):
        try:
            region_top = int(explicit_region["top"])
            region_end = int(explicit_region["bottom"])
        except (KeyError, TypeError, ValueError):
            return None
        if (
            region_top <= author["top"]
            and region_end >= max_bottom
            and region_end <= region_bottom + 2
        ):
            return {
                "type": "region",
                "bounds": [0, region_top, 1080, region_end],
                "resource_id": None,
            }
    return None


def _ordered_unique_nodes(records):
    """Sort visually and collapse only identical duplicate text nodes."""
    ordered = sorted(
        records,
        key=lambda r: (
            r["top"], r["left"], r["xml_index"], r["document_index"]
        ),
    )
    reasons = []
    for index, first in enumerate(ordered):
        for second in ordered[index + 1:]:
            if second["top"] >= first["bottom"]:
                break
            overlap = (
                first["left"] < second["right"]
                and second["left"] < first["right"]
                and first["top"] < second["bottom"]
                and second["top"] < first["bottom"]
            )
            if overlap and _normalized(first["text"]) != _normalized(
                    second["text"]):
                reasons.append("overlapping non-identical text nodes")
                break
    unique = []
    duplicates = []
    seen = {}
    for record in ordered:
        normalized = _normalized(record["text"])
        duplicate_of = None
        for kept in seen.get(normalized, []):
            same_bounds = record["bounds"] == kept["bounds"]
            overlapping = (
                record["left"] < kept["right"]
                and kept["left"] < record["right"]
                and record["top"] < kept["bottom"]
                and kept["top"] < record["bottom"]
            )
            if same_bounds or overlapping:
                duplicate_of = kept
                break
        if duplicate_of is not None:
            duplicate_of["duplicate_count"] += 1
            duplicates.append(_public_hierarchy_node(record))
            continue
        copy = dict(record)
        copy["duplicate_count"] = 1
        unique.append(copy)
        seen.setdefault(normalized, []).append(copy)
    return unique, duplicates, reasons


def multi_node_canonical_from_hierarchy(xml, post=None, *, expected_text=None,
                                        region=None, boundary=None,
                                        height=None, end_proven=False):
    """Prove a complete post whose text is split over original XML nodes.

    The proof is pure: it reads only the supplied hierarchy and post metadata.
    It never fabricates a synthetic XML node, writes state, or validates media.
    Every failure returns a structured, fail-closed result.
    """
    post = post if isinstance(post, dict) else {}
    records = _hierarchy_records(xml)
    if not records:
        return _multi_failure(["empty, malformed, or non-hierarchy XML"])

    explicit_region = region if isinstance(region, dict) else post.get(
        "screen_region"
    )
    region_top = (
        int(explicit_region["top"])
        if isinstance(explicit_region, dict)
        and explicit_region.get("top") is not None
        else 0
    )

    allowed = {handle.lower() for handle in _handles_for_post(post) if handle}
    authors = [
        record for record in records
        if str(record["text"] or "").strip().lower() in allowed
    ]
    if not authors:
        return _multi_failure(["target author header not found in hierarchy"])
    author = min(authors, key=lambda r: (r["top"], r["left"]))

    if not boundary or boundary.get("top") is None:
        if not end_proven:
            return _multi_failure([
                "no verified next-author boundary or proven end"
            ])
        boundary_top = int(
            explicit_region.get("bottom", author["bottom"] + 1)
            if isinstance(explicit_region, dict)
            else author["bottom"] + 1
        )
    else:
        boundary_top = int(boundary["top"])
    if (
        boundary
        and str(boundary.get("source") or "") == "post_complete"
        and not end_proven
    ):
        return _multi_failure([
            "parser-complete boundary fallback is not a verified boundary"
        ])

    if region_top > author["top"]:
        region_top = author["top"]

    control_reason = _more_control_reason(records, region_top, boundary_top)
    if control_reason:
        return _multi_failure([control_reason])

    visible_body = [
        record for record in _body_records(
            records, author, region_top, height or boundary_top, allowed
        )
        if _record_associated(record, author, explicit_region)
    ]
    if visible_body and boundary_top < max(
            record["bottom"] for record in visible_body) - 2:
        return _multi_failure(["boundary above the end of the post text"])

    for record in records:
        text = str(record["text"] or "").strip()
        if (
            _HANDLE_RE.fullmatch(text)
            and text.lower() not in allowed
            and author["top"] < record["top"] < boundary_top
        ):
            return _multi_failure([
                "adjacent-post contamination: different author "
                f"{text} inside post region"
            ])

    body = _body_records(records, author, region_top, boundary_top, allowed)
    if not body:
        return _multi_failure(["missing multi-node body text"])
    association = _post_association(
        records, author, body, explicit_region, boundary_top
    )
    if association is None:
        return _multi_failure([
            "missing or ambiguous ancestor/region association"
        ])

    nodes, duplicates, reasons = _ordered_unique_nodes(body)
    if reasons:
        return _multi_failure(reasons)
    joined = " ".join(
        str(record["text"] or "").strip() for record in nodes
    ).strip()
    if not joined:
        return _multi_failure(["empty multi-node body text"])

    supplied = expected_text if expected_text is not None else (
        post.get("expected_text") or post.get("expected_full_text")
    )
    supplied = str(supplied or "").strip()
    if supplied:
        if joined != supplied:
            return _multi_failure([
                "joined hierarchy text does not match expected text"
            ], text=joined)
    else:
        markers = (
            post.get("expected_beginning"),
            post.get("expected_middle"),
            post.get("expected_end"),
        )
        if not all(str(marker or "").strip() for marker in markers):
            return _multi_failure([
                "explicit beginning/middle/end markers required"
            ], text=joined)
        known = str(post.get("text") or "").strip()
        if len(joined) <= len(known):
            return _multi_failure([
                "multi-node text is not longer than the known text"
            ], text=joined)
        joined_norm = _normalized(joined)
        for label, marker in zip(("beginning", "middle", "end"), markers):
            if _normalized(marker) not in joined_norm:
                return _multi_failure([
                    f"known {label} missing from hierarchy text"
                ], text=joined)

    top = min(record["top"] for record in nodes)
    bottom = max(record["bottom"] for record in nodes)
    if height is not None:
        if not isinstance(height, (int, float)) or height <= 0:
            return _multi_failure(["invalid screen height"])
        if top < 0 or bottom > height:
            return _multi_failure([
                "multi-node text is not inside one viewport"
            ], text=joined)

    return _multi_failure(
        [],
        verified=True,
        text=joined,
        text_sha256=hashlib.sha256(joined.encode("utf-8")).hexdigest(),
        nodes=[_public_hierarchy_node(record) for record in nodes],
        duplicates=duplicates,
        association=association,
        boundary=dict(boundary) if isinstance(boundary, dict) else None,
        top=top,
        bottom=bottom,
    )


def _hierarchy_single_screen_proof(xml, post, canonical, boundary, height,
                                   end_proven=False):
    """Strict, method-independent completeness proof from one UI hierarchy.

    No stitched image is required or consulted. A post is promoted only when
    the trusted hierarchy itself proves *all* of:

      * the target author's handle is present above the full text node;
      * the full text node is entirely inside the single viewport;
      * the canonical text starts with the known beginning and still contains
        the known middle and ending (no missing middle);
      * no ``Show more`` / ``View more`` control remains;
      * a verified next-post boundary lies at or below the text node, so no
        adjacent post can be inside the proven region.

    ``View more`` is never an accepted expansion control. Returns
    ``(proved, reasons)``; any unmet requirement fails closed.
    """
    reasons = []
    if not isinstance(xml, str) or not xml.strip():
        return False, ["no hierarchy evidence"]
    if not canonical or canonical.get("source") not in {
            "hierarchy", _MULTI_HIERARCHY_SOURCE}:
        return False, ["no authoritative hierarchy text"]
    if not isinstance(height, (int, float)) or height <= 0:
        return False, ["invalid screen height"]
    if (
        boundary
        and str(boundary.get("source") or "") == "post_complete"
        and not end_proven
    ):
        return False, ["parser-complete boundary is not a verified boundary"]

    if canonical.get("source") == _MULTI_HIERARCHY_SOURCE:
        # Revalidate against the original XML. The canonical dictionary is
        # evidence, not authority: a stale or fabricated multi-node summary
        # must fail the same gates as the direct helper.
        proof = multi_node_canonical_from_hierarchy(
            xml,
            post,
            expected_text=canonical.get("text"),
            boundary=boundary,
            height=height,
            end_proven=end_proven,
        )
        if not proof["verified"]:
            return False, proof["reasons"]
        if proof["text"] != canonical.get("text"):
            return False, ["multi-node canonical text changed on revalidation"]
        return True, []

    nodes = _hierarchy_nodes(xml)
    if not nodes:
        return False, ["empty or invalid hierarchy"]

    canonical_norm = _normalized(canonical.get("text", ""))
    if not canonical_norm:
        return False, ["empty canonical text"]
    if re.search(r"\b(?:show|view)\s+more\s*$", canonical_norm, re.IGNORECASE):
        return False, ["text still truncated by a more-control"]

    known = _normalized(post.get("text", ""))
    prefix = known[:60]
    if known and not canonical_norm.startswith(prefix):
        similarity = difflib.SequenceMatcher(
            None, prefix, canonical_norm[:60]
        ).ratio()
        if similarity < 0.80:
            return False, ["canonical text does not match the target post"]

    beginning, middle, end = _markers(post)
    for label, marker in (("beginning", beginning), ("middle", middle), ("end", end)):
        normalized_marker = _normalized(marker)
        if normalized_marker and normalized_marker not in canonical_norm:
            reasons.append(f"known {label} missing from hierarchy text")

    target_nodes = [
        node for node in nodes
        if _normalized(node["text"]) == canonical_norm
    ]
    if not target_nodes:
        return False, ["canonical text node not found in hierarchy"]
    text_node = max(target_nodes, key=lambda node: node["bottom"])
    if text_node["top"] < 0 or text_node["bottom"] > height:
        reasons.append("full text node is not inside one viewport")

    allowed = {handle.lower() for handle in _handles_for_post(post) if handle}
    author_nodes = [
        node for node in nodes
        if node["text"].strip().lower() in allowed
        and node["bottom"] <= text_node["top"]
    ]
    if not author_nodes:
        reasons.append("target author header not proven above the text")

    if not boundary or boundary.get("top") is None:
        # A detail view may have no next-post row on screen. An independently
        # proven end (verified boundary / no-further-content) is an equally
        # strong completeness signal and never relies on a tap assumption.
        if not end_proven:
            reasons.append("no verified next-post boundary or proven end")
    elif int(boundary["top"]) < int(text_node["bottom"]) - 2:
        reasons.append("boundary above the end of the post text")

    region_top = min(
        (node["top"] for node in author_nodes), default=text_node["top"]
    )
    region_bottom = (
        int(boundary["top"])
        if boundary and boundary.get("top") is not None
        else height
    )
    control_reason = _more_control_reason(
        _hierarchy_records(xml) or [], region_top, region_bottom
    )
    if control_reason:
        reasons.append(control_reason)

    return not reasons, reasons


def _handles_for_post(post):
    return _author_handles(post)


def _post_handle(post):
    handles = _author_handles(post)
    return next(iter(handles), "")


def _boundary_from_hierarchy(xml, post, canonical=None):
    """Find the next post below the selected post using the UI hierarchy."""
    if not isinstance(xml, str) or not xml.strip():
        return None
    try:
        import android_control
        if not android_control._valid_hierarchy_xml(xml):
            return None
        from post_detector import extract_posts_from_hierarchy
        posts = extract_posts_from_hierarchy(xml)
    except Exception:
        return None
    if not posts:
        return None

    allowed = _handles_for_post(post)
    selected = None
    for candidate in posts:
        if _author_handles(candidate) & allowed:
            selected = candidate
            break

    if selected is None:
        # The selected header scrolled off-screen. The first standalone post
        # on the screen is the next post; continuity from the previous screen
        # is checked separately before this boundary is trusted.
        first = posts[0]
        if not (_author_handles(first) & allowed):
            return {
                "top": int(first["screen_region"]["top"]),
                "handle": first.get("author_handle"),
                "source": "hierarchy",
            }
        return None

    selected_top = int(selected["screen_region"]["top"])
    for candidate in posts:
        candidate_top = int(candidate["screen_region"]["top"])
        if candidate_top <= selected_top:
            continue
        if _author_handles(candidate) & allowed:
            continue
        return {
            "top": candidate_top,
            "handle": candidate.get("author_handle"),
            "source": "hierarchy",
        }

    # Some valid hierarchies contain a next-post author header that has no
    # body text, so ``extract_posts_from_hierarchy`` cannot surface it as a
    # complete post. A standalone, non-target handle node below the selected
    # post is still positive boundary evidence; require an exact handle-only
    # node to avoid treating a body mention as the next author.
    selected_top = int(selected["screen_region"]["top"])
    try:
        records = _hierarchy_records(xml)
    except Exception:
        records = []
    for record in sorted(
        records, key=lambda r: (int(r.get("top") or 0), int(r.get("left") or 0))
    ):
        text = str(record.get("text") or "").strip()
        if not text:
            continue
        handles = _HANDLE_RE.findall(text)
        if len(handles) != 1 or text.lower() != handles[0].lower():
            continue
        if handles[0].lower() in allowed:
            continue
        top = int(record.get("top") or 0)
        if top <= selected_top + 1:
            continue
        return {
            "top": top,
            "handle": handles[0],
            "source": "hierarchy",
        }

    if (
        canonical
        and canonical.get("bottom") is not None
        and selected.get("completeness") == "COMPLETE"
    ):
        return {
            "top": int(canonical["bottom"]) + 1,
            "handle": None,
            "source": "post_complete",
        }
    return None


def _ocr_boundary(lines, start, post):
    allowed = _handles_for_post(post)
    for line in lines[start + 1:]:
        handle = _header_handle(line)
        if handle is not None and handle.lower() not in allowed:
            return {"top": line["top"], "handle": handle, "source": "ocr"}
    return None


def _assemble_ocr_text(screens, regions, overlaps):
    """Post-region OCR text, dropping overlap duplicates and headers."""
    pieces = []
    for index, screen in enumerate(screens):
        region = regions[index]
        start = region["start"]
        end = region["end"]
        if index > 0 and index - 1 < len(overlaps):
            overlap = overlaps[index - 1]
            start = max(
                start, overlap["start_next"] + overlap["count"]
            )
        for line in screen["lines"][start:end]:
            if _header_handle(line) is not None:
                continue
            text = str(line.get("text", "")).strip()
            if text:
                pieces.append(text)
    return "\n".join(pieces).strip()


def _result(**kwargs):
    base = {
        "status": CAPTURE_FAILED,
        "capture_status": None,
        "stitch_status": None,
        "reason": None,
        "originals": [],
        "original_paths": [],
        "hierarchy_paths": [],
        "stitched_path": None,
        "hashes": {},
        "dimensions": {},
        "coverage": {"beginning": False, "middle": False, "end": False},
        "stitch": {"verified": False, "anchors": []},
        "end_reason": None,
        "expansion": {
            "show_more_detected": False,
            "action": "none",
            "ambiguous_control": None,
        },
        "contamination": [],
        "review_reasons": [],
        "regions": [],
        "crop_ranges": [],
        "pre_expansion": None,
        "continuity": {"verified": False, "reasons": []},
        "text": None,
        "text_ocr": None,
        "text_source": None,
        "resume": None,
        "completion_signals": [],
    }
    base.update(kwargs)
    return base


def _stitch(originals, overlaps, work_dir, crop_ranges=None):
    """Crop-and-paste stitch; never resize, so no stretching/distortion."""
    width = originals[0]["width"]
    pieces = []
    for index, original in enumerate(originals):
        if index == 0:
            top = crop_ranges[0]["top"] if crop_ranges else 0
        else:
            top = overlaps[index - 1]["cut_y"]

        if index == len(originals) - 1:
            bottom = (
                crop_ranges[-1]["bottom"]
                if crop_ranges else original["height"]
            )
        else:
            bottom = overlaps[index]["bottom_y"]

        top = max(0, int(top))
        bottom = min(int(original["height"]), int(bottom))
        if bottom <= top:
            raise _CaptureError("invalid crop geometry")
        with Image.open(original["path"]) as image:
            pieces.append(image.crop((0, top, width, bottom)))

    total_height = sum(piece.height for piece in pieces)
    canvas = Image.new("RGB", (width, total_height), "white")
    y = 0
    for piece in pieces:
        canvas.paste(piece, (0, y))
        y += piece.height

    destination = work_dir / "stitched_full_post.png"
    canvas.save(destination)
    canvas.close()
    return destination, total_height


def _finalize(post, originals, screens, overlaps, *, reached_end, end_reason,
              state, work_dir, stitched_path, stitched_height,
              stitch_note=None, boundary=None, canonical=None,
              regions=None, continuity=None, hierarchies=None,
              provenance=None):
    expansion_pending = bool(
        state.get("show_more_detected")
        and state.get("expansion_action") != "expanded_once"
    )
    trusted_boundary = (
        boundary is not None
        and str(boundary.get("source") or "") != "post_complete"
    )
    end_proven = bool(
        reached_end
        and not expansion_pending
        and (
            trusted_boundary
            or end_reason in {BOUNDARY_END_MARKER, BOUNDARY_NO_FURTHER}
        )
    )
    coverage = _coverage(
        screens, post, regions, canonical_text=(
            canonical.get("text") if canonical else None
        ), end_proven=end_proven,
    )
    # Method-independent route: the trusted hierarchy can prove the whole
    # expanded post on one screen without any stitched image or OCR.
    multi = len(originals) > 1
    hierarchy_proof, proof_reasons = (False, ["no hierarchy proof attempted"])
    if not multi and originals and hierarchies and hierarchies[0]:
        if canonical:
            hierarchy_proof, proof_reasons = _hierarchy_single_screen_proof(
                hierarchies[0],
                post, canonical, boundary, originals[0]["height"],
                end_proven=end_proven,
            )
        if not hierarchy_proof:
            proof_boundary = boundary
            if proof_boundary is None:
                proof_boundary = _boundary_from_hierarchy(
                    hierarchies[0], post, canonical
                )
            multi_proof = multi_node_canonical_from_hierarchy(
                hierarchies[0],
                post,
                expected_text=(
                    post.get("expected_text")
                    or post.get("expected_full_text")
                    or (canonical.get("text") if isinstance(canonical, dict) else None)
                ),
                boundary=proof_boundary,
                height=originals[0]["height"],
                end_proven=end_proven,
            )
            if multi_proof.get("verified"):
                hierarchy_proof = True
                proof_reasons = []
                if (
                    canonical is None
                    or len(multi_proof.get("text") or "")
                    > len((canonical or {}).get("text") or "")
                ):
                    canonical = {
                        "text": multi_proof["text"],
                        "top": multi_proof.get("top"),
                        "bottom": multi_proof.get("bottom"),
                        "source": _MULTI_HIERARCHY_SOURCE,
                        "proof": multi_proof,
                    }

    contamination = _find_contamination(
        screens, post, regions, canonical_text=(
            canonical.get("text") if canonical else None
        )
    )
    if contamination:
        state["review_reasons"].append(
            "adjacent-post contamination: " + ", ".join(contamination)
        )
    if not coverage["beginning"] and not hierarchy_proof:
        state["review_reasons"].append(
            "OCR mismatch: post beginning not recognized in the first screen"
        )


    anchors = [ov["matched_text"] for ov in overlaps]
    stitch_ok = (not multi) or (
        len(overlaps) == len(originals) - 1
    )
    if not end_proven:
        stitch_ok = False
        if expansion_pending:
            state["stitch_reasons"].append(
                "Show more was detected but the post was not expanded"
            )
        else:
            state["stitch_reasons"].append(
                "capture ended before the post end was proven"
            )
    stitch_status = STITCH_VERIFIED if stitch_ok else STITCH_UNVERIFIED

    if stitch_ok:
        crop_ranges = [
            {
                "top": regions[0]["top"],
                "bottom": regions[-1]["bottom"],
            }
        ]
        try:
            stitched_path, stitched_height = _stitch(
                originals, overlaps, work_dir, crop_ranges=crop_ranges
            )
        except Exception as error:
            state["review_reasons"].append(f"stitch failed: {error}")
            stitch_ok = False
            stitch_status = STITCH_UNVERIFIED
            stitched_path = None
            stitched_height = None

    text_ocr = _assemble_ocr_text(screens, regions, overlaps)
    canonical_text = canonical.get("text") if canonical else None
    text = None
    text_source = None
    hierarchy_verified_single_screen = bool(
        hierarchy_proof
        and not contamination
        and not state["review_reasons"]
    )
    if hierarchy_verified_single_screen:
        # The hierarchy itself proves all three coverage requirements; OCR
        # is not required for this method-specific-independent status.
        coverage = {"beginning": True, "middle": True, "end": True}
        text = canonical_text
        text_source = "hierarchy"
    elif (
        canonical_text
        and stitch_status == STITCH_VERIFIED
        and not contamination
        and coverage["beginning"]
        and coverage["end"]
        and not state["review_reasons"]
    ):
        text = canonical_text
        text_source = "hierarchy"
    elif (
        text_ocr
        and stitch_status == STITCH_VERIFIED
        and not contamination
        and coverage["beginning"]
        and coverage["end"]
        and not state["review_reasons"]
    ):
        text = text_ocr
        text_source = "ocr"

    hashes = {o["path"]: o["sha256"] for o in originals}
    dimensions = {
        "width": originals[0]["width"],
        "height": stitched_height if stitched_height else originals[0]["height"],
        "per_screen": [
            {"index": o["index"], "width": o["width"], "height": o["height"]}
            for o in originals
        ],
    }

    review_reason = "; ".join(state["review_reasons"])
    if state["review_reasons"]:
        status = NEEDS_REVIEW
        reason = review_reason
    elif end_reason == CONTINUITY_LOST:
        status = STITCH_UNVERIFIED
        reason = (
            stitch_note
            or "no confidently matched overlap anchor between screens; "
            "stitch unverified"
        )
    elif not reached_end:
        status = TRUNCATED
        reason = "capture stopped at max_screens without confirmed end"
    elif expansion_pending:
        status = STITCH_UNVERIFIED
        reason = "Show more was detected but the post was not expanded"
    elif not coverage["end"]:
        status = TRUNCATED
        reason = "post end not present in the final screen"
    elif hierarchy_verified_single_screen:
        status = CAPTURE_COMPLETE_VERIFIED
        reason = "complete expanded text proven by trusted hierarchy"
    elif not multi:
        status = CAPTURE_COMPLETE_SINGLE_SCREEN
        reason = "single-screen post captured and verified"
    else:
        status = stitch_status
        reason = (
            "all adjacent screens stitched from verified OCR anchors"
            if stitch_ok else
            (stitch_note or "stitch could not be verified from confident OCR anchors")
        )

    capture_status = (
        CAPTURE_COMPLETE_VERIFIED
        if hierarchy_verified_single_screen
        else CAPTURE_COMPLETE_SINGLE_SCREEN
        if (not multi and stitch_ok and end_proven)
        else CAPTURE_COMPLETE_MULTISCREEN
        if (multi and stitch_ok and end_proven)
        else CAPTURE_IN_PROGRESS
    )

    completion_signals = []
    if boundary is not None:
        completion_signals.append("post_boundary")
    if end_proven:
        completion_signals.append("end_proven")
    if stitch_ok:
        completion_signals.append("overlap_continuity")
    if canonical_text:
        completion_signals.append("hierarchy_full_text")

    return _result(
        status=status,
        capture_status=capture_status,
        stitch_status=stitch_status,
        reason=reason,
        review_reasons=list(state["review_reasons"]),
        originals=list(originals),
        original_paths=[o["path"] for o in originals],
        hierarchy_paths=[
            o["hierarchy_path"] for o in originals if o.get("hierarchy_path")
        ],
        stitched_path=str(stitched_path) if stitched_path else None,
        hashes=hashes,
        dimensions=dimensions,
        coverage=coverage,
        stitch={"verified": stitch_ok, "anchors": anchors},
        end_reason=end_reason,
        expansion={
            "show_more_detected": state["show_more_detected"],
            "action": state["expansion_action"],
            "ambiguous_control": state["ambiguous_control"],
        },
        contamination=contamination,
        regions=regions,
        crop_ranges=(
            [
                {
                    "top": regions[0]["top"],
                    "bottom": regions[-1]["bottom"],
                }
            ]
            if regions else []
        ),
        pre_expansion=state.get("pre_expansion"),
        continuity=continuity or {"verified": False, "reasons": []},
        text=text,
        text_ocr=text_ocr,
        text_source=text_source,
        hierarchy_proof={
            "verified": bool(hierarchy_proof),
            "reasons": list(proof_reasons),
        },
        provenance=dict(provenance) if isinstance(provenance, dict) else None,
        sections=[
            {
                "index": o["index"],
                "path": o["path"],
                "sha256": o["sha256"],
                "width": o["width"],
                "height": o["height"],
                "hierarchy_path": o.get("hierarchy_path"),
            }
            for o in originals
        ],
        completion_signals=completion_signals,
    )


def capture_full_post(post, *, capture_screen=None, scroll=None,
                      extract_words=None, expand=None,
                      capture_hierarchy=None,
                      max_screens=8, overlap_min_lines=2, temp_dir=None,
                      provenance=None):
    """Capture a full post and return verified originals plus a safe stitch.

    ``capture_screen`` returns a screenshot path. ``scroll`` returns either a
    path or a dict with ``screenshot``, ``changed`` and optional ``hierarchy``
    keys (compatible with ``android_control.scroll_x_results``).
    ``extract_words`` returns OCR word dicts. ``expand`` is called once with
    ``(control, post)`` when an exact Show more control is found and must
    return a screenshot path or a dict with ``screenshot``/``hierarchy``.
    ``capture_hierarchy`` optionally returns the UI XML for the current
    screen; it is used to prove the next-post boundary and the full post text.
    ``post["resume"]`` continues an interrupted capture returned earlier via
    ``result["resume"]`` without re-capturing the first screen. All are
    injectable; no device calls happen unless the defaults are used.
    """
    if not isinstance(post, dict):
        return _result(reason="post must be a dict")
    if not isinstance(max_screens, int) or max_screens < 1:
        return _result(reason="max_screens must be a positive integer")
    if not isinstance(overlap_min_lines, int) or overlap_min_lines < 1:
        return _result(reason="overlap_min_lines must be a positive integer")

    capture_screen = capture_screen or _default_capture_screen
    scroll = scroll or _default_scroll
    extract_words = extract_words or _default_extract_words

    work_dir = _prepare_dir(temp_dir)
    originals = []
    screens = []
    hierarchies = []
    regions = []
    overlaps = []
    state = {
        "show_more_detected": False,
        "control_handled": False,
        "expansion_action": "none",
        "ambiguous_control": None,
        "review_reasons": [],
        "stitch_reasons": [],
        "pending_control": None,
        "pre_expansion": None,
    }
    canonical = None
    boundary = None
    continuity = {"verified": False, "reasons": []}
    reached_end = False
    end_reason = None
    last_signature = None

    def read_screen(path):
        source = Path(path)
        if not source.is_file():
            raise _CaptureError(f"screenshot not found: {source}")
        destination = (
            work_dir
            / f"original_{len(originals):02d}"
            f"{source.suffix or '.png'}"
        )
        raw = source.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if source.resolve() != destination.resolve():
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(raw)
            if destination.read_bytes() != raw:
                raise _HashMismatch(
                    "screenshot hash changed during preservation"
                )
        try:
            with Image.open(destination) as image:
                width, height = image.size
                image.verify()
        except Exception as error:
            raise _CaptureError(
                f"invalid screenshot image: {error}"
            ) from error
        words = extract_words(destination)
        lines = _lines_from_words(words)
        return {
            "source": destination,
            "path": str(destination),
            "digest": digest,
            "width": width,
            "height": height,
            "words": words,
            "lines": lines,
        }

    def add_screen(data, hierarchy=None):
        index = len(originals)
        destination = (
            work_dir
            / f"original_{index:02d}"
            f"{data['source'].suffix or '.png'}"
        )
        if data["source"].resolve() != destination.resolve():
            destination.write_bytes(data["source"].read_bytes())
        stored_digest = hashlib.sha256(destination.read_bytes()).hexdigest()
        if stored_digest != data["digest"]:
            raise _HashMismatch("screenshot hash changed during preservation")
        if originals and data["width"] != originals[0]["width"]:
            raise _DimensionMismatch(
                f"dimension mismatch: expected width "
                f"{originals[0]['width']}, got {data['width']}"
            )
        hierarchy_path = None
        hierarchy_sha = None
        if isinstance(hierarchy, str) and hierarchy.strip():
            xml_path = work_dir / f"hierarchy_{index:02d}.xml"
            xml_path.write_text(hierarchy, encoding="utf-8")
            hierarchy_path = str(xml_path)
            hierarchy_sha = hashlib.sha256(
                xml_path.read_bytes()
            ).hexdigest()
        originals.append({
            "index": index,
            "path": str(destination),
            "source": str(data["source"]),
            "sha256": data["digest"],
            "width": data["width"],
            "height": data["height"],
            "hierarchy_path": hierarchy_path,
            "hierarchy_sha256": hierarchy_sha,
        })
        screens.append({"lines": data["lines"], "words": data["words"]})
        hierarchies.append(hierarchy)
        return data["lines"]

    def current_hierarchy():
        if capture_hierarchy is None:
            return None
        try:
            return capture_hierarchy()
        except Exception:
            return None

    def refresh_canonical(xml):
        nonlocal canonical
        found = _canonical_from_hierarchy(xml, post) if xml else None
        if xml:
            proof_boundary = boundary
            if proof_boundary is None:
                proof_boundary = _boundary_from_hierarchy(xml, post, found)
            multi = multi_node_canonical_from_hierarchy(
                xml,
                post,
                expected_text=(
                    post.get("expected_text")
                    or post.get("expected_full_text")
                ),
                boundary=proof_boundary,
                height=originals[0]["height"] if originals else None,
            )
            if multi["verified"] and (
                found is None
                or len(multi["text"]) > len(found["text"])
            ):
                found = {
                    "text": multi["text"],
                    "top": multi["top"],
                    "bottom": multi["bottom"],
                    "source": _MULTI_HIERARCHY_SOURCE,
                    "proof": multi,
                }
        if found and (
            canonical is None or len(found["text"]) > len(canonical["text"])
        ):
            canonical = found
        return canonical

    def refresh_boundary(xml, screen_lines, region_start):
        nonlocal boundary
        found = _boundary_from_hierarchy(xml, post, canonical) if xml else None
        if found is None:
            found = _ocr_boundary(screen_lines, region_start, post)
        if found is not None:
            boundary = found
        return boundary

    def current_end_marker():
        coverage_post = post
        if canonical:
            coverage_post = dict(post)
            coverage_post["text"] = canonical.get("text")
            coverage_post.pop("expected_beginning", None)
            coverage_post.pop("expected_middle", None)
            coverage_post.pop("expected_end", None)
        return _markers(coverage_post)[2]

    def pending_region(first, screen_lines, screen_height):
        nonlocal boundary
        boundary_top = boundary["top"] if boundary else None
        region = _region_for_screen(
            screen_lines, post, first=first,
            boundary_top=boundary_top, height=screen_height,
            end_marker=current_end_marker(),
        )
        if boundary is not None and _boundary_contradicted(
            screen_lines, boundary_top, current_end_marker()
        ):
            boundary = None
        elif boundary is None and region.get("boundary_top") is not None:
            boundary = {
                "top": region["boundary_top"],
                "source": "ocr",
                "handle": None,
            }
        return region

    def end_captured():
        if not regions or len(regions) != len(screens):
            return False
        coverage = _coverage(
            screens, post, regions,
            canonical_text=(canonical.get("text") if canonical else None),
        )
        # A post that is known to be collapsed cannot prove its end from the
        # truncated body, even if the visible tail happens to match.
        if canonical is None and post.get("show_more"):
            return False
        if coverage["end"]:
            return True
        # Method-independent route: the trusted hierarchy proves the end
        # of the complete expanded text on a single screen. Both the
        # single-node and multi-node proof paths are eligible, so a post
        # whose text is split across nodes does not need OCR coverage or
        # a scroll to be proven complete.
        if len(screens) == 1 and hierarchies and hierarchies[0] and originals:
            if canonical:
                proved, _ = _hierarchy_single_screen_proof(
                    hierarchies[0], post, canonical, boundary,
                    originals[0]["height"],
                )
                if proved:
                    return True
            proof_boundary = boundary
            if proof_boundary is None:
                proof_boundary = _boundary_from_hierarchy(
                    hierarchies[0], post, canonical
                )
            multi_proof = multi_node_canonical_from_hierarchy(
                hierarchies[0],
                post,
                expected_text=(
                    post.get("expected_text")
                    or post.get("expected_full_text")
                    or (canonical.get("text") if isinstance(canonical, dict) else None)
                ),
                boundary=proof_boundary,
                height=originals[0]["height"],
                end_proven=False,
            )
            if multi_proof.get("verified"):
                return True
        return False

    # Resume or initial capture -------------------------------------------
    resume = post.get("resume") if isinstance(post, dict) else None
    if isinstance(resume, dict) and resume.get("originals"):
        for original in resume["originals"]:
            originals.append(dict(original))
        for screen in resume.get("screens", []):
            screens.append({
                "lines": _lines_from_words(screen["words"]),
                "words": screen["words"],
            })
        hierarchies.extend(resume.get("hierarchies", []))
        regions.extend(dict(r) for r in resume.get("regions", []))
        overlaps.extend(dict(o) for o in resume.get("overlaps", []))
        last_signature = originals[-1]["sha256"] if originals else None
        state["pre_expansion"] = resume.get("pre_expansion")
    else:
        try:
            first_data = read_screen(capture_screen())
            initial_xml = current_hierarchy()
            add_screen(first_data, initial_xml)
        except (_CaptureError, _HashMismatch, _DimensionMismatch, Exception) as error:
            return _result(reason=f"initial capture failed: {error}")

        refresh_canonical(initial_xml)
        region = pending_region(True, screens[0]["lines"], originals[0]["height"])
        regions.append(region)
        _scan_controls(
            screens[0]["lines"], post, state,
            start=region["start"], end=region["end"],
            height=originals[0]["height"],
        )
        refresh_boundary(initial_xml, screens[0]["lines"], region["start"])
        region = pending_region(True, screens[0]["lines"], originals[0]["height"])
        regions[0] = region
        last_signature = originals[-1]["sha256"]

    def expansion_outcome(control):
        nonlocal state
        callback = expand
        if callback is not None:
            outcome = callback(control, post)
        elif callable(post.get("expand")):
            outcome = post["expand"]()
        else:
            state["expansion_action"] = "not_expandable"
            state["review_reasons"].append(
                "Show more detected but no safe expander was provided"
            )
            return None
        return outcome

    def apply_expansion(control):
        nonlocal last_signature
        state["control_handled"] = True
        state["pending_control"] = None
        try:
            outcome = expansion_outcome(control)
        except Exception as error:
            state["expansion_action"] = "expansion_failed"
            state["review_reasons"].append(
                f"Show more expansion failed: {error}"
            )
            return False
        if outcome is None:
            if state.get("expansion_action") != "not_expandable":
                # The expander ran but supplied no new screenshot: the post
                # expanded in place on the current screen. Completion still
                # requires the end marker in this screen (coverage check),
                # so a truncated post can never be promoted from this path.
                state["expansion_action"] = "expanded_once"
                return True
            return False
        if isinstance(outcome, dict):
            new_path = outcome.get("screenshot") or outcome.get("path")
            new_xml = outcome.get("hierarchy")
        else:
            new_path = outcome
            new_xml = None
        if not new_path:
            state["expansion_action"] = "expansion_failed"
            state["review_reasons"].append(
                "Show more expander returned no screenshot"
            )
            return False

        # Preserve the collapsed screen as immutable evidence *before* the
        # expanded screenshot overwrites the preserved original_NN path.
        pre_original = originals.pop()
        pre_screen = screens.pop()
        pre_hierarchy = hierarchies.pop() if hierarchies else None
        pre_region = regions.pop() if regions else None
        pre_overlap = overlaps.pop() if overlaps else None
        if pre_original.get("path"):
            pre_path = Path(pre_original["path"])
            if pre_path.is_file():
                preserved = (
                    work_dir
                    / f"pre_expansion_{pre_original['index']:02d}"
                    f"{pre_path.suffix or '.png'}"
                )
                preserved.write_bytes(pre_path.read_bytes())
                pre_original["path"] = str(preserved)
        if pre_original.get("hierarchy_path"):
            pre_xml = Path(pre_original["hierarchy_path"])
            if pre_xml.is_file():
                preserved_xml = (
                    work_dir
                    / f"pre_expansion_hierarchy_"
                    f"{pre_original['index']:02d}.xml"
                )
                preserved_xml.write_bytes(pre_xml.read_bytes())
                pre_original["hierarchy_path"] = str(preserved_xml)
        state["pre_expansion"] = {
            "originals": [pre_original],
            "words": [pre_screen["words"]],
            "hierarchy": pre_hierarchy,
            "region": pre_region,
            "overlap": pre_overlap,
            "control": dict(control),
        }

        def restore_collapsed_screen():
            """A failed expansion must never drop the verified original."""
            if not originals:
                originals.append(pre_original)
                screens.append(pre_screen)
                hierarchies.append(pre_hierarchy)
                regions.append(pre_region if pre_region is not None else {})
                if pre_overlap is not None:
                    overlaps.append(pre_overlap)

        # Validate the expanded screenshot; a failed expansion leaves the
        # working sequence without the collapsed evidence (restore below).
        try:
            data = read_screen(new_path)
        except Exception as error:
            restore_collapsed_screen()
            state["review_reasons"].append(
                "expanded screen validation failed: "
                f"{type(error).__name__}: {error}"
            )
            return False

        try:
            add_screen(data, new_xml)
        except Exception as error:
            restore_collapsed_screen()
            state["expansion_action"] = "expansion_failed"
            state["review_reasons"].append(
                "expanded screen validation failed: "
                f"{type(error).__name__}: {error}"
            )
            return False
        state["expansion_action"] = "expanded_once"
        refresh_canonical(new_xml if new_xml is not None else current_hierarchy())
        new_region = pending_region(
            len(originals) == 1, screens[-1]["lines"], originals[-1]["height"]
        )
        regions.append(new_region)
        _scan_controls(
            screens[-1]["lines"], post, state,
            start=new_region["start"], end=new_region["end"],
            height=originals[-1]["height"],
        )
        if state.get("pending_control") is not None:
            state["review_reasons"].append(
                "Show more still present after expansion; never tapped twice"
            )
            state["pending_control"] = None
        if len(originals) > 1:
            overlap = _find_overlap(
                screens[-2]["lines"], screens[-1]["lines"],
                originals[-2]["height"], originals[-1]["height"],
                overlap_min_lines,
            )
            if overlap is None:
                continuity["reasons"].append(
                    "expanded screen lost continuity with the previous screen"
                )
            else:
                overlaps.append(overlap)
        last_signature = originals[-1]["sha256"]
        return True

    if state.get("pending_control") is not None:
        apply_expansion(state["pending_control"])

    # Completion after expansion on the first screen --------------------
    # A post that is already fully proven on the current screen must not be
    # scrolled: scrolling replaces the proven viewport and can turn a valid
    # single-screen proof into a continuity failure. Multi-screen/truncated
    # posts still scroll below because end_captured() stays False.
    if end_captured():
        reached_end = True
        end_reason = BOUNDARY_POST if boundary is not None else BOUNDARY_END_MARKER

    while not reached_end and len(originals) < max_screens:
        try:
            outcome = scroll()
        except Exception as error:
            return _result(
                status=CAPTURE_IN_PROGRESS,
                capture_status=CAPTURE_IN_PROGRESS,
                reason=f"capture interrupted: {error}",
                originals=list(originals),
                original_paths=[o["path"] for o in originals],
                hashes={o["path"]: o["sha256"] for o in originals},
                dimensions={"per_screen": [
                    {"index": o["index"], "width": o["width"], "height": o["height"]}
                    for o in originals
                ]},
                end_reason="interrupted",
                regions=list(regions),
                pre_expansion=state.get("pre_expansion"),
                resume={
                    "originals": [dict(o) for o in originals],
                    "screens": [dict(words=s["words"]) for s in screens],
                    "hierarchies": [
                        h if isinstance(h, str) and h else None
                        for h in hierarchies
                    ],
                    "regions": [dict(r) for r in regions],
                    "overlaps": [dict(o) for o in overlaps],
                    "last_signature": last_signature,
                    "pre_expansion": state.get("pre_expansion"),
                },
            )

        if isinstance(outcome, dict):
            next_path = outcome.get("screenshot") or outcome.get("path")
            changed = outcome.get("changed", True)
            signature = outcome.get("signature")
            next_xml = outcome.get("hierarchy")
        else:
            next_path = outcome
            changed = True
            signature = None
            next_xml = None

        if not next_path:
            reached_end = True
            end_reason = BOUNDARY_NO_FURTHER
            break

        try:
            candidate = Path(next_path)
            candidate_digest = (
                hashlib.sha256(candidate.read_bytes()).hexdigest()
                if candidate.is_file() else None
            )
        except Exception:
            candidate_digest = None

        if (
            changed is False
            or candidate_digest == last_signature
            or signature == "end"
        ):
            reached_end = True
            end_reason = BOUNDARY_NO_FURTHER
            break

        try:
            data = read_screen(next_path)
        except _HashMismatch as error:
            return _result(
                reason=f"hash validation failed: {error}",
                originals=list(originals),
                original_paths=[o["path"] for o in originals],
                hashes={o["path"]: o["sha256"] for o in originals},
            )
        except _DimensionMismatch as error:
            return _result(
                reason=f"dimension validation failed: {error}",
                originals=list(originals),
                original_paths=[o["path"] for o in originals],
                hashes={o["path"]: o["sha256"] for o in originals},
            )
        except _CaptureError as error:
            return _result(
                reason=f"capture failed: {error}",
                originals=list(originals),
                original_paths=[o["path"] for o in originals],
                hashes={o["path"]: o["sha256"] for o in originals},
            )

        if next_xml is None and capture_hierarchy is not None:
            next_xml = current_hierarchy()
        refresh_canonical(next_xml)

        # Boundary is computed first: it proves the next post and gives the
        # crop stop without ever adding that post's content to the stitch.
        trial_boundary = _boundary_from_hierarchy(
            next_xml, post, canonical
        ) if next_xml else None
        if trial_boundary is None:
            trial_boundary = _ocr_boundary(
                data["lines"], 0, post
            )
        if trial_boundary is not None and _boundary_contradicted(
            data["lines"], trial_boundary["top"], current_end_marker()
        ):
            # The "next post" starts before the selected post's own end
            # line: that is contaminated capture, not a valid boundary.
            trial_boundary = None

        overlap = _find_overlap(
            screens[-1]["lines"], data["lines"],
            originals[-1]["height"], data["height"],
            overlap_min_lines,
        )
        if overlap is None:
            continuity["reasons"].append(
                "no confidently matched overlap with the preceding screen"
            )
            # Do not preserve a screen that cannot be proven to continue the
            # same post. Max screens is not the reason capture stops here.
            reached_end = False
            end_reason = CONTINUITY_LOST
            break

        overlaps.append(overlap)
        try:
            add_screen(data, next_xml)
        except _DimensionMismatch as error:
            return _result(
                reason=f"dimension validation failed: {error}",
                originals=list(originals),
                original_paths=[o["path"] for o in originals],
                hashes={o["path"]: o["sha256"] for o in originals},
            )
        except _CaptureError as error:
            return _result(
                reason=f"capture failed: {error}",
                originals=list(originals),
                original_paths=[o["path"] for o in originals],
                hashes={o["path"]: o["sha256"] for o in originals},
            )
        last_signature = originals[-1]["sha256"]

        if trial_boundary is not None:
            boundary = trial_boundary
            region = _region_for_screen(
                screens[-1]["lines"], post, first=False,
                boundary_top=boundary["top"],
                height=originals[-1]["height"],
                end_marker=current_end_marker(),
            )
            regions.append(region)
            _scan_controls(
                screens[-1]["lines"], post, state,
                start=region["start"], end=region["end"],
                height=originals[-1]["height"],
            )
            if state.get("pending_control") is not None:
                # A collapsed post can show both Show more and the next-post
                # header on the same screen. Expansion must run before the
                # boundary is trusted; otherwise the full text is lost.
                boundary = None
                apply_expansion(state["pending_control"])
                new_boundary = _ocr_boundary(
                    screens[-1]["lines"], regions[-1]["start"], post
                )
                if new_boundary is not None:
                    boundary = new_boundary
                    regions[-1] = _region_for_screen(
                        screens[-1]["lines"], post, first=False,
                        boundary_top=boundary["top"],
                        height=originals[-1]["height"],
                        end_marker=current_end_marker(),
                    )
                if end_captured():
                    reached_end = True
                    end_reason = BOUNDARY_END_MARKER
                if not reached_end:
                    continue
                break
            else:
                reached_end = True
                end_reason = BOUNDARY_POST
                break

        region = pending_region(
            False, screens[-1]["lines"], originals[-1]["height"]
        )
        regions.append(region)
        _scan_controls(
            screens[-1]["lines"], post, state,
            start=region["start"], end=region["end"],
            height=originals[-1]["height"],
        )

        if state.get("pending_control") is not None:
            apply_expansion(state["pending_control"])

        if end_captured():
            reached_end = True
            end_reason = BOUNDARY_END_MARKER
            break

    if not reached_end and end_reason is None:
        end_reason = "max_screens"

    # Recompute regions after capture: the last screen's crop bottom may now
    # be known from the boundary or the canonical text node.
    if regions and len(regions) == len(screens):
        if boundary is not None:
            last = _region_for_screen(
                screens[-1]["lines"], post, first=len(screens) == 1,
                boundary_top=boundary["top"], height=originals[-1]["height"],
                end_marker=current_end_marker(),
            )
            regions[-1] = last
        elif canonical and canonical.get("bottom") is not None:
            last = dict(regions[-1])
            last["bottom"] = max(
                last["top"],
                min(
                    originals[-1]["height"],
                    int(canonical["bottom"]) + _ANCHOR_MARGIN,
                ),
            )
            regions[-1] = last

    # Repeated anchor => the feed stopped moving even though scroll reported a
    # change; treat as a confirmed end signal rather than stitching a duplicate.
    if len(overlaps) >= 2:
        if overlaps[-1]["matched_text"] == overlaps[-2]["matched_text"]:
            reached_end = True
            end_reason = "repeated_anchor"

    continuity["verified"] = (
        len(overlaps) == len(originals) - 1
        and not continuity["reasons"]
    )
    if len(originals) == 1:
        continuity["verified"] = not continuity["reasons"]

    stitched_path = None
    stitched_height = None
    if len(originals) == 1 and continuity["verified"] and end_reason != CONTINUITY_LOST:
        stitched_path = Path(originals[0]["path"])
        stitched_height = originals[0]["height"]
    elif not continuity["verified"]:
        state["stitch_reasons"].append(
            "no confidently matched overlap anchor between adjacent screens; "
            "stitch intentionally not attempted"
        )

    return _finalize(
        post,
        originals,
        screens,
        overlaps,
        reached_end=reached_end,
        end_reason=end_reason,
        state=state,
        work_dir=work_dir,
        stitched_path=stitched_path,
        stitched_height=stitched_height,
        stitch_note="; ".join(state["stitch_reasons"]),
        boundary=boundary,
        canonical=canonical,
        regions=regions,
        continuity=continuity,
        hierarchies=hierarchies,
        provenance=provenance,
    )
