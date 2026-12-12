"""TDD: STABLE_HORDE_API_KEY resolution + Client-Agent header + status."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import image.image_generator as ig
import secrets_loader


class HordeKeyEnvTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.project_env = root / "project.env"
        for name, value in (
            ("PRIVATE_SECRETS_FILE", root / "private.env"),
            ("PROJECT_ENV_FILE", self.project_env),
        ):
            patcher = mock.patch.object(secrets_loader, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_registered_key_preferred_over_fallback(self):
        with mock.patch.dict(os.environ, {"STABLE_HORDE_API_KEY": "s3cr3t-reg"}):
            self.assertEqual(ig._horde_key(), "s3cr3t-reg")

    def test_env_file_value_used_when_no_env(self):
        env = dict(os.environ)
        env.pop("STABLE_HORDE_API_KEY", None)
        env.pop("SOCIALAI_SECRETS_FILE", None)
        self.project_env.write_text(
            "STABLE_HORDE_API_KEY=envfile-key\n", encoding="utf-8"
        )
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(ig._horde_key(), "envfile-key")

    def test_anonymous_fallback_when_absent(self):
        env = dict(os.environ)
        env.pop("STABLE_HORDE_API_KEY", None)
        env.pop("SOCIALAI_SECRETS_FILE", None)
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(ig._horde_key(), "0000000000")

    def test_status_reports_presence_only(self):
        status = ig.horde_api_key_status()
        self.assertIsInstance(status["registered_key_present"], bool)
        self.assertIsInstance(status["fallback_in_use"], bool)
        # No value is ever returned by the status helper.
        self.assertNotIn("key_value", status)
        self.assertNotIn("apikey", status)

    def test_client_agent_header_sent(self):
        post = mock.MagicMock()
        post.json.return_value = {"id": "x1"}
        with mock.patch.object(ig.session, "post", return_value=post) as p:
            with mock.patch.object(ig, "_download_and_save", return_value="/tmp/x.png"):
                with mock.patch.object(ig.session, "get") as g:
                    g.return_value.json.return_value = {
                        "done": True, "generations": [{"img": "u"}]
                    }
                    ig.generate_image_horde("a cat")
        headers = p.call_args.kwargs["headers"]
        self.assertIn("SocialAI-Zero", headers["Client-Agent"])


if __name__ == "__main__":
    unittest.main()
