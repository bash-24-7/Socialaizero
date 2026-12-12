"""Tests for ai/gemini_multimodal (mocked transport — no API calls)."""

import base64
import os
import tempfile
import unittest
from unittest import mock

from ai import gemini_multimodal as gm


def _png(path, w=10, h=10):
    from PIL import Image
    Image.new("RGB", (w, h), (1, 2, 3)).save(path, format="PNG")


class TestValidateImages(unittest.TestCase):
    def test_valid_png_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.png")
            _png(path)
            out = gm.validate_images([{"path": path, "mime_type": "image/png"}])
            self.assertEqual(len(out), 1)
            self.assertEqual(out[0]["mime_type"], "image/png")
            self.assertTrue(out[0]["bytes"])

    def test_missing_file_raises(self):
        with self.assertRaises(gm.MultimodalError):
            gm.validate_images([{"path": "/nonexistent/x.png",
                                 "mime_type": "image/png"}])

    def test_unsupported_mime_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.png")
            _png(path)
            with self.assertRaises(gm.MultimodalError) as cm:
                gm.validate_images([{"path": path, "mime_type": "image/webp"}])
            self.assertIn("unsupported MIME", str(cm.exception))

    def test_too_many_images_raises(self):
        with self.assertRaises(gm.MultimodalError):
            gm.validate_images([{"path": "/x.png", "mime_type": "image/png"}] * 9)

    def test_empty_bytes_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.png")
            open(path, "wb").close()
            with self.assertRaises(gm.MultimodalError):
                gm.validate_images([{"path": path, "mime_type": "image/png"}])


class TestBuildPayload(unittest.TestCase):
    def test_text_only_payload_has_no_images(self):
        payload = gm.build_multimodal_payload("hello")
        self.assertEqual(payload["contents"][0]["parts"], [{"text": "hello"}])

    def test_payload_with_images_has_inline_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.png")
            _png(path)
            payload = gm.build_multimodal_payload(
                "look", images=[{"path": path, "mime_type": "image/png"}])
            parts = payload["contents"][0]["parts"]
            self.assertEqual(len(parts), 2)
            self.assertEqual(parts[0], {"text": "look"})
            inline = parts[1]["inline_data"]
            self.assertEqual(inline["mime_type"], "image/png")
            raw = base64.b64decode(inline["data"])
            self.assertGreater(len(raw), 0)


class TestAskGeminiMultimodal(unittest.TestCase):
    def test_success_returns_text(self):
        with mock.patch.object(gm.gemini_client, "ask_gemini_with_payload",
                               return_value="ANSWER") as transport:
            result = gm.ask_gemini_multimodal("q")
            self.assertEqual(result, "ANSWER")
            self.assertEqual(transport.call_count, 1)

    def test_propagates_errors(self):
        with mock.patch.object(gm.gemini_client, "ask_gemini_with_payload",
                               side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                gm.ask_gemini_multimodal("q")

    def test_invalid_image_blocks_request(self):
        with mock.patch.object(gm.gemini_client, "ask_gemini_with_payload") as t:
            with self.assertRaises(gm.MultimodalError):
                gm.ask_gemini_multimodal("q", images=[{"path": "/nope.png",
                                                       "mime_type": "image/png"}])
            self.assertEqual(t.call_count, 0)


class TestAnalyzePostImages(unittest.TestCase):
    def test_success_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.png")
            _png(path)
            with mock.patch.object(gm, "ask_gemini_multimodal",
                                   return_value="visible: a cat") as m:
                out = gm.analyze_post_images({"candidate_id": "c1"},
                                             images=[{"path": path,
                                                      "mime_type": "image/png"}])
            self.assertEqual(out["status"], "ANALYZED")
            self.assertEqual(out["images"], 1)
            self.assertEqual(out["errors"], [])
            self.assertIn("cat", out["visual_summary"])

    def test_failure_status_does_not_raise(self):
        with mock.patch.object(gm, "ask_gemini_multimodal",
                               side_effect=RuntimeError("no key")):
            out = gm.analyze_post_images({"candidate_id": "c1"}, images=[])
            self.assertEqual(out["status"], "FAILED")
            self.assertTrue(out["errors"])


if __name__ == "__main__":
    unittest.main()
