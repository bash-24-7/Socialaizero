"""TDD coverage for three-session production integration seams.

All durable paths are isolated in temporary directories; no live device,
network service or production record is touched.
"""

import hashlib
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from PIL import Image

import automation_policy
import candidate_store
import production_orchestrator as po


class FreshDiscoveryWiringTests(unittest.TestCase):
    def test_discover_capture_runs_fresh_discovery_before_capture(self):
        order = []

        def fake_discover(**kwargs):
            order.append(("fresh", kwargs))
            return {
                "accepted": [{"topic": "A specific AI development"}],
                "rejected": ["generic"],
                "health": [{"source": "official", "ok": True}],
            }

        def fake_session(**kwargs):
            order.append(("capture", kwargs))
            return {
                "status": "COMPLETED",
                "eligible_candidate_ids": ["cand_a"],
                "collection_report": {"collected": 1},
            }

        context = {
            "env": {"SOCIALAI_TEST": "1"},
            "now": "2026-11-29T09:00:00+00:00",
        }
        with mock.patch(
            "fresh_topic_discovery.discover", side_effect=fake_discover
        ), mock.patch(
            "automation_runner.run_automated_session", side_effect=fake_session
        ):
            result = po._discover_capture(context)

        self.assertEqual([name for name, _ in order], ["fresh", "capture"])
        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(result["output_refs"]["eligible_candidate_ids"], ["cand_a"])
        details = result["details"]
        self.assertEqual(details["collection_report"], {"collected": 1})
        self.assertEqual(details["fresh_discovery"]["accepted"], 1)
        self.assertEqual(details["fresh_discovery"]["rejected"], 1)
        self.assertEqual(details["fresh_discovery"]["record_file"],
                         "output/trends/fresh_topics.json")
        self.assertIn("trend_scoring", details)
        self.assertIn("six", details["trend_scoring"].lower())
        self.assertIn("no viral outcome", details["trend_scoring"].lower())


class PublishAccountingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        from publishing import meta_business_suite_publisher as publisher

        records_path = self.root / "publishing_records.json"
        records_path.write_text("[]\n", encoding="utf-8")
        records_patch = mock.patch.object(
            publisher, "PUBLISHING_RECORDS_FILE", records_path
        )
        records_patch.start()
        self.addCleanup(records_patch.stop)
        self.state = po.OrchestratorState(self.root / "state.json")
        shared = self.root / "socialai_cand_a.png"
        Image.new("RGB", (2, 2), "white").save(shared)
        self.shared = shared
        self.shared_sha256 = hashlib.sha256(shared.read_bytes()).hexdigest()
        self.content_path = self.root / "full_content.txt"
        self.content_path.write_text(
            "FACEBOOK CAPTION:\nA verified caption.\n", encoding="utf-8"
        )
        self.candidate = {
            "candidate_id": "cand_a",
            "author": "@synthetic",
            "text": "A verified candidate for publication accounting.",
            "ai_review_status": "APPROVED_FOR_RESEARCH",
            "research_status": "COMPLETED",
            "research_candidate_id": "cand_a",
            "research_sources_count": 2,
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
            "generated_content_path": str(self.content_path),
            "generated_image_path": str(shared),
        }
        claim_digest = candidate_store.bind_candidate_claim(
            self.candidate, require_complete=True
        )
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
        report_path = self.root / "research.json"
        report_bytes = json.dumps(
            {
                "candidate_id": "cand_a",
                "candidate_claim_sha256": claim_digest,
                "status": "completed",
                "report": {
                    "summary": "Two independent current reports support the claim."
                },
                "sources": sources,
            },
            sort_keys=True,
        ).encode("utf-8")
        report_path.write_bytes(report_bytes)
        report_digest = hashlib.sha256(report_bytes).hexdigest()
        self.candidate.update(
            {
                "research_report": str(report_path),
                "research_report_sha256": report_digest,
                "evidence_verification": {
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
                    "reason": (
                        "Two independent current sources directly support the claim."
                    ),
                    "candidate_claim_sha256": claim_digest,
                    "research_report_sha256": report_digest,
                },
            }
        )
        self.store_path = self.root / "captured_posts.json"
        self.store_path.write_text(
            json.dumps([self.candidate]), encoding="utf-8"
        )
        self.store_sha256 = hashlib.sha256(
            self.store_path.read_bytes()
        ).hexdigest()
        caption_patch = mock.patch(
            "publishing.meta_business_suite_caption.select_caption",
            return_value={
                "success": True,
                "error_code": None,
                "caption": "A verified caption.",
            },
        )
        caption_patch.start()
        self.addCleanup(caption_patch.stop)
        self.state.record_stage(
            "cand_a", "export_media", "COMPLETED",
            output_refs={
                "shared_path": str(shared), "filename": shared.name,
                "dimensions": [2, 2],
            },
            output_hashes={"shared_image": self.shared_sha256},
        )
        self.context = {
            "candidate_id": "cand_a",
            "candidate": self.candidate,
            "candidate_file": self.store_path,
            "policy": automation_policy.default_policy(),
            "state": self.state,
            "env": {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
            "now": "2026-11-29T09:00:00+00:00",
        }

    def _publish_with_result(self, publish_result):
        patches = [
            mock.patch("publishing.live_publish_limit.get_reservation", return_value=None),
            mock.patch(
                "publishing.live_caption_preflight.validate_preflight_context",
                return_value={
                    "ok": True,
                    "error_code": None,
                    "checks": [],
                    "candidate_store_sha256": self.store_sha256,
                    "record": self.candidate,
                },
            ),
            mock.patch(
                "publishing.meta_business_suite_publisher.is_published",
                return_value=False,
            ),
            mock.patch(
                "publishing.meta_business_suite_publisher.has_unresolved_attempt",
                return_value=False,
            ),
            mock.patch("automation_scheduler.should_publish", return_value=True),
            mock.patch(
                "publishing.meta_business_suite_publisher.publish_candidate",
                return_value=publish_result,
            ),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        return po._publish(self.context)

    def test_definite_failure_refunds_the_tentative_slot(self):
        result = self._publish_with_result({
            "status": "FAILED", "success": False, "error_code": "TAP_FAILED",
            "publish_attempted": False,
        })
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(self.state.daily_usage("2026-11-29"), {})

    def test_skipped_attempt_refunds_the_tentative_slot(self):
        result = self._publish_with_result({
            "status": "SKIPPED", "success": False, "publish_attempted": False,
        })
        self.assertEqual(result["status"], "SKIPPED")
        self.assertEqual(self.state.daily_usage("2026-11-29"), {})

    def test_uncertain_publication_keeps_the_slot_fail_closed(self):
        result = self._publish_with_result({
            "status": "PUBLISH_RESULT_UNCERTAIN", "success": False,
            "error_code": "PUBLISH_RECONCILIATION_REQUIRED",
            "publish_attempted": True,
        })
        self.assertEqual(result["status"], "PUBLISH_RESULT_UNCERTAIN")
        self.assertEqual(self.state.daily_usage("2026-11-29")["posts"], 1)

    def test_successful_publication_keeps_the_slot(self):
        result = self._publish_with_result({
            "status": "PUBLISHED", "success": True,
        })
        self.assertEqual(result["status"], "PUBLISHED")
        self.assertEqual(self.state.daily_usage("2026-11-29")["posts"], 1)


if __name__ == "__main__":
    unittest.main()
