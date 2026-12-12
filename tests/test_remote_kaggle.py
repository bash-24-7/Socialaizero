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
