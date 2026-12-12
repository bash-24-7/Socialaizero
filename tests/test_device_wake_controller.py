"""Hermetic tests for the Shizuku-free Android wake controller.

No device command is executed: every AutoX agent call is a fake. Durable files
live in temporary directories. No publication path is involved.
"""

import json
import tempfile
import unittest
from pathlib import Path

from android import device_wake_controller as dwc


SECRET = "WAKE_CONTROLLER_SECRET_TEST_98765"


class FakeAgent:
    """Stateful fake of the bounded AutoX device agent."""

    def __init__(
        self,
        *,
        screen_on=True,
        keyguard_showing=False,
        keyguard_secure=False,
        probe_ok=True,
        wake_effect=True,
        press_effect=True,
        keyguard_known=True,
    ):
        self.screen_on = bool(screen_on)
        self.keyguard_showing = bool(keyguard_showing)
        self.keyguard_secure = bool(keyguard_secure)
        self.probe_ok = bool(probe_ok)
        self.wake_effect = bool(wake_effect)
        self.press_effect = bool(press_effect)
        self.keyguard_known = bool(keyguard_known)
        self.operations = []
        self.rish_calls = []
        self.rish_fail = False
        self.screen_timeout = 30000

    def execute(self, operation, params=None):
        self.operations.append((operation, dict(params or {})))
        if operation == "device_state":
            if not self.probe_ok:
                return {"ok": False, "error_code": "AUTOX_TIMEOUT", "data": {}}
            keyguard = {}
            if self.keyguard_known:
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
        if operation == "press":
            key = (params or {}).get("key")
            if key == "back" and self.press_effect and not self.keyguard_secure:
                self.keyguard_showing = False
            return {"ok": True, "error_code": None, "data": {"key": key}}
        return {"ok": False, "error_code": "AUTOX_OPERATION_FORBIDDEN", "data": {}}

    def rish(self, command, timeout=15):
        self.rish_calls.append(command)
        if self.rish_fail:
            raise RuntimeError("rish failed")
        if command == dwc.WAKE_COMMAND:
            if self.wake_effect:
                self.screen_on = True
            return ""
        if command == dwc.DISMISS_KEYGUARD_COMMAND:
            if self.press_effect and self.keyguard_showing and not self.keyguard_secure:
                self.keyguard_showing = False
                return ""
            if self.press_effect:
                return ""
            raise RuntimeError("dismiss failed")
        if command.startswith("dumpsys power"):
            if self.screen_on:
                return "mWakefulness=Awake\nmHoldingDisplaySuspendBlocker=true\n"
            return "mWakefulness=Asleep\nmHoldingDisplaySuspendBlocker=false\n"
        if command.startswith("dumpsys display"):
            if self.screen_on:
                return "mScreenState=ON\n"
            return "mScreenState=OFF\n"
        if command.startswith("settings get system screen_off_timeout"):
            return f"{self.screen_timeout}\n"
        if command.startswith("settings put system screen_off_timeout"):
            value = int(command.rsplit(" ", 1)[-1])
            self.screen_timeout = value
            return ""
        return ""

    def device_state(self):
        return self.execute("device_state")

    def wake(self):
        return self.execute("wake")

    def press(self, key):
        return self.execute("press", {"key": key})

    def names(self):
        return [name for name, _ in self.operations]


class WakeControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state_path = self.root / "display_timeout.json"
        self.sleeps = []

    def _controller(self, agent, **kwargs):
        shizuku_probe = kwargs.pop("shizuku_probe", None)
        device_runner = kwargs.pop("device_runner", None)
        device_read_runner = kwargs.pop("device_read_runner", None)
        if shizuku_probe is None:
            shizuku_probe = lambda: {
                "ok": bool(agent.probe_ok),
                "error_code": None if agent.probe_ok else "SHIZUKU_UNAVAILABLE",
                "transport": "shizuku_rish",
                "rish_path_present": bool(agent.probe_ok),
                "rish_executable": bool(agent.probe_ok),
                "package_installed": bool(agent.probe_ok),
                "service_available": bool(agent.probe_ok),
                "authorized": bool(agent.probe_ok),
                "marker_verified": bool(agent.probe_ok),
            }
        if device_runner is None:
            device_runner = agent.rish
        if device_read_runner is None:
            device_read_runner = agent.rish
        defaults = dict(
            agent=agent,
            sleep=lambda seconds: self.sleeps.append(seconds),
            state_path=self.state_path,
            now_fn=lambda: "2026-11-30T00:00:00+00:00",
            boot_id="boot-test",
            shizuku_probe=shizuku_probe,
            device_runner=device_runner,
            device_read_runner=device_read_runner,
        )
        defaults.update(kwargs)
        return dwc.DeviceWakeController(**defaults)

    def test_wake_command_wakes_a_sleeping_display(self):
        agent = FakeAgent(screen_on=False, wake_effect=True)
        result = self._controller(agent).wake()
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], dwc.STATUS_WAKE_VERIFIED)
        self.assertIn(dwc.WAKE_COMMAND, agent.rish_calls)
        self.assertTrue(result["display"]["awake"])

    def test_already_awake_display_remains_awake(self):
        agent = FakeAgent(screen_on=True)
        result = self._controller(agent).wake()
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], dwc.STATUS_ALREADY_AWAKE)
        self.assertEqual(result["attempts"], 0)
        self.assertNotIn("wake", agent.names())

    def test_wake_never_claims_success_from_exit_code_alone(self):
        agent = FakeAgent(screen_on=False, wake_effect=False)
        result = self._controller(agent, wake_retries=1).wake()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], dwc.ERROR_DISPLAY_WAKE_TIMEOUT)
        self.assertEqual(result["attempts"], 1)
        self.assertFalse(result["ok"])

    def test_secure_keyguard_challenge_causes_safe_block(self):
        agent = FakeAgent(screen_on=True, keyguard_showing=True,
                          keyguard_secure=True)
        result = self._controller(agent).ensure_interactive()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], dwc.ERROR_SECURE_AUTH_REQUIRED)
        self.assertNotIn("press", agent.names())

    def test_non_secure_keyguard_is_dismissed_and_verified(self):
        agent = FakeAgent(screen_on=True, keyguard_showing=True,
                          keyguard_secure=False)
        result = self._controller(agent).ensure_interactive()
        self.assertTrue(result["ok"])
        self.assertIn(result["status"], (dwc.STATUS_INTERACTIVE_VERIFIED, dwc.STATUS_ALREADY_AWAKE, dwc.STATUS_WAKE_VERIFIED))
        self.assertTrue(result["keyguard"]["dismissed"])
        self.assertEqual(agent.rish_calls.count(dwc.DISMISS_KEYGUARD_COMMAND), 1)

    def test_non_secure_keyguard_dismissal_failure_fails_closed(self):
        agent = FakeAgent(screen_on=True, keyguard_showing=True,
                          keyguard_secure=False, press_effect=False)
        result = self._controller(agent).ensure_interactive()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], dwc.ERROR_KEYGUARD_DISMISS_FAILED)

    def test_unknown_keyguard_security_fails_closed(self):
        agent = FakeAgent(screen_on=True, keyguard_known=False)
        result = self._controller(agent).ensure_interactive()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], dwc.ERROR_DEVICE_STATE_UNKNOWN)
        self.assertNotIn("press", agent.names())

    def test_transport_probe_is_structured_and_secret_free(self):
        agent = FakeAgent(probe_ok=False)
        controller = self._controller(agent)
        result = controller.probe_transport()
        self.assertFalse(result["ok"])
        self.assertEqual(result["transport"], dwc.TRANSPORT)
        self.assertNotIn(SECRET, json.dumps(result))
        self.assertFalse(result["rish_path_present"])

    def test_transport_probe_succeeds_with_verified_device_state(self):
        agent = FakeAgent(probe_ok=True)
        result = self._controller(agent).probe_transport()
        self.assertTrue(result["ok"])
        self.assertEqual(result["transport"], dwc.TRANSPORT)

    def test_display_session_restores_screen_timeout(self):
        agent = FakeAgent(screen_on=False, wake_effect=True)
        controller = self._controller(agent)
        with controller.hold_display_on():
            self.assertTrue(agent.rish_calls)
            self.assertTrue(self.state_path.exists())
        report = controller.last_display_session
        self.assertTrue(report["changed"])
        self.assertTrue(report["restored"])
        self.assertEqual(report["transport"], dwc.TRANSPORT)
        self.assertFalse(self.state_path.exists())

    def test_crash_recovery_clears_legacy_timeout_state(self):
        self.state_path.write_text(json.dumps({
            "schema_version": 1,
            "boot_id": "boot-test",
            "original_ms": 150000,
            "applied_ms": 600000,
            "started_at": "2026-11-30T00:00:00+00:00",
        }), encoding="utf-8")
        restored = dwc.restore_orphaned_timeout(state_path=self.state_path)
        self.assertTrue(restored["restored"])
        self.assertFalse(self.state_path.exists())

    def test_no_sleep_toggle_is_ever_used(self):
        agent = FakeAgent(screen_on=True)
        self._controller(agent).ensure_interactive()
        for name, params in agent.operations:
            self.assertIn(name, ("device_state", "wake", "press"))
            self.assertNotIn(str(params.get("key", "")).lower(),
                             ("sleep", "power"))


if __name__ == "__main__":
    unittest.main()
