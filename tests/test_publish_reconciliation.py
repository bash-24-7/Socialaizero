"""Hermetic tests for the new publish reconciliation module.

Every test is pure Python / tempdir / mock based. No device access, no
network, no live publishing records, no reservation creation and no workflow
execution. Tests are written before the implementation exists so the first
run must fail with ModuleNotFoundError.
"""

import copy
import hashlib
import json
import re
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from ai import content_writer
from publishing import dry_run_guard
from publishing import live_publish_limit
from publishing import meta_business_suite_publisher as publisher
from publishing import records_store
from publishing import publish_reconciliation as recon

CAPTION = "A deliberately short caption for reconciliation tests."
ATTEMPT_AT = "2026-11-28T10:00:00+00:00"
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
ENV_LIVE = {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"}
DESTINATIONS = [
    {"destination": "Randomly Wired", "status": recon.DESTINATION_VERIFIED},
    {"destination": "wiredrandomly", "status": recon.DESTINATION_VERIFIED},
]


def _sha256_text(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _expected_fingerprint(caption, image_sha):
    """The documented fallback fingerprint (caption sha + '|' + image sha)."""
    return hashlib.sha256(f"{_sha256_text(caption)}|{image_sha}".encode("utf-8")).hexdigest()


def _published_record(candidate_id, attempt_at, caption_sha, image_sha, fingerprint):
    return {
        "candidate_id": candidate_id,
        "operation": recon.PUBLISH_OPERATION,
        "status": publisher.STATUS_PUBLISHED,
        "attempt_at": attempt_at,
        "caption_sha256": caption_sha,
        "image_sha256": image_sha,
        "content_fingerprint": fingerprint,
    }


class TempDirMixin:
    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.records_file = self.root / "publishing_records.json"
        self.image_path = self.root / "image.png"
        self.image_path.write_bytes(b"reconciliation-test-image-bytes")
        self.image_sha = hashlib.sha256(self.image_path.read_bytes()).hexdigest()
        self.fingerprint = _expected_fingerprint(CAPTION, self.image_sha)

    def build(self, **overrides):
        values = dict(
            candidate_id="cand-1",
            publish_attempt_at=ATTEMPT_AT,
            publish_outcome="SUCCESS",
            post_reference="https://example.invalid/post/1",
            caption=CAPTION,
            image_path=str(self.image_path),
            destinations=copy.deepcopy(DESTINATIONS),
            transaction={"status": recon.TXN_RECONCILED},
        )
        values.update(overrides)
        return recon.build_record(**values)


class ConstantsTests(unittest.TestCase):
    def test_required_constants(self):
        self.assertEqual(recon.SCHEMA_VERSION, 1)
        self.assertEqual(recon.FINAL_RECONCILED, "RECONCILED")
        self.assertEqual(recon.FINAL_PARTIAL, "PARTIAL")
        self.assertEqual(recon.FINAL_UNVERIFIED, "UNVERIFIED")
        self.assertEqual(recon.FINAL_CONTRADICTED, "CONTRADICTED")
        self.assertEqual(recon.FINAL_UNRECONCILED, "UNRECONCILED")
        self.assertEqual(recon.FINAL_NOT_PUBLISHED, "NOT_PUBLISHED")
        self.assertEqual(recon.TXN_RECONCILED, "RECONCILED")
        self.assertEqual(recon.TXN_UNRECONCILED, "UNRECONCILED")
        self.assertEqual(recon.DESTINATION_VERIFIED, "VERIFIED")
        self.assertEqual(recon.DESTINATION_UNKNOWN, "UNKNOWN")
        self.assertEqual(recon.PUBLISH_OPERATION, "auto_publish")


class PathTests(TempDirMixin, unittest.TestCase):
    def test_default_path_uses_content_writer_base_dir(self):
        with mock.patch.object(content_writer, "BASE_DIR", self.root):
            self.assertEqual(
                recon.reconciliation_path_for(),
                self.root / "output" / "publishing" / "publish_reconciliation_records.json",
            )

    def test_explicit_records_file_uses_its_parent(self):
        path = recon.reconciliation_path_for(self.records_file)
        self.assertEqual(
            path, self.root / "publish_reconciliation_records.json"
        )

    def test_evidence_dir_sanitizes_timestamp_and_keeps_safe_candidate(self):
        path = recon.evidence_dir_for(
            "cand_123", "2026-11-28T10:30:00+00:00", records_file=self.records_file
        )
        self.assertEqual(
            path,
            self.root / "reconciliation" / "cand_123" / "2026-11-28T10-30-00-00-00",
        )
        self.assertRegex(path.name, r"^[A-Za-z0-9_-]+$")

    def test_evidence_dir_unsafe_candidate_uses_digest(self):
        first = recon.evidence_dir_for(
            "../etc/passwd", ATTEMPT_AT, records_file=self.records_file
        )
        second = recon.evidence_dir_for(
            "../etc/passwd", ATTEMPT_AT, records_file=self.records_file
        )
        other = recon.evidence_dir_for(
            "another/bad", ATTEMPT_AT, records_file=self.records_file
        )
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertRegex(first.parent.name, r"^candidate_[0-9a-f]{32}$")
        self.assertEqual(first.parent.parent, self.root / "reconciliation")


class ClassifyFinalTests(unittest.TestCase):
    def classify(self, outcome, destinations, transaction):
        return recon.classify_final(
            publish_outcome=outcome,
            destinations=destinations,
            transaction=transaction,
        )

    def test_failed_is_not_published(self):
        self.assertEqual(
            self.classify("FAILED", DESTINATIONS, {"status": recon.TXN_RECONCILED}),
            recon.FINAL_NOT_PUBLISHED,
        )

    def test_uncertain_is_unreconciled(self):
        self.assertEqual(
            self.classify("UNCERTAIN", DESTINATIONS, {"status": recon.TXN_RECONCILED}),
            recon.FINAL_UNRECONCILED,
        )
        self.assertEqual(
            self.classify("PUBLISH_RESULT_UNCERTAIN", DESTINATIONS, {}),
            recon.FINAL_UNRECONCILED,
        )

    def test_all_verified_and_reconciled(self):
        self.assertEqual(
            self.classify("SUCCESS", DESTINATIONS, {"status": recon.TXN_RECONCILED}),
            recon.FINAL_RECONCILED,
        )

    def test_partial_when_one_verified_and_one_unknown(self):
        mixed = [
            {"destination": "Randomly Wired", "status": "VERIFIED"},
            {"destination": "wiredrandomly", "status": "UNKNOWN"},
        ]
        self.assertEqual(
            self.classify("SUCCESS", mixed, {"status": recon.TXN_RECONCILED}),
            recon.FINAL_PARTIAL,
        )

    def test_all_unknown_is_unverified(self):
        unknown = [
            {"destination": "Randomly Wired", "status": "UNKNOWN"},
            {"status": "UNKNOWN"},
        ]
        self.assertEqual(
            self.classify("SUCCESS", unknown, {"status": recon.TXN_RECONCILED}),
            recon.FINAL_UNVERIFIED,
        )

    def test_contradiction_flag(self):
        self.assertEqual(
            self.classify(
                "SUCCESS",
                [{"status": "UNKNOWN"}],
                {"status": recon.TXN_UNRECONCILED, "contradiction": True},
            ),
            recon.FINAL_CONTRADICTED,
        )
        self.assertEqual(
            self.classify(
                "SUCCESS",
                [{"status": "UNKNOWN"}],
                {"status": "CONTRADICTED"},
            ),
            recon.FINAL_CONTRADICTED,
        )

    def test_default_falls_back_to_unreconciled(self):
        self.assertEqual(
            self.classify("SUCCESS", DESTINATIONS, {"status": recon.TXN_UNRECONCILED}),
            recon.FINAL_UNRECONCILED,
        )
        self.assertEqual(self.classify("SUCCESS", [], {"status": "RECONCILED"}),
                         recon.FINAL_UNRECONCILED)

    def test_plain_string_destination_statuses(self):
        self.assertEqual(
            self.classify("SUCCESS", ["VERIFIED", "VERIFIED"],
                          {"status": "RECONCILED"}),
            recon.FINAL_RECONCILED,
        )


class BuildRecordTests(TempDirMixin, unittest.TestCase):
    def test_record_fields_are_complete_and_deterministic(self):
        evidence = {"post_url": "https://example.invalid/p/1"}
        record = self.build(
            expected_fingerprint="expected-abc",
            scheduler_activation={"run_id": "r1"},
            evidence=evidence,
        )
        self.assertEqual(record["schema_version"], 1)
        self.assertRegex(record["reconciliation_id"], r"^recon_[0-9a-f]{24}$")
        self.assertEqual(record["candidate_id"], "cand-1")
        self.assertEqual(record["operation"], recon.PUBLISH_OPERATION)
        self.assertEqual(record["publish_attempt_at"], ATTEMPT_AT)
        self.assertEqual(record["publish_outcome"], "SUCCESS")
        self.assertEqual(record["post_reference"], "https://example.invalid/post/1")
        self.assertEqual(record["caption_sha256"], _sha256_text(CAPTION))
        self.assertEqual(record["caption_length"], len(CAPTION))
        self.assertEqual(record["image_sha256"], self.image_sha)
        self.assertEqual(record["content_fingerprint"], self.fingerprint)
        self.assertEqual(record["expected_fingerprint"], "expected-abc")
        self.assertEqual(record["destinations"], DESTINATIONS)
        self.assertEqual(record["transaction"], {"status": "RECONCILED"})
        self.assertEqual(record["final_status"], recon.FINAL_RECONCILED)
        self.assertEqual(record["scheduler_activation"], {"run_id": "r1"})
        self.assertEqual(record["evidence"], evidence)
        self.assertEqual(record["notes"], [])
        self.assertRegex(record["reconciled_at"], r"^\d{4}-\d{2}-\d{2}T")

        again = self.build(
            expected_fingerprint="expected-abc",
            scheduler_activation={"run_id": "r1"},
            evidence=evidence,
        )
        self.assertEqual(record["reconciliation_id"], again["reconciliation_id"])
        self.assertIsNot(record["notes"], again["notes"])

    def test_id_changes_with_content_and_destinations(self):
        base = self.build()
        self.assertNotEqual(
            base["reconciliation_id"],
            self.build(caption=CAPTION + " more")["reconciliation_id"],
        )
        self.assertNotEqual(
            base["reconciliation_id"],
            self.build(
                destinations=[{"destination": "Randomly Wired", "status": "UNKNOWN"}]
            )["reconciliation_id"],
        )

    def test_fingerprint_fallback_when_publisher_import_unavailable(self):
        with mock.patch.dict(sys.modules, {
            "publishing.meta_business_suite_publisher": None
        }):
            record = self.build()
        self.assertEqual(
            record["content_fingerprint"], _expected_fingerprint(CAPTION, self.image_sha)
        )


class PersistenceTests(TempDirMixin, unittest.TestCase):
    def test_append_creates_file_and_preserves_history(self):
        path = recon.reconciliation_path_for(self.records_file)
        first = self.build(candidate_id="cand-1")
        second = self.build(candidate_id="cand-2")

        result = recon.append_record(first, records_file=self.records_file)
        self.assertEqual(result, {"written": True, "path": str(path), "error_code": None})
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(stored, [first])

        result = recon.append_record(second, records_file=self.records_file)
        self.assertTrue(result["written"])
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(stored, [first, second])
        self.assertEqual(stored[0], first)

    def test_load_records_latest_and_latest_for_candidate(self):
        path = recon.reconciliation_path_for(self.records_file)
        first = self.build(candidate_id="cand-1")
        other = self.build(candidate_id="cand-2")
        latest = self.build(candidate_id="cand-1", publish_attempt_at="2026-11-29T00:00:00+00:00")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([first, other, latest]), encoding="utf-8")

        self.assertEqual(recon.load_records(records_file=self.records_file),
                         [first, other, latest])
        self.assertEqual(recon.latest(records_file=self.records_file), latest)
        self.assertEqual(
            recon.latest_for_candidate("cand-1", records_file=self.records_file), latest
        )
        self.assertIsNone(recon.latest_for_candidate("missing", records_file=self.records_file))

    def test_missing_records_fail_closed_to_empty(self):
        self.assertEqual(recon.load_records(records_file=self.records_file), [])
        self.assertIsNone(recon.latest(records_file=self.records_file))

    def test_corrupt_and_non_list_records_fail_closed_with_explicit_errors(self):
        path = recon.reconciliation_path_for(self.records_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        for payload, expected_code in (
            ("not json", recon.ERROR_RECORDS_INVALID_JSON),
            ('{"records": []}', recon.ERROR_RECORDS_INVALID_SHAPE),
            ("[1, 2]", recon.ERROR_RECORDS_INVALID_SHAPE),
        ):
            with self.subTest(payload=payload):
                path.write_text(payload, encoding="utf-8")
                with self.assertRaises(recon.ReconciliationRecordsError) as error:
                    recon.load_records(records_file=self.records_file)
                self.assertEqual(error.exception.error_code, expected_code)
                self.assertEqual(error.exception.path, str(path))
                with self.assertRaises(recon.ReconciliationRecordsError):
                    recon.latest(records_file=self.records_file)
                result = recon.append_record(
                    self.build(), records_file=self.records_file
                )
                self.assertEqual(result["written"], False)
                self.assertEqual(
                    result["error_code"], "RECONCILIATION_RECORDS_UNAVAILABLE"
                )
                self.assertEqual(path.read_text(encoding="utf-8"), payload)

    def test_lock_failure_fails_closed(self):
        sentinel = b'{"existing": true}'
        self.records_file.write_bytes(sentinel)
        with mock.patch.object(records_store, "DEFAULT_RECORDS_LOCK_TIMEOUT", 0.05):
            with records_store.records_lock(self.records_file):
                with self.assertRaises(recon.ReconciliationRecordsError) as error:
                    recon.load_records(records_file=self.records_file)
                result = recon.append_record(self.build(), records_file=self.records_file)
        self.assertEqual(error.exception.error_code, recon.ERROR_LOCK_UNAVAILABLE)
        self.assertEqual(result["written"], False)
        self.assertEqual(result["error_code"], "RECONCILIATION_LOCK_UNAVAILABLE")
        self.assertEqual(self.records_file.read_bytes(), sentinel)

    def test_publishing_records_file_never_modified(self):
        sentinel = b"[{\"candidate_id\": \"live\", \"status\": \"PUBLISHED\"}]"
        self.records_file.write_bytes(sentinel)
        recon.append_record(self.build(), records_file=self.records_file)
        self.assertEqual(self.records_file.read_bytes(), sentinel)


class TransactionStatusTests(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.caption_sha = _sha256_text(CAPTION)
        self.published = _published_record(
            "cand-1", ATTEMPT_AT, self.caption_sha, self.image_sha, self.fingerprint
        )
        self.completed = {"candidate_id": "cand-1", "status": "COMPLETED"}

    def status(self, **overrides):
        values = dict(
            candidate_id="cand-1",
            caption=CAPTION,
            image_path=str(self.image_path),
            records_file=self.records_file,
            publisher_records=[self.published],
            reservation=copy.deepcopy(self.completed),
        )
        values.update(overrides)
        return recon.transaction_status(**values)

    def test_all_checks_pass(self):
        result = self.status()
        self.assertEqual(result["status"], recon.TXN_RECONCILED)
        self.assertIsNone(result["reason_code"])
        self.assertEqual(result["publishing_record"], self.published)
        self.assertEqual(result["reservation"]["status"], "COMPLETED")
        self.assertEqual(len(result["checks"]), 3)
        self.assertTrue(all(check["passed"] for check in result["checks"]))
        self.assertEqual(
            [check["name"] for check in result["checks"]],
            ["published_record_match", "no_unresolved_attempt", "reservation_completed"],
        )

    def test_missing_or_mismatched_published_record(self):
        empty = self.status(publisher_records=[])
        self.assertEqual(empty["status"], recon.TXN_UNRECONCILED)
        self.assertEqual(empty["reason_code"], "PUBLISHED_RECORD_NOT_MATCHED")
        self.assertIsNone(empty["publishing_record"])

        bad_caption = dict(self.published, caption_sha256="deadbeef")
        self.assertEqual(
            self.status(publisher_records=[bad_caption])["reason_code"],
            "PUBLISHED_RECORD_NOT_MATCHED",
        )
        bad_image = dict(self.published, image_sha256="deadbeef")
        self.assertEqual(
            self.status(publisher_records=[bad_image])["reason_code"],
            "PUBLISHED_RECORD_NOT_MATCHED",
        )
        bad_fp = dict(self.published, content_fingerprint="deadbeef")
        self.assertEqual(
            self.status(publisher_records=[bad_fp])["reason_code"],
            "PUBLISHED_RECORD_NOT_MATCHED",
        )
        wrong_candidate = dict(self.published, candidate_id="someone-else")
        self.assertEqual(
            self.status(publisher_records=[wrong_candidate])["reason_code"],
            "PUBLISHED_RECORD_NOT_MATCHED",
        )

    def test_later_unresolved_attempt_blocks(self):
        later = {
            "candidate_id": "cand-1",
            "operation": recon.PUBLISH_OPERATION,
            "status": publisher.STATUS_UNCERTAIN,
            "attempt_at": "2026-11-28T10:05:00+00:00",
        }
        result = self.status(publisher_records=[self.published, later])
        self.assertEqual(result["status"], recon.TXN_UNRECONCILED)
        self.assertEqual(result["reason_code"], "LATER_UNRESOLVED_ATTEMPT")

        earlier = dict(later, attempt_at="2026-11-27T00:00:00+00:00",
                       status=publisher.STATUS_IN_PROGRESS)
        self.assertEqual(
            self.status(publisher_records=[self.published, earlier])["status"],
            recon.TXN_RECONCILED,
        )

    def test_reservation_must_be_completed_for_same_candidate(self):
        for reservation in (
            None,
            {"candidate_id": "cand-1", "status": "RESERVED"},
            {"candidate_id": "someone-else", "status": "COMPLETED"},
        ):
            result = self.status(reservation=reservation)
            self.assertEqual(result["status"], recon.TXN_UNRECONCILED)
            self.assertEqual(result["reason_code"], "RESERVATION_NOT_COMPLETED")

    def test_lazy_loading_uses_publisher_and_live_limit(self):
        with mock.patch.object(
            publisher, "load_publishing_records", return_value=[self.published]
        ) as load_records, mock.patch.object(
            live_publish_limit, "get_reservation", return_value=self.completed
        ) as get_reservation:
            result = recon.transaction_status(
                candidate_id="cand-1",
                caption=CAPTION,
                image_path=str(self.image_path),
                records_file=self.records_file,
            )
        self.assertEqual(result["status"], recon.TXN_RECONCILED)
        load_records.assert_called_once_with()
        get_reservation.assert_called_once_with(records_file=self.records_file)


class SchedulerActivationGateTests(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(
            recon.live_publish_limit, "get_reservation", return_value=None
        )
        self.get_reservation = patcher.start()
        self.addCleanup(patcher.stop)
        self.reconciliation_record = self.build(
            expected_fingerprint=self.fingerprint,
            destinations=copy.deepcopy(DESTINATIONS),
            transaction={"status": recon.TXN_RECONCILED},
        )
        self.policy = {
            "authorization": {"scheduler": True},
            "scheduler": {"enabled": True},
            "limits": {"posts_per_day": 2},
            "destinations": ["Randomly Wired", "wiredrandomly"],
        }
        self.records = [
            _published_record(
                "cand-1", ATTEMPT_AT, _sha256_text(CAPTION), self.image_sha,
                self.fingerprint,
            )
        ]
        self.scheduler_state = {
            "active_run_id": None,
            "runs": {
                "r-done": {"status": "COMPLETED", "finished_at": "2026-11-28T09:00:00+00:00"}
            },
        }

    def gate(self, **overrides):
        values = dict(
            candidate_id="cand-1",
            policy=copy.deepcopy(self.policy),
            records=copy.deepcopy(self.records),
            scheduler_state=copy.deepcopy(self.scheduler_state),
            reconciliation_record=copy.deepcopy(self.reconciliation_record),
            env=dict(ENV_LIVE),
            now=NOW,
        )
        values.update(overrides)
        return recon.scheduler_activation_gate(**values)

    def gate_map(self, result):
        return {gate["gate"]: gate for gate in result["gates"]}

    def test_all_gates_pass(self):
        result = self.gate()
        self.assertTrue(result["allowed"])
        self.assertIsNone(result["error_code"])
        self.assertEqual(
            [gate["gate"] for gate in result["gates"]],
            [
                "reconciliation_verified",
                "publish_idempotency",
                "duplicate_protection",
                "daily_limit",
                "scheduler_authorized",
                "live_publish_config",
                "scheduler_preconditions",
                "no_active_reservation",
            ],
        )
        self.assertTrue(all(g["status"] == "PASS" for g in result["gates"]))
        self.assertTrue(all(g["detail"] for g in result["gates"]))
        self.get_reservation.assert_called_once_with()

    def test_daily_limit_uses_canonical_policy_timezone_day(self):
        policy = copy.deepcopy(self.policy)
        policy["scheduler"]["timezone"] = "Asia/Dhaka"
        records = copy.deepcopy(self.records)
        records[0]["attempt_at"] = "2026-11-29T18:30:00+00:00"
        result = self.gate(
            policy=policy,
            records=records,
            now="2026-11-29T18:30:00+00:00",
        )
        detail = self.gate_map(result)["daily_limit"]["detail"]
        self.assertEqual(detail["day"], "2026-11-30")
        self.assertEqual(detail["timezone"], "Asia/Dhaka")
        self.assertEqual(detail["published_today"], 1)

    def test_malformed_published_timestamp_fails_daily_limit_closed(self):
        records = copy.deepcopy(self.records)
        records[0]["attempt_at"] = "not-a-timestamp"
        result = self.gate(records=records)
        gate = self.gate_map(result)["daily_limit"]
        self.assertEqual(gate["status"], "FAIL")
        self.assertEqual(
            gate["detail"]["invalid_published_timestamps"], 1
        )

    def test_reconciliation_verified_failure(self):
        for field, value in (
            ("final_status", recon.FINAL_PARTIAL),
            ("transaction", {"status": recon.TXN_UNRECONCILED}),
        ):
            record = copy.deepcopy(self.reconciliation_record)
            record[field] = value
            result = self.gate(reconciliation_record=record)
            self.assertFalse(result["allowed"])
            self.assertEqual(self.gate_map(result)["reconciliation_verified"]["status"], "FAIL")
            self.assertEqual(result["error_code"], "RECONCILIATION_NOT_VERIFIED")

        record = copy.deepcopy(self.reconciliation_record)
        record["destinations"][1]["status"] = recon.DESTINATION_UNKNOWN
        result = self.gate(reconciliation_record=record)
        self.assertFalse(result["allowed"])
        self.assertEqual(self.gate_map(result)["reconciliation_verified"]["status"], "FAIL")

    def test_publish_idempotency_failure(self):
        result = self.gate(records=[])
        self.assertFalse(result["allowed"])
        self.assertEqual(self.gate_map(result)["publish_idempotency"]["status"], "FAIL")
        self.assertEqual(result["error_code"], "PUBLISH_IDEMPOTENCY_FAILED")

        later = {
            "candidate_id": "cand-1",
            "operation": recon.PUBLISH_OPERATION,
            "status": publisher.STATUS_IN_PROGRESS,
            "attempt_at": "2026-11-28T11:00:00+00:00",
        }
        result = self.gate(records=self.records + [later])
        self.assertFalse(result["allowed"])
        self.assertEqual(self.gate_map(result)["publish_idempotency"]["status"], "FAIL")

    def test_duplicate_protection_failure(self):
        duplicate = _published_record(
            "cand-2", ATTEMPT_AT, "other-sha", "other-image", self.fingerprint
        )
        result = self.gate(records=self.records + [duplicate])
        self.assertFalse(result["allowed"])
        self.assertEqual(self.gate_map(result)["duplicate_protection"]["status"], "FAIL")
        self.assertEqual(result["error_code"], "DUPLICATE_PUBLISHED_CONTENT")

    def test_daily_limit_failure(self):
        second = _published_record(
            "cand-3", "2026-11-28T11:00:00+00:00", "sha-a", "img-a", "fp-a"
        )
        policy = copy.deepcopy(self.policy)
        policy["limits"]["posts_per_day"] = 1
        result = self.gate(policy=policy, records=self.records + [second])
        self.assertFalse(result["allowed"])
        self.assertEqual(self.gate_map(result)["daily_limit"]["status"], "FAIL")
        self.assertEqual(result["error_code"], "DAILY_LIMIT_REACHED")

    def test_scheduler_authorized_failure(self):
        for mutate in (
            lambda p: p["authorization"].update({"scheduler": False}),
            lambda p: p["scheduler"].update({"enabled": False}),
            lambda p: p.update({"destinations": ["Randomly Wired"]}),
        ):
            policy = copy.deepcopy(self.policy)
            mutate(policy)
            result = self.gate(policy=policy)
            self.assertFalse(result["allowed"])
            self.assertEqual(self.gate_map(result)["scheduler_authorized"]["status"], "FAIL")
            self.assertEqual(result["error_code"], "SCHEDULER_NOT_AUTHORIZED")

    def test_live_publish_config_failure(self):
        for env in (
            {
                "PUBLISHING_ENABLED": "0",
                "PUBLISHING_DRY_RUN": "1",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            },
            {
                "PUBLISHING_ENABLED": "1",
                "PUBLISHING_DRY_RUN": "1",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            },
            {
                "PUBLISHING_ENABLED": "maybe",
                "PUBLISHING_DRY_RUN": "0",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            },
        ):
            result = self.gate(env=env)
            self.assertFalse(result["allowed"])
            self.assertEqual(self.gate_map(result)["live_publish_config"]["status"], "FAIL")
            self.assertEqual(result["error_code"], "LIVE_PUBLISH_CONFIG_DISABLED")

    def test_live_publish_config_uses_environment_when_unset(self):
        with mock.patch.dict("os.environ", ENV_LIVE, clear=True):
            result = self.gate(env=None)
        self.assertEqual(self.gate_map(result)["live_publish_config"]["status"], "PASS")

    def test_live_publish_config_detail_never_serializes_environment(self):
        sentinel = "credential-sentinel-value"
        env = dict(ENV_LIVE)
        env["GEMINI_API_KEY"] = sentinel
        result = self.gate(env=env)
        serialized = json.dumps(result, sort_keys=True, default=str)
        self.assertNotIn(sentinel, serialized)
        self.assertNotIn("GEMINI_API_KEY", serialized)
        detail = self.gate_map(result)["live_publish_config"]["detail"]
        self.assertEqual(
            set(detail),
            {"enabled", "dry_run", "live_authorized", "config_error"},
        )

    def test_unreadable_reservation_state_fails_closed(self):
        self.get_reservation.side_effect = ValueError("corrupt reservation")
        result = self.gate()
        self.assertFalse(result["allowed"])
        gate = self.gate_map(result)["no_active_reservation"]
        self.assertEqual(gate["status"], "FAIL")
        self.assertFalse(gate["detail"]["reservation_state_available"])
        self.assertEqual(
            result["error_code"], recon.ERROR_RESERVATION_STATE_UNAVAILABLE
        )

    def test_reconciliation_read_failure_is_explicit_and_blocks(self):
        error = recon.ReconciliationRecordsError(
            self.root / "publish_reconciliation_records.json",
            error_code=recon.ERROR_RECORDS_INVALID_JSON,
            reason="INVALID_JSON",
        )
        with mock.patch.object(
            recon, "latest_for_candidate", side_effect=error
        ):
            result = recon.scheduler_activation_gate(
                candidate_id="cand-1",
                policy=copy.deepcopy(self.policy),
                records=copy.deepcopy(self.records),
                scheduler_state=copy.deepcopy(self.scheduler_state),
                env=dict(ENV_LIVE),
                now=NOW,
            )
        self.assertFalse(result["allowed"])
        self.assertEqual(result["error_code"], recon.ERROR_RECORDS_INVALID_JSON)
        gate = self.gate_map(result)["reconciliation_records_readable"]
        self.assertEqual(gate["status"], "FAIL")
        self.assertEqual(gate["detail"]["error_code"], recon.ERROR_RECORDS_INVALID_JSON)

    def test_missing_scheduler_state_is_unavailable_not_active_or_uncertain(self):
        result = self.gate(
            scheduler_state={
                "schema_version": 1,
                "initialized": False,
                "runs": {},
                "active_run_id": None,
            }
        )
        self.assertFalse(result["allowed"])
        gate = self.gate_map(result)["scheduler_preconditions"]
        self.assertEqual(gate["status"], "FAIL")
        self.assertFalse(gate["detail"]["state_available"])
        self.assertIsNone(gate["detail"]["active_run_id"])
        self.assertFalse(gate["detail"]["uncertain_runs"])
        self.assertEqual(
            result["error_code"], recon.ERROR_SCHEDULER_STATE_UNAVAILABLE
        )

    def test_uncertain_scheduler_run_blocks_activation(self):
        state = copy.deepcopy(self.scheduler_state)
        state["runs"]["r-uncertain"] = {
            "status": "UNCERTAIN",
            "finished_at": None,
            "uncertain": True,
        }
        result = self.gate(scheduler_state=state)
        self.assertFalse(result["allowed"])
        gate = self.gate_map(result)["scheduler_preconditions"]
        self.assertEqual(gate["status"], "FAIL")
        self.assertTrue(gate["detail"]["uncertain_runs"])

    def test_scheduler_preconditions_failure(self):
        state = copy.deepcopy(self.scheduler_state)
        state["active_run_id"] = "r1"
        result = self.gate(scheduler_state=state)
        self.assertFalse(result["allowed"])
        self.assertEqual(self.gate_map(result)["scheduler_preconditions"]["status"], "FAIL")
        self.assertEqual(result["error_code"], "SCHEDULER_PRECONDITIONS_FAILED")

        state = copy.deepcopy(self.scheduler_state)
        state["runs"]["r1"] = {"status": "CLAIMED", "finished_at": None}
        result = self.gate(scheduler_state=state)
        self.assertFalse(result["allowed"])
        self.assertEqual(self.gate_map(result)["scheduler_preconditions"]["status"], "FAIL")

    def test_no_active_reservation_failure(self):
        result = self.gate(reservation={"candidate_id": "cand-1", "status": "RESERVED"})
        self.assertFalse(result["allowed"])
        self.assertEqual(self.gate_map(result)["no_active_reservation"]["status"], "FAIL")
        self.assertEqual(self.gate_map(result)["no_active_reservation"]["gate"],
                         "no_active_reservation")
        self.assertEqual(result["error_code"], "ACTIVE_RESERVATION_PRESENT")

        self.get_reservation.return_value = {"candidate_id": "cand-1", "status": "COMPLETED"}
        result = self.gate()
        self.assertFalse(result["allowed"])
        self.assertEqual(self.gate_map(result)["no_active_reservation"]["status"], "FAIL")

    def test_first_failed_gate_determines_error_code(self):
        record = copy.deepcopy(self.reconciliation_record)
        record["final_status"] = recon.FINAL_UNVERIFIED
        result = self.gate(reconciliation_record=record, records=[], env={})
        failed = [g["gate"] for g in result["gates"] if g["status"] == "FAIL"]
        self.assertEqual(failed[0], "reconciliation_verified")
        self.assertEqual(result["error_code"], "RECONCILIATION_NOT_VERIFIED")
        self.assertEqual(len(failed), 3)


class SourceSafetyTests(unittest.TestCase):
    def test_no_live_publishing_actions_in_module_source(self):
        source = Path(recon.__file__).read_text(encoding="utf-8")
        for forbidden in (
            "reconcile_reservation(",
            "reserve_live_publish(",
            "tap(",
            "publish_candidate(",
            "launch_",
        ):
            self.assertNotIn(forbidden, source, forbidden)

    def test_dry_run_guard_is_called_for_live_config(self):
        source = Path(recon.__file__).read_text(encoding="utf-8")
        self.assertIn("read_publish_config", source)
        self.assertIn("records_lock", source)
        self.assertIn("atomic_durable_write_json", source)


if __name__ == "__main__":
    unittest.main()
