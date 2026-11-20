"""Evidence-verification, approval-gate and metadata-extraction tests."""

import unittest

from ai.content_approval import check_content_approval
from research.evidence_verifier import build_prompt, extract_json, validate_result
from research.web_search import extract_jsonld_dates, extract_page_dates


def make_result(classifications, verdict="VERIFIED_FOR_CONTENT"):
    counts = {
        "DIRECT_CONFIRMATION": 0,
        "ORIGINAL_CLAIM": 0,
        "RELATED_BUT_NOT_CONFIRMING": 0,
        "UNRELATED": 0,
        "CONTRADICTORY": 0,
    }
    assessments = []
    for number, classification in enumerate(classifications, start=1):
        counts[classification] += 1
        assessments.append({
            "source_number": number,
            "classification": classification,
            "reason": "Synthetic test assessment.",
        })
    return {
        "verdict": verdict,
        "exact_subject_identified": True,
        "independent_direct_confirmations": counts["DIRECT_CONFIRMATION"],
        "original_claim_sources": counts["ORIGINAL_CLAIM"],
        "related_but_not_confirming_sources": counts["RELATED_BUT_NOT_CONFIRMING"],
        "unrelated_sources": counts["UNRELATED"],
        "contradictory_sources": counts["CONTRADICTORY"],
        "source_assessments": assessments,
        "central_claim_supported": True,
        "unsupported_central_claims": [],
        "unsupported_claims": [],
        "evidence_gaps": [],
        "reason": "Synthetic test result.",
    }


class ExtractJsonTests(unittest.TestCase):
    def test_plain_and_fenced_json(self):
        self.assertEqual(extract_json('{"a": 1}'), {"a": 1})
        self.assertEqual(
            extract_json('```json\n{"a": 1}\n```'), {"a": 1}
        )

    def test_no_object_raises(self):
        with self.assertRaises(ValueError):
            extract_json("no json here")


class ValidateResultTests(unittest.TestCase):
    def test_two_independent_hosts_verified(self):
        sources = [{"url": "https://alpha.example/a"}, {"url": "https://beta.example/b"}]
        result = validate_result(
            make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"]), sources
        )
        self.assertEqual(result["verdict"], "VERIFIED_FOR_CONTENT")

    def test_same_host_downgraded(self):
        sources = [{"url": "https://alpha.example/a"}, {"url": "https://alpha.example/b"}]
        result = validate_result(
            make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"]), sources
        )
        self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")

    def test_contradictory_evidence_overrides(self):
        sources = [{"url": "https://alpha.example/a"}, {"url": "https://beta.example/b"}]
        result = validate_result(
            make_result(
                ["DIRECT_CONFIRMATION", "CONTRADICTORY"],
                verdict="VERIFIED_FOR_CONTENT",
            ),
            sources,
        )
        self.assertEqual(result["verdict"], "CONTRADICTED")


class FreshnessInVerifierPromptTests(unittest.TestCase):
    def test_prompt_carries_dates_and_freshness_rules(self):
        research = {
            "topic": "A new AI model",
            "report": {"summary": "Synthetic summary."},
            "sources": [{
                "title": "Official post",
                "url": "https://example.org/news",
                "search_snippet": "snippet",
                "date_published": "2026-11-15",
                "date_modified": None,
                "freshness": "CURRENT",
                "page_text": "Evidence text.",
            }],
        }
        prompt = build_prompt({"text": "A new AI model was announced."}, research)
        self.assertIn('"freshness": "CURRENT"', prompt)
        self.assertIn("2026-11-15", prompt)
        self.assertIn("DATE_UNKNOWN sources must not be described as recent", prompt)


class ApprovalGateTests(unittest.TestCase):
    def test_pending_is_blocked(self):
        result = check_content_approval(
            {"text": "A post.", "ai_review_status": "PENDING"},
            require_verification=False,
        )
        self.assertFalse(result["approved"])
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["mode"], "AI_REVIEW_ONLY")

    def test_empty_text_is_blocked(self):
        result = check_content_approval(
            {
                "text": "   ",
                "ai_review_status": "APPROVED_FOR_RESEARCH",
            },
            require_verification=False,
        )
        self.assertFalse(result["approved"])
        self.assertTrue(
            any("no post text" in reason for reason in result["reasons"])
        )

    def test_approved_without_research_is_approved_by_default(self):
        post = {
            "text": "A relevant AI topic.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
        }
        result = check_content_approval(post, require_verification=False)
        self.assertTrue(result["approved"])
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["mode"], "AI_REVIEW_ONLY")

    def test_needs_verification_is_approved_with_caution_by_default(self):
        post = {
            "text": "A relevant AI topic.",
            "ai_review_status": "NEEDS_VERIFICATION",
        }
        result = check_content_approval(post, require_verification=False)
        self.assertTrue(result["approved"])
        self.assertTrue(result["notes"])
        self.assertIn("human-reviewed", result["notes"][0])

    def test_rejected_is_blocked(self):
        result = check_content_approval(
            {"text": "A post.", "ai_review_status": "REJECTED"},
            require_verification=False,
        )
        self.assertFalse(result["approved"])

    def test_spam_flag_blocks_even_with_approved_status(self):
        post = {
            "text": "A relevant AI topic.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
            "ai_review": {"spam_or_engagement_bait": True},
        }
        result = check_content_approval(post, require_verification=False)
        self.assertFalse(result["approved"])
        self.assertTrue(
            any("spam" in reason.lower() for reason in result["reasons"])
        )

    def test_strict_requires_completed_verification(self):
        post = {
            "text": "A relevant AI topic.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
        }
        result = check_content_approval(post, require_verification=True)
        self.assertFalse(result["approved"])
        self.assertEqual(result["mode"], "EVIDENCE_VERIFIED")

    def test_strict_verified_candidate_is_approved(self):
        post = {
            "text": "A relevant AI topic.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
            "research_status": "COMPLETED",
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
        }
        result = check_content_approval(post, require_verification=True)
        self.assertTrue(result["approved"])
        self.assertEqual(result["reasons"], [])

    def test_strict_accepts_legacy_research_status(self):
        post = {
            "text": "A relevant AI topic.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
            "research_status": "COMPLETED_PENDING_VERIFICATION",
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
        }
        result = check_content_approval(post, require_verification=True)
        self.assertTrue(result["approved"])

    def test_strict_needs_verification_with_verified_evidence_is_approved(self):
        post = {
            "text": "A relevant AI topic.",
            "ai_review_status": "NEEDS_VERIFICATION",
            "research_status": "COMPLETED",
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
        }
        result = check_content_approval(post, require_verification=True)
        self.assertTrue(result["approved"])
        self.assertEqual(result["reasons"], [])

    def test_strict_needs_verification_without_verified_evidence_is_blocked(self):
        post = {
            "text": "A relevant AI topic.",
            "ai_review_status": "NEEDS_VERIFICATION",
            "research_status": "COMPLETED",
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "INSUFFICIENT_EVIDENCE",
        }
        result = check_content_approval(post, require_verification=True)
        self.assertFalse(result["approved"])
        self.assertTrue(
            any("requires verification" in reason for reason in result["reasons"])
        )
        self.assertTrue(
            any("verification requirement" in reason for reason in result["reasons"])
        )


class MetadataExtractionTests(unittest.TestCase):
    def test_jsonld_dates(self):
        html = (
            '<script type="application/ld+json">'
            '{"datePublished":"2026-11-01","dateModified":"2026-11-10"}'
            '</script>'
        )
        dates = extract_jsonld_dates(html)
        self.assertEqual(dates["date_published"], "2026-11-01")
        self.assertEqual(dates["date_modified"], "2026-11-10")

    def test_metadata_dates(self):
        dates = extract_page_dates(
            "",
            {
                "article:published_time": "2026-10-01",
                "article:modified_time": "2026-11-02",
            },
        )
        self.assertEqual(dates["date_published"], "2026-10-01")
        self.assertEqual(dates["date_modified"], "2026-11-02")


if __name__ == "__main__":
    unittest.main()
