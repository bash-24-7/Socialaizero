"""Regression tests for long-post capture, stitching and contamination.

These fixtures reproduce the live-device failures archived on 2026-11-24:

* a collapsed X post whose inline ``Show more`` sits at the end of the
  post text node (no separate bounds),
* a valid overlap rejected because the previous screen ended with a
  clipped next-post header line,
* contamination reported for the post's own handle, legitimate body
  mentions and posts above/below the captured post,
* capture running to ``max_screens`` because the post end was never
  proven even though the next post had already started.
"""

import tempfile
import unittest
from pathlib import Path
from xml.sax.saxutils import quoteattr

from PIL import Image

import post_detector as pd
from full_post_capture import (
    CAPTURE_COMPLETE_MULTISCREEN,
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
    (245, 245, 200),
]


def make_words(lines, top_start=90, line_gap=40, left=60, confidence=95,
               height=28):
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


def _node(text, left, top, right, bottom, desc=""):
    return (
        f"<node text={quoteattr(text)} content-desc={quoteattr(desc)} "
        f'bounds="[{left},{top}][{right},{bottom}]" />'
    )


def make_hierarchy(headers=(), texts=(), engagement_tops=()):
    """Minimal real-schema hierarchy consumed by post_detector."""
    parts = []
    for header in headers:
        top = header["top"]
        parts.append(_node(header["name"], 165, top, 300, top + 40))
        parts.append(_node(header["handle"], 310, top, 450, top + 40))
        parts.append(_node("· " + header["age"], 460, top, 520, top + 40))
    for text in texts:
        parts.append(
            _node(text["text"], 165, text["top"], 1049, text["bottom"])
        )
    for top in engagement_tops:
        parts.append(_node("", 165, top, 220, top + 40, desc="reply"))
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<hierarchy rotation="0">'
        + "".join(parts)
        + "</hierarchy>"
    )


class FakeDevice:
    """Deterministic screenshots, OCR and optional hierarchy/expansion."""

    def __init__(self, temp, screens, *, top_starts=None, hierarchies=None,
                 expanded=None):
        self.temp = Path(temp)
        self.screens = screens
        self.top_starts = top_starts or [90] * len(screens)
        self.hierarchies = hierarchies or [None] * len(screens)
        self.paths = []
        self.color_to_index = {}
        self.current = 0
        self.scroll_calls = 0
        self.capture_calls = 0
        self.expand_calls = []
        self.expanded = expanded
        for index, lines in enumerate(screens):
            path = self.temp / f"device_{index:02d}.png"
            Image.new(
                "RGB", (WIDTH, HEIGHT), COLORS[index % len(COLORS)]
            ).save(path)
            self.paths.append(path)
            self.color_to_index[COLORS[index % len(COLORS)]] = index
        if expanded is not None:
            path = self.temp / "device_expanded.png"
            Image.new(
                "RGB", (WIDTH, HEIGHT), COLORS[len(screens) % len(COLORS)]
            ).save(path)
            self.expanded_path = path
            self.color_to_index[
                COLORS[len(screens) % len(COLORS)]
            ] = "expanded"

    def capture_screen(self):
        self.capture_calls += 1
        return self.paths[0]

    def capture_hierarchy(self):
        if self.current == "expanded":
            return self.expanded.get("hierarchy")
        return self.hierarchies[self.current]

    def scroll(self, *args, **kwargs):
        self.scroll_calls += 1
        next_index = self.scroll_calls
        if next_index >= len(self.paths):
            self.current = len(self.paths) - 1
            return {
                "screenshot": self.paths[-1],
                "changed": False,
                "signature": "end",
                "hierarchy": self.hierarchies[-1],
            }
        self.current = next_index
        return {
            "screenshot": self.paths[next_index],
            "changed": True,
            "signature": f"sig-{next_index}",
            "hierarchy": self.hierarchies[next_index],
        }

    def expand(self, control, post):
        self.expand_calls.append({"control": dict(control), "post": dict(post)})
        if self.expanded is None:
            raise RuntimeError("no expanded screen configured")
        self.current = "expanded"
        return {
            "screenshot": self.expanded_path,
            "hierarchy": self.expanded.get("hierarchy"),
        }

    def extract_words(self, path):
        with Image.open(path) as image:
            color = image.convert("RGB").getpixel((0, 0))
        index = self.color_to_index.get(color)
        if index == "expanded":
            lines = self.expanded["lines"]
            return make_words(lines, top_start=self.expanded.get("top", 90))
        if index is None:
            return []
        return make_words(
            self.screens[index], top_start=self.top_starts[index]
        )


def long_post(**overrides):
    post = {
        "author": "Alice @alice",
        "author_handle": "@alice",
        "text": (
            "Hello world beginning line\n"
            "shared alpha line\n"
            "shared beta line\n"
            "agents plus a new Lean 4"
        ),
        "expected_beginning": "Hello world beginning",
        "expected_middle": "shared beta",
        "expected_end": "the end marker here",
        "completeness": "TRUNCATED",
        "author_association": "trusted",
    }
    post.update(overrides)
    return post


class ClippedOverlapTests(unittest.TestCase):
    def test_clipped_bottom_line_does_not_break_valid_overlap(self):
        """Live failure: screen ended with a partially visible next header."""
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                [
                    "Hello world beginning line",
                    "shared alpha line",
                    "shared beta line",
                    "clipped next header",
                ],
                [
                    "shared alpha line",
                    "shared beta line",
                    "the end marker here",
                ],
            ]
            device = FakeDevice(
                temp, screens, top_starts=[90, 90]
            )
            result = capture_full_post(
                long_post(),
                capture_screen=device.capture_screen,
                scroll=device.scroll,
                extract_words=device.extract_words,
                temp_dir=temp,
            )
        self.assertEqual(result["stitch_status"], STITCH_VERIFIED)
        self.assertEqual(result["status"], STITCH_VERIFIED)
        self.assertEqual(len(result["originals"]), 2)


class InlineExpansionTests(unittest.TestCase):
    def _fixture(self, temp):
        screens = [
            [
                "Alice @alice · 2m",
                "Hello world beginning line",
                "shared alpha line",
                "shared beta line",
            ],
            [
                "Hello world beginning line",
                "shared alpha line",
                "shared beta line",
                "agents plus a new Lean 4 Show more",
            ],
        ]
        truncated_text = (
            "Hello world beginning line shared alpha line shared beta line "
            "agents plus a new Lean 4 Show more"
        )
        full_text = (
            "Hello world beginning line shared alpha line shared beta line "
            "agents plus a new Lean 4 library for formal verification. "
            "the end marker here"
        )
        initial_hierarchy = make_hierarchy(
            headers=[
                {"name": "Alice", "handle": "@alice", "age": "2m", "top": 90}
            ],
            texts=[{"text": truncated_text, "top": 140, "bottom": 300}],
        )
        expanded_hierarchy = make_hierarchy(
            headers=[
                {"name": "Alice", "handle": "@alice", "age": "2m", "top": 90}
            ],
            texts=[{"text": full_text, "top": 140, "bottom": 330}],
        )
        expanded = {
            "lines": [
                "Hello world beginning line",
                "shared alpha line",
                "shared beta line",
                "agents plus a new Lean 4 library for formal verification.",
                "the end marker here",
            ],
            "hierarchy": expanded_hierarchy,
        }
        device = FakeDevice(
            temp,
            screens,
            hierarchies=[initial_hierarchy, None],
            expanded=expanded,
        )
        return device, full_text

    def test_inline_show_more_is_expanded_once(self):
        with tempfile.TemporaryDirectory() as temp:
            device, full_text = self._fixture(temp)
            result = capture_full_post(
                long_post(),
                capture_screen=device.capture_screen,
                scroll=device.scroll,
                extract_words=device.extract_words,
                expand=device.expand,
                capture_hierarchy=device.capture_hierarchy,
                temp_dir=temp,
            )
            pre = result["pre_expansion"]["originals"][0]
            self.assertTrue(Path(pre["path"]).is_file())
            self.assertNotEqual(pre["path"], result["originals"][0]["path"])
            self.assertTrue(result["hierarchy_paths"])
            self.assertTrue(all(
                Path(path).is_file()
                for path in result["hierarchy_paths"]
            ))
        self.assertEqual(len(device.expand_calls), 1)
        control = device.expand_calls[0]["control"]
        self.assertEqual(control["text"], "Show more")
        self.assertEqual(result["expansion"]["action"], "expanded_once")
        self.assertTrue(result["expansion"]["show_more_detected"])
        self.assertTrue(result["pre_expansion"])
        self.assertEqual(
            len(result["pre_expansion"]["originals"]), 1
        )
        self.assertEqual(result["text_source"], "hierarchy")
        self.assertEqual(result["text"], full_text)
        self.assertEqual(result["stitch_status"], STITCH_VERIFIED)

    def test_expanded_long_post_promotes_only_with_full_text(self):
        with tempfile.TemporaryDirectory() as temp:
            device, full_text = self._fixture(temp)
            result = capture_full_post(
                long_post(),
                capture_screen=device.capture_screen,
                scroll=device.scroll,
                extract_words=device.extract_words,
                expand=device.expand,
                capture_hierarchy=device.capture_hierarchy,
                temp_dir=temp,
            )
            promoted = pd.promote_capture_completeness(long_post(), result)
        self.assertEqual(result["capture_status"], CAPTURE_COMPLETE_MULTISCREEN)
        self.assertEqual(promoted["completeness"], "COMPLETE")
        self.assertEqual(promoted["author"], "Alice @alice")
        self.assertEqual(promoted["text"], full_text)
        self.assertEqual(promoted["stitch_status"], STITCH_VERIFIED)

    def test_collapsed_post_without_expansion_never_promotes(self):
        with tempfile.TemporaryDirectory() as temp:
            device, _ = self._fixture(temp)
            result = capture_full_post(
                long_post(),
                capture_screen=device.capture_screen,
                scroll=device.scroll,
                extract_words=device.extract_words,
                capture_hierarchy=device.capture_hierarchy,
                temp_dir=temp,
            )
            promoted = pd.promote_capture_completeness(long_post(), result)
        self.assertNotEqual(result["status"], STITCH_VERIFIED)
        self.assertEqual(promoted["completeness"], "TRUNCATED")


class ContaminationScopeTests(unittest.TestCase):
    def test_posts_above_below_and_body_mentions_are_not_contamination(self):
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                [
                    "@carol · 5m",
                    "Alice @alice · 2m",
                    "Hello world beginning line",
                    "shared alpha line",
                    "shared beta line",
                ],
                [
                    "shared alpha line",
                    "shared beta line",
                    "the end marker here",
                    "Bob @bob · 4m",
                ],
            ]
            device = FakeDevice(temp, screens)
            result = capture_full_post(
                long_post(),
                capture_screen=device.capture_screen,
                scroll=device.scroll,
                extract_words=device.extract_words,
                temp_dir=temp,
            )
        self.assertEqual(result["contamination"], [])
        self.assertEqual(result["status"], STITCH_VERIFIED)
        self.assertGreater(result["regions"][0]["top"], 0)
        self.assertLess(result["regions"][-1]["bottom"], HEIGHT)

    def test_author_handle_from_author_field_is_allowed(self):
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                [
                    "Akitti @Akitti · 8m",
                    "Hello world beginning line",
                    "shared alpha line",
                    "shared beta line",
                ],
                [
                    "shared alpha line",
                    "shared beta line",
                    "the end marker here",
                ],
            ]
            device = FakeDevice(temp, screens)
            post = long_post(
                author="Akitti @Akitti",
                author_handle="@Akitti",
            )
            result = capture_full_post(
                post,
                capture_screen=device.capture_screen,
                scroll=device.scroll,
                extract_words=device.extract_words,
                temp_dir=temp,
            )
        self.assertEqual(result["contamination"], [])

    def test_other_author_inside_capture_region_is_contamination(self):
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                [
                    "Alice @alice · 2m",
                    "Hello world beginning line",
                    "shared alpha line",
                    "shared beta line",
                ],
                [
                    "shared alpha line",
                    "shared beta line",
                    "Bob @bob · 4m",
                    "the end marker here",
                ],
            ]
            device = FakeDevice(temp, screens)
            result = capture_full_post(
                long_post(),
                capture_screen=device.capture_screen,
                scroll=device.scroll,
                extract_words=device.extract_words,
                temp_dir=temp,
            )
        self.assertIn("@bob", result["contamination"])
        self.assertEqual(result["status"], NEEDS_REVIEW)


class ContinuityTests(unittest.TestCase):
    def test_missing_overlap_between_screens_is_unverified(self):
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                [
                    "Hello world beginning line",
                    "shared alpha line",
                    "shared beta line",
                ],
                [
                    "unrelated gamma line",
                    "unrelated delta line",
                    "the end marker here",
                ],
            ]
            device = FakeDevice(temp, screens)
            result = capture_full_post(
                long_post(),
                capture_screen=device.capture_screen,
                scroll=device.scroll,
                extract_words=device.extract_words,
                temp_dir=temp,
            )
        self.assertEqual(result["stitch_status"], STITCH_UNVERIFIED)
        self.assertIsNone(result["stitched_path"])
        self.assertNotEqual(result["status"], STITCH_VERIFIED)

    def test_duplicate_overlap_lines_appear_once_in_capture_text(self):
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                [
                    "Hello world beginning line",
                    "shared alpha line",
                    "shared beta line",
                ],
                [
                    "shared alpha line",
                    "shared beta line",
                    "the end marker here",
                ],
            ]
            device = FakeDevice(temp, screens)
            result = capture_full_post(
                long_post(),
                capture_screen=device.capture_screen,
                scroll=device.scroll,
                extract_words=device.extract_words,
                temp_dir=temp,
            )
        text = result.get("text") or ""
        self.assertEqual(text.count("shared alpha line"), 1)
        self.assertEqual(text.count("shared beta line"), 1)

    def test_beginning_outside_viewport_is_not_promoted(self):
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                [
                    "Alice @alice · 2m",
                    "continuing body after the beginning",
                    "shared alpha line",
                    "shared beta line",
                ],
                [
                    "shared alpha line",
                    "shared beta line",
                    "the end marker here",
                ],
            ]
            device = FakeDevice(temp, screens)
            post = long_post()
            result = capture_full_post(
                post,
                capture_screen=device.capture_screen,
                scroll=device.scroll,
                extract_words=device.extract_words,
                temp_dir=temp,
            )
            promoted = pd.promote_capture_completeness(post, result)
        self.assertFalse(result["coverage"]["beginning"])
        self.assertNotEqual(promoted["completeness"], "COMPLETE")

    def test_changed_author_boundary_stops_capture(self):
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                [
                    "Alice @alice · 2m",
                    "Hello world beginning line",
                    "shared alpha line",
                    "shared beta line",
                ],
                [
                    "shared alpha line",
                    "shared beta line",
                    "the end marker here",
                    "Bob @bob · 4m",
                    "unrelated content from bob",
                ],
                [
                    "unrelated content from bob",
                    "more unrelated content",
                ],
            ]
            boundary_hierarchy = make_hierarchy(
                headers=[
                    {"name": "Bob", "handle": "@bob", "age": "4m", "top": 210}
                ],
                texts=[
                    {
                        "text": "unrelated content from bob",
                        "top": 250,
                        "bottom": 330,
                    }
                ],
            )
            device = FakeDevice(
                temp, screens, hierarchies=[None, boundary_hierarchy, None]
            )
            result = capture_full_post(
                long_post(),
                capture_screen=device.capture_screen,
                scroll=device.scroll,
                extract_words=device.extract_words,
                capture_hierarchy=device.capture_hierarchy,
                temp_dir=temp,
            )
        self.assertEqual(len(result["originals"]), 2)
        self.assertEqual(result["end_reason"], "post_boundary")
        self.assertEqual(result["contamination"], [])
        self.assertLessEqual(result["regions"][-1]["bottom"], 210)
        self.assertEqual(device.scroll_calls, 1)


class MaxScreenTests(unittest.TestCase):
    def test_max_screens_without_boundary_stays_truncated(self):
        with tempfile.TemporaryDirectory() as temp:
            screens = [
                [
                    "Hello world beginning line",
                    "shared alpha line",
                    "shared beta line",
                ],
                [
                    "shared alpha line",
                    "shared beta line",
                    "agents plus a new Lean 4",
                ],
                [
                    "shared beta line",
                    "agents plus a new Lean 4",
                    "more body line",
                ],
                [
                    "agents plus a new Lean 4",
                    "more body line",
                    "the end marker here",
                ],
            ]
            device = FakeDevice(temp, screens)
            result = capture_full_post(
                long_post(),
                capture_screen=device.capture_screen,
                scroll=device.scroll,
                extract_words=device.extract_words,
                temp_dir=temp,
                max_screens=3,
            )
            promoted = pd.promote_capture_completeness(long_post(), result)
        self.assertEqual(result["status"], TRUNCATED)
        self.assertIn("max_screens", result["reason"])
        self.assertNotEqual(promoted["completeness"], "COMPLETE")


class HierarchyBeginningAnchorTests(unittest.TestCase):
    """Live failure: beginning missed by OCR but proven by trusted hierarchy."""

    def _post_with_region(self, text, top=1833):
        post = long_post(text=text, expected_beginning=text.splitlines()[0])
        post["author"] = "@Chinazhidx China AI News"
        post["author_handle"] = "@Chinazhidx"
        post["screen_region"] = {"top": top, "bottom": top + 500}
        return post

    def test_hierarchy_beginning_anchor_when_ocr_misses_beginning(self):
        from full_post_capture import _region_for_screen, _lines_from_words
        lines = make_words(
            ["Yuyang Zhao and collaborators", "built a robot model"],
            top_start=1868,
        )
        post = self._post_with_region(
            "Yuyang Zhao and collaborators built a 4.5B robot model that remembers up to a minute of interaction.",
            top=1833,
        )
        region = _region_for_screen(
            _lines_from_words(lines), post, first=True,
            boundary_top=None, height=2400,
        )
        self.assertEqual(region["anchor_source"], "hierarchy")
        self.assertLessEqual(region["top"], 1868)

    def test_beginning_absent_from_viewport_stays_unrecognized(self):
        from full_post_capture import _region_for_screen, _coverage
        from full_post_capture import _lines_from_words
        lines = make_words(["Z", "Y"], top_start=100)
        post = self._post_with_region("a unique beginning sentence for the post", top=2000)
        region = _region_for_screen(
            _lines_from_words(lines), post, first=True,
            boundary_top=None, height=2400,
        )
        cov = _coverage([{"lines": _lines_from_words(lines)}], post, [region])
        self.assertFalse(cov["beginning"])

    def test_hierarchy_anchor_without_ocr_header_line(self):
        from full_post_capture import _region_for_screen
        # OCR renders no recognizable header for the trusted post.
        words = make_words(["Google released some rather interesting"], top_start=1868)
        from full_post_capture import _lines_from_words
        post = self._post_with_region(
            "Yuyang Zhao and collaborators built a robot model", top=1833)
        region = _region_for_screen(
            _lines_from_words(words), post, first=True,
            boundary_top=None, height=2400,
        )
        self.assertEqual(region["anchor_source"], "hierarchy")

    def test_invalid_hierarchy_falls_back_to_ocr(self):
        from full_post_capture import _region_for_screen, _lines_from_words
        lines = make_words(["@Chinazhidx · 3m", "A body line"])
        post = long_post(expected_beginning="A body line")
        post["author"] = "@Chinazhidx"
        # no screen_region -> OCR fallback path
        region = _region_for_screen(
            _lines_from_words(lines), post, first=True,
            boundary_top=None, height=2400,
        )
        self.assertEqual(region["anchor_source"], "ocr")

    def test_adjacent_post_header_not_used_as_beginning_anchor(self):
        from full_post_capture import _region_for_screen, _lines_from_words
        # A different-author header near the trusted region top must not
        # become the selected post's beginning anchor.
        lines = make_words(["@SomeOtherPost · 1m", "unrelated"])
        post = self._post_with_region(
            "Yuyang Zhao and collaborators built a robot model")
        region = _region_for_screen(
            _lines_from_words(lines), post, first=True,
            boundary_top=None, height=2400,
        )
        self.assertNotEqual(region["anchor_source"], "hierarchy")

    def test_live_run_a_replay_recognizes_beginning(self):
        run = Path("/data/data/com.termux/files/usr/tmp/opencode/longpost_device_20261124T171741")
        if not run.exists():
            self.skipTest("archived device evidence not available")
        import post_detector as pd
        posts = pd.extract_posts_from_hierarchy((run / "initial_hierarchy.xml").read_text())
        sel = [p for p in posts if p.get("author_handle") == "@Chinazhidx"][0]
        shots = [run / "original_00.png", run / "original_01.png"]

        class FakeDevice:
            def __init__(self):
                self.i = 0
            def capture(self):
                return shots[0]
            def scroll(self):
                self.i += 1
                if self.i >= len(shots):
                    return {"screenshot": shots[-1], "changed": False, "signature": "end"}
                return {"screenshot": shots[self.i], "changed": True, "signature": f"s{self.i}"}

        device = FakeDevice()
        with tempfile.TemporaryDirectory() as temp:
            result = capture_full_post(
                sel,
                capture_screen=device.capture,
                scroll=device.scroll,
                extract_words=pd.extract_words,
                capture_hierarchy=lambda: (run / "initial_hierarchy.xml").read_text() if device.i == 0 else None,
                temp_dir=temp,
                max_screens=4,
            )
        self.assertEqual(result["coverage"]["beginning"], True)
        self.assertEqual(result["stitch_status"], STITCH_VERIFIED)


if __name__ == "__main__":
    unittest.main()
