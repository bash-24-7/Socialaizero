"""Offline evidence normalization and bounded supervisor-coordinator tests."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from video.remote.coordinator import RemoteProductionCoordinator
from video.remote.evidence import EvidenceGateError, build_evidence_package, require_production_eligible


class RemoteEvidenceCoordinatorTests(unittest.TestCase):
    def candidate(self):
        return {
            "candidate_id": "cand_test", "text": "Complete post", "author_handle": "example",
            "post_url": "https://x.com/example/status/1", "captured_at": "2026-12-09T00:00:00+00:00",
            "evidence_verdict": "VERIFIED_FOR_CONTENT", "content_generation_status": "COMPLETED",
            "evidence_verification": {"verified_facts": ["Supported statement"],
                                      "sources": [{"url": "https://example.com/evidence"}],
                                      "limitations": ["Reported test conditions"]},
        }

    def test_candidate_and_claim_identity_are_preserved(self):
        package = build_evidence_package(self.candidate())
        self.assertEqual(package["candidate_id"], "cand_test")
        self.assertEqual(package["verification_status"], "VERIFIED")
        self.assertEqual(package["verified_claims"][0]["statement"], "Supported statement")
        self.assertEqual(package["evidence_urls"], ["https://example.com/evidence"])

    def test_inadequate_evidence_requires_review(self):
        candidate = self.candidate()
        candidate["evidence_verification"]["verified_facts"] = []
        package = build_evidence_package(candidate)
        self.assertEqual(package["verification_status"], "UNVERIFIED")
        with self.assertRaises(EvidenceGateError):
            require_production_eligible(package)

    def test_poll_submits_at_most_one_new_candidate(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "candidates.json"
            records = [self.candidate()]
            other = self.candidate()
            other["candidate_id"] = "cand_other"
            records.append(other)
            path.write_text(json.dumps(records), encoding="utf-8")
            editorial = mock.Mock()
            envelope = {"job": {"job_id": "job_one"}}
            editorial.build.side_effect = [({}, envelope)]
            client = mock.Mock()
            client.registry.jobs.return_value = {}
            client.signing_key = "signing"
            client.submit.return_value = {"state": "QUEUED"}
            coordinator = RemoteProductionCoordinator(path, editorial, client)
            result = coordinator.poll()
            self.assertEqual(len(result["submissions"]), 1)
            editorial.build.assert_called_once()
            client.submit.assert_called_once_with(envelope)


if __name__ == "__main__":
    unittest.main()
