"""Synthetic classification and freshness tests (no live APIs)."""

import unittest
from datetime import date, timedelta

from screen_analyzer import classify_text, ocr_match_repair
from research.research_agent import classify_source_freshness, source_freshness


TODAY = date(2026, 11, 20)


class ClassificationTests(unittest.TestCase):
    def test_genuine_ai_announcement_qualifies(self):
        result = classify_text(
            "OpenAI announced a new reasoning model with improved benchmark "
            "results for large language model tasks."
        )
        self.assertGreaterEqual(result["relevance_score"], 35)
        self.assertIn(result["decision"], ("REVIEW_RELEVANT", "NEEDS_AI_REVIEW"))
        self.assertIn("AI & Machine Learning", result["categories"])
        self.assertFalse(result["is_likely_ad"])
        self.assertFalse(result["is_likely_spam"])

    def test_technology_news_qualifies(self):
        result = classify_text(
            "TSMC revealed a new 2 nanometer semiconductor process node with "
            "advanced chiplet packaging for AI data center chips."
        )
        self.assertGreaterEqual(result["relevance_score"], 35)
        self.assertIn("Technology News", result["categories"])

    def test_software_engineering_signals(self):
        result = classify_text(
            "The team released Docker 28 with new CI/CD containerization "
            "features and Kubernetes integration."
        )
        self.assertGreaterEqual(result["relevance_score"], 35)
        self.assertIn("Software Engineering", result["categories"])

    def test_cybersecurity_signals(self):
        result = classify_text(
            "A critical zero-day vulnerability in the firewall is actively "
            "exploited; security patch released."
        )
        self.assertGreaterEqual(result["relevance_score"], 35)
        self.assertIn("Cybersecurity", result["categories"])

    def test_generic_job_advertisement_is_low(self):
        result = classify_text(
            "Hiring senior developer. Apply now. Competitive salary, remote "
            "work, send CV."
        )
        self.assertLess(result["relevance_score"], 35)

    def test_promotion_is_ad_and_zeroed(self):
        result = classify_text(
            "Buy now! Use code SAVE20. Limited offer on our new product. "
            "Sign up now."
        )
        self.assertTrue(result["is_likely_ad"])
        self.assertEqual(result["relevance_score"], 0)
        self.assertEqual(result["decision"], "IGNORE_AD")

    def test_engagement_bait_is_spam_and_zeroed(self):
        result = classify_text(
            "Giveaway! Follow me to win. Like retweet and comment. "
            "Check your DMs."
        )
        self.assertTrue(result["is_likely_spam"])
        self.assertEqual(result["decision"], "IGNORE_SPAM")

    def test_ocr_damaged_text_is_low_not_inflated(self):
        result = classify_text(
            "n3w 4I m0del rele4sed by 0penAl, bre4kthrough perf0rm4nce benchmark"
        )
        self.assertLess(result["relevance_score"], 35)

    def test_ordinary_opinion_is_low(self):
        result = classify_text(
            "I think this new phone camera looks nice, what do you all think?"
        )
        self.assertLess(result["relevance_score"], 35)

    def test_neuralink_post_qualifies(self):
        result = classify_text(
            "Neuralink demo: human brain-computer interface data transfer works today."
        )
        self.assertGreaterEqual(result["relevance_score"], 35)
        self.assertFalse(result["is_likely_ad"])
        self.assertFalse(result["is_likely_spam"])
        self.assertIn("AI & Machine Learning", result["categories"])

    def test_blindsight_ai_safety_post_qualifies(self):
        result = classify_text(
            "Blindsight: hidden system-1 capability in an agentic AI model "
            "could steer behavior without user visibility."
        )
        self.assertGreaterEqual(result["relevance_score"], 35)

    def test_chatgpt_space_announcement_qualifies(self):
        result = classify_text(
            "ChatGPT Space announcement: OpenAI's AI assistant now available in space."
        )
        self.assertGreaterEqual(result["relevance_score"], 35)

    def test_agentic_ai_company_discussion_qualifies(self):
        result = classify_text(
            "Agentic AI company launches new agent framework for teams; open source."
        )
        self.assertGreaterEqual(result["relevance_score"], 35)

    def test_unrelated_technology_post_is_low(self):
        result = classify_text(
            "Review: the new OLED TV looks sharper than last year - "
            "worth it for casual viewers."
        )
        self.assertLess(result["relevance_score"], 35)

    def test_generic_post_with_isolated_common_terms_is_low(self):
        result = classify_text(
            "The concert tickets sold out in minutes; scalper sites charge way more now."
        )
        self.assertLess(result["relevance_score"], 35)

    # --- OCR-confusion repair (matching only) and its regressions ---

    def test_ocr_repair_requires_ai_context(self):
        # The demonstrated OCR misread is repaired when AI context surrounds it.
        self.assertEqual(
            ocr_match_repair("found an agentic al company."),
            "found an agentic ai company.",
        )
        self.assertEqual(
            ocr_match_repair("agentic al company"),
            "agentic ai company",
        )
        # Names are never rewritten.
        self.assertEqual(
            ocr_match_repair("albert is playing with alice at the park."),
            "albert is playing with alice at the park.",
        )
        self.assertEqual(
            ocr_match_repair("al is playing with her friends at the park."),
            "al is playing with her friends at the park.",
        )
        # "A1" as a road is not repaired.
        self.assertEqual(
            ocr_match_repair(
                "the a1 road is closed; use the al alternate route."
            ),
            "the a1 road is closed; use the al alternate route.",
        )

    def test_original_ocr_text_preserved_when_matching(self):
        text = "Found an agentic Al company."
        repaired = ocr_match_repair(text.lower().strip())
        self.assertIn("ai", repaired)
        self.assertEqual(text, "Found an agentic Al company.")

    def test_agentic_ai_company_with_ocr_al_repaired(self):
        result = classify_text(
            "This is f*cking insane. Former Google CEO Eric Schmidt just told "
            "everyone the easiest way to getrich in the next two years: “If you "
            "really want to make money, it’s actually easy. Found an agentic "
            "Al company. Build an agent to do something. If you build a better "
            "agent than"
        )
        self.assertIn("agentic ai", result["matched_terms"])
        self.assertGreaterEqual(result["relevance_score"], 20)
        self.assertFalse(result["is_likely_ad"])
        self.assertFalse(result["is_likely_spam"])

    def test_gemini_gif_announcement_qualifies(self):
        result = classify_text(
            "Say hello to GIFs in Gemini. Say goodbye to searching for the "
            "perfect one. From looping photo effects to funny memes, create "
            "any GIF you can imagine with our latest video model, Gemini Omni "
            "1.2 Flash, for smooth motion and consistent quality across every "
            "frame."
        )
        self.assertGreaterEqual(result["relevance_score"], 35)
        self.assertFalse(result["is_likely_ad"])
        self.assertFalse(result["is_likely_spam"])
        self.assertIn("video model", result["matched_terms"])

    def test_ai_model_or_tool_release_qualifies(self):
        result = classify_text(
            "Company X just released a new AI model and AI tool. The AI "
            "assistant can now run every model on GPU."
        )
        self.assertGreaterEqual(result["relevance_score"], 35)

    def test_llm_gpu_announcement_qualifies(self):
        result = classify_text(
            "NVIDIA just announced their new LLM with faster GPU inference; "
            "the AI tool runs every model with 8x speedup."
        )
        self.assertGreaterEqual(result["relevance_score"], 35)

    def test_ordinary_al_name_post_stays_low(self):
        result = classify_text("Al is playing with her friends at the park.")
        self.assertLess(result["relevance_score"], 35)
        self.assertNotIn("ai", result["matched_terms"])

    def test_unrelated_technology_post_stays_low(self):
        result = classify_text(
            "The A1 road is closed; use the al alternate route."
        )
        self.assertLess(result["relevance_score"], 35)

    def test_generic_ai_keyword_post_stays_low(self):
        result = classify_text(
            "I saw an AI tool at the conference, but it was underwhelming."
        )
        self.assertLess(result["relevance_score"], 35)

    def test_generic_ai_keyword_stuffing_stays_low(self):
        result = classify_text("ai assistant ai assistant ai assistant")
        self.assertLess(result["relevance_score"], 35)

    def test_generic_ai_company_promotion_stays_low(self):
        result = classify_text(
            "The AI company offers many AI tools and AI services."
        )
        self.assertLess(result["relevance_score"], 35)
        self.assertFalse(result["is_likely_ad"])
        self.assertFalse(result["is_likely_spam"])

    def test_ai_ad_post_with_ai_terms_remains_zeroed(self):
        result = classify_text(
            "Buy our AI tool now! Use code SAlVE20, limited offer. Sign up now."
        )
        self.assertTrue(result["is_likely_ad"])
        self.assertEqual(result["relevance_score"], 0)


class FreshnessTests(unittest.TestCase):
    def test_current_within_30_days(self):
        published = (TODAY - timedelta(days=5)).isoformat()
        self.assertEqual(
            classify_source_freshness(published, None, today=TODAY), "CURRENT"
        )

    def test_background_older_than_30_days(self):
        published = (TODAY - timedelta(days=60)).isoformat()
        self.assertEqual(
            classify_source_freshness(published, None, today=TODAY), "BACKGROUND"
        )

    def test_missing_invalid_and_future_are_unknown(self):
        self.assertEqual(
            classify_source_freshness(None, None, today=TODAY), "DATE_UNKNOWN"
        )
        self.assertEqual(
            classify_source_freshness("not-a-date", None, today=TODAY),
            "DATE_UNKNOWN",
        )
        future = (TODAY + timedelta(days=3)).isoformat()
        self.assertEqual(
            classify_source_freshness(future, None, today=TODAY), "DATE_UNKNOWN"
        )

    def test_boundary_ages_are_current_and_background(self):
        # age == 30 -> CURRENT (<= 30); age == 31 -> BACKGROUND.
        current_edge = (TODAY - timedelta(days=30)).isoformat()
        background_edge = (TODAY - timedelta(days=31)).isoformat()
        self.assertEqual(
            classify_source_freshness(current_edge, None, today=TODAY),
            "CURRENT",
        )
        self.assertEqual(
            classify_source_freshness(background_edge, None, today=TODAY),
            "BACKGROUND",
        )

    def test_timezone_aware_iso_strings_accepted(self):
        aware = "2026-11-01T10:00:00+02:00"
        self.assertEqual(
            classify_source_freshness(aware, None, today=TODAY), "CURRENT"
        )

    def test_whitespace_and_empty_strings_are_unknown(self):
        self.assertEqual(
            classify_source_freshness("", None, today=TODAY), "DATE_UNKNOWN"
        )
        self.assertEqual(
            classify_source_freshness("   ", None, today=TODAY),
            "DATE_UNKNOWN",
        )

    def test_non_string_dates_are_unknown(self):
        # Non-string dates must fail closed as DATE_UNKNOWN, not raise.
        self.assertEqual(
            classify_source_freshness(20261101, None, today=TODAY),
            "DATE_UNKNOWN",
        )
        self.assertEqual(
            classify_source_freshness(12345, None, today=TODAY),
            "DATE_UNKNOWN",
        )

    def test_recent_modified_date_wins(self):
        published = (TODAY - timedelta(days=200)).isoformat()
        modified = (TODAY - timedelta(days=2)).isoformat()
        self.assertEqual(
            classify_source_freshness(published, modified, today=TODAY), "CURRENT"
        )


class SourceFreshnessHelperTests(unittest.TestCase):
    """The shared source-dict freshness helper used by the verifier."""

    def test_dates_are_read_from_source_dict(self):
        source = {
            "date_published": (TODAY - timedelta(days=5)).isoformat(),
            "date_modified": None,
        }
        self.assertEqual(source_freshness(source, today=TODAY), "CURRENT")

    def test_missing_or_malformed_source_fails_closed(self):
        self.assertEqual(source_freshness({}, today=TODAY), "DATE_UNKNOWN")
        self.assertEqual(source_freshness(None, today=TODAY), "DATE_UNKNOWN")
        self.assertEqual(
            source_freshness({"date_published": 20261101}, today=TODAY),
            "DATE_UNKNOWN",
        )

    def test_stored_label_is_ignored(self):
        source = {"date_published": None, "freshness": "CURRENT"}
        self.assertEqual(source_freshness(source, today=TODAY), "DATE_UNKNOWN")


if __name__ == "__main__":
    unittest.main()
