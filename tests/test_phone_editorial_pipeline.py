"""Offline phone editorial/social/initial-brief separation tests."""
import json
import unittest

from video.phone_pipeline import PhoneEditorialPipeline, PhoneEditorialError
from video.remote.protocol import verify_job_envelope


def responses():
    return [{
        "story_summary": "Supported summary", "editorial_angle": "Measured explanation",
        "why_it_matters": "Explains practical impact", "target_audience": "Technology viewers",
        "storytelling_style": "Evidence-led documentary", "opening_hook": "What changed",
        "main_takeaway": "The measured result has limited conditions",
        "recommended_duration_seconds": 35,
    }, {
        "original_headline": "A measured technology result", "short_title": "Measured result",
        "opening_hook": "What changed", "instagram_caption": "A source-supported explanation.",
        "facebook_caption": "What the evidence shows and where its limits remain.",
        "youtube_title": "Measured technology result",
        "youtube_description": "A measured result. Source: @example on X",
        "hashtags": ["#Technology", "#AI", "#Research", "#Computing", "#RandomlyWired"],
        "pinned_comment": "What would you test next?", "call_to_action": "Follow for verified explainers",
    }, {
        "video_concept": "Show the result and then explain the test conditions",
        "visual_style": "Relevant footage and original technical diagrams",
        "narrative_structure": "Result, method, limitations, takeaway",
        "expected_duration_seconds": 35, "scene_outline": ["Lead result", "Explain method", "Qualified takeaway"],
        "narration_concept": "Clear measured narration", "visual_direction": "Subject-specific visuals only",
        "footage_requirements": ["Official product demonstration"],
        "technical_details": ["Preserve stated test conditions"], "brand_ending": "Randomly Wired",
    }]


class PhoneEditorialTests(unittest.TestCase):
    def test_three_stages_create_signed_initial_job(self):
        calls = []

        def fake(prompt, **kwargs):
            calls.append(json.loads(prompt))
            return json.dumps(responses()[len(calls) - 1])

        package, envelope = PhoneEditorialPipeline(call_kimi=fake).build(
            "cand_test", {"text": "post"}, {"verification_status": "VERIFIED"},
            job_signing_key="signing-secret",
        )
        self.assertEqual(package["schema_version"], 1)
        self.assertNotIn("production", package)
        self.assertEqual([call["stage"] for call in calls], [
            "editorial_analysis", "social_content", "initial_video_brief",
        ])
        body = verify_job_envelope(envelope, "signing-secret")
        self.assertEqual(body["initial_brief"]["expected_duration_seconds"], 35)

    def test_invalid_stage_is_repaired_then_fails_closed(self):
        invalid = dict(responses()[0], recommended_duration_seconds=90)
        calls = []
        pipeline = PhoneEditorialPipeline(call_kimi=lambda *args, **kwargs: calls.append(1) or json.dumps(invalid))
        with self.assertRaises(PhoneEditorialError):
            pipeline.build("cand_test", {}, {})
        self.assertEqual(len(calls), 3)


if __name__ == "__main__":
    unittest.main()
