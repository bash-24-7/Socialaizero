"""TDD tests for distributed follow/react/share/comment engagement.

Deterministic and device-free: these tests exercise strategy planning, prompt
wiring and caption validation. They never publish and never touch MBS state.
"""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import content_strategy as cs
import candidate_store
from ai import content_generator, content_writer
from ai.content_writer import validate_generated_content
from publishing import caption_quality as cq

STORY_TYPES = (
    "AI_BREAKTHROUGH",
    "OTHER_TECHNOLOGY_NEWS",
    "SOFTWARE_OR_PLATFORM_UPDATE",
    "RESEARCH_OR_SCIENTIFIC_DISCOVERY",
    "MYSTERY_OR_UNEXPLAINED",
    "PRODUCT_LAUNCH_OR_FEATURE",
)

FACTS = [
    "Claude Opus 5.5 scored 26% on the first 50 Maze-Hard test mazes in text",
    "Maze-Hard uses 30x30 mazes whose shortest paths exceed 110 steps",
    "Claude set 19,936 weights in about 39 minutes with zero gradient training",
    "The hand-written model solved 100% of test mazes",
    "There is no independent reproduction yet",
]

HASHTAGS = [
    "#MachineLearning",
    "#ArtificialIntelligence",
    "#SoftwareEngineering",
    "#TechResearch",
    "#AIExperiment",
]

P1 = (
    "A recent MBZUAI experiment compared two ways to use Claude Opus 5.5 on "
    "hard 30x30 mazes: step-by-step text answers, or hand-writing the weights "
    "of a small transformer designed for the task."
)
P2 = (
    "Asked directly in text, Claude solved 26% of the first 50 test mazes. If "
    "you want more breakdowns of experiments like this, you can follow "
    "Randomly Wired."
)
P3 = (
    "Looped Weight-Space Programming let Claude set 19,936 weights without "
    "gradient training. If that trade-off surprised you, a reaction is a "
    "simple way to show it."
)
P4 = (
    "According to the project documentation, the hand-written model solved "
    "100% of test mazes. If you know someone evaluating model-written weights, "
    "this result may be useful to share with them."
)
P5 = (
    "The authors report this finding and independent replication has not been "
    "established, so treat it as a reported result rather than a settled method."
)
P6 = (
    "Where would you draw the line between writing code and writing weights? "
    "Share your view in the comments."
)

DISTRIBUTED_CAPTION = "\n\n".join((P1, P2, P3, P4, P5, P6))


def _strategy(story_type="AI_BREAKTHROUGH"):
    evidence = {
        "title": "Claude Opus 5.5 maze experiment",
        "text": "MBZUAI researchers tested Claude Opus 5.5 on Maze-Hard and "
                "hand-wrote a small transformer's weights.",
        "facts": list(FACTS),
        "verified": True,
    }
    strategy = cs.classify_story(evidence)
    strategy["primary_type"] = story_type
    return strategy


def _sections(caption=DISTRIBUTED_CAPTION):
    return (
        "TREND ANGLE:\nVerified maze experiment.\n\n"
        "AUDIENCE INTEREST:\nAI practitioners.\n\n"
        "HONEST HOOK:\nA reported result, not a replicated one.\n\n"
        f"FACEBOOK CAPTION:\n{caption}\n\n"
        "5 HASHTAGS:\n" + " ".join(HASHTAGS) + "\n\n"
        "IMAGE PROMPT:\nA maze and a small transformer, conceptual."
    )


class EngagementPlanTests(unittest.TestCase):
    def test_all_four_actions_distributed_for_six_paragraphs(self):
        for story_type in STORY_TYPES:
            with self.subTest(story_type=story_type):
                plan = cs.engagement_plan(_strategy(story_type), paragraph_count=6)
                actions = [item["action"] for item in plan]
                self.assertEqual(set(actions), {"FOLLOW", "REACT", "SHARE", "COMMENT"})
                paragraphs = [item["paragraph"] for item in plan]
                self.assertEqual(len(paragraphs), len(set(paragraphs)))
                self.assertNotIn(1, paragraphs)
                self.assertLess(max(paragraphs), 7)

    def test_follow_appears_in_a_middle_paragraph(self):
        plan = cs.engagement_plan(_strategy("AI_BREAKTHROUGH"), paragraph_count=6)
        follow = next(item for item in plan if item["action"] == "FOLLOW")
        self.assertEqual(follow["paragraph"], 2)
        self.assertTrue(follow["invitation"])

    def test_react_appears_in_a_middle_paragraph(self):
        plan = cs.engagement_plan(
            _strategy("SOFTWARE_OR_PLATFORM_UPDATE"), paragraph_count=6
        )
        react = next(item for item in plan if item["action"] == "REACT")
        self.assertEqual(react["paragraph"], 3)

    def test_share_appears_in_a_middle_paragraph(self):
        plan = cs.engagement_plan(
            _strategy("RESEARCH_OR_SCIENTIFIC_DISCOVERY"), paragraph_count=6
        )
        share = next(item for item in plan if item["action"] == "SHARE")
        self.assertEqual(share["paragraph"], 4)

    def test_comment_remains_in_final_paragraph(self):
        plan = cs.engagement_plan(_strategy("MYSTERY_OR_UNEXPLAINED"), paragraph_count=6)
        comment = next(item for item in plan if item["action"] == "COMMENT")
        self.assertEqual(comment["paragraph"], 6)
        self.assertTrue(comment["invitation"])

    def test_plan_adapts_to_shorter_captions(self):
        short = cs.engagement_plan(_strategy(), paragraph_count=3)
        self.assertTrue(short)
        self.assertLessEqual(len(short), 2)
        self.assertIn("COMMENT", [item["action"] for item in short])
        for item in short:
            self.assertLessEqual(item["paragraph"], 3)

    def test_needs_review_has_no_engagement_plan(self):
        self.assertEqual(cs.engagement_plan(_strategy("NEEDS_REVIEW")), [])

    def test_invitations_are_story_specific_and_varied(self):
        ai_plan = cs.engagement_plan(_strategy("AI_BREAKTHROUGH"), paragraph_count=6)
        mystery_plan = cs.engagement_plan(
            _strategy("MYSTERY_OR_UNEXPLAINED"), paragraph_count=6
        )
        ai_follow = next(i["invitation"] for i in ai_plan if i["action"] == "FOLLOW")
        mystery_follow = next(
            i["invitation"] for i in mystery_plan if i["action"] == "FOLLOW"
        )
        self.assertNotEqual(ai_follow, mystery_follow)
        variants = {
            cs.invitation_for("FOLLOW", _strategy(), salt=str(n))
            for n in range(6)
        }
        self.assertGreater(len(variants), 1)

    def test_no_duplicated_invitation_within_one_plan(self):
        plan = cs.engagement_plan(_strategy(), paragraph_count=6)
        invitations = [item["invitation"] for item in plan]
        self.assertEqual(len(invitations), len(set(invitations)))

    def test_hook_paragraph_is_never_assigned_a_cta(self):
        for count in range(2, 9):
            with self.subTest(paragraph_count=count):
                plan = cs.engagement_plan(_strategy(), paragraph_count=count)
                self.assertNotIn(1, [item["paragraph"] for item in plan])


class EngagementGuidanceWiringTests(unittest.TestCase):
    def test_guidance_names_all_actions_and_positions(self):
        guidance = cs.engagement_guidance(_strategy(), paragraph_count=6)
        for action in ("FOLLOW", "REACT", "SHARE", "COMMENT"):
            self.assertIn(action, guidance)
        self.assertIn("Paragraph 2", guidance)
        self.assertIn("final paragraph", guidance.lower())

    def test_context_includes_engagement_plan(self):
        with tempfile.TemporaryDirectory() as temp:
            post = {
                "candidate_id": "cand_engagement",
                "author": "@alice",
                "text": "A new AI model result",
            }
            claim_digest = candidate_store.bind_candidate_claim(
                post,
                require_complete=True,
            )
            report = Path(temp) / "research.json"
            report_bytes = json.dumps({
                "candidate_id": "cand_engagement",
                "candidate_claim_sha256": claim_digest,
                "status": "completed",
                "report": {"verified_facts": FACTS},
                "sources": [{
                    "title": "Maze-Hard source",
                    "url": "https://example.com/maze-hard",
                    "page_text": " ".join(FACTS),
                }],
            }).encode("utf-8")
            report.write_bytes(report_bytes)
            report_digest = hashlib.sha256(report_bytes).hexdigest()
            post.update({
                "candidate_claim_sha256": claim_digest,
                "research_report": str(report),
                "research_report_sha256": report_digest,
                "evidence_verification": {
                    "verdict": "VERIFIED_FOR_CONTENT",
                    "candidate_claim_sha256": claim_digest,
                    "research_report_sha256": report_digest,
                    "source_assessments": [
                        {"source_number": 1, "classification": "DIRECT_CONFIRMATION"},
                    ],
                },
            })
            context = json.loads(content_generator.build_context(post))
        self.assertIn("engagement_plan", context)
        self.assertTrue(context["engagement_plan"])
        self.assertIn("engagement_guidance", context)
        self.assertTrue(any("engagement" in rule.lower() for rule in context["editorial_rules"]))

    def test_generate_content_prompt_carries_engagement_rules(self):
        with mock.patch.object(content_writer, "ask_gemini", return_value="ok") as ask:
            content_writer.generate_content("topic", "CONTEXT WITH PLAN")
        prompt = ask.call_args.args[0]
        self.assertIn("FOLLOW", prompt)
        self.assertIn("REACT", prompt)
        self.assertIn("SHARE", prompt)
        self.assertIn("COMMENT", prompt)
        self.assertIn("different paragraphs", prompt)

    def test_system_prompt_requires_distributed_engagement(self):
        text = content_writer.SYSTEM_PROMPT.read_text(encoding="utf-8")
        lowered = text.lower()
        self.assertIn("follow", lowered)
        self.assertIn("reaction", lowered)
        self.assertIn("share", lowered)
        self.assertIn("final paragraph", lowered)
        self.assertNotIn("supporting details, then a meaningful closing question", lowered)


class EngagementCaptionValidationTests(unittest.TestCase):
    def test_all_four_actions_detected_with_positions(self):
        result = cq.validate_engagement_distribution(
            cq.build_final_caption(DISTRIBUTED_CAPTION, HASHTAGS),
            _strategy(),
        )
        self.assertTrue(result["all_actions_present"], result["reasons"])
        self.assertEqual(result["paragraph_count"], 6)
        self.assertEqual(
            {item["action"] for item in result["placements"]},
            {"FOLLOW", "REACT", "SHARE", "COMMENT"},
        )
        self.assertNotEqual(
            {item["paragraph"] for item in result["placements"]}, {6}
        )

    def test_comment_only_caption_reports_missing_actions(self):
        caption = "\n\n".join((P1, P5, P6))
        result = cq.validate_engagement_distribution(caption, _strategy())
        self.assertFalse(result["all_actions_present"])
        self.assertIn("FOLLOW", result["missing_actions"])
        self.assertIn("REACT", result["missing_actions"])

    def test_grouped_ctas_are_flagged(self):
        grouped = "\n\n".join((
            P1,
            "Follow Randomly Wired, react if useful, share this with a colleague, "
            "and comment with your view below.",
            P5,
            P6,
        ))
        result = cq.validate_engagement_distribution(grouped, _strategy())
        self.assertFalse(result["ok"])
        self.assertIn("grouped_ctas", result["reasons"])

    def test_duplicated_cta_sentence_is_flagged(self):
        caption = "\n\n".join((P1, P2, P2, P4, P5, P6))
        result = cq.validate_engagement_distribution(caption, _strategy())
        self.assertFalse(result["ok"])
        self.assertIn("duplicated_cta_sentence", result["reasons"])

    def test_generic_cta_fillers_are_flagged(self):
        caption = "\n\n".join((P1, P2, "Like, share and follow for more!", P4, P5, P6))
        result = cq.validate_engagement_distribution(caption, _strategy())
        self.assertFalse(result["ok"])
        self.assertIn("generic_cta", result["reasons"])

    def test_no_forced_ctas_for_very_short_captions(self):
        result = cq.validate_engagement_distribution(
            "\n\n".join((P1, P6)), _strategy()
        )
        self.assertNotIn("missing_actions", result["reasons"])

    def test_existing_quality_gate_passes_distributed_caption(self):
        caption = cq.build_final_caption(DISTRIBUTED_CAPTION, HASHTAGS)
        result = cq.validate_final_caption(caption, _strategy(), FACTS)
        self.assertTrue(result["ok"], result["reasons"])
        self.assertEqual(result["checks"]["engagement_distribution"], "PASS")

    def test_five_hashtags_still_appended_once(self):
        caption = cq.build_final_caption(DISTRIBUTED_CAPTION, HASHTAGS)
        self.assertEqual(cq.parse_hashtags(caption), HASHTAGS)
        self.assertFalse(cq.has_duplicate_hashtag_block(caption))
        self.assertTrue(caption.endswith(" ".join(HASHTAGS)))

    def test_six_section_contract_still_valid(self):
        validation = validate_generated_content(_sections())
        self.assertTrue(validation["ok"], validation["reasons"])
        self.assertEqual(validation["section_count"], 6)

    def test_well_distributed_caption_passes_legacy_validate_caption(self):
        ok, reasons = cs.validate_caption(DISTRIBUTED_CAPTION, _strategy())
        self.assertTrue(ok, reasons)


if __name__ == "__main__":
    unittest.main()
