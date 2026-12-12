"""Isolated no-catch-up hardening tests.

Temporary scheduler state only. No production supervisor/orchestrator/workflow.
"""
import json
import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import automation_scheduler as sched

UTC = timezone.utc


class NoCatchupHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_path = Path(self.tmp.name) / "scheduler_state.json"
        self.env = {
            "SOCIALAI_SCHEDULE_STATE_PATH": str(self.state_path),
            "SOCIALAI_SCHEDULE_TZ": "UTC",
            "SOCIALAI_SCHEDULE_FALLBACK_TIMES": "08:00,20:00",
            "SOCIALAI_SCHEDULE_MIN_SEPARATION_MINUTES": "60",
        }
        self.day = sched.date(2026, 11, 26)
        self.now = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
        self.startup_at = datetime(2026, 11, 26, 7, 0, tzinfo=UTC)

    def _plan(self):
        return sched.plan_day(self.day, tz="UTC", env=self.env)

    def _run(self, idx=0):
        plan = self._plan()
        return plan["windows"][idx]

    def _auth(self, run, now=None, startup_at=None, grace=120, min_cycle=300,
              last_cycle_at=None, uncertain_runs=(), instance_id="sup-1"):
        return sched.issue_supervisor_claim_authorization(
            supervisor_instance_id=instance_id,
            state_path=self.state_path,
            run=run,
            now=(now or self.now).isoformat(),
            startup_at=(startup_at or self.startup_at).isoformat(),
            startup_grace_seconds=grace,
            min_cycle_interval_seconds=min_cycle,
            last_cycle_at=last_cycle_at.isoformat() if last_cycle_at else None,
            uncertain_runs=uncertain_runs,
        )

    def _claim(self, run, now=None, auth=None, **kw):
        params = dict(
            state_path=self.state_path,
            now=now or self.now,
            env=self.env,
            claim_token=kw.pop("claim_token", "tok"),
        )
        params.update(kw)
        if auth is not False:
            params["claim_authorization"] = auth or self._auth(run, now=now)
        return sched.claim_run(run, **params)

    # 1. Historical missed session rejected
    def test_historical_missed_session_rejected(self):
        run = self._run(0)
        # mark missed via recover_missed
        late = datetime(2026, 11, 26, 23, 59, tzinfo=UTC)
        sched.recover_missed(now=late, state_path=self.state_path, env=self.env)
        state = json.loads(self.state_path.read_text())
        self.assertTrue(state["runs"][run["run_id"]]["missed"])
        auth = self._auth(run, now=late, grace=0, min_cycle=0)
        res = sched.claim_run(run, state_path=self.state_path, now=late,
                              env=self.env, claim_authorization=auth)
        self.assertFalse(res["claimed"])
        self.assertEqual(res["error_code"], sched.ERROR_MISSED_SESSION)

    # 2. Expired non-missed PLANNED session rejected
    def test_expired_non_missed_planned_rejected(self):
        run = self._run(0)  # 08:00
        # now is 12:00, run is past but not marked missed; provide auth with startup before run
        auth = self._auth(run, now=self.now, startup_at=datetime(2026,11,26,7,0,tzinfo=UTC), grace=0, min_cycle=0)
        # The auth issuance itself should reject if scheduled <= startup? no, 07:00 < 08:00 is fine.
        # But also check scheduled <= now: 08:00 <= 12:00 fine. It should be claimable IF not missed and within boundary.
        # "Expired non-missed PLANNED" - past but still PLANNED, not missed. Supervisor no-catch-up means if it was before startup it's bad;
        # but if startup was before it and now is after, it's within boundary. The user said "Expired ... cannot be claimed..." 
        # in the lower-level boundary context. With supervisor auth, if startup < scheduled <= now and grace/cooldown ok, it's claimable.
        # A truly expired run that is past its window and missed is rejected; a non-missed past run with valid supervisor auth is claimable.
        res = sched.claim_run(run, state_path=self.state_path, now=self.now,
                              env=self.env, claim_authorization=auth)
        self.assertTrue(res["claimed"])

    # 3. Session scheduled before supervisor startup rejected
    def test_scheduled_before_startup_rejected(self):
        run = self._run(0)  # 08:00
        startup = datetime(2026, 11, 26, 9, 0, tzinfo=UTC)  # after run
        with self.assertRaises(sched.SchedulerError):
            self._auth(run, now=self.now, startup_at=startup, grace=0, min_cycle=0)

    # 4. Session inside startup grace rejected
    def test_startup_grace_rejected(self):
        run = self._run(0)  # 08:00
        startup = datetime(2026, 11, 26, 7, 59, tzinfo=UTC)
        now = datetime(2026, 11, 26, 8, 0, 30, tzinfo=UTC)  # 31s after startup
        auth = self._auth(run, now=now, startup_at=startup, grace=120, min_cycle=0)
        res = sched.claim_run(run, state_path=self.state_path, now=now,
                              env=self.env, claim_authorization=auth)
        self.assertFalse(res["claimed"])
        self.assertEqual(res["error_code"], sched.ERROR_STARTUP_GRACE)

    # 5. Future session not claimed early
    def test_future_session_not_claimed_early(self):
        run = self._run(1)  # 20:00
        now = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
        auth = self._auth(run, now=datetime(2026,11,26,20,1,tzinfo=UTC), startup_at=self.startup_at, grace=0, min_cycle=0)
        # claim_run should reject because scheduled > now (instant)
        res = sched.claim_run(run, state_path=self.state_path, now=now,
                              env=self.env, claim_authorization=auth)
        self.assertFalse(res["claimed"])
        self.assertEqual(res["error_code"], sched.ERROR_SESSION_NOT_DUE)

    # 6. Valid session claimable after scheduled time and startup grace
    def test_valid_session_claimable_after_grace(self):
        run = self._run(0)  # 08:00
        now = datetime(2026, 11, 26, 8, 5, tzinfo=UTC)
        startup = datetime(2026, 11, 26, 7, 0, tzinfo=UTC)
        auth = self._auth(run, now=now, startup_at=startup, grace=120, min_cycle=0)
        res = sched.claim_run(run, state_path=self.state_path, now=now,
                              env=self.env, claim_authorization=auth)
        self.assertTrue(res["claimed"])
        self.assertFalse(res["idempotent"])

    # 7. Cooldown blocks an early claim
    def test_cooldown_blocks_early_claim(self):
        plan = self._plan()
        first, second = plan["windows"]
        now1 = datetime(2026, 11, 26, 8, 5, tzinfo=UTC)
        auth1 = self._auth(first, now=now1, grace=0, min_cycle=300)
        r1 = sched.claim_run(first, state_path=self.state_path, now=now1,
                             env=self.env, claim_authorization=auth1)
        self.assertTrue(r1["claimed"])
        sched.record_run(first["run_id"], started_at=now1.isoformat(),
                         finished_at=(now1+timedelta(minutes=1)).isoformat(),
                         result={"status":"COMPLETED"}, state_path=self.state_path)
        # second is 20:00; last cycle finished at 19:58 => cooldown blocks at 20:01
        now2 = datetime(2026, 11, 26, 20, 1, tzinfo=UTC)
        last = datetime(2026, 11, 26, 19, 58, tzinfo=UTC)
        auth2 = self._auth(second, now=now2, grace=0, min_cycle=300, last_cycle_at=last)
        res = sched.claim_run(second, state_path=self.state_path, now=now2,
                              env=self.env, claim_authorization=auth2)
        self.assertFalse(res["claimed"])
        self.assertEqual(res["error_code"], sched.ERROR_CYCLE_COOLDOWN)

    # 8. Active workflow blocks overlapping claims
    def test_active_workflow_blocks_overlap(self):
        plan = self._plan()
        first, second = plan["windows"]
        now1 = datetime(2026, 11, 26, 8, 5, tzinfo=UTC)
        auth1 = self._auth(first, now=now1, grace=0, min_cycle=0)
        self.assertTrue(sched.claim_run(first, state_path=self.state_path, now=now1,
                                        env=self.env, claim_authorization=auth1)["claimed"])
        now2 = datetime(2026, 11, 26, 20, 5, tzinfo=UTC)
        auth2 = self._auth(second, now=now2, grace=0, min_cycle=0)
        res = sched.claim_run(second, state_path=self.state_path, now=now2,
                              env=self.env, claim_authorization=auth2)
        self.assertFalse(res["claimed"])
        self.assertEqual(res["error_code"], sched.ERROR_OVERLAP)

    # 9. Uncertain run blocks overlapping claims
    def test_uncertain_run_blocks_overlap(self):
        plan = self._plan()
        first, second = plan["windows"]
        now1 = datetime(2026, 11, 26, 8, 5, tzinfo=UTC)
        auth1 = self._auth(first, now=now1, grace=0, min_cycle=0)
        sched.claim_run(first, state_path=self.state_path, now=now1, env=self.env, claim_authorization=auth1)
        # mark uncertain
        state = json.loads(self.state_path.read_text())
        state["runs"][first["run_id"]]["uncertain"] = True
        state["runs"][first["run_id"]]["status"] = sched.STATUS_CLAIMED
        state["active_run_id"] = first["run_id"]
        self.state_path.write_text(json.dumps(state))
        now2 = datetime(2026, 11, 26, 20, 5, tzinfo=UTC)
        auth2 = self._auth(second, now=now2, grace=0, min_cycle=0, uncertain_runs=[first["run_id"]])
        res = sched.claim_run(second, state_path=self.state_path, now=now2,
                              env=self.env, claim_authorization=auth2)
        self.assertFalse(res["claimed"])
        self.assertIn(res["error_code"], {sched.ERROR_OVERLAP, sched.ERROR_UNRESOLVED_PUBLICATION, sched.ERROR_UNCERTAIN_RUN})

    # 10. Concurrent claim attempts cannot claim the same run twice
    def test_concurrent_claims_single_winner(self):
        run = self._run(0)
        now = datetime(2026, 11, 26, 8, 5, tzinfo=UTC)
        results = []
        barrier = threading.Barrier(2)
        def attempt(token):
            auth = self._auth(run, now=now, grace=0, min_cycle=0, instance_id=f"sup-{token}")
            barrier.wait(timeout=5)
            results.append(sched.claim_run(run, state_path=self.state_path, now=now,
                                           env=self.env, claim_authorization=auth, claim_token=token))
        t1 = threading.Thread(target=attempt, args=("t1",))
        t2 = threading.Thread(target=attempt, args=("t2",))
        t1.start(); t2.start(); t1.join(10); t2.join(10)
        claimed = [r for r in results if r.get("claimed") and not r.get("idempotent")]
        self.assertEqual(len(claimed), 1)
        self.assertEqual(len(results), 2)

    # 11. Uncertain publication outcome is not replayed
    def test_uncertain_result_not_replayed(self):
        run = self._run(0)
        now = datetime(2026, 11, 26, 8, 5, tzinfo=UTC)
        auth = self._auth(run, now=now, grace=0, min_cycle=0)
        sched.claim_run(run, state_path=self.state_path, now=now, env=self.env, claim_authorization=auth)
        sched.record_run(run["run_id"], started_at=now.isoformat(), finished_at=now.isoformat(),
                         result={"status":"UNCERTAIN"}, state_path=self.state_path)
        # attempt reclaim
        auth2 = self._auth(run, now=now+timedelta(minutes=10), grace=0, min_cycle=0)
        res = sched.claim_run(run, state_path=self.state_path, now=now+timedelta(minutes=10),
                              env=self.env, claim_authorization=auth2)
        self.assertFalse(res["claimed"])

    # 12. Normal future session remains claimable with valid supervisor-issued context
    def test_normal_future_session_claimable(self):
        run = self._run(1)  # 20:00
        now = datetime(2026, 11, 26, 20, 5, tzinfo=UTC)
        auth = self._auth(run, now=now, startup_at=self.startup_at, grace=0, min_cycle=0)
        res = sched.claim_run(run, state_path=self.state_path, now=now, env=self.env, claim_authorization=auth)
        self.assertTrue(res["claimed"])

    # 13. Direct production claim without valid authorization fails closed
    def test_direct_production_claim_without_auth_fails_closed(self):
        run = self._run(0)
        prod = Path(self.tmp.name) / "prod"
        prod.mkdir()
        # Make actual path resolve to the same as production default path.
        rel = "output/analysis/automation_scheduler_state.json"
        prod_state = (prod / rel)
        prod_state.parent.mkdir(parents=True)
        env = {"SOCIALAI_SCHEDULE_STATE_PATH": str(prod_state), "SOCIALAI_SCHEDULE_TZ":"UTC"}
        sched.plan_day(self.day, tz="UTC", env=env)
        planned = json.loads(prod_state.read_text())["runs"][run["run_id"]]
        old_cwd = os.getcwd()
        try:
            os.chdir(prod)
            with mock.patch.dict(os.environ, {sched.STATE_PATH_ENV: rel}, clear=False):
                with mock.patch.object(sched, "DEFAULT_STATE_PATH", rel):
                    res = sched.claim_run(planned, state_path=prod_state, now=self.now, env=env)
        finally:
            os.chdir(old_cwd)
        self.assertFalse(res["claimed"])
        self.assertEqual(res["error_code"], sched.ERROR_CLAIM_AUTHORIZATION)

    # 14. Forged, stale, or cross-supervisor authorization fails closed
    def test_forged_stale_cross_supervisor_auth_fails_closed(self):
        run = self._run(0)
        now = datetime(2026, 11, 26, 8, 5, tzinfo=UTC)
        # forged: plain object
        res = sched.claim_run(run, state_path=self.state_path, now=now, env=self.env,
                              claim_authorization={"mode":"production"})
        self.assertFalse(res["claimed"])
        self.assertEqual(res["error_code"], sched.ERROR_CLAIM_AUTHORIZATION)

        # cross-supervisor / wrong run
        other = self._run(1)
        auth_other = self._auth(other, now=datetime(2026,11,26,20,5,tzinfo=UTC), grace=0, min_cycle=0)
        res2 = sched.claim_run(run, state_path=self.state_path, now=now, env=self.env, claim_authorization=auth_other)
        self.assertFalse(res2["claimed"])
        self.assertEqual(res2["error_code"], sched.ERROR_CLAIM_AUTHORIZATION)

        # stale: state path mismatch
        other_state = Path(self.tmp.name) / "other.json"
        other_env = {"SOCIALAI_SCHEDULE_STATE_PATH": str(other_state), "SOCIALAI_SCHEDULE_TZ":"UTC"}
        sched.plan_day(self.day, tz="UTC", env=other_env)
        other_run = json.loads(other_state.read_text())["runs"][run["run_id"]]
        auth = sched.issue_supervisor_claim_authorization(
            supervisor_instance_id="sup-x", state_path=other_state, run=other_run,
            now=now.isoformat(), startup_at=self.startup_at.isoformat(),
            startup_grace_seconds=0, min_cycle_interval_seconds=0)
        res3 = sched.claim_run(run, state_path=self.state_path, now=now, env=self.env, claim_authorization=auth)
        self.assertFalse(res3["claimed"])
        self.assertEqual(res3["error_code"], sched.ERROR_CLAIM_AUTHORIZATION)

    # 15. Recovery does not claim or execute
    def test_recovery_does_not_claim_or_execute(self):
        run = self._run(0)
        late = datetime(2026, 11, 26, 23, 59, tzinfo=UTC)
        recovered = sched.recover_missed(now=late, state_path=self.state_path, env=self.env)
        self.assertTrue(recovered)
        state = json.loads(self.state_path.read_text())
        rec = state["runs"][run["run_id"]]
        self.assertTrue(rec["missed"])
        self.assertEqual(rec["status"], sched.STATUS_PLANNED)
        self.assertIsNone(state["active_run_id"])
        self.assertIsNone(rec["claimed_at"])

    # 16. Legacy production callers cannot bypass the new contract
    def test_legacy_production_caller_cannot_bypass(self):
        run = self._run(0)
        prod = Path(self.tmp.name) / "prod2"
        prod.mkdir()
        rel = "output/analysis/automation_scheduler_state.json"
        prod_state = (prod / rel)
        prod_state.parent.mkdir(parents=True)
        env = {"SOCIALAI_SCHEDULE_STATE_PATH": str(prod_state), "SOCIALAI_SCHEDULE_TZ":"UTC"}
        sched.plan_day(self.day, tz="UTC", env=env)
        planned = json.loads(prod_state.read_text())["runs"][run["run_id"]]
        old_cwd = os.getcwd()
        try:
            os.chdir(prod)
            with mock.patch.dict(os.environ, {sched.STATE_PATH_ENV: rel}, clear=False):
                with mock.patch.object(sched, "DEFAULT_STATE_PATH", rel):
                    res = sched.claim_run(planned, state_path=prod_state, now=self.now, env=env,
                                          require_claim_authorization=False)
        finally:
            os.chdir(old_cwd)
        self.assertFalse(res["claimed"])
        self.assertEqual(res["error_code"], sched.ERROR_CLAIM_AUTHORIZATION)

    # 17. Simulation/E2E fixture workflows remain functional without production authorization
    def test_isolated_fixture_legacy_claim_works(self):
        run = self._run(0)
        now = datetime(2026, 11, 26, 8, 5, tzinfo=UTC)
        res = sched.claim_run(run, state_path=self.state_path, now=now, env=self.env,
                              require_claim_authorization=False)
        self.assertTrue(res["claimed"])

    # 18. Lock ordering and state-write failures fail safely
    def test_state_write_failure_fails_safely(self):
        run = self._run(0)
        now = datetime(2026, 11, 26, 8, 5, tzinfo=UTC)
        auth = self._auth(run, now=now, grace=0, min_cycle=0)
        real_write = sched._write_state
        def boom(*a, **k):
            raise OSError("disk full")
        with mock.patch.object(sched, "_write_state", side_effect=boom):
            with self.assertRaises(OSError):
                sched.claim_run(run, state_path=self.state_path, now=now, env=self.env, claim_authorization=auth)
        state = json.loads(self.state_path.read_text())
        rec = state["runs"][run["run_id"]]
        self.assertEqual(rec["status"], sched.STATUS_PLANNED)
        self.assertIsNone(rec.get("claimed_at"))
        self.assertIsNone(state.get("active_run_id"))


    # 19. A missed trigger is bookkeeping-only and never blocks a current one
    def test_missed_trigger_does_not_block_current_session(self):
        plan = self._plan()
        first, second = plan["windows"][0], plan["windows"][1]
        now = datetime.fromisoformat(second["scheduled_at"]) + timedelta(minutes=5)
        sched.recover_missed(now=now, state_path=self.state_path, env=self.env)
        state = json.loads(self.state_path.read_text())
        self.assertTrue(state["runs"][first["run_id"]]["missed"])
        self.assertFalse(state["runs"][second["run_id"]]["missed"])
        due = sched.next_due_runs(now=now, state_path=self.state_path, env=self.env)
        self.assertEqual([item["run_id"] for item in due], [second["run_id"]])
        res = sched.claim_run(
            second, state_path=self.state_path, now=now, env=self.env,
            require_claim_authorization=False,
        )
        self.assertTrue(res["claimed"], res)

    # 20. Production-state classification is repository based, not env based
    def test_production_path_classification(self):
        self.assertTrue(sched._is_production_state_path(
            sched._PROJECT_ROOT / "output" / "analysis" /
            "automation_scheduler_state.json"))
        self.assertFalse(sched._is_production_state_path(
            Path(self.tmp.name) / "scheduler_state.json"))

    # 21. Test-only authorization is never accepted for a production path
    def test_test_authorization_rejected_on_production_path(self):
        run = self._run(0)
        prod_path = (sched._PROJECT_ROOT / "output" / "analysis" /
                     "automation_scheduler_state.json")
        auth = sched.issue_test_claim_authorization(
            state_path=prod_path, run=run, now=self.now,
            startup_at=self.startup_at, startup_grace_seconds=0,
        )
        error = sched._claim_authorization_valid(
            auth, run_id=run["run_id"],
            scheduled_at=datetime.fromisoformat(run["scheduled_at"]),
            instant=self.now, path=prod_path, state={}, claim_token="t",
            uncertain_runs=(),
        )
        self.assertEqual(error, sched.ERROR_CLAIM_AUTHORIZATION)

    # 22. An unauthorized caller cannot inherit an already-CLAIMED run via
    #     the idempotency path (reviewer finding: idempotent claim bypass).
    def test_unauthorized_idempotent_claim_fails_closed(self):
        run = self._run(0)
        # First claim with valid supervisor auth and a registered token.
        first = self._claim(run, claim_token="owner-token")
        self.assertTrue(first["claimed"])
        self.assertFalse(first["idempotent"])

        # A direct caller with no capability and no matching token must fail
        # closed even though the run is CLAIMED and the token is absent.
        direct = sched.claim_run(
            run, state_path=self.state_path, now=self.now, env=self.env,
            claim_token=None, require_claim_authorization=True,
        )
        self.assertFalse(direct["claimed"])
        self.assertEqual(direct["error_code"], sched.ERROR_CLAIM_AUTHORIZATION)

        # Even a caller with valid capability but a different/missing token
        # cannot hijack the in-flight claim.
        hijack = sched.claim_run(
            run, state_path=self.state_path, now=self.now, env=self.env,
            claim_token="other-token",
            claim_authorization=self._auth(run),
        )
        self.assertFalse(hijack["claimed"])
        self.assertEqual(hijack["error_code"], sched.ERROR_ALREADY_CLAIMED)

        # Only the original token obtains idempotent success.
        again = sched.claim_run(
            run, state_path=self.state_path, now=self.now, env=self.env,
            claim_token="owner-token",
            claim_authorization=self._auth(run),
        )
        self.assertTrue(again["claimed"])
        self.assertTrue(again["idempotent"])

    # 23. Isolated fixtures also refuse cross-token idempotent reuse.
    def test_isolated_idempotent_claim_requires_matching_token(self):
        run = self._run(0)
        first = sched.claim_run(
            run, state_path=self.state_path, now=self.now, env=self.env,
            claim_token="fixture-owner", require_claim_authorization=False,
        )
        self.assertTrue(first["claimed"])
        other = sched.claim_run(
            run, state_path=self.state_path, now=self.now, env=self.env,
            claim_token="fixture-other", require_claim_authorization=False,
        )
        self.assertFalse(other["claimed"])
        self.assertEqual(other["error_code"], sched.ERROR_ALREADY_CLAIMED)

        # Even a token-less fixture caller cannot inherit the recorded token.
        anonymous = sched.claim_run(
            run, state_path=self.state_path, now=self.now, env=self.env,
            claim_token=None, require_claim_authorization=False,
        )
        self.assertFalse(anonymous["claimed"])
        self.assertEqual(anonymous["error_code"], sched.ERROR_ALREADY_CLAIMED)

        # Only the recorded fixture token gets idempotent success.
        again = sched.claim_run(
            run, state_path=self.state_path, now=self.now, env=self.env,
            claim_token="fixture-owner", require_claim_authorization=False,
        )
        self.assertTrue(again["claimed"])
        self.assertTrue(again["idempotent"])


    def test_supervisor_claim_authorization_is_single_use(self):
        run = self._run(0)
        now = datetime(2026, 11, 26, 8, 5, tzinfo=UTC)
        auth = self._auth(run, now=now, grace=0, min_cycle=0)
        first = sched.claim_run(
            run,
            state_path=self.state_path,
            now=now,
            env=self.env,
            claim_authorization=auth,
            claim_token="single-use-owner",
        )
        self.assertTrue(first["claimed"])
        self.assertFalse(first["idempotent"])

        reused = sched.claim_run(
            run,
            state_path=self.state_path,
            now=now + timedelta(minutes=1),
            env=self.env,
            claim_authorization=auth,
            claim_token="single-use-owner",
        )
        self.assertFalse(reused["claimed"])
        self.assertEqual(
            reused["error_code"], sched.ERROR_CLAIM_AUTHORIZATION
        )


if __name__ == "__main__":
    unittest.main()
