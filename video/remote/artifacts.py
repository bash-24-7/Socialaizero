"""Complete immutable job packages and checksum-verified repository upload."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import zipfile


def _write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")


def _copy(source, destination):
    if destination.exists() and destination.read_bytes() != Path(source).read_bytes():
        raise RuntimeError(f"artifact_overwrite_refused:{destination.name}")
    if not destination.exists():
        shutil.copyfile(source, destination)


def build_artifact_package(work_dir, package_dir, job, manifest, ledger, qa_report, srt_text, render_result):
    package_dir = Path(package_dir)
    if package_dir.exists() and any(package_dir.iterdir()):
        raise RuntimeError("job_package_already_exists")
    package_dir.mkdir(parents=True, exist_ok=True)
    _copy(render_result["video_path"], package_dir / "final_video.mp4")
    _copy(render_result["thumbnail_path"], package_dir / "thumbnail.jpg")
    social = job["phone_content"]
    caption = social.get("instagram_caption") or social.get("ig_caption") or ""
    (package_dir / "caption.txt").write_text(caption, encoding="utf-8")
    hashtags = social.get("hashtags", [])
    (package_dir / "hashtags.txt").write_text(" ".join(hashtags) + "\n", encoding="utf-8")
    _write_json(package_dir / "youtube_metadata.json", {
        "job_id": job["job_id"], "candidate_id": job["candidate_id"],
        "title": social.get("youtube_title") or social.get("yt_title"),
        "description": social.get("youtube_description") or social.get("yt_description"),
        "hashtags": hashtags, "thumbnail": "thumbnail.jpg", "video": "final_video.mp4",
        "visibility": "private", "made_for_kids": False,
        "synthetic_content_disclosure": "review_required",
    })
    (package_dir / "subtitles.srt").write_text(srt_text, encoding="utf-8")
    _write_json(package_dir / "production_manifest.json", manifest)
    _write_json(package_dir / "asset_ledger.json", ledger)
    _write_json(package_dir / "qa_report.json", qa_report)
    for optional in ("cost_report.json", "audio_report.json"):
        source = Path(work_dir) / optional
        if source.is_file():
            _copy(source, package_dir / optional)
    preview_source = Path(work_dir) / "preview_frames"
    if preview_source.is_dir():
        shutil.copytree(preview_source, package_dir / "preview_frames", dirs_exist_ok=False)
    with zipfile.ZipFile(package_dir / "preview_frames.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted((package_dir / "preview_frames").glob("*.png")):
            archive.write(path, f"preview_frames/{path.name}")
    checksums = {}
    for path in sorted(package_dir.rglob("*")):
        if path.is_file() and path.name != "artifact_checksums.json":
            checksums[str(path.relative_to(package_dir)).replace("\\", "/")] = hashlib.sha256(path.read_bytes()).hexdigest()
    _write_json(package_dir / "artifact_checksums.json", {
        "job_id": job["job_id"], "candidate_id": job["candidate_id"], "files": checksums,
    })
    return package_dir


def upload_artifact_package(repository, job_id, package_dir):
    package_dir = Path(package_dir)
    for name in (
        "final_video.mp4", "thumbnail.jpg", "caption.txt", "hashtags.txt",
        "youtube_metadata.json", "subtitles.srt", "production_manifest.json",
        "asset_ledger.json", "qa_report.json", "preview_frames.zip",
    ):
        path = package_dir / name
        media_type = "video/mp4" if name.endswith(".mp4") else "application/octet-stream"
        repository.put_artifact(job_id, name, path.read_bytes(), media_type)
    for optional in ("cost_report.json", "audio_report.json"):
        path = package_dir / optional
        if path.is_file():
            repository.put_artifact(job_id, optional, path.read_bytes(), "application/json")
    checksum_path = package_dir / "artifact_checksums.json"
    repository.put_artifact(job_id, "artifact_checksums.json", checksum_path.read_bytes(), "application/json")
