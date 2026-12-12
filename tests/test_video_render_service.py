"""Offline Phase 4 tests; all subprocess and device boundaries are fakes."""
import fcntl
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from publishing import records_store
from video.render_service import RenderConfig, RenderService


def box(kind, payload=b"x"):
    return (8 + len(payload)).to_bytes(4, "big") + kind + payload


def mp4_bytes(faststart=True):
    parts = [box(b"ftyp", b"isom")]
    parts.extend([box(b"moov"), box(b"mdat")] if faststart else [box(b"mdat"), box(b"moov")])
    return b"".join(parts)


def valid_probe():
    return {
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 1080,
             "height": 1920, "avg_frame_rate": "30/1"},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": "25.0"},
    }


class FakeProcess:
    def __init__(self, runner, env, return_code, timeout=False):
        self.runner = runner
        self.env = env
        self.return_code = return_code
        self.timeout = timeout
        self.pid = 4200 + len(runner.processes)

    def wait(self, timeout):
        if self.timeout:
            raise subprocess.TimeoutExpired("proot-distro", timeout)
        job = Path(self.env["JOB_DIR"])
        if self.return_code == 0:
            (job / "viral_short.mp4").write_bytes(self.runner.media_bytes)
            (job / "render_report.json").write_text(json.dumps({
                "status": "OK", "exit_code": 0, "tts_engine": "edge",
                "fallbacks_used": ["local_tts_fallback"],
            }), encoding="utf-8")
        return self.return_code


class FakeRunner:
    def __init__(self, return_codes=None, timeout=False):
        self.return_codes = list(return_codes or [0])
        self.timeout = timeout
        self.processes = []
        self.popen_calls = []
        self.run_calls = []
        self.probe = valid_probe()
        self.probe_returncode = 0
        self.media_bytes = mp4_bytes()

    def Popen(self, args, **kwargs):
        self.popen_calls.append((args, kwargs))
        code = self.return_codes.pop(0) if self.return_codes else 0
        process = FakeProcess(self, kwargs["env"], code, self.timeout)
        self.processes.append(process)
        return process

    def run(self, args, **kwargs):
        self.run_calls.append((args, kwargs))
        if "ffprobe" in args:
            return subprocess.CompletedProcess(
                args, self.probe_returncode, stdout=json.dumps(self.probe), stderr="",
            )
        return subprocess.CompletedProcess(args, 0, stdout="{}", stderr="")


class RenderServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def make_service(self, name="main", return_codes=None, timeout=False, **changes):
        root = self.root / name
        studio = root / "studio"
        (studio / "scripts").mkdir(parents=True)
        (studio / "scripts" / "build.sh").write_text("# build\n", encoding="utf-8")
        (studio / "scripts" / "prepare_assets.py").write_text("# prepare\n", encoding="utf-8")
        values = dict(
            jobs_root=root / "jobs", lock_path=root / "jobs" / "render.lock", studio_source=studio,
            studio_home="/root/video_studio", studio_mode="debian-copy",
            heartbeat_path=root / "heartbeat.json", min_free_bytes=1,
            min_mem_available_bytes=1, timeout_seconds=5,
            tts_retry_backoff_seconds=0, visual_qa=False,
        )
        values.update(changes)
        runner = FakeRunner(return_codes, timeout)
        cleanup_calls = []
        battery = {"percentage": 90, "temperature": 30, "plugged": "PLUGGED_USB"}
        service = RenderService(
            RenderConfig(**values), runner=runner,
            package_builder=lambda candidate: {"hook": "TEST VERIFIED HOOK", "candidate": candidate["candidate_id"]},
            raw_tweet_mapper=lambda candidate: {"handle": "@example", "text": "captured"},
            battery_reader=lambda: battery, mem_reader=lambda: 2 * 1024 ** 3,
            disk_usage_fn=lambda path: SimpleNamespace(free=4 * 1024 ** 3),
            sleep_fn=lambda seconds: None, cleanup_fn=cleanup_calls.append,
            secret_fn=lambda key: None, environ={},
        )
        hero = root / "hero.png"
        hero.parent.mkdir(parents=True, exist_ok=True)
        hero.write_bytes(b"\x89PNG\r\n\x1a\n" + b"image")
        return service, runner, cleanup_calls, {"candidate_id": "cand_test"}, hero, battery

    def test_lofi_track_seeded_into_studio_public(self):
        from dataclasses import replace

        service, runner, cleanup, candidate, hero, _ = self.make_service()
        lofi = self.root / "lofi"
        (lofi / "selected").mkdir(parents=True)
        (lofi / "catalog.json").write_text(json.dumps({
            "tracks": [{"filename": "a.mp3"}, {"filename": "b.mp3"}]
        }), encoding="utf-8")
        (lofi / "selected" / "a.mp3").write_bytes(b"fake-mp3-a")
        (lofi / "selected" / "b.mp3").write_bytes(b"fake-mp3-b")
        service.config = replace(service.config, lofi_dir=lofi)
        result = service.render(candidate, hero)
        self.assertTrue(result.ok, result.error_code)
        music = service.config.studio_source / "public" / "bg_music.mp3"
        self.assertTrue(music.is_file())
        self.assertIn(music.read_bytes(), {b"fake-mp3-a", b"fake-mp3-b"})

    def test_success_records_hash_metadata_and_safe_environment(self):
        service, runner, cleanup, candidate, hero, _ = self.make_service()
        result = service.render(candidate, hero)
        self.assertTrue(result.ok, result.error_code)
        self.assertEqual(result.status, "OK")
        self.assertEqual(len(result.sha256), 64)
        self.assertEqual(result.duration, 25)
        self.assertEqual(result.fps, 30)
        self.assertEqual(result.size, len(mp4_bytes()))
        report = json.loads((service.config.jobs_root / "cand_test" / "render_report.json").read_text())
        self.assertEqual(report["input_hash"], result.input_hash)
        self.assertEqual(report["tts_engine"], "edge")
        args, kwargs = runner.popen_calls[0]
        self.assertIsInstance(args, list)
        self.assertEqual(kwargs["env"]["REMOTION_FPS"], "30")
        self.assertEqual(kwargs["env"]["REMOTION_CONCURRENCY"], "1")
        self.assertNotIn("GEMINI_API_KEY", kwargs["env"])
        self.assertNotIn("CLOUDFLARE_API_TOKEN", kwargs["env"])
        self.assertTrue(kwargs["start_new_session"])
        self.assertEqual(len(cleanup), 1)
        self.assertIn("termux-wake-lock", [call[0][0] for call in runner.run_calls])
        self.assertIn("termux-wake-unlock", [call[0][0] for call in runner.run_calls])

    def test_idempotent_reuse_skips_render(self):
        service, runner, _, candidate, hero, _ = self.make_service()
        first = service.render(candidate, hero)
        self.assertTrue(first.ok)
        second = service.render(candidate, hero)
        self.assertEqual(second.status, "REUSED")
        self.assertEqual(second.sha256, first.sha256)
        self.assertEqual(len(runner.popen_calls), 1)

    def test_changed_input_hash_does_not_reuse(self):
        service, runner, _, candidate, hero, _ = self.make_service()
        service.package_builder = lambda current: {"version": 1}
        self.assertTrue(service.render(candidate, hero).ok)
        service.package_builder = lambda current: {"version": 2}
        result = service.render(candidate, hero)
        self.assertEqual(result.status, "OK")
        self.assertEqual(len(runner.popen_calls), 2)

    def test_tampered_video_does_not_reuse(self):
        service, runner, _, candidate, hero, _ = self.make_service()
        service.render(candidate, hero)
        video = service.config.jobs_root / "cand_test" / "viral_short.mp4"
        video.write_bytes(video.read_bytes() + b"tampered")
        result = service.render(candidate, hero)
        self.assertEqual(result.status, "OK")
        self.assertEqual(len(runner.popen_calls), 2)

    def test_each_preflight_refusal(self):
        cases = []
        for name, code in (
            ("low", "VIDEO_BATTERY_LOW"), ("hot", "VIDEO_BATTERY_HOT"),
            ("storage", "VIDEO_STORAGE_LOW"), ("memory", "VIDEO_MEMORY_LOW"),
            ("autox", "VIDEO_AUTOX_ACTIVE"), ("autoxbad", "VIDEO_AUTOX_STATE_UNKNOWN"),
        ):
            cases.append((name, code))
        for name, expected in cases:
            with self.subTest(expected=expected):
                service, runner, _, candidate, hero, battery = self.make_service(name=name)
                if name == "low":
                    battery.update(percentage=10, plugged="UNPLUGGED")
                elif name == "hot":
                    battery["temperature"] = 42
                elif name == "storage":
                    service.disk_usage_fn = lambda path: SimpleNamespace(free=0)
                elif name == "memory":
                    service.mem_reader = lambda: 0
                elif name == "autox":
                    service.config.heartbeat_path.write_text('{"workflow_active": true}')
                elif name == "autoxbad":
                    service.config.heartbeat_path.write_text("not json")
                result = service.render(candidate, hero)
                self.assertEqual(result.error_code, expected)
                self.assertEqual(runner.popen_calls, [])

    def test_render_lock_refusal(self):
        service, runner, _, candidate, hero, _ = self.make_service()
        service.config.jobs_root.mkdir(parents=True)
        handle = records_store.open_private_lock_file(service.config.jobs_root / "render.lock")
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            result = service.render(candidate, hero)
        finally:
            handle.close()
        self.assertEqual(result.error_code, "VIDEO_RENDER_ACTIVE")
        self.assertEqual(runner.popen_calls, [])

    def test_timeout_cleans_process_group(self):
        service, runner, cleanup, candidate, hero, _ = self.make_service(timeout=True)
        result = service.render(candidate, hero)
        self.assertEqual(result.error_code, "VIDEO_RENDER_TIMEOUT")
        self.assertEqual(len(cleanup), 1)
        self.assertIn("termux-wake-unlock", [call[0][0] for call in runner.run_calls])

    def test_exit_code_mapping(self):
        expected = {
            2: "VIDEO_INPUT_INVALID", 40: "VIDEO_RENDER_FAILED",
            41: "VIDEO_RENDER_FAILED", 42: "VIDEO_RENDER_FAILED",
            44: "VIDEO_TOOLCHAIN_UNAVAILABLE", 45: "VIDEO_STORAGE_LOW",
            99: "VIDEO_RENDER_EXIT_99",
        }
        for code, error in expected.items():
            with self.subTest(code=code):
                service, runner, _, candidate, hero, _ = self.make_service(
                    name=f"exit{code}", return_codes=[code],
                )
                result = service.render(candidate, hero)
                self.assertEqual(result.error_code, error)
                self.assertEqual(len(runner.popen_calls), 1)

    def test_tts_gets_one_backoff_retry(self):
        service, runner, _, candidate, hero, _ = self.make_service(return_codes=[3, 3])
        sleeps = []
        service.sleep_fn = sleeps.append
        result = service.render(candidate, hero)
        self.assertEqual(result.error_code, "VIDEO_TTS_FAILED")
        self.assertTrue(result.retryable)
        self.assertEqual(len(runner.popen_calls), 2)
        self.assertEqual(sleeps, [0])

    def test_tts_retry_success_is_recorded(self):
        service, runner, _, candidate, hero, _ = self.make_service(return_codes=[3, 0])
        result = service.render(candidate, hero)
        self.assertTrue(result.ok, result.error_code)
        self.assertIn("tts_retry", result.fallbacks_used)
        self.assertEqual(len(runner.popen_calls), 2)

    def test_post_validation_failures(self):
        for name, expected in (
            ("codec", "VIDEO_CODEC_INVALID"), ("audio", "VIDEO_AUDIO_MISSING"),
            ("dimensions", "VIDEO_DIMENSIONS_INVALID"), ("duration", "VIDEO_DURATION_INVALID"),
            ("fps", "VIDEO_FPS_INVALID"), ("size", "VIDEO_OUTPUT_TOO_LARGE"),
            ("faststart", "VIDEO_FASTSTART_MISSING"), ("probe", "VIDEO_PROBE_FAILED"),
        ):
            with self.subTest(expected=expected):
                changes = {"max_file_bytes": 1} if name == "size" else {}
                service, runner, _, candidate, hero, _ = self.make_service(name=name, **changes)
                if name == "codec":
                    runner.probe["streams"][0]["codec_name"] = "vp9"
                elif name == "audio":
                    runner.probe["streams"] = runner.probe["streams"][:1]
                elif name == "dimensions":
                    runner.probe["streams"][0]["width"] = 720
                elif name == "duration":
                    runner.probe["format"]["duration"] = "5"
                elif name == "fps":
                    runner.probe["streams"][0]["avg_frame_rate"] = "25/1"
                elif name == "faststart":
                    runner.media_bytes = mp4_bytes(faststart=False)
                elif name == "probe":
                    runner.probe_returncode = 1
                result = service.render(candidate, hero)
                self.assertEqual(result.error_code, expected)

    def test_invalid_hero_and_candidate_fail_closed(self):
        service, runner, _, candidate, hero, _ = self.make_service()
        hero.write_bytes(b"not an image")
        result = service.render(candidate, hero)
        self.assertEqual(result.error_code, "VIDEO_HERO_INVALID")
        result = service.render({"candidate_id": "../escape"}, hero)
        self.assertEqual(result.error_code, "VIDEO_CANDIDATE_INVALID")
        self.assertEqual(runner.popen_calls, [])


if __name__ == "__main__":
    unittest.main()
