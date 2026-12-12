"""TDD: complete-capture promotion and search provenance preservation."""

import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import automation_runner
import full_post_capture as fpc
import post_detector as pd

TEXT = ("AI agents are starting to show their work.\n\n"
        "DeepMind says its Gemini 4 agent teams built quantum circuits.\n\n"
        "Each speedup was proved in Lean. The solutions are open source.")


def _png():
    buf = io.BytesIO()
    Image.new("RGB", (800, 2400), (128, 128, 128)).save(buf, format="PNG")
    return buf.getvalue()


class PromotionTests(unittest.TestCase):
    def _post(self):
        return {
            "author_handle": "@alice", "author_association": "trusted",
            "text": "Collapsed body Show more", "completeness": "TRUNCATED",
            "search_query": "ai agents benchmark research",
            "latest_verified": True,
        }

    def _capture(self, **overrides):
        capture = {
            "status": "CAPTURE_COMPLETE_VERIFIED",
            "capture_status": "CAPTURE_COMPLETE_VERIFIED",
            "stitch_status": "STITCH_VERIFIED",
            "coverage": {"beginning": True, "middle": True, "end": True},
            "text": TEXT, "text_source": "hierarchy",
            "hierarchy_proof": {"verified": True, "reasons": []},
            "end_reason": "post_boundary",
        }
        capture.update(overrides)
        return capture

    def test_method_independent_status_promotes_when_proven(self):
        out = pd.promote_capture_completeness(self._post(), self._capture())
        self.assertEqual(out["text"], TEXT)
        self.assertEqual(out["completeness"], "COMPLETE")
        self.assertEqual(out["capture_status"], "CAPTURE_COMPLETE_VERIFIED")
        self.assertTrue(out["capture_evidence"]["hierarchy_proof"]["verified"])

    def test_unproven_hierarchy_does_not_promote(self):
        out = pd.promote_capture_completeness(
            self._post(),
            self._capture(hierarchy_proof={"verified": False,
                                           "reasons": ["boundary missing"]}),
        )
        self.assertEqual(out["text"], "Collapsed body Show more")
        self.assertEqual(out["completeness"], "TRUNCATED")

    def test_provenance_survives_promotion(self):
        out = pd.promote_capture_completeness(self._post(), self._capture())
        self.assertEqual(out["search_query"], "ai agents benchmark research")
        self.assertTrue(out["latest_verified"])


class CaptureProvenanceTests(unittest.TestCase):
    def test_capture_result_carries_provenance(self):
        work = Path(tempfile.mkdtemp())
        shot = work / "s.png"
        shot.write_bytes(_png())
        provenance = {
            "search_query": "ai agents benchmark research",
            "latest_verified": True,
            "verified_at": "2026-11-25T00:00:00+00:00",
        }
        result = fpc.capture_full_post(
            {"author_handle": "@alice", "text": TEXT, "completeness": "COMPLETE"},
            capture_screen=lambda: str(shot),
            scroll=lambda: None,
            extract_words=lambda path: [],
            capture_hierarchy=lambda: None,
            temp_dir=str(work),
            provenance=provenance,
        )
        self.assertEqual(result["provenance"], provenance)


class SharedGateTests(unittest.TestCase):
    def test_verified_status_without_evidence_is_rejected(self):
        record = {"capture_status": "CAPTURE_COMPLETE_VERIFIED",
                  "stitch_status": "STITCH_VERIFIED"}
        self.assertFalse(pd.capture_is_verified(record))

    def test_needs_review_evidence_rejected(self):
        record = {"capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                  "stitch_status": "STITCH_VERIFIED",
                  "capture_evidence": {
                      "status": "NEEDS_REVIEW",
                      "review_reasons": ["author not proven"]}}
        self.assertFalse(pd.capture_is_verified(record))

    def test_verified_status_requires_proof(self):
        record = {"capture_status": "CAPTURE_COMPLETE_VERIFIED",
                  "stitch_status": "STITCH_VERIFIED",
                  "capture_evidence": {"status": "CAPTURE_COMPLETE_VERIFIED",
                                       "hierarchy_proof": {"verified": False}}}
        self.assertFalse(pd.capture_is_verified(record))


class FailureEvidenceTests(unittest.TestCase):
    def test_incomplete_capture_evidence_is_preserved_for_audit(self):
        post = {"author_handle": "@alice", "author_association": "trusted",
                "text": "Collapsed Show more", "completeness": "TRUNCATED"}
        capture = {"capture_status": "CAPTURE_IN_PROGRESS",
                   "status": "NEEDS_REVIEW", "reason": "no end marker",
                   "review_reasons": ["post end not present"]}
        out = pd.promote_capture_completeness(post, capture)
        self.assertEqual(out["capture_evidence"], capture)
        self.assertEqual(out["capture_reason"], "no end marker")
        self.assertEqual(out["completeness"], "TRUNCATED")

    def test_coverage_empty_guard(self):
        self.assertEqual(
            fpc._coverage([], {}, []),
            {"beginning": False, "middle": False, "end": False},
        )

    def test_capture_provenance_helper(self):
        record = {"search_query": "q", "latest_verified": True,
                  "author_handle": "@alice"}
        self.assertEqual(
            automation_runner._capture_provenance(record),
            {"search_query": "q", "latest_verified": True},
        )


class CompletionErrorTests(unittest.TestCase):
    def test_capture_failure_is_recorded_not_swallowed(self):
        post = {"author_handle": "@alice", "text": TEXT}
        with mock.patch.object(
            fpc, "capture_full_post", side_effect=RuntimeError("capture boom")
        ):
            out = automation_runner.default_complete_fn(post)
        self.assertIn("capture_error", out)
        self.assertIn("capture boom", out["capture_error"]["message"])
        self.assertEqual(out["capture_status"], "CAPTURE_FAILED")


if __name__ == "__main__":
    unittest.main()
