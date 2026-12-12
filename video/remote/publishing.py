"""Dry-run MBS and YouTube Studio review preparation from verified job packages."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


class PublishingPreparationError(RuntimeError):
    pass


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _verify_files(package_dir):
    package_dir = Path(package_dir)
    checksums = _read(package_dir / "artifact_checksums.json")["files"]
    for name in ("final_video.mp4", "thumbnail.jpg", "caption.txt", "hashtags.txt",
                 "youtube_metadata.json", "subtitles.srt", "production_manifest.json", "asset_ledger.json"):
        path = package_dir / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != checksums.get(name):
            raise PublishingPreparationError(f"publishing_artifact_invalid:{name}")
    return checksums


def ready_package_for_candidate(output_root, candidate_id):
    output_root = Path(output_root)
    if not output_root.is_dir():
        return None
    for status_path in sorted(output_root.glob("*/review_status.json")):
        try:
            status = _read(status_path)
        except (OSError, ValueError):
            continue
        if status.get("candidate_id") != candidate_id or status.get("status") != "READY_FOR_REVIEW":
            continue
        package = status_path.parent
        try:
            _verify_files(package)
        except PublishingPreparationError:
            continue
        return package
    return None


def prepare_publishing(package_dir):
    package_dir = Path(package_dir)
    status = _read(package_dir / "review_status.json")
    if status.get("status") != "READY_FOR_REVIEW":
        raise PublishingPreparationError("phone_review_status_not_ready")
    checksums = _verify_files(package_dir)
    caption = (package_dir / "caption.txt").read_text(encoding="utf-8")
    hashtags = (package_dir / "hashtags.txt").read_text(encoding="utf-8").strip()
    youtube = _read(package_dir / "youtube_metadata.json")
    if not caption.strip() or not youtube.get("title") or not youtube.get("description"):
        raise PublishingPreparationError("publishing_metadata_incomplete")
    if youtube.get("visibility") != "private":
        raise PublishingPreparationError("youtube_review_visibility_must_be_private")
    preparation = {
        "schema_version": 1, "job_id": status["job_id"], "candidate_id": status["candidate_id"],
        "status": "DRY_RUN_READY", "live_publishing": False,
        "media": {"path": str(package_dir / "final_video.mp4"), "sha256": checksums["final_video.mp4"],
                  "type": "video/mp4", "subtitles": str(package_dir / "subtitles.srt")},
        "media_index": _read(package_dir / "media_index.json") if (package_dir / "media_index.json").is_file() else None,
        "meta_business_suite": {
            "facebook_page": "Randomly Wired", "instagram_business": "wiredrandomly",
            "caption": caption, "hashtags": hashtags, "identity_recheck_required": True,
            "candidate_preflight_required": True, "reservation_required": True,
            "reconciliation_required": True, "final_action": "STOP_BEFORE_PUBLISH_OR_SHARE",
        },
        "youtube_studio": {**youtube, "channel_identity_recheck_required": True,
                           "independent_upload_verification_required": True,
                           "final_action": "STOP_BEFORE_UPLOAD"},
    }
    path = package_dir / "publishing_preparation.json"
    path.write_text(json.dumps(preparation, indent=2, ensure_ascii=False), encoding="utf-8")
    return preparation
