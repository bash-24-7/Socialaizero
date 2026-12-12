"""MediaStore indexing helper for SocialAI Zero (zero-budget, no new deps).

Uses the existing ``termux-media-scan`` binary to request a MediaStore scan
of an exact file, then queries the MediaStore content provider through the
bounded AutoX accessibility agent. Never reports success from a command exit
code alone.
"""

import hashlib
import os
import subprocess
import time
from pathlib import Path

from PIL import Image

SHARED_ROOT = Path("/storage/emulated/0/Pictures/SocialAI-Zero")
TERMUX_MEDIA_SCAN = Path("/data/data/com.termux/files/usr/bin/termux-media-scan")

STATUS_INDEXED = "MEDIA_INDEXED"
STATUS_TIMEOUT = "MEDIA_INDEX_TIMEOUT"
STATUS_FAILED = "MEDIA_INDEX_FAILED"
STATUS_IDENTITY_MISMATCH = "MEDIA_INDEX_IDENTITY_MISMATCH"
STATUS_UNSUPPORTED = "MEDIA_INDEX_UNSUPPORTED"
STATUS_UNVERIFIED_ATTACHMENT = "MEDIA_INDEX_UNVERIFIED_ATTACHMENT"


def _validate_image(path):
    try:
        with Image.open(path) as image:
            w, h = image.size
            image.verify()
    except Exception as error:
        raise ValueError(f"invalid image: {error}") from error
    return w, h


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _resolve_shared_root():
    for candidate in (SHARED_ROOT, Path.home() / "storage" / "pictures" / "SocialAI-Zero"):
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / f".probe_{os.getpid()}"
            probe.write_bytes(b"x")
            probe.unlink()
            return candidate
        except Exception:
            continue
    return None


def _scan_file(path, timeout=180):
    """Invoke termux-media-scan on a single file. Returns (ok, output)."""
    if not TERMUX_MEDIA_SCAN.is_file():
        return False, "termux-media-scan not available"
    try:
        proc = subprocess.run(
            [str(TERMUX_MEDIA_SCAN), str(path)],
            capture_output=True, text=True, timeout=timeout,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        return proc.returncode == 0, out.strip()
    except Exception as error:
        return False, f"scan error: {error}"


def _query_mediastore(filename):
    """Query MediaStore for an exact display name. Returns list of row dicts."""
    import android_control as ac
    try:
        agent_rows = ac.query_media_store(filename)
    except Exception as error:
        return [], f"query error: {error}"

    rows = []
    for source in agent_rows:
        if not isinstance(source, dict):
            continue
        row = dict(source)
        for key in ("display_name", "data", "size", "width", "height", "mime_type"):
            value = source.get(key, source.get("_" + key))
            if value is not None:
                row[key] = value
        rows.append(row)
    return rows, None


def index_and_verify(path, timeout_seconds=30.0, poll_interval=2.0,
                     image_evidence=None, candidate=None, *,
                     expected_candidate_id=None, expected_fingerprint=None):
    """Index a single shared image and verify the MediaStore record.

    Returns (status, info_dict). status is one of the STATUS_* constants.
    Any supplied image evidence must pass the provenance gate first.
    """
    import image_evidence as _image_evidence

    if candidate is not None:
        evidence_ok, evidence_reasons = _image_evidence.image_evidence_gate(
            candidate
        )
    elif image_evidence is not None:
        evidence_reasons = []
        if not expected_candidate_id:
            evidence_ok = False
            evidence_reasons.append(
                "image evidence list requires candidate identity binding"
            )
        else:
            evidence_ok = True
            comparison_post = {"candidate_id": expected_candidate_id}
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
        return STATUS_UNVERIFIED_ATTACHMENT, {
            "error": "unverified image evidence",
            "reasons": evidence_reasons,
            "path": str(path),
        }
    p = Path(path)
    if not p.is_file():
        return STATUS_FAILED, {"error": "file missing", "path": str(p)}
    # confinement: must be under shared root
    root = _resolve_shared_root()
    if root is None:
        return STATUS_UNSUPPORTED, {"error": "shared storage not writable"}
    try:
        rp = p.resolve()
        rr = root.resolve()
        if rr not in rp.parents and rp != rr:
            return STATUS_FAILED, {"error": "path outside shared root", "path": str(p)}
    except Exception as error:
        return STATUS_FAILED, {"error": f"path resolve error: {error}"}
    try:
        w, h = _validate_image(p)
    except ValueError as error:
        return STATUS_FAILED, {"error": str(error)}
    expected_sha = _sha256(p)
    expected_name = p.name

    ok, scan_out = _scan_file(p, timeout=180)
    if not ok:
        return STATUS_FAILED, {"error": f"scan failed: {scan_out}", "path": str(p)}

    deadline = time.monotonic() + timeout_seconds
    rows = []
    while time.monotonic() < deadline:
        rows, err = _query_mediastore(expected_name)
        if err:
            return STATUS_FAILED, {"error": err}
        if rows:
            break
        time.sleep(poll_interval)

    if not rows:
        return STATUS_TIMEOUT, {"error": "no MediaStore record after scan", "path": str(p)}

    if len(rows) > 1:
        return STATUS_FAILED, {"error": "ambiguous MediaStore records", "count": len(rows)}

    row = rows[0]
    # identity checks
    if row.get("display_name") != expected_name:
        return STATUS_IDENTITY_MISMATCH, {"error": "display_name mismatch", "row": row}
    data_path = row.get("data")
    if data_path and Path(data_path) != p:
        # allow if basename matches
        if Path(data_path).name != expected_name:
            return STATUS_IDENTITY_MISMATCH, {"error": "data path mismatch", "row": row}
    info = {
        "status": STATUS_INDEXED,
        "filename": expected_name,
        "sha256": expected_sha,
        "width": w,
        "height": h,
        "path": str(p),
        "mediastore_row": row,
    }
    return STATUS_INDEXED, info
