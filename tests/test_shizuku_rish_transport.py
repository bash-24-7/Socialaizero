"""Hermetic tests for the restored Shizuku/rish privileged transport."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import android_control as ac


class RishTransportTests(unittest.TestCase):
    def test_rish_constant_is_absolute_home_bin_path(self):
        self.assertEqual(ac.RISH, Path.home() / "bin" / "rish")
        self.assertEqual(ac.SHIZUKU_PACKAGE, "moe.shizuku.privileged.api")
        self.assertEqual(ac.RISH_PROBE_MARKER, "socialai-rish-probe")

    def test_invoke_rish_requires_existing_executable(self):
        missing = Path(tempfile.gettempdir()) / "definitely-missing-rish"
        with mock.patch.object(ac, "RISH", missing):
            with self.assertRaises(FileNotFoundError):
                ac._invoke_rish("echo ok", 5)

    def test_invoke_rish_requires_executable_permission(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "rish"
            path.write_text("#!/bin/sh\necho ok\n")
            with mock.patch.object(ac, "RISH", path), \
                 mock.patch.object(os, "access", return_value=False):
                with self.assertRaises(ac.ShizukuUnavailableError) as caught:
                    ac._invoke_rish("echo ok", 5)
            self.assertEqual(caught.exception.kind, "service_unavailable")

    def test_invoke_rish_rejects_power_toggle_keyevent(self):
        with self.assertRaises(ac.ShizukuCommandError):
            ac._invoke_rish("input keyevent 26", 5)

    def test_invoke_rish_timeout_is_bounded_and_classified(self):
        process = mock.Mock()
        process.pid = 12345
        process.communicate.side_effect = [
            subprocess.TimeoutExpired(cmd="rish", timeout=1, output="", stderr=""),
            None,
        ]
        with mock.patch.object(ac, "RISH", Path("/bin/true")), \
             mock.patch.object(os, "access", return_value=True), \
             mock.patch.object(subprocess, "Popen", return_value=process), \
             mock.patch.object(os, "killpg") as killpg:
            with self.assertRaises(ac.ShizukuTimeoutError) as caught:
                ac._invoke_rish("sleep 10", 1)
        self.assertEqual(caught.exception.kind, "timeout")
        self.assertEqual(caught.exception.timeout, 1)
        killpg.assert_called_once()

    def test_invoke_rish_nonzero_exit_is_command_failure(self):
        process = mock.Mock()
        process.pid = 1
        process.returncode = 2
        process.communicate.return_value = ("", "bad command")
        with mock.patch.object(ac, "RISH", Path("/bin/true")), \
             mock.patch.object(os, "access", return_value=True), \
             mock.patch.object(subprocess, "Popen", return_value=process):
            with self.assertRaises(ac.ShizukuCommandError) as caught:
                ac._run_rish("false", timeout=5)
        self.assertEqual(caught.exception.kind, "command_failed")
        self.assertEqual(caught.exception.returncode, 2)

    def test_invoke_rish_authorization_marker_is_unavailable(self):
        process = mock.Mock()
        process.pid = 1
        process.returncode = 0
        process.communicate.return_value = ("", "Termux is not authorized")
        with mock.patch.object(ac, "RISH", Path("/bin/true")), \
             mock.patch.object(os, "access", return_value=True), \
             mock.patch.object(subprocess, "Popen", return_value=process):
            with self.assertRaises(ac.ShizukuAuthorizationError):
                ac._run_rish("id", timeout=5)

    def test_run_rish_read_only_retries_transient_failure(self):
        calls = []

        def fake(command, timeout=30):
            calls.append(command)
            if len(calls) == 1:
                raise ac.ShizukuTimeoutError("timed out", command=command, timeout=timeout)
            return "0"

        with mock.patch.object(ac, "_run_rish", side_effect=fake), \
             mock.patch.object(ac.time, "sleep"):
            self.assertEqual(ac._run_rish_read_only("settings get system user_rotation", timeout=5), "0")
        self.assertEqual(len(calls), 2)

    def test_probe_shizuku_success(self):
        def runner(command, timeout=15):
            self.assertIn(ac.SHIZUKU_PACKAGE, command)
            self.assertIn(ac.RISH_PROBE_MARKER, command)
            return f"package:{ac.SHIZUKU_PACKAGE}\n{ac.RISH_PROBE_MARKER}\n"

        result = ac._probe_shizuku(command_runner=runner)
        self.assertTrue(result["ok"])
        self.assertTrue(result["package_installed"])
        self.assertTrue(result["marker_verified"])
        self.assertTrue(result["authorized"])
        self.assertIsNone(result["error_code"])

    def test_probe_shizuku_unauthorized(self):
        def runner(command, timeout=15):
            raise ac.ShizukuAuthorizationError("not authorized")

        result = ac._probe_shizuku(command_runner=runner)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "SHIZUKU_UNAUTHORIZED")

    def test_probe_shizuku_timeout(self):
        def runner(command, timeout=15):
            raise ac.ShizukuTimeoutError("timed out")

        result = ac._probe_shizuku(command_runner=runner)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "SHIZUKU_TIMEOUT")

    def test_probe_shizuku_missing_rish(self):
        with mock.patch.object(ac, "RISH", Path("/no/such/rish")):
            result = ac._probe_shizuku()
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "SHIZUKU_RISH_MISSING")
        self.assertFalse(result["rish_path_present"])

    def test_privileged_command_routing(self):
        self.assertTrue(ac._is_privileged_command("dumpsys power"))
        self.assertTrue(ac._is_privileged_command("settings get system user_rotation"))
        self.assertTrue(ac._is_privileged_command("wm dismiss-keyguard"))
        self.assertTrue(ac._is_privileged_command("pm list packages"))
        self.assertTrue(ac._is_privileged_command("input keyevent KEYCODE_WAKEUP"))
        self.assertFalse(ac._is_privileged_command("input tap 1 2"))
        self.assertFalse(ac._is_privileged_command("input swipe 1 2 3 4 5"))
        self.assertFalse(ac._is_privileged_command("input keyevent 4"))
        self.assertFalse(ac._is_privileged_command("rm -f /sdcard/x && uiautomator dump /sdcard/x"))


class ReadinessTransportTests(unittest.TestCase):
    def test_readiness_fails_when_shizuku_probe_fails(self):
        from android import device_readiness as dr

        class ProbeFailWake:
            def probe_transport(self):
                return {"ok": False, "error_code": "SHIZUKU_UNAVAILABLE"}

            def ensure_interactive(self):
                raise AssertionError("should not be called")

            def hold_display_on(self):
                class Ctx:
                    def __enter__(self):
                        return self

                    def __exit__(self, *args):
                        return False
                return Ctx()

            def restore_orphaned_timeout(self):
                return {"restored": True}

            last_display_session = {"changed": False, "restored": True}

        gate = dr.DeviceReadinessGate(
            wake_controller=ProbeFailWake(),
            autox_detector=lambda: {"ok": True},
            network_checker=lambda: {"ok": True},
            mbs_package_checker=lambda package: {"ok": True},
            mbs_launcher=lambda package: {"launched": True},
            foreground_reader=lambda: "com.facebook.pages.app/x",
            hierarchy_reader=lambda: "<hierarchy></hierarchy>",
        )
        result = gate.prepare(probe_device=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "SHIZUKU_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
