"""Tests for external fresh technology/AI topic discovery (TDD first)."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import topic_discovery as td
import fresh_topic_discovery as ftd

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)


def result(title, url):
    return {"title": title, "url": url, "snippet": "search snippet only"}


def page(title, text, published):
    return {
        "title": title,
        "url": "https://example.org/article",
        "text": text,
        "date_published": published.isoformat() if published else None,
        "date_modified": None,
    }


class FeedSourceTests(unittest.TestCase):
    RSS = """<?xml version="1.0"?><rss version="2.0"><channel>
      <item><title>OpenAI releases new reasoning model</title>
      <link>https://openai.example/new</link>
      <pubDate>Tue, 24 Nov 2026 08:00:00 GMT</pubDate>
      <description>snippet only</description></item></channel></rss>"""

    ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
      <entry><title>NVIDIA AI chips announced</title>
      <link href="https://nvidia.example/chips"/>
      <updated>2026-11-23T10:00:00Z</updated>
      <summary>snippet only</summary></entry></feed>"""

    def test_rss_parsing_with_publication_date(self):
        import fresh_source_registry as registry
        items = registry.parse_feed(self.RSS)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "OpenAI releases new reasoning model")
        self.assertEqual(items[0]["url"], "https://openai.example/new")
        self.assertIn("2026", items[0]["published"])

    def test_atom_parsing_with_publication_date(self):
        import fresh_source_registry as registry
        items = registry.parse_feed(self.ATOM)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["url"], "https://nvidia.example/chips")
        self.assertIn("2026", items[0]["published"])

    def test_registry_is_extensible_without_hardcoded_company_limit(self):
        import fresh_source_registry as registry
        env = {
            "SOCIALAI_DISCOVERY_SOURCES":
                "Custom Lab|https://lab.example/feed.xml|rss|Lab News"
        }
        sources = registry.sources(env)
        self.assertTrue(any(s["name"] == "Custom Lab" for s in sources))


class FreshTopicDiscoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "output" / "trends").mkdir(parents=True)
        self.path = self.root / "output" / "trends" / "fresh_topics.json"
        self.env = {"SOCIALAI_TOPIC_MAX_AGE_DAYS": "14"}
        self.tech_text = (
            "The company announced a new AI model today with improved "
            "reasoning benchmarks. Official documentation describes the "
            "release and independent reporting confirms the announced "
            "capabilities and availability for developers worldwide."
        )

    def run_discovery(self, results, pages=None, now=NOW):
        return ftd.discover(
            root=self.root, now=now, env=self.env,
            search_fn=lambda query, limit: list(results),
            read_fn=lambda url, topic=None: (pages or {}).get(url),
        )

    def test_fresh_tech_topic_accepted(self):
        r = result("OpenAI releases new reasoning model", "https://openai.example/new")
        out = self.run_discovery(
            [r], {r["url"]: page(r["title"], self.tech_text, NOW - timedelta(days=2))}
        )
        self.assertEqual(out["status"], "DISCOVERED")
        self.assertEqual(len(out["topics"]), 1)
        stored = json.loads(self.path.read_text())
        self.assertEqual(len(stored), 1)
        self.assertTrue(stored[0]["url"])
        self.assertTrue(stored[0]["date_published"])
        self.assertTrue(stored[0]["publisher_domain"])

    def test_ai_development_accepted(self):
        r = result("Google Gemini update adds new capabilities", "https://blog.google/gemini")
        out = self.run_discovery(
            [r], {r["url"]: page(r["title"], self.tech_text, NOW - timedelta(days=1))}
        )
        self.assertEqual(out["status"], "DISCOVERED")
        self.assertIn("gemini", out["topics"][0]["topic"].lower())

    def test_undated_source_rejected(self):
        r = result("NVIDIA AI chips announced", "https://nvidia.example/chips")
        out = self.run_discovery(
            [r], {r["url"]: page(r["title"], self.tech_text, None)}
        )
        self.assertEqual(out["status"], "NO_ELIGIBLE_TOPIC")
        self.assertTrue(any("date" in x.lower() for x in out["rejected"]))

    def test_stale_source_rejected(self):
        r = result("NVIDIA AI chips announced", "https://nvidia.example/chips")
        out = self.run_discovery(
            [r], {r["url"]: page(r["title"], self.tech_text,
                                  NOW - timedelta(days=60))}
        )
        self.assertEqual(out["status"], "NO_ELIGIBLE_TOPIC")
        self.assertTrue(any("stale" in x.lower() for x in out["rejected"]))

    def test_irrelevant_general_news_rejected(self):
        r = result("Election results announced in three countries", "https://news.example/election")
        text = ("Voters elected new representatives in three countries today "
                "after a long campaign. Officials confirmed the results and "
                "independent observers described the election process.")
        out = self.run_discovery(
            [r], {r["url"]: page(r["title"], text, NOW - timedelta(days=1))}
        )
        self.assertEqual(out["status"], "NO_ELIGIBLE_TOPIC")

    def test_generic_category_without_development_rejected(self):
        r = result("Technology News", "https://tech.example/category")
        out = self.run_discovery(
            [r], {r["url"]: page(r["title"], self.tech_text,
                                  NOW - timedelta(days=1))}
        )
        self.assertEqual(out["status"], "NO_ELIGIBLE_TOPIC")

    def test_guide_or_reference_page_rejected(self):
        r = result("Vulnerability Disclosure: VDP, CVD, security.txt — CASRAI",
                   "https://casrai.org/guides/vulnerability-disclosure")
        out = self.run_discovery(
            [r], {r["url"]: page(r["title"], self.tech_text,
                                  NOW - timedelta(days=2))}
        )
        self.assertEqual(out["status"], "NO_ELIGIBLE_TOPIC")

    def test_missing_page_evidence_rejected(self):
        r = result("OpenAI releases new reasoning model", "https://openai.example/new")
        out = self.run_discovery([r], {})
        self.assertEqual(out["status"], "NO_ELIGIBLE_TOPIC")
        self.assertTrue(any("evidence" in x.lower() for x in out["rejected"]))

    def test_duplicate_topic_rejected(self):
        r = result("OpenAI releases new reasoning model", "https://openai.example/new")
        args = dict(results=[r], pages={r["url"]: page(
            r["title"], self.tech_text, NOW - timedelta(days=2))})
        first = self.run_discovery(**args)
        self.assertEqual(first["status"], "DISCOVERED")
        second = self.run_discovery(**args)
        self.assertEqual(second["status"], "NO_ELIGIBLE_TOPIC")
        self.assertEqual(len(json.loads(self.path.read_text())), 1)

    def test_restart_persistence_keeps_existing_records(self):
        r = result("Apple announces new iPhone chip", "https://apple.example/iphone")
        self.run_discovery(
            [r], {r["url"]: page(r["title"], self.tech_text,
                                  NOW - timedelta(days=1))}
        )
        stored = json.loads(self.path.read_text())
        self.assertEqual(len(stored), 1)
        self.assertTrue(stored[0]["discovered_at"])

    def test_empty_results_returns_no_eligible_topic(self):
        out = self.run_discovery([], {})
        self.assertEqual(out["status"], "NO_ELIGIBLE_TOPIC")
        self.assertFalse(self.path.exists())

    def _feed_item(self, title, url, published):
        return [{"title": title, "url": url, "published": published}]

    def test_rate_limited_search_falls_back_to_feed(self):
        r = {"title": "OpenAI releases new reasoning model",
             "url": "https://openai.example/new"}
        source = {"name": "Official AI Newsroom", "url": "https://ai.example/feed",
                  "kind": "rss", "publisher": "AI Lab"}
        out = ftd.discover(
            root=self.root, now=NOW, env=self.env,
            search_fn=lambda q, limit: (_ for _ in ()).throw(
                RuntimeError("HTTP 429 rate limit")),
            read_fn=lambda url, topic=None: page(
                r["title"], self.tech_text, NOW - timedelta(days=1)),
            sources=[source],
            feed_fn=lambda s: (
                self._feed_item(r["title"], r["url"], "2026-11-23"),
                {"name": s["name"], "url": s["url"], "status": "ok", "count": 1},
            ),
            sleep_fn=lambda _seconds: None,
        )
        self.assertEqual(out["status"], "DISCOVERED")
        self.assertEqual(len(out["topics"]), 1)
        health = {h["name"]: h["status"] for h in out["source_health"]}
        self.assertEqual(health["ddg_search"], "rate_limited")
        self.assertEqual(health["Official AI Newsroom"], "ok")

    def test_all_sources_unavailable_is_incomplete_not_no_topic(self):
        out = ftd.discover(
            root=self.root, now=NOW, env=self.env,
            search_fn=lambda q, limit: (_ for _ in ()).throw(
                RuntimeError("connection error")),
            read_fn=lambda url, topic=None: None,
            sources=[{"name": "Broken Feed", "url": "https://x.example/feed"}],
            feed_fn=lambda s: ([], {"name": s["name"], "url": s["url"],
                                    "status": "unavailable", "count": 0}),
            sleep_fn=lambda _seconds: None,
        )
        self.assertEqual(out["status"], "DISCOVERY_INCOMPLETE")
        self.assertFalse(self.path.exists())

    def test_feed_summary_alone_is_not_article_evidence(self):
        source = {"name": "Feed", "url": "https://x.example/feed"}
        out = ftd.discover(
            root=self.root, now=NOW, env=self.env,
            search_fn=lambda q, limit: [],
            read_fn=lambda url, topic=None: None,
            sources=[source],
            feed_fn=lambda s: (
                self._feed_item("OpenAI releases new model", "https://x.example/a",
                                "2026-11-23"),
                {"name": s["name"], "url": s["url"], "status": "ok", "count": 1},
            ),
            sleep_fn=lambda _seconds: None,
        )
        self.assertEqual(out["status"], "NO_ELIGIBLE_TOPIC")
        self.assertTrue(any("evidence" in x.lower() for x in out["rejected"]))

    def test_feed_item_caps_bound_full_page_reads(self):
        reads = []
        items = [
            {"title": f"AI model release number {i}",
             "url": f"https://ai.example/{i}", "published": "2026-11-23"}
            for i in range(5)
        ]
        source = {"name": "Capped Feed", "url": "https://ai.example/feed"}
        ftd.discover(
            root=self.root, now=NOW, env=self.env,
            search_fn=lambda q, limit: [],
            read_fn=lambda url, topic=None: reads.append(url),
            sources=[source],
            feed_fn=lambda s: (
                items, {"name": s["name"], "url": s["url"],
                        "status": "ok", "count": len(items)}
            ),
            sleep_fn=lambda _seconds: None,
            max_feed_items_per_source=1, max_feed_items_total=2,
        )
        self.assertEqual(len(reads), 1)

    def test_empty_feeds_and_search_is_no_eligible_topic(self):
        out = ftd.discover(
            root=self.root, now=NOW, env=self.env,
            search_fn=lambda q, limit: [],
            read_fn=lambda url, topic=None: None,
            sources=[{"name": "Empty Feed", "url": "https://x.example/feed"}],
            feed_fn=lambda s: ([], {"name": s["name"], "url": s["url"],
                                    "status": "empty", "count": 0}),
            sleep_fn=lambda _seconds: None,
        )
        self.assertEqual(out["status"], "NO_ELIGIBLE_TOPIC")

    def test_inventory_includes_fresh_topics(self):
        r = result("OpenAI releases new reasoning model", "https://openai.example/new")
        self.run_discovery(
            [r], {r["url"]: page(r["title"], self.tech_text,
                                  NOW - timedelta(days=2))}
        )
        inventory = td.build_inventory(self.root)
        self.assertTrue(any(
            "fresh_topics" in str(item.get("source_file", ""))
            for item in inventory["trends"]
        ))


if __name__ == "__main__":
    unittest.main()
