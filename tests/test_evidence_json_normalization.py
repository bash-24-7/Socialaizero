"""Regression tests for evidence-verifier JSON response hardening.

No network calls. State-changing tests use isolated temporary stores.
The original failed response was not retained by the earlier probe, so the
primary fixture reproduces its exact failure mode (an unescaped control
character inside a JSON string reported as "Invalid control character at").
"""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ai.gemini_client as gc
import candidate_store
import research.evidence_verifier as ev
from ai.content_approval import check_content_approval
from research.evidence_verifier import (
    LAST_PARSE_DIAGNOSTICS,
    _escape_unescaped_control_chars,
    extract_json,
    validate_result,
)

CANDIDATE_ID = "cand_c77325cc680c5bb000b1a38e11fc7a8d"


def _evidence_result():
    return {
        "verdict": "INSUFFICIENT_EVIDENCE",
        "exact_subject_identified": True,
        "independent_direct_confirmations": 0,
        "original_claim_sources": 1,
        "related_but_not_confirming_sources": 0,
        "unrelated_sources": 0,
        "contradictory_sources": 0,
        "source_assessments": [
            {"source_number": 1, "classification": "ORIGINAL_CLAIM"},
        ],
        "central_claim_supported": False,
        "unsupported_central_claims": ["No independent confirmation"],
        "reason": "Only the original post supports the claim.",
    }


def _source():
    return {
        "url": "https://example.org/original-post",
        "title": "Original post",
        "page_text": "Original claim text.",
        "search_snippet": "Original claim text.",
        "date_published": "2026-11-25",
        "date_modified": None,
        "freshness": "CURRENT",
    }


def _raw_with_literal_control_char(result):
    """Serialize, then inject one real newline inside the reason string."""
    raw = json.dumps(result, indent=2, ensure_ascii=False)
    return raw.replace("\\n", "\n", 1)


class StrictParseFirstTests(unittest.TestCase):
    def test_clean_json_parses_without_normalization(self):
        raw = json.dumps(_evidence_result(), indent=2)
        parsed = extract_json(raw)
        self.assertEqual(parsed, _evidence_result())
        self.assertEqual(
            LAST_PARSE_DIAGNOSTICS["control_characters_escaped"], 0
        )
        self.assertIsNone(LAST_PARSE_DIAGNOSTICS["normalized_json"])
        self.assertEqual(LAST_PARSE_DIAGNOSTICS["raw_response"], raw)

    def test_fenced_json_still_supported(self):
        raw = "```json\n" + json.dumps({"ok": True}) + "\n```"
        self.assertEqual(extract_json(raw), {"ok": True})

    def test_existing_escape_sequences_not_double_escaped(self):
        raw = '{"reason": "first\\nsecond\\tsize"}'
        parsed = extract_json(raw)
        self.assertEqual(parsed["reason"], "first\nsecond\tsize")
        self.assertEqual(
            LAST_PARSE_DIAGNOSTICS["control_characters_escaped"], 0
        )

    def test_non_object_json_rejected(self):
        with self.assertRaises(ValueError):
            extract_json("[1, 2, 3]")
        with self.assertRaises(ValueError):
            extract_json("no json here")


class InvalidControlCharacterTests(unittest.TestCase):
    def test_synthetic_reproduction_matches_observed_failure(self):
        result = _evidence_result()
        result["reason"] = "x" * 380 + "\n" + "only the original post"
        raw = _raw_with_literal_control_char(result)
        with self.assertRaises(json.JSONDecodeError) as caught:
            json.loads(raw)
        self.assertEqual(caught.exception.msg, "Invalid control character at")

        parsed = extract_json(raw)
        self.assertEqual(parsed, result)
        self.assertEqual(LAST_PARSE_DIAGNOSTICS["raw_response"], raw)
        self.assertEqual(
            LAST_PARSE_DIAGNOSTICS["control_characters_escaped"], 1
        )
        self.assertIn("\\n", LAST_PARSE_DIAGNOSTICS["normalized_json"])
        validated = validate_result(parsed, [_source()])
        self.assertEqual(validated["verdict"], "INSUFFICIENT_EVIDENCE")

    def test_structural_characters_outside_strings_are_untouched(self):
        original = '{\n  "reason": "clean",\n  "n": 1\n}'
        normalized, count = _escape_unescaped_control_chars(original)
        self.assertEqual(normalized, original)
        self.assertEqual(count, 0)

    def test_multiple_control_characters_all_escaped(self):
        raw = '{"a": "x\ty\rz", "b": "line1\nline2"}'
        parsed = extract_json(raw)
        self.assertEqual(parsed["a"], "x\ty\rz")
        self.assertEqual(parsed["b"], "line1\nline2")
        self.assertEqual(
            LAST_PARSE_DIAGNOSTICS["control_characters_escaped"], 3
        )

    def test_truncated_json_rejected(self):
        raw = '{"verdict": "INSUFFICIENT_EVIDENCE", "n": 1'
        with self.assertRaises(ValueError) as caught:
            extract_json(raw)
        self.assertIsNone(LAST_PARSE_DIAGNOSTICS["normalized_json"])

    def test_other_json_error_is_not_normalized(self):
        raw = '{"verdict": "INSUFFICIENT_EVIDENCE",}'
        with self.assertRaises(json.JSONDecodeError) as caught:
            extract_json(raw)
        self.assertNotEqual(caught.exception.msg, "Invalid control character at")
        self.assertIsNone(LAST_PARSE_DIAGNOSTICS["normalized_json"])
        self.assertEqual(
            LAST_PARSE_DIAGNOSTICS["control_characters_escaped"], 0
        )

    def test_still_invalid_after_normalization_is_rejected(self):
        # A real control character plus a trailing comma: escaping the
        # control character cannot rescue the structurally invalid object.
        raw = '{"reason": "bad\nvalue",}'
        with self.assertRaises(ValueError) as caught:
            extract_json(raw)
        self.assertTrue(
            LAST_PARSE_DIAGNOSTICS["error"].startswith(
                "Normalized JSON still invalid:"
            )
        )
        self.assertGreaterEqual(
            LAST_PARSE_DIAGNOSTICS["control_characters_escaped"], 1
        )


class ValidationNeverFabricatesTests(unittest.TestCase):
    def test_invalid_verdict_and_types_rejected_by_validate_result(self):
        sources = [_source()]
        bad_verdict = _evidence_result()
        bad_verdict["verdict"] = "APPROVED_EVERYTHING"
        with self.assertRaises(ValueError):
            validate_result(bad_verdict, sources)

        bad_type = _evidence_result()
        bad_type["independent_direct_confirmations"] = True
        with self.assertRaises(ValueError):
            validate_result(bad_type, sources)

        missing = _evidence_result()
        del missing["source_assessments"]
        with self.assertRaises(ValueError):
            validate_result(missing, sources)

    def test_malformed_verifier_response_never_approves_in_temp_store(self):
        bad = _evidence_result()
        bad["verdict"] = "APPROVED_EVERYTHING"
        bad["reason"] = "malformed\nverdict"
        raw = _raw_with_literal_control_char(bad)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = root / "captured_posts.json"
            report = root / "report.json"
            target = {
                "candidate_id": CANDIDATE_ID,
                "author": "@alice",
                "text": "A relevant AI topic that needs verification.",
                "ai_review_status": "NEEDS_VERIFICATION",
                "ai_review": {"status": "NEEDS_VERIFICATION"},
                "research_status": "COMPLETED",
                "research_candidate_id": CANDIDATE_ID,
            }
            claim_digest = candidate_store.bind_candidate_claim(
                target,
                require_complete=True,
            )
            report_bytes = json.dumps(
                {
                    "status": "completed",
                    "candidate_id": CANDIDATE_ID,
                    "candidate_claim_sha256": claim_digest,
                    "report": {
                        "summary": "Synthetic summary.",
                        "research_outcome": "CONFIRMED",
                    },
                    "sources": [_source()],
                }
            ).encode("utf-8")
            report.write_bytes(report_bytes)
            report_digest = hashlib.sha256(report_bytes).hexdigest()
            target.update({
                "candidate_claim_sha256": claim_digest,
                "research_report": str(report),
                "research_report_sha256": report_digest,
            })
            other = {
                "candidate_id": "cand_other",
                "text": "An unrelated candidate.",
                "ai_review_status": "PENDING",
            }
            store.write_text(
                json.dumps([target, other], indent=2, ensure_ascii=False),
                encoding="utf-8",
            )

            def blocked(*args, **kwargs):
                raise AssertionError("External call blocked in normalization test.")

            with mock.patch.object(ev, "CANDIDATE_FILE", store), \
                 mock.patch.object(ev, "ask_gemini", return_value=raw) as ask, \
                 mock.patch.object(gc.requests, "post", blocked):
                ev.run_verification()

            self.assertEqual(ask.call_count, 1)
            saved = json.loads(store.read_text(encoding="utf-8"))
            self.assertEqual(len(saved), 2)
            self.assertEqual(saved[1], other)
            self.assertEqual(
                saved[0]["evidence_verification_status"], "ERROR"
            )
            self.assertIsNone(saved[0].get("evidence_verdict"))
            self.assertNotIn("evidence_verification", saved[0])
            self.assertEqual(
                check_content_approval(saved[0])["status"], "BLOCKED"
            )

    def test_targeted_verification_does_not_modify_other_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = root / "captured_posts.json"
            report = root / "report.json"
            report_bytes = json.dumps({
                "status": "completed",
                "candidate_id": "cand_a",
                "report": {"summary": "Synthetic summary."},
                "sources": [_source()],
            }).encode("utf-8")
            report.write_bytes(report_bytes)
            report_digest = hashlib.sha256(report_bytes).hexdigest()
            store.write_text(
                json.dumps([
                    {
                        "candidate_id": "cand_a",
                        "text": "A verified candidate.",
                        "research_status": "COMPLETED",
                        "research_report": str(report),
                        "research_report_sha256": report_digest,
                    },
                    {
                        "candidate_id": "cand_b",
                        "text": "Another verified candidate.",
                        "research_status": "COMPLETED",
                    },
                ]),
                encoding="utf-8",
            )
            with mock.patch.object(ev, "CANDIDATE_FILE", store), \
                 mock.patch.object(
                     ev,
                     "verify_candidate",
                     return_value={
                         "verdict": "VERIFIED_FOR_CONTENT",
                         "reason": "Synthetic verification.",
                         "research_report_sha256": report_digest,
                     },
                 ) as verify:
                ev.run_verification(target_candidate_id="cand_a")

            verify.assert_called_once()
            saved = json.loads(store.read_text(encoding="utf-8"))
            self.assertEqual(
                saved[0]["evidence_verification_status"], "COMPLETED"
            )
            self.assertNotIn("evidence_verification_status", saved[1])
