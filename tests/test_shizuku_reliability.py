"""Reliability tests for the AutoX-backed device-command path.

These tests are hermetic: the bounded agent or the classified invocation is
replaced, so no device command is executed. They cover failure classification,
bounded read-only retry, serialization and fail-closed input dispatch.
"""

import threading
import time
import unittest
from unittest import mock

import android_control as ac
import foreground_guard as fg
from autox import device_agent as da

from android_control import DeviceInvocation

UNAVAILABLE = (
    "Request timeout. The connection between the current app "
    "(com.termux) and Shizuku app may be blocked by your system. "
    "Please disable all battery optimization features for both current "
    "app (com.termux) and Shizuku app."
)


def result(returncode=0, stdout="", stderr="", command="cmd", elapsed_ms=5):
    return DeviceInvocation(
        command=command,
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
        elapsed_ms=elapsed_ms,
    )


class FailureClassificationTests(unittest.TestCase):
    def test_shizuku_request_timeout_is_service_unavailable(self):
        with mock.patch.object(
            ac,
            "_invoke_device_command",
            return_value=result(
                returncode=1,
                stderr=UNAVAILABLE,
                command="dumpsys window windows",
            ),
        ):
            with self.assertRaises(ac.ShizukuUnavailableError) as caught:
                ac._run_device_command("dumpsys window windows")

        error = caught.exception
        self.assertEqual(error.kind, "service_unavailable")
        self.assertEqual(error.returncode, 1)
        self.assertEqual(error.command, "dumpsys window windows")
        self.assertIn("Request timeout", error.stderr)
        self.assertIn("Request timeout", str(error))

    def test_legacy_server_not_running_is_service_unavailable_even_on_zero_exit(self):
        """The historical rish failure text must never look like success."""
        legacy = "Server is not running\n"
        with mock.patch.object(
            ac,
            "_invoke_device_command",
            return_value=result(returncode=0, stdout=legacy, command="id"),
        ):
            with self.assertRaises(ac.ShizukuUnavailableError) as caught:
                ac._run_device_command("id")

        error = caught.exception
        self.assertEqual(error.kind, "service_unavailable")
        self.assertIn("Server is not running", error.stdout)
        self.assertIn("Server is not running", str(error))

    def test_equivalent_unavailable_messages_are_classified(self):
        """Every known rish/Shizuku 'server down' shape is retryable.

        Live Shizuku reports the condition through several messages
        depending on version and transport stage. None of them may be
        mistaken for a successful command or a plain command failure.
        """
        messages = (
            "Shizuku server is not running",
            "Shizuku is not running",
            "Shizuku isn't running",
            "Shizuku service is not running",
            "Shizuku service unavailable",
            "Binder hasn't been started",
            "Binder has been finalized",
            "Can't find service: shizuku",
            "java.lang.IllegalStateException: Binder hasn't been started",
            "ERROR: Shizuku server is not running",
        )
        for message in messages:
            with self.subTest(message=message):
                with mock.patch.object(
                    ac,
                    "_invoke_device_command",
                    return_value=result(returncode=0, stdout=message),
                ):
                    with self.assertRaises(ac.ShizukuUnavailableError) as caught:
                        ac._run_device_command("id")
                self.assertEqual(
                    caught.exception.kind, "service_unavailable"
                )
                self.assertIn(message, str(caught.exception))

    def test_unrelated_service_text_is_not_misclassified(self):
        """A real command mentioning an unrelated service still succeeds."""
        with mock.patch.object(
            ac,
            "_invoke_device_command",
            return_value=result(
                returncode=0, stdout="Service unavailable in subsystem foo"
            ),
        ):
            output = ac._run_device_command("dumpsys foo")

        self.assertIn("Service unavailable", output)

    def test_nonzero_exit_with_embedded_server_text_is_command_failure(self):
        """Embedded text in a genuine command error is not a transport error."""
        with mock.patch.object(
            ac,
            "_invoke_device_command",
            return_value=result(
                returncode=1,
                stderr="dumpsys: Server is not running for package x",
            ),
        ):
            with self.assertRaises(ac.ShizukuCommandError) as caught:
                ac._run_device_command("dumpsys x")

        self.assertEqual(caught.exception.kind, "command_failed")

    def test_legacy_server_line_mixed_with_real_output_is_not_swallowed(self):
        """Only a pure legacy transport line is treated as server-down."""
        with mock.patch.object(
            ac,
            "_invoke_device_command",
            return_value=result(
                returncode=0, stdout="Server is not running\nuid=2000(shell)"
            ),
        ):
            output = ac._run_device_command("id")

        self.assertIn("uid=2000", output)

    def test_nonzero_exit_without_service_marker_is_command_failure(self):
        with mock.patch.object(
            ac,
            "_invoke_device_command",
            return_value=result(returncode=2, stderr="bad command"),
        ):
            with self.assertRaises(ac.ShizukuCommandError) as caught:
                ac._run_device_command("settings get system x")

        self.assertEqual(caught.exception.kind, "command_failed")
        self.assertEqual(caught.exception.returncode, 2)
        self.assertIn("bad command", str(caught.exception))

    def test_agent_timeout_is_classified_without_success(self):
        with mock.patch.object(
            ac, "_invoke_rish",
            side_effect=ac.ShizukuTimeoutError(
                "Shizuku command timed out after 3s: settings get system user_rotation",
                command="settings get system user_rotation",
                timeout=3,
            ),
        ):
            with self.assertRaises(ac.ShizukuTimeoutError) as caught:
                ac._run_device_command(
                    "settings get system user_rotation", timeout=3
                )

        error = caught.exception
        self.assertEqual(error.kind, "timeout")
        self.assertEqual(error.timeout, 3)
        self.assertEqual(error.command, "settings get system user_rotation")

    def test_agent_launch_failure_is_a_bounded_transport_error(self):
        with mock.patch.object(
            ac, "_invoke_rish",
            side_effect=ac.ShizukuTimeoutError(
                "Shizuku command timed out after 5s: settings get system accelerometer_rotation",
                command="settings get system accelerometer_rotation",
                timeout=5,
            ),
        ):
            with self.assertRaises(ac.ShizukuTimeoutError):
                ac._run_device_command(
                    "settings get system accelerometer_rotation", timeout=5
                )

    def test_keyboard_interrupt_propagates_without_masking(self):
        with mock.patch.object(
            ac, "_invoke_rish", side_effect=KeyboardInterrupt
        ):
            with self.assertRaises(KeyboardInterrupt):
                ac._run_device_command(
                    "settings get system accelerometer_rotation", timeout=10
                )

    def test_capture_screen_uses_classified_runner(self):
        with mock.patch.object(
            ac, "_invoke_device_command", return_value=result(returncode=1, stderr=UNAVAILABLE)
        ), mock.patch("pathlib.Path.is_file", return_value=True):
            with self.assertRaises(ac.ShizukuUnavailableError):
                ac.capture_screen()

    def test_missing_hierarchy_output_raises_preserving_raw_output(self):
        with mock.patch.object(
            ac, "_run_device_command", return_value="ERROR: could not dump UI hierarchy"
        ), mock.patch.object(ac, "SHARED_HIERARCHY", ac.Path("/nonexistent.xml")):
            with self.assertRaises(ac.ShizukuOutputError) as caught:
                ac.capture_ui_hierarchy()

        self.assertIn("ERROR: could not dump", str(caught.exception))
        self.assertIn("ERROR: could not dump", caught.exception.stdout)


class BoundedRetryTests(unittest.TestCase):
    def test_transient_read_only_failure_is_retried_once(self):
        calls = []

        def fake(command, timeout=30):
            calls.append(command)
            if len(calls) == 1:
                raise ac.ShizukuTimeoutError(
                    "timed out", command=command, timeout=timeout
                )
            return "0"

        with mock.patch.object(ac, "_run_device_command", side_effect=fake), \
             mock.patch.object(ac.time, "sleep"):
            output = ac._run_device_command_read_only(
                "settings get system accelerometer_rotation", timeout=5
            )

        self.assertEqual(output, "0")
        self.assertEqual(len(calls), 2)

    def test_retry_budget_is_strict_and_recorded(self):
        calls = []

        def fake(command, timeout=30):
            calls.append(command)
            raise ac.ShizukuUnavailableError(
                "Shizuku unavailable", command=command
            )

        with mock.patch.object(ac, "_run_device_command", side_effect=fake), \
             mock.patch.object(ac.time, "sleep"):
            with self.assertRaises(ac.ShizukuUnavailableError) as caught:
                ac._run_device_command_read_only("dumpsys window windows", timeout=5)

        self.assertEqual(len(calls), ac.DEVICE_COMMAND_READ_ONLY_MAX_ATTEMPTS)
        self.assertEqual(
            caught.exception.attempts, ac.DEVICE_COMMAND_READ_ONLY_MAX_ATTEMPTS
        )

    def test_command_failure_is_not_retried(self):
        calls = []

        def fake(command, timeout=30):
            calls.append(command)
            raise ac.ShizukuCommandError("bad command", command=command)

        with mock.patch.object(ac, "_run_device_command", side_effect=fake):
            with self.assertRaises(ac.ShizukuCommandError):
                ac._run_device_command_read_only("dumpsys window windows")

        self.assertEqual(len(calls), 1)

    def test_input_command_is_never_retried(self):
        with mock.patch.object(
            ac,
            "_invoke_device_command",
            return_value=result(returncode=1, stderr=UNAVAILABLE),
        ) as invoke:
            with self.assertRaises(ac.ShizukuUnavailableError):
                ac._run_device_command("input tap 10 20")

        self.assertEqual(invoke.call_count, 1)


class SerializationTests(unittest.TestCase):
    def test_concurrent_rish_commands_never_overlap(self):
        state = {"active": 0, "max_active": 0}
        state_lock = threading.Lock()

        def fake(command, timeout=30):
            with state_lock:
                state["active"] += 1
                state["max_active"] = max(
                    state["max_active"], state["active"]
                )
            time.sleep(0.03)
            with state_lock:
                state["active"] -= 1
            return result(command=command)

        with mock.patch.object(ac, "_invoke_device_command", side_effect=fake):
            threads = [
                threading.Thread(target=ac._run_device_command, args=("echo ok",))
                for _ in range(4)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=5)

        self.assertEqual(state["max_active"], 1)


class GuardedDispatchReliabilityTests(unittest.TestCase):
    def test_read_only_timeout_exhaustion_blocks_input(self):
        dispatched = []

        with mock.patch.object(
            ac,
            "_run_device_command_read_only",
            side_effect=ac.ShizukuTimeoutError("timed out"),
        ):
            outcome = fg.guarded_input(
                "input tap 10 20",
                dispatch=lambda command: dispatched.append(command),
            )

        self.assertEqual(dispatched, [])
        self.assertEqual(outcome["status"], "blocked")
        self.assertFalse(outcome["dispatched"])
        self.assertIn("timed out", outcome["reason"])

    def test_no_input_retry_after_uncertain_dispatch(self):
        calls = []

        def dispatch(command):
            calls.append(command)
            raise ac.ShizukuTimeoutError("dispatch outcome unknown")

        with mock.patch.object(
            ac, "_run_device_command_read_only", return_value="mCurrentFocus=..."
        ), mock.patch.object(
            fg, "validate_foreground", return_value={"verified": True}
        ):
            outcome = fg.guarded_input("input swipe 1 2 3 4 500",
                                       dispatch=dispatch)

        self.assertEqual(calls, ["input swipe 1 2 3 4 500"])
        self.assertTrue(outcome["dispatched"])
        self.assertEqual(outcome["status"], "failed")

    def test_android_control_guarded_input_dispatches_once_on_failure(self):
        calls = []

        def fake(command, timeout=30):
            calls.append(command)
            raise ac.ShizukuTimeoutError("input outcome unknown")

        with mock.patch.object(
            ac, "FOREGROUND_VALIDATOR", return_value={"verified": True}
        ), mock.patch.object(ac, "_run_device_command", side_effect=fake):
            with self.assertRaises(ac.ShizukuTimeoutError):
                ac._guarded_input("input tap 1 2", timeout=5)

        self.assertEqual(calls, ["input tap 1 2"])


class OrientationReadbackTests(unittest.TestCase):
    def test_orientation_readback_timeout_is_bounded_and_reported(self):
        calls = []

        def fake(command, timeout=30):
            calls.append(command)
            if command.startswith("settings get"):
                raise ac.ShizukuTimeoutError(
                    "Shizuku command timed out", command=command
                )
            return ""

        with mock.patch.object(ac, "_run_device_command", side_effect=fake), \
             mock.patch.object(ac.time, "sleep"):
            with self.assertRaises(ac.OrientationLockError) as caught:
                ac.ensure_auto_rotate_disabled()

        get_calls = [
            command for command in calls
            if command.startswith("settings get")
        ]
        self.assertGreater(len(get_calls), 0)
        self.assertLessEqual(len(get_calls), 12)
        self.assertIn("timed out", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
