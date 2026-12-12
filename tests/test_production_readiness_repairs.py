"""TDD tests for the Master Project Completion audit repairs.

Covers the HIGH/MEDIUM defects found by the deep pipeline audit:

1. HIGH: ``run_x_session()`` default invocation must not raise.
2. HIGH: ``run_automated_session`` must return NO_ELIGIBLE_TOPIC when no
   candidate is eligible and must save candidates by default.
3. HIGH: ``post_detector.extract_words`` must convert OCR timeouts to a
   RuntimeError instead of leaking ``TimeoutExpired``.
4. MEDIUM: ``ai.trend_reviewer.review_pending_candidates`` must return
   gracefully when the candidate file is missing.
"""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import automation_runner
import post_detector
import x_session
from ai import trend_reviewer


class XSessionDefaultValidationTests(unittest.TestCase):
    def _run_session(self, **overrides):
        with mock.patch.object(
            x_session, "launch_x_and_capture", return_value=Path("screen.png")
        ), mock.patch.object(
            x_session,
            "analyze",
            return_value={"qualified": [], "expansion_candidates": []},
        ), mock.patch.object(
            x_session.time, "monotonic", side_effect=[0.0, 1.0, 1.0]
        ):
            return x_session.run_x_session(
                max_duration_seconds=0.5,
                until_found=False,
                **overrides,
            )

    def test_default_invocation_does_not_raise(self):
        result = self._run_session()
        self.assertEqual(result, [])

    def test_explicit_strict_without_research_still_raises(self):
        with self.assertRaises(ValueError):
            self._run_session(strict_evidence=True, research_candidates=False)


class OCRTimeoutTests(unittest.TestCase):
    def test_extract_words_timeout_raises_runtime_error(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "screen.png"
            Image.new("RGB", (10, 10), "white").save(png)
            with mock.patch(
                "post_detector.subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd="tesseract", timeout=60),
            ):
                with self.assertRaises(RuntimeError):
                    post_detector.extract_words(png)


class AutomationRunnerSessionTests(unittest.TestCase):
    def _run_session(self, collection_result):
        collector = mock.MagicMock(return_value=collection_result)
        with mock.patch.object(
            automation_runner.topic_discovery,
            "select_topic",
            return_value={"status": "SELECTED", "topic": "tech", "niche": "tech"},
        ), mock.patch.object(
            automation_runner, "run_collection", collector
        ):
            result = automation_runner.run_automated_session()
        return result, collector

    def test_no_eligible_topic_when_nothing_collected(self):
        result, _ = self._run_session(([], {}))
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")

    def test_save_defaults_to_true_for_automated_sessions(self):
        result, collector = self._run_session(([], {}))
        self.assertIs(collector.call_args.kwargs.get("save"), True)

    def test_completed_status_when_eligible(self):
        candidate = {
            "candidate_id": "c1",
            "author": "@a",
            "text": "Tech text",
            "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
            "stitch_status": "STITCH_VERIFIED",
            "capture_evidence": {
                "status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "stitch_status": "STITCH_VERIFIED",
                "review_reasons": [],
            },
        }
        result, _ = self._run_session(([candidate], {}))
        self.assertEqual(result["status"], "COMPLETED")
        self.assertIn("c1", result["eligible_candidate_ids"])


class TrendReviewerMissingFileTests(unittest.TestCase):
    def test_review_pending_candidates_missing_file_returns_summary(self):
        missing = trend_reviewer.CANDIDATE_FILE.parent / "definitely_missing_candidates.json"
        with mock.patch.object(trend_reviewer, "CANDIDATE_FILE", missing):
            result = trend_reviewer.review_pending_candidates()
        self.assertEqual(result.get("status"), "NO_CANDIDATES")


if __name__ == "__main__":
    unittest.main()
