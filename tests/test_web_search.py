"""DuckDuckGo challenge detection in web_search (mocked transport only)."""
import unittest
from unittest import mock

import fresh_source_registry
from research import web_search


class _FakeResponse:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        return None


DDG_HTML = """
<html><body>
  <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fai-news">Example AI News</a>
  <a class="result__snippet">Something happened in AI today.</a>
</body></html>
"""

CHALLENGE_HTML = """
<html><body>Unfortunately, bots use DuckDuckGo too. Please complete
the following challenge to confirm this search was made by a human.
Select all squares containing a duck:</body></html>
"""


class DuckDuckGoChallengeTests(unittest.TestCase):
    def setUp(self):
        for target in ("_search_feed_fallback", "_search_ddgs"):
            patcher = mock.patch.object(web_search, target, return_value=[])
            patcher.start()
            self.addCleanup(patcher.stop)
    def test_http200_results_still_parse(self):
        fake = _FakeResponse(DDG_HTML, status_code=200)
        with mock.patch.object(web_search, "_get_with_retries", return_value=fake):
            results = web_search.search_web("ai news")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["title"], "Example AI News")
        self.assertEqual(results[0]["url"], "https://example.com/ai-news")

    def test_http202_challenge_raises_rate_limit(self):
        fake = _FakeResponse(CHALLENGE_HTML, status_code=202)
        with mock.patch.object(web_search, "_get_with_retries", return_value=fake):
            with self.assertRaisesRegex(RuntimeError, "rate limit"):
                web_search.search_web("ai news")

    def test_challenge_markers_raise_even_on_http200(self):
        fake = _FakeResponse(CHALLENGE_HTML, status_code=200)
        with mock.patch.object(web_search, "_get_with_retries", return_value=fake):
            with self.assertRaisesRegex(RuntimeError, "rate limit"):
                web_search.search_web("ai news")


BING_RSS = """
<rss version="2.0"><channel>
<item><title>Bing AI News</title><link>https://example.com/bing-ai</link>
<description>Snippet here.</description>
<pubDate>Mon, 08 Dec 2026 10:00:00 GMT</pubDate></item>
</channel></rss>
"""


class BingFallbackTests(unittest.TestCase):
    def setUp(self):
        for target in ("_search_feed_fallback", "_search_ddgs"):
            patcher = mock.patch.object(web_search, target, return_value=[])
            patcher.start()
            self.addCleanup(patcher.stop)
    def _routing_fake(self, ddg_response):
        def fake(url, **kwargs):
            if "bing.com" in url:
                return _FakeResponse(BING_RSS, status_code=200)
            return ddg_response

        return fake

    def test_ddg_challenge_falls_back_to_bing_rss(self):
        fake = _FakeResponse(CHALLENGE_HTML, status_code=202)
        with mock.patch.object(
                web_search, "_get_with_retries",
                side_effect=self._routing_fake(fake)):
            results = web_search.search_web("ai news")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["title"], "Bing AI News")
        self.assertEqual(results[0]["url"], "https://example.com/bing-ai")
        self.assertNotIn("_published", results[0])

    def test_ddg_empty_success_does_not_fall_back(self):
        # A legitimately empty DDG response (no challenge/error) is returned
        # as-is; fallbacks only engage on primary failure.
        fake = _FakeResponse("<html><body>No results.</body></html>", status_code=200)
        with mock.patch.object(
                web_search, "_get_with_retries",
                side_effect=self._routing_fake(fake)), \
             mock.patch.object(
                 web_search, "_search_bing_rss",
                 side_effect=AssertionError("bing must not be called")):
            results = web_search.search_web("ai news")
        self.assertEqual(results, [])

    def test_both_providers_empty_raises_primary_error(self):
        def fake(url, **kwargs):
            if "bing.com" in url:
                return _FakeResponse("<rss><channel></channel></rss>", status_code=200)
            return _FakeResponse(CHALLENGE_HTML, status_code=202)

        with mock.patch.object(web_search, "_get_with_retries", side_effect=fake):
            with self.assertRaisesRegex(RuntimeError, "rate limit"):
                web_search.search_web("ai news")


class DDGSProviderTests(unittest.TestCase):
    def _fake_ddgs_module(self):
        import types

        class _FakeDDGS:
            def __init__(self, timeout=None):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def text(self, query, max_results=5):
                return [{
                    "title": "pydantic-ai 2.76.0 on Python PyPI",
                    "href": "https://pypi.org/project/pydantic-ai/",
                    "body": "Release notes and project links.",
                }]

        module = types.ModuleType("ddgs")
        module.DDGS = _FakeDDGS
        return module

    def test_ddgs_provider_maps_results(self):
        import sys

        with mock.patch.dict(sys.modules, {"ddgs": self._fake_ddgs_module()}):
            results = web_search._search_ddgs("pydantic ai 2.76.0", 5)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["url"], "https://pypi.org/project/pydantic-ai/")
        self.assertEqual(results[0]["snippet"], "Release notes and project links.")

    def test_ddgs_fallback_used_when_ddg_challenged(self):
        fake = _FakeResponse(CHALLENGE_HTML, status_code=202)
        with mock.patch.object(
                web_search, "_get_with_retries", return_value=fake), \
             mock.patch.object(
                 web_search, "_search_ddgs",
                 return_value=[{
                     "title": "pydantic-ai 2.76.0 on Python PyPI",
                     "url": "https://pypi.org/project/pydantic-ai/",
                     "snippet": "Release notes.",
                 }]), \
             mock.patch.object(web_search, "_search_feed_fallback", return_value=[]):
            results = web_search.search_web("pydantic ai 2.76.0 release")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["url"], "https://pypi.org/project/pydantic-ai/")


class FeedFallbackTests(unittest.TestCase):
    def test_feed_fallback_scores_and_filters_items(self):
        items = [
            {
                "title": "SpaceX-inspired heat pump startup raises $320M to cool data centers",
                "url": "https://example.com/karman",
                "summary": "Karman Industries heat pump data center cooling Series B",
                "published": "Thu, 11 Dec 2026 10:00:00 GMT",
            },
            {
                "title": "Motorcycle repair shop opens",
                "url": "https://example.com/motorcycles",
                "summary": "Local repair services",
                "published": "Thu, 11 Dec 2026 10:00:00 GMT",
            },
        ]
        with mock.patch.object(
                fresh_source_registry, "sources",
                return_value=[{"name": "TechCrunch", "url": "https://example.com/feed.xml"}]), \
             mock.patch.object(
                 fresh_source_registry, "fetch_feed",
                 return_value=(items, {"status": "ok"})):
            results = web_search._search_feed_fallback(
                "Karman heat pump data center cooling", 5
            )
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["url"], "https://example.com/karman")

    def test_ddg_challenge_merges_feed_and_bing_fallbacks(self):
        feed_result = [{
            "title": "Karman heat pump", "url": "https://example.com/karman",
            "snippet": "Series B",
        }]
        bing_result = [{
            "title": "Karman funding coverage", "url": "https://example.com/karman-2",
            "snippet": "International coverage",
        }]
        fake = _FakeResponse(CHALLENGE_HTML, status_code=202)
        with mock.patch.object(web_search, "_get_with_retries", return_value=fake), \
             mock.patch.object(
                 web_search, "_search_feed_fallback", return_value=list(feed_result)), \
             mock.patch.object(
                 web_search, "_search_bing_rss", return_value=list(bing_result)):
            results = web_search.search_web("Karman heat pump cooling")
        self.assertEqual([r["url"] for r in results],
                         ["https://example.com/karman", "https://example.com/karman-2"])


if __name__ == "__main__":
    unittest.main()
