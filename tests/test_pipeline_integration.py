"""Read-only pipeline integration tests with mocked external dependencies."""

import hashlib
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import ai.content_generator as content_generator
import ai.content_writer as content_writer
import ai.trend_reviewer as trend_reviewer
import candidate_store
import image.image_generator as image_generator
import pipeline_orchestrator as pipeline
import research.research_agent as research_agent
import research.research_coordinator as research_coordinator
import research.evidence_verifier as evidence_verifier
from research.research_agent import save_report


def sample_content():
    return """TREND ANGLE:
AI safety.

AUDIENCE INTEREST:
Developers.

HONEST HOOK:
A safety summary.

FACEBOOK CAPTION:
A safety update.

5 HASHTAGS:
#ai #safety #tech #research

INSTAGRAM CAPTION:
Safety update.

INSTAGRAM VISUAL CONCEPT:
A diagram.

YOUTUBE TITLE:
AI Safety Update

YOUTUBE DESCRIPTION:
Latest safety details.

YOUTUBE KEYWORDS:
AI, safety, tech

IMAGE PROMPT:
A clean AI safety illustration.
"""


class PipelineIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.base_dir = self.root / "SocialAI-Zero"
        self.output_dir = self.base_dir / "output"
        self.content_dir = self.output_dir / "content"
        self.posts_dir = self.output_dir / "posts"
        self.images_dir = self.output_dir / "images"
        self.research_dir = self.output_dir / "research"
        self.candidate_file = (
            self.output_dir / "trends" / "captured_posts.json"
        )
        self.candidate_file.parent.mkdir(parents=True, exist_ok=True)
        self.posts_dir.mkdir(parents=True, exist_ok=True)
        self.content_dir.mkdir(parents=True, exist_ok=True)
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self.research_dir.mkdir(parents=True, exist_ok=True)

        patches = [
            mock.patch.object(content_writer, "BASE_DIR", self.base_dir),
            mock.patch.object(content_writer, "OUTPUT_DIR", self.posts_dir),
            mock.patch.object(
                content_writer, "CONTENT_OUTPUT_DIR", self.content_dir
            ),
            mock.patch.object(
                content_generator, "BASE_DIR", self.base_dir
            ),
            mock.patch.object(
                content_generator, "CANDIDATE_FILE", self.candidate_file
            ),
            mock.patch.object(image_generator, "BASE_DIR", self.base_dir),
            mock.patch.object(
                image_generator, "OUTPUT_DIR", self.images_dir
            ),
            mock.patch.object(
                image_generator, "CONTENT_OUTPUT_DIR", self.content_dir
            ),
            mock.patch.object(
                trend_reviewer, "CANDIDATE_FILE", self.candidate_file
            ),
            mock.patch.object(
                research_coordinator,
                "CANDIDATE_FILE",
                self.candidate_file,
            ),
            mock.patch.object(
                research_agent,
                "OUTPUT_DIR",
                self.research_dir,
            ),
            mock.patch.object(
                evidence_verifier, "CANDIDATE_FILE", self.candidate_file
            ),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_candidates(self, candidates):
        self.candidate_file.write_text(
            json.dumps(candidates, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def read_candidates(self):
        return json.loads(self.candidate_file.read_text(encoding="utf-8"))

    def approved_candidate(self, candidate_id="cand_test", verified=True):
        candidate = {
            "author": "@alice",
            "text": "A relevant AI safety post.",
            "candidate_id": candidate_id,
            "ai_review_status": "APPROVED_FOR_RESEARCH",
            "research_status": "COMPLETED",
            # The evidence gate only accepts an explicitly VALID and COMPLETE
            # extraction.
            "validation_status": "VALID",
            "completeness": "COMPLETE",
            "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
            "stitch_status": "STITCH_VERIFIED",
            "capture_evidence": {
                "status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "stitch_status": "STITCH_VERIFIED",
                "review_reasons": [],
            },
        }
        if not verified:
            return candidate
        today = date.today().isoformat()
        claim_digest = candidate_store.bind_candidate_claim(
            candidate,
            require_complete=True,
        )
        report_path = self.research_dir / f"research_{candidate_id}.json"
        report_bytes = json.dumps({
            "candidate_id": candidate_id,
            "candidate_claim_sha256": claim_digest,
            "status": "completed",
            "sources": [
                {
                    "url": "https://alpha.example/news/a",
                    "title": "Report A",
                    "date_published": today,
                    "page_text": "A current full-page independent report.",
                },
                {
                    "url": "https://beta.example/news/b",
                    "title": "Report B",
                    "date_published": today,
                    "page_text": "A second current full-page independent report.",
                },
            ],
        }).encode("utf-8")
        report_path.write_bytes(report_bytes)
        report_digest = hashlib.sha256(report_bytes).hexdigest()
        candidate.update({
            "candidate_claim_sha256": claim_digest,
            "research_candidate_id": candidate_id,
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
            "evidence_verification_status": "COMPLETED",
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
                        "reason": "Current independent full-page source.",
                    },
                    {
                        "source_number": 2,
                        "classification": "DIRECT_CONFIRMATION",
                        "reason": "Current independent full-page source.",
                    },
                ],
                "central_claim_supported": True,
                "unsupported_central_claims": [],
                "unsupported_claims": [],
                "evidence_gaps": [],
                "reason": "Two independent current sources confirm the claim.",
                "candidate_claim_sha256": claim_digest,
                "research_report_sha256": report_digest,
            },
        })
        return candidate

    def test_review_preserves_candidate_id_and_uses_it_as_review_id(self):
        candidate = {
            "author": "@alice",
            "text": "A relevant AI safety post.",
            "candidate_id": "cand_test",
            "ai_review_status": "PENDING",
        }
        self.write_candidates([candidate])
        review = {
            "status": "APPROVED_FOR_RESEARCH",
            "topic_relevance": 80,
            "trend_evidence": 70,
            "freshness": 60,
            "factual_reliability": 75,
            "content_opportunity": 80,
            "spam_or_engagement_bait": False,
            "advertisement": False,
            "misleading_or_unverifiable_claim": False,
            "content_type": "announcement",
            "evidence_limitations": [],
            "reason": "Relevant AI safety post.",
        }

        with mock.patch.object(
            trend_reviewer, "ask_gemini", return_value=json.dumps(review)
        ):
            trend_reviewer.review_pending_candidates()

        records = self.read_candidates()
        self.assertEqual(records[0]["candidate_id"], "cand_test")
        self.assertEqual(records[0]["ai_review_status"], "APPROVED_FOR_RESEARCH")
        self.assertEqual(records[0]["ai_review_id"], "cand_test")

    def test_research_coordinator_preserves_candidate_id_and_report_has_id(self):
        candidate = self.approved_candidate("cand_research")
        candidate["research_status"] = None
        self.write_candidates([candidate])
        report_file = save_report(
            "topic",
            {"topic": "topic", "summary": "summary", "sources_used": ["u"]},
            [
                {
                    "url": "u",
                    "title": "t",
                    "page_text": "x",
                    "search_snippet": "s",
                    "date_published": None,
                    "date_modified": None,
                    "freshness": "DATE_UNKNOWN",
                }
            ],
            "completed",
            candidate_id="cand_research",
            candidate_claim_sha256=candidate["candidate_claim_sha256"],
        )

        with mock.patch.object(
            research_coordinator,
            "research_topic",
            return_value=(
                {
                    "topic": "topic",
                    "summary": "summary",
                    "sources_used": ["u"],
                },
                str(report_file),
            ),
        ):
            research_coordinator.research_candidates()

        records = self.read_candidates()
        self.assertEqual(records[0]["candidate_id"], "cand_research")
        self.assertEqual(records[0]["research_status"], "COMPLETED")
        saved_report = json.loads(report_file.read_text(encoding="utf-8"))
        self.assertEqual(saved_report["candidate_id"], "cand_research")
        self.assertTrue(Path(records[0]["research_report"]).is_file())

    def test_research_failure_does_not_corrupt_other_candidates(self):
        candidates = [
            self.approved_candidate("cand_fail"),
            self.approved_candidate("cand_ok"),
        ]
        candidates[0]["research_status"] = None
        candidates[1]["research_status"] = None
        candidates[1]["author"] = "@bob"
        candidates[1].pop("candidate_claim_sha256", None)
        candidates[1].pop("research_report", None)
        candidates[1].pop("research_report_sha256", None)
        candidates[1].pop("research_candidate_id", None)
        candidates[1].pop("evidence_verification", None)
        candidates[1].pop("evidence_verification_status", None)
        candidates[1].pop("evidence_verdict", None)
        candidates[1]["candidate_claim_sha256"] = (
            candidate_store.candidate_claim_sha256(candidates[1])
        )
        candidates[1]["evidence_verification_status"] = "COMPLETED"
        candidates[1]["evidence_verdict"] = "VERIFIED_FOR_CONTENT"
        report_path = self.research_dir / "research_cand_b.json"
        report_bytes = json.dumps({
            "candidate_id": "cand_b",
            "candidate_claim_sha256": candidates[1]["candidate_claim_sha256"],
            "status": "completed",
            "sources": [
                {
                    "url": "https://alpha.example/news/a",
                    "title": "Report A",
                    "date_published": date.today().isoformat(),
                    "page_text": "A current full-page independent report.",
                },
                {
                    "url": "https://beta.example/news/b",
                    "title": "Report B",
                    "date_published": date.today().isoformat(),
                    "page_text": "A second current full-page independent report.",
                },
            ],
        }).encode("utf-8")
        report_path.write_bytes(report_bytes)
        report_digest = hashlib.sha256(report_bytes).hexdigest()
        candidates[1]["research_report"] = str(report_path)
        candidates[1]["research_report_sha256"] = report_digest
        candidates[1]["evidence_verification"] = {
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
                    "reason": "Current independent full-page source.",
                },
                {
                    "source_number": 2,
                    "classification": "DIRECT_CONFIRMATION",
                    "reason": "Second current independent full-page source.",
                },
            ],
            "central_claim_supported": True,
            "unsupported_central_claims": [],
            "unsupported_claims": [],
            "evidence_gaps": [],
            "reason": "Two independent current sources confirm the claim.",
            "candidate_claim_sha256": candidates[1]["candidate_claim_sha256"],
            "research_report_sha256": report_digest,
        }
        self.write_candidates(candidates)

        report_file = save_report(
            "topic",
            {"topic": "topic", "summary": "summary", "sources_used": ["u"]},
            [{"url": "u", "title": "t", "page_text": "x"}],
            "completed",
            candidate_id="cand_ok",
            candidate_claim_sha256=candidates[1]["candidate_claim_sha256"],
        )

        def research_side_effect(
            topic,
            extra_context="",
            candidate_id=None,
            candidate_claim_sha256=None,
        ):
            if candidate_id == "cand_fail":
                raise RuntimeError("research failed")
            return (
                {
                    "topic": topic,
                    "summary": "summary",
                    "sources_used": ["u"],
                },
                str(report_file),
            )

        with mock.patch.object(
            research_coordinator,
            "research_topic",
            side_effect=research_side_effect,
        ):
            research_coordinator.research_candidates()

        records = self.read_candidates()
        self.assertEqual(records[0]["research_status"], "RESEARCH_ERROR")
        self.assertEqual(records[0]["candidate_id"], "cand_fail")
        self.assertEqual(records[1]["research_status"], "COMPLETED")
        self.assertEqual(records[1]["candidate_id"], "cand_ok")

    def test_rejected_candidate_does_not_generate_content(self):
        candidate = self.approved_candidate("cand_rejected")
        candidate["ai_review_status"] = "REJECTED"
        candidate["research_status"] = None
        self.write_candidates([candidate])

        with mock.patch.object(
            content_generator, "generate_content"
        ) as generate_content:
            content_generator.generate_approved_content(generate_images=False)

        generate_content.assert_not_called()
        records = self.read_candidates()
        self.assertNotEqual(
            records[0].get("content_generation_status"), "COMPLETED"
        )
        self.assertIsNone(records[0].get("generated_content_path"))

    def test_strict_verification_blocks_when_evidence_missing(self):
        candidate = self.approved_candidate("cand_strict", verified=False)
        candidate["research_status"] = "COMPLETED"
        self.write_candidates([candidate])

        with mock.patch.object(
            content_generator, "generate_content"
        ) as generate_content:
            content_generator.generate_approved_content(
                generate_images=False, require_verification=True
            )

        generate_content.assert_not_called()
        records = self.read_candidates()
        self.assertNotEqual(
            records[0].get("content_generation_status"), "COMPLETED"
        )

    def test_content_generation_failure_is_recorded(self):
        candidate = self.approved_candidate("cand_fail")
        self.write_candidates([candidate])

        with mock.patch.object(
            content_generator,
            "generate_content",
            side_effect=RuntimeError("generation failed"),
        ):
            content_generator.generate_approved_content(generate_images=False)

        records = self.read_candidates()
        self.assertEqual(records[0]["content_generation_status"], "ERROR")
        self.assertIn(
            "generation failed", records[0]["content_generation_error"]
        )
        self.assertIsNone(records[0].get("generated_content_path"))

    def test_repeated_run_does_not_regenerate_completed_work(self):
        candidate = self.approved_candidate("cand_done")
        candidate["content_generation_status"] = "COMPLETED"
        candidate["image_generation_status"] = "COMPLETED"

        image_path = self.content_dir / "cand_done" / "image.png"
        image_path.parent.mkdir(parents=True, exist_ok=True)
        image_path.write_bytes(b"image")
        candidate["generated_image_path"] = str(image_path)
        self.write_candidates([candidate])

        with mock.patch.object(
            content_generator, "generate_content"
        ) as generate_content, mock.patch.object(
            image_generator, "generate_image"
        ) as generate_image:
            content_generator.generate_approved_content(generate_images=True)

        generate_content.assert_not_called()
        generate_image.assert_not_called()
        records = self.read_candidates()
        self.assertEqual(records[0]["candidate_id"], "cand_done")
        self.assertEqual(records[0]["content_generation_status"], "COMPLETED")
        self.assertEqual(records[0]["image_generation_status"], "COMPLETED")

    def test_candidate_content_and_image_do_not_mix(self):
        candidates = [
            self.approved_candidate("cand_a"),
            self.approved_candidate("cand_b"),
        ]
        candidates[1]["author"] = "@bob"
        candidates[1].pop("candidate_claim_sha256", None)
        candidates[1].pop("research_report", None)
        candidates[1].pop("research_report_sha256", None)
        candidates[1].pop("research_candidate_id", None)
        candidates[1].pop("evidence_verification", None)
        candidates[1].pop("evidence_verification_status", None)
        candidates[1].pop("evidence_verdict", None)
        candidates[1]["candidate_claim_sha256"] = (
            candidate_store.candidate_claim_sha256(candidates[1])
        )
        candidates[1]["evidence_verification_status"] = "COMPLETED"
        candidates[1]["evidence_verdict"] = "VERIFIED_FOR_CONTENT"
        report_path = self.research_dir / "research_cand_b.json"
        report_bytes = json.dumps({
            "candidate_id": "cand_b",
            "candidate_claim_sha256": candidates[1]["candidate_claim_sha256"],
            "status": "completed",
            "sources": [
                {
                    "url": "https://alpha.example/news/a",
                    "title": "Report A",
                    "date_published": date.today().isoformat(),
                    "page_text": "A current full-page independent report.",
                },
                {
                    "url": "https://beta.example/news/b",
                    "title": "Report B",
                    "date_published": date.today().isoformat(),
                    "page_text": "A second current full-page independent report.",
                },
            ],
        }).encode("utf-8")
        report_path.write_bytes(report_bytes)
        report_digest = hashlib.sha256(report_bytes).hexdigest()
        candidates[1]["research_report"] = str(report_path)
        candidates[1]["research_report_sha256"] = report_digest
        candidates[1]["evidence_verification"] = {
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
                    "reason": "Current independent full-page source.",
                },
                {
                    "source_number": 2,
                    "classification": "DIRECT_CONFIRMATION",
                    "reason": "Second current independent full-page source.",
                },
            ],
            "central_claim_supported": True,
            "unsupported_central_claims": [],
            "unsupported_claims": [],
            "evidence_gaps": [],
            "reason": "Two independent current sources confirm the claim.",
            "candidate_claim_sha256": candidates[1]["candidate_claim_sha256"],
            "research_report_sha256": report_digest,
        }
        self.write_candidates(candidates)

        def fake_generate_image(prompt, candidate_id=None):
            image_path = (
                self.content_dir / candidate_id / "image.png"
            )
            image_path.parent.mkdir(parents=True, exist_ok=True)
            image_path.write_bytes(b"image")
            return image_path

        with mock.patch.object(
            content_generator, "generate_content", return_value=sample_content()
        ), mock.patch.object(
            image_generator,
            "generate_image",
            side_effect=fake_generate_image,
        ):
            content_generator.generate_approved_content(generate_images=True)

        records = self.read_candidates()
        path_a = Path(records[0]["generated_content_path"])
        path_b = Path(records[1]["generated_content_path"])
        image_a = Path(records[0]["generated_image_path"])
        image_b = Path(records[1]["generated_image_path"])
        self.assertIn("cand_a", path_a.parts)
        self.assertIn("cand_b", path_b.parts)
        self.assertIn("cand_a", image_a.parts)
        self.assertIn("cand_b", image_b.parts)


class PipelineEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.base_dir = self.root / "SocialAI-Zero"
        self.output_dir = self.base_dir / "output"
        self.content_dir = self.output_dir / "content"
        self.posts_dir = self.output_dir / "posts"
        self.images_dir = self.output_dir / "images"
        self.research_dir = self.output_dir / "research"
        self.log_dir = self.root / "logs"
        self.candidate_file = (
            self.output_dir / "trends" / "captured_posts.json"
        )
        self.candidate_file.parent.mkdir(parents=True, exist_ok=True)
        self.posts_dir.mkdir(parents=True, exist_ok=True)
        self.content_dir.mkdir(parents=True, exist_ok=True)
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self.research_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)

        patches = [
            mock.patch.object(pipeline, "LOG_DIR", self.log_dir),
            mock.patch.object(content_writer, "BASE_DIR", self.base_dir),
            mock.patch.object(
                content_writer, "OUTPUT_DIR", self.posts_dir
            ),
            mock.patch.object(
                content_writer,
                "CONTENT_OUTPUT_DIR",
                self.content_dir,
            ),
            mock.patch.object(
                content_generator, "BASE_DIR", self.base_dir
            ),
            mock.patch.object(
                content_generator, "CANDIDATE_FILE", self.candidate_file
            ),
            mock.patch.object(image_generator, "BASE_DIR", self.base_dir),
            mock.patch.object(
                image_generator, "OUTPUT_DIR", self.images_dir
            ),
            mock.patch.object(
                image_generator, "CONTENT_OUTPUT_DIR", self.content_dir
            ),
            mock.patch.object(
                trend_reviewer, "CANDIDATE_FILE", self.candidate_file
            ),
            mock.patch.object(
                research_coordinator,
                "CANDIDATE_FILE",
                self.candidate_file,
            ),
            mock.patch.object(
                research_agent,
                "OUTPUT_DIR",
                self.research_dir,
            ),
            mock.patch.object(
                evidence_verifier, "CANDIDATE_FILE", self.candidate_file
            ),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_candidates(self, candidates):
        self.candidate_file.write_text(
            json.dumps(candidates, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def read_candidates(self):
        return json.loads(self.candidate_file.read_text(encoding="utf-8"))

    def test_one_candidate_flows_through_review_research_content_and_image(self):
        candidate = {
            "author": "@alice",
            "text": "A relevant AI safety post.",
            "candidate_id": "cand_e2e",
            "ai_review_status": "PENDING",
            # The evidence gate only accepts an explicitly VALID and COMPLETE
            # extraction.
            "validation_status": "VALID",
            "completeness": "COMPLETE",
            "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
            "stitch_status": "STITCH_VERIFIED",
            "capture_evidence": {
                "status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "stitch_status": "STITCH_VERIFIED",
                "review_reasons": [],
            },
        }
        candidate["candidate_claim_sha256"] = (
            candidate_store.candidate_claim_sha256(candidate)
        )
        self.write_candidates([candidate])

        review = {
            "status": "APPROVED_FOR_RESEARCH",
            "topic_relevance": 80,
            "trend_evidence": 70,
            "freshness": 60,
            "factual_reliability": 75,
            "content_opportunity": 80,
            "spam_or_engagement_bait": False,
            "advertisement": False,
            "misleading_or_unverifiable_claim": False,
            "content_type": "announcement",
            "evidence_limitations": [],
            "reason": "Relevant AI safety post.",
        }
        report_file = save_report(
            "topic",
            {
                "topic": "topic",
                "summary": "summary",
                "sources_used": ["u"],
            },
            [
                {
                    "url": "https://alpha.example/e2e/a",
                    "title": "Report A",
                    "page_text": "A current full-page report.",
                    "date_published": date.today().isoformat(),
                    "date_modified": None,
                    "freshness": "CURRENT",
                },
                {
                    "url": "https://beta.example/e2e/b",
                    "title": "Report B",
                    "page_text": "A second current full-page report.",
                    "date_published": date.today().isoformat(),
                    "date_modified": None,
                    "freshness": "CURRENT",
                },
            ],
            "completed",
            candidate_id="cand_e2e",
            candidate_claim_sha256=candidate["candidate_claim_sha256"],
        )

        def fake_research(
            topic,
            extra_context="",
            candidate_id=None,
            candidate_claim_sha256=None,
        ):
            return (
                {
                    "topic": topic,
                    "summary": "summary",
                    "sources_used": ["u"],
                },
                str(report_file),
            )

        image_path = self.content_dir / "cand_e2e" / "image.png"
        image_path.parent.mkdir(parents=True, exist_ok=True)
        image_path.write_bytes(b"image")

        evidence_verdict_json = json.dumps({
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
                    "reason": "Current independent full-page source.",
                },
                {
                    "source_number": 2,
                    "classification": "DIRECT_CONFIRMATION",
                    "reason": "Current independent full-page source.",
                },
            ],
            "central_claim_supported": True,
            "unsupported_central_claims": [],
            "unsupported_claims": [],
            "evidence_gaps": [],
            "reason": "Two independent current sources confirm the claim.",
        })
        with mock.patch.object(
            trend_reviewer, "ask_gemini", return_value=json.dumps(review)
        ), mock.patch.object(
            evidence_verifier, "ask_gemini",
            return_value=evidence_verdict_json,
        ), mock.patch.object(
            research_coordinator,
            "research_topic",
            side_effect=fake_research,
        ), mock.patch.object(
            content_generator,
            "generate_content",
            return_value=sample_content(),
        ), mock.patch.object(
            image_generator,
            "generate_image",
            return_value=image_path,
        ):
            pipeline.main(strict_evidence=False)

        records = self.read_candidates()
        self.assertEqual(records[0]["candidate_id"], "cand_e2e")
        self.assertEqual(
            records[0]["ai_review_status"], "APPROVED_FOR_RESEARCH"
        )
        self.assertEqual(records[0]["research_status"], "COMPLETED")
        self.assertEqual(
            records[0]["content_generation_status"], "COMPLETED"
        )
        self.assertEqual(records[0]["image_generation_status"], "COMPLETED")

        content_dir = self.content_dir / "cand_e2e"
        for filename in [
            "full_content.txt",
            "facebook.md",
            "instagram.md",
            "youtube.md",
            "manifest.json",
        ]:
            self.assertTrue((content_dir / filename).is_file())
        self.assertTrue(image_path.is_file())

        manifest = json.loads((content_dir / "manifest.json").read_text())
        self.assertEqual(manifest["candidate_id"], "cand_e2e")
        self.assertEqual(manifest["content_status"], "COMPLETED")
        self.assertEqual(manifest["image_status"], "COMPLETED")
        self.assertEqual(
            Path(self.base_dir / manifest["image_path"]), image_path
        )
        self.assertEqual(
            Path(records[0]["generated_content_path"]),
            content_dir / "full_content.txt",
        )
        self.assertEqual(
            Path(records[0]["generated_image_path"]), image_path
        )
        # The manual content pipeline never selects a publisher. The
        # supervised production orchestrator is the canonical publication
        # path and is not exercised by this content-generation test.


class PublishingStageGateTests(unittest.TestCase):
    """The manual content pipeline never selects a publication stage."""

    def setUp(self):
        # pipeline.main() appends to LOG_DIR ("pipeline.log"); redirect
        # it to a temp dir so production logs are not mutated.
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.log_dir = Path(self.temp_dir.name) / "output" / "analysis"
        patcher = mock.patch.object(pipeline, "LOG_DIR", self.log_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run_main(self, **kwargs):
        with mock.patch.object(
            pipeline, "review_pending_candidates"
        ), mock.patch.object(
            pipeline, "research_candidates"
        ), mock.patch.object(
            pipeline, "generate_approved_content"
        ):
            pipeline.main(**kwargs)

    def test_default_does_not_publish(self):
        with mock.patch.dict(
            os.environ, {"PUBLISHING_ENABLED": ""}
        ):
            self._run_main()

    def test_live_environment_does_not_enable_manual_publication(self):
        with mock.patch.dict(
            os.environ,
            {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
        ):
            self._run_main()

    def test_explicit_publish_enabled_true_does_not_enable_publication(self):
        with mock.patch.dict(
            os.environ,
            {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
        ):
            self._run_main(publish_enabled=True)


if __name__ == "__main__":
    unittest.main()
