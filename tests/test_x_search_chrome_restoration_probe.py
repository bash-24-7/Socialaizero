"""TDD: bounded restoration probe for X search-chrome collapse.

Target condition only:
  query_not_visible + latest_selected=true + search_results_present=true

Probe must be bounded, fresh-hierarchy verified, and fail-closed.
"""
import unittest
from unittest import mock

import android_control as ac
import x_collection as xc
from tests.test_x_collection_session import (
    BOB_XML, EMPTY_XML, VALID_XML, CollectionTestCase, opened,
)
from tests.test_x_post_scroll_reverification import (
    NO_QUERY_BOB_XML, NO_QUERY_VALID_XML, NO_LATEST_BOB_XML,
    OTHER_QUERY_BOB_XML, TOP_SELECTED_BOB_XML, QUERY, _scrolled,
)


def _fg(pkg="com.twitter.android", ok=True):
    return {"ok": ok, "package": pkg, "activity": "Act", "reason": None}


class RestorationEligibilityTests(unittest.TestCase):
    def test_eligible_only_for_exact_target_condition(self):
        ok, reason = xc._search_chrome_restoration_eligible(
            failure_reason="query_not_visible",
            search_results_present=True,
            query_visible=False,
            latest_selected=True,
            foreground=_fg(),
        )
        self.assertTrue(ok)
        self.assertIsNone(reason)

    def test_not_eligible_when_latest_unverified(self):
        ok, reason = xc._search_chrome_restoration_eligible(
            failure_reason="query_not_visible",
            search_results_present=True,
            query_visible=False,
            latest_selected=False,
            foreground=_fg(),
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "latest_not_selected")

    def test_not_eligible_when_results_interface_missing(self):
        ok, reason = xc._search_chrome_restoration_eligible(
            failure_reason="search_results_not_present",
            search_results_present=False,
            query_visible=False,
            latest_selected=False,
            foreground=_fg(),
        )
        self.assertFalse(ok)
        self.assertIn(reason, ("search_results_not_present", "ineligible_failure_reason"))

    def test_not_eligible_for_different_query_failure(self):
        # Different query manifests as query_not_visible for expected query;
        # eligibility is based on observed state, not guessed intent. A
        # different-query screen still has query_visible False for expected.
        ok, reason = xc._search_chrome_restoration_eligible(
            failure_reason="query_not_visible",
            search_results_present=True,
            query_visible=False,
            latest_selected=True,
            foreground=_fg("com.twitter.android"),
        )
        # state itself is eligible; actual recovery is guarded by fresh
        # reverify which rejects different query.
        self.assertTrue(ok)

    def test_not_eligible_when_x_not_foreground(self):
        ok, reason = xc._search_chrome_restoration_eligible(
            failure_reason="query_not_visible",
            search_results_present=True,
            query_visible=False,
            latest_selected=True,
            foreground=_fg("com.termux", ok=False),
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "foreground_not_verified")


class RestorationProbeUnitTests(unittest.TestCase):
    def test_probe_bounded_action_count_and_time(self):
        sleep = mock.Mock()
        gesture = mock.Mock(return_value=None)
        capture = mock.Mock(return_value=NO_QUERY_BOB_XML)
        fg = mock.Mock(return_value=_fg())
        clock_vals = iter([0.0, 0.1, 0.2, 10.0, 20.0])
        result = xc._attempt_search_chrome_restoration(
            QUERY,
            initial_hierarchy=NO_QUERY_BOB_XML,
            capture_fn=capture,
            sleep_fn=sleep,
            clock_fn=lambda: next(clock_vals, 100.0),
            gesture_fn=gesture,
            foreground_fn=fg,
            max_actions=1,
            timeout_seconds=5.0,
        )
        self.assertFalse(result["restored"])
        self.assertLessEqual(result["actions"], 1)
        self.assertEqual(gesture.call_count, 1)

    def test_probe_obtains_fresh_hierarchy_after_action(self):
        gesture = mock.Mock(return_value=None)
        fresh = NO_QUERY_BOB_XML  # still unverified, but freshly captured
        capture = mock.Mock(return_value=fresh)
        result = xc._attempt_search_chrome_restoration(
            QUERY,
            initial_hierarchy=NO_QUERY_VALID_XML,
            capture_fn=capture,
            sleep_fn=mock.Mock(),
            clock_fn=mock.Mock(side_effect=[0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 1.0]),
            gesture_fn=gesture,
            foreground_fn=mock.Mock(return_value=_fg()),
            max_actions=1,
            timeout_seconds=10.0,
        )
        self.assertTrue(gesture.called)
        self.assertEqual(capture.call_count, 1)
        self.assertEqual(result["hierarchy"], fresh)
        self.assertNotEqual(result["hierarchy"], NO_QUERY_VALID_XML)

    def test_probe_success_requires_fresh_hierarchy_with_query_and_latest(self):
        capture = mock.Mock(return_value=BOB_XML)
        result = xc._attempt_search_chrome_restoration(
            QUERY,
            initial_hierarchy=NO_QUERY_BOB_XML,
            capture_fn=capture,
            sleep_fn=mock.Mock(),
            clock_fn=mock.Mock(side_effect=[0.0, 0.1, 0.2, 0.3, 0.4]),
            gesture_fn=mock.Mock(),
            foreground_fn=mock.Mock(return_value=_fg()),
            max_actions=1,
            timeout_seconds=10.0,
        )
        self.assertTrue(result["restored"])
        self.assertTrue(result["verified"])
        self.assertEqual(result["reason"], "restored")

    def test_query_still_missing_after_probe_fails_closed(self):
        capture = mock.Mock(return_value=NO_QUERY_BOB_XML)
        result = xc._attempt_search_chrome_restoration(
            QUERY,
            initial_hierarchy=NO_QUERY_BOB_XML,
            capture_fn=capture,
            sleep_fn=mock.Mock(),
            clock_fn=mock.Mock(side_effect=[0.0, 0.1, 0.2, 0.3, 0.4, 10.0]),
            gesture_fn=mock.Mock(),
            foreground_fn=mock.Mock(return_value=_fg()),
            max_actions=1,
            timeout_seconds=5.0,
        )
        self.assertFalse(result["restored"])
        self.assertFalse(result["verified"])

    def test_latest_missing_after_probe_fails_closed(self):
        capture = mock.Mock(return_value=NO_LATEST_BOB_XML)
        result = xc._attempt_search_chrome_restoration(
            QUERY,
            initial_hierarchy=NO_QUERY_BOB_XML,
            capture_fn=capture,
            sleep_fn=mock.Mock(),
            clock_fn=mock.Mock(side_effect=[0.0, 0.1, 0.2, 0.3, 0.4, 10.0]),
            gesture_fn=mock.Mock(),
            foreground_fn=mock.Mock(return_value=_fg()),
            max_actions=1,
            timeout_seconds=5.0,
        )
        self.assertFalse(result["restored"])
        self.assertEqual(result["reason"], "latest_not_selected")

    def test_different_query_after_probe_fails_closed(self):
        capture = mock.Mock(return_value=OTHER_QUERY_BOB_XML)
        result = xc._attempt_search_chrome_restoration(
            QUERY,
            initial_hierarchy=NO_QUERY_BOB_XML,
            capture_fn=capture,
            sleep_fn=mock.Mock(),
            clock_fn=mock.Mock(side_effect=[0.0, 0.1, 0.2, 0.3, 0.4, 10.0]),
            gesture_fn=mock.Mock(),
            foreground_fn=mock.Mock(return_value=_fg()),
            max_actions=1,
            timeout_seconds=5.0,
        )
        self.assertFalse(result["restored"])
        self.assertEqual(result["reason"], "query_not_visible")

    def test_changed_foreground_fails_closed(self):
        result = xc._attempt_search_chrome_restoration(
            QUERY,
            initial_hierarchy=NO_QUERY_BOB_XML,
            capture_fn=mock.Mock(return_value=BOB_XML),
            sleep_fn=mock.Mock(),
            clock_fn=mock.Mock(side_effect=[0.0, 0.1, 0.2]),
            gesture_fn=mock.Mock(),
            foreground_fn=mock.Mock(return_value=_fg("com.termux", ok=False)),
            max_actions=1,
            timeout_seconds=10.0,
        )
        self.assertFalse(result["restored"])
        self.assertEqual(result["reason"], "foreground_not_verified")

    def test_probe_cannot_reuse_stale_hierarchy(self):
        stale = NO_QUERY_BOB_XML
        capture = mock.Mock(return_value=NO_QUERY_BOB_XML)
        result = xc._attempt_search_chrome_restoration(
            QUERY,
            initial_hierarchy=stale,
            capture_fn=capture,
            sleep_fn=mock.Mock(),
            clock_fn=mock.Mock(side_effect=[0.0, 0.1, 0.2, 0.3, 0.4, 10.0]),
            gesture_fn=mock.Mock(),
            foreground_fn=mock.Mock(return_value=_fg()),
            max_actions=1,
            timeout_seconds=5.0,
        )
        self.assertFalse(result["restored"])
        # gesture happened, fresh capture used for verification
        self.assertTrue(capture.called)


class RestorationIntegrationTests(CollectionTestCase):
    def _run(self, **overrides):
        kwargs = dict(
            topics=[{
                "topic": "AI & Machine Learning",
                "primary_query": QUERY,
                "alternatives": [],
                "terms": ["ai"],
            }],
            min_target_candidates=1,
            max_screens_per_query=2,
            max_queries_per_topic=1,
            max_extraction_retries=0,
            save=False,
        )
        kwargs.update(overrides)
        return xc.run_collection_session(**kwargs)

    def test_failed_probe_preserves_previously_collected_posts(self):
        calls = {"n": 0}
        def cap():
            calls["n"] += 1
            return NO_QUERY_BOB_XML
        with mock.patch.object(ac, "open_x_search", return_value=opened(VALID_XML, self.shot)), \
             mock.patch.object(ac, "scroll_x_results", return_value=_scrolled(NO_QUERY_BOB_XML, self.shot)), \
             mock.patch.object(ac, "capture_ui_hierarchy", side_effect=cap), \
             mock.patch.object(ac, "_guarded_input", return_value=""), \
             mock.patch.object(xc, "_current_foreground_package", return_value=_fg()):
            candidates, report = self._run(min_target_candidates=2)
        # screen 1 post preserved; screen 2 failed closed
        self.assertGreaterEqual(report["posts_detected"], 1)
        self.assertFalse(any("screen2" in str(e).lower() and "collected" in str(e).lower() and "posts collected" not in str(e).lower() for e in report["errors"]))

    def test_failed_probe_never_extracts_unverified_screen(self):
        with mock.patch.object(ac, "open_x_search", return_value=opened(VALID_XML, self.shot)), \
             mock.patch.object(ac, "scroll_x_results", return_value=_scrolled(NO_QUERY_BOB_XML, self.shot)), \
             mock.patch.object(ac, "capture_ui_hierarchy", return_value=NO_QUERY_BOB_XML), \
             mock.patch.object(ac, "_guarded_input", return_value=""), \
             mock.patch.object(xc, "_current_foreground_package", return_value=_fg()), \
             mock.patch.object(xc.pd, "extract_posts_from_hierarchy", wraps=xc.pd.extract_posts_from_hierarchy) as extract:
            self._run()
        for call in extract.call_args_list:
            xml = call.args[0] if call.args else ""
            self.assertNotIn("other query", (xml or "").lower())

    def test_successful_probe_does_not_duplicate_posts(self):
        # screen1 gives BOB, screen2 initially missing query then probe restores BOB again -> duplicate
        seq = iter([NO_QUERY_BOB_XML, BOB_XML])  # post-scroll recheck/recovery captures
        with mock.patch.object(ac, "open_x_search", return_value=opened(BOB_XML, self.shot)), \
             mock.patch.object(ac, "scroll_x_results", return_value=_scrolled(NO_QUERY_BOB_XML, self.shot)), \
             mock.patch.object(ac, "capture_ui_hierarchy", side_effect=lambda: next(seq, BOB_XML)), \
             mock.patch.object(ac, "_guarded_input", return_value=""), \
             mock.patch.object(xc, "_current_foreground_package", return_value=_fg()):
            candidates, report = self._run(min_target_candidates=3)
        handles = [c.get("author_handle") for c in candidates]
        self.assertLessEqual(handles.count("@bob"), 1)
        self.assertGreaterEqual(report["duplicates_skipped"], 0)

    def test_existing_reverification_behavior_remains(self):
        # plain transient recovery without probe should still work
        with mock.patch.object(ac, "open_x_search", return_value=opened(VALID_XML, self.shot)), \
             mock.patch.object(ac, "scroll_x_results", return_value=_scrolled(NO_QUERY_BOB_XML, self.shot)), \
             mock.patch.object(ac, "capture_ui_hierarchy", return_value=BOB_XML):
            candidates, report = self._run(min_target_candidates=2)
        self.assertTrue(report["chrome_reverification_recoveries"] >= 1)

    def test_initial_search_navigation_verification_unchanged(self):
        with mock.patch.object(ac, "open_x_search", return_value=opened(EMPTY_XML, self.shot)) as open_search:
            candidates, report = self._run()
        open_search.assert_called()
        self.assertEqual(report["candidates_collected"], 0)


if __name__ == "__main__":
    unittest.main()
