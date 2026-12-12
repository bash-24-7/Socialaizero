"""Mocked tests for Meta Business Suite automatic publishing (production).

No real Android interaction, no real posts. All transitions are mocked.
"""

import hashlib
import html
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from PIL import Image

import android_control
import candidate_store
import pipeline_orchestrator as pipeline
import publishing.meta_business_suite_attachment as attachment
import publishing.meta_business_suite_caption as caption_mod
import publishing.meta_business_suite_publisher as publisher
from publishing import live_composer_verification as composer_gates
from publishing import live_post_verification as post_gates
from publishing import mbs_content_verification as content_gates
from publishing import publish_reconciliation as reconciliation
from publishing import publication_capability as capability_mod

TEST_CANDIDATE_STORE_SHA256 = "a" * 64
CAPTION_WORDS = [
    {"text": "Auto", "top": 697, "left": 95, "width": 30, "height": 27, "confidence": 95.0},
    {"text": "publish", "top": 697, "left": 130, "width": 50, "height": 27, "confidence": 95.0},
    {"text": "caption", "top": 697, "left": 190, "width": 60, "height": 27, "confidence": 95.0},
    {"text": "test", "top": 697, "left": 260, "width": 25, "height": 27, "confidence": 95.0},
]
PHOTO_CONTROL = {
    "text": "Photo/video",
    "top": 1183,
    "left": 174,
    "width": 225,
    "height": 32,
    "confidence": 90.0,
    "center_x": 286.5,
    "center_y": 1199.0,
}
PICKER_MATCH = {
    "text": "image_12345",
    "top": 300,
    "left": 200,
    "width": 100,
    "height": 20,
    "confidence": 88.0,
    "center_x": 250.0,
    "center_y": 310.0,
}
CAPTION_OK = {
    "success": True,
    "error_code": "CAPTION_ENTERED",
    "caption_verified": True,
}
COMPOSER = publisher.STATE_NEW_POST_COMPOSER
FINAL_REVIEW = publisher.STATE_FINAL_REVIEW


def word(text, center_x, center_y, width=100, height=20, confidence=90.0):
    return {
        "text": text,
        "top": center_y - height / 2,
        "left": center_x - width / 2,
        "width": width,
        "height": height,
        "confidence": confidence,
        "center_x": float(center_x),
        "center_y": float(center_y),
    }


def control(text, center_x, center_y):
    return word(text, center_x, center_y)


def hierarchy_node(
    text="",
    bounds="[21,2204][1059,2317]",
    enabled="true",
    clickable="true",
    class_name="android.widget.Button",
    resource_id="",
    content_desc="",
    package="com.facebook.pages.app",
):
    attributes = {
        "text": text,
        "resource-id": resource_id,
        "class": class_name,
        "content-desc": content_desc,
        "clickable": clickable,
        "enabled": enabled,
        "bounds": bounds,
        "package": package,
    }
    rendered = " ".join(
        f'{name}="{html.escape(value, quote=True)}"'
        for name, value in attributes.items()
    )
    return f"<node {rendered} />"


def hierarchy_xml(*nodes):
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
        '<hierarchy rotation="0">'
        + "".join(nodes)
        + "</hierarchy>"
    )


FINAL_REVIEW_HIERARCHY = hierarchy_xml(
    hierarchy_node(
        text="Post",
        bounds="[800,2180][1000,2220]",
        resource_id="com.facebook.pages.app:id/publish_button",
    )
)

VERIFIED_DESTINATIONS = [
    {
        "platform": platform,
        "expected_identity": identity,
        "status": post_gates.DESTINATION_VERIFIED,
        "reason_code": None,
        "destination_identity": {"status": "VERIFIED"},
        "post_identity": {"status": "FOUND", "post_id": "123456789"},
        "caption": {"status": "CAPTION_EXACT_MATCH"},
        "image": {"status": "MATCHED", "score": 0.98},
        "timestamp": {"status": "FOUND", "value": "Just now"},
        "transaction": {"status": "UNKNOWN"},
        "screen_confirmation": {
            "observed": True, "source": "hierarchy",
            "role": "corroboration_only",
        },
        "evidence": {"screenshot_sha256": "abc", "hierarchy_sha256": "def"},
    }
    for platform, identity in post_gates.EXPECTED_DESTINATIONS.items()
]

OBSERVATION = {
    "screenshot": "/published.png",
    "screenshot_sha256": "abc",
    "hierarchy": "/published.xml",
    "hierarchy_xml": FINAL_REVIEW_HIERARCHY,
    "hierarchy_sha256": "def",
    "captured_at": 1795810000.0,
    "words": CAPTION_WORDS,
    "activity": "BizAppRootActivity",
}


def enabled_next_detection(center_x=300, center_y=500):
    next_control = control("Next", center_x, center_y)
    next_control.update({"enabled": True, "clickable": True})
    return {
        "status": "NEXT_FOUND_ENABLED",
        "error_code": None,
        "control": next_control,
    }


def scoped_taps(tap_mock, *, intent=None, center_x=None, center_y=None):
    """Return exact scoped-tap calls, preserving intent/label assertions."""
    calls = []
    for call in tap_mock.call_args_list:
        if intent is not None and call.kwargs.get("intent") != intent:
            continue
        scoped_control = call.args[0] if call.args else call.kwargs.get("control")
        if not isinstance(scoped_control, dict):
            continue
        if center_x is not None and scoped_control.get("center_x") != center_x:
            continue
        if center_y is not None and scoped_control.get("center_y") != center_y:
            continue
        calls.append(call)
    return calls


def make_candidate(
    candidate_id="cand_pub_1",
    research_status="COMPLETED",
    content_status="COMPLETED",
    ai_status="APPROVED_FOR_RESEARCH",
    evidence_verdict=None,
    evidence_verification_status=None,
    generated_content_path=None,
    generated_image_path=None,
    validation_status="VALID",
    completeness="COMPLETE",
    research_report=None,
    research_report_sha256=None,
    research_candidate_id=None,
    evidence_verification=None,
):
    candidate = {
        "candidate_id": candidate_id,
        "author": "@test",
        "text": "Test candidate about AI safety.",
        "content_generation_status": content_status,
        "ai_review_status": ai_status,
        "research_status": research_status,
        "evidence_verdict": evidence_verdict,
        "evidence_verification_status": evidence_verification_status,
        "research_report": research_report,
        "research_report_sha256": research_report_sha256,
        "research_candidate_id": research_candidate_id,
        "evidence_verification": evidence_verification,
        "generated_content_path": generated_content_path,
        "generated_image_path": generated_image_path,
        "validation_status": validation_status,
        "completeness": completeness,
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
    return candidate


def write_verified_evidence(temp_dir, candidate_id="cand_pub_1"):
    """A synthetic, fully verified evidence package for workflow tests."""
    today = date.today().isoformat()
    claim_digest = candidate_store.candidate_claim_sha256(
        make_candidate(candidate_id)
    )
    report_path = Path(temp_dir) / f"research_{candidate_id}.json"
    report = {
        "candidate_id": candidate_id,
        "candidate_claim_sha256": claim_digest,
        "status": "completed",
        "sources": [
            {
                "url": "https://alpha.example/news/a",
                "title": "Independent report A",
                "date_published": today,
                "page_text": (
                    "A detailed current report about the candidate topic."
                ),
            },
            {
                "url": "https://beta.example/news/b",
                "title": "Independent report B",
                "date_published": today,
                "page_text": (
                    "A second detailed current report confirming the topic."
                ),
            },
        ],
    }
    report_path.write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    report_sha256 = hashlib.sha256(report_path.read_bytes()).hexdigest()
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
        "research_report_sha256": report_sha256,
        "candidate_claim_sha256": claim_digest,
    }
    return str(report_path), verification, report_sha256


# A caption that satisfies the mandatory final-caption quality gate:
# a specific hook, readable paragraphs, one interaction prompt and exactly
# five relevant hashtags.
# No line may look like a ``SECTION:`` heading: the generated-content
# section parser stops a section at the first header-like line.
COMPLIANT_CAPTION = (
    "Auto publish caption test records a research team running a machine "
    "learning model experiment on AI safety benchmarks with two independent "
    "sources.\n\n"
    "The software engineering team described the experiment setup and the "
    "limits of the published result in the research report.\n\n"
    "The authors stated the limits clearly and did not claim a broader "
    "result.\n\n"
    "What would you test next?"
)

FIVE_HASHTAGS = (
    "#MachineLearning #ArtificialIntelligence #SoftwareEngineering "
    "#TechResearch #AIExperiment"
)


def write_content_file(
    temp_dir, candidate_id="cand_pub_1", facebook=COMPLIANT_CAPTION
):
    content_dir = Path(temp_dir) / "output" / "content" / candidate_id
    content_dir.mkdir(parents=True, exist_ok=True)
    content = (
        f"FACEBOOK CAPTION:\n{facebook}\n\n5 HASHTAGS:\n{FIVE_HASHTAGS}\n"
    )
    path = content_dir / "full_content.txt"
    path.write_text(content, encoding="utf-8")
    return str(path)


def write_image_file(temp_dir, candidate_id="cand_pub_1"):
    path = Path(temp_dir) / "output" / "content" / candidate_id / "image_12345.png"
    Image.new("RGB", (2, 2), "white").save(path)
    return path


def _test_attachment_identity(record):
    """Build the exact private attachment identity for a hermetic test."""
    if not isinstance(record, dict):
        return None
    raw_path = record.get("generated_image_path")
    if not raw_path:
        return None
    path = Path(raw_path)
    if not path.is_file():
        return None
    try:
        with Image.open(path) as image:
            dimensions = tuple(int(value) for value in image.size)
    except Exception:
        return None
    return {
        "filename": path.name,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "dimensions": dimensions,
        "export_path": str(path),
    }


def publish_with_test_capability(candidate_id, **kwargs):
    """Issue a real single-use capability through the trusted test issuer.

    Production code has no test bypass. Hermetic tests issue the same
    opaque, fully-bound capability used by the orchestrator in a private
    temporary state file and pass it directly to the publisher.
    """
    record = kwargs.pop("record", None)
    snapshot_record, snapshot_digest = (
        caption_mod.load_candidate_snapshot_by_id(candidate_id)
    )
    if record is None:
        record = snapshot_record
    identity = kwargs.pop("attachment_identity", None)
    if identity is None:
        identity = _test_attachment_identity(record)
    if record is None or identity is None or not snapshot_digest:
        # Candidate-not-found and attachment-invalid negative paths must not
        # manufacture a partially-bound capability.
        return publisher.publish_candidate(candidate_id, **kwargs)

    default_fingerprint, default_day = (
        publisher._current_capability_policy_binding()
    )
    policy_fingerprint = kwargs.pop(
        "publication_policy_fingerprint", default_fingerprint
    )
    logical_day = kwargs.pop("publication_logical_day", default_day)
    expected_store_digest = kwargs.pop(
        "expected_candidate_store_sha256", snapshot_digest
    )
    binding = publisher.build_publication_binding(
        record, snapshot_digest
    )
    with tempfile.TemporaryDirectory() as temp_dir:
        state_path = Path(temp_dir) / "publication_capabilities.json"
        issued = capability_mod.issue_capability(
            candidate_id=candidate_id,
            candidate_claim_sha256=binding["candidate_claim_sha256"],
            candidate_store_sha256=binding["candidate_store_sha256"],
            caption_sha256=binding["caption_sha256"],
            content_sha256=binding["content_sha256"],
            evidence_research_sha256=binding[
                "evidence_research_sha256"
            ],
            authorized_destinations=binding["authorized_destinations"],
            policy_fingerprint=policy_fingerprint,
            logical_day=logical_day,
            attachment_identity=identity,
            expected_mbs_fingerprint=publisher.identity_mod.expected_fingerprint(),
            state_path=state_path,
            now=None,
        )
        kwargs.setdefault(
            "publication_policy_fingerprint", policy_fingerprint
        )
        kwargs.setdefault("publication_logical_day", logical_day)
        kwargs.setdefault(
            "expected_candidate_store_sha256", expected_store_digest
        )
        return publisher.publish_candidate(
            candidate_id,
            attachment_identity=identity,
            publication_capability=issued["capability"],
            publication_capability_state_path=state_path,
            **kwargs,
        )


class CandidateTestCase(unittest.TestCase):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(
            os.environ,
            {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
        )
        env.start()
        self.addCleanup(env.stop)
        # Every test uses a private publishing-records file.  The repository's
        # own records file is never read or written by a test, and the
        # cross-process lock is always taken on a temporary path.
        records_temp = tempfile.TemporaryDirectory()
        self.addCleanup(records_temp.cleanup)
        records_patcher = mock.patch.object(
            publisher,
            "PUBLISHING_RECORDS_FILE",
            Path(records_temp.name) / "publishing_records.json",
        )
        records_patcher.start()
        self.addCleanup(records_patcher.stop)

    def _patch_dirs(self, temp_dir):
        patchers = [
            mock.patch.object(attachment, "BASE_DIR", Path(temp_dir)),
            mock.patch.object(
                attachment, "CONTENT_OUTPUT_DIR", Path(temp_dir) / "output" / "content"
            ),
            mock.patch.object(caption_mod, "BASE_DIR", Path(temp_dir)),
            mock.patch.object(
                caption_mod, "CONTENT_OUTPUT_DIR", Path(temp_dir) / "output" / "content"
            ),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)

    def verified_candidate(self, **kwargs):
        """Candidate with a complete, valid evidence package by default."""
        evidence_temp = tempfile.TemporaryDirectory()
        self.addCleanup(evidence_temp.cleanup)
        candidate_id = kwargs.get("candidate_id", "cand_pub_1")
        report_path, verification, report_sha256 = write_verified_evidence(
            evidence_temp.name, candidate_id
        )
        candidate = make_candidate(**kwargs)
        defaults = {
            "research_status": "COMPLETED",
            "evidence_verification_status": "COMPLETED",
            "evidence_verdict": "VERIFIED_FOR_CONTENT",
            "research_report": report_path,
            "research_report_sha256": report_sha256,
            "research_candidate_id": candidate_id,
            "evidence_verification": verification,
        }
        for key, value in defaults.items():
            if candidate.get(key) is None:
                candidate[key] = value
        return candidate


class PublisherCheckEligibilityTests(CandidateTestCase):
    def test_eligible_candidate_returns_caption_and_image(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            content_path = write_content_file(temp_dir)
            image_path = write_image_file(temp_dir)
            candidate = self.verified_candidate(
                generated_content_path=content_path,
                generated_image_path=str(image_path),
            )
            result = publisher.check_eligibility(candidate)

        self.assertTrue(result["eligible"])
        self.assertEqual(result["candidate_id"], "cand_pub_1")
        self.assertIn("caption", result)
        self.assertIn("Auto publish caption test", result["caption"])
        self.assertIn("image_12345.png", result["image_path"])

    def test_records_reader_uses_shared_cross_process_lock(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "publishing_records.json"
            path.write_text("[]", encoding="utf-8")
            with mock.patch.object(
                publisher, "PUBLISHING_RECORDS_FILE", path
            ), mock.patch.object(
                publisher.records_store, "records_lock",
                return_value=mock.MagicMock(),
            ) as lock:
                records = publisher.load_publishing_records()
        self.assertEqual(records, [])
        lock.assert_called_once_with(
            path, timeout=publisher.RECORDS_LOCK_TIMEOUT
        )

    def test_evidence_gate_is_independently_enforced_at_eligibility(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            candidate = self.verified_candidate(
                generated_content_path=write_content_file(temp_dir),
                generated_image_path=str(write_image_file(temp_dir)),
            )
            with mock.patch.object(
                publisher, "validate_evidence_for_candidate",
                return_value={
                    "ok": False, "error_code": "EVIDENCE_NOT_VERIFIED",
                    "reasons": ["Stored evidence no longer verifies."],
                },
            ), mock.patch.object(
                publisher, "check_content_approval",
                return_value={
                    "approved": True, "status": "APPROVED",
                    "reasons": [], "mode": "EVIDENCE_VERIFIED",
                },
            ):
                result = publisher.check_eligibility(candidate)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["error_code"], "CANDIDATE_REJECTED")
        self.assertEqual(
            result["evidence_error_code"], "EVIDENCE_NOT_VERIFIED"
        )

    def test_evidence_gate_exception_blocks_pre_publish(self):
        candidate = self.verified_candidate()
        with mock.patch.object(
            publisher, "validate_evidence_for_candidate",
            side_effect=RuntimeError("verifier crashed"),
        ):
            result = publisher.check_eligibility(candidate)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["error_code"], "EVIDENCE_GATE_ERROR")
        self.assertIn("verifier crashed", result["error"])

    def test_rejected_candidate_blocked(self):
        candidate = make_candidate(ai_status="REJECTED")
        result = publisher.check_eligibility(candidate)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["error_code"], "CANDIDATE_REJECTED")

    def test_truncated_extraction_blocked(self):
        candidate = make_candidate(
            validation_status="NEEDS_REVIEW", completeness="TRUNCATED"
        )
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

    def test_rejected_extraction_blocked(self):
        candidate = make_candidate(
            validation_status="REJECTED", completeness="COMPLETE"
        )
        result = publisher.check_eligibility(candidate)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["error_code"], "CANDIDATE_REJECTED")

    def test_research_incomplete_blocked(self):
        candidate = self.verified_candidate(research_status="PARTIAL")
        result = publisher.check_eligibility(candidate)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["error_code"], "CANDIDATE_REJECTED")
        self.assertTrue(any(
            "Research is not completed" in reason
            for reason in result["approval"]["reasons"]
        ))

    def test_evidence_incomplete_blocked(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            content_path = write_content_file(temp_dir)
            image_path = write_image_file(temp_dir)
            candidate = self.verified_candidate(
                generated_content_path=content_path,
                generated_image_path=str(image_path),
                evidence_verification_status="ERROR",
            )
            result = publisher.check_eligibility(candidate)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["error_code"], "CANDIDATE_REJECTED")
        self.assertTrue(any(
            "verification" in reason.lower()
            for reason in result["approval"]["reasons"]
        ))

    def test_content_not_complete_blocked(self):
        candidate = self.verified_candidate(content_status="PARTIAL")
        result = publisher.check_eligibility(candidate)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["error_code"], "CANDIDATE_CONTENT_NOT_COMPLETE")

    def test_missing_caption_file_blocked(self):
        candidate = self.verified_candidate(generated_content_path=None)
        result = publisher.check_eligibility(candidate)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["error_code"], "CAPTION_FILE_MISSING")

    def test_missing_image_blocked(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            content_path = write_content_file(temp_dir)
            candidate = self.verified_candidate(
                generated_content_path=content_path,
                generated_image_path=None,
            )
            result = publisher.check_eligibility(candidate)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["error_code"], "IMAGE_NOT_FOUND")

    def test_invalid_candidate_blocked(self):
        result = publisher.check_eligibility("not-a-dict")
        self.assertFalse(result["eligible"])
        self.assertEqual(result["error_code"], "INVALID_CANDIDATE")


class NextButtonDetectionTests(unittest.TestCase):
    """Conservative OCR plus accessibility-hierarchy Next detection."""

    def test_ocr_detects_next_and_hierarchy_confirms_enabled(self):
        words = [word("Next", 540, 2260)]
        xml = hierarchy_xml(hierarchy_node(text="Next"))

        self.assertEqual(
            publisher.identify_next_button(words)["text"], "Next"
        )
        detection = publisher.detect_next_button(
            words, hierarchy_xml=xml
        )

        self.assertEqual(detection["status"], "NEXT_FOUND_ENABLED")
        self.assertEqual(detection["source"], "ocr+hierarchy")
        self.assertTrue(detection["ocr_detected"])
        self.assertEqual(detection["control"]["center_x"], 540.0)
        self.assertEqual(detection["control"]["center_y"], 2260.5)

    def test_ocr_misses_next_but_hierarchy_finds_enabled_button(self):
        words = [word("Photo/video", 286.5, 1199.0)]
        xml = hierarchy_xml(
            hierarchy_node(
                text="",
                content_desc="Next",
                class_name="android.view.ViewGroup",
                resource_id="com.facebook.pages.app:id/next_button",
            )
        )

        detection = publisher.detect_next_button(
            words, hierarchy_xml=xml
        )

        self.assertEqual(detection["status"], "NEXT_FOUND_ENABLED")
        self.assertEqual(detection["source"], "hierarchy")
        self.assertFalse(detection["ocr_detected"])
        self.assertEqual(
            detection["control"]["resource_id"],
            "com.facebook.pages.app:id/next_button",
        )

    def test_hierarchy_reports_disabled_next_without_claiming_enabled(self):
        xml = hierarchy_xml(
            hierarchy_node(
                text="Next",
                enabled="false",
                clickable="false",
                bounds="[21,2204][1059,2317]",
            )
        )

        detection = publisher.detect_next_button(
            [], hierarchy_xml=xml
        )

        self.assertEqual(detection["status"], "NEXT_FOUND_DISABLED")
        self.assertEqual(detection["error_code"], "NEXT_BUTTON_DISABLED")
        self.assertFalse(detection["control"]["enabled"])
        self.assertFalse(detection["control"]["clickable"])

    def test_visible_text_label_is_not_a_clickable_button(self):
        xml = hierarchy_xml(
            hierarchy_node(
                text="Next",
                class_name="android.widget.TextView",
                enabled="true",
                clickable="false",
            )
        )

        detection = publisher.detect_next_button(
            [], hierarchy_xml=xml
        )

        self.assertEqual(detection["status"], "NEXT_NOT_FOUND")
        self.assertIsNone(detection["control"])

    @staticmethod
    def _nested_next_xml(*, parent_clickable="true", parent_enabled="true",
                         parent_bounds="[21,2204][1059,2317]",
                         child_bounds="[495,2234][586,2287]"):
        parent = hierarchy_node(
            class_name="android.widget.Button",
            clickable=parent_clickable,
            enabled=parent_enabled,
            bounds=parent_bounds,
        )[:-2]
        child = hierarchy_node(
            text="Next",
            content_desc="Next",
            class_name="android.view.ViewGroup",
            clickable="false",
            enabled="true",
            bounds=child_bounds,
        )
        return hierarchy_xml(parent + ">" + child + "</node>")

    def test_labeled_child_inside_clickable_parent_is_enabled_control(self):
        words = [word("Next", 540, 2260)]
        detection = publisher.detect_next_button(
            words, hierarchy_xml=self._nested_next_xml()
        )

        self.assertEqual(detection["status"], "NEXT_FOUND_ENABLED")
        self.assertIsNone(detection["error_code"])
        self.assertTrue(detection["ocr_detected"])
        self.assertEqual(detection["control"]["bounds"],
                         "[21,2204][1059,2317]")
        self.assertEqual(detection["control"]["center_y"], 2260.5)

    def test_non_containing_clickable_ancestor_does_not_enable_label(self):
        detection = publisher.detect_next_button(
            [], hierarchy_xml=self._nested_next_xml(
                parent_bounds="[21,100][1059,200]",
            )
        )

        self.assertIn(
            detection["status"],
            ("NEXT_NOT_FOUND", "NEXT_HIERARCHY_UNAVAILABLE"),
        )
        self.assertIsNone(detection["control"])

    def test_disabled_clickable_ancestor_is_not_enabled(self):
        detection = publisher.detect_next_button(
            [], hierarchy_xml=self._nested_next_xml(parent_enabled="false")
        )

        self.assertEqual(detection["status"], "NEXT_FOUND_DISABLED")
        self.assertEqual(detection["error_code"], "NEXT_BUTTON_DISABLED")
        self.assertFalse(detection["control"]["enabled"])

    def test_multiple_plausible_next_controls_are_ambiguous(self):
        xml = hierarchy_xml(
            hierarchy_node(text="Next", bounds="[0,100][200,200]"),
            hierarchy_node(text="Next", bounds="[0,2200][1080,2320]"),
        )

        detection = publisher.detect_next_button(
            [], hierarchy_xml=xml
        )

        self.assertEqual(detection["status"], "NEXT_AMBIGUOUS")
        self.assertEqual(detection["error_code"], "NEXT_BUTTON_AMBIGUOUS")
        self.assertIsNone(detection["control"])
        self.assertEqual(detection["candidate_count"], 2)

    def test_unrelated_buttons_are_not_selected(self):
        xml = hierarchy_xml(
            hierarchy_node(text="Next steps", bounds="[0,100][300,200]"),
            hierarchy_node(text="Back", bounds="[0,2200][200,2320]"),
            hierarchy_node(
                text="Next",
                bounds="[0,500][200,600]",
                package="com.other.app",
            ),
        )

        detection = publisher.detect_next_button(
            [], hierarchy_xml=xml
        )

        self.assertEqual(detection["status"], "NEXT_NOT_FOUND")
        self.assertIsNone(detection["control"])
        self.assertIsNone(publisher.identify_next_button(
            [word("Next steps", 100, 100)]
        ))

    def test_missing_or_malformed_hierarchy_fails_closed(self):
        for xml in (
            "",
            "<hierarchy><node",
            "<not-a-hierarchy />",
            hierarchy_xml(
                hierarchy_node(text="Next", bounds="not-bounds")
            ),
        ):
            with self.subTest(xml=xml):
                detection = publisher.detect_next_button(
                    [word("Next", 540, 2260)], hierarchy_xml=xml
                )
                self.assertIn(
                    detection["status"],
                    ("NEXT_HIERARCHY_UNAVAILABLE", "NEXT_NOT_FOUND"),
                )
                self.assertNotEqual(
                    detection["status"], "NEXT_FOUND_ENABLED"
                )
                self.assertIsNone(detection["control"])

    def test_hierarchy_capture_timeout_fails_closed(self):
        with mock.patch.object(
            publisher,
            "capture_ui_hierarchy",
            side_effect=RuntimeError(
                "Shizuku command timed out after 30s: uiautomator dump"
            ),
        ):
            detection = publisher.detect_next_button(
                [word("Next", 540, 2260)]
            )

        self.assertEqual(
            detection["status"], "NEXT_HIERARCHY_UNAVAILABLE"
        )
        self.assertEqual(
            detection["error_code"], "NEXT_HIERARCHY_UNAVAILABLE"
        )
        self.assertIsNone(detection["control"])


class UiHierarchyCaptureTests(unittest.TestCase):
    """UI hierarchy capture stays on the centralized rish command path."""

    def test_capture_uses_uiautomator_dump_and_extracts_xml(self):
        xml = hierarchy_xml(hierarchy_node(text="Next"))
        output = (
            "UI hierchary dumped to: /sdcard/socialai_zero_ui.xml\n"
            + xml
            + "\n"
        )

        with mock.patch.object(
            android_control, "_run_device_command", return_value=output
        ) as rish:
            captured = android_control.capture_ui_hierarchy()

        self.assertEqual(captured, xml)
        command = rish.call_args.args[0]
        self.assertIn("uiautomator dump", command)
        self.assertIn("cat /sdcard/socialai_zero_ui.xml", command)
        self.assertNotIn("monkey", command)

    def test_capture_without_xml_raises(self):
        with mock.patch.object(
            android_control,
            "_run_device_command",
            return_value="ERROR: could not dump UI hierarchy",
        ):
            with self.assertRaises(RuntimeError):
                android_control.capture_ui_hierarchy()

    def test_capture_rish_timeout_raises_clear_error(self):
        with mock.patch.object(
            android_control,
            "_run_device_command",
            side_effect=RuntimeError(
                "Shizuku command timed out after 30s: uiautomator dump"
            ),
        ):
            with self.assertRaises(RuntimeError) as error:
                android_control.capture_ui_hierarchy()

        self.assertIn("timed out", str(error.exception))


class ComposerPreviewStabilizationTests(unittest.TestCase):
    """Bounded edge scrolls reveal a preview hidden by the long caption."""

    def test_edge_scroll_stays_in_list_margin_outside_text_field(self):
        with mock.patch.object(publisher, "_run_device_command") as rish_mock, \
             mock.patch.object(publisher.time, "sleep"):
            gesture = publisher._scroll_composer_edge(
                "up", [41, 625, 1039, 2137], 700
            )
        self.assertEqual(gesture, [47, 1731, 47, 1031])
        rish_mock.assert_called_once_with(
            "input swipe 47 1731 47 1031 500", timeout=30
        )

    def test_absent_preview_node_is_revealed_by_edge_scroll(self):
        list_xml = hierarchy_xml(
            hierarchy_node(
                bounds="[41,625][1039,2137]",
                class_name="androidx.recyclerview.widget.RecyclerView",
            )
        )
        absent = {
            "bounds": None,
            "hierarchy_xml": list_xml,
            "status": "INVALID_THUMBNAIL_BOUNDS",
            "match": {"status": "INVALID_THUMBNAIL_BOUNDS", "best": None},
        }
        verified = {
            "bounds": [41, 628, 1039, 1626],
            "hierarchy_xml": list_xml,
            "status": "PREVIEW_VERIFIED",
            "match": {"status": "PREVIEW_VERIFIED", "best": {"score": 0.982}},
        }
        with mock.patch.object(
            composer_gates, "capture_preview_observation",
            side_effect=[absent, verified]
        ), mock.patch.object(
            publisher, "_scroll_composer_edge",
            return_value=[47, 1731, 47, 1031]
        ) as scroll_mock, mock.patch.object(
            publisher, "_dismiss_keyboard", return_value=True
        ):
            result = publisher._stabilize_composer_preview(
                Path("/image.png"), Path("/evidence")
            )
        self.assertEqual(result["status"], "PREVIEW_VERIFIED")
        self.assertEqual(len(result["scroll_attempts"]), 1)
        self.assertEqual(
            result["scroll_attempts"][0]["reason"], "preview_node_absent"
        )
        scroll_mock.assert_called_once_with("up", [41, 625, 1039, 2137], 700)


class ScreenIdentificationActivityTests(unittest.TestCase):
    """Foreground activity disambiguates MBS's shared OCR hints."""

    def test_review_activity_wins_over_write_hint(self):
        words = [word("write", 100, 700), word("Publish", 900, 2200)]
        self.assertEqual(
            publisher.identify_screen(
                words, activity="com.facebook.pages.app/BizComposerSettingActivity"
            ),
            publisher.STATE_FINAL_REVIEW,
        )

    def test_composer_activity_wins_over_share_hint(self):
        words = [word("Share", 900, 2200)]
        self.assertEqual(
            publisher.identify_screen(
                words, activity="com.facebook.pages.app/BizComposerEditActivity"
            ),
            publisher.STATE_NEW_POST_COMPOSER,
        )

    def test_published_confirmation_wins_over_review_activity(self):
        words = [word("Your post is live", 500, 1200)]
        self.assertEqual(
            publisher.identify_screen(
                words, activity="com.facebook.pages.app/BizComposerSettingActivity"
            ),
            publisher.STATE_PUBLISHED,
        )

    def test_without_activity_keeps_ocr_only_behavior(self):
        words = [word("write", 100, 700), word("Publish", 900, 2200)]
        self.assertEqual(
            publisher.identify_screen(words),
            publisher.STATE_NEW_POST_COMPOSER,
        )


class PublisherWorkflowTests(CandidateTestCase):
    """Mocked end-to-end workflow tests; all transitions are patched."""

    def setUp(self):
        super().setUp()
        self._records_temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._records_temp.cleanup)
        patcher = mock.patch.object(
            publisher,
            "PUBLISHING_RECORDS_FILE",
            Path(self._records_temp.name) / "publishing_records.json",
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        env = mock.patch.dict(
            os.environ,
            {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
        )
        env.start()
        self.addCleanup(env.stop)

    def _mock_record(self, temp_dir):
        report_path, verification, report_sha256 = write_verified_evidence(
            temp_dir
        )
        return make_candidate(
            generated_content_path=write_content_file(temp_dir),
            generated_image_path=str(write_image_file(temp_dir)),
            evidence_verdict="VERIFIED_FOR_CONTENT",
            evidence_verification_status="COMPLETED",
            research_report=report_path,
            research_report_sha256=report_sha256,
            research_candidate_id="cand_pub_1",
            evidence_verification=verification,
            research_status="COMPLETED",
        )

    def _workflow_patches(self, record, states=None):
        states = states or [
            COMPOSER, FINAL_REVIEW, FINAL_REVIEW,
        ]
        return [
            (caption_mod, "load_candidate_snapshot_by_id", mock.MagicMock(return_value=(record, TEST_CANDIDATE_STORE_SHA256))),
            (publisher, "is_published", mock.MagicMock(return_value=False)),
            (publisher, "launch_meta_business_suite", mock.MagicMock()),
            (publisher, "_wait_for_composer", mock.MagicMock(return_value=CAPTION_WORDS)),
            (publisher, "identify_screen", mock.MagicMock(side_effect=list(states))),
            (publisher, "identify_create_post_control", mock.MagicMock()),
            (publisher, "_execute_scoped_tap", mock.MagicMock()),
            (caption_mod, "enter_caption_in_composer", mock.MagicMock(return_value=dict(CAPTION_OK))),
            (attachment, "get_ocr_words", mock.MagicMock(return_value=CAPTION_WORDS)),
            (attachment, "is_composer_edit_active", mock.MagicMock(return_value=True)),
            (attachment, "get_foreground_activity", mock.MagicMock(
                return_value="com.facebook.pages.app/BizComposerSettingActivity"
            )),
            (attachment, "capture_screenshot", mock.MagicMock(return_value=Path("/composer.png"))),
            (attachment, "identify_photo_video_control", mock.MagicMock(return_value=PHOTO_CONTROL)),
            (caption_mod, "verify_caption_entry", mock.MagicMock(return_value=dict(CAPTION_OK))),
            (attachment, "open_media_picker", mock.MagicMock(
                return_value={"screenshot": Path("/picker.png"), "controls": [{"text": "Gallery"}]}
            )),
            (attachment, "find_generated_image_in_picker", mock.MagicMock(return_value=PICKER_MATCH)),
            (attachment, "select_image", mock.MagicMock()),
            (attachment, "verify_attachment", mock.MagicMock(return_value={"text": "1 image", "confidence": 85.0})),
            (publisher, "detect_next_button", mock.MagicMock(
                return_value=enabled_next_detection()
            )),
            (publisher, "find_publish_control_candidates", mock.MagicMock(return_value=[control("Post", 900.0, 2200.0)])),
            (publisher, "capture_ui_hierarchy", mock.MagicMock(return_value=FINAL_REVIEW_HIERARCHY)),
            (publisher, "verify_publish_identity", mock.MagicMock(return_value={
                "verified": True,
                "error_code": None,
                "evidence": {"source": "hierarchy+ocr"},
                "fingerprint": "mbsid1:valid",
            })),
            (publisher, "_dismiss_keyboard", mock.MagicMock()),
            (publisher, "_stabilize_composer_preview", mock.MagicMock(
                return_value={
                    "status": "PREVIEW_VERIFIED",
                    "screenshot": "/composer.png",
                    "screenshot_sha256": "abc",
                    "hierarchy": "/composer.xml",
                    "hierarchy_xml": FINAL_REVIEW_HIERARCHY,
                    "hierarchy_sha256": "def",
                    "bounds": [41, 100, 900, 900],
                    "captured_at": 1795810000.0,
                    "words": CAPTION_WORDS,
                    "match": {"status": "PREVIEW_VERIFIED", "best": {"score": 0.98}},
                    "error_code": None,
                }
            )),
            (composer_gates, "verify_composer_match", mock.MagicMock(
                return_value={
                    "success": True,
                    "error_code": None,
                    "caption": {"status": "CAPTION_EXACT_MATCH"},
                    "preview": {"status": "PREVIEW_VERIFIED"},
                }
            )),
            (publisher.live_publish_limit, "mark_outcome", mock.MagicMock()),
            (publisher.live_publish_limit, "release_reconciled_reservation",
             mock.MagicMock(side_effect=AssertionError(
                 "post-submission release must not run here"
             ))),
            (content_gates, "verify_publication_in_content_section", mock.MagicMock(
                return_value={
                    "candidate_id": "cand_pub_1",
                    "status": content_gates.PUBLISHED,
                    "content_status": content_gates.PUBLISHED,
                    "reason_code": None,
                    "classification": {
                        "status": content_gates.PUBLISHED,
                        "match_count": 1,
                        "status_source": "content_tab",
                        "status_text": "Published",
                        "destinations": {
                            "Facebook Page": {
                                "status": content_gates.DESTINATION_VERIFIED,
                                "observed_name": publisher.identity_mod.EXPECTED_FACEBOOK_PAGE_NAME,
                                "source": "hierarchy",
                                "reason_code": None,
                            },
                            "Instagram Business": {
                                "status": content_gates.DESTINATION_VERIFIED,
                                "observed_name": publisher.identity_mod.EXPECTED_INSTAGRAM_BUSINESS_NAME,
                                "source": "hierarchy",
                                "reason_code": None,
                            },
                        },
                        "destinations_verified": True,
                    },
                    "attempts": 1,
                    "refresh_count": 1,
                    "navigation_taps": [],
                    "observation": dict(OBSERVATION),
                    "activity": "BizAppRootActivity",
                }
            )),
            (post_gates, "capture_post_observation", mock.MagicMock(
                return_value=dict(OBSERVATION)
            )),
            (post_gates, "verify_published_destinations", mock.MagicMock(
                side_effect=AssertionError(
                    "post-submission destination checks must not run"
                )
            )),
            (post_gates, "extract_destination_identity", mock.MagicMock(
                side_effect=AssertionError("account identity screens not required")
            )),
            (post_gates, "extract_post_identity", mock.MagicMock(
                side_effect=AssertionError("post ID checks not required")
            )),
            (post_gates, "extract_image_association", mock.MagicMock(
                side_effect=AssertionError("media viewer checks not required")
            )),
            (post_gates, "extract_transaction", mock.MagicMock(
                side_effect=AssertionError("view-content checks not required")
            )),
            (reconciliation, "evidence_dir_for", mock.MagicMock(
                return_value=Path("/evidence")
            )),
            (reconciliation, "build_record", mock.MagicMock(
                side_effect=lambda **kwargs: dict(
                    kwargs,
                    reconciliation_id="recon_test",
                    final_status=reconciliation.classify_final(
                        publish_outcome=kwargs["publish_outcome"],
                        destinations=kwargs["destinations"],
                        transaction=kwargs["transaction"],
                    ),
                )
            )),
            (reconciliation, "transaction_status", mock.MagicMock(
                return_value={"status": "RECONCILED", "reason_code": None, "checks": []}
            )),
            (reconciliation, "append_record", mock.MagicMock(
                return_value={"written": True, "path": "/reconciliation.json", "error_code": None}
            )),
            (publisher, "_record_publishing", mock.MagicMock()),
        ]

    def _start_patches(self, patches):
        started = {}
        for target, name, value in patches:
            patch = mock.patch.object(target, name, value)
            started[name] = patch.start()
            if name == "_execute_scoped_tap":
                started["scoped_tap"] = started[name]
            self.addCleanup(patch.stop)
        return started

    def _run_workflow(self, record, states=None, overrides=None, skip_defaults=()):
        patches = self._workflow_patches(record, states)
        patches = [p for p in patches if (p[0], p[1]) not in skip_defaults]
        for target, name, value in overrides or []:
            if not callable(value):
                value = mock.MagicMock(return_value=value)
            for index, (t, n, _dv) in enumerate(patches):
                if t is target and n == name:
                    patches[index] = (t, n, value)
                    break
            else:
                raise AssertionError(f"no default patch for {name} on {target}")
        return self._start_patches(patches)

    def test_target_candidate_revision_change_blocks_before_device_work(self):
        """A publication-relevant mutation of the target candidate blocks."""
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            # The capability is issued from the pristine candidate; the
            # publisher then reads a target candidate whose generation
            # provenance changed after issuance.
            mutated_record = dict(record, generated_content_sha256="c" * 64)
            reads = {"count": 0}

            def snapshot(_candidate_id):
                reads["count"] += 1
                if reads["count"] == 1:
                    return (record, "a" * 64)
                return (mutated_record, "a" * 64)

            mocks = self._run_workflow(
                record,
                overrides=[
                    (
                        caption_mod,
                        "load_candidate_snapshot_by_id",
                        mock.MagicMock(side_effect=snapshot),
                    ),
                ],
            )
            result = publish_with_test_capability(
                "cand_pub_1",
                expected_candidate_store_sha256="a" * 64,
            )

        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CANDIDATE_STORE_CHANGED")
        self.assertFalse(result["publish_attempted"])
        self.assertFalse(mocks["launch_meta_business_suite"].called)
        self.assertFalse(mocks["scoped_tap"].called)

    def test_unrelated_candidate_store_change_does_not_block_publish(self):
        """A whole-store change outside the target candidate is not fatal."""
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            # The observed whole-store digest changes, but the target
            # candidate's publication-relevant revision does not.
            reads = {"count": 0}

            def snapshot(_candidate_id):
                reads["count"] += 1
                if reads["count"] == 1:
                    return (record, "a" * 64)
                return (record, "d" * 64)

            mocks = self._run_workflow(
                record,
                overrides=[
                    (
                        caption_mod,
                        "load_candidate_snapshot_by_id",
                        mock.MagicMock(side_effect=snapshot),
                    ),
                ],
            )
            result = publish_with_test_capability(
                "cand_pub_1",
                expected_candidate_store_sha256="a" * 64,
            )

        self.assertNotEqual(result.get("error_code"), "CANDIDATE_STORE_CHANGED")
        self.assertTrue(result["success"], result)
        self.assertTrue(mocks["launch_meta_business_suite"].called)

    def test_missing_locked_store_binding_blocks_before_eligibility_or_device(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(record)
            with mock.patch.object(
                publisher,
                "check_eligibility",
                wraps=publisher.check_eligibility,
            ) as eligibility:
                result = publish_with_test_capability(
                    "cand_pub_1",
                    expected_candidate_store_sha256=None,
                )
        self.assertFalse(result["success"])
        self.assertEqual(
            result["error_code"], "CANDIDATE_STORE_BINDING_REQUIRED"
        )
        self.assertFalse(result["publish_attempted"])
        self.assertFalse(eligibility.called)
        mocks["launch_meta_business_suite"].assert_not_called()
        mocks["scoped_tap"].assert_not_called()

    def test_flow_normalizes_string_image_path_to_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(record)
            publish_with_test_capability("cand_pub_1")
        picker_path = mocks["find_generated_image_in_picker"].call_args.args[2]
        verify_path = mocks["verify_attachment"].call_args.args[2]
        self.assertIsInstance(picker_path, Path)
        self.assertIsInstance(verify_path, Path)

    def test_autox_attachment_verified_before_caption_entry(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            enabled = mock.patch.dict(
                os.environ, {"MBS_USE_AUTOX_ATTACHMENT": "1"}
            )
            enabled.start()
            self.addCleanup(enabled.stop)
            autox_result = {
                "ok": True,
                "status": "IMAGE_ATTACHMENT_VERIFIED",
                "error_code": None,
                "allow_caption_entry": True,
                "identity": {"verified": True, "fingerprint": "mbsid1:valid"},
                "autox_result": {"stage": "FINAL"},
            }
            with mock.patch.object(
                publisher.autox_flow,
                "attach_image_with_autox",
                return_value=autox_result,
            ) as attach:
                mocks = self._run_workflow(
                    record, states=[
                        publisher.STATE_FINAL_REVIEW,
                        publisher.STATE_FINAL_REVIEW,
                    ]
                )
                result = publish_with_test_capability("cand_pub_1")
        self.assertTrue(result["success"])
        self.assertTrue(attach.called)
        self.assertFalse(mocks["launch_meta_business_suite"].called)
        self.assertFalse(mocks["open_media_picker"].called)
        self.assertFalse(mocks["select_image"].called)
        caption_call = mocks["enter_caption_in_composer"].call_args
        mocks["enter_caption_in_composer"].assert_called_once()
        self.assertEqual(len(caption_call.args), 1)
        self.assertTrue(callable(caption_call.kwargs.get("post_entry")))

    def test_autox_attachment_failure_blocks_caption_and_publish(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            enabled = mock.patch.dict(
                os.environ, {"MBS_USE_AUTOX_ATTACHMENT": "1"}
            )
            enabled.start()
            self.addCleanup(enabled.stop)
            failure = {
                "ok": False,
                "status": "FAILED",
                "error_code": "IMAGE_ATTACHMENT_VERIFIED_REQUIRED",
                "allow_caption_entry": False,
            }
            with mock.patch.object(
                publisher.autox_flow,
                "attach_image_with_autox",
                return_value=failure,
            ):
                mocks = self._run_workflow(record)
                result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "IMAGE_ATTACHMENT_VERIFIED_REQUIRED")
        self.assertFalse(mocks["enter_caption_in_composer"].called)
        self.assertFalse(mocks["detect_next_button"].called)
        self.assertFalse(
            mocks["verify_publication_in_content_section"].called
        )

    def test_wrong_account_identity_blocks_before_publish(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(record)
            mocks["verify_publish_identity"].return_value = {
                "verified": False,
                "error_code": "ACCOUNT_NOT_VERIFIED",
                "evidence": {"source": "hierarchy"},
                "fingerprint": "mbsid1:unverified",
            }
            result = publish_with_test_capability("cand_pub_1")

        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "ACCOUNT_NOT_VERIFIED")
        final_taps = scoped_taps(
            mocks["scoped_tap"], center_x=900.0, center_y=2200.0
        )
        self.assertEqual(final_taps, [])

    def test_identity_change_between_composer_and_review_blocks(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(record)
            mocks["verify_publish_identity"].side_effect = [
                {"verified": True, "error_code": None,
                 "evidence": {}, "fingerprint": "mbsid1:composer"},
                {"verified": False, "error_code": "IDENTITY_CHANGED",
                 "evidence": {}, "fingerprint": "mbsid1:review"},
            ]
            result = publish_with_test_capability("cand_pub_1")

        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "IDENTITY_CHANGED")
        final_taps = scoped_taps(
            mocks["scoped_tap"], center_x=900.0, center_y=2200.0
        )
        self.assertEqual(final_taps, [])

    def test_missing_capability_blocks_before_any_android_work(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(record)
            result = publisher.publish_candidate(
                "cand_pub_1",
                attachment_identity=_test_attachment_identity(record),
            )
        self.assertFalse(result["success"])
        self.assertEqual(
            result["error_code"], publisher.ERROR_PUBLICATION_CAPABILITY_REQUIRED
        )
        mocks["launch_meta_business_suite"].assert_not_called()
        mocks["scoped_tap"].assert_not_called()
        self.assertFalse(mocks["enter_caption_in_composer"].called)

    def test_capability_is_reverified_before_caption_next_and_publish(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(record)
            observations = []

            def verify(*_args, **_kwargs):
                observations.append({
                    "caption_entered": mocks["enter_caption_in_composer"].called,
                    "next_detected": mocks["detect_next_button"].called,
                    "publish_tapped": bool(scoped_taps(
                        mocks["scoped_tap"],
                        intent=publisher.ACTION_FINAL_PUBLISH,
                    )),
                })
                return {"status": capability_mod.STATUS_CONSUMED}

            with mock.patch.object(
                publisher, "_capability_verify", side_effect=verify
            ):
                result = publish_with_test_capability("cand_pub_1")
        self.assertTrue(result["success"])
        self.assertEqual(len(observations), 3)
        self.assertEqual(
            observations[0],
            {
                "caption_entered": False,
                "next_detected": False,
                "publish_tapped": False,
            },
        )
        self.assertEqual(
            observations[1],
            {
                "caption_entered": True,
                "next_detected": False,
                "publish_tapped": False,
            },
        )
        self.assertEqual(
            observations[2],
            {
                "caption_entered": True,
                "next_detected": True,
                "publish_tapped": False,
            },
        )

    def test_capability_reverification_failure_stops_the_next_mutation(self):
        for failure_index in (1, 2, 3):
            with self.subTest(failure_index=failure_index):
                with tempfile.TemporaryDirectory() as temp_dir:
                    self._patch_dirs(temp_dir)
                    record = self._mock_record(temp_dir)
                    mocks = self._run_workflow(record)
                    calls = {"count": 0}

                    def verify(*_args, **_kwargs):
                        calls["count"] += 1
                        if calls["count"] == failure_index:
                            raise capability_mod.PublicationCapabilityError(
                                capability_mod.ERROR_CAPABILITY_EXPIRED
                            )
                        return {"status": capability_mod.STATUS_CONSUMED}

                    with mock.patch.object(
                        publisher, "_capability_verify", side_effect=verify
                    ), mock.patch.object(
                        publisher.live_publish_limit,
                        "reserve_live_publish",
                        return_value={"reserved": True},
                    ), mock.patch.object(
                        publisher.live_publish_limit,
                        "get_reservation",
                        return_value=None,
                    ):
                        result = publish_with_test_capability("cand_pub_1")
                self.assertFalse(result["success"])
                self.assertEqual(
                    result["error_code"],
                    capability_mod.ERROR_CAPABILITY_EXPIRED,
                )
                self.assertEqual(
                    mocks["enter_caption_in_composer"].called,
                    failure_index >= 2,
                )
                self.assertEqual(
                    mocks["detect_next_button"].called,
                    failure_index >= 3,
                )
                self.assertEqual(
                    scoped_taps(
                        mocks["scoped_tap"],
                        intent=publisher.ACTION_FINAL_PUBLISH,
                    ),
                    [],
                )

    def test_reverification_detects_each_immutable_revision_before_caption(self):
        revisions = ("candidate", "content", "evidence", "destination", "policy")
        for revision in revisions:
            with self.subTest(revision=revision):
                with tempfile.TemporaryDirectory() as temp_dir:
                    self._patch_dirs(temp_dir)
                    record = self._mock_record(temp_dir)
                    mocks = self._run_workflow(record)
                    policy_binding = dict(
                        capability_mod.current_policy_binding()
                    )
                    original_consume = publisher._capability_consume

                    def consume_then_mutate(*args, **kwargs):
                        result = original_consume(*args, **kwargs)
                        if revision == "candidate":
                            # A publication-relevant mutation of the target
                            # candidate (its generation provenance) after the
                            # capability was consumed.
                            mutated = dict(
                                record, generated_content_sha256="c" * 64
                            )
                            mocks[
                                "load_candidate_snapshot_by_id"
                            ].side_effect = (
                                lambda _candidate_id: (mutated, "b" * 64)
                            )
                        elif revision == "content":
                            content_path = Path(record["generated_content_path"])
                            content_path.write_text(
                                content_path.read_text(encoding="utf-8")
                                + "\nREVISED CONTENT\n",
                                encoding="utf-8",
                            )
                        elif revision == "evidence":
                            report_path = Path(record["research_report"])
                            report_path.write_text(
                                report_path.read_text(encoding="utf-8")
                                + "\n",
                                encoding="utf-8",
                            )
                        elif revision == "destination":
                            policy_binding["authorized_destinations"] = [
                                "Unauthorized Destination"
                            ]
                        elif revision == "policy":
                            policy_binding["policy_fingerprint"] = "b" * 64
                        return result

                    with mock.patch.object(
                        capability_mod,
                        "current_policy_binding",
                        side_effect=lambda now=None: dict(policy_binding),
                    ), mock.patch.object(
                        publisher,
                        "_capability_consume",
                        side_effect=consume_then_mutate,
                    ), mock.patch.object(
                        publisher.live_publish_limit,
                        "reserve_live_publish",
                        return_value={"reserved": True},
                    ), mock.patch.object(
                        publisher.live_publish_limit,
                        "get_reservation",
                        return_value=None,
                    ):
                        result = publish_with_test_capability("cand_pub_1")

                self.assertFalse(result["success"])
                self.assertEqual(
                    result["error_code"],
                    capability_mod.ERROR_CAPABILITY_MISMATCH,
                )
                self.assertFalse(mocks["enter_caption_in_composer"].called)
                self.assertEqual(
                    scoped_taps(
                        mocks["scoped_tap"],
                        intent=publisher.ACTION_FINAL_PUBLISH,
                    ),
                    [],
                )

    def test_changed_attachment_after_consumption_stops_before_caption(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            image_path = Path(record["generated_image_path"])

            def mutate_after_attachment(*_args, **_kwargs):
                Image.new("RGB", (3, 3), "black").save(image_path)
                return {"text": "1 image", "confidence": 85.0}

            mocks = self._run_workflow(
                record,
                overrides=[
                    (attachment, "verify_attachment", mutate_after_attachment),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")

        self.assertFalse(result["success"])
        self.assertEqual(
            result["error_code"],
            capability_mod.ERROR_CAPABILITY_MISMATCH,
        )
        self.assertFalse(mocks["enter_caption_in_composer"].called)
        self.assertEqual(
            scoped_taps(
                mocks["scoped_tap"], intent=publisher.ACTION_FINAL_PUBLISH
            ),
            [],
        )

    def test_noncanonical_custom_policy_or_day_binding_is_rejected(self):
        custom_fingerprint = "b" * 64
        custom_day = "2026-12-05"
        for changes in (
            {"publication_policy_fingerprint": custom_fingerprint},
            {"publication_logical_day": custom_day},
        ):
            with self.subTest(changes=changes):
                with tempfile.TemporaryDirectory() as temp_dir:
                    self._patch_dirs(temp_dir)
                    record = self._mock_record(temp_dir)
                    self._run_workflow(record)
                    with self.assertRaises(
                        capability_mod.PublicationCapabilityError
                    ) as raised:
                        publish_with_test_capability(
                            "cand_pub_1", **changes
                        )
                self.assertEqual(
                    raised.exception.error_code,
                    capability_mod.ERROR_CAPABILITY_MISMATCH,
                )

    def test_partial_direct_policy_or_day_binding_fails_closed(self):
        with self.assertRaises(capability_mod.PublicationCapabilityError) as raised:
            publisher._capability_binding("b" * 64, None)
        self.assertEqual(
            raised.exception.error_code,
            capability_mod.ERROR_CAPABILITY_INVALID_BINDING,
        )
        with self.assertRaises(capability_mod.PublicationCapabilityError) as raised:
            publisher._capability_binding(None, "2026-12-05")
        self.assertEqual(
            raised.exception.error_code,
            capability_mod.ERROR_CAPABILITY_INVALID_BINDING,
        )

    def test_dry_run_blocks_before_reservation_and_never_taps(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(record)
            with mock.patch.dict(
                os.environ,
                {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "1"},
            ):
                result = publish_with_test_capability("cand_pub_1")

        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "PUBLISH_BLOCKED_BY_CONFIG")
        mocks["scoped_tap"].assert_not_called()
        records_path = Path(self._records_temp.name) / "publishing_records.json"
        records = (
            json.loads(records_path.read_text(encoding="utf-8"))
            if records_path.exists() else []
        )
        self.assertEqual(records, [])
        reservation = (
            Path(self._records_temp.name) / "live_publish_reservation.json"
        )
        self.assertFalse(reservation.exists())

    def test_final_guard_blocks_even_if_earlier_check_passed(self):
        config_calls = {"count": 0}

        def fake_config(_environ=None):
            config_calls["count"] += 1
            if config_calls["count"] == 1:
                return {
                    "publishing_enabled": True,
                    "dry_run": False,
                    "config_error": None,
                }
            return {
                "publishing_enabled": False,
                "dry_run": True,
                "config_error": "dry-run",
            }
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(record)
            with mock.patch.object(
                publisher.dry_run_guard, "read_publish_config",
                side_effect=fake_config,
            ):
                result = publish_with_test_capability("cand_pub_1")

        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "PUBLISH_BLOCKED_BY_CONFIG")
        final_taps = scoped_taps(
            mocks["scoped_tap"], center_x=900.0, center_y=2200.0
        )
        self.assertEqual(final_taps, [])

    def test_publish_success(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(record)
            result = publish_with_test_capability("cand_pub_1")

        self.assertTrue(result["success"])
        self.assertEqual(result["status"], publisher.STATUS_PUBLISHED)
        self.assertEqual(result["candidate_id"], "cand_pub_1")
        self.assertIsNone(result["post_reference"])
        self.assertEqual(result["content_status"], content_gates.PUBLISHED)
        self.assertEqual(result["platforms"], ["Facebook Page", "Instagram Business"])
        tap_mock = mocks["scoped_tap"]
        next_calls = scoped_taps(
            tap_mock,
            intent=publisher.ACTION_COMPOSER_NEXT,
            center_x=300.0,
            center_y=500.0,
        )
        self.assertEqual(len(next_calls), 1)
        self.assertEqual(next_calls[0].kwargs["label"], "Next")
        self.assertEqual(
            next_calls[0].kwargs["screen"], publisher.SCREEN_COMPOSER
        )
        final_calls = scoped_taps(
            tap_mock,
            intent=publisher.ACTION_FINAL_PUBLISH,
            center_x=900.0,
            center_y=2200.0,
        )
        self.assertEqual(len(final_calls), 1)
        self.assertEqual(final_calls[0].kwargs["label"], "Post")
        self.assertEqual(
            final_calls[0].kwargs["screen"], publisher.SCREEN_FINAL_REVIEW
        )
        mocks["verify_publication_in_content_section"].assert_called_once()
        for name in (
            "verify_published_destinations",
            "extract_destination_identity",
            "extract_post_identity",
            "extract_image_association",
            "extract_transaction",
        ):
            mocks[name].assert_not_called()
        # The durable pre-publish reservation is recorded before the
        # first Android launch; the final PUBLISHED record is appended
        # after the publish tap.
        record_calls = mocks["_record_publishing"].call_args_list
        self.assertEqual(
            [(call.args[0], call.args[1]) for call in record_calls],
            [
                ("cand_pub_1", publisher.STATUS_IN_PROGRESS),
                ("cand_pub_1", publisher.STATUS_PUBLISHED),
            ],
        )

    def test_unreadable_content_status_does_not_record_published(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (content_gates, "verify_publication_in_content_section", {
                        "status": content_gates.PUBLISH_RESULT_UNCERTAIN,
                        "content_status": content_gates.PUBLISH_RESULT_UNCERTAIN,
                        "reason_code": "STATUS_UNREADABLE",
                        "classification": {
                            "status": content_gates.PUBLISH_RESULT_UNCERTAIN,
                            "reason_code": "STATUS_UNREADABLE",
                        },
                        "observation": dict(OBSERVATION),
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
            record_calls = mocks["_record_publishing"].call_args_list
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], publisher.STATUS_UNCERTAIN)
        self.assertEqual(result["error_code"], "CONTENT_STATUS_UNCERTAIN")
        self.assertEqual(
            [(call.args[0], call.args[1]) for call in record_calls],
            [
                ("cand_pub_1", publisher.STATUS_IN_PROGRESS),
                ("cand_pub_1", publisher.STATUS_UNCERTAIN),
            ],
        )

    def test_ambiguous_content_cards_do_not_record_published(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (content_gates, "verify_publication_in_content_section", {
                        "status": content_gates.PUBLISH_RESULT_UNCERTAIN,
                        "content_status": content_gates.PUBLISH_RESULT_UNCERTAIN,
                        "reason_code": "AMBIGUOUS_CANDIDATE_MATCH",
                        "classification": {
                            "status": content_gates.PUBLISH_RESULT_UNCERTAIN,
                            "reason_code": "AMBIGUOUS_CANDIDATE_MATCH",
                        },
                        "observation": dict(OBSERVATION),
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], publisher.STATUS_UNCERTAIN)
        self.assertEqual(result["error_code"], "CONTENT_STATUS_UNCERTAIN")
        self.assertNotIn(
            ("cand_pub_1", publisher.STATUS_PUBLISHED),
            [(call.args[0], call.args[1]) for call in mocks["_record_publishing"].call_args_list],
        )

    def test_scheduled_card_is_not_recorded_as_published(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (content_gates, "verify_publication_in_content_section", {
                        "status": content_gates.SCHEDULED,
                        "content_status": content_gates.SCHEDULED,
                        "reason_code": None,
                        "classification": {"status": content_gates.SCHEDULED},
                        "observation": dict(OBSERVATION),
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["content_status"], content_gates.SCHEDULED)
        self.assertEqual(result["error_code"], "CONTENT_STATUS_SCHEDULED")
        self.assertNotIn(
            ("cand_pub_1", publisher.STATUS_PUBLISHED),
            [(call.args[0], call.args[1]) for call in mocks["_record_publishing"].call_args_list],
        )

    def _run_non_published_content_status(self, content_status):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (content_gates, "verify_publication_in_content_section", {
                        "status": content_status,
                        "content_status": content_status,
                        "reason_code": None,
                        "classification": {"status": content_status},
                        "observation": dict(OBSERVATION),
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        return result, mocks

    def test_draft_card_is_not_published(self):
        result, mocks = self._run_non_published_content_status(
            content_gates.NOT_PUBLISHED
        )
        self.assertFalse(result["success"])
        self.assertEqual(result["content_status"], content_gates.NOT_PUBLISHED)
        self.assertEqual(result["error_code"], "CONTENT_STATUS_DRAFT")
        self.assertNotIn(
            ("cand_pub_1", publisher.STATUS_PUBLISHED),
            [(call.args[0], call.args[1])
             for call in mocks["_record_publishing"].call_args_list],
        )

    def test_failed_card_is_not_published(self):
        result, mocks = self._run_non_published_content_status(
            content_gates.FAILED
        )
        self.assertFalse(result["success"])
        self.assertEqual(result["content_status"], content_gates.FAILED)
        self.assertEqual(result["error_code"], "CONTENT_STATUS_FAILED")
        self.assertNotIn(
            ("cand_pub_1", publisher.STATUS_PUBLISHED),
            [(call.args[0], call.args[1])
             for call in mocks["_record_publishing"].call_args_list],
        )

    def test_missing_card_after_bounded_refresh_never_releases_reservation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (content_gates, "verify_publication_in_content_section", {
                        "status": content_gates.NOT_VISIBLE_UNCONFIRMED,
                        "content_status": content_gates.NOT_VISIBLE_UNCONFIRMED,
                        "reason_code": "CANDIDATE_CARD_NOT_FOUND",
                        "classification": {
                            "status": content_gates.NOT_VISIBLE_UNCONFIRMED,
                            "reason_code": "CANDIDATE_CARD_NOT_FOUND",
                        },
                        "observation": dict(OBSERVATION),
                    }),
                    (publisher.live_publish_limit, "release_reconciled_reservation",
                     mock.MagicMock(side_effect=AssertionError(
                         "unresolved result must never release a reservation"
                     ))),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CONTENT_CARD_NOT_VISIBLE")
        self.assertEqual(
            mocks["mark_outcome"].call_args.args[1],
            publisher.live_publish_limit.STATUS_UNCERTAIN,
        )

    def test_successful_publish_appends_reconciliation_with_both_destinations(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(record)
            result = publish_with_test_capability("cand_pub_1")
        self.assertTrue(result["success"])
        self.assertTrue(result["reconciliation"]["written"])
        self.assertEqual(result["reconciliation"]["final_status"], "RECONCILED")
        append = mocks["append_record"].call_args
        self.assertEqual(append.args[0]["reconciliation_id"], "recon_test")
        self.assertEqual(
            [item["status"] for item in append.args[0]["destinations"]],
            ["VERIFIED", "VERIFIED"],
        )

    def test_published_card_without_observed_destinations_stays_uncertain(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (content_gates, "verify_publication_in_content_section", {
                        "status": content_gates.PUBLISHED,
                        "content_status": content_gates.PUBLISHED,
                        "reason_code": None,
                        "classification": {
                            "status": content_gates.PUBLISHED,
                            "match_count": 1,
                            "status_source": "content_tab",
                            "status_text": "Published",
                            "destinations": {
                                "Facebook Page": {
                                    "status": content_gates.DESTINATION_UNKNOWN,
                                    "observed_name": None,
                                    "source": None,
                                    "reason_code": "DESTINATION_ROLE_NOT_VISIBLE",
                                },
                                "Instagram Business": {
                                    "status": content_gates.DESTINATION_UNKNOWN,
                                    "observed_name": None,
                                    "source": None,
                                    "reason_code": "DESTINATION_ROLE_NOT_VISIBLE",
                                },
                            },
                            "destinations_verified": False,
                        },
                        "observation": dict(OBSERVATION),
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], publisher.STATUS_UNCERTAIN)
        self.assertEqual(
            result["error_code"], publisher.ERROR_CONTENT_DESTINATIONS_UNCONFIRMED
        )
        self.assertEqual(
            [entry["status"] for entry in result["destinations"]],
            ["UNKNOWN", "UNKNOWN"],
        )
        self.assertNotIn(
            ("cand_pub_1", publisher.STATUS_PUBLISHED),
            [(call.args[0], call.args[1])
             for call in mocks["_record_publishing"].call_args_list],
        )
        mocks["release_reconciled_reservation"].assert_not_called()

    def test_reservation_completed_only_after_reconciled_verification(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (reconciliation, "transaction_status", {
                        "status": "UNRECONCILED",
                        "reason_code": "RESERVATION_NOT_COMPLETED",
                        "checks": [],
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "POST_VERIFICATION_INCOMPLETE")
        self.assertEqual(mocks["mark_outcome"].call_args.args[1], "UNCERTAIN")

    def test_failed_content_card_after_publish_attempt_remains_non_retryable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (content_gates, "verify_publication_in_content_section", {
                        "status": content_gates.FAILED,
                        "content_status": content_gates.FAILED,
                        "reason_code": None,
                        "observation": dict(OBSERVATION),
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")

        self.assertFalse(result["success"])
        self.assertEqual(result["status"], publisher.STATUS_UNCERTAIN)
        self.assertEqual(result["error_code"], "CONTENT_STATUS_FAILED")
        # The final Publish action was attempted, so even a Failed content
        # card requires reconciliation before another submit is allowed.
        self.assertFalse(result["retryable"])
        self.assertIn(
            ("cand_pub_1", publisher.STATUS_UNCERTAIN),
            [
                (call.args[0], call.args[1])
                for call in mocks["_record_publishing"].call_args_list
            ],
        )

    def test_missing_content_card_is_uncertain(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                skip_defaults=[(publisher, "_record_publishing")],
                overrides=[
                    (content_gates, "verify_publication_in_content_section", {
                        "status": content_gates.NOT_VISIBLE_UNCONFIRMED,
                        "content_status": content_gates.NOT_VISIBLE_UNCONFIRMED,
                        "reason_code": "CANDIDATE_CARD_NOT_FOUND",
                        "observation": dict(OBSERVATION),
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
            self.assertTrue(publisher.has_unresolved_attempt("cand_pub_1"))
            again = publish_with_test_capability("cand_pub_1")
            final_taps = scoped_taps(
                mocks["scoped_tap"], center_x=900.0, center_y=2200.0
            )

        self.assertFalse(result["success"])
        self.assertEqual(result["status"], publisher.STATUS_UNCERTAIN)
        self.assertEqual(result["error_code"], "CONTENT_CARD_NOT_VISIBLE")
        self.assertFalse(again["success"])
        self.assertEqual(
            again["error_code"], "PUBLISH_RECONCILIATION_REQUIRED"
        )
        self.assertEqual(len(final_taps), 1)

    def test_candidate_not_found(self):
        with mock.patch.object(
            caption_mod, "load_candidate_snapshot_by_id", return_value=(None, None)
        ):
            result = publish_with_test_capability("cand_missing")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CANDIDATE_NOT_FOUND")

    def test_already_published_no_taps(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(record)
            with mock.patch.object(publisher, "is_published", return_value=True):
                result = publish_with_test_capability("cand_pub_1")
        self.assertTrue(result["success"])
        self.assertTrue(result["already_published"])
        mocks["scoped_tap"].assert_not_called()

    def test_ocr_only_caption_mismatch_reaches_exact_hierarchy_check(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (caption_mod, "enter_caption_in_composer",
                     {"success": False, "error_code": "CAPTION_MISMATCH"}),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertTrue(result["success"])
        self.assertIsNone(result.get("error_code"))
        self.assertTrue(mocks["verify_composer_match"].called)

    def test_non_ocr_caption_failure_stops_before_hierarchy_check(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (caption_mod, "enter_caption_in_composer",
                     {"success": False, "error_code": "CAPTION_FIELD_NOT_FOUND"}),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_FIELD_NOT_FOUND")
        self.assertFalse(mocks["verify_composer_match"].called)

    def test_hierarchy_caption_mismatch_stops_before_next(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (composer_gates, "verify_composer_match", {
                        "success": False,
                        "error_code": "CAPTION_NOT_EXACTLY_VISIBLE",
                        "caption": {"status": "CAPTION_NOT_EXACTLY_VISIBLE"},
                        "preview": {"status": "PREVIEW_VERIFIED"},
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_NOT_EXACTLY_VISIBLE")
        self.assertEqual(
            scoped_taps(
                mocks["scoped_tap"], intent=publisher.ACTION_COMPOSER_NEXT
            ),
            [],
        )

    def test_preview_not_verified_stops_before_next(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (composer_gates, "verify_composer_match", {
                        "success": False,
                        "error_code": "PREVIEW_NOT_VERIFIED",
                        "caption": {"status": "CAPTION_EXACT_MATCH"},
                        "preview": {"status": "PREVIEW_NOT_VERIFIED"},
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "PREVIEW_NOT_VERIFIED")
        self.assertEqual(
            scoped_taps(
                mocks["scoped_tap"], intent=publisher.ACTION_COMPOSER_NEXT
            ),
            [],
        )

    def test_ocr_attachment_only_no_longer_blocks_visual_preview(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            self._run_workflow(
                record,
                overrides=[(attachment, "verify_attachment", None)],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertTrue(result["success"])

    def test_image_not_accessible_stops(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[(attachment, "find_generated_image_in_picker", None)],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "IMAGE_NOT_ACCESSIBLE")

    def test_unexpected_screen_stops(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                states=(publisher.STATE_UNKNOWN_SCREEN,),
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "UNEXPECTED_SCREEN")
        self.assertEqual(result["state"], publisher.STATE_UNKNOWN_SCREEN)

    def test_composer_activity_gate_stops_before_next(self):
        """OCR "Share" hints must not be treated as a final review screen."""
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[(attachment, "is_composer_edit_active", False)],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "UNEXPECTED_SCREEN")
        self.assertFalse(mocks["detect_next_button"].called)
        self.assertFalse(mocks["scoped_tap"].called)

    def test_transient_composer_activity_miss_does_not_stop_publish(self):
        """A brief focus transition must not be mistaken for leaving the composer.

        AutoX picker handoff and keyboard dismissal can make a single
        foreground-activity read transiently miss the verified composer. A
        bounded re-read must still pass the structural gate when the composer
        is active again, while a persistent miss must fail closed.
        """
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[(
                    attachment, "is_composer_edit_active",
                    mock.MagicMock(side_effect=[False, True]),
                )],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertTrue(result["success"], result.get("error_code"))
        self.assertTrue(mocks["detect_next_button"].called)
        self.assertTrue(mocks["scoped_tap"].called)

    def test_next_button_not_found_stops_without_tap(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (publisher, "detect_next_button", {
                        "status": "NEXT_NOT_FOUND",
                        "error_code": "NEXT_BUTTON_NOT_FOUND",
                        "control": None,
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "NEXT_BUTTON_NOT_FOUND")
        self.assertEqual(result["next_detection"]["status"], "NEXT_NOT_FOUND")
        mocks["scoped_tap"].assert_not_called()

    def test_next_button_disabled_stops_without_tap(self):
        disabled = control("Next", 300, 500)
        disabled.update({"enabled": False, "clickable": False})
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (publisher, "detect_next_button", {
                        "status": "NEXT_FOUND_DISABLED",
                        "error_code": "NEXT_BUTTON_DISABLED",
                        "control": disabled,
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "NEXT_BUTTON_DISABLED")
        mocks["scoped_tap"].assert_not_called()

    def test_next_button_ambiguous_stops_without_tap(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (publisher, "detect_next_button", {
                        "status": "NEXT_AMBIGUOUS",
                        "error_code": "NEXT_BUTTON_AMBIGUOUS",
                        "control": None,
                        "candidate_count": 2,
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "NEXT_BUTTON_AMBIGUOUS")
        mocks["scoped_tap"].assert_not_called()

    def test_next_hierarchy_unavailable_stops_without_tap(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (publisher, "detect_next_button", {
                        "status": "NEXT_HIERARCHY_UNAVAILABLE",
                        "error_code": "NEXT_HIERARCHY_UNAVAILABLE",
                        "control": None,
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(
            result["error_code"], "NEXT_HIERARCHY_UNAVAILABLE"
        )
        mocks["scoped_tap"].assert_not_called()

    def test_next_enabled_status_without_enabled_clickable_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (publisher, "detect_next_button", {
                        "status": "NEXT_FOUND_ENABLED",
                        "error_code": None,
                        "control": control("Next", 300, 500),
                    }),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "NEXT_BUTTON_NOT_FOUND")
        mocks["scoped_tap"].assert_not_called()

    def test_publish_control_not_found_stops(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[(publisher, "find_publish_control_candidates", [])],
            )
            result = publish_with_test_capability("cand_pub_1")
            publish_taps = scoped_taps(
                mocks["scoped_tap"], center_x=900.0, center_y=2200.0
            )
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "PUBLISH_CONTROL_NOT_FOUND")
        self.assertEqual(publish_taps, [])
        # A pre-publish failure may be retried (attempt is resolved).
        self.assertFalse(publisher.has_unresolved_attempt("cand_pub_1"))

    def test_publish_control_ambiguous_stops(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (publisher, "find_publish_control_candidates", [
                        control("Publish", 900.0, 2200.0),
                        control("Post", 900.0, 2200.0),
                    ]),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
            publish_taps = scoped_taps(
                mocks["scoped_tap"], center_x=900.0, center_y=2200.0
            )
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "PUBLISH_CONTROL_AMBIGUOUS")
        self.assertEqual(
            result["publish_verification"]["evidence"]["ocr_candidates"], 2
        )
        self.assertEqual(publish_taps, [])

    # Step 5E — durable pre-publish reservation.

    def test_reservation_written_before_first_android_launch(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            observed = []

            def reserve(candidate_id, status, **kwargs):
                observed.append(("reserve", status))
                return True

            def launch():
                observed.append(("launch", None))

            self._run_workflow(
                record,
                overrides=[
                    (publisher, "_record_publishing",
                     mock.MagicMock(side_effect=reserve)),
                    (publisher, "launch_meta_business_suite",
                     mock.MagicMock(side_effect=launch)),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertTrue(result["success"])
        self.assertEqual(
            observed[0], ("reserve", publisher.STATUS_IN_PROGRESS)
        )
        self.assertEqual(observed[1][0], "launch")

    def test_reservation_failure_aborts_without_android(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (publisher, "_record_publishing",
                     mock.MagicMock(return_value=False)),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
            publish_taps = scoped_taps(
                mocks["scoped_tap"], center_x=900.0, center_y=2200.0
            )
        self.assertFalse(result["success"])
        self.assertEqual(
            result["error_code"], "PUBLISHING_RECORDS_UNAVAILABLE"
        )
        mocks["launch_meta_business_suite"].assert_not_called()
        self.assertEqual(publish_taps, [])

    def test_publish_success_records_in_progress_and_published_to_temp(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            self._run_workflow(
                record,
                skip_defaults=[(publisher, "_record_publishing")],
            )
            result = publish_with_test_capability("cand_pub_1")
            records = json.loads(
                Path(publisher.PUBLISHING_RECORDS_FILE).read_text(
                    encoding="utf-8"
                )
            )
        self.assertTrue(result["success"])
        self.assertEqual(
            [(entry["candidate_id"], entry["status"]) for entry in records],
            [
                ("cand_pub_1", publisher.STATUS_IN_PROGRESS),
                ("cand_pub_1", publisher.STATUS_PUBLISHED),
            ],
        )

    def test_legacy_pipeline_stage_cannot_publish_without_capability(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            self._run_workflow(
                record,
                skip_defaults=[(publisher, "_record_publishing")],
            )
            with mock.patch.object(
                publisher, "load_candidate_records", return_value=[record]
            ):
                summary = publisher.publish_eligible_candidates()
            records = json.loads(
                Path(publisher.PUBLISHING_RECORDS_FILE).read_text(
                    encoding="utf-8"
                )
            )
        self.assertEqual(len(summary), 1)
        self.assertFalse(summary[0]["success"])
        self.assertEqual(
            summary[0]["error_code"], publisher.ERROR_PUBLICATION_CAPABILITY_REQUIRED
        )
        self.assertEqual(records, [])

    def test_publish_tap_exception_preserves_unresolved_attempt(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)

            def tap(control, **kwargs):
                if kwargs.get("intent") == publisher.ACTION_FINAL_PUBLISH:
                    raise RuntimeError("tap boom")

            mocks = self._run_workflow(
                record,
                skip_defaults=[(publisher, "_record_publishing")],
                overrides=[
                    (publisher, "_execute_scoped_tap", mock.MagicMock(side_effect=tap)),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
            self.assertFalse(result["success"])
            self.assertEqual(result["error_code"], "ANDROID_COMMAND_FAILED")
            # The durable IN_PROGRESS reservation stays the latest
            # record: the post-tap outcome is unresolved.
            self.assertTrue(publisher.has_unresolved_attempt("cand_pub_1"))
            again = publish_with_test_capability("cand_pub_1")
        self.assertFalse(again["success"])
        self.assertEqual(again["error_code"], "PUBLISH_RECONCILIATION_REQUIRED")

    def test_unexpected_exception_after_tap_stays_unresolved(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                skip_defaults=[(publisher, "_record_publishing")],
                overrides=[
                    (content_gates, "verify_publication_in_content_section",
                     mock.MagicMock(side_effect=RuntimeError("content boom"))),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
            self.assertFalse(result["success"])
            self.assertEqual(
                result["error_code"], "PUBLISH_RECONCILIATION_REQUIRED"
            )
            # The post-tap exception must not be recorded as a
            # retryable failure.
            self.assertTrue(publisher.has_unresolved_attempt("cand_pub_1"))
            again = publish_with_test_capability("cand_pub_1")
        self.assertFalse(again["success"])
        self.assertEqual(again["error_code"], "PUBLISH_RECONCILIATION_REQUIRED")

    # Fix 1 — concurrent duplicate-publishing prevention.

    def test_concurrent_attempt_returns_in_progress_without_taps(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(record)
            lock = publisher._acquire_candidate_lock("cand_pub_1")
            try:
                result = publish_with_test_capability("cand_pub_1")
            finally:
                lock.close()
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], publisher.STATUS_IN_PROGRESS)
        self.assertEqual(result["error_code"], "PUBLISHING_IN_PROGRESS")
        mocks["scoped_tap"].assert_not_called()

    def test_concurrent_attempt_then_single_publish_after_release(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(record)
            lock = publisher._acquire_candidate_lock("cand_pub_1")
            try:
                concurrent = publish_with_test_capability("cand_pub_1")
            finally:
                lock.close()
            self.assertEqual(
                concurrent["error_code"], "PUBLISHING_IN_PROGRESS"
            )
            # Nothing happened while the lock was held.
            mocks["scoped_tap"].assert_not_called()
            result = publish_with_test_capability("cand_pub_1")
            publish_taps = scoped_taps(
                mocks["scoped_tap"], center_x=900.0, center_y=2200.0
            )
        self.assertTrue(result["success"])
        # Only one process may reach the final publish control.
        self.assertEqual(len(publish_taps), 1)

    def test_publish_proceeds_after_lock_release(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(record)
            lock = publisher._acquire_candidate_lock("cand_pub_1")
            lock.close()
            result = publish_with_test_capability("cand_pub_1")
            publish_taps = scoped_taps(
                mocks["scoped_tap"], center_x=900.0, center_y=2200.0
            )
        self.assertTrue(result["success"])
        self.assertEqual(len(publish_taps), 1)

    def test_lock_is_not_stolen_while_held(self):
        lock = publisher._acquire_candidate_lock("cand_pub_1")
        try:
            with self.assertRaises(publisher.PublishingInProgress):
                publisher._acquire_candidate_lock("cand_pub_1")
        finally:
            lock.close()

    def test_locks_are_independent_across_candidates(self):
        lock_a = publisher._acquire_candidate_lock("cand_pub_a")
        try:
            lock_b = publisher._acquire_candidate_lock("cand_pub_b")
            lock_b.close()
        finally:
            lock_a.close()

    def test_live_process_holding_lock_blocks_publish(self):
        records_path = Path(publisher.PUBLISHING_RECORDS_FILE)
        with tempfile.TemporaryDirectory() as temp_dir:
            ready = Path(temp_dir) / "ready.txt"
            script = textwrap.dedent(f"""
                import sys
                import time
                from pathlib import Path
                sys.path.insert(0, {str(publisher.BASE_DIR)!r})
                from publishing import meta_business_suite_publisher as p
                p.PUBLISHING_RECORDS_FILE = Path({str(records_path)!r})
                lock = p._acquire_candidate_lock("cand_pub_1")
                Path({str(ready)!r}).write_text("ready", encoding="utf-8")
                time.sleep(3)
                lock.close()
            """)
            child = subprocess.Popen([sys.executable, "-c", script])
            try:
                deadline = time.time() + 15
                while not ready.exists() and time.time() < deadline:
                    time.sleep(0.05)
                self.assertTrue(
                    ready.exists(), "child process did not acquire the lock"
                )
                with mock.patch.object(
                    caption_mod,
                    "load_candidate_snapshot_by_id",
                    mock.MagicMock(return_value=(None, None)),
                ):
                    result = publish_with_test_capability("cand_pub_1")
                self.assertFalse(result["success"])
                self.assertEqual(result["error_code"], "PUBLISHING_IN_PROGRESS")
            finally:
                child.wait(timeout=30)
            # Once the live process has exited, the lock is free again.
            lock = publisher._acquire_candidate_lock("cand_pub_1")
            lock.close()

    def test_android_command_failure_stops(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (publisher, "_execute_scoped_tap", mock.MagicMock(side_effect=Exception("tap boom"))),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "ANDROID_COMMAND_FAILED")

    def test_app_launch_failure_stops(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[
                    (publisher, "launch_meta_business_suite",
                     mock.MagicMock(side_effect=RuntimeError("launch boom"))),
                ],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], publisher.STATUS_DEFERRED)
        self.assertEqual(result["error_code"], "APP_LAUNCH_FAILED")
        self.assertTrue(result["retryable"])
        self.assertFalse(publisher.has_unresolved_attempt("cand_pub_1"))

    def test_ocr_failure_stops(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            mocks = self._run_workflow(
                record,
                overrides=[(publisher, "_wait_for_composer", None)],
            )
            result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "APP_NOT_READY")

    def test_app_loading_delay_recovers(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            calls = {"count": 0}

            def ocr(path):
                calls["count"] += 1
                return [] if calls["count"] == 1 else CAPTION_WORDS

            with mock.patch.object(publisher.time, "sleep"):
                mocks = self._run_workflow(
                    record,
                    skip_defaults=[(publisher, "_wait_for_composer")],
                    overrides=[
                        (attachment, "get_ocr_words", mock.MagicMock(side_effect=ocr)),
                    ],
                )
                result = publish_with_test_capability("cand_pub_1")

        self.assertTrue(result["success"])
        self.assertEqual(result["status"], publisher.STATUS_PUBLISHED)
        self.assertGreaterEqual(calls["count"], 2)

    def test_publish_does_not_modify_candidate_records(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            candidate_file = caption_mod.CANDIDATE_FILE
            before = candidate_file.read_bytes() if candidate_file.is_file() else None
            mocks = self._run_workflow(record)
            result = publish_with_test_capability("cand_pub_1")
            after = candidate_file.read_bytes() if candidate_file.is_file() else None
        self.assertTrue(result["success"])
        self.assertEqual(before, after)

    def test_autox_handoff_failure_blocks_caption_and_publish(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            enabled = mock.patch.dict(
                os.environ, {"MBS_USE_AUTOX_ATTACHMENT": "1"}
            )
            enabled.start()
            self.addCleanup(enabled.stop)
            failure = {
                "ok": False,
                "allow_caption_entry": False,
                "status": "FAILED",
                "error_code": "AUTOX_HANDOFF_FOREIGN_SCREEN",
                "handoff": {"verified": False},
            }
            with mock.patch.object(
                publisher.autox_flow,
                "attach_image_with_autox",
                return_value=failure,
            ):
                mocks = self._run_workflow(record)
                result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "AUTOX_HANDOFF_FOREIGN_SCREEN")
        mocks["enter_caption_in_composer"].assert_not_called()
        mocks["detect_next_button"].assert_not_called()
        mocks["verify_publication_in_content_section"].assert_not_called()

    def test_autox_attachment_without_handoff_authorization_blocks_caption(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            enabled = mock.patch.dict(
                os.environ, {"MBS_USE_AUTOX_ATTACHMENT": "1"}
            )
            enabled.start()
            self.addCleanup(enabled.stop)
            success_without_handoff = {
                "ok": True,
                "allow_caption_entry": False,
                "status": "FAILED",
                "error_code": "AUTOX_HANDOFF_FOREIGN_SCREEN",
                "handoff": {"verified": False},
            }
            with mock.patch.object(
                publisher.autox_flow,
                "attach_image_with_autox",
                return_value=success_without_handoff,
            ):
                mocks = self._run_workflow(record)
                result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "AUTOX_HANDOFF_FOREIGN_SCREEN")
        mocks["enter_caption_in_composer"].assert_not_called()
        mocks["detect_next_button"].assert_not_called()

    def test_autox_handoff_success_does_not_bypass_identity_gate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            record = self._mock_record(temp_dir)
            enabled = mock.patch.dict(
                os.environ, {"MBS_USE_AUTOX_ATTACHMENT": "1"}
            )
            enabled.start()
            self.addCleanup(enabled.stop)
            success = {
                "ok": True,
                "allow_caption_entry": True,
                "status": "IMAGE_ATTACHMENT_VERIFIED",
                "error_code": None,
                "identity": {"verified": True, "fingerprint": "mbsid1:valid"},
                "handoff": {"verified": True},
                "autox_result": {"stage": "FINAL"},
            }
            with mock.patch.object(
                publisher.autox_flow,
                "attach_image_with_autox",
                return_value=success,
            ):
                mocks = self._run_workflow(record)
                mocks["verify_publish_identity"].return_value = {
                    "verified": False,
                    "error_code": "ACCOUNT_NOT_VERIFIED",
                    "evidence": {"source": "hierarchy"},
                    "fingerprint": "mbsid1:wrong",
                }
                result = publish_with_test_capability("cand_pub_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "ACCOUNT_NOT_VERIFIED")
        mocks["detect_next_button"].assert_not_called()
        mocks["verify_publication_in_content_section"].assert_not_called()


class PublisherRecordsTests(unittest.TestCase):
    def _patch_records_file(self, path):
        return mock.patch.object(publisher, "PUBLISHING_RECORDS_FILE", path)

    def test_record_publishing_fields(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"
            with self._patch_records_file(path):
                publisher._record_publishing(
                    "cand_x",
                    publisher.STATUS_PUBLISHED,
                    post_reference="123",
                    caption="A caption",
                )
            data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(data), 1)
        entry = data[0]
        self.assertEqual(entry["candidate_id"], "cand_x")
        self.assertEqual(entry["operation"], "auto_publish")
        self.assertEqual(entry["platforms"], ["Facebook Page", "Instagram Business"])
        self.assertEqual(entry["status"], "PUBLISHED")
        self.assertEqual(entry["post_reference"], "123")
        self.assertEqual(entry["caption_length"], len("A caption"))
        self.assertIsNotNone(entry["attempt_at"])

    def test_is_published_true_when_record_exists(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"
            path.write_text(
                json.dumps([
                    {"candidate_id": "cand_x", "operation": "auto_publish", "status": "PUBLISHED"},
                    {"candidate_id": "cand_y", "operation": "auto_publish", "status": "FAILED"},
                ]),
                encoding="utf-8",
            )
            with self._patch_records_file(path):
                self.assertTrue(publisher.is_published("cand_x"))
                self.assertFalse(publisher.is_published("cand_y"))
                self.assertFalse(publisher.is_published("cand_z"))

    def test_load_publishing_records_fails_closed_on_corrupt_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"
            path.write_text("{corrupt", encoding="utf-8")
            with self._patch_records_file(path):
                with self.assertRaises(publisher.PublishingRecordsUnavailable):
                    publisher.load_publishing_records()
            # The damaged file is preserved for diagnosis.
            self.assertEqual(path.read_text(encoding="utf-8"), "{corrupt")

    def test_load_publishing_records_missing_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with self._patch_records_file(Path(temp_dir) / "missing.json"):
                self.assertEqual(publisher.load_publishing_records(), [])

    # Fix 2 — fail closed on missing or corrupted publishing history.

    def test_ensure_initializes_new_installation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"
            with self._patch_records_file(path):
                self.assertEqual(
                    publisher._ensure_publishing_records_file(), []
                )
                self.assertEqual(publisher.load_publishing_records(), [])
                self.assertTrue(
                    Path(temp_dir, "records.json.initialized").is_file()
                )
                self.assertEqual(path.read_text(encoding="utf-8"), "[]")
                # Repeat call is idempotent.
                self.assertEqual(
                    publisher._ensure_publishing_records_file(), []
                )

    def test_ensure_accepts_existing_valid_records(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"
            records = [
                {
                    "candidate_id": "cand_a",
                    "operation": "auto_publish",
                    "status": "PUBLISHED",
                }
            ]
            path.write_text(json.dumps(records), encoding="utf-8")
            with self._patch_records_file(path):
                self.assertEqual(
                    publisher._ensure_publishing_records_file(), records
                )
                self.assertTrue(publisher.is_published("cand_a"))

    def test_ensure_missing_initialized_records_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"
            path.write_text(
                json.dumps([
                    {"candidate_id": "cand_a", "status": "FAILED"}
                ]),
                encoding="utf-8",
            )
            with self._patch_records_file(path):
                # Mark the installation as initialized (previously used).
                Path(temp_dir, "records.json.initialized").write_text(
                    "initialized\n", encoding="utf-8"
                )
                path.unlink()
                with self.assertRaises(publisher.PublishingRecordsUnavailable):
                    publisher._ensure_publishing_records_file()
                with self.assertRaises(publisher.PublishingRecordsUnavailable):
                    publisher.load_publishing_records()
                with self.assertRaises(publisher.PublishingRecordsUnavailable):
                    publisher.is_published("cand_a")

    def test_ensure_invalid_json_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"
            path.write_text("{corrupt", encoding="utf-8")
            with self._patch_records_file(path):
                with self.assertRaises(publisher.PublishingRecordsUnavailable):
                    publisher._ensure_publishing_records_file()
                self.assertEqual(path.read_text(encoding="utf-8"), "{corrupt")

    def test_ensure_truncated_json_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"
            path.write_text(
                '[{"candidate_id": "cand_a", "status": "PU', encoding="utf-8"
            )
            with self._patch_records_file(path):
                with self.assertRaises(publisher.PublishingRecordsUnavailable):
                    publisher.load_publishing_records()

    def test_ensure_non_list_json_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"
            path.write_text('{"candidate_id": "cand_a"}', encoding="utf-8")
            with self._patch_records_file(path):
                with self.assertRaises(publisher.PublishingRecordsUnavailable):
                    publisher._ensure_publishing_records_file()

    def test_ensure_unreadable_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"
            path.write_text(json.dumps([]), encoding="utf-8")
            with self._patch_records_file(path), mock.patch.object(
                publisher.Path, "read_text",
                side_effect=OSError(13, "Permission denied"),
            ):
                with self.assertRaises(publisher.PublishingRecordsUnavailable):
                    publisher.load_publishing_records()

    def test_record_publishing_returns_false_when_records_unavailable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"
            path.write_text("{corrupt", encoding="utf-8")
            with self._patch_records_file(path):
                result = publisher._record_publishing(
                    "cand_x", publisher.STATUS_FAILED, error_code="X"
                )
                self.assertFalse(result)
                # The damaged file is preserved.
                self.assertEqual(path.read_text(encoding="utf-8"), "{corrupt")

    def test_record_publishing_returns_false_on_write_failure(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"
            # Durable writes now use open+write+fsync+atomic replace (G2);
            # simulate the full device at the fsync durability point.
            with self._patch_records_file(path), mock.patch.object(
                publisher.os, "fsync",
                side_effect=OSError(28, "No space left on device"),
            ):
                result = publisher._record_publishing(
                    "cand_x", publisher.STATUS_PUBLISHED
                )
            self.assertFalse(result)
            self.assertFalse(path.exists())


class PublishControlDetectionTests(unittest.TestCase):
    """Conservative detection of the final publish control (Fix 3)."""

    def _final_review(self):
        return mock.patch.object(
            publisher,
            "identify_screen",
            return_value=publisher.STATE_FINAL_REVIEW,
        )

    def test_unique_control_is_identified(self):
        words = [word("Post", 900.0, 2200.0)]
        with self._final_review():
            control = publisher.identify_publish_control(words)
            candidates = publisher.find_publish_control_candidates(words)
        self.assertIsNotNone(control)
        self.assertEqual(control["text"], "Post")
        self.assertEqual([item["text"] for item in candidates], ["Post"])

    def test_multiple_controls_are_ambiguous(self):
        words = [word("Publish", 900.0, 2200.0), word("Post", 900.0, 2200.0)]
        with self._final_review():
            self.assertIsNone(publisher.identify_publish_control(words))
            candidates = publisher.find_publish_control_candidates(words)
        self.assertEqual(
            [item["text"] for item in candidates], ["Publish", "Post"]
        )

    def test_caption_text_is_rejected(self):
        words = [word("publish", 900.0, 2200.0)]
        with self._final_review():
            candidates = publisher.find_publish_control_candidates(
                words, caption="Auto publish caption test"
            )
        self.assertEqual(candidates, [])

    def test_navigation_label_is_rejected(self):
        words = [word("review", 900.0, 2200.0)]
        with self._final_review():
            self.assertEqual(
                publisher.find_publish_control_candidates(words), []
            )
            self.assertIsNone(publisher.identify_publish_control(words))

    def test_unrelated_control_is_rejected(self):
        words = [word("camera", 900.0, 2200.0)]
        with self._final_review():
            self.assertEqual(
                publisher.find_publish_control_candidates(words), []
            )

    def test_overlong_text_is_rejected(self):
        words = [word("publishing-now-please", 900.0, 2200.0)]
        with self._final_review():
            self.assertEqual(
                publisher.find_publish_control_candidates(words), []
            )

    def test_non_final_screen_has_no_control(self):
        words = [word("Post", 900.0, 2200.0)]
        with mock.patch.object(
            publisher,
            "identify_screen",
            return_value=publisher.STATE_COMPOSER_VERIFIED,
        ):
            self.assertEqual(
                publisher.find_publish_control_candidates(words), []
            )
            self.assertIsNone(publisher.identify_publish_control(words))


class ReviewIdentityTests(unittest.TestCase):
    """Bounded review-screen identity proof for MBS's sparse review UI."""

    def _hierarchy(self):
        return hierarchy_xml(
            hierarchy_node(text="Review", bounds="[462,148][619,208]"),
            hierarchy_node(text="Randomly Wired",
                           bounds="[100,300][500,360]"),
            hierarchy_node(text="Publish", bounds="[471,2234][609,2287]"),
        )

    def test_full_verifier_success_is_used(self):
        with mock.patch.object(
            publisher, "verify_publish_identity",
            return_value={"verified": True, "fingerprint": "mbsid1:full",
                          "error_code": None, "evidence": {"source": "hierarchy"}},
        ):
            result = publisher.verify_review_identity(
                [], self._hierarchy(), "mbsid1:full", "BizComposerSettingActivity"
            )
        self.assertTrue(result["verified"])
        self.assertEqual(result["mode"], "full")

    def test_review_page_path_requires_authorized_baseline(self):
        baseline = publisher.identity_mod._fingerprint(
            publisher.identity_mod.EXPECTED_IDENTITY
        )
        with mock.patch.object(
            publisher, "verify_publish_identity",
            return_value={"verified": False, "fingerprint": baseline,
                          "error_code": "ACCOUNT_NOT_VERIFIED", "evidence": {}},
        ):
            ok = publisher.verify_review_identity(
                [], self._hierarchy(), baseline, "BizComposerSettingActivity"
            )
            changed = publisher.verify_review_identity(
                [], self._hierarchy(), "mbsid1:other", "BizComposerSettingActivity"
            )
        self.assertTrue(ok["verified"], ok)
        self.assertEqual(ok["mode"], "review_page")
        self.assertEqual(ok["fingerprint"], baseline)
        self.assertFalse(changed["verified"])
        self.assertEqual(changed["error_code"], "IDENTITY_CHANGED")


class VerifiedPublishControlTests(unittest.TestCase):
    """Final Publish must be hierarchy-authoritative, OCR-corroborated."""

    def _hierarchy(self, *nodes):
        return hierarchy_xml(*nodes)

    def _control_node(self, text="Post", center=(900, 2200), **overrides):
        left, top = center[0] - 100, center[1] - 20
        attrs = {
            "text": text,
            "bounds": f"[{left},{top}][{left + 200},{top + 40}]",
            "resource_id": "com.facebook.pages.app:id/publish_button",
        }
        attrs.update(overrides)
        return hierarchy_node(**attrs)

    def _words(self, text="Post", center=(900, 2200)):
        return [word(text, float(center[0]), float(center[1]))]

    def _verify(self, words, xml, caption=None):
        return publisher.verify_publish_control(
            words, xml, caption=caption
        )

    def test_unique_enabled_clickable_control_is_verified(self):
        with mock.patch.object(
            publisher, "identify_screen",
            return_value=publisher.STATE_FINAL_REVIEW,
        ):
            result = self._verify(
                self._words(), self._hierarchy(self._control_node())
            )
        self.assertTrue(result["verified"], result)
        self.assertEqual(result["error_code"], None)
        self.assertEqual(result["control"]["text"], "Post")
        self.assertTrue(result["control"]["enabled"])
        self.assertTrue(result["control"]["clickable"])

    def test_non_clickable_label_resolves_to_clickable_ancestor(self):
        outer = hierarchy_node(
            bounds="[471,2204][609,2317]", clickable="true",
            class_name="android.widget.Button",
        )
        label = hierarchy_node(
            text="Publish", bounds="[471,2234][609,2287]",
            clickable="false", class_name="android.view.ViewGroup",
        )
        with mock.patch.object(
            publisher, "identify_screen",
            return_value=publisher.STATE_FINAL_REVIEW,
        ):
            result = publisher.verify_publish_control(
                [word("Publish", 540, 2260)],
                self._hierarchy(outer, label),
            )
        self.assertTrue(result["verified"], result)
        self.assertEqual(result["control"]["center_x"], 540)
        self.assertEqual(result["control"]["center_y"], 2260.5)
        self.assertEqual(result["control"]["label_node"]["text"], "Publish")

    def test_ocr_matches_outside_hierarchy_control_are_ignored(self):
        hierarchy = self._hierarchy(
            self._control_node("Publish", (540, 2260))
        )
        words = [
            word("Customize Facebook post", 500, 400),
            word("Publish", 540, 2260),
        ]
        with mock.patch.object(
            publisher, "identify_screen",
            return_value=publisher.STATE_FINAL_REVIEW,
        ):
            result = publisher.verify_publish_control(words, hierarchy)
        self.assertTrue(result["verified"], result)
        self.assertEqual(result["evidence"]["ocr_candidates"], 1)

    def test_multiple_hierarchy_controls_are_rejected(self):
        with mock.patch.object(
            publisher, "identify_screen",
            return_value=publisher.STATE_FINAL_REVIEW,
        ):
            result = self._verify(
                self._words(),
                self._hierarchy(
                    self._control_node("Post", (900, 2200)),
                    self._control_node("Publish", (400, 2200)),
                ),
            )
        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], "PUBLISH_CONTROL_AMBIGUOUS")

    def test_disabled_control_is_rejected(self):
        with mock.patch.object(
            publisher, "identify_screen",
            return_value=publisher.STATE_FINAL_REVIEW,
        ):
            result = self._verify(
                self._words(),
                self._hierarchy(self._control_node(enabled="false")),
            )
        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], "PUBLISH_CONTROL_DISABLED")

    def test_non_clickable_control_is_rejected(self):
        with mock.patch.object(
            publisher, "identify_screen",
            return_value=publisher.STATE_FINAL_REVIEW,
        ):
            result = self._verify(
                self._words(),
                self._hierarchy(self._control_node(clickable="false")),
            )
        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], "PUBLISH_CONTROL_NOT_CLICKABLE")

    def test_foreign_package_control_is_rejected(self):
        with mock.patch.object(
            publisher, "identify_screen",
            return_value=publisher.STATE_FINAL_REVIEW,
        ):
            result = self._verify(
                self._words(),
                self._hierarchy(
                    self._control_node(package="com.example.evil")
                ),
            )
        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], "PUBLISH_CONTROL_FOREIGN_PACKAGE")

    def test_missing_or_malformed_hierarchy_fails_closed(self):
        with mock.patch.object(
            publisher, "identify_screen",
            return_value=publisher.STATE_FINAL_REVIEW,
        ):
            for xml in (None, "", "<broken"):
                result = self._verify(self._words(), xml)
                self.assertFalse(result["verified"])
                self.assertEqual(
                    result["error_code"], "PUBLISH_HIERARCHY_UNAVAILABLE"
                )

    def test_ocr_hierarchy_disagreement_fails_closed(self):
        with mock.patch.object(
            publisher, "identify_screen",
            return_value=publisher.STATE_FINAL_REVIEW,
        ):
            result = self._verify(
                self._words("Post", (200, 500)),
                self._hierarchy(self._control_node(center=(900, 2200))),
            )
        self.assertFalse(result["verified"])
        self.assertEqual(
            result["error_code"], "PUBLISH_OCR_HIERARCHY_DISAGREEMENT"
        )

    def test_caption_text_is_not_a_control(self):
        with mock.patch.object(
            publisher, "identify_screen",
            return_value=publisher.STATE_FINAL_REVIEW,
        ):
            result = self._verify(
                self._words("publish"),
                self._hierarchy(self._control_node(text="publish")),
                caption="We publish an update today",
            )
        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], "PUBLISH_CONTROL_NOT_FOUND")

    def test_unexpected_dialog_fails_closed(self):
        dialog = hierarchy_node(
            text="Are you sure?",
            class_name="android.app.Dialog",
            bounds="[100,100][900,900]",
        )
        with mock.patch.object(
            publisher, "identify_screen",
            return_value=publisher.STATE_FINAL_REVIEW,
        ):
            result = self._verify(
                self._words(),
                self._hierarchy(dialog, self._control_node()),
            )
        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], "UNEXPECTED_DIALOG")

    def test_wrong_screen_fails_closed(self):
        with mock.patch.object(
            publisher, "identify_screen",
            return_value=publisher.STATE_NEW_POST_COMPOSER,
        ):
            result = self._verify(
                self._words(), self._hierarchy(self._control_node())
            )
        self.assertFalse(result["verified"])
        self.assertEqual(result["error_code"], "UNEXPECTED_SCREEN")


class UncertainAttemptTests(CandidateTestCase):
    """Fix 4: uncertain outcomes block automatic retries."""

    def test_has_uncertain_attempt_detects_uncertain_records(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"
            path.write_text(json.dumps([
                {
                    "candidate_id": "cand_u",
                    "operation": "auto_publish",
                    "status": "PUBLISH_RESULT_UNCERTAIN",
                    "error_code": "PUBLISH_TIMEOUT",
                },
                {
                    "candidate_id": "cand_u",
                    "operation": "auto_publish",
                    "status": "FAILED",
                },
                {
                    "candidate_id": "cand_f",
                    "operation": "auto_publish",
                    "status": "FAILED",
                },
                {
                    "candidate_id": "cand_other",
                    "operation": "auto_publish",
                    "status": "PUBLISH_RESULT_UNCERTAIN",
                },
            ]), encoding="utf-8")
            with mock.patch.object(publisher, "PUBLISHING_RECORDS_FILE", path):
                self.assertTrue(publisher.has_uncertain_attempt("cand_u"))
                self.assertFalse(publisher.has_uncertain_attempt("cand_f"))
                self.assertTrue(publisher.has_uncertain_attempt("cand_other"))
                self.assertFalse(publisher.has_uncertain_attempt("cand_missing"))

    def test_publish_candidate_blocks_on_uncertain_attempt(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            path = Path(temp_dir) / "records.json"
            path.write_text(json.dumps([
                {
                    "candidate_id": "cand_pub_1",
                    "operation": "auto_publish",
                    "status": "PUBLISH_RESULT_UNCERTAIN",
                    "error_code": "PUBLISH_TIMEOUT",
                    "error": "timeout waiting for publish result",
                },
            ]), encoding="utf-8")
            record = self.verified_candidate(
                generated_content_path=write_content_file(temp_dir),
                generated_image_path=str(write_image_file(temp_dir)),
            )
            with mock.patch.object(publisher, "PUBLISHING_RECORDS_FILE", path), \
                 mock.patch.object(
                     caption_mod, "load_candidate_snapshot_by_id",
                     return_value=(record, None)
                 ), \
                 mock.patch.object(attachment, "tap") as tap_mock:
                result = publish_with_test_capability("cand_pub_1")
                # A later pipeline execution (simulated restart) returns
                # the same reconciliation-required result.
                result_again = publish_with_test_capability("cand_pub_1")
            tap_mock.assert_not_called()
            for entry in (result, result_again):
                self.assertFalse(entry["success"])
                self.assertEqual(entry["status"], publisher.STATUS_UNCERTAIN)
                self.assertEqual(
                    entry["error_code"], "PUBLISH_RECONCILIATION_REQUIRED"
                )
            # The uncertain attempt is preserved, not cleared or rewritten.
            records = json.loads(path.read_text(encoding="utf-8"))
            self.assertTrue(any(
                entry["candidate_id"] == "cand_pub_1"
                and entry["status"] == "PUBLISH_RESULT_UNCERTAIN"
                for entry in records
            ))

    def test_has_unresolved_attempt_latest_semantics(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"

            def write(entries):
                path.write_text(json.dumps(entries), encoding="utf-8")

            with mock.patch.object(publisher, "PUBLISHING_RECORDS_FILE", path):
                write([])
                self.assertFalse(publisher.has_unresolved_attempt("cand_u"))
                write([
                    {"candidate_id": "cand_u", "operation": "auto_publish",
                     "status": "PUBLISHING_IN_PROGRESS",
                     "attempt_at": "2026-11-22T00:00:00+00:00"},
                ])
                self.assertTrue(publisher.has_unresolved_attempt("cand_u"))
                write([
                    {"candidate_id": "cand_u", "operation": "auto_publish",
                     "status": "PUBLISH_RESULT_UNCERTAIN",
                     "attempt_at": "2026-11-22T00:00:00+00:00"},
                ])
                self.assertTrue(publisher.has_unresolved_attempt("cand_u"))
                # A later confirmed FAILED resolves the attempt.
                write([
                    {"candidate_id": "cand_u", "operation": "auto_publish",
                     "status": "PUBLISHING_IN_PROGRESS",
                     "attempt_at": "2026-11-22T00:00:00+00:00"},
                    {"candidate_id": "cand_u", "operation": "auto_publish",
                     "status": "FAILED",
                     "attempt_at": "2026-11-22T00:01:00+00:00"},
                ])
                self.assertFalse(publisher.has_unresolved_attempt("cand_u"))
                # A later confirmed PUBLISHED resolves the attempt.
                write([
                    {"candidate_id": "cand_u", "operation": "auto_publish",
                     "status": "PUBLISHING_IN_PROGRESS",
                     "attempt_at": "2026-11-22T00:00:00+00:00"},
                    {"candidate_id": "cand_u", "operation": "auto_publish",
                     "status": "PUBLISHED",
                     "attempt_at": "2026-11-22T00:02:00+00:00"},
                ])
                self.assertFalse(publisher.has_unresolved_attempt("cand_u"))
                # Other operations are ignored.
                write([
                    {"candidate_id": "cand_u", "operation": "other",
                     "status": "PUBLISHING_IN_PROGRESS",
                     "attempt_at": "2026-11-22T00:00:00+00:00"},
                ])
                self.assertFalse(publisher.has_unresolved_attempt("cand_u"))

    def test_has_unresolved_attempt_deterministic_lifecycle_ordering(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "records.json"

            def write(entries):
                path.write_text(json.dumps(entries), encoding="utf-8")

            def entry(status, attempt_at=None, candidate="cand_u", operation="auto_publish"):
                item = {
                    "candidate_id": candidate,
                    "operation": operation,
                    "status": status,
                }
                if attempt_at is not None:
                    item["attempt_at"] = attempt_at
                return item

            stamp = "2026-11-28T06:39:01.050694+00:00"
            with mock.patch.object(publisher, "PUBLISHING_RECORDS_FILE", path):
                # Equal timestamps: the terminal FAILED transition wins even
                # though it shares the reservation's attempt_at.
                write([
                    entry("PUBLISHING_IN_PROGRESS", stamp),
                    entry("FAILED", stamp),
                ])
                self.assertFalse(publisher.has_unresolved_attempt("cand_u"))
                # Reverse file order must not change the lifecycle outcome.
                write([
                    entry("FAILED", stamp),
                    entry("PUBLISHING_IN_PROGRESS", stamp),
                ])
                self.assertFalse(publisher.has_unresolved_attempt("cand_u"))
                # Different timestamps still decide by time.
                write([
                    entry("FAILED", "2026-11-28T06:39:01+00:00"),
                    entry("PUBLISHING_IN_PROGRESS", "2026-11-28T06:40:00+00:00"),
                ])
                self.assertTrue(publisher.has_unresolved_attempt("cand_u"))
                # Multiple attempts: a resolved earlier attempt cannot clear
                # a genuinely unresolved later attempt, and vice versa.
                write([
                    entry("PUBLISHING_IN_PROGRESS", "2026-11-28T06:00:00+00:00"),
                    entry("FAILED", "2026-11-28T06:01:00+00:00"),
                    entry("PUBLISHING_IN_PROGRESS", "2026-11-28T06:02:00+00:00"),
                ])
                self.assertTrue(publisher.has_unresolved_attempt("cand_u"))
                write([
                    entry("PUBLISHING_IN_PROGRESS", "2026-11-28T06:00:00+00:00"),
                    entry("FAILED", "2026-11-28T06:05:00+00:00"),
                ])
                self.assertFalse(publisher.has_unresolved_attempt("cand_u"))
                # Unknown outcomes are never treated as safe to retry.
                write([
                    entry("PUBLISHING_IN_PROGRESS", stamp),
                    entry("PUBLISH_RESULT_UNCERTAIN", stamp),
                ])
                self.assertTrue(publisher.has_unresolved_attempt("cand_u"))
                write([entry("PUBLISH_RESULT_UNCERTAIN", stamp)])
                self.assertTrue(publisher.has_unresolved_attempt("cand_u"))
                write([entry("UNKNOWN", stamp)])
                self.assertTrue(publisher.has_unresolved_attempt("cand_u"))
                # A verified published attempt is resolved.
                write([
                    entry("PUBLISHING_IN_PROGRESS", stamp),
                    entry("PUBLISHED", stamp),
                ])
                self.assertFalse(publisher.has_unresolved_attempt("cand_u"))
                # Historical records without attempt_at still resolve by
                # lifecycle rank and never rewrite their schema.
                write([entry("FAILED")])
                self.assertFalse(publisher.has_unresolved_attempt("cand_u"))
                write([entry("PUBLISHING_IN_PROGRESS")])
                self.assertTrue(publisher.has_unresolved_attempt("cand_u"))
                # Other candidates and operations are not affected.
                write([
                    entry("FAILED", stamp, candidate="cand_other"),
                    entry("PUBLISHING_IN_PROGRESS", stamp, operation="other"),
                ])
                self.assertFalse(publisher.has_unresolved_attempt("cand_u"))

    def test_publish_candidate_blocks_when_latest_is_in_progress(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            path = Path(temp_dir) / "records.json"
            path.write_text(json.dumps([
                {"candidate_id": "cand_pub_1", "operation": "auto_publish",
                 "status": "PUBLISHING_IN_PROGRESS",
                 "attempt_at": "2026-11-22T00:00:00+00:00",
                 "error_code": "PUBLISH_RESERVED"},
            ]), encoding="utf-8")
            record = self.verified_candidate(
                generated_content_path=write_content_file(temp_dir),
                generated_image_path=str(write_image_file(temp_dir)),
            )
            with mock.patch.object(publisher, "PUBLISHING_RECORDS_FILE", path), \
                 mock.patch.object(
                     caption_mod, "load_candidate_snapshot_by_id",
                     return_value=(record, None)
                 ), \
                 mock.patch.object(attachment, "tap") as tap_mock:
                result = publish_with_test_capability("cand_pub_1")
            tap_mock.assert_not_called()
            self.assertFalse(result["success"])
            self.assertEqual(
                result["error_code"], "PUBLISH_RECONCILIATION_REQUIRED"
            )

class PublishEligibleCandidatesTests(unittest.TestCase):
    def test_publishes_eligible_records(self):
        record = make_candidate()
        published = []

        def fake_publish(candidate_id):
            published.append(candidate_id)
            return {
                "success": True,
                "status": publisher.STATUS_PUBLISHED,
                "candidate_id": candidate_id,
            }

        with mock.patch.object(
            publisher, "load_candidate_records",
            return_value=[record, {"candidate_id": None}, {"author": "orphan"}],
        ), mock.patch.object(publisher, "publish_candidate", side_effect=fake_publish):
            summary = publisher.publish_eligible_candidates()

        self.assertEqual(published, ["cand_pub_1"])
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0]["candidate_id"], "cand_pub_1")

    def test_corrupt_candidate_store_fails_closed_without_publish(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "captured_posts.json"
            path.write_text("{not-json", encoding="utf-8")
            with mock.patch.object(publisher, "CANDIDATE_FILE", path), \
                 mock.patch.object(publisher, "publish_candidate") as publish:
                summary = publisher.publish_eligible_candidates()
        self.assertEqual(len(summary), 1)
        self.assertFalse(summary[0]["success"])
        self.assertEqual(
            summary[0]["error_code"], "CANDIDATE_STORE_UNREADABLE"
        )
        publish.assert_not_called()

    def test_unexpected_error_recorded(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "publishing_records.json"
            with mock.patch.object(publisher, "PUBLISHING_RECORDS_FILE", path), \
                 mock.patch.object(
                     publisher, "load_candidate_records",
                     return_value=[{"candidate_id": "cand_bad"}]
                 ), mock.patch.object(
                     publisher, "publish_candidate",
                     side_effect=RuntimeError("boom")
                 ):
                summary = publisher.publish_eligible_candidates()
                records = json.loads(path.read_text(encoding="utf-8"))
        self.assertFalse(summary[0]["success"])
        self.assertEqual(summary[0]["error_code"], "UNEXPECTED_ERROR")
        # The failure record is written only to the temporary records.
        self.assertTrue(any(
            entry["candidate_id"] == "cand_bad"
            for entry in records
        ))


class NoPublishingActionsTests(unittest.TestCase):
    def test_only_publish_candidate_may_tap_publish_control(self):
        publisher.assert_no_publishing_actions()

    def test_threads_never_selected_and_platforms_correct(self):
        markers = (
            publisher.APP_HOME_MARKERS
            + publisher.COMPOSER_MARKERS
            + publisher.FINAL_REVIEW_MARKERS
            + publisher.PUBLISHED_MARKERS
            + publisher.PUBLISH_CONTROL_MARKERS
            + publisher.NEXT_BUTTON_MARKERS
            + publisher.CREATE_POST_MARKERS
        )
        self.assertFalse(any("threads" in marker.lower() for marker in markers))
        self.assertEqual(
            publisher.EXPECTED_PLATFORMS, ["Facebook Page", "Instagram Business"]
        )


if __name__ == "__main__":
    unittest.main()
