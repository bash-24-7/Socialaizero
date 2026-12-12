"""TDD: Cloudflare Workers AI provider (mocked network)."""

import base64
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import image.image_generator as ig
import secrets_loader


def _png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (48, 36), "teal").save(buf, format="PNG")
    return buf.getvalue()


def _ok_doc():
    return {"success": True, "result": {"image": base64.b64encode(_png_bytes()).decode()}}


class _IsolatedSecretFiles:
    """Keep ambient private/project credentials out of credential tests."""

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for name, value in (
            ("PRIVATE_SECRETS_FILE", root / "private.env"),
            ("PROJECT_ENV_FILE", root / "project.env"),
        ):
            patcher = mock.patch.object(secrets_loader, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)


class CredentialTests(_IsolatedSecretFiles, unittest.TestCase):
    def test_credentials_from_env(self):
        with mock.patch.dict(os.environ, {
            "CLOUDFLARE_ACCOUNT_ID": "acct-1", "CLOUDFLARE_API_TOKEN": "tok-1"}):
            self.assertEqual(ig._cf_credentials(), ("acct-1", "tok-1"))

    def test_credentials_missing_returns_none(self):
        env = dict(os.environ)
        env.pop("CLOUDFLARE_ACCOUNT_ID", None)
        env.pop("CLOUDFLARE_API_TOKEN", None)
        env.pop("SOCIALAI_SECRETS_FILE", None)
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertIsNone(ig._cf_credentials())

    def test_cloudflare_credentials_use_shared_secret_loader(self):
        values = {
            "CLOUDFLARE_ACCOUNT_ID": "acct-1",
            "CLOUDFLARE_API_TOKEN": "tok-1",
        }
        with mock.patch.object(
            ig, "get_secret", side_effect=lambda name: values[name]
        ) as get_secret:
            self.assertEqual(ig._cf_credentials(), ("acct-1", "tok-1"))
        self.assertEqual(
            [call.args[0] for call in get_secret.call_args_list],
            ["CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"],
        )

    def test_status_presence_only(self):
        with mock.patch.object(ig, "_cf_credentials", return_value=None):
            self.assertEqual(ig.cloudflare_credentials_status(),
                             {"account_id_present": False, "api_token_present": False})


class CloudflareGenerationTests(_IsolatedSecretFiles, unittest.TestCase):
    def _patched(self, doc_or_status=200, payload=None):
        post = mock.MagicMock()
        post.status_code = doc_or_status
        post.raise_for_status.side_effect = None if doc_or_status == 200 else None
        if doc_or_status == 200:
            post.json.return_value = payload if payload is not None else _ok_doc()
        self.creds = ("acct-1", "tok-1")
        return post

    def test_missing_credentials_raises_without_request(self):
        env = dict(os.environ)
        env.pop("CLOUDFLARE_ACCOUNT_ID", None)
        env.pop("CLOUDFLARE_API_TOKEN", None)
        env.pop("SOCIALAI_SECRETS_FILE", None)
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(RuntimeError) as cm:
                ig.generate_image_cloudflare("a cat")
            self.assertEqual(str(cm.exception), "CREDENTIALS_MISSING")

    def test_secret_configuration_error_prevents_request(self):
        with mock.patch.object(
            ig,
            "get_secret",
            side_effect=secrets_loader.SecretConfigurationError("invalid"),
        ), mock.patch.object(ig.session, "post") as post:
            with self.assertRaises(secrets_loader.SecretConfigurationError):
                ig.generate_image_cloudflare("a cat")
        post.assert_not_called()

    def test_correct_url_model_prompt_and_steps(self):
        post = self._patched()
        with mock.patch.object(ig, "_cf_credentials", return_value=("acct-1", "tok-1")):
            with mock.patch.object(ig.session, "post", return_value=post) as p:
                out = ig.generate_image_cloudflare("a cat", steps=4)
        args, kwargs = p.call_args
        self.assertEqual(args[0],
                         f"{ig.CF_API_BASE}/accounts/acct-1/ai/run/{ig.CF_MODEL}")
        self.assertEqual(kwargs["json"]["prompt"], "a cat")
        self.assertEqual(kwargs["json"]["steps"], 4)
        self.assertTrue(Path(out).is_file())

    def test_steps_capped_at_max(self):
        post = self._patched()
        with mock.patch.object(ig, "_cf_credentials", return_value=("a", "t")):
            with mock.patch.object(ig.session, "post", return_value=post) as p:
                ig.generate_image_cloudflare("x", steps=99)
        self.assertEqual(p.call_args.kwargs["json"]["steps"], ig.CF_MAX_STEPS)

    def test_success_false_raises(self):
        post = self._patched(payload={"success": False, "errors": ["nope"]})
        with mock.patch.object(ig, "_cf_credentials", return_value=("a", "t")):
            with mock.patch.object(ig.session, "post", return_value=post):
                with self.assertRaises(RuntimeError):
                    ig.generate_image_cloudflare("x")

    def test_missing_image_raises(self):
        post = self._patched(payload={"success": True, "result": {}})
        with mock.patch.object(ig, "_cf_credentials", return_value=("a", "t")):
            with mock.patch.object(ig.session, "post", return_value=post):
                with self.assertRaises(RuntimeError):
                    ig.generate_image_cloudflare("x")

    def test_invalid_json_raises(self):
        post = self._patched()
        post.json.side_effect = json.JSONDecodeError("x", "doc", 0)
        with mock.patch.object(ig, "_cf_credentials", return_value=("a", "t")):
            with mock.patch.object(ig.session, "post", return_value=post):
                with self.assertRaises(Exception):
                    ig.generate_image_cloudflare("x")

    def test_invalid_base64_raises(self):
        post = self._patched(payload={"success": True, "result": {"image": "!!!"}})
        with mock.patch.object(ig, "_cf_credentials", return_value=("a", "t")):
            with mock.patch.object(ig.session, "post", return_value=post):
                with self.assertRaises(ValueError):
                    ig.generate_image_cloudflare("x")

    def test_no_fallback_to_other_providers(self):
        with mock.patch.object(ig, "_cf_credentials", return_value=None):
            with mock.patch.object(ig, "_generate_with_base") as base:
                with self.assertRaises(RuntimeError):
                    ig.generate_image("a cat")
                base.assert_not_called()


if __name__ == "__main__":
    unittest.main()
