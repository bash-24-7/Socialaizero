"""Dynamic topic discovery tests (offline, temp dirs, injected clocks).

Scenario map (user spec A):
 1 reads stored data             -> inventory + counts tests
 2 no manual input               -> test_no_manual_input
 3 avoids recent                 -> test_avoids_recent_candidate_cooldown
 4 semantic duplicates           -> test_skips_semantic_duplicate
 5 rotates across niches         -> test_rotates_across_niches
 6 recognizes new development    -> test_recognizes_new_development
 7 old evidence not fresh        -> test_old_evidence_is_not_fresh
 8 exhaustion discovery          -> test_exhaustion_discovers_subtopics
 9 provenance                    -> test_provenance_and_persistence
10 NO_ELIGIBLE_TOPIC             -> test_no_eligible_topic
11 interrupted recovery          -> test_interrupted_pending_recovery /
                                    test_corrupt_state_falls_back_to_backup
12 no repeat after restart       -> test_no_repeat_after_restart

No production writes: every test builds its own temporary project root and
state path. ``input`` is patched to fail if discovery ever tries to ask.
"""

import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import candidate_store
import topic_discovery as td


NOW = datetime(2026, 11, 23, 12, 0, 0, tzinfo=timezone.utc)


def _iso(dt):
    return dt.isoformat()


def _trend(topic, source="r/worldnews", published=NOW, rank=1, url=None):
    return {
        "topic": topic,
        "source": source,
        "source_rank": rank,
        "published": _iso(published),
        "url": url or ("https://www.reddit.com/r/example/comments/" + str(abs(hash(topic)) % 999999)),
        "summary": "Synthetic trend post.",
        "collected_at": _iso(published + timedelta(minutes=5)),
    }


def _research(topic, index=1, completed=NOW - timedelta(days=2), status="completed"):
    return {
        "topic": topic,
        "status": status,
        "research_completed_at": completed.strftime("%Y-%m-%d %H:%M:%S"),
        "report": {"topic": topic, "summary": "Synthetic research summary.",
                   "sources_used": ["https://example.org/source"]},
        "sources": [{"url": "https://example.org/source", "title": "Source"}],
        "source_file": "output/research/research_%d.json" % index,
    }


def _captured(text, *, category="AI & Machine Learning", terms=None,
              captured=NOW, review="NEEDS_VERIFICATION", evidence=None,
              candidate_id="cand_test"):
    record = {
        "author": "@captured",
        "text": text,
        "categories": {category: 1},
        "matched_terms": terms or ["ai"],
        "relevance_score": 70,
        "captured_at": _iso(captured),
        "ai_review_status": review,
        "candidate_id": candidate_id,
    }
    if evidence is not None:
        record["evidence_verification"] = evidence
        record["evidence_verdict"] = evidence.get("verdict")
    return record


def _verified_evidence(confirmations=3, at=None):
    return {
        "verdict": "VERIFIED_FOR_CONTENT",
        "independent_direct_confirmations": confirmations,
        "verified_at": _iso(at or NOW - timedelta(hours=2)),
        "exact_subject_identified": True,
        "source_assessments": [
            {"source_number": 1, "classification": "DIRECT_CONFIRMATION"},
            {"source_number": 2, "classification": "DIRECT_CONFIRMATION"},
            {"source_number": 3, "classification": "DIRECT_CONFIRMATION"},
        ],
    }


def _bind_research_artifact(record, report_path):
    """Bind one captured candidate to exact report/evidence bytes."""
    report_path = Path(report_path)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    claim_digest = candidate_store.candidate_claim_sha256(record)
    report["candidate_id"] = record.get("candidate_id")
    report["candidate_claim_sha256"] = claim_digest
    report_bytes = json.dumps(report, indent=2, ensure_ascii=False).encode(
        "utf-8"
    )
    report_path.write_bytes(report_bytes)
    report_digest = hashlib.sha256(report_bytes).hexdigest()

    sources = report.get("sources", [])
    source_count = len(sources) if isinstance(sources, list) else 0
    evidence = {
        "verdict": "VERIFIED_FOR_CONTENT",
        "exact_subject_identified": True,
        "independent_direct_confirmations": source_count,
        "original_claim_sources": 0,
        "related_but_not_confirming_sources": 0,
        "unrelated_sources": 0,
        "contradictory_sources": 0,
        "source_assessments": [
            {
                "source_number": index,
                "classification": "DIRECT_CONFIRMATION",
                "reason": "Synthetic independent direct confirmation.",
            }
            for index in range(1, source_count + 1)
        ],
        "central_claim_supported": True,
        "unsupported_central_claims": [],
        "unsupported_claims": [],
        "evidence_gaps": [],
        "reason": "Synthetic verified evidence.",
        "candidate_claim_sha256": claim_digest,
        "research_report_sha256": report_digest,
        "verified_at": _iso(NOW - timedelta(hours=1)),
    }
    record.update({
        "candidate_claim_sha256": claim_digest,
        "research_report": str(report_path),
        "research_report_sha256": report_digest,
        "research_candidate_id": record.get("candidate_id"),
        "research_status": "COMPLETED",
        "evidence_verification": evidence,
        "evidence_verification_status": "COMPLETED",
        "evidence_verdict": "VERIFIED_FOR_CONTENT",
    })
    return record


class TopicDiscoveryTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "output" / "trends").mkdir(parents=True, exist_ok=True)
        (self.root / "output" / "research").mkdir(parents=True, exist_ok=True)
        (self.root / "output" / "posts").mkdir(parents=True, exist_ok=True)
        self.state_path = self.root / "output" / "trends" / "topic_discovery_state.json"
        # Any attempt to ask the operator is an immediate test failure.
        input_patcher = mock.patch("builtins.input", side_effect=AssertionError("no manual input allowed"))
        input_patcher.start()
        self.addCleanup(input_patcher.stop)
        self.addCleanup(self._tmp.cleanup)

    # ---- data writers -------------------------------------------------
    def write_trends(self, posts):
        path = self.root / "output" / "trends" / "latest_trends.json"
        path.write_text(json.dumps({
            "collected_at": _iso(NOW),
            "total_posts": len(posts),
            "posts": posts,
        }, indent=2), encoding="utf-8")
        return path

    def write_captured(self, posts):
        path = self.root / "output" / "trends" / "captured_posts.json"
        for post in posts:
            report_path = post.get("research_report")
            if report_path:
                _bind_research_artifact(post, report_path)
                continue
            claim_digest = candidate_store.bind_candidate_claim(post)
            evidence = post.get("evidence_verification")
            if isinstance(evidence, dict) and claim_digest:
                evidence["candidate_claim_sha256"] = claim_digest
                post["candidate_claim_sha256"] = claim_digest
        path.write_text(json.dumps(posts, indent=2), encoding="utf-8")
        return path

    def write_research(self, reports):
        paths = []
        for i, report in enumerate(reports, 1):
            path = self.root / "output" / "research" / ("research_%d.json" % i)
            path.write_text(json.dumps(report, indent=2), encoding="utf-8")
            paths.append(path)
        return paths

    def write_published(self, topics):
        paths = []
        for i, topic in enumerate(topics):
            path = self.root / "output" / "posts" / ("post_%d.txt" % i)
            path.write_text("TOPIC: %s\n\nCAPTION: synthetic\n" % topic, encoding="utf-8")
            paths.append(path)
        return paths

    def write_state(self, state):
        self.state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
        return self.state_path

    def read_state(self):
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def inventory(self):
        return td.build_inventory(self.root)

    def select(self, *, now=NOW, env=None, inventory=None, state_path=None):
        return td.select_topic(
            state_path or self.state_path,
            now=now,
            env=env if env is not None else {},
            inventory=inventory if inventory is not None else self.inventory(),
        )


# ---------------------------------------------------------------------------
# 1 - reads stored data
# ---------------------------------------------------------------------------
class InventoryTests(TopicDiscoveryTestBase):
    def test_inventory_reads_all_stored_sources(self):
        trends = [
            _trend("Ukraine Rejects US Plan to Redraw Donbas Borders", published=NOW - timedelta(days=1)),
            _trend("OpenAI Announces New Reasoning Model With Improved Benchmark Results",
                   source="r/technology", published=NOW),
        ]
        reports = [_research("Why do photos look different on MacBook and iPhone displays?")]
        captured = [_captured("ChatGPT health features expanded to Android.")]
        published = ["Old Published Topic About Quantum Computing"]
        self.write_trends(trends)
        report_paths = self.write_research(reports)
        captured[0]["research_report"] = str(report_paths[0])
        self.write_captured(captured)
        self.write_published(published)

        inv = td.build_inventory(self.root)

        self.assertIsInstance(inv, dict)
        for key in ("niches", "subtopics", "related_subjects", "phrases", "keywords",
                    "researched", "captured", "published", "counts"):
            self.assertIn(key, inv)
        self.assertIn("AI & Machine Learning", inv["niches"])
        self.assertIn("World News", inv["niches"])
        self.assertEqual(len(inv["trends"]), 2)
        self.assertEqual(inv["trends"][0]["topic"], trends[0]["topic"])
        self.assertEqual(inv["researched"][0]["topic"], reports[0]["topic"])
        self.assertEqual(inv["captured"][0]["candidate_id"], "cand_test")
        self.assertTrue(any("Old Published Topic" in p["topic"] for p in inv["published"]))
        self.assertIn("OpenAI Announces New Reasoning Model With Improved Benchmark Results",
                      inv["phrases"])
        self.assertIn("reasoning", inv["keywords"]["AI & Machine Learning"])
        self.assertIn("AI & Machine Learning", inv["subtopics"])
        self.assertTrue(inv["related_subjects"])
        self.assertEqual(inv["counts"]["trends"], 2)
        self.assertEqual(inv["counts"]["researched"], 1)
        self.assertEqual(inv["counts"]["captured"], 1)
        self.assertGreater(inv["counts"]["niches"], 0)

    def test_inventory_tolerates_missing_files(self):
        inv = td.build_inventory(self.root)
        self.assertEqual(inv["counts"]["trends"], 0)
        self.assertEqual(inv["counts"]["researched"], 0)
        self.assertEqual(inv["captured"], [])
        self.assertGreater(len(inv["niches"]), 0)  # CATEGORIES still discovered read-only


# ---------------------------------------------------------------------------
# helpers for the selection scenarios
# ---------------------------------------------------------------------------
def _history_entry(topic, *, when=NOW, niche="World News", status="SELECTED"):
    return {
        "topic": topic,
        "normalized_topic": td.normalize_topic(topic),
        "niche": niche,
        "status": status,
        "selected_at": _iso(when),
        "source": "test_seed",
        "search_query": '"%s"' % topic[:40],
        "provenance": {"source": "test_seed", "source_files": []},
        "reasoning": ["Seeded history entry."],
        "scores": {},
    }


def _seed_state(history, *, last_niche=None, now=NOW):
    return {
        "version": 1,
        "created_at": _iso(now - timedelta(days=30)),
        "updated_at": _iso(now - timedelta(hours=1)),
        "last_selected_at": _iso(now - timedelta(hours=1)) if history else None,
        "last_niche": last_niche,
        "niche_index": 0,
        "history": list(history),
        "pending": None,
        "last_result": None,
        "errors": [],
    }


# ---------------------------------------------------------------------------
# 2 - no manual input
# ---------------------------------------------------------------------------
class NoManualInputTests(TopicDiscoveryTestBase):
    def test_no_manual_input(self):
        self.write_trends([_trend("OpenAI Announces New Reasoning Model With Improved Benchmark Results",
                                  published=NOW - timedelta(hours=3))])
        result = self.select()
        self.assertIn(result["status"], td.VALID_STATUSES)
        self.assertTrue(result["topic"])


# ---------------------------------------------------------------------------
# 3 - avoids recent
# ---------------------------------------------------------------------------
class CooldownTests(TopicDiscoveryTestBase):
    def test_avoids_recent_candidate_cooldown(self):
        topic = "Ukraine Rejects US Plan to Redraw Donbas Borders"
        self.write_trends([_trend(topic, published=NOW - timedelta(hours=2))])
        self.write_state(_seed_state(
            [_history_entry(topic, when=NOW - timedelta(hours=1))],
            last_niche="World News"))

        result = self.select(env={"SOCIALAI_TOPIC_DISCOVERY_ENABLED": "0"})

        self.assertEqual(result["status"], "COOLDOWN")
        self.assertEqual(self.read_state()["history"][0]["topic"], topic)
        self.assertTrue(any("cooldown" in r.lower() for r in result["reasoning"]))


# ---------------------------------------------------------------------------
# 4 - semantic duplicates
# ---------------------------------------------------------------------------
class SemanticDuplicateTests(TopicDiscoveryTestBase):
    def test_normalize_and_similarity_helpers(self):
        self.assertEqual(td.normalize_topic("  OpenAI's New Model — 2026!  "),
                         "openai s new model 2026")
        short = "Ukraine Rejects US Plan to Redraw Donbas Borders"
        long = short + " to Give Putin Symbolic Victory"
        self.assertGreaterEqual(td.topic_similarity(short, long), 0.75)
        self.assertEqual(td.topic_similarity("", "anything"), 0.0)
        self.assertAlmostEqual(td.topic_similarity(short, short), 1.0)

    def test_skips_semantic_duplicate(self):
        duplicate = "Ukraine Rejects US Plan to Redraw Donbas Borders"
        history_topic = duplicate + " to Give Putin Symbolic Victory"
        fresh = "OpenAI Announces New Reasoning Model With Improved Benchmark Results"
        self.write_trends([
            _trend(duplicate, published=NOW - timedelta(hours=2)),
            _trend(fresh, source="r/technology", published=NOW - timedelta(hours=1)),
        ])
        self.write_state(_seed_state(
            [_history_entry(history_topic, when=NOW - timedelta(hours=3))],
            last_niche="World News"))

        result = self.select()

        self.assertEqual(result["status"], "SELECTED")
        self.assertEqual(result["topic"], fresh)
        self.assertEqual(len(self.read_state()["history"]), 2)


# ---------------------------------------------------------------------------
# 5 - rotation
# ---------------------------------------------------------------------------
class RotationTests(TopicDiscoveryTestBase):
    def test_rotates_across_niches(self):
        a = "Apple launches new iPhone with faster chip"
        b = "OpenAI Announces New Reasoning Model With Improved Benchmark Results"
        self.write_trends([
            _trend(a, published=NOW - timedelta(hours=2)),
            _trend(b, source="r/technology", published=NOW - timedelta(hours=1)),
        ])

        first = self.select(now=NOW)
        second = self.select(now=NOW + timedelta(hours=1))

        self.assertEqual(first["status"], "SELECTED")
        self.assertEqual(second["status"], "SELECTED")
        self.assertNotEqual(first["topic"], second["topic"])
        self.assertNotEqual(first["niche"], second["niche"])
        state = self.read_state()
        self.assertEqual(len(state["history"]), 2)
        self.assertEqual(state["last_niche"], second["niche"])


# ---------------------------------------------------------------------------
# 6 - new development with fresh independent evidence
# ---------------------------------------------------------------------------
class NewDevelopmentTests(TopicDiscoveryTestBase):
    def test_recognizes_new_development(self):
        text = "OpenAI released a new reasoning model with independent benchmark confirmations."
        self.write_captured([_captured(
            text, captured=NOW - timedelta(hours=3),
            terms=["openai", "reasoning model"],
            evidence=_verified_evidence(confirmations=3, at=NOW - timedelta(hours=2)),
            candidate_id="cand_verified",
        )])

        result = self.select()

        self.assertEqual(result["status"], "DISCOVERED")
        self.assertIn("reasoning model", result["topic"].lower())
        self.assertTrue(result["provenance"]["is_new_development"])
        self.assertEqual(result["provenance"]["evidence"]["independent_direct_confirmations"], 3)
        self.assertTrue(any("fresh" in r.lower() for r in result["reasoning"]))

    def test_old_evidence_is_not_fresh(self):
        text = "OpenAI released a new reasoning model with independent benchmark confirmations."
        old = NOW - timedelta(days=60)
        self.write_captured([_captured(
            text, captured=old, terms=["openai", "reasoning model"],
            evidence=_verified_evidence(confirmations=3, at=old),
            candidate_id="cand_stale",
        )])

        result = self.select(env={"SOCIALAI_TOPIC_DISCOVERY_ENABLED": "0"})

        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")
        self.assertTrue(
            any("days old" in r.lower() for r in result["reasoning"])
        )


# ---------------------------------------------------------------------------
# 8 - exhaustion -> subtopic discovery
# ---------------------------------------------------------------------------
class ExhaustionDiscoveryTests(TopicDiscoveryTestBase):
    def test_exhaustion_discovers_subtopics(self):
        a = "Apple launches new iPhone with faster chip"
        b = "OpenAI Announces New Reasoning Model With Improved Benchmark Results"
        self.write_trends([_trend(a), _trend(b, source="r/technology")])
        self.write_research([_research("Why do photos look different on MacBook and iPhone displays?")])
        used = [a, b, "Why do photos look different on MacBook and iPhone displays?"]
        self.write_state(_seed_state(
            [_history_entry(t, when=NOW - timedelta(hours=2)) for t in used],
            last_niche="World News"))

        result = self.select()

        self.assertEqual(result["status"], "DISCOVERED")
        self.assertEqual(result["source"], "categories_discovery")
        self.assertEqual(result["provenance"]["source"], "categories_discovery")
        self.assertTrue(result["topic"])
        self.assertTrue(result["search_query"])
        self.assertIn("discover", " ".join(result["reasoning"]).lower())
        self.assertEqual(len(self.read_state()["history"]), 4)


# ---------------------------------------------------------------------------
# 9 - provenance
# ---------------------------------------------------------------------------
class RealPendingRecoveryTests(TopicDiscoveryTestBase):
    def test_interruption_between_pending_and_commit_recovers(self):
        self.write_trends([{
            "topic": "New AI model released today with benchmarks",
            "source": "r/technology", "published": _iso(NOW),
            "url": "https://example.org/a", "summary": "summary",
        }])
        real_write = td._write_state
        writes = {"count": 0}

        def failing_second_write(path, state):
            writes["count"] += 1
            if writes["count"] == 2:
                raise OSError("simulated interruption before final commit")
            return real_write(path, state)

        with mock.patch.object(td, "_write_state", failing_second_write):
            with self.assertRaises(OSError):
                self.select()
        pending = self.read_state().get("pending")
        self.assertTrue(pending and pending.get("topic"))
        recovered = self.select()
        self.assertTrue(recovered.get("recovered"))
        self.assertEqual(recovered["topic"], pending["topic"])
        self.assertEqual(len(self.read_state()["history"]), 1)


class TechAiNicheAlignmentTests(TopicDiscoveryTestBase):
    def _select_with_trend(self, topic, *, source="r/worldnews",
                           published=NOW - timedelta(days=1), **overrides):
        record = _trend(topic, source=source,
                        published=published or NOW - timedelta(days=1))
        if published is None:
            record["published"] = None
            record["collected_at"] = None
        record.update(overrides)
        self.write_trends([record])
        return self.select(env={
            "SOCIALAI_TOPIC_MAX_AGE_DAYS": "14",
            "SOCIALAI_TOPIC_DISCOVERY_ENABLED": "0",
        })

    def test_world_news_climate_topic_is_rejected(self):
        result = self._select_with_trend(
            "Climate crisis now a health emergency of ‘pandemic scale’, "
            "UN climate chief warns"
        )
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")
        self.assertIsNone(result.get("topic"))

    def test_discovered_topic_is_not_a_bare_niche_label(self):
        result = self.select(env={
            "SOCIALAI_TOPIC_MAX_AGE_DAYS": "14",
            "SOCIALAI_TOPIC_DISCOVERY_ENABLED": "1",
        })
        if result.get("status") == "DISCOVERED":
            self.assertNotIn(
                result["topic"], self.inventory()["niches"],
                "a bare niche label is not a fresh development",
            )
            self.assertIn(
                result["niche"], td._primary_niches(),
                "discovered topics must stay in the primary technology/AI niches",
            )

    def test_falklands_oil_project_headline_is_rejected(self):
        result = self._select_with_trend(
            "Falkland Islanders face ‘devastating consequences’ if "
            "Argentina blocks oil project, says UK."
        )
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")

    def test_generic_world_news_without_tech_connection_is_rejected(self):
        result = self._select_with_trend(
            "Election results announced in three countries"
        )
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")

    def test_ai_tech_topic_remains_eligible(self):
        result = self._select_with_trend(
            "NVIDIA unveils next-generation AI chips for data centers",
            source="r/technology",
        )
        self.assertEqual(result["status"], "SELECTED")
        self.assertIn("NVIDIA", result["topic"])

    def test_world_news_with_substantial_tech_connection_is_eligible(self):
        result = self._select_with_trend(
            "EU announces new AI chip export controls for semiconductors"
        )
        self.assertEqual(result["status"], "SELECTED")
        self.assertIn("AI chip", result["topic"])

    def test_stale_tech_topic_is_rejected(self):
        result = self._select_with_trend(
            "OpenAI releases new reasoning model with benchmarks",
            source="r/technology", published=NOW - timedelta(days=60),
        )
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")

    def test_undated_trend_is_rejected(self):
        result = self._select_with_trend(
            "Google Gemini update announced", source="r/technology",
            published=None,
        )
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")


class PublishedExclusionTests(TopicDiscoveryTestBase):
    def test_discovered_subtopics_skip_published_topics(self):
        published = [
            "quantum computing", "quantum physics",
            "quantum processor", "post quantum cryptography",
        ]
        self.write_published(published)
        result = self.select(now=NOW)
        self.assertIn(result["status"], {"DISCOVERED", "SELECTED",
                                        "NO_ELIGIBLE_TOPIC"})
        chosen = result.get("topic", "")
        for topic in published:
            self.assertLess(
                td.topic_similarity(chosen, topic),
                0.6,
                "published topic was rediscovered: %r" % chosen,
            )


class ProvenanceTests(TopicDiscoveryTestBase):
    def test_provenance_and_persistence(self):
        topic = "TSMC Reveals 2 Nanometer Semiconductor Process for AI Data Centers"
        self.write_trends([_trend(topic, source="r/technology", published=NOW - timedelta(hours=2))])

        result = self.select()

        for key in ("topic", "normalized_topic", "status", "niche", "source",
                    "selected_at", "search_query", "provenance", "reasoning", "scores"):
            self.assertIn(key, result)
        self.assertIsInstance(result["reasoning"], list)
        self.assertTrue(result["reasoning"])
        self.assertIsInstance(result["scores"], dict)
        for key in ("relevance", "freshness", "interest", "audience", "diversity", "coverage", "total"):
            self.assertIn(key, result["scores"])
        provenance = result["provenance"]
        for key in ("source", "source_files", "record_id"):
            self.assertIn(key, provenance)
        self.assertTrue(provenance["source_files"])
        self.assertTrue(any("latest_trends.json" in f for f in provenance["source_files"]))
        self.assertTrue(result["search_query"].strip())
        self.assertIn("-filter:retweets", result["search_query"])

        state = self.read_state()
        self.assertEqual(len(state["history"]), 1)
        self.assertEqual(state["history"][0]["topic"], topic)
        self.assertEqual(state["history"][0]["provenance"], provenance)
        self.assertEqual(state["last_result"]["topic"], topic)
        self.assertTrue(self.state_path.exists())


# ---------------------------------------------------------------------------
# 10 - NO_ELIGIBLE_TOPIC
# ---------------------------------------------------------------------------
class NoEligibleTopicTests(TopicDiscoveryTestBase):
    def test_no_eligible_topic(self):
        empty = {
            "niches": [], "subtopics": {}, "related_subjects": [], "phrases": [],
            "keywords": {}, "trends": [], "researched": [], "captured": [],
            "published": [], "counts": {}, "source_files": {}, "notes": [],
        }
        result = self.select(
            inventory=empty,
            env={"SOCIALAI_TOPIC_DISCOVERY_ENABLED": "0"},
        )
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")
        self.assertFalse(self.state_path.exists())


# ---------------------------------------------------------------------------
# 11 - interrupted recovery
# ---------------------------------------------------------------------------
class InterruptedRecoveryTests(TopicDiscoveryTestBase):
    def test_interrupted_pending_recovery(self):
        topic = "OpenAI Announces New Reasoning Model With Improved Benchmark Results"
        pending = _history_entry(topic, when=NOW - timedelta(minutes=2),
                                 niche="AI & Machine Learning", status="DISCOVERED")
        state = _seed_state([], last_niche=None, now=NOW)
        state["pending"] = pending
        self.write_state(state)

        result = self.select()

        self.assertEqual(result["topic"], topic)
        self.assertTrue(result.get("recovered"))
        self.assertEqual(result["status"], "DISCOVERED")
        final = self.read_state()
        self.assertIsNone(final["pending"])
        self.assertEqual(len(final["history"]), 1)
        self.assertEqual(final["history"][0]["topic"], topic)

    def test_corrupt_state_falls_back_to_backup(self):
        topic = "Ukraine Rejects US Plan to Redraw Donbas Borders"
        good = _seed_state([_history_entry(topic, when=NOW - timedelta(days=20))], now=NOW)
        backup = self.state_path.with_name(self.state_path.name + ".bak")
        backup.write_text(json.dumps(good, indent=2), encoding="utf-8")
        self.state_path.write_text('{"version": 1, "history": [ {"topic": "trunc', encoding="utf-8")
        self.write_trends([_trend("OpenAI Announces New Reasoning Model With Improved Benchmark Results",
                                  published=NOW - timedelta(hours=2))])

        result = self.select(now=NOW, env={"SOCIALAI_TOPIC_COOLDOWN_DAYS": "14"})

        self.assertIn(result["status"], td.VALID_STATUSES)
        self.assertTrue(any("backup" in r.lower() or "recover" in r.lower()
                            for r in result["reasoning"]))
        final = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertIsInstance(final, dict)
        self.assertIn("history", final)


# ---------------------------------------------------------------------------
# 12 - no repeat after restart (fresh loader each call)
# ---------------------------------------------------------------------------
class RestartStabilityTests(TopicDiscoveryTestBase):
    def test_no_repeat_after_restart(self):
        a = "Apple launches new iPhone with faster chip"
        b = "OpenAI Announces New Reasoning Model With Improved Benchmark Results"
        self.write_trends([
            _trend(a, source="r/worldnews", published=NOW - timedelta(hours=4)),
            _trend(b, source="r/technology", published=NOW - timedelta(hours=3)),
        ])

        first = td.select_topic(self.state_path, now=NOW, env={}, inventory=self.inventory())
        # Simulate a brand-new process: nothing is cached in the module.
        second = td.select_topic(
            self.state_path, now=NOW + timedelta(minutes=1), env={},
            inventory=td.build_inventory(self.root),
        )

        self.assertNotEqual(first["topic"], second["topic"])
        self.assertEqual(
            td.normalize_topic(first["topic"]),
            self.read_state()["history"][0]["normalized_topic"],
        )
        self.assertEqual(len(self.read_state()["history"]), 2)
        self.assertIn(second["status"], {"SELECTED", "RESEARCHED", "DISCOVERED"})

    def test_exact_topic_is_eligible_again_after_cooldown_expires(self):
        topic = "TSMC begins volume production of 2 nanometer chips"
        self.write_trends([
            _trend(topic, source="r/technology",
                   published=NOW - timedelta(days=10))
        ])
        self.write_state(_seed_state(
            [_history_entry(topic, when=NOW - timedelta(days=20))], now=NOW))

        result = self.select(now=NOW, env={"SOCIALAI_TOPIC_COOLDOWN_DAYS": "14"})

        self.assertEqual(result["status"], "SELECTED")
        self.assertEqual(result["topic"], topic)
        self.assertFalse(result["provenance"]["is_new_development"])


# ---------------------------------------------------------------------------
# 13 - pre-selection evidence / binding eligibility filter
# ---------------------------------------------------------------------------
def _dated_source(host, days_ago=1, *, page=True, path=None,
                  publisher_domain=None):
    """A CURRENT, independent, full-page source (mirrors the verifier gates)."""
    slug = path or host.replace(".", "-")
    source = {
        "url": "https://%s/article-%s" % (host, slug),
        "title": "Independent report on the named subject",
        "date_published": _iso(NOW - timedelta(days=days_ago)),
        "freshness": "CURRENT",
        "page_text": ("Readable full-page comparative evidence with measured "
                      "benchmarks and scoring criteria." if page else ""),
        "search_snippet": "snippet only",
    }
    if publisher_domain is not None:
        source["publisher_domain"] = publisher_domain
    return source


def _eligible_report(topic, *, candidate_id="cand_eligible", sources=None,
                     summary=None, completed=None, status="completed"):
    """A research report that satisfies the evidence gates by construction."""
    completed = completed or NOW - timedelta(days=2)
    report = {
        "topic": topic,
        "status": status,
        "research_completed_at": completed.strftime("%Y-%m-%d %H:%M:%S"),
        "report": {
            "topic": topic,
            "summary": summary or (
                "Measured benchmark scores and defined scoring criteria were "
                "reported across independent comparative datasets."),
            "sources_used": [],
        },
        "sources": sources if sources is not None else [
            _dated_source("alpha.example", 1),
            _dated_source("beta.example", 2),
            _dated_source("gamma.example", 3),
        ],
    }
    if candidate_id is not None:
        report["candidate_id"] = candidate_id
    return report


def _bound_captured(candidate_id, report_path, *, publisher_domain=None,
                    post_url=None):
    """Stored candidate that binds a report but is excluded from selection."""
    record = {
        "author": "@bound",
        "text": "Synthetic bound candidate post (not itself a topic).",
        "categories": {"AI & Machine Learning": 1},
        "matched_terms": ["ai"],
        "captured_at": _iso(NOW - timedelta(days=2)),
        "ai_review_status": "REJECTED",  # skipped as a candidate; kept for binding
        "candidate_id": candidate_id,
        "research_report": str(report_path),
    }
    if publisher_domain is not None:
        record["publisher_domain"] = publisher_domain
    if post_url is not None:
        record["post_url"] = post_url
    return record


def _ai_tools_report():
    """Structural replica of the failed research_1794561600386695184.json."""
    topic = ("The 10 most powerful AI tools in the world, all right here:\n"
             "- Claude (excels at analysis and coding)\n"
             "- ChatGPT (gets tasks done and generates images)")
    summary = (
        "Independent guides categorize popular platforms rather than "
        "unsupported claims of absolute global power.\n"
        "UNCERTAINTIES:\n"
        "- The supplied evidence lacks metrics to confirm the most powerful "
        "AI tools globally.\n"
        "- Subjective rankings and labels of power lack objective "
        "verification across independent comparative datasets."
    )
    urls = [
        "https://axis-intelligence.example/best-ai-tools-2025/",
        "https://blog.promptmakers.example/best-ai-tools-2025-comparison/",
        "https://productivityvision.example/top-10-ai-tools-2025/",
        "https://comparebestai.example/top-50-ai-tools-2025",
    ]
    return {
        # NOTE: no top-level candidate_id -> binding impossible.
        "topic": topic,
        "status": "completed",
        "research_completed_at": "2026-11-13 15:20:00",
        "report": {"topic": topic, "summary": summary, "sources_used": urls},
        # NOTE: all four sources lack date_published/date_modified -> DATE_UNKNOWN.
        "sources": [
            {"title": "Best AI tools", "url": url,
             "search_snippet": "snippet", "page_text": "List of tools."}
            for url in urls
        ],
    }


class EvidenceEligibilityTests(TopicDiscoveryTestBase):
    """Pre-selection evidence/binding gate applied to every candidate source."""

    NO_DISCOVERY = {"SOCIALAI_TOPIC_DISCOVERY_ENABLED": "0"}

    def _select_no_discovery(self, inventory=None):
        return self.select(
            env=dict(self.NO_DISCOVERY),
            inventory=inventory,
        )

    # -- exact failure ---------------------------------------------------
    def test_ai_tools_report_is_rejected(self):
        path = self.write_research([_ai_tools_report()])[0]
        self.write_captured([_bound_captured("cand_eligible", path)])
        result = self._select_no_discovery()
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")
        self.assertFalse(result.get("topic"))
        self.assertFalse(self.state_path.exists())
        joined = " ".join(result["reasoning"]).lower()
        self.assertTrue(any(word in joined for word in ("candidate_id", "current")),
                        joined)

    # -- boundary: valid dated sources accepted -------------------------
    def test_valid_dated_sources_accepted(self):
        topic = "TSMC begins volume production of 2 nanometer chips"
        path = self.write_research([_eligible_report(topic)])[0]
        self.write_captured([_bound_captured("cand_eligible", path)])
        result = self._select_no_discovery()
        self.assertEqual(result["status"], "RESEARCHED")
        self.assertEqual(result["topic"], topic)
        self.assertTrue(self.state_path.exists())

    # -- boundary: BACKGROUND rejected ----------------------------------
    def test_background_sources_rejected(self):
        topic = "TSMC begins volume production of 2 nanometer chips"
        sources = [_dated_source("alpha.example", 60),
                   _dated_source("beta.example", 61)]
        path = self.write_research([_eligible_report(topic, sources=sources)])[0]
        self.write_captured([_bound_captured("cand_eligible", path)])
        result = self._select_no_discovery()
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")
        self.assertTrue(any("CURRENT" in r for r in result["reasoning"]))

    # -- boundary: DATE_UNKNOWN rejected --------------------------------
    def test_date_unknown_sources_rejected(self):
        topic = "TSMC begins volume production of 2 nanometer chips"
        sources = [
            {"url": "https://alpha.example/a", "page_text": "full page evidence"},
            {"url": "https://beta.example/b", "page_text": "full page evidence"},
        ]
        path = self.write_research([_eligible_report(topic, sources=sources)])[0]
        self.write_captured([_bound_captured("cand_eligible", path)])
        result = self._select_no_discovery()
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")
        self.assertTrue(any("CURRENT" in r for r in result["reasoning"]))

    # -- boundary: missing candidate_id rejected ------------------------
    def test_unbound_standalone_report_is_not_admitted(self):
        topic = "TSMC begins volume production of 2 nanometer chips"
        self.write_research([_eligible_report(topic, candidate_id=None)])
        inventory = self.inventory()
        self.assertEqual(inventory["researched"], [])
        result = self._select_no_discovery(inventory=inventory)
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")
        self.assertIsNone(result.get("topic"))

    # -- boundary: distinct hosts AND pages required --------------------
    def test_same_host_sources_rejected(self):
        topic = "TSMC begins volume production of 2 nanometer chips"
        sources = [_dated_source("same.example", 1, path="a"),
                   _dated_source("same.example", 2, path="b")]
        path = self.write_research([_eligible_report(topic, sources=sources)])[0]
        self.write_captured([_bound_captured("cand_eligible", path)])
        result = self._select_no_discovery()
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")
        self.assertTrue(any("distinct host" in r.lower() for r in result["reasoning"]))

    def test_same_registrable_publisher_subdomains_rejected(self):
        topic = "TSMC begins volume production of 2 nanometer chips"
        sources = [_dated_source("news.alpha.example", 1, path="a"),
                   _dated_source("docs.alpha.example", 2, path="b")]
        path = self.write_research([_eligible_report(topic, sources=sources)])[0]
        self.write_captured([_bound_captured("cand_eligible", path)])
        result = self._select_no_discovery()
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")
        self.assertTrue(any(
            "publisher" in r.lower() or "distinct host" in r.lower()
            for r in result["reasoning"]
        ))

    def test_captured_publisher_domain_is_excluded(self):
        topic = "TSMC begins volume production of 2 nanometer chips"
        sources = [_dated_source("alpha.example", 1),
                   _dated_source("beta.example", 2)]
        path = self.write_research([_eligible_report(topic, sources=sources)])[0]
        self.write_captured([_bound_captured(
            "cand_eligible", path, publisher_domain="alpha.example")])
        result = self._select_no_discovery()
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")

    def test_captured_platform_domain_is_excluded(self):
        topic = "TSMC begins volume production of 2 nanometer chips"
        sources = [_dated_source("x.com", 1, path="status/1"),
                   _dated_source("beta.example", 2)]
        path = self.write_research([_eligible_report(topic, sources=sources)])[0]
        self.write_captured([_bound_captured(
            "cand_eligible", path,
            post_url="https://x.com/example/status/123")])
        result = self._select_no_discovery()
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")

    # -- boundary: superlative without measurable criteria rejected -----
    def test_superlative_without_measurable_criteria_rejected(self):
        topic = "The 10 most powerful AI tools in the world"
        report = _eligible_report(
            topic, summary="Subjective rankings lack objective verification.")
        path = self.write_research([report])[0]
        self.write_captured([_bound_captured("cand_eligible", path)])
        result = self._select_no_discovery()
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")
        self.assertTrue(any("superlative" in r.lower() for r in result["reasoning"]))

    # -- boundary: continue to the next eligible candidate --------------
    def test_continues_to_next_eligible_candidate(self):
        bad_topic = "Broken unverifiable list of the best tools everywhere"
        bad = _eligible_report(
            bad_topic, candidate_id=None,
            completed=NOW - timedelta(hours=1),
            sources=[_dated_source("src%d.example" % i, 1) for i in range(5)])
        good_topic = "TSMC begins volume production of 2 nanometer chips"
        good = _eligible_report(
            good_topic, candidate_id="cand_good",
            completed=NOW - timedelta(days=6),
            sources=[_dated_source("alpha.example", 1),
                     _dated_source("beta.example", 2)])
        good_path = self.write_research([bad, good])[1]
        self.write_captured([_bound_captured("cand_good", good_path)])

        result = self._select_no_discovery()

        self.assertEqual(result["status"], "RESEARCHED")
        self.assertEqual(result["topic"], good_topic,
                         "ineligible higher-scoring report must be skipped")
        self.assertEqual(len(self.inventory()["researched"]), 1)

    # -- boundary: all rejected -> NO_ELIGIBLE_TOPIC --------------------
    def test_all_rejected_returns_no_eligible_topic(self):
        path = self.write_research([_ai_tools_report()])[0]
        self.write_captured([_bound_captured("cand_eligible", path)])
        result = self._select_no_discovery()
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")
        self.assertIsNone(result["topic"])
        self.assertEqual(len(result["blocked_candidates"]), 1)
        self.assertFalse(self.state_path.exists())

    # -- boundary: captured post with a failing stored verdict ----------
    def test_contradicted_evidence_captured_rejected(self):
        record = _captured(
            "New AI model released with independent confirmations",
            captured=NOW - timedelta(hours=2),
            evidence={"verdict": "CONTRADICTED",
                      "independent_direct_confirmations": 0,
                      "verified_at": _iso(NOW - timedelta(hours=1)),
                      "source_assessments": []},
            candidate_id="cand_contradicted",
        )
        self.write_captured([record])
        result = self._select_no_discovery()
        self.assertEqual(result["status"], "NO_ELIGIBLE_TOPIC")

    # -- boundary: discovered subtopics need new-development evidence ---
    def test_discovered_new_development_requires_evidence(self):
        config = td._Config({})
        candidate = {
            "topic": "A brand new AI breakthrough",
            "normalized": td.normalize_topic("A brand new AI breakthrough"),
            "niche": "AI & Machine Learning", "hits": ["ai"],
            "source": "categories_discovery", "kind": "discovered",
            "new_development": True, "evidence": {}, "record": {},
            "date": NOW,
            "provenance": {"source": "categories_discovery", "source_files": [],
                           "record_id": "discovered::1"},
        }
        ok, reason = td._evidence_eligible(candidate, NOW, config, {"captured": []})
        self.assertFalse(ok)
        self.assertTrue(reason)

        verified = _verified_evidence(confirmations=3, at=NOW - timedelta(hours=2))
        verified["evidence_date"] = _iso(NOW - timedelta(hours=2))
        candidate["evidence"] = verified
        ok, reason = td._evidence_eligible(candidate, NOW, config, {"captured": []})
        self.assertTrue(ok, reason)


if __name__ == "__main__":
    unittest.main(verbosity=2)
