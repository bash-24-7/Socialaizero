"""Mocked tests for Meta Business Suite Android reconnaissance.

No real app launches, screenshots, or publishing actions are made.
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import publishing.meta_business_suite_android as mbu


class MetaBusinessSuiteAndroidLaunchTests(unittest.TestCase):
    def test_launch_returns_package_name(self):
        with mock.patch.object(mbu, "launch_app") as launcher:
            package = mbu.launch_meta_business_suite()

        launcher.assert_called_once_with(mbu.DEFAULT_PACKAGE)
        self.assertEqual(package, mbu.DEFAULT_PACKAGE)

    def test_launch_failure_is_handled(self):
        with mock.patch.object(
            mbu, "launch_app", side_effect=RuntimeError("launch failed")
        ):
            with self.assertRaises(RuntimeError):
                mbu.launch_meta_business_suite()


class MetaBusinessSuiteAndroidScreenshotTests(unittest.TestCase):
    def test_screenshot_failure_returns_none(self):
        with mock.patch.object(
            mbu, "capture_screen", side_effect=RuntimeError("capture failed")
        ):
            self.assertIsNone(mbu.capture_app_screenshot())
            self.assertFalse(mbu.app_is_open_and_responsive())

    def test_missing_screenshot_returns_none(self):
        with mock.patch.object(mbu, "capture_screen", return_value="/missing.png"):
            self.assertIsNone(mbu.capture_app_screenshot())


class MetaBusinessSuiteDestinationControlsTests(unittest.TestCase):
    def test_missing_ui_controls_are_handled_safely(self):
        with mock.patch.object(
            mbu, "capture_app_screenshot", return_value=None
        ), mock.patch.object(mbu, "extract_words", return_value=[]):
            self.assertEqual(mbu.identify_destination_options(), [])
            self.assertEqual(mbu.inspect_destination_controls(), [])
            self.assertEqual(mbu.inspect_media_upload_interface(), [])
            self.assertEqual(mbu.identify_caption_entry_controls(), [])

    def test_visible_destinations_are_identified(self):
        words = [
            {"text": "Facebook Page"},
            {"text": "Instagram"},
            {"text": "Threads"},
        ]
        with mock.patch.object(
            mbu, "capture_app_screenshot", return_value=Path("/screen.png")
        ), mock.patch.object(mbu, "extract_words", return_value=words):
            self.assertEqual(
                mbu.identify_destination_options(),
                ["facebook", "instagram", "threads"],
            )

    def test_missing_destination_words_are_absent(self):
        words = [{"text": "Choose media"}, {"text": "Create"}]
        with mock.patch.object(
            mbu, "capture_app_screenshot", return_value=Path("/screen.png")
        ), mock.patch.object(mbu, "extract_words", return_value=words):
            self.assertEqual(mbu.identify_destination_options(), [])


class MetaBusinessSuiteNavigationTests(unittest.TestCase):
    def test_navigation_stops_when_expected_screen_not_identified(self):
        with mock.patch.object(
            mbu, "capture_app_screenshot", return_value=Path("/screen.png")
        ), mock.patch.object(mbu, "extract_words", return_value=[{"text": "Hello"}]):
            self.assertFalse(mbu.navigate_to_post_creation_screen())

    def test_navigation_succeeds_when_create_marker_visible(self):
        words = [{"text": "Create Post"}]
        with mock.patch.object(
            mbu, "capture_app_screenshot", return_value=Path("/screen.png")
        ), mock.patch.object(mbu, "extract_words", return_value=words):
            self.assertTrue(mbu.navigate_to_post_creation_screen())


class MetaBusinessSuiteControlTests(unittest.TestCase):
    def test_media_and_caption_controls_identified(self):
        words = [
            {"text": "Choose media"},
            {"text": "Write a caption"},
        ]
        with mock.patch.object(
            mbu, "capture_app_screenshot", return_value=Path("/screen.png")
        ), mock.patch.object(mbu, "extract_words", return_value=words):
            self.assertTrue(any("media" in m["marker"] for m in mbu.inspect_media_upload_interface()))
            self.assertTrue(any("caption" in m["marker"] for m in mbu.identify_caption_entry_controls()))


class MetaBusinessSuiteReconTests(unittest.TestCase):
    def test_recon_returns_expected_snapshot(self):
        words = [
            {"text": "Facebook Page"},
            {"text": "Instagram"},
            {"text": "Threads"},
            {"text": "Choose media"},
            {"text": "Write a caption"},
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            screenshot_path = Path(temp_dir) / "screen.png"
            screenshot_path.write_text("fake screenshot", encoding="utf-8")
            with mock.patch.object(
                mbu, "launch_meta_business_suite",
                return_value=mbu.DEFAULT_PACKAGE,
            ), mock.patch.object(
                mbu, "capture_screen", return_value=screenshot_path
            ), mock.patch.object(
                mbu, "extract_words", return_value=words
            ):
                result = mbu.recon()

        self.assertEqual(result["package"], mbu.DEFAULT_PACKAGE)
        self.assertTrue(result["app_open_and_responsive"])
        self.assertEqual(
            result["destinations"],
            ["facebook", "instagram", "threads"],
        )
        self.assertTrue(result["create_screen_identified"] or result["media_controls"] or result["caption_controls"])

    def test_recon_handles_missing_screenshot(self):
        with mock.patch.object(
            mbu, "launch_meta_business_suite",
            return_value=mbu.DEFAULT_PACKAGE,
        ), mock.patch.object(
            mbu, "capture_screen", side_effect=RuntimeError("no screenshot")
        ):
            result = mbu.recon()

        self.assertFalse(result["app_open_and_responsive"])
        self.assertEqual(result["destinations"], [])


class MetaBusinessSuiteIdentityExportTests(unittest.TestCase):
    """The identity API is re-exported for the main publisher to import."""

    def test_identity_api_is_available_from_android_module(self):
        self.assertEqual(mbu.DEFAULT_PACKAGE, "com.facebook.pages.app")
        self.assertEqual(mbu.EXPECTED_IDENTITY["account"], "Randomly Wired")
        self.assertEqual(mbu.EXPECTED_IDENTITY["page"], "Randomly Wired")
        self.assertTrue(callable(mbu.verify_publish_identity))

    def test_identity_export_rejects_ocr_only(self):
        result = mbu.verify_publish_identity(
            [{"text": "Randomly Wired"}], None, screen="composer"
        )
        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], "OCR_ONLY_EVIDENCE")


class MetaBusinessSuiteNoPublishingActionTests(unittest.TestCase):
    def test_no_publishing_actions_exist(self):
        mbu.assert_no_publishing_actions()


if __name__ == "__main__":
    unittest.main()
