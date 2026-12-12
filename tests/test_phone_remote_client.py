"""Offline phone submission, recovery, and verified artifact-return tests."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from tests.remote_production_fixture import manifest
from video.remote.artifacts import build_artifact_package, upload_artifact_package
from video.remote.phone_client import PhoneRemoteError, RemoteJobClient
from video.remote.protocol import create_job_envelope
from video.remote.store import JobRepository, LocalObjectStore


class PhoneRemoteClientTests(unittest.TestCase):
    def setUp(self):
        self.envelope = create_job_envelope(
            "cand_test", {"verified_claims": [{"claim_id": "claim-1"}]},
            {"instagram_caption": "Caption", "hashtags": ["#Technology"],
             "youtube_title": "Title", "youtube_description": "Description"},
            {"concept": "Explain"}, {"duration_seconds": 35}, "signing-secret", job_id="job_test",
        )

    def test_submission_is_idempotent_and_launch_is_bounded(self):
        with tempfile.TemporaryDirectory() as temp:
            repository = JobRepository(LocalObjectStore(Path(temp) / "store"))
            codespaces = mock.Mock()
            client = RemoteJobClient(repository, codespaces, Path(temp) / "phone", signing_key="signing-secret")
            client.submit(self.envelope)
            client.submit(self.envelope)
            self.assertEqual(codespaces.launch.call_count, 1)
            self.assertEqual(repository.get_state("job_test")[0]["state"], "QUEUED")

    def test_stale_active_job_becomes_retry_required(self):
        with tempfile.TemporaryDirectory() as temp:
            store = LocalObjectStore(Path(temp) / "store")
            repository = JobRepository(store)
            repository.create(self.envelope)
            repository.transition("job_test", "STARTING_WORKER")
            state, _ = repository.get_state("job_test")
            state["updated_at"] = "2020-01-01T00:00:00+00:00"
            store.put_bytes("jobs/job_test/state.json", json.dumps(state).encode())
            client = RemoteJobClient(repository, mock.Mock(), Path(temp) / "phone", signing_key="signing-secret")
            self.assertEqual(client.monitor("job_test")["state"], "RETRY_REQUIRED")

    def test_completed_package_download_verify_and_review_ready(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repository = JobRepository(LocalObjectStore(root / "store"))
            repository.create(self.envelope)
            work = root / "work"
            (work / "preview_frames").mkdir(parents=True)
            (work / "preview_frames" / "start.png").write_bytes(b"\x89PNG\r\n\x1a\nframe")
            video, thumbnail = work / "video.mp4", work / "thumb.jpg"
            video.write_bytes(b"0000ftyp-final-video")
            thumbnail.write_bytes(b"image")
            package = build_artifact_package(
                work, root / "package", self.envelope["job"], manifest(),
                {"candidate_id": "cand_test", "assets": []}, {"status": "PASS"},
                "1\n00:00:00,000 --> 00:00:01,000\nText\n",
                {"video_path": str(video), "thumbnail_path": str(thumbnail)},
            )
            upload_artifact_package(repository, "job_test", package)
            for state in ("STARTING_WORKER", "KIMI_ANALYSIS", "ASSET_RESEARCH", "AUDIO_GENERATION",
                          "RENDERING", "VALIDATING", "PACKAGING", "COMPLETED"):
                repository.transition("job_test", state)
            client = RemoteJobClient(repository, mock.Mock(), root / "phone", signing_key="signing-secret")
            validator = mock.Mock(return_value={"status": "PASS", "checks": []})
            result = client.download_completed("job_test", proot=False, video_validator=validator)
            self.assertEqual(result["status"], "READY_FOR_REVIEW")
            self.assertFalse(result["live_publishing"])
            self.assertTrue((root / "phone" / "job_test" / "final_video.mp4").is_file())
            self.assertTrue((root / "phone" / "job_test" / "preview_frames" / "start.png").is_file())
            self.assertEqual(client.download_completed("job_test", video_validator=validator), result)
            validator.assert_called_once()

    def test_free_quota_guard_blocks_before_job_registration(self):
        with tempfile.TemporaryDirectory() as temp:
            repository = JobRepository(LocalObjectStore(Path(temp) / "store"))
            codespaces = mock.Mock()
            codespaces.billing_usage.return_value = {"total_included_minutes": 50, "total_minutes_used": 10}
            client = RemoteJobClient(
                repository, codespaces, Path(temp) / "phone", signing_key="signing-secret",
                require_free_quota=True, min_codespace_minutes=45,
            )
            with self.assertRaisesRegex(PhoneRemoteError, "QUOTA_INSUFFICIENT"):
                client.submit(self.envelope)
            with self.assertRaises(KeyError):
                repository.get_state("job_test")
            codespaces.billing_usage.return_value = {"total_included_minutes": 500, "total_minutes_used": 10}
            client.submit(self.envelope)
            self.assertEqual(repository.get_state("job_test")[0]["state"], "QUEUED")

    def test_download_refuses_incomplete_job(self):
        with tempfile.TemporaryDirectory() as temp:
            repository = JobRepository(LocalObjectStore(Path(temp) / "store"))
            repository.create(self.envelope)
            client = RemoteJobClient(repository, mock.Mock(), Path(temp) / "phone", signing_key="signing-secret")
            with self.assertRaises(PhoneRemoteError):
                client.download_completed("job_test")


if __name__ == "__main__":
    unittest.main()
