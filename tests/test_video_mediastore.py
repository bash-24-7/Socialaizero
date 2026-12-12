"""Offline video MediaStore contract and identity tests."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autox import device_agent as da
from video.remote.media_store import register_video, VideoMediaStoreError


class VideoMediaStoreTests(unittest.TestCase):
    def test_operations_exist_and_image_operation_is_preserved(self):
        self.assertIn("media_insert", da.ALLOWED_OPERATIONS)
        self.assertIn("media_insert_video", da.ALLOWED_OPERATIONS)
        self.assertIn("media_query_video", da.ALLOWED_OPERATIONS)
        source = Path(da.DEFAULT_SCRIPT_SOURCE).read_text(encoding="utf-8")
        self.assertIn("MediaStore.Video.Media.EXTERNAL_CONTENT_URI", source)
        self.assertIn("MediaMetadataRetriever", source)

    def test_candidate_video_is_staged_and_verified(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "final.mp4"
            data = b"0000ftyp-real-video"
            source.write_bytes(data)
            agent = mock.Mock()
            agent.media_insert_video.side_effect = lambda path, **kwargs: {
                "ok": True, "data": {"uri": "content://media/video/1", "row": {
                    "_display_name": Path(path).name, "relative_path": "Movies/SocialAI-Zero/",
                    "mime_type": "video/mp4", "_size": len(data), "is_pending": "0",
                    "_data": f"/storage/emulated/0/Movies/SocialAI-Zero/{Path(path).name}",
                }},
            }
            result = register_video(source, "job_test", "cand_test", agent, root / "staging")
            self.assertEqual(result["status"], "VIDEO_MEDIA_INDEXED")
            self.assertEqual(result["candidate_id"], "cand_test")
            self.assertEqual(result["row"]["_size"], len(data))

    def test_invalid_mp4_is_rejected_before_agent(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bad.mp4"
            path.write_bytes(b"not-video")
            with self.assertRaises(VideoMediaStoreError):
                register_video(path, "job_test", "cand_test", mock.Mock(), Path(temp) / "staging")


if __name__ == "__main__":
    unittest.main()
