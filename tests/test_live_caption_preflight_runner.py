"""Focused tests for the live caption preflight runner's evidence helpers."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from publishing import live_caption_preflight as preflight

import live_caption_preflight_runner as runner


XML = '''<?xml version="1.0" encoding="UTF-8"?>
<hierarchy rotation="0">
  <node index="0" text="" class="android.widget.FrameLayout" bounds="[0,0][1080,2400]">
    <node index="0" text="" class="android.widget.ImageView" bounds="[92,368][215,491]"/>
    <node index="1" text="" class="android.widget.ImageView" bounds="[41,1046][1039,2048]"/>
    <node index="2" text="Photo/video" class="android.view.ViewGroup" bounds="[170,1173][402,1224]"/>
  </node>
</hierarchy>
'''


LIST_XML = '''<?xml version="1.0" encoding="UTF-8"?>
<hierarchy rotation="0">
  <node index="0" text="" class="android.widget.FrameLayout" bounds="[0,0][1080,2400]">
    <node index="1" text="" class="androidx.recyclerview.widget.RecyclerView" bounds="[41,625][1039,2137]"/>
  </node>
</hierarchy>
'''


class LiveRunnerReportDestinationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.trusted_root = self.root / "trusted_evidence"
        self.trusted_root.mkdir()

    def _write_context(self, result_dir: Path) -> Path:
        context_path = self.root / "context.json"
        context_path.write_text(
            json.dumps({
                "candidate_id": "cand_a",
                "candidate_store_path": str(self.root / "candidates.json"),
                "content_path": str(self.root / "content.md"),
                "image_path": str(self.root / "image.png"),
                "expected_image_sha256": "0" * 64,
                "caption_path": str(self.root / "caption.txt"),
                "expected_caption_sha256": "0" * 64,
                "destinations": ["Randomly Wired", "wiredrandomly"],
                "expected_fingerprint": "mbsid1:test",
                "identity_evidence": {},
                "result_dir": str(result_dir),
            }),
            encoding="utf-8",
        )
        return context_path

    def test_cli_rejects_outside_root_result_dir_before_guard(self):
        outside = self.root / "outside"
        context_path = self._write_context(outside)
        stderr = io.StringIO()

        with mock.patch.object(
            preflight,
            "TRUSTED_EVIDENCE_ROOT",
            self.trusted_root,
        ), mock.patch.object(
            runner.dry_run_guard,
            "assert_publish_action_allowed",
        ) as guard:
            with contextlib.redirect_stderr(stderr):
                exit_code = runner.main([
                    "--context-json",
                    str(context_path),
                ])

        self.assertEqual(exit_code, 2)
        self.assertIn("unsafe report destination", stderr.getvalue())
        self.assertIn("outside trusted evidence root", stderr.getvalue())
        guard.assert_not_called()

    def test_cli_rejects_symlink_report_target_before_guard(self):
        result_dir = self.trusted_root / "results"
        result_dir.mkdir()
        outside = self.root / "outside.json"
        outside.write_text("outside\n", encoding="utf-8")
        target = result_dir / "live_caption_preflight_cand_a.json"
        target.symlink_to(outside)
        context_path = self._write_context(result_dir)
        stderr = io.StringIO()

        with mock.patch.object(
            preflight,
            "TRUSTED_EVIDENCE_ROOT",
            self.trusted_root,
        ), mock.patch.object(
            runner.dry_run_guard,
            "assert_publish_action_allowed",
        ) as guard:
            with contextlib.redirect_stderr(stderr):
                exit_code = runner.main([
                    "--context-json",
                    str(context_path),
                ])

        self.assertEqual(exit_code, 2)
        self.assertIn("unsafe report destination", stderr.getvalue())
        self.assertIn("symlink", stderr.getvalue())
        guard.assert_not_called()
        self.assertEqual(outside.read_text(encoding="utf-8"), "outside\n")


class LiveRunnerHelperTests(unittest.TestCase):
    def test_large_image_preview_bounds_are_read_from_ui_hierarchy(self):
        self.assertEqual(
            runner._preview_bounds_from_hierarchy(XML),
            [41, 1046, 1039, 2048],
        )

    def test_missing_preview_fails_closed(self):
        self.assertIsNone(runner._preview_bounds_from_hierarchy(
            '<hierarchy><node text="Photo/video" class="android.view.ViewGroup" bounds="[0,0][10,10]"/></hierarchy>'
        ))

    def test_non_hierarchy_root_with_image_node_fails_closed(self):
        xml = (
            '<not-hierarchy><node class="android.widget.ImageView" '
            'bounds="[41,1046][1039,2048]"/></not-hierarchy>'
        )
        self.assertIsNone(runner._preview_bounds_from_hierarchy(xml))
        self.assertIsNone(runner._composer_list_bounds(xml))

    def test_keyboard_dismiss_uses_keyevent_and_checks_state(self):
        responses = [
            "mInputShown=true",
            "",
            "mInputShown=true",
            "",
            "mInputShown=false",
        ]
        with mock.patch.object(
            runner, "_run_device_command", side_effect=responses
        ) as rish_mock:
            self.assertTrue(runner._dismiss_keyboard())
        commands = [call.args[0] for call in rish_mock.call_args_list]
        self.assertEqual(
            commands,
            [
                "dumpsys input_method | grep -i mInputShown",
                "input keyevent 4",
                "dumpsys input_method | grep -i mInputShown",
                "input keyevent 4",
                "dumpsys input_method | grep -i mInputShown",
            ],
        )
        self.assertNotIn("input key 4", commands)

    def test_ocr_only_mismatch_reaches_exact_hierarchy_check(self):
        self.assertTrue(runner._caption_entry_reached_exact_check({
            "success": False, "error_code": "CAPTION_MISMATCH",
        }))

    def test_real_entry_failures_stop_before_exact_check(self):
        for error_code in (
            "WRONG_ACTIVITY",
            "CAPTION_FIELD_NOT_FOUND",
            "CAPTION_EMPTY",
            "ANDROID_COMMAND_FAILED",
        ):
            with self.subTest(error_code=error_code):
                self.assertFalse(runner._caption_entry_reached_exact_check({
                    "success": False, "error_code": error_code,
                }))

    def test_missing_entry_result_fails_closed(self):
        self.assertFalse(runner._caption_entry_reached_exact_check({}))
        self.assertFalse(runner._caption_entry_reached_exact_check(None))

    def test_empty_caption_field_is_verified(self):
        xml = '''<hierarchy><node text="Write something…" \
class="android.widget.AutoCompleteTextView" \
resource-id="com.facebook.pages.app:id/composer_input" \
bounds="[62,666][1018,974]"/></hierarchy>'''
        result = runner._verify_empty_caption_field(
            "Claude Opus 5.5 solved 26%.", xml
        )
        self.assertTrue(result["verified"], result)
        self.assertTrue(result["placeholder_only"])

    def test_existing_caption_blocks_reuse(self):
        caption = "Claude Opus 5.5 solved 26%."
        xml = (
            '<hierarchy><node text="%s" class="android.widget.EditText" '
            'resource-id="com.facebook.pages.app:id/caption" '
            'bounds="[62,666][1018,974]"/></hierarchy>' % caption
        )
        self.assertFalse(runner._verify_empty_caption_field(caption, xml)["verified"])

    def test_existing_hashtags_block_reuse(self):
        xml = (
            '<hierarchy><node text="#MachineLearning" '
            'class="android.widget.EditText" '
            'resource-id="com.facebook.pages.app:id/caption" '
            'bounds="[62,666][1018,974]"/></hierarchy>'
        )
        result = runner._verify_empty_caption_field("Any caption", xml)
        self.assertFalse(result["verified"])
        self.assertFalse(result["no_hashtags"])

    def test_composer_list_bounds_are_read_from_recycler_view(self):
        self.assertEqual(
            runner._composer_list_bounds(LIST_XML), [41, 625, 1039, 2137]
        )
        self.assertIsNone(runner._composer_list_bounds("<hierarchy/>"))

    def test_scroll_up_stays_inside_composer_list(self):
        with mock.patch.object(runner, "_run_device_command") as rish_mock, \
             mock.patch.object(runner.time, "sleep"):
            gesture = runner._scroll_composer("up", [41, 625, 1039, 2137], 289)
        self.assertEqual(gesture, [540, 1525, 540, 1237])
        rish_mock.assert_called_once_with(
            "input swipe 540 1525 540 1237 500", timeout=30
        )

    def test_edge_scroll_stays_in_list_margin_outside_text_field(self):
        with mock.patch.object(runner, "_run_device_command") as rish_mock, \
             mock.patch.object(runner.time, "sleep"):
            gesture = runner._scroll_composer_edge(
                "up", [41, 625, 1039, 2137], 289
            )
        self.assertEqual(gesture, [47, 1525, 47, 1237])
        rish_mock.assert_called_once_with(
            "input swipe 47 1525 47 1237 500", timeout=30
        )

    def test_stabilize_preview_scrolls_until_preview_is_verified(self):
        unverified = {
            "bounds": [41, 1408, 1039, 2137],
            "match": {"status": "NO_MATCH", "best": {"score": 0.74}},
        }
        verified = {
            "bounds": [41, 727, 1039, 1725],
            "match": {"status": "PREVIEW_VERIFIED", "best": {"score": 0.982}},
        }
        with mock.patch.object(
            runner, "_fresh_preview_verification", side_effect=[unverified, verified]
        ), mock.patch.object(
            runner, "capture_ui_hierarchy", return_value=LIST_XML
        ), mock.patch.object(
            runner, "_scroll_composer_edge", return_value=[47, 1917, 47, 845]
        ) as scroll_mock, mock.patch.object(
            runner, "_dismiss_keyboard", return_value=True
        ):
            result = runner._stabilize_preview(Path("/image.png"))
        self.assertTrue(result["verified"])
        self.assertEqual(result["evidence"], verified)
        self.assertEqual(len(result["scroll_attempts"]), 1)
        self.assertEqual(result["scroll_attempts"][0]["direction"], "up")
        scroll_mock.assert_called_once_with("up", [41, 625, 1039, 2137], 289)

    def test_stabilize_preview_reveals_missing_preview_node(self):
        absent = {
            "bounds": None,
            "match": {"status": "INVALID_THUMBNAIL_BOUNDS", "best": None},
        }
        verified = {
            "bounds": [41, 628, 1039, 1626],
            "match": {"status": "PREVIEW_VERIFIED", "best": {"score": 0.982}},
        }
        with mock.patch.object(
            runner, "_fresh_preview_verification", side_effect=[absent, verified]
        ), mock.patch.object(
            runner, "capture_ui_hierarchy", return_value=LIST_XML
        ), mock.patch.object(
            runner, "_scroll_composer_edge", return_value=[47, 1525, 47, 1237]
        ) as scroll_mock, mock.patch.object(
            runner, "_dismiss_keyboard", return_value=True
        ):
            result = runner._stabilize_preview(Path("/image.png"))
        self.assertTrue(result["verified"])
        self.assertEqual(result["evidence"], verified)
        self.assertEqual(len(result["scroll_attempts"]), 1)
        self.assertEqual(
            result["scroll_attempts"][0]["reason"], "preview_node_absent"
        )
        scroll_mock.assert_called_once_with("up", [41, 625, 1039, 2137], 700)

    def test_stabilize_preview_fails_closed_on_unexpected_geometry(self):
        unverified = {
            "bounds": [41, 900, 1039, 1600],
            "match": {"status": "NO_MATCH", "best": {"score": 0.74}},
        }
        with mock.patch.object(
            runner, "_fresh_preview_verification", return_value=unverified
        ), mock.patch.object(
            runner, "capture_ui_hierarchy", return_value=LIST_XML
        ), mock.patch.object(
            runner, "_scroll_composer_edge"
        ) as scroll_mock, mock.patch.object(
            runner, "_dismiss_keyboard", return_value=True
        ):
            result = runner._stabilize_preview(Path("/image.png"))
        self.assertFalse(result["verified"])
        self.assertEqual(result["scroll_attempts"], [])
        scroll_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
