"""TDD coverage for three IANA-timezone daily scheduler sessions."""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

import automation_scheduler as scheduler


SESSIONS = [
    {"session_id": "sg", "timezone": "Asia/Singapore", "local_time": "09:00",
     "label": "Asia-Pacific"},
    {"session_id": "lon", "timezone": "Europe/London", "local_time": "09:00",
     "label": "Europe"},
    {"session_id": "nyc", "timezone": "America/New_York", "local_time": "09:00",
     "label": "Americas"},
]


class ThreeSessionSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state_path = self.root / "scheduler_state.json"
        self.env = {
            scheduler.STATE_PATH_ENV: str(self.state_path),
            scheduler.TZ_ENV: "UTC",
            scheduler.SESSIONS_ENV: json.dumps(SESSIONS),
        }

    def tearDown(self):
        self.temp.cleanup()

    def _state(self):
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def test_exactly_three_sessions_are_persisted_across_restarts(self):
        configured = scheduler.configure_sessions(
            sessions=SESSIONS, env=self.env
        )
        self.assertEqual(
            [(item["session_id"], item["timezone"], item["local_time"])
             for item in configured],
            [
                ("sg", "Asia/Singapore", "09:00"),
                ("lon", "Europe/London", "09:00"),
                ("nyc", "America/New_York", "09:00"),
            ],
        )
        self.assertEqual(self._state()["sessions"], configured)
        # A fresh process with no SESSIONS env still reads the durable registry.
        env_without_sessions = {
            key: value for key, value in self.env.items()
            if key != scheduler.SESSIONS_ENV
        }
        self.assertEqual(
            scheduler.configured_sessions(env=env_without_sessions,
                                          state_path=self.state_path),
            configured,
        )

    def test_three_unique_runs_with_correct_winter_utc_times(self):
        scheduler.configure_sessions(sessions=SESSIONS, env=self.env)
        plans = scheduler.plan_sessions(
            day=date(2026, 1, 15), post_target=3, env=self.env
        )
        self.assertEqual(len(plans), 3)
        run_ids = [run_id for plan in plans for run_id in plan["run_ids"]]
        self.assertEqual(len(set(run_ids)), 3)
        self.assertEqual(
            run_ids,
            ["20260115-sg-s1", "20260115-lon-s1", "20260115-nyc-s1"],
        )
        state = self._state()
        self.assertEqual(len(state["days"]), 3)
        self.assertEqual(len(state["runs"]), 3)
        self.assertTrue(all(plan["target_posts"] == 3 for plan in plans))
        scheduled = {
            run["session_id"]: run["scheduled_at"]
            for run in state["runs"].values()
        }
        self.assertEqual(scheduled, {
            "sg": "2026-01-15T01:00:00+00:00",
            "lon": "2026-01-15T09:00:00+00:00",
            "nyc": "2026-01-15T14:00:00+00:00",
        })

    def test_dst_transitions_are_timezone_aware_and_not_duplicated(self):
        scheduler.configure_sessions(sessions=SESSIONS, env=self.env)
        summer = scheduler.plan_sessions(
            day=date(2026, 7, 15), post_target=3, env=self.env
        )
        winter = scheduler.plan_sessions(
            day=date(2026, 1, 15), post_target=3, env=self.env
        )
        summer_map = {
            run["session_id"]: run["scheduled_at"]
            for run in self._state()["runs"].values()
            if run["day"] == "2026-07-15"
        }
        self.assertEqual(summer_map["sg"], "2026-07-15T01:00:00+00:00")
        self.assertEqual(summer_map["lon"], "2026-07-15T08:00:00+00:00")
        self.assertEqual(summer_map["nyc"], "2026-07-15T13:00:00+00:00")
        self.assertEqual(len(summer) + len(winter), 6)
        self.assertEqual(len(self._state()["runs"]), 6)

    def test_restart_replan_is_idempotent(self):
        scheduler.configure_sessions(sessions=SESSIONS, env=self.env)
        first = scheduler.plan_sessions(
            day=date(2026, 1, 15), post_target=3, env=self.env
        )
        second = scheduler.plan_sessions(
            day=date(2026, 1, 15), post_target=3, env=self.env
        )
        self.assertEqual(
            [plan["run_ids"] for plan in first],
            [plan["run_ids"] for plan in second],
        )
        self.assertEqual(len(self._state()["runs"]), 3)

    def test_due_runs_are_returned_once_sorted_by_utc(self):
        scheduler.configure_sessions(sessions=SESSIONS, env=self.env)
        scheduler.plan_sessions(day=date(2026, 1, 15), post_target=3, env=self.env)
        due = scheduler.next_due_runs(
            now="2026-01-15T23:00:00+00:00", env=self.env
        )
        self.assertEqual(
            [run["run_id"] for run in due],
            [
                "20260115-sg-s1", "20260115-lon-s1", "20260115-nyc-s1",
            ],
        )

    def test_global_overlap_blocks_another_timezone(self):
        scheduler.configure_sessions(sessions=SESSIONS, env=self.env)
        plans = scheduler.plan_sessions(
            day=date(2026, 1, 15), post_target=3, env=self.env
        )
        first = plans[0]["run_ids"][0]
        second = plans[1]["run_ids"][0]
        claim = scheduler.claim_run(first, claim_token="token-a", env=self.env, require_claim_authorization=False)
        self.assertTrue(claim["claimed"])
        blocked = scheduler.claim_run(second, claim_token="token-b", env=self.env, require_claim_authorization=False)
        self.assertFalse(blocked["claimed"])
        self.assertEqual(blocked["error_code"], scheduler.ERROR_OVERLAP)
        self.assertEqual(self._state()["active_run_id"], first)

    def test_concurrent_trigger_for_same_run_cannot_execute_twice(self):
        scheduler.configure_sessions(sessions=SESSIONS, env=self.env)
        plans = scheduler.plan_sessions(
            day=date(2026, 1, 15), post_target=3, env=self.env
        )
        run_id = plans[0]["run_ids"][0]
        first = scheduler.claim_run(run_id, claim_token="token-a", env=self.env, require_claim_authorization=False)
        duplicate = scheduler.claim_run(
            run_id, claim_token="token-b", env=self.env
        , require_claim_authorization=False)
        retry = scheduler.claim_run(run_id, claim_token="token-a", env=self.env, require_claim_authorization=False)
        self.assertTrue(first["claimed"])
        self.assertFalse(duplicate["claimed"])
        self.assertEqual(duplicate["error_code"], scheduler.ERROR_ALREADY_CLAIMED)
        self.assertTrue(retry["claimed"])
        self.assertTrue(retry["idempotent"])

    def test_restart_recovery_interrupts_and_reclaims_once(self):
        scheduler.configure_sessions(sessions=SESSIONS, env=self.env)
        plans = scheduler.plan_sessions(
            day=date(2026, 1, 15), post_target=3, env=self.env
        )
        run_id = plans[0]["run_ids"][0]
        scheduler.claim_run(
            run_id, claim_token="token-a",
            now="2026-01-15T01:05:00+00:00", env=self.env,
            require_claim_authorization=False)
        recovered = scheduler.recover_missed(
            now="2026-01-15T02:00:00+00:00", env=self.env
        )
        self.assertEqual([item["run_id"] for item in recovered], [run_id])
        self.assertIsNone(self._state()["active_run_id"])
        again = scheduler.claim_run(
            run_id, claim_token="token-b",
            now="2026-01-15T02:01:00+00:00", env=self.env,
            require_claim_authorization=False)
        self.assertTrue(again["claimed"])
        self.assertEqual(again["run"]["recovery_count"], 1)
        self.assertEqual(len(self._state()["runs"]), 3)

    def test_invalid_session_definition_fails_closed(self):
        bad = [dict(SESSIONS[0], timezone="UTC+8")]
        with self.assertRaises(scheduler.SchedulerError):
            scheduler.configure_sessions(sessions=bad, env=self.env)


if __name__ == "__main__":
    unittest.main()
