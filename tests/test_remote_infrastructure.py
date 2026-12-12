"""Offline R2 signing and GitHub CLI command-boundary tests."""
import unittest
from unittest import mock

from video.remote.codespaces import CodespacesConfig, CodespacesController
from video.remote.r2 import R2ObjectStore
from video.remote.store import StoreConflict


class RemoteInfrastructureTests(unittest.TestCase):
    def test_r2_put_signs_conditional_request_and_disables_redirects(self):
        response = mock.Mock(status_code=200, headers={"ETag": '"etag-1"'})
        session = mock.Mock()
        session.request.return_value = response
        store = R2ObjectStore(
            "https://account.r2.cloudflarestorage.com", "private-bucket",
            "access-id", "secret-key", session=session,
        )
        stored = store.put_bytes("jobs/job_test/state.json", b"{}", if_none_match=True)
        self.assertEqual(stored.etag, "etag-1")
        args, kwargs = session.request.call_args
        self.assertEqual(args[:2], ("PUT", "https://account.r2.cloudflarestorage.com/private-bucket/socialai/jobs/job_test/state.json"))
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(kwargs["headers"]["if-none-match"], "*")
        self.assertIn("AWS4-HMAC-SHA256", kwargs["headers"]["authorization"])
        self.assertNotIn("secret-key", kwargs["headers"]["authorization"])

    def test_r2_conditional_conflict(self):
        session = mock.Mock()
        session.request.return_value = mock.Mock(status_code=412, headers={})
        store = R2ObjectStore("https://account.r2.cloudflarestorage.com", "bucket", "id", "secret", session=session)
        with self.assertRaises(StoreConflict):
            store.put_bytes("key", b"data", expected_etag="old")

    def test_s3_endpoint_with_path_and_custom_region(self):
        # Supabase Storage shape: path-style endpoint + project region.
        response = mock.Mock(status_code=200, headers={"ETag": '"etag-2"'})
        session = mock.Mock()
        session.request.return_value = response
        store = R2ObjectStore(
            "https://proj.storage.supabase.co/storage/v1/s3", "private-bucket",
            "access-id", "secret-key", session=session, region="ap-southeast-1",
        )
        store.put_bytes("jobs/job_test/state.json", b"{}", if_none_match=True)
        args, kwargs = session.request.call_args
        self.assertEqual(args[:2], (
            "PUT",
            "https://proj.storage.supabase.co/storage/v1/s3/private-bucket/socialai/jobs/job_test/state.json",
        ))
        self.assertIn("/ap-southeast-1/s3/aws4_request", kwargs["headers"]["authorization"])

    def test_from_environ_reads_region(self):
        store = R2ObjectStore.from_environ({
            "R2_ENDPOINT": "https://proj.storage.supabase.co/storage/v1/s3",
            "R2_BUCKET": "bucket",
            "R2_ACCESS_KEY_ID": "id",
            "R2_SECRET_ACCESS_KEY": "secret",
            "R2_REGION": "ap-south-1",
        })
        self.assertEqual(store.region, "ap-south-1")
        self.assertEqual(store.endpoint_path, "/storage/v1/s3")
        default = R2ObjectStore.from_environ({
            "R2_ENDPOINT": "https://account.r2.cloudflarestorage.com",
            "R2_BUCKET": "bucket",
            "R2_ACCESS_KEY_ID": "id",
            "R2_SECRET_ACCESS_KEY": "secret",
        })
        self.assertEqual(default.region, "auto")
        self.assertEqual(default.endpoint_path, "")

    def test_codespaces_launch_uses_fixed_argv_and_job_id(self):
        runner = mock.Mock()
        runner.run.return_value = mock.Mock(
            returncode=0,
            stdout='[{"name":"cs-safe","state":"Available","repository":{"nameWithOwner":"owner/repo"}}]',
        )
        controller = CodespacesController(CodespacesConfig(
            repository="owner/repo", branch="feature-safe", workspace="/workspaces/repo",
        ), runner=runner)
        controller.launch("job_safe")
        args = runner.run.call_args_list[-1].args[0]
        self.assertEqual(args[-4:], [
            "/usr/local/bin/python", "/workspaces/repo/video/remote/launcher.py",
            "--job-id", "job_safe",
        ])
        self.assertIn("codespace", args)
        with self.assertRaises(ValueError):
            controller.launch("job;malicious")


if __name__ == "__main__":
    unittest.main()
