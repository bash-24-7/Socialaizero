"""Offline tests for deterministic media and visual QA."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from video.quality_assurance import validate_video_file


def box(kind, payload=b"x"):
    return (8 + len(payload)).to_bytes(4, "big") + kind + payload


def media_bytes():
    return box(b"ftyp", b"isom") + box(b"moov") + box(b"mdat")


def probe(streams=None):
    return {
        "streams": streams or [
            {"codec_type": "video", "codec_name": "h264", "width": 1080,
             "height": 1920, "avg_frame_rate": "30/1"},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": "35"},
    }


class FakeRunner:
    def __init__(self):
        self.probe = probe()
        self.black_text = ""
        self.frozen_text = ""
        self.mean = -20.0
        self.peak = -3.0
        self.decode_rc = 0
        self.calls = []

    def run(self, args, **kwargs):
        self.calls.append(args)
        if "ffprobe" in args:
            return subprocess.CompletedProcess(args, 0, stdout=json.dumps(self.probe), stderr="")
        if "ffmpeg" in args and args[args.index("ffmpeg") + 1] == "-v":
            return subprocess.CompletedProcess(args, self.decode_rc, stdout="", stderr="")
        if "blackdetect" in " ".join(args):
            return subprocess.CompletedProcess(args, 0, stdout="", stderr=self.black_text)
        if "freezedetect" in " ".join(args):
            return subprocess.CompletedProcess(args, 0, stdout="", stderr=self.frozen_text)
        if "volumedetect" in " ".join(args):
            text = f"mean_volume: {self.mean} dB\nmax_volume: {self.peak} dB"
            return subprocess.CompletedProcess(args, 0, stdout="", stderr=text)
        if "-frames:v" in args:
            Path(args[-1]).write_bytes(b"\x89PNG\r\n\x1a\n" + b"frame")
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(args, 0, stdout="{}", stderr="")


class QualityAssuranceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.job = Path(self.temp.name)
        self.video = self.job / "viral_short.mp4"
        self.video.write_bytes(media_bytes())
        self.runner = FakeRunner()
        self.write_props()

    def write_props(self):
        scenes = {}
        for index in range(1, 6):
            scenes[f"s{index}"] = {
                "duration": 7, "audio": f"audio/s{index}.mp3",
                "words": [{"text": "verified", "start": 0, "end": 2}],
            }
        (self.job / "props.json").write_text(json.dumps({
            "totalDuration": 35, "scenes": scenes,
        }), encoding="utf-8")

    def test_complete_media_passes(self):
        report = validate_video_file(self.video, job_dir=self.job, runner=self.runner, expected_candidate_id=self.job.name)
        self.assertEqual(report["status"], "PASS", report)
        self.assertTrue(next(item for item in report["checks"] if item["name"] == "candidate_identity")["passed"])
        self.assertEqual(report["duration_seconds"], 35)
        self.assertEqual(len(report["sha256"]), 64)

    def test_black_frames_fail(self):
        self.runner.black_text = "black_start: 2.0"
        report = validate_video_file(self.video, job_dir=self.job, runner=self.runner)
        self.assertFalse(next(item for item in report["checks"] if item["name"] == "no_black_frames")["passed"])

    def test_silent_audio_fails(self):
        self.runner.mean = -80.0
        self.runner.peak = -70.0
        report = validate_video_file(self.video, job_dir=self.job, runner=self.runner)
        self.assertFalse(next(item for item in report["checks"] if item["name"] == "audible_audio")["passed"])

    def test_decode_failure_fails(self):
        self.runner.decode_rc = 1
        report = validate_video_file(self.video, job_dir=self.job, runner=self.runner)
        self.assertFalse(next(item for item in report["checks"] if item["name"] == "full_decode")["passed"])

    def test_missing_audio_and_sync_failure(self):
        self.runner.probe = probe(streams=[probe()["streams"][0]])
        report = validate_video_file(self.video, job_dir=self.job, runner=self.runner)
        self.assertFalse(next(item for item in report["checks"] if item["name"] == "aac_audio")["passed"])
        props = json.loads((self.job / "props.json").read_text())
        props["scenes"]["s1"]["words"][0]["end"] = 30
        (self.job / "props.json").write_text(json.dumps(props))
        report = validate_video_file(self.video, job_dir=self.job, runner=self.runner)
        self.assertFalse(next(item for item in report["checks"] if item["name"] == "sync_s1")["passed"])

    def test_proot_commands_are_scoped_to_job(self):
        report = validate_video_file(self.video, job_dir=self.job, runner=self.runner, proot=True)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(self.runner.calls[0][0], "proot-distro")
        self.assertIn(f"{self.job}:{self.job}", self.runner.calls[0])


if __name__ == "__main__":
    unittest.main()
