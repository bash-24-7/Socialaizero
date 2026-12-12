"""Tests for content_strategy module (deterministic, no external API)."""

import unittest

import content_strategy as cs


def _ev(title="", text="", facts=None, sources=None, verified=True):
    return {
        "title": title, "text": text, "facts": facts or [],
        "sources": sources or [], "verified": verified,
    }


class TestClassification(unittest.TestCase):
    def test_ai_breakthrough(self):
        s = cs.classify_story(_ev("New AI model released", "OpenAI released a new foundation model.", ["new AI model released"]))
        self.assertEqual(s["primary_type"], "AI_BREAKTHROUGH")
        self.assertTrue(cs.is_eligible_for_generation(s))

    def test_cybersecurity(self):
        s = cs.classify_story(_ev("Data breach", "A vulnerability exposed user passwords.", ["CVE-2024-1234", "1M records"]))
        self.assertEqual(s["primary_type"], "CYBERSECURITY_OR_PRIVACY")

    def test_chip_hardware(self):
        s = cs.classify_story(_ev("Nvidia GPU", "New chip with 2x performance.", ["GPU", "TSMC"]))
        self.assertEqual(s["primary_type"], "CHIP_OR_HARDWARE_DEVELOPMENT")

    def test_research(self):
        s = cs.classify_story(_ev("Study", "Peer-reviewed paper shows surprising result.", ["study", "findings"]))
        self.assertEqual(s["primary_type"], "RESEARCH_OR_SCIENTIFIC_DISCOVERY")

    def test_statistics(self):
        s = cs.classify_story(_ev("Report", "Market survey shows 42% growth.", ["42%", "survey"]))
        self.assertEqual(s["primary_type"], "STATISTICS_OR_INDUSTRY_REPORT")

    def test_software_update(self):
        s = cs.classify_story(_ev("iOS update", "Apple released iOS 18 with new features.", ["iOS 18", "version"]))
        self.assertEqual(s["primary_type"], "SOFTWARE_OR_PLATFORM_UPDATE")

    def test_robotics(self):
        s = cs.classify_story(_ev("Robot", "Warehouse robot handles packages autonomously.", ["robot", "automation"]))
        self.assertEqual(s["primary_type"], "ROBOTICS_OR_AUTOMATION")

    def test_product_launch(self):
        s = cs.classify_story(_ev("Launch", "Company unveils new product.", ["launches", "product"]))
        self.assertEqual(s["primary_type"], "PRODUCT_LAUNCH_OR_FEATURE")

    def test_company_industry(self):
        s = cs.classify_story(_ev("Merger", "Company acquires startup.", ["acquisition", "merger"]))
        self.assertEqual(s["primary_type"], "COMPANY_OR_INDUSTRY_DEVELOPMENT")

    def test_uncertain_low_confidence(self):
        s = cs.classify_story(_ev("vague", "some text", verified=False))
        self.assertIn(s["primary_type"], ("NEEDS_REVIEW", "OTHER_TECHNOLOGY_NEWS"))

    def test_insufficient_evidence(self):
        s = cs.classify_story({})
        self.assertEqual(s["primary_type"], "NEEDS_REVIEW")
        self.assertFalse(cs.is_eligible_for_generation(s))

    def test_empty_text(self):
        s = cs.classify_story({"title": "", "text": ""})
        self.assertEqual(s["primary_type"], "NEEDS_REVIEW")

    def test_mixed_secondary_type(self):
        s = cs.classify_story(_ev("AI chip launch", "New AI chip launched by company.",
                                  ["AI model", "chip", "launches"]))
        # Could be AI or chip; secondary may be set
        self.assertIn(s["primary_type"], ("AI_BREAKTHROUGH", "CHIP_OR_HARDWARE_DEVELOPMENT", "PRODUCT_LAUNCH_OR_FEATURE"))

    def test_psychology_matches_type(self):
        for t in cs.STORY_TYPES:
            if t in ("NEEDS_REVIEW",):
                continue
            s = {"primary_type": t}
            # build via classify with a stub
        s = cs.classify_story(_ev("AI breakthrough", "new AI model", ["new AI model"]))
        self.assertIn("wonder", cs.PSYCHOLOGY[s["primary_type"]])

    def test_hook_present(self):
        s = cs.classify_story(_ev("AI", "new AI model", ["new AI model"]))
        self.assertTrue(s["hook_approach"])

    def test_image_concept_present(self):
        s = cs.classify_story(_ev("AI", "new AI model", ["new AI model"]))
        self.assertTrue(s["image_concept"])

    def test_caption_structure_present(self):
        s = cs.classify_story(_ev("AI", "new AI model", ["new AI model"]))
        self.assertTrue(s["caption_structure"])

    def test_image_prompt_no_invented_stats(self):
        s = cs.classify_story(_ev("AI", "new AI model", ["new AI model"]))
        prompt = cs.build_image_prompt(s, ["new AI model"])
        self.assertIn("no invented logos", prompt.lower() or prompt)

    def test_eligibility_blocked_for_needs_review(self):
        s = cs.classify_story({})
        self.assertFalse(cs.is_eligible_for_generation(s))

    def test_prohibited_list(self):
        s = cs.classify_story(_ev("AI", "new AI model", ["new AI model"]))
        self.assertIn("clickbait", s["prohibited_claims"])


class TestHashtagStrategy(unittest.TestCase):
    def test_hashtag_strategy_text(self):
        s = cs.classify_story(_ev("AI", "new AI model", ["new AI model"]))
        self.assertIn("topic-relevant", s["hashtag_strategy"])


if __name__ == "__main__":
    unittest.main()
