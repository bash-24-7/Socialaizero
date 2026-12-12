"""Hermetic tests for the AutoX picker script install/launch integrity boundary."""

import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import android_control
from publishing import autox_mbs_picker as picker


STAGED_SCRIPT_PATH = (
    android_control.AUTOX_STAGED_SCRIPT_DEVICE_ROOT
    + "/socialai_autox_picker_"
    + ("a" * 32)
    + ".js"
)
TRANSACTION_REQUEST_ID = "request-integrity-0001"
TRANSACTION_ROOT = (
    android_control.AUTOX_BRIDGE_DEVICE_ROOT
    + "/transactions/"
    + TRANSACTION_REQUEST_ID
)
TRANSACTION_REQUEST_PATH = TRANSACTION_ROOT + "/socialai_autox_request.json"
TRANSACTION_RESULT_PATH = TRANSACTION_ROOT + "/socialai_autox_result.json"
TRANSACTION_CONTROL_PATH = TRANSACTION_ROOT + "/socialai_autox_control.json"


class AutoXScriptIntegrityTests(unittest.TestCase):
    def test_android_launcher_uses_the_explicit_reviewed_script_pin(self):
        self.assertEqual(
            android_control.reviewed_picker_script_sha256(),
            picker.REVIEWED_PICKER_SCRIPT_SHA256,
        )
        self.assertEqual(
            hashlib.sha256(picker.REPOSITORY_SCRIPT_PATH.read_bytes()).hexdigest(),
            picker.REVIEWED_PICKER_SCRIPT_SHA256,
        )

    def test_sync_installs_exact_audited_repository_bytes(self):
        with TemporaryDirectory() as td:
            installed = Path(td) / "Download" / picker.SCRIPT_NAME
            result = picker.sync_audited_autox_script(installed)
            expected = hashlib.sha256(
                picker.REPOSITORY_SCRIPT_PATH.read_bytes()
            ).hexdigest()
            self.assertEqual(result, installed)
            self.assertEqual(
                hashlib.sha256(installed.read_bytes()).hexdigest(), expected
            )

    def test_installed_script_mismatch_fails_closed_before_launch(self):
        completed = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(
            android_control,
            "verify_staged_autox_picker_script",
            side_effect=android_control.AutoXLaunchError(
                "AUTOX_SCRIPT_INTEGRITY_MISMATCH"
            ),
        ), mock.patch.object(
            android_control.subprocess,
            "run",
            return_value=completed,
        ) as runner:
            with self.assertRaises(android_control.AutoXLaunchError):
                android_control.launch_autox_script(
                    STAGED_SCRIPT_PATH,
                    TRANSACTION_REQUEST_PATH,
                    result_path=TRANSACTION_RESULT_PATH,
                    control_path=TRANSACTION_CONTROL_PATH,
                    control_secret="a" * 64,
                )
        runner.assert_not_called()

    def test_launch_secret_is_private_handoff_and_never_returned(self):
        secret = "b" * 64
        completed = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(
            android_control,
            "verify_staged_autox_picker_script",
            return_value={
                "path": STAGED_SCRIPT_PATH,
                "sha256": picker.REVIEWED_PICKER_SCRIPT_SHA256,
            },
        ), mock.patch.object(
            android_control.subprocess,
            "run",
            return_value=completed,
        ) as runner:
            result = android_control.launch_autox_script(
                STAGED_SCRIPT_PATH,
                TRANSACTION_REQUEST_PATH,
                result_path=TRANSACTION_RESULT_PATH,
                control_path=TRANSACTION_CONTROL_PATH,
                control_secret=secret,
            )
        argv = runner.call_args.args[0]
        self.assertIn(secret, argv)
        self.assertNotIn(secret, result["argv"])
        self.assertIn("<redacted>", result["argv"])
        self.assertNotIn(secret, result["stdout"])
        self.assertNotIn(secret, result["stderr"])
        self.assertIn(STAGED_SCRIPT_PATH, result["argv"])
        self.assertIn(picker.REVIEWED_PICKER_SCRIPT_SHA256, result["argv"])

    def test_launch_binds_unique_request_result_and_control_paths(self):
        completed = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(
            android_control,
            "verify_staged_autox_picker_script",
            return_value={
                "path": STAGED_SCRIPT_PATH,
                "sha256": picker.REVIEWED_PICKER_SCRIPT_SHA256,
            },
        ), mock.patch.object(
            android_control.subprocess,
            "run",
            return_value=completed,
        ) as runner:
            android_control.launch_autox_script(
                STAGED_SCRIPT_PATH,
                TRANSACTION_REQUEST_PATH,
                result_path=TRANSACTION_RESULT_PATH,
                control_path=TRANSACTION_CONTROL_PATH,
                control_secret="8" * 64,
            )
        argv = runner.call_args.args[0]
        self.assertIn(TRANSACTION_REQUEST_PATH, argv)
        self.assertIn(TRANSACTION_RESULT_PATH, argv)
        self.assertIn(TRANSACTION_CONTROL_PATH, argv)

    def test_launch_rejects_mismatched_transaction_paths(self):
        completed = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(
            android_control.subprocess,
            "run",
            return_value=completed,
        ) as runner:
            with self.assertRaises(android_control.AutoXLaunchError):
                android_control.launch_autox_script(
                    STAGED_SCRIPT_PATH,
                    TRANSACTION_REQUEST_PATH,
                    result_path=(
                        android_control.AUTOX_BRIDGE_DEVICE_ROOT
                        + "/transactions/request-other-0001/"
                        + "socialai_autox_result.json"
                    ),
                    control_path=TRANSACTION_CONTROL_PATH,
                    control_secret="7" * 64,
                )
        runner.assert_not_called()

    def test_fixed_compatibility_script_cannot_bypass_staged_launch(self):
        completed = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(
            android_control.subprocess,
            "run",
            return_value=completed,
        ) as runner:
            with self.assertRaises(android_control.AutoXLaunchError):
                android_control.launch_autox_script(
                    android_control.AUTOX_PICKER_SCRIPT_DEVICE_PATH,
                    TRANSACTION_REQUEST_PATH,
                    result_path=TRANSACTION_RESULT_PATH,
                    control_path=TRANSACTION_CONTROL_PATH,
                    control_secret="d" * 64,
                )
        runner.assert_not_called()

    def test_launch_is_serialized_under_device_command_lock(self):
        entered = []

        class TrackingLock:
            def __enter__(self):
                entered.append(True)
                return self

            def __exit__(self, *_args):
                return False

        completed = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(
            android_control,
            "verify_staged_autox_picker_script",
            return_value={
                "path": STAGED_SCRIPT_PATH,
                "sha256": picker.REVIEWED_PICKER_SCRIPT_SHA256,
            },
        ), mock.patch.object(
            android_control,
            "_DEVICE_COMMAND_LOCK",
            TrackingLock(),
        ), mock.patch.object(
            android_control.subprocess,
            "run",
            return_value=completed,
        ):
            android_control.launch_autox_script(
                STAGED_SCRIPT_PATH,
                TRANSACTION_REQUEST_PATH,
                result_path=TRANSACTION_RESULT_PATH,
                control_path=TRANSACTION_CONTROL_PATH,
                control_secret="f" * 64,
            )
        self.assertEqual(entered, [True])


if __name__ == "__main__":
    unittest.main()
