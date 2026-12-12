"""TDD coverage for the hermetic simulation and fail-closed activation."""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import automation_policy
import automation_scheduler as scheduler
import scheduler_activation
import scheduler_simulation


class SimulationTests(unittest.TestCase):
    def test_full_simulation_passes_every_gate(self):
        report = scheduler_simulation.run()
        self.assertTrue(report["all_passed"], [
            item for item in report["checks"] if item["status"] != "PASS"
        ])
        self.assertEqual(len(report["checks"]), 16)
        self.assertEqual(report["activation_gate"]["error_code"],
                         "LIVE_PUBLISH_CONFIG_DISABLED")
        self.assertEqual(report["policy"]["posts_per_day"], 3)
        self.assertEqual(report["policy"]["sessions"], ["sg", "lon", "nyc"])


class ActivationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.policy_path = self.root / "automation_policy.json"
        policy = automation_policy.create_default_policy(self.policy_path)
        self.state_path = self.root / policy["storage"]["scheduler_state"]
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        orchestrator_state = scheduler_activation.orchestrator.OrchestratorState(
            self.root / policy["storage"]["orchestrator_state"]
        )
        orchestrator_state.set_policy_fingerprint(
            automation_policy.policy_fingerprint(policy)
        )
        self.report_path = self.root / "activation_report.json"
        self.audit_path = self.root / "policy_migration_records.json"
        self.audit_path.write_text(json.dumps([{
            "previous_policy_version": 1,
            "new_policy_version": 2,
            "previous_daily_limit": 2,
            "new_daily_limit": 3,
            "authorization_source": scheduler_activation.policy_migration.AUTHORIZATION_SOURCE,
        }]), encoding="utf-8")
        scheduler.configure_sessions(state_path=self.state_path)
        candidate_id = "cand_activation_test"
        caption_sha = hashlib.sha256(b"activation caption").hexdigest()
        image_sha = hashlib.sha256(b"activation image").hexdigest()
        fingerprint = hashlib.sha256(b"activation content").hexdigest()
        reconciliation_record = {
            "candidate_id": candidate_id,
            "operation": "auto_publish",
            "final_status": "RECONCILED",
            "transaction": {"status": "RECONCILED"},
            "destinations": [{"status": "VERIFIED"}, {"status": "VERIFIED"}],
            "caption_sha256": caption_sha,
            "image_sha256": image_sha,
            "content_fingerprint": fingerprint,
        }
        records = [{
            "candidate_id": candidate_id,
            "operation": "auto_publish",
            "status": "PUBLISHED",
            "attempt_at": "2026-11-29T10:00:00+00:00",
            "caption_sha256": caption_sha,
            "image_sha256": image_sha,
            "content_fingerprint": fingerprint,
        }]
        self.patches = [
            mock.patch.object(scheduler_activation.automation_policy,
                              "DEFAULT_POLICY_PATH", self.policy_path),
            mock.patch.object(scheduler_activation.automation_policy,
                              "BASE_DIR", self.root),
            mock.patch.object(scheduler_activation.policy_migration,
                              "DEFAULT_AUDIT_PATH", self.audit_path),
            mock.patch.object(scheduler_activation.reconciliation,
                              "latest", return_value=reconciliation_record),
            mock.patch.object(scheduler_activation,
                              "load_publishing_records", return_value=records),
        ]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_fail_closed_writes_blocker_without_activation(self):
        report = scheduler_activation.activate(
            env={"PUBLISHING_ENABLED": "0", "PUBLISHING_DRY_RUN": "1"},
            report_path=self.report_path,
        )
        self.assertFalse(report["allowed"])
        self.assertEqual(report["error_code"], "LIVE_PUBLISH_CONFIG_DISABLED")
        self.assertNotIn("activation", report)
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertIsNone(state.get("activation"))

    def test_activates_only_when_every_gate_passes(self):
        durable_write = scheduler_activation.records_store.atomic_durable_write_json
        previous_umask = os.umask(0)
        try:
            os.chmod(self.state_path.parent, 0o777)
            os.chmod(self.report_path.parent, 0o777)
            with mock.patch.object(
                scheduler_activation.reconciliation,
                "scheduler_activation_gate",
                return_value={"allowed": True, "error_code": None, "gates": []},
            ), mock.patch.object(
                scheduler_activation.records_store,
                "atomic_durable_write_json",
                wraps=durable_write,
            ) as atomic_write:
                report = scheduler_activation.activate(
                    env={"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
                    report_path=self.report_path,
                )
        finally:
            os.umask(previous_umask)
        self.assertTrue(report["allowed"])
        self.assertIn("activation", report)
        state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(state["activation"]["posts_per_day"], 3)
        self.assertEqual(
            [item["session_id"] for item in state["activation"]["sessions"]],
            ["sg", "lon", "nyc"],
        )
        self.assertEqual(
            state["activation"]["authorization_model_version"],
            scheduler_activation.AUTHORIZATION_MODEL_VERSION,
        )
        self.assertEqual(
            state["activation"]["authorization_model_fingerprint"],
            scheduler_activation.AUTHORIZATION_MODEL_FINGERPRINT,
        )
        written_paths = {
            Path(call.args[0])
            for call in atomic_write.call_args_list
        }
        self.assertIn(self.state_path, written_paths)
        self.assertIn(self.report_path, written_paths)
        self.assertEqual(self.state_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.report_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.state_path.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.report_path.parent.stat().st_mode & 0o777, 0o700)
        locks_dir = self.state_path.parent / "locks"
        self.assertEqual(locks_dir.stat().st_mode & 0o777, 0o700)
        self.assertEqual(
            (locks_dir / "automation_scheduler.lock").stat().st_mode & 0o777,
            0o600,
        )
        self.assertEqual(
            (locks_dir / "publishing_records.lock").stat().st_mode & 0o777,
            0o600,
        )

    def test_atomic_state_write_failure_leaves_existing_state_unchanged(self):
        before = self.state_path.read_bytes()
        activation = {
            "schema_version": 2,
            "authorization_model_version": scheduler_activation.AUTHORIZATION_MODEL_VERSION,
            "authorization_model_fingerprint": scheduler_activation.AUTHORIZATION_MODEL_FINGERPRINT,
            "policy_sha256": automation_policy.policy_fingerprint(
                automation_policy.load_policy(self.policy_path)
            ),
            "sessions": scheduler_activation.automation_sessions.default_sessions(),
            "posts_per_day": 3,
        }
        with mock.patch.object(
            scheduler_activation.records_store,
            "atomic_durable_write_json",
            side_effect=OSError("injected durable-write failure"),
        ):
            with self.assertRaises(OSError):
                scheduler_activation._persist_activation(
                    activation, self.state_path
                )
        self.assertEqual(self.state_path.read_bytes(), before)

    def test_old_two_flag_activation_is_rejected_as_explicitly_stale(self):
        old_activation = {
            "schema_version": 1,
            "policy_sha256": automation_policy.policy_fingerprint(
                automation_policy.load_policy(self.policy_path)
            ),
            "sessions": scheduler_activation.automation_sessions.default_sessions(),
            "posts_per_day": 3,
        }
        scheduler.activate(old_activation, state_path=self.state_path)
        before = self.state_path.read_bytes()

        with mock.patch.object(
            scheduler_activation.reconciliation,
            "scheduler_activation_gate",
            return_value={"allowed": True, "error_code": None, "gates": []},
        ):
            report = scheduler_activation.activate(
                env={"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0"},
                report_path=self.report_path,
            )

        self.assertFalse(report["allowed"])
        self.assertEqual(
            report["error_code"],
            "SCHEDULER_ACTIVATION_AUTHORIZATION_MODEL_STALE",
        )
        stale_gate = next(
            gate for gate in report["gates"]
            if gate["gate"] == "scheduler_activation_authorization_model"
        )
        self.assertEqual(stale_gate["status"], "FAIL")
        self.assertTrue(stale_gate["detail"]["stale"])
        self.assertEqual(self.state_path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
