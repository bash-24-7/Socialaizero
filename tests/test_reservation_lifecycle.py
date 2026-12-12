"""Proof-gated release of a completed live publish reservation.

All tests are isolated in temporary directories: no production state file is
read or written by this module.
"""

import hashlib
import json
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import automation_policy
from publishing import live_publish_limit as limit
from publishing import mbs_identity
from publishing import meta_business_suite_publisher as publisher
from publishing import publish_reconciliation as reconciliation

CANDIDATE = "cand_lifecycle_test_0001"
OTHER_CANDIDATE = "cand_lifecycle_test_0002"
ATTEMPT_AT = "2026-11-29T10:00:00+00:00"
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
CAPTION_SHA = hashlib.sha256(b"lifecycle test caption").hexdigest()
IMAGE_SHA = hashlib.sha256(b"lifecycle test image").hexdigest()
CONTENT_FINGERPRINT = hashlib.sha256(b"lifecycle test content").hexdigest()
EXPECTED_FINGERPRINT = mbs_identity._fingerprint(mbs_identity.EXPECTED_IDENTITY)


def _write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


class ReservationLifecycleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.records_file = self.root / "publishing_records.json"
        self.reconciliation_file = self.root / "publish_reconciliation_records.json"
        self.reservation_file = self.root / "live_publish_reservation.json"
        self.history_path = self.root / "live_publish_reservation_history.json"
        self.lifecycle_path = self.root / "live_publish_lifecycle.json"
        self.policy = {
            "destinations": ["Randomly Wired", "wiredrandomly"],
            "limits": {"posts_per_day": 2},
        }

    # ------------------------------------------------------------------ helpers

    def _published(self, **overrides):
        record = {
            "candidate_id": CANDIDATE,
            "operation": "auto_publish",
            "platforms": ["Facebook Page", "Instagram Business"],
            "attempt_at": ATTEMPT_AT,
            "status": "PUBLISHED",
            "error_code": None,
            "error": None,
            "post_reference": "lifecycle-test-post",
            "caption_sha256": CAPTION_SHA,
            "caption_length": 21,
            "image_sha256": IMAGE_SHA,
            "content_fingerprint": CONTENT_FINGERPRINT,
            "notes": [],
        }
        record.update(overrides)
        return record

    def _reconciliation(self, **overrides):
        record = {
            "schema_version": 1,
            "reconciliation_id": "recon_lifecycle_test_0001",
            "candidate_id": CANDIDATE,
            "operation": "auto_publish",
            "publish_attempt_at": ATTEMPT_AT,
            "reconciled_at": "2026-11-29T10:05:00+00:00",
            "publish_outcome": "PUBLISHED",
            "post_reference": "lifecycle-test-post",
            "caption_sha256": CAPTION_SHA,
            "caption_length": 21,
            "image_sha256": IMAGE_SHA,
            "content_fingerprint": CONTENT_FINGERPRINT,
            "expected_fingerprint": EXPECTED_FINGERPRINT,
            "destinations": [
                {
                    "platform": "Facebook Page",
                    "expected_identity": "Randomly Wired",
                    "status": "VERIFIED",
                },
                {
                    "platform": "Instagram Business",
                    "expected_identity": "wiredrandomly",
                    "status": "VERIFIED",
                },
            ],
            "transaction": {
                "status": "RECONCILED",
                "reason_code": None,
                "contradiction": False,
            },
            "final_status": "RECONCILED",
            "scheduler_activation": None,
            "evidence": None,
            "notes": [],
        }
        record.update(overrides)
        return record

    def _reservation(self, **overrides):
        state = {
            "candidate_id": CANDIDATE,
            "status": "COMPLETED",
            "reserved_at": "2026-11-29T09:00:00+00:00",
            "outcome_at": "2026-11-29T10:00:00+00:00",
            "notes": ["reconciled"],
        }
        state.update(overrides)
        return state

    def _seed(self, *, records=None, reconciliations=None, reservation=None):
        _write_json(
            self.records_file,
            [self._published()] if records is None else records,
        )
        _write_json(
            self.reconciliation_file,
            [self._reconciliation()] if reconciliations is None else reconciliations,
        )
        _write_json(
            self.reservation_file,
            self._reservation() if reservation is None else reservation,
        )

    def _release(self, **kwargs):
        options = {
            "records_file": self.records_file,
            "policy": self.policy,
            "now": NOW,
        }
        options.update(kwargs)
        # Lazy redirection: the publisher must consult this test's records.
        with mock.patch.object(
            publisher, "PUBLISHING_RECORDS_FILE", self.records_file
        ):
            return limit.release_reconciled_reservation(CANDIDATE, **options)

    def _read_json_lines(self, path):
        if not path.exists():
            return []
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def _snapshot(self):
        return {
            str(path): path.read_bytes()
            for path in (
                self.records_file,
                self.reconciliation_file,
                self.reservation_file,
                self.history_path,
                self.lifecycle_path,
            )
            if path.exists()
        }

    # -------------------------------------------------------------------- tests

    def test_completed_reconciled_reservation_releases_with_audit(self):
        self._seed()
        result = self._release()

        self.assertTrue(result["released"], result)
        self.assertFalse(result["idempotent"], result)
        self.assertIsNone(result["error_code"], result)
        self.assertFalse(self.reservation_file.exists())
        history = self._read_json_lines(self.history_path)
        events = self._read_json_lines(self.lifecycle_path)
        self.assertEqual(len(history), 1, result)
        self.assertEqual(len(events), 1, result)
        archived = history[0]
        self.assertEqual(archived["candidate_id"], CANDIDATE)
        self.assertEqual(archived["status"], "COMPLETED")
        self.assertEqual(archived["reconciliation_id"], result["reconciliation_id"])
        self.assertEqual(archived["lifecycle_event_id"], result["lifecycle_event_id"])
        self.assertIsInstance(archived["released_at"], str)
        self.assertIn("release_checks", archived)
        self.assertEqual(archived["release_checks"]["released"], True)
        event = events[0]
        self.assertEqual(event["event_type"], "RELEASED_FROM_ACTIVE_SLOT")
        self.assertEqual(event["candidate_id"], CANDIDATE)
        self.assertEqual(event["reconciliation_id"], result["reconciliation_id"])
        self.assertEqual(event["lifecycle_event_id"], result["lifecycle_event_id"])
        self.assertTrue(result["checks"])
        self.assertTrue(all(check["passed"] for check in result["checks"]), result)

    def test_historical_records_are_unchanged(self):
        self._seed()
        before = self._snapshot()
        result = self._release()
        self.assertTrue(result["released"], result)
        for path, content in before.items():
            if path == str(self.reservation_file):
                continue
            self.assertEqual(Path(path).read_bytes(), content, path)

    def test_slot_becomes_available_after_release(self):
        self._seed()
        blocked = limit.reserve_live_publish(
            OTHER_CANDIDATE, records_file=self.records_file
        )
        self.assertFalse(blocked["reserved"])
        self.assertEqual(blocked["error_code"], "LIVE_LIMIT_ALREADY_RESERVED")

        self.assertTrue(self._release()["released"])
        available = limit.reserve_live_publish(
            OTHER_CANDIDATE, records_file=self.records_file
        )
        self.assertTrue(available["reserved"], available)
        self.assertEqual(
            limit.get_reservation(records_file=self.records_file)["candidate_id"],
            OTHER_CANDIDATE,
        )

    def test_second_release_is_idempotent(self):
        self._seed()
        first = self._release()
        self.assertTrue(first["released"])
        second = self._release()
        self.assertFalse(second["released"], second)
        self.assertTrue(second["idempotent"], second)
        self.assertIsNone(second["error_code"], second)
        self.assertEqual(
            second["reconciliation_id"], first["reconciliation_id"]
        )
        self.assertEqual(
            second["lifecycle_event_id"], first["lifecycle_event_id"]
        )
        self.assertEqual(len(self._read_json_lines(self.history_path)), 1)
        self.assertEqual(len(self._read_json_lines(self.lifecycle_path)), 1)

    def test_unresolved_submission_cannot_release(self):
        records = [
            self._published(),
            self._published(
                status="PUBLISHING_IN_PROGRESS",
                attempt_at="2026-11-29T10:30:00+00:00",
            ),
        ]
        self._seed(records=records)
        before = self._snapshot()
        result = self._release()
        self.assertFalse(result["released"], result)
        self.assertEqual(result["error_code"], "UNRESOLVED_SUBMISSION", result)
        self.assertEqual(self._snapshot(), before)

    def test_uncertain_unknown_and_timeout_cannot_release(self):
        for status, error_code in (
            ("PUBLISH_RESULT_UNCERTAIN", "PUBLISH_TIMEOUT"),
            ("UNCERTAIN", None),
            ("UNKNOWN", None),
        ):
            with self.subTest(status=status):
                self.setUp()
                records = [
                    self._published(),
                    self._published(
                        status=status,
                        error_code=error_code,
                        attempt_at="2026-11-29T10:30:00+00:00",
                    ),
                ]
                self._seed(records=records)
                before = self._snapshot()
                result = self._release()
                self.assertFalse(result["released"], result)
                self.assertEqual(result["error_code"], "UNCERTAIN_RESULT", result)
                self.assertEqual(self._snapshot(), before)

    def test_partial_publication_cannot_release(self):
        destinations = [
            {
                "platform": "Facebook Page",
                "expected_identity": "Randomly Wired",
                "status": "VERIFIED",
            },
            {
                "platform": "Instagram Business",
                "expected_identity": "wiredrandomly",
                "status": "UNKNOWN",
            },
        ]
        self._seed(
            reconciliations=[
                self._reconciliation(
                    final_status="PARTIAL", destinations=destinations
                )
            ]
        )
        before = self._snapshot()
        result = self._release()
        self.assertFalse(result["released"], result)
        self.assertEqual(result["error_code"], "PARTIAL_PUBLICATION", result)
        self.assertEqual(self._snapshot(), before)

    def test_missing_destination_verification_cannot_release(self):
        destinations = [
            {
                "platform": "Facebook Page",
                "expected_identity": "Randomly Wired",
                "status": "VERIFIED",
            },
            {
                "platform": "Instagram Business",
                "expected_identity": "wiredrandomly",
                "status": "UNKNOWN",
            },
        ]
        self._seed(
            reconciliations=[
                self._reconciliation(destinations=destinations)
            ]
        )
        before = self._snapshot()
        result = self._release()
        self.assertFalse(result["released"], result)
        self.assertEqual(result["error_code"], "DESTINATION_VERIFICATION_MISSING", result)
        self.assertEqual(self._snapshot(), before)

    def test_corrupt_records_fail_closed_without_mutation(self):
        for label, path_name in (
            ("reconciliation", "reconciliation_file"),
            ("publishing", "records_file"),
        ):
            with self.subTest(label=label):
                self.setUp()
                self._seed()
                getattr(self, path_name).write_text("{not json", encoding="utf-8")
                before = self._snapshot()
                result = self._release()
                self.assertFalse(result["released"], result)
                self.assertEqual(result["error_code"], "RECORDS_INCONSISTENT", result)
                self.assertEqual(self._snapshot(), before)

    def test_concurrent_reservations_cannot_both_acquire_slot(self):
        self._seed()
        self.reservation_file.unlink()
        barrier = threading.Barrier(2)
        outcomes = []

        def attempt(candidate_id):
            barrier.wait()
            outcomes.append(
                limit.reserve_live_publish(
                    candidate_id, records_file=self.records_file
                )
            )

        threads = [
            threading.Thread(target=attempt, args=(CANDIDATE,)),
            threading.Thread(target=attempt, args=(OTHER_CANDIDATE,)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(sum(bool(item["reserved"]) for item in outcomes), 1, outcomes)

    def test_daily_limit_still_applies_after_release_proof(self):
        # Two successful publications today exceed a limit of one, so even a
        # fully reconciled proof must never free an additional slot. The
        # candidate's own PUBLISHED record counts toward the total; the third
        # allowed publication under a limit of three is covered separately.
        records = [
            self._published(),
            self._published(
                candidate_id=OTHER_CANDIDATE,
                content_fingerprint=hashlib.sha256(b"other-lifecycle").hexdigest(),
            ),
        ]
        self._seed(records=records)
        strict_policy = {
            "destinations": ["Randomly Wired", "wiredrandomly"],
            "limits": {"posts_per_day": 1},
        }
        before = self._snapshot()
        result = self._release(policy=strict_policy)
        self.assertFalse(result["released"], result)
        self.assertEqual(result["error_code"], "DAILY_LIMIT_REACHED", result)
        self.assertEqual(self._snapshot(), before)

    def test_duplicate_protection_survives_release(self):
        duplicate = self._published(
            candidate_id=OTHER_CANDIDATE,
            attempt_at="2026-11-29T10:01:00+00:00",
        )
        self._seed(records=[self._published(), duplicate])
        before = self._snapshot()
        result = self._release()
        self.assertFalse(result["released"], result)
        self.assertEqual(result["error_code"], "DUPLICATE_PROTECTION_FAILED", result)
        self.assertEqual(self._snapshot(), before)

    def test_history_append_only_preserves_existing_bytes_as_prefix(self):
        self._seed()
        existing = [
            {"candidate_id": "older", "status": "COMPLETED", "reserved_at": "old"},
            {"candidate_id": "older2", "status": "COMPLETED", "reserved_at": "older"},
        ]
        original = "".join(json.dumps(item) + "\n" for item in existing)
        self.history_path.write_text(original, encoding="utf-8")

        self.assertTrue(self._release()["released"])
        self.assertTrue(
            self.history_path.read_text(encoding="utf-8").startswith(original)
        )
        self.assertEqual(
            self._read_json_lines(self.history_path)[:2], existing
        )

    def test_retry_after_unlink_failure_finishes_idempotently(self):
        self._seed()
        real_unlink = Path.unlink

        def flaky_unlink(path, *args, **kwargs):
            if path == self.reservation_file:
                raise OSError("simulated unlink failure")
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", flaky_unlink):
            first = self._release()
        self.assertFalse(first["released"], first)
        self.assertEqual(first["error_code"], "STATE_UNAVAILABLE", first)
        self.assertEqual(len(self._read_json_lines(self.history_path)), 1)
        self.assertEqual(len(self._read_json_lines(self.lifecycle_path)), 1)

        second = self._release()
        self.assertTrue(second["released"], second)
        self.assertTrue(second["idempotent"], second)
        self.assertFalse(self.reservation_file.exists())
        self.assertEqual(len(self._read_json_lines(self.history_path)), 1)
        self.assertEqual(len(self._read_json_lines(self.lifecycle_path)), 1)

    def test_candidate_status_and_absence_guards(self):
        with self.subTest("mismatch"):
            self._seed(
                reservation=self._reservation(candidate_id=OTHER_CANDIDATE)
            )
            result = self._release()
            self.assertEqual(result["error_code"], "CANDIDATE_MISMATCH", result)
        with self.subTest("not completed"):
            self.setUp()
            self._seed(reservation=self._reservation(status="RESERVED"))
            result = self._release()
            self.assertEqual(
                result["error_code"], "RESERVATION_NOT_COMPLETED", result
            )
        with self.subTest("no reservation"):
            self.setUp()
            self._seed()
            self.reservation_file.unlink()
            result = self._release()
            self.assertEqual(result["error_code"], "NO_RESERVATION", result)
            self.assertFalse(self.history_path.exists())
            self.assertFalse(self.lifecycle_path.exists())

    def test_identity_and_policy_guards(self):
        cases = [
            (
                "policy destinations",
                {"destinations": ["Randomly Wired"], "limits": {"posts_per_day": 2}},
                "POLICY_MISMATCH",
            ),
            (
                "invalid limit",
                {"destinations": ["Randomly Wired", "wiredrandomly"],
                 "limits": {"posts_per_day": "2"}},
                "POLICY_MISMATCH",
            ),
        ]
        for label, policy, expected in cases:
            with self.subTest(label):
                self.setUp()
                self._seed()
                result = self._release(policy=policy)
                self.assertEqual(result["error_code"], expected, result)

        self.setUp()
        self._seed()
        result = self._release(expected_fingerprint="mbsid1:wrong")
        self.assertEqual(result["error_code"], "IDENTITY_FINGERPRINT_MISMATCH", result)

        self.setUp()
        self._seed(
            reconciliations=[self._reconciliation(expected_fingerprint="mbsid1:wrong")]
        )
        result = self._release()
        self.assertEqual(result["error_code"], "IDENTITY_FINGERPRINT_MISMATCH", result)

    def test_default_policy_is_loaded_when_policy_is_omitted(self):
        self._seed()
        with mock.patch.object(
            automation_policy, "load_policy", return_value=self.policy
        ) as loader:
            with mock.patch.object(
                publisher, "PUBLISHING_RECORDS_FILE", self.records_file
            ):
                result = limit.release_reconciled_reservation(
                    CANDIDATE, records_file=self.records_file, now=NOW
                )
        self.assertTrue(loader.called)
        self.assertTrue(result["released"], result)


if __name__ == "__main__":
    unittest.main()
