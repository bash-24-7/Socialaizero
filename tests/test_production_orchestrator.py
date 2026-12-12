"""Focused offline tests for durable policy and resumable orchestration.

No network, Gemini, Cloudflare, Android, MBS, or production-store writes.
All paths are isolated temporary directories.
"""

import hashlib
import inspect
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import automation_scheduler
import candidate_store


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "automation_policy.json"

    def tearDown(self):
        self.temp.cleanup()

    def test_default_policy_is_free_tier_and_persistent(self):
        import automation_policy

        policy = automation_policy.create_default_policy(self.path)
        self.assertTrue(policy["authorization"]["routine_ai"])
        self.assertFalse(policy["providers"]["paid_usage_allowed"])
        self.assertEqual(policy["providers"]["image_model"],
                         "@cf/black-forest-labs/flux-1-schnell")
        self.assertEqual(policy["limits"]["image_generations_per_day"], 4)
        self.assertEqual(policy["limits"]["posts_per_day"], 3)
        self.assertEqual(self.path.read_text(), json.dumps(
            automation_policy.load_policy(self.path),
            indent=2, ensure_ascii=False,
        ) + "\n")

    def test_policy_rejects_paid_or_over_budget_settings(self):
        import automation_policy

        policy = automation_policy.default_policy()
        policy["providers"]["paid_usage_allowed"] = True
        with self.assertRaises(ValueError):
            automation_policy.validate_policy(policy)

        policy = automation_policy.default_policy()
        policy["limits"]["image_generations_per_day"] = 5
        with self.assertRaises(ValueError):
            automation_policy.validate_policy(policy)

        policy = automation_policy.default_policy()
        policy["providers"]["image_provider"] = "stable_horde"
        with self.assertRaises(ValueError):
            automation_policy.validate_policy(policy)

    def test_policy_environment_enables_live_publishing_only_when_authorized(self):
        import automation_policy

        policy = automation_policy.default_policy()
        env = automation_policy.policy_environment(policy)
        self.assertEqual(env["PUBLISHING_ENABLED"], "1")
        self.assertEqual(env["PUBLISHING_DRY_RUN"], "0")
        self.assertEqual(env["SOCIALAI_SCHEDULE_TZ"], policy["scheduler"]["timezone"])


class OrchestratorStateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "state.json"

    def tearDown(self):
        self.temp.cleanup()

    def test_stage_record_has_required_provenance(self):
        import production_orchestrator as po

        state = po.OrchestratorState(self.path)
        state.record_stage(
            "c1", "evidence", "COMPLETED",
            provider="gemini", model="gemini-3.5-flash-lite",
            attempts=1, output_refs={"verdict": "VERIFIED_FOR_CONTENT"},
            output_hashes={"store": "abc"},
        )
        record = state.stage("c1", "evidence")
        for key in ("candidate_id", "stage", "status", "attempts",
                    "input_refs", "output_refs", "output_hashes",
                    "provider", "model", "started_at", "finished_at",
                    "error_class", "recovery_status"):
            self.assertIn(key, record)
        self.assertEqual(record["status"], "COMPLETED")
        self.assertEqual(record["output_hashes"], {"store": "abc"})

    def test_interrupted_stage_is_recovered_without_retrying_automatically(self):
        import production_orchestrator as po

        state = po.OrchestratorState(self.path)
        state.record_stage("c1", "evidence", "RUNNING", attempts=1)
        count = state.recover_interrupted()
        self.assertEqual(count, 1)
        record = state.stage("c1", "evidence")
        self.assertEqual(record["status"], "INTERRUPTED")
        self.assertEqual(record["recovery_status"], "RECOVERABLE")

    def test_missing_initialized_state_fails_closed_without_reset(self):
        import production_orchestrator as po

        state = po.OrchestratorState(self.path)
        state.reserve_daily_usage("posts", 3, "2026-12-06")
        state.record_stage("cand_a", "evidence", "COMPLETED", attempts=1)
        marker = Path(str(self.path) + ".initialized")
        self.assertTrue(marker.is_file())
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)

        self.path.unlink()
        with self.assertRaises(po.OrchestratorStateError) as raised:
            state.snapshot()

        self.assertEqual(
            raised.exception.error_code,
            po.STATE_ERROR_INITIALIZED_FILE_MISSING,
        )
        self.assertFalse(self.path.exists())
        self.assertTrue(marker.is_file())

    def test_existing_valid_state_backfills_marker_without_rewriting(self):
        import production_orchestrator as po

        self.path.write_text(
            json.dumps(po.OrchestratorState._empty()), encoding="utf-8"
        )
        original = self.path.read_bytes()
        po.OrchestratorState(self.path).snapshot()

        marker = Path(str(self.path) + ".initialized")
        self.assertTrue(marker.is_file())
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)

    def test_invalid_initialization_marker_target_fails_closed(self):
        import production_orchestrator as po

        state = po.OrchestratorState(self.path)
        state.record_stage("cand_a", "evidence", "COMPLETED", attempts=1)
        marker = Path(str(self.path) + ".initialized")
        marker.unlink()
        target = Path(self.temp.name) / "marker-target"
        target.write_text("target", encoding="utf-8")
        marker.symlink_to(target)

        with self.assertRaises(po.OrchestratorStateError) as raised:
            state.snapshot()
        self.assertEqual(
            raised.exception.error_code,
            po.STATE_ERROR_INVALID_MARKER,
        )


class RunCycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = self.root / "captured_posts.json"
        self.store.write_text(json.dumps([
            {"candidate_id": "cand_a", "research_status": "COMPLETED"},
            {"candidate_id": "cand_b", "research_status": "COMPLETED"},
        ]), encoding="utf-8")
        self.policy_path = automation_policy_path = self.root / "policy.json"
        import automation_policy
        automation_policy.create_default_policy(automation_policy_path)
        self.state_path = self.root / "state.json"

    def tearDown(self):
        self.temp.cleanup()

    def _runners(self, fail_stage=None):
        calls = []

        def make(name):
            def runner(ctx):
                calls.append((ctx["candidate_id"], name))
                if name == fail_stage:
                    return {
                        "status": "FAILED",
                        "error_class": "TEST_GATE_FAILURE",
                    }
                return {"status": "COMPLETED", "output_refs": {"stage": name}}
            return runner

        runners = {
            name: make(name)
            for name in (
                "discover_capture", "ai_review", "research",
                "evidence", "content_and_image", "export_media",
                "publish", "verify",
            )
        }
        return runners, calls

    def test_completed_stages_are_skipped_on_resume(self):
        import production_orchestrator as po

        runners, calls = self._runners()
        result = po.run_cycle(
            policy_path=self.policy_path, state_path=self.state_path,
            candidate_file=self.store, candidate_ids=["cand_a"],
            stage_runners=runners,
        )
        self.assertEqual(result["status"], "COMPLETED")
        self.assertIn(("cand_a", "evidence"), calls)

        calls.clear()
        result = po.run_cycle(
            policy_path=self.policy_path, state_path=self.state_path,
            candidate_file=self.store, candidate_ids=["cand_a"],
            stage_runners=runners,
        )
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(calls, [])

    def test_gate_failure_blocks_candidate_and_stops_downstream(self):
        import production_orchestrator as po

        runners, calls = self._runners(fail_stage="evidence")
        result = po.run_cycle(
            policy_path=self.policy_path, state_path=self.state_path,
            candidate_file=self.store, candidate_ids=["cand_a"],
            stage_runners=runners,
        )
        self.assertEqual(result["status"], "BLOCKED")
        self.assertNotIn(("cand_a", "content_and_image"), calls)
        self.assertNotIn(("cand_a", "publish"), calls)
        state = po.OrchestratorState(self.state_path)
        self.assertEqual(state.stage("cand_a", "evidence")["status"], "FAILED")
        self.assertEqual(
            state.stage("cand_a", "content_and_image")["status"], "BLOCKED"
        )

    def test_publish_stage_requires_positive_live_authorization(self):
        import production_orchestrator as po

        runners, calls = self._runners()
        env = {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "1"}
        with mock.patch.dict(os.environ, env, clear=False):
            result = po.run_cycle(
                policy_path=self.policy_path, state_path=self.state_path,
                candidate_file=self.store, candidate_ids=["cand_a"],
                stage_runners=runners, env=env,
            )
        self.assertNotIn(("cand_a", "publish"), calls)
        self.assertEqual(result["publish_stage"], "SKIPPED_DRY_RUN")
        self.assertEqual(result["publish_stage_state"], po.STATUS_DEFERRED)

    def test_dry_run_publish_is_deferred_and_later_live_run_can_retry(self):
        import production_orchestrator as po

        runners, calls = self._runners()
        kwargs = dict(
            policy_path=self.policy_path, state_path=self.state_path,
            candidate_file=self.store, candidate_ids=["cand_a"],
            stage_runners=runners,
        )
        dry_env = {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "1"}
        dry_result = po.run_cycle(env=dry_env, **kwargs)

        self.assertEqual(dry_result["status"], po.STATUS_COMPLETED)
        self.assertEqual(dry_result["publish_stage"], "SKIPPED_DRY_RUN")
        self.assertEqual(
            dry_result["publish_stage_state"], po.STATUS_DEFERRED
        )
        self.assertNotIn(("cand_a", "publish"), calls)
        self.assertNotIn(("cand_a", "verify"), calls)
        state = po.OrchestratorState(self.state_path)
        for stage in ("publish", "verify"):
            record = state.stage("cand_a", stage)
            self.assertEqual(record["status"], po.STATUS_DEFERRED)
            self.assertIsNone(record["finished_at"])

        calls.clear()
        live_env = {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "0",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        live_result = po.run_cycle(env=live_env, **kwargs)

        self.assertEqual(live_result["status"], po.STATUS_COMPLETED)
        self.assertEqual(
            calls,
            [("cand_a", "publish"), ("cand_a", "verify")],
        )
        self.assertEqual(
            state.stage("cand_a", "publish")["status"], po.STATUS_COMPLETED
        )
        self.assertEqual(
            state.stage("cand_a", "verify")["status"], po.STATUS_COMPLETED
        )


class BudgetTests(unittest.TestCase):
    def test_image_budget_stops_before_paid_or_extra_generation(self):
        import automation_policy
        import production_orchestrator as po

        policy = automation_policy.default_policy()
        calls = []

        def fake_generate(prompt, candidate_id=None):
            calls.append(candidate_id)
            return "/tmp/fake.png"

        with tempfile.TemporaryDirectory() as temp_dir:
            with mock.patch.object(po.image_generator, "generate_image", fake_generate):
                state = po.OrchestratorState(Path(temp_dir) / "state.json")
                guard = po.ImageBudgetGuard(policy, state)
                for index in range(4):
                    self.assertEqual(
                        guard.generate("prompt", f"cand_{index}"), "/tmp/fake.png"
                    )
                with self.assertRaises(po.BudgetExhausted):
                    guard.generate("prompt", "cand_4")
        self.assertEqual(len(calls), 4)

    def test_utc_midnight_is_charged_to_dhaka_logical_day(self):
        import automation_policy
        import production_orchestrator as po

        policy = automation_policy.default_policy()
        instant = "2026-11-29T18:30:00+00:00"
        context = {"policy": policy, "now": instant}
        self.assertEqual(po._day_from_context(context), "2026-11-30")

        with tempfile.TemporaryDirectory() as temp_dir:
            state = po.OrchestratorState(Path(temp_dir) / "state.json")
            with mock.patch.object(
                po.image_generator, "generate_image", return_value="/tmp/fake.png"
            ):
                guard = po.ImageBudgetGuard(policy, state, now=instant)
                self.assertEqual(guard.day, "2026-11-30")
                guard.generate("prompt", "cand_a")
            self.assertEqual(
                state.daily_usage("2026-11-30")["image_generations"], 1
            )


class SchedulerIntegrationTests(unittest.TestCase):
    def test_scheduled_cycle_claims_once_and_records_result(self):
        import production_orchestrator as po

        with tempfile.TemporaryDirectory() as temp_dir:
            self._run_scheduled_cycle_assertions(po, Path(temp_dir))

    def _run_scheduled_cycle_assertions(self, po, root):
        state_path = root / "scheduler.json"
        import automation_policy
        policy_path = root / "policy.json"
        automation_policy.create_default_policy(policy_path)
        env = dict(os.environ)
        env["SOCIALAI_SCHEDULE_STATE_PATH"] = str(state_path)
        env["SOCIALAI_SCHEDULE_TZ"] = "UTC"
        env["SOCIALAI_SCHEDULE_FALLBACK_TIMES"] = "00:00,23:59"
        env["SOCIALAI_SCHEDULE_MIN_SEPARATION_MINUTES"] = "1"

        claimed = []

        def fake_cycle(**kwargs):
            claimed.append(kwargs)
            return {"status": "COMPLETED"}

        day = "2026-11-26"
        # 01:05 UTC is five minutes after the Singapore 09:00 session
        # (01:00 UTC) and well before London/New York, so exactly one durable
        # session trigger is due and inside the no-catch-up recovery grace.
        now = day + "T01:05:00+00:00"
        with mock.patch.object(po, "run_cycle", fake_cycle), mock.patch(
            "publishing.publish_reconciliation.scheduler_activation_gate",
            return_value={"allowed": True, "error_code": None, "gates": []},
        ):
            first = po.run_scheduled_cycle(
                day=day, now=now, env=env, policy_path=policy_path,
                cycle_kwargs={"marker": 1, "policy_path": policy_path},
                require_claim_authorization=False,
            )
            second = po.run_scheduled_cycle(
                day=day, now=now, env=env, policy_path=policy_path,
                cycle_kwargs={"marker": 2, "policy_path": policy_path},
                require_claim_authorization=False,
            )
        self.assertTrue(first["claimed"])
        self.assertFalse(second["claimed"])
        self.assertEqual(len(claimed), 1)
        state = json.loads(state_path.read_text())
        run = state["runs"][first["run_id"]]
        self.assertEqual(run["status"], automation_scheduler.STATUS_COMPLETED)

    def test_scheduled_cycle_finished_at_is_captured_after_cycle_finishes(self):
        import production_orchestrator as po

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            state_path = root / "scheduler.json"
            policy_path = root / "policy.json"
            import automation_policy
            automation_policy.create_default_policy(policy_path)
            env = dict(os.environ)
            env.update({
                "SOCIALAI_SCHEDULE_STATE_PATH": str(state_path),
                "SOCIALAI_SCHEDULE_TZ": "UTC",
                "SOCIALAI_SCHEDULE_FALLBACK_TIMES": "00:00,23:59",
                "SOCIALAI_SCHEDULE_MIN_SEPARATION_MINUTES": "1",
            })
            started = "2026-11-26T01:05:00+00:00"
            finished = "2026-11-26T01:06:00+00:00"
            events = []

            def fake_cycle(**kwargs):
                events.append("cycle_finished")
                return {"status": "COMPLETED"}

            def finish_clock():
                events.append("finished_at_captured")
                return finished

            with mock.patch.object(po, "run_cycle", fake_cycle), mock.patch.object(
                po, "_now_iso", side_effect=finish_clock
            ), mock.patch(
                "publishing.publish_reconciliation.latest", return_value=None
            ), mock.patch(
                "publishing.publish_reconciliation.scheduler_activation_gate",
                return_value={"allowed": True, "error_code": None, "gates": []},
            ):
                outcome = po.run_scheduled_cycle(
                    day="2026-11-26", now=started, env=env,
                    policy_path=policy_path,
                    cycle_kwargs={"policy_path": policy_path},
                    require_claim_authorization=False,
                )

            self.assertTrue(outcome["claimed"])
            self.assertEqual(
                events, ["cycle_finished", "finished_at_captured"]
            )
            state = json.loads(state_path.read_text())
            run = state["runs"][outcome["run_id"]]
            self.assertEqual(run["started_at"], started)
            self.assertEqual(run["finished_at"], finished)
            self.assertGreater(run["finished_at"], run["started_at"])


class FailClosedRegressionTests(unittest.TestCase):
    def test_contradictory_success_flags_fail_closed(self):
        import production_orchestrator as po

        first = po._normalize_stage_result(
            {"status": "COMPLETED", "success": False}
        )
        second = po._normalize_stage_result(
            {"status": "FAILED", "success": True}
        )
        self.assertEqual(first["status"], "FAILED")
        self.assertEqual(first["error_class"], "CONTRADICTORY_STAGE_RESULT")
        self.assertEqual(second["status"], "FAILED")
        self.assertEqual(second["error_class"], "CONTRADICTORY_STAGE_RESULT")

    def test_corrupt_state_fails_closed(self):
        import production_orchestrator as po

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "state.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError):
                po.OrchestratorState(path).snapshot()

    def test_interrupted_publish_requires_reconciliation(self):
        import production_orchestrator as po

        with tempfile.TemporaryDirectory() as temp_dir:
            state = po.OrchestratorState(Path(temp_dir) / "state.json")
            state.record_stage("cand_a", "publish", "RUNNING", attempts=1)
            self.assertEqual(state.recover_interrupted(), 1)
            record = state.stage("cand_a", "publish")
            self.assertEqual(record["status"], "BLOCKED")
            self.assertEqual(record["recovery_status"], "RECONCILE_REQUIRED")
            self.assertEqual(record["error_class"], "UNCERTAIN_PUBLICATION")


class PolicyRegressionTests(unittest.TestCase):
    def test_all_gates_and_controls_are_immutable(self):
        import automation_policy

        for gate in automation_policy.default_policy()["gates"]:
            policy = automation_policy.default_policy()
            policy["gates"][gate] = False
            with self.assertRaises(ValueError, msg=gate):
                automation_policy.validate_policy(policy)

        mutations = (
            ("authorization", "scheduler", False),
            ("exception_handling", "uncertain_publication", "AUTO_RETRY"),
            ("storage", "orchestrator_state", "../outside.json"),
            ("scheduler", "enabled", False),
            ("scheduler", "fallback_times", ["01:00", "13:00"]),
            ("limits", "stage_attempts", 100),
            ("limits", "http_attempts_per_request", 100),
            ("limits", "logical_evidence_requests_per_resume", 2),
        )
        for section, key, value in mutations:
            policy = automation_policy.default_policy()
            policy[section][key] = value
            with self.assertRaises(ValueError, msg=f"{section}.{key}"):
                automation_policy.validate_policy(policy)

    def test_environment_may_tighten_but_not_loosen_policy(self):
        import automation_policy
        import production_orchestrator as po

        policy = automation_policy.default_policy()
        self.assertEqual(
            po._effective_environment(policy, {"PUBLISHING_DRY_RUN": "1"})[
                "PUBLISHING_DRY_RUN"
            ],
            "1",
        )
        with mock.patch.dict(
            os.environ,
            {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "1"},
            clear=False,
        ):
            env = po._effective_environment(policy)
        self.assertEqual(env["PUBLISHING_DRY_RUN"], "1")


class AdditionalRunCycleTests(RunCycleTests):
    def test_required_gate_skip_blocks_downstream(self):
        import production_orchestrator as po

        runners, calls = self._runners()
        runners["evidence"] = lambda ctx: {"status": "SKIPPED"}
        result = po.run_cycle(
            policy_path=self.policy_path, state_path=self.state_path,
            candidate_file=self.store, candidate_ids=["cand_a"],
            stage_runners=runners,
        )
        self.assertEqual(result["status"], "BLOCKED")
        self.assertNotIn(("cand_a", "content_and_image"), calls)
        self.assertNotIn(("cand_a", "publish"), calls)
        state = po.OrchestratorState(self.state_path)
        self.assertEqual(state.stage("cand_a", "evidence")["status"], "FAILED")
        self.assertEqual(
            state.stage("cand_a", "evidence")["error_class"],
            "REQUIRED_GATE_SKIPPED",
        )

    def test_discovery_runs_once_per_cycle_key(self):
        import production_orchestrator as po

        runners, calls = self._runners()
        kwargs = dict(
            policy_path=self.policy_path, state_path=self.state_path,
            candidate_file=self.store, candidate_ids=["cand_a"],
            stage_runners=runners,
        )
        po.run_cycle(**kwargs)
        calls.clear()
        po.run_cycle(cycle_key="run-2", **kwargs)
        self.assertEqual(calls, [("__cycle__:run-2", "discover_capture")])

    def test_changed_candidate_identity_invalidates_completed_stages(self):
        import production_orchestrator as po

        runners, calls = self._runners()
        kwargs = dict(
            policy_path=self.policy_path, state_path=self.state_path,
            candidate_file=self.store, candidate_ids=["cand_a"],
            stage_runners=runners,
        )
        po.run_cycle(**kwargs)
        records = json.loads(self.store.read_text(encoding="utf-8"))
        records[0]["text"] = "materially different post text"
        self.store.write_text(json.dumps(records), encoding="utf-8")
        calls.clear()
        result = po.run_cycle(**kwargs)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertNotIn(("cand_a", "publish"), calls)
        state = po.OrchestratorState(self.state_path)
        self.assertEqual(state.stage("cand_a", "ai_review")["status"], "PENDING")
        self.assertEqual(
            state.stage("cand_a", "content_and_image")["status"], "BLOCKED"
        )

    def test_changed_mutable_evidence_invalidates_dependent_stage(self):
        import production_orchestrator as po

        runners, calls = self._runners()
        kwargs = dict(
            policy_path=self.policy_path, state_path=self.state_path,
            candidate_file=self.store, candidate_ids=["cand_a"],
            stage_runners=runners,
        )
        po.run_cycle(**kwargs)
        records = json.loads(self.store.read_text(encoding="utf-8"))
        records[0]["evidence_verdict"] = "VERIFIED_FOR_CONTENT"
        self.store.write_text(json.dumps(records), encoding="utf-8")
        calls.clear()

        result = po.run_cycle(**kwargs)

        self.assertEqual(result["status"], "BLOCKED")
        self.assertNotIn(("cand_a", "ai_review"), calls)
        self.assertNotIn(("cand_a", "research"), calls)
        self.assertNotIn(("cand_a", "evidence"), calls)
        self.assertNotIn(("cand_a", "publish"), calls)
        state = po.OrchestratorState(self.state_path)
        self.assertEqual(
            state.stage("cand_a", "content_and_image")["status"], "PENDING"
        )
        self.assertEqual(
            state.stage("cand_a", "publish")["status"], "BLOCKED"
        )

    def test_changed_review_result_invalidates_research_and_downstream(self):
        import production_orchestrator as po

        runners, calls = self._runners()
        kwargs = dict(
            policy_path=self.policy_path, state_path=self.state_path,
            candidate_file=self.store, candidate_ids=["cand_a"],
            stage_runners=runners,
        )
        po.run_cycle(**kwargs)
        records = json.loads(self.store.read_text(encoding="utf-8"))
        records[0]["ai_review_status"] = "NEEDS_VERIFICATION"
        self.store.write_text(json.dumps(records), encoding="utf-8")
        calls.clear()

        result = po.run_cycle(**kwargs)

        self.assertEqual(result["status"], "BLOCKED")
        self.assertNotIn(("cand_a", "ai_review"), calls)
        self.assertNotIn(("cand_a", "publish"), calls)
        state = po.OrchestratorState(self.state_path)
        self.assertEqual(
            state.stage("cand_a", "research")["status"], "PENDING"
        )
        self.assertEqual(
            state.stage("cand_a", "content_and_image")["status"], "BLOCKED"
        )

    def test_corrupt_candidate_store_blocks_cycle(self):
        import production_orchestrator as po

        runners, calls = self._runners()
        kwargs = dict(
            policy_path=self.policy_path, state_path=self.state_path,
            candidate_file=self.store, candidate_ids=["cand_a"],
            stage_runners=runners,
        )
        po.run_cycle(**kwargs)
        self.store.write_text("{not json", encoding="utf-8")
        calls.clear()
        result = po.run_cycle(**kwargs)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(
            result["candidates"]["cand_a"]["error_class"],
            "CANDIDATE_STORE_UNREADABLE",
        )
        self.assertEqual(calls, [])

    def test_policy_fingerprint_change_blocks_resume(self):
        import automation_policy
        import production_orchestrator as po

        runners, calls = self._runners()
        kwargs = dict(
            policy_path=self.policy_path, state_path=self.state_path,
            candidate_file=self.store, candidate_ids=["cand_a"],
            stage_runners=runners,
        )
        po.run_cycle(**kwargs)
        policy = automation_policy.default_policy()
        policy["limits"]["image_generations_per_day"] = 3
        self.policy_path.write_text(
            json.dumps(policy, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        calls.clear()
        result = po.run_cycle(**kwargs)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["error_class"], "POLICY_CHANGED")
        self.assertEqual(calls, [])

    def test_blocked_downstream_stages_do_not_consume_attempts(self):
        import production_orchestrator as po

        runners, _ = self._runners(fail_stage="evidence")
        kwargs = dict(
            policy_path=self.policy_path, state_path=self.state_path,
            candidate_file=self.store, candidate_ids=["cand_a"],
            stage_runners=runners,
        )
        po.run_cycle(**kwargs)
        po.run_cycle(**kwargs)
        state = po.OrchestratorState(self.state_path)
        for stage in ("content_and_image", "publish", "verify"):
            self.assertEqual(state.stage("cand_a", stage)["attempts"], 0)


class PublishPreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        import automation_policy
        from publishing import meta_business_suite_publisher as publisher

        self.policy = automation_policy.default_policy()
        self.state = None
        self.root = Path(self.temp.name)
        records_path = self.root / "publishing_records.json"
        records_path.write_text("[]\n", encoding="utf-8")
        records_patch = mock.patch.object(
            publisher,
            "PUBLISHING_RECORDS_FILE",
            records_path,
        )
        records_patch.start()
        self.addCleanup(records_patch.stop)

        self.shared = self.root / "socialai_cand_a.png"
        Image.new("RGB", (2, 2), "white").save(self.shared)
        self.shared_sha256 = hashlib.sha256(
            self.shared.read_bytes()
        ).hexdigest()
        self.content_path = self.root / "full_content.txt"
        self.content_path.write_text(
            "FACEBOOK CAPTION:\nA verified caption.\n", encoding="utf-8"
        )
        self.candidate = {
            "candidate_id": "cand_a",
            "author": "@alice",
            "text": "A verified candidate for publication preflight.",
            "research_status": "COMPLETED",
            "research_candidate_id": "cand_a",
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
            "generated_content_path": str(self.content_path),
            "generated_image_path": str(self.shared),
        }
        claim_digest = candidate_store.bind_candidate_claim(
            self.candidate,
            require_complete=True,
        )
        report_path = self.root / "research.json"
        report_bytes = json.dumps({
            "candidate_id": "cand_a",
            "candidate_claim_sha256": claim_digest,
            "status": "completed",
            "sources": [],
        }, sort_keys=True).encode("utf-8")
        report_path.write_bytes(report_bytes)
        report_digest = hashlib.sha256(report_bytes).hexdigest()
        self.candidate.update({
            "research_report": str(report_path),
            "research_report_sha256": report_digest,
            "evidence_verification": {
                "verdict": "VERIFIED_FOR_CONTENT",
                "candidate_claim_sha256": claim_digest,
                "research_report_sha256": report_digest,
            },
        })
        self.store_path = self.root / "captured_posts.json"
        self.store_path.write_text(
            json.dumps([self.candidate]), encoding="utf-8"
        )
        self.store_sha256 = hashlib.sha256(
            self.store_path.read_bytes()
        ).hexdigest()

        # The orchestrator unit seam fixes only caption selection. The
        # capability itself is still issued by the production API with real
        # store/content/evidence/policy/attachment/MBS bindings.
        caption_patch = mock.patch(
            "publishing.meta_business_suite_caption.select_caption",
            return_value={
                "success": True,
                "error_code": None,
                "caption": "A verified caption.",
            },
        )
        caption_patch.start()
        self.addCleanup(caption_patch.stop)

    def tearDown(self):
        self.temp.cleanup()

    def _preflight_result(self, context):
        return {
            "ok": True,
            "error_code": None,
            "checks": [],
            "record": context["candidate"],
            "candidate_store_sha256": self.store_sha256,
        }

    def _context(self):
        import production_orchestrator as po

        self.state = po.OrchestratorState(self.root / "state.json")
        self.state.record_stage(
            "cand_a", "export_media", "COMPLETED",
            output_refs={
                "shared_path": str(self.shared),
                "filename": self.shared.name,
                "dimensions": [2, 2],
            },
            output_hashes={"shared_image": self.shared_sha256},
        )
        return {
            "candidate_id": "cand_a",
            "candidate": self.candidate,
            "candidate_file": self.store_path,
            "policy": self.policy,
            "state": self.state,
            "env": {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
            "now": "2026-11-26T12:00:00+00:00",
        }

    def test_missing_export_gate_blocks_publish(self):
        import production_orchestrator as po

        context = self._context()
        context["state"].record_stage(
            "cand_a", "export_media", "PENDING"
        )
        with mock.patch(
            "publishing.live_publish_limit.get_reservation", return_value=None
        ), mock.patch(
            "publishing.live_caption_preflight.validate_preflight_context",
            return_value=self._preflight_result(context),
        ), mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate"
        ) as publish:
            result = po._publish(context)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["error_class"], "EXPORT_GATE_NOT_COMPLETED")
        publish.assert_not_called()

    def test_publish_receives_exact_export_identity(self):
        import production_orchestrator as po

        context = self._context()
        with mock.patch(
            "publishing.live_publish_limit.get_reservation", return_value=None
        ), mock.patch(
            "publishing.live_caption_preflight.validate_preflight_context",
            return_value=self._preflight_result(context),
        ), mock.patch(
            "publishing.meta_business_suite_publisher.is_published",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.has_unresolved_attempt",
            return_value=False,
        ), mock.patch(
            "automation_scheduler.should_publish", return_value=True
        ), mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate",
            return_value={"status": "COMPLETED"},
        ) as publish:
            result = po._publish(context)
        self.assertEqual(result["status"], "COMPLETED")
        identity = publish.call_args.kwargs["attachment_identity"]
        self.assertEqual(identity["filename"], "socialai_cand_a.png")
        self.assertEqual(len(identity["sha256"]), 64)
        self.assertEqual(identity["dimensions"], (2, 2))

    def test_orchestrator_issues_secret_free_bound_capability_metadata(self):
        import production_orchestrator as po

        context = self._context()
        with mock.patch(
            "publishing.live_publish_limit.get_reservation", return_value=None
        ), mock.patch(
            "publishing.live_caption_preflight.validate_preflight_context",
            return_value=self._preflight_result(context),
        ), mock.patch(
            "publishing.meta_business_suite_publisher.is_published",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.has_unresolved_attempt",
            return_value=False,
        ), mock.patch(
            "automation_scheduler.should_publish", return_value=True
        ), mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate",
            return_value={"status": "COMPLETED", "success": True},
        ) as publish:
            result = po._publish(context)

        self.assertEqual(result["status"], "COMPLETED")
        token = publish.call_args.kwargs["publication_capability"]
        self.assertTrue(token.startswith("sai_pubcap_v1_"))
        from publishing import publication_capability as capability_mod

        self.assertEqual(
            publish.call_args.kwargs["publication_logical_day"],
            capability_mod.current_policy_binding()["logical_day"],
        )
        self.assertEqual(
            len(publish.call_args.kwargs["publication_policy_fingerprint"]), 64
        )
        lifecycle = result["details"]["publication_capability"]
        self.assertEqual(lifecycle["status"], "ISSUED")
        self.assertNotIn(token, json.dumps(result, default=str))
        self.assertNotIn(
            hashlib.sha256(token.encode()).hexdigest(),
            json.dumps(result, default=str),
        )
        state_text = Path(
            publish.call_args.kwargs["publication_capability_state_path"]
        ).read_text(encoding="utf-8")
        self.assertNotIn(token, state_text)

    def test_capability_issuance_failure_refunds_slot_without_publish(self):
        import production_orchestrator as po
        from publishing import publication_capability as capability_mod

        context = self._context()
        with mock.patch(
            "publishing.live_publish_limit.get_reservation", return_value=None
        ), mock.patch(
            "publishing.live_caption_preflight.validate_preflight_context",
            return_value=self._preflight_result(context),
        ), mock.patch(
            "publishing.meta_business_suite_publisher.is_published",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.has_unresolved_attempt",
            return_value=False,
        ), mock.patch(
            "automation_scheduler.should_publish", return_value=True
        ), mock.patch(
            "publishing.publication_capability.issue_capability",
            side_effect=capability_mod.PublicationCapabilityError(
                capability_mod.ERROR_CAPABILITY_UNAVAILABLE
            ),
        ), mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate"
        ) as publish:
            result = po._publish(context)

        self.assertEqual(result["status"], "DEFERRED")
        self.assertEqual(
            result["error_class"], "PUBLICATION_CAPABILITY_UNAVAILABLE"
        )
        self.assertTrue(result["details"]["retryable"])
        publish.assert_not_called()
        self.assertNotIn("posts", context["state"].daily_usage("2026-11-26"))

    def test_active_reservation_blocks_publish(self):
        import production_orchestrator as po

        context = self._context()
        with mock.patch(
            "publishing.live_publish_limit.get_reservation",
            return_value={"candidate_id": "other", "status": "RESERVED"},
        ), mock.patch(
            "publishing.live_caption_preflight.validate_preflight_context",
            return_value=self._preflight_result(context),
        ), mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate"
        ) as publish:
            result = po._publish(context)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(
            result["error_class"], "LIVE_PUBLISH_RESERVATION_ACTIVE"
        )
        publish.assert_not_called()

    def test_daily_post_limit_blocks_publish(self):
        import production_orchestrator as po

        context = self._context()
        for _ in range(3):
            self.assertTrue(
                context["state"].reserve_daily_usage("posts", 3, "2026-11-26")
            )
        with mock.patch(
            "publishing.live_publish_limit.get_reservation", return_value=None
        ), mock.patch(
            "publishing.live_caption_preflight.validate_preflight_context",
            return_value=self._preflight_result(context),
        ), mock.patch(
            "publishing.meta_business_suite_publisher.is_published",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.has_unresolved_attempt",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate"
        ) as publish:
            result = po._publish(context)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["error_class"], "DAILY_POST_LIMIT")
        publish.assert_not_called()

    def test_durable_published_records_reduce_daily_post_slots(self):
        import production_orchestrator as po

        context = self._context()
        records = [
            {
                "candidate_id": f"published_{index}",
                "operation": "auto_publish",
                "status": "PUBLISHED",
                "attempt_at": "2026-11-26T10:00:00+00:00",
            }
            for index in range(2)
        ]
        with mock.patch(
            "publishing.live_publish_limit.get_reservation", return_value=None
        ), mock.patch(
            "publishing.live_caption_preflight.validate_preflight_context",
            return_value=self._preflight_result(context),
        ), mock.patch(
            "publishing.meta_business_suite_publisher.load_publishing_records",
            return_value=records,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.is_published",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.has_unresolved_attempt",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate",
            return_value={"status": "PUBLISHED", "success": True},
        ) as publish:
            first = po._publish(context)

        self.assertEqual(first["status"], "PUBLISHED")
        publish.assert_called_once()
        self.assertEqual(
            context["state"].daily_usage("2026-11-26")["posts"], 1
        )

        with mock.patch(
            "publishing.live_publish_limit.get_reservation", return_value=None
        ), mock.patch(
            "publishing.live_caption_preflight.validate_preflight_context",
            return_value=self._preflight_result(context),
        ), mock.patch(
            "publishing.meta_business_suite_publisher.load_publishing_records",
            return_value=records,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.is_published",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.has_unresolved_attempt",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate"
        ) as publish:
            second = po._publish(context)

        self.assertEqual(second["status"], "BLOCKED")
        self.assertEqual(second["error_class"], "DAILY_POST_LIMIT")
        publish.assert_not_called()
        self.assertEqual(
            context["state"].daily_usage("2026-11-26")["posts"], 1
        )

    def test_unavailable_durable_records_block_before_post_reservation(self):
        import production_orchestrator as po

        context = self._context()
        with mock.patch(
            "publishing.live_publish_limit.get_reservation", return_value=None
        ), mock.patch(
            "publishing.live_caption_preflight.validate_preflight_context",
            return_value=self._preflight_result(context),
        ), mock.patch(
            "publishing.meta_business_suite_publisher.load_publishing_records",
            side_effect=RuntimeError("records unavailable"),
        ), mock.patch(
            "publishing.meta_business_suite_publisher.is_published",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.has_unresolved_attempt",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate"
        ) as publish:
            result = po._publish(context)

        self.assertEqual(result["status"], "DEFERRED")
        self.assertEqual(
            result["error_class"], "PUBLISHING_RECORDS_UNAVAILABLE"
        )
        self.assertTrue(result["details"]["retryable"])
        publish.assert_not_called()
        self.assertEqual(context["state"].daily_usage("2026-11-26"), {})

    def test_missing_initialized_durable_records_fail_closed(self):
        import production_orchestrator as po
        from publishing import meta_business_suite_publisher as publisher

        context = self._context()
        with tempfile.TemporaryDirectory() as temp_dir:
            records_path = Path(temp_dir) / "publishing_records.json"
            marker = records_path.with_name(records_path.name + ".initialized")
            marker.write_text("initialized\n", encoding="utf-8")
            with mock.patch.object(
                publisher, "PUBLISHING_RECORDS_FILE", records_path
            ), mock.patch(
                "publishing.live_publish_limit.get_reservation", return_value=None
            ), mock.patch(
                "publishing.live_caption_preflight.validate_preflight_context",
                return_value=self._preflight_result(context),
            ), mock.patch(
                "publishing.meta_business_suite_publisher.is_published",
                return_value=False,
            ), mock.patch(
                "publishing.meta_business_suite_publisher.has_unresolved_attempt",
                return_value=False,
            ), mock.patch(
                "publishing.meta_business_suite_publisher.publish_candidate"
            ) as publish:
                result = po._publish(context)

        self.assertEqual(result["status"], "DEFERRED")
        self.assertEqual(
            result["error_class"], "PUBLISHING_RECORDS_UNAVAILABLE"
        )
        self.assertTrue(result["details"]["retryable"])
        publish.assert_not_called()
        self.assertEqual(context["state"].daily_usage("2026-11-26"), {})

    def test_corrupt_durable_records_fail_closed(self):
        import production_orchestrator as po
        from publishing import meta_business_suite_publisher as publisher

        context = self._context()
        with tempfile.TemporaryDirectory() as temp_dir:
            records_path = Path(temp_dir) / "publishing_records.json"
            records_path.write_text("{corrupt", encoding="utf-8")
            with mock.patch.object(
                publisher, "PUBLISHING_RECORDS_FILE", records_path
            ), mock.patch(
                "publishing.live_publish_limit.get_reservation", return_value=None
            ), mock.patch(
                "publishing.live_caption_preflight.validate_preflight_context",
                return_value=self._preflight_result(context),
            ), mock.patch(
                "publishing.meta_business_suite_publisher.is_published",
                return_value=False,
            ), mock.patch(
                "publishing.meta_business_suite_publisher.has_unresolved_attempt",
                return_value=False,
            ), mock.patch(
                "publishing.meta_business_suite_publisher.publish_candidate"
            ) as publish:
                result = po._publish(context)

        self.assertEqual(result["status"], "DEFERRED")
        self.assertEqual(
            result["error_class"], "PUBLISHING_RECORDS_UNAVAILABLE"
        )
        self.assertTrue(result["details"]["retryable"])
        publish.assert_not_called()
        self.assertEqual(context["state"].daily_usage("2026-11-26"), {})

    def test_post_tap_failure_does_not_refund_and_becomes_uncertain(self):
        import production_orchestrator as po

        context = self._context()
        publisher_result = {
            "success": False,
            "status": "FAILED",
            "error_code": "ANDROID_COMMAND_FAILED",
            "publish_attempted": True,
        }
        with mock.patch(
            "publishing.live_publish_limit.get_reservation", return_value=None
        ), mock.patch(
            "publishing.live_caption_preflight.validate_preflight_context",
            return_value=self._preflight_result(context),
        ), mock.patch(
            "publishing.meta_business_suite_publisher.is_published",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.has_unresolved_attempt",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate",
            return_value=publisher_result,
        ):
            result = po._publish(context)

        self.assertEqual(result["status"], "PUBLISH_RESULT_UNCERTAIN")
        self.assertEqual(result["error_code"], "PUBLISH_RECONCILIATION_REQUIRED")
        self.assertIsNot(result.get("daily_slot_refunded"), True)
        self.assertEqual(context["state"].daily_usage("2026-11-26")["posts"], 1)
        normalized = po._normalize_stage_result(result)
        self.assertEqual(normalized["status"], po.STATUS_UNCERTAIN)
        self.assertEqual(
            normalized["error_class"], "PUBLISH_RECONCILIATION_REQUIRED"
        )

    def test_definitive_pre_tap_failure_refunds_reserved_slot(self):
        import production_orchestrator as po

        context = self._context()
        with mock.patch(
            "publishing.live_publish_limit.get_reservation", return_value=None
        ), mock.patch(
            "publishing.live_caption_preflight.validate_preflight_context",
            return_value=self._preflight_result(context),
        ), mock.patch(
            "publishing.meta_business_suite_publisher.is_published",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.has_unresolved_attempt",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate",
            return_value={
                "success": False,
                "status": "FAILED",
                "error_code": "IDENTITY_NOT_VERIFIED",
                "publish_attempted": False,
            },
        ):
            result = po._publish(context)

        self.assertEqual(result["status"], "FAILED")
        self.assertFalse(result.get("retryable", False))
        self.assertIs(result.get("daily_slot_refunded"), True)
        self.assertNotIn("posts", context["state"].daily_usage("2026-11-26"))

    def test_transient_pre_publish_refusal_defers_and_refunds_slot(self):
        import production_orchestrator as po

        context = self._context()
        with mock.patch(
            "publishing.live_publish_limit.get_reservation", return_value=None
        ), mock.patch(
            "publishing.live_caption_preflight.validate_preflight_context",
            return_value=self._preflight_result(context),
        ), mock.patch(
            "publishing.meta_business_suite_publisher.is_published",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.has_unresolved_attempt",
            return_value=False,
        ), mock.patch(
            "automation_scheduler.should_publish", return_value=True
        ), mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate",
            return_value={
                "success": False,
                "status": "DEFERRED",
                "error_code": "APP_LAUNCH_FAILED",
                "publish_attempted": False,
                "retryable": True,
            },
        ):
            result = po._publish(context)

        self.assertEqual(result["status"], "DEFERRED")
        self.assertTrue(result["details"]["retryable"])
        self.assertIs(result.get("daily_slot_refunded"), True)
        self.assertNotIn("posts", context["state"].daily_usage("2026-11-26"))


class OfflinePreflightTests(unittest.TestCase):
    CONTENT = (
        "TREND ANGLE:\nVerified technology development.\n\n"
        "AUDIENCE INTEREST:\nIt affects practical AI decisions.\n\n"
        "HONEST HOOK:\nA verified development deserves attention.\n\n"
        "FACEBOOK CAPTION:\nA verified technology development explained.\n\n"
        "5 HASHTAGS:\n#AI #Technology #Innovation #Cybersecurity #Robotics\n\n"
        "IMAGE PROMPT:\nEditorial technology illustration, no logos.\n"
    )

    def setUp(self):
        import automation_policy
        from publishing import mbs_identity

        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.policy = automation_policy.default_policy()
        self.canonical_fingerprint = mbs_identity.expected_fingerprint()
        self.content_path = self.root / "content.md"
        self.content_path.write_text(self.CONTENT, encoding="utf-8")
        self.image_path = self.root / "image.png"
        Image.new("RGB", (2, 2), "white").save(self.image_path)
        self.image_bytes = self.image_path.read_bytes()
        self.caption_path = self.root / "caption.txt"
        self.caption_path.write_text("Verified caption", encoding="utf-8")
        self.store_path = self.root / "candidates.json"
        offline_candidate = {
            "candidate_id": "cand_a",
            "author": "@alice",
            "text": "A verified candidate for offline publication preflight.",
            "research_status": "COMPLETED",
            "research_candidate_id": "cand_a",
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
            "generated_content_path": str(self.content_path),
            "generated_image_path": str(self.image_path),
            "fingerprint": "fp:generic-content-fingerprint",
        }
        claim_digest = candidate_store.bind_candidate_claim(
            offline_candidate,
            require_complete=True,
        )
        report_path = self.root / "research.json"
        report_bytes = json.dumps({
            "candidate_id": "cand_a",
            "candidate_claim_sha256": claim_digest,
            "status": "completed",
            "sources": [],
        }, sort_keys=True).encode("utf-8")
        report_path.write_bytes(report_bytes)
        report_digest = hashlib.sha256(report_bytes).hexdigest()
        offline_candidate.update({
            "research_report": str(report_path),
            "research_report_sha256": report_digest,
            "evidence_verification": {
                "verdict": "VERIFIED_FOR_CONTENT",
                "candidate_claim_sha256": claim_digest,
                "research_report_sha256": report_digest,
            },
        })
        self.offline_candidate = offline_candidate
        self.store_path.write_text(
            json.dumps([offline_candidate]),
            encoding="utf-8",
        )
        capability_state_patch = mock.patch(
            "publishing.publication_capability.state_path_for",
            return_value=self.root / "publication_capabilities.json",
        )
        capability_state_patch.start()
        self.addCleanup(capability_state_patch.stop)
        caption_patch = mock.patch(
            "publishing.meta_business_suite_caption.select_caption",
            return_value={
                "success": True,
                "error_code": None,
                "caption": "Verified caption",
            },
        )
        caption_patch.start()
        self.addCleanup(caption_patch.stop)

    def _candidate(self):
        candidate = dict(self.offline_candidate)
        candidate["identity_evidence"] = {
            "fingerprint": "mbsid1:stale-pre-device-evidence",
            "screenshot": str(self.root / "missing-stale.png"),
            "hierarchy_xml": "<hierarchy/>",
            "captured_at": 1,
        }
        return candidate

    def _candidate_context(self):
        import production_orchestrator as po

        state = po.OrchestratorState(self.root / "state.json")
        shared = self.root / "socialai_cand_a.png"
        shared.write_bytes(self.image_bytes)
        state.record_stage(
            "cand_a", "export_media", "COMPLETED",
            output_refs={
                "shared_path": str(shared),
                "filename": shared.name,
                "dimensions": [2, 2],
            },
            output_hashes={
                "shared_image": hashlib.sha256(self.image_bytes).hexdigest()
            },
        )
        return {
            "candidate_id": "cand_a",
            "candidate_file": self.store_path,
            "candidate": self._candidate(),
            "policy": self.policy,
            "state": state,
            "env": {
                "PUBLISHING_ENABLED": "1",
                "PUBLISHING_DRY_RUN": "0",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            },
            "now": "2026-12-06T12:00:00+00:00",
        }

    def _validation_context(self):
        from publishing.live_caption_preflight import CandidatePreflightContext

        return CandidatePreflightContext(
            candidate_id="cand_a",
            candidate_store_path=self.store_path,
            content_path=self.content_path,
            image_path=self.image_path,
            expected_image_sha256=hashlib.sha256(self.image_bytes).hexdigest(),
            caption_path=self.caption_path,
            expected_caption_sha256=hashlib.sha256(
                self.caption_path.read_bytes()
            ).hexdigest(),
            destinations=tuple(self.policy["destinations"]),
            expected_fingerprint=self.canonical_fingerprint,
            identity_evidence={
                "screenshot": str(self.root / "missing-stale.png"),
                "hierarchy_xml": "<hierarchy/>",
                "captured_at": 1,
            },
            result_dir=self.root / "results",
        )

    def test_static_orchestrator_preflight_passes_without_device_evidence(self):
        import production_orchestrator as po
        from publishing.live_caption_preflight import validate_preflight_context

        context = self._candidate_context()
        with mock.patch(
            "publishing.live_caption_preflight.validate_preflight_context",
            wraps=validate_preflight_context,
        ) as validator, mock.patch(
            "android_control.capture_ui_hierarchy",
            side_effect=AssertionError("offline preflight touched the device"),
        ), mock.patch(
            "publishing.live_publish_limit.get_reservation", return_value=None
        ), mock.patch(
            "publishing.meta_business_suite_publisher.is_published",
            return_value=False,
        ), mock.patch(
            "publishing.meta_business_suite_publisher.has_unresolved_attempt",
            return_value=False,
        ), mock.patch(
            "automation_scheduler.should_publish", return_value=True
        ), mock.patch(
            "publishing.meta_business_suite_publisher.publish_candidate",
            return_value={"status": "PUBLISHED", "success": True},
        ), mock.patch(
            "publishing.meta_business_suite_publisher.build_publication_binding",
            return_value={
                "candidate_claim_sha256": "e" * 64,
                "candidate_store_sha256": "a" * 64,
                "caption_sha256": "b" * 64,
                "content_sha256": "c" * 64,
                "evidence_research_sha256": "d" * 64,
                "authorized_destinations": list(self.policy["destinations"]),
            },
        ), mock.patch(
            "publishing.publication_capability.issue_capability",
            return_value={
                "capability": "opaque-test-capability",
                "capability_id": "cap_test",
                "status": "ISSUED",
                "issued_at": "2026-12-06T12:00:00+00:00",
                "expires_at": "2026-12-06T12:01:00+00:00",
                "logical_day": "2026-12-06",
            },
        ):
            result = po._publish(context)

        self.assertEqual(result["status"], "PUBLISHED")
        validator.assert_called_once()
        self.assertIs(
            validator.call_args.kwargs["require_identity_evidence"], False
        )
        self.assertTrue(
            result["output_refs"]["preflight_validation"]["summary"]
        )

    def test_context_uses_canonical_mbs_fingerprint_not_content_fingerprint(self):
        import production_orchestrator as po

        context = self._candidate_context()
        built = po._build_preflight_context(
            context, context["candidate"], context["candidate_file"]
        )
        self.assertEqual(
            built.expected_fingerprint, self.canonical_fingerprint
        )
        self.assertNotEqual(
            built.expected_fingerprint, "fp:generic-content-fingerprint"
        )

    def test_identity_evidence_fingerprint_is_not_used_as_candidate_identity(self):
        import production_orchestrator as po

        context = self._candidate_context()
        built = po._build_preflight_context(
            context, context["candidate"], context["candidate_file"]
        )
        self.assertEqual(
            built.expected_fingerprint, self.canonical_fingerprint
        )
        self.assertNotEqual(
            built.expected_fingerprint,
            "mbsid1:stale-pre-device-evidence",
        )

    def test_explicit_mbs_identity_fingerprint_is_preserved(self):
        import production_orchestrator as po

        context = self._candidate_context()
        context["candidate"]["mbs_fingerprint"] = "mbsid1:explicit-identity"
        built = po._build_preflight_context(
            context, context["candidate"], context["candidate_file"]
        )
        self.assertEqual(
            built.expected_fingerprint, "mbsid1:explicit-identity"
        )

    def test_static_mode_keeps_hash_and_destination_gates_fail_closed(self):
        import production_orchestrator as po
        from publishing import live_caption_preflight as preflight

        context = self._validation_context()
        cases = (
            (
                {"expected_caption_sha256": "0" * 64},
                preflight.CAPTION_HASH_MISMATCH,
            ),
            (
                {"expected_image_sha256": "0" * 64},
                preflight.IMAGE_HASH_MISMATCH,
            ),
            (
                {"destinations": ("Randomly Wired", "someoneelse")},
                preflight.DESTINATION_NOT_AUTHORIZED,
            ),
        )
        for changes, expected_error in cases:
            with self.subTest(expected_error=expected_error):
                changed = context.__class__(
                    **{**context.__dict__, **changes}
                )
                validation = po._call_preflight_validator(
                    preflight.validate_preflight_context,
                    changed,
                    self.policy,
                    now=0,
                )
                self.assertFalse(validation["ok"])
                self.assertEqual(validation["error_code"], expected_error)

    def test_legacy_injected_validator_signature_remains_compatible(self):
        import production_orchestrator as po

        calls = []

        def legacy_validator(context, *, policy=None):
            calls.append((context, policy))
            return {"ok": True, "checks": []}

        context = self._validation_context()
        validation = po._call_preflight_validator(
            legacy_validator, context, self.policy, now=0
        )
        self.assertTrue(validation["ok"])
        self.assertEqual(calls, [(context, self.policy)])

    def test_publisher_still_requires_composer_and_review_identity(self):
        from publishing import meta_business_suite_publisher as publisher

        source = inspect.getsource(publisher._publish_candidate_flow)
        composer_call = source.index("composer_identity = verify_publish_identity(")
        caption_entry = source.index("caption_mod.enter_caption_in_composer(")
        composer_recheck = source.index(
            "composer_identity_after_caption = verify_publish_identity("
        )
        review_call = source.index("review_identity = verify_review_identity(")
        final_tap = source.index(
            "_execute_scoped_tap(\n            publish_control,"
        )

        self.assertLess(composer_call, caption_entry)
        self.assertLess(caption_entry, composer_recheck)
        self.assertLess(composer_recheck, review_call)
        self.assertLess(review_call, final_tap)
        self.assertIn('if not composer_identity.get("verified")', source)
        self.assertIn('if not review_identity.get("verified")', source)


class PublicationVerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def _context(self):
        return {"candidate_id": "cand_a"}

    def test_published_record_alone_is_not_sufficient_proof(self):
        import production_orchestrator as po

        with mock.patch(
            "publishing.meta_business_suite_publisher.load_publishing_records",
            return_value=[{
                "candidate_id": "cand_a",
                "status": "PUBLISHED",
                "post_reference": "123",
                "platforms": ["Facebook Page", "Instagram Business"],
            }],
        ), mock.patch(
            "publishing.publish_reconciliation.latest_for_candidate",
            return_value=None,
        ):
            result = po._verify_publication(self._context())
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["error_class"], "NO_RECONCILIATION_RECORD")

    def test_reconciled_both_destinations_completes_verification(self):
        import production_orchestrator as po

        record = {
            "candidate_id": "cand_a",
            "final_status": "RECONCILED",
            "post_reference": "123",
            "platforms": ["Facebook Page", "Instagram Business"],
            "destinations": [
                {"platform": "Facebook Page", "status": "VERIFIED"},
                {"platform": "Instagram Business", "status": "VERIFIED"},
            ],
            "transaction": {"status": "RECONCILED"},
            "reconciliation_id": "recon_1",
        }
        with mock.patch(
            "publishing.publish_reconciliation.latest_for_candidate",
            return_value=record,
        ), mock.patch(
            "publishing.publish_reconciliation.reconciliation_path_for",
            return_value=Path("/reconciliation.json"),
        ), mock.patch(
            "publishing.live_publish_limit.release_reconciled_reservation",
            return_value={"released": True, "checks": []},
        ):
            result = po._verify_publication(self._context())
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["output_refs"]["post_reference"], "123")
        self.assertEqual(result["output_refs"]["reconciliation_id"], "recon_1")

    def test_partial_reconciliation_blocks_verification(self):
        import production_orchestrator as po

        record = {
            "candidate_id": "cand_a",
            "final_status": "PARTIAL",
            "destinations": [
                {"platform": "Facebook Page", "status": "VERIFIED"},
                {"platform": "Instagram Business", "status": "UNKNOWN"},
            ],
            "transaction": {"status": "UNRECONCILED"},
        }
        with mock.patch(
            "publishing.publish_reconciliation.latest_for_candidate",
            return_value=record,
        ):
            result = po._verify_publication(self._context())
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["error_class"], "POST_VERIFICATION_INCOMPLETE")

    def test_scheduler_cycle_requires_reconciliation_gate(self):
        import automation_policy
        import production_orchestrator as po

        root = Path(self.temp.name)
        policy_path = root / "policy.json"
        automation_policy.create_default_policy(policy_path)
        env = dict(os.environ)
        env.update({
            "SOCIALAI_SCHEDULE_STATE_PATH": str(root / "scheduler.json"),
            "SOCIALAI_SCHEDULE_TZ": "UTC",
            "SOCIALAI_SCHEDULE_FALLBACK_TIMES": "00:00,23:59",
            "SOCIALAI_SCHEDULE_MIN_SEPARATION_MINUTES": "1",
        })
        with mock.patch(
            "publishing.publish_reconciliation.latest",
            return_value=None,
        ), mock.patch(
            "publishing.publish_reconciliation.scheduler_activation_gate",
            return_value={
                "allowed": False,
                "error_code": "RECONCILIATION_NOT_VERIFIED",
                "gates": [],
            },
        ), mock.patch.object(po, "run_cycle") as cycle:
            outcome = po.run_scheduled_cycle(
                day="2026-11-26", now="2026-11-26T12:00:00+00:00",
                env=env, policy_path=policy_path,
            )
        self.assertFalse(outcome["claimed"])
        self.assertEqual(outcome["error_code"], "RECONCILIATION_NOT_VERIFIED")
        cycle.assert_not_called()


class SchedulerFailureReportingTests(unittest.TestCase):
    def test_blocked_cycle_is_recorded_as_failed(self):
        import automation_policy
        import production_orchestrator as po

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            policy_path = root / "policy.json"
            automation_policy.create_default_policy(policy_path)
            state_path = root / "scheduler.json"
            env = dict(os.environ)
            env.update({
                "SOCIALAI_SCHEDULE_STATE_PATH": str(state_path),
                "SOCIALAI_SCHEDULE_TZ": "UTC",
                "SOCIALAI_SCHEDULE_FALLBACK_TIMES": "00:00,23:59",
                "SOCIALAI_SCHEDULE_MIN_SEPARATION_MINUTES": "1",
            })
            now = "2026-11-26T09:05:00+00:00"
            with mock.patch.object(
                po, "run_cycle", lambda **kwargs: {"status": "BLOCKED"}
            ), mock.patch(
                "publishing.publish_reconciliation.scheduler_activation_gate",
                return_value={"allowed": True, "error_code": None, "gates": []},
            ):
                outcome = po.run_scheduled_cycle(
                    day="2026-11-26", now=now, env=env,
                    policy_path=policy_path,
                    cycle_kwargs={"policy_path": policy_path},
                    require_claim_authorization=False,
                )
            self.assertTrue(outcome["claimed"])
            state = json.loads(state_path.read_text(encoding="utf-8"))
            run = state["runs"][outcome["run_id"]]
            self.assertEqual(run["status"], automation_scheduler.STATUS_FAILED)


class ExportMediaTests(unittest.TestCase):
    def _context(self, root, image_path):
        store = root / "captured_posts.json"
        store.write_text(json.dumps([
            {
                "candidate_id": "cand_a",
                "generated_image_path": str(image_path),
            }
        ]), encoding="utf-8")
        return {
            "candidate_id": "cand_a",
            "candidate_file": store,
        }

    def test_export_index_and_identity_gate_passes_with_exact_metadata(self):
        import production_orchestrator as po
        import media_indexer

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            image = root / "private.png"
            image.write_bytes(b"not-a-real-image")
            shared = root / "socialai_cand_a.png"
            shared.write_bytes(b"not-a-real-image")
            exported = {
                "ok": True,
                "private_path": str(image),
                "shared_path": str(shared),
                "sha256": "abc123",
                "width": 1024,
                "height": 1024,
                "error": None,
            }
            with mock.patch.object(
                po.shared_image_export_module, "export_shared_image",
                return_value=exported,
            ) if hasattr(po, "shared_image_export_module") else mock.patch(
                "shared_image_export.export_shared_image", return_value=exported
            ), mock.patch(
                "media_indexer.index_and_verify",
                return_value=(media_indexer.STATUS_INDEXED, {"row": 1}),
            ), mock.patch(
                "mbs_media_picker.verify_shared_image",
                return_value=(True, {"sha256": "abc123"}, None),
            ):
                result = po._export_media(self._context(root, image))
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["output_hashes"], {"shared_image": "abc123"})
        self.assertEqual(result["output_refs"]["filename"], shared.name)

    def test_media_index_failure_blocks_publish_gate(self):
        import production_orchestrator as po
        import media_indexer

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            image = root / "private.png"
            image.write_bytes(b"x")
            exported = {
                "ok": True,
                "private_path": str(image),
                "shared_path": str(root / "shared.png"),
                "sha256": "abc123",
                "width": 1,
                "height": 1,
                "error": None,
            }
            with mock.patch(
                "shared_image_export.export_shared_image", return_value=exported
            ), mock.patch(
                "media_indexer.index_and_verify",
                return_value=(media_indexer.STATUS_FAILED, {}),
            ), mock.patch(
                "mbs_media_picker.verify_shared_image"
            ) as verify:
                result = po._export_media(self._context(root, image))
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error_class"], media_indexer.STATUS_FAILED)
        verify.assert_not_called()


class AttachmentIdentityTests(unittest.TestCase):
    def test_picker_match_requires_exact_exported_filename(self):
        from publishing import meta_business_suite_attachment as attachment

        words = [{
            "text": "socialai_cand_a.png",
            "left": 10,
            "top": 20,
            "width": 100,
            "height": 30,
            "confidence": 90.0,
        }]
        identity = {
            "filename": "socialai_cand_a.png",
            "sha256": "a" * 64,
            "dimensions": [1024, 1024],
        }
        matched = attachment.find_generated_image_in_picker(
            words, {}, "/unused/private.png", identity
        )
        self.assertIsNotNone(matched)
        self.assertEqual(matched["marker"], "exported_image_identity")

        wrong = dict(identity, filename="other.png")
        self.assertIsNone(
            attachment.find_generated_image_in_picker(
                words, {}, "/unused/private.png", wrong
            )
        )


if __name__ == "__main__":
    unittest.main()
