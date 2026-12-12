"""Pure, fully mocked tests for device-free live composer verification."""

from __future__ import annotations

import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from publishing import live_composer_verification as lcv


CAPTION = "First paragraph states the claim.\n\nSecond paragraph supplies the evidence."
_DEFAULT_HIERARCHY = object()
FORBIDDEN_SOURCE_STRINGS = (
    "input tap",
    "attach_image_with_autox",
    "publish_candidate",
    "reserve_live_publish",
    "reconcile_reservation",
    "launch_meta_business_suite",
)


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _escape(text):
    return (text.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;")
            .replace("\n", "&#10;"))


def _caption_hierarchy(text=CAPTION):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<hierarchy rotation="0">'
        '<node index="0" text="" class="android.widget.FrameLayout" '
        'bounds="[0,0][1080,2400]">'
        '<node index="0" text="' + _escape(text) + '" '
        'class="android.widget.EditText" bounds="[40,300][1040,1200]"/>'
        '</node></hierarchy>'
    )


def _preview_hierarchy(*image_bounds):
    nodes = []
    for index, bounds in enumerate(image_bounds):
        nodes.append(
            '<node index="%d" text="" class="android.widget.ImageView" '
            'bounds="%s"/>' % (index, bounds)
        )
    nodes.append(
        '<node index="9" text="Photo/video" class="android.view.ViewGroup" '
        'bounds="[0,2300][1080,2400]"/>'
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<hierarchy rotation="0">'
        '<node index="0" text="" class="android.widget.FrameLayout" '
        'bounds="[0,0][1080,2400]">' + "".join(nodes) + '</node></hierarchy>'
    )


def _observation(root, *, status="PREVIEW_VERIFIED", error_code=None,
                 screenshot_sha256=None, hierarchy_sha256=None,
                 expected_sha256=None, bounds=None):
    screenshot = root / "preview_screenshot.png"
    screenshot.write_bytes(b"screenshot-bytes")
    hierarchy = root / "preview_hierarchy.xml"
    hierarchy.write_text(_caption_hierarchy(), encoding="utf-8")
    match = {"status": status, "best": {"score": 0.97}}
    if expected_sha256 is not None:
        match["expected_sha256"] = expected_sha256
    return {
        "status": status,
        "screenshot": str(screenshot),
        "screenshot_sha256": (
            _sha256(screenshot) if screenshot_sha256 is None else screenshot_sha256
        ),
        "hierarchy": str(hierarchy),
        "hierarchy_xml": hierarchy.read_text(encoding="utf-8"),
        "hierarchy_sha256": (
            _sha256(hierarchy) if hierarchy_sha256 is None else hierarchy_sha256
        ),
        "bounds": bounds,
        "captured_at": 1234.5,
        "words": ["First", "paragraph"],
        "match": match,
        "error_code": error_code,
    }


class CaptionEntryTests(unittest.TestCase):
    def test_constants_are_fail_closed(self):
        self.assertEqual(
            lcv.CAPTION_ENTRY_OCR_ONLY_ERRORS, frozenset({"CAPTION_MISMATCH"})
        )
        self.assertEqual(lcv.PREVIEW_MIN_DIMENSION, 500)

    def test_success_reaches_exact_check(self):
        self.assertTrue(lcv.caption_entry_reached_exact_check({"success": True}))
        self.assertTrue(lcv.caption_entry_reached_exact_check({
            "success": True, "error_code": "WRONG_ACTIVITY",
        }))

    def test_ocr_only_mismatch_reaches_exact_check(self):
        self.assertTrue(lcv.caption_entry_reached_exact_check({
            "success": False, "error_code": "CAPTION_MISMATCH",
        }))

    def test_real_entry_failures_and_missing_entries_stop(self):
        for entry in (
            {"success": False, "error_code": "CAPTION_FIELD_NOT_FOUND"},
            {"success": False, "error_code": "WRONG_ACTIVITY"},
            {},
            None,
            "success",
        ):
            with self.subTest(entry=entry):
                self.assertFalse(lcv.caption_entry_reached_exact_check(entry))


class PreviewBoundsTests(unittest.TestCase):
    def test_largest_qualifying_imageview_is_selected(self):
        xml = _preview_hierarchy(
            "[92,368][215,491]", "[41,1046][1039,2048]", "[0,0][1080,2400]"
        )
        self.assertEqual(lcv.preview_bounds_from_hierarchy(xml), [0, 0, 1080, 2400])

    def test_dimension_threshold_is_configurable(self):
        xml = _preview_hierarchy("[92,368][215,491]", "[41,1046][1039,2048]")
        self.assertEqual(
            lcv.preview_bounds_from_hierarchy(xml, min_dimension=900),
            [41, 1046, 1039, 2048],
        )
        self.assertIsNone(
            lcv.preview_bounds_from_hierarchy(xml, min_dimension=1000)
        )

    def test_undersized_or_non_image_nodes_are_ignored(self):
        self.assertIsNone(lcv.preview_bounds_from_hierarchy(
            _preview_hierarchy("[92,368][215,491]")
        ))
        self.assertIsNone(lcv.preview_bounds_from_hierarchy(
            '<hierarchy><node text="Photo/video" class="android.view.ViewGroup" '
            'bounds="[0,0][1080,2400]"/></hierarchy>'
        ))

    def test_malformed_missing_and_unexpected_xml_fail_closed(self):
        for xml in (None, "", "<hierarchy><node", "<not-hierarchy/>", b"<hierarchy/>"):
            with self.subTest(xml=xml):
                self.assertIsNone(lcv.preview_bounds_from_hierarchy(xml))

    def test_parser_failure_fails_closed(self):
        with mock.patch.object(lcv, "_parse_hierarchy_nodes", side_effect=ValueError):
            self.assertIsNone(lcv.preview_bounds_from_hierarchy(
                _preview_hierarchy("[41,1046][1039,2048]")
            ))


class CapturePreviewObservationTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.evidence = self.root / "evidence"
        self.screenshot = self.root / "raw_screenshot.png"
        self.screenshot.write_bytes(b"raw-screenshot")
        self.image = self.root / "expected.png"
        self.image.write_bytes(b"expected-image-bytes")
        self.hierarchy = _preview_hierarchy("[41,1046][1039,2048]")
        self.match = {
            "status": "PREVIEW_VERIFIED",
            "best": {"score": 0.982},
            "expected_sha256": _sha256(self.image),
        }

    def _capture(self, **overrides):
        kwargs = {
            "image_path": self.image,
            "evidence_dir": self.evidence,
            "capture_screenshot": lambda: self.screenshot,
            "capture_hierarchy": lambda: self.hierarchy,
            "get_words": lambda path: ["live", "words"],
            "now": lambda: 1234.5,
        }
        kwargs.update(overrides)
        return lcv.capture_preview_observation(**kwargs)

    def test_verified_observation_copies_hashes_and_builds_exact_request(self):
        with mock.patch.object(lcv.avi, "match_preview", return_value=self.match) as matched:
            result = self._capture()

        self.assertEqual(result["status"], "PREVIEW_VERIFIED")
        self.assertIsNone(result["error_code"])
        self.assertEqual(
            set(result),
            {"status", "screenshot", "screenshot_sha256", "hierarchy",
             "hierarchy_xml", "hierarchy_sha256", "bounds", "captured_at",
             "words", "match", "error_code"},
        )
        stable_screenshot = self.evidence / "preview_screenshot.png"
        stable_hierarchy = self.evidence / "preview_hierarchy.xml"
        self.assertTrue(stable_screenshot.is_file())
        self.assertTrue(stable_hierarchy.is_file())
        self.assertEqual(result["screenshot"], str(stable_screenshot))
        self.assertEqual(result["hierarchy"], str(stable_hierarchy))
        self.assertEqual(result["screenshot_sha256"], _sha256(stable_screenshot))
        self.assertEqual(result["hierarchy_sha256"], _sha256(stable_hierarchy))
        self.assertEqual(result["hierarchy_xml"], self.hierarchy)
        self.assertEqual(result["bounds"], [41, 1046, 1039, 2048])
        self.assertEqual(result["captured_at"], 1234.5)
        self.assertEqual(result["words"], ["live", "words"])
        self.assertEqual(result["match"], self.match)

        args, kwargs = matched.call_args
        self.assertEqual(kwargs, {})
        self.assertEqual(len(args), 3)
        self.assertEqual(args[0], {
            "screenshot": str(stable_screenshot),
            "screenshot_sha256": _sha256(stable_screenshot),
            "captured_at": 1234.5,
            "preview": {
                "id": "live-preview", "bounds": [41, 1046, 1039, 2048],
            },
        })
        self.assertEqual(args[1], self.image)
        self.assertEqual(args[2], _sha256(self.image))

    def test_missing_bounds_send_none_preview(self):
        with mock.patch.object(lcv.avi, "match_preview", return_value=self.match) as matched:
            result = self._capture(
                capture_hierarchy=lambda: _preview_hierarchy("[1,1][10,10]")
            )
        self.assertIsNone(result["bounds"])
        self.assertIsNone(matched.call_args.args[0]["preview"])

    def test_zero_timestamp_is_honored(self):
        with mock.patch.object(lcv.avi, "match_preview", return_value=self.match) as matched:
            result = self._capture(now=lambda: 0)
        self.assertEqual(result["captured_at"], 0.0)
        self.assertEqual(matched.call_args.args[0]["captured_at"], 0.0)

    def test_unverified_match_uses_match_status_as_error_code(self):
        match = {"status": "NO_MATCH", "best": {"score": 0.42}}
        with mock.patch.object(lcv.avi, "match_preview", return_value=match):
            result = self._capture()
        self.assertEqual(result["status"], "PREVIEW_NOT_VERIFIED")
        self.assertEqual(result["error_code"], "NO_MATCH")

    def test_low_score_is_rejected_even_with_verified_status(self):
        match = {"status": "PREVIEW_VERIFIED", "best": {"score": 0.5}}
        with mock.patch.object(lcv.avi, "match_preview", return_value=match):
            result = self._capture()
        self.assertEqual(result["status"], "PREVIEW_NOT_VERIFIED")
        self.assertEqual(result["error_code"], "PREVIEW_NOT_VERIFIED")

    def test_missing_screenshot_fails_closed_without_matcher(self):
        with mock.patch.object(lcv.avi, "match_preview") as matched:
            result = self._capture(capture_screenshot=lambda: None)
        self.assertEqual(result["status"], "PREVIEW_NOT_VERIFIED")
        self.assertEqual(result["error_code"], "SCREENSHOT_UNAVAILABLE")
        matched.assert_not_called()

    def test_unreadable_screenshot_path_fails_closed(self):
        missing = self.root / "absent.png"
        with mock.patch.object(lcv.avi, "match_preview") as matched:
            result = self._capture(capture_screenshot=lambda: missing)
        self.assertEqual(result["error_code"], "SCREENSHOT_UNAVAILABLE")
        matched.assert_not_called()

    def test_transient_hierarchy_failure_is_retried(self):
        calls = {"count": 0}

        def flaky_hierarchy():
            calls["count"] += 1
            return "  " if calls["count"] == 1 else self.hierarchy

        with mock.patch.object(lcv.time, "sleep") as sleeper, mock.patch.object(
            lcv.avi, "match_preview", return_value=self.match
        ):
            result = self._capture(capture_hierarchy=flaky_hierarchy)
        self.assertEqual(result["status"], "PREVIEW_VERIFIED")
        self.assertEqual(calls["count"], 2)
        sleeper.assert_called_once_with(0.25)

    def test_missing_hierarchy_fails_closed_without_matcher(self):
        with mock.patch.object(lcv.avi, "match_preview") as matched:
            result = self._capture(capture_hierarchy=lambda: "  ")
        self.assertEqual(result["status"], "PREVIEW_NOT_VERIFIED")
        self.assertEqual(result["error_code"], "HIERARCHY_UNAVAILABLE")
        matched.assert_not_called()

    def test_capture_exceptions_fail_closed(self):
        with mock.patch.object(lcv.avi, "match_preview") as matched:
            result = self._capture(
                capture_screenshot=mock.Mock(side_effect=RuntimeError("no screen"))
            )
        self.assertEqual(result["error_code"], "SCREENSHOT_UNAVAILABLE")
        matched.assert_not_called()

    def test_defaults_resolve_to_declared_providers(self):
        with mock.patch.object(
            lcv.attachment, "capture_screenshot", return_value=self.screenshot
        ) as shot, mock.patch.object(
            lcv.android_control, "capture_ui_hierarchy", return_value=self.hierarchy
        ) as hierarchy, mock.patch.object(
            lcv.attachment, "get_ocr_words", return_value=["default", "words"]
        ) as words, mock.patch.object(
            lcv.avi, "match_preview", return_value=self.match
        ):
            result = lcv.capture_preview_observation(
                self.image,
                evidence_dir=self.evidence,
                now=lambda: 1234.5,
            )
        shot.assert_called_once_with()
        hierarchy.assert_called_once_with()
        words.assert_called_once_with(
            str(self.evidence / "preview_screenshot.png")
        )
        self.assertEqual(result["status"], "PREVIEW_VERIFIED")
        self.assertEqual(result["words"], ["default", "words"])


class VerifyComposerMatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.image_sha256 = "a" * 64

    def _verify(self, observation, *, caption=CAPTION,
                hierarchy=_DEFAULT_HIERARCHY,
                words=None, prefix="", image_sha256=None):
        return lcv.verify_composer_match(
            caption=caption,
            hierarchy_xml=(
                _caption_hierarchy()
                if hierarchy is _DEFAULT_HIERARCHY else hierarchy
            ),
            words=[CAPTION] if words is None else words,
            preview_observation=observation,
            image_sha256=self.image_sha256 if image_sha256 is None else image_sha256,
            error_code_prefix=prefix,
        )

    def test_exact_caption_plus_verified_preview_succeeds(self):
        observation = _observation(
            self.root, expected_sha256=self.image_sha256,
            bounds=[41, 1046, 1039, 2048],
        )
        result = self._verify(observation)
        self.assertTrue(result["success"])
        self.assertIsNone(result["error_code"])
        self.assertEqual(result["caption"]["status"], "CAPTION_EXACT_MATCH")
        self.assertEqual(result["preview"], observation)

    def test_caption_failure_wins_even_with_verified_preview(self):
        observation = _observation(self.root, expected_sha256=self.image_sha256)
        result = self._verify(
            observation, hierarchy=_caption_hierarchy(CAPTION + " extra")
        )
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_NOT_EXACTLY_VISIBLE")

    def test_ocr_words_alone_are_never_enough(self):
        observation = _observation(self.root, expected_sha256=self.image_sha256)
        result = self._verify(observation, hierarchy=None, words=[CAPTION])
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_HIERARCHY_UNAVAILABLE")

    def test_preview_failure_uses_observation_error_code(self):
        observation = _observation(
            self.root, status="PREVIEW_NOT_VERIFIED", error_code="NO_MATCH",
            expected_sha256=self.image_sha256,
        )
        result = self._verify(observation)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "NO_MATCH")

    def test_preview_status_without_error_code_fails_closed(self):
        observation = _observation(self.root, expected_sha256=self.image_sha256)
        observation["status"] = "UNKNOWN"
        result = self._verify(observation)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "PREVIEW_NOT_VERIFIED")

    def test_screenshot_hash_mismatch_fails_closed(self):
        observation = _observation(
            self.root, screenshot_sha256="0" * 64,
            expected_sha256=self.image_sha256,
        )
        result = self._verify(observation)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "PREVIEW_NOT_VERIFIED")

    def test_hierarchy_hash_mismatch_fails_closed(self):
        observation = _observation(
            self.root, hierarchy_sha256="0" * 64,
            expected_sha256=self.image_sha256,
        )
        result = self._verify(observation)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "PREVIEW_NOT_VERIFIED")

    def test_missing_hash_files_are_ignored(self):
        observation = _observation(self.root, expected_sha256=self.image_sha256)
        Path(observation["screenshot"]).unlink()
        Path(observation["hierarchy"]).unlink()
        result = self._verify(observation)
        self.assertTrue(result["success"])

    def test_expected_image_hash_mismatch_fails_closed(self):
        observation = _observation(self.root, expected_sha256="b" * 64)
        result = self._verify(observation)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "PREVIEW_NOT_VERIFIED")

    def test_error_code_prefix_applies_to_failures_only(self):
        observation = _observation(self.root, expected_sha256=self.image_sha256)
        self.assertEqual(
            self._verify(observation, prefix="LIVE_")["error_code"], None
        )
        caption_failure = self._verify(
            observation, prefix="LIVE_", hierarchy=_caption_hierarchy("wrong")
        )
        self.assertEqual(caption_failure["error_code"],
                         "LIVE_CAPTION_NOT_EXACTLY_VISIBLE")
        preview_failure = self._verify(
            _observation(self.root, status="PREVIEW_NOT_VERIFIED",
                         error_code="NO_MATCH", expected_sha256=self.image_sha256),
            prefix="LIVE_",
        )
        self.assertEqual(preview_failure["error_code"], "LIVE_NO_MATCH")


class SourceSafetyTests(unittest.TestCase):
    def test_module_has_no_device_action_strings(self):
        source = Path(lcv.__file__).read_text(encoding="utf-8")
        for forbidden in FORBIDDEN_SOURCE_STRINGS:
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
