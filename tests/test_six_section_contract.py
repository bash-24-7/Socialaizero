"""Tests for the restored six-section content-generation contract."""

import unittest
from pathlib import Path

from ai import content_writer as cw


SIX_SECTION_CONTENT = """TREND ANGLE:
A verified experiment compares two approaches to a maze benchmark.

AUDIENCE INTEREST:
Developers and machine learning engineers.

HONEST HOOK:
What happens when a model writes the weights instead of the answer?

FACEBOOK CAPTION:
A recent experiment compared text answers with hand-written model weights.

The text approach solved only some test mazes.

The hand-written model solved the reported set.

The authors reported the result without independent replication.

Where would you draw the line between code and weights?

5 HASHTAGS:
#MachineLearning #ArtificialIntelligence #SoftwareEngineering #TechResearch #AIExperiment

IMAGE PROMPT:
A technical comparison diagram with no invented logos.
"""


class SixSectionContractTests(unittest.TestCase):
    def test_system_prompt_has_exactly_six_required_sections(self):
        text = Path(cw.SYSTEM_PROMPT).read_text(encoding="utf-8")
        for section in (
            "TREND ANGLE:", "AUDIENCE INTEREST:", "HONEST HOOK:",
            "FACEBOOK CAPTION:", "5 HASHTAGS:", "IMAGE PROMPT:",
        ):
            self.assertIn(section, text)
        self.assertIn("exactly five", text.lower())
        self.assertNotIn("No hashtags", text)

    def test_validator_accepts_six_section_content(self):
        result = cw.validate_generated_content(SIX_SECTION_CONTENT)
        self.assertTrue(result["ok"], result["reasons"])
        self.assertEqual(result["section_count"], 6)

    def test_validator_rejects_missing_hashtag_section(self):
        content = SIX_SECTION_CONTENT.replace(
            "5 HASHTAGS:\n#MachineLearning #ArtificialIntelligence "
            "#SoftwareEngineering #TechResearch #AIExperiment\n\n",
            "",
        )
        result = cw.validate_generated_content(content)
        self.assertFalse(result["ok"])
        self.assertIn("missing_section", result["reasons"])

    def test_validator_rejects_wrong_hashtag_count(self):
        content = SIX_SECTION_CONTENT.replace(
            "#MachineLearning #ArtificialIntelligence #SoftwareEngineering "
            "#TechResearch #AIExperiment",
            "#MachineLearning #ArtificialIntelligence",
        )
        result = cw.validate_generated_content(content)
        self.assertFalse(result["ok"])
        self.assertIn("hashtag_count", result["reasons"])

    def test_extracted_platform_caption_has_exactly_five_hashtags_once(self):
        sections = cw.extract_platform_sections(SIX_SECTION_CONTENT)
        self.assertEqual(len(sections["hashtags"]), 5)
        for platform in ("facebook", "instagram"):
            caption = sections[platform]
            self.assertTrue(caption.endswith(" ".join(sections["hashtags"])))
            self.assertEqual(caption.count("#MachineLearning"), 1)
        self.assertIsNone(sections["youtube"])

    def test_generate_content_prompt_requires_six_sections(self):
        source = Path(cw.__file__).read_text(encoding="utf-8")
        self.assertIn("six-section format", source)
        self.assertIn("exactly five relevant hashtags", source)


if __name__ == "__main__":
    unittest.main()
