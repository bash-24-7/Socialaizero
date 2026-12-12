"""Focused tests for the shared locked candidate-store API.

All persistence targets are temporary files.  No production candidate,
publishing record, device, network, or publishing boundary is touched.
"""

import json
import hashlib
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import candidate_store
import post_detector
import x_collection
from ai import content_generator
from ai import trend_reviewer
from research import evidence_verifier
from research import research_coordinator

PROJECT_ROOT = Path(__file__).resolve().parent.parent

CHILD_APPEND = """
import sys
from pathlib import Path
import candidate_store

path = Path(sys.argv[1])
prefix = sys.argv[2]
count = int(sys.argv[3])

def add(records):
    for index in range(count):
        records.append({
            "candidate_id": prefix + "_" + str(index),
            "author": "@" + prefix,
            "text": prefix + " candidate " + str(index),
        })
    return count

candidate_store.mutate_candidates(path, add)
print("OK")
"""


class CandidateStoreFailureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = self.root / "captured_posts.json"

    def test_corrupt_store_fails_closed_and_preserves_bytes(self):
        original = b"{not-json"
        self.store.write_bytes(original)
        callback = mock.Mock()

        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.load_candidates(self.store)
        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.mutate_candidates(self.store, callback)
        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.write_candidates(self.store, [])

        callback.assert_not_called()
        self.assertEqual(self.store.read_bytes(), original)

    def test_non_list_store_fails_closed_and_preserves_bytes(self):
        original = b'{"candidate_id": "cand_not_a_list"}'
        self.store.write_bytes(original)

        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.load_candidates(self.store)
        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.mutate_candidates(
                self.store, lambda records: records.clear()
            )
        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.write_candidates(self.store, [])

        self.assertEqual(self.store.read_bytes(), original)

    def test_non_object_record_fails_closed(self):
        original = b'[{"candidate_id": "cand_ok"}, 7]'
        self.store.write_bytes(original)

        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.load_candidates(self.store)
        self.assertEqual(self.store.read_bytes(), original)

    def test_replace_failure_preserves_original_bytes_and_cleans_temp(self):
        original = b'[{"candidate_id": "cand_original"}]\n'
        self.store.write_bytes(original)

        with mock.patch.object(
            candidate_store.os, "replace", side_effect=OSError("replace failed")
        ):
            with self.assertRaises(OSError):
                candidate_store.write_candidates(
                    self.store,
                    [{"candidate_id": "cand_replacement"}],
                )

        self.assertEqual(self.store.read_bytes(), original)
        self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_serialization_failure_preserves_original_bytes(self):
        original = b'[{"candidate_id": "cand_original"}]\n'
        self.store.write_bytes(original)

        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.write_candidates(
                self.store,
                [{"candidate_id": "cand_bad", "value": object()}],
            )

        self.assertEqual(self.store.read_bytes(), original)
        self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_store_and_lock_are_private(self):
        candidate_store.write_candidates(
            self.store, [{"candidate_id": "cand_private"}]
        )

        self.assertEqual(stat.S_IMODE(self.store.stat().st_mode), 0o600)
        lock_path = candidate_store.candidate_lock_path(self.store)
        self.assertTrue(lock_path.is_file())
        self.assertEqual(stat.S_IMODE(lock_path.stat().st_mode), 0o600)

    def test_lock_timeout_fails_closed_and_preserves_bytes(self):
        original = b'[{"candidate_id": "cand_original"}]\n'
        self.store.write_bytes(original)

        with candidate_store.candidate_store_lock(self.store):
            with self.assertRaises(candidate_store.CandidateStoreUnavailable):
                with candidate_store.candidate_store_lock(
                    self.store, timeout=0.01
                ):
                    pass

        self.assertEqual(self.store.read_bytes(), original)


class CandidateStoreTransactionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = self.root / "captured_posts.json"

    def test_candidate_claim_digest_is_stable_and_covers_claim_identity(self):
        candidate = {
            "candidate_id": "cand_claim",
            "author": "@alice",
            "text": "The original captured claim.",
            "post_url": "https://x.com/alice/status/1",
            "publisher_domain": "example.com",
        }
        digest = candidate_store.candidate_claim_sha256(candidate)
        self.assertEqual(digest, candidate_store.candidate_claim_sha256(dict(candidate)))

        changed = dict(candidate)
        changed["text"] = "A different claim under the same candidate ID."
        self.assertNotEqual(
            digest,
            candidate_store.candidate_claim_sha256(changed),
        )

        stage_only = dict(candidate)
        stage_only["research_status"] = "COMPLETED"
        self.assertEqual(
            digest,
            candidate_store.candidate_claim_sha256(stage_only),
        )

    def test_persistence_boundary_populates_claim_digest(self):
        candidate = {
            "candidate_id": "cand_bound",
            "author": "@alice",
            "text": "The original captured claim.",
        }
        candidate_store.write_candidates(self.store, [candidate])

        stored = candidate_store.load_candidates(self.store)[0]
        expected = candidate_store.candidate_claim_sha256(stored)
        self.assertEqual(stored["candidate_claim_sha256"], expected)
        self.assertEqual(
            stored["candidate_claim_sha256"],
            candidate_store.candidate_claim_sha256(candidate),
        )

    def test_legacy_candidate_is_backfilled_at_mutation_boundary(self):
        legacy = {
            "candidate_id": "cand_legacy",
            "author": "@alice",
            "text": "The original captured claim.",
            "ai_review_status": "PENDING",
        }
        candidate_store.write_candidates(self.store, [legacy])

        # write_candidates() is already a binding boundary, so reproduce a
        # genuinely legacy on-disk store before exercising stage mutation.
        legacy = {
            "candidate_id": "cand_legacy",
            "author": "@alice",
            "text": "The original captured claim.",
            "ai_review_status": "PENDING",
        }
        legacy_bytes = json.dumps([legacy], indent=2).encode("utf-8")
        self.store.write_bytes(legacy_bytes)
        updated = candidate_store.patch_candidate(
            self.store,
            "cand_legacy",
            {"ai_review_status": "APPROVED_FOR_RESEARCH"},
        )

        self.assertIsNotNone(updated)
        stored = candidate_store.load_candidates(self.store)[0]
        self.assertEqual(
            stored["candidate_claim_sha256"],
            candidate_store.candidate_claim_sha256(stored),
        )
        self.assertEqual(stored["ai_review_status"], "APPROVED_FOR_RESEARCH")

    def test_explicit_legacy_backfill_is_atomic_and_verifies_existing_digests(self):
        legacy = {
            "candidate_id": "cand_legacy",
            "author": "@alice",
            "text": "The original captured claim.",
        }
        self.store.write_text(json.dumps([legacy]), encoding="utf-8")

        assigned = candidate_store.backfill_candidate_claim_digests(self.store)
        self.assertEqual(len(assigned), 1)
        stored = candidate_store.load_candidates(self.store)[0]
        self.assertEqual(
            stored["candidate_claim_sha256"],
            candidate_store.candidate_claim_sha256(stored),
        )

        corrupt = dict(stored)
        corrupt["candidate_claim_sha256"] = "f" * 64
        self.store.write_text(json.dumps([corrupt]), encoding="utf-8")
        before = self.store.read_bytes()
        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.backfill_candidate_claim_digests(self.store)
        self.assertEqual(self.store.read_bytes(), before)

    def test_every_canonical_claim_field_is_immutable_after_binding(self):
        canonical = {
            "candidate_id": "cand_immutable",
            "author": "@alice",
            "author_handle": "alice",
            "text": "The original captured claim.",
            "post_url": "https://x.com/alice/status/1",
            "source_url": "https://x.com/alice/status/1",
            "url": "https://x.com/alice/status/1",
            "status_id": "1",
            "platform": "x",
            "platform_domain": "x.com",
            "publisher_domain": "x.com",
            "fingerprint": "fingerprint-1",
        }
        changes = {
            field: ("changed-" + field)
            for field in candidate_store.CANDIDATE_CLAIM_FIELDS
        }
        for field, replacement in changes.items():
            with self.subTest(field=field):
                store = self.root / f"immutable-{field}.json"
                candidate_store.write_candidates(store, [canonical])
                before = store.read_bytes()
                with self.assertRaises(candidate_store.CandidateStoreFormatError):
                    candidate_store.patch_candidate(
                        store,
                        "cand_immutable",
                        {field: replacement},
                    )
                self.assertEqual(store.read_bytes(), before)

    def test_optional_identity_cannot_be_added_after_binding(self):
        candidate = {
            "candidate_id": "cand_minimal",
            "author": "@alice",
            "text": "The original captured claim.",
        }
        candidate_store.write_candidates(self.store, [candidate])
        before = self.store.read_bytes()

        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.patch_candidate(
                self.store,
                "cand_minimal",
                {"post_url": "https://x.com/alice/status/1"},
            )
        self.assertEqual(self.store.read_bytes(), before)

    def test_claim_digest_cannot_be_removed_or_substituted(self):
        candidate = {
            "candidate_id": "cand_bound",
            "author": "@alice",
            "text": "The original captured claim.",
        }
        candidate_store.write_candidates(self.store, [candidate])
        before = self.store.read_bytes()

        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.patch_candidate(
                self.store,
                "cand_bound",
                {"candidate_claim_sha256": "f" * 64},
            )
        self.assertEqual(self.store.read_bytes(), before)

        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.patch_candidate(
                self.store,
                "cand_bound",
                {},
                remove=("candidate_claim_sha256",),
            )
        self.assertEqual(self.store.read_bytes(), before)

    def test_merge_rejects_claim_mutation_and_preserves_store(self):
        original = [{
            "candidate_id": "cand_claim",
            "author": "@alice",
            "text": "The original captured claim.",
        }]
        candidate_store.write_candidates(self.store, original)
        before = self.store.read_bytes()

        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.merge_candidates(
                self.store,
                [{
                    "candidate_id": "cand_claim",
                    "author": "@alice",
                    "text": "A replacement claim.",
                }],
            )

        self.assertEqual(self.store.read_bytes(), before)

    def test_patch_rejects_claim_mutation(self):
        candidate_store.write_candidates(
            self.store,
            [{
                "candidate_id": "cand_claim",
                "author": "@alice",
                "text": "The original captured claim.",
            }],
        )
        before = self.store.read_bytes()

        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.patch_candidate(
                self.store,
                {"candidate_id": "cand_claim"},
                {"text": "A replacement claim."},
            )

        self.assertEqual(self.store.read_bytes(), before)

    def test_patch_preserves_unrelated_and_concurrent_fields(self):
        candidate_store.write_candidates(
            self.store,
            [
                {
                    "candidate_id": "cand_one",
                    "author": "@alice",
                    "text": "Original text",
                    "research_status": "COMPLETED",
                },
                {
                    "candidate_id": "cand_two",
                    "author": "@bob",
                    "text": "Another candidate",
                },
            ],
        )

        updated = candidate_store.patch_candidate(
            self.store,
            {"candidate_id": "cand_one"},
            {"ai_review_status": "APPROVED_FOR_RESEARCH"},
        )

        self.assertIsNotNone(updated)
        records = candidate_store.load_candidates(self.store)
        self.assertEqual(records[0]["research_status"], "COMPLETED")
        self.assertEqual(
            records[0]["ai_review_status"], "APPROVED_FOR_RESEARCH"
        )
        self.assertEqual(records[1]["candidate_id"], "cand_two")

    def test_compare_and_set_does_not_overwrite_newer_state(self):
        candidate_store.write_candidates(
            self.store,
            [{"candidate_id": "cand_one", "ai_review_status": "PENDING"}],
        )

        result = candidate_store.patch_candidate(
            self.store,
            {"candidate_id": "cand_one"},
            {"ai_review_status": "APPROVED_FOR_RESEARCH"},
            expected={"ai_review_status": "REJECTED"},
        )

        self.assertIsNone(result)
        records = candidate_store.load_candidates(self.store)
        self.assertEqual(records[0]["ai_review_status"], "PENDING")

    def test_concurrent_processes_do_not_lose_updates(self):
        children = [
            subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    CHILD_APPEND,
                    str(self.store),
                    f"proc{index}",
                    "5",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                cwd=PROJECT_ROOT,
            )
            for index in range(6)
        ]
        results = [child.communicate(timeout=90) for child in children]
        for (stdout, stderr), child in zip(results, children):
            self.assertEqual(
                child.returncode,
                0,
                f"child failed: {stderr[:500]}",
            )
            self.assertEqual(stdout.strip(), "OK")

        records = candidate_store.load_candidates(self.store)
        self.assertEqual(len(records), 30, "lost updates detected")
        self.assertEqual(
            len({record["candidate_id"] for record in records}),
            30,
        )

    def test_missing_store_snapshot_has_defined_shape(self):
        missing = self.root / "missing.json"
        records, digest = candidate_store.load_candidates_snapshot(missing)
        self.assertEqual(records, [])
        self.assertIsNone(digest)
        record, digest = candidate_store.get_candidate_snapshot(
            missing, "cand_missing"
        )
        self.assertIsNone(record)
        self.assertIsNone(digest)

    def test_snapshot_digest_covers_exact_file_bytes(self):
        payload = json.dumps(
            [{"candidate_id": "cand_bytes", "author": "@alice", "text": "Hi."}],
            indent=2,
        )
        lf_bytes = payload.replace("},", "},\n").encode("utf-8")
        crlf_bytes = lf_bytes.replace(b"\n", b"\r\n")

        self.store.write_bytes(lf_bytes)
        _records_lf, digest_lf = candidate_store.load_candidates_snapshot(
            self.store
        )
        self.store.write_bytes(crlf_bytes)
        _records_crlf, digest_crlf = candidate_store.load_candidates_snapshot(
            self.store
        )

        # The two files hold identical JSON semantics, so a text-mode digest
        # would collapse them onto one value.  The exact-byte digest must
        # distinguish them.
        self.assertNotEqual(digest_lf, digest_crlf)
        self.assertEqual(digest_lf, hashlib.sha256(lf_bytes).hexdigest())
        self.assertEqual(digest_crlf, hashlib.sha256(crlf_bytes).hexdigest())

    def test_duplicate_candidate_ids_are_rejected_atomically(self):
        original = json.dumps([
            {"candidate_id": "cand_dup", "author": "@alice", "text": "One."},
            {"candidate_id": "cand_dup", "author": "@bob", "text": "Two."},
        ]).encode("utf-8")
        self.store.write_bytes(original)

        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.load_candidates(self.store)
        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.mutate_candidates(
                self.store, lambda records: records.clear()
            )
        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.write_candidates(self.store, [])

        self.assertEqual(self.store.read_bytes(), original)

    def test_invalid_candidate_id_is_rejected_atomically(self):
        original = json.dumps([
            {"candidate_id": "", "author": "@alice", "text": "One."},
        ]).encode("utf-8")
        self.store.write_bytes(original)

        with self.assertRaises(candidate_store.CandidateStoreFormatError):
            candidate_store.load_candidates(self.store)
        self.assertEqual(self.store.read_bytes(), original)

    def test_legacy_records_without_candidate_id_remain_loadable(self):
        legacy = [{"author": "@alice", "text": "Legacy record."}]
        self.store.write_bytes(json.dumps(legacy).encode("utf-8"))

        records = candidate_store.load_candidates(self.store)
        self.assertEqual(len(records), 1)
        self.assertNotIn("candidate_id", records[0])

    def test_lock_path_is_shared_for_aliases_of_one_store(self):
        alias = self.root / "alias.json"
        alias.symlink_to(self.store)

        # The final symlink is rejected rather than followed, while the lock
        # location remains deterministic for the containing store directory.
        self.assertEqual(
            candidate_store.candidate_lock_path(self.store),
            candidate_store.candidate_lock_path(alias),
        )
        with self.assertRaises(candidate_store.CandidateStoreError):
            candidate_store.load_candidates(alias)


class CandidateStoreIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = self.root / "captured_posts.json"

    def _assert_each_stage_rejects_corrupt_store(self, original):
        self.store.write_bytes(original)

        with mock.patch.object(trend_reviewer, "CANDIDATE_FILE", self.store), \
             mock.patch.object(trend_reviewer, "ask_gemini") as ask:
            with self.assertRaises(candidate_store.CandidateStoreError):
                trend_reviewer.review_pending_candidates()
            ask.assert_not_called()

        with mock.patch.object(
            research_coordinator, "CANDIDATE_FILE", self.store
        ), mock.patch.object(
            research_coordinator, "research_topic"
        ) as research:
            with self.assertRaises(candidate_store.CandidateStoreError):
                research_coordinator.research_candidates()
            research.assert_not_called()

        with mock.patch.object(
            evidence_verifier, "CANDIDATE_FILE", self.store
        ), mock.patch.object(evidence_verifier, "ask_gemini") as ask:
            with self.assertRaises(candidate_store.CandidateStoreError):
                evidence_verifier.run_verification()
            ask.assert_not_called()

        with mock.patch.object(
            content_generator, "CANDIDATE_FILE", self.store
        ), mock.patch.object(
            content_generator, "generate_content"
        ) as generate:
            with self.assertRaises(candidate_store.CandidateStoreError):
                content_generator.generate_approved_content(generate_images=False)
            generate.assert_not_called()

        with mock.patch.object(post_detector, "SAVE_FILE", self.store):
            with self.assertRaises(candidate_store.CandidateStoreError):
                post_detector.save_posts([
                    {"author": "@alice", "text": "A valid new candidate."}
                ])

        with self.assertRaises(candidate_store.CandidateStoreError):
            x_collection.historical_fingerprints(self.store)

        self.assertEqual(self.store.read_bytes(), original)
        self.assertEqual(list(self.root.glob("*.corrupt-*")), [])

    def test_collection_review_research_evidence_and_content_fail_closed(self):
        self._assert_each_stage_rejects_corrupt_store(b"{broken")

    def test_collection_review_research_evidence_and_content_fail_closed_on_non_list(self):
        self._assert_each_stage_rejects_corrupt_store(b'{"not": "a list"}')

    def test_targeted_review_does_not_modify_other_candidates(self):
        candidates = [
            {
                "candidate_id": "cand_a",
                "author": "@alice",
                "text": "A relevant AI candidate.",
                "ai_review_status": "PENDING",
            },
            {
                "candidate_id": "cand_b",
                "author": "@bob",
                "text": "Another relevant AI candidate.",
                "ai_review_status": "PENDING",
            },
        ]
        candidate_store.write_candidates(self.store, candidates)
        review = {
            "status": "APPROVED_FOR_RESEARCH",
            "topic_relevance": 80,
            "trend_evidence": 70,
            "freshness": 60,
            "factual_reliability": 75,
            "content_opportunity": 80,
            "spam_or_engagement_bait": False,
            "advertisement": False,
            "misleading_or_unverifiable_claim": False,
            "content_type": "announcement",
            "evidence_limitations": [],
            "reason": "Relevant AI candidate.",
        }

        with mock.patch.object(trend_reviewer, "CANDIDATE_FILE", self.store), \
             mock.patch.object(
                 trend_reviewer, "ask_gemini", return_value=json.dumps(review)
             ) as ask:
            trend_reviewer.review_pending_candidates(
                target_candidate_id="cand_a"
            )

        records = candidate_store.load_candidates(self.store)
        self.assertEqual(ask.call_count, 1)
        self.assertEqual(
            records[0]["ai_review_status"], "APPROVED_FOR_RESEARCH"
        )
        self.assertEqual(records[1]["ai_review_status"], "PENDING")

    def test_review_patch_preserves_research_fields(self):
        candidate = {
            "candidate_id": "cand_review",
            "author": "@alice",
            "text": "A relevant AI candidate.",
            "ai_review_status": "PENDING",
            "research_status": "COMPLETED",
        }
        candidate_store.write_candidates(self.store, [candidate])
        review = {
            "status": "APPROVED_FOR_RESEARCH",
            "topic_relevance": 80,
            "trend_evidence": 70,
            "freshness": 60,
            "factual_reliability": 75,
            "content_opportunity": 80,
            "spam_or_engagement_bait": False,
            "advertisement": False,
            "misleading_or_unverifiable_claim": False,
            "content_type": "announcement",
            "evidence_limitations": [],
            "reason": "Relevant AI candidate.",
        }

        with mock.patch.object(trend_reviewer, "CANDIDATE_FILE", self.store), \
             mock.patch.object(
                 trend_reviewer, "ask_gemini", return_value=json.dumps(review)
             ):
            trend_reviewer.review_pending_candidates()

        records = candidate_store.load_candidates(self.store)
        self.assertEqual(records[0]["ai_review_status"], "APPROVED_FOR_RESEARCH")
        self.assertEqual(records[0]["research_status"], "COMPLETED")


if __name__ == "__main__":
    unittest.main()
