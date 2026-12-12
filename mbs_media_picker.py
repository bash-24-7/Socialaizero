"""Deterministic MBS media-picker selection by image identity.

No OCR fallback. Identity is established from the exact exported filename,
dimensions, and SHA-256 of the shared image. The picker's thumbnail/label
must match the expected identity before selection; otherwise fail closed.
"""

import hashlib
import os
from pathlib import Path

STATUS_PICKER_OPEN_FAILED = "PICKER_OPEN_FAILED"
STATUS_GALLERY_SOURCE_UNVERIFIED = "GALLERY_SOURCE_UNVERIFIED"
STATUS_IMAGE_IDENTITY_UNVERIFIED = "IMAGE_IDENTITY_UNVERIFIED"
STATUS_IMAGE_SELECTION_FAILED = "IMAGE_SELECTION_FAILED"
STATUS_IMAGE_SELECTION_VERIFIED = "IMAGE_SELECTION_VERIFIED"
STATUS_IMAGE_ATTACHMENT_VERIFIED = "IMAGE_ATTACHMENT_VERIFIED"
STATUS_MBS_ATTACHMENT_BLOCKED = "MBS_ATTACHMENT_BLOCKED"


def verify_shared_image(path, expected_sha256=None, expected_dimensions=None):
    """Validate a shared image file. Returns (ok, info, reason)."""
    p = Path(path)
    if not p.is_file():
        return False, {}, "file_missing"
    try:
        from PIL import Image
        with Image.open(p) as image:
            w, h = image.size
            image.verify()
    except Exception as error:
        return False, {}, f"unreadable: {error}"
    info = {"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "width": w, "height": h, "filename": p.name}
    if expected_sha256 and info["sha256"] != expected_sha256:
        return False, info, "sha256_mismatch"
    if expected_dimensions and (w, h) != tuple(expected_dimensions):
        return False, info, "dimensions_mismatch"
    return True, info, None


def identify_picker_image(picker_labels, expected_filename, expected_sha256=None,
                         expected_dimensions=None):
    """Identify the exact intended image from picker labels/OCR.

    Returns the matched label dict or None. Exact filename match required;
    ambiguous (multiple matches) or no match -> None (fail closed).
    """
    if not picker_labels or not expected_filename:
        return None
    matches = []
    for label in picker_labels:
        text = str(label.get("text", "")).strip()
        if text == expected_filename:
            matches.append(label)
    if len(matches) != 1:
        return None
    return matches[0]


def identify_by_thumbnail(picker_thumbnails, expected_sha256, expected_dimensions):
    """Identify by thumbnail hash/dimensions. Returns the match or None."""
    if not picker_thumbnails or not expected_sha256:
        return None
    matches = [t for t in picker_thumbnails
               if t.get("sha256") == expected_sha256
               and (not expected_dimensions or t.get("dimensions") == tuple(expected_dimensions))]
    if len(matches) != 1:
        return None
    return matches[0]


def build_selection_plan(expected_filename, expected_sha256=None,
                        expected_dimensions=None, picker_labels=None,
                        picker_thumbnails=None, gallery_source=None):
    """Build a deterministic selection plan or a failure status.

    Returns (status, target) where target is the matched label/thumbnail or None.
    """
    if gallery_source and gallery_source.lower() not in ("gallery", "recent", "photos"):
        return STATUS_GALLERY_SOURCE_UNVERIFIED, None
    # Prefer exact filename match when available.
    if picker_labels:
        m = identify_picker_image(picker_labels, expected_filename,
                                 expected_sha256, expected_dimensions)
        if m is not None:
            return STATUS_IMAGE_SELECTION_VERIFIED, m
    if picker_thumbnails:
        m = identify_by_thumbnail(picker_thumbnails, expected_sha256,
                                  expected_dimensions)
        if m is not None:
            return STATUS_IMAGE_SELECTION_VERIFIED, m
    return STATUS_IMAGE_IDENTITY_UNVERIFIED, None


def verify_attachment_in_composer(composer_text, expected_filename=None,
                                 expected_sha256=None):
    """Verify the intended image is attached in the composer.

    Returns (ok, reason). Requires an explicit marker; generic "attached"
    alone is insufficient.
    """
    text = (composer_text or "").lower()
    if expected_filename and expected_filename.lower() in text:
        return True, "filename_match"
    if expected_sha256 and expected_sha256.lower() in text:
        return True, "sha256_match"
    return False, "no_exact_match"


def status_for_failure(reason):
    mapping = {
        "picker_not_opened": STATUS_PICKER_OPEN_FAILED,
        "source_unverified": STATUS_GALLERY_SOURCE_UNVERIFIED,
        "identity_unverified": STATUS_IMAGE_IDENTITY_UNVERIFIED,
        "selection_failed": STATUS_IMAGE_SELECTION_FAILED,
        "blocked": STATUS_MBS_ATTACHMENT_BLOCKED,
    }
    return mapping.get(reason, STATUS_MBS_ATTACHMENT_BLOCKED)


def verify_visual_identity(expected_sha256, expected_dimensions,
                          picker_thumbnails, screenshot_path=None,
                          stale=False):
    """Verify visual identity of a source image against picker thumbnails.

    Returns (status, details). Status is one of:
      "VISUAL_IDENTITY_CONFIRMED", "VISUAL_IDENTITY_UNCERTAIN",
      "NOT_VISIBLE_IN_MBS".

    Rejects ambiguous (multiple matches), missing reference, missing
    thumbnail, stale screenshot, and low-confidence matches.
    """
    if stale:
        return "VISUAL_IDENTITY_UNCERTAIN", {"reason": "stale_screenshot"}
    if not expected_sha256:
        return "VISUAL_IDENTITY_UNCERTAIN", {"reason": "missing_reference"}
    if not picker_thumbnails:
        return "NOT_VISIBLE_IN_MBS", {"reason": "no_thumbnails"}
    matches = [
        t for t in picker_thumbnails
        if t.get("sha256") == expected_sha256
        and (t.get("dimensions") is None
             or not expected_dimensions
             or t.get("dimensions") == tuple(expected_dimensions))
    ]
    if len(matches) == 1:
        return "VISUAL_IDENTITY_CONFIRMED", {"match": matches[0]}
    if len(matches) > 1:
        return "VISUAL_IDENTITY_UNCERTAIN", {"reason": "ambiguous_matches"}
    # No hash match — try dimensions only as a weaker signal.
    dim_matches = [t for t in picker_thumbnails
                   if expected_dimensions and t.get("dimensions") == tuple(expected_dimensions)]
    if len(dim_matches) == 1:
        return "VISUAL_IDENTITY_UNCERTAIN", {"reason": "dimensions_only"}
    if len(dim_matches) > 1:
        return "VISUAL_IDENTITY_UNCERTAIN", {"reason": "ambiguous_dimensions"}
    return "NOT_VISIBLE_IN_MBS", {"reason": "no_match"}


def unprocessed_staged_images(records):
    """Return records that are staged but not yet reconciled/published."""
    if not isinstance(records, list):
        return []
    out = []
    for r in records:
        if not isinstance(r, dict):
            continue
        if r.get("reconciled") or r.get("published") or r.get("cleaned_up"):
            continue
        out.append(r)
    return out


def staging_allowed(existing_records):
    """One-image-at-a-time policy: allow staging only if no unprocessed
    staged image remains. Does not delete/move/overwrite anything."""
    return len(unprocessed_staged_images(existing_records)) == 0


def reconcile_staging(existing_records):
    """Return (ok, blockers) for staging a new image.

    ok is True only when no unprocessed staged image remains.
    """
    blockers = unprocessed_staged_images(existing_records)
    return len(blockers) == 0, blockers


def cleanup_published_image(private_path, shared_path, *,
                           publication_confirmed=False,
                           publication_uncertain=False):
    """Post-publication cleanup of the shared staging copy.

    Allowed only when publication_confirmed is True and not uncertain.
    Preserves the private canonical original. Returns (ok, reason).
    Never deletes the private path.
    """
    if not publication_confirmed:
        return False, "publication_not_confirmed"
    if publication_uncertain:
        return False, "publication_uncertain"
    if not shared_path:
        return False, "no_shared_path"
    sp = Path(shared_path)
    if not sp.is_file():
        return False, "shared_file_missing"
    # Safety: never touch the private original.
    pp = Path(private_path) if private_path else None
    if pp is not None and sp.resolve() == pp.resolve():
        return False, "shared_equals_private"
    try:
        sp.unlink()
    except Exception as error:
        return False, f"unlink_failed: {error}"
    if sp.exists():
        return False, "unlink_did_not_remove"
    return True, "cleaned"


def verify_cleanup(shared_path):
    """Confirm the shared staging copy is gone."""
    return not Path(shared_path).exists()
