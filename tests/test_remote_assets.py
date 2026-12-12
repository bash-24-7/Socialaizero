"""Offline rights-ledger and asset collector tests."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.remote_production_fixture import manifest
from video.remote.asset_collector import AssetCollector
from video.remote.asset_ledger import AssetRightsError, AssetRightsLedger


class RemoteAssetTests(unittest.TestCase):
    def test_ledger_records_required_rights_and_checksum(self):
        ledger = AssetRightsLedger("cand_test")
        entry = ledger.register(
            "asset-device", "https://www.pexels.com/video/123/", "Creator",
            "Pexels-License", "Provider terms", "/tmp/device.mp4",
            "Editorial social video", b"video", "video/mp4", verified=True,
        )
        self.assertEqual(entry["candidate_id"], "cand_test")
        self.assertEqual(len(entry["sha256"]), 64)
        self.assertEqual(ledger.require_verified(), [entry])
        self.assertTrue(AssetRightsLedger.validate(ledger.to_dict(), "cand_test"))

    def test_unknown_license_and_youtube_download_fail(self):
        ledger = AssetRightsLedger("cand_test")
        with self.assertRaises(AssetRightsError):
            ledger.register("asset", "https://example.com/a", "Unknown", "Unknown", "", "/tmp/a", "social", b"x", "video/mp4", verified=True)
        with self.assertRaisesRegex(AssetRightsError, "youtube"):
            ledger.register("asset", "https://www.youtube.com/watch?v=1", "Creator", "CC0-1.0", "", "/tmp/a", "social", b"x", "video/mp4")

    def test_unsupported_manufacturer_asset_becomes_original_disclosed_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            collector = AssetCollector(temp, "cand_test", environ={})
            production = manifest()
            result = collector.collect(production)
            self.assertEqual(len(result["unresolved"]), 1)
            collector.apply_original_fallbacks(production)
            self.assertEqual(production["video"]["scenes"][0]["visual_type"], "diagram")
            self.assertIn("not actual footage", production["video"]["scenes"][0]["generated_imagery_disclosure"])
            self.assertEqual(collector.ledger.entries[0]["license"], "Original-Generated")
            self.assertTrue(Path(collector.ledger.entries[0]["local_path"]).is_file())

    def test_pexels_key_is_not_forwarded_to_asset_download(self):
        with tempfile.TemporaryDirectory() as temp:
            search = mock.Mock(status_code=200)
            search.json.return_value = {"videos": [{
                "duration": 8, "url": "https://www.pexels.com/video/1/", "user": {"name": "Creator"},
                "video_files": [{"file_type": "video/mp4", "height": 1080, "link": "https://videos.pexels.com/video.mp4"}],
            }]}
            session = mock.Mock()
            session.get.return_value = search
            downloaded = mock.Mock(content=b"0000ftypvideo-more-data")
            fetcher = mock.Mock(return_value=downloaded)
            collector = AssetCollector(temp, "cand_test", environ={"PEXELS_API_KEY": "provider-secret"}, session=session, fetcher=fetcher)
            production = manifest()
            production["assets"][0]["kind"] = "stock_footage"
            result = collector.collect(production)
            self.assertFalse(result["unresolved"])
            self.assertNotIn("headers", fetcher.call_args.kwargs)
            self.assertEqual(session.get.call_args.args[0], "https://api.pexels.com/videos/search")


if __name__ == "__main__":
    unittest.main()
