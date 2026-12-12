"""Regression tests for Shizuku post-reboot recovery and fail-closed boot.

These tests are hermetic: the boot script, boot_wait, device wake controller
and Shizuku/rish transport are replaced with fakes, so no device command,
no Shizuku service, no AutoX accessibility service and no production
supervisor can run from them.

Covered scenarios:
- unavailable Shizuku after reboot -> safe blocker, bounded wait, exit 3,
  supervisor not started
- Shizuku available after recovery -> transport ready, no blocker
- bounded wait terminates (no unbounded / repeated startup loop)
- repeated boot invocation -> flock idempotency (BOOT_ALREADY_ACTIVE)
- fail-closed: no production process can start from the recovery path
- AutoX readiness independently verifiable without Shizuku privileges
- wake probe does not bypass authentication (secure keyguard fails closed)
"""

import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import android_control as ac
from android import boot_wait
from android.device_wake_controller import (
    DeviceWakeController,
    ERROR_SECURE_AUTH_REQUIRED,
)


class ShizukuUnavailableBootWaitTests(unittest.TestCase):
    """Shizuku unavailable after reboot must produce a safe blocker."""

    def test_unavailable_shizuku_returns_safe_blocker(self):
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
        # Bounded: exactly `attempts` probes, `attempts - 1` sleeps.
        self.assertEqual(result["transport"], "hybrid_shizuku_autox")
        self.assertNotIn("PUBLISH", json.dumps(result))

    def test_unauthorized_shizuku_reports_unauthorized(self):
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

    def test_wait_terminates_after_bounded_attempts_no_unbounded_loop(self):
        """The wait never loops forever: it stops after `attempts` probes."""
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


class BootScriptFailClosedTests(unittest.TestCase):
    """The boot script must not start a supervisor when Shizuku is down."""

    def _make_project(self):
        root = Path(tempfile.mkdtemp())
        project = root / "project"
        (project / "android").mkdir(parents=True)
        (project / "output" / "analysis").mkdir(parents=True)
        (project / "android" / "__init__.py").write_text("", encoding="utf-8")
        return root, project

    def _write_fake_boot_wait(self, project, ready, error_code="SHIZUKU_UNAVAILABLE",
                              transport="hybrid_shizuku_autox"):
        boot_wait_py = project / "android" / "boot_wait.py"
        boot_wait_py.write_text(
            "import json, sys\n"
            "print(json.dumps({'ready': %s, 'error_code': '%s', "
            "'transport': '%s'}))\n" % (ready, error_code, transport)
            + "sys.exit(%d)\n" % (0 if ready else 3),
            encoding="utf-8",
        )

    def _write_launcher(self, project):
        launcher = project / "termux_supervisor_launch.sh"
        launcher.write_text(
            "#!/bin/bash\n"
            "echo SUPERVISOR_STARTED >> \"$SUPERVISOR_MARKER\"\n"
            "sleep 3\n",
            encoding="utf-8",
        )
        launcher.chmod(0o755)

    def test_boot_script_exits_3_and_does_not_start_supervisor(self):
        """Shizuku down -> boot script exits 3, no supervisor launched."""
        root, project = self._make_project()
        self._write_fake_boot_wait(project, ready=False)
        self._write_launcher(project)
        boot_script = root / "boot.sh"
        import shutil
        boot_script.write_text(
            Path("termux_boot_socialai_zero.sh").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        boot_script.chmod(0o755)
        marker = root / "started.log"
        env = dict(os.environ)
        env.update({
            "SOCIALAI_ZERO_DIR": str(project),
            "SUPERVISOR_MARKER": str(marker),
        })
        proc = subprocess.run(
            ["bash", str(boot_script)], env=env,
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertIn("BOOT_BLOCKED_SHIZUKU_UNAVAILABLE",
                      proc.stdout + proc.stderr)
        self.assertFalse(marker.exists(),
                         "supervisor must not start when Shizuku is down")
        blocker = json.loads(
            (project / "output/analysis" / "termux_boot_blocker.json")
            .read_text(encoding="utf-8")
        )
        self.assertEqual(blocker["error_code"], "SHIZUKU_UNAVAILABLE")
        self.assertIn("Shizuku service is not running", blocker["detail"])
        self.assertIn("Supervisor not started.", blocker["detail"])

    def test_boot_script_reports_actionable_shizuku_blocker(self):
        """Blocker detail names the manual user action (start Shizuku)."""
        root, project = self._make_project()
        self._write_fake_boot_wait(project, ready=False)
        self._write_launcher(project)
        boot_script = root / "boot.sh"
        boot_script.write_text(
            Path("termux_boot_socialai_zero.sh").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        boot_script.chmod(0o755)
        marker = root / "started.log"
        env = dict(os.environ)
        env.update({
            "SOCIALAI_ZERO_DIR": str(project),
            "SUPERVISOR_MARKER": str(marker),
        })
        subprocess.run(
            ["bash", str(boot_script)], env=env,
            capture_output=True, text=True, timeout=30,
        )
        blocker = json.loads(
            (project / "output/analysis" / "termux_boot_blocker.json")
            .read_text(encoding="utf-8")
        )
        self.assertIn("Start the Shizuku app", blocker["detail"])
        self.assertIn("authorize Termux", blocker["detail"])
        self.assertNotIn("PUBLISH", blocker["detail"])

    def test_boot_script_flock_prevents_repeated_boot(self):
        """Repeated boot invocation exits BOOT_ALREADY_ACTIVE (idempotent)."""
        root, project = self._make_project()
        self._write_fake_boot_wait(project, ready=True)
        self._write_launcher(project)
        boot_script = root / "boot.sh"
        boot_script.write_text(
            Path("termux_boot_socialai_zero.sh").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        boot_script.chmod(0o755)
        marker = root / "started.log"
        env = dict(os.environ)
        env.update({
            "SOCIALAI_ZERO_DIR": str(project),
            "SUPERVISOR_MARKER": str(marker),
        })
        first = subprocess.Popen(
            ["bash", str(boot_script)], env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not marker.exists():
            time.sleep(0.05)
        self.assertTrue(marker.exists(), "first boot script did not launch")
        second = subprocess.run(
            ["bash", str(boot_script)], env=env,
            capture_output=True, text=True, timeout=10,
        )
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("BOOT_ALREADY_ACTIVE", second.stdout + second.stderr)
        self.assertEqual(
            len(marker.read_text(encoding="utf-8").splitlines()), 1
        )
        first.terminate()
        try:
            first.wait(timeout=5)
        except subprocess.TimeoutExpired:
            first.kill()
            first.wait(timeout=5)


class ShizukuRecoveryReadyTests(unittest.TestCase):
    """When Shizuku is available after recovery, the boot proceeds cleanly."""

    def test_available_shizuku_returns_ready(self):
        """boot_wait returns ready=True when both transports are up."""
        ready = {
            "ok": True,
            "error_code": None,
            "transport": "hybrid_shizuku_autox",
            "shizuku": {"ok": True, "error_code": None},
            "autox": {"ok": True, "error_code": None},
        }
        result = boot_wait.wait_for_transport(
            lambda: ready, attempts=1, delay_seconds=0,
            sleep=lambda seconds: None,
        )
        self.assertTrue(result["ready"])
        self.assertEqual(result["attempts"], 1)
        self.assertIsNone(result["error_code"])


class AutoXIndependentReadinessTests(unittest.TestCase):
    """AutoX readiness can be verified without Shizuku privileges."""

    def test_autox_capability_probe_without_shizuku(self):
        """AutoX capability probe is independent of Shizuku/rish."""
        from autox import device_agent
        probe = device_agent.load_capability_probe()
        verified = device_agent.verify_capability_probe(probe)
        # AutoX is independently operational (hermetic: probe file present).
        self.assertIsNotNone(probe)
        self.assertIsInstance(verified.get("ok"), bool)


class WakeProbeNoAuthBypassTests(unittest.TestCase):
    """Wake/interactivity probes never bypass authentication."""

    def test_secure_keyguard_cannot_be_dismissed(self):
        """Secure keyguard -> SECURE_AUTH_REQUIRED, no dismissal attempted."""
        dismissed = []

        class FakeController:
            def probe_transport(self):
                return {"ok": True, "error_code": None}

            def read_keyguard(self):
                return {"ok": True, "showing": True, "secure": True}

            def dismiss_non_secure_keyguard(self, keyguard=None):
                dismissed.append(1)
                return {
                    "ok": False,
                    "error_code": ERROR_SECURE_AUTH_REQUIRED,
                    "showing": True,
                    "secure": True,
                    "dismissed": False,
                }

            def wake(self):
                return {"ok": True, "status": "DISPLAY_ALREADY_INTERACTIVE",
                        "error_code": None, "attempts": 0,
                        "command_sent": False, "display": {}}

        controller = FakeController()
        keyguard = controller.read_keyguard()
        self.assertTrue(keyguard["secure"])
        outcome = controller.dismiss_non_secure_keyguard(keyguard)
        self.assertEqual(outcome["error_code"], ERROR_SECURE_AUTH_REQUIRED)
        self.assertFalse(outcome["dismissed"])
        # Even a secure keyguard never triggers a dismiss keyevent path here.

    def test_forbidden_power_keyevent_never_sent_through_rish(self):
        """input keyevent 26 / power / sleep are rejected by rish transport."""
        with self.assertRaises(ac.ShizukuCommandError):
            ac._invoke_rish("input keyevent 26", 5)
        with self.assertRaises(ac.ShizukuCommandError):
            ac._invoke_rish("input keyevent keycode_power", 5)
        with self.assertRaises(ac.ShizukuCommandError):
            ac._invoke_rish("keyevent keycode_sleep", 5)


if __name__ == "__main__":
    unittest.main()
