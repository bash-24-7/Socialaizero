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
                side_effect=[original, second],
            ), mock.patch.object(
                android_control, "_run_rish"
            ) as run_rish, mock.patch(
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
        run_rish.assert_called_once()
        self.assertIn("input tap 130 210", run_rish.call_args.args[0])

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
                android_control, "_run_rish"
            ) as run_rish, mock.patch(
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
        run_rish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
