"""Content-context tests (no network, API or UI calls)."""

import json
import tempfile
import unittest
from pathlib import Path

from ai.content_generator import build_context


class ContentContextTests(unittest.TestCase):
    def test_context_without_research_is_cautious(self):
        post = {
            "text": "A new AI tool was announced.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
            "ai_review": {
                "reason": "Relevant to the AI niche.",
                "misleading_or_unverifiable_claim": False,
                "evidence_limitations": [],
            },
        }
        context = json.loads(build_context(post))

        self.assertFalse(context["research_available"])
        self.assertIsNone(context["verified_evidence"])
        self.assertEqual(
            context["ai_review"]["status"], "APPROVED_FOR_RESEARCH"
        )
        self.assertTrue(
            any(
                "No independent research" in rule
                for rule in context["editorial_rules"]
            )
        )

    def test_context_includes_completed_research(self):
        with tempfile.TemporaryDirectory() as temp:
            report = Path(temp) / "research_report.json"
            report.write_text(
                json.dumps({
                    "status": "completed",
                    "topic": "AI",
                    "report": {"summary": "Synthetic summary."},
                    "sources": [{
                        "title": "Example source",
                        "url": "https://example.org/source",
                        "page_text": "Synthetic evidence text.",
                    }],
                }),
                encoding="utf-8",
            )

            post = {
                "text": "A new AI tool.",
                "ai_review_status": "APPROVED_FOR_RESEARCH",
                "research_report": str(report),
                "evidence_verification": {
                    "verdict": "VERIFIED_FOR_CONTENT"
                },
            }
            context = json.loads(build_context(post))

        self.assertTrue(context["research_available"])
        self.assertEqual(
            context["research_report"]["summary"], "Synthetic summary."
        )
        self.assertEqual(
            context["sources"][0]["url"], "https://example.org/source"
        )
        self.assertEqual(
            context["verified_evidence"]["verdict"], "VERIFIED_FOR_CONTENT"
        )
        self.assertTrue(
            any(
                "Use only facts supported" in rule
                for rule in context["editorial_rules"]
            )
        )

    def test_missing_research_file_does_not_block(self):
        post = {
            "text": "A tip.",
            "research_report": "/nonexistent/research_report.json",
        }
        context = json.loads(build_context(post))

        self.assertFalse(context["research_available"])
        self.assertIn("not found", context["research_error"])

    def test_flagged_claim_adds_caution_rule(self):
        post = {
            "text": "The best AI model ever.",
            "ai_review": {
                "misleading_or_unverifiable_claim": True,
            },
        }
        context = json.loads(build_context(post))

        self.assertTrue(
            any(
                "flagged a misleading" in rule
                for rule in context["editorial_rules"]
            )
        )


if __name__ == "__main__":
    unittest.main()
