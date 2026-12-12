"""TDD: Stable Horde (AI Horde) v2 async provider (mocked endpoints)."""

import base64
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import image.image_generator as ig
from research.safe_fetch import SafeResponse


def _tiny_png_b64():
    buf = io.BytesIO()
    Image.new("RGB", (32, 24), "rebeccapurple").save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


class HordeSubmitTests(unittest.TestCase):
    def test_submit_async_anonymous_with_required_fields(self):
        post = mock.MagicMock()
        post.json.return_value = {"id": "abc-123", "kudos": 5.0}
        env = dict(os.environ)
        env.pop("STABLE_HORDE_API_KEY", None)
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("dotenv.dotenv_values", return_value={}):
            self._submit_and_assert(post, p=None)

    def _submit_and_assert(self, post, p):
        with mock.patch.object(ig.session, "post", return_value=post) as p:
            with mock.patch.object(ig, "_download_and_save", return_value=None) as dl:
                with mock.patch.object(ig.session, "get") as g:
                    g.return_value.json.return_value = {"done": True, "generations": [{"img": "https://x/i.png"}]}
                    dl.return_value = "/tmp/x.png"
                    out = ig.generate_image_horde("a cat", directory=None)
            self.assertEqual(out, "/tmp/x.png")
        args, kwargs = p.call_args
        self.assertTrue(args[0].endswith("/v2/generate/async"))
        # Anonymous fallback when no registered key is available.
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STABLE_HORDE_API_KEY", None)
            with mock.patch("dotenv.dotenv_values", return_value={}):
                self.assertEqual(kwargs["headers"]["apikey"], ig.HORDE_ANONYMOUS_KEY)
        self.assertEqual(kwargs["json"]["prompt"], "a cat")
        self.assertIn("models", kwargs["json"])
        self.assertIn("width", kwargs["json"])

    def test_missing_id_raises(self):
        post = mock.MagicMock()
        post.json.return_value = {"id": ""}
        with mock.patch.object(ig.session, "post", return_value=post):
            with self.assertRaises(RuntimeError):
                ig.generate_image_horde("a cat")

    def test_http_errors_raise(self):
        for status in (404, 429, 500):
            with self.subTest(status=status):
                post = mock.MagicMock()
                post.raise_for_status.side_effect = Exception(f"{status}")
                with mock.patch.object(ig.session, "post", return_value=post):
                    with self.assertRaises(Exception):
                        ig.generate_image_horde("a cat")

    def test_timeout_raises_without_success(self):
        post = mock.MagicMock()
        post.json.return_value = {"id": "t1"}
        check = mock.MagicMock()
        check.json.return_value = {"done": False, "faulted": False, "wait_time": 10}
        with mock.patch.object(ig, "HORDE_MAX_POLL_SECONDS", 0.2):
            with mock.patch.object(ig, "HORDE_POLL_INTERVAL", 0.01):
                with mock.patch.object(ig.session, "post", return_value=post):
                    with mock.patch.object(ig.session, "get", return_value=check):
                        with self.assertRaises(RuntimeError):
                            ig.generate_image_horde("a cat")

    def test_faulted_raises(self):
        post = mock.MagicMock()
        post.json.return_value = {"id": "f1"}
        check = mock.MagicMock()
        check.json.return_value = {"done": True, "faulted": True}
        with mock.patch.object(ig.session, "post", return_value=post):
            with mock.patch.object(ig.session, "get", return_value=check):
                with self.assertRaises(RuntimeError):
                    ig.generate_image_horde("a cat")


class HordeDownloadTests(unittest.TestCase):
    def test_download_and_save_validates_magic_and_saves(self):
        data = base64.b64decode(_tiny_png_b64())
        resp = SafeResponse(
            status_code=200,
            headers={"Content-Type": "image/png"},
            content=data,
            url="https://images.example/i.png",
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            with mock.patch.object(
                ig.safe_fetch, "safe_get", return_value=resp
            ) as get:
                path = ig._download_and_save(
                    "https://images.example/i.png", directory=temp_dir
                )
            self.assertTrue(path and Path(path).is_file())
            self.assertEqual(Path(path).read_bytes()[:4], b"\x89PNG")
            self.assertNotIn("session", get.call_args.kwargs)

    def test_download_rejects_invalid_bytes(self):
        resp = SafeResponse(
            status_code=200,
            headers={"Content-Type": "image/png"},
            content=b"not an image",
            url="https://images.example/i.png",
        )
        with mock.patch.object(ig.safe_fetch, "safe_get", return_value=resp):
            with self.assertRaises(ValueError):
                ig._download_and_save(
                    "https://images.example/i.png", directory=None
                )


if __name__ == "__main__":
    unittest.main()
