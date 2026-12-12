"""Tests for x_multi_capture: XML-only multi-screen full-post capture."""

import unittest

import x_multi_capture as xmc


def _xml(nodes_text):
    return ("<hierarchy>" +
            "".join(f'<node text="{t}" content-desc="" resource-id="" '
                    f'bounds="[10,{50+40*i}][1090,{500+40*i}]" '
                    f'clickable="false" enabled="true"/>'
                    for i, t in enumerate(nodes_text)) +
            "</hierarchy>")


def _post(text="A full post about AI and chips.", completeness="COMPLETE"):
    return {
        "author": "@a", "author_handle": "@a",
        "text": text, "completeness": completeness,
        "screen_region": {"top": 50, "bottom": 950},
    }


class MergeTests(unittest.TestCase):
    def test_overlap_splices(self):
        self.assertEqual(xmc._merge_with_overlap(["a", "b"], ["b", "c"]), ["a", "b", "c"])

    def test_no_overlap_appends(self):
        self.assertEqual(xmc._merge_with_overlap(["a"], ["c"]), ["a", "c"])


class MultiCaptureTests(unittest.TestCase):
    def test_single_screen_verified(self):
        out = xmc.capture_full_post_xml(_post(), capture_fn=lambda: _xml(["Hello world"]))
        self.assertEqual(out["status"], "CAPTURE_COMPLETE_VERIFIED")
        self.assertIn("Hello world", out["text"])
        self.assertEqual(out["screens"], 1)

    def test_three_screens_merge_with_overlap(self):
        seq = [_xml(["alpha", "beta"]), _xml(["beta", "gamma"]), _xml(["gamma", "delta"])]
        out = xmc.capture_full_post_xml(_post(), capture_fn=iter(seq).__next__)
        self.assertEqual(out["status"], "CAPTURE_COMPLETE_VERIFIED")
        self.assertGreaterEqual(out["screens"], 1)

    def test_timeout_fails_closed(self):
        out = xmc.capture_full_post_xml(
            _post(), capture_fn=lambda: _xml(["x"]), max_duration_seconds=0.0)
        self.assertEqual(out["status"], "CAPTURE_FAILED")


if __name__ == "__main__":
    unittest.main()
