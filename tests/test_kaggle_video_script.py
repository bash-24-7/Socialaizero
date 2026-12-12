"""Termux Kaggle CLI manager script: bundle preparation + command wiring."""
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "kaggle_video_script", PROJECT / "scripts" / "kaggle_video.py"
)
kv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(kv)

JOB_ID = "job_" + "b" * 32


class KaggleVideoScriptTests(unittest.TestCase):
    def test_prepare_bundle_writes_kernel_and_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            out = kv.prepare_bundle(JOB_ID, Path(temp) / "job", "testuser")
            self.assertTrue((out / "kernel.py").is_file())
            script = (out / "kernel.py").read_text(encoding="utf-8")
            self.assertIn(JOB_ID, script)
            self.assertIn("video.remote.worker", script)
            metadata = json.loads((out / "kernel-metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(metadata["id"], f"testuser/socialai-job-{'b' * 32}")
            self.assertEqual(metadata["kernel_type"], "script")
            self.assertTrue(metadata["enable_internet"])
            self.assertTrue(metadata["is_private"])
            self.assertEqual(metadata["code_file"], "kernel.py")

    def test_resolve_username_precedence(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "kaggle.json"
            config.write_text(json.dumps({"username": "jsonuser", "key": "k"}), encoding="utf-8")
            self.assertEqual(kv.resolve_username("explicit", {}, config), "explicit")
            self.assertEqual(
                kv.resolve_username(None, {"KAGGLE_USERNAME": "envuser"}, config),
                "envuser",
            )
            self.assertEqual(kv.resolve_username(None, {}, config), "jsonuser")
            self.assertIsNone(kv.resolve_username(None, {}, Path(temp) / "missing.json"))

    def test_kernel_ref_from_job_id_and_slug(self):
        self.assertEqual(
            kv.kernel_ref(JOB_ID, "TestUser"), f"testuser/socialai-job-{'b' * 32}"
        )
        self.assertEqual(
            kv.kernel_ref("socialai-job-abc", "TestUser"), "testuser/socialai-job-abc"
        )

    def test_push_prepares_and_invokes_cli(self):
        calls = []

        def fake_run(args, timeout=300):
            calls.append(list(args))
            return SimpleNamespace(returncode=0, stdout="kernel pushed", stderr="")

        with tempfile.TemporaryDirectory() as temp:
            args = SimpleNamespace(
                job_id=JOB_ID, out=str(Path(temp) / "job"), username="testuser",
                repo_url=kv.DEFAULT_REPO_URL, branch="main",
            )
            with mock.patch.object(kv, "_run_kaggle", side_effect=fake_run), \
                    mock.patch.object(kv, "load_access_token", return_value=""):
                rc = kv.cmd_push(args)
            self.assertEqual(rc, 0)
            self.assertEqual(calls[0][:2], ["kernels", "push"])
            self.assertTrue((Path(temp) / "job" / "kernel-metadata.json").is_file())

    def test_effective_username_falls_back_to_secrets(self):
        with mock.patch.object(kv, "secrets_username", return_value="secretuser"):
            self.assertEqual(kv.effective_username(None), "secretuser")
            self.assertEqual(kv.effective_username("explicit"), "explicit")

    def test_push_with_access_token_uses_rest_controller(self):
        seen = {}

        class FakeController:
            def __init__(self, config):
                seen["config"] = config

            def launch(self, job_id):
                seen["job_id"] = job_id
                return {"name": "socialai-job-b", "state": "queued", "ref": "u/s"}

        with tempfile.TemporaryDirectory() as temp:
            args = SimpleNamespace(
                job_id=JOB_ID, out=str(Path(temp) / "job"), username="annialisa",
                repo_url=kv.DEFAULT_REPO_URL, branch="main",
            )
            with mock.patch.object(kv, "load_access_token", return_value="KGAT-fake"), \
                    mock.patch.object(kv, "legacy_credentials_present", return_value=False), \
                    mock.patch.object(kv, "KaggleController", FakeController), \
                    contextlib.redirect_stdout(io.StringIO()):
                rc = kv.cmd_push(args)
            self.assertEqual(rc, 0)
            self.assertEqual(seen["job_id"], JOB_ID)
            self.assertEqual(seen["config"].access_token, "KGAT-fake")
            self.assertEqual(seen["config"].username, "annialisa")

    def test_check_without_binary_reports_missing(self):
        out = io.StringIO()
        with mock.patch.object(kv, "kaggle_binary", return_value=None), \
                contextlib.redirect_stdout(out):
            rc = kv.cmd_check(SimpleNamespace())
        self.assertEqual(rc, 1)
        report = json.loads(out.getvalue())
        self.assertIsNone(report["binary"])


if __name__ == "__main__":
    unittest.main()
