"""Tests for media_indexer (mocked, no device)."""

import os
import tempfile
import unittest
from unittest import mock

from PIL import Image

import media_indexer as mi


def _png(path, w=16, h=16):
    Image.new("RGB", (w, h), (1, 2, 3)).save(path, format="PNG")


class TestIndexAndVerify(unittest.TestCase):
    def test_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "Pictures", "SocialAI-Zero")
            os.makedirs(root, exist_ok=True)
            src = os.path.join(root, "img.png")
            _png(src, 32, 24)
            sha = __import__("hashlib").sha256(open(src, "rb").read()).hexdigest()
            with mock.patch.object(mi, "_resolve_shared_root", return_value=__import__("pathlib").Path(root)), \
                 mock.patch.object(mi, "_scan_file", return_value=(True, "ok")), \
                 mock.patch.object(mi, "_query_mediastore", return_value=([{"_display_name": "img.png", "_data": src, "_size": "100", "width": "32", "height": "24", "mime_type": "image/png", "display_name": "img.png", "data": src}], None)):
                status, info = mi.index_and_verify(src, timeout_seconds=2)
            self.assertEqual(status, mi.STATUS_INDEXED)
            self.assertEqual(info["filename"], "img.png")

    def test_missing_file(self):
        status, info = mi.index_and_verify("/nope/x.png")
        self.assertEqual(status, mi.STATUS_FAILED)
        self.assertIn("missing", info["error"].lower())

    def test_invalid_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "bad.png")
            open(src, "wb").write(b"not image")
            root = os.path.join(tmp, "Pictures", "SocialAI-Zero")
            os.makedirs(root, exist_ok=True)
            # put src inside root
            src2 = os.path.join(root, "bad.png")
            open(src2, "wb").write(b"not image")
            with mock.patch.object(mi, "_resolve_shared_root", return_value=__import__("pathlib").Path(root)):
                status, info = mi.index_and_verify(src2)
            self.assertEqual(status, mi.STATUS_FAILED)

    def test_scan_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "Pictures", "SocialAI-Zero")
            os.makedirs(root, exist_ok=True)
            src = os.path.join(root, "img.png")
            _png(src)
            with mock.patch.object(mi, "_resolve_shared_root", return_value=__import__("pathlib").Path(root)), \
                 mock.patch.object(mi, "_scan_file", return_value=(False, "scan err")):
                status, info = mi.index_and_verify(src)
            self.assertEqual(status, mi.STATUS_FAILED)

    def test_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "Pictures", "SocialAI-Zero")
            os.makedirs(root, exist_ok=True)
            src = os.path.join(root, "img.png")
            _png(src)
            with mock.patch.object(mi, "_resolve_shared_root", return_value=__import__("pathlib").Path(root)), \
                 mock.patch.object(mi, "_scan_file", return_value=(True, "ok")), \
                 mock.patch.object(mi, "_query_mediastore", return_value=([], None)), \
                 mock.patch.object(mi, "time") as mt:
                # make time.monotonic advance past deadline immediately
                mt.monotonic.side_effect = [0.0, 100.0, 100.0]
                mt.sleep = lambda x: None
                status, info = mi.index_and_verify(src, timeout_seconds=1)
            self.assertEqual(status, mi.STATUS_TIMEOUT)

    def test_wrong_filename_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "Pictures", "SocialAI-Zero")
            os.makedirs(root, exist_ok=True)
            src = os.path.join(root, "img.png")
            _png(src)
            with mock.patch.object(mi, "_resolve_shared_root", return_value=__import__("pathlib").Path(root)), \
                 mock.patch.object(mi, "_scan_file", return_value=(True, "ok")), \
                 mock.patch.object(mi, "_query_mediastore", return_value=([{"_display_name": "other.png", "_data": src, "display_name": "other.png", "data": src}], None)):
                status, info = mi.index_and_verify(src)
            self.assertEqual(status, mi.STATUS_IDENTITY_MISMATCH)

    def test_ambiguous_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "Pictures", "SocialAI-Zero")
            os.makedirs(root, exist_ok=True)
            src = os.path.join(root, "img.png")
            _png(src)
            with mock.patch.object(mi, "_resolve_shared_root", return_value=__import__("pathlib").Path(root)), \
                 mock.patch.object(mi, "_scan_file", return_value=(True, "ok")), \
                 mock.patch.object(mi, "_query_mediastore", return_value=([{"_display_name": "img.png", "display_name": "img.png"}, {"_display_name": "img.png", "display_name": "img.png"}], None)):
                status, info = mi.index_and_verify(src)
            self.assertEqual(status, mi.STATUS_FAILED)

    def test_path_outside_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "Pictures", "SocialAI-Zero")
            os.makedirs(root, exist_ok=True)
            other = os.path.join(tmp, "other.png")
            _png(other)
            with mock.patch.object(mi, "_resolve_shared_root", return_value=__import__("pathlib").Path(root)):
                status, info = mi.index_and_verify(other)
            self.assertEqual(status, mi.STATUS_FAILED)


if __name__ == "__main__":
    unittest.main()
