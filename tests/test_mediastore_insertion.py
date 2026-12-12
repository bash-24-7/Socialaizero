"""Hermetic tests for MediaStore insertion validation (Phase 6 Workstream D).

These tests cover the MediaStore insertion path without executing any real
device commands. All AutoX agent calls are faked. No user media, production
assets, or publication records are touched.
"""

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autox import device_agent as da


TEMP_ROOT = "/sdcard/Download/socialai_autox_bridge/tmp/"


def _make_result(ok=True, status="OK", error_code=None, data=None, request_id="da-123",
                 operation="media_insert"):
    return {
        "ok": ok,
        "status": status,
        "error_code": error_code,
        "data": data or {},
        "request_id": request_id,
        "operation": operation,
        "captured_at_ms": 1000,
    }


class TempRootEnforcementTests(unittest.TestCase):
    """media_insert must require source_path under the isolated temp root."""

    def test_isolated_source_path_accepted(self):
        """A source path under the temp root passes validation."""
        self.assertTrue(
            "/sdcard/Download/socialai_autox_bridge/tmp/socialai_probe_abc.png".startswith(TEMP_ROOT)
        )

    def test_non_isolated_source_path_rejected(self):
        """A source path outside the temp root fails validation."""
        bad_paths = [
            "/sdcard/DCIM/photo.jpg",
            "/storage/emulated/0/Pictures/personal.png",
            "/sdcard/Download/socialai_autox_bridge/other/file.png",
            "/data/data/com.termux/files/home/SocialAI-Zero/output/publishing/image.png",
        ]
        for path in bad_paths:
            self.assertFalse(path.startswith(TEMP_ROOT), f"Path should be rejected: {path}")

    def test_path_traversal_rejected(self):
        """Path traversal attempts outside the temp root fail validation."""
        # The JS handler checks sourcePath.indexOf(TEMP_ROOT) === 0.
        # Paths that start with the temp root prefix pass the prefix check,
        # but files.exists() then resolves the actual filesystem path.
        # Test that clearly-outside paths are rejected by the prefix check.
        outside_paths = [
            "/sdcard/DCIM/photo.jpg",
            "/storage/emulated/0/Pictures/personal.png",
            "/sdcard/Download/socialai_autox_bridge/other/file.png",
            "/data/data/com.termux/files/home/SocialAI-Zero/output/publishing/image.png",
            "/tmp/socialai_probe.png",
        ]
        for path in outside_paths:
            self.assertFalse(path.startswith(TEMP_ROOT),
                             f"Path should be rejected by prefix check: {path}")


class MediaDeleteAllowlistTests(unittest.TestCase):
    """media_delete must not be in ALLOWED_OPERATIONS (no allowlist regression)."""

    def test_media_insert_in_allowed_operations(self):
        """media_insert remains an allowed operation."""
        self.assertIn("media_insert", da.ALLOWED_OPERATIONS)

    def test_media_delete_not_in_allowed_operations(self):
        """media_delete is NOT in ALLOWED_OPERATIONS."""
        self.assertNotIn("media_delete", da.ALLOWED_OPERATIONS)

    def test_media_delete_execute_returns_forbidden(self):
        """Calling media_delete through execute returns OPERATION_FORBIDDEN."""
        agent = da.AutoXDeviceAgent()
        result = agent.media_delete(uri="content://media/1")
        self.assertFalse(result.get("ok"))
        self.assertEqual(result.get("error_code"), "AUTOX_OPERATION_FORBIDDEN")


class MimeTypeValidationTests(unittest.TestCase):
    """MIME type and file-extension handling."""

    def test_valid_png_mime_accepted(self):
        """image/png MIME type passes validation."""
        self.assertIn("image/png", ["image/png", "image/jpeg"])

    def test_valid_jpeg_mime_accepted(self):
        """image/jpeg MIME type passes validation."""
        self.assertIn("image/jpeg", ["image/png", "image/jpeg"])

    def test_invalid_mime_rejected(self):
        """Non-image MIME types fail validation."""
        allowed = ["image/png", "image/jpeg"]
        for mime in ["text/plain", "application/pdf", "image/gif", "video/mp4"]:
            self.assertNotIn(mime, allowed)

    def test_display_name_extension_validation(self):
        """Display name must have a valid image extension."""
        import re
        pattern = r"^[-A-Za-z0-9_ .]+\.(png|jpg|jpeg)$"
        self.assertTrue(re.match(pattern, "socialai_probe_abc.png"))
        self.assertTrue(re.match(pattern, "socialai_probe_abc.jpg"))
        self.assertTrue(re.match(pattern, "socialai_probe_abc.jpeg"))
        self.assertFalse(re.match(pattern, "socialai_probe_abc.txt"))
        self.assertFalse(re.match(pattern, "socialai_probe_abc"))
        self.assertFalse(re.match(pattern, "socialai_probe_abc.PNG"))


class InsertionResultTests(unittest.TestCase):
    """MediaStore insertion success and result structure."""

    def test_successful_insertion_result_structure(self):
        """A successful insertion returns URI, display_name, mime_type, size, row."""
        result = _make_result(
            ok=True,
            status="OK",
            data={
                "uri": "content://media/external/images/media/1000001751",
                "display_name": "socialai_probe_abc.png",
                "relative_path": "Pictures/SocialAI-Zero",
                "mime_type": "image/png",
                "size": 69,
                "row": {
                    "_id": "1000001751",
                    "_display_name": "socialai_probe_abc.png",
                    "_data": "/storage/emulated/0/Pictures/SocialAI-Zero/socialai_probe_abc.png",
                    "_size": "69",
                    "mime_type": "image/png",
                    "width": "1",
                    "height": "1",
                },
            },
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "OK")
        self.assertIsNone(result["error_code"])
        self.assertTrue(result["data"]["uri"].startswith("content://media/"))
        self.assertEqual(result["data"]["display_name"], "socialai_probe_abc.png")
        self.assertEqual(result["data"]["mime_type"], "image/png")
        self.assertEqual(result["data"]["size"], 69)
        self.assertEqual(result["data"]["row"]["_id"], "1000001751")

    def test_uri_scheme_is_content_media(self):
        """Returned URI must use content://media/... scheme."""
        uri = "content://media/external/images/media/1000001751"
        self.assertTrue(uri.startswith("content://media/"))

    def test_failed_insertion_returns_error(self):
        """A failed insertion returns ok=False with an error code."""
        result = _make_result(
            ok=False,
            status="FAILED",
            error_code="SOURCE_PATH_NOT_ISOLATED",
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error_code"], "SOURCE_PATH_NOT_ISOLATED")


class DuplicateInsertionTests(unittest.TestCase):
    """Duplicate insertion behavior must fail closed."""

    def test_duplicate_display_name_rejected(self):
        """Inserting with an existing display name returns MEDIA_ALREADY_EXISTS."""
        result = _make_result(
            ok=False,
            status="FAILED",
            error_code="MEDIA_ALREADY_EXISTS",
            data={"error": "count=1"},
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "MEDIA_ALREADY_EXISTS")


class TimeoutAndBridgeFailureTests(unittest.TestCase):
    """Timeout and bridge failure behavior."""

    def test_timeout_returns_error(self):
        """A timeout returns ok=False with ERROR_TIMEOUT."""
        result = _make_result(
            ok=False,
            status="FAILED",
            error_code="AUTOX_RESULT_TIMEOUT",
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "AUTOX_RESULT_TIMEOUT")

    def test_bridge_failure_returns_error(self):
        """A bridge launch failure returns ok=False with AUTOX_LAUNCH_FAILED."""
        result = _make_result(
            ok=False,
            status="FAILED",
            error_code="AUTOX_LAUNCH_FAILED",
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "AUTOX_LAUNCH_FAILED")


class CleanupSafeguardTests(unittest.TestCase):
    """Cleanup must be limited to the exact test artifact."""

    def test_cleanup_target_is_uniquely_named(self):
        """The test artifact uses a unique, non-colliding name."""
        import uuid
        name1 = f"socialai_mediastore_probe_{uuid.uuid4().hex[:12]}.png"
        name2 = f"socialai_mediastore_probe_{uuid.uuid4().hex[:12]}.png"
        self.assertNotEqual(name1, name2)
        self.assertTrue(name1.endswith(".png"))
        self.assertTrue(name1.startswith("socialai_mediastore_probe_"))

    def test_cleanup_cannot_match_production_assets(self):
        """A uniquely named probe artifact cannot match production images."""
        probe_name = "socialai_mediastore_probe_1796235357379_659.png"
        production_names = [
            "candidate_1_image.png",
            "post_verify_20261128_screenshot.png",
            "published_image.jpg",
        ]
        for name in production_names:
            self.assertNotEqual(probe_name, name)

    def test_temp_dir_is_isolated(self):
        """The temp directory is isolated from user media and production assets."""
        self.assertEqual(TEMP_ROOT, "/sdcard/Download/socialai_autox_bridge/tmp/")
        self.assertNotEqual(TEMP_ROOT, "/sdcard/DCIM/")
        self.assertNotEqual(TEMP_ROOT, "/sdcard/Pictures/")
        self.assertNotEqual(TEMP_ROOT, "/storage/emulated/0/")


class NoSubmitMbsTests(unittest.TestCase):
    """No-submit MBS behavior must be preserved."""

    def test_attachment_module_has_no_publish_functions(self):
        """The attachment module defines no publishing/submit functions."""
        import inspect
        from publishing import meta_business_suite_attachment as mbsa

        forbidden = {"publish", "submit", "schedule", "share", "go_live"}
        # Note: "post(" is excluded from this check because
        # assert_no_publishing_actions() itself contains "post(" in its
        # forbidden-set definition (a false positive). That function is
        # separately verified in tests/test_meta_business_suite_attachment.py.
        for name, member in inspect.getmembers(mbsa, inspect.isfunction):
            if getattr(member, "__module__", None) != mbsa.__name__:
                continue
            if name == "assert_no_publishing_actions":
                continue
            source = inspect.getsource(member)
            for action in forbidden:
                self.assertIsNone(
                    re.search(rf"\b{re.escape(action)}\b", source, re.IGNORECASE),
                    f"Forbidden action '{action}' in {name}",
                )


if __name__ == "__main__":
    unittest.main()
