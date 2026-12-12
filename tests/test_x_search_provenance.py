"""TDD: strict X search navigation, query verification and provenance."""

import unittest
from pathlib import Path
from unittest import mock

import android_control as ac
import x_collection as xc

QUERY = "ai agents benchmark research"


def _toolbar_query(query=QUERY, top=158, bottom=207):
    return (
        '<node index="0" text="%s" resource-id="" class="android.widget.TextView" '
        'bounds="[236,%d][803,%d]" />' % (query, top, bottom)
    )


def _tabs(latest_selected=False):
    def tab(name, left, right, selected):
        return (
            '<node text="" selected="%s" bounds="[%d,264][%d,387]">'
            '<node text="%s" content-desc="%s" selected="false" '
            'bounds="[%d,264][%d,387]" /></node>'
            % (str(selected).lower(), left, right, name, name, left, right)
        )
    return (tab("Top", 21, 233, not latest_selected)
            + tab("Latest", 233, 445, latest_selected)
            + tab("People", 445, 657, False))


def _search_xml(query=QUERY, latest_selected=False):
    return ('<?xml version="1.0"?><hierarchy rotation="0">'
            + _toolbar_query(query) + _tabs(latest_selected)
            + "</hierarchy>")


class SearchQueryVerificationTests(unittest.TestCase):
    def test_exact_toolbar_query_is_verified(self):
        self.assertTrue(ac.search_query_visible(_search_xml(), QUERY))

    def test_query_only_in_post_body_is_rejected(self):
        xml = ('<?xml version="1.0"?><hierarchy rotation="0">'
               '<node text="someone posted %s about benchmarks" bounds="[0,900][1000,1000]" />'
               % QUERY + _tabs() + "</hierarchy>")
        self.assertFalse(ac.search_query_visible(xml, QUERY))

    def test_different_query_is_rejected(self):
        self.assertFalse(ac.search_query_visible(_search_xml(), "other query"))


class OpenXSearchFailureTests(unittest.TestCase):
    def _open(self, xml):
        with mock.patch.object(ac, "ensure_auto_rotate_disabled"), \
             mock.patch.object(ac, "_run_device_command", return_value="Starting: Intent"), \
             mock.patch.object(ac, "capture_ui_hierarchy", return_value=xml), \
             mock.patch.object(ac, "capture_screen",
                               return_value=Path("s.png")), \
             mock.patch.object(ac.time, "sleep"):
            return ac.open_x_search(QUERY, max_wait_seconds=1)

    def test_query_not_displayed_fails_with_search_navigation_failed(self):
        # Tabs are present but the submitted query is not displayed: the
        # screen might be Home or a stale search. Must never be accepted.
        xml = ('<?xml version="1.0"?><hierarchy rotation="0">'
               + _tabs() + "</hierarchy>")
        with self.assertRaises(RuntimeError) as cm:
            self._open(xml)
        self.assertIn("SEARCH_NAVIGATION_FAILED", str(cm.exception))

    def test_verified_open_includes_provenance(self):
        result = self._open(_search_xml())
        self.assertTrue(result["search_verified"])
        self.assertEqual(result["verified_query"], QUERY)
        self.assertTrue(result["verified_at"])


class CollectorProvenanceTests(unittest.TestCase):
    def test_explicitly_unverified_search_state_is_rejected(self):
        self.assertFalse(xc._search_state_verified(
            {"query": QUERY, "search_verified": False}, QUERY))

    def test_query_mismatch_is_rejected(self):
        self.assertFalse(xc._search_state_verified(
            {"query": QUERY, "search_verified": True,
             "verified_query": "another query"}, QUERY))

    def test_verified_state_accepted(self):
        self.assertTrue(xc._search_state_verified(
            {"query": QUERY, "search_verified": True,
             "verified_query": QUERY, "verified_at": "now"}, QUERY))

    def test_top_selected_screen_is_not_latest(self):
        """Per-screen Latest gate: a Top-selected screen must be rejected."""
        xml = ('<?xml version="1.0"?><hierarchy rotation="0">'
               + _toolbar_query() + _tabs(latest_selected=False)
               + "</hierarchy>")
        self.assertFalse(xc._latest_selected(xml))


class LatestFailureCodeTests(unittest.TestCase):
    def test_missing_tabs_reports_latest_not_verified(self):
        with mock.patch.object(ac, "capture_ui_hierarchy",
                               return_value='<hierarchy rotation="0" />'), \
             mock.patch.object(ac.time, "sleep"):
            result = ac.select_latest_tab(max_retries=1)
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "LATEST_NOT_VERIFIED")


if __name__ == "__main__":
    unittest.main()
