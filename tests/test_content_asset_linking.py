"""Tests for candidate-linked content files and generated-image association.

All external API calls are mocked. No Gemini or Hugging Face calls are made.
"""

import hashlib
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import ai.content_generator as content_generator
import candidate_store
import ai.content_writer as content_writer
import image.image_generator as image_generator


def sample_content():
    return """TREND ANGLE:
New quantum computing developments.

AUDIENCE INTEREST:
Researchers and AI learners.

HONEST HOOK:
A fresh discovery in quantum hardware.

FACEBOOK CAPTION:
A concise Facebook caption about quantum computing.

5 HASHTAGS:
#quantumcomputing #ai #science #tech #research

INSTAGRAM CAPTION:
A short Instagram caption.

INSTAGRAM VISUAL CONCEPT:
A stylized diagram of qubits.

YOUTUBE TITLE:
Quantum Computing Update 2026

YOUTUBE DESCRIPTION:
A description of the update.

YOUTUBE KEYWORDS:
quantum computing, AI, science

IMAGE PROMPT:
A stylized illustration of a quantum computer lab.
"""


class ContentAssetLinkingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.base_dir = self.root / "SocialAI-Zero"
        self.output_dir = self.base_dir / "output"
        self.content_output_dir = self.output_dir / "content"
        self.image_output_dir = self.output_dir / "images"
        self.candidate_file = self.output_dir / "trends" / "captured_posts.json"
        self.candidate_file.parent.mkdir(parents=True, exist_ok=True)
        (self.output_dir / "posts").mkdir(parents=True, exist_ok=True)
        self.content_output_dir.mkdir(parents=True, exist_ok=True)
        self.image_output_dir.mkdir(parents=True, exist_ok=True)

        writer_patches = [
            mock.patch.object(content_writer, "BASE_DIR", self.base_dir),
            mock.patch.object(
                content_writer, "OUTPUT_DIR", self.output_dir / "posts"
            ),
            mock.patch.object(
                content_writer,
                "CONTENT_OUTPUT_DIR",
                self.content_output_dir,
            ),
            mock.patch.object(
                content_generator,
                "CANDIDATE_FILE",
                self.candidate_file,
            ),
            mock.patch.object(
                content_generator, "BASE_DIR", self.base_dir
            ),
            mock.patch.object(
                image_generator, "BASE_DIR", self.base_dir
            ),
            mock.patch.object(
                image_generator, "OUTPUT_DIR", self.image_output_dir
            ),
            mock.patch.object(
                image_generator,
                "CONTENT_OUTPUT_DIR",
                self.content_output_dir,
            ),
        ]
        for patcher in writer_patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_candidates(self, candidates):
        self.candidate_file.write_text(
            json.dumps(candidates, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def bind_content_provenance(self, candidate, content_path):
        """Bind a completed content artifact to its claim/report/evidence.

        Completed content is only reusable when its recorded provenance
        matches the candidate's current claim, research and evidence
        revisions and the stored bytes are unchanged.
        """
        candidate["generated_content_path"] = str(content_path)
        candidate["generated_content_sha256"] = hashlib.sha256(
            Path(content_path).read_bytes()
        ).hexdigest()
        candidate["generated_content_candidate_claim_sha256"] = candidate.get(
            "candidate_claim_sha256"
        )
        candidate["generated_content_research_report_sha256"] = candidate.get(
            "research_report_sha256"
        )
        candidate["generated_content_evidence_sha256"] = (
            content_generator._evidence_binding_digest(candidate)
        )
        return candidate

    def read_candidates(self):
        return json.loads(self.candidate_file.read_text(encoding="utf-8"))

    def approved_candidate(self, candidate_id="cand_test", author="@alice"):
        candidate = {
            "author": author,
            "text": "A relevant AI post about quantum computing.",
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
        claim_digest = candidate_store.bind_candidate_claim(
            candidate,
            require_complete=True,
        )
        today = date.today().isoformat()
        research_dir = self.output_dir / "research"
        research_dir.mkdir(parents=True, exist_ok=True)
        report_path = research_dir / f"research_{candidate_id}.json"
        report_path.write_text(json.dumps({
            "candidate_id": candidate_id,
            "candidate_claim_sha256": claim_digest,
            "status": "completed",
            "sources": [
                {
                    "url": f"https://alpha.example/{candidate_id}/a",
                    "title": "Report A",
                    "date_published": today,
                    "page_text": "A current full-page independent report.",
                },
                {
                    "url": f"https://beta.example/{candidate_id}/b",
                    "title": "Report B",
                    "date_published": today,
                    "page_text": "A second current full-page independent report.",
                },
            ],
        }), encoding="utf-8")
        report_digest = hashlib.sha256(
            report_path.read_bytes()
        ).hexdigest()
        candidate.update({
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

    def test_extract_platform_sections(self):
        sections = content_writer.extract_platform_sections(sample_content())

        self.assertIn(
            "A concise Facebook caption about quantum computing.",
            sections["facebook"],
        )
        self.assertIn("#quantumcomputing", sections["facebook"])
        self.assertIn("A short Instagram caption.", sections["instagram"])
        self.assertIn(
            "A stylized diagram of qubits.",
            sections["instagram"],
        )
        self.assertEqual(
            sections["youtube"],
            "Quantum Computing Update 2026\n\n"
            "A description of the update.\n\n"
            "quantum computing, AI, science",
        )

    def test_extract_platform_sections_handles_missing_and_malformed(self):
        content = "TREND ANGLE:\nOnly a trend angle.\n\nIMAGE PROMPT:\nA prompt."
        sections = content_writer.extract_platform_sections(content)

        self.assertIsNone(sections["facebook"])
        self.assertIsNone(sections["instagram"])
        self.assertIsNone(sections["youtube"])
        self.assertEqual(sections["hashtags"], None)

    def test_save_content_creates_candidate_directory_and_platform_files(self):
        content_path = content_writer.save_content(
            "topic", sample_content(), candidate_id="cand_test"
        )

        content_dir = self.content_output_dir / "cand_test"
        self.assertEqual(
            content_path, content_dir / "full_content.txt"
        )
        self.assertTrue(content_path.is_file())
        self.assertEqual(content_path.read_text(encoding="utf-8"), sample_content())
        self.assertTrue((content_dir / "facebook.md").is_file())
        self.assertTrue((content_dir / "instagram.md").is_file())
        self.assertTrue((content_dir / "youtube.md").is_file())

        manifest = json.loads((content_dir / "manifest.json").read_text())
        self.assertEqual(manifest["candidate_id"], "cand_test")
        self.assertEqual(manifest["content_status"], "COMPLETED")
        self.assertEqual(
            manifest["content_paths"]["facebook"],
            "output/content/cand_test/facebook.md",
        )
        self.assertEqual(
            manifest["content_paths"]["instagram"],
            "output/content/cand_test/instagram.md",
        )
        self.assertEqual(
            manifest["content_paths"]["youtube"],
            "output/content/cand_test/youtube.md",
        )
        self.assertIsNone(manifest["image_path"])
        self.assertEqual(manifest["image_status"], "NOT_STARTED")

    def test_save_content_handles_missing_platform_sections(self):
        content_path = content_writer.save_content(
            "topic",
            "TREND ANGLE:\nAI.\n\nIMAGE PROMPT:\nA prompt.",
            candidate_id="cand_partial",
        )

        content_dir = self.content_output_dir / "cand_partial"
        self.assertTrue(content_path.is_file())
        self.assertFalse((content_dir / "facebook.md").exists())
        self.assertFalse((content_dir / "instagram.md").exists())
        self.assertFalse((content_dir / "youtube.md").exists())

        manifest = json.loads((content_dir / "manifest.json").read_text())
        self.assertEqual(manifest["content_status"], "PARTIAL")
        self.assertIsNone(manifest["content_paths"]["facebook"])
        self.assertIsNone(manifest["content_paths"]["instagram"])
        self.assertIsNone(manifest["content_paths"]["youtube"])

    def test_save_content_rejects_unsafe_candidate_id(self):
        with self.assertRaises(ValueError):
            content_writer.save_content(
                "topic", sample_content(), candidate_id="../evil"
            )

    def test_save_content_backward_compatible_without_candidate_id(self):
        output_path = content_writer.save_content("topic", sample_content())

        self.assertEqual(output_path.parent, self.output_dir / "posts")
        self.assertTrue(output_path.is_file())
        self.assertTrue(
            (self.output_dir / "posts").exists()
        )

    def test_update_manifest_updates_atomically(self):
        content_writer.save_content(
            "topic", sample_content(), candidate_id="cand_test"
        )

        manifest = content_writer.update_content_manifest(
            "cand_test",
            image_status="ERROR",
            last_error="image failed",
        )

        self.assertEqual(manifest["image_status"], "ERROR")
        self.assertEqual(manifest["last_error"], "image failed")
        self.assertFalse(
            (self.content_output_dir / "cand_test" / "manifest.json.tmp").exists()
        )

    def test_generate_approved_content_associates_candidate_id(self):
        self.write_candidates([self.approved_candidate("cand_test")])
        image_path = (
            self.content_output_dir / "cand_test" / "image.png"
        )
        image_path.parent.mkdir(parents=True, exist_ok=True)
        image_path.write_bytes(b"image")

        with mock.patch.object(
            content_generator, "generate_content", return_value=sample_content()
        ), mock.patch.object(
            image_generator,
            "generate_image",
            return_value=image_path,
        ) as generate_image:
            content_generator.generate_approved_content(generate_images=True)

        generate_image.assert_called_once_with(
            mock.ANY, candidate_id="cand_test"
        )
        records = self.read_candidates()
        self.assertEqual(records[0]["candidate_id"], "cand_test")
        self.assertEqual(
            records[0]["generated_content_path"],
            str(self.content_output_dir / "cand_test" / "full_content.txt"),
        )
        self.assertEqual(
            records[0]["content_paths"]["facebook"],
            "output/content/cand_test/facebook.md",
        )
        self.assertEqual(records[0]["generated_image_path"], str(image_path))
        self.assertEqual(records[0]["image_generation_status"], "COMPLETED")
        self.assertEqual(records[0]["content_generation_status"], "COMPLETED")
        self.assertTrue(records[0]["generated_content_path"] and Path(records[0]["generated_content_path"]).is_file())
        self.assertTrue(Path(records[0]["generated_image_path"]).is_file())

    def test_image_failure_retains_generated_content(self):
        self.write_candidates([self.approved_candidate("cand_test")])

        with mock.patch.object(
            content_generator, "generate_content", return_value=sample_content()
        ), mock.patch.object(
            image_generator,
            "generate_image",
            side_effect=RuntimeError("image failed"),
        ):
            content_generator.generate_approved_content(generate_images=True)

        records = self.read_candidates()
        content_path = records[0]["generated_content_path"]
        manifest = content_writer.read_content_manifest("cand_test")

        self.assertEqual(records[0]["image_generation_status"], "ERROR")
        self.assertIn("image failed", records[0]["image_generation_error"])
        self.assertEqual(manifest["image_status"], "ERROR")
        self.assertIn("image failed", manifest["last_error"])
        self.assertTrue(Path(content_path).is_file())
        self.assertEqual(records[0]["content_generation_status"], "COMPLETED")

    def test_no_cross_candidate_asset_mixing(self):
        candidates = [
            self.approved_candidate("cand_a"),
            self.approved_candidate("cand_b", author="@bob"),
        ]
        self.write_candidates(candidates)

        def fake_generate_image(prompt, candidate_id=None):
            image_path = (
                self.content_output_dir
                / candidate_id
                / "image.png"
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
        image_a = Path(records[0]["generated_image_path"])
        image_b = Path(records[1]["generated_image_path"])
        self.assertIn("cand_a", image_a.parts)
        self.assertIn("cand_b", image_b.parts)
        self.assertNotEqual(image_a.parent, image_b.parent)

    def test_target_candidate_generation_does_not_modify_other_candidates(self):
        candidates = [
            self.approved_candidate("cand_a"),
            self.approved_candidate("cand_b", author="@bob"),
        ]
        self.write_candidates(candidates)

        with mock.patch.object(
            content_generator, "generate_content", return_value=sample_content()
        ), mock.patch.object(
            image_generator,
            "generate_image",
            side_effect=lambda prompt, candidate_id=None: (
                self.content_output_dir / candidate_id / "image.png"
            ),
        ):
            result = content_generator.generate_approved_content(
                generate_images=True,
                target_candidate_id="cand_a",
            )

        self.assertEqual(result["generated"], 1)
        records = self.read_candidates()
        self.assertEqual(
            records[0]["content_generation_status"], "COMPLETED"
        )
        self.assertNotIn("content_generation_status", records[1])
        self.assertNotIn("generated_content_path", records[1])

    def test_candidate_change_during_generation_discards_stale_result(self):
        candidate = self.approved_candidate("cand_test")
        self.write_candidates([candidate])

        def mutate_during_generation(_topic, _context):
            candidate_store.patch_candidate(
                self.candidate_file,
                "cand_test",
                {"ai_review_status": "REJECTED"},
                expected={"ai_review_status": candidate["ai_review_status"]},
            )
            return sample_content()

        with mock.patch.object(
            content_generator,
            "generate_content",
            side_effect=mutate_during_generation,
        ):
            result = content_generator.generate_approved_content(
                generate_images=False
            )

        self.assertEqual(result["generated"], 0)
        self.assertEqual(result["errors"], 1)
        record = self.read_candidates()[0]
        self.assertNotIn("content_generation_status", record)
        self.assertNotIn("generated_content_path", record)

    def test_research_report_change_during_generation_discards_result(self):
        candidate = self.approved_candidate("cand_test")
        self.write_candidates([candidate])
        report_path = Path(candidate["research_report"])

        def mutate_report_during_generation(_topic, _context):
            report_path.write_text(
                json.dumps({
                    "candidate_id": "cand_test",
                    "status": "completed",
                    "sources": [],
                    "report": {"verified_facts": ["changed"]},
                }),
                encoding="utf-8",
            )
            return sample_content()

        with mock.patch.object(
            content_generator,
            "generate_content",
            side_effect=mutate_report_during_generation,
        ):
            result = content_generator.generate_approved_content(
                generate_images=False
            )

        self.assertEqual(result["generated"], 0)
        self.assertEqual(result["errors"], 1)
        record = self.read_candidates()[0]
        self.assertNotIn("content_generation_status", record)
        self.assertNotIn("generated_content_path", record)

    def test_generate_approved_content_without_candidate_id_is_blocked(self):
        """Evidence binding is mandatory: an unidentifiable candidate cannot
        consume another candidate's research or generate content."""
        candidate = self.approved_candidate()
        candidate.pop("candidate_id")
        candidate.pop("candidate_claim_sha256", None)
        self.write_candidates([candidate])

        with mock.patch.object(
            content_generator, "generate_content", return_value=sample_content()
        ) as generate:
            content_generator.generate_approved_content(generate_images=False)

        generate.assert_not_called()
        records = self.read_candidates()
        self.assertIsNone(records[0].get("candidate_id"))
        self.assertEqual(records[0]["content_approval_status"], "BLOCKED")
        self.assertTrue(any(
            "candidate_id" in reason.lower()
            for reason in records[0]["content_approval"]["reasons"]
        ))

    def test_image_generator_save_bytes_uses_collision_resistant_filename(self):
        valid_png = b"\x89PNG\r\n\x1a\n"
        first = image_generator.save_bytes(valid_png + b"one", "png", directory=self.image_output_dir)
        second = image_generator.save_bytes(valid_png + b"two", "png", directory=self.image_output_dir)

        self.assertTrue(first.is_file())
        self.assertTrue(second.is_file())
        self.assertNotEqual(first, second)
        self.assertIn("image_", first.name)
        self.assertIn("image_", second.name)
        self.assertEqual(first.parent, self.image_output_dir)

    def test_image_generator_rejects_unsafe_candidate_id(self):
        with self.assertRaises(ValueError):
            image_generator.generate_image("prompt", candidate_id="../evil")

    def test_image_retry_on_next_run_without_regenerating_content(self):
        candidate = self.approved_candidate("cand_test")
        candidate["content_generation_status"] = "COMPLETED"
        candidate["image_generation_status"] = "ERROR"

        content_path = content_writer.save_content(
            "topic", sample_content(), candidate_id="cand_test"
        )
        self.bind_content_provenance(candidate, content_path)
        self.write_candidates([candidate])
        manifest = content_writer.update_content_manifest(
            "cand_test",
            image_status="ERROR",
            last_error="image failed",
        )
        self.assertIsNone(manifest["image_path"])

        image_path = self.content_output_dir / "cand_test" / "image.png"
        image_path.parent.mkdir(parents=True, exist_ok=True)
        image_path.write_bytes(b"image")

        with mock.patch.object(
            content_generator, "generate_content"
        ) as generate_content, mock.patch.object(
            image_generator,
            "generate_image",
            return_value=image_path,
        ) as generate_image:
            content_generator.generate_approved_content(generate_images=True)

        generate_content.assert_not_called()
        generate_image.assert_called_once_with(
            mock.ANY, candidate_id="cand_test"
        )

        records = self.read_candidates()
        self.assertEqual(records[0]["content_generation_status"], "COMPLETED")
        self.assertEqual(records[0]["image_generation_status"], "COMPLETED")
        self.assertEqual(records[0]["generated_image_path"], str(image_path))
        self.assertTrue(Path(content_path).is_file())

        manifest = content_writer.read_content_manifest("cand_test")
        self.assertEqual(manifest["image_status"], "COMPLETED")
        self.assertIsNone(manifest["last_error"])

    def test_image_retry_preserves_existing_valid_image(self):
        candidate = self.approved_candidate("cand_test")
        candidate["content_generation_status"] = "COMPLETED"
        candidate["image_generation_status"] = "COMPLETED"

        image_path = self.content_output_dir / "cand_test" / "image.png"
        image_path.parent.mkdir(parents=True, exist_ok=True)
        image_path.write_bytes(b"image")
        candidate["generated_image_path"] = str(image_path)

        content_path = content_writer.save_content(
            "topic", sample_content(), candidate_id="cand_test"
        )
        self.bind_content_provenance(candidate, content_path)
        self.write_candidates([candidate])
        content_writer.update_content_manifest(
            "cand_test",
            image_status="COMPLETED",
            image_path=image_path,
        )

        with mock.patch.object(
            image_generator, "generate_image"
        ) as generate_image:
            content_generator.generate_approved_content(generate_images=True)

        generate_image.assert_not_called()
        records = self.read_candidates()
        self.assertEqual(records[0]["image_generation_status"], "COMPLETED")
        self.assertEqual(records[0]["generated_image_path"], str(image_path))

    def test_image_retry_failure_preserves_content_status(self):
        candidate = self.approved_candidate("cand_test")
        candidate["content_generation_status"] = "COMPLETED"
        candidate["image_generation_status"] = "ERROR"

        content_path = content_writer.save_content(
            "topic", sample_content(), candidate_id="cand_test"
        )
        self.bind_content_provenance(candidate, content_path)
        self.write_candidates([candidate])
        content_writer.update_content_manifest(
            "cand_test",
            image_status="ERROR",
            last_error="first failure",
        )

        with mock.patch.object(
            content_generator, "generate_content"
        ) as generate_content, mock.patch.object(
            image_generator,
            "generate_image",
            side_effect=RuntimeError("second failure"),
        ):
            content_generator.generate_approved_content(generate_images=True)

        generate_content.assert_not_called()
        records = self.read_candidates()
        self.assertEqual(records[0]["content_generation_status"], "COMPLETED")
        self.assertEqual(records[0]["image_generation_status"], "ERROR")
        self.assertIn("second failure", records[0]["image_generation_error"])
        self.assertTrue(Path(content_path).is_file())

        manifest = content_writer.read_content_manifest("cand_test")
        self.assertEqual(manifest["content_status"], "COMPLETED")
        self.assertEqual(manifest["image_status"], "ERROR")
        self.assertIn("second failure", manifest["last_error"])

    def test_image_retry_missing_prompt_is_not_infinite(self):
        candidate = self.approved_candidate("cand_partial")
        candidate["content_generation_status"] = "COMPLETED"
        candidate["image_generation_status"] = "ERROR"

        content_path = content_writer.save_content(
            "topic",
            "TREND ANGLE:\nAI.\n\nIMAGE PROMPT:",
            candidate_id="cand_partial",
        )
        self.bind_content_provenance(candidate, content_path)
        self.write_candidates([candidate])

        with mock.patch.object(
            image_generator, "generate_image"
        ) as generate_image:
            content_generator.generate_approved_content(generate_images=True)

        generate_image.assert_not_called()
        records = self.read_candidates()
        self.assertEqual(records[0]["image_generation_status"], "NO_PROMPT")
        self.assertEqual(records[0]["content_generation_status"], "COMPLETED")

        manifest = content_writer.read_content_manifest("cand_partial")
        self.assertEqual(manifest["image_status"], "NO_PROMPT")

    def test_legacy_candidate_image_retry_backward_compatible(self):
        """A legacy candidate without provenance is regenerated, not reused.

        Completed content is only reusable when its recorded claim, research
        and evidence bindings match the candidate's current revisions.  A
        legacy artifact has no such binding, so it is never silently reused
        for an image-only retry.
        """
        candidate = self.approved_candidate()
        candidate.pop("candidate_claim_sha256", None)
        candidate["content_generation_status"] = "COMPLETED"
        candidate["image_generation_status"] = "ERROR"

        legacy_content_path = (
            self.output_dir / "posts" / "post_legacy_image_retry.txt"
        )
        legacy_content_path.parent.mkdir(parents=True, exist_ok=True)
        legacy_content_path.write_text(sample_content(), encoding="utf-8")
        candidate["generated_content_path"] = str(legacy_content_path)
        self.write_candidates([candidate])

        image_path = self.image_output_dir / "legacy_retry.png"
        image_path.parent.mkdir(parents=True, exist_ok=True)
        image_path.write_bytes(b"image")

        with mock.patch.object(
            content_generator,
            "generate_content",
            return_value=sample_content(),
        ) as generate_content, mock.patch.object(
            image_generator,
            "generate_image",
            return_value=image_path,
        ) as generate_image:
            content_generator.generate_approved_content(generate_images=True)

        # The unbound legacy artifact is not reused for an image-only retry:
        # the stale content is invalidated and the candidate is regenerated
        # with a fresh provenance binding.
        generate_content.assert_called_once()
        generate_image.assert_called_once()
        records = self.read_candidates()
        self.assertEqual(records[0]["content_generation_status"], "COMPLETED")
        self.assertEqual(records[0]["image_generation_status"], "COMPLETED")
        self.assertIsNotNone(records[0].get("generated_content_sha256"))
        self.assertIsNotNone(
            records[0].get("generated_content_candidate_claim_sha256")
        )


if __name__ == "__main__":
    unittest.main()
