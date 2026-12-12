"""TDD coverage for the audited three-successful-publication daily cap."""

import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import production_orchestrator
from publishing import live_publish_limit as limit
from publishing import mbs_identity
from publishing import meta_business_suite_publisher as publisher
from publishing import publish_reconciliation as reconciliation

CANDIDATE = "cand_cap_test_0001"
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
CAPTION_SHA = hashlib.sha256(b"cap test caption").hexdigest()
IMAGE_SHA = hashlib.sha256(b"cap test image").hexdigest()
CONTENT_FINGERPRINT = hashlib.sha256(b"cap test content").hexdigest()
EXPECTED_FINGERPRINT = mbs_identity._fingerprint(mbs_identity.EXPECTED_IDENTITY)


def _write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


class DailyUsageAccountingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "orchestrator_state.json"
        self.state = production_orchestrator.OrchestratorState(self.path)

    def test_three_reservations_succeed_and_fourth_is_blocked(self):
        for _ in range(3):
            self.assertTrue(self.state.reserve_daily_usage("posts", 3, "2026-11-29"))
        self.assertFalse(self.state.reserve_daily_usage("posts", 3, "2026-11-29"))
        self.assertEqual(self.state.daily_usage("2026-11-29")["posts"], 3)

    def test_failed_attempt_slot_is_refunded(self):
        for _ in range(3):
            self.assertTrue(self.state.reserve_daily_usage("posts", 3, "2026-11-29"))
        self.assertTrue(self.state.refund_daily_usage("posts", "2026-11-29"))
        self.assertEqual(self.state.daily_usage("2026-11-29")["posts"], 2)
        self.assertTrue(self.state.reserve_daily_usage("posts", 3, "2026-11-29"))
        self.assertEqual(self.state.daily_usage("2026-11-29")["posts"], 3)
        self.assertFalse(self.state.refund_daily_usage("posts", "2026-11-30"))
        self.assertEqual(self.state.daily_usage("2026-11-30"), {})


class ReleaseGateDailyCapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.records_file = root / "publishing_records.json"
        self.reconciliation_file = root / "publish_reconciliation_records.json"
        self.reservation_file = root / "live_publish_reservation.json"
        self.policy = {
            "destinations": ["Randomly Wired", "wiredrandomly"],
            "limits": {"posts_per_day": 3},
        }

    def _published(self, candidate_id, fingerprint, attempt_at):
        return {
            "candidate_id": candidate_id,
            "operation": "auto_publish",
            "platforms": ["Facebook Page", "Instagram Business"],
            "attempt_at": attempt_at,
            "status": "PUBLISHED",
            "caption_sha256": CAPTION_SHA,
            "image_sha256": IMAGE_SHA,
            "content_fingerprint": fingerprint,
            "notes": [],
        }

    def _seed(self, other_published_count):
        records = [self._published(
            CANDIDATE, CONTENT_FINGERPRINT, "2026-11-29T10:00:00+00:00"
        )]
        for index in range(other_published_count):
            records.append(self._published(
                f"cand_other_{index}", hashlib.sha256(f"other-{index}".encode()).hexdigest(),
                f"2026-11-29T10:{index + 1:02d}:00+00:00",
            ))
        _write_json(self.records_file, records)
        _write_json(self.reconciliation_file, [{
            "schema_version": 1,
            "reconciliation_id": "recon_cap_test_0001",
            "candidate_id": CANDIDATE,
            "operation": "auto_publish",
            "publish_attempt_at": "2026-11-29T10:00:00+00:00",
            "reconciled_at": "2026-11-29T10:05:00+00:00",
            "publish_outcome": "PUBLISHED",
            "caption_sha256": CAPTION_SHA,
            "image_sha256": IMAGE_SHA,
            "content_fingerprint": CONTENT_FINGERPRINT,
            "expected_fingerprint": EXPECTED_FINGERPRINT,
            "destinations": [
                {"platform": "Facebook Page", "expected_identity": "Randomly Wired",
                 "status": "VERIFIED"},
                {"platform": "Instagram Business", "expected_identity": "wiredrandomly",
                 "status": "VERIFIED"},
            ],
            "transaction": {"status": "RECONCILED", "reason_code": None,
                            "contradiction": False},
            "final_status": "RECONCILED",
            "notes": [],
        }])
        _write_json(self.reservation_file, {
            "candidate_id": CANDIDATE,
            "status": "COMPLETED",
            "reserved_at": "2026-11-29T09:00:00+00:00",
            "outcome_at": "2026-11-29T10:00:00+00:00",
            "notes": ["reconciled"],
        })

    def _release(self):
        with mock.patch.object(
            publisher, "PUBLISHING_RECORDS_FILE", self.records_file
        ):
            return limit.release_reconciled_reservation(
                CANDIDATE, records_file=self.records_file,
                policy=self.policy, now=NOW,
            )

    def test_third_successful_publication_can_release_its_reservation(self):
        self._seed(other_published_count=2)
        result = self._release()
        self.assertTrue(result["released"], result)
        self.assertIsNone(result["error_code"], result)

    def test_fourth_successful_publication_is_blocked(self):
        self._seed(other_published_count=3)
        result = self._release()
        self.assertFalse(result["released"], result)
        self.assertEqual(result["error_code"], "DAILY_LIMIT_REACHED", result)

    def test_cap_uses_policy_timezone_at_utc_midnight_boundary(self):
        self.policy["scheduler"] = {"timezone": "Asia/Dhaka"}
        self._seed(other_published_count=3)
        records = json.loads(self.records_file.read_text(encoding="utf-8"))
        for record in records:
            record["attempt_at"] = "2026-11-29T18:30:00+00:00"
        _write_json(self.records_file, records)
        result = limit.release_reconciled_reservation(
            CANDIDATE,
            records_file=self.records_file,
            policy=self.policy,
            now="2026-11-29T18:30:00+00:00",
        )
        self.assertFalse(result["released"])
        self.assertEqual(result["error_code"], "DAILY_LIMIT_REACHED")
        daily = next(
            check for check in result["checks"]
            if check.get("name") == "daily_limit"
        )
        self.assertEqual(daily["detail"]["day"], "2026-11-30")
        self.assertEqual(daily["detail"]["published_today"], 4)

    def test_activation_gate_blocks_when_three_are_published(self):
        self._seed(other_published_count=2)
        gate = reconciliation.scheduler_activation_gate(
            candidate_id=CANDIDATE,
            policy={
                "limits": {"posts_per_day": 3},
                "destinations": ["Randomly Wired", "wiredrandomly"],
                "authorization": {"scheduler": True},
                "scheduler": {"enabled": True},
            },
            records=json.loads(self.records_file.read_text(encoding="utf-8")),
            scheduler_state={"runs": {}, "active_run_id": None},
            reconciliation_record=json.loads(
                self.reconciliation_file.read_text(encoding="utf-8")
            )[0],
            env={},
            now=NOW,
        )
        self.assertFalse(gate["allowed"])
        self.assertEqual(gate["error_code"], "DAILY_LIMIT_REACHED")


if __name__ == "__main__":
    unittest.main()
