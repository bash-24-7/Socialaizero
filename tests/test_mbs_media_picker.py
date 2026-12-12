"""Tests for mbs_media_picker (deterministic, no device)."""

import hashlib
import os
import tempfile
import unittest

from PIL import Image

import mbs_media_picker as mmp


def _png(path, w=16, h=16):
    Image.new("RGB", (w, h), (1, 2, 3)).save(path, format="PNG")


class TestVerifySharedImage(unittest.TestCase):
    def test_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "a.png")
            _png(p, 32, 24)
            sha = hashlib.sha256(open(p, "rb").read()).hexdigest()
            ok, info, reason = mmp.verify_shared_image(p, expected_sha256=sha, expected_dimensions=(32, 24))
            self.assertTrue(ok)
            self.assertIsNone(reason)
            self.assertEqual(info["width"], 32)

    def test_missing_file(self):
        ok, info, reason = mmp.verify_shared_image("/nope.png")
        self.assertFalse(ok)
        self.assertEqual(reason, "file_missing")

    def test_sha_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "a.png")
            _png(p)
            ok, info, reason = mmp.verify_shared_image(p, expected_sha256="0" * 64)
            self.assertFalse(ok)
            self.assertEqual(reason, "sha256_mismatch")

    def test_dim_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "a.png")
            _png(p, 16, 16)
            ok, info, reason = mmp.verify_shared_image(p, expected_dimensions=(32, 24))
            self.assertFalse(ok)
            self.assertEqual(reason, "dimensions_mismatch")


class TestIdentifyPickerImage(unittest.TestCase):
    def test_exact_filename_unique(self):
        labels = [{"text": "foo.png"}, {"text": "bar.png"}]
        m = mmp.identify_picker_image(labels, "foo.png")
        self.assertEqual(m["text"], "foo.png")

    def test_ambiguous_none(self):
        labels = [{"text": "foo.png"}, {"text": "foo.png"}]
        self.assertIsNone(mmp.identify_picker_image(labels, "foo.png"))

    def test_no_match_none(self):
        labels = [{"text": "bar.png"}]
        self.assertIsNone(mmp.identify_picker_image(labels, "foo.png"))

    def test_empty_none(self):
        self.assertIsNone(mmp.identify_picker_image([], "foo.png"))
        self.assertIsNone(mmp.identify_picker_image([{"text": "x"}], None))


class TestIdentifyByThumbnail(unittest.TestCase):
    def test_exact_match(self):
        thumbs = [{"sha256": "abc", "dimensions": (10, 10)}]
        m = mmp.identify_by_thumbnail(thumbs, "abc", (10, 10))
        self.assertEqual(m["sha256"], "abc")

    def test_ambiguous_none(self):
        thumbs = [{"sha256": "abc"}, {"sha256": "abc"}]
        self.assertIsNone(mmp.identify_by_thumbnail(thumbs, "abc", None))

    def test_no_match_none(self):
        self.assertIsNone(mmp.identify_by_thumbnail([{"sha256": "x"}], "abc", None))


class TestBuildSelectionPlan(unittest.TestCase):
    def test_gallery_source_ok(self):
        status, target = mmp.build_selection_plan(
            "foo.png", picker_labels=[{"text": "foo.png"}], gallery_source="Gallery")
        self.assertEqual(status, mmp.STATUS_IMAGE_SELECTION_VERIFIED)
        self.assertEqual(target["text"], "foo.png")

    def test_wrong_source(self):
        status, target = mmp.build_selection_plan(
            "foo.png", picker_labels=[{"text": "foo.png"}], gallery_source="Camera")
        self.assertEqual(status, mmp.STATUS_GALLERY_SOURCE_UNVERIFIED)
        self.assertIsNone(target)

    def test_no_identity(self):
        status, target = mmp.build_selection_plan(
            "foo.png", picker_labels=[{"text": "bar.png"}], gallery_source="Gallery")
        self.assertEqual(status, mmp.STATUS_IMAGE_IDENTITY_UNVERIFIED)
        self.assertIsNone(target)

    def test_empty_gallery(self):
        status, target = mmp.build_selection_plan(
            "foo.png", picker_labels=[], gallery_source="Gallery")
        self.assertEqual(status, mmp.STATUS_IMAGE_IDENTITY_UNVERIFIED)


class TestVerifyAttachmentInComposer(unittest.TestCase):
    def test_filename_match(self):
        ok, reason = mmp.verify_attachment_in_composer("attached foo.png here", expected_filename="foo.png")
        self.assertTrue(ok)

    def test_no_match(self):
        ok, reason = mmp.verify_attachment_in_composer("attached something", expected_filename="foo.png")
        self.assertFalse(ok)

    def test_sha_match(self):
        ok, reason = mmp.verify_attachment_in_composer("sha abc123", expected_sha256="abc123")
        self.assertTrue(ok)


class TestStatusForFailure(unittest.TestCase):
    def test_mapping(self):
        self.assertEqual(mmp.status_for_failure("picker_not_opened"), mmp.STATUS_PICKER_OPEN_FAILED)
        self.assertEqual(mmp.status_for_failure("source_unverified"), mmp.STATUS_GALLERY_SOURCE_UNVERIFIED)


class TestStagingPolicy(unittest.TestCase):
    def test_no_unprocessed_allows(self):
        self.assertTrue(mmp.staging_allowed([{"reconciled": True}, {"published": True}]))

    def test_unprocessed_blocks(self):
        self.assertFalse(mmp.staging_allowed([{"id": "x"}]))

    def test_reconcile_returns_blockers(self):
        ok, blockers = mmp.reconcile_staging([{"id": "x"}, {"reconciled": True}])
        self.assertFalse(ok)
        self.assertEqual(len(blockers), 1)

    def test_empty_allows(self):
        self.assertTrue(mmp.staging_allowed([]))


class TestCleanup(unittest.TestCase):
    def test_blocked_without_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            sp = os.path.join(tmp, "shared.png")
            open(sp, "w").write("x")
            ok, reason = mmp.cleanup_published_image("/priv/img.png", sp, publication_confirmed=False)
            self.assertFalse(ok)
            self.assertEqual(reason, "publication_not_confirmed")
            self.assertTrue(os.path.isfile(sp))

    def test_blocked_when_uncertain(self):
        with tempfile.TemporaryDirectory() as tmp:
            sp = os.path.join(tmp, "shared.png")
            open(sp, "w").write("x")
            ok, reason = mmp.cleanup_published_image("/priv/img.png", sp, publication_confirmed=True, publication_uncertain=True)
            self.assertFalse(ok)
            self.assertEqual(reason, "publication_uncertain")
            self.assertTrue(os.path.isfile(sp))

    def test_successful_cleanup_removes_shared_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            sp = os.path.join(tmp, "shared.png")
            open(sp, "w").write("x")
            pp = os.path.join(tmp, "private.png")
            open(pp, "w").write("y")
            ok, reason = mmp.cleanup_published_image(pp, sp, publication_confirmed=True)
            self.assertTrue(ok, reason)
            self.assertFalse(os.path.exists(sp))
            self.assertTrue(os.path.exists(pp))

    def test_cleanup_preserves_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            sp = os.path.join(tmp, "shared.png")
            open(sp, "w").write("x")
            pp = os.path.join(tmp, "private.png")
            open(pp, "w").write("y")
            mmp.cleanup_published_image(pp, sp, publication_confirmed=True)
            self.assertTrue(os.path.exists(pp))

    def test_verify_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            sp = os.path.join(tmp, "x.png")
            open(sp, "w").write("x")
            self.assertFalse(mmp.verify_cleanup(sp))
            os.remove(sp)
            self.assertTrue(mmp.verify_cleanup(sp))

    def test_cleanup_blocked_shared_equals_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            sp = os.path.join(tmp, "same.png")
            open(sp, "w").write("x")
            ok, reason = mmp.cleanup_published_image(sp, sp, publication_confirmed=True)
            self.assertFalse(ok)
            self.assertEqual(reason, "shared_equals_private")


class TestVerifyVisualIdentity(unittest.TestCase):
    def test_confirmed_exact_match(self):
        thumbs = [{"sha256": "abc", "dimensions": (640, 480)}]
        status, details = mmp.verify_visual_identity("abc", (640, 480), thumbs)
        self.assertEqual(status, "VISUAL_IDENTITY_CONFIRMED")

    def test_uncertain_ambiguous(self):
        thumbs = [{"sha256": "abc"}, {"sha256": "abc"}]
        status, details = mmp.verify_visual_identity("abc", (640, 480), thumbs)
        self.assertEqual(status, "VISUAL_IDENTITY_UNCERTAIN")
        self.assertEqual(details["reason"], "ambiguous_matches")

    def test_not_visible_no_match(self):
        thumbs = [{"sha256": "xyz", "dimensions": (100, 100)}]
        status, details = mmp.verify_visual_identity("abc", (640, 480), thumbs)
        self.assertEqual(status, "NOT_VISIBLE_IN_MBS")

    def test_missing_reference(self):
        status, details = mmp.verify_visual_identity(None, (640, 480), [])
        self.assertEqual(status, "VISUAL_IDENTITY_UNCERTAIN")
        self.assertEqual(details["reason"], "missing_reference")

    def test_stale_screenshot(self):
        thumbs = [{"sha256": "abc", "dimensions": (640, 480)}]
        status, details = mmp.verify_visual_identity("abc", (640, 480), thumbs, stale=True)
        self.assertEqual(status, "VISUAL_IDENTITY_UNCERTAIN")
        self.assertEqual(details["reason"], "stale_screenshot")

    def test_empty_thumbnails(self):
        status, details = mmp.verify_visual_identity("abc", (640, 480), [])
        self.assertEqual(status, "NOT_VISIBLE_IN_MBS")

    def test_cropped_thumbnail_dimensions_only(self):
        thumbs = [{"sha256": "different", "dimensions": (640, 480)}]
        status, details = mmp.verify_visual_identity("abc", (640, 480), thumbs)
        self.assertEqual(status, "VISUAL_IDENTITY_UNCERTAIN")
        self.assertEqual(details["reason"], "dimensions_only")

    def test_duplicate_thumbnails_ambiguous(self):
        thumbs = [{"sha256": "abc", "dimensions": (640, 480)},
                  {"sha256": "abc", "dimensions": (640, 480)}]
        status, details = mmp.verify_visual_identity("abc", (640, 480), thumbs)
        self.assertEqual(status, "VISUAL_IDENTITY_UNCERTAIN")
        self.assertEqual(details["reason"], "ambiguous_matches")


if __name__ == "__main__":
    unittest.main()
