"""Regression tests for the input compatibility needed by video discovery."""
import unittest
from unittest import mock

import android_control


class InputNumberParsingTests(unittest.TestCase):
    def test_tap_numbers_skip_both_command_words(self):
        self.assertEqual(android_control._numbers("input tap 10 20", 2), [10, 20])

    def test_swipe_numbers_skip_both_command_words(self):
        self.assertEqual(
            android_control._numbers("input swipe 1 2 3 4 500", 5),
            [1, 2, 3, 4, 500],
        )

    def test_malformed_numbers_still_fail_closed(self):
        with self.assertRaises(android_control.ShizukuCommandError):
            android_control._numbers("input swipe 1 2", 5)
        with self.assertRaises(android_control.ShizukuCommandError):
            android_control._numbers("input tap left right", 2)

    def test_swipe_dispatch_preserves_exact_arguments(self):
        with mock.patch.object(android_control, "_agent_ok", return_value={}), \
                mock.patch.object(android_control, "_agent") as agent:
            result = android_control._dispatch("input swipe 1 2 3 4 500", 30)
        self.assertEqual(result, "OK\n")
        agent.return_value.swipe.assert_called_once_with(1, 2, 3, 4, 500)


if __name__ == "__main__":
    unittest.main()
