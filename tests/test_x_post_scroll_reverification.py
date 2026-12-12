"""TDD regression: bounded post-scroll search-chrome reverification.

Real-device evidence (Redmi Note 9S, 2026-11-25): after scrolling an X
Latest results screen, the search query bar collapses out of the
accessibility tree, while the selected Latest indicator remains as a
selected sibling node in the tab row. These tests prove that:

- a fresh snapshot is required after every scroll/recovery;
- retries never reuse the previous screen's proof;
- BOTH the exact query and a positively selected Latest are required;
- persistent chrome loss fails closed and preserves earlier posts;
- bounded retries cannot duplicate extraction or post records;
- the initial verified-screen path is unchanged.
"""

import unittest
from unittest import mock

import android_control as ac
import x_collection as xc
from tests.test_x_collection_session import (
    BOB_XML,
    EMPTY_XML,
    VALID_TEXT,
    VALID_XML,
    CollectionTestCase,
    opened,
)
from tests.test_x_post_extraction import post_block

QUERY = "q"


def _replace_query(xml, replacement="different query"):
    return xml.replace('text="q"', f'text="{replacement}"')


def _top_selected(xml):
    """Swap wrapper selection from Latest to Top, keeping the query."""
    return xml.replace(
        '<node text="" selected="false" bounds="[21,50][233,80]">',
        '<node text="" selected="true" bounds="[21,50][233,80]">',
    ).replace(
        '<node text="" selected="true" bounds="[233,50][445,80]">',
        '<node text="" selected="false" bounds="[233,50][445,80]">',
    )


NO_QUERY_VALID_XML = _replace_query(VALID_XML)
NO_QUERY_BOB_XML = _replace_query(BOB_XML)
NO_LATEST_BOB_XML = BOB_XML.replace('selected="true"', 'selected="false"')
TOP_SELECTED_BOB_XML = _top_selected(BOB_XML)
OTHER_QUERY_BOB_XML = _replace_query(BOB_XML, "other query")


def _scrolled(hierarchy, shot, changed=True):
    return {
        "screenshot": shot,
        "hierarchy": hierarchy,
        "signature": ac.hierarchy_content_signature(hierarchy),
        "changed": changed,
    }


def _sibling_indicator_xml(indicator="latest", include_query=True):
    """Mirror the real post-scroll X tab row.

    The tab wrapper carries content-desc but selected=false; the selected
    state is exposed by a sibling indicator node whose horizontal span
    exactly matches the selected tab.
    """
    query_node = (
        '<node text="q" class="android.widget.TextView" '
        'bounds="[236,158][644,207]" />' if include_query else ""
    )

    def tab(name, left, right):
        return (
            f'<node text="" content-desc="{name}" selected="false" '
            f'bounds="[{left},100][{right},223]" />'
        )

    spans = {
        "latest": (227, 478),
        "top": (21, 227),
        "narrow": (300, 400),
    }
    indicator_node = ""
    if indicator in spans:
        left, right = spans[indicator]
        indicator_node = (
            f'<node text="" selected="true" bounds="[{left},162][{right},223]" />'
        )
    return (
        '<?xml version="1.0"?><hierarchy rotation="0">'
        + query_node
        + '<node text="" selected="false" bounds="[0,100][1080,223]">'
        + tab("Top", 21, 227)
        + tab("Latest", 227, 478)
        + indicator_node
        + tab("People", 478, 684)
        + "</node></hierarchy>"
    )


class LatestIndicatorParserTests(unittest.TestCase):
    """The real post-scroll tree exposes selection as a sibling indicator."""

    def test_selected_sibling_indicator_marks_latest_selected(self):
        tabs = {
            tab["name"]: tab
            for tab in ac.find_search_tabs(_sibling_indicator_xml("latest"))
        }
        self.assertTrue(tabs["latest"]["selected"])
        self.assertFalse(tabs["top"]["selected"])

    def test_selected_sibling_indicator_marks_top_selected(self):
        tabs = {
            tab["name"]: tab
            for tab in ac.find_search_tabs(_sibling_indicator_xml("top"))
        }
        self.assertTrue(tabs["top"]["selected"])
        self.assertFalse(tabs["latest"]["selected"])

    def test_narrow_selected_indicator_is_not_assigned_to_a_tab(self):
        tabs = {
            tab["name"]: tab
            for tab in ac.find_search_tabs(_sibling_indicator_xml("narrow"))
        }
        self.assertFalse(tabs["latest"]["selected"])
        self.assertFalse(tabs["top"]["selected"])

    def test_no_indicator_keeps_latest_unselected(self):
        tabs = {
            tab["name"]: tab
            for tab in ac.find_search_tabs(_sibling_indicator_xml("none"))
        }
        self.assertFalse(tabs["latest"]["selected"])


class BoundedReverificationUnitTests(unittest.TestCase):
    """Helper-level tests; no device calls and no real sleeping."""

    def test_initial_verified_screen_passes_without_extra_capture(self):
        capture = mock.Mock(
            side_effect=AssertionError("verified initial screen must not recapture")
        )
        result = xc._reverify_search_screen(
            QUERY,
            initial_hierarchy=VALID_XML,
            capture_fn=capture,
            sleep_fn=mock.Mock(),
            clock_fn=lambda: 0.0,
        )
        self.assertTrue(result["verified"])
        self.assertEqual(result["attempts"], 1)
        self.assertIsNone(result["reason"])
        capture.assert_not_called()

    def test_transient_loss_recovers_on_a_fresh_snapshot(self):
        capture = mock.Mock(return_value=VALID_XML)
        sleep = mock.Mock()
        result = xc._reverify_search_screen(
            QUERY,
            initial_hierarchy=NO_QUERY_VALID_XML,
            capture_fn=capture,
            sleep_fn=sleep,
            clock_fn=lambda: 0.0,
            max_attempts=3,
            interval_seconds=0.01,
            timeout_seconds=10.0,
        )
        self.assertTrue(result["verified"])
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["hierarchy"], VALID_XML)
        self.assertEqual(capture.call_count, 1)
        self.assertEqual(sleep.call_count, 1)

    def test_persistent_loss_fails_closed_after_bounded_attempts(self):
        capture = mock.Mock(return_value=NO_QUERY_VALID_XML)
        sleep = mock.Mock()
        result = xc._reverify_search_screen(
            QUERY,
            initial_hierarchy=NO_QUERY_VALID_XML,
            capture_fn=capture,
            sleep_fn=sleep,
            clock_fn=lambda: 0.0,
            max_attempts=3,
            interval_seconds=0.25,
            timeout_seconds=10.0,
        )
        self.assertFalse(result["verified"])
        self.assertEqual(result["attempts"], 3)
        self.assertEqual(result["reason"], "query_not_visible")
        self.assertEqual(capture.call_count, 2)  # initial + two fresh retries
        self.assertEqual(sleep.call_count, 2)  # no sleep after final attempt

    def test_query_missing_but_latest_selected_fails_closed(self):
        result = xc._reverify_search_screen(
            QUERY,
            initial_hierarchy=NO_QUERY_VALID_XML,
            capture_fn=mock.Mock(),
            sleep_fn=mock.Mock(),
            clock_fn=lambda: 0.0,
            max_attempts=1,
            timeout_seconds=10.0,
        )
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "query_not_visible")
        self.assertTrue(result["latest_selected"])
        self.assertFalse(result["query_visible"])

    def test_latest_missing_but_query_visible_fails_closed(self):
        result = xc._reverify_search_screen(
            QUERY,
            initial_hierarchy=NO_LATEST_BOB_XML,
            capture_fn=mock.Mock(),
            sleep_fn=mock.Mock(),
            clock_fn=lambda: 0.0,
            max_attempts=1,
            timeout_seconds=10.0,
        )
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "latest_not_selected")
        self.assertTrue(result["query_visible"])
        self.assertFalse(result["latest_selected"])

    def test_different_query_fails_closed(self):
        result = xc._reverify_search_screen(
            QUERY,
            initial_hierarchy=OTHER_QUERY_BOB_XML,
            capture_fn=mock.Mock(),
            sleep_fn=mock.Mock(),
            clock_fn=lambda: 0.0,
            max_attempts=1,
            timeout_seconds=10.0,
        )
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "query_not_visible")

    def test_another_tab_selected_fails_closed(self):
        result = xc._reverify_search_screen(
            QUERY,
            initial_hierarchy=TOP_SELECTED_BOB_XML,
            capture_fn=mock.Mock(),
            sleep_fn=mock.Mock(),
            clock_fn=lambda: 0.0,
            max_attempts=1,
            timeout_seconds=10.0,
        )
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "latest_not_selected")

    def test_empty_hierarchy_fails_closed(self):
        result = xc._reverify_search_screen(
            QUERY,
            initial_hierarchy="",
            capture_fn=mock.Mock(),
            sleep_fn=mock.Mock(),
            clock_fn=lambda: 0.0,
            max_attempts=1,
            timeout_seconds=10.0,
        )
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "hierarchy_unavailable")

    def test_malformed_hierarchy_fails_closed(self):
        result = xc._reverify_search_screen(
            QUERY,
            initial_hierarchy="<hierarchy>",
            capture_fn=mock.Mock(),
            sleep_fn=mock.Mock(),
            clock_fn=lambda: 0.0,
            max_attempts=1,
            timeout_seconds=10.0,
        )
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "search_results_not_present")

    def test_capture_failure_fails_closed(self):
        capture = mock.Mock(side_effect=RuntimeError("rish timeout"))
        sleep = mock.Mock()
        result = xc._reverify_search_screen(
            QUERY,
            initial_hierarchy=None,
            capture_fn=capture,
            sleep_fn=sleep,
            clock_fn=lambda: 0.0,
            max_attempts=2,
            interval_seconds=0.5,
            timeout_seconds=10.0,
        )
        self.assertFalse(result["verified"])
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["reason"], "hierarchy_capture_failed")
        self.assertEqual(capture.call_count, 2)
        self.assertEqual(sleep.call_count, 1)

    def test_stale_snapshot_is_not_reused_for_a_retry(self):
        stale = NO_QUERY_VALID_XML
        fresh = "<hierarchy></hierarchy>"
        capture = mock.Mock(return_value=fresh)
        result = xc._reverify_search_screen(
            QUERY,
            initial_hierarchy=stale,
            capture_fn=capture,
            sleep_fn=mock.Mock(),
            clock_fn=lambda: 0.0,
            max_attempts=2,
            interval_seconds=0.5,
            timeout_seconds=10.0,
        )
        self.assertFalse(result["verified"])
        self.assertEqual(capture.call_count, 1)
        self.assertEqual(result["hierarchy"], fresh)
        self.assertNotEqual(result["hierarchy"], stale)

    def test_timeout_is_deterministic_and_bounded(self):
        values = iter([0.0, 10.0, 20.0, 30.0])
        sleep = mock.Mock()
        result = xc._reverify_search_screen(
            QUERY,
            initial_hierarchy=NO_QUERY_VALID_XML,
            capture_fn=mock.Mock(return_value=NO_QUERY_VALID_XML),
            sleep_fn=sleep,
            clock_fn=lambda: next(values, 1000.0),
            max_attempts=10,
            interval_seconds=1.0,
            timeout_seconds=5.0,
        )
        self.assertFalse(result["verified"])
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["reason"], "query_not_visible")
        self.assertTrue(result["timed_out"])
        sleep.assert_not_called()

    def test_attempt_details_record_precise_reasons(self):
        result = xc._reverify_search_screen(
            QUERY,
            initial_hierarchy=NO_QUERY_VALID_XML,
            capture_fn=mock.Mock(return_value=NO_LATEST_BOB_XML),
            sleep_fn=mock.Mock(),
            clock_fn=lambda: 0.0,
            max_attempts=2,
            interval_seconds=0.1,
            timeout_seconds=10.0,
        )
        reasons = [item["reason"] for item in result["attempt_details"]]
        self.assertEqual(reasons, ["query_not_visible", "latest_not_selected"])


class PostScrollCollectionIntegrationTests(CollectionTestCase):
    """Production-path tests through run_collection_session()."""

    def test_post_scroll_transient_loss_recovers_and_extracts(self):
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(VALID_XML, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results",
            return_value=_scrolled(NO_QUERY_BOB_XML, self.shot),
        ), mock.patch.object(
            ac, "capture_ui_hierarchy", return_value=BOB_XML
        ):
            candidates, report = self.run_session(
                min_target_candidates=2,
                max_screens_per_query=2,
                max_queries_per_topic=1,
            )

        handles = {candidate["author_handle"] for candidate in candidates}
        self.assertEqual(handles, {"@alice", "@bob"})
        self.assertEqual(report["chrome_reverification_recoveries"], 1)
        self.assertEqual(report["chrome_reverification_failures"], 0)
        self.assertEqual(report["screens_inspected"], 2)
        event = report["chrome_reverification_events"][-1]
        self.assertTrue(event["verified"])
        self.assertTrue(event["recovered"])
        self.assertEqual(event["attempts"], 2)

    def test_post_scroll_persistent_loss_fails_closed_and_preserves_posts(self):
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(VALID_XML, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results",
            return_value=_scrolled(NO_QUERY_BOB_XML, self.shot),
        ), mock.patch.object(
            ac, "capture_ui_hierarchy", return_value=NO_QUERY_BOB_XML
        ), mock.patch.object(
            xc, "MAX_CHROME_RECHECK_ATTEMPTS", 2
        ):
            candidates, report = self.run_session(
                min_target_candidates=99,
                max_screens_per_query=4,
                max_queries_per_topic=1,
            )

        self.assertEqual(
            [candidate["author_handle"] for candidate in candidates],
            ["@alice"],
        )
        self.assertEqual(report["posts_detected"], 1)
        self.assertEqual(report["chrome_reverification_failures"], 1)
        self.assertEqual(report["chrome_reverification_attempts"], 2)
        self.assertEqual(report["screens_inspected"], 2)
        self.assertTrue(
            any("post-scroll" in error.lower() for error in report["errors"])
        )
        self.assertTrue(
            all(
                "Bob" not in (item.get("author") or "")
                for item in report["rejection_details"]
            )
        )

    def test_post_scroll_latest_missing_fails_closed(self):
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(VALID_XML, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results",
            return_value=_scrolled(NO_LATEST_BOB_XML, self.shot),
        ), mock.patch.object(
            ac, "capture_ui_hierarchy", return_value=NO_LATEST_BOB_XML
        ), mock.patch.object(
            xc, "MAX_CHROME_RECHECK_ATTEMPTS", 2
        ):
            candidates, report = self.run_session(
                min_target_candidates=99,
                max_screens_per_query=4,
                max_queries_per_topic=1,
            )

        self.assertEqual(
            [candidate["author_handle"] for candidate in candidates],
            ["@alice"],
        )
        self.assertEqual(report["posts_detected"], 1)
        event = report["chrome_reverification_events"][-1]
        self.assertEqual(event["reason"], "latest_not_selected")
        self.assertFalse(event["verified"])

    def test_post_scroll_different_query_fails_closed(self):
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(VALID_XML, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results",
            return_value=_scrolled(OTHER_QUERY_BOB_XML, self.shot),
        ), mock.patch.object(
            ac, "capture_ui_hierarchy", return_value=OTHER_QUERY_BOB_XML
        ), mock.patch.object(
            xc, "MAX_CHROME_RECHECK_ATTEMPTS", 2
        ):
            candidates, report = self.run_session(
                min_target_candidates=99,
                max_screens_per_query=4,
                max_queries_per_topic=1,
            )

        self.assertEqual(
            [candidate["author_handle"] for candidate in candidates],
            ["@alice"],
        )
        event = report["chrome_reverification_events"][-1]
        self.assertEqual(event["reason"], "query_not_visible")

    def test_post_scroll_other_tab_selected_fails_closed(self):
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(VALID_XML, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results",
            return_value=_scrolled(TOP_SELECTED_BOB_XML, self.shot),
        ), mock.patch.object(
            ac, "capture_ui_hierarchy", return_value=TOP_SELECTED_BOB_XML
        ), mock.patch.object(
            xc, "MAX_CHROME_RECHECK_ATTEMPTS", 2
        ):
            candidates, report = self.run_session(
                min_target_candidates=99,
                max_screens_per_query=4,
                max_queries_per_topic=1,
            )

        self.assertEqual(
            [candidate["author_handle"] for candidate in candidates],
            ["@alice"],
        )
        event = report["chrome_reverification_events"][-1]
        self.assertEqual(event["reason"], "latest_not_selected")

    def test_reverification_does_not_duplicate_extraction_or_records(self):
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(VALID_XML, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results",
            return_value=_scrolled(NO_QUERY_VALID_XML, self.shot),
        ), mock.patch.object(
            ac, "capture_ui_hierarchy", return_value=VALID_XML
        ):
            candidates, report = self.run_session(
                min_target_candidates=99,
                max_screens_per_query=2,
                max_queries_per_topic=1,
            )

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["author_handle"], "@alice")
        self.assertEqual(report["posts_detected"], 2)
        self.assertGreaterEqual(report["duplicates_skipped"], 1)

    def test_reverification_uses_the_scroll_snapshot_not_the_previous_screen(self):
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(VALID_XML, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results",
            return_value=_scrolled(NO_QUERY_BOB_XML, self.shot),
        ), mock.patch.object(
            ac, "capture_ui_hierarchy", return_value=NO_QUERY_BOB_XML
        ), mock.patch.object(
            xc, "_reverify_search_screen",
            wraps=xc._reverify_search_screen,
        ) as reverify, mock.patch.object(
            xc, "MAX_CHROME_RECHECK_ATTEMPTS", 1
        ):
            self.run_session(
                min_target_candidates=99,
                max_screens_per_query=2,
                max_queries_per_topic=1,
            )

        reverify.assert_called_once()
        self.assertEqual(
            reverify.call_args.kwargs["initial_hierarchy"], NO_QUERY_BOB_XML
        )
        self.assertNotEqual(
            reverify.call_args.kwargs["initial_hierarchy"], VALID_XML
        )

    def test_recovery_after_scroll_exception_uses_fresh_reverification(self):
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(EMPTY_XML, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results",
            side_effect=RuntimeError("Request timeout."),
        ), mock.patch.object(
            ac, "capture_ui_hierarchy",
            side_effect=[
                NO_QUERY_BOB_XML,  # screen-1 extraction refresh
                NO_QUERY_BOB_XML,  # scroll-recovery snapshot
                BOB_XML,           # bounded reverification retry
            ],
        ):
            candidates, report = self.run_session(
                min_target_candidates=2,
                max_screens_per_query=2,
                max_queries_per_topic=1,
                max_extraction_retries=0,
            )

        handles = {candidate["author_handle"] for candidate in candidates}
        self.assertEqual(handles, {"@bob"})
        self.assertEqual(report["chrome_reverification_recoveries"], 1)
        self.assertTrue(
            any("scroll failed" in error for error in report["errors"])
        )

    def test_initial_verified_query_path_is_unchanged(self):
        verified_opened = {
            "query": QUERY,
            "hierarchy": VALID_XML,
            "screenshot": self.shot,
            "search_verified": True,
            "verified_query": QUERY,
            "verified_at": "2026-01-01T00:00:00+00:00",
        }
        with mock.patch.object(
            ac, "open_x_search", return_value=verified_opened
        ), mock.patch.object(
            ac, "capture_ui_hierarchy", return_value=VALID_XML
        ):
            candidates, report = self.run_session(
                topics=[{
                    "topic": "AI & Machine Learning",
                    "primary_query": QUERY,
                    "alternatives": [],
                    "terms": ["ai"],
                }],
                max_queries_per_topic=1,
            )

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["author_handle"], "@alice")
        self.assertEqual(report["chrome_reverification_failures"], 0)

    def test_bounded_attempts_and_sleeps_in_session(self):
        with mock.patch.object(
            ac, "open_x_search", return_value=opened(VALID_XML, self.shot)
        ), mock.patch.object(
            ac, "scroll_x_results",
            return_value=_scrolled(NO_QUERY_BOB_XML, self.shot),
        ), mock.patch.object(
            ac, "capture_ui_hierarchy", return_value=NO_QUERY_BOB_XML
        ), mock.patch.object(
            xc, "MAX_CHROME_RECHECK_ATTEMPTS", 3
        ), mock.patch.object(
            xc, "CHROME_RECHECK_INTERVAL_SECONDS", 0.25
        ), mock.patch.object(
            xc, "CHROME_RECHECK_TIMEOUT_SECONDS", 30.0
        ), mock.patch.object(
            xc, "MAX_CHROME_RESTORATION_ACTIONS", 0
        ), mock.patch.object(
            xc, "_current_foreground_package",
            return_value={"ok": False, "package": "com.termux", "reason": "test"},
        ):
            _, report = self.run_session(
                min_target_candidates=99,
                max_screens_per_query=4,
                max_queries_per_topic=1,
            )

        self.assertEqual(report["chrome_reverification_attempts"], 3)
        self.assertEqual(report["chrome_reverification_failures"], 1)
        self.assertEqual(report["chrome_reverification_events"][-1]["attempts"], 3)
        self.assertEqual(xc.time.sleep.call_count, 2)


if __name__ == "__main__":
    unittest.main()
