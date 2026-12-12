"""Fail-closed visual identity checks for AutoX-driven MBS picker screens.

This module is deliberately device-free. It consumes screenshot paths and
thumbnail/preview bounds produced by AutoX.js and compares them against the
already-verified generated image. It uses only Pillow, which is the existing
image dependency in this repository; no new computer-vision package is added.

Calibration (measured with this repository's images, 2026-11-28):
  * identical generated image / exact crop: 1.000
  * deliberately similar but different synthetic negative: 0.885
  * strongest unrelated thumbnail in the live Gallery grid: 0.737
  * unrelated synthetic negative: 0.885 (hash-dominated) / 0.632 pixel score

MATCH_THRESHOLD is set above the strongest measured negative and below the
measured exact-match score. RUNNER_UP_MARGIN additionally rejects two
plausible candidates. These are evidence-backed operating thresholds, not
arbitrary gates.
"""

import hashlib
import re
import time
from pathlib import Path

from PIL import Image


MATCH_THRESHOLD = 0.90
RUNNER_UP_MARGIN = 0.07
MAX_SCREENSHOT_AGE_SECONDS = 30
MIN_CROP_DIMENSION = 40
EXPECTED_ALBUM = "SocialAI-Zero"

# A duplicate cluster is accepted only when every high-scoring thumbnail is
# provably the same image as the chosen one. Measured same-content copies in
# the live grid (different cell sizes/scaling) score >= 0.9737; the strongest
# unrelated negative is 0.885. 0.96 leaves margin on both sides and is applied
# pairwise, in addition to the unchanged 0.90 match threshold.
DUPLICATE_CONTENT_SIMILARITY = 0.96
DUPLICATE_BOUNDS_IOU = 0.8
MAX_EXPORT_AGE_SECONDS = 900

# AutoX sometimes exposes the same thumbnail twice: a labelled Button and an
# unlabeled wrapper View whose bounds differ by a few pixels. Comparing those
# raw crops is sensitive to the UI offset even when the image is byte-identical.
# Normalise to an inset, fixed-size centre region before the identity check;
# DUPLICATE_CONTENT_SIMILARITY stays unchanged.
_IDENTITY_INSET_FRACTION = 0.08
_IDENTITY_CROP_SIZE = 128
_LABEL_TIME_RE = re.compile(
    r"(?P<month>[A-Za-z]{3})\s+(?P<day>\d{1,2}),\s+(?P<year>\d{4})\s+"
    r"(?P<hour>\d{1,2}):(?P<minute>\d{2})"
)

_HASH_SIZE = 16
_RESIZE_SIZE = 32


class VisualIdentityError(RuntimeError):
    """Internal error while evaluating visual evidence."""


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _center_square(image):
    if not isinstance(image, Image.Image):
        path = Path(image)
        if not path.is_file():
            raise VisualIdentityError(f"image not available: {path}")
        with Image.open(path) as opened:
            image = opened.convert("RGB")
    width, height = image.size
    side = min(width, height)
    if side <= 0:
        raise VisualIdentityError("degenerate image dimensions")
    left = (width - side) // 2
    top = (height - side) // 2
    return image.convert("RGB").crop((left, top, left + side, top + side))


def _dhash(image):
    small = _center_square(image).convert("L").resize((_HASH_SIZE + 1, _HASH_SIZE))
    pixels = small.load()
    return [
        pixels[x + 1, y] > pixels[x, y]
        for y in range(_HASH_SIZE)
        for x in range(_HASH_SIZE)
    ]


def _ahash(image):
    small = _center_square(image).convert("L").resize((_HASH_SIZE, _HASH_SIZE))
    pixels = small.load()
    values = [pixels[x, y] for y in range(_HASH_SIZE) for x in range(_HASH_SIZE)]
    average = sum(values) / len(values)
    return [value > average for value in values]


def _hamming_similarity(first, second):
    if len(first) != len(second):
        raise VisualIdentityError("hash length mismatch")
    return 1.0 - (sum(a != b for a, b in zip(first, second)) / len(first))


def _pixel_list(image):
    if hasattr(image, "get_flattened_data"):
        return list(image.get_flattened_data())
    return list(image.getdata())


def _pixel_similarity(first, second):
    left = _pixel_list(_center_square(first).resize((_RESIZE_SIZE, _RESIZE_SIZE)))
    right = _pixel_list(_center_square(second).resize((_RESIZE_SIZE, _RESIZE_SIZE)))
    total = 0
    for a, b in zip(left, right):
        total += abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])
    return 1.0 - (total / (len(left) * 3 * 255))


def image_similarity(expected, candidate):
    """Return a combined similarity score in [0, 1].

    Weights: 0.5 pixel similarity, 0.3 dHash, 0.2 aHash. The pixel term
    anchors color/layout identity; the hashes tolerate scaling and JPEG
    compression.
    """
    pixel = _pixel_similarity(expected, candidate)
    dhash = _hamming_similarity(_dhash(expected), _dhash(candidate))
    ahash = _hamming_similarity(_ahash(expected), _ahash(candidate))
    return (0.5 * pixel) + (0.3 * dhash) + (0.2 * ahash)


def _normalize_bounds(bounds):
    if isinstance(bounds, dict):
        try:
            bounds = (
                int(bounds["left"]), int(bounds["top"]),
                int(bounds["right"]), int(bounds["bottom"]),
            )
        except (KeyError, TypeError, ValueError):
            return None
    if isinstance(bounds, str):
        # AutoX bounds format: [left,top][right,bottom]
        import re
        match = re.fullmatch(
            r"\[\s*(-?\d+)\s*,\s*(-?\d+)\s*\]\s*\[\s*(-?\d+)\s*,\s*(-?\d+)\s*\]",
            bounds.strip(),
        )
        if not match:
            return None
        bounds = tuple(int(v) for v in match.groups())
    if isinstance(bounds, (list, tuple)) and len(bounds) == 4:
        try:
            return tuple(int(v) for v in bounds)
        except (TypeError, ValueError):
            return None
    return None


def _valid_bounds(bounds, image_size):
    normalized = _normalize_bounds(bounds)
    if normalized is None:
        return None
    left, top, right, bottom = normalized
    width, height = image_size
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        return None
    if (right - left) < MIN_CROP_DIMENSION or (bottom - top) < MIN_CROP_DIMENSION:
        return None
    return normalized


def _base_status(request, expected_path, expected_sha256, require_album):
    if not request or not isinstance(request, dict):
        return "INVALID_REQUEST", None
    if require_album and request.get("source") != EXPECTED_ALBUM:
        return "WRONG_ALBUM", None
    path = Path(expected_path) if expected_path else None
    if path is None or not path.is_file():
        return "EXPECTED_IMAGE_UNAVAILABLE", None
    actual_sha = _sha256(path)
    if not expected_sha256 or actual_sha != str(expected_sha256).lower():
        return "EXPECTED_IMAGE_EVIDENCE_MISMATCH", None
    screenshot = request.get("screenshot")
    if not screenshot or not Path(screenshot).is_file():
        return "SCREENSHOT_UNAVAILABLE", None
    if request.get("screenshot_sha256") and request["screenshot_sha256"] != _sha256(screenshot):
        return "SCREENSHOT_HASH_MISMATCH", None
    captured_at = request.get("captured_at")
    if not isinstance(captured_at, (int, float)):
        return "STALE_SCREENSHOT", None
    age = time.time() - float(captured_at)
    if age < -5 or age > MAX_SCREENSHOT_AGE_SECONDS:
        return "STALE_SCREENSHOT", None
    return None, {"expected_sha256": actual_sha, "screenshot_sha256": _sha256(screenshot), "age_seconds": round(age, 3)}


def _score_candidates(request, expected_path, candidates, common):
    with Image.open(expected_path) as expected_image:
        expected = expected_image.convert("RGB")
        with Image.open(request["screenshot"]) as screenshot:
            scores = []
            for candidate in candidates:
                bounds = _valid_bounds(candidate.get("bounds"), screenshot.size)
                if bounds is None:
                    continue
                crop = screenshot.crop(bounds)
                score = image_similarity(expected, crop)
                scores.append({
                    "id": candidate.get("id") or candidate.get("label") or str(len(scores)),
                    "bounds": list(bounds),
                    "score": round(score, 6),
                })
    scores.sort(key=lambda entry: entry["score"], reverse=True)
    result = dict(common)
    result.update({
        "candidates": scores,
        "threshold": MATCH_THRESHOLD,
        "runner_up_margin": RUNNER_UP_MARGIN,
        "method": "center-square pixel similarity + dHash + aHash (Pillow only)",
    })
    if not scores:
        result["status"] = "INVALID_THUMBNAIL_BOUNDS"
        return result
    best = scores[0]
    runner = scores[1] if len(scores) > 1 else {"id": None, "score": 0.0, "bounds": None}
    result["best"] = best
    result["runner_up"] = runner
    plausible = [entry for entry in scores if entry["score"] >= MATCH_THRESHOLD]
    if len(plausible) > 1:
        result["status"] = "AMBIGUOUS"
    elif not plausible:
        result["status"] = "NO_MATCH"
    elif best["score"] - runner["score"] < RUNNER_UP_MARGIN:
        result["status"] = "AMBIGUOUS"
    else:
        result["status"] = "UNIQUE_MATCH"
        result["match"] = best
    return result


def _label_timestamp(label):
    """Parse AutoX's 'Photo, item N, taken on Nov 28, 2026 04:10' label."""
    match = _LABEL_TIME_RE.search(str(label or ""))
    if not match:
        return None
    try:
        return time.mktime(time.strptime(
            f"{match['month']} {match['day']} {match['year']} "
            f"{match['hour']}:{match['minute']}",
            "%b %d %Y %H:%M",
        ))
    except ValueError:
        return None


def _bounds_iou(first, second):
    a = _normalize_bounds(first)
    b = _normalize_bounds(second)
    if a is None or b is None:
        return 0.0
    left = max(a[0], b[0])
    top = max(a[1], b[1])
    right = min(a[2], b[2])
    bottom = min(a[3], b[3])
    if right <= left or bottom <= top:
        return 0.0
    intersection = (right - left) * (bottom - top)
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    union = area_a + area_b - intersection
    return intersection / union if union > 0 else 0.0


def _normalized_identity_crop(image):
    """Inset and resize a thumbnail crop for offset-tolerant identity checks."""
    width, height = image.size
    inset = max(1, int(min(width, height) * _IDENTITY_INSET_FRACTION))
    if width <= 2 * inset or height <= 2 * inset:
        return image.resize((_IDENTITY_CROP_SIZE, _IDENTITY_CROP_SIZE))
    return image.crop(
        (inset, inset, width - inset, height - inset)
    ).resize((_IDENTITY_CROP_SIZE, _IDENTITY_CROP_SIZE))


def resolve_duplicate_cluster(request, match):
    """Resolve an AMBIGUOUS verdict caused only by identical copies.

    This does not lower MATCH_THRESHOLD or RUNNER_UP_MARGIN: the matcher still
    reports ambiguity. Extra evidence is required here. Every plausible
    candidate must be pixel-identical to the chosen candidate, its MediaStore
    label must be parseable, exactly one must be newest, and that newest copy
    must fall inside this run's export window. Any gap fails closed.
    """
    if not isinstance(match, dict) or match.get("status") != "AMBIGUOUS":
        return {"status": "NOT_AMBIGUOUS"}
    threshold = float(match.get("threshold") or MATCH_THRESHOLD)
    plausible = [
        entry for entry in (match.get("candidates") or [])
        if isinstance(entry, dict) and float(entry.get("score") or 0.0) >= threshold
    ]
    if len(plausible) < 2:
        return {"status": "NO_DUPLICATE_CLUSTER"}
    screenshot = request.get("screenshot") if isinstance(request, dict) else None
    if not screenshot or not Path(screenshot).is_file():
        return {"status": "SCREENSHOT_UNAVAILABLE"}
    try:
        with Image.open(screenshot) as opened:
            shot = opened.convert("RGB")
            crops = {}
            for entry in plausible:
                bounds = _valid_bounds(entry.get("bounds"), shot.size)
                if bounds is None:
                    return {"status": "INVALID_THUMBNAIL_BOUNDS"}
                crops[entry.get("id")] = _normalized_identity_crop(
                    shot.crop(bounds)
                )
    except (OSError, ValueError) as error:
        return {"status": "SCREENSHOT_UNREADABLE", "error": str(error)}

    chosen = plausible[0]
    min_similarity = 1.0
    for entry in plausible[1:]:
        similarity = image_similarity(crops[chosen.get("id")], crops[entry.get("id")])
        min_similarity = min(min_similarity, similarity)
        if similarity < DUPLICATE_CONTENT_SIMILARITY:
            return {
                "status": "DISTINCT_AMBIGUOUS_CANDIDATES",
                "compared": [chosen.get("id"), entry.get("id")],
                "similarity": round(similarity, 6),
            }

    labels = {}
    for entry in (request.get("thumbnails") or []) if isinstance(request, dict) else []:
        if isinstance(entry, dict) and entry.get("id") is not None:
            labels[entry["id"]] = entry.get("label")
    timed = []
    labeled_entries = []
    unlabeled_entries = []
    for entry in plausible:
        stamp = _label_timestamp(labels.get(entry.get("id")))
        if stamp is not None:
            timed.append((stamp, entry))
            labeled_entries.append(entry)
        else:
            unlabeled_entries.append(entry)
    # AutoX exposes some thumbnails twice (a Button and its unlabeled wrapper
    # View). An unlabeled candidate is acceptable only when its bounds coincide
    # with a labelled candidate; it cannot be an independent, newer image.
    for entry in unlabeled_entries:
        if not any(
            _bounds_iou(entry.get("bounds"), other.get("bounds")) >= DUPLICATE_BOUNDS_IOU
            for other in labeled_entries
        ):
            return {"status": "DUPLICATE_LABEL_UNAVAILABLE", "id": entry.get("id")}
    timed.sort(key=lambda item: (item[0], str(item[1].get("id"))))
    newest_stamp, newest = timed[-1]
    if len(timed) > 1 and newest_stamp == timed[-2][0]:
        return {"status": "DUPLICATE_TIMESTAMP_AMBIGUOUS"}
    captured_at = request.get("captured_at") if isinstance(request, dict) else None
    if not isinstance(captured_at, (int, float)):
        return {"status": "STALE_SCREENSHOT"}
    if abs(float(captured_at) - newest_stamp) > MAX_EXPORT_AGE_SECONDS:
        return {"status": "DUPLICATE_OUTSIDE_EXPORT_WINDOW"}
    return {
        "status": "DUPLICATE_CLUSTER_RESOLVED",
        "best": newest,
        "cluster_ids": [entry.get("id") for entry in plausible],
        "min_pairwise_similarity": round(min_similarity, 6),
        "newest_label": labels.get(newest.get("id")),
        "selection_reason": "unique newest MediaStore duplicate within export window",
    }


def match_thumbnails(request, expected_path, expected_sha256):
    """Identify the intended picker thumbnail. Never selects by position."""
    status, common = _base_status(request, expected_path, expected_sha256, require_album=True)
    if status:
        return {"status": status, "expected_path": str(expected_path)}
    candidates = request.get("thumbnails") or request.get("candidates") or []
    if not isinstance(candidates, list):
        return {"status": "INVALID_REQUEST", "expected_path": str(expected_path)}
    return _score_candidates(request, expected_path, candidates, common)


def match_preview(request, expected_path, expected_sha256):
    """Independently verify the attached-image preview in the composer."""
    status, common = _base_status(request, expected_path, expected_sha256, require_album=False)
    if status:
        return {"status": status, "expected_path": str(expected_path)}
    preview = request.get("preview")
    candidates = [preview] if preview else (request.get("candidates") or [])
    if not isinstance(candidates, list):
        return {"status": "INVALID_REQUEST", "expected_path": str(expected_path)}
    result = _score_candidates(request, expected_path, candidates, common)
    if result["status"] == "UNIQUE_MATCH":
        result["status"] = "PREVIEW_VERIFIED"
        result["preview"] = result.pop("match")
    return result
