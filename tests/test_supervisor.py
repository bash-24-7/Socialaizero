"""TDD coverage for the single-instance Termux supervisor.

Every durable path is a temporary directory and the cycle function is a fake.
No production scheduler state, device action or live publication is used.
"""

import json
import os
import tempfile
import threading
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import automation_policy
import automation_scheduler as scheduler
import supervisor as sup


NOW = datetime(2026, 11, 29, 7, 0, tzinfo=timezone.utc)
SECRET_ONE = "SUPER_SECRET_TEST_VALUE_12345"
SECRET_TWO = "ANOTHER_SECRET_TEST_VALUE_67890"


def _run(run_id, scheduled_at, day="2026-11-29"):
    return {
        "run_id": run_id,
        "day": day,
        "session_id": run_id.split("-")[1] if "-" in run_id else "sg",
        "scheduled_at": scheduled_at,
        "status": "PLANNED",
    }


class FakeScheduler:
    """Minimal scheduler seam: records calls, never touches durable state."""

    def __init__(self, due=None):
        self.due = list(due or [])
        self.next_calls = []
        self.recoveries = []

    def next_due_runs(self, **kwargs):
        self.next_calls.append(kwargs)
        return [dict(item) for item in self.due]

    def recover_missed(self, **kwargs):
        self.recoveries.append(kwargs)
        return []


class FakeDeviceGate:
    """Records wake/readiness calls; never touches a device."""

    def __init__(self, *, ok=True, error_code=None, status="DEVICE_READY"):
        self.ok = ok
        self.error_code = error_code
        self.status = status
        self.prepare_calls = []
        self.restore_calls = 0

    def prepare(self, **kwargs):
        self.prepare_calls.append(kwargs)
        return {
            "ok": self.ok,
            "status": self.status,
            "error_code": self.error_code,
            "checks": {"display": {"ok": self.ok}},
            "actions": {"wake_attempted": True},
        }

    def restore(self):
        self.restore_calls += 1
        return {"restored": True}

    def restore_orphaned_timeout(self):
        return {"restored": False, "reason": "NO_STATE"}


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.heartbeat = self.root / "heartbeat.json"
        self.lock = self.root / "supervisor.lock"
        self.state = self.root / "scheduler.json"
        self.env = {
            "SOCIALAI_SCHEDULE_STATE_PATH": str(self.state),
            "SOCIALAI_SCHEDULE_TZ": "UTC",
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "1",
            "GEMINI_API_KEY": SECRET_ONE,
            "CLOUDFLARE_API_TOKEN": SECRET_TWO,
        }
        self.calls = []
        self.cycle_result = {"status": "COMPLETED"}

        def fake_cycle(**kwargs):
            self.calls.append(kwargs)
            return dict(self.cycle_result)

        self.cycle = fake_cycle
        self.scheduler = FakeScheduler()
        self.device_gate = FakeDeviceGate()

    def _make(self, **kwargs):
        defaults = dict(
            env=self.env,
            cycle_fn=self.cycle,
            scheduler=self.scheduler,
            heartbeat_path=self.heartbeat,
            lock_path=self.lock,
            state_path=self.state,
            boot_id="boot-A",
            now_fn=lambda: NOW,
            poll_interval_seconds=1,
            startup_grace_seconds=0,
            min_cycle_interval_seconds=0,
            device_gate=self.device_gate,
        )
        defaults.update(kwargs)
        return sup.Supervisor(**defaults)

    def _heartbeat(self):
        return json.loads(self.heartbeat.read_text(encoding="utf-8"))

    def test_startup_never_executes_already_past_runs(self):
        self.scheduler.due = [_run("past", "2026-11-29T01:00:00+00:00")]
        sv = self._make()
        started = sv.start()
        self.assertTrue(started["started"])
        sv.poll(now=NOW + timedelta(minutes=1))
        sv.shutdown()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.device_gate.prepare_calls, [])
        hb = self._heartbeat()
        self.assertEqual(hb["cycles_executed"], 0)
        self.assertEqual(hb["status"], "STOPPED")
        self.assertEqual(hb["startup_at"], NOW.isoformat())

    def test_startup_grace_delays_even_newly_due_runs(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        sv = self._make(startup_grace_seconds=120)
        sv.start()
        sv.poll(now=NOW + timedelta(seconds=30))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.device_gate.prepare_calls, [])
        sv.poll(now=NOW + timedelta(minutes=3))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0]["run_id"], run["run_id"])
        sv.shutdown()

    def test_due_run_executes_once_with_targeted_run_id(self):
        run = _run("20261129-nyc-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        sv = self._make()
        sv.start()
        action = sv.poll(now=NOW + timedelta(minutes=1))
        sv.shutdown()
        self.assertEqual(action["run_id"], run["run_id"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0]["run_id"], run["run_id"])
        self.assertEqual(self.calls[0]["day"], run["day"])
        self.assertEqual(self.calls[0]["env"]["PUBLISHING_DRY_RUN"], "1")
        hb = self._heartbeat()
        self.assertEqual(hb["last_run_id"], run["run_id"])
        self.assertEqual(hb["cycles_executed"], 1)

    def test_no_due_trigger_never_wakes_device(self):
        self.scheduler.due = []
        sv = self._make()
        sv.start()
        action = sv.poll(now=NOW + timedelta(minutes=1))
        sv.shutdown()
        self.assertEqual(action, {"status": "NO_ELIGIBLE_RUN"})
        self.assertEqual(self.device_gate.prepare_calls, [])

    def test_one_due_run_wakes_device_once(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        sv = self._make()
        sv.start()
        sv.poll(now=NOW + timedelta(minutes=1))
        sv.shutdown()
        self.assertEqual(len(self.device_gate.prepare_calls), 1)
        self.assertEqual(
            self.device_gate.prepare_calls[0]["run_id"], run["run_id"]
        )
        self.assertEqual(self.device_gate.restore_calls, 1)

    def test_single_instance_blocks_second_supervisor(self):
        first = self._make()
        self.assertTrue(first.start()["started"])
        second_gate = FakeDeviceGate()
        second = self._make(device_gate=second_gate)
        result = second.start()
        self.assertFalse(result["started"])
        self.assertEqual(result["error_code"], sup.ERROR_ALREADY_RUNNING)
        original = self._heartbeat()["instance_id"]
        self.assertEqual(result["heartbeat"]["instance_id"], original)
        self.assertEqual(second_gate.prepare_calls, [])
        first.shutdown()

    def test_graceful_shutdown_releases_lock_for_restart(self):
        stop = threading.Event()
        sv = self._make()
        sv.start()
        stop.set()
        sv.run_forever(stop_event=stop, max_polls=3)
        hb = self._heartbeat()
        self.assertEqual(hb["status"], "STOPPED")
        self.assertIsNotNone(hb["stopped_at"])
        restarted = self._make()
        self.assertTrue(restarted.start()["started"])
        restarted.shutdown()

    def test_stop_during_cycle_waits_and_then_shuts_down(self):
        stop = threading.Event()
        original = self.cycle

        def stopping_cycle(**kwargs):
            stop.set()
            return original(**kwargs)

        self.cycle = stopping_cycle
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        sv = self._make(
            cycle_fn=self.cycle,
            now_fn=lambda: NOW + timedelta(minutes=5),
        )
        sv.start(now=NOW)
        sv.run_forever(stop_event=stop, max_polls=3)
        self.assertEqual(len(self.calls), 1)
        hb = self._heartbeat()
        self.assertEqual(hb["status"], "STOPPED")
        self.assertEqual(hb["last_run_id"], run["run_id"])

    def test_reboot_recovery_records_prior_instance_without_catchup(self):
        stale = {
            "schema_version": 1,
            "instance_id": "old-instance",
            "pid": 99999999,
            "boot_id": "boot-old",
            "status": "RUNNING",
            "started_at": "2026-11-28T01:00:00+00:00",
            "last_heartbeat_at": "2026-11-28T09:00:00+00:00",
            "startup_at": "2026-11-28T01:00:00+00:00",
        }
        self.heartbeat.write_text(json.dumps(stale), encoding="utf-8")
        self.scheduler.due = [_run("old-past", "2026-11-28T09:00:00+00:00")]
        sv = self._make()
        sv.start()
        sv.poll(now=NOW + timedelta(minutes=1))
        sv.shutdown()
        hb = self._heartbeat()
        self.assertEqual(hb["recovered_from"]["instance_id"], "old-instance")
        self.assertEqual(hb["recovered_from"]["boot_id"], "boot-old")
        self.assertIn(hb["recovered_from"]["reason"],
                      ("BOOT_ID_CHANGED", "PROCESS_EXIT", "STALE_HEARTBEAT"))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.device_gate.prepare_calls, [])
        self.assertEqual(len(self.scheduler.recoveries), 1)
        self.assertEqual(self.scheduler.recoveries[0]["now"], NOW.isoformat())

    def test_probe_only_never_invokes_cycle(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        sv = self._make(probe_only=True)
        sv.start()
        action = sv.poll(now=NOW + timedelta(minutes=1))
        sv.shutdown()
        self.assertEqual(self.calls, [])
        self.assertEqual(action["would_execute"], run["run_id"])
        hb = self._heartbeat()
        self.assertEqual(hb["cycles_executed"], 0)
        self.assertEqual(hb["last_would_execute"], run["run_id"])

    def test_probe_device_prepares_device_but_never_cycles(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        sv = self._make(probe_only=True, probe_device=True)
        sv.start()
        action = sv.poll(now=NOW + timedelta(minutes=1))
        sv.shutdown()
        self.assertEqual(self.calls, [])
        self.assertEqual(action["would_execute"], run["run_id"])
        self.assertEqual(len(self.device_gate.prepare_calls), 1)

    def test_readiness_failure_preserves_publication_quota(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        gate = FakeDeviceGate(ok=False, error_code="AUTOX_UNAVAILABLE")
        sv = self._make(device_gate=gate)
        sv.start()
        action = sv.poll(now=NOW + timedelta(minutes=1))
        sv.shutdown()
        self.assertEqual(self.calls, [])
        self.assertEqual(action["status"], "DEVICE_DEFERRED")
        hb = self._heartbeat()
        self.assertEqual(hb["cycles_executed"], 0)
        self.assertEqual(hb["last_readiness"]["error_code"],
                         "AUTOX_UNAVAILABLE")
        self.assertEqual(
            hb["device_deferrals"][run["run_id"]]["attempts"], 1
        )

    def test_uncertain_cycle_is_never_replayed(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        self.cycle_result = {"status": "UNCERTAIN", "error_code": "UNCERTAIN"}
        sv = self._make()
        sv.start()
        sv.poll(now=NOW + timedelta(minutes=1))
        sv.poll(now=NOW + timedelta(minutes=2))
        sv.shutdown()
        self.assertEqual(len(self.calls), 1)
        hb = self._heartbeat()
        self.assertEqual(hb["uncertain_runs"], [run["run_id"]])

    def test_restore_runs_when_cycle_raises(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        sv = self._make()

        def raising_cycle(**kwargs):
            raise RuntimeError("fake cycle failure")

        sv.cycle_fn = raising_cycle
        sv.start()
        with self.assertRaises(RuntimeError):
            sv.poll(now=NOW + timedelta(minutes=1))
        self.assertEqual(self.device_gate.restore_calls, 1)
        sv.shutdown()

    def test_run_forever_exception_still_stops_heartbeat_and_releases_lock(self):
        sv = self._make()
        sv.start()
        with mock.patch.object(
            sv, "poll", side_effect=RuntimeError("poll failure")
        ):
            with self.assertRaisesRegex(RuntimeError, "poll failure"):
                sv.run_forever(max_polls=1)
        hb = self._heartbeat()
        self.assertEqual(hb["status"], "STOPPED")
        self.assertIsNotNone(hb["stopped_at"])
        restarted = self._make()
        self.assertTrue(restarted.start()["started"])
        restarted.shutdown()

    def test_secrets_are_never_written_to_heartbeat_or_report(self):
        self.cycle_result = {
            "status": "COMPLETED",
            "secret": SECRET_ONE,
            "token": SECRET_TWO,
        }
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        sv = self._make()
        sv.start()
        sv.poll(now=NOW + timedelta(minutes=1))
        sv.shutdown()
        artifacts = self.heartbeat.read_text(encoding="utf-8") + json.dumps(
            sv.report()
        )
        self.assertNotIn(SECRET_ONE, artifacts)
        self.assertNotIn(SECRET_TWO, artifacts)

    def test_nested_failure_summary_is_retained_and_redacted(self):
        self.cycle_result = {
            "status": "BLOCKED",
            "error_code": "PUBLISH_BLOCKED",
            "result": {
                "status": "FAILED",
                "error_class": "PublicationError",
                "error_code": SECRET_ONE,
                "candidate_id": "cand_1234",
            },
            "gates": [
                {
                    "gate": "live_publish_config",
                    "status": "FAIL",
                    "error_code": "LIVE_CONFIG_INVALID",
                }
            ],
        }
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        sv = self._make()
        sv.start()
        sv.poll(now=NOW + timedelta(minutes=1))
        sv.shutdown()
        hb = self._heartbeat()
        safe = hb["last_cycle_result"]
        self.assertEqual(safe["error_code"], "PUBLISH_BLOCKED")
        self.assertEqual(safe["result"]["error_class"], "PublicationError")
        self.assertEqual(safe["result"]["error_code"], "[REDACTED]")
        self.assertEqual(safe["result"]["candidate_id"], "cand_1234")
        self.assertEqual(safe["gates"][0]["gate"], "live_publish_config")
        self.assertNotIn(SECRET_ONE, json.dumps(hb))

    def test_live_marker_authorizes_exactly_one_cycle_and_is_cleared(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        self.env["SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"] = "1"
        sv = self._make()
        sv.start()
        sv.poll(now=NOW + timedelta(minutes=1))
        sv.poll(now=NOW + timedelta(minutes=2))
        sv.shutdown()

        self.assertEqual(len(self.calls), 2)
        self.assertEqual(
            self.calls[0]["env"]["SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"], "1"
        )
        self.assertEqual(
            self.calls[1]["env"]["SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"], ""
        )
        self.assertNotIn("SOCIALAI_LIVE_PUBLISHING_AUTHORIZED", sv.env)
        artifacts = self.heartbeat.read_text(encoding="utf-8") + json.dumps(
            sv.report()
        )
        self.assertNotIn("SOCIALAI_LIVE_PUBLISHING_AUTHORIZED", artifacts)

    def test_live_marker_is_cleared_when_cycle_raises(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        self.env["SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"] = "1"
        attempts = []

        def raising_cycle(**kwargs):
            attempts.append(kwargs)
            raise RuntimeError("fake cycle failure")

        sv = self._make(cycle_fn=raising_cycle)
        sv.start()
        with self.assertRaises(RuntimeError):
            sv.poll(now=NOW + timedelta(minutes=1))
        self.assertEqual(
            attempts[0]["env"]["SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"], "1"
        )
        self.assertNotIn("SOCIALAI_LIVE_PUBLISHING_AUTHORIZED", sv.env)

        sv.cycle_fn = self.cycle
        sv.poll(now=NOW + timedelta(minutes=2))
        sv.shutdown()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(
            self.calls[0]["env"]["SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"], ""
        )

    def test_ambient_marker_cannot_reauthorize_a_later_cycle(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        sv = self._make()
        with mock.patch.dict(
            os.environ,
            {"SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
            clear=False,
        ):
            sv.start()
            sv.poll(now=NOW + timedelta(minutes=1))
            sv.poll(now=NOW + timedelta(minutes=2))
        sv.shutdown()
        self.assertEqual(
            self.calls[0]["env"]["SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"], ""
        )
        self.assertEqual(
            self.calls[1]["env"]["SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"], ""
        )

    def test_malformed_live_marker_does_not_authorize_a_cycle(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        self.env["SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"] = " 1 "
        sv = self._make()
        sv.start()
        sv.poll(now=NOW + timedelta(minutes=1))
        sv.shutdown()

        self.assertEqual(len(self.calls), 1)
        self.assertEqual(
            self.calls[0]["env"]["SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"], ""
        )
        self.assertNotIn("SOCIALAI_LIVE_PUBLISHING_AUTHORIZED", sv.env)

    def test_probe_only_never_executes_or_reports_live_marker(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        self.env["SOCIALAI_LIVE_PUBLISHING_AUTHORIZED"] = "1"
        sv = self._make(probe_only=True)
        sv.start()
        sv.poll(now=NOW + timedelta(minutes=1))
        sv.shutdown()

        self.assertEqual(self.calls, [])
        artifacts = self.heartbeat.read_text(encoding="utf-8") + json.dumps(
            sv.report()
        )
        self.assertNotIn("SOCIALAI_LIVE_PUBLISHING_AUTHORIZED", artifacts)

    def test_claim_capability_is_consumed_after_one_cycle(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        sv = self._make()
        sv.start()
        sv.poll(now=NOW + timedelta(minutes=1))
        sv.shutdown()

        capability = self.calls[0]["claim_authorization"]
        self.assertIsNotNone(capability)
        self.assertFalse(scheduler.consume_claim_authorization(capability))

    def test_cycle_result_cannot_persist_live_marker_or_capability_material(self):
        self.cycle_result = {
            "status": "BLOCKED",
            "error_code": "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED=1",
            "error_class": "ClaimAuthorization(<registered>)",
        }
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        sv = self._make()
        sv.start()
        sv.poll(now=NOW + timedelta(minutes=1))
        sv.shutdown()

        artifacts = self.heartbeat.read_text(encoding="utf-8") + json.dumps(
            sv.report()
        )
        self.assertNotIn("SOCIALAI_LIVE_PUBLISHING_AUTHORIZED", artifacts)
        self.assertNotIn("ClaimAuthorization", artifacts)

    def test_min_cycle_interval_prevents_burst(self):
        runs = [
            _run("20261129-sg-s1", "2026-11-29T07:01:00+00:00"),
            _run("20261129-lon-s1", "2026-11-29T07:02:00+00:00"),
        ]
        self.scheduler.due = runs
        sv = self._make(min_cycle_interval_seconds=3600)
        sv.start()
        sv.poll(now=NOW + timedelta(minutes=1))
        sv.poll(now=NOW + timedelta(minutes=2))
        sv.shutdown()
        self.assertEqual(len(self.calls), 1)


    def test_device_gate_init_failure_does_not_mask_original_error(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        sv = self._make()

        def failing_gate():
            raise RuntimeError("gate init failed")

        sv._ensure_device_gate = failing_gate
        sv.start()
        try:
            with self.assertRaisesRegex(RuntimeError, "gate init failed"):
                sv.poll(now=NOW + timedelta(minutes=1))
        finally:
            sv.shutdown()

    def test_workflow_lock_blocks_parallel_ui_workflow(self):
        run = _run("20261129-lon-s1", "2026-11-29T07:01:00+00:00")
        self.scheduler.due = [run]
        sv = self._make()
        sv.start()
        held = threading.Event()
        release = threading.Event()

        def holding_cycle(**kwargs):
            held.set()
            release.wait(timeout=5)
            return {"status": "COMPLETED"}

        sv.cycle_fn = holding_cycle
        worker = threading.Thread(
            target=lambda: sv.poll(now=NOW + timedelta(minutes=1))
        )
        worker.start()
        self.assertTrue(held.wait(timeout=5))
        action = sv.poll(now=NOW + timedelta(minutes=1))
        self.assertEqual(action["status"], sup.ERROR_WORKFLOW_ACTIVE)
        release.set()
        worker.join(timeout=5)
        sv.shutdown()
        self.assertFalse(worker.is_alive())

    def test_legacy_cycle_typeerror_never_retries_without_authorization(self):
        """A cycle_fn that rejects claim_authorization is blocked, not retried
        with the supervisor capability stripped (reviewer finding)."""
        self.scheduler.due = [_run("20261129-sg-s1", "2026-11-29T07:01:00+00:00")]
        attempts = []

        def legacy_cycle(**kwargs):
            attempts.append(kwargs)
            if "claim_authorization" in kwargs:
                raise TypeError(
                    "legacy_cycle() got an unexpected keyword argument "
                    "'claim_authorization'"
                )
            raise AssertionError("legacy cycle executed without authorization")

        sv = self._make(cycle_fn=legacy_cycle)
        sv.start(now=NOW)
        result = sv.poll(now=NOW + timedelta(minutes=2))
        sv.shutdown()

        self.assertEqual(len(attempts), 1, attempts)
        self.assertIn("claim_authorization", attempts[0])
        self.assertEqual(result["status"], "EXECUTED")
        self.assertEqual(result["result"]["status"], "BLOCKED")
        self.assertEqual(
            result["result"]["error_code"],
            "CLAIM_AUTHORIZATION_UNSUPPORTED_CYCLE_FN",
        )
        hb = self._heartbeat()
        self.assertEqual(hb["cycles_executed"], 0)
        self.assertEqual(
            hb["last_cycle_result"]["error_code"],
            "CLAIM_AUTHORIZATION_UNSUPPORTED_CYCLE_FN",
        )
        self.assertNotIn("SUPER_SECRET_TEST_VALUE_12345", json.dumps(result))
        self.assertNotIn("ANOTHER_SECRET_TEST_VALUE_67890", json.dumps(result))

class DiagnosticCliTests(unittest.TestCase):
    def test_stop_does_not_signal_recycled_pid(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            heartbeat = root / "heartbeat.json"
            report = root / "report.json"
            heartbeat.write_text(json.dumps({
                "status": "RUNNING",
                "pid": os.getpid(),
            }), encoding="utf-8")
            with mock.patch.object(
                sup, "_pid_is_supervisor", return_value=False
            ), mock.patch.object(sup.os, "kill") as kill:
                code = sup.main([
                    "--stop",
                    "--heartbeat-path", str(heartbeat),
                    "--report-path", str(report),
                ])
            kill.assert_not_called()
            self.assertEqual(code, 0)
            payload = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "NOT_RUNNING")


class RealSchedulerIsolatedTests(unittest.TestCase):
    """Uses the real scheduler module, but only with temp state and no cycle."""

    def test_real_due_runs_are_filtered_by_startup_time(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            state = root / "scheduler.json"
            env = {
                "SOCIALAI_SCHEDULE_STATE_PATH": str(state),
                "SOCIALAI_SCHEDULE_TZ": "UTC",
            }
            scheduler.configure_sessions(state_path=state, env=env)
            day = date(2026, 11, 29)
            scheduler.plan_sessions(day=day, post_target=3, state_path=state, env=env)
            calls = []
            sv = sup.Supervisor(
                env=env,
                cycle_fn=lambda **kwargs: calls.append(kwargs),
                scheduler=scheduler,
                heartbeat_path=root / "heartbeat.json",
                lock_path=root / "supervisor.lock",
                state_path=state,
                boot_id="boot-real",
                now_fn=lambda: datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc),
                poll_interval_seconds=1,
                startup_grace_seconds=0,
                min_cycle_interval_seconds=0,
                probe_only=True,
                device_gate=FakeDeviceGate(),
            )
            sv.start()
            action = sv.poll(
                now=datetime(2026, 11, 29, 10, 1, tzinfo=timezone.utc)
            )
            sv.shutdown()
            self.assertEqual(calls, [])
            self.assertEqual(action, {"status": "NO_ELIGIBLE_RUN"})
            hb = json.loads((root / "heartbeat.json").read_text(encoding="utf-8"))
            self.assertEqual(hb["cycles_executed"], 0)


class RunIdTargetingTests(unittest.TestCase):
    def test_scheduled_cycle_can_target_one_specific_run(self):
        import production_orchestrator as po

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            state_path = root / "scheduler.json"
            policy_path = root / "policy.json"
            automation_policy.create_default_policy(policy_path)
            import automation_sessions
            env = {
                "SOCIALAI_SCHEDULE_STATE_PATH": str(state_path),
                "SOCIALAI_SCHEDULE_TZ": "UTC",
                "SOCIALAI_SCHEDULE_FALLBACK_TIMES": "00:00,23:59",
                "SOCIALAI_SCHEDULE_MIN_SEPARATION_MINUTES": "1",
                "SOCIALAI_SCHEDULE_SESSIONS": json.dumps(
                    automation_sessions.default_sessions()
                ),
            }
            day = "2026-11-26"
            # Within recovery grace so the target run is due but not missed.
            now = day + "T09:05:00+00:00"
            calls = []

            def fake_cycle(**kwargs):
                calls.append(kwargs)
                return {"status": "COMPLETED"}

            with mock.patch.object(po, "run_cycle", fake_cycle), mock.patch(
                "publishing.publish_reconciliation.scheduler_activation_gate",
                return_value={"allowed": True, "error_code": None, "gates": []},
            ):
                outcome = po.run_scheduled_cycle(
                    day=day, now=now, env=env, policy_path=policy_path,
                    run_id="20261126-lon-s1",
                    require_claim_authorization=False,
                )
            self.assertTrue(outcome["claimed"])
            self.assertEqual(outcome["run_id"], "20261126-lon-s1")
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["cycle_key"], "20261126-lon-s1")


if __name__ == "__main__":
    unittest.main()
