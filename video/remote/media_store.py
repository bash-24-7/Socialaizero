"""Candidate-bound MP4 MediaStore registration through the bounded AutoX agent."""
from __future__ import annotations

import hashlib
from pathlib import Path
import shutil

from video.remote.protocol import ID_RE


class VideoMediaStoreError(RuntimeError):
    pass


def register_video(video_path, job_id, candidate_id, agent, staging_root):
    if not ID_RE.fullmatch(job_id or "") or not ID_RE.fullmatch(candidate_id or ""):
        raise VideoMediaStoreError("video_job_or_candidate_invalid")
    source = Path(video_path)
    data = source.read_bytes()
    if len(data) < 16 or data[4:8] != b"ftyp":
        raise VideoMediaStoreError("video_mp4_magic_invalid")
    staging = Path(staging_root) / job_id
    staging.mkdir(parents=True, exist_ok=True)
    staged = staging / f"{candidate_id}__{job_id}.mp4"
    if staged.exists() and staged.read_bytes() != data:
        raise VideoMediaStoreError("video_staging_collision")
    if source.resolve() != staged.resolve():
        shutil.copyfile(source, staged)
    if hashlib.sha256(staged.read_bytes()).hexdigest() != hashlib.sha256(data).hexdigest():
        raise VideoMediaStoreError("video_staging_checksum_mismatch")
    result = agent.media_insert_video(
        staged, display_name=staged.name, relative_path="Movies/SocialAI-Zero",
    )
    if not isinstance(result, dict) or not result.get("ok"):
        raise VideoMediaStoreError(str((result or {}).get("error_code") or "VIDEO_MEDIA_INSERT_FAILED"))
    payload = result.get("data") or {}
    row = payload.get("row") or {}
    if not payload.get("uri") or row.get("_display_name") != staged.name:
        raise VideoMediaStoreError("VIDEO_MEDIA_IDENTITY_MISMATCH")
    if str(row.get("relative_path") or "").strip("/") != "Movies/SocialAI-Zero":
        raise VideoMediaStoreError("VIDEO_MEDIA_RELATIVE_PATH_MISMATCH")
    if str(row.get("mime_type")) != "video/mp4" or int(row.get("_size") or 0) != len(data):
        raise VideoMediaStoreError("VIDEO_MEDIA_METADATA_MISMATCH")
    if str(row.get("is_pending")) != "0":
        raise VideoMediaStoreError("VIDEO_MEDIA_PENDING_STATE_INVALID")
    return {
        "status": "VIDEO_MEDIA_INDEXED", "job_id": job_id, "candidate_id": candidate_id,
        "uri": payload["uri"], "display_name": staged.name,
        "relative_path": "Movies/SocialAI-Zero", "sha256": hashlib.sha256(data).hexdigest(),
        "staged_path": str(staged), "mediastore_path": row.get("_data"),
        "row": row,
    }
