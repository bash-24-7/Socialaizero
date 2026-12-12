"""Focused regressions for the publisher-provenance trust boundary.

The tests use synthetic records only. They make no network, device, research,
publishing, supervisor, or production-output calls.
"""

import hashlib
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import candidate_store
import post_detector as pd
from research import evidence_verifier as ev


def _current_source(url, *, publisher_domain=None, path=None):
    source = {
        "url": url,
        "title": "Synthetic independent report",
        "date_published": (date.today() - timedelta(days=1)).isoformat(),
        "page_text": "A readable full page with evidence about the claim.",
    }
    if path:
        source["url"] = f"{url.rstrip('/')}/{path}"
    if publisher_domain is not None:
        source["publisher_domain"] = publisher_domain
    return source


def _direct_result(source_count):
    classifications = ["DIRECT_CONFIRMATION"] * source_count
    return {
        "verdict": "VERIFIED_FOR_CONTENT",
        "exact_subject_identified": True,
        "independent_direct_confirmations": source_count,
        "original_claim_sources": 0,
        "related_but_not_confirming_sources": 0,
        "unrelated_sources": 0,
        "contradictory_sources": 0,
        "source_assessments": [
            {
                "source_number": number,
                "classification": "DIRECT_CONFIRMATION",
                "reason": "Synthetic classification.",
            }
            for number in range(1, source_count + 1)
        ],
        "central_claim_supported": True,
        "unsupported_central_claims": [],
        "unsupported_claims": [],
        "evidence_gaps": [],
        "reason": "Synthetic result.",
    }


class SourcePublisherProvenanceTests(unittest.TestCase):
    def test_explicit_publisher_spoof_is_rejected_before_gemini(self):
        source = _current_source(
            "https://alpha.example/report",
            publisher_domain="beta.example",
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            post = {
                "candidate_id": "cand_spoof",
                "author": "@alice",
                "text": "A claim.",
            }
            claim_digest = candidate_store.candidate_claim_sha256(post)
            post["candidate_claim_sha256"] = claim_digest
            research = {
                "candidate_id": "cand_spoof",
                "candidate_claim_sha256": claim_digest,
                "status": "completed",
                "report": {"summary": "Synthetic summary."},
                "sources": [source],
            }
            report_path = Path(temp_dir) / "research.json"
            report_bytes = json.dumps(research).encode("utf-8")
            report_path.write_bytes(report_bytes)
            post["research_report"] = str(report_path)
            post["research_report_sha256"] = hashlib.sha256(
                report_bytes
            ).hexdigest()

            with mock.patch.object(ev, "ask_gemini") as ask_gemini:
                with self.assertRaisesRegex(ValueError, "does not match"):
                    ev.verify_research_data(post, research)
                ask_gemini.assert_not_called()

        with self.assertRaisesRegex(ValueError, "does not match"):
            ev.validate_result(_direct_result(1), [source])

    def test_malformed_explicit_publisher_metadata_fails_closed(self):
        source = _current_source(
            "https://alpha.example/report",
            publisher_domain="not a publisher domain",
        )
        post = {
            "candidate_id": "cand_malformed",
            "author": "@alice",
            "text": "A claim.",
        }
        claim_digest = candidate_store.candidate_claim_sha256(post)
        post["candidate_claim_sha256"] = claim_digest
        with self.assertRaisesRegex(ValueError, "malformed publisher_domain"):
            ev._validate_research_for_candidate(
                post,
                {
                    "candidate_id": "cand_malformed",
                    "candidate_claim_sha256": claim_digest,
                    "status": "completed",
                    "report": {"summary": "Synthetic summary."},
                    "sources": [source],
                },
            )

    def test_matching_explicit_metadata_is_accepted_but_url_is_authoritative(self):
        source = _current_source(
            "https://news.alpha.example/report",
            publisher_domain="alpha.example",
        )
        self.assertEqual(ev._publisher_domain(source), "alpha.example")

    def test_same_host_pages_count_as_one_publisher(self):
        sources = [
            _current_source("https://alpha.example", path="first"),
            _current_source("https://alpha.example", path="second"),
        ]
        result = ev.validate_result(_direct_result(2), sources)

        self.assertEqual(result["independent_direct_confirmations"], 1)
        self.assertEqual(result["qualifying_independent_confirmations"], 1)
        self.assertEqual(result["qualifying_publisher_domains"], ["alpha.example"])
        self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")


class CapturedPlatformExclusionTests(unittest.TestCase):
    def test_x_and_twitter_aliases_are_both_excluded(self):
        candidate = {"platform_domain": "twitter.com"}
        excluded = ev._candidate_publisher_domains(candidate)
        sources = [
            _current_source("https://x.com", path="alice/status/1"),
            _current_source("https://www.twitter.com", path="bob/status/2"),
            _current_source("https://beta.example", path="report"),
        ]

        result = ev.validate_result(
            _direct_result(3),
            sources,
            excluded_publisher_domains=excluded,
        )

        self.assertEqual(result["non_qualifying_direct_confirmations"], [1, 2])
        self.assertEqual(result["qualifying_publisher_domains"], ["beta.example"])
        self.assertEqual(result["verdict"], "INSUFFICIENT_EVIDENCE")

    def test_captured_candidate_without_post_url_still_excludes_platform(self):
        candidate = {
            "candidate_id": "cand_no_post_url",
            "text": "A captured X claim.",
            "platform_domain": "x.com",
        }
        self.assertNotIn("post_url", candidate)
        excluded = ev._candidate_publisher_domains(candidate)
        sources = [
            _current_source("https://x.com", path="alice/status/1"),
            _current_source("https://beta.example", path="report"),
        ]

        result = ev.validate_result(
            _direct_result(2),
            sources,
            excluded_publisher_domains=excluded,
        )

        self.assertEqual(result["non_qualifying_direct_confirmations"], [1])
        self.assertEqual(result["qualifying_publisher_domains"], ["beta.example"])


class CapturePlatformPersistenceTests(unittest.TestCase):
    def test_twitter_subdomain_alias_captures_as_canonical_x_identity(self):
        xml = (
            "<hierarchy>"
            '<node text="@alice" bounds="[165,100][300,149]" />'
            '<node text="· 2h" bounds="[310,100][400,149]" />'
            '<node text="A synthetic captured claim." '
            'bounds="[165,154][1049,250]" />'
            '<node content-desc="https://mobile.twitter.com/alice/status/123" '
            'bounds="[700,100][900,149]" />'
            "</hierarchy>"
        )
        record = pd.extract_posts_from_hierarchy(xml)[0]
        self.assertEqual(record["status_id"], "123")
        self.assertEqual(
            record["post_url"],
            "https://x.com/alice/status/123",
        )
        self.assertEqual(record["platform_domain"], "x.com")

    def test_x_capture_without_native_link_persists_canonical_platform(self):
        xml = (
            "<hierarchy>"
            '<node text="@alice" bounds="[165,100][300,149]" />'
            '<node text="· 2h" bounds="[310,100][400,149]" />'
            '<node text="A synthetic captured claim." '
            'bounds="[165,154][1049,250]" />'
            "</hierarchy>"
        )
        records = pd.extract_posts_from_hierarchy(xml)
        self.assertEqual(len(records), 1)
        self.assertIsNone(records[0]["post_url"])
        self.assertEqual(records[0]["platform"], "X")
        self.assertEqual(records[0]["platform_domain"], "x.com")

        with tempfile.TemporaryDirectory() as temp_dir:
            save_file = Path(temp_dir) / "captured_posts.json"
            with mock.patch.object(pd, "SAVE_FILE", save_file):
                self.assertEqual(pd.save_posts(records), 1)
            saved = json.loads(save_file.read_text(encoding="utf-8"))
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["platform"], "X")
            self.assertEqual(saved[0]["platform_domain"], "x.com")
            self.assertIsNone(saved[0].get("post_url"))


if __name__ == "__main__":
    unittest.main()
