"""Hermetic tests for final-caption hashtag and quality gates.

These tests never touch the device and never publish.
"""

import unittest

import content_strategy as cs
from publishing import caption_quality as cq


STRATEGY = cs.classify_story({
    "title": "Claude Opus 5.5 maze experiment",
    "text": "MBZUAI researchers tested Claude Opus 5.5 on Maze-Hard and "
            "hand-wrote a small transformer's weights.",
    "facts": [
        "Claude Opus 5.5 scored 26% on the first 50 Maze-Hard test mazes in text",
        "Maze-Hard uses 30x30 mazes whose shortest paths exceed 110 steps",
        "Claude set 19,936 weights in about 39 minutes with zero gradient training",
        "The hand-written model solved 100% of test mazes",
        "There is no independent reproduction yet",
    ],
    "verified": True,
})

BASE_CAPTION = (
    "A recent MBZUAI experiment compared two ways to use Claude Opus 5.5 on "
    "hard 30x30 mazes: solve each maze step by step in text, or hand-write the "
    "weights of a small model designed for the task. The benchmark was "
    "Maze-Hard, where shortest paths run longer than 110 steps.\n\n"
    "Asked directly in text, Claude solved 26% of the first 50 test mazes. The "
    "researchers then tried Looped Weight-Space Programming, where Claude wrote "
    "every weight for a small transformer that solves mazes in a loop.\n\n"
    "Taking about 39 minutes in a Claude Code session, Claude set 19,936 "
    "weights directly, with zero gradient training. According to the project "
    "documentation, that hand-written model solved 100% of the test mazes.\n\n"
    "The authors report this result; independent replication has not been "
    "established. It is still a clear example of a different kind of AI "
    "assistance: instead of writing a temporary script, the model defines the "
    "operational logic itself.\n\n"
    "If you work with automation or model design, where would you draw the line "
    "between writing code and writing weights? Share your view in the comments."
)

HASHTAGS = [
    "#MachineLearning",
    "#ArtificialIntelligence",
    "#SoftwareEngineering",
    "#TechResearch",
    "#AIExperiment",
]


class HashtagContractTests(unittest.TestCase):
    def test_final_caption_has_exactly_five_hashtags(self):
        caption = cq.build_final_caption(BASE_CAPTION, HASHTAGS)
        tokens = cq.parse_hashtags(caption)
        self.assertEqual(len(tokens), 5)
        self.assertEqual(tokens, HASHTAGS)

    def test_hashtags_are_appended_once_at_the_end(self):
        caption = cq.build_final_caption(BASE_CAPTION, HASHTAGS)
        self.assertTrue(caption.endswith(" ".join(HASHTAGS)))
        self.assertEqual(caption.count("#MachineLearning"), 1)

    def test_duplicate_hashtag_blocks_are_removed(self):
        dirty = BASE_CAPTION + "\n\n" + " ".join(HASHTAGS) + "\n\n" + " ".join(HASHTAGS)
        caption = cq.build_final_caption(dirty, HASHTAGS)
        self.assertEqual(len(cq.parse_hashtags(caption)), 5)
        self.assertEqual(caption.count(" ".join(HASHTAGS)), 1)

    def test_inline_trailing_hashtag_line_is_not_duplicated(self):
        dirty = BASE_CAPTION + "\n\n" + " ".join(HASHTAGS)
        caption = cq.build_final_caption(dirty, HASHTAGS)
        self.assertEqual(caption, BASE_CAPTION + "\n\n" + " ".join(HASHTAGS))

    def test_paragraph_breaks_are_preserved(self):
        caption = cq.build_final_caption(BASE_CAPTION, HASHTAGS)
        self.assertEqual(caption.count("\n\n"), BASE_CAPTION.count("\n\n") + 1)
        self.assertEqual(len(caption.split("\n\n")), 6)

    def test_non_relevant_hashtag_is_rejected(self):
        tags = list(HASHTAGS)
        tags[-1] = "#CelebrityGossip"
        result = cq.validate_final_caption(
            cq.build_final_caption(BASE_CAPTION, tags), STRATEGY
        )
        self.assertFalse(result["ok"])
        self.assertIn("irrelevant_hashtag", result["reasons"])

    def test_wrong_hashtag_count_is_rejected(self):
        caption = cq.build_final_caption(BASE_CAPTION, HASHTAGS[:4])
        result = cq.validate_final_caption(caption, STRATEGY)
        self.assertFalse(result["ok"])
        self.assertIn("hashtag_count", result["reasons"])


class HookAndReadabilityTests(unittest.TestCase):
    def test_specific_truthful_hook_passes(self):
        result = cq.validate_final_caption(
            cq.build_final_caption(BASE_CAPTION, HASHTAGS), STRATEGY
        )
        self.assertTrue(result["ok"], result["reasons"])
        self.assertEqual(result["checks"]["hook_quality"], "PASS")

    def test_vague_hook_is_rejected(self):
        vague = "This is interesting.\n\n" + "\n\n".join(BASE_CAPTION.split("\n\n")[1:])
        result = cq.validate_final_caption(
            cq.build_final_caption(vague, HASHTAGS), STRATEGY
        )
        self.assertFalse(result["ok"])
        self.assertIn("vague_hook", result["reasons"])

    def test_manufactured_urgency_is_rejected(self):
        urgent = "Everyone is rushing to try this right now.\n\n" + "\n\n".join(
            BASE_CAPTION.split("\n\n")[1:]
        )
        result = cq.validate_final_caption(
            cq.build_final_caption(urgent, HASHTAGS), STRATEGY
        )
        self.assertFalse(result["ok"])
        self.assertIn("manufactured_urgency", result["reasons"])

    def test_manufactured_popularity_is_rejected(self):
        popular = "This is going viral across the industry.\n\n" + "\n\n".join(
            BASE_CAPTION.split("\n\n")[1:]
        )
        result = cq.validate_final_caption(
            cq.build_final_caption(popular, HASHTAGS), STRATEGY
        )
        self.assertFalse(result["ok"])
        self.assertIn("manufactured_popularity", result["reasons"])

    def test_readable_paragraphs_pass(self):
        result = cq.validate_final_caption(
            cq.build_final_caption(BASE_CAPTION, HASHTAGS), STRATEGY
        )
        self.assertEqual(result["checks"]["readability"], "PASS")

    def test_unreadable_single_paragraph_is_rejected(self):
        flat = " ".join(BASE_CAPTION.split())
        result = cq.validate_final_caption(
            cq.build_final_caption(flat, HASHTAGS), STRATEGY
        )
        self.assertFalse(result["ok"])
        self.assertIn("readability", result["reasons"])


class FactualGroundingAndInteractionTests(unittest.TestCase):
    def test_verified_numbers_are_grounded(self):
        result = cq.validate_final_caption(
            cq.build_final_caption(BASE_CAPTION, HASHTAGS), STRATEGY
        )
        self.assertEqual(result["checks"]["factual_grounding"], "PASS")

    def test_invented_statistic_is_rejected(self):
        altered = BASE_CAPTION.replace("26%", "96%")
        result = cq.validate_final_caption(
            cq.build_final_caption(altered, HASHTAGS), STRATEGY
        )
        self.assertFalse(result["ok"])
        self.assertIn("ungrounded_number", result["reasons"])

    def test_unsupported_absolute_claim_is_rejected(self):
        altered = BASE_CAPTION.replace(
            "The authors report this result; independent replication has not been established.",
            "This is guaranteed to change every workflow.",
        )
        result = cq.validate_final_caption(
            cq.build_final_caption(altered, HASHTAGS), STRATEGY
        )
        self.assertFalse(result["ok"])
        self.assertIn("unsupported_claim", result["reasons"])

    def test_meaningful_interaction_prompt_passes(self):
        result = cq.validate_final_caption(
            cq.build_final_caption(BASE_CAPTION, HASHTAGS), STRATEGY
        )
        self.assertEqual(result["checks"]["interaction_prompt"], "PASS")

    def test_missing_interaction_prompt_is_rejected(self):
        no_question = "\n\n".join(BASE_CAPTION.split("\n\n")[:-1])
        result = cq.validate_final_caption(
            cq.build_final_caption(no_question, HASHTAGS), STRATEGY
        )
        self.assertFalse(result["ok"])
        self.assertIn("interaction_prompt", result["reasons"])

    def test_generic_cta_spam_is_rejected(self):
        spam = "\n\n".join(BASE_CAPTION.split("\n\n")[:-1]) + (
            "\n\nLike and share now!"
        )
        result = cq.validate_final_caption(
            cq.build_final_caption(spam, HASHTAGS), STRATEGY
        )
        self.assertFalse(result["ok"])
        self.assertIn("interaction_prompt", result["reasons"])


class FactualGroundingAuditTests(unittest.TestCase):
    """Non-numeric claims are audited against the evidence-bound facts.

    Numeric overlap alone cannot prove grounding: a caption can repeat a
    verified number and still assert an invented, non-numeric claim.  The
    audit is conservative and fails closed.
    """

    def _validate(self, caption, strategy=STRATEGY):
        return cq.validate_final_caption(
            cq.build_final_caption(caption, HASHTAGS), strategy
        )

    def test_grounded_paraphrase_passes_the_audit(self):
        result = self._validate(BASE_CAPTION)
        self.assertEqual(result["checks"]["claim_grounding"], "PASS")
        self.assertEqual(result["claim_grounding"]["ungrounded_claims"], [])

    def test_invented_non_numeric_claim_is_rejected(self):
        altered = BASE_CAPTION.replace(
            "The authors report this result; independent replication has not "
            "been established.",
            "Independent laboratories have reproduced the result and "
            "confirmed it.",
        )
        result = self._validate(altered)
        self.assertFalse(result["ok"])
        self.assertIn("ungrounded_claim", result["reasons"])
        self.assertEqual(result["checks"]["factual_grounding"], "FAIL")
        self.assertTrue(result["claim_grounding"]["ungrounded_claims"])

    def test_invented_named_claim_without_numbers_is_rejected(self):
        altered = BASE_CAPTION.replace(
            "The authors report this result; independent replication has not "
            "been established.",
            "NASA verified the model can solve every maze in the world.",
        )
        result = self._validate(altered)
        self.assertFalse(result["ok"])
        self.assertIn("ungrounded_claim", result["reasons"])

    def test_repeated_verified_number_does_not_excuse_an_invented_claim(self):
        """A caption with only grounded numbers can still be ungrounded."""
        altered = BASE_CAPTION.replace(
            "The authors report this result; independent replication has not "
            "been established.",
            "The team announced that the approach will replace software "
            "engineers.",
        )
        result = self._validate(altered)
        self.assertNotIn("ungrounded_number", result["reasons"])
        self.assertIn("ungrounded_claim", result["reasons"])

    def test_audit_is_a_no_op_without_evidence_bound_facts(self):
        strategy = cs.classify_story({
            "title": "",
            "text": "",
            "facts": [],
            "verified": False,
        })
        result = cq.validate_final_caption(
            cq.build_final_caption(BASE_CAPTION, HASHTAGS), strategy, []
        )
        self.assertTrue(result["claim_grounding"]["ok"])
        self.assertFalse(result["claim_grounding"]["audited"])
        self.assertNotIn("ungrounded_claim", result["reasons"])


class PsychologicalStrategyTests(unittest.TestCase):
    def test_psychological_strategy_matches_requested_intents(self):
        self.assertEqual(
            cs.psychological_strategy_for("AI_BREAKTHROUGH")["intent"],
            "interesting_development",
        )
        self.assertEqual(
            cs.psychological_strategy_for("SOFTWARE_OR_PLATFORM_UPDATE")["intent"],
            "useful_technology_news",
        )
        self.assertEqual(
            cs.psychological_strategy_for("RESEARCH_OR_SCIENTIFIC_DISCOVERY")["intent"],
            "scientific_discovery",
        )
        mystery = cs.psychological_strategy_for("MYSTERY_OR_UNEXPLAINED")
        self.assertEqual(mystery["intent"], "mystery")
        self.assertIn("suspense", mystery["drivers"])
        self.assertTrue(mystery["require_uncertainty"])

    def test_strategy_object_exposes_hashtag_and_psychology_fields(self):
        strategy = cs.classify_story({
            "title": "Research finding",
            "text": "A study reports a surprising research finding.",
            "facts": ["study found a result", "limits were disclosed"],
            "verified": True,
        })
        self.assertIn("topic-relevant", strategy["hashtag_strategy"])
        self.assertIn("hashtag_count", strategy["hashtag_strategy"].lower())
        self.assertIn("psychological_intent", strategy)
        self.assertTrue(strategy["psychological_intent"])


if __name__ == "__main__":
    unittest.main()
