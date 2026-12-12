"""TDD: Gemini handoff accepts only verified complete captures."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ai.content_generator as cg


def _verified_post(**overrides):
    post = {
        "candidate_id": "c1",
        "text": "A complete verified post with enough words to generate.",
        "capture_status": "CAPTURE_COMPLETE_VERIFIED",
        "stitch_status": "STITCH_VERIFIED",
        "capture_evidence": {
            "status": "CAPTURE_COMPLETE_VERIFIED",
            "review_reasons": [],
            "hierarchy_proof": {"verified": True, "reasons": []},
        },
    }
    post.update(overrides)
    return post


class GeminiCaptureHandoffTests(unittest.TestCase):
    def test_verified_complete_post_passes_final_gate(self):
        self.assertTrue(cg.validate_capture_for_gemini(_verified_post()))

    def test_incomplete_post_rejected(self):
        post = _verified_post(capture_status="CAPTURE_IN_PROGRESS",
                              capture_evidence={"status": "NEEDS_REVIEW",
                                                "review_reasons": ["x"]})
        with self.assertRaises(ValueError):
            cg.validate_capture_for_gemini(post)

    def test_needs_review_rejected(self):
        post = _verified_post(capture_evidence={"status": "NEEDS_REVIEW",
                                                "review_reasons": ["end not proven"]})
        with self.assertRaises(ValueError):
            cg.validate_capture_for_gemini(post)

    def test_missing_end_proof_rejected(self):
        post = _verified_post(capture_evidence={
            "status": "CAPTURE_COMPLETE_VERIFIED",
            "review_reasons": [],
            "hierarchy_proof": {"verified": False, "reasons": ["no end"]},
        })
        with self.assertRaises(ValueError):
            cg.validate_capture_for_gemini(post)

    def test_label_only_capture_is_rejected(self):
        post = _verified_post()
        post.pop("capture_evidence")
        with self.assertRaises(ValueError):
            cg.validate_capture_for_gemini(post)

    def test_missing_capture_proof_is_rejected(self):
        post = _verified_post()
        post.pop("capture_status")
        post.pop("stitch_status")
        post.pop("capture_evidence")
        with self.assertRaises(ValueError):
            cg.validate_capture_for_gemini(post)

    def test_missing_text_rejected(self):
        post = _verified_post(text="")
        with self.assertRaises(ValueError):
            cg.validate_capture_for_gemini(post)

    def test_generate_approved_content_blocks_unverified_before_gemini(self):
        post = _verified_post(capture_status="CAPTURE_IN_PROGRESS",
                              capture_evidence={"status": "NEEDS_REVIEW",
                                                "review_reasons": ["x"]})
        with tempfile.TemporaryDirectory() as tmp:
            candidate_file = Path(tmp) / "captured_posts.json"
            candidate_file.write_text("[]", encoding="utf-8")
            with mock.patch.object(cg, "CANDIDATE_FILE", candidate_file), \
                 mock.patch.object(cg, "load_json", return_value=[post]), \
                 mock.patch.object(cg, "check_content_approval",
                                   return_value={"approved": True,
                                                 "mode": "x", "status": "ok",
                                                 "reasons": [], "notes": []}), \
                 mock.patch.object(cg, "generate_content") as gen:
                cg.generate_approved_content(generate_images=False)
                gen.assert_not_called()


class CandidateStoreIsolationTests(unittest.TestCase):
    """The handoff test must never write the production candidate store."""

    def test_unverified_handoff_never_writes_production_store(self):
        production = (
            Path.home() / "SocialAI-Zero" / "output" / "trends"
            / "captured_posts.json"
        ).resolve()
        before = hashlib.sha256(production.read_bytes()).hexdigest()
        real_save = cg.save_candidates

        def guarded_save(posts):
            if cg.CANDIDATE_FILE.resolve() == production:
                raise AssertionError(
                    "generate_approved_content attempted to write the "
                    "production candidate store"
                )
            return real_save(posts)

        target = GeminiCaptureHandoffTests(
            "test_generate_approved_content_blocks_unverified_before_gemini"
        )
        with mock.patch.object(cg, "save_candidates", guarded_save):
            target.test_generate_approved_content_blocks_unverified_before_gemini()

        after = hashlib.sha256(production.read_bytes()).hexdigest()
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
