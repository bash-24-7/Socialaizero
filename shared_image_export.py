"""Shared-storage image export for SocialAI Zero (MBS gallery handoff).

Keeps the original private image untouched and exports a validated copy to
shared storage under /storage/emulated/0/Pictures/SocialAI-Zero/ so the MBS
Gallery picker can surface it. No Cloudflare calls; pure file I/O + PIL.
"""

import hashlib
import os
import shutil
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

SHARED_ROOT = Path("/storage/emulated/0/Pictures/SocialAI-Zero")
FALLBACK_SHARED_ROOT = Path.home() / "storage" / "pictures" / "SocialAI-Zero"


class SharedImageExportError(RuntimeError):
    """Raised when export validation or I/O fails."""


def _resolve_root():
    for candidate in (SHARED_ROOT, FALLBACK_SHARED_ROOT):
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            test = candidate / f".probe_{uuid.uuid4().hex[:6]}"
            test.write_bytes(b"x")
            test.unlink()
            return candidate
        except Exception:
            continue
    raise SharedImageExportError("shared storage not writable")


def _validate_image(path):
    try:
        from PIL import Image
    except ImportError as error:
        raise SharedImageExportError("PIL required") from error
    try:
        with Image.open(path) as image:
            w, h = image.size
            image.verify()
    except Exception as error:
        raise SharedImageExportError(f"invalid image {path}: {error}") from error
    return w, h


def _safe_filename(source_name, identity):
    base = Path(source_name).stem or "image"
    safe = "".join(c for c in base if c.isalnum() or c in ("-", "_"))[:60] or "image"
    ident = "".join(c for c in str(identity or "x") if c.isalnum() or c in ("-", "_"))[:40] or "x"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    return f"socialai_{ident}_{stamp}_{uuid.uuid4().hex[:6]}_{safe}.png"


def export_shared_image(source_path, identity=None, out_root=None,
                        image_evidence=None, candidate=None, *,
                        expected_candidate_id=None, expected_fingerprint=None):
    """Export a validated copy of source_path to shared storage.

    Returns dict: {ok, private_path, shared_path, sha256, width, height, mime_type, error}.
    Never reports success unless the destination file exists and validates,
    and any supplied image-evidence records are provenance-verified.
    """
    import image_evidence as _image_evidence

    if candidate is not None:
        evidence_ok, evidence_reasons = _image_evidence.image_evidence_gate(
            candidate
        )
    elif image_evidence is not None:
        evidence_reasons = []
        expected_id = expected_candidate_id or identity
        if not expected_id:
            evidence_ok = False
            evidence_reasons.append(
                "image evidence list requires candidate identity binding"
            )
        else:
            evidence_ok = True
            comparison_post = {"candidate_id": expected_id}
            if expected_fingerprint:
                comparison_post["fingerprint"] = expected_fingerprint
            for record in image_evidence or []:
                ok, why = _image_evidence.is_verified_image_evidence(
                    record, comparison_post
                )
                if not ok:
                    evidence_ok = False
                    evidence_reasons.extend(why)
    else:
        evidence_ok, evidence_reasons = True, []
    if not evidence_ok:
        return {
            "ok": False,
            "error": "UNVERIFIED_IMAGE_EVIDENCE",
            "error_reasons": evidence_reasons,
            "private_path": str(source_path),
            "shared_path": None,
        }
    source = Path(source_path)
    if not source.is_file():
        return {"ok": False, "error": f"source missing: {source}",
                "private_path": str(source), "shared_path": None}
    try:
        w, h = _validate_image(source)
    except SharedImageExportError as error:
        return {"ok": False, "error": str(error),
                "private_path": str(source), "shared_path": None}
    root = Path(out_root) if out_root else _resolve_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
    except Exception as error:
        return {"ok": False, "error": f"mkdir failed: {error}",
                "private_path": str(source), "shared_path": None}
    name = _safe_filename(source.name, identity)
    dest = root / name
    # atomic-ish: write to temp then rename
    tmp = root / f".tmp_{uuid.uuid4().hex}"
    try:
        shutil.copy2(source, tmp)
        # validate the copy before promoting
        _validate_image(tmp)
        os.replace(tmp, dest)
    except Exception as error:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        return {"ok": False, "error": f"write failed: {error}",
                "private_path": str(source), "shared_path": None}
    # final validation
    try:
        dw, dh = _validate_image(dest)
    except SharedImageExportError as error:
        try:
            dest.unlink(missing_ok=True)
        except Exception:
            pass
        return {"ok": False, "error": str(error),
                "private_path": str(source), "shared_path": None}
    sha = hashlib.sha256(dest.read_bytes()).hexdigest()
    return {
        "ok": True,
        "private_path": str(source),
        "shared_path": str(dest),
        "sha256": sha,
        "width": dw,
        "height": dh,
        "mime_type": "image/png" if dest.suffix.lower() == ".png" else "image/jpeg",
        "error": None,
    }
