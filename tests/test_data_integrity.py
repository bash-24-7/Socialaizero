"""Data-integrity tests using a temporary captured-posts file."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import post_detector


class SavePostsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.save_file = Path(self.temp_dir.name) / "captured_posts.json"
        self.patcher = mock.patch.object(
            post_detector, "SAVE_FILE", self.save_file
        )
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.temp_dir.cleanup()

    def test_new_posts_saved_once_and_duplicates_skipped(self):
        post = {"author": "@alice", "text": "A real post about AI research."}
        self.assertEqual(post_detector.save_posts([post]), 1)
        self.assertEqual(post_detector.save_posts([post]), 0)

        records = json.loads(self.save_file.read_text(encoding="utf-8"))
        self.assertEqual(len(records), 1)
        self.assertIn("captured_at", records[0])
        self.assertIn("+00:00", records[0]["captured_at"])

    def test_existing_records_are_preserved(self):
        existing = {"author": "@bob", "text": "Previously saved post."}
        self.save_file.write_text(json.dumps([existing]), encoding="utf-8")
        post_detector.save_posts(
            [{"author": "@alice", "text": "A new post about technology."}]
        )
        records = json.loads(self.save_file.read_text(encoding="utf-8"))
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["author"], "@bob")

    def test_invalid_json_refused_and_original_untouched(self):
        original = "{not valid json"
        self.save_file.write_text(original, encoding="utf-8")
        with self.assertRaises(RuntimeError):
            post_detector.save_posts(
                [{"author": "@a", "text": "Valid new post text."}]
            )
        self.assertEqual(self.save_file.read_text(encoding="utf-8"), original)

    def test_non_list_payload_refused(self):
        self.save_file.write_text('{"not": "a list"}', encoding="utf-8")
        with self.assertRaises(RuntimeError):
            post_detector.save_posts(
                [{"author": "@a", "text": "Valid new post text."}]
            )

    def test_empty_identity_entries_skipped(self):
        added = post_detector.save_posts([
            {"author": "", "text": "Text with empty author."},
            {"author": "@a", "text": "   "},
            {"author": "@ok", "text": "A valid post about AI."},
        ])
        self.assertEqual(added, 1)
        records = json.loads(self.save_file.read_text(encoding="utf-8"))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["author"], "@ok")

    def test_update_enriches_existing_without_adding(self):
        post = {"author": "@a", "text": "A post about AI.", "relevance_score": 40}
        post_detector.save_posts([post])
        captured = json.loads(
            self.save_file.read_text(encoding="utf-8")
        )[0]["captured_at"]

        enriched = dict(post)
        enriched["ai_review_status"] = "APPROVED_FOR_RESEARCH"
        enriched["research_status"] = "COMPLETED"
        self.assertEqual(post_detector.update_saved_posts([enriched]), 1)

        records = json.loads(self.save_file.read_text(encoding="utf-8"))
        self.assertEqual(len(records), 1)
        self.assertEqual(
            records[0]["ai_review_status"], "APPROVED_FOR_RESEARCH"
        )
        self.assertEqual(records[0]["captured_at"], captured)

    def test_update_ignores_unknown_records(self):
        post_detector.save_posts([{"author": "@a", "text": "Known post."}])
        self.assertEqual(
            post_detector.update_saved_posts(
                [{"author": "@b", "text": "Unknown post."}]
            ),
            0,
        )
        records = json.loads(self.save_file.read_text(encoding="utf-8"))
        self.assertEqual(len(records), 1)

    def test_atomic_write_leaves_no_temporary_file(self):
        post_detector.save_posts(
            [{"author": "@a", "text": "A valid post about AI."}]
        )
        temporary = self.save_file.with_suffix(".json.tmp")
        self.assertFalse(temporary.exists())
        self.assertTrue(self.save_file.is_file())


class CandidateIdTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.save_file = Path(self.temp_dir.name) / "captured_posts.json"
        self.patcher = mock.patch.object(
            post_detector, "SAVE_FILE", self.save_file
        )
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.temp_dir.cleanup()

    def test_identical_identity_produces_identical_ids(self):
        first = post_detector.compute_candidate_id("@alice", "A real post.")
        second = post_detector.compute_candidate_id("@alice", "A real post.")
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("cand_"))

    def test_different_identity_produces_different_ids(self):
        same_text = post_detector.compute_candidate_id("@alice", "A real post.")
        different_author = post_detector.compute_candidate_id("@bob", "A real post.")
        different_text = post_detector.compute_candidate_id("@alice", "Another post.")
        self.assertNotEqual(same_text, different_author)
        self.assertNotEqual(same_text, different_text)
        self.assertNotEqual(different_author, different_text)

    def test_new_posts_receive_ids(self):
        post = {"author": "@alice", "text": "A new post about AI."}
        self.assertEqual(post_detector.save_posts([post]), 1)
        record = json.loads(self.save_file.read_text(encoding="utf-8"))[0]
        self.assertTrue(record["candidate_id"].startswith("cand_"))

    def test_new_detected_candidates_receive_ids(self):
        path = self.save_file.with_name("screen.png")
        path.write_bytes(b"fake screen")
        line = {
            "top": 100,
            "words": [
                {
                    "text": "@alice",
                    "left": 1,
                    "top": 100,
                    "width": 50,
                    "height": 20,
                    "confidence": 90,
                }
            ],
        }
        fake_post = {"top": 100, "bottom": 200, "type": "SOCIAL_POST"}
        classification = {
            "categories": {"AI & Machine Learning": 1},
            "matched_terms": ["llms"],
            "relevance_score": 36,
            "is_likely_ad": False,
            "is_likely_spam": False,
            "score_type": "heuristic_screening_not_probability",
            "strong_matches": [],
            "context_matches": [],
            "word_count": 2,
            "decision": "REVIEW_RELEVANT",
        }

        with mock.patch.object(post_detector, "extract_words", return_value=[]), mock.patch.object(
            post_detector,
            "remove_media_words",
            side_effect=lambda path, words: words,
        ), mock.patch.object(
            post_detector,
            "group_lines",
            return_value=[line],
        ), mock.patch.object(
            post_detector,
            "detect_posts",
            return_value=[fake_post],
        ), mock.patch.object(
            post_detector,
            "detect_article_cards",
            return_value=[],
        ), mock.patch.object(
            post_detector,
            "classify_text",
            return_value=classification,
        ):
            details = post_detector.analyze(
                path, dry_run=True, return_details=True
            )

        self.assertEqual(len(details["qualified"]), 1)
        self.assertTrue(
            details["qualified"][0]["candidate_id"].startswith("cand_")
        )

    def test_legacy_records_receive_ids_on_update(self):
        legacy = {"author": "@legacy", "text": "A legacy post."}
        self.save_file.write_text(json.dumps([legacy]), encoding="utf-8")

        updated = post_detector.update_saved_posts([legacy])

        self.assertEqual(updated, 1)
        records = json.loads(self.save_file.read_text(encoding="utf-8"))
        self.assertTrue(records[0]["candidate_id"].startswith("cand_"))

    def test_existing_ids_survive_updates(self):
        post = {"author": "@alice", "text": "A stable post about AI."}
        post_detector.save_posts([post])
        original_id = json.loads(
            self.save_file.read_text(encoding="utf-8")
        )[0]["candidate_id"]

        enriched = dict(post)
        enriched["ai_review_status"] = "APPROVED_FOR_RESEARCH"
        post_detector.update_saved_posts([enriched])

        records = json.loads(self.save_file.read_text(encoding="utf-8"))
        self.assertEqual(records[0]["candidate_id"], original_id)

    def test_repeated_saves_do_not_change_id(self):
        post = {"author": "@alice", "text": "A repeatable post about AI."}
        post_detector.save_posts([post])
        first_id = json.loads(
            self.save_file.read_text(encoding="utf-8")
        )[0]["candidate_id"]

        post_detector.save_posts([post])

        second_id = json.loads(
            self.save_file.read_text(encoding="utf-8")
        )[0]["candidate_id"]
        self.assertEqual(first_id, second_id)

    def test_dedup_behavior_unchanged(self):
        post = {"author": "@alice", "text": "A deduped post about AI."}
        self.assertEqual(post_detector.save_posts([post]), 1)
        self.assertEqual(post_detector.save_posts([post]), 0)
        self.assertEqual(
            post_detector.save_posts(
                [{"author": "@alice", "text": "Different text."}]
            ),
            1,
        )
        records = json.loads(self.save_file.read_text(encoding="utf-8"))
        self.assertEqual(len(records), 2)

    def test_update_preserves_existing_valid_id_over_different_incoming_id(self):
        post = {"author": "@alice", "text": "A stable post about AI."}
        post_detector.save_posts([post])
        current_id = json.loads(
            self.save_file.read_text(encoding="utf-8")
        )[0]["candidate_id"]

        enriched = dict(post)
        enriched["candidate_id"] = "cand_different_incoming_id"
        post_detector.update_saved_posts([enriched])

        records = json.loads(self.save_file.read_text(encoding="utf-8"))
        self.assertEqual(records[0]["candidate_id"], current_id)

    def test_update_uses_incoming_id_when_current_id_missing(self):
        legacy = {"author": "@legacy", "text": "A legacy post."}
        self.save_file.write_text(json.dumps([legacy]), encoding="utf-8")
        incoming_id = "cand_incoming_id"
        incoming = {
            "author": "@legacy",
            "text": "A legacy post.",
            "candidate_id": incoming_id,
        }

        updated = post_detector.update_saved_posts([incoming])

        self.assertEqual(updated, 1)
        records = json.loads(self.save_file.read_text(encoding="utf-8"))
        self.assertEqual(records[0]["candidate_id"], incoming_id)

    def test_update_generates_deterministic_id_when_both_ids_missing(self):
        legacy = {"author": "@legacy", "text": "A legacy post."}
        self.save_file.write_text(json.dumps([legacy]), encoding="utf-8")
        incoming = {"author": "@legacy", "text": "A legacy post."}
        expected_id = post_detector.compute_candidate_id(
            "@legacy", "A legacy post."
        )

        updated = post_detector.update_saved_posts([incoming])

        self.assertEqual(updated, 1)
        records = json.loads(self.save_file.read_text(encoding="utf-8"))
        self.assertEqual(records[0]["candidate_id"], expected_id)


if __name__ == "__main__":
    unittest.main()
