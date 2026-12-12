"""Tests for consolidated Gemini config, content formats and image wiring."""

import unittest
from pathlib import Path
from unittest import mock

from ai import gemini_client
from ai.content_generator import extract_image_prompt
from ai.content_writer import ask_gemini as writer_ask
from research.research_agent import ask_gemini as research_ask
import secrets_loader

PROJECT = Path(__file__).resolve().parent.parent


class SharedGeminiClientTests(unittest.TestCase):
    def test_single_client_is_reused(self):
        self.assertIs(writer_ask, gemini_client.ask_gemini)
        self.assertIs(research_ask, gemini_client.ask_gemini)

    def test_configuration_preserved(self):
        self.assertEqual(gemini_client.GEMINI_MODEL, "gemini-3.5-flash-lite")
        self.assertEqual(gemini_client.REQUEST_TIMEOUT, 90)
        self.assertEqual(gemini_client.MAX_RETRIES, 3)
        self.assertTrue(gemini_client.DEFAULT_SYSTEM_FILE.is_file())

    def test_system_file_resolution(self):
        instructions = gemini_client._resolve_instructions(None, None)
        self.assertIn("TREND ANGLE:", instructions)
        research_instructions = gemini_client._resolve_instructions(
            None, PROJECT / "research" / "research_system.txt"
        )
        self.assertIn("online research analyst", research_instructions)

    def test_gemini_api_key_uses_shared_secret_loader(self):
        with mock.patch.object(
            gemini_client, "get_secret", return_value="test-key"
        ) as get_secret:
            self.assertEqual(gemini_client.get_api_key(), "test-key")
        get_secret.assert_called_once_with("GEMINI_API_KEY")

    def test_secret_configuration_error_prevents_network_request(self):
        with mock.patch.object(
            gemini_client,
            "get_secret",
            side_effect=secrets_loader.SecretConfigurationError("invalid"),
        ), mock.patch.object(gemini_client.requests, "post") as post:
            with self.assertRaises(secrets_loader.SecretConfigurationError):
                gemini_client.ask_gemini("A prompt")
        post.assert_not_called()

    def test_missing_key_prevents_network_request(self):
        with mock.patch.object(
            gemini_client, "get_secret", return_value=None
        ), mock.patch.object(gemini_client.requests, "post") as post:
            with self.assertRaises(RuntimeError):
                gemini_client.ask_gemini("A prompt")
        post.assert_not_called()

    def test_request_payload_uses_selected_config(self):
        fake_response = mock.Mock()
        fake_response.status_code = 200
        fake_response.ok = True
        fake_response.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": "synthetic answer"}]}}]
        }

        with mock.patch.object(
            gemini_client, "get_api_key", return_value="test-key"
        ), mock.patch.object(
            gemini_client.requests, "post", return_value=fake_response
        ) as post:
            answer = gemini_client.ask_gemini(
                "A prompt",
                max_tokens=42,
                system_file=PROJECT / "research" / "research_system.txt",
                temperature=0.3,
            )

        self.assertEqual(answer, "synthetic answer")
        kwargs = post.call_args.kwargs
        self.assertEqual(
            kwargs["headers"]["x-goog-api-key"], "test-key"
        )
        self.assertEqual(
            kwargs["json"]["generationConfig"]["temperature"], 0.3
        )
        self.assertEqual(
            kwargs["json"]["generationConfig"]["maxOutputTokens"], 42
        )
        self.assertIn(
            "online research analyst",
            kwargs["json"]["systemInstruction"]["parts"][0]["text"],
        )
        self.assertEqual(kwargs["timeout"], 90)


class ImagePromptExtractionTests(unittest.TestCase):
    def test_extracts_section(self):
        content = (
            "FACEBOOK CAPTION:\nSome caption.\n\n"
            "IMAGE PROMPT:\nA flat lay of a desk with a laptop.\n\n"
            "CLAIMS OR NAMES TO VERIFY:\n- none\n"
        )
        self.assertEqual(
            extract_image_prompt(content),
            "A flat lay of a desk with a laptop.",
        )

    def test_missing_section(self):
        self.assertIsNone(extract_image_prompt("FACEBOOK CAPTION:\nHello."))


class ContentFormatTests(unittest.TestCase):
    def test_system_prompt_restores_six_section_contract(self):
        text = (PROJECT / "ai" / "system_prompt.txt").read_text(
            encoding="utf-8"
        )
        sections = (
            "TREND ANGLE:",
            "AUDIENCE INTEREST:",
            "HONEST HOOK:",
            "FACEBOOK CAPTION:",
            "5 HASHTAGS:",
            "IMAGE PROMPT:",
        )
        for section in sections:
            self.assertIn(section, text)
        positions = [text.index(section) for section in sections]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("exactly five", text.lower())
        self.assertNotIn("INSTAGRAM CAPTION:", text)
        self.assertNotIn("YOUTUBE TITLE:", text)


class NicheAlignmentTests(unittest.TestCase):
    def test_reddit_sources_match_confirmed_niche(self):
        from collectors.trend_collector import SUBREDDITS

        for expected in ("technology", "science", "artificial"):
            self.assertIn(expected, SUBREDDITS)
        for removed in ("bangladesh", "travel", "photography", "interestingasfuck"):
            self.assertNotIn(removed, SUBREDDITS)


if __name__ == "__main__":
    unittest.main()
