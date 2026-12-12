"""Offline tests for the Kimi provider boundary; no real API calls."""
import unittest
from unittest import mock
import os
import subprocess
import sys
from pathlib import Path

import requests

from video import kimi_client


class KimiClientTests(unittest.TestCase):
    def test_writer_can_import_kimi_client_first_without_cycle(self):
        env = dict(os.environ)
        env["PUBLISHING_ENABLED"] = "0"
        env["PUBLISHING_DRY_RUN"] = "1"
        completed = subprocess.run(
            [sys.executable, "-c", "import ai.content_writer"],
            cwd=Path(__file__).parents[1], env=env,
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_openai_payload_and_json_mode(self):
        response = mock.Mock(ok=True, status_code=200)
        response.json.return_value = {"choices": [{"message": {"content": "{\"ok\": true}"}}]}
        with mock.patch.object(kimi_client, "get_kimi_api_key", return_value="secret"), \
                mock.patch.object(kimi_client.requests, "post", return_value=response) as post:
            result = kimi_client.ask_kimi(
                "story", system_instruction="rules", json_mode=True,
                environ={"KIMI_BASE_URL": "https://api.moonshot.ai/v1", "KIMI_MODEL": "kimi-k3.1-pro"},
            )
        self.assertEqual(result, '{"ok": true}')
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://api.moonshot.ai/v1/chat/completions")
        self.assertEqual(kwargs["json"]["model"], "kimi-k3.1-pro")
        self.assertEqual(kwargs["json"]["response_format"], {"type": "json_object"})
        self.assertEqual(kwargs["json"]["messages"][0]["content"], "rules")
        self.assertEqual(kwargs["json"]["messages"][1]["content"], "story")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer secret")

    def test_retry_after_and_transport_retry(self):
        limited = mock.Mock(ok=False, status_code=429, headers={"Retry-After": "1"})
        response = mock.Mock(ok=True, status_code=200, headers={})
        response.json.return_value = {"choices": [{"message": {"content": "done"}}]}
        with mock.patch.object(kimi_client, "get_kimi_api_key", return_value="secret"), \
                mock.patch.object(kimi_client.requests, "post", side_effect=[limited, response]) as post:
            sleeps = []
            result = kimi_client.ask_kimi("story", system_instruction="rules", sleep_fn=sleeps.append)
        self.assertEqual(result, "done")
        self.assertEqual(post.call_count, 2)
        self.assertEqual(sleeps, [1])

    def test_503_holds_ten_seconds_and_retries_same_request(self):
        overloaded = mock.Mock(ok=False, status_code=503, headers={})
        response = mock.Mock(ok=True, status_code=200, headers={})
        response.json.return_value = {"choices": [{"message": {"content": "done"}}]}
        with mock.patch.object(kimi_client, "get_kimi_api_key", return_value="secret"), \
                mock.patch.object(kimi_client.requests, "post", side_effect=[overloaded, response]) as post:
            sleeps = []
            result = kimi_client.ask_kimi(
                "story", system_instruction="rules", sleep_fn=sleeps.append,
                environ={"KIMI_BASE_URL": "https://integrate.api.nvidia.com/v1",
                         "KIMI_MODEL": "moonshotai/kimi-k3.1-pro"},
            )
        self.assertEqual(result, "done")
        self.assertEqual(post.call_count, 2)
        self.assertEqual(sleeps, [10.0])
        payloads = [call.kwargs["json"] for call in post.call_args_list]
        self.assertEqual(payloads[0], payloads[1])

    def test_422_shows_upstream_message_and_stops(self):
        from video.kimi_transport import KimiError

        upstream = mock.Mock(ok=False, status_code=422, headers={})
        upstream.json.return_value = {
            "message": "upstream validation failed: bad schema near messages[0]"
        }
        with mock.patch.object(kimi_client, "get_kimi_api_key", return_value="secret"), \
                mock.patch.object(kimi_client.requests, "post", return_value=upstream) as post:
            with self.assertRaises(KimiError) as caught:
                kimi_client.ask_kimi(
                    "story", system_instruction="rules", sleep_fn=lambda _: None,
                    environ={"KIMI_BASE_URL": "https://integrate.api.nvidia.com/v1",
                             "KIMI_MODEL": "moonshotai/kimi-k3.1-pro"},
                )
        self.assertEqual(caught.exception.code, "KIMI_UPSTREAM_ERROR_422")
        self.assertFalse(caught.exception.retryable)
        self.assertIn("bad schema", str(caught.exception))
        self.assertEqual(post.call_count, 1)

    def test_transport_error_is_bounded_and_typed(self):
        with mock.patch.object(kimi_client, "get_kimi_api_key", return_value="secret"), \
                mock.patch.object(kimi_client.requests, "post", side_effect=requests.Timeout("timeout")):
            with self.assertRaisesRegex(RuntimeError, "Kimi network request failed"):
                kimi_client.ask_kimi("story", system_instruction="rules", sleep_fn=lambda _: None)

    def test_empty_response_fails_closed(self):
        response = mock.Mock(ok=True, status_code=200)
        response.json.return_value = {"choices": []}
        with mock.patch.object(kimi_client, "get_kimi_api_key", return_value="secret"), \
                mock.patch.object(kimi_client.requests, "post", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "no choices"):
                kimi_client.ask_kimi("story", system_instruction="rules")

    def test_missing_credentials_stop_before_network(self):
        with mock.patch.object(kimi_client, "get_kimi_api_key", side_effect=RuntimeError("missing")), \
                mock.patch.object(kimi_client.requests, "post") as post:
            with self.assertRaisesRegex(RuntimeError, "missing"):
                kimi_client.ask_kimi("story", system_instruction="rules")
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
