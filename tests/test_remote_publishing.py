"""Offline dry-run publishing package and video-mode safety tests."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from video.remote.publishing import prepare_publishing, ready_package_for_candidate


class RemotePublishingTests(unittest.TestCase):
    def test_candidate_bound_dry_run_packages(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            package = root / "job_test"
            package.mkdir()
            files = {
                "final_video.mp4": b"video", "thumbnail.jpg": b"image", "caption.txt": b"Caption",
                "hashtags.txt": b"#Technology\n", "subtitles.srt": b"subtitles",
                "production_manifest.json": b"{}", "asset_ledger.json": b"{}",
            }
            for name, data in files.items():
                (package / name).write_bytes(data)
            (package / "youtube_metadata.json").write_text(json.dumps({
                "title": "Title", "description": "Description", "visibility": "private",
            }), encoding="utf-8")
            names = list(files) + ["youtube_metadata.json"]
            checksums = {name: hashlib.sha256((package / name).read_bytes()).hexdigest() for name in names}
            (package / "artifact_checksums.json").write_text(json.dumps({"files": checksums}), encoding="utf-8")
            (package / "review_status.json").write_text(json.dumps({
                "job_id": "job_test", "candidate_id": "cand_test", "status": "READY_FOR_REVIEW",
            }), encoding="utf-8")
            self.assertEqual(ready_package_for_candidate(root, "cand_test"), package)
            self.assertIsNone(ready_package_for_candidate(root, "cand_other"))
            result = prepare_publishing(package)
            self.assertEqual(result["status"], "DRY_RUN_READY")
            self.assertFalse(result["live_publishing"])
            self.assertEqual(result["youtube_studio"]["visibility"], "private")
            self.assertEqual(result["meta_business_suite"]["facebook_page"], "Randomly Wired")


if __name__ == "__main__":
    unittest.main()
