"""Hermetic unit tests for foreground_guard.

No device calls, no app launches, no real rish. All Android evidence is
synthetic dumpsys text supplied through an injected ``device_runner``.
"""

import inspect
import threading
import unittest

from foreground_guard import (
    EXPECTED_X_PACKAGE,
    ForegroundSafetyError,
    current_foreground,
    ensure_foreground_app,
    guarded_input,
    validate_foreground,
)


X_FOCUS = "Window{abc123 u0 com.twitter.android/com.twitter.android.MainActivity}"
X_FOCUS_SHORT = "Window{abc124 u0 com.twitter.android/.MainActivity}"
TERMUX_FOCUS = "Window{def456 u0 com.termux/com.termux.app.TermuxActivity}"
IME_FOCUS = (
    "Window{ime001 u0 "
    "com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME IME}"
)
OVERLAY_FOCUS = (
    "Window{ovl001 u0 com.example.overlay/com.example.overlay.FloatingView OVERLAY}"
)
X_ACTIVITY = "ActivityRecord{rec1 u0 com.twitter.android/.MainActivity t42}"


def make_rish(focus=None, activity=None, fail=False, commands=None, window_raw=None):
    """Build a hermetic device_runner fake over synthetic dumpsys output."""
    window = window_raw if window_raw is not None else (
        "Windows:\n  mCurrentFocus=" + (focus if focus is not None else "null") +
        "\n  mFocusedApp=null\n"
    )
    activities = "ResumedActivity: " + (activity or "") + "\n"

    def run(command, timeout=30):
        if commands is not None:
            commands.append(command)
        if fail:
            raise RuntimeError("Shizuku command timed out after 30s")
        if "dumpsys window" in command:
            return window
        if "dumpsys activity" in command:
            return activities
        return ""

    return run


class ApiContractTests(unittest.TestCase):
    def test_public_api_names_exist(self):
        self.assertEqual(EXPECTED_X_PACKAGE, "com.twitter.android")
        self.assertTrue(issubclass(ForegroundSafetyError, RuntimeError))
        for fn in (current_foreground, validate_foreground, guarded_input,
                   ensure_foreground_app):
            self.assertTrue(callable(fn))

    def test_signatures_match_integration_contract(self):
        self.assertEqual(
            list(inspect.signature(current_foreground).parameters),
            ["device_runner", "timeout"],
        )
        vparams = inspect.signature(validate_foreground).parameters
        self.assertEqual(
            list(vparams),
            ["target_package", "expected_activity", "device_runner", "run_rish"],
        )
        self.assertEqual(vparams["target_package"].default, EXPECTED_X_PACKAGE)
        gparams = inspect.signature(guarded_input).parameters
        self.assertEqual(
            list(gparams),
            ["command", "target_package", "dispatch", "device_runner",
             "validate", "run_rish"],
        )
        self.assertEqual(
            gparams["dispatch"].kind, inspect.Parameter.KEYWORD_ONLY
        )


class CurrentForegroundTests(unittest.TestCase):
    def test_x_focus_allowed_with_strong_evidence(self):
        result = current_foreground(device_runner=make_rish(focus=X_FOCUS, activity=X_ACTIVITY))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["package"], EXPECTED_X_PACKAGE)
        self.assertIn("MainActivity", result["activity"])
        self.assertIn("window", result["raw"])
        self.assertIn("activities", result["raw"])
        self.assertEqual(result["evidence"]["package"], EXPECTED_X_PACKAGE)
        self.assertEqual(result["evidence"]["source"], "window.current_focus")

    def test_activity_dump_fallback_when_window_has_no_focus(self):
        result = current_foreground(device_runner=make_rish(focus=None, activity=X_ACTIVITY))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["package"], EXPECTED_X_PACKAGE)
        self.assertEqual(result["evidence"]["source"], "activities.resumed")

    def test_termux_focus_rejected(self):
        result = current_foreground(device_runner=make_rish(focus=TERMUX_FOCUS))
        self.assertFalse(result["ok"])
        self.assertIn("termux", result["reason"].lower())
        self.assertEqual(result["package"], "com.termux")

    def test_unknown_foreground_rejected(self):
        result = current_foreground(
            device_runner=make_rish(focus=None, activity="")
        )
        self.assertFalse(result["ok"])
        self.assertIn("establish", result["reason"].lower())

    def test_keyboard_focus_rejected(self):
        result = current_foreground(device_runner=make_rish(focus=IME_FOCUS))
        self.assertFalse(result["ok"])
        self.assertTrue(
            "keyboard" in result["reason"].lower() or "ime" in result["reason"].lower(),
            result["reason"],
        )

    def test_overlay_focus_rejected(self):
        result = current_foreground(device_runner=make_rish(focus=OVERLAY_FOCUS))
        self.assertFalse(result["ok"])
        self.assertIn("overlay", result["reason"].lower())

    def test_rish_timeout_rejected(self):
        result = current_foreground(device_runner=make_rish(fail=True))
        self.assertFalse(result["ok"])
        self.assertIn("timeout", result["reason"].lower())
        self.assertTrue(result["errors"])

    def test_uses_both_strongest_evidence_sources(self):
        commands = []
        current_foreground(device_runner=make_rish(focus=X_FOCUS, commands=commands))
        joined = " ".join(commands)
        self.assertIn("dumpsys window", joined)
        self.assertIn("dumpsys activity activities", joined)


class ValidateForegroundTests(unittest.TestCase):
    def test_success_returns_evidence_with_target(self):
        evidence = validate_foreground(device_runner=make_rish(focus=X_FOCUS))
        self.assertTrue(evidence["verified"])
        self.assertEqual(evidence["target"], EXPECTED_X_PACKAGE)
        self.assertEqual(evidence["package"], EXPECTED_X_PACKAGE)
        self.assertTrue(evidence["reason"] is None)

    def test_termux_raises(self):
        with self.assertRaises(ForegroundSafetyError) as ctx:
            validate_foreground(device_runner=make_rish(focus=TERMUX_FOCUS))
        self.assertIn("termux", str(ctx.exception).lower())

    def test_mismatched_package_raises(self):
        with self.assertRaises(ForegroundSafetyError) as ctx:
            validate_foreground(
                target_package="com.example.other",
                device_runner=make_rish(focus=X_FOCUS),
            )
        self.assertIn("mismatch", str(ctx.exception).lower())

    def test_expected_activity_short_form_matches(self):
        evidence = validate_foreground(
            expected_activity=".MainActivity",
            device_runner=make_rish(focus=X_FOCUS_SHORT),
        )
        self.assertTrue(evidence["verified"])

    def test_expected_activity_mismatch_raises(self):
        with self.assertRaises(ForegroundSafetyError) as ctx:
            validate_foreground(
                expected_activity="com.twitter.android.SearchActivity",
                device_runner=make_rish(focus=X_FOCUS),
            )
        self.assertIn("activity", str(ctx.exception).lower())

    def test_timeout_raises(self):
        with self.assertRaises(ForegroundSafetyError):
            validate_foreground(device_runner=make_rish(fail=True))


class GuardedInputTests(unittest.TestCase):
    def test_dispatches_exactly_once_and_records_everything(self):
        dispatches = []
        result = guarded_input(
            "input tap 100 200",
            device_runner=make_rish(focus=X_FOCUS),
            dispatch=lambda cmd: dispatches.append(cmd) or {"rc": 0},
        )
        self.assertEqual(dispatches, ["input tap 100 200"])
        self.assertEqual(result["status"], "sent")
        self.assertTrue(result["dispatched"])
        self.assertEqual(result["action"], "input tap 100 200")
        self.assertEqual(result["target"], EXPECTED_X_PACKAGE)
        self.assertTrue(result["evidence"]["verified"])
        self.assertEqual(result["result"], {"rc": 0})

    def test_termux_blocks_with_zero_commands(self):
        commands = []
        dispatches = []

        def dispatch(cmd):
            dispatches.append(cmd)
            return {"rc": 0}

        result = guarded_input(
            "input swipe 540 1900 540 700 500",
            device_runner=make_rish(focus=TERMUX_FOCUS, commands=commands),
            dispatch=dispatch,
        )
        self.assertFalse(result["dispatched"])
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(dispatches, [])
        self.assertIn("termux", result["reason"].lower())
        self.assertEqual(
            [c for c in commands if c.strip().startswith("input ")], []
        )

    def test_change_between_validation_and_dispatch_blocks(self):
        """A foreground that flips to Termux after an earlier check must be
        revalidated by guarded_input; no input may be dispatched."""
        sequence = [X_FOCUS, TERMUX_FOCUS]

        def flipping_rish(command, timeout=30):
            focus = sequence[0] if len(sequence) == 2 else sequence[1]
            return make_rish(focus=focus)(command, timeout=timeout)

        # External (stale) validation was fine.
        self.assertTrue(validate_foreground(device_runner=flipping_rish)["verified"])
        sequence.pop(0)

        dispatches = []
        result = guarded_input(
            "input tap 1 2",
            device_runner=flipping_rish,
            dispatch=lambda cmd: dispatches.append(cmd),
        )
        self.assertEqual(dispatches, [])
        self.assertEqual(result["status"], "blocked")

    def test_no_blind_retry_on_dispatch_failure(self):
        calls = []

        def dispatch(cmd):
            calls.append(cmd)
            raise RuntimeError("input command failed")

        result = guarded_input(
            "input tap 5 5",
            device_runner=make_rish(focus=X_FOCUS),
            dispatch=dispatch,
        )
        self.assertEqual(len(calls), 1)
        self.assertTrue(result["dispatched"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("failed", result["reason"].lower())

    def test_injected_validate_failure_blocks_without_dispatch(self):
        dispatches = []

        def validate():
            raise ForegroundSafetyError("injected validation failure")

        result = guarded_input(
            "input keyevent 4",
            validate=validate,
            dispatch=lambda cmd: dispatches.append(cmd),
        )
        self.assertEqual(dispatches, [])
        self.assertEqual(result["status"], "blocked")
        self.assertIn("injected", result["reason"].lower())

    def test_concurrent_requests_each_dispatch_once(self):
        lock = threading.Lock()
        dispatches = []

        def dispatch(cmd):
            with lock:
                dispatches.append(cmd)

        runner = make_rish(focus=X_FOCUS)
        threads = []
        results = []

        def worker(n):
            result = guarded_input(
                f"input tap {n} {n}", device_runner=runner, dispatch=dispatch
            )
            with lock:
                results.append(result)

        for n in range(8):
            thread = threading.Thread(target=worker, args=(n,))
            threads.append(thread)
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(len(results), 8)
        self.assertEqual(len(dispatches), 8)
        self.assertTrue(all(r["status"] == "sent" for r in results))


class EnsureForegroundAppTests(unittest.TestCase):
    def test_launch_failure_raises_and_does_not_retry(self):
        attempts = []

        def failing_launcher(package):
            attempts.append(package)
            raise RuntimeError("am start failed")

        with self.assertRaises(ForegroundSafetyError) as ctx:
            ensure_foreground_app(
                launcher=failing_launcher,
                device_runner=make_rish(focus=TERMUX_FOCUS),
            )
        self.assertEqual(attempts, [EXPECTED_X_PACKAGE])
        self.assertIn("launch", str(ctx.exception).lower())

    def test_success_after_launch_returns_evidence(self):
        attempts = []

        def launcher(package):
            attempts.append(package)
            return {"launched": True}

        focus = {"value": TERMUX_FOCUS}

        def runner(command, timeout=30):
            if attempts:
                focus["value"] = X_FOCUS
            return make_rish(focus=focus["value"])(command, timeout=timeout)

        evidence = ensure_foreground_app(launcher=launcher, device_runner=runner)
        self.assertEqual(attempts, [EXPECTED_X_PACKAGE])
        self.assertTrue(evidence["verified"])

    def test_already_foreground_does_not_launch(self):
        def launcher(package):
            self.fail("launcher must not be called when already foreground")

        evidence = ensure_foreground_app(
            launcher=launcher, device_runner=make_rish(focus=X_FOCUS)
        )
        self.assertTrue(evidence["verified"])


if __name__ == "__main__":
    unittest.main()
