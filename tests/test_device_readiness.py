"""Hermetic tests for fail-closed Android device readiness.

All device-facing seams are fakes. No app is launched and no publication gate
is exercised here.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import android_control
from android import device_readiness as dr


SECRET = "READINESS_SECRET_TEST_24680"
MBS = "com.facebook.pages.app"


class FakeDisplaySession:
    def __init__(self, controller):
        self.controller = controller

    def __enter__(self):
        self.controller.events.append("display_session_enter")
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.controller.events.append("display_session_exit")
        return False


class FakeWakeController:
    def __init__(self, *, shizuku_ok=True, interactive_ok=True):
        self.shizuku_ok = shizuku_ok
        self.interactive_ok = interactive_ok
        self.events = []
        self.last_display_session = {
            "changed": True, "restored": True, "original_ms": 120000,
        }

    def probe_shizuku(self):
        self.events.append("probe_shizuku")
        return {
            "ok": self.shizuku_ok,
            "error_code": None if self.shizuku_ok else dr.ERROR_SHIZUKU_UNAVAILABLE,
        }

    def ensure_interactive(self):
        self.events.append("ensure_interactive")
        return {
            "ok": self.interactive_ok,
            "error_code": None if self.interactive_ok else dr.ERROR_DISPLAY_NOT_AWAKE,
        }

    def hold_display_on(self):
        return FakeDisplaySession(self)

    def restore_orphaned_timeout(self):
        self.events.append("restore_orphaned_timeout")
        return {"restored": True}

    def _end_display_session(self):
        self.events.append("display_session_exit")
        return {"restored": True}


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.events = []
        self.wake = FakeWakeController()

    def _gate(self, **overrides):
        defaults = dict(
            wake_controller=self.wake,
            shizuku_probe=self.wake.probe_shizuku,
            autox_detector=lambda **kwargs: {
                "ok": True, "errors": [], "accessibility_enabled": True,
                "service_bound": True, "api": {"ok": True, "missing": []},
            },
            network_checker=lambda: {"ok": True, "error_code": None, "type": "WIFI"},
            mbs_package_checker=lambda package: {
                "ok": True, "installed": True, "launchable": True,
                "component": MBS + "/.auth.PagesManagerLoginActivity",
            },
            mbs_launcher=lambda package: self.events.append("launch_mbs"),
            foreground_reader=lambda: MBS + "/.auth.PagesManagerLoginActivity",
            hierarchy_reader=lambda: (
                "<hierarchy><node text='Create post' package='"
                + MBS + "'/></hierarchy>"
            ),
            identity_verifier=lambda **kwargs: {
                "verified": True,
                "fingerprint": "mbsid1:test",
                "error_code": None,
            },
            now_fn=lambda: "2026-11-30T00:00:00+00:00",
        )
        defaults.update(overrides)
        return dr.DeviceReadinessGate(**defaults)

    def test_missing_shizuku_blocks_before_any_mbs_action(self):
        self.wake.shizuku_ok = False
        gate = self._gate()
        result = gate.prepare(run_id="run-1")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], dr.ERROR_SHIZUKU_UNAVAILABLE)
        self.assertNotIn("launch_mbs", self.events)
        self.assertNotIn(SECRET, json.dumps(result))

    def test_missing_autox_accessibility_blocks_before_launch(self):
        gate = self._gate(autox_detector=lambda **kwargs: {
            "ok": False,
            "errors": ["AUTOX_ACCESSIBILITY_DISABLED"],
            "accessibility_enabled": False,
            "service_bound": False,
            "api": {"ok": False, "missing": ["click"]},
        })
        result = gate.prepare(run_id="run-1")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], dr.ERROR_AUTOX_UNAVAILABLE)
        self.assertNotIn("launch_mbs", self.events)

    def test_mbs_not_launchable_blocks_safely(self):
        gate = self._gate(mbs_package_checker=lambda package: {
            "ok": False, "installed": False, "launchable": False,
            "error_code": "MBS_NOT_INSTALLED",
        })
        result = gate.prepare(run_id="run-1")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], dr.ERROR_MBS_NOT_LAUNCHABLE)
        self.assertNotIn("launch_mbs", self.events)

    def test_unexpected_foreground_app_blocks_after_launch(self):
        gate = self._gate(
            foreground_reader=lambda: "com.android.settings/.Settings",
        )
        result = gate.prepare(run_id="run-1")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], dr.ERROR_UNEXPECTED_FOREGROUND)
        self.assertIn("launch_mbs", self.events)

    def test_login_prompt_blocks_without_identity_attempt(self):
        calls = []

        def verifier(**kwargs):
            calls.append(kwargs)
            return {"verified": True}

        gate = self._gate(
            foreground_reader=lambda: MBS + "/.auth.PagesManagerLoginActivity",
            identity_verifier=verifier,
        )
        result = gate.prepare(run_id="run-1")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], dr.ERROR_BLOCKING_LOGIN_PROMPT)
        self.assertEqual(calls, [])

    def test_blocking_prompt_in_hierarchy_blocks(self):
        gate = self._gate(hierarchy_reader=lambda: (
            "<hierarchy><node text='Enter password to continue' package='"
            + MBS + "'/></hierarchy>"
        ))
        result = gate.prepare(run_id="run-1")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], dr.ERROR_BLOCKING_LOGIN_PROMPT)

    def test_identity_is_deferred_to_authoritative_publisher(self):
        calls = []

        def verifier(**kwargs):
            calls.append(kwargs)
            return {"verified": True}

        gate = self._gate(
            foreground_reader=lambda: MBS + "/.home.MbsHomeActivity",
            identity_verifier=verifier,
        )
        result = gate.prepare(run_id="run-1")
        self.assertTrue(result["ok"])
        self.assertEqual(result["checks"]["identity"]["status"],
                         "DEFERRED_TO_AUTHORITATIVE_PUBLISHER")
        self.assertEqual(calls, [])
        self.assertIn("ensure_interactive", self.wake.events)
        self.assertIn("display_session_enter", self.wake.events)

    def test_composer_identity_uses_fresh_evidence(self):
        calls = []

        def verifier(**kwargs):
            calls.append(kwargs)
            return {
                "verified": True,
                "fingerprint": "mbsid1:fresh",
                "error_code": None,
            }

        gate = self._gate(
            foreground_reader=lambda: (
                MBS + "/.composer.BizComposerEditActivity"
            ),
            identity_verifier=verifier,
        )
        result = gate.prepare(run_id="run-1")
        self.assertTrue(result["ok"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["screen"], "composer")
        self.assertEqual(
            result["checks"]["identity"]["fingerprint"], "mbsid1:fresh"
        )

    def test_failed_composer_identity_blocks_cycle(self):
        gate = self._gate(
            foreground_reader=lambda: (
                MBS + "/.composer.BizComposerEditActivity"
            ),
            identity_verifier=lambda **kwargs: {
                "verified": False,
                "error_code": "ACCOUNT_MISMATCH",
                "fingerprint": "mbsid1:foreign",
            },
        )
        result = gate.prepare(run_id="run-1")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "ACCOUNT_MISMATCH")

    def test_restore_always_runs_even_after_failure(self):
        gate = self._gate(
            foreground_reader=lambda: "com.android.settings/.Settings",
        )
        result = gate.prepare(run_id="run-1")
        self.assertFalse(result["ok"])
        gate.restore()
        self.assertIn("display_session_exit", self.wake.events)


class DefaultMbsLauncherTests(unittest.TestCase):
    """The default readiness launch is a real app switch and must be guarded."""

    def test_default_mbs_launcher_guards_before_and_after_launch(self):
        events = []

        def guard():
            events.append("guard")
            return {"portrait_verified": True}

        with mock.patch.object(
            dr, "_default_agent"
        ) as agent_factory, mock.patch.object(
            android_control, "ensure_auto_rotate_disabled", side_effect=guard
        ):
            agent_factory.return_value.launch_app.return_value = {"ok": True}
            result = dr._default_mbs_launcher(MBS)

        self.assertTrue(result["launched"])
        self.assertEqual(events, ["guard", "guard"])
        agent_factory.return_value.launch_app.assert_called_once_with(MBS)

    def test_default_mbs_launcher_fails_closed_on_guard_failure(self):
        with mock.patch.object(
            dr, "_default_agent"
        ) as agent_factory, mock.patch.object(
            android_control,
            "ensure_auto_rotate_disabled",
            side_effect=android_control.OrientationLockError("not locked"),
        ):
            with self.assertRaises(android_control.OrientationLockError):
                dr._default_mbs_launcher(MBS)

        agent_factory.return_value.launch_app.assert_not_called()


if __name__ == "__main__":
    unittest.main()
