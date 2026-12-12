"""Tests for engagement strategy layer (deterministic, no API)."""

import unittest

import content_strategy as cs


def _strat(primary="AI_BREAKTHROUGH"):
    s = cs.classify_story({"title": "x", "text": "x", "facts": ["x"], "verified": True})
    s["primary_type"] = primary
    return s


class TestEngagementObjectives(unittest.TestCase):
    def test_objectives_subset(self):
        for t in cs.STORY_TYPES:
            if t == "NEEDS_REVIEW":
                continue
            objs = cs.engagement_objectives_for(t)
            self.assertTrue(1 <= len(objs) <= 3)
            for o in objs:
                self.assertIn(o, cs.ENGAGEMENT_OBJECTIVES)

    def test_no_forced_four_ctas(self):
        for t in cs.STORY_TYPES:
            if t == "NEEDS_REVIEW":
                continue
            objs = cs.engagement_objectives_for(t)
            self.assertLessEqual(len(objs), 3)
            self.assertNotEqual(sorted(objs), sorted(cs.ENGAGEMENT_OBJECTIVES))

    def test_ai_includes_curiosity_comment(self):
        objs = cs.engagement_objectives_for("AI_BREAKTHROUGH")
        self.assertIn("COMMENT", objs)

    def test_cybersecurity_includes_share(self):
        objs = cs.engagement_objectives_for("CYBERSECURITY_OR_PRIVACY")
        self.assertIn("SHARE", objs)

    def test_statistics_includes_share_or_comment(self):
        objs = cs.engagement_objectives_for("STATISTICS_OR_INDUSTRY_REPORT")
        self.assertTrue({"SHARE", "COMMENT"} & set(objs))


class TestReadingRetention(unittest.TestCase):
    def test_structure_present(self):
        s = _strat()
        struct = cs.reading_structure(s)
        self.assertIn("hook", struct)
        self.assertIn("context", struct)
        self.assertIn("key_development", struct)
        self.assertIn("why_it_matters", struct)
        self.assertIn("engagement", struct)

    def test_adaptive_length(self):
        short = cs.adaptive_caption_length("AI_BREAKTHROUGH", fact_count=1)
        long = cs.adaptive_caption_length("AI_BREAKTHROUGH", fact_count=6)
        self.assertLess(short, long)
        self.assertGreaterEqual(short, 60)

    def test_no_fixed_word_count(self):
        a = cs.adaptive_caption_length("STATISTICS_OR_INDUSTRY_REPORT", fact_count=3)
        b = cs.adaptive_caption_length("CYBERSECURITY_OR_PRIVACY", fact_count=3)
        self.assertNotEqual(a, b)


class TestQualityScoring(unittest.TestCase):
    def test_good_caption_passes(self):
        caption = ("New AI model released today.\n\n"
                   "OpenAI announced a new model with 12% better benchmarks.\n\n"
                   "This matters for developers building AI apps.\n\n"
                   "What would you use it for?")
        score = cs.score_content_quality(caption, _strat())
        self.assertTrue(score["pass"])
        self.assertGreaterEqual(score["overall"], 0.6)

    def test_padded_caption_fails(self):
        caption = ("New AI model released.\n\n"
                   "New AI model released. New AI model released. New AI model released.\n\n"
                   "Like, follow, comment and share!")
        score = cs.score_content_quality(caption, _strat())
        self.assertFalse(score["pass"])

    def test_generic_cta_list_fails(self):
        caption = ("New AI model released.\n\n"
                   "It matters.\n\n"
                   "Like, follow, comment and share!")
        score = cs.score_content_quality(caption, _strat())
        self.assertFalse(score["pass"])

    def test_empty_caption_fails(self):
        score = cs.score_content_quality("", _strat())
        self.assertFalse(score["pass"])

    def test_hook_first_line(self):
        caption = "Hook line here.\n\nBody text follows."
        score = cs.score_content_quality(caption, _strat())
        self.assertTrue(score["hook_first"])

    def test_score_has_components(self):
        caption = "Hook.\n\nBody."
        score = cs.score_content_quality(caption, _strat())
        for k in ("hook", "density", "readability", "repetition", "cta", "overall", "pass"):
            self.assertIn(k, score)

    def test_rejects_unsupported_claims(self):
        caption = "This is the best AI ever made, guaranteed to 100x your revenue."
        score = cs.score_content_quality(caption, _strat())
        self.assertFalse(score["pass"])


class TestEnglishOnly(unittest.TestCase):
    def test_english_only_check(self):
        self.assertTrue(cs.is_english_only("Hello world, this is English."))
        self.assertFalse(cs.is_english_only("Hello 世界"))


if __name__ == "__main__":
    unittest.main()
