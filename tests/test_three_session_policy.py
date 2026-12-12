"""TDD coverage for the explicit v1 -> v2 three-publication policy migration."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

import automation_policy
import policy_migration
import production_orchestrator


class PolicyMigrationTests(unittest.TestCase):
    def _v1_policy(self):
        policy = copy.deepcopy(automation_policy.default_policy())
        policy["schema_version"] = 1
        policy["limits"]["posts_per_day"] = 2
        policy["scheduler"]["target_posts"] = 2
        policy["scheduler"].pop("sessions", None)
        return automation_policy.validate_v1_policy(policy)

    def test_authorization_constants_are_explicit(self):
        self.assertEqual(automation_policy.SCHEMA_VERSION, 2)
        self.assertEqual(automation_policy.MAX_POSTS_PER_DAY, 3)
        self.assertEqual(policy_migration.PREVIOUS_DAILY_LIMIT, 2)
        self.assertEqual(policy_migration.NEW_DAILY_LIMIT, 3)
        self.assertIn("USER", policy_migration.AUTHORIZATION_SOURCE)

    def test_default_policy_has_three_limit_and_three_sessions(self):
        policy = automation_policy.validate_policy(automation_policy.default_policy())
        self.assertEqual(policy["limits"]["posts_per_day"], 3)
        self.assertEqual(policy["scheduler"]["target_posts"], 3)
        sessions = policy["scheduler"]["sessions"]
        self.assertEqual(
            [(item["session_id"], item["timezone"], item["local_time"])
             for item in sessions],
            [
                ("sg", "Asia/Singapore", "09:00"),
                ("lon", "Europe/London", "09:00"),
                ("nyc", "America/New_York", "09:00"),
            ],
        )
        env = automation_policy.policy_environment(policy)
        self.assertEqual(
            json.loads(env["SOCIALAI_SCHEDULE_SESSIONS"]), sessions
        )

    def test_migrate_policy_preserves_everything_except_authorized_changes(self):
        before = self._v1_policy()
        after = automation_policy.migrate_policy(before)
        self.assertEqual(after["schema_version"], 2)
        self.assertEqual(after["limits"]["posts_per_day"], 3)
        self.assertEqual(after["scheduler"]["target_posts"], 3)
        self.assertEqual(len(after["scheduler"]["sessions"]), 3)
        for section in (
            "authorization", "providers", "gates", "destinations",
            "storage", "exception_handling",
        ):
            self.assertEqual(after[section], before[section])
        self.assertEqual(
            after["limits"]["image_generations_per_day"],
            before["limits"]["image_generations_per_day"],
        )
        # Input is not mutated.
        self.assertEqual(before["schema_version"], 1)

    def test_migration_file_is_atomic_idempotent_and_auditable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            policy_path = root / "automation_policy.json"
            state_path = root / "production_orchestrator_state.json"
            audit_path = root / "policy_migration_records.json"
            policy_path.write_text(
                json.dumps(self._v1_policy(), indent=2) + "\n", encoding="utf-8"
            )
            state_path.write_text(json.dumps({
                "schema_version": 1,
                "policy_sha256": "stale-fingerprint",
                "candidates": {"cand_x": {"publish": {"status": "COMPLETED"}}},
                "daily_usage": {"2026-11-29": {"posts": 1}},
                "updated_at": "2026-11-29T00:00:00+00:00",
            }, indent=2) + "\n", encoding="utf-8")

            first = policy_migration.apply(
                policy_path=policy_path, state_path=state_path,
                audit_path=audit_path,
                now="2026-11-29T12:00:00+00:00",
            )
            second = policy_migration.apply(
                policy_path=policy_path, state_path=state_path,
                audit_path=audit_path,
                now="2026-11-29T12:00:01+00:00",
            )

            self.assertTrue(first["migrated"])
            self.assertFalse(second["migrated"])
            self.assertEqual(first["previous_daily_limit"], 2)
            self.assertEqual(first["new_daily_limit"], 3)
            self.assertEqual(
                first["authorization_source"], policy_migration.AUTHORIZATION_SOURCE
            )
            self.assertEqual(first["migration_timestamp"], "2026-11-29T12:00:00+00:00")
            records = json.loads(audit_path.read_text(encoding="utf-8"))
            self.assertEqual(len(records), 1)
            record = records[0]
            for key in (
                "migration_id", "previous_policy_version", "new_policy_version",
                "previous_policy_fingerprint", "new_policy_fingerprint",
                "previous_daily_limit", "new_daily_limit", "authorization_source",
                "migration_timestamp", "preserved", "orchestrator_fingerprint",
            ):
                self.assertIn(key, record)
            self.assertEqual(
                record["preserved"]["daily_usage"],
                {"2026-11-29": {"posts": 1}},
            )
            current = json.loads(policy_path.read_text(encoding="utf-8"))
            self.assertEqual(current["limits"]["posts_per_day"], 3)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(
                state["policy_sha256"],
                automation_policy.policy_fingerprint(current),
            )
            self.assertEqual(state["daily_usage"], {"2026-11-29": {"posts": 1}})
            self.assertEqual(
                state["candidates"],
                {"cand_x": {"publish": {"status": "COMPLETED"}}},
            )

    def test_unknown_policy_version_fails_closed(self):
        policy = self._v1_policy()
        policy["schema_version"] = 99
        with self.assertRaises(ValueError):
            automation_policy.validate_policy(policy)
        with self.assertRaises(ValueError):
            automation_policy.migrate_policy(policy)

    def test_live_policy_limit_matches_constants(self):
        policy = automation_policy.load_policy()
        self.assertEqual(policy["schema_version"], 2)
        self.assertEqual(policy["limits"]["posts_per_day"], automation_policy.MAX_POSTS_PER_DAY)
        self.assertEqual(
            policy["scheduler"]["target_posts"], automation_policy.MAX_POSTS_PER_DAY
        )


class OrchestratorFingerprintMigrationTests(unittest.TestCase):
    def test_unknown_fingerprint_still_blocks(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "state.json"
            path.write_text(json.dumps({
                "schema_version": 1, "policy_sha256": "unknown",
                "candidates": {}, "daily_usage": {}, "updated_at": None,
            }), encoding="utf-8")
            state = production_orchestrator.OrchestratorState(path)
            with self.assertRaises(ValueError) as raised:
                state.migrate_policy_fingerprint(
                    "expected-old", "new", "mig_1", "USER"
                )
            self.assertIn("POLICY_CHANGED", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
