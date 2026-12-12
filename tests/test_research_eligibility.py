"""Research eligibility tests (mocked, no network or API calls)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import candidate_store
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
        eligible = next(
            (
                post for post in posts
                if post.get("ai_review_status") in coordinator.ELIGIBLE_STATUSES
            ),
            None,
        )
        if eligible is not None:
            self.report_file.write_text(
                json.dumps({
                    "candidate_id": eligible["candidate_id"],
                    "candidate_claim_sha256": (
                        candidate_store.candidate_claim_sha256(eligible)
                    ),
                    "status": "completed",
                    "report": {"summary": "Synthetic summary."},
                    "sources": [{"url": "https://example.org/source"}],
                }),
                encoding="utf-8",
            )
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
            "candidate_id": "cand_needs_verification",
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
            "candidate_id": "cand_rejected",
            "author": "@b",
            "text": "Clearly irrelevant or rejected content.",
            "ai_review_status": "REJECTED",
        }]
        research_topic, saved = self._run(posts)
        research_topic.assert_not_called()
        self.assertNotIn("research_status", saved[0])

    def test_approved_candidate_is_still_researched(self):
        posts = [{
            "candidate_id": "cand_approved",
            "author": "@c",
            "text": "A verified-topic candidate.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
        }]
        research_topic, saved = self._run(posts)
        research_topic.assert_called_once()
        self.assertEqual(
            saved[0]["research_status"], "COMPLETED"
        )

    def test_targeted_research_does_not_modify_other_candidates(self):
        posts = [
            {
                "candidate_id": "cand_a",
                "author": "@a",
                "text": "A relevant AI claim needing checking.",
                "ai_review_status": "APPROVED_FOR_RESEARCH",
            },
            {
                "candidate_id": "cand_b",
                "author": "@b",
                "text": "Another relevant AI claim needing checking.",
                "ai_review_status": "APPROVED_FOR_RESEARCH",
            },
        ]
        self.candidate_file.write_text(json.dumps(posts), encoding="utf-8")
        self.report_file.write_text(
            json.dumps({
                "candidate_id": "cand_a",
                "candidate_claim_sha256": (
                    candidate_store.candidate_claim_sha256(posts[0])
                ),
                "status": "completed",
                "report": {"summary": "Synthetic summary."},
                "sources": [{"url": "https://example.org/source"}],
            }),
            encoding="utf-8",
        )
        with mock.patch.object(
            coordinator,
            "research_topic",
            return_value=({"summary": "Synthetic summary."}, self.report_file),
        ) as research_topic:
            coordinator.research_candidates(target_candidate_id="cand_a")

        research_topic.assert_called_once()
        saved = json.loads(self.candidate_file.read_text(encoding="utf-8"))
        self.assertEqual(saved[0]["research_status"], "COMPLETED")
        self.assertNotIn("research_status", saved[1])

    def test_candidate_change_during_research_discards_stale_report(self):
        posts = [{
            "candidate_id": "cand_stale",
            "author": "@stale",
            "text": "The original candidate claim.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
        }]
        self.candidate_file.write_text(json.dumps(posts), encoding="utf-8")
        self.report_file.write_text(
            json.dumps({
                "candidate_id": "cand_stale",
                "candidate_claim_sha256": (
                    candidate_store.candidate_claim_sha256(posts[0])
                ),
                "status": "completed",
                "report": {"summary": "Synthetic summary."},
                "sources": [{"url": "https://example.org/source"}],
            }),
            encoding="utf-8",
        )

        def mutate_candidate(*_args, **_kwargs):
            import candidate_store

            candidate_store.patch_candidate(
                self.candidate_file,
                "cand_stale",
                {"text": "A concurrently changed claim."},
                expected={"text": "The original candidate claim."},
            )
            return {"summary": "Synthetic summary."}, self.report_file

        with mock.patch.object(
            coordinator,
            "research_topic",
            side_effect=mutate_candidate,
        ) as research_topic:
            coordinator.research_candidates()

        research_topic.assert_called_once()
        saved = json.loads(self.candidate_file.read_text(encoding="utf-8"))
        self.assertEqual(saved[0]["text"], "The original candidate claim.")
        self.assertEqual(saved[0]["research_status"], "RESEARCH_ERROR")
        self.assertNotIn("research_report_sha256", saved[0])

    def test_research_candidate_id_is_recorded_for_binding(self):
        bound_report = self.temp_dir.name + "/bound_report.json"
        posts = [{
            "author": "@d",
            "candidate_id": "cand_bound",
            "text": "A candidate whose evidence must stay bound to it.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
        }]
        Path(bound_report).write_text(
            json.dumps({
                "candidate_id": "cand_bound",
                "candidate_claim_sha256": (
                    candidate_store.candidate_claim_sha256(posts[0])
                ),
                "status": "completed",
                "report": {"summary": "Synthetic summary."},
                "sources": [{"url": "https://example.org/source"}],
            }),
            encoding="utf-8",
        )
        self.candidate_file.write_text(json.dumps(posts), encoding="utf-8")
        with mock.patch.object(
            coordinator,
            "research_topic",
            return_value=({"summary": "Synthetic summary."}, Path(bound_report)),
        ) as research_topic:
            coordinator.research_candidates()

        research_topic.assert_called_once()
        saved = json.loads(self.candidate_file.read_text(encoding="utf-8"))
        self.assertEqual(saved[0]["research_candidate_id"], "cand_bound")
        self.assertEqual(
            research_topic.call_args.kwargs.get("candidate_id"), "cand_bound"
        )


class ResearchBindingReportTests(unittest.TestCase):
    """A report tied to another candidate cannot be used for this one."""

    def test_verify_research_data_rejects_foreign_report_without_gemini(self):
        from research.evidence_verifier import verify_research_data

        research = {
            "candidate_id": "foreign_candidate",
            "status": "completed",
            "report": {"summary": "Synthetic summary."},
            "sources": [{"url": "https://example.org/source"}],
        }
        post = {"candidate_id": "this_candidate", "text": "A claim."}
        with mock.patch(
            "research.evidence_verifier.ask_gemini"
        ) as ask_gemini:
            with self.assertRaises(ValueError):
                verify_research_data(post, research)
            ask_gemini.assert_not_called()


if __name__ == "__main__":
    unittest.main()
