"""Mocked tests for Meta Business Suite caption entry (no publishing).

Covers caption selection gates, safe field identification, controlled
Android entry with OCR verification, failure codes, and proof that no
publishing action can be triggered through this module.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from android_control import ShizukuUnavailableError

import publishing.meta_business_suite_caption as caption_mod

COMPOSER_ACTIVITY = (
    "com.facebook.pages.app/com.facebook.pages.bizapp_di.root.activity.BizComposerEditActivity"
)


def word(text, top, left, width=100, height=20, confidence=90.0):
    return {
        "text": text,
        "top": top,
        "left": left,
        "width": width,
        "height": height,
        "confidence": confidence,
    }


def hierarchy_xml(*node_texts):
    """Build a minimal uiautomator hierarchy with the given node texts."""
    parts = ['<?xml version="1.0" encoding="UTF-8"?>', "<hierarchy>"]
    for index, node_text in enumerate(node_texts):
        parts.append(
            f'<node index="{index}" text="{node_text}" content-desc="" '
            'bounds="[0,0][100,20]" />'
        )
    parts.append("</hierarchy>")
    return "".join(parts)


def make_candidate(
    candidate_id="cand_cap_1",
    content_status="COMPLETED",
    review_status="APPROVED_FOR_RESEARCH",
    evidence_verdict=None,
    evidence_verification_status=None,
    generated_content_path=None,
    ai_review=None,
):
    record = {
        "candidate_id": candidate_id,
        "text": "Test candidate about AI safety and technology.",
        "content_generation_status": content_status,
        "ai_review_status": review_status,
        "content_approval": {
            "approved": True,
            "status": "APPROVED",
            "mode": "AI_REVIEW_ONLY",
            "reasons": [],
            "notes": [],
        },
        "evidence_verdict": evidence_verdict,
        "evidence_verification_status": evidence_verification_status,
        "generated_content_path": generated_content_path,
    }
    if ai_review is not None:
        record["ai_review"] = ai_review
    return record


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


def write_content_file(
    temp_dir,
    candidate_id="cand_cap_1",
    facebook=COMPLIANT_CAPTION,
    instagram="",
    hashtags=FIVE_HASHTAGS,
):
    content_dir = Path(temp_dir) / "output" / "content" / candidate_id
    content_dir.mkdir(parents=True, exist_ok=True)
    content = ""
    if facebook:
        content += "FACEBOOK CAPTION:\n" + facebook + "\n\n"
    if instagram:
        content += "INSTAGRAM CAPTION:\n" + instagram + "\n\n"
    content += "5 HASHTAGS:\n" + hashtags + "\n"
    path = content_dir / "full_content.txt"
    path.write_text(content, encoding="utf-8")
    return str(path)


class CandidateTestCase(unittest.TestCase):
    def _approve(self):
        """Isolate caption logic from the separately owned evidence gate."""
        patcher = mock.patch.object(
            caption_mod,
            "check_content_approval",
            return_value={
                "approved": True,
                "status": "APPROVED",
                "mode": "TEST",
                "reasons": [],
                "notes": [],
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _patch_dirs(self, temp_dir):
        patchers = [
            mock.patch.object(caption_mod, "BASE_DIR", Path(temp_dir)),
            mock.patch.object(
                caption_mod,
                "CONTENT_OUTPUT_DIR",
                Path(temp_dir) / "output" / "content",
            ),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)


class SelectCaptionTests(CandidateTestCase):
    def setUp(self):
        self._approve()

    def test_approved_candidate_selects_facebook_caption(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = write_content_file(temp_dir)
            candidate = make_candidate(generated_content_path=path)
            self._patch_dirs(temp_dir)
            result = caption_mod.select_caption(candidate)

        self.assertTrue(result["success"], result)
        self.assertEqual(result["error_code"], "CAPTION_SELECTED")
        self.assertEqual(result["candidate_id"], "cand_cap_1")
        self.assertEqual(result["caption_source"], "facebook")
        self.assertTrue(result["caption"].startswith(COMPLIANT_CAPTION))
        # The generated five-hashtag block is appended exactly once.
        self.assertTrue(result["caption"].endswith(FIVE_HASHTAGS))
        self.assertEqual(len(result["hashtags"]), 5)

    def test_five_hashtags_are_appended_once(self):
        caption_body = (
            "Researchers tested a machine learning model on hard mazes.\n\n"
            "The software engineering team described a small AI experiment.\n\n"
            "The authors stated the limits clearly.\n\n"
            "What would you test next?"
        )
        hashtags = (
            "#MachineLearning #ArtificialIntelligence #SoftwareEngineering "
            "#TechResearch #AIExperiment"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            path = write_content_file(
                temp_dir, facebook=caption_body, hashtags=hashtags
            )
            candidate = make_candidate(generated_content_path=path)
            self._patch_dirs(temp_dir)
            result = caption_mod.select_caption(candidate)

        self.assertTrue(result["success"], result)
        self.assertTrue(result["caption"].endswith(hashtags))
        self.assertEqual(len(result["hashtags"]), 5)
        self.assertFalse(result["duplicated_hashtag_block"])
        self.assertTrue(result["quality"]["ok"], result["quality"]["reasons"])

    def test_existing_hashtag_block_is_not_duplicated(self):
        hashtags = (
            "#MachineLearning #ArtificialIntelligence #SoftwareEngineering "
            "#TechResearch #AIExperiment"
        )
        caption_body = (
            "Researchers tested a machine learning model on hard mazes.\n\n"
            "The software engineering team described a small AI experiment.\n\n"
            "The authors stated the limits clearly.\n\n"
            "What would you test next?\n\n" + hashtags
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            path = write_content_file(
                temp_dir, facebook=caption_body, hashtags=hashtags
            )
            candidate = make_candidate(generated_content_path=path)
            self._patch_dirs(temp_dir)
            result = caption_mod.select_caption(candidate)

        self.assertTrue(result["success"], result)
        self.assertEqual(result["caption"].count(hashtags), 1)
        self.assertEqual(len(result["hashtags"]), 5)

    def test_legacy_caption_without_five_hashtags_is_never_accepted(self):
        """A caption with fewer than five hashtags is refused outright."""
        with tempfile.TemporaryDirectory() as temp_dir:
            path = write_content_file(
                temp_dir, facebook=COMPLIANT_CAPTION, hashtags="#AI #tools"
            )
            candidate = make_candidate(generated_content_path=path)
            self._patch_dirs(temp_dir)
            result = caption_mod.select_caption(candidate)

        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_QUALITY_FAILED")
        self.assertIn("hashtag_count", result["evidence"]["reasons"])

    def test_legacy_caption_without_any_hashtag_block_is_never_accepted(self):
        """A caption with no generated hashtag section is refused outright."""
        with tempfile.TemporaryDirectory() as temp_dir:
            path = write_content_file(
                temp_dir, facebook=COMPLIANT_CAPTION, hashtags=""
            )
            candidate = make_candidate(generated_content_path=path)
            self._patch_dirs(temp_dir)
            result = caption_mod.select_caption(candidate)

        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_QUALITY_FAILED")
        self.assertIn("hashtag_count", result["evidence"]["reasons"])

    def test_irrelevant_hashtag_fails_quality_gate(self):
        caption_body = (
            "Researchers tested a machine learning model on hard mazes.\n\n"
            "The software engineering team described a small AI experiment.\n\n"
            "The authors stated the limits clearly.\n\n"
            "What would you test next?"
        )
        hashtags = (
            "#MachineLearning #ArtificialIntelligence #SoftwareEngineering "
            "#TechResearch #CelebrityGossip"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            path = write_content_file(
                temp_dir, facebook=caption_body, hashtags=hashtags
            )
            candidate = make_candidate(generated_content_path=path)
            self._patch_dirs(temp_dir)
            result = caption_mod.select_caption(candidate)

        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_QUALITY_FAILED")
        self.assertIn("irrelevant_hashtag", result["evidence"]["reasons"])

    def test_instagram_caption_used_when_facebook_missing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = write_content_file(
                temp_dir,
                facebook="",
                instagram=COMPLIANT_CAPTION,
                hashtags=FIVE_HASHTAGS,
            )
            candidate = make_candidate(generated_content_path=path)
            self._patch_dirs(temp_dir)
            result = caption_mod.select_caption(candidate)

        self.assertTrue(result["success"], result)
        self.assertEqual(result["caption_source"], "instagram")
        self.assertTrue(result["caption"].startswith(COMPLIANT_CAPTION))

    def test_missing_caption_file(self):
        candidate = make_candidate(generated_content_path="/nonexistent/full_content.txt")
        result = caption_mod.select_caption(candidate)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_FILE_MISSING")

    def test_caption_dir_mismatch(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            path = write_content_file(temp_dir, candidate_id="cand_other")
            candidate = make_candidate(generated_content_path=path)
            result = caption_mod.select_caption(candidate)

        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_DIR_MISMATCH")

    def test_empty_caption(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            path = write_content_file(temp_dir, facebook="", instagram="", hashtags="")
            candidate = make_candidate(generated_content_path=path)
            result = caption_mod.select_caption(candidate)

        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_EMPTY")

    def test_unicode_and_emoji_caption_preserved(self):
        unicode_caption = (
            "Café 🚀 — the machine learning model ran the AI benchmark study "
            "without a single failed test.\n\n"
            "The software engineering team described the setup and the limits "
            "of the published result.\n\n"
            "The authors stated the limits clearly and did not claim a broader "
            "result.\n\n"
            "What would you test next?"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            path = write_content_file(temp_dir, facebook=unicode_caption)
            candidate = make_candidate(generated_content_path=path)
            self._patch_dirs(temp_dir)
            result = caption_mod.select_caption(candidate)

        self.assertTrue(result["success"], result)
        self.assertIn("Café 🚀", result["caption"])

    def test_multiline_caption_preserved(self):
        multiline_caption = (
            "Line one describes the machine learning model used in the AI "
            "benchmark study.\n"
            "Line two states the limits of the published result.\n\n"
            "The software engineering team described the experiment setup.\n\n"
            "The authors stated the limits clearly.\n\n"
            "What would you test next?"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            path = write_content_file(temp_dir, facebook=multiline_caption)
            candidate = make_candidate(generated_content_path=path)
            self._patch_dirs(temp_dir)
            result = caption_mod.select_caption(candidate)

        self.assertTrue(result["success"], result)
        self.assertIn("Line one", result["caption"])
        self.assertIn("\n", result["caption"])

    def test_select_caption_is_read_only(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = write_content_file(temp_dir, facebook=COMPLIANT_CAPTION)
            candidate = make_candidate(generated_content_path=path)
            self._patch_dirs(temp_dir)
            before = Path(path).read_bytes()
            candidate_file = caption_mod.CANDIDATE_FILE
            candidate_before = (
                candidate_file.read_bytes() if candidate_file.is_file() else None
            )
            result = caption_mod.select_caption(candidate)
            after = Path(path).read_bytes()
            candidate_after = (
                candidate_file.read_bytes() if candidate_file.is_file() else None
            )

        self.assertTrue(result["success"])
        self.assertEqual(before, after)
        self.assertEqual(candidate_before, candidate_after)


class SelectCaptionGateTests(CandidateTestCase):
    def test_rejected_candidate(self):
        candidate = make_candidate(review_status="REJECTED")
        result = caption_mod.select_caption(candidate)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CANDIDATE_REJECTED")

    def test_blocked_approval_status(self):
        candidate = make_candidate(
            ai_review={
                "status": "REJECTED",
                "spam_or_engagement_bait": True,
                "reason": "spam",
            }
        )
        result = caption_mod.select_caption(candidate)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CANDIDATE_REJECTED")

    def test_needs_verification_candidate(self):
        self._approve()
        candidate = make_candidate(review_status="NEEDS_VERIFICATION")
        result = caption_mod.select_caption(candidate)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CANDIDATE_NEEDS_VERIFICATION")

    def test_verified_needs_verification_allowed(self):
        self._approve()
        with tempfile.TemporaryDirectory() as temp_dir:
            self._patch_dirs(temp_dir)
            path = write_content_file(temp_dir, facebook=COMPLIANT_CAPTION)
            candidate = make_candidate(
                review_status="NEEDS_VERIFICATION",
                evidence_verdict="VERIFIED_FOR_CONTENT",
                evidence_verification_status="COMPLETED",
                generated_content_path=path,
            )
            result = caption_mod.select_caption(candidate)

        self.assertTrue(result["success"])
        self.assertEqual(result["caption_source"], "facebook")

    def test_content_not_complete(self):
        self._approve()
        candidate = make_candidate(content_status="PARTIAL")
        result = caption_mod.select_caption(candidate)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CANDIDATE_CONTENT_NOT_COMPLETE")

    def test_invalid_candidate_not_a_dict(self):
        result = caption_mod.select_caption("not-a-dict")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "INVALID_CANDIDATE")

    def test_invalid_candidate_without_id(self):
        result = caption_mod.select_caption(make_candidate(candidate_id=None))
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "INVALID_CANDIDATE")


class LoadCandidateByIdTests(unittest.TestCase):
    def test_found(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            file_path = Path(temp_dir) / "captured_posts.json"
            file_path.write_text(
                json.dumps([make_candidate()], ensure_ascii=False), encoding="utf-8"
            )
            with mock.patch.object(caption_mod, "CANDIDATE_FILE", file_path):
                record = caption_mod.load_candidate_by_id("cand_cap_1")
        self.assertIsNotNone(record)
        self.assertEqual(record["candidate_id"], "cand_cap_1")

    def test_not_found(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            file_path = Path(temp_dir) / "captured_posts.json"
            file_path.write_text(
                json.dumps([make_candidate()], ensure_ascii=False), encoding="utf-8"
            )
            with mock.patch.object(caption_mod, "CANDIDATE_FILE", file_path):
                record = caption_mod.load_candidate_by_id("cand_missing")
        self.assertIsNone(record)

    def test_file_missing(self):
        with mock.patch.object(
            caption_mod, "CANDIDATE_FILE", Path("/nonexistent/captured_posts.json")
        ):
            self.assertIsNone(caption_mod.load_candidate_by_id("cand_cap_1"))

    def test_invalid_id(self):
        with mock.patch.object(caption_mod, "CANDIDATE_FILE", Path("/x.json")):
            self.assertIsNone(caption_mod.load_candidate_by_id("bad id/../x"))


class IdentifyCaptionFieldTests(unittest.TestCase):
    def test_finds_marker_above_media_row(self):
        words = [
            word("Write something", 900, 100, width=220, height=30, confidence=92),
            word("Photo/video", 1183, 174, width=225, height=32),
        ]
        field = caption_mod.identify_caption_field(words, {"top": 1183})
        self.assertIsNotNone(field)
        self.assertEqual(field["text"], "Write something")
        self.assertEqual(field["center_x"], 210.0)
        self.assertEqual(field["center_y"], 915.0)

    def test_requires_confidence(self):
        words = [word("Write something", 900, 100, width=220, height=30, confidence=50)]
        self.assertIsNone(caption_mod.identify_caption_field(words, None))

    def test_no_markers(self):
        words = [word("Random text", 900, 100)]
        self.assertIsNone(caption_mod.identify_caption_field(words, None))

    def test_excludes_media_row(self):
        words = [word("Caption below media", 1200, 100)]
        self.assertIsNone(caption_mod.identify_caption_field(words, {"top": 500}))


class VerifyCaptionEntryTests(unittest.TestCase):
    def test_ok(self):
        result = caption_mod.verify_caption_entry(
            "Hello world", [word("Hello world", 200, 50)]
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_ENTERED")
        self.assertTrue(result["caption_verified"])

    def test_empty_entry(self):
        result = caption_mod.verify_caption_entry("Hello", [])
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_ENTRY_EMPTY")

    def test_mismatch_partial(self):
        result = caption_mod.verify_caption_entry(
            "Hello world", [word("Hello", 200, 50)]
        )
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_MISMATCH")
        self.assertIn("world", result["missing_tokens"])

    def test_hierarchy_fallback_accepts_an_exact_single_node_match(self):
        caption = "Research software teams published a machine learning study"
        xml = hierarchy_xml("Photo/Video", caption, "Publish")
        with mock.patch.object(
            caption_mod, "capture_ui_hierarchy", return_value=xml
        ):
            result = caption_mod.verify_caption_entry(
                caption, [word("Research", 50, 200)]
            )
        self.assertTrue(result["success"], result)
        self.assertEqual(result["error_code"], "CAPTION_ENTERED")

    def test_hierarchy_fallback_never_concatenates_unrelated_nodes(self):
        """Text split across unrelated nodes is not the entered caption."""
        caption = "Research software teams published a machine learning study"
        xml = hierarchy_xml("Research software teams", "published a machine learning study")
        with mock.patch.object(
            caption_mod, "capture_ui_hierarchy", return_value=xml
        ):
            result = caption_mod.verify_caption_entry(
                caption, [word("Research", 50, 200)]
            )
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_MISMATCH")

    def test_hierarchy_fallback_rejects_a_different_caption_in_one_node(self):
        caption = "Research software teams published a machine learning study"
        xml = hierarchy_xml("Photo/Video", "An entirely different caption", "Publish")
        with mock.patch.object(
            caption_mod, "capture_ui_hierarchy", return_value=xml
        ):
            result = caption_mod.verify_caption_entry(
                caption, [word("Research", 50, 200)]
            )
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_MISMATCH")

    def test_ocr_al_repair_tolerance(self):
        words = [
            word("Found", 200, 50),
            word("an", 260, 50),
            word("agentic", 320, 50),
            word("Al", 400, 50),
            word("company", 460, 50),
        ]
        result = caption_mod.verify_caption_entry("Found an agentic AI company", words)
        self.assertTrue(result["success"])


class ReadOnlyCaptureRetryTests(unittest.TestCase):
    def test_transport_timeout_is_retried(self):
        with mock.patch.object(
            caption_mod, "capture_screenshot",
            side_effect=[ShizukuUnavailableError("timeout"), Path("/composer.png")],
        ) as capture_mock, mock.patch.object(
            caption_mod, "get_ocr_words", return_value=[]
        ), mock.patch.object(caption_mod.time, "sleep"):
            self.assertEqual(caption_mod._capture_words_with_retry(), [])
        self.assertEqual(capture_mock.call_count, 2)

    def test_persistent_transport_failure_raises(self):
        with mock.patch.object(
            caption_mod, "capture_screenshot",
            side_effect=ShizukuUnavailableError("timeout"),
        ), mock.patch.object(caption_mod.time, "sleep"):
            with self.assertRaises(ShizukuUnavailableError):
                caption_mod._capture_words_with_retry(max_attempts=2)


class InputCaptionTextTests(unittest.TestCase):
    """Caption entry uses one bounded AutoX set_text action, never keyevents."""

    def _run(self, caption, outcome=None):
        outcome = outcome if outcome is not None else {"ok": True}
        with mock.patch.object(
            caption_mod, "_assert_device_action_allowed"
        ) as allowed, mock.patch.object(
            caption_mod, "_wait_for_composer_focus"
        ) as wait, mock.patch.object(
            caption_mod.time, "sleep"
        ), mock.patch.object(
            caption_mod.autox_device_agent, "AutoXDeviceAgent"
        ) as agent_cls:
            agent_cls.return_value.set_text.return_value = outcome
            caption_mod._input_caption_text(caption)
        return allowed, wait, agent_cls.return_value.set_text

    def test_multiline_is_set_exactly_without_keyevent_commands(self):
        caption = "Line one\n\nLine two"
        allowed, wait, set_text = self._run(caption)
        allowed.assert_called_once_with(action="android_set_text")
        set_text.assert_called_once_with(caption)
        wait.assert_called_once_with()

    def test_unicode_is_preserved(self):
        caption = "Café 🚀 —_directly—"
        _, _, set_text = self._run(caption)
        set_text.assert_called_once_with(caption)

    def test_agent_failure_fails_closed_before_focus_wait(self):
        caption = "Line one\n\nLine two"
        with mock.patch.object(
            caption_mod, "_assert_device_action_allowed"
        ), mock.patch.object(
            caption_mod, "_wait_for_composer_focus"
        ) as wait, mock.patch.object(
            caption_mod.autox_device_agent, "AutoXDeviceAgent"
        ) as agent_cls:
            agent_cls.return_value.set_text.return_value = {
                "ok": False,
                "error_code": "AUTOX_RESULT_TIMEOUT",
            }
            with self.assertRaises(RuntimeError) as error:
                caption_mod._input_caption_text(caption)
        self.assertIn("AUTOX_RESULT_TIMEOUT", str(error.exception))
        wait.assert_not_called()


class _Unset:
    """Sentinel so tests can distinguish 'not provided' from None."""


_UNSET = _Unset()


class EnterCaptionInComposerTests(unittest.TestCase):
    def _run_enter(
        self,
        caption,
        words=None,
        photo_control=None,
        field=_UNSET,
        verify=None,
        tap_error=None,
        input_error=None,
        post_entry=None,
    ):
        words = words if words is not None else [
            word("Write something", 900, 100, width=220, height=30, confidence=92)
        ]
        if field is _UNSET:
            field = {
                "text": "Write something",
                "top": 900,
                "left": 100,
                "width": 220,
                "height": 30,
                "confidence": 92.0,
                "center_x": 210.0,
                "center_y": 915.0,
            }
        verify = verify if verify is not None else {
            "success": True,
            "error_code": "CAPTION_ENTERED",
            "caption_verified": True,
            "ocr_text": caption,
            "missing_tokens": [],
            "expected_word_count": len(caption.split()),
        }
        with mock.patch.object(caption_mod, "get_foreground_activity", return_value=COMPOSER_ACTIVITY), \
             mock.patch.object(caption_mod, "is_composer_edit_active", return_value=True), \
             mock.patch.object(caption_mod, "capture_screenshot", return_value=Path("/composer.png")), \
             mock.patch.object(caption_mod, "get_ocr_words", return_value=words), \
             mock.patch.object(caption_mod, "identify_photo_video_control", return_value=photo_control), \
             mock.patch.object(caption_mod, "identify_caption_field", return_value=field), \
             mock.patch.object(caption_mod, "capture_ui_hierarchy", side_effect=Exception("no device")), \
             mock.patch.object(caption_mod, "identify_caption_field_from_hierarchy", return_value=None), \
             mock.patch.object(caption_mod, "tap", side_effect=tap_error) as tap_mock, \
             mock.patch.object(caption_mod, "_input_caption_text", side_effect=input_error) as input_mock, \
             mock.patch.object(caption_mod, "verify_caption_entry", return_value=verify):
            result = caption_mod.enter_caption_in_composer(
                caption, post_entry=post_entry
            )
        return result, tap_mock, input_mock

    def test_enter_success(self):
        caption = "Hello world — checking out this AI tool!"
        result, tap_mock, input_mock = self._run_enter(caption)
        self.assertTrue(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_ENTERED")
        self.assertTrue(result["caption_verified"])
        self.assertEqual(result["caption"], caption)
        tap_mock.assert_called_once_with(210.0, 915.0, label="Write something")
        input_mock.assert_called_once_with(caption)

    def test_post_entry_hook_runs_before_verification_capture(self):
        calls = []
        self._run_enter("Hello world", post_entry=lambda: calls.append("hook"))
        self.assertEqual(calls, ["hook"])

    def test_enter_empty_caption(self):
        result, tap_mock, input_mock = self._run_enter("")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_EMPTY")
        tap_mock.assert_not_called()
        input_mock.assert_not_called()

    def test_enter_wrong_activity(self):
        with mock.patch.object(caption_mod, "get_foreground_activity", return_value=COMPOSER_ACTIVITY), \
             mock.patch.object(caption_mod, "is_composer_edit_active", return_value=False), \
             mock.patch.object(caption_mod, "capture_screenshot", return_value=Path("/composer.png")), \
             mock.patch.object(caption_mod, "tap") as tap_mock:
            result = caption_mod.enter_caption_in_composer("Hello world")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "WRONG_ACTIVITY")
        tap_mock.assert_not_called()

    def test_enter_caption_field_not_found(self):
        result, tap_mock, input_mock = self._run_enter("Hello world", field=None)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_FIELD_NOT_FOUND")
        tap_mock.assert_not_called()
        input_mock.assert_not_called()

    def test_enter_partial_entry_mismatch(self):
        verify = {
            "success": False,
            "error_code": "CAPTION_MISMATCH",
            "caption_verified": False,
            "ocr_text": "Hello",
            "missing_tokens": ["world"],
        }
        result, _, _ = self._run_enter("Hello world", verify=verify)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_MISMATCH")
        self.assertFalse(result["caption_verified"])

    def test_enter_empty_entry(self):
        verify = {
            "success": False,
            "error_code": "CAPTION_ENTRY_EMPTY",
            "caption_verified": False,
            "ocr_text": "",
            "expected_word_count": 2,
        }
        result, _, _ = self._run_enter("Hello world", verify=verify)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_ENTRY_EMPTY")

    def test_enter_android_command_failure(self):
        result, _, _ = self._run_enter(
            "Hello world", tap_error=Exception("tap boom")
        )
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "ANDROID_COMMAND_FAILED")
        self.assertIn("tap boom", result["evidence"]["error"])

    def test_enter_input_failure(self):
        result, _, _ = self._run_enter(
            "Hello world", input_error=Exception("input boom")
        )
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "ANDROID_COMMAND_FAILED")
        self.assertIn("input boom", result["evidence"]["error"])

    def test_enter_layout_change_still_finds_field(self):
        result, tap_mock, input_mock = self._run_enter(
            "Hello world", photo_control=None
        )
        self.assertTrue(result["success"])
        tap_mock.assert_called_once_with(210.0, 915.0, label="Write something")


class EnterCaptionForCandidateTests(unittest.TestCase):
    def test_enter_candidate_success(self):
        record = make_candidate()
        selected = {
            "success": True,
            "error_code": "CAPTION_SELECTED",
            "candidate_id": "cand_cap_1",
            "caption": "Selected caption",
            "caption_source": "facebook",
            "caption_characters": 15,
        }
        entered = {
            "success": True,
            "error_code": "CAPTION_ENTERED",
            "caption_verified": True,
            "caption": "Selected caption",
        }
        with mock.patch.object(
            caption_mod, "load_candidate_by_id", return_value=record
        ), mock.patch.object(
            caption_mod, "select_caption", return_value=selected
        ), mock.patch.object(
            caption_mod, "enter_caption_in_composer", return_value=entered
        ) as enter_mock:
            result = caption_mod.enter_caption_for_candidate("cand_cap_1")

        self.assertTrue(result["success"])
        self.assertEqual(result["error_code"], "CAPTION_ENTERED")
        self.assertEqual(result["candidate_id"], "cand_cap_1")
        enter_mock.assert_called_once_with("Selected caption")

    def test_enter_candidate_not_found(self):
        with mock.patch.object(caption_mod, "load_candidate_by_id", return_value=None):
            result = caption_mod.enter_caption_for_candidate("cand_missing")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CANDIDATE_NOT_FOUND")

    def test_enter_candidate_rejected(self):
        record = make_candidate(review_status="REJECTED")
        with mock.patch.object(
            caption_mod, "load_candidate_by_id", return_value=record
        ):
            result = caption_mod.enter_caption_for_candidate("cand_cap_1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "CANDIDATE_REJECTED")


class NoPublishingActionsTests(unittest.TestCase):
    def test_no_publishing_actions_exist(self):
        caption_mod.assert_no_publishing_actions()

    def test_scanner_still_rejects_a_literal_publication_tap_label(self):
        def forbidden_probe():
            """A shared helper whose label is checked as executable code."""
            tap(1, 2, label="Publish")

        forbidden_probe.__module__ = caption_mod.__name__
        setattr(caption_mod, "_temporary_forbidden_probe", forbidden_probe)
        try:
            with self.assertRaisesRegex(AssertionError, "publish"):
                caption_mod.assert_no_publishing_actions()
        finally:
            delattr(caption_mod, "_temporary_forbidden_probe")


if __name__ == "__main__":
    unittest.main()
