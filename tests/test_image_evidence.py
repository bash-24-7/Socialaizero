"""Tests for image_evidence: detection, cropping, and traceable records."""

import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from image_evidence import (
    ImageEvidenceError,
    build_image_evidence_record,
    crop_to_bounds,
    find_attachment_nodes,
)


def _node(resource_id="", desc="", text="", bounds="[10,10][300,300]",
          package="com.twitter.android", cls="androidx.appcompat.widget.AppCompatImageView"):
    from xml_automation import parse_hierarchy
    xml = (
        "<hierarchy><node text=\"\" "
        f"content-desc=\"{desc}\" resource-id=\"{resource_id}\" "
        f"bounds=\"{bounds}\" package=\"{package}\" class=\"{cls}\"/>"
        "</hierarchy>"
    )
    return parse_hierarchy(xml)[0]


def _make_png(path, width=1080, height=2400):
    from PIL import Image
    img = Image.new("RGB", (width, height), (30, 30, 30))
    img.save(path, format="PNG")


class TestFindAttachmentNodes(unittest.TestCase):
    def test_attachment_node_found(self):
        node = _node(resource_id="com.twitter.android:id/rx5",
                     desc="Image", bounds="[10,10][300,300]")
        found = find_attachment_nodes("<hierarchy></hierarchy>")
        self.assertEqual(found, [])  # empty hierarchy
        # direct check via is_image_attachment_node
        from xml_automation import is_image_attachment_node
        ok, reason = is_image_attachment_node(node)
        self.assertTrue(ok)
        self.assertIsNone(reason)

    def test_avatar_rejected(self):
        node = _node(resource_id="com.twitter.android:id/profile_avatar")
        from xml_automation import is_image_attachment_node
        ok, reason = is_image_attachment_node(node)
        self.assertFalse(ok)
        self.assertEqual(reason, "avatar_or_profile_image")


class TestCropToBounds(unittest.TestCase):
    def test_crop_valid_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            shot = os.path.join(tmp, "shot.png")
            out = os.path.join(tmp, "out")
            _make_png(shot)
            path, meta = crop_to_bounds(shot, (100, 200, 500, 700), out, "img1")
            self.assertTrue(os.path.isfile(path))
            self.assertEqual(meta["mime_type"], "image/png")
            self.assertTrue(meta["validated"])
            self.assertEqual(meta["source_bounds"], [100, 200, 500, 700])
            with open(path, "rb") as f:
                digest = hashlib.sha256(f.read()).hexdigest()
            self.assertEqual(digest, meta["sha256"])
            self.assertGreater(meta["width"], 0)
            self.assertGreater(meta["height"], 0)

    def test_crop_missing_screenshot_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ImageEvidenceError):
                crop_to_bounds(
                    os.path.join(tmp, "nope.png"), (0, 0, 100, 100),
                    os.path.join(tmp, "out"), "x",
                )

    def test_crop_invalid_bounds_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            shot = os.path.join(tmp, "shot.png")
            _make_png(shot)
            with self.assertRaises(ImageEvidenceError):
                crop_to_bounds(shot, (500, 500, 100, 100),
                               os.path.join(tmp, "out"), "bad")

    def test_crop_zero_area_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            shot = os.path.join(tmp, "shot.png")
            _make_png(shot)
            with self.assertRaises(ImageEvidenceError):
                crop_to_bounds(shot, (0, 0, 5, 5),
                               os.path.join(tmp, "out"), "tiny")

    def test_crop_outside_screenshot_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            shot = os.path.join(tmp, "shot.png")
            _make_png(shot, width=200, height=200)
            with self.assertRaises(ImageEvidenceError):
                crop_to_bounds(
                    shot, (0, 0, 201, 100),
                    os.path.join(tmp, "out"), "outside",
                )

    def test_crop_uses_margin(self):
        with tempfile.TemporaryDirectory() as tmp:
            shot = os.path.join(tmp, "shot.png")
            _make_png(shot, width=200, height=200)
            path, meta = crop_to_bounds(shot, (50, 50, 150, 150),
                                        os.path.join(tmp, "out"), "marg")
            eb = meta["effective_bounds"]
            self.assertEqual(eb[0], 52)
            self.assertEqual(eb[1], 52)
            self.assertEqual(eb[2], 148)
            self.assertEqual(eb[3], 148)


class TestBuildImageEvidenceRecord(unittest.TestCase):
    def test_record_shape(self):
        from image_evidence import evaluate_attachment_nodes

        xml = (
            '<hierarchy><node bounds="[0,559][1080,1801]" '
            'class="android.view.View">'
            '<node text="@alice" bounds="[165,590][500,650]" '
            'class="android.widget.TextView"/>'
            '<node text="Body text for Alice" bounds="[165,660][900,950]" '
            'class="android.widget.TextView"/>'
            '<node content-desc="Image" bounds="[200,700][500,900]" '
            'class="android.widget.ImageView"/>'
            '</node></hierarchy>'
        )
        post = {
            "candidate_id": "cand_x",
            "fingerprint": "fp:x",
            "author": "Alice @alice",
            "author_handle": "@alice",
            "screen_region": {"top": 559, "bottom": 1801},
        }
        decision = next(
            item for item in evaluate_attachment_nodes(xml, post)
            if item["validation"] == "VALIDATED"
        )
        with tempfile.TemporaryDirectory() as tmp:
            shot = os.path.join(tmp, "shot.png")
            hierarchy = os.path.join(tmp, "hierarchy.xml")
            _make_png(shot)
            with open(hierarchy, "w", encoding="utf-8") as handle:
                handle.write(xml)
            crop_path, meta = crop_to_bounds(
                shot, decision["node"].bounds,
                os.path.join(tmp, "out"), "rec")
            session = {
                "id": "sess1",
                "capture_session_id": "sess1",
                "capture_label": "test_capture",
                "started_at": "2026-11-25T00:00:00Z",
                "hierarchy_path": hierarchy,
                "hierarchy_sha256": hashlib.sha256(
                    Path(hierarchy).read_bytes()).hexdigest(),
                "screenshot_path": shot,
                "screenshot_sha256": hashlib.sha256(
                    Path(shot).read_bytes()).hexdigest(),
                "viewport": [1080, 2400],
            }
            rec = build_image_evidence_record(
                post, decision["node"], crop_path, meta, session,
                decision=decision)
            self.assertEqual(rec["post_id"], "cand_x")
            self.assertEqual(rec["fingerprint"], "fp:x")
            self.assertEqual(rec["author"], "Alice @alice")
            self.assertEqual(rec["capture_session"], "sess1")
            self.assertEqual(rec["validation"], "VALIDATED")
            self.assertEqual(rec["association"], "common_ancestor")
            self.assertEqual(rec["crop"]["mime_type"], "image/png")


if __name__ == "__main__":
    unittest.main()
