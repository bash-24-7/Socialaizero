"""Offline Phase 3 tests; all identities/content are synthetic and Gemini is mocked."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import candidate_store

from video.content_adapter import (
    VideoPackageError,
    build_video_package,
    candidate_to_raw_tweet,
    validate_video_package,
)

SIX_SECTION_CONTENT = """TREND ANGLE:
A verified hardware comparison reports improved test results.

AUDIENCE INTEREST:
Developers and hardware researchers.

HONEST HOOK:
A controlled comparison reports faster processing with lower energy use.

FACEBOOK CAPTION:
Researchers compared two chip designs across a standard task set.

The report describes the test conditions and measured results.

5 HASHTAGS:
#Hardware #AI #TechNews #Research #Computing

IMAGE PROMPT:
A technical chip comparison with no text or logos.
"""

# Shape derived from sanitized captured_posts.json entries; all values are synthetic.
SANITIZED_CANDIDATE = {
    "candidate_id": "cand_sanitized_001",
    "author": "Example Research",
    "author_name": "Example Research",
    "author_handle": "example_research",
    "post_url": "https://x.com/example_research/status/1000000000000000000",
    "timestamp_display": "Dec 1, 2026",
    "text": (
        "Researchers ran 1,000 standard tasks. The new chip completed "
        "94 percent of tests, compared with 71% for the earlier design."
    ),
    "capture_status": "COMPLETED",
    "capture_evidence": {"capture_status": "COMPLETED"},
    "content_generation_status": "COMPLETED",
    "verified": False,
}


def good_package():
    return {
        "hook": "NEW CHIP GAINS SPEED",
        "hero_prompt": "cinematic vertical processor close-up with no text",
        "narration": {
            "s1": "The new chip delivers faster processing while using significantly less energy today.",
            "s2": "Researchers tested the hardware across one thousand standard tasks and recorded the results publicly.",
            "s3": "It completed ninety four percent of tests, compared with seventy one percent for the earlier design.",
            "s4": "That gain could make *local experiments* faster for small teams working with limited computing budgets.",
            "s5": "Watch the full comparison and follow for the next verified hardware result.",
        },
        "stats": [{"label": "Test completion", "value": 94, "prefix": "", "suffix": "%", "decimals": 0}],
        "comparison": {
            "title": "Test completion",
            "bars": [
                {"label": "Earlier", "value": 71, "display": "71%", "highlight": False},
                {"label": "New", "value": 94, "display": "94%", "highlight": True},
            ],
        },
        "takeaway": "*Small teams* can run faster local experiments",
        "key_point": "Measured results favor the new design",
        "broll_query": "futuristic processor macro",
        "outro_line": "Follow for the next verified result",
        "ig_caption": "A measured chip comparison.\nThe results are worth watching.",
        "hashtags": ["#Hardware", "#AI", "#TechNews", "#Computing"],
        "yt_title": "New chip test results explained",
        "yt_description": (
            "What the measured chip comparison shows.\nWhy the result matters.\n"
            "Source: @example_research on X\n\n"
            "#Hardware #AI #TechNews #Computing\n#Shorts"
        ),
    }


class CandidateMappingTests(unittest.TestCase):
    def test_mapping_uses_captured_fields_and_strips_tco(self):
        candidate = copy.deepcopy(SANITIZED_CANDIDATE)
        candidate["text"] += " https://t.co/source"
        raw = candidate_to_raw_tweet(candidate)
        self.assertEqual(raw["handle"], "@example_research")
        self.assertEqual(raw["name"], "Example Research")
        self.assertNotIn("t.co", raw["text"])
        self.assertFalse(raw["verified"])
        self.assertIsNone(raw["avatar"])

    def test_verification_requires_an_explicit_boolean_capture(self):
        candidate = copy.deepcopy(SANITIZED_CANDIDATE)
        candidate["verified"] = "false"
        self.assertFalse(candidate_to_raw_tweet(candidate)["verified"])
        candidate["capture_evidence"]["verified"] = True
        self.assertTrue(candidate_to_raw_tweet(candidate)["verified"])

    def test_missing_handle_fails_instead_of_inventing_identity(self):
        candidate = copy.deepcopy(SANITIZED_CANDIDATE)
        candidate["author"] = "Example Research"
        candidate.pop("author_handle")
        candidate.pop("post_url")
        with self.assertRaises(VideoPackageError) as caught:
            candidate_to_raw_tweet(candidate)
        self.assertEqual(caught.exception.code, "VIDEO_SOURCE_INVALID")


class VideoValidationTests(unittest.TestCase):
    def setUp(self):
        self.candidate = copy.deepcopy(SANITIZED_CANDIDATE)
        self.package = good_package()

    def assert_violation(self, mutation, expected):
        package = copy.deepcopy(self.package)
        mutation(package)
        self.assertIn(expected, validate_video_package(package, self.candidate))

    def test_good_package(self):
        self.assertEqual(validate_video_package(self.package, self.candidate), [])

    def test_comma_percent_and_unit_normalization(self):
        self.candidate["text"] = self.candidate["text"].replace("94 percent", "94%")
        self.candidate["text"] += " The package includes 2 GB of memory."
        self.package["stats"].append({"label": "Memory", "value": 2, "suffix": "GB"})
        self.assertEqual(validate_video_package(self.package, self.candidate), [])

    def test_every_core_violation_type(self):
        cases = [
            (lambda p: p.update(hook="two words"), "hook_words"),
            (lambda p: p.update(hook="Hello new chip gains"), "hook_greeting"),
            (lambda p: p.update(narration=[]), "narration_type"),
            (lambda p: p["narration"].update(s1=""), "narration_empty:s1"),
            (lambda p: p.update(narration={sid: "short" for sid in ("s1", "s2", "s3", "s4", "s5")}), "narration_words"),
            (lambda p: p["narration"].update(s1="See https://example.com for all of these details today"), "narration_url:s1"),
            (lambda p: p["narration"].update(s2="Follow @example for the detailed research results right now"), "narration_mention:s2"),
            (lambda p: p.update(takeaway="Small teams can run experiments"), "takeaway_highlight"),
            (lambda p: p["hashtags"].pop(), "hashtag_count"),
            (lambda p: p["hashtags"].__setitem__(1, "#hardware"), "hashtag_duplicate"),
            (lambda p: p["hashtags"].__setitem__(0, "invalid"), "hashtag_format"),
            (lambda p: p.update(ig_caption="#AI"), "ig_caption_hashtags"),
            (lambda p: p.update(ig_caption="one\ntwo\nthree"), "ig_caption_lines"),
            (lambda p: p.update(ig_caption="x" * 220), "ig_caption_length"),
            (lambda p: p.update(yt_title="x" * 55), "yt_title_length"),
            (lambda p: p.update(yt_title="Chip results #AI"), "yt_title_hashtags"),
            (lambda p: p.update(yt_description=p["yt_description"].replace("@example_research", "@other")), "yt_source_credit"),
            (lambda p: p.update(yt_description="Source: @example_research on X\n\n#Hardware #AI #TechNews #Computing\n#Shorts"), "yt_description_lines"),
            (lambda p: p.update(yt_description=""), "yt_description"),
            (lambda p: p.update(yt_description=p["yt_description"].replace("#Hardware", "#Other")), "yt_description_hashtags"),
            (lambda p: p.update(yt_description=p["yt_description"].replace("\n#Shorts", "")), "yt_description_shorts"),
            (lambda p: p.update(stats="invalid"), "stats_type"),
            (lambda p: p.update(comparison="invalid"), "comparison_type"),
            (lambda p: p["stats"][0].update(value=95), "unsupported_number:stats:95"),
            (lambda p: p["comparison"]["bars"][0].update(value=95), "unsupported_number:comparison:95"),
            (lambda p: p["stats"][0].update(decimals=3), "stats_decimals"),
        ]
        for mutation, expected in cases:
            with self.subTest(expected=expected):
                self.assert_violation(mutation, expected)

    def test_no_numbers_requires_empty_stats_and_key_point(self):
        self.candidate["text"] = "Researchers published a careful hardware comparison without measurements."
        self.package["stats"] = []
        self.package["comparison"] = None
        self.assertEqual(validate_video_package(self.package, self.candidate), [])
        self.package["key_point"] = ""
        self.assertIn("key_point_required", validate_video_package(self.package, self.candidate))

    def test_non_object_package_fails_closed(self):
        self.assertEqual(validate_video_package([], self.candidate), ["package_type"])


class FakeGemini:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, prompt, **kwargs):
        self.calls.append((prompt, kwargs))
        if not self.responses:
            raise AssertionError("unexpected extra Gemini call")
        return self.responses.pop(0)


class BuildVideoPackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.content_path = Path(self.temp.name) / "content.txt"
        self.content_path.write_text(SIX_SECTION_CONTENT, encoding="utf-8")
        self.candidate = copy.deepcopy(SANITIZED_CANDIDATE)
        self.candidate["generated_content_path"] = str(self.content_path)

    def test_good_package_uses_existing_prompt_and_needs_no_repair(self):
        gemini = FakeGemini(["```json\n" + json.dumps(good_package()) + "\n```"])
        result = build_video_package(self.candidate, gemini_fn=gemini)
        self.assertEqual(result["hook"], "NEW CHIP GAINS SPEED")
        self.assertEqual(len(gemini.calls), 1)
        kwargs = gemini.calls[0][1]
        self.assertTrue(kwargs["system_file"].endswith("ai/video_script_prompt.txt"))
        self.assertEqual(kwargs["max_tokens"], 2400)

    def test_repair_success(self):
        gemini = FakeGemini(["not json", json.dumps(good_package())])
        result = build_video_package(self.candidate, gemini_fn=gemini)
        self.assertEqual(result["yt_title"], "New chip test results explained")
        self.assertEqual(len(gemini.calls), 2)
        repair = json.loads(gemini.calls[1][0])
        self.assertEqual(repair["violations_to_fix"], ["invalid_json"])

    def test_repair_failure_after_two_repairs_is_typed(self):
        invalid = good_package()
        invalid["stats"][0]["value"] = 95
        gemini = FakeGemini([json.dumps(invalid) for _ in range(3)])
        with self.assertRaises(VideoPackageError) as caught:
            build_video_package(self.candidate, gemini_fn=gemini)
        self.assertEqual(caught.exception.code, "VIDEO_SCRIPT_INVALID")
        self.assertIn("unsupported_number:stats:95", caught.exception.violations)
        self.assertEqual(len(gemini.calls), 3)

    def test_invalid_six_sections_stop_before_gemini(self):
        self.content_path.write_text("not the canonical package", encoding="utf-8")
        gemini = FakeGemini([json.dumps(good_package())])
        with self.assertRaises(VideoPackageError) as caught:
            build_video_package(self.candidate, gemini_fn=gemini)
        self.assertEqual(caught.exception.code, "VIDEO_CONTENT_INVALID")
        self.assertEqual(gemini.calls, [])

    def test_candidate_with_no_numbers_generates_empty_stats(self):
        self.candidate["text"] = "Researchers published a careful hardware comparison without measurements."
        package = good_package()
        package["stats"] = []
        package["comparison"] = None
        gemini = FakeGemini([json.dumps(package)])
        result = build_video_package(self.candidate, gemini_fn=gemini)
        self.assertEqual(result["stats"], [])
        self.assertTrue(result["key_point"])

    def test_missing_legacy_digests_are_backfilled_only_in_memory(self):
        report = Path(self.temp.name) / "research.json"
        report_bytes = b'{"status": "completed"}'
        report.write_bytes(report_bytes)
        self.candidate["research_report"] = str(report)
        original = copy.deepcopy(self.candidate)
        with mock.patch("video.content_adapter.build_context", return_value="{}") as context:
            result = build_video_package(self.candidate, gemini_fn=FakeGemini([json.dumps(good_package())]))
        self.assertEqual(result["hook"], "NEW CHIP GAINS SPEED")
        passed = context.call_args.args[0]
        self.assertEqual(
            passed["candidate_claim_sha256"],
            candidate_store.candidate_claim_sha256(original),
        )
        import hashlib
        self.assertEqual(
            passed["research_report_sha256"],
            hashlib.sha256(report_bytes).hexdigest(),
        )
        self.assertNotIn("candidate_claim_sha256", self.candidate)
        self.assertNotIn("research_report_sha256", self.candidate)

    def test_prompt_contains_deterministic_contract(self):
        prompt = (Path(__file__).parents[1] / "ai" / "video_script_prompt.txt").read_text(encoding="utf-8")
        self.assertIn("55 to 100 words", prompt)
        self.assertIn("Do not call OpenCode", prompt)
        self.assertIn("Source: @<captured_handle> on X", prompt)
        self.assertIn("exactly four unique valid hashtags", prompt)


if __name__ == "__main__":
    unittest.main()
