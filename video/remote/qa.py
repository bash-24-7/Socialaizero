"""Deterministic technical/editorial QA and representative scene-frame extraction."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from video.quality_assurance import validate_video_file
from video.remote.asset_ledger import AssetRightsLedger
from video.remote.subtitles import build_srt


def _extract(runner, video, frame, seconds):
    completed = runner.run([
        "ffmpeg", "-y", "-loglevel", "error", "-ss", str(seconds),
        "-i", str(video), "-frames:v", "1", str(frame),
    ], capture_output=True, text=True, timeout=60, check=False)
    valid = frame.is_file() and frame.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    return {"name": frame.name, "passed": completed.returncode == 0 and valid, "path": str(frame)}


def run_production_qa(manifest, ledger, video_path, srt_path, work_dir, *, runner=None):
    runner = runner or subprocess
    work_dir = Path(work_dir)
    report = validate_video_file(
        video_path, job_dir=work_dir, runner=runner, full_decode=True,
    )
    checks = list(report["checks"])
    candidate_id = manifest["candidate_id"]
    try:
        AssetRightsLedger.validate(ledger, candidate_id)
        unresolved = [entry["asset_id"] for entry in ledger["assets"] if entry["verification_status"] != "VERIFIED"]
        checks.append({"name": "asset_rights", "passed": not unresolved, "detail": unresolved})
    except Exception as error:
        checks.append({"name": "asset_rights", "passed": False, "detail": type(error).__name__})
    try:
        _, cues = build_srt(manifest)
        checks.append({"name": "subtitle_timing", "passed": Path(srt_path).is_file() and bool(cues), "detail": len(cues)})
    except ValueError as error:
        checks.append({"name": "subtitle_timing", "passed": False, "detail": str(error)})
    seen = set()
    repetitive = []
    clipped = []
    for scene in manifest["video"]["scenes"]:
        signature = (scene["visual_type"], scene["main_visual_subject"].strip().casefold(), scene["on_screen_text"].strip().casefold())
        if signature in seen:
            repetitive.append(scene["scene_id"])
        seen.add(signature)
        if len(scene["on_screen_text"]) > 120 or len(scene["narration"]) > 900:
            clipped.append(scene["scene_id"])
    checks.append({"name": "scene_repetition", "passed": not repetitive, "detail": repetitive})
    checks.append({"name": "text_length_bounds", "passed": not clipped, "detail": clipped})
    frame_dir = work_dir / "preview_frames"
    frame_dir.mkdir(parents=True, exist_ok=True)
    frames = []
    for scene in manifest["video"]["scenes"]:
        midpoint = (scene["start_seconds"] + scene["end_seconds"]) / 2
        frames.append(_extract(runner, video_path, frame_dir / f"{scene['scene_id']}-middle.png", midpoint))
        transition = min(scene["end_seconds"] - 0.01, scene["start_seconds"] + 0.2)
        frames.append(_extract(runner, video_path, frame_dir / f"{scene['scene_id']}-transition.png", transition))
    checks.append({"name": "representative_frames", "passed": all(item["passed"] for item in frames), "detail": len(frames)})
    report.update({
        "status": "PASS" if all(item["passed"] for item in checks) else "FAIL",
        "job_id": manifest["job_id"], "candidate_id": candidate_id,
        "checks": checks, "preview_frames": frames, "creative_review": None,
    })
    (work_dir / "qa_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
