"""Error-path tests for image/image_generator.generate_image (mocked).

All HTTP is mocked at ``image_generator.session``; no network calls.
"""

import unittest
from unittest import mock

import image.image_generator as image_generator


def _event_response(event_id):
    response = mock.Mock(status_code=200, text="{}")
    response.json = mock.Mock(return_value={"event_id": event_id})
    response.raise_for_status = mock.Mock(return_value=None)
    return response


class GenerateImageErrorPathTests(unittest.TestCase):
    def test_missing_credentials_raises(self):
        # Cloudflare is the sole active provider: missing creds raise
        # CREDENTIALS_MISSING without any network call.
        with mock.patch.object(image_generator, "session") as session:
            with mock.patch.object(
                image_generator, "_cf_credentials", return_value=None
            ):
                with self.assertRaises(RuntimeError):
                    image_generator.generate_image("a prompt")
            session.post.assert_not_called()

    def test_stream_without_image_raises(self):
        stream = mock.Mock()
        stream.iter_lines.return_value = ["data: [DONE]"]
        context = mock.MagicMock()
        context.__enter__.return_value = stream
        context.__exit__.return_value = False
        with mock.patch.object(image_generator, "session") as session:
            session.post.return_value = _event_response("evt_1")
            session.get.return_value = context
            with self.assertRaises(RuntimeError):
                image_generator.generate_image("a prompt")

    def test_post_exception_surfaces(self):
        # With Cloudflare as sole provider a transport error surfaces
        # directly (no silent fallback and no false success).
        with mock.patch.object(image_generator, "session") as session:
            session.post.side_effect = ConnectionError("boom")
            with self.assertRaises((RuntimeError, ConnectionError)):
                image_generator.generate_image("a prompt")

    def test_stream_get_exception_surfaces(self):
        with mock.patch.object(image_generator, "session") as session:
            session.post.return_value = _event_response("evt_1")
            session.get.side_effect = TimeoutError("stream boom")
            with self.assertRaises(RuntimeError):
                image_generator.generate_image("a prompt")
