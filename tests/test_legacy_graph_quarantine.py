"""Regression tests for the retired direct Meta Graph publication path.

The canonical production publisher is the Meta Business Suite Android flow.
These tests prove that the historical Graph coordinator cannot publish, reserve
the live slot, or overwrite a corrupt candidate store.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

import ai.content_generator as content_generator
from publishing import dry_run_guard
from publishing import publish_manager
from publishing.facebook_publisher import FacebookPublisher
from publishing.instagram_publisher import InstagramPublisher
from publishing.meta_client import LegacyGraphPublishingDisabled, MetaClient


class LegacyGraphQuarantineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = self.root / "captured_posts.json"
        self.candidate = {
            "candidate_id": "cand_legacy",
            "author": "@alice",
            "text": "A verified candidate.",
        }
        self.store.write_text(
            json.dumps([self.candidate], indent=2), encoding="utf-8"
        )
        self.original_store = self.store.read_bytes()

        self.candidate_file_patch = mock.patch.object(
            content_generator, "CANDIDATE_FILE", self.store
        )
        self.candidate_file_patch.start()
        self.addCleanup(self.candidate_file_patch.stop)

    def test_live_manager_request_is_disabled_before_network_reservation_or_write(self):
        env = {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "0",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(
            publish_manager, "is_publishing_enabled", return_value=True
        ), mock.patch.object(
            publish_manager.live_publish_limit,
            "reserve_live_publish",
        ) as reserve, mock.patch(
            "requests.Session.request"
        ) as http:
            result = publish_manager.publish_candidate(
                self.candidate, dry_run=False
            )

        self.assertEqual(
            result.get("error_code"), "LEGACY_GRAPH_PUBLISHING_DISABLED"
        )
        self.assertEqual(result["facebook"]["status"], "DISABLED")
        self.assertEqual(result["instagram"]["status"], "DISABLED")
        reserve.assert_not_called()
        http.assert_not_called()
        self.assertEqual(self.store.read_bytes(), self.original_store)

    def test_graph_mutation_boundary_is_retired_even_when_live_is_authorized(self):
        env = {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "0",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        client = MetaClient()
        client.session.request = mock.Mock()
        with mock.patch.dict(os.environ, env, clear=False):
            with self.assertRaises(LegacyGraphPublishingDisabled):
                client.request("POST", "/page/feed", "secret-token")

        client.session.request.assert_not_called()

    def test_legacy_publisher_wrappers_are_non_operational(self):
        facebook_client = mock.Mock()
        instagram_client = mock.Mock()
        with self.assertRaises(LegacyGraphPublishingDisabled):
            FacebookPublisher(client=facebook_client).publish_text(
                "page", "caption", "token"
            )
        with self.assertRaises(LegacyGraphPublishingDisabled):
            InstagramPublisher(client=instagram_client).publish_image(
                "account", "https://example.test/image.png", "token", caption="caption"
            )
        facebook_client.post_feed.assert_not_called()
        facebook_client.post_page_photo.assert_not_called()
        instagram_client.create_instagram_media.assert_not_called()
        instagram_client.publish_instagram_media.assert_not_called()

    def test_corrupt_candidate_store_is_preserved_and_never_replaced(self):
        corrupt = b"{not-json"
        self.store.write_bytes(corrupt)
        with self.assertRaises(publish_manager.CandidateStoreError):
            publish_manager._atomic_save_candidate(self.candidate)
        self.assertEqual(self.store.read_bytes(), corrupt)

    def test_non_list_candidate_store_is_preserved_and_never_replaced(self):
        corrupt = b'{"candidate_id": "cand_legacy"}'
        self.store.write_bytes(corrupt)
        with self.assertRaises(publish_manager.CandidateStoreError):
            publish_manager._atomic_save_candidate(self.candidate)
        self.assertEqual(self.store.read_bytes(), corrupt)

    def test_dry_run_uses_the_shared_guard_and_does_not_enable_live_mode(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            self.assertFalse(dry_run_guard.is_publishing_enabled())
            self.assertTrue(dry_run_guard.is_dry_run())


if __name__ == "__main__":
    unittest.main()
