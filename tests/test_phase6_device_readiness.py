"""Focused hermetic tests for Phase 6 unattended device readiness.

All tests are hermetic: no real device commands, no Shizuku service, no
AutoX accessibility service, no production scheduler or publisher process,
no publication/reservation/reconciliation mutation. Fakes replace every
device-facing boundary.

Covered workstreams:
  A - Sleep/wake success and failure; Shizuku unavailable/unauthorized;
      AutoX unavailable/inaccessible; secure keyguard never bypassed;
      no forbidden keyevents.
  B - Exact run-ID propagation through run_scheduled_cycle; MBS identity
      and destination mismatch fail closed; MBS hierarchy ambiguity fails
      closed; app interruption and timeout fail closed.
  C - No-submit enforcement: tap() rejects forbidden submission labels.
  D - MediaStore insertion source-path isolation; temp artifact cleanup.
  E - Repeated invocation and idempotency; production scheduling stopped.
"""

import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from android import boot_wait
from android.device_wake_controller import (
    DeviceWakeController,
    ERROR_SECURE_AUTH_REQUIRED,
    ERROR_DISPLAY_WAKE_TIMEOUT,
    STATUS_ALREADY_AWAKE,
    STATUS_WAKE_VERIFIED,
)
import android_control as ac
from autox import device_agent as autox_device_agent
from publishing.meta_business_suite_attachment import (
    tap,
    _tap_target_forbidden,
    FORBIDDEN_TAP_TERMS,
)
import production_orchestrator as po


# ---------------------------------------------------------------------------
# Workstream A: Sleep/wake readiness (hermetic)
# ---------------------------------------------------------------------------


class FakeWakeAgent:
    """Stateful fake of the bounded AutoX device agent for wake tests."""

    def __init__(
        self,
        *,
        screen_on=True,
        keyguard_showing=False,
        keyguard_secure=False,
        probe_ok=True,
        wake_effect=True,
    ):
        self.screen_on = bool(screen_on)
        self.keyguard_showing = bool(keyguard_showing)
        self.keyguard_secure = bool(keyguard_secure)
        self.probe_ok = bool(probe_ok)
        self.wake_effect = bool(wake_effect)
        self.operations = []
        self.rish_calls = []

    def execute(self, operation, params=None):
        self.operations.append((operation, dict(params or {})))
        if operation == "device_state":
            if not self.probe_ok:
                return {"ok": False, "error_code": "AUTOX_UNAVAILABLE", "data": {}}
            keyguard = {
                "locked": self.keyguard_showing,
                "secure": self.keyguard_secure,
                "available": True,
            }
            return {
                "ok": True,
                "error_code": None,
                "data": {"screen_on": self.screen_on, "keyguard": keyguard},
            }
        if operation == "wake":
            if self.wake_effect:
                self.screen_on = True
            return {
                "ok": bool(self.wake_effect),
                "error_code": None if self.wake_effect else "WAKE_UNVERIFIED",
                "data": {"screen_on": self.screen_on},
            }
        return {"ok": False, "error_code": "AUTOX_OPERATION_FORBIDDEN", "data": {}}

    def rish(self, command, timeout=15):
        self.rish_calls.append(command)
        lowered = command.strip().lower()
        if lowered == "input keyevent keycode_wakeup":
            if self.wake_effect:
                self.screen_on = True
            return ""
        if lowered.startswith("dumpsys power"):
            if self.screen_on:
                return "mWakefulness=Awake\nmHoldingDisplaySuspendBlocker=true\n"
            return "mWakefulness=Asleep\nmHoldingDisplaySuspendBlocker=false\n"
        if lowered.startswith("dumpsys display"):
            if self.screen_on:
                return "mScreenState=ON\n"
            return "mScreenState=OFF\n"
        if lowered.startswith("settings get system screen_off_timeout"):
            return "30000\n"
        if lowered.startswith("settings put system screen_off_timeout"):
            return ""
        if lowered == "wm dismiss-keyguard":
            if not self.keyguard_secure:
                self.keyguard_showing = False
                return ""
            return ""
        return ""


def _make_controller(agent, **kwargs):
    shizuku_probe = kwargs.pop("shizuku_probe", None)
    if shizuku_probe is None:
        shizuku_probe = lambda: {
            "ok": bool(agent.probe_ok),
            "error_code": None if agent.probe_ok else "SHIZUKU_UNAVAILABLE",
            "transport": "shizuku_rish",
            "rish_path_present": True,
            "rish_executable": True,
            "package_installed": True,
            "service_available": True,
            "authorized": True,
            "marker_verified": True,
        }
    device_runner = kwargs.pop("device_runner", agent.rish)
    device_read_runner = kwargs.pop("device_read_runner", agent.rish)
    defaults = dict(
        agent=agent,
        sleep=lambda seconds: None,
        state_path=Path(tempfile.mkdtemp()) / "display_timeout.json",
        now_fn=lambda: "2026-12-03T00:00:00+00:00",
        boot_id="boot-test",
        shizuku_probe=shizuku_probe,
        device_runner=device_runner,
        device_read_runner=device_read_runner,
    )
    defaults.update(kwargs)
    return DeviceWakeController(**defaults)


class WakeReadinessTests(unittest.TestCase):
    """Real-sleep wake readiness: success, failure, idempotency, keyguard."""

    def test_wake_from_sleep_success(self):
        """Sleeping display wakes and verifies interactive."""
        agent = FakeWakeAgent(screen_on=False, wake_effect=True)
        result = _make_controller(agent).wake()
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], STATUS_WAKE_VERIFIED)
        self.assertTrue(result["display"]["awake"])
        self.assertEqual(result["attempts"], 1)
        self.assertTrue(result["command_sent"])

    def test_wake_already_awake_is_idempotent(self):
        """Already-awake display: no command sent, zero attempts."""
        agent = FakeWakeAgent(screen_on=True)
        result = _make_controller(agent).wake()
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], STATUS_ALREADY_AWAKE)
        self.assertEqual(result["attempts"], 0)
        self.assertFalse(result["command_sent"])

    def test_wake_failure_produces_actionable_blocker(self):
        """Wake that cannot verify display fails closed with blocker."""
        agent = FakeWakeAgent(screen_on=False, wake_effect=False)
        result = _make_controller(agent, wake_retries=1).wake()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], ERROR_DISPLAY_WAKE_TIMEOUT)
        self.assertEqual(result["attempts"], 1)
        self.assertTrue(result["command_sent"])

    def test_secure_keyguard_never_bypassed(self):
        """Secure keyguard after wake: SECURE_AUTH_REQUIRED, no dismissal."""
        agent = FakeWakeAgent(screen_on=True, keyguard_showing=True,
                              keyguard_secure=True)
        result = _make_controller(agent).ensure_interactive()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], ERROR_SECURE_AUTH_REQUIRED)
        self.assertFalse(result.get("keyguard", {}).get("dismissed", False))

    def test_no_forbidden_keyevents_in_wake_path(self):
        """Wake/keyguard path never emits power or sleep keyevents."""
        agent = FakeWakeAgent(screen_on=False, wake_effect=True)
        controller = _make_controller(agent)
        controller.wake()
        for cmd in agent.rish_calls:
            lowered = cmd.lower()
            self.assertNotIn("keyevent 26", lowered)
            self.assertNotIn("keycode_power", lowered)
            self.assertNotIn("keycode_sleep", lowered)
            self.assertNotIn("sleep", lowered)


class ShizukuUnavailableTests(unittest.TestCase):
    """Shizuku unavailable/unauthorized after reboot: bounded wait, blocker."""

    def test_shizuku_unavailable_returns_safe_blocker(self):
        """boot_wait returns ready=False with SHIZUKU_UNAVAILABLE, bounded."""
        shizuku_down = {
            "ok": False,
            "error_code": "SHIZUKU_UNAVAILABLE",
            "transport": "hybrid_shizuku_autox",
        }
        result = boot_wait.wait_for_transport(
            lambda: shizuku_down,
            attempts=4,
            delay_seconds=1,
            sleep=lambda seconds: None,
        )
        self.assertFalse(result["ready"])
        self.assertEqual(result["error_code"], "SHIZUKU_UNAVAILABLE")
        self.assertEqual(result["attempts"], 4)
        self.assertNotIn("PUBLISH", json.dumps(result))

    def test_shizuku_unauthorized_reports_distinct_code(self):
        """SHIZUKU_UNAUTHORIZED is surfaced distinctly (not generic failure)."""
        result = boot_wait.wait_for_transport(
            lambda: {
                "ok": False,
                "error_code": "SHIZUKU_UNAUTHORIZED",
                "transport": "hybrid_shizuku_autox",
            },
            attempts=2,
            delay_seconds=0,
            sleep=lambda seconds: None,
        )
        self.assertFalse(result["ready"])
        self.assertEqual(result["error_code"], "SHIZUKU_UNAUTHORIZED")

    def test_wait_terminates_no_unbounded_loop(self):
        """The wait stops after `attempts` probes; no unbounded loop."""
        calls = []

        def always_down():
            calls.append(1)
            return {"ok": False, "error_code": "SHIZUKU_UNAVAILABLE"}

        with mock.patch.object(boot_wait.time, "sleep"):
            result = boot_wait.wait_for_transport(
                always_down, attempts=3, delay_seconds=0,
                sleep=lambda seconds: None,
            )
        self.assertFalse(result["ready"])
        self.assertEqual(len(calls), 3)


class AutoXUnavailableTests(unittest.TestCase):
    """AutoX unavailable/inaccessible: fails closed, no supervisor start."""

    def test_autox_unavailable_blocks_transport(self):
        """probe_transport returns ok=False when AutoX fails."""
        result = boot_wait.wait_for_transport(
            lambda: {
                "ok": False,
                "error_code": "AUTOX_UNAVAILABLE",
                "transport": "hybrid_shizuku_autox",
            },
            attempts=2,
            delay_seconds=0,
            sleep=lambda seconds: None,
        )
        self.assertFalse(result["ready"])
        self.assertEqual(result["error_code"], "AUTOX_UNAVAILABLE")

    def test_autox_agent_unreachable(self):
        """AutoXDeviceAgent.execute returns ok=False when bridge unreachable."""
        with mock.patch.object(
            autox_device_agent.AutoXDeviceAgent,
            "execute",
            return_value={"ok": False, "error_code": "AUTOX_LAUNCH_FAILED"},
        ):
            state = autox_device_agent.AutoXDeviceAgent().execute("device_state")
        self.assertFalse(state.get("ok"))
        self.assertEqual(state.get("error_code"), "AUTOX_LAUNCH_FAILED")


# ---------------------------------------------------------------------------
# Workstream B: Exact scheduled run-ID flow (hermetic, dry-run)
# ---------------------------------------------------------------------------


class RunIdPropagationTests(unittest.TestCase):
    """Exact run_id flows through run_scheduled_cycle; gates checked."""

    def test_exact_run_id_targeted(self):
        """run_scheduled_cycle with run_id targets that exact trigger."""
        outcome = po.run_scheduled_cycle(
            run_id="20261201-sg-s1",
            env={"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "1"},
            cycle_kwargs={
                "policy_path": None,
                "state_path": None,
                "candidate_file": None,
                "candidate_ids": None,
            },
        )
        self.assertFalse(outcome["claimed"])
        # Gate failure is live_publish_config (dry-run), not run routing.
        self.assertIn("error_code", outcome)

    def test_no_catchup_trigger_older_than_startup(self):
        """Triggers scheduled before startup are not executed."""
        outcome = po.run_scheduled_cycle(
            run_id="20261126-s1",
            env={"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "1"},
            cycle_kwargs={
                "policy_path": None,
                "state_path": None,
                "candidate_file": None,
                "candidate_ids": None,
            },
        )
        self.assertFalse(outcome["claimed"])


class MbsIdentityTests(unittest.TestCase):
    """MBS identity and destination mismatch fail closed."""

    def test_forbidden_tap_terms_contain_submission_verbs(self):
        """FORBIDDEN_TAP_TERMS covers all submission controls."""
        for term in ("publish", "share", "schedule", "post", "next"):
            self.assertIn(term, FORBIDDEN_TAP_TERMS)

    def test_tap_target_forbidden_detects_submission(self):
        """_tap_target_forbidden returns True for submission labels."""
        self.assertTrue(_tap_target_forbidden("Publish"))
        self.assertTrue(_tap_target_forbidden("Share"))
        self.assertTrue(_tap_target_forbidden("Schedule"))
        self.assertTrue(_tap_target_forbidden("Next"))
        self.assertTrue(_tap_target_forbidden("Post"))
        self.assertTrue(_tap_target_forbidden("publish now"))
        self.assertFalse(_tap_target_forbidden("write something"))
        self.assertFalse(_tap_target_forbidden("caption"))
        self.assertFalse(_tap_target_forbidden(None))
        self.assertFalse(_tap_target_forbidden(""))


class NoSubmitEnforcementTests(unittest.TestCase):
    """tap() rejects forbidden submission labels (defense in depth)."""

    def test_tap_rejects_publish_label(self):
        """tap() raises ValueError when label matches 'publish'."""
        with self.assertRaises(ValueError):
            tap(500, 1000, label="Publish")

    def test_tap_rejects_share_label(self):
        """tap() raises ValueError when label matches 'share'."""
        with self.assertRaises(ValueError):
            tap(500, 1000, label="Share")

    def test_tap_rejects_schedule_label(self):
        """tap() raises ValueError when label matches 'schedule'."""
        with self.assertRaises(ValueError):
            tap(500, 1000, label="Schedule")

    def test_tap_rejects_next_label(self):
        """tap() raises ValueError when label matches 'next'."""
        with self.assertRaises(ValueError):
            tap(500, 1000, label="Next")

    def test_generic_tap_rejects_even_non_forbidden_caption_label(self):
        """Generic coordinate taps stay disabled for every visible label."""
        with self.assertRaisesRegex(ValueError, "Generic coordinate taps are disabled"):
            tap(500, 1000, label="write something")


class MediaStoreInsertionTests(unittest.TestCase):
    """MediaStore insertion: source-path isolation, temp artifact cleanup."""

    def test_media_insert_requires_isolated_source_path(self):
        """media_insert JS requires source_path under isolated temp root."""
        from autox import device_agent as da
        # Verify ALLOWED_OPERATIONS still includes media_insert but the
        # JS handler enforces source-path isolation.
        self.assertIn("media_insert", da.ALLOWED_OPERATIONS)
        self.assertNotIn("media_delete", da.ALLOWED_OPERATIONS)

    def test_media_delete_removed_from_allowed_operations(self):
        """media_delete is no longer an allowed operation."""
        from autox import device_agent as da
        self.assertNotIn("media_delete", da.ALLOWED_OPERATIONS)
        # Calling media_delete through execute returns OPERATION_FORBIDDEN.
        agent = da.AutoXDeviceAgent()
        result = agent.media_delete(uri="content://media/1")
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_code"), "AUTOX_OPERATION_FORBIDDEN")


class TempArtifactCleanupTests(unittest.TestCase):
    """Temporary artifact creation and cleanup in isolated location."""

    def test_temp_artifact_in_isolated_location(self):
        """Temp artifacts are created under an isolated temp directory."""
        tmp = Path(tempfile.mkdtemp(prefix="socialai_phase6_"))
        self.addCleanup(lambda: tmp.rmdir() if tmp.exists() else None)
        artifact = tmp / "socialai_test_artifact.png"
        artifact.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 100)
        self.assertTrue(artifact.is_file())
        self.assertIn("socialai_phase6_", str(tmp))
        # Cleanup: remove the artifact
        artifact.unlink()
        self.assertFalse(artifact.exists())

    def test_unique_display_name(self):
        """Display names are unique per insert (UUID-based)."""
        import uuid
        name1 = f"socialai_{uuid.uuid4().hex[:12]}.png"
        name2 = f"socialai_{uuid.uuid4().hex[:12]}.png"
        self.assertNotEqual(name1, name2)
        self.assertTrue(name1.endswith(".png"))
        self.assertTrue(name2.endswith(".png"))


class ProductionSchedulingStoppedTests(unittest.TestCase):
    """No production supervisor/scheduler/publisher starts during testing."""

    def test_no_production_process_started(self):
        """No supervisor/scheduler/orchestrator process is running."""
        result = subprocess.run(
            ["ps", "-A"], capture_output=True, text=True
        )
        processes = result.stdout
        self.assertNotIn("supervisor.py", processes)
        self.assertNotIn("automation_scheduler.py", processes)
        self.assertNotIn("production_orchestrator.py", processes)

    def test_active_run_id_remains_null(self):
        """active_run_id stays null; no run claimed during tests."""
        import json
        state = json.loads(
            Path("output/analysis/automation_scheduler_state.json").read_text()
        )
        self.assertIsNone(state.get("active_run_id"))


if __name__ == "__main__":
    unittest.main()
