"""Deterministic, no-device tests for AutoX visual image identity.

These tests use synthetic PIL images. They are mocked evidence tests, not
live-device verification.
"""

import hashlib
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw

from publishing import autox_visual_identity as avi


def _pattern_image(path, seed, size=256):
    image = Image.new("RGB", (size, size), (seed * 17 % 256, seed * 31 % 256, seed * 53 % 256))
    draw = ImageDraw.Draw(image)
    for i in range(0, size, 32):
        draw.rectangle((i, 0, i + 15, size), fill=(seed * 7 % 256, 255 - i % 256, i % 256))
        draw.ellipse((i, i, i + 48, i + 48), outline=(255, 255, 255), width=4)
    draw.text((20, 20), f"CAND-{seed}", fill=(255, 255, 0))
    image.save(path)
    return path


def _words(bounds, path, now=None):
    return {
        "request_id": "req-1",
        "screenshot": str(path),
        "screenshot_sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest(),
        "captured_at": now or time.time(),
        "source": "SocialAI-Zero",
        "thumbnails": [
            {"id": f"thumb-{i}", "bounds": b, "label": ""}
            for i, b in enumerate(bounds)
        ],
    }


class VisualIdentityTests(unittest.TestCase):
    def test_expected_image_distinguished_from_similar_wrong_image(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            similar_wrong = _pattern_image(root / "similar.png", 4)
            self.assertGreater(
                avi.image_similarity(expected, expected),
                avi.image_similarity(expected, similar_wrong),
            )

    def test_match_thumbnails_unique_expected(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            wrong = _pattern_image(root / "wrong.png", 11)
            screen = Image.new("RGB", (1080, 2400), (20, 20, 20))
            screen.paste(Image.open(expected).resize((240, 240)), (300, 400))
            screen.paste(Image.open(wrong).resize((240, 240)), (600, 400))
            screen_path = root / "grid.png"
            screen.save(screen_path)
            decision = avi.match_thumbnails(
                _words([(300, 400, 540, 640), (600, 400, 840, 640)], screen_path),
                expected_path=expected,
                expected_sha256=hashlib.sha256(expected.read_bytes()).hexdigest(),
            )
            self.assertEqual(decision["status"], "UNIQUE_MATCH")
            self.assertEqual(decision["match"]["id"], "thumb-0")
            self.assertGreaterEqual(decision["match"]["score"], decision["threshold"])
            self.assertGreater(decision["match"]["score"], decision["runner_up"]["score"])

    def test_match_thumbnails_rejects_wrong_thumbnail(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            wrong = _pattern_image(root / "wrong.png", 11)
            screen = Image.new("RGB", (1080, 2400), (20, 20, 20))
            screen.paste(Image.open(wrong).resize((240, 240)), (300, 400))
            screen_path = root / "grid.png"
            screen.save(screen_path)
            decision = avi.match_thumbnails(
                _words([(300, 400, 540, 640)], screen_path),
                expected_path=expected,
                expected_sha256=hashlib.sha256(expected.read_bytes()).hexdigest(),
            )
            self.assertEqual(decision["status"], "NO_MATCH")

    def test_match_thumbnails_rejects_similar_but_incorrect_image(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            similar_wrong = _pattern_image(root / "similar.png", 4)
            screen = Image.new("RGB", (1080, 2400), (20, 20, 20))
            screen.paste(Image.open(similar_wrong).resize((240, 240)), (300, 400))
            screen_path = root / "grid.png"
            screen.save(screen_path)
            decision = avi.match_thumbnails(
                _words([(300, 400, 540, 640)], screen_path),
                expected_path=expected,
                expected_sha256=hashlib.sha256(expected.read_bytes()).hexdigest(),
            )
            self.assertNotEqual(decision["status"], "UNIQUE_MATCH")

    def test_match_thumbnails_rejects_ambiguity(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            screen = Image.new("RGB", (1080, 2400), (20, 20, 20))
            thumb = Image.open(expected).resize((240, 240))
            screen.paste(thumb, (100, 400))
            screen.paste(thumb.copy(), (600, 400))
            screen_path = root / "grid.png"
            screen.save(screen_path)
            decision = avi.match_thumbnails(
                _words([(100, 400, 340, 640), (600, 400, 840, 640)], screen_path),
                expected_path=expected,
                expected_sha256=hashlib.sha256(expected.read_bytes()).hexdigest(),
            )
            self.assertEqual(decision["status"], "AMBIGUOUS")

    @staticmethod
    def _label(now, offset_seconds):
        return "Photo, item 1, taken on " + time.strftime(
            "%b %d, %Y %H:%M", time.localtime(now - offset_seconds)
        )

    def test_duplicate_cluster_resolves_only_to_newest_identical_copy(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            now = time.time()
            screen = Image.new("RGB", (1080, 2400), (20, 20, 20))
            thumb = Image.open(expected).resize((240, 240))
            screen.paste(thumb, (100, 400))
            screen.paste(thumb.copy(), (600, 400))
            screen_path = root / "grid.png"
            screen.save(screen_path)
            bounds = [(100, 400, 340, 640), (600, 400, 840, 640)]
            request = _words(bounds, screen_path, now=now)
            request["thumbnails"][0]["label"] = self._label(now, 3600)
            request["thumbnails"][1]["label"] = self._label(now, 120)
            decision = avi.match_thumbnails(
                request, expected,
                hashlib.sha256(expected.read_bytes()).hexdigest(),
            )
            self.assertEqual(decision["status"], "AMBIGUOUS")
            resolved = avi.resolve_duplicate_cluster(request, decision)
            self.assertEqual(resolved["status"], "DUPLICATE_CLUSTER_RESOLVED")
            self.assertEqual(resolved["best"]["id"], "thumb-1")
            self.assertGreaterEqual(
                resolved["min_pairwise_similarity"],
                avi.DUPLICATE_CONTENT_SIMILARITY,
            )

    def test_duplicate_cluster_rejects_distinct_high_scoring_candidates(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            now = time.time()
            screen = Image.new("RGB", (1080, 2400), (20, 20, 20))
            screen.paste(Image.open(expected).resize((240, 240)), (100, 400))
            screen.paste(
                Image.open(expected).resize((240, 240)).transpose(Image.FLIP_LEFT_RIGHT),
                (600, 400),
            )
            screen_path = root / "grid.png"
            screen.save(screen_path)
            bounds = [(100, 400, 340, 640), (600, 400, 840, 640)]
            request = _words(bounds, screen_path, now=now)
            request["thumbnails"][0]["label"] = self._label(now, 3600)
            request["thumbnails"][1]["label"] = self._label(now, 120)
            decision = avi.match_thumbnails(
                request, expected,
                hashlib.sha256(expected.read_bytes()).hexdigest(),
            )
            if decision["status"] == "AMBIGUOUS":
                resolved = avi.resolve_duplicate_cluster(request, decision)
                self.assertEqual(resolved["status"], "DISTINCT_AMBIGUOUS_CANDIDATES")

    def test_duplicate_cluster_requires_parseable_labels(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            screen = Image.new("RGB", (1080, 2400), (20, 20, 20))
            thumb = Image.open(expected).resize((240, 240))
            screen.paste(thumb, (100, 400))
            screen.paste(thumb.copy(), (600, 400))
            screen_path = root / "grid.png"
            screen.save(screen_path)
            request = _words([(100, 400, 340, 640), (600, 400, 840, 640)], screen_path)
            decision = avi.match_thumbnails(
                request, expected,
                hashlib.sha256(expected.read_bytes()).hexdigest(),
            )
            self.assertEqual(decision["status"], "AMBIGUOUS")
            resolved = avi.resolve_duplicate_cluster(request, decision)
            self.assertEqual(resolved["status"], "DUPLICATE_LABEL_UNAVAILABLE")

    def test_unlabeled_wrapper_bounds_do_not_block_resolution(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            now = time.time()
            screen = Image.new("RGB", (1080, 2400), (20, 20, 20))
            thumb = Image.open(expected).resize((240, 240))
            screen.paste(thumb, (100, 400))
            screen.paste(thumb.copy(), (600, 400))
            screen_path = root / "grid.png"
            screen.save(screen_path)
            bounds = [(100, 400, 340, 640), (600, 400, 840, 640)]
            request = _words(bounds, screen_path, now=now)
            request["thumbnails"][0]["label"] = self._label(now, 3600)
            request["thumbnails"][1]["label"] = self._label(now, 120)
            request["thumbnails"].append({
                "id": "thumb-2", "bounds": [601, 401, 839, 639], "label": ""
            })
            decision = avi.match_thumbnails(
                request, expected,
                hashlib.sha256(expected.read_bytes()).hexdigest(),
            )
            self.assertEqual(decision["status"], "AMBIGUOUS")
            resolved = avi.resolve_duplicate_cluster(request, decision)
            self.assertEqual(resolved["status"], "DUPLICATE_CLUSTER_RESOLVED")
            self.assertEqual(resolved["best"]["id"], "thumb-1")

    def test_large_wrapper_bounds_offset_does_not_block_duplicate_resolution(self):
        # AutoX exposes a labelled thumbnail and an unlabeled wrapper whose
        # bounds can differ by a few pixels. The wrapper is the same image, so
        # it must not block duplicate-cluster resolution merely because a raw
        # crop comparison is sensitive to that UI offset.
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            now = time.time()
            screen = Image.new("RGB", (1080, 2400), (20, 20, 20))
            thumb = Image.open(expected).resize((240, 240))
            screen.paste(thumb, (100, 400))
            screen.paste(thumb.copy(), (600, 400))
            screen_path = root / "grid.png"
            screen.save(screen_path)
            request = _words(
                [(100, 400, 340, 640), (600, 400, 840, 640)], screen_path, now=now
            )
            request["thumbnails"][0]["label"] = self._label(now, 3600)
            request["thumbnails"][1]["label"] = self._label(now, 120)
            request["thumbnails"].append({
                "id": "thumb-2", "bounds": [598, 398, 842, 642], "label": ""
            })
            decision = avi.match_thumbnails(
                request, expected,
                hashlib.sha256(expected.read_bytes()).hexdigest(),
            )
            self.assertEqual(decision["status"], "AMBIGUOUS")
            resolved = avi.resolve_duplicate_cluster(request, decision)
            self.assertEqual(resolved["status"], "DUPLICATE_CLUSTER_RESOLVED")
            self.assertEqual(resolved["best"]["id"], "thumb-1")
            self.assertGreaterEqual(
                resolved["min_pairwise_similarity"],
                avi.DUPLICATE_CONTENT_SIMILARITY,
            )

    def test_missing_expected_evidence_rejects(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            screen = Image.new("RGB", (1080, 2400), (20, 20, 20))
            screen_path = root / "grid.png"
            screen.save(screen_path)
            decision = avi.match_thumbnails(
                _words([(300, 400, 540, 640)], screen_path),
                expected_path=root / "missing.png",
                expected_sha256=hashlib.sha256(expected.read_bytes()).hexdigest(),
            )
            self.assertEqual(decision["status"], "EXPECTED_IMAGE_UNAVAILABLE")

    def test_wrong_expected_sha_rejects(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            screen = Image.new("RGB", (1080, 2400), (20, 20, 20))
            screen_path = root / "grid.png"
            screen.save(screen_path)
            decision = avi.match_thumbnails(
                _words([(300, 400, 540, 640)], screen_path),
                expected_path=expected,
                expected_sha256="0" * 64,
            )
            self.assertEqual(decision["status"], "EXPECTED_IMAGE_EVIDENCE_MISMATCH")

    def test_invalid_bounds_rejects(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            screen = Image.new("RGB", (1080, 2400), (20, 20, 20))
            screen_path = root / "grid.png"
            screen.save(screen_path)
            decision = avi.match_thumbnails(
                _words([(900, 2200, 1200, 2500)], screen_path),
                expected_path=expected,
                expected_sha256=hashlib.sha256(expected.read_bytes()).hexdigest(),
            )
            self.assertEqual(decision["status"], "INVALID_THUMBNAIL_BOUNDS")

    def test_stale_screenshot_rejects(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            screen = Image.new("RGB", (1080, 2400), (20, 20, 20))
            screen_path = root / "grid.png"
            screen.save(screen_path)
            request = _words([(300, 400, 540, 640)], screen_path, now=time.time() - 600)
            decision = avi.match_thumbnails(
                request,
                expected_path=expected,
                expected_sha256=hashlib.sha256(expected.read_bytes()).hexdigest(),
            )
            self.assertEqual(decision["status"], "STALE_SCREENSHOT")

    def test_wrong_source_album_rejects(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            expected = _pattern_image(root / "expected.png", 3)
            screen = Image.new("RGB", (1080, 2400), (20, 20, 20))
            screen_path = root / "grid.png"
            screen.save(screen_path)
            request = _words([(300, 400, 540, 640)], screen_path)
            request["source"] = "Camera"
            decision = avi.match_thumbnails(
                request,
                expected_path=expected,
                expected_sha256=hashlib.sha256(expected.read_bytes()).hexdigest(),
            )
            self.assertEqual(decision["status"], "WRONG_ALBUM")


if __name__ == "__main__":
    unittest.main()
