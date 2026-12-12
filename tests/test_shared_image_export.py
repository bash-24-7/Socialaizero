"""Tests for shared_image_export (temp dirs, no API)."""

import hashlib
import os
import tempfile
import unittest

from PIL import Image

import shared_image_export as sie


def _png(path, w=16, h=16):
    Image.new("RGB", (w, h), (1, 2, 3)).save(path, format="PNG")


class TestExport(unittest.TestCase):
    def test_successful_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src.png")
            _png(src)
            out = os.path.join(tmp, "shared")
            res = sie.export_shared_image(src, identity="cand1", out_root=out)
            self.assertTrue(res["ok"], res)
            self.assertTrue(os.path.isfile(res["shared_path"]))
            self.assertEqual(res["private_path"], src)
            self.assertGreater(res["width"], 0)
            # original unchanged
            self.assertTrue(os.path.isfile(src))

    def test_unique_filenames(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src.png")
            _png(src)
            out = os.path.join(tmp, "shared")
            a = sie.export_shared_image(src, identity="c1", out_root=out)
            b = sie.export_shared_image(src, identity="c1", out_root=out)
            self.assertNotEqual(a["shared_path"], b["shared_path"])

    def test_invalid_source_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "bad.png")
            open(src, "wb").write(b"not an image")
            out = os.path.join(tmp, "shared")
            res = sie.export_shared_image(src, out_root=out)
            self.assertFalse(res["ok"])
            self.assertIn("invalid", res["error"].lower())

    def test_missing_source_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = sie.export_shared_image(os.path.join(tmp, "nope.png"),
                                         out_root=os.path.join(tmp, "shared"))
            self.assertFalse(res["ok"])
            self.assertIn("missing", res["error"].lower())

    def test_exported_image_validates(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src.png")
            _png(src, 32, 24)
            out = os.path.join(tmp, "shared")
            res = sie.export_shared_image(src, out_root=out)
            self.assertTrue(res["ok"])
            self.assertEqual(res["width"], 32)
            self.assertEqual(res["height"], 24)
            # sha matches file
            self.assertEqual(res["sha256"], hashlib.sha256(open(res["shared_path"], "rb").read()).hexdigest())

    def test_write_failure_handled(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src.png")
            _png(src)
            # point out_root at a file (not dir) to force failure
            bad = os.path.join(tmp, "notadir")
            open(bad, "w").write("x")
            res = sie.export_shared_image(src, out_root=bad)
            self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()
