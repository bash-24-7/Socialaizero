"""TDD: method-independent complete capture (CAPTURE_COMPLETE_VERIFIED).

The trusted UI hierarchy can prove a complete expanded post on one screen
without any stitched image. Every completeness requirement is still enforced:
author, post identity, beginning/middle/end, no missing middle, no adjacent
post contamination, and a verified next-post boundary.
"""

import html
import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

import full_post_capture as fpc

TRUNCATED = (
    "AI agents are starting to show their work, and I love it.\n\n"
    "DeepMind says its Gemini 4 agent teams built quantum circuits "
    "that could make future simulations up to 10x cheaper. Show more"
)
FULL = (
    "AI agents are starting to show their work, and I love it.\n\n"
    "DeepMind says its Gemini 4 agent teams built quantum circuits "
    "that could make future simulations up to 10x cheaper.\n\n"
    "Each speedup was proved in Lean. The solutions are open source."
)


def _png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (800, 2400), (200, 200, 200)).save(buf, format="PNG")
    return buf.getvalue()


def _node(text, top, bottom, left=165, right=1049, desc=""):
    return (
        '<node index="0" text="%s" resource-id="" class="android.widget.TextView" '
        'package="com.twitter.android" content-desc="%s" checkable="false" '
        'checked="false" clickable="true" enabled="true" focusable="true" '
        'focused="false" scrollable="false" long-clickable="false" '
        'password="false" selected="false" bounds="[%d,%d][%d,%d]" />'
        % (html.escape(text), html.escape(desc), left, top, right, bottom)
    )


def _xml(full_text=FULL, include_author=True, include_boundary=True,
         more_control=False):
    nodes = []
    if include_author:
        nodes += [
            _node("Alice", 400, 450, left=165, right=290),
            _node("@alice", 400, 450, left=300, right=450),
            _node("· 5h", 400, 450, left=460, right=540),
        ]
    text = full_text
    if more_control:
        text += " View more"
    nodes.append(_node(text, 500, 1200))
    if include_boundary:
        nodes += [
            _node("Bob", 1300, 1350, left=165, right=290),
            _node("@bob", 1300, 1350, left=300, right=450),
            _node("· 3h", 1300, 1350, left=460, right=540),
            _node("A different post by somebody else", 1360, 1450),
        ]
    return '<hierarchy rotation="0">' + "".join(nodes) + "</hierarchy>"


def _run(xml, post=None):
    work = Path(tempfile.mkdtemp())
    shot = work / "single.png"
    shot.write_bytes(_png_bytes())
    post = post or {
        "author": "Alice", "author_handle": "@alice",
        "text": TRUNCATED, "completeness": "TRUNCATED",
        "expected_beginning": "AI agents are starting to show their work",
        "expected_middle": "future simulations up to 10x cheaper",
        "expected_end": "The solutions are open source.",
        "screen_region": {"top": 400, "bottom": 1200},
    }
    return fpc.capture_full_post(
        dict(post),
        capture_screen=lambda: str(shot),
        scroll=lambda: None,
        extract_words=lambda path: [],
        capture_hierarchy=lambda: xml,
        temp_dir=str(work),
    )


class CaptureMethodTests(unittest.TestCase):
    def test_equal_length_complete_node_is_canonical(self):
        post = {"text": FULL, "author_handle": "@alice"}
        canonical = fpc._canonical_from_hierarchy(
            _xml(full_text=FULL), post
        )
        self.assertIsNotNone(canonical)
        self.assertEqual(" ".join(canonical["text"].split()),
                         " ".join(FULL.split()))

    def test_status_constant_distinct_from_stitch(self):
        self.assertEqual(fpc.CAPTURE_COMPLETE_VERIFIED, "CAPTURE_COMPLETE_VERIFIED")
        self.assertNotEqual(fpc.CAPTURE_COMPLETE_VERIFIED, fpc.STITCH_VERIFIED)

    def test_proof_direct_helper_accepts_complete_single_screen(self):
        xml = _xml()
        post = {
            "author_handle": "@alice", "text": TRUNCATED,
            "expected_beginning": "AI agents are starting to show their work",
            "expected_middle": "future simulations up to 10x cheaper",
            "expected_end": "The solutions are open source.",
        }
        canonical = fpc._canonical_from_hierarchy(xml, post)
        self.assertIsNotNone(canonical)
        proved, reasons = fpc._hierarchy_single_screen_proof(
            xml, post, canonical, {"top": 1300, "source": "hierarchy"}, 2400
        )
        self.assertTrue(proved, reasons)

    def test_complete_single_screen_promotes_without_stitch(self):
        result = _run(_xml())
        self.assertEqual(result["status"], "CAPTURE_COMPLETE_VERIFIED")
        self.assertEqual(result["capture_status"], "CAPTURE_COMPLETE_VERIFIED")
        self.assertEqual(result["text_source"], "hierarchy")
        self.assertEqual(" ".join(result["text"].split()),
                         " ".join(FULL.split()))
        self.assertEqual(result["coverage"],
                         {"beginning": True, "middle": True, "end": True})
        self.assertEqual(result["hierarchy_proof"]["verified"], True)

    def test_proven_end_accepts_single_post_detail_without_boundary(self):
        xml = _xml(include_boundary=False)
        post = {
            "author_handle": "@alice", "text": TRUNCATED,
            "expected_beginning": "AI agents are starting to show their work",
            "expected_middle": "future simulations up to 10x cheaper",
            "expected_end": "The solutions are open source.",
        }
        canonical = fpc._canonical_from_hierarchy(xml, post)
        proved, reasons = fpc._hierarchy_single_screen_proof(
            xml, post, canonical, None, 2400, end_proven=True
        )
        self.assertTrue(proved, reasons)

    def test_missing_author_header_fails_closed(self):
        result = _run(_xml(include_author=False))
        self.assertNotEqual(result["status"], "CAPTURE_COMPLETE_VERIFIED")
        self.assertIn("target author header",
                      " ".join(result["hierarchy_proof"]["reasons"]))

    def test_missing_next_post_boundary_fails_closed(self):
        xml = _xml(include_boundary=False)
        post = {"author_handle": "@alice", "text": TRUNCATED}
        canonical = fpc._canonical_from_hierarchy(xml, post)
        proved, reasons = fpc._hierarchy_single_screen_proof(
            xml, post, canonical, None, 2400
        )
        self.assertFalse(proved)
        self.assertIn("boundary", " ".join(reasons))

    def test_no_further_content_proves_single_post_end(self):
        work = Path(tempfile.mkdtemp())
        shot = work / "single.png"
        shot.write_bytes(_png_bytes())
        post = {
            "author": "Alice", "author_handle": "@alice", "text": TRUNCATED,
            "expected_beginning": "AI agents are starting to show their work",
            "expected_middle": "future simulations up to 10x cheaper",
            "expected_end": "The solutions are open source.",
        }
        xml = _xml(full_text=FULL, include_boundary=False)
        scrolled = {"screenshot": str(shot), "hierarchy": xml,
                    "changed": False, "signature": "end"}
        result = fpc.capture_full_post(
            post, capture_screen=lambda: str(shot),
            scroll=lambda: scrolled, extract_words=lambda p: [],
            capture_hierarchy=lambda: xml, temp_dir=str(work),
            max_screens=4,
        )
        self.assertEqual(result["status"], "CAPTURE_COMPLETE_VERIFIED")
        self.assertTrue(result["hierarchy_proof"]["verified"])

    def test_view_more_never_promotes(self):
        result = _run(_xml(more_control=True))
        self.assertNotEqual(result["status"], "CAPTURE_COMPLETE_VERIFIED")

    def test_text_that_does_not_fit_viewport_fails_closed(self):
        work = Path(tempfile.mkdtemp())
        shot = work / "single.png"
        buf = io.BytesIO()
        Image.new("RGB", (800, 600), (200, 200, 200)).save(buf, format="PNG")
        shot.write_bytes(buf.getvalue())
        post = {
            "author": "Alice", "author_handle": "@alice", "text": TRUNCATED,
            "expected_beginning": "AI agents are starting to show their work",
            "expected_middle": "future simulations up to 10x cheaper",
            "expected_end": "The solutions are open source.",
        }
        result = fpc.capture_full_post(
            post, capture_screen=lambda: str(shot), scroll=lambda: None,
            extract_words=lambda path: [], capture_hierarchy=lambda: _xml(),
            temp_dir=str(work),
        )
        self.assertNotEqual(result["status"], "CAPTURE_COMPLETE_VERIFIED")
        self.assertIn("not inside one viewport",
                      " ".join(result["hierarchy_proof"]["reasons"]))


if __name__ == "__main__":
    unittest.main()
