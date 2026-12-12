"""Offline tests for staged Kimi production; all responses are synthetic."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_video_content_adapter import SANITIZED_CANDIDATE, SIX_SECTION_CONTENT, good_package
from video.content_adapter import VideoPackageError, build_video_package, validate_video_package
from video.production_adapter import build_video_package as build_staged


def production_package():
    package = good_package()
    package.update({
        "schema_version": 2,
        "candidate_id": SANITIZED_CANDIDATE["candidate_id"],
        "model": "kimi-k3.1-pro",
        "story_brief": {
            "summary": "A measured hardware comparison was published.",
            "why_it_matters": "The result may improve local experiment speed.",
            "what_is_new": "A new chip design was compared directly.",
            "audience_value": "Viewers learn what the measurements show.",
            "editorial_angle": "Explain the evidence without overstating it.",
            "factual_limitations": "Results apply only to the reported test conditions.",
            "video_concept": "Lead with the comparison, then explain the practical impact.",
        },
        "title_options": [package["yt_title"], "Measured chip gains", "Chip comparison explained", "What changed in hardware", "Inside the measured results"],
        "hook_options": [package["hook"], "MEASURED CHIP RESULTS", "NEW CHIP EVIDENCE"],
        "recommended_title": package["yt_title"],
        "recommended_hook": package["hook"],
        "selection_reason": "It accurately leads with the measured result.",
        "alternative_opening_lines": ["The numbers tell the story.", "A closer look at the chip comparison."],
        "pinned_comment": "Which result matters most to you?",
        "hashtags": ["#Hardware", "#AI", "#TechNews", "#Computing", "#RandomlyWired"],
        "production": {"duration_seconds": 35, "width": 1080, "height": 1920, "fps": 30, "format": "mp4", "scenes": []},
    })
    package["yt_description"] = (
        "What the measured chip comparison shows.\nWhy the result matters.\n"
        "Source: @example_research on X\n\n"
        "#Hardware #AI #TechNews #Computing #RandomlyWired\n#Shorts"
    )
    package["narration"] = {
        "s1": "The new chip brings faster processing to everyday development teams with carefully measured results today.",
        "s2": "Researchers compared the hardware across one thousand standard tasks and documented all of their methods publicly.",
        "s3": "It completed ninety four percent of tests compared with seventy one percent for the earlier design.",
        "s4": "That gain makes local experiments faster for small teams working with limited computing budgets on real projects.",
        "s5": "Follow for the next verified hardware result and learn what these changes could mean for your own projects.",
    }
    bounds = [(0, 3), (3, 9), (9, 19), (19, 28), (28, 35)]
    scenes = []
    for index, (start, end) in enumerate(bounds, 1):
        sid = f"s{index}"
        scenes.append({
            "scene_id": sid, "start_seconds": start, "end_seconds": end,
            "start_frame": start * 30, "end_frame": end * 30,
            "narration": package["narration"][sid],
            "on_screen_text": f"Scene {index} evidence",
            "visual_prompt": f"Original technical illustration for scene {index}",
            "animation": "Purposeful restrained reveal",
            "transition": "Clean cut with a short light sweep",
        })
    package["production"]["scenes"] = scenes
    return package


def brief(package):
    return {key: package[key] for key in (
        "story_brief", "title_options", "hook_options", "recommended_title",
        "recommended_hook", "selection_reason",
    )}


def storyboard(package):
    keys = (
        "hook", "hero_prompt", "narration", "stats", "comparison", "takeaway",
        "key_point", "broll_query", "outro_line", "production",
    )
    return {key: package[key] for key in keys}


def metadata(package):
    return {key: package[key] for key in (
        "ig_caption", "hashtags", "yt_title", "yt_description",
        "alternative_opening_lines", "pinned_comment",
    )}


def responses(package):
    return [json.dumps(brief(package)), json.dumps(storyboard(package)), json.dumps(metadata(package))]


class FakeKimi:
    def __init__(self, items):
        self.items = list(items)
        self.calls = []

    def __call__(self, prompt, **kwargs):
        self.calls.append((prompt, kwargs))
        if not self.items:
            raise AssertionError("unexpected extra Kimi call")
        return self.items.pop(0)


class KimiProductionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.candidate = copy.deepcopy(SANITIZED_CANDIDATE)
        self.candidate["generated_content_path"] = str(Path(self.temp.name) / "content.txt")
        Path(self.candidate["generated_content_path"]).write_text(SIX_SECTION_CONTENT, encoding="utf-8")
        self.package = production_package()

    def test_three_stage_package(self):
        kimi = FakeKimi(responses(self.package))
        result = build_staged(self.candidate, kimi_fn=kimi)
        self.assertEqual(result["schema_version"], 2)
        self.assertEqual(result["model"], "kimi-k3.1-pro")
        self.assertEqual(len(kimi.calls), 3)
        self.assertEqual(validate_video_package(result, self.candidate), [])

    def test_brief_json_repair_is_independent(self):
        kimi = FakeKimi(["not json"] + responses(self.package))
        result = build_staged(self.candidate, kimi_fn=kimi)
        self.assertEqual(result["hook"], self.package["hook"])
        self.assertEqual(len(kimi.calls), 4)

    def test_storyboard_numeric_failure_after_two_repairs(self):
        invalid = copy.deepcopy(self.package)
        invalid["stats"][0]["value"] = 95
        items = [json.dumps(brief(self.package))] + [json.dumps(storyboard(invalid))] * 3
        kimi = FakeKimi(items)
        with self.assertRaises(VideoPackageError) as caught:
            build_staged(self.candidate, kimi_fn=kimi)
        self.assertEqual(caught.exception.code, "VIDEO_STORYBOARD_INVALID")
        self.assertEqual(len(kimi.calls), 4)

    def test_metadata_failure_is_typed(self):
        invalid = copy.deepcopy(self.package)
        invalid["yt_description"] = invalid["yt_description"].replace("@example_research", "@other")
        items = responses(self.package)[:2] + [json.dumps(metadata(invalid))] * 3
        with self.assertRaises(VideoPackageError) as caught:
            build_staged(self.candidate, kimi_fn=FakeKimi(items))
        self.assertEqual(caught.exception.code, "VIDEO_SCRIPT_INVALID")

    def test_scene_gap_and_duration_are_rejected(self):
        invalid = copy.deepcopy(self.package)
        invalid["production"]["scenes"][1]["start_seconds"] = 4
        invalid["production"]["scenes"][1]["start_frame"] = 120
        self.assertIn("production_scene_order:s2", validate_video_package(invalid, self.candidate))
        invalid = copy.deepcopy(self.package)
        invalid["production"]["duration_seconds"] = 60
        self.assertIn("production_duration", validate_video_package(invalid, self.candidate))

    def test_v2_hashtags_require_five_to_eight(self):
        invalid = copy.deepcopy(self.package)
        invalid["hashtags"] = invalid["hashtags"][:4]
        self.assertIn("hashtag_count", validate_video_package(invalid, self.candidate))

    def test_default_wrapper_uses_kimi_stages(self):
        with mock.patch("video.production_adapter.ask_kimi", side_effect=FakeKimi(responses(self.package))) as kimi, \
                mock.patch("video.content_adapter.ask_gemini", side_effect=AssertionError("legacy model called")):
            result = build_video_package(self.candidate)
        self.assertEqual(result["schema_version"], 2)
        self.assertEqual(kimi.call_count, 3)


if __name__ == "__main__":
    unittest.main()
