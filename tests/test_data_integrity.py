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


if __name__ == "__main__":
    unittest.main()
