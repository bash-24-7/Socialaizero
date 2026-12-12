"""Dry-run expansion tests (no UI actions, no network)."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import android_control


class ExpandDryRunTests(unittest.TestCase):
    def test_dry_run_returns_before_stability_capture(self):
        with tempfile.TemporaryDirectory() as temp_name:
            temp = Path(temp_name)
            screen = temp / "screen.png"
            changed = temp / "changed.png"
            Image.new("RGB", (120, 200), "white").save(screen)
            Image.new("RGB", (120, 200), "black").save(changed)

            digest = hashlib.sha256(screen.read_bytes()).hexdigest()
            button = {
                "left": 10,
                "top": 20,
                "right": 50,
                "bottom": 30,
                "center_x": 30,
                "center_y": 25,
                "confidence": 90,
            }
            candidate = {
                "author": "@example",
                "text": "A" * 80,
                "relevance_score": 20,
                "expansion_eligible": True,
                "show_more": dict(button),
                "screenshot_sha256": digest,
            }
            fresh = {
                "author": "@example",
                "text": "A" * 80,
                "show_more": dict(button),
            }

            with mock.patch.object(
                android_control, "OUTPUT_DIR", temp
            ), mock.patch.object(
                android_control,
                "capture_screen",
                side_effect=[screen, changed],
            ) as capture, mock.patch(
                "post_detector.analyze",
                return_value={"expansion_candidates": [fresh]},
            ):
                result = android_control.expand_x_post_and_capture(
                    candidate,
                    screenshot_path=screen,
                    dry_run=True,
                )

        self.assertIsNone(result)
        capture.assert_called_once()

    def test_dry_run_verifies_against_all_detected_posts(self):
        with tempfile.TemporaryDirectory() as temp_name:
            temp = Path(temp_name)
            screen = temp / "screen.png"
            changed = temp / "changed.png"
            Image.new("RGB", (120, 200), "white").save(screen)
            Image.new("RGB", (120, 200), "black").save(changed)

            digest = hashlib.sha256(screen.read_bytes()).hexdigest()
            button = {
                "left": 10,
                "top": 20,
                "right": 50,
                "bottom": 30,
                "center_x": 30,
                "center_y": 25,
                "confidence": 90,
            }
            candidate = {
                "author": "@example",
                "text": "A" * 80,
                "relevance_score": 20,
                "expansion_eligible": True,
                "show_more": dict(button),
                "screenshot_sha256": digest,
            }
            fresh = {
                "author": "@example",
                "text": "A" * 80,
                "relevance_score": 5,
                "show_more": dict(button),
            }

            with mock.patch.object(
                android_control, "OUTPUT_DIR", temp
            ), mock.patch.object(
                android_control,
                "capture_screen",
                side_effect=[screen, changed],
            ) as capture, mock.patch(
                "post_detector.analyze",
                return_value={
                    "expansion_candidates": [],
                    "posts": [fresh],
                },
            ):
                result = android_control.expand_x_post_and_capture(
                    candidate,
                    screenshot_path=screen,
                    dry_run=True,
                )

        self.assertIsNone(result)
        capture.assert_called_once()


class ExpandStabilityTests(unittest.TestCase):
    def _setup(self, temp, second_pixel=None):
        original = temp / "original.png"
        second = temp / "second.png"
        Image.new("RGB", (300, 400), "white").save(original)
        second_image = Image.new("RGB", (300, 400), "white")
        if second_pixel is not None:
            second_image.putpixel(second_pixel, (0, 0, 0))
        second_image.save(second)

        button = {
            "left": 100,
            "top": 200,
            "right": 160,
            "bottom": 220,
            "center_x": 130,
            "center_y": 210,
            "confidence": 90,
        }
        candidate = {
            "author": "@example",
            "text": "A" * 80,
            "relevance_score": 20,
            "expansion_eligible": True,
            "show_more": dict(button),
            "screenshot_sha256": hashlib.sha256(
                original.read_bytes()
            ).hexdigest(),
        }
        fresh = {
            "author": "@example",
            "text": "A" * 80,
            "show_more": dict(button),
        }
        return original, second, candidate, fresh

    def test_unrelated_change_outside_button_region_allows_tap(self):
        with tempfile.TemporaryDirectory() as temp_name:
            temp = Path(temp_name)
            original, second, candidate, fresh = self._setup(
                temp, second_pixel=(5, 5)
            )

            with mock.patch.object(
                android_control, "OUTPUT_DIR", temp
            ), mock.patch.object(
                android_control, "SHARED_SCREENSHOT", second
            ), mock.patch.object(
                android_control,
                "capture_screen",
                side_effect=[original, second, second],
            ), mock.patch.object(
                android_control, "_run_device_command"
            ) as device_runner, mock.patch.object(
                android_control, "FOREGROUND_VALIDATOR",
                return_value={"ok": True},
            ), mock.patch(
                "post_detector.analyze",
                return_value={
                    "expansion_candidates": [fresh],
                    "posts": [fresh],
                },
            ):
                result = android_control.expand_x_post_and_capture(
                    candidate,
                    screenshot_path=original,
                    dry_run=False,
                )

        self.assertEqual(result, temp / "latest_screen.png")
        device_runner.assert_called_once_with("input tap 130 210", timeout=30)

    def test_change_inside_button_region_refuses_tap(self):
        with tempfile.TemporaryDirectory() as temp_name:
            temp = Path(temp_name)
            original, second, candidate, fresh = self._setup(
                temp, second_pixel=(130, 210)
            )

            with mock.patch.object(
                android_control, "OUTPUT_DIR", temp
            ), mock.patch.object(
                android_control, "SHARED_SCREENSHOT", second
            ), mock.patch.object(
                android_control,
                "capture_screen",
                side_effect=[original, second],
            ), mock.patch.object(
                android_control, "_run_device_command"
            ) as device_runner, mock.patch.object(
                android_control, "FOREGROUND_VALIDATOR",
                return_value={"ok": True},
            ), mock.patch(
                "post_detector.analyze",
                return_value={
                    "expansion_candidates": [fresh],
                    "posts": [fresh],
                },
            ):
                with self.assertRaises(RuntimeError) as error:
                    android_control.expand_x_post_and_capture(
                        candidate,
                        screenshot_path=original,
                        dry_run=False,
                    )

        self.assertIn("Show more area changed", str(error.exception))
        device_runner.assert_not_called()


class ShowMoreExpansionSafetyTests(unittest.TestCase):
    def _candidate(self, marker):
        return {
            "author": "@example",
            "text": "A" * 80,
            "relevance_score": 50,
            "show_more": marker,
            "screenshot_sha256": "a" * 64,
        }

    def test_inline_marker_fails_closed_before_any_device_action(self):
        candidate = self._candidate({
            "text": "Show more",
            "source": "hierarchy-inline",
            "tap_available": False,
        })
        with mock.patch.object(
            android_control, "capture_screen"
        ) as capture, mock.patch.object(
            android_control, "_run_device_command"
        ) as rish:
            with self.assertRaises(ValueError) as error:
                android_control.expand_x_post_and_capture(
                    candidate, dry_run=False
                )
        self.assertIn("metadata is incomplete", str(error.exception))
        capture.assert_not_called()
        rish.assert_not_called()

    def test_hierarchy_marker_without_confidence_fails_closed(self):
        # Standalone hierarchy nodes have bounds but no OCR confidence, so
        # they must never become tap-ready either.
        candidate = self._candidate({
            "text": "Show more",
            "left": 10, "top": 20, "right": 50, "bottom": 30,
            "center_x": 30, "center_y": 25,
            "source": "hierarchy",
        })
        with mock.patch.object(
            android_control, "capture_screen"
        ) as capture, mock.patch.object(
            android_control, "_run_device_command"
        ) as rish:
            with self.assertRaises(ValueError) as error:
                android_control.expand_x_post_and_capture(
                    candidate, dry_run=False
                )
        self.assertIn("metadata is incomplete", str(error.exception))
        capture.assert_not_called()
        rish.assert_not_called()

    def test_ambiguous_fresh_match_refuses_tap(self):
        with tempfile.TemporaryDirectory() as temp_name:
            temp = Path(temp_name)
            original = temp / "original.png"
            Image.new("RGB", (300, 400), "white").save(original)
            button = {
                "left": 100, "top": 200, "right": 160, "bottom": 220,
                "center_x": 130, "center_y": 210, "confidence": 90,
            }
            candidate = {
                "author": "@example",
                "text": "A" * 80,
                "relevance_score": 50,
                "show_more": dict(button),
                "screenshot_sha256": hashlib.sha256(
                    original.read_bytes()
                ).hexdigest(),
            }
            fresh = {
                "author": "@example",
                "text": "A" * 80,
                "show_more": dict(button),
            }
            with mock.patch.object(
                android_control, "OUTPUT_DIR", temp
            ), mock.patch.object(
                android_control, "capture_screen", return_value=original
            ) as capture, mock.patch.object(
                android_control, "_run_device_command"
            ) as rish, mock.patch(
                "post_detector.analyze",
                return_value={"posts": [fresh, dict(fresh)]},
            ):
                with self.assertRaises(RuntimeError) as error:
                    android_control.expand_x_post_and_capture(
                        candidate, screenshot_path=original, dry_run=False
                    )
        self.assertIn("expected exactly one", str(error.exception))
        self.assertEqual(capture.call_count, 1)
        rish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
