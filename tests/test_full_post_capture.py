"""Hermetic unit tests for full_post_capture.

No device calls and no real OCR. Screenshots are tiny synthetic PNGs;
OCR words and scrolling are supplied through injected fakes.
"""

import hashlib
import html
import inspect
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import full_post_capture as fpc
from full_post_capture import (
    CAPTURE_COMPLETE_MULTISCREEN,
    CAPTURE_COMPLETE_SINGLE_SCREEN,
    CAPTURE_COMPLETE_VERIFIED,
    CAPTURE_FAILED,
    CAPTURE_IN_PROGRESS,
    NEEDS_REVIEW,
    STITCH_UNVERIFIED,
    STITCH_VERIFIED,
    TRUNCATED,
    capture_full_post,
)


WIDTH = 400
HEIGHT = 400
COLORS = [
    (250, 240, 240),
    (240, 250, 240),
    (240, 240, 250),
    (250, 250, 235),
    (235, 250, 250),
    (245, 235, 250),
    (250, 235, 235),
    (235, 245, 235),
]


def make_words(lines, top_start=90, line_gap=40, left=60, confidence=95,
               height=28):
    """Synthesize OCR words grouped into lines at predictable positions."""
    words = []
    for index, text in enumerate(lines):
        top = top_start + index * line_gap
        x = left
        for token in text.split():
            words.append({
                "text": token,
                "left": x,
                "top": top,
                "width": max(len(token) * 9, 12),
                "height": height,
                "confidence": confidence,
            })
            x += max(len(token) * 9, 12) + 12
    return words


class FakeCapture:
    """Synthetic device: a fixed sequence of screens and scroll outcomes."""

    def __init__(self, temp, screens, *, top_starts=None, sizes=None,
                 scroll_error=None):
        self.temp = Path(temp)
        self.screens = screens
        self.top_starts = top_starts or [90] * len(screens)
        self.sizes = sizes or [(WIDTH, HEIGHT)] * len(screens)
        self.scroll_error = scroll_error
        self.paths = []
        self.color_to_index = {}
        self.scroll_calls = 0
        self.capture_calls = 0
        for index, lines in enumerate(screens):
            path = self.temp / f"device_{index:02d}.png"
            Image.new("RGB", self.sizes[index], COLORS[index % len(COLORS)]).save(path)
            self.paths.append(path)
            self.color_to_index[COLORS[index % len(COLORS)]] = index

    def capture_screen(self):
        self.capture_calls += 1
        return self.paths[0]

    def scroll(self, *args, **kwargs):
        self.scroll_calls += 1
        if self.scroll_error is not None:
            raise self.scroll_error
        next_index = self.scroll_calls
        if next_index >= len(self.paths):
            return {
                "screenshot": self.paths[-1],
                "changed": False,
                "signature": "end",
            }
        return {
            "screenshot": self.paths[next_index],
            "changed": True,
            "signature": f"sig-{next_index}",
        }

    def extract_words(self, path):
        with Image.open(path) as image:
            color = image.convert("RGB").getpixel((0, 0))
        index = self.color_to_index.get(color)
        if index is None:
            return []
        return list(make_words(
            self.screens[index], top_start=self.top_starts[index]
        ))


def base_post(**overrides):
    post = {
        "author": "@alice",
        "text": (
            "Hello world this is the beginning\n"
            "a first body line here\n"
            "a middle marker appears here\n"
            "a final body line here\n"
            "the end marker here"
        ),
        "expected_beginning": "Hello world",
        "expected_middle": "middle marker",
        "expected_end": "end marker",
    }
    post.update(overrides)
    return post


def _xml_node(text, top, bottom, left=165, right=1000, index=0, desc=""):
    return (
        '<node index="%d" text="%s" resource-id="" '
        'class="android.widget.TextView" package="com.twitter.android" '
        'content-desc="%s" checkable="false" checked="false" '
        'clickable="false" enabled="true" focusable="false" '
        'focused="false" scrollable="false" long-clickable="false" '
        'password="false" selected="false" bounds="[%d,%d][%d,%d]" />'
        % (index, html.escape(text), html.escape(desc), left, top, right, bottom)
    )


def single_screen_hierarchy(post_text):
    """One viewport proving the full post, its author and the next author."""
    return (
        '<hierarchy rotation="0">'
        + _xml_node("Alice", 90, 115, right=290)
        + _xml_node("@alice", 90, 115, left=300, right=450)
        + _xml_node("· 5h", 90, 115, left=460, right=540)
        + _xml_node(post_text, 120, 300)
        + _xml_node("1", 310, 330, left=165, right=200, desc="reply")
        + _xml_node("Bob", 350, 375, right=290)
        + _xml_node("@bob", 350, 375, left=300, right=450)
        + _xml_node("· 3h", 350, 375, left=460, right=540)
        + "</hierarchy>"
    )


def two_screen_fixture(temp, **kwargs):
    screens = [
        [
            "Hello world this is the beginning",
            "a first body line here",
            "a middle marker appears here",
        ],
        [
            "a first body line here",
            "a middle marker appears here",
            "a final body line here",
            "the end marker here",
        ],
    ]
    return FakeCapture(temp, screens, **kwargs)


class ApiContractTests(unittest.TestCase):
    def test_public_api_and_statuses_exist(self):
        for name in (
            "CAPTURE_IN_PROGRESS", "CAPTURE_COMPLETE_SINGLE_SCREEN",
            "CAPTURE_COMPLETE_MULTISCREEN", "STITCH_VERIFIED",
            "STITCH_UNVERIFIED", "TRUNCATED", "NEEDS_REVIEW", "CAPTURE_FAILED",
        ):
            self.assertIsInstance(globals()[name], str)
        self.assertTrue(callable(capture_full_post))

    def test_signature_matches_contract(self):
        params = inspect.signature(capture_full_post).parameters
        self.assertEqual(list(params), [
            "post", "capture_screen", "scroll", "extract_words",
            "expand", "capture_hierarchy",
            "max_screens", "overlap_min_lines", "temp_dir", "provenance",
        ])
        for name in ("capture_screen", "scroll", "extract_words",
                     "expand", "capture_hierarchy",
                     "max_screens", "overlap_min_lines", "temp_dir",
                     "provenance"):
            self.assertEqual(
                params[name].kind, inspect.Parameter.KEYWORD_ONLY
            )
        self.assertEqual(params["max_screens"].default, 8)
        self.assertEqual(params["overlap_min_lines"].default, 2)


class CaptureFlowTests(unittest.TestCase):
    def test_single_screen_complete(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            fake = FakeCapture(temp, [["Hello world only one screen", "the end marker here"]])
            result = capture_full_post(
                base_post(expected_middle="only one screen"),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(result["status"], CAPTURE_COMPLETE_SINGLE_SCREEN)
            self.assertEqual(result["capture_status"], CAPTURE_COMPLETE_SINGLE_SCREEN)
            self.assertEqual(len(result["originals"]), 1)
            self.assertEqual(result["stitch_status"], STITCH_VERIFIED)

    def test_proven_single_screen_does_not_scroll(self):
        import tempfile
        post_text = base_post()["text"]
        with tempfile.TemporaryDirectory() as temp:
            fake = FakeCapture(temp, [["Hello world only one screen", "the end marker here"]])
            xml = single_screen_hierarchy(post_text)
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                capture_hierarchy=lambda: xml,
                temp_dir=temp,
            )
            self.assertEqual(fake.scroll_calls, 0)
            self.assertEqual(result["stitch_status"], STITCH_VERIFIED)
            self.assertEqual(result["capture_status"], CAPTURE_COMPLETE_VERIFIED)
            self.assertEqual(result["hierarchy_proof"]["verified"], True)

    def test_two_screens_overlap_stitched_verified(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            fake = two_screen_fixture(temp)
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(result["status"], STITCH_VERIFIED)
            self.assertEqual(result["capture_status"], CAPTURE_COMPLETE_MULTISCREEN)
            self.assertEqual(result["stitch_status"], STITCH_VERIFIED)
            self.assertEqual(len(result["originals"]), 2)
            self.assertTrue(result["stitched_path"])
            self.assertTrue(result["coverage"]["beginning"])
            self.assertTrue(result["coverage"]["middle"])
            self.assertTrue(result["coverage"]["end"])

    def test_three_screens_keep_order_and_stitch(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                ["Hello world beginning line", "shared alpha line", "shared beta line"],
                ["shared alpha line", "shared beta line", "shared gamma line", "middle marker here"],
                ["shared gamma line", "middle marker here", "the end marker here"],
            ]
            fake = FakeCapture(temp, screens)
            result = capture_full_post(
                base_post(
                    expected_beginning="Hello world",
                    expected_middle="middle marker",
                    expected_end="end marker",
                ),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(result["status"], STITCH_VERIFIED)
            self.assertEqual(len(result["originals"]), 3)
            self.assertEqual(
                [o["index"] for o in result["originals"]], [0, 1, 2]
            )
            self.assertEqual(len(result["stitch"]["anchors"]), 2)

    def test_bad_overlap_geometry_is_unverified(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            # Same anchor text, but the second screen places the anchor lines
            # at the BOTTOM rather than the top -> geometry check must fail.
            fake = two_screen_fixture(temp, top_starts=[90, 300])
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(result["status"], STITCH_UNVERIFIED)
            self.assertEqual(result["stitch_status"], STITCH_UNVERIFIED)
            self.assertIn("overlap", result["reason"].lower())

    def test_stitch_exception_never_claims_complete_capture(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            fake = two_screen_fixture(temp)
            with mock.patch.object(
                fpc,
                "_stitch",
                side_effect=RuntimeError("invalid crop geometry"),
            ):
                result = capture_full_post(
                    base_post(),
                    capture_screen=fake.capture_screen,
                    scroll=fake.scroll,
                    extract_words=fake.extract_words,
                    temp_dir=temp,
                )

            self.assertEqual(result["status"], NEEDS_REVIEW)
            self.assertEqual(result["stitch_status"], STITCH_UNVERIFIED)
            self.assertEqual(result["capture_status"], CAPTURE_IN_PROGRESS)
            self.assertIs(result["stitch"]["verified"], False)
            self.assertIsNone(result["stitched_path"])
            self.assertNotIn("overlap_continuity", result["completion_signals"])
            self.assertTrue(
                any(
                    "stitch failed: invalid crop geometry" in reason
                    for reason in result["review_reasons"]
                )
            )

    def test_missing_anchor_is_unverified(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                ["Hello world beginning", "unique alpha", "unique beta"],
                ["totally different gamma", "middle marker delta", "the end marker epsilon"],
            ]
            fake = FakeCapture(temp, screens)
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(result["status"], STITCH_UNVERIFIED)
            self.assertIn("anchor", result["reason"].lower())
            self.assertIsNone(result["stitched_path"])

    def test_ocr_mismatch_needs_review(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            fake = FakeCapture(
                temp, [["garbled ocr symbols", "nothing recognizable", "the end marker here"]]
            )
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(result["status"], NEEDS_REVIEW)
            self.assertIn("ocr", result["reason"].lower())

    def test_missing_start_needs_review(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            fake = FakeCapture(
                temp, [["some unrelated body", "middle marker here", "the end marker here"]]
            )
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(result["status"], NEEDS_REVIEW)
            self.assertFalse(result["coverage"]["beginning"])

    def test_missing_end_is_truncated(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            fake = FakeCapture(
                temp, [["Hello world beginning", "middle marker here", "tail without final signal"]]
            )
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(result["status"], TRUNCATED)
            self.assertFalse(result["coverage"]["end"])

    def test_adjacent_post_contamination_needs_review(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                ["Hello world beginning", "first shared line", "middle marker here"],
                ["first shared line", "middle marker here", "the end marker here", "next post by @bob here"],
            ]
            fake = FakeCapture(temp, screens)
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(result["status"], NEEDS_REVIEW)
            self.assertIn("contaminat", result["reason"].lower())
            self.assertIn("@bob", result["contamination"])

    def test_timeout_returns_in_progress(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            fake = two_screen_fixture(
                temp, scroll_error=RuntimeError("Shizuku command timed out")
            )
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(result["status"], CAPTURE_IN_PROGRESS)
            self.assertEqual(result["capture_status"], CAPTURE_IN_PROGRESS)
            self.assertEqual(len(result["originals"]), 1)
            self.assertTrue(result["resume"])

    def test_interrupted_resume_completes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            interrupted = two_screen_fixture(
                temp, scroll_error=RuntimeError("interrupted")
            )
            first = capture_full_post(
                base_post(),
                capture_screen=interrupted.capture_screen,
                scroll=interrupted.scroll,
                extract_words=interrupted.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(first["status"], CAPTURE_IN_PROGRESS)

            resumed_fake = two_screen_fixture(temp)
            result = capture_full_post(
                base_post(resume=first["resume"]),
                capture_screen=resumed_fake.capture_screen,
                scroll=resumed_fake.scroll,
                extract_words=resumed_fake.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(result["status"], STITCH_VERIFIED)
            self.assertEqual(len(result["originals"]), 2)

    def test_originals_preserved_bytes_and_order(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            fake = two_screen_fixture(temp)
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            originals = result["originals"]
            self.assertEqual([o["index"] for o in originals], [0, 1])
            for original, source in zip(originals, fake.paths):
                self.assertEqual(
                    Path(original["path"]).read_bytes(), source.read_bytes()
                )

    def test_hash_metadata_validated(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            fake = two_screen_fixture(temp)
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            for original in result["originals"]:
                digest = hashlib.sha256(
                    Path(original["path"]).read_bytes()
                ).hexdigest()
                self.assertEqual(original["sha256"], digest)
            self.assertEqual(len(result["hashes"]), 2)

    def test_hash_mismatch_fails(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as temp:
            fake = two_screen_fixture(temp)
            real_copy = Path.read_bytes

            def corrupting_copy(self):
                data = real_copy(self)
                return data + b"corrupted"

            with mock.patch.object(Path, "read_bytes", corrupting_copy):
                result = capture_full_post(
                    base_post(),
                    capture_screen=fake.capture_screen,
                    scroll=fake.scroll,
                    extract_words=fake.extract_words,
                    temp_dir=temp,
                )
            self.assertEqual(result["status"], CAPTURE_FAILED)
            self.assertIn("hash", result["reason"].lower())

    def test_dimension_mismatch_fails(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            fake = two_screen_fixture(
                temp, sizes=[(WIDTH, HEIGHT), (WIDTH + 40, HEIGHT)]
            )
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(result["status"], CAPTURE_FAILED)
            self.assertIn("dimension", result["reason"].lower())

    def test_max_screens_truncated(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                ["Hello world beginning", f"shared line {n}", "body line z"]
                for n in range(5)
            ]
            screens.append(["shared line 4", "body line z", "the end marker here"])
            fake = FakeCapture(temp, screens)
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
                max_screens=3,
            )
            self.assertEqual(result["status"], TRUNCATED)
            self.assertIn("max_screens", result["reason"])
            self.assertEqual(len(result["originals"]), 3)

    def test_no_further_content_stops_early(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                [
                    "Hello world this is the beginning",
                    "a first body line here",
                    "a middle marker appears here",
                ],
                [
                    "a first body line here",
                    "a middle marker appears here",
                    "a final body line here",
                ],
            ]
            fake = FakeCapture(temp, screens)
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
                max_screens=8,
            )
            self.assertEqual(result["end_reason"], "no_further_content")
            self.assertEqual(fake.scroll_calls, 2)
            self.assertEqual(result["status"], TRUNCATED)

    def test_no_distortion_in_stitch(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            fake = two_screen_fixture(temp)
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            with Image.open(result["stitched_path"]) as stitched:
                self.assertEqual(stitched.size[0], WIDTH)
                self.assertLess(stitched.size[1], 2 * HEIGHT)
            self.assertEqual(result["dimensions"]["width"], WIDTH)
            with Image.open(result["stitched_path"]) as stitched:
                self.assertEqual(result["dimensions"]["height"], stitched.size[1])


class ExpansionControlTests(unittest.TestCase):
    def test_exact_show_more_expands_once(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                [
                    "Hello world beginning",
                    "Show more",
                    "a middle marker here",
                    "the end marker here",
                ],
            ]
            fake = FakeCapture(temp, screens)
            expands = []
            post = base_post(
                expand=lambda: expands.append(True),
                expected_middle="middle marker",
            )
            result = capture_full_post(
                post,
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(len(expands), 1)
            self.assertTrue(result["expansion"]["show_more_detected"])
            self.assertEqual(result["expansion"]["action"], "expanded_once")

    def test_view_more_never_expanded_needs_review(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            for control in ("View more", "view more", "VIEW MORE"):
                with self.subTest(control=control):
                    screens = [["Hello world beginning", control, "the end marker here"]]
                    fake = FakeCapture(temp, screens)
                    expands = []
                    post = base_post(expand=lambda: expands.append(True))
                    result = capture_full_post(
                        post,
                        capture_screen=fake.capture_screen,
                        scroll=fake.scroll,
                        extract_words=fake.extract_words,
                        temp_dir=temp,
                    )
                    self.assertEqual(expands, [])
                    self.assertEqual(result["status"], NEEDS_REVIEW)
                    self.assertIn("view more", result["reason"].lower())

    def test_ambiguous_control_never_expands(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            fake = FakeCapture(
                temp, [["Hello world beginning", "Show", "the end marker here"]]
            )
            expands = []
            result = capture_full_post(
                base_post(expand=lambda: expands.append(True)),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
            )
            self.assertEqual(expands, [])
            self.assertEqual(result["status"], NEEDS_REVIEW)
            self.assertIn("ambiguous", result["reason"].lower())


class MultiSectionCaptureTests(unittest.TestCase):
    def test_five_section_post_reconstructs_in_order(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                ["Hello world beginning", "first body line", "middle marker here"],
                ["first body line", "middle marker here", "second body line"],
                ["middle marker here", "second body line", "third body line"],
                ["second body line", "third body line", "fourth body line"],
                ["third body line", "fourth body line", "the end marker here"],
            ]
            fake = FakeCapture(temp, screens)
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
                max_screens=8,
            )
            self.assertEqual(result["status"], STITCH_VERIFIED)
            self.assertEqual(len(result["originals"]), 5)
            self.assertEqual(result["continuity"]["verified"], True)
            self.assertTrue(result["coverage"]["beginning"])
            self.assertTrue(result["coverage"]["end"])
            self.assertEqual(result["text_source"], "ocr")
            self.assertIn("the end marker here", result["text"])

    def test_no_arbitrary_two_screen_cutoff(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                ["Hello world beginning", "shared one", "shared two"],
                ["shared one", "shared two", "shared three", "shared four"],
                ["shared three", "shared four", "shared five", "shared six"],
                ["shared five", "shared six", "shared seven", "shared eight"],
                ["shared seven", "shared eight", "shared nine", "shared ten"],
                ["shared nine", "shared ten", "the end marker here"],
            ]
            fake = FakeCapture(temp, screens)
            result = capture_full_post(
                base_post(),
                capture_screen=fake.capture_screen,
                scroll=fake.scroll,
                extract_words=fake.extract_words,
                temp_dir=temp,
                max_screens=10,
            )
            self.assertEqual(len(result["originals"]), 6)
            self.assertNotEqual(result["end_reason"], "max_screens")


if __name__ == "__main__":
    unittest.main()
