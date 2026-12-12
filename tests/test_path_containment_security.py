"""Adversarial path-containment tests for attachment and caption paths (G3).

Lexical-only containment (``Path.is_relative_to`` on unresolved paths)
accepts ``..`` traversal and symlink escapes. These tests require
canonical resolved-path containment: a candidate's image and caption must
resolve to regular files inside the candidate's own content directory.

No Android actions, no publishing. Hermetic temp directories only.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import publishing.meta_business_suite_attachment as attachment
import publishing.meta_business_suite_caption as caption_mod
import publishing.path_safety as path_safety


def _make_image(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (2, 2), "white").save(path)
    return path


# A caption that satisfies the mandatory final-caption quality gate:
# a specific hook, readable paragraphs, one interaction prompt and exactly
# five relevant hashtags.
COMPLIANT_CAPTION = (
    "Researchers tested a machine learning model on hard mazes during an AI "
    "benchmark study.\n\n"
    "The software engineering team described the experiment setup and the "
    "limits of the published result.\n\n"
    "The authors stated the limits clearly and did not claim a broader "
    "result.\n\n"
    "What would you test next?"
)

FIVE_HASHTAGS = (
    "#MachineLearning #ArtificialIntelligence #SoftwareEngineering "
    "#TechResearch #AIExperiment"
)


def _make_content(
    path,
    text=(
        "FACEBOOK CAPTION:\n" + COMPLIANT_CAPTION + "\n\n"
        "5 HASHTAGS:\n" + FIVE_HASHTAGS + "\n"
    ),
):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _approved_candidate(candidate_id, content_path):
    return {
        "candidate_id": candidate_id,
        "text": "Test candidate about AI safety.",
        "content_generation_status": "COMPLETED",
        "ai_review_status": "APPROVED_FOR_RESEARCH",
        "content_approval": {
            "approved": True,
            "status": "APPROVED",
            "mode": "AI_REVIEW_ONLY",
            "reasons": [],
            "notes": [],
        },
        "generated_content_path": str(content_path),
    }


class ContainmentTestCase(unittest.TestCase):
    def patch_dirs(self, temp_dir):
        root = Path(temp_dir)
        for module in (attachment, caption_mod):
            for name, value in (
                ("BASE_DIR", root),
                ("CONTENT_OUTPUT_DIR", root / "output" / "content"),
            ):
                patcher = mock.patch.object(module, name, value)
                patcher.start()
                self.addCleanup(patcher.stop)
        # These tests isolate path containment, not the (separately owned and
        # stricter) evidence-approval gate. Approve at the module boundary so
        # a change to evidence semantics cannot mask a containment regression.
        approver = mock.patch.object(
            caption_mod,
            "check_content_approval",
            return_value={
                "approved": True,
                "status": "APPROVED",
                "mode": "TEST",
                "reasons": [],
                "notes": [],
            },
        )
        approver.start()
        self.addCleanup(approver.stop)
        return root

    def candidate_dir(self, root, candidate_id):
        path = root / "output" / "content" / candidate_id
        path.mkdir(parents=True, exist_ok=True)
        return path


@unittest.skipUnless(
    hasattr(os, "symlink"), "platform does not support symlinks"
)
class AttachmentContainmentTests(ContainmentTestCase):
    def test_parent_traversal_escape_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            outside = _make_image(root / "output" / "content" / "outside.png")
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(
                    candidate_dir / ".." / "outside.png"
                ),
            }
            self.assertTrue(outside.is_file())
            with self.assertRaises(ValueError) as caught:
                attachment.validate_candidate_image(candidate)
            self.assertEqual(
                caught.exception.args[0], "IMAGE_NOT_IN_CANDIDATE_DIR"
            )

    def test_symlink_escape_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            outside = _make_image(root / "outside.png")
            link = candidate_dir / "escape.png"
            link.symlink_to(outside)
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(link),
            }
            with self.assertRaises(ValueError) as caught:
                attachment.validate_candidate_image(candidate)
            self.assertEqual(
                caught.exception.args[0], "IMAGE_NOT_IN_CANDIDATE_DIR"
            )

    def test_symlinked_directory_escape_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            outside_dir = root / "elsewhere"
            _make_image(outside_dir / "img.png")
            (candidate_dir / "sub").symlink_to(
                outside_dir, target_is_directory=True
            )
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(candidate_dir / "sub" / "img.png"),
            }
            with self.assertRaises(ValueError) as caught:
                attachment.validate_candidate_image(candidate)
            self.assertEqual(
                caught.exception.args[0], "IMAGE_NOT_IN_CANDIDATE_DIR"
            )

    def test_absolute_path_outside_candidate_dir_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            self.candidate_dir(root, "cand_x")
            outside = _make_image(root / "outside.png")
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(outside),
            }
            with self.assertRaises(ValueError) as caught:
                attachment.validate_candidate_image(candidate)
            self.assertEqual(
                caught.exception.args[0], "IMAGE_NOT_IN_CANDIDATE_DIR"
            )

    def test_directory_instead_of_file_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(candidate_dir),
            }
            with self.assertRaises(ValueError) as caught:
                attachment.validate_candidate_image(candidate)
            self.assertEqual(caught.exception.args[0], "IMAGE_NOT_FOUND")

    def test_missing_file_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(candidate_dir / "missing.png"),
            }
            with self.assertRaises(ValueError) as caught:
                attachment.validate_candidate_image(candidate)
            self.assertEqual(caught.exception.args[0], "IMAGE_NOT_FOUND")

    def test_fifo_instead_of_regular_file_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            fifo = candidate_dir / "pipe.png"
            os.mkfifo(fifo)
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(fifo),
            }
            with self.assertRaises(ValueError) as caught:
                attachment.validate_candidate_image(candidate)
            self.assertEqual(caught.exception.args[0], "IMAGE_NOT_FOUND")

    def test_internal_symlink_still_valid(self):
        # A symlink whose target stays inside the candidate directory is
        # a valid layout and must not be broken by the fix.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            real = _make_image(candidate_dir / "real.png")
            link = candidate_dir / "image.png"
            link.symlink_to(real)
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(link),
            }
            path = attachment.validate_candidate_image(candidate)
            self.assertTrue(path.is_file())

    def test_valid_layout_unchanged(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            image = _make_image(candidate_dir / "image.png")
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(image),
            }
            path = attachment.validate_candidate_image(candidate)
            self.assertEqual(path, image)

    def test_symlinked_candidate_dir_itself_rejected(self):
        # The containment root must be pinned: a symlinked candidate
        # directory cannot relocate the allowed base.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            outside_dir = root / "elsewhere"
            _make_image(outside_dir / "image.png")
            content_root = root / "output" / "content"
            content_root.mkdir(parents=True, exist_ok=True)
            (content_root / "cand_x").symlink_to(
                outside_dir, target_is_directory=True
            )
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(
                    content_root / "cand_x" / "image.png"
                ),
            }
            with self.assertRaises(ValueError) as caught:
                attachment.validate_candidate_image(candidate)
            self.assertEqual(
                caught.exception.args[0], "IMAGE_NOT_IN_CANDIDATE_DIR"
            )

    def test_missing_candidate_id_never_skips_containment(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            outside = _make_image(root / "outside.png")
            candidate = {"generated_image_path": str(outside)}
            with self.assertRaises(ValueError) as caught:
                attachment.validate_candidate_image(candidate)
            self.assertEqual(caught.exception.args[0], "INVALID_CANDIDATE")

    def test_returned_path_is_canonical(self):
        # The validated path returned to callers must be the resolved
        # canonical path, closing the check-then-use (TOCTOU) gap.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            real = _make_image(candidate_dir / "real.png")
            link = candidate_dir / "image.png"
            link.symlink_to(real)
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(link),
            }
            path = attachment.validate_candidate_image(candidate)
            self.assertEqual(path, real.resolve())


@unittest.skipUnless(
    hasattr(os, "symlink"), "platform does not support symlinks"
)
class CaptionContainmentTests(ContainmentTestCase):
    def test_parent_traversal_escape_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            _make_content(root / "output" / "content" / "outside.txt")
            candidate = _approved_candidate(
                "cand_x", candidate_dir / ".." / "outside.txt"
            )
            result = caption_mod.select_caption(candidate)
            self.assertFalse(result["success"])
            self.assertEqual(result["error_code"], "CAPTION_DIR_MISMATCH")

    def test_symlink_escape_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            outside = _make_content(root / "outside.txt")
            link = candidate_dir / "full_content.txt"
            link.symlink_to(outside)
            candidate = _approved_candidate("cand_x", link)
            result = caption_mod.select_caption(candidate)
            self.assertFalse(result["success"])
            self.assertEqual(result["error_code"], "CAPTION_DIR_MISMATCH")

    def test_symlinked_directory_escape_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            outside_dir = root / "elsewhere"
            _make_content(outside_dir / "full_content.txt")
            (candidate_dir / "sub").symlink_to(
                outside_dir, target_is_directory=True
            )
            candidate = _approved_candidate(
                "cand_x", candidate_dir / "sub" / "full_content.txt"
            )
            result = caption_mod.select_caption(candidate)
            self.assertFalse(result["success"])
            self.assertEqual(result["error_code"], "CAPTION_DIR_MISMATCH")

    def test_absolute_path_outside_candidate_dir_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            self.candidate_dir(root, "cand_x")
            outside = _make_content(root / "outside.txt")
            candidate = _approved_candidate("cand_x", outside)
            result = caption_mod.select_caption(candidate)
            self.assertFalse(result["success"])
            self.assertEqual(result["error_code"], "CAPTION_DIR_MISMATCH")

    def test_directory_instead_of_file_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            candidate = _approved_candidate("cand_x", candidate_dir)
            result = caption_mod.select_caption(candidate)
            self.assertFalse(result["success"])
            self.assertEqual(result["error_code"], "CAPTION_FILE_MISSING")

    def test_missing_file_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            candidate = _approved_candidate(
                "cand_x", candidate_dir / "missing.txt"
            )
            result = caption_mod.select_caption(candidate)
            self.assertFalse(result["success"])
            self.assertEqual(result["error_code"], "CAPTION_FILE_MISSING")

    def test_internal_symlink_still_valid(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            real = _make_content(candidate_dir / "real.txt")
            link = candidate_dir / "full_content.txt"
            link.symlink_to(real)
            candidate = _approved_candidate("cand_x", link)
            result = caption_mod.select_caption(candidate)
            self.assertTrue(result["success"])
            self.assertEqual(result["error_code"], "CAPTION_SELECTED")

    def test_valid_layout_unchanged(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            content = _make_content(candidate_dir / "full_content.txt")
            candidate = _approved_candidate("cand_x", content)
            result = caption_mod.select_caption(candidate)
            self.assertTrue(result["success"])
            self.assertEqual(result["error_code"], "CAPTION_SELECTED")

    def test_symlinked_candidate_dir_itself_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            outside_dir = root / "elsewhere"
            _make_content(outside_dir / "full_content.txt")
            content_root = root / "output" / "content"
            content_root.mkdir(parents=True, exist_ok=True)
            (content_root / "cand_x").symlink_to(
                outside_dir, target_is_directory=True
            )
            candidate = _approved_candidate(
                "cand_x", content_root / "cand_x" / "full_content.txt"
            )
            result = caption_mod.select_caption(candidate)
            self.assertFalse(result["success"])
            self.assertEqual(result["error_code"], "CAPTION_DIR_MISMATCH")


class ImagePathContractTests(ContainmentTestCase):
    """One exported helper pins every image-path use to its candidate.

    ``find_generated_image_in_picker`` and ``verify_attachment`` must derive
    OCR needles only from a canonical path inside the candidate's own
    directory. An orphan under ``output/images`` can never be associated
    with a candidate, whether callers pass ``str`` or ``Path``.
    """

    def _words(self, text):
        return [{
            "text": text, "left": 10, "top": 20,
            "width": 120, "height": 30, "confidence": 95.0,
        }]

    def test_helper_accepts_str_and_path_and_returns_canonical(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            image = _make_image(candidate_dir / "image.png")
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(image),
            }
            from_str = attachment.normalize_candidate_image_path(
                candidate, str(image)
            )
            from_path = attachment.normalize_candidate_image_path(
                candidate, image
            )
            self.assertEqual(from_str, image)
            self.assertEqual(from_path, image)

    def test_orphan_image_cannot_be_associated_with_any_candidate(self):
        # Regression: output/images/socialai_1794335553.jpeg is an orphan.
        # It must never be matched to a candidate whose own image lives in
        # output/content/<candidate_id>/.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            own_image = _make_image(candidate_dir / "image.png")
            orphan = _make_image(
                root / "output" / "images" / "socialai_1794335553.jpeg"
            )
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(own_image),
            }
            orphan_str = str(orphan)
            self.assertTrue(orphan.is_file())

            with self.assertRaises(ValueError) as caught:
                attachment.normalize_candidate_image_path(
                    candidate, orphan_str
                )
            self.assertEqual(
                caught.exception.args[0], "IMAGE_NOT_IN_CANDIDATE_DIR"
            )

            words = self._words("socialai_1794335553")
            self.assertIsNone(
                attachment.find_generated_image_in_picker(
                    words, candidate, orphan_str
                )
            )
            self.assertIsNone(
                attachment.verify_attachment(words, candidate, orphan_str)
            )
            # Path flavour must be rejected identically (defence in depth).
            self.assertIsNone(
                attachment.find_generated_image_in_picker(
                    words, candidate, orphan
                )
            )

    def test_picker_and_verify_accept_str_of_valid_image(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            image = _make_image(candidate_dir / "image.png")
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(image),
            }
            words = self._words("image_abc123")
            self.assertIsNotNone(
                attachment.find_generated_image_in_picker(
                    words, candidate, str(image)
                )
            )
            verified = attachment.verify_attachment(
                self._words("1 image"), candidate, str(image)
            )
            self.assertIsNotNone(verified)

    def test_helpers_reject_cross_candidate_str_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            mine = self.candidate_dir(root, "cand_mine")
            other = self.candidate_dir(root, "cand_other")
            own_image = _make_image(mine / "image.png")
            other_image = _make_image(other / "secret.png")
            candidate = {
                "candidate_id": "cand_mine",
                "generated_image_path": str(own_image),
            }
            with self.assertRaises(ValueError) as caught:
                attachment.normalize_candidate_image_path(
                    candidate, str(other_image)
                )
            self.assertEqual(
                caught.exception.args[0], "IMAGE_NOT_IN_CANDIDATE_DIR"
            )
            self.assertIsNone(
                attachment.find_generated_image_in_picker(
                    self._words("secret"), candidate, str(other_image)
                )
            )

    def test_helper_rejects_traversal_empty_corrupt_and_non_regular(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            own_image = _make_image(candidate_dir / "image.png")
            candidate = {
                "candidate_id": "cand_x",
                "generated_image_path": str(own_image),
            }
            outside = _make_image(root / "output" / "content" / "outside.png")
            cases = [
                (str(candidate_dir / ".." / "outside.png"),
                 "IMAGE_NOT_IN_CANDIDATE_DIR"),
                (str(candidate_dir / "empty.png"), "IMAGE_EMPTY"),
                (str(candidate_dir / "corrupt.png"), "IMAGE_NOT_OPENABLE"),
                (str(candidate_dir / "nosuch.png"), "IMAGE_NOT_FOUND"),
            ]
            (candidate_dir / "empty.png").write_bytes(b"")
            (candidate_dir / "corrupt.png").write_bytes(b"not-an-image")
            for value, expected in cases:
                with self.subTest(value=value):
                    with self.assertRaises(ValueError) as caught:
                        attachment.normalize_candidate_image_path(
                            candidate, value
                        )
                    self.assertEqual(caught.exception.args[0], expected)

    def test_helper_rejects_non_dict_candidate_and_missing_id(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self.patch_dirs(temp_dir)
            candidate_dir = self.candidate_dir(root, "cand_x")
            image = _make_image(candidate_dir / "image.png")
            for candidate in ("not-a-dict", {"generated_image_path": str(image)}):
                with self.subTest(candidate=candidate):
                    with self.assertRaises(ValueError) as caught:
                        attachment.normalize_candidate_image_path(
                            candidate, str(image)
                        )
                    self.assertEqual(caught.exception.args[0], "INVALID_CANDIDATE")


class PathSafetyContractTests(unittest.TestCase):
    def test_resolve_failure_becomes_value_error(self):
        """Symlink loops/permission errors must keep the documented
        fail-closed error contract instead of escaping as OSError."""
        with mock.patch.object(
            Path, "resolve", side_effect=RuntimeError("symlink loop")
        ):
            with self.assertRaises(ValueError):
                path_safety.resolve_within("image.png", "/tmp/base")

    def test_os_error_becomes_value_error(self):
        with mock.patch.object(
            Path, "resolve", side_effect=OSError("permission denied")
        ):
            with self.assertRaises(ValueError):
                path_safety.resolve_within("image.png", "/tmp/base")


if __name__ == "__main__":
    unittest.main()