"""TDD: verified multi-node XML hierarchy capture.

A complete X post can be split across several Android accessibility text
nodes. These tests pin the proof contract before implementation: visual
order, provenance, duplicate handling, association, boundary, controls,
exact expected text, and preservation of parser-COMPLETE vs capture-verified.
"""

import hashlib
import html
import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

import full_post_capture as fpc
import post_detector


PART1 = "First visible body sentence."
PART2 = "Second body sentence."
PART3 = "Third body sentence."
EXPECTED = " ".join((PART1, PART2, PART3))

CANDIDATE_ID = "cand_c77325cc680c5bb000b1a38e11fc7a8d"
CANDIDATE_HANDLE = "@xingyuwang"
CANDIDATE_AUTHOR = "inKerk | 硬核老王"
CANDIDATE_XML = (
    "/data/data/com.termux/files/usr/tmp/opencode/"
    "fresh_collect_persistent_1795640535/hierarchy/"
    "20261125T210402295134_AI_Machine_Learning_new_AI_model_released_screen3.xml"
)
C1_PART1 = (
    "Claude got 26% on the first 50 mazes when answering in text. The small "
    "Transformer it designed solved all 1,000. We already ask AI to write "
    "scripts for repeatable work. Now it can build a model for the job, too."
)
C1_PART2 = "AI Can Write Scripts. Now It Can Build a Small Model for the Job"
C1_PART3 = (
    "TL;DR: I used to have AI turn the repeatable parts of my daily work into "
    "Python. In a new maze experiment, Claude went further: it wrote a small "
    "model’s weights, and the model beat Claude at the task"
)
C1_EXPECTED = " ".join((C1_PART1, C1_PART2, C1_PART3))
C1_SHA256 = "725724a1325c2aa50e71717a0f967793665da3db24a17a5628195325fc9f2adb"
C1_BOUNDARY = {
    "top": 1832,
    "handle": "@EverymansAI",
    "source": "hierarchy",
}


def _node(text, top, bottom, *, left=165, right=1000, desc="", index=0,
          resource_id="", class_name="android.widget.TextView"):
    return (
        '<node index="%d" text="%s" resource-id="%s" class="%s" '
        'package="com.twitter.android" content-desc="%s" checkable="false" '
        'checked="false" clickable="false" enabled="true" focusable="false" '
        'focused="false" scrollable="false" long-clickable="false" '
        'password="false" selected="false" bounds="[%d,%d][%d,%d]" />'
        % (
            index,
            html.escape(text),
            html.escape(resource_id),
            html.escape(class_name),
            html.escape(desc),
            left, top, right, bottom,
        )
    )


def _wrapper(nodes, top, bottom, resource_id=""):
    return (
        '<node index="0" text="" resource-id="%s" class="android.view.View" '
        'package="com.twitter.android" content-desc="" checkable="false" '
        'checked="false" clickable="false" enabled="true" focusable="false" '
        'focused="false" scrollable="false" long-clickable="false" '
        'password="false" selected="false" bounds="[0,%d][1080,%d]">%s</node>'
        % (html.escape(resource_id), top, bottom, "".join(nodes))
    )


def _synthetic_xml(*, shuffle=False, duplicate=False, overlap=False,
                   extra_control=None, shared_wrapper=True,
                   contamination_node=None, next_author_top=600):
    body = [
        _node(PART1, 150, 250, index=1),
        _node(PART2, 300, 380, left=196, index=2),
        _node(PART3, 400, 480, left=196, index=3),
    ]
    if shuffle:
        body = [body[2], body[0], body[1]]
    if duplicate:
        body.append(_node(PART2, 300, 380, left=196, index=4))
    if overlap:
        body.append(_node("Conflicting overlap text.", 300, 380,
                          left=196, index=5))
    if extra_control:
        body.append(_node(extra_control, 500, 540, index=6))
    if contamination_node:
        body.append(contamination_node)
    author_nodes = [
        _node("Alice", 100, 140, right=290, index=0),
        _node("@alice", 100, 140, left=300, right=450, index=0),
        _node("· 5h", 100, 140, left=460, right=540, index=0),
    ]
    if shared_wrapper:
        post_nodes = _wrapper(
            author_nodes + body, 80, 560, resource_id="timeline_post"
        )
    else:
        post_nodes = "".join(author_nodes) + "".join(body)
    next_nodes = _wrapper([
        _node("Bob", next_author_top, next_author_top + 40, right=290),
        _node("@bob", next_author_top, next_author_top + 40,
              left=300, right=450),
        _node("· 3h", next_author_top, next_author_top + 40,
              left=460, right=540),
    ], next_author_top - 20, 2400, resource_id="timeline_post")
    return '<hierarchy rotation="0">' + post_nodes + next_nodes + "</hierarchy>"


def _candidate_hierarchy():
    path = Path(CANDIDATE_XML)
    try:
        return path.read_text(encoding="utf-8"), "archive"
    except (OSError, UnicodeError):
        parts = [
            _node(CANDIDATE_AUTHOR, 590, 650, right=487),
            _node(CANDIDATE_HANDLE, 599, 648, left=546, right=772),
            _node("· 54m", 599, 648, left=781, right=889),
            _node(C1_PART1, 655, 920, right=1049),
            _node(C1_PART2, 1326, 1435, left=196, right=1018),
            _node(C1_PART3, 1456, 1667, left=196, right=1018),
        ]
        post = _wrapper(parts, 559, 1801)
        next_post = _wrapper([
            _node("Everymans.ai", 1832, 1881, right=432),
            _node("@EverymansAI", 1832, 1881, left=491, right=773),
        ], 1801, 2400)
        return (
            '<hierarchy rotation="0">' + post + next_post + "</hierarchy>",
            "deterministic-fixture",
        )


def _proof(xml, post=None, **kwargs):
    post = post or {
        "author": "Alice @alice",
        "author_handle": "@alice",
        "text": EXPECTED,
        "completeness": "COMPLETE",
    }
    kwargs.setdefault("expected_text", EXPECTED)
    kwargs.setdefault(
        "boundary", {"top": 600, "handle": "@bob", "source": "hierarchy"}
    )
    kwargs.setdefault("height", 2400)
    return fpc.multi_node_canonical_from_hierarchy(xml, post, **kwargs)


def _png_bytes(width=1080, height=2400):
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (200, 200, 200)).save(buf, format="PNG")
    return buf.getvalue()


class MultiNodeHierarchyProofTests(unittest.TestCase):
    def test_multi_node_reconstruction_in_visual_reading_order(self):
        proof = _proof(_synthetic_xml())
        self.assertTrue(proof["verified"], proof["reasons"])
        self.assertEqual(proof["text"], EXPECTED)
        self.assertEqual(
            [node["top"] for node in proof["nodes"]], [150, 300, 400]
        )
        self.assertEqual(proof["source"], "hierarchy-multi-node")

    def test_shuffled_xml_document_order_still_uses_visual_order(self):
        proof = _proof(_synthetic_xml(shuffle=True))
        self.assertTrue(proof["verified"], proof["reasons"])
        self.assertEqual(proof["text"], EXPECTED)
        self.assertEqual(
            [node["sibling_index"] for node in proof["nodes"]], [1, 2, 3]
        )

    def test_top_left_sorting_and_stable_xml_index_tie_break(self):
        xml = _synthetic_xml()
        proof = _proof(xml)
        keys = [(n["top"], n["left"], n["xml_index"]) for n in proof["nodes"]]
        self.assertEqual(keys, sorted(keys))

        tie_xml = '<hierarchy rotation="0">' + _wrapper([
            _node("@alice", 100, 140, left=300, right=450),
            _node("Alpha", 200, 240, index=9),
            _node("Alpha", 200, 240, index=2),
        ], 80, 560) + _wrapper([
            _node("@bob", 600, 640, left=300, right=450),
        ], 580, 2400) + "</hierarchy>"
        tie_proof = _proof(tie_xml, expected_text="Alpha")
        self.assertTrue(tie_proof["verified"], tie_proof["reasons"])
        # Equal (top, left) nodes are ordered by XML document order before
        # identical duplicates are collapsed; the earlier node is canonical.
        # The local Android index attribute is provenance, not a global tie-break.
        self.assertEqual(
            [n["sibling_index"] for n in tie_proof["nodes"]], [9]
        )
        self.assertEqual(
            [n["sibling_index"] for n in tie_proof["duplicates"]], [2]
        )

    def test_duplicate_identical_nodes_are_collapsed_with_provenance(self):
        proof = _proof(_synthetic_xml(duplicate=True))
        self.assertTrue(proof["verified"], proof["reasons"])
        self.assertEqual(proof["text"], EXPECTED)
        self.assertEqual(len(proof["nodes"]), 3)
        self.assertEqual(len(proof["duplicates"]), 1)
        self.assertEqual(proof["nodes"][1]["duplicate_count"], 2)

    def test_repeated_text_at_different_bounds_is_not_collapsed(self):
        xml = '<hierarchy rotation="0">' + _wrapper([
            _node("@alice", 100, 140, left=300, right=450),
            _node("Alpha", 200, 240, index=1),
            _node("Alpha", 300, 340, index=2),
        ], 80, 560) + _wrapper([
            _node("@bob", 600, 640, left=300, right=450),
        ], 580, 2400) + "</hierarchy>"
        proof = _proof(xml, expected_text="Alpha Alpha")
        self.assertTrue(proof["verified"], proof["reasons"])
        self.assertEqual(proof["text"], "Alpha Alpha")
        self.assertEqual(len(proof["nodes"]), 2)
        self.assertEqual(proof["duplicates"], [])

    def test_conflicting_overlapping_non_identical_nodes_rejected(self):
        proof = _proof(_synthetic_xml(overlap=True))
        self.assertFalse(proof["verified"])
        self.assertIn("overlapping non-identical", " ".join(proof["reasons"]))

    def test_shared_common_ancestor_association_is_recorded(self):
        proof = _proof(_synthetic_xml())
        self.assertTrue(proof["verified"], proof["reasons"])
        self.assertEqual(proof["association"]["type"], "common_ancestor")
        self.assertEqual(proof["association"]["bounds"], [0, 80, 1080, 560])

    def test_explicit_region_association_works_without_container(self):
        proof = _proof(
            _synthetic_xml(shared_wrapper=False),
            region={"top": 100, "bottom": 560},
        )
        self.assertTrue(proof["verified"], proof["reasons"])
        self.assertEqual(proof["association"]["type"], "region")

    def test_missing_or_ambiguous_ancestor_association_rejected(self):
        proof = _proof(_synthetic_xml(shared_wrapper=False))
        self.assertFalse(proof["verified"])
        self.assertIn("association", " ".join(proof["reasons"]))

    def test_left_inset_common_ancestor_is_valid_association(self):
        inset_wrapper = (
            '<node index="0" text="" resource-id="" class="android.view.View" '
            'package="com.twitter.android" content-desc="" checkable="false" '
            'checked="false" clickable="false" enabled="true" focusable="false" '
            'focused="false" scrollable="false" long-clickable="false" '
            'password="false" selected="false" bounds="[165,80][1080,560]">'
        )
        xml = (
            '<hierarchy rotation="0">' + inset_wrapper
            + _node("@alice", 100, 140, left=300, right=450)
            + _node(PART1, 150, 250, index=1)
            + _node(PART2, 300, 380, left=196, index=2)
            + _node(PART3, 400, 480, left=196, index=3)
            + "</node>"
            + _wrapper([
                _node("@bob", 600, 640, left=300, right=450),
            ], 580, 2400)
            + "</hierarchy>"
        )
        proof = _proof(xml)
        self.assertTrue(proof["verified"], proof["reasons"])
        self.assertEqual(
            proof["association"]["bounds"], [165, 80, 1080, 560]
        )

    def test_full_screen_wrapper_cannot_prove_association(self):
        viewport_wrapper = (
            '<node index="0" text="" resource-id="" class="android.view.View" '
            'package="com.twitter.android" content-desc="" checkable="false" '
            'checked="false" clickable="false" enabled="true" focusable="false" '
            'focused="false" scrollable="false" long-clickable="false" '
            'password="false" selected="false" bounds="[0,0][720,2400]">'
        )
        xml = (
            '<hierarchy rotation="0">' + viewport_wrapper
            + _node("@alice", 100, 140, left=300, right=450)
            + _node(PART1, 150, 250, index=1)
            + _node(PART2, 300, 380, left=196, index=2)
            + _node(PART3, 400, 480, left=196, index=3)
            + "</node>"
            + _wrapper([
                _node("@bob", 600, 640, left=300, right=450),
            ], 580, 2400)
            + "</hierarchy>"
        )
        proof = _proof(_synthetic_xml())  # sanity: normal wrapper verifies
        self.assertTrue(proof["verified"], proof["reasons"])
        viewport_proof = _proof(xml)
        self.assertFalse(viewport_proof["verified"])
        self.assertIn(
            "association", " ".join(viewport_proof["reasons"])
        )

    def test_parser_complete_boundary_alone_fails_closed(self):
        canonical = _proof(_synthetic_xml())
        self.assertTrue(canonical["verified"], canonical["reasons"])
        post = {
            "author": "Alice @alice",
            "author_handle": "@alice",
            "text": EXPECTED,
        }
        proved, reasons = fpc._hierarchy_single_screen_proof(
            _synthetic_xml(),
            post,
            canonical,
            {"top": 600, "source": "post_complete"},
            2400,
        )
        self.assertFalse(proved)
        self.assertIn("parser-complete", " ".join(reasons))

    def test_next_post_more_control_is_outside_single_node_proof_scope(self):
        xml = (
            '<hierarchy rotation="0">'
            + _node("@alice", 100, 140, left=300, right=450)
            + _node(EXPECTED, 150, 480)
            + _node("@bob", 600, 640, left=300, right=450)
            + _node("Next post body Show more", 650, 720)
            + "</hierarchy>"
        )
        post = {"author_handle": "@alice", "text": EXPECTED}
        canonical = fpc._canonical_from_hierarchy(xml, post)
        self.assertIsNotNone(canonical)
        proved, reasons = fpc._hierarchy_single_screen_proof(
            xml, post, canonical, {"top": 600, "source": "hierarchy"}, 2400
        )
        self.assertTrue(proved, reasons)

    def test_adjacent_author_boundary_must_follow_text(self):
        proof = _proof(
            _synthetic_xml(),
            boundary={"top": 450, "handle": "@bob", "source": "hierarchy"},
        )
        self.assertFalse(proof["verified"])
        self.assertIn("boundary", " ".join(proof["reasons"]))

    def test_adjacent_post_contamination_rejected(self):
        foreign = _node("@carol", 650, 690, index=7)
        proof = _proof(
            _synthetic_xml(contamination_node=foreign),
            boundary={"top": 900, "handle": "@bob", "source": "hierarchy"},
        )
        self.assertFalse(proof["verified"])
        reasons = " ".join(proof["reasons"])
        self.assertIn("contamination", reasons)
        self.assertIn("@carol", reasons)

    def test_exact_expected_text_equality_required(self):
        proof = _proof(
            _synthetic_xml(), expected_text=EXPECTED + " MISSING"
        )
        self.assertFalse(proof["verified"])
        self.assertIn("expected text", " ".join(proof["reasons"]))

    def test_unresolved_show_more_and_view_more_rejected(self):
        for control in ("Show more", "View more"):
            with self.subTest(control=control):
                proof = _proof(_synthetic_xml(extra_control=control))
                self.assertFalse(proof["verified"])
                self.assertIn("more", " ".join(proof["reasons"]).lower())

    def test_missing_explicit_beginning_middle_end_rejected(self):
        post = {
            "author_handle": "@alice",
            "author": "Alice @alice",
            "text": EXPECTED,
            "completeness": "COMPLETE",
        }
        proof = _proof(_synthetic_xml(), post=post, expected_text=None)
        self.assertFalse(proof["verified"])
        self.assertIn("markers", " ".join(proof["reasons"]))

    def test_parser_complete_without_capture_proof_is_unverified(self):
        work = Path(tempfile.mkdtemp())
        shot = work / "single.png"
        shot.write_bytes(_png_bytes())
        post = {
            "author": "Alice @alice",
            "author_handle": "@alice",
            "text": EXPECTED,
            "completeness": "COMPLETE",
        }
        def interrupted_scroll():
            raise RuntimeError("capture interrupted before proof")

        result = fpc.capture_full_post(
            post,
            capture_screen=lambda: str(shot),
            scroll=interrupted_scroll,
            extract_words=lambda path: [],
            capture_hierarchy=lambda: None,
            temp_dir=str(work),
        )
        self.assertNotEqual(
            result["capture_status"], fpc.CAPTURE_COMPLETE_VERIFIED
        )
        self.assertNotEqual(result["stitch_status"], fpc.STITCH_VERIFIED)
        self.assertFalse(result.get("hierarchy_proof", {}).get("verified", False))


class CandidateOneRegressionTests(unittest.TestCase):
    def test_archived_or_deterministic_candidate_xml_reconstructs_exact_text(self):
        xml, source = _candidate_hierarchy()
        self.assertIn(source, ("archive", "deterministic-fixture"))
        if source == "archive":
            self.assertEqual(
                hashlib.sha256(xml.encode("utf-8")).hexdigest(),
                "d8a46ce8424642a0b174bd9366c1f216e7d6cab089adc2c0a324b84e02effad6",
            )
        self.assertEqual(len(C1_PART1), 211)
        self.assertEqual(len(C1_PART2), 64)
        self.assertEqual(len(C1_PART3), 199)
        self.assertEqual(len(C1_EXPECTED), 476)
        self.assertEqual(
            hashlib.sha256(C1_EXPECTED.encode("utf-8")).hexdigest(), C1_SHA256
        )

        post = {
            "candidate_id": CANDIDATE_ID,
            "author": f"{CANDIDATE_AUTHOR} {CANDIDATE_HANDLE}",
            "author_name": CANDIDATE_AUTHOR,
            "author_handle": CANDIDATE_HANDLE,
            "text": C1_EXPECTED,
            "completeness": "COMPLETE",
            "screen_region": {"top": 599, "bottom": 1831},
        }
        proof = fpc.multi_node_canonical_from_hierarchy(
            xml,
            post,
            expected_text=C1_EXPECTED,
            boundary=C1_BOUNDARY,
            height=2400,
        )
        self.assertTrue(proof["verified"], proof["reasons"])
        self.assertEqual(proof["text"], C1_EXPECTED)
        self.assertEqual(proof["text_sha256"], C1_SHA256)
        self.assertEqual(
            [(n["top"], n["left"], n["bottom"]) for n in proof["nodes"]],
            [
                (655, 165, 920),
                (1326, 196, 1435),
                (1456, 196, 1667),
            ],
        )
        self.assertEqual(proof["association"]["bounds"], [0, 559, 1080, 1801])
        self.assertEqual(proof["boundary"], C1_BOUNDARY)

    def test_text_proof_does_not_validate_media_association(self):
        xml, _ = _candidate_hierarchy()
        proof = fpc.multi_node_canonical_from_hierarchy(
            xml,
            {
                "author": f"{CANDIDATE_AUTHOR} {CANDIDATE_HANDLE}",
                "author_handle": CANDIDATE_HANDLE,
                "text": C1_EXPECTED,
            },
            expected_text=C1_EXPECTED,
            boundary=C1_BOUNDARY,
            height=2400,
        )
        self.assertTrue(proof["verified"], proof["reasons"])
        self.assertNotIn("media", proof)
        self.assertNotIn("image", proof)
        self.assertTrue(all(not node["desc"] for node in proof["nodes"]))

    def test_candidate_multi_node_proof_extends_single_screen_gate(self):
        xml, _ = _candidate_hierarchy()
        post = {
            "candidate_id": CANDIDATE_ID,
            "author": f"{CANDIDATE_AUTHOR} {CANDIDATE_HANDLE}",
            "author_handle": CANDIDATE_HANDLE,
            "text": C1_EXPECTED,
            "completeness": "COMPLETE",
        }
        canonical = fpc.multi_node_canonical_from_hierarchy(
            xml,
            post,
            expected_text=C1_EXPECTED,
            boundary=C1_BOUNDARY,
            height=2400,
        )
        self.assertTrue(canonical["verified"], canonical["reasons"])
        proved, reasons = fpc._hierarchy_single_screen_proof(
            xml, post, canonical, C1_BOUNDARY, 2400
        )
        self.assertTrue(proved, reasons)

    def test_candidate_multi_node_capture_promotes_only_with_proof(self):
        xml, _ = _candidate_hierarchy()
        work = Path(tempfile.mkdtemp())
        shot = work / "single.png"
        shot.write_bytes(_png_bytes())
        post = {
            "candidate_id": CANDIDATE_ID,
            "author": f"{CANDIDATE_AUTHOR} {CANDIDATE_HANDLE}",
            "author_handle": CANDIDATE_HANDLE,
            "text": C1_EXPECTED,
            "expected_text": C1_EXPECTED,
            "completeness": "COMPLETE",
        }
        result = fpc.capture_full_post(
            post,
            capture_screen=lambda: str(shot),
            scroll=lambda: None,
            extract_words=lambda path: [],
            capture_hierarchy=lambda: xml,
            temp_dir=str(work),
        )
        self.assertEqual(result["status"], fpc.CAPTURE_COMPLETE_VERIFIED)
        self.assertEqual(
            result["capture_status"], fpc.CAPTURE_COMPLETE_VERIFIED
        )
        self.assertEqual(result["text_source"], "hierarchy")
        self.assertEqual(len(result["text"]), 476)
        self.assertEqual(
            hashlib.sha256(result["text"].encode("utf-8")).hexdigest(),
            C1_SHA256,
        )
        self.assertTrue(result["hierarchy_proof"]["verified"])

    def test_candidate_proof_preserves_provenance_and_promotes_completeness(self):
        xml, _ = _candidate_hierarchy()
        work = Path(tempfile.mkdtemp())
        shot = work / "single.png"
        shot.write_bytes(_png_bytes())
        provenance = {
            "search_query": "Claude maze model",
            "latest_verified": True,
            "screenshot_sha256": (
                "b52b9af5629a6b855a149562bd5b8d85b8763ccd1ac033a5214b625c2794a09b"
            ),
        }
        post = {
            "candidate_id": CANDIDATE_ID,
            "author": f"{CANDIDATE_AUTHOR} {CANDIDATE_HANDLE}",
            "author_handle": CANDIDATE_HANDLE,
            "author_association": "trusted",
            "text": C1_EXPECTED,
            "expected_text": C1_EXPECTED,
            "completeness": "TRUNCATED",
        }
        result = fpc.capture_full_post(
            post,
            capture_screen=lambda: str(shot),
            scroll=lambda: None,
            extract_words=lambda path: [],
            capture_hierarchy=lambda: xml,
            temp_dir=str(work),
            provenance=provenance,
        )
        self.assertEqual(result["provenance"], provenance)
        promoted = post_detector.promote_capture_completeness(post, result)
        self.assertEqual(promoted["completeness"], "COMPLETE")
        self.assertEqual(promoted["text"], C1_EXPECTED)
        self.assertEqual(
            promoted["capture_evidence"]["hierarchy_proof"]["verified"], True
        )


if __name__ == "__main__":
    unittest.main()
