"""TDD tests for candidate-parameterized live caption preflight."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from publishing import live_caption_preflight as preflight
from publishing import mbs_identity

import live_caption_preflight_runner as runner


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_file(path: Path, data: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return sha256_bytes(data)


def make_content(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "TREND ANGLE:\n"
        "A reported benchmark result.\n\n"
        "AUDIENCE INTEREST:\n"
        "Technology practitioners.\n\n"
        "HONEST HOOK:\n"
        "Opening fact with 26% detail.\n\n"
        "FACEBOOK CAPTION:\n"
        "Opening fact with 26% detail.\n\n"
        "Second paragraph gives context.\n\n"
        "Third paragraph explains impact.\n\n"
        "Fourth paragraph adds evidence.\n\n"
        "What do you think about this result?\n\n"
        "5 HASHTAGS:\n"
        "#MachineLearning #AIResearch #Benchmarking #TechNews #ModelEval\n\n"
        "IMAGE PROMPT:\n"
        "A clean conceptual visualization.\n",
        encoding="utf-8",
    )


def make_candidate(candidate_id: str, content_path: Path, image_path: Path) -> dict:
    return {
        "candidate_id": candidate_id,
        "generated_content_path": str(content_path),
        "generated_image_path": str(image_path),
        "content_paths": {"full_content": str(content_path)},
    }


def make_store(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(records), encoding="utf-8")


class LiveCaptionPreflightContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.trusted_root = self.root / "trusted_evidence"
        self.trusted_root.mkdir()
        root_patcher = mock.patch.object(
            preflight,
            "TRUSTED_EVIDENCE_ROOT",
            self.trusted_root,
        )
        root_patcher.start()
        self.addCleanup(root_patcher.stop)
        self.now = time.time()
        self.expected_fp = mbs_identity._fingerprint(mbs_identity.EXPECTED_IDENTITY)

    def _identity_evidence(self, name="id", captured_at=None):
        shot = self.root / f"{name}.png"
        xml = self.root / f"{name}.xml"
        write_file(shot, b"\x89PNG\r\n\x1a\nfakepng")
        xml.write_text(
            '<?xml version="1.0"?><hierarchy><node text="Randomly Wired, wiredrandomly" '
            'class="android.widget.TextView" bounds="[0,0][100,100]"/></hierarchy>',
            encoding="utf-8",
        )
        return {
            "screenshot": str(shot),
            "hierarchy_xml": xml.read_text(encoding="utf-8"),
            "captured_at": self.now if captured_at is None else captured_at,
        }

    def _context(self, candidate_id="cand_a", image_bytes=b"img-a", caption_text=None):
        content = self.root / candidate_id / "content.md"
        make_content(content)
        image = self.root / candidate_id / "image.png"
        img_sha = write_file(image, image_bytes)
        caption = caption_text or (
            "Opening fact with 26% detail.\n\n"
            "Second paragraph gives context.\n\n"
            "Third paragraph explains impact.\n\n"
            "Fourth paragraph adds evidence.\n\n"
            "What do you think about this result?\n\n"
            "#MachineLearning #AIResearch #Benchmarking #TechNews #ModelEval"
        )
        cap_path = self.root / candidate_id / "caption.txt"
        cap_sha = write_file(cap_path, caption.encode("utf-8"))
        store = self.root / f"{candidate_id}_candidates.json"
        make_store(store, [make_candidate(candidate_id, content, image)])
        from publishing.live_caption_preflight import CandidatePreflightContext

        return CandidatePreflightContext(
            candidate_id=candidate_id,
            candidate_store_path=store,
            content_path=content,
            image_path=image,
            expected_image_sha256=img_sha,
            caption_path=cap_path,
            expected_caption_sha256=cap_sha,
            destinations=("Randomly Wired", "wiredrandomly"),
            expected_fingerprint=self.expected_fp,
            identity_evidence=self._identity_evidence(candidate_id),
            result_dir=self.trusted_root / "results" / candidate_id,
        )

    def _deps(self, caption_text, preview_ok=True, caption_ok=True, quality_ok=True):
        calls = []

        def verify_identity(words, hierarchy_xml=None, screen="composer", baseline=None):
            calls.append(("verify_identity", screen))
            return {
                "verified": True,
                "fingerprint": self.expected_fp,
                "error_code": None,
                "evidence": {"screen": screen},
            }

        def attach(record, image_path, **kwargs):
            calls.append(("attach", str(image_path)))
            return {
                "ok": True,
                "status": "IMAGE_ATTACHMENT_VERIFIED",
                "sequence": ["ATTACH_OK"],
                "allow_caption_entry": True,
            }

        def match_preview(request, expected_path, expected_sha256):
            calls.append(("match_preview", str(expected_path), str(expected_sha256)))
            return {
                "status": "PREVIEW_VERIFIED" if preview_ok else "NO_MATCH",
                "best": {"score": 0.99 if preview_ok else 0.1},
            }

        def enter_caption(caption, post_entry=None):
            calls.append(("enter_caption", caption))
            return {"success": True, "error_code": None, "post_entry": post_entry}

        def verify_displayed_caption(caption, hierarchy_xml, words=None):
            calls.append(("verify_caption", caption))
            paragraphs = [p for p in caption.split("\n\n") if p.strip()]
            return {
                "status": "CAPTION_EXACT_MATCH" if caption_ok else "CAPTION_NOT_EXACTLY_VISIBLE",
                "verified": caption_ok,
                "paragraph_count": len(paragraphs),
                "paragraph_break_count": max(0, len(paragraphs) - 1),
                "hashtag_tokens": [t for t in caption.split() if t.startswith("#")],
            }

        def quality_gate(caption, **kwargs):
            calls.append(("quality", caption))
            return {
                "ok": quality_ok,
                "reasons": [] if quality_ok else ["quality"],
                "checks": {
                    "hashtag_count": "PASS" if quality_ok else "FAIL",
                    "readability": "PASS",
                    "factual_grounding": "PASS",
                    "engagement_distribution": "PASS",
                    "naturalness": "PASS",
                },
            }

        deps = {
            "calls": calls,
            "now": lambda: self.now,
            "foreground_activity": lambda: "com.facebook.pages.app/.bizcomposer.BizComposerEditActivity",
            "is_composer_edit_active": lambda activity: True,
            "capture_screenshot": lambda: str(self.root / "shot.png"),
            "capture_ui_hierarchy": lambda: '<?xml version="1.0"?><hierarchy><node class="android.widget.ImageView" bounds="[41,1046][1039,2048]"/></hierarchy>',
            "get_ocr_words": lambda shot: [{"text": "Randomly"}, {"text": "Wired"}],
            "verify_publish_identity": verify_identity,
            "attach_image_with_autox": attach,
            "match_preview": match_preview,
            "enter_caption_in_composer": enter_caption,
            "verify_displayed_caption": verify_displayed_caption,
            "quality_check": quality_gate,
            "validate_hierarchy_xml": lambda xml: isinstance(xml, str) and "<hierarchy" in xml,
        }
        # ensure screenshot file exists for hashable evidence
        write_file(self.root / "shot.png", b"\x89PNG\r\n\x1a\nshot")
        return deps

    def test_required_headings_match_generation_six_section_contract(self):
        from ai.content_writer import REQUIRED_SECTIONS
        from publishing.live_caption_preflight import (
            REQUIRED_CONTENT_HEADINGS,
            validate_preflight_context,
        )

        self.assertEqual(tuple(REQUIRED_CONTENT_HEADINGS), tuple(REQUIRED_SECTIONS))
        result = validate_preflight_context(self._context("cand_a"))
        self.assertTrue(result["ok"], result)

    def test_candidate_a_cannot_use_candidate_b_image(self):
        from publishing.live_caption_preflight import (
            IMAGE_ASSOCIATION_MISMATCH,
            IMAGE_HASH_MISMATCH,
            validate_preflight_context,
        )

        ctx_a = self._context("cand_a", image_bytes=b"image-a")
        ctx_b = self._context("cand_b", image_bytes=b"image-b")
        # Swap B image into A context while keeping A hashes/store
        from publishing.live_caption_preflight import CandidatePreflightContext

        bad = CandidatePreflightContext(**{**ctx_a.__dict__, "image_path": ctx_b.image_path})
        result = validate_preflight_context(bad)
        self.assertFalse(result["ok"])
        self.assertIn(result["error_code"], {IMAGE_HASH_MISMATCH, IMAGE_ASSOCIATION_MISMATCH})

    def test_old_candidate_defaults_cannot_leak(self):
        from publishing.live_caption_preflight import run_preflight

        ctx_b = self._context("cand_b", image_bytes=b"image-b-fresh")
        deps = self._deps(ctx_b.expected_caption_sha256 and "ignored")
        deps["assert_publish_action_allowed"] = lambda action="live_caption_preflight": {"dry_run": False}
        # make deps use actual caption text
        caption = ctx_b.caption_path.read_text(encoding="utf-8")
        deps["enter_caption_in_composer"] = lambda c, post_entry=None: deps["calls"].append(("enter_caption", c)) or {"success": True}
        deps["verify_displayed_caption"] = lambda c, h, words=None: deps["calls"].append(("verify_caption", c)) or {
            "status": "CAPTION_EXACT_MATCH", "verified": True,
            "paragraph_count": 6, "paragraph_break_count": 5,
            "hashtag_tokens": ["#MachineLearning", "#AIResearch", "#Benchmarking", "#TechNews", "#ModelEval"],
        }
        report = run_preflight(ctx_b, deps=deps)
        report_text = json.dumps(report)
        self.assertNotIn("cand_c77325cc680c5bb000b1a38e11fc7a8d", report_text)
        self.assertNotIn("0be246e3b38c1e79711fc5db440672a6df31b91fd7f7eab18fda1f6a7bbf3b10", report_text)
        self.assertEqual(report["candidate_id"], "cand_b")
        self.assertEqual(report["image_sha256"], ctx_b.expected_image_sha256)

    def test_failed_preflight_does_not_modify_publishing_records_or_create_reservation(self):
        from publishing.live_caption_preflight import run_preflight, CAPTION_HASH_MISMATCH
        from publishing.live_caption_preflight import CandidatePreflightContext

        ctx = self._context("cand_a")
        bad = CandidatePreflightContext(**{**ctx.__dict__, "expected_caption_sha256": "0" * 64})
        deps = self._deps("x")
        with mock.patch("publishing.dry_run_guard.assert_publish_action_allowed", return_value={"dry_run": False}), \
             mock.patch("publishing.meta_business_suite_publisher._write_publishing_records") as write:
            report = run_preflight(bad, deps=deps)
        self.assertFalse(report.get("ok"))
        self.assertEqual(report.get("error_code"), CAPTION_HASH_MISMATCH)
        write.assert_not_called()
        self.assertFalse(any(c[0] == "attach" for c in deps["calls"]))

    def test_exact_caption_hash_mismatch_rejects_before_device_calls(self):
        from publishing.live_caption_preflight import CAPTION_HASH_MISMATCH, validate_preflight_context
        from publishing.live_caption_preflight import CandidatePreflightContext

        ctx = self._context("cand_a")
        bad = CandidatePreflightContext(**{**ctx.__dict__, "expected_caption_sha256": "f" * 64})
        result = validate_preflight_context(bad)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], CAPTION_HASH_MISMATCH)

    def test_unauthorized_destinations_and_stale_identity_reject_before_device(self):
        from publishing.live_caption_preflight import (
            DESTINATION_NOT_AUTHORIZED,
            STALE_IDENTITY_EVIDENCE,
            validate_preflight_context,
        )
        from publishing.live_caption_preflight import CandidatePreflightContext

        ctx = self._context("cand_a")
        bad_dest = CandidatePreflightContext(**{**ctx.__dict__, "destinations": ("Randomly Wired", "someoneelse")})
        r1 = validate_preflight_context(bad_dest)
        self.assertEqual(r1["error_code"], DESTINATION_NOT_AUTHORIZED)

        stale = dict(ctx.identity_evidence)
        stale["captured_at"] = self.now - 301
        bad_stale = CandidatePreflightContext(**{**ctx.__dict__, "identity_evidence": stale})
        r2 = validate_preflight_context(bad_stale, now=self.now)
        self.assertEqual(r2["error_code"], STALE_IDENTITY_EVIDENCE)

    def test_static_orchestrator_mode_defers_only_live_identity_evidence(self):
        from publishing.live_caption_preflight import (
            CandidatePreflightContext,
            validate_preflight_context,
        )

        ctx = self._context("cand_a")
        no_evidence = CandidatePreflightContext(
            **{**ctx.__dict__, "identity_evidence": {}}
        )
        default_result = validate_preflight_context(no_evidence, now=self.now)
        self.assertFalse(default_result["ok"])

        static_result = validate_preflight_context(
            no_evidence,
            now=self.now,
            require_identity_evidence=False,
        )
        self.assertTrue(static_result["ok"], static_result)
        self.assertTrue(static_result["identity_evidence_deferred"])
        check_names = {
            check.get("check") for check in static_result["checks"]
        }
        self.assertIn("identity_evidence_deferred_to_publisher", check_names)
        self.assertNotIn("identity_evidence_fresh", check_names)

    def test_static_orchestrator_mode_keeps_static_fail_closed_gates(self):
        from publishing.live_caption_preflight import (
            CAPTION_HASH_MISMATCH,
            DESTINATION_NOT_AUTHORIZED,
            CandidatePreflightContext,
            validate_preflight_context,
        )

        ctx = self._context("cand_a")
        no_evidence = CandidatePreflightContext(
            **{**ctx.__dict__, "identity_evidence": {}}
        )
        bad_hash = CandidatePreflightContext(
            **{**no_evidence.__dict__, "expected_caption_sha256": "0" * 64}
        )
        hash_result = validate_preflight_context(
            bad_hash,
            now=self.now,
            require_identity_evidence=False,
        )
        self.assertEqual(hash_result["error_code"], CAPTION_HASH_MISMATCH)

        bad_destination = CandidatePreflightContext(
            **{
                **no_evidence.__dict__,
                "destinations": ("Randomly Wired", "someoneelse"),
            }
        )
        destination_result = validate_preflight_context(
            bad_destination,
            now=self.now,
            require_identity_evidence=False,
        )
        self.assertEqual(
            destination_result["error_code"], DESTINATION_NOT_AUTHORIZED
        )

    def test_report_keeps_the_validated_candidate_store_digest(self):
        import candidate_store
        from publishing.live_caption_preflight import run_preflight

        ctx = self._context("cand_b", image_bytes=b"image-b-fresh")
        caption = ctx.caption_path.read_text(encoding="utf-8")
        deps = self._deps(caption)
        deps["assert_publish_action_allowed"] = lambda action="live_caption_preflight": {"dry_run": False}
        original_records, original_digest = candidate_store.load_candidates_snapshot(
            ctx.candidate_store_path
        )

        def attach_and_mutate(_record, _image_path, **_kwargs):
            changed = [dict(original_records[0])]
            changed[0]["text"] = changed[0].get("text", "") + " changed"
            make_store(ctx.candidate_store_path, changed)
            return {
                "ok": True,
                "status": "IMAGE_ATTACHMENT_VERIFIED",
                "sequence": ["ATTACH_OK"],
                "allow_caption_entry": True,
            }

        deps["attach_image_with_autox"] = attach_and_mutate
        deps["enter_caption_in_composer"] = lambda caption, post_entry=None: {
            "success": True, "error_code": None, "post_entry": post_entry,
        }
        deps["verify_displayed_caption"] = lambda caption, hierarchy_xml, words=None: {
            "status": "CAPTION_EXACT_MATCH", "verified": True,
            "paragraph_count": 6, "paragraph_break_count": 5,
            "hashtag_tokens": ["#MachineLearning", "#AIResearch", "#Benchmarking", "#TechNews", "#ModelEval"],
        }
        deps["quality_check"] = lambda caption, **kwargs: {
            "ok": True, "reasons": [],
            "checks": {"hashtag_count": "PASS", "readability": "PASS"},
        }
        report = run_preflight(ctx, deps=deps)
        self.assertTrue(report.get("ok"), report)
        self.assertEqual(
            report["input_hashes"]["candidate_store_sha256"], original_digest
        )
        self.assertEqual(report["candidate_store_sha256"], original_digest)
        _current, current_digest = candidate_store.load_candidates_snapshot(
            ctx.candidate_store_path
        )
        self.assertNotEqual(current_digest, original_digest)

    def test_successful_preflight_writes_durable_report(self):
        from publishing.live_caption_preflight import run_preflight

        ctx = self._context("cand_b", image_bytes=b"image-b-fresh")
        caption = ctx.caption_path.read_text(encoding="utf-8")
        deps = self._deps(caption)
        deps["assert_publish_action_allowed"] = lambda action="live_caption_preflight": {"dry_run": False}
        deps["verify_displayed_caption"] = lambda c, h, words=None: {
            "status": "CAPTION_EXACT_MATCH", "verified": True,
            "paragraph_count": 6, "paragraph_break_count": 5,
            "hashtag_tokens": ["#MachineLearning", "#AIResearch", "#Benchmarking", "#TechNews", "#ModelEval"],
        }
        deps["quality_check"] = lambda caption, **kw: {
            "ok": True,
            "reasons": [],
            "checks": {
                "hashtag_count": "PASS",
                "readability": "PASS",
                "factual_grounding": "PASS",
                "engagement_distribution": "PASS",
                "naturalness": "PASS",
                "cta_distribution": "PASS",
            },
        }
        report = run_preflight(ctx, deps=deps)
        self.assertTrue(report.get("ok"), report)
        self.assertFalse(report.get("published"))
        self.assertFalse(report.get("submission_invoked"))
        self.assertEqual(report.get("candidate_id"), "cand_b")
        self.assertEqual(report.get("image_sha256"), ctx.expected_image_sha256)
        self.assertTrue(report.get("caption_exact_match"))
        self.assertTrue(report.get("preview_verified"))
        self.assertTrue(report.get("quality_passed"))
        self.assertEqual(report.get("caption_paragraph_count"), 6)
        self.assertEqual(len(report.get("hashtags") or []), 5)
        self.assertIn("#MachineLearning", report.get("hashtags") or [])
        result_files = list(ctx.result_dir.glob("*.json"))
        self.assertTrue(result_files)
        saved = json.loads(result_files[0].read_text(encoding="utf-8"))
        self.assertEqual(saved.get("candidate_id"), "cand_b")

    def test_report_writer_rejects_symlink_target(self):
        ctx = self._context("cand_a")
        target = ctx.result_dir / "live_caption_preflight_cand_a.json"
        target.parent.mkdir(parents=True)
        outside = self.root / "outside.json"
        outside.write_text("outside\n", encoding="utf-8")
        target.symlink_to(outside)

        with self.assertRaisesRegex(
            preflight.UnsafeReportPathError,
            "symlink",
        ):
            preflight._write_report(ctx, {"ok": True})

        self.assertTrue(target.is_symlink())
        self.assertEqual(outside.read_text(encoding="utf-8"), "outside\n")

    def test_report_writer_rejects_outside_and_traversal_result_dir(self):
        ctx = self._context("cand_a")
        outside = self.root / "outside-results"
        outside.mkdir()
        traversal = self.trusted_root / ".." / "escaped-results"

        for result_dir in (outside, traversal):
            with self.subTest(result_dir=result_dir):
                unsafe = type(ctx)(**{
                    **ctx.__dict__,
                    "result_dir": result_dir,
                })
                with self.assertRaises(preflight.UnsafeReportPathError):
                    preflight._write_report(unsafe, {"ok": True})
                self.assertFalse(list(outside.glob("*.json")))

    def test_report_writer_rejects_result_dir_symlink_escape(self):
        ctx = self._context("cand_a")
        outside = self.root / "outside-results"
        outside.mkdir()
        escaped = self.trusted_root / "escaped"
        escaped.symlink_to(outside, target_is_directory=True)
        unsafe = type(ctx)(**{
            **ctx.__dict__,
            "result_dir": escaped,
        })

        with self.assertRaisesRegex(
            preflight.UnsafeReportPathError,
            "symlink|non-directory",
        ):
            preflight._write_report(unsafe, {"ok": True})
        self.assertFalse(list(outside.glob("*.json")))

    def test_report_writer_rejects_non_regular_target(self):
        ctx = self._context("cand_a")
        target = ctx.result_dir / "live_caption_preflight_cand_a.json"
        target.mkdir(parents=True)

        with self.assertRaisesRegex(
            preflight.UnsafeReportPathError,
            "not a regular file",
        ):
            preflight._write_report(ctx, {"ok": True})
        self.assertTrue(target.is_dir())

    def test_report_writer_uses_owner_only_mode(self):
        ctx = self._context("cand_a")
        report = preflight._write_report(ctx, {"ok": True})
        target = Path(report["report_path"])

        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

    def test_report_writer_atomically_replaces_existing_report(self):
        ctx = self._context("cand_a")
        target = ctx.result_dir / "live_caption_preflight_cand_a.json"
        target.parent.mkdir(parents=True)
        target.write_text('{"ok": false}\n', encoding="utf-8")
        old_inode = target.stat().st_ino
        real_replace = os.replace

        with mock.patch.object(
            preflight.os,
            "replace",
            wraps=real_replace,
        ) as replace_mock:
            report = preflight._write_report(ctx, {"ok": True})

        replace_mock.assert_called_once()
        self.assertNotEqual(target.stat().st_ino, old_inode)
        saved = json.loads(target.read_text(encoding="utf-8"))
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["report_path"], report["report_path"])
        self.assertEqual(
            report["report_sha256"],
            hashlib.sha256(target.read_bytes()).hexdigest(),
        )

    def test_report_writer_cleans_temporary_file_after_interrupted_write(self):
        ctx = self._context("cand_a")
        target = ctx.result_dir / "live_caption_preflight_cand_a.json"
        target.parent.mkdir(parents=True)
        target.write_text('{"ok": false}\n', encoding="utf-8")

        with mock.patch.object(
            preflight.os,
            "fsync",
            side_effect=KeyboardInterrupt("interrupted"),
        ):
            with self.assertRaises(KeyboardInterrupt):
                preflight._write_report(ctx, {"ok": True})

        self.assertEqual(
            target.read_text(encoding="utf-8"),
            '{"ok": false}\n',
        )
        self.assertEqual(
            list(ctx.result_dir.glob(".*.tmp")),
            [],
        )

    def test_run_preflight_rejects_before_device_when_context_invalid(self):
        from publishing.live_caption_preflight import run_preflight, CANDIDATE_NOT_FOUND
        from publishing.live_caption_preflight import CandidatePreflightContext

        ctx = self._context("cand_a")
        # store has no matching candidate
        make_store(ctx.candidate_store_path, [make_candidate("other", ctx.content_path, ctx.image_path)])
        deps = self._deps("x")
        report = run_preflight(ctx, deps=deps)
        self.assertEqual(report.get("error_code"), CANDIDATE_NOT_FOUND)
        self.assertFalse(any(c[0] in {"attach", "enter_caption", "match_preview"} for c in deps["calls"]))

    def test_report_contains_only_context_b_identifiers(self):
        from publishing.live_caption_preflight import run_preflight

        ctx_a = self._context("cand_a", image_bytes=b"image-a")
        ctx_b = self._context("cand_b", image_bytes=b"image-b")
        caption = ctx_b.caption_path.read_text(encoding="utf-8")
        deps = self._deps(caption)
        deps["assert_publish_action_allowed"] = lambda action="live_caption_preflight": {"dry_run": False}
        deps["verify_displayed_caption"] = lambda c, h, words=None: {
            "status": "CAPTION_EXACT_MATCH", "verified": True,
            "paragraph_count": 6, "paragraph_break_count": 5,
            "hashtag_tokens": ["#MachineLearning", "#AIResearch", "#Benchmarking", "#TechNews", "#ModelEval"],
        }
        deps["quality_check"] = lambda caption, **kw: {"ok": True, "reasons": [], "checks": {"hashtag_count": "PASS", "readability": "PASS", "factual_grounding": "PASS", "engagement_distribution": "PASS", "naturalness": "PASS"}}
        report = run_preflight(ctx_b, deps=deps)
        text = json.dumps(report)
        self.assertIn("cand_b", text)
        self.assertIn(ctx_b.expected_image_sha256, text)
        self.assertNotIn("cand_a", text)
        self.assertNotIn(ctx_a.expected_image_sha256, text)

    def test_latest_preview_bounds_preserves_image_view_class(self):
        from publishing.live_caption_preflight import _latest_preview_bounds

        xml = (
            '<?xml version="1.0"?><hierarchy rotation="0">'
            '<node index="0" class="android.widget.FrameLayout" bounds="[0,0][1080,2400]">'
            '<node index="1" class="android.widget.ImageView" bounds="[92,368][215,491]"/>'
            '<node index="2" class="android.widget.ImageView" bounds="[41,1046][1039,2048]"/>'
            '</node></hierarchy>'
        )
        self.assertEqual(_latest_preview_bounds(xml), [41, 1046, 1039, 2048])

    def test_latest_preview_bounds_fails_closed_on_untrusted_hierarchy(self):
        from publishing.live_caption_preflight import _latest_preview_bounds

        non_root = (
            '<not-hierarchy><node class="android.widget.ImageView" '
            'bounds="[41,1046][1039,2048]"/></not-hierarchy>'
        )
        self.assertIsNone(_latest_preview_bounds(non_root))
        self.assertIsNone(_latest_preview_bounds("<hierarchy><node"))


if __name__ == "__main__":
    unittest.main()
