"""Research/evidence integrity regressions.

Focused, hermetic tests for the evidence/research remediation:

* verified facts must be anchored to a source index and an exact quote that
  occurs in that source (no heuristic token-overlap "verification");
* relative research-report paths resolve under the project BASE_DIR and
  never escape it;
* completed legacy research/evidence is only skipped while every new
  claim/report/evidence binding still validates, and stale bindings are
  cleared when research fails;
* re-validating a stored evidence result is idempotent, including when two
  direct confirmations share one publisher domain.

No network calls, no device calls, and no production state writes.
"""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import candidate_store
import post_detector
import research.research_agent as research_agent
import research.research_coordinator as coordinator
from research.evidence_verifier import (
    validate_evidence_for_candidate,
    validate_result,
)

SOURCE_TEXT = (
    "On November 24, 2026, the lab published a protein-design result. "
    "In tests, 35 of 322 minibinders bound, a 10.9 percent hit rate."
)
OTHER_SOURCE_TEXT = (
    "A separate publisher described a different protein-design benchmark "
    "without repeating the first publisher's wording."
)


def _sources(hosts=("alpha.example", "beta.example")):
    sources = []
    for index, host in enumerate(hosts, 1):
        sources.append({
            "title": f"Independent source {index}",
            "url": f"https://{host}/article-{index}",
            "publisher_domain": host,
            "date_published": "2026-11-24",
            "date_modified": None,
            "page_text": SOURCE_TEXT if index == 1 else OTHER_SOURCE_TEXT,
            "search_snippet": "",
        })
    return sources


def _model_result(classifications, verdict="VERIFIED_FOR_CONTENT"):
    counts = {name: 0 for name in (
        "DIRECT_CONFIRMATION",
        "ORIGINAL_CLAIM",
        "RELATED_BUT_NOT_CONFIRMING",
        "UNRELATED",
        "CONTRADICTORY",
    )}
    assessments = []
    for number, classification in enumerate(classifications, 1):
        counts[classification] += 1
        assessments.append({
            "source_number": number,
            "classification": classification,
            "reason": "Synthetic classification reason.",
        })
    return {
        "verdict": verdict,
        "exact_subject_identified": True,
        "direct_confirmation_assessments": counts["DIRECT_CONFIRMATION"],
        "original_claim_sources": counts["ORIGINAL_CLAIM"],
        "related_but_not_confirming_sources": (
            counts["RELATED_BUT_NOT_CONFIRMING"]
        ),
        "unrelated_sources": counts["UNRELATED"],
        "contradictory_sources": counts["CONTRADICTORY"],
        "source_assessments": assessments,
        "central_claim_supported": True,
        "unsupported_central_claims": [],
        "unsupported_claims": [],
        "evidence_gaps": [],
        "reason": "Synthetic overall reason.",
    }


class SourceAnchoredFactTests(unittest.TestCase):
    """A verified fact must carry a source index and an exact quote."""

    def test_fact_without_an_exact_quote_is_rejected(self):
        anchored = research_agent.build_source_anchored_facts(
            [{
                "fact": "The lab published a protein-design result.",
                "source_number": 1,
                "quote": "The lab definitely published something important.",
            }],
            _sources(),
        )
        self.assertEqual(anchored, [])

    def test_fact_citing_the_wrong_source_is_rejected(self):
        # The quote belongs to source 1 but the fact cites source 2.
        anchored = research_agent.build_source_anchored_facts(
            [{
                "fact": "The lab published a protein-design result.",
                "source_number": 2,
                "quote": "On November 24, 2026, the lab published a "
                         "protein-design result.",
            }],
            _sources(("alpha.example", "beta.example")),
        )
        self.assertEqual(anchored, [])

    def test_fact_without_a_source_index_is_rejected(self):
        anchored = research_agent.build_source_anchored_facts(
            [{
                "fact": "The lab published a protein-design result.",
                "quote": "On November 24, 2026, the lab published a "
                         "protein-design result.",
            }],
            _sources(),
        )
        self.assertEqual(anchored, [])

    def test_accepted_fact_keeps_its_provenance(self):
        anchored = research_agent.build_source_anchored_facts(
            [{
                "fact": "The lab published a protein-design result.",
                "source_number": 1,
                "quote": "On November 24, 2026, the lab published a "
                         "protein-design result.",
            }],
            _sources(),
        )
        self.assertEqual(len(anchored), 1)
        entry = anchored[0]
        self.assertEqual(entry["source_number"], 1)
        self.assertEqual(entry["source_url"], "https://alpha.example/article-1")
        self.assertEqual(entry["publisher_domain"], "alpha.example")
        self.assertEqual(entry["source_title"], "Independent source 1")
        self.assertEqual(
            entry["supporting_quote"],
            "On November 24, 2026, the lab published a protein-design result.",
        )

    def test_candidate_supplied_fact_is_rejected(self):
        # A fact that only repeats the captured claim is not evidence.
        anchored = research_agent.build_source_anchored_facts(
            [{
                "fact": "The lab published a protein-design result.",
                "source_number": 1,
                "quote": "On November 24, 2026, the lab published a "
                         "protein-design result.",
            }],
            _sources(),
            claim_text="The lab published a protein-design result.",
        )
        self.assertEqual(anchored, [])

    def test_heuristic_overlap_is_not_a_verified_fact(self):
        # The statement shares words and numbers with the source but is not
        # an exact quote, so it can never become a verified fact.
        anchored = research_agent.build_source_anchored_facts(
            [{
                "fact": "35 of 322 minibinders showed binding today.",
                "source_number": 1,
                "quote": "35 of 322 minibinders showed binding today.",
            }],
            _sources(),
        )
        self.assertEqual(anchored, [])

    def test_fact_with_a_number_the_quote_does_not_contain_is_rejected(self):
        # The quote is real, but the statement adds a figure the source never
        # reported.  A supporting quote must support the statement.
        anchored = research_agent.build_source_anchored_facts(
            [{
                "fact": "The lab published a protein-design result with a "
                        "99 percent hit rate.",
                "source_number": 1,
                "quote": "On November 24, 2026, the lab published a "
                         "protein-design result.",
            }],
            _sources(),
        )
        self.assertEqual(anchored, [])

    def test_fact_with_numbers_present_in_the_quote_is_kept(self):
        anchored = research_agent.build_source_anchored_facts(
            [{
                "fact": "35 of 322 minibinders bound.",
                "source_number": 1,
                "quote": "In tests, 35 of 322 minibinders bound, a 10.9 "
                         "percent hit rate.",
            }],
            _sources(),
        )
        self.assertEqual(len(anchored), 1)

    def test_source_facts_section_is_parsed_and_broken_lines_ignored(self):
        summary = (
            "KEY FINDINGS:\n- A finding.\n\n"
            "SOURCE FACTS:\n"
            '{"fact": "The lab published a protein-design result.", '
            '"source_number": 1, "quote": "On November 24, 2026, the lab '
            'published a protein-design result."}\n'
            "this line is not json\n"
            "\n"
            "UNCERTAINTIES:\n- More replication is needed.\n"
        )
        parsed = research_agent.extract_source_facts(summary)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["source_number"], 1)


class ReportPathResolutionTests(unittest.TestCase):
    """Relative report paths resolve under BASE_DIR and never escape it."""

    def test_relative_path_resolves_under_base_dir(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            target = base / "output" / "research" / "report.json"
            target.parent.mkdir(parents=True)
            target.write_text("{}", encoding="utf-8")

            resolved = research_agent.resolve_research_report_path(
                "output/research/report.json", base_dir=base
            )
            self.assertEqual(resolved, target.resolve())

    def test_relative_path_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            outside = base.parent / "escaped_report.json"
            with self.assertRaises(ValueError):
                research_agent.resolve_research_report_path(
                    "../escaped_report.json", base_dir=base
                )

    def test_symlinked_report_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            real = base / "real_report.json"
            real.write_text("{}", encoding="utf-8")
            link = base / "link_report.json"
            try:
                os.symlink(real, link)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are not supported here")

            with self.assertRaises(ValueError):
                research_agent.resolve_research_report_path(
                    str(link), base_dir=base
                )


class EvidenceGateIdempotencyTests(unittest.TestCase):
    """Re-validating a stored evidence result must be idempotent."""

    def _candidate(self, root, hosts):
        sources = _sources(hosts)
        post = {
            "candidate_id": "cand_round_trip",
            "author": "@tester",
            "text": "A lab published a protein-design result.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
            "research_status": "COMPLETED",
            "research_candidate_id": "cand_round_trip",
            "evidence_verification_status": "COMPLETED",
            "validation_status": "VALID",
            "completeness": "COMPLETE",
        }
        post["candidate_claim_sha256"] = (
            candidate_store.candidate_claim_sha256(post)
        )
        research = {
            "candidate_id": "cand_round_trip",
            "candidate_claim_sha256": post["candidate_claim_sha256"],
            "status": "completed",
            "report": {"summary": "Synthetic summary."},
            "sources": sources,
        }
        report_path = root / "research.json"
        report_bytes = json.dumps(research).encode("utf-8")
        report_path.write_bytes(report_bytes)
        digest = hashlib.sha256(report_bytes).hexdigest()
        post["research_report"] = str(report_path)
        post["research_report_sha256"] = digest

        verification = validate_result(
            _model_result(["DIRECT_CONFIRMATION"] * len(sources)), sources
        )
        verification["candidate_claim_sha256"] = post["candidate_claim_sha256"]
        verification["research_report_sha256"] = digest
        post["evidence_verification"] = verification
        post["evidence_verdict"] = verification["verdict"]
        return post

    def test_round_trip_with_two_publishers_stays_verified(self):
        with tempfile.TemporaryDirectory() as temp:
            post = self._candidate(Path(temp), ("alpha.example", "beta.example"))
            result = validate_evidence_for_candidate(post)
            self.assertTrue(result["ok"], result["reasons"])

    def test_round_trip_with_duplicate_publishers_is_not_malformed(self):
        # Two assessments from one publisher are one independent confirmation.
        # The stored result must still re-validate cleanly instead of
        # failing with a source count mismatch.
        with tempfile.TemporaryDirectory() as temp:
            post = self._candidate(
                Path(temp), ("alpha.example", "news.alpha.example")
            )
            stored = post["evidence_verification"]
            self.assertEqual(stored["direct_confirmation_assessments"], 2)
            self.assertEqual(stored["independent_direct_confirmations"], 1)
            self.assertEqual(stored["distinct_publisher_confirmations"], 1)

            result = validate_evidence_for_candidate(post)
            self.assertFalse(result["ok"])
            self.assertNotEqual(result["error_code"], "EVIDENCE_REPORT_MALFORMED")
            self.assertEqual(result["error_code"], "EVIDENCE_NOT_VERIFIED")


class StoredFactValidationTests(unittest.TestCase):
    """A stored verification may not smuggle in an unsupported fact."""

    def test_stored_fact_with_an_unsupported_number_fails_closed(self):
        sources = _sources(("alpha.example", "beta.example"))
        result = _model_result(["DIRECT_CONFIRMATION", "DIRECT_CONFIRMATION"])
        result["verified_facts"] = [{
            "fact": "The lab published a protein-design result with a "
                    "99 percent hit rate.",
            "supporting_quote": "On November 24, 2026, the lab published a "
                                "protein-design result.",
            "source_number": 1,
        }]

        with self.assertRaises(ValueError) as caught:
            validate_result(result, sources)

        self.assertIn("does not contain", str(caught.exception))


class ExtractionStateTests(unittest.TestCase):
    """The extraction gate requires an explicit COMPLETE post."""

    def test_missing_completeness_is_not_valid(self):
        record = {
            "author_handle": "@alice",
            "author_name": "Alice",
            "text": "A new AI model was released with benchmark results.",
            "completeness": None,
            "extraction_source": "hierarchy",
            "engagement": {},
            "screen_region": {"top": 100, "bottom": 400},
            "screenshot_sha256": "a" * 64,
        }
        validation = post_detector.validate_post_record(record)
        self.assertNotEqual(validation["validation_status"], "VALID")

    def test_complete_record_is_valid(self):
        record = {
            "author_handle": "@alice",
            "author_name": "Alice",
            "text": "A new AI model was released with benchmark results.",
            "completeness": "COMPLETE",
            "extraction_source": "hierarchy",
            "engagement": {},
            "screen_region": {"top": 100, "bottom": 400},
            "screenshot_sha256": "a" * 64,
        }
        validation = post_detector.validate_post_record(record)
        self.assertEqual(validation["validation_status"], "VALID")


class CoordinatorBindingTests(unittest.TestCase):
    """Completed research is only skipped while its bindings validate."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base = Path(self.temp_dir.name)
        self.candidate_file = self.base / "captured_posts.json"
        self.report_file = self.base / "research_report.json"
        self.patcher = mock.patch.object(
            coordinator, "CANDIDATE_FILE", self.candidate_file
        )
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        self.temp_dir.cleanup()

    def _candidate(self, **overrides):
        post = {
            "candidate_id": "cand_bindings",
            "author": "@a",
            "text": "A relevant AI claim needing checking.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
        }
        post.update(overrides)
        return post

    def _write_report(self, post, status="completed"):
        self.report_file.write_text(
            json.dumps({
                "candidate_id": post["candidate_id"],
                "candidate_claim_sha256": (
                    candidate_store.candidate_claim_sha256(post)
                ),
                "status": status,
                "report": {"summary": "Synthetic summary."},
                "sources": [{"url": "https://example.org/source"}],
            }),
            encoding="utf-8",
        )
        return hashlib.sha256(
            self.report_file.read_bytes()
        ).hexdigest()

    def _stored(self, posts):
        self.candidate_file.write_text(json.dumps(posts), encoding="utf-8")

    def _read(self):
        return json.loads(self.candidate_file.read_text(encoding="utf-8"))

    def test_valid_bindings_are_skipped(self):
        post = self._candidate(
            research_status="COMPLETED",
            research_candidate_id="cand_bindings",
        )
        post["candidate_claim_sha256"] = (
            candidate_store.candidate_claim_sha256(post)
        )
        digest = self._write_report(post)
        post.update({
            "research_report": str(self.report_file),
            "research_report_sha256": digest,
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
            "evidence_verification": {
                "verdict": "VERIFIED_FOR_CONTENT",
                "candidate_claim_sha256": post["candidate_claim_sha256"],
                "research_report_sha256": digest,
            },
        })
        self._stored([post])

        with mock.patch.object(
            coordinator, "research_topic"
        ) as research_topic:
            coordinator.research_candidates()

        research_topic.assert_not_called()
        saved = self._read()[0]
        self.assertEqual(saved["research_status"], "COMPLETED")
        self.assertEqual(saved["research_report_sha256"], digest)
        self.assertEqual(saved["evidence_verdict"], "VERIFIED_FOR_CONTENT")

    def test_missing_report_is_stale_and_research_runs_again(self):
        post = self._candidate(
            research_status="COMPLETED",
            research_candidate_id="cand_bindings",
        )
        post["candidate_claim_sha256"] = (
            candidate_store.candidate_claim_sha256(post)
        )
        digest = self._write_report(post)
        post.update({
            "research_report": str(self.base / "deleted_report.json"),
            "research_report_sha256": digest,
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
            "evidence_verification": {
                "verdict": "VERIFIED_FOR_CONTENT",
                "candidate_claim_sha256": post["candidate_claim_sha256"],
                "research_report_sha256": digest,
            },
        })
        self._stored([post])

        with mock.patch.object(
            coordinator,
            "research_topic",
            return_value=({"summary": "Synthetic summary."}, self.report_file),
        ) as research_topic:
            coordinator.research_candidates()

        research_topic.assert_called_once()
        saved = self._read()[0]
        self.assertEqual(saved["research_status"], "COMPLETED")
        self.assertEqual(saved["research_report"], str(self.report_file))
        # The stale evidence binding is cleared with the stale report.
        self.assertNotIn("evidence_verification", saved)
        self.assertNotIn("evidence_verdict", saved)
        self.assertNotIn("evidence_verification_status", saved)

    def test_stale_evidence_binding_is_cleared_without_re_research(self):
        post = self._candidate(
            research_status="COMPLETED",
            research_candidate_id="cand_bindings",
        )
        post["candidate_claim_sha256"] = (
            candidate_store.candidate_claim_sha256(post)
        )
        digest = self._write_report(post)
        post.update({
            "research_report": str(self.report_file),
            "research_report_sha256": digest,
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
            "evidence_verification": {
                "verdict": "VERIFIED_FOR_CONTENT",
                "candidate_claim_sha256": post["candidate_claim_sha256"],
                # Stale: the evidence belongs to an older report revision.
                "research_report_sha256": "0" * 64,
            },
        })
        self._stored([post])

        with mock.patch.object(
            coordinator, "research_topic"
        ) as research_topic:
            coordinator.research_candidates()

        research_topic.assert_not_called()
        saved = self._read()[0]
        self.assertEqual(saved["research_status"], "COMPLETED")
        self.assertEqual(saved["research_report_sha256"], digest)
        self.assertNotIn("evidence_verification", saved)
        self.assertNotIn("evidence_verdict", saved)
        self.assertNotIn("evidence_verification_status", saved)

    def test_stale_report_clears_completed_evidence_before_the_rerun(self):
        # A completed verification is bound to one report revision.  When that
        # revision is gone the evidence binding is stale too, so it is
        # cleared even though its own claim digest still matches.
        post = self._candidate(
            research_status="COMPLETED",
            research_candidate_id="cand_bindings",
        )
        post["candidate_claim_sha256"] = (
            candidate_store.candidate_claim_sha256(post)
        )
        digest = self._write_report(post)
        post.update({
            "research_report": str(self.base / "deleted_report.json"),
            "research_report_sha256": digest,
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
            "evidence_verification": {
                "verdict": "VERIFIED_FOR_CONTENT",
                "candidate_claim_sha256": post["candidate_claim_sha256"],
                "research_report_sha256": digest,
            },
        })
        self._stored([post])

        with mock.patch.object(
            coordinator,
            "research_topic",
            side_effect=RuntimeError("research backend unavailable"),
        ):
            coordinator.research_candidates()

        saved = self._read()[0]
        self.assertEqual(saved["research_status"], "RESEARCH_ERROR")
        for field in (
            "research_report",
            "research_report_sha256",
            "research_candidate_id",
            "research_sources_count",
            "evidence_verification",
            "evidence_verdict",
            "evidence_verification_status",
        ):
            self.assertNotIn(field, saved)

    def test_failed_research_clears_stale_bindings(self):
        # A candidate that still carries bindings from an earlier attempt
        # must not keep them when the new research fails.
        post = self._candidate(
            research_status="PENDING",
            research_candidate_id="cand_bindings",
            research_sources_count=1,
        )
        post["candidate_claim_sha256"] = (
            candidate_store.candidate_claim_sha256(post)
        )
        digest = self._write_report(post)
        post.update({
            "research_report": str(self.report_file),
            "research_report_sha256": digest,
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
            "evidence_verification": {
                "verdict": "VERIFIED_FOR_CONTENT",
                "candidate_claim_sha256": post["candidate_claim_sha256"],
                "research_report_sha256": digest,
            },
        })
        self._stored([post])

        with mock.patch.object(
            coordinator,
            "research_topic",
            side_effect=RuntimeError("research backend unavailable"),
        ):
            coordinator.research_candidates()

        saved = self._read()[0]
        self.assertEqual(saved["research_status"], "RESEARCH_ERROR")
        for field in (
            "research_report",
            "research_report_sha256",
            "research_candidate_id",
            "research_sources_count",
            "evidence_verification",
            "evidence_verdict",
            "evidence_verification_status",
        ):
            self.assertNotIn(field, saved)


if __name__ == "__main__":
    unittest.main()
