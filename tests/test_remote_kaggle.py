"""Kaggle remote backend: kernel push contract + coordinator selection."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from video.remote import kaggle as kaggle_mod
from video.remote.kaggle import KaggleConfig, KaggleController, build_kernel_script
from video.remote.protocol import ID_RE


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.handler(method, url, kwargs)


JOB_ID = "job_" + "a" * 32


def _config(**overrides):
    values = {"username": "testuser", "api_key": "secretkey"}
    values.update(overrides)
    return KaggleConfig(**values)


class KaggleControllerTests(unittest.TestCase):
    def test_launch_pushes_kernel_with_job_script(self):
        seen = {}

        def handler(method, url, kwargs):
            seen["method"] = method
            seen["url"] = url
            seen["kwargs"] = kwargs
            return FakeResponse({"ref": "testuser/socialai-job-aaa", "url": "https://www.kaggle.com/x"})

        controller = KaggleController(_config(), session=FakeSession(handler))
        result = controller.launch(JOB_ID)

        self.assertEqual(seen["method"], "POST")
        self.assertTrue(seen["url"].endswith("/kernels/push"))
        self.assertEqual(seen["kwargs"]["auth"], ("testuser", "secretkey"))
        metadata = json.loads(seen["kwargs"]["data"]["metadata"])
        self.assertEqual(metadata["id"], f"testuser/socialai-job-{'a' * 32}")
        self.assertEqual(metadata["kernel_type"], "script")
        self.assertTrue(metadata["enable_internet"])
        self.assertTrue(metadata["is_private"])
        script = seen["kwargs"]["files"]["script"][1].decode("utf-8")
        self.assertIn(JOB_ID, script)
        self.assertIn("video.remote.worker", script)
        self.assertEqual(result["name"], f"socialai-job-{'a' * 32}")
        self.assertEqual(result["state"], "queued")

    def test_launch_with_access_token_uses_bearer(self):
        seen = {}

        def handler(method, url, kwargs):
            seen["kwargs"] = kwargs
            return FakeResponse({"ref": "testuser/socialai-job-aaa", "url": "https://www.kaggle.com/x"})

        config = _config(api_key="", access_token="KGAT-fake-token", gpu=True)
        controller = KaggleController(config, session=FakeSession(handler))
        result = controller.launch(JOB_ID)
        self.assertEqual(seen["kwargs"]["headers"]["Authorization"], "Bearer KGAT-fake-token")
        self.assertNotIn("auth", seen["kwargs"])
        self.assertNotIn("files", seen["kwargs"])
        payload = seen["kwargs"]["json"]
        self.assertEqual(payload["slug"], f"testuser/socialai-job-{'a' * 32}")
        self.assertEqual(payload["newTitle"], f"socialai job {'a' * 32}")
        self.assertTrue(payload["enableGpu"])
        self.assertEqual(payload["machineShape"], "NvidiaTeslaT4")
        self.assertIn(JOB_ID, payload["text"])
        self.assertEqual(result["state"], "queued")

    def test_access_token_without_username_cannot_launch(self):
        config = KaggleConfig("", "", access_token="KGAT-fake-token")
        controller = KaggleController(config, session=FakeSession(lambda *a: None))
        # Token alone authenticates, but kernel refs need a username.
        self.assertEqual(controller.ensure_available()["state"], "available")
        with self.assertRaisesRegex(RuntimeError, "KAGGLE_USERNAME_MISSING"):
            controller.launch(JOB_ID)

    def test_load_access_token_env_then_file(self):
        from video.remote.kaggle import load_access_token

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "access_token"
            self.assertEqual(load_access_token({}, path), "")
            path.write_text("  KGAT-from-file\n", encoding="utf-8")
            self.assertEqual(load_access_token({}, path), "KGAT-from-file")
            self.assertEqual(
                load_access_token({"KAGGLE_ACCESS_TOKEN": "KGAT-from-env"}, path),
                "KGAT-from-env",
            )
            self.assertEqual(
                load_access_token({"KAGGLE_API_TOKEN": "KGAT-alt-env"}, path),
                "KGAT-alt-env",
            )

    def test_launch_attaches_secrets_dataset_and_validates(self):
        seen = {}

        def handler(method, url, kwargs):
            seen["kwargs"] = kwargs
            return FakeResponse({"ref": "testuser/socialai-job-aaa", "url": "https://www.kaggle.com/x"})

        config = _config(api_key="", access_token="KGAT-fake", secrets_dataset="testuser/socialai-secrets")
        controller = KaggleController(config, session=FakeSession(handler))
        controller.launch(JOB_ID)
        # Token-mode push is JSON; legacy mode embeds metadata in form data.
        self.assertEqual(
            seen["kwargs"]["json"]["datasetDataSources"],
            ["testuser/socialai-secrets"],
        )
        with self.assertRaisesRegex(ValueError, "kaggle_secrets_dataset_invalid"):
            KaggleController(
                _config(secrets_dataset="not-a-dataset-ref"),
                session=FakeSession(handler),
            )

    def test_kernel_script_has_dataset_secret_fallback(self):
        script = build_kernel_script(
            JOB_ID,
            "https://github.com/bash-24-7/socialai-video-production.git",
            "main",
        )
        self.assertIn("/kaggle/input/**/secrets.env", script)
        self.assertIn("UserSecretsClient", script)

    def test_scene_em_dash_rejected_by_schema(self):
        from video.remote.production_schema import (
            SCENE_LIST_FIELDS,
            SCENE_TEXT_FIELDS,
            _validate_scene,
        )

        def _scene(narration):
            scene = {field: "text" for field in SCENE_TEXT_FIELDS}
            scene.update({
                "scene_id": "scene-01",
                "narration": narration,
                "on_screen_text": "Hello world",
                "start_seconds": 0, "end_seconds": 7, "duration_seconds": 7,
                "start_frame": 0, "end_frame": 210,
                "engine": "remotion", "visual_type": "typography",
                "camera": "static", "transition_type": "fade",
                "purpose": "hook",
            })
            for field in SCENE_LIST_FIELDS:
                scene[field] = []
            return scene

        violations = []
        _validate_scene(_scene("Hello — world"), 0, 0.0, set(), set(), set(), violations, {"remotion"})
        self.assertIn("scene_em_dash:scene-01", violations)
        clean = []
        _validate_scene(_scene("Hello, world"), 0, 0.0, set(), set(), set(), clean, {"remotion"})
        self.assertNotIn("scene_em_dash:scene-01", clean)

    def test_missing_credentials_fail_closed(self):
        controller = KaggleController(KaggleConfig("", ""), session=FakeSession(lambda *a: None))
        with self.assertRaisesRegex(RuntimeError, "KAGGLE_CREDENTIALS_MISSING"):
            controller.ensure_available()
        with self.assertRaisesRegex(RuntimeError, "KAGGLE_CREDENTIALS_MISSING"):
            controller.launch(JOB_ID)

    def test_billing_usage_reports_unlimited_cpu_quota(self):
        controller = KaggleController(_config(), session=FakeSession(lambda *a: None))
        usage = controller.billing_usage()
        self.assertGreater(usage["total_included_minutes"], 10 ** 8)
        self.assertEqual(usage["total_minutes_used"], 0)

    def test_kernel_status_parses_response(self):
        def handler(method, url, kwargs):
            self.assertIn("/kernels/status/testuser/socialai-job-", url)
            return FakeResponse({"status": "complete"})

        controller = KaggleController(_config(), session=FakeSession(handler))
        self.assertEqual(controller.kernel_status(JOB_ID), "complete")

    def test_kernel_script_installs_full_toolchain(self):
        script = build_kernel_script(
            JOB_ID,
            "https://github.com/bash-24-7/socialai-video-production.git",
            "main",
        )
        for needle in (
            "_ensure_opencode",
            "opencode-ai",
            "video.remote.opencode_worker",
            "nvidia/moonshotai/kimi-k3.1-pro",
            "moonshotai/kimi-k3.1-pro",
            "https://integrate.api.nvidia.com/v1",
            "sync_repositories.py",
            "pocket-tts",
            "PEXELS_API_KEY",
            "SOCIALAI_TOOLS_DIR",
        ):
            self.assertIn(needle, script)
        for _name, url in kaggle_mod.TOOL_REPOS:
            self.assertIn(url, script)
        self.assertIn("haidrrrry/claude-remotion-skill", script)
        self.assertIn("Aryanutkarsh/SeeCode", script)
        self.assertIn("btahir/open-lofi", script)

    def test_video_direction_and_gemini_prompts_cover_toolchain(self):
        from video.remote.coordinator import VIDEO_DIRECTION

        for needle in (
            "Pocket TTS",
            "lofi",
            "tiny-charts",
            "seecode",
            "teardown",
            "anatomy",
            "factory process",
            "anima-style",
            "company-reported",
            "#101020",
            "#12E2A3",
            "#2CE8F5",
            "#FF006E",
            "#FFBE0B",
        ):
            self.assertIn(needle, VIDEO_DIRECTION)
        root = Path(__file__).resolve().parents[1]
        system_prompt = (root / "ai" / "system_prompt.txt").read_text(encoding="utf-8")
        self.assertIn("VIDEO PROMPT DETAILS", system_prompt)
        self.assertIn("Pocket TTS", system_prompt)
        self.assertIn("company-reported", system_prompt)
        writer = (root / "ai" / "content_writer.py").read_text(encoding="utf-8")
        self.assertIn("VIDEO PROMPT DETAILS", writer)
        self.assertIn("Pocket TTS", writer)
        editorial = (root / "ai" / "phone_editorial_prompt.txt").read_text(encoding="utf-8")
        self.assertIn("Pocket TTS", editorial)
        self.assertIn("tiny-charts", editorial)
        self.assertIn("#12E2A3", editorial)
        studio_theme = (root / "video_studio" / "src" / "config.ts").read_text(encoding="utf-8")
        self.assertIn("#101020", studio_theme)
        self.assertIn("#FF006E", studio_theme)
        job_short = (root / "video_studio" / "src" / "JobShort.tsx").read_text(encoding="utf-8")
        self.assertIn("#FFBE0B", job_short)

    def test_codespaces_agent_workspace_present(self):
        root = Path(__file__).resolve().parents[1]
        config = json.loads((root / "codespaces" / "opencode.json").read_text(encoding="utf-8"))
        nvidia = config["providers"]["nvidia"]
        self.assertEqual(
            nvidia["settings"]["baseURL"],
            "https://integrate.api.nvidia.com/v1",
        )
        self.assertIn("moonshotai/kimi-k3.1-pro", nvidia["models"])
        self.assertIn("kimi-k3.1-pro", config["providers"]["moonshot"]["models"])

        lock = json.loads(
            (root / "codespaces" / "repositories.lock.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            {entry["name"] for entry in lock["repositories"]},
            {"remotion", "animate", "bang-motion", "openmontage", "vox-explainer"},
        )
        for entry in lock["repositories"]:
            self.assertEqual(len(entry["commit"]), 40)

        sync_source = (
            root / "codespaces" / "scripts" / "sync_repositories.py"
        ).read_text(encoding="utf-8")
        compile(sync_source, "sync_repositories.py", "exec")

        agent = (
            root / "codespaces" / ".opencode" / "agents" / "socialai-video-producer.md"
        ).read_text(encoding="utf-8")
        self.assertIn("mode: all", agent)
        self.assertIn("final_video.mp4", agent)
        self.assertIn("production_manifest.json", agent)
        self.assertIn("Do not publish", agent)
        self.assertIn("text only", agent)
        self.assertIn("givemotion", agent)
        from video.remote.opencode_worker import OPENCODE_ENGINES

        self.assertIn("givemotion", OPENCODE_ENGINES)

    def test_build_kernel_script_validates_inputs(self):
        with self.assertRaises(ValueError):
            build_kernel_script("not a job!", "https://github.com/o/r.git", "main")
        with self.assertRaises(ValueError):
            build_kernel_script(JOB_ID, "https://evil.example.com/r.git", "main")
        with self.assertRaises(ValueError):
            build_kernel_script(JOB_ID, "https://github.com/o/r.git", "../main")
        script = build_kernel_script(JOB_ID, "https://github.com/o/r.git", "main")
        self.assertTrue(ID_RE.fullmatch(JOB_ID))
        self.assertIn("video.remote.worker", script)


class _FakeKaggleController:
    instances = []

    def __init__(self, config):
        self.config = config
        _FakeKaggleController.instances.append(self)


class CoordinatorKaggleSelectionTests(unittest.TestCase):
    def test_from_environ_selects_kaggle_and_phone_content(self):
        _FakeKaggleController.instances = []
        with tempfile.TemporaryDirectory() as temp:
            env = {
                "VIDEO_REMOTE_BACKEND": "kaggle",
                "JOB_SIGNING_KEY": "test-signing-key",
                "R2_ENDPOINT": "https://example.r2.cloudflarestorage.com",
                "R2_BUCKET": "bucket",
                "R2_ACCESS_KEY_ID": "access",
                "R2_SECRET_ACCESS_KEY": "secret",
                "KAGGLE_USERNAME": "testuser",
                "KAGGLE_KEY": "secretkey",
                "CODESPACE_BRANCH": "main",
                "SOCIALAI_ROOT": temp,
            }
            with mock.patch(
                "video.remote.coordinator.JobRepository", return_value=object()
            ), mock.patch(
                "video.remote.kaggle.KaggleController", _FakeKaggleController
            ):
                from video.remote.coordinator import RemoteProductionCoordinator

                coordinator = RemoteProductionCoordinator.from_environ(env)
            self.assertEqual(len(_FakeKaggleController.instances), 1)
            self.assertIsInstance(coordinator.client.codespaces, _FakeKaggleController)
            self.assertTrue(coordinator.phone_content_enabled)
            self.assertFalse(coordinator.client.require_free_quota)
            self.assertEqual(Path(temp), Path(coordinator.candidate_file).parents[2])

    def test_from_environ_selects_kaggle_with_access_token(self):
        _FakeKaggleController.instances = []
        with tempfile.TemporaryDirectory() as temp:
            env = {
                "VIDEO_REMOTE_BACKEND": "kaggle",
                "JOB_SIGNING_KEY": "test-signing-key",
                "R2_ENDPOINT": "https://example.r2.cloudflarestorage.com",
                "R2_BUCKET": "bucket",
                "R2_ACCESS_KEY_ID": "access",
                "R2_SECRET_ACCESS_KEY": "secret",
                "KAGGLE_USERNAME": "testuser",
                "KAGGLE_ACCESS_TOKEN": "KGAT-fake-token",
                "KAGGLE_GPU": "1",
                "CODESPACE_BRANCH": "main",
                "SOCIALAI_ROOT": temp,
            }
            with mock.patch(
                "video.remote.coordinator.JobRepository", return_value=object()
            ), mock.patch(
                "video.remote.kaggle.KaggleController", _FakeKaggleController
            ):
                from video.remote.coordinator import RemoteProductionCoordinator

                RemoteProductionCoordinator.from_environ(env)
            config = _FakeKaggleController.instances[0].config
            self.assertEqual(config.access_token, "KGAT-fake-token")
            self.assertTrue(config.gpu)
            self.assertEqual(config.username, "testuser")

    def test_submit_eligible_skips_gate_blocked_candidate(self):
        import candidate_store as candidate_store_mod
        from video.remote.coordinator import RemoteProductionCoordinator

        def _candidate(cid, post_url):
            return {
                "candidate_id": cid,
                "text": "OpenAI released a new model today with benchmarks",
                "author_handle": "@alice",
                "post_url": post_url,
                "captured_at": "2026-12-12T00:00:00+00:00",
                "evidence_verdict": "VERIFIED_FOR_CONTENT",
                "evidence_verification": {
                    "verified_facts": ["OpenAI released a new model today"],
                    "sources": [
                        {"url": "https://example.com/a"},
                        {"url": "https://example.org/b"},
                    ],
                },
            }

        class _FakeRegistry:
            def jobs(self):
                return {}

        class _FakeRepository:
            def get_state(self, job_id):
                raise KeyError(job_id)

        class _FakeClient:
            registry = _FakeRegistry()
            repository = _FakeRepository()
            signing_key = "test-signing-key"

            def __init__(self):
                self.submitted = []

            def submit(self, envelope):
                self.submitted.append(envelope)
                return envelope["job"]["job_id"]

        with tempfile.TemporaryDirectory() as temp:
            candidate_file = Path(temp) / "captured_posts.json"
            candidate_file.write_text(json.dumps([
                _candidate("cand_blocked", None),
                _candidate("cand_good", "https://x.com/alice/status/123"),
            ]), encoding="utf-8")
            coordinator = RemoteProductionCoordinator.__new__(RemoteProductionCoordinator)
            coordinator.candidate_file = candidate_file
            coordinator.editorial = None
            coordinator.client = _FakeClient()
            coordinator.submissions_per_poll = 1
            coordinator.downloads_per_poll = 1
            coordinator.download_with_media = False
            coordinator.phone_content_enabled = False
            submitted = coordinator.submit_eligible()
            self.assertEqual(len(submitted), 1)
            envelope = coordinator.client.submitted[0]
            self.assertEqual(envelope["job"]["candidate_id"], "cand_good")

    def test_phone_video_content_falls_back_empty_on_generation_error(self):
        from video.remote.coordinator import RemoteProductionCoordinator

        coordinator = RemoteProductionCoordinator.__new__(RemoteProductionCoordinator)
        coordinator.candidate_file = Path("captured_posts.json")
        coordinator.phone_content_enabled = True
        with mock.patch(
            "ai.content_generator.generate_approved_content",
            side_effect=RuntimeError("boom"),
        ):
            phone_content, initial_brief = coordinator._build_phone_video_content(
                {"candidate_id": "cand_x"}
            )
        self.assertEqual(phone_content, {})
        self.assertEqual(initial_brief, {})


if __name__ == "__main__":
    unittest.main()
