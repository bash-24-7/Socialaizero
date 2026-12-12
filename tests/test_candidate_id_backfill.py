"""Tests for deterministic candidate-ID backfill: post_detector.backfill_candidate_ids."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import candidate_store
import post_detector


def _record(author="@alice", text="A real post.", **extra):
    record = {"author": author, "text": text}
    record.update(extra)
    return record


class BackfillCandidateIdsTests(unittest.TestCase):
    def _write_file(self, path, posts):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(posts, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return path

    def _read_file(self, path):
        return json.loads(path.read_text(encoding="utf-8"))

    def test_legacy_records_receive_deterministic_ids(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "captured_posts.json"
            self._write_file(path, [
                _record(author="@alice", text="Post A"),
                _record(author="@bob", text="Post B"),
                _record(author="@carol", text="Post C"),
            ])

            assigned = post_detector.backfill_candidate_ids(path)

            posts = self._read_file(path)
            self.assertEqual(len(posts), 3)
            for post in posts:
                expected = post_detector.compute_candidate_id(
                    post["author"], post["text"]
                )
                self.assertEqual(post["candidate_id"], expected)
            self.assertEqual(
                sorted(entry["candidate_id"] for entry in assigned),
                sorted(post["candidate_id"] for post in posts),
            )
            self.assertTrue(all(
                isinstance(entry["candidate_id"], str) and entry["candidate_id"].startswith("cand_")
                for entry in assigned
            ))

    def test_existing_ids_remain_unchanged(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "captured_posts.json"
            existing_id = "cand_existing123"
            self._write_file(path, [
                _record(author="@alice", text="Post A", candidate_id=existing_id),
            ])

            assigned = post_detector.backfill_candidate_ids(path)

            self.assertEqual(assigned, [])
            posts = self._read_file(path)
            self.assertEqual(posts[0]["candidate_id"], existing_id)

    def test_repeated_backfills_produce_identical_ids(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "captured_posts.json"
            self._write_file(path, [_record(author="@alice", text="Post A")])

            first = post_detector.backfill_candidate_ids(path)
            first_ids = [
                post["candidate_id"] for post in self._read_file(path)
            ]

            second = post_detector.backfill_candidate_ids(path)

            self.assertEqual(second, [])
            second_ids = [
                post["candidate_id"] for post in self._read_file(path)
            ]
            self.assertEqual(first_ids, second_ids)
            self.assertEqual(len(first), 1)

    def test_review_and_research_fields_unchanged(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "captured_posts.json"
            review = {
                "status": "NEEDS_VERIFICATION",
                "reason": "weak evidence",
                "reviewed_by": "Gemini",
            }
            posts = [
                _record(
                    author="@alice",
                    text="Post A",
                    ai_review_status="NEEDS_VERIFICATION",
                    ai_review=review,
                    research_status="COMPLETED_PENDING_VERIFICATION",
                    research_report="/tmp/research_report.json",
                    metadata={"foo": "bar"},
                ),
                _record(author="@bob", text="Post B", ai_review_status="REJECTED"),
            ]
            self._write_file(path, posts)

            post_detector.backfill_candidate_ids(path)

            loaded = self._read_file(path)
            first = loaded[0]
            self.assertEqual(first["ai_review_status"], "NEEDS_VERIFICATION")
            self.assertEqual(first["ai_review"], review)
            self.assertEqual(
                first["research_status"], "COMPLETED_PENDING_VERIFICATION"
            )
            self.assertEqual(first["research_report"], "/tmp/research_report.json")
            self.assertEqual(first["metadata"], {"foo": "bar"})
            self.assertEqual(loaded[1]["ai_review_status"], "REJECTED")

    def test_data_intact_if_operation_fails(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "captured_posts.json"
            self._write_file(path, [_record(author="@alice", text="Post A")])
            before = path.read_bytes()

            with mock.patch.object(
                post_detector,
                "compute_candidate_id",
                side_effect=RuntimeError("boom"),
            ):
                with self.assertRaises(RuntimeError):
                    post_detector.backfill_candidate_ids(path)

            self.assertEqual(path.read_bytes(), before)

    def test_invalid_file_raises_without_modifying(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "captured_posts.json"
            path.write_text("{not json", encoding="utf-8")
            before = path.read_bytes()

            with self.assertRaises(RuntimeError):
                post_detector.backfill_candidate_ids(path)

            self.assertEqual(path.read_bytes(), before)

    def test_no_id_assignment_still_backfills_claim_digest(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "captured_posts.json"
            self._write_file(
                path,
                [_record(author="@alice", text="Post A", candidate_id="cand_x")],
            )
            before = path.read_bytes()

            assigned = post_detector.backfill_candidate_ids(path)

            self.assertEqual(assigned, [])
            stored = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(len(stored), 1)
            self.assertEqual(stored[0]["candidate_id"], "cand_x")
            self.assertEqual(
                stored[0]["candidate_claim_sha256"],
                candidate_store.candidate_claim_sha256(stored[0]),
            )
            self.assertNotEqual(path.read_bytes(), before)

    def test_missing_file_returns_empty_assignment(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "captured_posts.json"
            self.assertEqual(post_detector.backfill_candidate_ids(path), [])


if __name__ == "__main__":
    unittest.main()
