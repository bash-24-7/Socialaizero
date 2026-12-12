"""Tests for candidate-influenced artifact path and write safety."""

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import artifact_safety
from ai import content_writer


class ArtifactSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.artifact_root = self.root / "artifacts"
        self.artifact_root.mkdir()

    def test_read_rejects_outside_and_symlink_targets(self):
        outside = self.root / "outside.txt"
        outside.write_text("outside", encoding="utf-8")

        with self.assertRaises(artifact_safety.ArtifactPathError):
            artifact_safety.read_bytes_within(outside, self.artifact_root)

        link = self.artifact_root / "link.txt"
        link.symlink_to(outside)
        with self.assertRaises(artifact_safety.ArtifactPathError):
            artifact_safety.read_bytes_within(link, self.artifact_root)

    def test_atomic_write_does_not_follow_predictable_temp_symlink(self):
        outside = self.root / "outside.txt"
        outside.write_text("unchanged", encoding="utf-8")
        predictable = self.artifact_root / "value.txt.tmp"
        predictable.symlink_to(outside)

        target = artifact_safety.atomic_write_text(
            self.artifact_root / "value.txt",
            "new",
            self.artifact_root,
        )

        self.assertEqual(target.read_text(encoding="utf-8"), "new")
        self.assertEqual(outside.read_text(encoding="utf-8"), "unchanged")


class ContentWriterArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.content_root = self.root / "content"
        self.posts_root = self.root / "posts"
        self.content_root.mkdir()
        self.posts_root.mkdir()
        self.patch = mock.patch.multiple(
            content_writer,
            CONTENT_OUTPUT_DIR=self.content_root,
            OUTPUT_DIR=self.posts_root,
        )
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_save_content_rejects_symlinked_candidate_directory(self):
        outside = self.root / "outside"
        outside.mkdir()
        (self.content_root / "cand_attack").symlink_to(outside, target_is_directory=True)

        with self.assertRaises(artifact_safety.ArtifactPathError):
            content_writer.save_content(
                "topic",
                "FACEBOOK CAPTION:\nA valid caption.\n",
                candidate_id="cand_attack",
            )

        self.assertEqual(list(outside.iterdir()), [])

    def test_save_content_uses_owner_only_unique_temporary_files(self):
        outside = self.root / "outside.txt"
        outside.write_text("unchanged", encoding="utf-8")
        candidate_dir = self.content_root / "cand_safe"
        candidate_dir.mkdir()
        (candidate_dir / "full_content.txt.tmp").symlink_to(outside)

        path = content_writer.save_content(
            "topic",
            "FACEBOOK CAPTION:\nA valid caption.\n",
            candidate_id="cand_safe",
        )

        self.assertTrue(path.is_file())
        self.assertEqual(outside.read_text(encoding="utf-8"), "unchanged")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        manifest = candidate_dir / "manifest.json"
        self.assertEqual(stat.S_IMODE(manifest.stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
