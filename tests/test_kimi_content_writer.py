"""Verify the canonical creative writer uses Gemini by default, Kimi on opt-in."""
import os
import unittest
from unittest import mock

from ai import content_writer


class ContentWriterProviderTests(unittest.TestCase):
    def test_generate_content_uses_gemini_by_default(self):
        expected = "TREND ANGLE:\nA measured update\n"
        with mock.patch.dict(os.environ, {}, clear=False), \
                mock.patch.object(content_writer, "ask_gemini", return_value=expected) as gemini, \
                mock.patch.object(content_writer, "ask_kimi", side_effect=AssertionError("kimi called by default")):
            os.environ.pop("SOCIALAI_CONTENT_PROVIDER", None)
            result = content_writer.generate_content("A verified technology update", "evidence")
        self.assertEqual(result, expected)
        kwargs = gemini.call_args.kwargs
        self.assertEqual(kwargs["max_tokens"], 1200)
        self.assertTrue(kwargs["system_file"].endswith("ai/system_prompt.txt"))

    def test_generate_content_uses_kimi_when_opted_in(self):
        expected = "TREND ANGLE:\nA measured update\n"
        with mock.patch.dict(os.environ, {"SOCIALAI_CONTENT_PROVIDER": "kimi"}), \
                mock.patch.object(content_writer, "ask_kimi", return_value=expected) as kimi, \
                mock.patch.object(content_writer, "ask_gemini", side_effect=AssertionError("gemini called under kimi opt-in")):
            result = content_writer.generate_content("A verified technology update", "evidence")
        self.assertEqual(result, expected)
        kwargs = kimi.call_args.kwargs
        self.assertEqual(kwargs["max_tokens"], 1200)
        self.assertTrue(kwargs["system_file"].endswith("ai/system_prompt.txt"))


if __name__ == "__main__":
    unittest.main()
