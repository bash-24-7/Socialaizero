"""Offline resilience and secret-redaction tests for the shared Kimi client."""
import json
import unittest
from unittest import mock

from video import kimi_client
from video.kimi_transport import KimiError


def response(status=200, payload=None, headers=None):
    result = mock.Mock(ok=status < 400, status_code=status, headers=headers or {})
    result.json.return_value = payload if payload is not None else {
        "choices": [{"message": {"content": '{"ok": true}'}}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18, "ignored": "x"},
    }
    return result


class KimiResilienceTests(unittest.TestCase):
    def test_usage_metadata_is_structured_and_redacted(self):
        events = []
        with mock.patch.object(kimi_client, "get_kimi_api_key", return_value="top-secret"), \
                mock.patch.object(kimi_client.requests, "post", return_value=response()):
            result = kimi_client.ask_kimi_detailed(
                "story", system_instruction="rules", json_mode=True,
                usage_logger=events.append,
            )
        self.assertEqual(result["usage"]["total_tokens"], 18)
        self.assertNotIn("ignored", result["usage"])
        self.assertEqual(events[0]["model"], "kimi-k3.1-pro")
        self.assertNotIn("top-secret", json.dumps(events))

    def test_exponential_backoff_uses_injected_jitter(self):
        limited = response(429, {}, {})
        with mock.patch.object(kimi_client, "get_kimi_api_key", return_value="secret"), \
                mock.patch.object(kimi_client.requests, "post", side_effect=[limited, response()]):
            sleeps = []
            kimi_client.ask_kimi(
                "story", system_instruction="rules", sleep_fn=sleeps.append,
                random_fn=lambda: 0.5,
            )
        self.assertEqual(sleeps, [1.5])

    def test_authentication_failure_is_not_retried(self):
        with mock.patch.object(kimi_client, "get_kimi_api_key", return_value="secret"), \
                mock.patch.object(kimi_client.requests, "post", return_value=response(401, {})) as post:
            with self.assertRaises(KimiError) as caught:
                kimi_client.ask_kimi("story", system_instruction="rules")
        self.assertEqual(caught.exception.code, "KIMI_AUTHENTICATION_FAILED")
        self.assertFalse(caught.exception.retryable)
        self.assertEqual(post.call_count, 1)

    def test_structured_json_and_validation(self):
        with mock.patch.object(kimi_client, "get_kimi_api_key", return_value="secret"), \
                mock.patch.object(kimi_client.requests, "post", return_value=response()):
            result = kimi_client.ask_kimi_json(
                "story", system_instruction="rules",
                validator=lambda value: self.assertTrue(value["ok"]),
            )
        self.assertEqual(result["json"], {"ok": True})

    def test_connection_validation_checks_configured_model(self):
        listing = response(payload={"data": [{"id": "configured-model"}]})
        with mock.patch.object(kimi_client, "get_kimi_api_key", return_value="secret"), \
                mock.patch.object(kimi_client.requests, "get", return_value=listing) as get:
            result = kimi_client.validate_connection(environ={"KIMI_MODEL": "configured-model"})
        self.assertTrue(result["ok"])
        self.assertEqual(get.call_args.args[0], "https://api.moonshot.ai/v1/models")

    def test_model_availability_fails_closed(self):
        listing = response(payload={"data": []})
        with mock.patch.object(kimi_client, "get_kimi_api_key", return_value="secret"), \
                mock.patch.object(kimi_client.requests, "get", return_value=listing):
            with self.assertRaises(KimiError) as caught:
                kimi_client.validate_connection()
        self.assertEqual(caught.exception.code, "KIMI_MODEL_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
