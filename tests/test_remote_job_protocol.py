"""Offline signed-job, idempotency, state, and artifact integrity tests."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from video.remote.protocol import (
    JobProtocolError, create_job_envelope, validate_transition, verify_job_envelope,
)
from video.remote.store import JobRepository, LocalObjectStore, StoreConflict


class RemoteJobTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 9, tzinfo=timezone.utc)
        self.envelope = create_job_envelope(
            "cand_test", {"verification_status": "VERIFIED", "claims": []},
            {"caption": "caption"}, {"concept": "explain"}, {"duration_seconds": 35},
            "signing-secret", job_id="job_test", now=self.now,
        )

    def test_signature_and_candidate_binding(self):
        body = verify_job_envelope(self.envelope, "signing-secret", now=self.now)
        self.assertEqual(body["candidate_id"], "cand_test")
        self.envelope["job"]["candidate_id"] = "cand_other"
        with self.assertRaises(JobProtocolError):
            verify_job_envelope(self.envelope, "signing-secret", now=self.now)

    def test_secret_fields_and_expiry_fail_closed(self):
        with self.assertRaisesRegex(JobProtocolError, "secret_field_forbidden"):
            create_job_envelope(
                "cand_test", {"api_key": "must-not-pass"}, {}, {},
                {"duration_seconds": 35}, "signing-secret", now=self.now,
            )
        with self.assertRaisesRegex(JobProtocolError, "job_expired"):
            verify_job_envelope(
                self.envelope, "signing-secret", now=self.now + timedelta(days=2),
            )

    def test_idempotent_creation_and_conflict(self):
        with tempfile.TemporaryDirectory() as temp:
            repository = JobRepository(LocalObjectStore(temp))
            _, created = repository.create(self.envelope)
            _, created_again = repository.create(self.envelope)
            self.assertTrue(created)
            self.assertFalse(created_again)
            other = create_job_envelope(
                "cand_test", {"verification_status": "VERIFIED", "claims": ["changed"]},
                {}, {}, {"duration_seconds": 35}, "signing-secret",
                job_id="job_test", now=self.now,
            )
            with self.assertRaises(StoreConflict):
                repository.create(other)

    def test_state_machine_rejects_skip_and_terminal_restart(self):
        with tempfile.TemporaryDirectory() as temp:
            repository = JobRepository(LocalObjectStore(temp))
            repository.create(self.envelope)
            with self.assertRaises(JobProtocolError):
                repository.transition("job_test", "RENDERING")
            repository.transition("job_test", "STARTING_WORKER")
            repository.transition("job_test", "KIMI_ANALYSIS")
            state = repository.heartbeat("job_test")
            self.assertEqual(state["heartbeat"], 4)
            with self.assertRaises(JobProtocolError):
                validate_transition("COMPLETED", "RENDERING")

    def test_artifact_checksum_verification(self):
        with tempfile.TemporaryDirectory() as temp:
            store = LocalObjectStore(temp)
            repository = JobRepository(store)
            repository.create(self.envelope)
            metadata = repository.put_artifact("job_test", "final_video.mp4", b"video-bytes", "video/mp4")
            data, returned = repository.get_artifact("job_test", "final_video.mp4")
            self.assertEqual(data, b"video-bytes")
            self.assertEqual(returned["sha256"], metadata["sha256"])
            store.put_bytes(metadata["key"], b"corrupted")
            with self.assertRaisesRegex(JobProtocolError, "artifact_checksum_mismatch"):
                repository.get_artifact("job_test", "final_video.mp4")

    def test_request_only_crash_recovers_missing_state(self):
        with tempfile.TemporaryDirectory() as temp:
            store = LocalObjectStore(temp)
            store.put_bytes("jobs/job_test/request.json", __import__("json").dumps(self.envelope).encode())
            repository = JobRepository(store)
            _, created = repository.create(self.envelope)
            self.assertFalse(created)
            self.assertEqual(repository.get_state("job_test")[0]["state"], "QUEUED")

    def test_optimistic_revision_conflict(self):
        with tempfile.TemporaryDirectory() as temp:
            repository = JobRepository(LocalObjectStore(temp))
            repository.create(self.envelope)
            with self.assertRaises(StoreConflict):
                repository.transition("job_test", "STARTING_WORKER", expected_revision=99)


if __name__ == "__main__":
    unittest.main()
