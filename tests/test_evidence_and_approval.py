"""Evidence-verification, approval-gate and metadata-extraction tests.

All tests are synthetic: no live APIs, no device calls, no publishing.
"""

import copy
import hashlib
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import candidate_store
from ai.content_approval import (
    STRICT_ENV_VAR,
    check_content_approval,
    requires_evidence_verification,
)
from research.evidence_verifier import (
    build_prompt,
    extract_json,
    validate_evidence_for_candidate,
    validate_result,
    verify_research_data,
)
from research.web_search import extract_jsonld_dates, extract_page_dates


def recent_date(days=5):
    return (date.today() - timedelta(days=days)).isoformat()


def old_date(days=90):
    return (date.today() - timedelta(days=days)).isoformat()


def future_date(days=3):
    return (date.today() + timedelta(days=days)).isoformat()


def make_sources(hosts=("alpha.example", "beta.example"), *, dated=True,
                 with_text=True):
    sources = []
    for index, host in enumerate(hosts, 1):
        source = {
            "title": f"Independent source {index}",
            "url": f"https://{host}/article-{index}",
            "search_snippet": "A search result snippet.",
        }
        if dated:
            source["date_published"] = recent_date()
        if with_text:
            source["page_text"] = (
                "The full readable page contains independently reported "
                "evidence about the exact named subject and its important "
                "claims, including specific details and figures."
            )
        sources.append(source)
    return sources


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


class EvidenceFixtureMixin:
    """Build a fully evidence-backed candidate plus its research report."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def make_post(self, candidate_id="cand_1", *, sources=None, verdict=None,
                  research_candidate_id="__same__", **overrides):
        if sources is None:
            sources = make_sources()
        if research_candidate_id == "__same__":
            research_candidate_id = candidate_id
        if verdict is None and "evidence_verdict" in overrides:
            verdict = overrides["evidence_verdict"]

        post = {
            "candidate_id": candidate_id,
            "author": "@tester",
            "text": "A relevant AI topic.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
            "research_status": "COMPLETED",
            "research_candidate_id": research_candidate_id,
            "evidence_verification_status": "COMPLETED",
            # The evidence gate only accepts an explicitly VALID and COMPLETE
            # extraction; a missing or malformed state fails closed.
            "validation_status": "VALID",
            "completeness": "COMPLETE",
        }
        post.update(overrides)
        claim_digest = candidate_store.candidate_claim_sha256(post)
        post["candidate_claim_sha256"] = claim_digest

        research = {
            "candidate_id": research_candidate_id,
            "candidate_claim_sha256": claim_digest,
            "topic": "A relevant AI topic.",
            "status": "completed",
            "report": {"summary": "Synthetic research summary."},
            "sources": sources,
        }
        report_path = Path(
            post.get("research_report")
            or self.temp_root / f"research_{candidate_id}.json"
        )
        report_bytes = json.dumps(
            research, ensure_ascii=False
        ).encode("utf-8")
        report_path.write_bytes(report_bytes)
        report_digest = hashlib.sha256(report_bytes).hexdigest()
        post["research_report"] = str(report_path)
        post["research_report_sha256"] = report_digest

        overridden_verification = post.get("evidence_verification")
        if isinstance(overridden_verification, dict):
            verification = copy.deepcopy(overridden_verification)
        else:
            effective_verdict = verdict or "VERIFIED_FOR_CONTENT"
            verification = make_result(
                ["DIRECT_CONFIRMATION"] * len(sources),
                verdict=effective_verdict,
            )
        verification["research_report_sha256"] = report_digest
        verification["candidate_claim_sha256"] = claim_digest
        post["evidence_verification"] = verification
        post["evidence_verdict"] = verification["verdict"]
        return post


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
    def test_two_independent_current_hosts_verified(self):
        sources = make_sources()
        result = validate_result(
            make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"]), sources
        )
        self.assertEqual(result["verdict"], "VERIFIED_FOR_CONTENT")

    def test_same_host_downgraded(self):
        sources = make_sources(("alpha.example", "alpha.example"))
        result = validate_result(
            make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"]), sources
        )
        self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")

    def test_captured_publisher_domain_is_not_independent(self):
        sources = make_sources(("alpha.example", "beta.example"))
        result = validate_result(
            make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"]),
            sources,
            excluded_publisher_domains={"alpha.example"},
        )
        self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(result["qualifying_independent_confirmations"], 1)
        self.assertEqual(result["independent_direct_confirmations"], 1)

    def test_contradictory_evidence_overrides(self):
        sources = make_sources()
        result = validate_result(
            make_result(
                ["DIRECT_CONFIRMATION", "CONTRADICTORY"],
                verdict="VERIFIED_FOR_CONTENT",
            ),
            sources,
        )
        self.assertEqual(result["verdict"], "CONTRADICTED")

    def test_direct_confirmations_with_malformed_hosts_downgrade(self):
        sources = [
            {"url": "", "date_published": recent_date(),
             "page_text": "Full page text."},
            {"url": "not a url", "date_published": recent_date(),
             "page_text": "Full page text."},
            {"url": "javascript:alert(1)", "date_published": recent_date(),
             "page_text": "Full page text."},
        ]
        result = validate_result(
            make_result(["DIRECT_CONFIRMATION"] * 3), sources
        )
        self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")

    def test_exact_subject_required_for_verification(self):
        sources = make_sources()
        result = make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"])
        result["exact_subject_identified"] = False
        result = validate_result(result, sources)
        self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")

    def test_central_claim_must_be_supported(self):
        sources = make_sources()
        result = make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"])
        result["central_claim_supported"] = False
        result = validate_result(result, sources)
        self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")

    def test_unsupported_central_claims_must_be_string_list(self):
        sources = make_sources(("alpha.example",))
        result = make_result([])
        result["unsupported_central_claims"] = [123]
        with self.assertRaises(ValueError):
            validate_result(result, sources)

    def test_missing_source_assessment_raises(self):
        sources = make_sources()
        result = make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"])
        result["source_assessments"] = result["source_assessments"][:1]
        with self.assertRaises(ValueError):
            validate_result(result, sources)


class FreshnessEnforcementTests(unittest.TestCase):
    """Freshness is recomputed from dates, never trusted from the prompt."""

    def test_date_unknown_cannot_verify(self):
        sources = make_sources(dated=False)
        result = validate_result(
            make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"]),
            sources,
        )
        self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")

    def test_invalid_and_future_dates_cannot_verify(self):
        for dates in (("not-a-date", "also-bad"), (future_date(), future_date())):
            sources = make_sources()
            sources[0]["date_published"] = dates[0]
            sources[1]["date_published"] = dates[1]
            result = validate_result(
                make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"]),
                sources,
            )
            self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")

    def test_background_cannot_independently_establish_recent_development(self):
        sources = make_sources()
        sources[0]["date_published"] = old_date()
        sources[1]["date_published"] = old_date()
        result = validate_result(
            make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"]),
            sources,
        )
        self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")

    def test_one_current_plus_one_background_is_insufficient(self):
        sources = make_sources()
        sources[1]["date_published"] = old_date()
        result = validate_result(
            make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"]),
            sources,
        )
        self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")

    def test_snippet_only_sources_cannot_verify(self):
        sources = make_sources(with_text=False)
        result = validate_result(
            make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"]),
            sources,
        )
        self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")

    def test_duplicate_page_urls_are_not_independent(self):
        sources = make_sources()
        sources[1]["url"] = sources[0]["url"]
        result = validate_result(
            make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"]),
            sources,
        )
        self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")

    def test_recomputed_freshness_overrides_stored_label(self):
        """A stored 'CURRENT' label with no real date must not be trusted."""
        sources = make_sources(dated=False)
        for source in sources:
            source["freshness"] = "CURRENT"
        result = validate_result(
            make_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"]),
            sources,
        )
        self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")


class FreshnessInVerifierPromptTests(unittest.TestCase):
    def test_prompt_carries_dates_and_freshness_rules(self):
        research = {
            "topic": "A new AI model",
            "report": {"summary": "Synthetic summary."},
            "sources": [{
                "title": "Official post",
                "url": "https://example.org/news",
                "search_snippet": "snippet",
                "date_published": recent_date(),
                "date_modified": None,
                "freshness": "CURRENT",
                "page_text": "Evidence text.",
            }],
        }
        prompt = build_prompt({"text": "A new AI model was announced."}, research)
        self.assertIn('"freshness": "CURRENT"', prompt)
        self.assertIn(recent_date(), prompt)
        self.assertIn("DATE_UNKNOWN sources must not be described as recent", prompt)


class ApprovalGateTests(EvidenceFixtureMixin, unittest.TestCase):
    def test_default_enforces_evidence_even_without_research(self):
        post = {
            "text": "A relevant AI topic.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
        }
        result = check_content_approval(post)
        self.assertFalse(result["approved"])
        self.assertEqual(result["mode"], "EVIDENCE_VERIFIED")

    def test_explicit_false_does_not_weaken_gate(self):
        post = {
            "text": "A relevant AI topic.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
        }
        result = check_content_approval(post, require_verification=False)
        self.assertFalse(result["approved"])
        self.assertEqual(result["mode"], "EVIDENCE_VERIFIED")

    def test_environment_variable_cannot_disable_gate(self):
        self.assertTrue(requires_evidence_verification())
        with mock.patch.dict("os.environ", {STRICT_ENV_VAR: "0"}):
            post = {
                "text": "A relevant AI topic.",
                "ai_review_status": "APPROVED_FOR_RESEARCH",
            }
            result = check_content_approval(post)
            self.assertFalse(result["approved"])
        with mock.patch.dict("os.environ", {STRICT_ENV_VAR: "true"}):
            self.assertTrue(requires_evidence_verification())

    def test_evidence_backed_candidate_is_approved_by_default(self):
        post = self.make_post()
        result = check_content_approval(post)
        self.assertTrue(result["approved"])
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["mode"], "EVIDENCE_VERIFIED")

    def test_evidence_backed_candidate_is_approved_when_true_requested(self):
        post = self.make_post()
        result = check_content_approval(post, require_verification=True)
        self.assertTrue(result["approved"])

    def test_needs_verification_with_verified_evidence_is_approved(self):
        post = self.make_post(ai_review_status="NEEDS_VERIFICATION")
        result = check_content_approval(post)
        self.assertTrue(result["approved"])

    def test_needs_verification_without_verified_evidence_is_blocked(self):
        post = self.make_post(
            ai_review_status="NEEDS_VERIFICATION",
            evidence_verdict="INSUFFICIENT_EVIDENCE",
            evidence_verification=make_result(
                ["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"],
                verdict="INSUFFICIENT_EVIDENCE",
            ),
        )
        result = check_content_approval(post)
        self.assertFalse(result["approved"])
        self.assertTrue(
            any("verification requirement" in reason for reason in result["reasons"])
        )

    def test_captured_publisher_source_cannot_verify_independence(self):
        post = self.make_post(
            sources=make_sources(("alpha.example", "beta.example")),
            publisher_domain="alpha.example",
        )
        result = check_content_approval(post)
        self.assertFalse(result["approved"])
        self.assertTrue(
            any(
                "verification requirement" in reason
                for reason in result["reasons"]
            )
        )

    def test_pending_ai_review_is_blocked(self):
        post = self.make_post(ai_review_status="PENDING")
        result = check_content_approval(post)
        self.assertFalse(result["approved"])

    def test_empty_text_is_blocked(self):
        post = self.make_post(text="   ")
        result = check_content_approval(post)
        self.assertFalse(result["approved"])
        self.assertTrue(
            any("no post text" in reason for reason in result["reasons"])
        )

    def test_spam_flag_blocks_even_with_verified_evidence(self):
        post = self.make_post(ai_review={"spam_or_engagement_bait": True})
        result = check_content_approval(post)
        self.assertFalse(result["approved"])
        self.assertTrue(
            any("spam" in reason.lower() for reason in result["reasons"])
        )

    def test_truncated_extraction_is_blocked(self):
        post = self.make_post(
            validation_status="NEEDS_REVIEW", completeness="TRUNCATED"
        )
        result = check_content_approval(post)
        self.assertFalse(result["approved"])
        self.assertTrue(
            any("TRUNCATED" in reason or "completeness" in reason.lower()
                for reason in result["reasons"])
        )

    def test_candidate_id_mismatch_blocks_approval(self):
        post = self.make_post(research_candidate_id="another_candidate")
        result = check_content_approval(post)
        self.assertFalse(result["approved"])
        self.assertTrue(
            any("candidate" in reason.lower() for reason in result["reasons"])
        )

    def test_missing_or_malformed_verification_report_blocks(self):
        post = self.make_post()
        post.pop("evidence_verification")
        result = check_content_approval(post)
        self.assertFalse(result["approved"])

        post = self.make_post(evidence_verification_error="Gemini timed out")
        result = check_content_approval(post)
        self.assertFalse(result["approved"])


class ValidateEvidenceForCandidateTests(EvidenceFixtureMixin, unittest.TestCase):
    def test_valid_candidate_returns_ok(self):
        result = validate_evidence_for_candidate(self.make_post())
        self.assertEqual(result, {"ok": True, "error_code": None, "reasons": []})

    def test_missing_evidence_verdict(self):
        post = self.make_post(evidence_verdict="INSUFFICIENT_EVIDENCE")
        result = validate_evidence_for_candidate(post)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "EVIDENCE_NOT_VERIFIED")
        self.assertTrue(result["reasons"])

    def test_candidate_id_mismatch(self):
        post = self.make_post(research_candidate_id="other_candidate")
        result = validate_evidence_for_candidate(post)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "CANDIDATE_ID_MISMATCH")

    def test_missing_research_report_path(self):
        post = self.make_post()
        post.pop("research_report")
        result = validate_evidence_for_candidate(post)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "RESEARCH_REPORT_MISSING")

    def test_malformed_research_report(self):
        post = self.make_post()
        Path(post["research_report"]).write_text("{not json", encoding="utf-8")
        result = validate_evidence_for_candidate(post)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "RESEARCH_REPORT_INVALID")

    def test_verifier_exception_blocks(self):
        post = self.make_post(evidence_verification_error="Gemini unavailable")
        result = validate_evidence_for_candidate(post)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "EVIDENCE_VERIFICATION_ERROR")

    def test_tampered_verdict_is_detected(self):
        post = self.make_post()
        stored = copy.deepcopy(post["evidence_verification"])
        stored["verdict"] = "INSUFFICIENT_EVIDENCE"
        stored["unsupported_central_claims"] = ["central detail not supported"]
        post["evidence_verification"] = stored
        result = validate_evidence_for_candidate(post)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "EVIDENCE_VERDICT_MISMATCH")

    def test_non_dict_candidate(self):
        result = validate_evidence_for_candidate("not-a-dict")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "INVALID_CANDIDATE")

    def test_missing_extraction_state_is_blocked(self):
        # A missing extraction state is never usable evidence: only an
        # explicit VALID and COMPLETE extraction may be published from.
        for field in ("validation_status", "completeness"):
            with self.subTest(field=field):
                post = self.make_post()
                post.pop(field)
                result = validate_evidence_for_candidate(post)
                self.assertFalse(result["ok"])
                self.assertEqual(result["error_code"], "EXTRACTION_INVALID")
                self.assertTrue(result["reasons"])

    def test_malformed_extraction_state_is_blocked(self):
        for field, value in (
            ("validation_status", "valid"),
            ("validation_status", True),
            ("validation_status", "NEEDS_REVIEW"),
            ("completeness", "complete"),
            ("completeness", 1),
            ("completeness", "TRUNCATED"),
        ):
            with self.subTest(field=field, value=value):
                post = self.make_post()
                post[field] = value
                result = validate_evidence_for_candidate(post)
                self.assertFalse(result["ok"])
                self.assertEqual(result["error_code"], "EXTRACTION_INVALID")
                self.assertTrue(result["reasons"])


class VerifyResearchDataBindingTests(EvidenceFixtureMixin, unittest.TestCase):
    def test_mismatched_candidate_id_rejected_without_gemini(self):
        research = {
            "candidate_id": "someone_else",
            "status": "completed",
            "report": {"summary": "Synthetic summary."},
            "sources": make_sources(),
        }
        post = {"candidate_id": "this_candidate", "text": "A claim."}
        with mock.patch(
            "research.evidence_verifier.ask_gemini"
        ) as ask_gemini:
            with self.assertRaises(ValueError):
                verify_research_data(post, research)
            ask_gemini.assert_not_called()

    def test_malformed_report_rejected_without_gemini(self):
        post = {"candidate_id": "cand_1", "text": "A claim."}
        for research in (
            {"candidate_id": "cand_1", "status": "partial", "sources": []},
            {"candidate_id": "cand_1", "status": "completed", "sources": []},
            {"candidate_id": "cand_1", "status": "completed",
             "sources": [{"url": "https://example.org"}]},
        ):
            with mock.patch(
                "research.evidence_verifier.ask_gemini"
            ) as ask_gemini:
                with self.assertRaises(ValueError):
                    verify_research_data(post, research)
                ask_gemini.assert_not_called()


class ContentGenerationBindingTests(EvidenceFixtureMixin, unittest.TestCase):
    """A foreign research report must never feed content generation."""

    def test_build_context_rejects_another_candidates_report(self):
        from ai import content_generator

        post = self.make_post()
        research = json.loads(
            Path(post["research_report"]).read_text(encoding="utf-8")
        )
        research["candidate_id"] = "someone_else"
        foreign_path = self.temp_root / "foreign_research.json"
        foreign_path.write_text(
            json.dumps(research, ensure_ascii=False), encoding="utf-8"
        )
        post["research_report"] = str(foreign_path)

        with self.assertRaises(ValueError):
            content_generator.build_context(post)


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
