"""Offline creative-review and artifact-package tests."""
import base64
import json
import tempfile
import unittest
from pathlib import Path

from tests.remote_production_fixture import manifest
from video.remote.artifacts import build_artifact_package, upload_artifact_package
from video.remote.creative_review import CreativeReviewError, apply_scene_corrections
from video.remote.store import JobRepository, LocalObjectStore
from video.remote.protocol import create_job_envelope


class RemoteReviewArtifactTests(unittest.TestCase):
    def test_scene_correction_is_local_and_declarative(self):
        production = manifest()
        review = {"factual_consistency": True, "scene_findings": [{
            "scene_id": "scene-02", "severity": "blocking", "issue": "text",
            "correction": {"camera": "pull_out"},
        }]}
        changed = apply_scene_corrections(production, review)
        self.assertEqual(changed, ["scene-02"])
        self.assertEqual(production["video"]["scenes"][1]["camera"], "pull_out")
        self.assertNotEqual(production["video"]["scenes"][0]["camera"], "pull_out")

    def test_factual_rewrite_is_not_automatic(self):
        with self.assertRaises(CreativeReviewError):
            apply_scene_corrections(manifest(), {"factual_consistency": False, "scene_findings": []})

    def test_complete_package_and_flat_upload(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            work = root / "work"
            (work / "preview_frames").mkdir(parents=True)
            (work / "preview_frames" / "start.png").write_bytes(b"\x89PNG\r\n\x1a\nframe")
            video, thumbnail = work / "video.mp4", work / "thumb.jpg"
            video.write_bytes(b"0000ftyp-video")
            thumbnail.write_bytes(b"image")
            production = manifest()
            job = {"job_id": "job_test", "candidate_id": "cand_test", "phone_content": {
                "instagram_caption": "caption", "hashtags": ["#Technology"],
                "youtube_title": "Title", "youtube_description": "Description",
            }}
            package = build_artifact_package(
                work, root / "package", job, production, {"candidate_id": "cand_test", "assets": []},
                {"status": "PASS"}, "1\n00:00:00,000 --> 00:00:01,000\nText\n",
                {"video_path": str(video), "thumbnail_path": str(thumbnail)},
            )
            self.assertTrue((package / "final_video.mp4").is_file())
            self.assertTrue((package / "preview_frames.zip").is_file())
            repository = JobRepository(LocalObjectStore(root / "store"))
            envelope = create_job_envelope("cand_test", {}, {}, {}, {"duration_seconds": 35}, "signing", job_id="job_test")
            repository.create(envelope)
            upload_artifact_package(repository, "job_test", package)
            data, _ = repository.get_artifact("job_test", "final_video.mp4")
            self.assertEqual(data, b"0000ftyp-video")


if __name__ == "__main__":
    unittest.main()
