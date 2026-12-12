"""Deterministic media and visual-quality checks for rendered video files."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

from video.production_schema import validate_production_fields as _validate_production_fields


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _frame_rate(value):
    try:
        numerator, denominator = str(value).split("/", 1)
        result = float(numerator) / float(denominator)
        return result if result > 0 else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _faststart(path):
    try:
        with Path(path).open("rb") as stream:
            while True:
                header = stream.read(8)
                if len(header) < 8:
                    return False
                size = int.from_bytes(header[:4], "big")
                kind = header[4:8]
                header_size = 8
                if size == 1:
                    extended = stream.read(8)
                    if len(extended) < 8:
                        return False
                    size = int.from_bytes(extended, "big")
                    header_size = 16
                if size < header_size:
                    return False
                if kind == b"moov":
                    return True
                if kind == b"mdat":
                    return False
                stream.seek(size - header_size, 1)
    except OSError:
        return False


def _run(runner, args, timeout=120):
    return runner.run(args, capture_output=True, text=True, timeout=timeout, check=False)


def _check(checks, name, passed, detail):
    checks.append({"name": name, "passed": bool(passed), "detail": detail})


def _probe(path, job_dir, runner):
    completed = _run(runner, [
        "ffprobe", "-v", "error", "-show_streams", "-show_format",
        "-of", "json", str(path),
    ], timeout=30)
    if completed.returncode != 0:
        raise RuntimeError("ffprobe failed")
    data = json.loads(completed.stdout)
    if not isinstance(data, dict):
        raise RuntimeError("ffprobe returned a non-object")
    return data


class _ProotRunner:
    def __init__(self, runner, job_dir):
        self.runner = runner
        self.prefix = [
            "proot-distro", "login", "debian", "--shared-tmp",
            "--bind", f"{job_dir}:{job_dir}", "--",
        ]

    def run(self, args, **kwargs):
        return self.runner.run(self.prefix + list(args), **kwargs)


def validate_video_file(path, *, job_dir=None, runner=None, full_decode=True, proot=False, expected_candidate_id=None):
    """Return a structured QA report; every failure is explicit, never a silent pass."""
    path = Path(path)
    job_dir = Path(job_dir) if job_dir else path.parent
    runner = runner or subprocess
    if proot:
        runner = _ProotRunner(runner, job_dir)
    checks = []
    if expected_candidate_id is not None:
        _check(checks, "candidate_identity", path.parent.name == expected_candidate_id, path.parent.name)
    if not path.is_file() or path.stat().st_size <= 0:
        return {
            "status": "FAIL",
            "video_path": str(path),
            "checks": [{"name": "output_exists", "passed": False, "detail": "missing or empty"}],
        }
    probe = _probe(path, job_dir, runner)
    streams = probe.get("streams") if isinstance(probe.get("streams"), list) else []
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    audio = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)
    _check(checks, "h264", bool(video and video.get("codec_name") == "h264"), video.get("codec_name") if video else None)
    _check(checks, "aac_audio", bool(audio and audio.get("codec_name") == "aac"), audio.get("codec_name") if audio else None)
    dimensions = (video.get("width"), video.get("height")) if video else (None, None)
    _check(checks, "dimensions", dimensions == (1080, 1920), list(dimensions))
    fps = _frame_rate(video.get("avg_frame_rate") or video.get("r_frame_rate")) if video else None
    _check(checks, "fps_30", fps == 30.0, fps)
    try:
        duration = float((probe.get("format") or {}).get("duration"))
    except (TypeError, ValueError):
        duration = 0.0
    _check(checks, "duration_25_45", 25 <= duration <= 45, duration)
    _check(checks, "faststart", _faststart(path), "moov must precede mdat")

    if full_decode:
        decoded = _run(runner, ["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"])
        _check(checks, "full_decode", decoded.returncode == 0, decoded.returncode)
        black = _run(runner, [
            "ffmpeg", "-i", str(path), "-vf", "blackdetect=d=1:pix_th=0.02",
            "-an", "-f", "null", "-",
        ])
        black_text = (black.stdout or "") + (black.stderr or "")
        _check(checks, "no_black_frames", black.returncode == 0 and "black_start:" not in black_text, "blackdetect")
        frozen = _run(runner, [
            "ffmpeg", "-i", str(path), "-vf", "freezedetect=n=-60dB:d=5",
            "-an", "-f", "null", "-",
        ])
        frozen_text = (frozen.stdout or "") + (frozen.stderr or "")
        _check(checks, "no_frozen_frames", frozen.returncode == 0 and "freeze_start:" not in frozen_text, "freezedetect")
        volume = _run(runner, ["ffmpeg", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"])
        volume_text = (volume.stdout or "") + (volume.stderr or "")
        mean = re.search(r"mean_volume:\s*(-?[0-9.]+)", volume_text)
        peak = re.search(r"max_volume:\s*(-?[0-9.]+)", volume_text)
        audible = bool(mean and peak and float(mean.group(1)) > -50 and float(peak.group(1)) > -35)
        _check(checks, "audible_audio", audible, {
            "mean_volume": float(mean.group(1)) if mean else None,
            "max_volume": float(peak.group(1)) if peak else None,
        })

        frame_dir = job_dir / "qa_frames"
        frame_dir.mkdir(parents=True, exist_ok=True)
        for label, seconds in (("start", 0), ("middle", duration / 2), ("end", max(0, duration - 0.1))):
            frame = frame_dir / f"{label}.png"
            extracted = _run(runner, [
                "ffmpeg", "-y", "-loglevel", "error", "-ss", str(seconds),
                "-i", str(path), "-frames:v", "1", str(frame),
            ])
            valid_png = frame.is_file() and frame.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
            _check(checks, f"frame_{label}", extracted.returncode == 0 and valid_png, str(frame))

    props_path = job_dir / "props.json"
    if props_path.is_file():
        props = json.loads(props_path.read_text(encoding="utf-8"))
        total = props.get("totalDuration")
        _check(checks, "props_duration_match", isinstance(total, (int, float)) and abs(total - duration) <= 0.25, total)
        scenes = props.get("scenes") if isinstance(props.get("scenes"), dict) else {}
        for scene_id, scene in scenes.items():
            words = scene.get("words") if isinstance(scene, dict) else []
            audio_present = bool(scene.get("audio")) if isinstance(scene, dict) else False
            _check(checks, f"voice_{scene_id}", audio_present and bool(words), scene.get("audio") if isinstance(scene, dict) else None)
            last_word_end = max((float(word.get("end", 0)) for word in words if isinstance(word, dict)), default=0)
            _check(checks, f"sync_{scene_id}", last_word_end <= float(scene.get("duration", 0)) + 0.01, last_word_end)
        if props.get("production") is not None:
            script = json.loads((job_dir / "script.json").read_text(encoding="utf-8"))
            violations = _validate_production_fields(script)
            _check(checks, "storyboard_contract", not violations, violations)

    return {
        "status": "PASS" if all(item["passed"] for item in checks) else "FAIL",
        "video_path": str(path),
        "candidate_id": expected_candidate_id,
        "sha256": _sha256(path),
        "duration_seconds": duration,
        "fps": fps,
        "checks": checks,
    }
