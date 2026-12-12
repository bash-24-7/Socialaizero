"""Integration tests: Android input dispatch obeys the foreground guard."""

import unittest
from unittest import mock

import android_control as ac


class InputGuardIntegrationTests(unittest.TestCase):
    def test_blocked_foreground_sends_no_input_command(self):
        with mock.patch.object(
            ac, "_run_device_command"
        ) as rish, mock.patch.object(
            ac, "FOREGROUND_VALIDATOR",
            side_effect=ac.foreground_guard.ForegroundSafetyError(
                "Termux foreground"
            ),
        ):
            with self.assertRaises(ac.foreground_guard.ForegroundSafetyError):
                ac._guarded_input("input swipe 540 1900 540 700 500")
        rish.assert_not_called()

    def test_validated_foreground_dispatches_exactly_one_command(self):
        with mock.patch.object(ac, "_run_device_command") as rish, mock.patch.object(
            ac, "FOREGROUND_VALIDATOR", return_value={"ok": True}
        ):
            ac._guarded_input("input tap 100 200", timeout=15)
        rish.assert_called_once_with("input tap 100 200", timeout=15)

    def test_validation_happens_immediately_before_dispatch(self):
        order = []

        def validator():
            order.append("validate")
            return {"ok": True}

        def rish(command, timeout=30):
            order.append("dispatch")

        with mock.patch.object(
            ac, "FOREGROUND_VALIDATOR", side_effect=validator
        ), mock.patch.object(ac, "_run_device_command", side_effect=rish):
            ac._guarded_input("input swipe 1 2 3 4 500")
        self.assertEqual(order, ["validate", "dispatch"])


if __name__ == "__main__":
    unittest.main()
