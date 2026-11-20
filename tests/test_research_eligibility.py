"""Research eligibility tests (mocked, no network or API calls)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import research.research_coordinator as coordinator


class ResearchEligibilityTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        base = Path(self.temp_dir.name)
        self.candidate_file = base / "captured_posts.json"
        self.report_file = base / "research_report.json"
        self.report_file.write_text(
            json.dumps({
                "status": "completed",
                "report": {"summary": "Synthetic summary."},
                "sources": [{"url": "https://example.org/source"}],
            }),
            encoding="utf-8",
        )
        self.patcher = mock.patch.object(
            coordinator, "CANDIDATE_FILE", self.candidate_file
        )
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.temp_dir.cleanup()

    def _run(self, posts):
        self.candidate_file.write_text(json.dumps(posts), encoding="utf-8")
        with mock.patch.object(
            coordinator,
            "research_topic",
            return_value=({"summary": "Synthetic summary."}, self.report_file),
        ) as research_topic:
            coordinator.research_candidates()
        return research_topic, json.loads(
            self.candidate_file.read_text(encoding="utf-8")
        )

    def test_needs_verification_is_researched(self):
        posts = [{
            "author": "@a",
            "text": "A relevant AI claim needing checking.",
            "ai_review_status": "NEEDS_VERIFICATION",
        }]
        research_topic, saved = self._run(posts)
        research_topic.assert_called_once()
        self.assertEqual(
            saved[0]["research_status"], "COMPLETED"
        )
        self.assertEqual(saved[0]["research_report"], str(self.report_file))

    def test_rejected_candidate_is_not_researched(self):
        posts = [{
            "author": "@b",
            "text": "Clearly irrelevant or rejected content.",
            "ai_review_status": "REJECTED",
        }]
        research_topic, saved = self._run(posts)
        research_topic.assert_not_called()
        self.assertNotIn("research_status", saved[0])

    def test_approved_candidate_is_still_researched(self):
        posts = [{
            "author": "@c",
            "text": "A verified-topic candidate.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
        }]
        research_topic, saved = self._run(posts)
        research_topic.assert_called_once()
        self.assertEqual(
            saved[0]["research_status"], "COMPLETED"
        )


if __name__ == "__main__":
    unittest.main()
