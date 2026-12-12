"""Focused regressions for X discovery provenance and capture eligibility.

All Android boundaries are mocked. These tests never perform device, network,
or publishing actions.
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import android_control as ac
import post_detector as pd
import x_collection as xc
import x_touch
from tests.test_x_post_extraction import post_block, wrap


VALID_TEXT = "A new AI model released today with benchmark results"


def _search_screen(inner="", *, latest_selected=True):
    """Synthetic X search screen with an exact query and a real tab row."""
    latest_wrapper_selected = "true" if latest_selected else "false"
    chrome = (
        '<node text="q" class="android.widget.TextView" '
        'bounds="[236,10][803,40]" />'
        '<node text="" selected="false" bounds="[21,50][233,80]">'
        '<node text="Top" content-desc="Top" selected="false" '
        'bounds="[21,50][233,80]" /></node>'
        f'<node text="" selected="{latest_wrapper_selected}" '
        'bounds="[233,50][445,80]">'
        '<node text="Latest" content-desc="Latest" selected="false" '
        'bounds="[233,50][445,80]" /></node>'
    )
    return wrap(chrome + inner)


def _post_xml(*, view_more=False, latest_selected=True):
    block, _ = post_block(
        "Alice", "@alice", "3h", VALID_TEXT, 100, 300, show_more=True
    )
    if view_more:
        block = block.replace('text="Show more"', 'text="View more"')
    return _search_screen(block, latest_selected=latest_selected)


class EmptyExtractionRefreshProvenanceTests(unittest.TestCase):
    def test_refresh_without_latest_proof_collects_nothing(self):
        initial_xml = _post_xml()
        refreshed_xml = _post_xml(latest_selected=False)
        # The refreshed screen still proves the exact query and tab row, but
        # Latest is not positively selected on that same hierarchy.
        self.assertTrue(xc._verified_search_screen(refreshed_xml, "q"))
        self.assertFalse(xc._latest_selected(refreshed_xml))

        real_extract = pd.extract_posts_from_hierarchy
        extracted = []

        def extract_side_effect(xml=""):
            extracted.append(xml)
            if len(extracted) == 1:
                return []
            return real_extract(xml)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shot = root / "screen.png"
            shot.write_bytes(b"png")
            opened = {
                "query": "q",
                "hierarchy": initial_xml,
                "screenshot": str(shot),
                "search_verified": True,
                "verified_query": None,
                "verified_at": "2026-01-01T00:00:00+00:00",
            }
            with mock.patch.object(pd, "SAVE_FILE", root / "captured.json"), \
                 mock.patch.object(xc, "REJECTED_FILE", root / "rejected.json"), \
                 mock.patch.object(xc, "STATE_FILE", root / "state.json"), \
                 mock.patch.object(xc, "HIERARCHY_ARCHIVE_DIR", root / "hier"), \
                 mock.patch.object(ac, "open_x_search", return_value=opened), \
                 mock.patch.object(
                     ac, "select_latest_tab",
                     return_value={"verified": True, "reason": None},
                 ), \
                 mock.patch.object(
                     ac, "capture_ui_hierarchy", return_value=refreshed_xml
                 ), \
                 mock.patch.object(ac, "capture_screen", return_value=str(shot)), \
                 mock.patch.object(
                     ac, "archive_screenshot",
                     side_effect=lambda src, label: root / f"{label}.png",
                 ), \
                 mock.patch.object(
                     pd, "extract_posts_from_hierarchy",
                     side_effect=extract_side_effect,
                 ):
                candidates, report = xc.run_collection_session(
                    topics=[{
                        "topic": "AI & Machine Learning",
                        "primary_query": "q",
                        "alternatives": [],
                        "terms": ["ai", "model"],
                    }],
                    max_duration_seconds=60,
                    max_screens_per_query=1,
                    max_extraction_retries=1,
                    min_target_candidates=1,
                    max_total_candidates=1,
                    save=False,
                )

        self.assertEqual(candidates, [])
        self.assertEqual(len(extracted), 1, "unverified refresh was extracted")
        self.assertNotIn(refreshed_xml, extracted)
        self.assertGreaterEqual(report["latest_verification_failures"], 1)
        self.assertTrue(any(
            "LATEST_NOT_VERIFIED" in error
            and "refresh" in error.lower()
            for error in report["errors"]
        ), report["errors"])


class StandaloneViewMoreTests(unittest.TestCase):
    def test_standalone_view_more_is_unresolved_and_not_in_post_text(self):
        record = pd.extract_posts_from_hierarchy(_post_xml(view_more=True))[0]

        self.assertNotIn("View more", record["text"])
        self.assertNotEqual(record["completeness"], "COMPLETE")
        self.assertEqual(record["completeness"], "TRUNCATED")
        marker = record["show_more"]
        self.assertIsNotNone(marker)
        self.assertEqual(marker["text"], "View more")
        self.assertIs(marker["tap_available"], False)
        for coordinate in ("left", "top", "right", "bottom",
                           "center_x", "center_y"):
            self.assertNotIn(coordinate, marker)

        validation = pd.validate_post_record({
            **record,
            "hierarchy_evidence": "evidence.xml",
        })
        self.assertEqual(validation["validation_status"], "NEEDS_REVIEW")
        self.assertIn("TRUNCATED_POST", validation["rejection_reasons"])

    def test_exact_standalone_ocr_view_more_is_not_tappable(self):
        words = [
            {"text": "View", "left": 100, "top": 500, "width": 48,
             "height": 30, "confidence": 95},
            {"text": "more", "left": 150, "top": 500, "width": 48,
             "height": 30, "confidence": 95},
        ]
        line = {"top": 500, "words": words}
        self.assertEqual(pd.clean_ocr_line(line), "")
        self.assertIsNone(pd.detect_show_more_button(line))
        self.assertFalse(pd._is_exact_expandable_control({
            "text": "View more", "tap_available": False,
        }))
        self.assertTrue(pd._is_exact_expandable_control({
            "text": "Show more",
        }))

        def ocr_line(parts, top):
            return {
                "top": top,
                "text": " ".join(parts),
                "words": [
                    {
                        "text": text,
                        "left": 100 + index * 90,
                        "top": top,
                        "width": 80,
                        "height": 30,
                        "confidence": 95,
                    }
                    for index, text in enumerate(parts)
                ],
            }

        posts = pd.detect_posts([
            ocr_line(["@alice", "3h"], 100),
            ocr_line(["Body"], 200),
            ocr_line(["View more"], 250),
        ])
        self.assertEqual(posts[0]["completeness"], "TRUNCATED")
        self.assertEqual(posts[0]["show_more"]["text"], "View more")

    def test_collection_never_taps_unresolved_view_more(self):
        xml = _post_xml(view_more=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shot = root / "screen.png"
            shot.write_bytes(b"png")
            opened = {
                "query": "q",
                "hierarchy": xml,
                "screenshot": str(shot),
                "search_verified": True,
                "verified_query": None,
                "verified_at": "2026-01-01T00:00:00+00:00",
            }
            with mock.patch.object(pd, "SAVE_FILE", root / "captured.json"), \
                 mock.patch.object(xc, "REJECTED_FILE", root / "rejected.json"), \
                 mock.patch.object(xc, "STATE_FILE", root / "state.json"), \
                 mock.patch.object(xc, "HIERARCHY_ARCHIVE_DIR", root / "hier"), \
                 mock.patch.object(ac, "open_x_search", return_value=opened), \
                 mock.patch.object(
                     ac, "select_latest_tab",
                     return_value={"verified": True, "reason": None},
                 ), \
                 mock.patch.object(ac, "capture_screen", return_value=str(shot)), \
                 mock.patch.object(
                     ac, "archive_screenshot",
                     side_effect=lambda src, label: root / f"{label}.png",
                 ), \
                 mock.patch.object(x_touch, "tap_and_verify") as tap:
                candidates, report = xc.run_collection_session(
                    topics=[{
                        "topic": "AI & Machine Learning",
                        "primary_query": "q",
                        "alternatives": [],
                        "terms": ["ai", "model"],
                    }],
                    max_duration_seconds=60,
                    max_screens_per_query=1,
                    min_target_candidates=1,
                    max_total_candidates=1,
                    save=False,
                )

        self.assertEqual(candidates, [])
        tap.assert_not_called()
        self.assertEqual(report.get("expansion_skipped_unresolved"), 1)


class CaptureEvidenceEligibilityTests(unittest.TestCase):
    def test_label_only_capture_is_not_verified(self):
        record = {
            "completeness": "COMPLETE",
            "capture_status": "CAPTURE_COMPLETE_VERIFIED",
            "stitch_status": "STITCH_VERIFIED",
        }
        self.assertFalse(pd.capture_is_verified(record))
        record["capture_evidence"] = {}
        self.assertFalse(pd.capture_is_verified(record))

    def test_positive_capture_evidence_is_accepted(self):
        record = {
            "completeness": "COMPLETE",
            "capture_status": "CAPTURE_COMPLETE_VERIFIED",
            "stitch_status": "STITCH_VERIFIED",
            "capture_evidence": {
                "status": "CAPTURE_COMPLETE_VERIFIED",
                "review_reasons": [],
                "hierarchy_proof": {"verified": True, "reasons": []},
            },
        }
        self.assertTrue(pd.capture_is_verified(record))


if __name__ == "__main__":
    unittest.main()
