"""TDD regressions exposed by the fresh GPT-6 protein-design generation run.

All tests are deterministic, device-free, and never publish.
"""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import content_strategy as cs
import candidate_store
from ai import content_generator, content_writer
from publishing import caption_quality as cq
from publishing import meta_business_suite_caption as mbsc
from research import research_agent as ra

REPO = Path(__file__).resolve().parents[1]

FACTS = [
    "OpenAI published GPT-6 protein-design research on November 24, 2026",
    "Onava tested 322 GPT-6.2 minibinders against five targets",
    "35 of 322 minibinders showed binding, a 10.9 percent hit rate",
]

CAPTION = (
    "GPT-6.2 protein designs reached the lab in a new OpenAI study. "
    "The first paragraph is a specific hook.\n\n"
    "Onava tested 322 designed minibinders against five targets. Follow "
    "Randomly Wired for more breakdowns like this.\n\n"
    "Thirty-five of those designs bound, a 10.9 percent hit rate. A reaction "
    "would tell me whether that trade-off is useful.\n\n"
    "Specialized tools still supplied sequences. This is a result worth "
    "sharing with a teammate evaluating protein pipelines.\n\n"
    "Full structure prediction remains weaker than specialist models.\n\n"
    "How far can general models go before dedicated biology tools are needed?"
)


class DomainHashtagTests(unittest.TestCase):
    def test_scientific_domain_hashtag_is_relevant(self):
        strategy = cs.classify_story({
            "title": "GPT-6 protein design",
            "text": CAPTION,
            "facts": FACTS,
            "verified": True,
        })
        self.assertTrue(cq._is_relevant_hashtag("#ProteinDesign", CAPTION, strategy))

    def test_biotech_hashtag_matches_biology_story_body(self):
        body = (
            "OpenAI reported that GPT-6 can design protein shapes without "
            "calling specialized biology models for generation."
        )
        strategy = cs.classify_story({
            "title": "GPT-6 protein design",
            "text": body,
            "facts": FACTS,
            "verified": True,
        })
        self.assertTrue(cq._is_relevant_hashtag("#Biotech", body, strategy))

    def test_model_identifier_hashtag_matches_hyphenated_body(self):
        body = (
            "OpenAI reported that GPT-6 models can design protein shapes "
            "using reasoning and code."
        )
        strategy = cs.classify_story({
            "title": "GPT-6 protein design",
            "text": body,
            "facts": FACTS,
            "verified": True,
        })
        self.assertTrue(cq._is_relevant_hashtag("#GPT6", body, strategy))

    def test_domain_caption_passes_full_quality_gate(self):
        strategy = cs.classify_story({
            "title": "GPT-6 protein design",
            "text": CAPTION,
            "facts": FACTS,
            "verified": True,
        })
        tags = [
            "#ProteinDesign", "#ArtificialIntelligence", "#BiotechResearch",
            "#MachineLearning", "#OpenAI",
        ]
        result = cq.validate_final_caption(
            cq.build_final_caption(CAPTION, tags), strategy, FACTS
        )
        self.assertTrue(result["ok"], result["reasons"])


class ShareInvitationDetectionTests(unittest.TestCase):
    def test_natural_sharing_phrase_counts_as_share(self):
        result = cq.validate_engagement_distribution(CAPTION)
        self.assertIn(4, result["actions"]["SHARE"])
        self.assertTrue(result["all_actions_present"], result["reasons"])


class ResearchVerifiedFactTests(unittest.TestCase):
    def test_verified_facts_section_is_parsed(self):
        summary = (
            "KEY FINDINGS:\n- A finding.\n\n"
            "VERIFIED FACTS:\n"
            "- OpenAI published GPT-6 protein-design research on November 24, 2026\n"
            "- Onava tested 322 GPT-6.2 minibinders against five targets\n\n"
            "UNCERTAINTIES:\n- More replication is needed.\n"
        )
        self.assertEqual(ra.extract_verified_facts(summary), [
            "OpenAI published GPT-6 protein-design research on November 24, 2026",
            "Onava tested 322 GPT-6.2 minibinders against five targets",
        ])

    def test_research_report_keeps_verified_facts_for_generation(self):
        # A verified fact is source-anchored: it names the source it was read
        # from and carries an exact quote from that source.  A summary bullet
        # without an exact quote is never published as a verified fact.
        summary = (
            "KEY FINDINGS:\n- A finding.\n\n"
            "VERIFIED FACTS:\n"
            "- OpenAI published GPT-6 protein-design research on November 24, 2026\n"
            "- 35 of 322 minibinders showed binding, a 10.9 percent hit rate\n\n"
            "SOURCE FACTS:\n"
            '{"fact": "OpenAI published GPT-6 protein-design research on '
            'November 24, 2026", "source_number": 1, "quote": "On November '
            '24, 2026, OpenAI published GPT-6 protein design research."}\n'
            '{"fact": "35 of 322 minibinders showed binding, a 10.9 percent '
            'hit rate", "source_number": 1, "quote": "In tests, 35 of 322 '
            'minibinders bound, a 10.9 percent hit rate."}\n\n'
            "UNCERTAINTIES:\n- More replication is needed.\n"
        )

        def fake_gemini(prompt, **kwargs):
            if "Choose exactly two specific web search queries" in prompt:
                return (
                    "recent GPT-6 protein design evidence 2026\n"
                    "official GPT-6 protein design technical documentation"
                )
            return summary

        page = {
            "title": "GPT-6 protein design report",
            "url": "https://example.org/gpt6-protein",
            "text": (
                "On November 24, 2026, OpenAI published GPT-6 protein design "
                "research. In tests, 35 of 322 minibinders bound, a 10.9 "
                "percent hit rate. " * 10
            ),
            "date_published": "2026-11-25",
            "date_modified": None,
        }

        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
                 mock.patch.object(ra, "OUTPUT_DIR", output), \
                 mock.patch.object(ra, "ask_gemini", side_effect=fake_gemini), \
                 mock.patch.object(
                     ra, "search_web",
                     return_value=[{
                         "title": page["title"],
                         "url": page["url"],
                         "snippet": "snippet",
                         "date_published": page["date_published"],
                     }],
                 ), \
                 mock.patch.object(ra, "read_page", return_value=page):
                report, path = ra.research_topic("GPT-6 protein design")
                data = json.loads(Path(path).read_text(encoding="utf-8"))

        self.assertEqual(report["verified_facts"], [
            "OpenAI published GPT-6 protein-design research on November 24, 2026",
            "35 of 322 minibinders showed binding, a 10.9 percent hit rate",
        ])
        self.assertEqual(data["report"]["verified_facts"], report["verified_facts"])

        # Every verified fact keeps its source index, its exact quote, and
        # the source provenance.
        evidence = report["verified_fact_evidence"]
        self.assertEqual(len(evidence), 2)
        self.assertEqual(evidence[0]["source_number"], 1)
        self.assertEqual(evidence[0]["source_url"], page["url"])
        self.assertEqual(evidence[0]["publisher_domain"], "example.org")
        self.assertEqual(
            evidence[0]["supporting_quote"],
            "On November 24, 2026, OpenAI published GPT-6 protein design "
            "research.",
        )
        self.assertEqual(
            data["report"]["verified_fact_evidence"], evidence
        )


class SixParagraphCaptionPromptTests(unittest.TestCase):
    def test_system_prompt_restricts_identifiers_to_verified_facts(self):
        text = (REPO / "ai" / "system_prompt.txt").read_text(encoding="utf-8")
        self.assertIn("model versions", text.lower())

    def test_system_prompt_requires_six_paragraph_placement(self):
        text = (REPO / "ai" / "system_prompt.txt").read_text(encoding="utf-8")
        lowered = text.lower()
        self.assertIn("six short paragraphs", lowered)
        self.assertIn("paragraph 6", lowered)
        self.assertIn("at least two middle paragraphs", lowered)

    def test_generation_prompt_requires_six_paragraph_placement(self):
        with mock.patch.object(content_writer, "ask_gemini", return_value="ok") as ask:
            content_writer.generate_content("topic", "CONTEXT")
        prompt = ask.call_args.args[0]
        lowered = prompt.lower()
        self.assertIn("six short paragraphs", lowered)
        self.assertIn("paragraph 6", lowered)
        self.assertIn("at least two middle paragraphs", lowered)

    def test_unverified_hook_numbers_are_not_injected_into_context(self):
        with tempfile.TemporaryDirectory() as temp:
            post = {
                "candidate_id": "cand_grounding",
                "author": "@alice",
                "text": "A research result",
            }
            claim_digest = candidate_store.bind_candidate_claim(
                post,
                require_complete=True,
            )
            report = Path(temp) / "research.json"
            report_bytes = json.dumps({
                "candidate_id": "cand_grounding",
                "candidate_claim_sha256": claim_digest,
                "status": "completed",
                "report": {
                    "verified_facts": ["The result was reported in November 2026"],
                    "summary": (
                        "CONFIRMED FACTS:\n- A supported finding.\n\n"
                        "SUGGESTED HOOK:\n- A hook claiming 999 perfect results.\n"
                    ),
                },
                "sources": [{
                    "title": "Source with unsupported number",
                    "url": "https://example.org/source",
                    "page_text": "The source claims 999 perfect results.",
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
                },
            })
            context = content_generator.build_context(post)
        self.assertNotIn("999", context)

    def test_editorial_rules_require_six_paragraph_placement(self):
        with tempfile.TemporaryDirectory() as temp:
            post = {
                "candidate_id": "cand_six_paragraph",
                "author": "@alice",
                "text": "GPT-6 protein design",
            }
            claim_digest = candidate_store.bind_candidate_claim(
                post,
                require_complete=True,
            )
            report = Path(temp) / "research.json"
            report_bytes = json.dumps({
                "candidate_id": "cand_six_paragraph",
                "candidate_claim_sha256": claim_digest,
                "status": "completed",
                "report": {"verified_facts": FACTS},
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
            context = json.loads(content_generator.build_context(post))
        rules = " ".join(context["editorial_rules"]).lower()
        self.assertIn("six short paragraphs", rules)
        self.assertIn("paragraph 6", rules)
        self.assertIn("explicit share phrase", rules)
        self.assertIn("explicit follow phrase", rules)
        self.assertIn("explicit reaction phrase", rules)
        self.assertIn("model versions", rules)
        self.assertIn("vary paragraph length", rules)
        self.assertIn("at least two middle paragraphs", rules)

    def test_generation_prompt_requires_explicit_share_phrase(self):
        with mock.patch.object(content_writer, "ask_gemini", return_value="ok") as ask:
            content_writer.generate_content("topic", "CONTEXT")
        prompt = ask.call_args.args[0].lower()
        self.assertIn("explicit share phrase", prompt)
        self.assertIn("explicit follow phrase", prompt)
        self.assertIn("explicit reaction phrase", prompt)
        self.assertIn("model versions", prompt)
        self.assertIn("vary paragraph length", prompt)
        self.assertIn("at least two middle paragraphs", prompt)


class SourceGroundedFactTests(unittest.TestCase):
    def test_source_backed_confirmed_fact_is_retained_for_grounding(self):
        summary = (
            "CONFIRMED FACTS:\n"
            "- In lab tests, 35 of 322 minibinders bound, a 10.9 percent rate\n\n"
            "VERIFIED FACTS:\n"
            "- OpenAI announced GPT-6 protein designs on November 24, 2026\n"
        )
        sources = [{
            "title": "Lab results",
            "url": "https://example.org/lab",
            "page_text": (
                "On November 24, 2026, OpenAI announced GPT-6 protein designs. "
                "In lab tests, 35 of 322 minibinders bound, a 10.9 percent rate."
            ),
        }]
        facts = ra.extract_research_facts(summary)
        self.assertIn(
            "In lab tests, 35 of 322 minibinders bound, a 10.9 percent rate",
            ra.filter_verified_facts_against_sources(facts, sources),
        )

    def test_unsourced_number_is_dropped_before_publication(self):
        sources = [{
            "title": "Lab results",
            "url": "https://example.org/lab",
            "page_text": (
                "Onava tested 322 minibinders and found 35 binding hits, "
                "a 10.9 percent rate."
            ),
            "date_published": "2026-11-24",
        }]
        facts = [
            "35 of 322 minibinders bound, a 10.9 percent hit rate",
            "The model solved 999 benchmark cases perfectly",
        ]
        self.assertEqual(
            ra.filter_verified_facts_against_sources(facts, sources),
            [facts[0]],
        )

    def test_non_all_caps_heading_ends_verified_facts_section(self):
        summary = (
            "VERIFIED FACTS:\n"
            "- OpenAI announced protein designs on November 24, 2026\n\n"
            "Next steps 2026:\n"
            "- Readers should expect more analysis soon.\n"
        )
        self.assertEqual(ra.extract_verified_facts(summary), [
            "OpenAI announced protein designs on November 24, 2026",
        ])

    def test_quality_context_unions_verified_facts_with_strategy_facts(self):
        with tempfile.TemporaryDirectory() as temp:
            candidate = {
                "candidate_id": "cand_grounding",
                "author": "@alice",
                "text": "A verified protein-design result.",
                "facts": ["Onava tested 322 minibinders and found 35 binding hits"],
                "evidence_verdict": "VERIFIED_FOR_CONTENT",
            }
            claim_digest = candidate_store.bind_candidate_claim(
                candidate,
                require_complete=True,
            )
            report_path = Path(temp) / "research.json"
            report_bytes = json.dumps({
                "candidate_id": candidate["candidate_id"],
                "candidate_claim_sha256": claim_digest,
                "status": "completed",
                "report": {
                    "verified_facts": ["OpenAI reported a protein design result"],
                },
                "sources": [{
                    "title": "Lab results",
                    "url": "https://example.org/lab",
                    "page_text": (
                        "OpenAI reported a protein design result. Onava tested "
                        "322 minibinders and found 35 binding hits."
                    ),
                    "date_published": "2026-11-24",
                }],
            }).encode("utf-8")
            report_path.write_bytes(report_bytes)
            report_digest = hashlib.sha256(report_bytes).hexdigest()
            candidate.update({
                "candidate_claim_sha256": claim_digest,
                "research_report": str(report_path),
                "research_report_sha256": report_digest,
                "evidence_verification": {
                    "verdict": "VERIFIED_FOR_CONTENT",
                    "candidate_claim_sha256": claim_digest,
                    "research_report_sha256": report_digest,
                },
            })
            with mock.patch.object(mbsc, "BASE_DIR", Path(temp)):
                strategy, facts = mbsc._quality_context(candidate)

        self.assertIn("OpenAI reported a protein design result", facts)
        self.assertIn(
            "Onava tested 322 minibinders and found 35 binding hits", facts
        )
        for fact in facts:
            self.assertIn(fact, strategy["key_facts"])


class HashtagTokenBoundaryTests(unittest.TestCase):
    def test_biotechnology_tag_matches_biological_context(self):
        body = "The team tested binders across five biological targets."
        strategy = cs.classify_story({
            "title": "Protein binding",
            "text": body,
            "facts": [],
            "verified": True,
        })
        self.assertTrue(cq._is_relevant_hashtag("#Biotechnology", body, strategy))

    def test_hashtag_block_does_not_self_validate_relevance(self):
        body = "A specific finding about protein binding is described here."
        caption = cq.build_final_caption(body, ["#Research"])
        strategy = cs.classify_story({
            "title": "Protein binding",
            "text": body,
            "facts": [],
            "verified": True,
        })
        self.assertFalse(cq._is_relevant_hashtag("#Research", caption, strategy))

    def test_short_ai_tag_does_not_match_substrings(self):
        body = "The team said the main finding was certain after review."
        strategy = cs.classify_story({
            "title": "Research review",
            "text": body,
            "facts": [],
            "verified": True,
        })
        self.assertFalse(cq._is_relevant_hashtag("#AI", body, strategy))


class CommentShareDetectionTests(unittest.TestCase):
    def test_send_noun_their_way_counts_as_share(self):
        caption = "\n\n".join((
            "A specific technical finding is described here.",
            "You can follow Randomly Wired for more breakdowns.",
            "A reaction is enough if that surprised you.",
            "Send this overview their way if a teammate needs it.",
            "A limitation is stated plainly here.",
            "How would this affect your workflow?",
        ))
        result = cq.validate_engagement_distribution(caption)
        self.assertEqual(result["actions"]["SHARE"], [4])

    def test_rhetorical_question_outside_final_paragraph_is_not_comment(self):
        caption = "\n\n".join((
            "A specific technical finding is described here.",
            "You can follow Randomly Wired for more breakdowns.",
            "Did that gap shift how you view the result? A reaction is enough.",
            "Send this overview their way if a teammate needs it.",
            "A limitation is stated plainly here.",
            "How would this affect your workflow?",
        ))
        result = cq.validate_engagement_distribution(caption)
        self.assertEqual(result["actions"]["COMMENT"], [6])

    def test_comment_share_phrase_is_not_counted_as_share(self):
        caption = "\n\n".join((
            "A specific technical finding is described here.",
            "You can follow Randomly Wired for more breakdowns.",
            "Share your thoughts below.",
            "A limitation is stated plainly here.",
            "How would this affect your workflow?",
        ))
        result = cq.validate_engagement_distribution(caption)
        self.assertEqual(result["actions"]["SHARE"], [])
        self.assertFalse(result["grouped_paragraphs"])


class ProtectedSpanTests(unittest.TestCase):
    def test_quoted_cta_language_is_not_treated_as_engagement(self):
        caption = (
            'The authors quoted "like and share" in their guidance. '
            'That wording is not our call to action.\n\n'
            "A specific limitation is stated here.\n\n"
            "How would this affect your workflow?"
        )
        result = cq.validate_engagement_distribution(caption)
        self.assertEqual(result["actions"]["REACT"], [])
        self.assertEqual(result["actions"]["SHARE"], [])
        self.assertFalse(result["blocking_reasons"])


class ExplicitEngagementInvitationTests(unittest.TestCase):
    def test_follow_invitations_use_explicit_verb_with_page_name(self):
        for story_type in cs.STORY_TYPES:
            if story_type == "NEEDS_REVIEW":
                continue
            invitation = cs.follow_invitation_for(story_type).lower()
            self.assertIn("follow randomly wired", invitation)

    def test_guidance_keeps_explicit_follow_and_share_actions(self):
        strategy = cs.classify_story({
            "title": "GPT-6 protein design",
            "text": CAPTION,
            "facts": FACTS,
            "verified": True,
        })
        guidance = cs.engagement_guidance(strategy, paragraph_count=6).lower()
        self.assertIn("explicit \"follow randomly wired\"", guidance)
        self.assertIn("explicit reaction phrase", guidance)
        self.assertIn("explicit share phrase", guidance)
        self.assertIn("do not replace", guidance)


class ShortResearchQueryTests(unittest.TestCase):
    def test_short_topic_text_uses_first_sentence(self):
        topic = "SpaceX is building a 64-foot wall around its data center. Will it stop complaints? More detail follows here."
        self.assertEqual(
            ra.short_topic_text(topic),
            "SpaceX is building a 64-foot wall around its data center.",
        )

    def test_short_entity_query_caps_significant_words(self):
        topic = (
            "SpaceX is building a 64-foot wall around its new data center "
            "in Southaven Mississippi to stop noise complaints from neighbors"
        )
        query = ra.short_entity_query(topic)
        self.assertEqual(query, "SpaceX building 64-foot wall around new")
        self.assertLessEqual(len(query.split()), 6)

    def test_short_entity_query_dedupes_case_insensitively(self):
        query = ra.short_entity_query("Model model MODEL release today tomorrow")
        self.assertEqual(query.lower().split().count("model"), 1)

    def test_result_matches_short_topic_requires_distinctive_token(self):
        short = "SpaceX is building a 64-foot wall around its data center."
        on_claim = {
            "title": "SpaceX is building a 64-foot wall around its data center",
            "snippet": "Southaven residents complained about noise for a year.",
        }
        tangential = {
            "title": "Scale Across the New Era of AI Networking in the data center",
            "snippet": "Building the data center infrastructure for AI workloads.",
        }
        self.assertTrue(ra._result_matches_short_topic(short, on_claim))
        self.assertFalse(ra._result_matches_short_topic(short, tangential))


if __name__ == "__main__":
    unittest.main()
