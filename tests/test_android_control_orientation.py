"""Unit tests for centralized Android rotation protection.

All Shizuku/rish commands are mocked. These tests never change real
Android settings and never launch real apps.
"""

import unittest
from pathlib import Path
from unittest import mock

import android_control
import publishing.meta_business_suite_android as mbu


class DeviceCommandRecorder:
    """Return scripted rish responses and record every command."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, command, timeout=30):
        self.calls.append(command)
        if not self.responses:
            raise AssertionError(f"Unexpected rish command: {command}")
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


class EnsureAutoRotateDisabledTests(unittest.TestCase):
    """Shizuku-free portrait verification never mutates system settings."""

    def test_writes_and_verifies_both_settings(self):
        recorder = DeviceCommandRecorder(
            ["", "", "0", "0", "", "", "lock 0", "enabled"]
        )
        with mock.patch.object(
            android_control, "_run_device_command", side_effect=recorder
        ):
            result = android_control.ensure_auto_rotate_disabled()

        self.assertEqual(
            recorder.calls,
            [
                "settings put system accelerometer_rotation 0",
                "settings put system user_rotation 0",
                "settings get system accelerometer_rotation",
                "settings get system user_rotation",
                "wm user-rotation lock 0",
                "wm fixed-to-user-rotation enabled",
                "wm user-rotation",
                "wm fixed-to-user-rotation",
            ],
        )
        self.assertEqual(result["accelerometer_rotation"], "0")
        self.assertEqual(result["user_rotation"], "0")
        self.assertEqual(result["attempts"], 1)
        self.assertTrue(result["portrait_verified"])
        self.assertTrue(result["wm_user_rotation_locked"])
        self.assertEqual(result["wm_user_rotation"], "lock 0")
        self.assertEqual(result["wm_fixed_to_user_rotation"], "enabled")
        self.assertEqual(result["transport"], "shizuku_rish")

    def test_transient_empty_readback_is_retried_within_budget(self):
        recorder = DeviceCommandRecorder(
            ["", "", "", "0", "0", "", "", "lock 0", "enabled"]
        )
        with mock.patch.object(
            android_control, "_run_device_command", side_effect=recorder
        ), mock.patch.object(android_control.time, "sleep"):
            result = android_control.ensure_auto_rotate_disabled()

        self.assertEqual(result["attempts"], 1)
        self.assertGreaterEqual(len(recorder.calls), 8)

    def test_nonzero_readback_retries_once_then_fails_closed(self):
        recorder = DeviceCommandRecorder([
            "", "", "1", "0", "", "", "1", "0",
        ])
        with mock.patch.object(
            android_control, "_run_device_command", side_effect=recorder
        ), mock.patch.object(android_control.time, "sleep"):
            with self.assertRaises(android_control.OrientationLockError):
                android_control.ensure_auto_rotate_disabled()

    def test_wm_user_rotation_unverified_retries_then_fails_closed(self):
        recorder = DeviceCommandRecorder([
            "", "", "0", "0", "", "", "free", "enabled",
            "", "", "0", "0", "", "", "free", "enabled",
        ])
        with mock.patch.object(
            android_control, "_run_device_command", side_effect=recorder
        ), mock.patch.object(android_control.time, "sleep"):
            with self.assertRaises(android_control.OrientationLockError) as error:
                android_control.ensure_auto_rotate_disabled()

        self.assertIn("wm_user_rotation='free'", str(error.exception))

    def test_wm_fixed_to_user_rotation_unverified_retries_then_fails_closed(self):
        recorder = DeviceCommandRecorder([
            "", "", "0", "0", "", "", "lock 0", "default",
            "", "", "0", "0", "", "", "lock 0", "default",
        ])
        with mock.patch.object(
            android_control, "_run_device_command", side_effect=recorder
        ), mock.patch.object(android_control.time, "sleep"):
            with self.assertRaises(android_control.OrientationLockError) as error:
                android_control.ensure_auto_rotate_disabled()

        self.assertIn(
            "wm_fixed_to_user_rotation='default'", str(error.exception)
        )

    def test_transport_failure_retries_once(self):
        recorder = DeviceCommandRecorder([
            RuntimeError("AutoX timeout"), "",
            "", "0", "0", "", "", "lock 0", "enabled",
        ])
        with mock.patch.object(
            android_control, "_run_device_command", side_effect=recorder
        ), mock.patch.object(android_control.time, "sleep"):
            result = android_control.ensure_auto_rotate_disabled()

        self.assertEqual(result["attempts"], 2)

    def test_persistent_nonzero_raises(self):
        def fake_rish(command, timeout=30):
            if command.endswith("accelerometer_rotation"):
                return "1"
            return "0"

        with mock.patch.object(
            android_control, "_run_device_command", side_effect=fake_rish
        ), mock.patch.object(android_control.time, "sleep"):
            with self.assertRaises(android_control.OrientationLockError) as error:
                android_control.ensure_auto_rotate_disabled()

        self.assertIn("after 2 attempts", str(error.exception))

    def test_missing_or_malformed_readback_raises(self):
        for bad_value in ["", "   ", "garbage", None]:
            with self.subTest(value=bad_value):
                def fake_rish(command, timeout=30):
                    if command.endswith("accelerometer_rotation"):
                        return bad_value
                    return "0"

                with mock.patch.object(
                    android_control, "_run_device_command", side_effect=fake_rish
                ), mock.patch.object(android_control.time, "sleep"):
                    with self.assertRaises(
                        android_control.OrientationLockError
                    ):
                        android_control.ensure_auto_rotate_disabled()


class ResolveLauncherComponentTests(unittest.TestCase):
    def test_parses_full_component(self):
        output = (
            "priority=0 preferredOrder=0 match=0x108000\n"
            "com.twitter.android/com.x.android.main.MainActivity\n"
        )
        with mock.patch.object(
            android_control, "_run_device_command", return_value=output
        ) as rish:
            component = android_control.resolve_launcher_component(
                "com.twitter.android"
            )

        self.assertEqual(
            component,
            "com.twitter.android/com.x.android.main.MainActivity",
        )
        command = rish.call_args[0][0]
        self.assertIn("cmd package resolve-activity --brief", command)
        self.assertIn("-p com.twitter.android", command)

    def test_normalizes_shorthand_activity(self):
        output = (
            "priority=0 preferredOrder=0 match=0x108000\n"
            "com.facebook.pages.app/.auth.PagesManagerLoginActivity\n"
        )
        with mock.patch.object(
            android_control, "_run_device_command", return_value=output
        ):
            component = android_control.resolve_launcher_component(
                "com.facebook.pages.app"
            )

        self.assertEqual(
            component,
            "com.facebook.pages.app/"
            "com.facebook.pages.app.auth.PagesManagerLoginActivity",
        )

    def test_normalizes_activity_without_dot(self):
        with mock.patch.object(
            android_control,
            "_run_device_command",
            return_value="com.example.app/MainActivity\n",
        ):
            component = android_control.resolve_launcher_component(
                "com.example.app"
            )

        self.assertEqual(
            component, "com.example.app/com.example.app.MainActivity"
        )

    def test_missing_component_raises(self):
        with mock.patch.object(
            android_control,
            "_run_device_command",
            return_value="priority=0\nNo activity found\n",
        ):
            with self.assertRaises(RuntimeError) as error:
                android_control.resolve_launcher_component(
                    "com.example.app"
                )

        self.assertIn("Could not resolve", str(error.exception))

    def test_mismatched_package_raises(self):
        with mock.patch.object(
            android_control,
            "_run_device_command",
            return_value="com.other.app/.MainActivity\n",
        ):
            with self.assertRaises(RuntimeError) as error:
                android_control.resolve_launcher_component(
                    "com.example.app"
                )

        self.assertIn("returned com.other.app", str(error.exception))

    def test_invalid_activity_raises(self):
        with mock.patch.object(
            android_control,
            "_run_device_command",
            return_value="com.example.app/..bad\n",
        ):
            with self.assertRaises(ValueError):
                android_control.resolve_launcher_component(
                    "com.example.app"
                )

    def test_invalid_package_is_rejected_before_rish(self):
        with mock.patch.object(
            android_control, "_run_device_command"
        ) as rish:
            with self.assertRaises(ValueError):
                android_control.resolve_launcher_component(
                    "com.example;rm"
                )

        rish.assert_not_called()

    def test_rish_failure_propagates(self):
        with mock.patch.object(
            android_control,
            "_run_device_command",
            side_effect=RuntimeError("resolve failed"),
        ):
            with self.assertRaises(RuntimeError) as error:
                android_control.resolve_launcher_component(
                    "com.example.app"
                )

        self.assertIn("resolve failed", str(error.exception))


TWITTER_COMPONENT = "com.twitter.android/com.x.android.main.MainActivity"


class LaunchAppTests(unittest.TestCase):
    def test_enforces_rotation_before_and_after_launch(self):
        events = []

        def guard():
            events.append("guard")
            return {"accelerometer_rotation": "0", "user_rotation": "0"}

        def resolve(package):
            events.append(("resolve", package))
            return TWITTER_COMPONENT

        def rish(command, timeout=30):
            events.append(("rish", command))
            return "Starting: Intent { cmp=... }\nStatus: ok\nComplete"

        with mock.patch.object(
            android_control, "ensure_auto_rotate_disabled", side_effect=guard
        ), mock.patch.object(
            android_control,
            "resolve_launcher_component",
            side_effect=resolve,
        ), mock.patch.object(
            android_control, "_run_device_command", side_effect=rish
        ):
            result = android_control.launch_app("com.twitter.android")

        self.assertEqual(
            events,
            [
                "guard",
                ("resolve", "com.twitter.android"),
                ("rish", f"am start -W -n {TWITTER_COMPONENT}"),
                "guard",
            ],
        )
        self.assertTrue(result["launched"])
        self.assertEqual(result["package"], "com.twitter.android")
        self.assertEqual(result["component"], TWITTER_COMPONENT)

    def test_does_not_use_monkey(self):
        with mock.patch.object(
            android_control, "ensure_auto_rotate_disabled"
        ), mock.patch.object(
            android_control,
            "resolve_launcher_component",
            return_value=TWITTER_COMPONENT,
        ), mock.patch.object(
            android_control, "_run_device_command", return_value="Status: ok"
        ) as rish:
            android_control.launch_app("com.twitter.android")

        command = rish.call_args[0][0]
        self.assertTrue(command.startswith("am start -W -n "))
        self.assertNotIn("monkey", command)

    def test_rejects_invalid_package_names(self):
        invalid = [
            "",
            "com",
            "com.foo; rm -rf /",
            "com.foo bar",
            "1com.foo",
            None,
            "../com.foo",
            "com.foo\ncom.bar",
        ]
        for package in invalid:
            with self.subTest(package=package):
                with mock.patch.object(
                    android_control, "ensure_auto_rotate_disabled"
                ) as guard, mock.patch.object(
                    android_control, "resolve_launcher_component"
                ) as resolve, mock.patch.object(
                    android_control, "_run_device_command"
                ) as rish:
                    with self.assertRaises(ValueError):
                        android_control.launch_app(package)
                guard.assert_not_called()
                resolve.assert_not_called()
                rish.assert_not_called()

    def test_launch_command_failure_is_reported(self):
        with mock.patch.object(
            android_control, "ensure_auto_rotate_disabled"
        ) as guard, mock.patch.object(
            android_control,
            "resolve_launcher_component",
            return_value=TWITTER_COMPONENT,
        ), mock.patch.object(
            android_control,
            "_run_device_command",
            side_effect=RuntimeError("am start failed"),
        ) as rish:
            with self.assertRaises(RuntimeError) as error:
                android_control.launch_app("com.twitter.android")

        self.assertIn("am start failed", str(error.exception))
        self.assertEqual(guard.call_count, 1)
        rish.assert_called_once()

    def test_resolution_failure_prevents_launch(self):
        with mock.patch.object(
            android_control, "ensure_auto_rotate_disabled"
        ) as guard, mock.patch.object(
            android_control,
            "resolve_launcher_component",
            side_effect=RuntimeError("no launcher activity"),
        ), mock.patch.object(
            android_control, "_run_device_command"
        ) as rish:
            with self.assertRaises(RuntimeError) as error:
                android_control.launch_app("com.twitter.android")

        self.assertIn("no launcher activity", str(error.exception))
        self.assertEqual(guard.call_count, 1)
        rish.assert_not_called()

    def test_rotation_failure_before_launch_prevents_launch(self):
        with mock.patch.object(
            android_control,
            "ensure_auto_rotate_disabled",
            side_effect=android_control.OrientationLockError("not locked"),
        ), mock.patch.object(
            android_control, "resolve_launcher_component"
        ) as resolve, mock.patch.object(
            android_control, "_run_device_command"
        ) as rish:
            with self.assertRaises(android_control.OrientationLockError):
                android_control.launch_app("com.twitter.android")

        resolve.assert_not_called()
        rish.assert_not_called()

    def test_rotation_failure_after_launch_is_reported(self):
        with mock.patch.object(
            android_control,
            "ensure_auto_rotate_disabled",
            side_effect=[
                {"accelerometer_rotation": "0", "user_rotation": "0"},
                android_control.OrientationLockError("unlocked after launch"),
            ],
        ) as guard, mock.patch.object(
            android_control,
            "resolve_launcher_component",
            return_value=TWITTER_COMPONENT,
        ), mock.patch.object(
            android_control,
            "_run_device_command",
            return_value="Status: ok",
        ) as rish:
            with self.assertRaises(android_control.OrientationLockError):
                android_control.launch_app("com.twitter.android")

        self.assertEqual(guard.call_count, 2)
        rish.assert_called_once()

    def test_am_start_error_is_reported(self):
        with mock.patch.object(
            android_control, "ensure_auto_rotate_disabled"
        ) as guard, mock.patch.object(
            android_control,
            "resolve_launcher_component",
            return_value=TWITTER_COMPONENT,
        ), mock.patch.object(
            android_control,
            "_run_device_command",
            return_value=(
                "Starting: Intent { cmp=... }\n"
                "Error: Activity class ... does not exist.\n"
            ),
        ):
            with self.assertRaises(RuntimeError) as error:
                android_control.launch_app("com.twitter.android")

        self.assertIn("App launch failed", str(error.exception))
        self.assertEqual(guard.call_count, 1)

    def test_am_start_without_status_ok_is_reported(self):
        with mock.patch.object(
            android_control, "ensure_auto_rotate_disabled"
        ) as guard, mock.patch.object(
            android_control,
            "resolve_launcher_component",
            return_value=TWITTER_COMPONENT,
        ), mock.patch.object(
            android_control, "_run_device_command", return_value="Starting: Intent..."
        ):
            with self.assertRaises(RuntimeError) as error:
                android_control.launch_app("com.twitter.android")

        self.assertIn("did not complete", str(error.exception))
        self.assertEqual(guard.call_count, 1)

    def test_am_start_status_ok_is_accepted(self):
        with mock.patch.object(
            android_control, "ensure_auto_rotate_disabled"
        ) as guard, mock.patch.object(
            android_control,
            "resolve_launcher_component",
            return_value=TWITTER_COMPONENT,
        ), mock.patch.object(
            android_control,
            "_run_device_command",
            return_value="Status: ok\nComplete",
        ):
            result = android_control.launch_app("com.twitter.android")

        self.assertTrue(result["launched"])
        self.assertEqual(guard.call_count, 2)


class XLaunchHelperTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(
            android_control, "FOREGROUND_VALIDATOR",
            return_value={"ok": True},
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_launch_x_uses_central_launcher(self):
        with mock.patch.object(android_control, "launch_app") as launcher:
            android_control.launch_x()

        launcher.assert_called_once_with(android_control.X_PACKAGE)

    def test_launch_x_and_capture_uses_central_launcher(self):
        with mock.patch.object(
            android_control, "launch_app"
        ) as launcher, mock.patch.object(
            android_control, "capture_screen", return_value=Path("screen.png")
        ) as capture, mock.patch.object(android_control.time, "sleep"):
            result = android_control.launch_x_and_capture()

        launcher.assert_called_once_with(android_control.X_PACKAGE)
        capture.assert_called_once()
        self.assertEqual(result, Path("screen.png"))

    def test_scroll_x_and_capture_continues_without_relaunch(self):
        # Fixed contract (2026-11-23): scrolling must NOT relaunch X —
        # the old relaunch-per-scroll reset the feed and caused repeated
        # screens. The swipe still uses the centralized rish path.
        with mock.patch.object(
            android_control, "launch_app"
        ) as launcher, mock.patch.object(
            android_control, "_run_device_command"
        ) as rish, mock.patch.object(
            android_control, "capture_screen", return_value=Path("screen.png")
        ) as capture, mock.patch.object(android_control.time, "sleep"):
            result = android_control.scroll_x_and_capture()

        launcher.assert_not_called()
        rish.assert_called_once_with(
            "input swipe 540 1900 540 700 500", timeout=30
        )
        capture.assert_called_once()
        self.assertEqual(result, Path("screen.png"))

    def test_launch_x_and_swipe_uses_central_launcher(self):
        with mock.patch.object(
            android_control, "launch_app"
        ) as launcher, mock.patch.object(
            android_control, "_run_device_command"
        ) as rish, mock.patch.object(android_control.time, "sleep"):
            android_control.launch_x_and_swipe()

        launcher.assert_called_once_with(android_control.X_PACKAGE)
        rish.assert_called_once_with(
            "input swipe 540 1900 540 700 500", timeout=30
        )


class DeviceInvocationTests(unittest.TestCase):
    """The classified device-invocation result is transport-agnostic."""

    def _completed(self, returncode=0, stdout="", stderr=""):
        return android_control.DeviceInvocation(
            command="test",
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
            elapsed_ms=1,
        )

    def test_stdout_output_is_returned(self):
        with mock.patch.object(
            android_control,
            "_invoke_device_command",
            return_value=self._completed(stdout="0\n"),
        ):
            result = android_control._run_device_command(
                "settings get system accelerometer_rotation"
            )

        self.assertEqual(result, "0")

    def test_stderr_output_is_returned(self):
        with mock.patch.object(
            android_control,
            "_invoke_device_command",
            return_value=self._completed(stderr="0\n"),
        ):
            result = android_control._run_device_command(
                "settings get system accelerometer_rotation"
            )

        self.assertEqual(result, "0")

    def test_both_streams_are_combined(self):
        with mock.patch.object(
            android_control,
            "_invoke_device_command",
            return_value=self._completed(
                stdout="Events injected: 1", stderr="Network stats"
            ),
        ):
            result = android_control._run_device_command("am start command")

        self.assertEqual(result, "Events injected: 1\nNetwork stats")

    def test_nonzero_exit_raises_with_stderr(self):
        with mock.patch.object(
            android_control,
            "_invoke_device_command",
            return_value=self._completed(
                returncode=1, stderr="Request timeout"
            ),
        ):
            with self.assertRaises(RuntimeError) as error:
                android_control._run_device_command("settings get system user_rotation")

        self.assertIn("Request timeout", str(error.exception))

    def test_timeout_raises_clear_error(self):
        with mock.patch.object(
            android_control,
            "_invoke_device_command",
            side_effect=android_control.ShizukuTimeoutError(
                "Shizuku command timed out after 15s: settings get"
            ),
        ):
            with self.assertRaises(RuntimeError) as error:
                android_control._run_device_command(
                    "settings get system user_rotation", timeout=15
                )

        self.assertIn("timed out after 15s", str(error.exception))

    def test_unsupported_legacy_command_fails_closed_without_agent(self):
        with mock.patch.object(android_control, "_agent") as agent:
            with self.assertRaises(android_control.ShizukuCommandError) as error:
                android_control._run_device_command("sleep 100", timeout=2)

        self.assertIn("Unsupported device command", str(error.exception))
        agent.assert_not_called()

    def test_rotation_verification_accepts_verified_readback(self):
        results = [
            self._completed(),  # put accelerometer
            self._completed(),  # put user
            self._completed(stderr="0\n"),  # get accelerometer
            self._completed(stdout="0\n"),  # get user
            self._completed(),  # wm user-rotation lock
            self._completed(),  # wm fixed-to-user-rotation
            self._completed(stdout="lock 0\n"),  # get wm user-rotation
            self._completed(stdout="enabled\n"),  # get wm fixed
        ]
        with mock.patch.object(
            android_control, "_invoke_device_command", side_effect=results
        ):
            result = android_control.ensure_auto_rotate_disabled()

        self.assertEqual(result["accelerometer_rotation"], "0")
        self.assertEqual(result["user_rotation"], "0")
        self.assertEqual(result["attempts"], 1)
        self.assertTrue(result["portrait_verified"])
        self.assertTrue(result["wm_user_rotation_locked"])
        self.assertEqual(result["wm_user_rotation"], "lock 0")
        self.assertEqual(result["wm_fixed_to_user_rotation"], "enabled")

    def test_am_start_stderr_error_is_detected(self):
        results = [
            self._completed(
                stdout=(
                    "priority=0 preferredOrder=0 match=0x108000\n"
                    "com.example.nonexistent.package/"
                    "com.example.nonexistent.package.MainActivity\n"
                )
            ),
            self._completed(
                stdout="Starting: Intent { cmp=... }\n",
                stderr="Error: Activity class ... does not exist.\n",
            ),
        ]
        with mock.patch.object(
            android_control, "_invoke_device_command", side_effect=results
        ), mock.patch.object(
            android_control, "ensure_auto_rotate_disabled"
        ):
            with self.assertRaises(RuntimeError) as error:
                android_control.launch_app(
                    "com.example.nonexistent.package"
                )

        self.assertIn("App launch failed", str(error.exception))


class MetaBusinessSuiteLaunchTests(unittest.TestCase):
    def test_launch_uses_central_launcher(self):
        with mock.patch.object(mbu, "launch_app") as launcher:
            package = mbu.launch_meta_business_suite()

        launcher.assert_called_once_with(mbu.DEFAULT_PACKAGE)
        self.assertEqual(package, mbu.DEFAULT_PACKAGE)

    def test_custom_package_uses_central_launcher(self):
        with mock.patch.object(mbu, "launch_app") as launcher:
            package = mbu.launch_meta_business_suite("com.example.pages")

        launcher.assert_called_once_with("com.example.pages")
        self.assertEqual(package, "com.example.pages")

    def test_launch_failure_propagates(self):
        with mock.patch.object(
            mbu, "launch_app", side_effect=RuntimeError("launch failed")
        ):
            with self.assertRaises(RuntimeError):
                mbu.launch_meta_business_suite()


if __name__ == "__main__":
    unittest.main()
