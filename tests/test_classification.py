"""Synthetic classification and freshness tests (no live APIs)."""

import unittest
from datetime import date, timedelta

from screen_analyzer import classify_text
from research.research_agent import classify_source_freshness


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

    def test_recent_modified_date_wins(self):
        published = (TODAY - timedelta(days=200)).isoformat()
        modified = (TODAY - timedelta(days=2)).isoformat()
        self.assertEqual(
            classify_source_freshness(published, modified, today=TODAY), "CURRENT"
        )


if __name__ == "__main__":
    unittest.main()
