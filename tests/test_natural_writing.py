"""TDD tests for natural, human-like caption writing.

Device-free: these tests inspect strategy text, generation prompts and caption
validation only. They never publish and never touch MBS state.
"""

import hashlib
import unittest
from unittest import mock

import content_strategy as cs
import candidate_store
from ai import content_writer
from publishing import caption_quality as cq

FACTS = [
    "Researchers tested a small language model on 30 by 30 mazes",
    "The model planned a route before each move",
    "The authors published the failed runs alongside the clean ones",
    "There is no independent reproduction yet",
]

HASHTAGS = [
    "#MachineLearning",
    "#ArtificialIntelligence",
    "#SoftwareEngineering",
    "#TechResearch",
    "#AIExperiment",
]

NATURAL_CAPTION = "\n\n".join((
    "Researchers tested a small language model on 30 by 30 mazes and found a result worth reading slowly.",
    "The setup is simple to describe. The model had to plan a route before it moved, and the team recorded where the plan broke down. If you want more experiments like this, follow Randomly Wired.",
    "That detail matters because it separates planning from guessing. If that distinction surprised you, a reaction is a fair response.",
    "The authors also shared the failed runs, not just the clean ones. If you know someone comparing evaluation methods, send this to a teammate.",
    "There is no independent reproduction yet, so the result should be treated as a reported finding. The method is still clear enough to learn from.",
    "Which part of the setup would you change first if you were designing the next test?",
))

AI_LIKE_CAPTION = "\n\n".join((
    "In a world where technology is evolving rapidly, this development is a game changer.",
    "The team tested a model — quietly — and reported results — all in one week; the paper is short; the claims are big.",
    "Here's why it matters. This is a game changer. In conclusion, the future is here.",
    "It is worth noting that the authors were careful; they also published data; they explained limits.",
    "This is not just a demo, but also a foundation for everything that comes next.",
    "Only time will tell.",
))


def _strategy(primary="AI_BREAKTHROUGH"):
    strategy = cs.classify_story({
        "title": "Maze experiment",
        "text": "Researchers tested a small language model on hard mazes.",
        "facts": list(FACTS),
        "verified": True,
    })
    strategy["primary_type"] = primary
    strategy["key_facts"] = list(FACTS)
    return strategy


class NaturalnessValidationTests(unittest.TestCase):
    def test_natural_conversational_caption_has_no_warnings(self):
        result = cq.validate_naturalness(NATURAL_CAPTION, _strategy())
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["blocking_reasons"], [])
        self.assertEqual(result["warnings"], [])

    def test_excessive_em_dashes_are_blocking(self):
        result = cq.validate_naturalness(AI_LIKE_CAPTION, _strategy())
        self.assertIn("excessive_em_dashes", result["blocking_reasons"])
        self.assertGreaterEqual(result["metrics"]["em_dashes"], 3)

    def test_excessive_semicolons_are_blocking(self):
        result = cq.validate_naturalness(AI_LIKE_CAPTION, _strategy())
        self.assertIn("excessive_semicolons", result["blocking_reasons"])
        self.assertGreaterEqual(result["metrics"]["semicolons"], 3)

    def test_generic_ai_phrases_are_reported(self):
        result = cq.validate_naturalness(AI_LIKE_CAPTION, _strategy())
        self.assertTrue(
            "generic_ai_phrases" in result["blocking_reasons"]
            or "generic_ai_phrases" in result["warnings"]
        )

    def test_generic_conclusion_is_reported(self):
        result = cq.validate_naturalness(AI_LIKE_CAPTION, _strategy())
        self.assertTrue(
            "generic_conclusion" in result["blocking_reasons"]
            or "generic_conclusion" in result["warnings"]
        )

    def test_unnatural_transition_is_reported(self):
        result = cq.validate_naturalness(AI_LIKE_CAPTION, _strategy())
        self.assertTrue(
            "unnatural_transition" in result["blocking_reasons"]
            or "unnatural_transition" in result["warnings"]
        )

    def test_repeated_sentence_openings_are_reported(self):
        caption = "\n\n".join((
            "The model was tested on mazes. The model was tested on puzzles. The model was tested on grids.",
            "The result was mixed, but the method was clear.",
        ))
        result = cq.validate_naturalness(caption, _strategy())
        self.assertTrue(
            "repeated_sentence_openers" in result["blocking_reasons"]
            or "repeated_sentence_openers" in result["warnings"]
        )

    def test_duplicate_cta_sentence_is_blocking(self):
        invitation = "If this surprised you, let me know with a reaction."
        caption = "\n\n".join((
            "Researchers tested a small model on hard mazes and shared the full method.",
            invitation,
            "The failed runs are in the appendix, which makes the comparison fairer.",
            invitation,
            "Which part of the method would you check first?",
        ))
        result = cq.validate_naturalness(caption, _strategy())
        self.assertIn("duplicate_cta_sentence", result["blocking_reasons"])

    def test_formulaic_paragraph_rhythm_is_reported(self):
        caption = "\n\n".join(
            f"The team checked stage {n}. The team wrote down what happened."
            for n in range(1, 6)
        )
        result = cq.validate_naturalness(caption, _strategy())
        self.assertTrue(
            "formulaic_paragraph_structure" in result["blocking_reasons"]
            or "formulaic_paragraph_structure" in result["warnings"]
        )

    def test_one_ordinary_semicolon_is_not_blocking(self):
        caption = "The team tested a model; the result was mixed. What would you check next?"
        result = cq.validate_naturalness(caption, _strategy())
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["metrics"]["semicolons"], 1)
        self.assertNotIn("excessive_semicolons", result["blocking_reasons"])

    def test_one_ordinary_em_dash_is_not_blocking(self):
        caption = "The result was mixed — interesting, but not settled. What would you check next?"
        result = cq.validate_naturalness(caption, _strategy())
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["metrics"]["em_dashes"], 1)
        self.assertNotIn("excessive_em_dashes", result["blocking_reasons"])

    def test_quoted_and_code_punctuation_is_ignored(self):
        caption = (
            'She called the method "a useful — if narrow — step; the data is clean." '
            "The parser uses `a;b` for spans. What would you test next?"
        )
        result = cq.validate_naturalness(caption, _strategy())
        self.assertEqual(result["metrics"]["em_dashes"], 0)
        self.assertEqual(result["metrics"]["semicolons"], 0)
        self.assertTrue(result["ok"], result)

    def test_short_caption_is_not_penalised_for_varied_structure(self):
        caption = "A small test cleared two mazes. That is a result, not a revolution. What would you rerun?"
        result = cq.validate_naturalness(caption, _strategy())
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["warnings"], [])

    def test_targeted_corrections_are_provided(self):
        result = cq.validate_naturalness(AI_LIKE_CAPTION, _strategy())
        self.assertTrue(result["corrections"])
        self.assertTrue(
            any("comma" in item.lower() or "period" in item.lower()
                for item in result["corrections"])
        )


class NaturalnessContractTests(unittest.TestCase):
    def test_final_caption_validation_exposes_naturalness(self):
        caption = cq.build_final_caption(NATURAL_CAPTION, HASHTAGS)
        result = cq.validate_final_caption(caption, _strategy(), FACTS)
        self.assertIn("naturalness", result["checks"])
        self.assertIn("naturalness", result)
        self.assertTrue(result["ok"], result["reasons"])

    def test_system_prompt_teaches_natural_writing(self):
        text = content_writer.SYSTEM_PROMPT.read_text(encoding="utf-8").lower()
        self.assertIn("natural conversational english", text)
        self.assertIn("vary sentence length", text)
        self.assertIn("prefer commas", text)
        self.assertIn("avoid em dashes", text)
        self.assertIn("source quotations", text)
        self.assertIn("technical identifiers", text)
        self.assertIn("natural ending", text)

    def test_generation_prompt_teaches_natural_writing(self):
        with mock.patch.object(content_writer, "ask_gemini", return_value="ok") as ask:
            content_writer.generate_content("topic", "CONTEXT")
        prompt = ask.call_args.args[0].lower()
        self.assertIn("natural conversational english", prompt)
        self.assertIn("specific observation", prompt)
        self.assertIn("vary sentence length", prompt)
        self.assertIn("generic ai phrases", prompt)
        self.assertIn("source quotations", prompt)

    def test_generator_context_adds_natural_writing_rules(self):
        from ai import content_generator

        with tempfile_context() as path:
            post = {
                "candidate_id": "cand_natural",
                "author": "@alice",
                "text": "A fresh technology topic",
            }
            claim_digest = candidate_store.bind_candidate_claim(
                post,
                require_complete=True,
            )
            report = path / "research.json"
            report_bytes = __import__("json").dumps({
                "candidate_id": "cand_natural",
                "candidate_claim_sha256": claim_digest,
                "status": "completed",
                "report": {"verified_facts": ["a fact"]},
                "sources": [],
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
                },
            })
            context = __import__("json").loads(
                content_generator.build_context(post)
            )
        rules = " ".join(context["editorial_rules"]).lower()
        self.assertIn("natural", rules)
        self.assertIn("conversational", rules)
        self.assertIn("sentence length", rules)
        self.assertIn("em dash", rules)


class ConversationalEngagementTests(unittest.TestCase):
    def test_follow_invitation_keeps_page_name_but_sounds_human(self):
        for story_type in cs.STORY_TYPES:
            if story_type == "NEEDS_REVIEW":
                continue
            inv = cs.follow_invitation_for(story_type)
            self.assertIn("Randomly Wired", inv)
            self.assertNotIn("Follow Randomly Wired for more", inv)

    def test_plan_invitations_include_first_person_or_direct_address(self):
        plan = cs.engagement_plan(_strategy(), paragraph_count=6)
        text = " ".join(item["invitation"].lower() for item in plan)
        self.assertTrue(" i " in f" {text} " or " you " in f" {text} " or " someone " in f" {text} ")
        self.assertNotIn("for readers who", text)

    def test_invitations_do_not_all_open_the_same_way(self):
        plan = cs.engagement_plan(_strategy(), paragraph_count=6)
        openings = [item["invitation"].split()[0].lower() for item in plan]
        self.assertGreaterEqual(len(set(openings)), 3)

    def test_engagement_guidance_warns_against_mechanical_phrasing(self):
        guidance = cs.engagement_guidance(_strategy(), paragraph_count=6).lower()
        self.assertIn("fixed wording", guidance)
        self.assertIn("conversational", guidance)


def tempfile_context():
    import tempfile
    from contextlib import contextmanager
    from pathlib import Path

    @contextmanager
    def _ctx():
        with tempfile.TemporaryDirectory() as name:
            yield Path(name)

    return _ctx()


if __name__ == "__main__":
    unittest.main()
