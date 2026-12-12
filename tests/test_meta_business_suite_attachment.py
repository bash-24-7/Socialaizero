"""Mocked tests for controlled Meta Business Suite image attachment.

No real app launches, taps, screenshots, or publishing actions are performed.
"""

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import publishing.meta_business_suite_attachment as attachment
from publishing.dry_run_guard import PublishingSafetyError

COMPOSER_ACTIVITY = "com.facebook.pages.app/com.facebook.pages.bizapp_di.root.activity.BizComposerEditActivity"


def word(text, top, left, width=100, height=20, confidence=90.0):
    return {
        "text": text,
        "top": top,
        "left": left,
        "width": width,
        "height": height,
        "confidence": confidence,
    }


def composer_words():
    return [word("Photo/video", 1183, 174, width=225, height=32)]


def picker_words():
    return [word("Gallery", 100, 100, confidence=80), word("image_abc123", 300, 200, confidence=88)]


def post_words():
    return [word("Attached", 1000, 200, confidence=85), word("Image 1", 1100, 200, confidence=82)]


def create_candidate(temp_root, candidate_id="cand_attach", image_bytes=None):
    candidate_dir = Path(temp_root) / "output" / "content" / candidate_id
    candidate_dir.mkdir(parents=True, exist_ok=True)
    image_path = candidate_dir / "image.png"
    if image_bytes is None:
        Image.new("RGB", (2, 2), "white").save(image_path)
    else:
        image_path.write_bytes(image_bytes)

    return {
        "candidate_id": candidate_id,
        "author": "@alice",
        "text": "A relevant AI safety post.",
        "content_generation_status": "COMPLETED",
        "image_generation_status": "COMPLETED",
        "generated_image_path": str(image_path),
    }


class CandidateTestCase(unittest.TestCase):
    """Test case with candidate-dir patching helpers (hermetic, no real paths)."""

    def patch_candidate_dirs(self, temp_dir):
        patchers = [
            mock.patch.object(attachment, "BASE_DIR", Path(temp_dir)),
            mock.patch.object(attachment, "CONTENT_OUTPUT_DIR", Path(temp_dir) / "output" / "content"),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        return patchers


class CandidateImageValidationTests(CandidateTestCase):
    def test_valid_candidate_image_returns_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate = create_candidate(temp_dir)
            self.patch_candidate_dirs(temp_dir)
            path = attachment.validate_candidate_image(candidate)
            self.assertTrue(path.is_file())
            self.assertGreater(path.stat().st_size, 0)
            self.assertEqual(path.parent.name, "cand_attach")

    def test_missing_image(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate = create_candidate(temp_dir)
            self.patch_candidate_dirs(temp_dir)
            Path(candidate["generated_image_path"]).unlink()
            with self.assertRaises(ValueError) as caught:
                attachment.validate_candidate_image(candidate)
            self.assertEqual(caught.exception.args[0], "IMAGE_NOT_FOUND")

    def test_empty_image(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate = create_candidate(temp_dir, image_bytes=b"")
            self.patch_candidate_dirs(temp_dir)
            with self.assertRaises(ValueError) as caught:
                attachment.validate_candidate_image(candidate)
            self.assertEqual(caught.exception.args[0], "IMAGE_EMPTY")

    def test_wrong_candidate_image(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            wrong_candidate = create_candidate(temp_dir, candidate_id="cand_wrong")
            candidate = create_candidate(temp_dir, candidate_id="cand_attach")
            self.patch_candidate_dirs(temp_dir)
            # Point candidate A at B's image path.
            candidate["generated_image_path"] = wrong_candidate["generated_image_path"]
            with self.assertRaises(ValueError) as caught:
                attachment.validate_candidate_image(candidate)
            self.assertEqual(caught.exception.args[0], "IMAGE_NOT_IN_CANDIDATE_DIR")

    def test_image_not_openable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate = create_candidate(temp_dir, image_bytes=b"not-an-image")
            self.patch_candidate_dirs(temp_dir)
            with self.assertRaises(ValueError) as caught:
                attachment.validate_candidate_image(candidate)
            self.assertEqual(caught.exception.args[0], "IMAGE_NOT_OPENABLE")


class AttachCandidateImageTests(CandidateTestCase):
    def test_attach_success(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate = create_candidate(temp_dir)
            self.patch_candidate_dirs(temp_dir)

            def get_ocr(path):
                if str(path).endswith("/composer.png"):
                    return composer_words()
                if str(path).endswith("/picker.png"):
                    return picker_words()
                return post_words()

            picker = {
                "screenshot": Path("/picker.png"),
                "activity": "BizMediaPickerActivity",
                "controls": picker_words(),
                "words": picker_words(),
            }
            with mock.patch.object(attachment, "capture_screen", return_value=Path("/composer.png")), mock.patch.object(
                attachment, "get_foreground_activity", return_value=COMPOSER_ACTIVITY
            ), mock.patch.object(attachment, "get_ocr_words", side_effect=get_ocr), mock.patch.object(
                attachment, "open_media_picker", return_value=picker
            ), mock.patch.object(
                attachment, "select_socialai_zero_album", return_value=picker
            ), mock.patch.object(
                attachment, "extract_words", return_value=picker_words()
            ), mock.patch.object(
                attachment, "select_image", return_value=Path("/post_selection.png")
            ), mock.patch.object(
                attachment,
                "confirm_picker_selection",
                return_value={
                    "screenshot": Path("/confirmed.png"),
                    "activity": COMPOSER_ACTIVITY,
                    "composer_verified": True,
                },
            ):
                result = attachment.attach_candidate_image(candidate)

            self.assertTrue(result["success"])
            self.assertEqual(result["error_code"], "ATTACHMENT_COMPLETED")
            self.assertTrue(result["attachment_verified"])
            self.assertEqual(result["candidate_id"], "cand_attach")
            self.assertEqual(result["image_path"], candidate["generated_image_path"])
            self.assertIn("composer", result["screenshot_paths"])
            self.assertIn("picker", result["screenshot_paths"])
            self.assertIn("post_selection", result["screenshot_paths"])

    def test_wrong_activity(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate = create_candidate(temp_dir)
            self.patch_candidate_dirs(temp_dir)
            with mock.patch.object(
                attachment, "capture_screen", return_value=Path("/composer.png")
            ), mock.patch.object(
                attachment, "get_foreground_activity", return_value="com.facebook.pages.app/other.Activity"
            ), mock.patch.object(attachment, "get_ocr_words", return_value=[]):
                result = attachment.attach_candidate_image(candidate)

            self.assertFalse(result["success"])
            self.assertEqual(result["error_code"], "WRONG_ACTIVITY")

    def test_missing_photo_control(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate = create_candidate(temp_dir)
            self.patch_candidate_dirs(temp_dir)
            with mock.patch.object(
                attachment, "capture_screen", return_value=Path("/composer.png")
            ), mock.patch.object(
                attachment, "get_foreground_activity", return_value=COMPOSER_ACTIVITY
            ), mock.patch.object(attachment, "get_ocr_words", return_value=[]):
                result = attachment.attach_candidate_image(candidate)

            self.assertFalse(result["success"])
            self.assertEqual(result["error_code"], "MEDIA_CONTROL_NOT_FOUND")

    def test_picker_not_opened(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate = create_candidate(temp_dir)
            self.patch_candidate_dirs(temp_dir)

            def get_ocr(path):
                if str(path).endswith("/composer.png"):
                    return composer_words()
                return []

            with mock.patch.object(
                attachment, "capture_screen", return_value=Path("/composer.png")
            ), mock.patch.object(
                attachment, "get_foreground_activity", return_value=COMPOSER_ACTIVITY
            ), mock.patch.object(
                attachment, "get_ocr_words", side_effect=get_ocr
            ), mock.patch.object(
                attachment,
                "open_media_picker",
                side_effect=ValueError("PICKER_NOT_OPENED"),
            ):
                result = attachment.attach_candidate_image(candidate)

            self.assertFalse(result["success"])
            self.assertEqual(result["error_code"], "PICKER_NOT_OPENED")

    def test_image_not_accessible(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate = create_candidate(temp_dir)
            self.patch_candidate_dirs(temp_dir)

            def get_ocr(path):
                if str(path).endswith("/composer.png"):
                    return composer_words()
                if str(path).endswith("/picker.png"):
                    return picker_words()
                return []

            picker = {
                "screenshot": Path("/picker.png"),
                "activity": "BizMediaPickerActivity",
                "controls": picker_words(),
                "words": picker_words(),
            }
            with mock.patch.object(attachment, "capture_screen", return_value=Path("/composer.png")), mock.patch.object(
                attachment, "get_foreground_activity", return_value=COMPOSER_ACTIVITY
            ), mock.patch.object(attachment, "get_ocr_words", side_effect=get_ocr), mock.patch.object(
                attachment, "open_media_picker", return_value=picker
            ), mock.patch.object(
                attachment, "select_socialai_zero_album", return_value=picker
            ), mock.patch.object(
                attachment, "find_generated_image_in_picker", return_value=None
            ):
                result = attachment.attach_candidate_image(candidate)

            self.assertFalse(result["success"])
            self.assertEqual(result["error_code"], "IMAGE_NOT_ACCESSIBLE")

    def test_attachment_not_verified(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate = create_candidate(temp_dir)
            self.patch_candidate_dirs(temp_dir)

            def get_ocr(path):
                if str(path).endswith("/composer.png"):
                    return composer_words()
                if str(path).endswith("/picker.png"):
                    return picker_words()
                return []

            picker = {
                "screenshot": Path("/picker.png"),
                "activity": "BizMediaPickerActivity",
                "controls": picker_words(),
                "words": picker_words(),
            }
            with mock.patch.object(attachment, "capture_screen", return_value=Path("/composer.png")), mock.patch.object(
                attachment, "get_foreground_activity", return_value=COMPOSER_ACTIVITY
            ), mock.patch.object(attachment, "get_ocr_words", side_effect=get_ocr), mock.patch.object(
                attachment, "open_media_picker", return_value=picker
            ), mock.patch.object(
                attachment, "select_socialai_zero_album", return_value=picker
            ), mock.patch.object(
                attachment, "find_generated_image_in_picker",
                return_value={
                    "text": "image_abc123",
                    "center_x": 250,
                    "center_y": 310,
                },
            ), mock.patch.object(
                attachment, "select_image", return_value=Path("/post_selection.png")
            ), mock.patch.object(
                attachment,
                "confirm_picker_selection",
                return_value={
                    "screenshot": Path("/confirmed.png"),
                    "activity": COMPOSER_ACTIVITY,
                    "composer_verified": True,
                },
            ):
                result = attachment.attach_candidate_image(candidate)

            self.assertFalse(result["success"])
            self.assertEqual(result["error_code"], "ATTACHMENT_NOT_VERIFIED")

    def test_invalid_candidate(self):
        result = attachment.attach_candidate_image("not-a-dict")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "INVALID_CANDIDATE")


class AttachmentNameEvidenceTests(unittest.TestCase):
    def test_generic_marker_without_image_name_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_root:
            candidate = create_candidate(temp_root, candidate_id="cand_alpha")
            with mock.patch.object(
                attachment, "CONTENT_OUTPUT_DIR",
                Path(temp_root) / "output" / "content",
            ), mock.patch.object(
                attachment, "BASE_DIR", Path(temp_root)
            ):
                result = attachment.verify_attachment(
                    [word("Attached", 100, 200, confidence=95)],
                    candidate,
                    candidate["generated_image_path"],
                )
        self.assertIsNone(result)

    def test_named_image_evidence_is_accepted(self):
        with tempfile.TemporaryDirectory() as temp_root:
            candidate = create_candidate(temp_root, candidate_id="cand_alpha")
            with mock.patch.object(
                attachment, "CONTENT_OUTPUT_DIR",
                Path(temp_root) / "output" / "content",
            ), mock.patch.object(
                attachment, "BASE_DIR", Path(temp_root)
            ):
                result = attachment.verify_attachment(
                    [word("image cand_alpha attached", 100, 200,
                          confidence=95)],
                    candidate,
                    candidate["generated_image_path"],
                )
        self.assertIsNotNone(result)
        self.assertEqual(result["marker"], "candidate_or_image_name")


class AttachmentIdentityCanonicalizationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.image = self.root / "candidate.png"
        Image.new("RGB", (7, 5), "white").save(self.image)
        self.identity = {
            "filename": self.image.name,
            "sha256": hashlib.sha256(self.image.read_bytes()).hexdigest(),
            "dimensions": (7, 5),
            "export_path": str(self.image),
        }

    def test_canonicalizer_observes_exact_current_file(self):
        result = attachment.canonicalize_attachment_identity(self.identity)
        self.assertEqual(result["filename"], self.image.name)
        self.assertEqual(result["sha256"], self.identity["sha256"])
        self.assertEqual(result["dimensions"], (7, 5))
        self.assertEqual(result["export_path"], str(self.image.resolve()))

    def test_canonicalizer_rejects_changed_hash_filename_or_dimensions(self):
        changed = dict(self.identity, sha256="0" * 64)
        self.assertIsNone(
            attachment.canonicalize_attachment_identity(changed)
        )
        renamed = dict(self.identity, filename="different.png")
        self.assertIsNone(
            attachment.canonicalize_attachment_identity(renamed)
        )
        resized = dict(self.identity, dimensions=(5, 7))
        self.assertIsNone(
            attachment.canonicalize_attachment_identity(resized)
        )

    def test_canonicalizer_resolves_alias_to_canonical_regular_file(self):
        alias = self.root / "alias.png"
        alias.symlink_to(self.image)
        identity = dict(self.identity, export_path=str(alias))
        result = attachment.canonicalize_attachment_identity(identity)
        self.assertEqual(result["export_path"], str(self.image.resolve()))


class ForegroundActivityTests(unittest.TestCase):
    def test_transient_null_focus_does_not_hide_composer(self):
        output = "\n".join([
            "  mCurrentFocus=null",
            "  mCurrentFocus=Window{abc u0 " + COMPOSER_ACTIVITY + "}",
        ])
        with mock.patch.object(attachment, "_run_device_command", return_value=output):
            self.assertEqual(attachment.get_foreground_activity(), COMPOSER_ACTIVITY)

    def test_null_focus_only_fails_closed(self):
        with mock.patch.object(
            attachment, "_run_device_command", return_value="  mCurrentFocus=null"
        ):
            self.assertIsNone(attachment.get_foreground_activity())


class DeviceTapGuardTests(unittest.TestCase):
    """Coordinate-only taps fail closed; scoped taps use the shared guard."""

    def test_direct_tap_emits_no_command_in_default_dry_run(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(attachment, "capture_screen", return_value=Path("/screen.png")), mock.patch.object(
            attachment, "_run_device_command"
        ) as rish:
            with self.assertRaises(ValueError):
                attachment.tap(120, 340, sleep_seconds=0, label="Photo/video")
        rish.assert_not_called()

    def test_direct_tap_blocked_when_live_marker_is_missing(self):
        flags_only = {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0"}
        with mock.patch.dict(os.environ, flags_only, clear=True), mock.patch.object(
            attachment, "capture_screen", return_value=Path("/screen.png")
        ), mock.patch.object(
            attachment, "_run_device_command"
        ) as rish:
            with self.assertRaises(ValueError):
                attachment.tap(
                    120, 340, sleep_seconds=0, label="Photo/video"
                )
        rish.assert_not_called()

    def test_direct_tap_emits_no_command_on_malformed_config(self):
        malformed = {
            "PUBLISHING_ENABLED": "yes",
            "PUBLISHING_DRY_RUN": "maybe",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        with mock.patch.dict(os.environ, malformed, clear=True), mock.patch.object(attachment, "capture_screen", return_value=Path("/screen.png")), mock.patch.object(
            attachment, "_run_device_command"
        ) as rish:
            with self.assertRaises(ValueError):
                attachment.tap(120, 340, sleep_seconds=0, label="Photo/video")
        rish.assert_not_called()

    def test_direct_tap_emits_no_command_when_publishing_disabled(self):
        disabled = {
            "PUBLISHING_ENABLED": "0",
            "PUBLISHING_DRY_RUN": "0",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        with mock.patch.dict(os.environ, disabled, clear=True), mock.patch.object(attachment, "capture_screen", return_value=Path("/screen.png")), mock.patch.object(
            attachment, "_run_device_command"
        ) as rish:
            with self.assertRaises(ValueError):
                attachment.tap(120, 340, sleep_seconds=0, label="Photo/video")
        rish.assert_not_called()

    def test_direct_tap_is_blocked_even_with_explicit_live_config(self):
        live = {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "0",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        with mock.patch.dict(os.environ, live, clear=True), mock.patch.object(
            attachment, "_run_device_command"
        ) as rish:
            with self.assertRaises(ValueError):
                attachment.tap(
                    120, 340, sleep_seconds=0, label="Photo/video"
                )
        rish.assert_not_called()

    def test_select_image_inherits_the_guard(self):
        # select_image delegates to the same guarded tap helper; no device
        # command may escape under dry-run even for a plausible control.
        control = {"center_x": 200, "center_y": 400, "text": "Photo/video"}
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            attachment,
            "get_foreground_activity",
            return_value="com.facebook.pages.app/BizMediaPickerActivity",
        ), mock.patch.object(
            attachment, "capture_screen", return_value=Path("/screen.png")
        ), mock.patch.object(
            attachment, "_run_device_command"
        ) as rish:
            with self.assertRaises(PublishingSafetyError):
                attachment.select_image(control)
        rish.assert_not_called()


class NoPublishingActionsTests(unittest.TestCase):
    def test_no_publishing_actions_exist(self):
        attachment.assert_no_publishing_actions()


if __name__ == "__main__":
    unittest.main()
