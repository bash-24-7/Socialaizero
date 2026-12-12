"""Collection orchestration tests (Parts C3/D2/E/F).

Android boundaries are mocked; extraction, screening, validation,
dedup, and ranking run for real. These tests prove control logic, not
real UI behavior (device validation is reported separately in Part I).
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import android_control as ac
import post_detector as pd
import x_collection as xc
from tests.test_x_post_extraction import post_block, wrap as _base_wrap


def wrap(inner):
    """Fixtures now represent a verified X search screen (query + tabs)."""
    chrome = (
        '<node text="q" class="android.widget.TextView" '
        'bounds="[236,10][803,40]" />'
        '<node text="" selected="false" bounds="[21,50][233,80]">'
        '<node text="Top" content-desc="Top" selected="false" '
        'bounds="[21,50][233,80]" /></node>'
        '<node text="" selected="true" bounds="[233,50][445,80]">'
        '<node text="Latest" content-desc="Latest" selected="false" '
        'bounds="[233,50][445,80]" /></node>'
    )
    return _base_wrap(chrome + inner)

VALID_TEXT = "A new AI model released today with benchmark results"
VALID_XML = wrap(post_block("Alice", "@alice", "3h", VALID_TEXT, 100, 300)[0])
BOB_XML = wrap(
    post_block(
        "Bob", "@bob", "2h", VALID_TEXT + " and deployment notes", 500, 700
    )[0]
)
EMPTY_XML = wrap("")


def opened(hierarchy, screenshot):
    return {"query": "q", "hierarchy": hierarchy, "screenshot": screenshot,
            "search_verified": True, "verified_query": None,
            "verified_at": "2026-01-01T00:00:00+00:00"}


def unchanged_scroll(shot):
    return {
        "screenshot": shot, "hierarchy": EMPTY_XML,
        "signature": ac.hierarchy_content_signature(EMPTY_XML),
        "changed": False,
    }


class CollectionTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.shot = self.root / "screen.png"
        self.shot.write_bytes(b"png")
        self.save_file = self.root / "captured_posts.json"
        self.rejected_file = self.root / "rejected.json"
        self.state_file = self.root / "state.json"

        patches = [
            mock.patch.object(pd, "SAVE_FILE", self.save_file),
            mock.patch.object(xc, "REJECTED_FILE", self.rejected_file),
            mock.patch.object(xc, "STATE_FILE", self.state_file),
            mock.patch.object(xc, "HIERARCHY_ARCHIVE_DIR", self.root / "hier"),
            mock.patch.object(xc.time, "sleep"),
            mock.patch.object(ac, "archive_screenshot",
                              side_effect=lambda src, label: self.root / f"{label}.png"),
            mock.patch.object(ac, "capture_screen", return_value=self.shot),
            mock.patch.object(ac, "capture_ui_hierarchy", return_value=EMPTY_XML),
            # Share->copy-link is a device boundary: unavailable in
            # fixtures unless a test opts in with its own return value.
            mock.patch.object(
                ac, "capture_post_url_via_share",
                side_effect=RuntimeError("share capture unavailable in fixture"),
            ),
            mock.patch.object(ac, "select_latest_tab",
                              return_value={"verified": True, "reason": None,
                                            "tabs": ["top", "latest"], "attempts": 1}),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_session(self, topics=None, **kwargs):
        if topics is None:
            topics = [{
                "topic": "AI & Machine Learning",
                "primary_query": "new AI model released",
                "alternatives": ["AI model benchmark"],
            }]
        params = dict(
            topics=topics, max_duration_seconds=600,
            max_screens_per_query=4, min_target_candidates=1,
            max_total_candidates=5,
        )
        params.update(kwargs)
        return xc.run_collection_session(**params)


class CaptureCompletionIntegrationTests(CollectionTestCase):
    def test_verified_capture_promotes_truncated_post_before_validation(self):
        truncated = wrap(
            post_block(
                "DeepMind", "@GoogleDeepMind", "3h",
                "Quantum algorithms with AI agents and formal verification "
                "could cut quantum simulation costs. DeepMind research uses "
                "Gemini agents to verify quantum algorithms for real hardware.",
                2000, 2395,
            )[0]
        )
        complete = {
            "capture_status": "CAPTURE_COMPLETE_MULTISCREEN",
            "stitch_status": "STITCH_VERIFIED",
            "status": "STITCH_VERIFIED",
            "end_reason": "no_further_content",
            "coverage": {"beginning": True, "end": True},
            "review_reasons": [],
            "text": (
                "Quantum algorithms with AI agents and formal verification "
                "could cut quantum simulation costs. DeepMind research uses "
                "Gemini agents to verify quantum algorithms for real hardware. "
                "Full conclusion here."
            ),
            "originals": ["a.png", "b.png"],
        }

        def complete_fn(post):
            return pd.promote_capture_completeness(post, complete)

        with mock.patch.object(
            ac, "open_x_search", return_value=opened(truncated, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results",
            return_value={"screenshot": self.shot, "hierarchy": truncated,
                          "signature": "s", "changed": False},
        ):
            candidates, report = self.run_session(
                topics=[{
                    "topic": "AI & Machine Learning",
                    "primary_query": "DeepMind quantum algorithms",
                    "alternatives": [],
                    "terms": ["quantum", "algorithms", "agents"],
                }],
                complete_fn=complete_fn, max_screens_per_query=1
            )
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["completeness"], "COMPLETE")
        self.assertEqual(candidates[0]["stitch_status"], "STITCH_VERIFIED")
        self.assertEqual(
            candidates[0]["capture_status"], "CAPTURE_COMPLETE_MULTISCREEN"
        )
        self.assertEqual(
            candidates[0]["capture_evidence"]["capture_status"],
            "CAPTURE_COMPLETE_MULTISCREEN",
        )


class ImageEvidenceIdentityWiringTests(CollectionTestCase):
    def test_evidence_collector_receives_final_identity_after_completion(self):
        truncated = wrap(
            post_block(
                "DeepMind", "@GoogleDeepMind", "3h",
                "Quantum algorithms with AI agents and formal verification "
                "could cut quantum simulation costs. DeepMind research uses "
                "Gemini agents to verify quantum algorithms for real hardware.",
                2000, 2395,
            )[0]
        )
        final_text = (
            "Quantum algorithms with AI agents and formal verification "
            "could cut quantum simulation costs. DeepMind research uses "
            "Gemini agents to verify quantum algorithms for real hardware. "
            "Full conclusion here."
        )
        complete = {
            "capture_status": "CAPTURE_COMPLETE_MULTISCREEN",
            "stitch_status": "STITCH_VERIFIED",
            "status": "STITCH_VERIFIED",
            "end_reason": "no_further_content",
            "coverage": {"beginning": True, "end": True},
            "review_reasons": [],
            "text": final_text,
            "originals": ["a.png", "b.png"],
        }

        def complete_fn(post):
            return pd.promote_capture_completeness(post, complete)

        calls = []

        def fake_collect(post, hierarchy, screenshot, label, **kwargs):
            calls.append((dict(post), dict(kwargs)))
            return []

        with mock.patch.object(
            ac, "open_x_search", return_value=opened(truncated, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results",
            return_value={"screenshot": self.shot, "hierarchy": truncated,
                          "signature": "s", "changed": False},
        ), mock.patch.object(
            xc, "_collect_post_image_evidence",
            side_effect=fake_collect,
        ):
            candidates, _report = self.run_session(
                topics=[{
                    "topic": "AI & Machine Learning",
                    "primary_query": "DeepMind quantum algorithms",
                    "alternatives": [],
                    "terms": ["quantum", "algorithms", "agents"],
                }],
                complete_fn=complete_fn, max_screens_per_query=1
            )

        self.assertEqual(len(candidates), 1)
        self.assertEqual(len(calls), 1)
        evidence_post, kwargs = calls[0]
        candidate = candidates[0]
        self.assertEqual(evidence_post["text"], final_text)
        self.assertEqual(
            evidence_post["candidate_id"], candidate["candidate_id"]
        )
        self.assertEqual(
            evidence_post["fingerprint"], candidate["fingerprint"]
        )
        self.assertEqual(
            evidence_post["screen_region"], candidate["screen_region"]
        )
        self.assertIn("hierarchy_sha256", kwargs)
        self.assertIn("screenshot_sha256", kwargs)

    def test_refreshed_hierarchy_never_builds_cross_capture_evidence(self):
        xml = wrap(
            post_block(
                "DeepMind", "@GoogleDeepMind", "3h",
                "Quantum algorithms with AI agents and formal verification "
                "could cut quantum simulation costs. DeepMind research uses "
                "Gemini agents to verify quantum algorithms for real hardware.",
                2000, 2395,
            )[0]
        )
        real_extract = pd.extract_posts_from_hierarchy
        attempts = {"count": 0}

        def extract_side_effect(hierarchy_xml=""):
            attempts["count"] += 1
            if attempts["count"] == 1:
                return []
            return real_extract(hierarchy_xml)

        calls = []

        def fake_collect(post, hierarchy, screenshot, label, **kwargs):
            calls.append((post, hierarchy, screenshot, label, kwargs))
            return []

        with mock.patch.object(
            ac, "open_x_search", return_value=opened(xml, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results",
            return_value={"screenshot": self.shot, "hierarchy": xml,
                          "signature": "s", "changed": False},
        ), mock.patch.object(
            ac, "capture_ui_hierarchy", return_value=xml
        ), mock.patch.object(
            pd, "extract_posts_from_hierarchy", side_effect=extract_side_effect
        ), mock.patch.object(
            xc, "_collect_post_image_evidence", side_effect=fake_collect
        ):
            candidates, report = self.run_session(
                topics=[{
                    "topic": "AI & Machine Learning",
                    "primary_query": "DeepMind quantum algorithms",
                    "alternatives": [],
                    "terms": ["quantum", "algorithms", "agents"],
                }],
                max_screens_per_query=1
            )

        self.assertGreaterEqual(attempts["count"], 2)
        self.assertEqual(calls, [])
        self.assertTrue(any(
            "IMAGE_EVIDENCE_SKIPPED_CROSS_CAPTURE" in str(error)
            for error in report["errors"]
        ), report["errors"])
        if candidates:
            self.assertEqual(candidates[0].get("image_evidence"), [])


class QueryLengthTests(CollectionTestCase):
    def test_overlength_query_sends_zero_device_commands(self):
        long_query = "x" * 101
        topics = [{
            "topic": "Cybersecurity",
            "primary_query": long_query,
            "alternatives": [],
            "terms": ["test"],
        }]
        with mock.patch.object(ac, "open_x_search") as open_search:
            candidates, report = self.run_session(topics=topics)

        self.assertEqual(candidates, [])
        open_search.assert_not_called()
        self.assertTrue(
            any("too long" in error.lower() for error in report["errors"])
        )

    def test_valid_query_is_dispatched_unchanged(self):
        query = "TracePurge multi-pass file shredder"
        topics = [{
            "topic": "Cybersecurity", "primary_query": query,
            "alternatives": [], "terms": ["tracepurge"],
        }]
        with mock.patch.object(
            ac, "open_x_search",
            return_value=opened(EMPTY_XML, self.shot),
        ) as open_search, mock.patch.object(
            ac, "select_latest_tab",
            return_value={"verified": False, "reason": "TEST_STOP"},
        ):
            self.run_session(topics=topics)
        self.assertTrue(open_search.call_count >= 1)
        self.assertTrue(
            all(call.args[0] == query for call in open_search.call_args_list)
        )


class DynamicTopicTests(unittest.TestCase):
    def test_topic_terms_accept_dynamic_override(self):
        terms = xc.topic_terms(
            "Unknown Dynamic Topic", extra_terms=["Quantum Computing", "AI"]
        )
        self.assertIn("quantum", terms)
        self.assertIn("computing", terms)
        self.assertIn("ai", terms)

    def test_configured_terms_flow_into_validation(self):
        topic_config = {
            "topic": "Unknown Dynamic Topic",
            "primary_query": "quantum hardware",
            "terms": ["quantum", "hardware"],
            "alternatives": [],
        }
        self.assertIn("quantum", xc.topic_terms(
            topic_config["topic"], topic_config.get("terms")
        ))


class HappyPathTests(CollectionTestCase):
    def test_collected_candidate_starts_with_in_progress_capture(self):
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(VALID_XML, self.shot)
        ):
            candidates, report = self.run_session()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["capture_status"], "CAPTURE_IN_PROGRESS")
        self.assertIsNone(candidates[0].get("stitch_status"))

    def test_valid_post_collected_with_full_provenance(self):
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(VALID_XML, self.shot)):
            candidates, report = self.run_session()
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate["search_topic"], "AI & Machine Learning")
        self.assertEqual(candidate["search_query"], "new AI model released")
        self.assertTrue(candidate["latest_verified"])
        self.assertEqual(candidate["extraction_source"], "hierarchy")
        self.assertEqual(candidate["validation_status"], "VALID")
        self.assertEqual(len(candidate["screenshot_sha256"]), 64)
        self.assertIsNotNone(candidate["hierarchy_evidence"])
        self.assertIsNotNone(candidate["screenshot_reference"])
        self.assertIn("rank_score", candidate)
        self.assertTrue(candidate["rank_explanation"])
        self.assertTrue(report["target_met"])
        self.assertEqual(report["latest_verified_queries"], 1)
        saved = json.loads(self.save_file.read_text(encoding="utf-8"))
        self.assertEqual(len(saved), 1)

    def test_poor_screen_triggers_continued_search(self):
        scrolled = {
            "screenshot": self.shot, "hierarchy": VALID_XML,
            "signature": "sig2", "changed": True,
        }
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(EMPTY_XML, self.shot)), \
             mock.patch.object(ac, "scroll_x_results",
                               return_value=scrolled) as scroll:
            candidates, report = self.run_session()
        scroll.assert_called_once()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(report["screens_inspected"], 2)

    def test_incomplete_post_rejected_not_promoted(self):
        cropped = wrap(post_block("A", "@a", "1h", "Cut off", 20, 200)[0])
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(cropped, self.shot)), \
             mock.patch.object(ac, "scroll_x_results",
                               return_value=unchanged_scroll(self.shot)):
            candidates, report = self.run_session(min_target_candidates=99)
        self.assertEqual(candidates, [])
        self.assertIn("INCOMPLETE_POST", report["posts_rejected"])
        rejected = json.loads(self.rejected_file.read_text(encoding="utf-8"))
        self.assertTrue(any(
            "INCOMPLETE_POST" in item["rejection_reasons"] for item in rejected
        ))
        self.assertFalse(self.save_file.exists())

    def test_ad_rejected(self):
        ad_xml = wrap(post_block("Brand", "@brand", "1h",
                                 "Buy now limited offer", 100, 300, ad=True)[0])
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(ad_xml, self.shot)), \
             mock.patch.object(ac, "scroll_x_results",
                               return_value=unchanged_scroll(self.shot)):
            candidates, report = self.run_session(min_target_candidates=99)
        self.assertEqual(candidates, [])
        self.assertIn("PROMOTED_AD", report["posts_rejected"])


class ContinuedSearchTests(CollectionTestCase):
    def test_alternative_query_after_exhaustion(self):
        unchanged = unchanged_scroll(self.shot)
        with mock.patch.object(
            ac, "open_x_search",
            side_effect=[opened(EMPTY_XML, self.shot), opened(VALID_XML, self.shot)],
        ) as open_search, \
             mock.patch.object(ac, "scroll_x_results", return_value=unchanged):
            candidates, report = self.run_session(min_target_candidates=1)
        self.assertEqual(open_search.call_count, 2)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["search_query"], "AI model benchmark")
        self.assertEqual(len(report["results_exhausted_queries"]), 1)
        self.assertEqual(report["queries_attempted"][0]["query"],
                         "new AI model released")

    def test_latest_unverified_never_collects_and_tries_next_query(self):
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(VALID_XML, self.shot)), \
             mock.patch.object(ac, "select_latest_tab",
                               return_value={"verified": False,
                                             "reason": "LATEST_SELECTION_NOT_VERIFIED"}):
            candidates, report = self.run_session()
        self.assertEqual(candidates, [])
        self.assertGreaterEqual(report["latest_verification_failures"], 1)
        self.assertEqual(len(report["queries_attempted"]), 2)
        self.assertEqual(report["latest_verified_queries"], 0)

    def test_promoted_candidate_captures_post_url(self):
        url = "https://x.com/alice/status/1234567890"
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(VALID_XML, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results", return_value=unchanged_scroll(self.shot)
        ), mock.patch.object(
            ac, "capture_post_url_via_share", return_value=url
        ) as capture_url:
            candidates, report = self.run_session(min_target_candidates=1)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["post_url"], url)
        self.assertEqual(candidates[0]["status_id"], "1234567890")
        capture_url.assert_called_once()
        self.assertEqual(report["post_url_captured"], 1)

    def test_failed_query_does_not_corrupt_session(self):
        with mock.patch.object(
            ac, "open_x_search",
            side_effect=[RuntimeError("nav fail")] * 3
            + [opened(VALID_XML, self.shot)],
        ), mock.patch.object(xc, "MAX_SEARCH_RETRIES", 2):
            candidates, report = self.run_session()
        self.assertEqual(len(candidates), 1)
        self.assertGreaterEqual(report["search_retries"], 3)
        self.assertTrue(report["errors"])

    def test_budget_exhaustion_is_reported_not_no_posts(self):
        clock = {"now": 0.0}

        def fake_monotonic():
            clock["now"] += 10.0
            return clock["now"]

        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(EMPTY_XML, self.shot)), \
             mock.patch.object(ac, "scroll_x_results",
                               return_value={"screenshot": self.shot,
                                             "hierarchy": EMPTY_XML,
                                             "signature": "s", "changed": True}), \
             mock.patch.object(xc.time, "monotonic", side_effect=fake_monotonic):
            candidates, report = self.run_session(max_duration_seconds=25)
        self.assertTrue(report["budget_reached"])
        self.assertIn("screens_inspected", report)
        self.assertIn("posts_detected", report)
        self.assertIn("posts_rejected", report)
        self.assertNotIn("no_suitable_posts", report)

    def test_max_total_candidates_cap(self):
        many = wrap(
            post_block("A", "@a", "1h", VALID_TEXT, 100, 300)[0]
            + post_block("B", "@b", "2h", VALID_TEXT + " extra", 500, 700)[0]
            + post_block("C", "@c", "3h", VALID_TEXT + " more", 900, 1100)[0]
        )
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(many, self.shot)):
            candidates, report = self.run_session(
                min_target_candidates=99, max_total_candidates=2
            )
        self.assertEqual(len(candidates), 2)


class DedupTests(CollectionTestCase):
    def test_duplicate_across_screens_not_promoted_twice(self):
        scrolled = {"screenshot": self.shot, "hierarchy": VALID_XML,
                    "signature": "sig2", "changed": True}
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(VALID_XML, self.shot)), \
             mock.patch.object(ac, "scroll_x_results", return_value=scrolled):
            candidates, report = self.run_session(min_target_candidates=99)
        self.assertEqual(len(candidates), 1)
        self.assertGreaterEqual(report["duplicates_skipped"], 1)

    def test_duplicate_across_sessions_not_promoted(self):
        existing = {
            "author": "Alice @alice",
            "author_handle": "@alice",
            "text": VALID_TEXT,
            "candidate_id": "cand_existing",
            "ai_review_status": "REJECTED",
        }
        self.save_file.write_text(json.dumps([existing]), encoding="utf-8")
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(VALID_XML, self.shot)):
            candidates, report = self.run_session()
        self.assertEqual(candidates, [])
        self.assertGreaterEqual(report["duplicates_skipped"], 1)
        # Historical record and its review status are untouched.
        saved = json.loads(self.save_file.read_text(encoding="utf-8"))
        self.assertEqual(saved[0]["ai_review_status"], "REJECTED")
        self.assertEqual(len(saved), 1)


class RepeatedScreenTests(CollectionTestCase):
    def test_unchanged_screen_is_not_reprocessed(self):
        """When the feed stops changing, the same content must not be
        extracted, validated, and archived a second time (root cause:
        repeated screen processing inflates metrics and re-does work;
        dedup only hid the symptom)."""
        same = {
            "screenshot": self.shot,
            "hierarchy": VALID_XML,
            "signature": ac.hierarchy_content_signature(VALID_XML),
            "changed": False,
        }
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(VALID_XML, self.shot)), \
             mock.patch.object(ac, "scroll_x_results", return_value=same), \
             mock.patch.object(ac, "capture_ui_hierarchy",
                               return_value=VALID_XML):
            candidates, report = self.run_session(
                min_target_candidates=99, max_queries_per_topic=1
            )
        self.assertEqual(len(candidates), 1)
        self.assertGreaterEqual(report["screens_inspected"], 2)
        self.assertEqual(report["posts_detected"], 1)
        self.assertEqual(report["repeated_screens_skipped"], 1)
        self.assertEqual(report["duplicates_skipped"], 0)


class RepeatedScreenSafetyTests(CollectionTestCase):
    def _scroll(self, hierarchy, changed):
        return {
            "screenshot": self.shot,
            "hierarchy": hierarchy,
            "signature": ac.hierarchy_content_signature(hierarchy),
            "changed": changed,
        }

    def test_new_screen_after_unchanged_screen_is_not_skipped(self):
        unchanged_a = self._scroll(VALID_XML, changed=False)
        new_b = self._scroll(BOB_XML, changed=True)
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(VALID_XML, self.shot)), \
             mock.patch.object(ac, "scroll_x_results",
                               side_effect=[unchanged_a, new_b]), \
             mock.patch.object(ac, "capture_ui_hierarchy",
                               return_value=VALID_XML):
            candidates, report = self.run_session(
                min_target_candidates=2,
                max_screens_per_query=3,
                max_queries_per_topic=1,
            )
        handles = {candidate["author_handle"] for candidate in candidates}
        self.assertEqual(handles, {"@alice", "@bob"})
        self.assertEqual(report["repeated_screens_skipped"], 1)
        self.assertTrue(report["target_met"])

    def test_recheck_revealing_new_content_is_processed(self):
        unchanged_a = self._scroll(VALID_XML, changed=False)
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(VALID_XML, self.shot)), \
             mock.patch.object(ac, "scroll_x_results",
                               return_value=unchanged_a), \
             mock.patch.object(ac, "capture_ui_hierarchy",
                               side_effect=[BOB_XML]):
            candidates, report = self.run_session(
                min_target_candidates=2,
                max_screens_per_query=2,
                max_queries_per_topic=1,
            )
        handles = {candidate["author_handle"] for candidate in candidates}
        self.assertEqual(handles, {"@alice", "@bob"})
        self.assertEqual(report["repeated_screens_skipped"], 0)

    def test_changed_flag_with_identical_content_is_not_skipped(self):
        """A true 'changed' flag must win even if the hierarchy signature
        is stale; the duplicate gate (not the repeated-screen guard) then
        prevents a second promotion."""
        stale_a = self._scroll(VALID_XML, changed=True)
        unchanged_a = self._scroll(VALID_XML, changed=False)
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(VALID_XML, self.shot)), \
             mock.patch.object(ac, "scroll_x_results",
                               side_effect=[stale_a, unchanged_a]), \
             mock.patch.object(ac, "capture_ui_hierarchy",
                               return_value=VALID_XML):
            candidates, report = self.run_session(
                min_target_candidates=99,
                max_screens_per_query=2,
                max_queries_per_topic=1,
            )
        self.assertEqual(len(candidates), 1)
        self.assertEqual(report["posts_detected"], 2)
        self.assertEqual(report["duplicates_skipped"], 1)
        self.assertEqual(report["repeated_screens_skipped"], 0)


class ShizukuRecoveryTests(CollectionTestCase):
    def test_scroll_timeout_recovers_and_processes_the_new_screen(self):
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(EMPTY_XML, self.shot)), \
             mock.patch.object(
                 ac, "scroll_x_results",
                 side_effect=RuntimeError(
                     "Request timeout. Disable battery optimization."
                 ),
             ), mock.patch.object(
                 ac, "capture_ui_hierarchy",
                 side_effect=[EMPTY_XML, VALID_XML],
             ), mock.patch.object(
                 pd, "analyze",
                 return_value={"posts": [], "qualified": [],
                               "expansion_candidates": []},
             ):
            candidates, report = self.run_session(max_extraction_retries=0)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["author_handle"], "@alice")
        self.assertGreaterEqual(report["search_retries"], 1)
        self.assertTrue(
            any("scroll failed" in error for error in report["errors"])
        )

    def test_timeout_with_failed_recapture_ends_query_without_crashing(self):
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(EMPTY_XML, self.shot)), \
             mock.patch.object(
                 ac, "scroll_x_results",
                 side_effect=RuntimeError("Request timeout."),
             ), mock.patch.object(
                 ac, "capture_ui_hierarchy",
                 side_effect=RuntimeError("Request timeout."),
             ):
            candidates, report = self.run_session(
                min_target_candidates=99,
                max_screens_per_query=4,
                max_queries_per_topic=1,
            )
        self.assertEqual(candidates, [])
        self.assertGreaterEqual(report["search_retries"], 1)
        self.assertFalse(report["budget_reached"])
        self.assertTrue(report["errors"])


class EvidenceIntegrityTests(CollectionTestCase):
    def test_retry_captured_hierarchy_is_the_archived_evidence(self):
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(VALID_XML, self.shot)
        ):
            candidates, report = self.run_session()

        self.assertEqual(len(candidates), 1)
        evidence = Path(candidates[0]["hierarchy_evidence"])
        self.assertIn("@alice", evidence.read_text(encoding="utf-8"))

    def test_retry_refreshes_scroll_signature_baseline(self):
        scrolled = {
            "screenshot": self.shot, "hierarchy": VALID_XML,
            "signature": "new", "changed": True,
        }
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(VALID_XML, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results", return_value=scrolled
        ) as scroll:
            self.run_session(min_target_candidates=99)

        expected = ac.hierarchy_content_signature(VALID_XML)
        self.assertEqual(
            scroll.call_args_list[0].kwargs["previous_signature"], expected
        )


class ResumeStateTests(CollectionTestCase):
    def test_budget_aborted_query_is_not_marked_completed(self):
        values = iter([0, 100, 200, 1000])
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(EMPTY_XML, self.shot)
        ), mock.patch.object(
            xc.time, "monotonic", side_effect=lambda: next(values, 1000)
        ):
            candidates, report = self.run_session()

        self.assertTrue(report["budget_reached"])
        state = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertNotIn("new AI model released", state["completed_queries"])

        unchanged = {
            "screenshot": self.shot, "hierarchy": EMPTY_XML,
            "signature": None, "changed": False,
        }
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(EMPTY_XML, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results", return_value=unchanged
        ):
            _, resumed = self.run_session(resume=True, min_target_candidates=99)

        self.assertIn(
            "new AI model released",
            [entry["query"] for entry in resumed["queries_attempted"]],
        )


class CorruptEvidenceTests(CollectionTestCase):
    def test_corrupt_rejected_store_is_preserved_and_reported(self):
        self.rejected_file.write_text("{not json", encoding="utf-8")
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(EMPTY_XML, self.shot)
        ):
            _, report = self.run_session()

        self.assertTrue(
            any("corrupt" in message.lower() for message in report["errors"])
        )
        backups = list(self.root.glob("rejected.json.corrupt-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "{not json")


class OcrTruncationTests(CollectionTestCase):
    def test_show_more_marks_ocr_record_truncated(self):
        analysis = {
            "posts": [{
                "text": "A clipped post",
                "show_more": {"text": "Show more"},
                "screen_region": {"top": 100, "bottom": 300},
            }],
        }
        with mock.patch.object(pd, "analyze", return_value=analysis):
            records = xc._ocr_fallback_records(self.shot)
        self.assertEqual(records[0]["completeness"], "TRUNCATED")


class SignatureTests(unittest.TestCase):
    def test_empty_hierarchy_has_no_signature(self):
        self.assertIsNone(ac.hierarchy_content_signature(_base_wrap("")))

    def test_any_content_node_produces_a_signature(self):
        self.assertIsNotNone(ac.hierarchy_content_signature(VALID_XML))


class ResumeAndDryRunTests(CollectionTestCase):
    def test_resume_skips_completed_queries(self):
        self.state_file.write_text(json.dumps({
            "seen_fingerprints": [],
            "completed_queries": ["new AI model released"],
        }), encoding="utf-8")
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(VALID_XML, self.shot)) as open_search:
            candidates, report = self.run_session(resume=True)
        open_search.assert_called_once()
        self.assertEqual(report["queries_attempted"][0]["query"],
                         "AI model benchmark")

    def test_dry_run_persists_nothing(self):
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(VALID_XML, self.shot)):
            candidates, report = self.run_session(save=False)
        self.assertEqual(len(candidates), 1)
        self.assertFalse(self.save_file.exists())
        self.assertFalse(self.rejected_file.exists())
        self.assertFalse(self.state_file.exists())


class OcrFallbackTests(CollectionTestCase):
    def test_ocr_fallback_records_are_uncertain_and_not_promoted(self):
        fallback_post = {
            "author": "Alice @alice 3h",
            "text": VALID_TEXT,
            "screen_region": {"top": 500, "bottom": 900},
            "is_likely_ad": False,
            "is_likely_spam": False,
            "show_more": None,
        }
        with mock.patch.object(ac, "open_x_search",
                               return_value=opened(EMPTY_XML, self.shot)), \
             mock.patch.object(ac, "scroll_x_results",
                               return_value=unchanged_scroll(self.shot)), \
             mock.patch.object(pd, "analyze",
                               return_value={"posts": [fallback_post],
                                             "qualified": [],
                                             "expansion_candidates": []}):
            candidates, report = self.run_session(min_target_candidates=99)
        self.assertEqual(candidates, [])
        # XML-first milestone: the OCR fallback is disabled in the X
        # pipeline; empty extraction is recorded explicitly.
        self.assertTrue(report.get("screens_without_posts", 0) >= 1)
        self.assertTrue(any("XML-only" in e or "no posts" in e
                            for e in report["errors"]))


class RankingTests(unittest.TestCase):
    def test_useful_post_outranks_sensational_high_likes(self):
        screening = {"relevance_score": 60, "is_likely_ad": False,
                     "is_likely_spam": False}
        useful = {
            "text": "New AI model released: peer reviewed benchmark study "
                    "shows 12% gain https://t.co/abc",
            "timestamp_display": "· 3h",
            "completeness": "COMPLETE",
            "engagement": {"likes": {"value": "12"}, "views": {"value": "900"}},
        }
        sensational = {
            "text": "New AI model released: College degrees AI will make "
                    "WORTHLESS by 2030 🔴 ALREADY DEAD SHOCKING",
            "timestamp_display": "· 3h",
            "completeness": "COMPLETE",
            "engagement": {"likes": {"value": "39K"}, "views": {"value": "11M"}},
        }
        useful_rank = xc.rank_candidate(useful, screening)
        sensational_rank = xc.rank_candidate(sensational, screening)
        self.assertGreater(useful_rank["rank_score"],
                           sensational_rank["rank_score"])
        self.assertLessEqual(
            sensational_rank["breakdown"]["engagement_optional"], 5
        )
        self.assertLess(sensational_rank["breakdown"]["quality_penalty"], 0)
        self.assertTrue(useful_rank["explanation"])

    def test_missing_timestamp_is_neutral_not_invented(self):
        record = {"text": "A new AI model released", "completeness": "COMPLETE",
                  "timestamp_display": None}
        rank = xc.rank_candidate(record)
        self.assertIsNone(xc.parse_display_age_seconds(None))
        self.assertIn("timestamp unavailable", " ".join(rank["explanation"]))

    def test_age_parsing(self):
        self.assertEqual(xc.parse_display_age_seconds("· 6s"), 6)
        self.assertEqual(xc.parse_display_age_seconds("· 5m"), 300)
        self.assertEqual(xc.parse_display_age_seconds("· 3h"), 10800)
        self.assertEqual(xc.parse_display_age_seconds("· 2d"), 172800)
        self.assertIsNone(xc.parse_display_age_seconds("· 28 Sep"))


class QueryBuilderTests(unittest.TestCase):
    def test_queries_bounded_and_deduplicated(self):
        config = {"primary_query": "ai model",
                  "alternatives": ["AI MODEL", "llm release", "extra"]}
        queries = xc.build_queries(config, max_queries=2)
        self.assertEqual(queries, ["ai model", "llm release"])

    def test_model_queries_map_to_provider_launch_queries(self):
        config = {
            "primary_query": "Gemini 2.5 Pro released",
            "alternatives": ["Claude new version out", "GPT-5 is here"],
        }
        self.assertEqual(
            xc.build_queries(config),
            ["Google new model", "Anthropic new model", "OpenAI new model"],
        )

    def test_provider_mapping_dedupes_against_explicit_provider_query(self):
        config = {
            "primary_query": "GPT-5 released",
            "alternatives": ["OpenAI new model"],
        }
        self.assertEqual(xc.build_queries(config), ["OpenAI new model"])

    def test_generic_queries_pass_through_unchanged(self):
        config = {
            "primary_query": "OpenAI new model",
            "alternatives": ["AI model benchmark"],
        }
        self.assertEqual(
            xc.build_queries(config),
            ["OpenAI new model", "AI model benchmark"],
        )

    def test_queries_shortened_to_few_significant_words(self):
        config = {
            "primary_query": "one two three four five six seven eight",
            "alternatives": ["alpha beta gamma delta epsilon zeta"],
        }
        queries = xc.build_queries(config)
        self.assertEqual(
            queries,
            ["one two three four five", "alpha beta gamma delta epsilon"],
        )
        for query in queries:
            self.assertLessEqual(len(query.split()), xc.MAX_QUERY_WORDS)

    def test_search_shows_no_results_detection(self):
        no_results = (
            '<hierarchy><node text="No results found" bounds="[0,200][1080,300]"/>'
            "</hierarchy>"
        )
        self.assertTrue(xc._search_shows_no_results(no_results))
        self.assertFalse(xc._search_shows_no_results(VALID_XML))
        self.assertFalse(xc._search_shows_no_results(""))
        self.assertFalse(xc._search_shows_no_results(None))

    def test_default_topics_cover_configured_categories(self):
        from screen_analyzer import CATEGORIES
        configured = {t["topic"] for t in xc.DEFAULT_TOPICS}
        self.assertTrue(set(CATEGORIES.keys()) <= configured)


if __name__ == "__main__":
    unittest.main()