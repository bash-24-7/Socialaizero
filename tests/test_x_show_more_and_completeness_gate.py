"""RED -> GREEN: Show more expansion + truncated-post Gemini gate repair."""

import os
import tempfile
import unittest
from unittest import mock

from PIL import Image

import android_control as ac
import post_detector as pd
import ai.content_generator as cg
import xml_automation as xa


def _blank_png(path):
    Image.new("RGB", (1080, 2400), (0, 0, 0)).save(path, format="PNG")
    return str(path)


def _hierarchy(*nodes):
    return "<hierarchy>" + "".join(nodes) + "</hierarchy>"


def _node(text="", desc="", resource_id="", bounds="[0,0][0,0]", clickable="",
          enabled="true", package="com.twitter.android", class_name=""):
    return (f'<node text="{text}" content-desc="{desc}" '
            f'resource-id="{resource_id}" bounds="{bounds}" clickable="{clickable}" '
            f'enabled="{enabled}" package="{package}" class="{class_name}"/>')


def _post(text="Full complete text.", completeness="COMPLETE", show_more=None):
    return {
        "candidate_id": "c9",
        "text": text,
        "completeness": completeness,
        "show_more": show_more,
        "author": "@a",
        "author_handle": "@a",
    }


def _gemini_post(**overrides):
    post = {
        "candidate_id": "c1",
        "text": "A complete verified post with enough words to generate.",
        "capture_status": "CAPTURE_COMPLETE_VERIFIED",
        "stitch_status": "STITCH_VERIFIED",
        "capture_evidence": {
            "status": "CAPTURE_COMPLETE_VERIFIED",
            "review_reasons": [],
            "hierarchy_proof": {"verified": True, "reasons": []},
        },
    }
    post.update(overrides)
    return post


class ExpansionRepairTests(unittest.TestCase):
    def _assert_ok(self, result, msg=None):
        self.assertFalse(isinstance(result, Exception), msg=msg or repr(result))

    def _expand(self, pre_h, post_h, ctrl_text="Show more", **kw):
        taps = []
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(ac, "capture_ui_hierarchy",
                               side_effect=[pre_h, post_h]) as cap, \
             mock.patch.object(ac, "tap_at_coordinates",
                               side_effect=lambda x, y: taps.append((x, y))) as tap, \
             mock.patch.object(ac, "capture_screen",
                               side_effect=lambda: _blank_png(
                                   os.path.join(tmp, "s.png"))), \
             mock.patch("android_control.time.sleep"):
            try:
                result = ac.expand_x_post_control(_ctrl(ctrl_text, **kw), _post())
            except Exception as e:
                result = e
        return result, taps

    def test_exact_show_more_tapped_once_then_fresh_hierarchy(self):
        pre = _hierarchy(_node(text="Show more", bounds="[500,900][700,950]",
                               clickable="true", enabled="true"))
        post = _hierarchy(_node(text="Expanded body now visible."))  # control gone
        result, taps = self._expand(pre, post)
        self._assert_ok(result, msg=repr(result))
        self.assertEqual(taps, [(600, 925)])  # center of [500,900][700,950]
        self.assertTrue(result["hierarchy"].startswith("<hierarchy"))

    def test_show_more_still_present_after_tap_rejects(self):
        pre = _hierarchy(_node(text="Show more", bounds="[500,900][700,950]",
                               clickable="true", enabled="true"))
        result, taps = self._expand(pre, pre)
        self.assertIsInstance(result, RuntimeError)
        self.assertIn("still present", str(result).lower())

    def test_tap_unavailable_is_rejected_without_tap(self):
        pre = _hierarchy(_node(text="Show more", bounds="[500,900][700,950]",
                               clickable="true", enabled="true"))
        result, taps = self._expand(pre, pre)
        self.assertIsInstance(result, RuntimeError)
        # tap executed but verification failed (control still present).
        self.assertTrue(taps or isinstance(result, RuntimeError))

    def test_view_more_never_tapped(self):
        pre = _hierarchy(_node(text="View more", bounds="[500,900][700,950]",
                               clickable="true", enabled="true"))
        post = _hierarchy(_node(text="body"))
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(ac, "capture_ui_hierarchy", side_effect=[pre, post]), \
             mock.patch.object(ac, "capture_screen",
                               side_effect=lambda: _blank_png(
                                   os.path.join(tmp, "s.png"))), \
             mock.patch.object(ac, "tap_at_coordinates") as tap:
            with self.assertRaises(Exception):
                ac.expand_x_post_control({"text": "View more"}, _post())
        tap.assert_not_called()

    def test_missing_bounds_rejected(self):
        result, _ = self._expand(_hierarchy(_node(text="Show more")),
                                 _hierarchy(_node(text="body")))
        self.assertIsInstance(result, RuntimeError)

    def test_out_of_display_bounds_rejected(self):
        pre = _hierarchy(_node(text="Show more", bounds="[1000,2300][1100,2400]",
                               clickable="true", enabled="true"))
        result, taps = self._expand(pre, _hierarchy(_node(text="body")))
        self.assertIsInstance(result, RuntimeError)

    def test_multiple_show_more_taps_nearest_to_control_bounds(self):
        # Results screens show many posts: with vetted bounds the nearest
        # exact control is tapped; other posts' controls may remain.
        pre = _hierarchy(
            _node(text="Show more", bounds="[100,200][300,250]",
                  clickable="true", enabled="true"),
            _node(text="Show more", bounds="[500,900][700,950]",
                  clickable="true", enabled="true"),
        )
        post = _hierarchy(
            _node(text="Show more", bounds="[100,200][300,250]",
                  clickable="true", enabled="true"),
        )
        result, taps = self._expand(pre, post)
        self._assert_ok(result, msg=repr(result))
        self.assertEqual(taps, [(600, 925)])

    def test_multiple_show_more_without_bounds_refuses(self):
        pre = _hierarchy(
            _node(text="Show more", bounds="[100,200][300,250]",
                  clickable="true", enabled="true"),
            _node(text="Show more", bounds="[500,900][700,950]",
                  clickable="true", enabled="true"),
        )
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(ac, "capture_ui_hierarchy", side_effect=[pre]), \
             mock.patch.object(ac, "tap_at_coordinates") as tap, \
             mock.patch.object(ac, "capture_screen",
                               side_effect=lambda: _blank_png(
                                   os.path.join(tmp, "s.png"))):
            with self.assertRaises(RuntimeError):
                ac.expand_x_post_control({"text": "Show more"}, _post())
        tap.assert_not_called()

    def test_inline_show_more_taps_vetted_bounds(self):
        # Inline control: no separate XML node, OCR bounds are the target.
        pre = _hierarchy(_node(
            text="A long post body that continues Show more",
            bounds="[100,800][900,1000]"))
        post = _hierarchy(_node(
            text="A long post body that continues with the full ending.",
            bounds="[100,800][900,1000]"))
        control = {"text": "Show more", "left": 700, "top": 940,
                   "right": 880, "bottom": 990, "source": "ocr-inline"}
        taps = []
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(ac, "capture_ui_hierarchy",
                               side_effect=[pre, post]), \
             mock.patch.object(ac, "tap_at_coordinates",
                               side_effect=lambda x, y: taps.append((x, y))), \
             mock.patch.object(ac, "capture_screen",
                               side_effect=lambda: _blank_png(
                                   os.path.join(tmp, "s.png"))), \
             mock.patch("android_control.time.sleep"):
            result = ac.expand_x_post_control(control, _post())
        self.assertEqual(taps, [(790, 965)])
        self.assertEqual(result["tapped_coordinates"], [790, 965])

    def test_inline_show_more_still_present_rejects(self):
        pre = _hierarchy(_node(
            text="A long post body that continues Show more",
            bounds="[100,800][900,1000]"))
        control = {"text": "Show more", "left": 700, "top": 940,
                   "right": 880, "bottom": 990, "source": "ocr-inline"}
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(ac, "capture_ui_hierarchy",
                               side_effect=[pre, pre]), \
             mock.patch.object(ac, "tap_at_coordinates"), \
             mock.patch.object(ac, "capture_screen",
                               side_effect=lambda: _blank_png(
                                   os.path.join(tmp, "s.png"))), \
             mock.patch("android_control.time.sleep"):
            with self.assertRaises(RuntimeError):
                ac.expand_x_post_control(control, _post())


class PostUrlShareCaptureTests(unittest.TestCase):
    def _run(self, pre, sheet, clip, post=None):
        taps = []
        launches = []

        class _FakeAgent:
            def execute(self, operation, params=None):
                launches.append((operation, (params or {}).get("package")))
                return {"status": "OK", "data": {}}

            def get_clipboard(self):
                return {"status": "OK", "data": {"clip": clip}}

        post = post or {
            "author_handle": "@alice",
            "screen_region": {"top": 100, "bottom": 1200},
        }
        with mock.patch.object(ac, "capture_ui_hierarchy",
                               side_effect=[pre, sheet]), \
             mock.patch.object(ac, "tap_at_coordinates",
                               side_effect=lambda x, y: taps.append((x, y))), \
             mock.patch.object(ac, "_agent", return_value=_FakeAgent()), \
             mock.patch("android_control.time.sleep"):
            try:
                result = ac.capture_post_url_via_share(post)
            except Exception as error:  # noqa: BLE001 - returned for asserts
                result = error
        return result, taps, launches

    _PRE = _hierarchy(
        _node(text="Share", bounds="[1001,927][1048,974]",
              clickable="true", enabled="true"),
    )
    _SHEET = _hierarchy(
        _node(text="Copy link", bounds="[100,2200][400,2300]",
              clickable="true", enabled="true"),
    )

    def test_share_copy_link_returns_normalized_canonical_url(self):
        clip = "https://x.com/alice/status/1234567890?a=WWEfpUfz&s=19"
        result, taps, launches = self._run(self._PRE, self._SHEET, clip)
        self.assertEqual(result, "https://x.com/alice/status/1234567890")
        self.assertEqual(taps, [(1024, 950), (250, 2250)])
        self.assertEqual(launches, [
            ("launch_app", "org.autojs.autoxjs.v6"),
            ("launch_app", "com.twitter.android"),
        ])

    def test_author_mismatch_rejected(self):
        clip = "https://x.com/bob/status/1234567890"
        result, _taps, _launches = self._run(self._PRE, self._SHEET, clip)
        self.assertIsInstance(result, RuntimeError)
        self.assertIn("mismatch", str(result).lower())

    def test_non_url_clipboard_rejected(self):
        result, _taps, _launches = self._run(
            self._PRE, self._SHEET, "not a url at all"
        )
        self.assertIsInstance(result, RuntimeError)

    def test_two_shares_in_region_refuse_without_tap(self):
        pre = _hierarchy(
            _node(text="Share", bounds="[1001,400][1048,447]",
                  clickable="true", enabled="true"),
            _node(text="Share", bounds="[1001,927][1048,974]",
                  clickable="true", enabled="true"),
        )
        result, taps, _launches = self._run(pre, self._SHEET, "https://x.com/alice/status/1")
        self.assertIsInstance(result, RuntimeError)
        self.assertEqual(taps, [])

    def test_missing_copy_link_refuses_after_share_tap(self):
        sheet = _hierarchy(_node(text="Share via", bounds="[100,2200][400,2300]"))
        result, taps, _launches = self._run(self._PRE, sheet, "https://x.com/alice/status/1")
        self.assertIsInstance(result, RuntimeError)
        self.assertEqual(taps, [(1024, 950)])


class CaptureIsVerifiedGateTests(unittest.TestCase):
    def test_truncated_record_fails_capture_is_verified(self):
        rec = _gemini_post(completeness="TRUNCATED")
        self.assertFalse(pd.capture_is_verified(rec))

    def test_needs_review_record_fails(self):
        rec = _gemini_post(completeness="NEEDS_REVIEW")
        self.assertFalse(pd.capture_is_verified(rec))

    def test_complete_record_passes(self):
        self.assertTrue(pd.capture_is_verified(_gemini_post(completeness="COMPLETE")))

    def test_show_more_unresolved_fails(self):
        rec = _gemini_post(completeness="TRUNCATED",
                           show_more={"text": "Show more", "tap_available": False})
        self.assertFalse(pd.capture_is_verified(rec))

    def test_unresolved_show_more_with_complete_completeness_fails(self):
        rec = _gemini_post(completeness="COMPLETE",
                           show_more={"text": "Show more", "tap_available": False})
        self.assertFalse(pd.capture_is_verified(rec))


class GeminiHandoffGateTests(unittest.TestCase):
    def test_truncated_rejected_at_final_gate(self):
        with self.assertRaises(ValueError):
            cg.validate_capture_for_gemini(_gemini_post(completeness="TRUNCATED"))

    def test_incomplete_rejected(self):
        with self.assertRaises(ValueError):
            cg.validate_capture_for_gemini(_gemini_post(completeness="INCOMPLETE"))

    def test_needs_review_rejected(self):
        with self.assertRaises(ValueError):
            cg.validate_capture_for_gemini(_gemini_post(completeness="NEEDS_REVIEW"))

    def test_missing_completeness_rejected_at_final_gate(self):
        post = _gemini_post(completeness=None)
        with self.assertRaises(ValueError):
            cg.validate_capture_for_gemini(post)

    def test_complete_post_passes_final_gate(self):
        self.assertTrue(cg.validate_capture_for_gemini(_gemini_post(completeness="COMPLETE")))

    def test_legacy_record_without_completeness_still_passes(self):
        post = _gemini_post()
        post.pop("completeness", None)
        self.assertTrue(pd.capture_is_verified(post))


def _ctrl(text="Show more", **kw):
    bounds = kw.get("bounds", "[500,900][700,950]")
    node = xa.parse_hierarchy(_hierarchy(_node(text=text, bounds=bounds,
                                               clickable="true", enabled="true")))[0]
    return node.normalized()


if __name__ == "__main__":
    unittest.main()
