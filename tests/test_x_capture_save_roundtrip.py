"""X capture persistence plumbing: save_posts assigns IDs and dedupes.

All persistence targets are redirected to a TemporaryDirectory via the
``SAVE_FILE`` patch; no real capture files are touched.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import post_detector


class SavePostsRoundtripTests(unittest.TestCase):
    def test_save_posts_assigns_ids_and_dedupes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            save_file = Path(temp_dir) / "captured_posts.json"
            with mock.patch.object(post_detector, "SAVE_FILE", save_file):
                posts = [
                    {"author": "@alice", "text": "A synthetic capture post."},
                ]
                added = post_detector.save_posts(posts)
                self.assertEqual(added, 1)
                self.assertTrue(save_file.is_file())

                saved = json.loads(save_file.read_text(encoding="utf-8"))
                self.assertEqual(len(saved), 1)
                self.assertTrue(saved[0].get("candidate_id"))
                self.assertIn("captured_at", saved[0])

                # Duplicate by (author, text) is not added again.
                self.assertEqual(post_detector.save_posts(posts), 0)

                # update_saved_posts merges without adding new records.
                self.assertEqual(
                    post_detector.update_saved_posts(posts), 1
                )
                saved_after = json.loads(
                    save_file.read_text(encoding="utf-8")
                )
                self.assertEqual(len(saved_after), 1)
                self.assertEqual(
                    saved_after[0]["candidate_id"], saved[0]["candidate_id"]
                )

    def test_save_posts_skips_incomplete_identities(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            save_file = Path(temp_dir) / "captured_posts.json"
            with mock.patch.object(post_detector, "SAVE_FILE", save_file):
                posts = [
                    {"author": "", "text": ""},
                    {"author": "@bob", "text": None},
                ]
                added = post_detector.save_posts(posts)
                self.assertEqual(added, 0)
                self.assertFalse(save_file.exists())
