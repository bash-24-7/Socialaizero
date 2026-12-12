"""Scheduling and orchestration contract tests (Spec E, 14 scenarios).

Hermetic: all state lives in temp directories, every clock is injected and
no pipeline, device, HTTP or publishing boundary is executed. The only
subprocess is a fresh interpreter re-reading the same temp state file to
prove restart stability.

Covers: two triggers/day, explicit timezone (with zoneinfo-optional DST),
missed triggers, restart, duplicate run ids, overlap, distinct windows,
authorized analytics windows, global-audience fallback, performance
history updates, no-candidate SKIP, two-post target not bypassing gates,
and interrupted-claim recovery.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import automation_scheduler as sched

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEST_DAY = date(2026, 11, 23)
FIXED_NOW = datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)


class AutomationSchedulerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state_path = (
            Path(temp.name) / "state" / "automation_scheduler_state.json"
        )
        self.env = {"SOCIALAI_SCHEDULE_STATE_PATH": str(self.state_path)}
        clock = mock.patch.object(sched, "_utcnow", return_value=FIXED_NOW)
        clock.start()
        self.addCleanup(clock.stop)

    def state(self):
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def env_with(self, **overrides):
        result = dict(self.env)
        result.update(overrides)
        return result

    def plan_for(self, day=TEST_DAY, **kwargs):
        return sched.plan_day(day, tz="UTC", env=self.env, **kwargs)

    def local_hours(self, plan):
        return [
            datetime.fromisoformat(window["scheduled_local"]).hour
            for window in plan["windows"]
        ]

    # 1. two triggers
    def test_01_exactly_two_triggers_per_day_persisted(self):
        plan = self.plan_for()
        self.assertEqual(len(plan["windows"]), 2)
        ids = [window["run_id"] for window in plan["windows"]]
        self.assertEqual(len(set(ids)), 2)

        state = self.state()
        self.assertEqual(
            [window["run_id"] for window in state["days"][TEST_DAY.isoformat()]["windows"]],
            ids,
        )
        runs = [run for run in state["runs"].values() if run["day"] == TEST_DAY.isoformat()]
        self.assertEqual(len(runs), 2)
        for run in runs:
            self.assertTrue(run["scheduled_at"])
            self.assertTrue(run["scheduled_local"])
            self.assertEqual(run["status"], "PLANNED")
            self.assertIsNone(run["started_at"])
            self.assertIsNone(run["finished_at"])

    # 2. timezone
    def test_02_timezone_env_default_and_explicit_override(self):
        default_plan = sched.plan_day(TEST_DAY, env=self.env)
        self.assertEqual(default_plan["timezone"], "UTC")

        dhaka_plan = sched.plan_day(
            date(2026, 11, 24), env=self.env_with(SOCIALAI_SCHEDULE_TZ="Asia/Dhaka")
        )
        self.assertEqual(dhaka_plan["timezone"], "Asia/Dhaka")
        for window in dhaka_plan["windows"]:
            local = datetime.fromisoformat(window["scheduled_local"])
            self.assertEqual(local.utcoffset(), timedelta(hours=6))
            self.assertEqual(
                window["scheduled_at"], local.astimezone(timezone.utc).isoformat()
            )

        explicit_plan = sched.plan_day(
            date(2026, 11, 25),
            tz="UTC",
            env=self.env_with(SOCIALAI_SCHEDULE_TZ="Asia/Dhaka"),
        )
        self.assertEqual(explicit_plan["timezone"], "UTC")

    # 3. DST
    def test_03_dst_transitions_keep_two_valid_distinct_windows(self):
        dst_env = self.env_with(
            SOCIALAI_SCHEDULE_FALLBACK_TIMES="01:30,02:30",
            SOCIALAI_SCHEDULE_MIN_SEPARATION_MINUTES="30",
        )
        spring = sched.plan_day(
            date(2026, 3, 8), tz="America/New_York", env=dst_env
        )
        self.assertEqual(len(spring["windows"]), 2)
        offsets = {
            datetime.fromisoformat(w["scheduled_local"]).utcoffset()
            for w in spring["windows"]
        }
        self.assertIn(timedelta(hours=-5), offsets)
        self.assertIn(timedelta(hours=-4), offsets)
        self.assertTrue(any(w.get("dst_adjusted") for w in spring["windows"]))
        self.assertEqual(
            len({w["scheduled_at"] for w in spring["windows"]}), 2
        )
        for window in spring["windows"]:
            self.assertEqual(window["scheduled_local"][:10], "2026-03-08")

        fall = sched.plan_day(
            date(2026, 11, 1),
            tz="America/New_York",
            env=self.env_with(
                SOCIALAI_SCHEDULE_FALLBACK_TIMES="01:30,03:30",
                SOCIALAI_SCHEDULE_MIN_SEPARATION_MINUTES="30",
            ),
        )
        self.assertEqual(len(fall["windows"]), 2)
        self.assertEqual(len({w["scheduled_at"] for w in fall["windows"]}), 2)

    # 4. missed triggers
    def test_04_missed_triggers_recovered_after_restart(self):
        plan = self.plan_for()
        now = datetime.fromisoformat(plan["windows"][1]["scheduled_at"]) + timedelta(
            hours=1
        )
        recovered = sched.recover_missed(
            now=now, state_path=self.state_path, env=self.env
        )
        self.assertEqual(len(recovered), 2)
        self.assertEqual(
            {item["reason_code"] for item in recovered}, {"MISSED_TRIGGER"}
        )

        due = sched.next_due_runs(
            now=now, state_path=self.state_path, env=self.env
        )
        # No-catch-up invariant: recovered triggers remain bookkeeping-only and
        # must never be surfaced as claimable/executable due runs.
        self.assertEqual(due, [])
        for run in self.state()["runs"].values():
            self.assertTrue(run["missed"])
            self.assertGreaterEqual(run["recovery_count"], 1)
            self.assertEqual(run["status"], sched.STATUS_PLANNED)

    # 5. restart
    def test_05_fresh_process_reuses_persisted_plan_without_duplicates(self):
        plan = self.plan_for()
        expected = sorted(window["run_id"] for window in plan["windows"])
        code = """
import json, sys
from datetime import date
import automation_scheduler as s
plan = s.plan_day(date(2026, 11, 23), tz="UTC", env={"SOCIALAI_SCHEDULE_STATE_PATH": sys.argv[1]})
state = json.loads(open(sys.argv[1], encoding="utf-8").read())
print(json.dumps({"windows": sorted(w["run_id"] for w in plan["windows"]),
                  "runs": sorted(state["runs"])}))
"""
        result = subprocess.run(
            [sys.executable, "-c", code, str(self.state_path)],
            capture_output=True,
            text=True,
            cwd=PROJECT_ROOT,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["windows"], expected)
        self.assertEqual(payload["runs"], expected)

    # 6. duplicate
    def test_06_duplicate_plan_and_claim_are_idempotent(self):
        first = self.plan_for()
        second = self.plan_for()
        self.assertEqual(
            [w["run_id"] for w in first["windows"]],
            [w["run_id"] for w in second["windows"]],
        )
        run_id = first["windows"][0]["run_id"]
        claim_one = sched.claim_run(
            first["windows"][0], state_path=self.state_path, now=FIXED_NOW
        , require_claim_authorization=False)
        claim_two = sched.claim_run(
            run_id,
            state_path=self.state_path,
            now=FIXED_NOW + timedelta(minutes=1),
            require_claim_authorization=False)
        self.assertTrue(claim_one["claimed"])
        self.assertTrue(claim_two["claimed"])
        self.assertTrue(claim_two["idempotent"])
        self.assertEqual(claim_one["claimed_at"], claim_two["claimed_at"])
        self.assertEqual(len(self.state()["runs"]), 2)

    # 7. overlap
    def test_07_overlap_blocked_until_active_run_completes(self):
        plan = self.plan_for()
        first, second = (w["run_id"] for w in plan["windows"])
        self.assertTrue(
            sched.claim_run(first, state_path=self.state_path, now=FIXED_NOW, require_claim_authorization=False)["claimed"]
        )
        blocked = sched.claim_run(
            second, state_path=self.state_path,
            now=datetime(2026, 11, 23, 20, 5, tzinfo=timezone.utc),
            require_claim_authorization=False,
        )
        self.assertFalse(blocked["claimed"])
        self.assertEqual(blocked["error_code"], "OVERLAP_ACTIVE_RUN")
        self.assertEqual(blocked["active_run_id"], first)

        sched.record_run(
            first,
            started_at="2026-11-23T12:00:05+00:00",
            finished_at="2026-11-23T12:04:00+00:00",
            result={"status": "COMPLETED", "eligible": False},
            state_path=self.state_path,
        )
        allowed = sched.claim_run(
            second, state_path=self.state_path,
            now=datetime(2026, 11, 23, 20, 5, tzinfo=timezone.utc),
            require_claim_authorization=False,
        )
        self.assertTrue(allowed["claimed"])
        self.assertEqual(self.state()["active_run_id"], second)

    # 8. distinct windows
    def test_08_windows_stay_distinct_and_separated(self):
        plan = sched.plan_day(
            TEST_DAY,
            tz="UTC",
            env=self.env_with(SOCIALAI_SCHEDULE_FALLBACK_TIMES="08:00,08:05"),
        )
        instants = [
            datetime.fromisoformat(w["scheduled_at"]) for w in plan["windows"]
        ]
        self.assertGreaterEqual(
            instants[1] - instants[0], timedelta(hours=3)
        )
        self.assertEqual(plan["source"], "fallback")

    # 9. analytics
    def test_09_authorized_analytics_windows_and_reasons(self):
        analytics = {
            "windows": [
                {
                    "hour": 7,
                    "reason": "APAC/Europe overlap in authorized aggregate",
                    "region": "APAC-EMEA",
                },
                {
                    "hour": 19,
                    "reason": "Americas/Europe evening in authorized aggregate",
                    "region": "AMERICAS-EMEA",
                },
            ]
        }
        plan = sched.plan_day(
            TEST_DAY, tz="UTC", analytics=analytics, env=self.env
        )
        self.assertEqual(plan["source"], "analytics")
        self.assertEqual(plan["reason_code"], "ANALYTICS_APPLIED")
        self.assertEqual(self.local_hours(plan), [7, 19])
        for window in plan["windows"]:
            self.assertEqual(window["source"], "analytics")
            self.assertTrue(window["reason"])
            self.assertTrue(window["region"])
            self.assertFalse(window["certainty_claim"])
            lowered = window["reason"].lower()
            self.assertNotIn("guaranteed viral", lowered)
            self.assertNotIn("will go viral", lowered)

    def test_10_analytics_windows_are_chronological(self):
        analytics = {
            "status": "AVAILABLE",
            "windows": [
                {"hour": 19, "reason": "late", "region": "AMERICAS"},
                {"hour": 7, "reason": "early", "region": "APAC"},
            ],
        }
        plan = sched.plan_day(
            TEST_DAY, tz="UTC", analytics=analytics, env=self.env
        )
        self.assertEqual(self.local_hours(plan), [7, 19])

    # 10. fallback
    def test_10_global_audience_fallback_reasons_when_analytics_absent(self):
        plan = self.plan_for()
        self.assertEqual(plan["source"], "fallback")
        self.assertEqual(plan["reason_code"], "ANALYTICS_UNAVAILABLE")
        self.assertIn("global audience", plan["reason"].lower())
        self.assertTrue(plan["regions"])
        self.assertGreaterEqual(len(plan["regions"]), 2)
        self.assertEqual(plan["target_posts"], 3)
        self.assertTrue(plan["gates_not_bypassed"])
        for window in plan["windows"]:
            self.assertEqual(window["reason_code"], "ANALYTICS_UNAVAILABLE")
            self.assertFalse(window["certainty_claim"])
            self.assertEqual(len(window["regions"]), 2)

    # 11. performance history
    def test_11_performance_history_updates_windows(self):
        baseline = self.plan_for()
        self.assertNotEqual(self.local_hours(baseline), [6, 22])
        history = {"slot_0": {"best_hour": 6}, "slot_1": {"hour": 22}}
        updated = sched.plan_day(
            date(2026, 11, 24),
            tz="UTC",
            performance_history=history,
            env=self.env,
        )
        self.assertTrue(updated["performance_adjusted"])
        self.assertIn("PERFORMANCE", updated["reason_code"])
        self.assertEqual(self.local_hours(updated), [6, 22])
        self.assertEqual(
            [w["run_id"] for w in updated["windows"]],
            ["20261124-s1", "20261124-s2"],
        )

    # 12. no candidate -> SKIP
    def test_12_no_eligible_candidate_records_safe_skip(self):
        plan = self.plan_for()
        run_id = plan["windows"][0]["run_id"]
        sched.claim_run(run_id, state_path=self.state_path, now=FIXED_NOW, require_claim_authorization=False)
        result = {
            "status": "SKIPPED",
            "reason_code": "NO_ELIGIBLE_CANDIDATE",
            "eligible": False,
            "candidate_id": None,
        }
        record = sched.record_run(
            run_id,
            started_at="2026-11-23T12:00:05+00:00",
            finished_at="2026-11-23T12:01:00+00:00",
            result=result,
            state_path=self.state_path,
        )
        self.assertEqual(record["status"], "SKIPPED")
        self.assertEqual(record["result"], result)
        self.assertEqual(record["finished_at"], "2026-11-23T12:01:00+00:00")
        self.assertIsNone(self.state()["active_run_id"])
        live_env = self.env_with(
            PUBLISHING_ENABLED="1",
            PUBLISHING_DRY_RUN="0",
            SOCIALAI_LIVE_PUBLISHING_AUTHORIZED="1",
        )
        self.assertFalse(sched.should_publish(result, env=live_env))

    def test_unknown_result_status_fails_closed_without_releasing_ownership(self):
        plan = self.plan_for()
        run_id = plan["windows"][0]["run_id"]
        claim = sched.claim_run(
            run_id, state_path=self.state_path, now=FIXED_NOW,
            require_claim_authorization=False,
        )
        self.assertTrue(claim["claimed"])

        record = sched.record_run(
            run_id,
            started_at="2026-11-23T12:00:05+00:00",
            finished_at="2026-11-23T12:01:00+00:00",
            result={"status": "UNRECOGNIZED_RESULT"},
            state_path=self.state_path,
        )

        self.assertNotEqual(record["status"], sched.STATUS_COMPLETED)
        self.assertEqual(record["status"], sched.STATUS_UNCERTAIN)
        self.assertTrue(record["uncertain"])
        self.assertEqual(record["finished_at"], "2026-11-23T12:01:00+00:00")
        self.assertEqual(self.state()["active_run_id"], run_id)

    # 13. target does not bypass gates
    def test_13_two_post_target_never_bypasses_publish_gates(self):
        live = self.env_with(
            PUBLISHING_ENABLED="1",
            PUBLISHING_DRY_RUN="0",
            SOCIALAI_LIVE_PUBLISHING_AUTHORIZED="1",
        )
        dry = self.env_with(
            PUBLISHING_ENABLED="1",
            PUBLISHING_DRY_RUN="1",
            SOCIALAI_LIVE_PUBLISHING_AUTHORIZED="1",
        )
        eligible = {"eligible": True, "candidate_id": "cand_ok"}
        self.assertTrue(sched.should_publish(eligible, env=live))
        self.assertTrue(
            sched.should_publish(dict(eligible, target_posts=2), env=live)
        )
        self.assertFalse(sched.should_publish(eligible, env=dry))
        self.assertFalse(
            sched.should_publish({"eligible": False, "target_posts": 2}, env=live)
        )
        self.assertFalse(sched.should_publish({"target_posts": 2}, env=live))
        self.assertFalse(
            sched.should_publish(
                {"eligible": True, "status": "SKIPPED", "candidate_id": "cand_ok"},
                env=live,
            )
        )
        malformed = self.env_with(
            PUBLISHING_ENABLED="maybe",
            PUBLISHING_DRY_RUN="0",
            SOCIALAI_LIVE_PUBLISHING_AUTHORIZED="1",
        )
        self.assertFalse(sched.should_publish(eligible, env=malformed))
        plan = self.plan_for()
        self.assertEqual(plan["target_posts"], 3)
        self.assertTrue(plan["gates_not_bypassed"])

    # 14. interrupted recovery
    def test_14_interrupted_claim_recovered_without_duplicate(self):
        plan = self.plan_for()
        run_id = plan["windows"][0]["run_id"]
        first_claim = sched.claim_run(
            run_id, state_path=self.state_path, now=FIXED_NOW
        , require_claim_authorization=False)
        self.assertTrue(first_claim["claimed"])
        later = FIXED_NOW + timedelta(hours=2)
        recovered = sched.recover_missed(
            now=later, state_path=self.state_path, env=self.env
        )
        items = [item for item in recovered if item["run_id"] == run_id]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["reason_code"], "INTERRUPTED_RECOVERY")

        state = self.state()
        self.assertTrue(state["runs"][run_id]["interrupted"])
        self.assertEqual(state["runs"][run_id]["recovery_count"], 1)
        self.assertIsNone(state["active_run_id"])
        again = sched.recover_missed(
            now=later, state_path=self.state_path, env=self.env
        )
        self.assertFalse([i for i in again if i["run_id"] == run_id])

        second_claim = sched.claim_run(
            run_id, state_path=self.state_path, now=later
        , require_claim_authorization=False)
        self.assertTrue(second_claim["claimed"])
        self.assertFalse(second_claim["idempotent"])
        self.assertNotEqual(
            first_claim["claimed_at"], second_claim["claimed_at"]
        )
        self.assertEqual(len(self.state()["runs"]), 2)

    # 15. performance refinement of an unclaimed plan (no duplicate runs)
    def test_16_claim_and_record_honor_env_state_path(self):
        plan = sched.plan_day(day=TEST_DAY, env=self.env)
        run = plan["windows"][0]
        with mock.patch.object(
            sched, "DEFAULT_STATE_PATH",
            str(self.state_path.parent / "wrong_default.json")
        ):
            claim = sched.claim_run(
                run, now=FIXED_NOW + timedelta(hours=12), env=self.env
            , require_claim_authorization=False)
            self.assertTrue(claim["claimed"])
            sched.record_run(run["run_id"], started_at=FIXED_NOW,
                             result={"status": "COMPLETED"}, env=self.env)
        state = self.state()
        self.assertEqual(
            state["runs"][run["run_id"]]["status"], "COMPLETED"
        )
        self.assertFalse(
            (self.state_path.parent / "wrong_default.json").exists()
        )

    def test_15_unclaimed_plan_can_be_refined_by_performance_history(self):
        plan = self.plan_for()
        ids = [window["run_id"] for window in plan["windows"]]
        updated = sched.plan_day(
            TEST_DAY,
            tz="UTC",
            performance_history={"slot_0": {"hour": 6}, "slot_1": {"hour": 22}},
            env=self.env,
        )
        self.assertEqual(self.local_hours(updated), [6, 22])
        self.assertTrue(updated["performance_adjusted"])
        self.assertEqual([window["run_id"] for window in updated["windows"]], ids)
        state = self.state()
        self.assertEqual(len(state["runs"]), 2)
        self.assertEqual(
            state["runs"][ids[0]]["scheduled_at"], updated["windows"][0]["scheduled_at"]
        )

        sched.claim_run(ids[0], state_path=self.state_path, now=FIXED_NOW, require_claim_authorization=False)
        locked = sched.plan_day(
            TEST_DAY,
            tz="UTC",
            performance_history={"slot_0": {"hour": 9}},
            env=self.env,
        )
        self.assertEqual(self.local_hours(locked), [6, 22])


class MissingSchedulerStateTests(unittest.TestCase):
    def test_missing_state_is_safe_but_explicitly_uninitialized(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "scheduler_state.json"
            state = sched._load_state(state_path)
            self.assertFalse(state["initialized"])
            self.assertIsNone(state["active_run_id"])
            self.assertEqual(state["runs"], {})
            self.assertFalse(any(
                str(run.get("status") or "").upper() == "UNCERTAIN"
                for run in state["runs"].values()
            ))

    def test_first_durable_operation_initializes_state_without_active_run(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "scheduler_state.json"
            env = {
                sched.STATE_PATH_ENV: str(state_path),
                sched.TZ_ENV: "UTC",
            }
            sched.next_due_runs(now=FIXED_NOW, state_path=state_path, env=env)
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertTrue(state["initialized"])
            self.assertIsNone(state["active_run_id"])
            self.assertFalse(any(
                str(run.get("status") or "").upper() == "UNCERTAIN"
                for run in state["runs"].values()
            ))

    def test_should_publish_requires_exact_literal_live_marker(self):
        result = {
            "eligible": True,
            "status": "ELIGIBLE",
            "candidate_id": "cand_exact_marker",
        }
        for marker in (" 1 ", "true", "01", 1):
            with self.subTest(marker=marker):
                env = {
                    "PUBLISHING_ENABLED": "1",
                    "PUBLISHING_DRY_RUN": "0",
                    "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": marker,
                }
                self.assertFalse(sched.should_publish(result, env=env))
        env = {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "0",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        self.assertTrue(sched.should_publish(result, env=env))


if __name__ == "__main__":
    unittest.main()
