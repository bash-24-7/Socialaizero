"""Global one-post live publishing limit (G1).

A durable, fail-closed reservation must allow exactly one candidate to
cross the live publishing boundary for a future explicitly authorized
live-test run. Concurrent invocations cannot bypass it; the reservation
is durable before any Android publishing interaction; failures and
uncertain outcomes never silently release it; dry runs never consume it.

All tests are hermetic (temp directories) and mock every Android/HTTP
boundary. No live publishing occurs.
"""

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import candidate_store
import publishing.live_publish_limit as limit
import publishing.meta_business_suite_publisher as publisher
import publishing.records_store as records_store
from publishing import mbs_identity
from publishing import publication_capability as capability_mod

PROJECT_ROOT = Path(__file__).resolve().parent.parent

CHILD_RESERVE = """
import sys
from pathlib import Path
import publishing.live_publish_limit as limit
records = Path(sys.argv[1])
result = limit.reserve_live_publish(sys.argv[2], records_file=records,
                                    lock_timeout=float(sys.argv[3]))
print("RESERVED" if result["reserved"] else "BLOCKED:" + result["error_code"])
"""

CHILD_RESERVE_THEN_DIE = """
import os, signal, sys
from pathlib import Path
import publishing.live_publish_limit as limit
records = Path(sys.argv[1])
result = limit.reserve_live_publish(sys.argv[2], records_file=records)
assert result["reserved"], result
print("RESERVED", flush=True)
os.kill(os.getpid(), signal.SIGKILL)
"""

CHILD_HOLD_LOCK = """
import fcntl, sys, time
from pathlib import Path
import publishing.live_publish_limit as limit
lock_path = limit.lock_path_for(Path(sys.argv[1]))
lock_path.parent.mkdir(parents=True, exist_ok=True)
handle = open(lock_path, "a+")
fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
print("HELD", flush=True)
time.sleep(float(sys.argv[2]))
"""


def _run_child(code, *args, timeout=60):
    return subprocess.run(
        [sys.executable, "-c", code, *map(str, args)],
        capture_output=True, text=True, timeout=timeout, cwd=PROJECT_ROOT,
    )


class LiveLimitTests(unittest.TestCase):
    def test_first_reservation_succeeds_and_is_durable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            result = limit.reserve_live_publish("cand_a", records_file=records)
            self.assertTrue(result["reserved"])
            path = limit.reservation_path_for(records)
            self.assertTrue(path.is_file())
            state = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(state["candidate_id"], "cand_a")
            self.assertEqual(state["status"], limit.STATUS_RESERVED)

    def test_second_candidate_blocked_sequentially(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            first = limit.reserve_live_publish("cand_a", records_file=records)
            second = limit.reserve_live_publish("cand_b", records_file=records)
            self.assertTrue(first["reserved"])
            self.assertFalse(second["reserved"])
            self.assertEqual(
                second["error_code"], limit.ERROR_ALREADY_RESERVED
            )
            state = json.loads(
                limit.reservation_path_for(records).read_text(encoding="utf-8")
            )
            self.assertEqual(state["candidate_id"], "cand_a")

    def test_same_candidate_cannot_reserve_twice(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            limit.reserve_live_publish("cand_a", records_file=records)
            again = limit.reserve_live_publish("cand_a", records_file=records)
            self.assertFalse(again["reserved"])

    def test_concurrent_processes_exactly_one_reservation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            children = [
                subprocess.Popen(
                    [sys.executable, "-c", CHILD_RESERVE,
                     str(records), f"cand_{i}", "10"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, cwd=PROJECT_ROOT,
                )
                for i in range(6)
            ]
            outputs = [child.communicate(timeout=60)[0].strip()
                       for child in children]
            reserved = [out for out in outputs if out == "RESERVED"]
            self.assertEqual(len(reserved), 1, f"outputs: {outputs}")
            state = json.loads(
                limit.reservation_path_for(records).read_text(encoding="utf-8")
            )
            self.assertIn(state["candidate_id"],
                          [f"cand_{i}" for i in range(6)])

    def test_interrupted_holder_reservation_survives(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            child = subprocess.Popen(
                [sys.executable, "-c", CHILD_RESERVE_THEN_DIE,
                 str(records), "cand_crash"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, cwd=PROJECT_ROOT,
            )
            self.assertEqual(child.stdout.readline().strip(), "RESERVED")
            child.wait(timeout=30)
            self.assertNotEqual(child.returncode, 0)  # SIGKILL
            after = limit.reserve_live_publish("cand_next", records_file=records)
            self.assertFalse(after["reserved"])
            self.assertEqual(after["error_code"], limit.ERROR_ALREADY_RESERVED)

    def test_corrupt_state_fails_closed_and_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            path = limit.reservation_path_for(records)
            path.parent.mkdir(parents=True, exist_ok=True)
            corrupt = "{not json"
            path.write_text(corrupt, encoding="utf-8")
            result = limit.reserve_live_publish("cand_a", records_file=records)
            self.assertFalse(result["reserved"])
            self.assertEqual(
                result["error_code"], limit.ERROR_STATE_UNAVAILABLE
            )
            self.assertEqual(path.read_text(encoding="utf-8"), corrupt)

    def test_missing_state_allows_first_reservation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            self.assertFalse(limit.reservation_path_for(records).exists())
            result = limit.reserve_live_publish("cand_a", records_file=records)
            self.assertTrue(result["reserved"])

    def test_completed_outcome_still_blocks_next_run(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            limit.reserve_live_publish("cand_a", records_file=records)
            marked = limit.mark_outcome(
                "cand_a", limit.STATUS_COMPLETED, records_file=records
            )
            self.assertTrue(marked)
            blocked = limit.reserve_live_publish("cand_b", records_file=records)
            self.assertFalse(blocked["reserved"])

    def test_failed_outcome_does_not_release_reservation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            limit.reserve_live_publish("cand_a", records_file=records)
            limit.mark_outcome(
                "cand_a", limit.STATUS_FAILED_UNRESOLVED, records_file=records
            )
            blocked = limit.reserve_live_publish("cand_b", records_file=records)
            self.assertFalse(blocked["reserved"])
            state = limit.get_reservation(records_file=records)
            self.assertEqual(state["status"], limit.STATUS_FAILED_UNRESOLVED)

    def test_uncertain_outcome_blocks(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            limit.reserve_live_publish("cand_a", records_file=records)
            limit.mark_outcome(
                "cand_a", limit.STATUS_UNCERTAIN, records_file=records
            )
            blocked = limit.reserve_live_publish("cand_b", records_file=records)
            self.assertFalse(blocked["reserved"])

    def test_lock_acquisition_bounded_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            holder = subprocess.Popen(
                [sys.executable, "-c", CHILD_HOLD_LOCK, str(records), "8"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, cwd=PROJECT_ROOT,
            )
            try:
                self.assertEqual(holder.stdout.readline().strip(), "HELD")
                started = time.monotonic()
                result = _run_child(
                    CHILD_RESERVE, records, "cand_blocked", "1"
                )
                self.assertLess(time.monotonic() - started, 6)
                self.assertEqual(result.returncode, 0)
                self.assertTrue(
                    result.stdout.strip().startswith("BLOCKED:")
                )
                self.assertFalse(
                    limit.reservation_path_for(records).exists()
                )
            finally:
                holder.terminate()
                holder.wait(timeout=10)

    def test_reconciliation_requires_explicit_confirmation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            limit.reserve_live_publish("cand_a", records_file=records)
            denied = limit.reconcile_reservation(
                "cand_a", records_file=records, confirm=False
            )
            self.assertFalse(denied["reconciled"])
            self.assertFalse(
                limit.reserve_live_publish("cand_b", records_file=records)[
                    "reserved"
                ]
            )
            wrong = limit.reconcile_reservation(
                "cand_other", records_file=records, confirm=True
            )
            self.assertFalse(wrong["reconciled"])
            approved = limit.reconcile_reservation(
                "cand_a", records_file=records, confirm=True
            )
            self.assertTrue(approved["reconciled"])
            # History preserved, slot free for a newly authorized run.
            history = limit.reservation_history_path_for(records)
            self.assertTrue(history.is_file())
            again = limit.reserve_live_publish("cand_b", records_file=records)
            self.assertTrue(again["reserved"])

    def test_mark_outcome_wrong_candidate_fails(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            limit.reserve_live_publish("cand_a", records_file=records)
            self.assertFalse(
                limit.mark_outcome(
                    "cand_b", limit.STATUS_COMPLETED, records_file=records
                )
            )
            state = limit.get_reservation(records_file=records)
            self.assertEqual(state["status"], limit.STATUS_RESERVED)


class DurabilityTests(unittest.TestCase):
    def test_write_state_fsyncs_parent_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "state.json"
            with mock.patch.object(
                records_store.os, "fsync"
            ) as fsync, mock.patch.object(
                records_store.os, "open", wraps=os.open
            ) as os_open:
                limit._write_state(path, {"candidate_id": "cand_1"})
            self.assertEqual(fsync.call_count, 2)
            self.assertEqual(os_open.call_count, 2)
            directory_call = os_open.call_args_list[1]
            self.assertEqual(directory_call.args[0], Path(temp_dir))
            self.assertTrue(
                directory_call.args[1] & records_store.os.O_DIRECTORY
            )

    def test_reconcile_retry_does_not_duplicate_history(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "records.json"
            records.write_text("[]", encoding="utf-8")
            self.assertTrue(
                limit.reserve_live_publish(
                    "cand_dup", records_file=records
                )["reserved"]
            )

            def fail_unlink(self):
                raise OSError("storage busy")

            with mock.patch.object(Path, "unlink", fail_unlink):
                first = limit.reconcile_reservation(
                    "cand_dup", records_file=records, confirm=True
                )
            self.assertFalse(first["reconciled"])
            second = limit.reconcile_reservation(
                "cand_dup", records_file=records, confirm=True
            )
            self.assertTrue(second["reconciled"])
            history = json.loads(
                limit.reservation_history_path_for(records).read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(
                sum(
                    1 for entry in history
                    if entry.get("candidate_id") == "cand_dup"
                ),
                1,
            )


class PublisherBoundaryIntegrationTests(unittest.TestCase):
    """The limit must sit on the real publishing boundary, not beside it."""

    def _eligible_candidate(self, temp_dir, candidate_id="cand_live"):
        content_dir = Path(temp_dir) / "output" / "content" / candidate_id
        content_dir.mkdir(parents=True, exist_ok=True)
        (content_dir / "full_content.txt").write_text(
            "FACEBOOK CAPTION:\nA verified caption.\n", encoding="utf-8"
        )
        from PIL import Image
        Image.new("RGB", (2, 2), "white").save(content_dir / "image.png")
        candidate = {
            "candidate_id": candidate_id,
            "author": "@alice",
            "text": "A verified AI research post.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
            "research_status": "COMPLETED",
            "content_generation_status": "COMPLETED",
            "content_approval": {
                "approved": True, "status": "APPROVED",
                "mode": "AI_REVIEW_ONLY", "reasons": [], "notes": [],
            },
            "generated_content_path": str(content_dir / "full_content.txt"),
            "generated_image_path": str(content_dir / "image.png"),
            "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
            "stitch_status": "STITCH_VERIFIED",
            "capture_evidence": {
                "status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "stitch_status": "STITCH_VERIFIED",
                "review_reasons": [],
            },
        }
        candidate["candidate_claim_sha256"] = (
            candidate_store.candidate_claim_sha256(candidate)
        )
        report_path = (
            Path(temp_dir) / "output" / "research" / f"{candidate_id}.json"
        )
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_bytes = json.dumps({
            "candidate_id": candidate_id,
            "candidate_claim_sha256": candidate["candidate_claim_sha256"],
            "status": "completed",
            "sources": [],
        }, sort_keys=True).encode("utf-8")
        report_path.write_bytes(report_bytes)
        report_digest = hashlib.sha256(report_bytes).hexdigest()
        candidate.update({
            "research_candidate_id": candidate_id,
            "research_report": str(report_path),
            "research_report_sha256": report_digest,
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
            "evidence_verification": {
                "verdict": "VERIFIED_FOR_CONTENT",
                "candidate_claim_sha256": candidate["candidate_claim_sha256"],
                "research_report_sha256": report_digest,
            },
        })
        return candidate

    def _canonical_attachment_identity(self, candidate):
        path = Path(candidate["generated_image_path"])
        from PIL import Image
        with Image.open(path) as image:
            dimensions = tuple(int(value) for value in image.size)
        declared_identity = {
            "filename": path.name,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "dimensions": dimensions,
            "export_path": str(path),
        }
        identity = publisher.attachment.canonicalize_attachment_identity(
            declared_identity
        )
        self.assertIsNotNone(identity)
        return identity

    def _issue_test_capability(
        self, candidate, *, state_path, policy_fingerprint, logical_day,
        candidate_store_sha256,
    ):
        attachment_identity = self._canonical_attachment_identity(candidate)
        expected_mbs_fingerprint = mbs_identity.expected_fingerprint()
        binding = publisher.build_publication_binding(
            candidate,
            candidate_store_sha256,
            caption="A verified caption.",
        )
        issued = capability_mod.issue_capability(
            candidate_id=candidate["candidate_id"],
            candidate_claim_sha256=binding["candidate_claim_sha256"],
            candidate_store_sha256=binding["candidate_store_sha256"],
            caption_sha256=binding["caption_sha256"],
            content_sha256=binding["content_sha256"],
            evidence_research_sha256=binding[
                "evidence_research_sha256"
            ],
            authorized_destinations=binding["authorized_destinations"],
            policy_fingerprint=policy_fingerprint,
            logical_day=logical_day,
            attachment_identity=attachment_identity,
            expected_mbs_fingerprint=expected_mbs_fingerprint,
            state_path=state_path,
            now=None,
        )
        return issued, attachment_identity, expected_mbs_fingerprint

    def test_flow_reserves_before_android_and_blocks_second_candidate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            capability_state = (
                Path(temp_dir) / "publication_capabilities.json"
            )
            candidate_a = self._eligible_candidate(temp_dir, "cand_a")
            candidate_b = self._eligible_candidate(temp_dir, "cand_b")
            store_a = hashlib.sha256(b"cand_a").hexdigest()
            store_b = hashlib.sha256(b"cand_b").hexdigest()
            policy_fingerprint, logical_day = (
                publisher._current_capability_policy_binding()
            )
            issued_a, attachment_a, expected_mbs = (
                self._issue_test_capability(
                    candidate_a,
                    state_path=capability_state,
                    policy_fingerprint=policy_fingerprint,
                    logical_day=logical_day,
                    candidate_store_sha256=store_a,
                )
            )
            issued_b, attachment_b, expected_mbs_b = (
                self._issue_test_capability(
                    candidate_b,
                    state_path=capability_state,
                    policy_fingerprint=policy_fingerprint,
                    logical_day=logical_day,
                    candidate_store_sha256=store_b,
                )
            )
            self.assertEqual(expected_mbs, expected_mbs_b)
            self.assertEqual(
                stat.S_IMODE(capability_state.stat().st_mode), 0o600
            )
            with mock.patch.object(publisher, "PUBLISHING_RECORDS_FILE", records), \
                 mock.patch.object(publisher.caption_mod, "BASE_DIR", Path(temp_dir)), \
                 mock.patch.object(
                     publisher.caption_mod, "CONTENT_OUTPUT_DIR",
                     Path(temp_dir) / "output" / "content",
                 ), \
                 mock.patch.object(publisher.attachment, "BASE_DIR", Path(temp_dir)), \
                 mock.patch.object(
                     publisher.attachment, "CONTENT_OUTPUT_DIR",
                     Path(temp_dir) / "output" / "content",
                 ), \
                 mock.patch.object(
                     publisher.caption_mod, "load_candidate_snapshot_by_id",
                     side_effect=lambda cid: (
                         {"cand_a": candidate_a,
                          "cand_b": candidate_b}.get(cid),
                         {"cand_a": store_a,
                          "cand_b": store_b}.get(cid),
                     ),
                 ), \
                 mock.patch.object(
                     publisher, "launch_meta_business_suite"
                 ) as launch, \
                 mock.patch.dict(
                     os.environ,
                     {
                         "PUBLISHING_ENABLED": "1",
                         "PUBLISHING_DRY_RUN": "0",
                         "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
                         "MBS_USE_AUTOX_ATTACHMENT": "0",
                     },
                 ), \
                 mock.patch.object(
                     publisher, "_wait_for_composer", return_value=None
                 ), \
                 mock.patch.object(
                     publisher, "check_eligibility",
                     side_effect=lambda record, require_verification=None: {
                         "eligible": True, "error_code": None,
                         "candidate_id": record.get("candidate_id"),
                         "caption": "A verified caption.",
                         "caption_source": "facebook",
                         "image_path": record.get("generated_image_path"),
                     },
                 ):
                first = publisher.publish_candidate(
                    "cand_a",
                    attachment_identity=attachment_a,
                    publication_capability=issued_a["capability"],
                    publication_capability_state_path=capability_state,
                    publication_policy_fingerprint=policy_fingerprint,
                    publication_logical_day=logical_day,
                    expected_candidate_store_sha256=store_a,
                )
                second = publisher.publish_candidate(
                    "cand_b",
                    attachment_identity=attachment_b,
                    publication_capability=issued_b["capability"],
                    publication_capability_state_path=capability_state,
                    publication_policy_fingerprint=policy_fingerprint,
                    publication_logical_day=logical_day,
                    expected_candidate_store_sha256=store_b,
                )

            # First attempt crossed the boundary (launch called) and failed
            # closed at APP_NOT_READY; its reservation must persist.
            self.assertEqual(launch.call_count, 1, first)
            self.assertEqual(first["error_code"], "APP_NOT_READY")
            self.assertFalse(second["success"])
            self.assertEqual(
                second["error_code"], limit.ERROR_ALREADY_RESERVED
            )
            state = limit.get_reservation(records_file=records)
            self.assertEqual(state["candidate_id"], "cand_a")

            # The publisher consumed real, one-shot capabilities rather than
            # bypassing the production capability gate.
            for issued in (issued_a, issued_b):
                capability_status = capability_mod.capability_state_status(
                    issued["capability"], state_path=capability_state
                )
                self.assertEqual(
                    capability_status["status"],
                    capability_mod.STATUS_CONSUMED,
                )

            capability_records = json.loads(
                capability_state.read_text(encoding="utf-8")
            )["capabilities"].values()
            bindings = {
                record["binding"]["candidate_id"]: record["binding"]
                for record in capability_records
            }
            for candidate_id, identity in (
                ("cand_a", attachment_a),
                ("cand_b", attachment_b),
            ):
                binding = bindings[candidate_id]
                self.assertEqual(binding["candidate_id"], candidate_id)
                self.assertEqual(
                    binding["policy_fingerprint"], policy_fingerprint
                )
                self.assertEqual(binding["logical_day"], logical_day)
                self.assertEqual(
                    binding["attachment_identity"]["filename"],
                    identity["filename"],
                )
                self.assertEqual(
                    binding["attachment_identity"]["sha256"],
                    identity["sha256"],
                )
                self.assertEqual(
                    binding["attachment_identity"]["dimensions"],
                    list(identity["dimensions"]),
                )
                self.assertEqual(
                    binding["attachment_identity"]["export_path"],
                    str(Path(identity["export_path"]).resolve()),
                )
                self.assertEqual(
                    binding["expected_mbs_fingerprint"], expected_mbs
                )

    def test_dry_run_publish_manager_does_not_consume_reservation(self):
        from publishing import publish_manager
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            candidate = self._eligible_candidate(temp_dir)
            with mock.patch.object(publisher, "PUBLISHING_RECORDS_FILE", records), \
                 mock.patch.object(
                     publish_manager, "is_publishing_enabled", return_value=True
                 ), \
                 mock.patch.object(
                     publish_manager, "_atomic_save_candidate"
                 ), \
                 mock.patch.object(
                     publish_manager.content_writer, "read_content_manifest",
                     return_value=None,
                 ):
                result = publish_manager.publish_candidate(
                    candidate, dry_run=True
                )
            self.assertEqual(result["facebook"]["status"], "DRY_RUN")
            self.assertFalse(limit.reservation_path_for(records).exists())

    def test_ineligible_candidate_does_not_consume_reservation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            with mock.patch.object(publisher, "PUBLISHING_RECORDS_FILE", records), \
                 mock.patch.object(
                     publisher.caption_mod, "load_candidate_by_id",
                     return_value={"candidate_id": "cand_x",
                                   "ai_review_status": "REJECTED"},
                 ):
                result = publisher.publish_candidate("cand_x")
            self.assertFalse(result["success"])
            self.assertFalse(limit.reservation_path_for(records).exists())


class SharedRecordsStoreIntegrationTests(unittest.TestCase):
    """The reservation writer delegates durability to the shared layer."""

    def test_write_state_delegates_to_atomic_durable_write_json(self):
        from publishing import records_store

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "state.json"
            state = {"candidate_id": "cand_x"}
            with mock.patch.object(
                records_store, "atomic_durable_write_json"
            ) as writer:
                limit._write_state(path, state)
            writer.assert_called_once_with(path, state)

    def test_corrupt_reservation_variants_fail_closed_and_are_preserved(self):
        variants = [
            "[]",
            "{}",
            '{"candidate_id": ""}',
            '{"candidate_id": 123}',
            "null",
        ]
        for payload in variants:
            with self.subTest(payload=payload):
                with tempfile.TemporaryDirectory() as temp_dir:
                    records = Path(temp_dir) / "publishing_records.json"
                    path = limit.reservation_path_for(records)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(payload, encoding="utf-8")
                    result = limit.reserve_live_publish(
                        "cand_a", records_file=records
                    )
                    self.assertFalse(result["reserved"])
                    self.assertEqual(
                        result["error_code"], limit.ERROR_STATE_UNAVAILABLE
                    )
                    self.assertEqual(path.read_text(encoding="utf-8"), payload)

    def test_stale_temp_after_interrupted_write_is_ignored(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            records = Path(temp_dir) / "publishing_records.json"
            path = limit.reservation_path_for(records)
            path.parent.mkdir(parents=True, exist_ok=True)
            stale = path.with_suffix(".json.tmp")
            stale.write_text('{"candidate_id": "half-written"', encoding="utf-8")
            result = limit.reserve_live_publish(
                "cand_a", records_file=records
            )
            self.assertTrue(result["reserved"])
            self.assertFalse(stale.exists(), "stale temp not cleaned up")
            state = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(state["candidate_id"], "cand_a")


if __name__ == "__main__":
    unittest.main()