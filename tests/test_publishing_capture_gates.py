"""Publishing safety gates for new X-capture completeness/stitch fields.

READ-ONLY specialist review test file. All tests are hermetic: synthetic
candidates, temp directories, no device calls, no reservations consumed, no
production records/candidate files written, no HTTP.

All tests are GREEN. They pin the implemented fail-closed behaviour in
``publishing/meta_business_suite_publisher.py:check_eligibility`` and
``publishing/publish_manager.py:publish_candidate``. Missing capture fields
fail closed as well.

Stable error codes asserted below:
    CANDIDATE_STITCH_UNVERIFIED  - stitch_status == STITCH_UNVERIFIED
    CANDIDATE_CAPTURE_INCOMPLETE - capture_status in
                                   {TRUNCATED, NEEDS_REVIEW, CAPTURE_FAILED}
                                   or an unrecognized/missing capture_status
"""

import hashlib
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from PIL import Image

import candidate_store
import publishing.meta_business_suite_attachment as attachment
import publishing.meta_business_suite_caption as caption_mod
import publishing.meta_business_suite_publisher as publisher
import publishing.publish_manager as publish_manager
from publishing import dry_run_guard, live_publish_limit
from research.evidence_verifier import validate_evidence_for_candidate


# Proposed codes for the gates that do not exist yet (see module docstring).
EXPECTED_STITCH_BLOCK_CODE = "CANDIDATE_STITCH_UNVERIFIED"
EXPECTED_CAPTURE_BLOCK_CODE = "CANDIDATE_CAPTURE_INCOMPLETE"

BAD_CAPTURE_STATUSES = ("TRUNCATED", "NEEDS_REVIEW", "CAPTURE_FAILED")
GOOD_CAPTURE_STATUSES = (
    "CAPTURE_COMPLETE_SINGLE_SCREEN",
    "CAPTURE_COMPLETE_MULTISCREEN",
    "CAPTURE_COMPLETE_VERIFIED",
)


# A caption that satisfies the mandatory final-caption quality gate:
# a specific hook, readable paragraphs, one interaction prompt and exactly
# five relevant hashtags.
COMPLIANT_CAPTION = (
    "Researchers tested a machine learning model on hard mazes during an AI "
    "benchmark study.\n\n"
    "The software engineering team described the experiment setup and the "
    "limits of the published result.\n\n"
    "The authors stated the limits clearly and did not claim a broader "
    "result.\n\n"
    "What would you test next?"
)

FIVE_HASHTAGS = (
    "#MachineLearning #ArtificialIntelligence #SoftwareEngineering "
    "#TechResearch #AIExperiment"
)


class HermeticPublishingMixin:
    """Temp-dir isolation for every path the publishing gates touch."""

    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.records_file = (
            self.root / "output" / "publishing" / "publishing_records.json"
        )
        self.records_file.parent.mkdir(parents=True, exist_ok=True)

        patchers = [
            mock.patch.object(
                publisher, "PUBLISHING_RECORDS_FILE", self.records_file
            ),
            mock.patch.object(caption_mod, "BASE_DIR", self.root),
            mock.patch.object(
                caption_mod, "CONTENT_OUTPUT_DIR", self.root / "output" / "content"
            ),
            mock.patch.object(attachment, "BASE_DIR", self.root),
            mock.patch.object(
                attachment, "CONTENT_OUTPUT_DIR", self.root / "output" / "content"
            ),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        # Eligibility checks are config-independent, but keep a would-be live
        # configuration so an accidental config refusal cannot mask a gate.
        env = mock.patch.dict(
            os.environ, {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"}
        )
        env.start()
        self.addCleanup(env.stop)

    def _verification(self, candidate_id, claim_digest):
        """Write a claim-bound research report and return its evidence block."""
        today = date.today().isoformat()
        sources = [
            {
                "url": "https://alpha.example/news/a",
                "title": "Independent report A",
                "date_published": today,
                "page_text": "A detailed current report about the candidate topic.",
            },
            {
                "url": "https://beta.example/news/b",
                "title": "Independent report B",
                "date_published": today,
                "page_text": "A second detailed current report confirming the topic.",
            },
        ]
        report_path = self.root / f"research_{candidate_id}.json"
        report_bytes = json.dumps(
            {
                "candidate_id": candidate_id,
                "candidate_claim_sha256": claim_digest,
                "status": "completed",
                "topic": "A synthetic AI safety topic.",
                "report": {
                    "summary": "Two independent current reports support the claim."
                },
                "sources": sources,
            },
            indent=2,
        ).encode("utf-8")
        report_path.write_bytes(report_bytes)
        report_digest = hashlib.sha256(report_bytes).hexdigest()
        verification = {
            "verdict": "VERIFIED_FOR_CONTENT",
            "exact_subject_identified": True,
            "independent_direct_confirmations": 2,
            "original_claim_sources": 0,
            "related_but_not_confirming_sources": 0,
            "unrelated_sources": 0,
            "contradictory_sources": 0,
            "source_assessments": [
                {
                    "source_number": 1,
                    "classification": "DIRECT_CONFIRMATION",
                    "reason": "Current full-page independent confirmation.",
                },
                {
                    "source_number": 2,
                    "classification": "DIRECT_CONFIRMATION",
                    "reason": "Current full-page independent confirmation.",
                },
            ],
            "central_claim_supported": True,
            "unsupported_central_claims": [],
            "unsupported_claims": [],
            "evidence_gaps": [],
            "reason": "Two independent current sources directly support the claim.",
            "candidate_claim_sha256": claim_digest,
            "research_report_sha256": report_digest,
        }
        return str(report_path), verification, report_digest

    def eligible_candidate(self, candidate_id="cand_capture_1", **overrides):
        """Fully eligible candidate; every gate that exists today passes."""
        content_dir = self.root / "output" / "content" / candidate_id
        content_dir.mkdir(parents=True, exist_ok=True)
        content_path = content_dir / "full_content.txt"
        content_path.write_text(
            "FACEBOOK CAPTION:\n" + COMPLIANT_CAPTION + "\n\n"
            "5 HASHTAGS:\n" + FIVE_HASHTAGS + "\n",
            encoding="utf-8",
        )
        image_path = content_dir / "image_12345.png"
        Image.new("RGB", (2, 2), "white").save(image_path)

        candidate = {
            "candidate_id": candidate_id,
            "author": "@synthetic",
            "text": "A synthetic AI safety topic suitable for publishing.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
            "research_status": "COMPLETED",
            "research_candidate_id": candidate_id,
            "research_sources_count": 2,
            "content_generation_status": "COMPLETED",
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
            "generated_content_path": str(content_path),
            "generated_image_path": str(image_path),
            "validation_status": "VALID",
            "completeness": "COMPLETE",
            # Positive capture proof is required; labels alone are not proof.
            "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
            "stitch_status": "STITCH_VERIFIED",
            "capture_evidence": {
                "status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "stitch_status": "STITCH_VERIFIED",
                "review_reasons": [],
            },
        }
        candidate.update(overrides)
        claim_digest = candidate_store.bind_candidate_claim(
            candidate, require_complete=True
        )
        report_path, verification, report_digest = self._verification(
            candidate["candidate_id"], claim_digest
        )
        candidate.update(
            {
                "candidate_claim_sha256": claim_digest,
                "evidence_verification": verification,
                "research_report": report_path,
                "research_report_sha256": report_digest,
            }
        )
        return candidate


class ExistingGateTests(HermeticPublishingMixin, unittest.TestCase):
    """GREEN: gates that already exist in production are really enforced."""

    def test_control_candidate_is_eligible(self):
        """Sanity check: the synthetic fixture really clears every current gate."""
        result = publisher.check_eligibility(self.eligible_candidate())
        self.assertTrue(result["eligible"], result)
        self.assertIn("caption", result)
        self.assertIn("image_path", result)

    def test_completeness_not_complete_is_blocked_by_evidence_gate(self):
        candidate = self.eligible_candidate(completeness="TRUNCATED")
        direct = validate_evidence_for_candidate(candidate)
        self.assertFalse(direct["ok"])
        self.assertEqual(direct["error_code"], "EXTRACTION_INVALID")
        self.assertTrue(any("completeness" in reason.lower() for reason in direct["reasons"]))

        result = publisher.check_eligibility(candidate)
        self.assertFalse(result["eligible"])
        # Truncated posts fail closed at the capture gate now.
        self.assertIn(
            result["error_code"],
            ("CANDIDATE_REJECTED", "CANDIDATE_CAPTURE_INCOMPLETE"),
        )
        if result["error_code"] == "CANDIDATE_REJECTED":
            self.assertTrue(
                any("TRUNCATED" in reason
                    for reason in result["approval"]["reasons"])
            )

    def test_validation_status_not_valid_is_blocked_by_evidence_gate(self):
        candidate = self.eligible_candidate(validation_status="NEEDS_REVIEW")
        direct = validate_evidence_for_candidate(candidate)
        self.assertFalse(direct["ok"])
        self.assertEqual(direct["error_code"], "EXTRACTION_INVALID")
        self.assertTrue(
            any("validation" in reason.lower() for reason in direct["reasons"])
        )

        result = publisher.check_eligibility(candidate)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["error_code"], "CANDIDATE_REJECTED")

    def test_insufficient_evidence_is_blocked(self):
        candidate = self.eligible_candidate(evidence_verdict="INSUFFICIENT_EVIDENCE")
        direct = validate_evidence_for_candidate(candidate)
        self.assertFalse(direct["ok"])
        self.assertEqual(direct["error_code"], "EVIDENCE_NOT_VERIFIED")

        result = publisher.check_eligibility(candidate)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["error_code"], "CANDIDATE_REJECTED")

    def test_duplicate_content_fingerprint_is_blocked(self):
        candidate = self.eligible_candidate()
        first = publisher.check_eligibility(candidate)
        self.assertTrue(first["eligible"], first)
        fingerprint = publisher._content_fingerprint(
            first["caption"], first["image_path"]
        )
        self.assertIsNotNone(fingerprint)

        self.records_file.write_text(
            json.dumps(
                [
                    {
                        "candidate_id": "cand_published_before",
                        "operation": publisher.PUBLISH_OPERATION,
                        "status": publisher.STATUS_PUBLISHED,
                        "content_fingerprint": fingerprint,
                    }
                ],
                indent=2,
            ),
            encoding="utf-8",
        )
        result = publisher.check_eligibility(candidate)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["error_code"], "ALREADY_PUBLISHED_BY_CONTENT")
        self.assertEqual(result["content_fingerprint"], fingerprint)


class DryRunSafetyTests(HermeticPublishingMixin, unittest.TestCase):
    """GREEN: dry-run refuses before records, reservation or device action."""

    def _snapshot_real_state(self):
        """Read-only snapshot of the real production publish state."""
        real_records = (
            Path.home() / "SocialAI-Zero" / "output" / "publishing"
            / "publishing_records.json"
        )
        real_reservation = live_publish_limit.reservation_path_for(real_records)
        snapshot = {}
        for path in (real_records, real_reservation):
            try:
                snapshot[str(path)] = path.read_bytes()
            except OSError:
                snapshot[str(path)] = None
        return snapshot

    def test_dry_run_blocks_publish_flow_before_records_reservation_or_device(self):
        env = mock.patch.dict(
            os.environ,
            {
                "PUBLISHING_ENABLED": "1",
                "PUBLISHING_DRY_RUN": "1",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            },
        )
        env.start()
        self.addCleanup(env.stop)

        real_before = self._snapshot_real_state()

        sentinels = {
            "launch": mock.patch.object(publisher, "launch_meta_business_suite"),
            "hierarchy": mock.patch.object(publisher, "capture_ui_hierarchy"),
            "screenshot": mock.patch.object(attachment, "capture_screenshot"),
            "reserve": mock.patch.object(live_publish_limit, "reserve_live_publish"),
            "record": mock.patch.object(publisher, "_record_publishing"),
        }
        mocks = {name: patcher.start() for name, patcher in sentinels.items()}
        for patcher in sentinels.values():
            self.addCleanup(patcher.stop)

        result = publisher.publish_candidate("cand_capture_dry")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "PUBLISH_BLOCKED_BY_CONFIG")

        # No real publish action of any kind was attempted.
        for name, sentinel in mocks.items():
            sentinel.assert_not_called()

        # No records/reservation were created in the isolated temp dir either.
        self.assertFalse(self.records_file.exists())
        self.assertFalse(
            live_publish_limit.reservation_path_for(self.records_file).exists()
        )

        # The real production records/reservation are byte-for-byte untouched.
        self.assertEqual(self._snapshot_real_state(), real_before)

    def test_dry_run_guard_refuses_every_named_publish_action(self):
        env = {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "1",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        for action in (
            "publish_flow",
            "facebook",
            "instagram",
            "final_publish",
            "publish",
        ):
            with self.subTest(action=action):
                with self.assertRaises(dry_run_guard.PublishingSafetyError):
                    dry_run_guard.assert_publish_action_allowed(
                        action=action, environ=env
                    )

    def test_dry_run_guard_refuses_when_publishing_disabled(self):
        for env in (
            {},
            {
                "PUBLISHING_ENABLED": "0",
                "PUBLISHING_DRY_RUN": "0",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            },
            {
                "PUBLISHING_ENABLED": "maybe",
                "PUBLISHING_DRY_RUN": "0",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            },
        ):
            with self.subTest(env=env):
                self.assertTrue(dry_run_guard.is_dry_run(env))
                with self.assertRaises(dry_run_guard.PublishingSafetyError):
                    dry_run_guard.assert_publish_action_allowed(
                        action="final_publish", environ=env
                    )

    def test_no_stray_publish_action_in_publisher_module(self):
        publisher.assert_no_publishing_actions()


class MissingCaptureFieldTests(HermeticPublishingMixin, unittest.TestCase):
    def test_missing_capture_fields_are_blocked(self):
        candidate = self.eligible_candidate()
        candidate.pop("capture_status", None)
        candidate.pop("stitch_status", None)
        result = publisher.check_eligibility(candidate)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["error_code"], EXPECTED_STITCH_BLOCK_CODE)


class MissingCaptureGateTests(HermeticPublishingMixin, unittest.TestCase):
    """INTENTIONALLY RED until main implements the publishing capture gates.

    Every candidate built here passes all gates that exist today. The only
    reason it must be refused is the new capture field under test. A failure
    in this class is the expected, desired signal of the missing production
    gate -- do not "fix" these tests by weakening their assertions.
    """

    def _assert_blocked(self, candidate, expected_code, field):
        result = publisher.check_eligibility(candidate)
        self.assertFalse(
            result["eligible"],
            f"{field} must block publishing; production accepted it: {result!r}",
        )
        self.assertEqual(result.get("error_code"), expected_code)

    def test_stitch_unverified_blocks_publishing_boundary(self):
        candidate = self.eligible_candidate(stitch_status="STITCH_UNVERIFIED")
        self._assert_blocked(candidate, EXPECTED_STITCH_BLOCK_CODE, "stitch_status")

    def test_stitch_unverified_blocks_direct_http_publisher(self):
        candidate = self.eligible_candidate(stitch_status="STITCH_UNVERIFIED")
        candidate_file = self.root / "output" / "trends" / "captured_posts.json"
        candidate_file.parent.mkdir(parents=True, exist_ok=True)
        candidate_file.write_text("[]", encoding="utf-8")
        with mock.patch.object(
            publish_manager.content_generator, "CANDIDATE_FILE", candidate_file
        ):
            result = publish_manager.publish_candidate(candidate, dry_run=True)
        self.assertEqual(result.get("error_code"), EXPECTED_STITCH_BLOCK_CODE)
        for platform in ("facebook", "instagram"):
            self.assertEqual(result[platform]["status"], "ERROR")

    def test_capture_status_truncated_blocks(self):
        candidate = self.eligible_candidate(capture_status="TRUNCATED")
        self._assert_blocked(candidate, EXPECTED_CAPTURE_BLOCK_CODE, "capture_status=TRUNCATED")

    def test_capture_status_needs_review_blocks(self):
        candidate = self.eligible_candidate(capture_status="NEEDS_REVIEW")
        self._assert_blocked(
            candidate, EXPECTED_CAPTURE_BLOCK_CODE, "capture_status=NEEDS_REVIEW"
        )

    def test_capture_status_capture_failed_blocks(self):
        candidate = self.eligible_candidate(capture_status="CAPTURE_FAILED")
        self._assert_blocked(
            candidate, EXPECTED_CAPTURE_BLOCK_CODE, "capture_status=CAPTURE_FAILED"
        )

    def test_unknown_capture_status_fails_closed(self):
        candidate = self.eligible_candidate(capture_status="SOMETHING_UNEXPECTED")
        self._assert_blocked(
            candidate, EXPECTED_CAPTURE_BLOCK_CODE, "unknown capture_status"
        )

    def test_accepted_capture_states_still_allow_eligibility(self):
        """Guard against an over-broad fix: good states must still publish."""
        for status in GOOD_CAPTURE_STATUSES:
            with self.subTest(status=status):
                candidate = self.eligible_candidate(capture_status=status)
                result = publisher.check_eligibility(candidate)
                self.assertTrue(
                    result["eligible"],
                    f"A verified complete capture must remain publishable: {result!r}",
                )


if __name__ == "__main__":
    unittest.main()
