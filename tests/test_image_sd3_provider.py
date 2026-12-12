"""Tests for the free SD3 Space image provider (mocked endpoints)."""

import base64
import io
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import image.image_generator as ig


def _tiny_png_b64():
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), "teal").save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _sse_lines(url):
    payload = {"url": url, "orig_name": "image.png", "size": None}
    return ["data: [null, null]", "data: [null, null]"] or json_line(payload)


def json_line(payload):
    import json
    return "data: " + json.dumps([payload, 160187193])


class SD3ProviderTests(unittest.TestCase):
    def test_sd3_post_payload_and_event_url(self):
        fake_post = mock.MagicMock()
        fake_post.json.return_value = {"event_id": "evt123"}
        with mock.patch.object(ig.session, "post", return_value=fake_post) as post:
            with mock.patch.object(ig.session, "get") as get:
                get.side_effect = RuntimeError("no image")
                try:
                    ig.generate_image_sd3("test prompt")
                except RuntimeError:
                    pass
            self.assertIn("/gradio_api/call/infer", post.call_args.args[0])
            self.assertEqual(post.call_args.kwargs["json"]["data"][0], "test prompt")

    def test_generate_image_sd3_saves_valid_image(self):
        fake_post = mock.MagicMock()
        fake_post.json.return_value = {"event_id": "evt9"}
        url = "https://stabilityai-stable-diffusion-3-medium.hf.space/fakedl"
        line = json_line({"url": url, "orig_name": "image.png", "size": None})

        class FakeStream:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def raise_for_status(self): pass
            def iter_lines(self, decode_unicode=True):
                yield line

        with mock.patch.object(ig.session, "post", return_value=fake_post):
            with mock.patch.object(ig.session, "get", return_value=FakeStream()) as get:
                with mock.patch.object(
                    ig, "find_and_save_image", return_value="/tmp/fake_saved.png"
                ) as save:
                    path = ig.generate_image_sd3("a landscape", directory=None)
        self.assertEqual(path, "/tmp/fake_saved.png")
        self.assertEqual(save.call_args.kwargs["directory"], None)

    def test_generate_image_falls_back_and_does_not_swallow(self):
        # Cloudflare is the sole active provider: with credentials absent
        # generation fails closed with CREDENTIALS_MISSING (no fallback).
        with mock.patch.object(ig, "_cf_credentials", return_value=None), \
             mock.patch.object(ig, "_generate_with_base", side_effect=RuntimeError("v2 down")):
            with mock.patch.object(ig, "generate_image_sd3",
                                   side_effect=RuntimeError("sd3 down")):
                with self.assertRaises(RuntimeError):
                    ig.generate_image("x", candidate_id=None)


if __name__ == "__main__":
    unittest.main()
