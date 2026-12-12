"""Focused tests for evidence-verifier count/classification consistency.

All data is synthetic; no network calls and no production state writes.
Regression for: "Source count mismatch: independent_direct_confirmations".

The model reports how many sources it classified as DIRECT_CONFIRMATION
(``direct_confirmation_assessments``).  The verifier owns the independent
confirmation count: the number of distinct eligible publisher domains.  The
two numbers are never interchangeable, and re-validating a stored result is
idempotent.
"""

import copy
import json
import unittest
from collections import Counter

import candidate_store
from research.evidence_verifier import (
    _validate_research_for_candidate,
    build_prompt,
    validate_result,
)

CANDIDATE_ID = "cand_c77325cc680c5bb000b1a38e11fc7a8d"

COUNT_FIELDS = {
    "direct_confirmation_assessments": "DIRECT_CONFIRMATION",
    "original_claim_sources": "ORIGINAL_CLAIM",
    "related_but_not_confirming_sources": "RELATED_BUT_NOT_CONFIRMING",
    "unrelated_sources": "UNRELATED",
    "contradictory_sources": "CONTRADICTORY",
}


def _post():
    post = {
        "candidate_id": CANDIDATE_ID,
        "author": "@alice",
        "text": "A captured claim that needs independent verification.",
        "research_status": "COMPLETED",
    }
    post["candidate_claim_sha256"] = (
        candidate_store.candidate_claim_sha256(post)
    )
    return post


def _research(source_count=5):
    post = _post()
    sources = []
    for index in range(1, source_count + 1):
        sources.append({
            "title": f"Synthetic source {index}",
            "url": f"https://example{index}.org/post",
            "page_text": "A full readable page about the subject.",
            "search_snippet": "",
            "date_published": "2026-11-24",
            "date_modified": "2026-11-24",
            "freshness": "CURRENT",
        })
    return {
        "status": "completed",
        "candidate_id": CANDIDATE_ID,
        "candidate_claim_sha256": post["candidate_claim_sha256"],
        "topic": "Synthetic research topic",
        "report": {
            "summary": "Synthetic summary.",
            "research_outcome": "CONFIRMED",
        },
        "sources": sources,
    }


def _result(direct=2, related=3, verdict="INSUFFICIENT_EVIDENCE"):
    classifications = (
        ["DIRECT_CONFIRMATION"] * direct
        + ["RELATED_BUT_NOT_CONFIRMING"] * related
    )
    counts = Counter(classifications)
    result = {
        "verdict": verdict,
        "exact_subject_identified": True,
        "source_assessments": [
            {
                "source_number": number,
                "classification": classification,
                "reason": "Synthetic classification reason.",
            }
            for number, classification in enumerate(classifications, 1)
        ],
        "central_claim_supported": False,
        "unsupported_central_claims": ["No independent support."],
        "reason": "Synthetic overall reason.",
    }
    for field, classification in COUNT_FIELDS.items():
        result[field] = counts.get(classification, 0)
    return result


class SourceBindingTests(unittest.TestCase):
    def test_sources_come_from_linked_report_in_order(self):
        research = _research()
        sources = _validate_research_for_candidate(_post(), research)
        self.assertEqual(
            [source["url"] for source in sources],
            [f"https://example{i}.org/post" for i in range(1, 6)],
        )
        prompt = build_prompt(_post(), research)
        for number in range(1, 6):
            self.assertIn(f'"source_number": {number}', prompt)

    def test_foreign_candidate_report_is_rejected_before_prompt(self):
        research = _research()
        research["candidate_id"] = "cand_other"
        with self.assertRaises(ValueError):
            _validate_research_for_candidate(_post(), research)


class PromptInvariantTests(unittest.TestCase):
    def test_prompt_states_count_fields_derive_from_assessments(self):
        prompt = " ".join(build_prompt(_post(), _research()).split())
        for field, classification in COUNT_FIELDS.items():
            self.assertIn(
                f"{field} = count of {classification}", prompt
            )
        self.assertIn(
            "before those assessments are reduced to distinct eligible "
            "publisher domains",
            prompt,
        )
        self.assertIn(
            "CURRENT source with full page text is not automatically a "
            "DIRECT_CONFIRMATION",
            prompt,
        )

    def test_prompt_never_asks_the_model_for_a_publisher_count(self):
        prompt = " ".join(build_prompt(_post(), _research()).split())
        self.assertIn(
            "direct_confirmation_assessments is a count of assessments, "
            "never a count of publishers",
            prompt,
        )
        self.assertIn(
            "never report a publisher count in this response",
            prompt,
        )
        self.assertNotIn(
            '"independent_direct_confirmations"', prompt
        )


class CountValidationTests(unittest.TestCase):
    def test_consistent_counts_pass_without_rewrite(self):
        sources = _research()["sources"]
        result = _result()
        original = copy.deepcopy(result)
        validated = validate_result(result, sources)
        self.assertEqual(validated["verdict"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(
            validated["independent_direct_confirmations"], 2
        )
        self.assertEqual(
            validated["distinct_publisher_confirmations"], 2
        )
        for field in COUNT_FIELDS:
            self.assertEqual(validated[field], original[field])
        self.assertEqual(
            [
                item["classification"]
                for item in validated["source_assessments"]
            ],
            [
                item["classification"]
                for item in original["source_assessments"]
            ],
        )

    def test_assessment_count_and_publisher_count_stay_separate(self):
        # Two DIRECT_CONFIRMATION assessments from one publisher are two
        # assessments but only one independent confirmation.
        research = _research(source_count=2)
        research["sources"][1]["url"] = "https://news.example1.org/post"
        sources = research["sources"]
        result = _result(direct=2, related=0)

        validated = validate_result(result, sources)

        self.assertEqual(validated["direct_confirmation_assessments"], 2)
        self.assertEqual(validated["independent_direct_confirmations"], 1)
        self.assertEqual(validated["distinct_publisher_confirmations"], 1)
        self.assertEqual(validated["reported_direct_confirmations"], 2)

    def test_revalidation_is_idempotent_with_duplicate_publishers(self):
        research = _research(source_count=2)
        research["sources"][1]["url"] = "https://news.example1.org/post"
        sources = research["sources"]
        result = _result(direct=2, related=0)

        first = validate_result(result, sources)
        first_snapshot = copy.deepcopy(first)
        second = validate_result(first, sources)

        self.assertEqual(second["verdict"], first["verdict"])
        self.assertEqual(
            second["direct_confirmation_assessments"],
            first["direct_confirmation_assessments"],
        )
        self.assertEqual(
            second["independent_direct_confirmations"],
            first["independent_direct_confirmations"],
        )
        self.assertEqual(
            second["distinct_publisher_confirmations"],
            first["distinct_publisher_confirmations"],
        )
        self.assertEqual(
            first_snapshot["source_assessments"],
            second["source_assessments"],
        )

    def test_legacy_model_count_field_is_still_accepted(self):
        # Reports produced before the schema split reported the assessment
        # count as independent_direct_confirmations.
        sources = _research()["sources"]
        result = _result()
        result["independent_direct_confirmations"] = result.pop(
            "direct_confirmation_assessments"
        )

        validated = validate_result(result, sources)

        self.assertEqual(validated["direct_confirmation_assessments"], 2)
        self.assertEqual(validated["independent_direct_confirmations"], 2)

    def test_canonical_inconsistent_direct_count_fails_closed(self):
        # The observed failure: model reported 4 direct confirmations while
        # only 2 assessments were classified DIRECT_CONFIRMATION.
        result = _result(direct=2, related=3)
        result["direct_confirmation_assessments"] = 4
        result["verdict"] = "VERIFIED_FOR_CONTENT"
        original = copy.deepcopy(result)
        with self.assertRaises(ValueError) as caught:
            validate_result(result, _research()["sources"])
        message = str(caught.exception)
        self.assertIn(
            "Source count mismatch: direct_confirmation_assessments", message
        )
        self.assertIn("reported 4", message)
        self.assertIn("assessments contain 2", message)
        self.assertEqual(result, original)

    def test_every_count_field_is_cross_checked(self):
        sources = _research()["sources"]
        for field, _classification in COUNT_FIELDS.items():
            with self.subTest(field=field):
                result = _result()
                result[field] += 1
                with self.assertRaises(ValueError) as caught:
                    validate_result(result, sources)
                self.assertIn(f"Source count mismatch: {field}", str(caught.exception))

    def test_invalid_classification_still_rejected(self):
        result = _result()
        result["source_assessments"][0]["classification"] = "MAYBE_CONFIRMING"
        with self.assertRaises(ValueError) as caught:
            validate_result(result, _research()["sources"])
        self.assertIn("Invalid source classification", str(caught.exception))

    def test_incomplete_assessment_numbering_still_rejected(self):
        result = _result()
        result["source_assessments"].pop()
        with self.assertRaises(ValueError) as caught:
            validate_result(result, _research()["sources"])
        self.assertIn("Not every source was assessed", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
