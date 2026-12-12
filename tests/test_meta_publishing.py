"""Tests for the Facebook/Instagram Meta publishing foundation.

All HTTP is mocked. No real Meta API requests or publish attempts are made.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

import ai.content_generator as content_generator
import ai.content_writer as content_writer
import candidate_store
import publishing.facebook_publisher as facebook_publisher_module
import publishing.instagram_publisher as instagram_publisher_module
import publishing.publish_manager as publish_manager
from publishing.facebook_publisher import FacebookPublisher
from publishing.instagram_publisher import InstagramPublisher
from publishing.meta_client import (
    LegacyGraphPublishingDisabled,
    MetaAPIError,
    MetaClient,
    MetaHTTPError,
    MetaNetworkError,
    MetaNetworkTimeoutError,
)


def sample_content():
    return """TREND ANGLE:
AI safety.

AUDIENCE INTEREST:
Developers.

HONEST HOOK:
A safety summary.

FACEBOOK CAPTION:
A safety update on Facebook.

5 HASHTAGS:
#ai #safety #tech #research

INSTAGRAM CAPTION:
A safety update on Instagram.

INSTAGRAM VISUAL CONCEPT:
A diagram.

YOUTUBE TITLE:
AI Safety Update

YOUTUBE DESCRIPTION:
Latest safety details.

YOUTUBE KEYWORDS:
AI, safety, tech

IMAGE PROMPT:
A clean AI safety illustration.
"""


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is not None:
            return self._payload
        return json.loads(self.text or "{}")


class LowerLevelPublishGuardTests(unittest.TestCase):
    """Direct calls to low-level HTTP publishers must fail closed in dry-run."""

    def test_meta_client_request_blocked_in_dry_run(self):
        client = MetaClient()
        with mock.patch.object(client.session, "request") as http:
            with self.assertRaises(Exception):
                client.request("POST", "/page/feed", "token")
        http.assert_not_called()

    def test_facebook_publish_text_blocked_in_dry_run(self):
        client = MetaClient()
        client.post_feed = mock.Mock()
        publisher = FacebookPublisher(client=client)
        with self.assertRaises(Exception):
            publisher.publish_text("page", "caption", "token")
        client.post_feed.assert_not_called()

    def test_instagram_publish_image_blocked_in_dry_run(self):
        client = MetaClient()
        client.create_instagram_media = mock.Mock()
        client.publish_instagram_media = mock.Mock()
        publisher = InstagramPublisher(client=client)
        with self.assertRaises(Exception):
            publisher.publish_image(
                "ig", "https://cdn.example/x.png", "token"
            )
        client.create_instagram_media.assert_not_called()
        client.publish_instagram_media.assert_not_called()


class MetaClientTests(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(
            os.environ,
            {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
        )
        env.start()
        self.addCleanup(env.stop)

    def test_graph_error_raises_structured_api_error(self):
        client = MetaClient()
        response = FakeResponse(
            payload={"error": {"code": "100", "type": "OAuthException", "message": "bad token"}}
        )

        with mock.patch.object(client.session, "request", return_value=response):
            with self.assertRaises(MetaAPIError):
                client.request("GET", "/1/feed", "token")

    def test_http_error_redacts_token(self):
        client = MetaClient()
        response = FakeResponse(status_code=401, text="secret_token_123")

        with mock.patch.object(client.session, "request", return_value=response):
            with self.assertRaises(MetaHTTPError) as caught:
                client.request("GET", "/1/feed", "secret_token_123")
        self.assertNotIn("secret_token_123", str(caught.exception))
        self.assertIn("HTTP 401", str(caught.exception))

    def test_network_timeout_raises_structured_error(self):
        client = MetaClient()
        with mock.patch.object(
            client.session, "request", side_effect=requests.Timeout("timeout")
        ):
            with self.assertRaises(MetaNetworkTimeoutError):
                client.request("GET", "/1/feed", "token")

    def test_network_error_raises_structured_error(self):
        client = MetaClient()
        with mock.patch.object(
            client.session,
            "request",
            side_effect=requests.ConnectionError("connection failed"),
        ):
            with self.assertRaises(MetaNetworkError):
                client.request("GET", "/1/feed", "token")


class FacebookPublisherTests(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(
            os.environ,
            {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
        )
        env.start()
        self.addCleanup(env.stop)

    def test_publish_text_is_retired_before_the_feed_endpoint(self):
        client = MetaClient()
        client.post_feed = mock.Mock(return_value={"id": "fb_123"})
        publisher = FacebookPublisher(client=client)

        with self.assertRaises(LegacyGraphPublishingDisabled):
            publisher.publish_text("page_1", "A caption.", "page_token")
        client.post_feed.assert_not_called()

    def test_publish_image_url_is_retired_before_the_photo_endpoint(self):
        client = MetaClient()
        client.post_page_photo = mock.Mock(return_value={"id": "fb_photo_456"})
        publisher = FacebookPublisher(client=client)

        with self.assertRaises(LegacyGraphPublishingDisabled):
            publisher.publish_image_url(
                "page_1", "https://cdn.example/image.png", "cap", "page_token"
            )
        client.post_page_photo.assert_not_called()

    def test_missing_credentials_cannot_reactivate_the_retired_path(self):
        publisher = FacebookPublisher()
        with mock.patch.dict(
            os.environ, {"FB_PAGE_ID": "", "FB_PAGE_ACCESS_TOKEN": ""}
        ):
            with self.assertRaises(LegacyGraphPublishingDisabled):
                publisher.publish_text("", "text", "")


class InstagramPublisherTests(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(
            os.environ,
            {"PUBLISHING_ENABLED": "1", "PUBLISHING_DRY_RUN": "0", "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1"},
        )
        env.start()
        self.addCleanup(env.stop)

    def test_publish_image_is_retired_before_media_creation(self):
        client = MetaClient()
        client.create_instagram_media = mock.Mock(return_value={"id": "container_1"})
        client.publish_instagram_media = mock.Mock(return_value={"id": "ig_media_2"})
        publisher = InstagramPublisher(client=client)

        with self.assertRaises(LegacyGraphPublishingDisabled):
            publisher.publish_image(
                "ig_account",
                "https://cdn.example/image.png",
                "ig_token",
                caption="A caption",
            )
        client.create_instagram_media.assert_not_called()
        client.publish_instagram_media.assert_not_called()

    def test_missing_credentials_cannot_reactivate_the_retired_path(self):
        publisher = InstagramPublisher()
        env = {
            "IG_BUSINESS_ACCOUNT_ID": "",
            "IG_ACCESS_TOKEN": "",
            "IG_PUBLIC_IMAGE_BASE_URL": "https://cdn.example/images/",
        }
        with mock.patch.dict(os.environ, env):
            with self.assertRaises(LegacyGraphPublishingDisabled):
                publisher.publish_image("", "https://cdn.example/x.png", "")

    def test_missing_public_image_url_cannot_reactivate_the_retired_path(self):
        publisher = InstagramPublisher()
        env = {
            "IG_BUSINESS_ACCOUNT_ID": "acct",
            "IG_ACCESS_TOKEN": "token",
            "IG_PUBLIC_IMAGE_BASE_URL": "",
        }
        with mock.patch.dict(os.environ, env):
            with self.assertRaises(LegacyGraphPublishingDisabled):
                publisher.publish_image("acct", "", "token")


class PublishManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.base_dir = self.root / "SocialAI-Zero"
        self.output_dir = self.base_dir / "output"
        self.content_dir = self.output_dir / "content"
        self.posts_dir = self.output_dir / "posts"
        self.images_dir = self.output_dir / "images"
        self.log_dir = self.root / "logs"
        self.candidate_file = (
            self.output_dir / "trends" / "captured_posts.json"
        )
        self.candidate_file.parent.mkdir(parents=True, exist_ok=True)
        self.posts_dir.mkdir(parents=True, exist_ok=True)
        self.content_dir.mkdir(parents=True, exist_ok=True)
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)

        patches = [
            mock.patch.object(content_writer, "BASE_DIR", self.base_dir),
            mock.patch.object(content_writer, "OUTPUT_DIR", self.posts_dir),
            mock.patch.object(
                content_writer, "CONTENT_OUTPUT_DIR", self.content_dir
            ),
            mock.patch.object(
                content_generator, "BASE_DIR", self.base_dir
            ),
            mock.patch.object(
                content_generator, "CANDIDATE_FILE", self.candidate_file
            ),
            mock.patch.object(publish_manager, "BASE_DIR", self.base_dir),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "PUBLISHING_ENABLED": "1",
"PUBLISHING_DRY_RUN": "0",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
                "FB_PAGE_ID": "fb_page_1",
                "FB_PAGE_ACCESS_TOKEN": "fb_token_1",
                "IG_BUSINESS_ACCOUNT_ID": "ig_account_1",
                "IG_ACCESS_TOKEN": "ig_token_1",
                "IG_PUBLIC_IMAGE_BASE_URL": "https://cdn.example/images/",
            },
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def make_candidate(self, candidate_id="cand_pub"):
        full_path = content_writer.save_content(
            "topic", sample_content(), candidate_id=candidate_id
        )
        manifest = content_writer.read_content_manifest(candidate_id)
        image_path = self.content_dir / candidate_id / "image.png"
        image_path.parent.mkdir(parents=True, exist_ok=True)
        image_path.write_bytes(b"image")

        candidate = {
            "author": "@alice",
            "text": "A relevant AI safety post.",
            "candidate_id": candidate_id,
            "generated_content_path": str(full_path),
            "content_paths": manifest["content_paths"],
            "generated_image_path": str(image_path),
            "facebook_publishing_status": "NOT_STARTED",
            "instagram_publishing_status": "NOT_STARTED",
            "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
            "stitch_status": "STITCH_VERIFIED",
            "capture_evidence": {
                "status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "stitch_status": "STITCH_VERIFIED",
                "review_reasons": [],
            },
        }
        self.write_candidates([candidate])
        return candidate

    def write_candidates(self, candidates):
        self.candidate_file.write_text(
            json.dumps(candidates, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def read_candidates(self):
        return json.loads(self.candidate_file.read_text(encoding="utf-8"))

    def public_url_resolver(self, candidate, path):
        return "https://cdn.example/images/image.png"

    def test_candidate_status_update_patches_without_overwriting(self):
        """Only the changed fields are written; the rest of the record stays."""
        candidate = self.make_candidate("cand_patch")
        stored = self.read_candidates()[0]
        stored["capture_evidence"] = {
            "status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
            "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
            "stitch_status": "STITCH_VERIFIED",
            "review_reasons": [],
        }
        self.write_candidates([stored])

        candidate = dict(stored)
        candidate["facebook_publishing_status"] = "PUBLISHED"
        publish_manager._atomic_save_candidate(candidate)

        saved = self.read_candidates()[0]
        self.assertEqual(saved["facebook_publishing_status"], "PUBLISHED")
        # Fields the manager never touched survive untouched.
        self.assertEqual(saved["capture_evidence"], stored["capture_evidence"])
        self.assertEqual(saved["generated_content_path"], stored["generated_content_path"])
        self.assertEqual(saved["generated_image_path"], stored["generated_image_path"])

    def test_missing_candidate_is_never_upserted(self):
        candidate = self.make_candidate("cand_present")
        unknown = dict(candidate, candidate_id="cand_absent")
        with self.assertRaises(publish_manager.CandidateStoreError):
            publish_manager._atomic_save_candidate(unknown)

        saved = self.read_candidates()
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["candidate_id"], "cand_present")

    def test_concurrent_change_aborts_the_status_update(self):
        """A compare-and-set conflict never silently overwrites the store."""
        candidate = self.make_candidate("cand_cas")
        original = self.read_candidates()[0]

        stale = dict(original)
        stale["facebook_publishing_status"] = "PUBLISHED"

        # Another writer changes the same field after this writer read the
        # record but before the patch is applied, so the compare-and-set
        # precondition no longer holds.
        concurrent = dict(original)
        concurrent["facebook_publishing_status"] = "IN_PROGRESS"
        self.write_candidates([concurrent])

        with mock.patch.object(
            candidate_store, "get_candidate", return_value=original
        ):
            with self.assertRaises(publish_manager.CandidateStoreError):
                publish_manager._atomic_save_candidate(stale)

        saved = self.read_candidates()[0]
        self.assertEqual(saved["facebook_publishing_status"], "IN_PROGRESS")

    def test_changed_claim_digest_is_refused(self):
        candidate = self.make_candidate("cand_claim")
        stored = self.read_candidates()[0]
        stored["candidate_claim_sha256"] = "a" * 64
        self.write_candidates([stored])

        candidate = dict(stored)
        candidate["candidate_claim_sha256"] = "b" * 64
        candidate["facebook_publishing_status"] = "PUBLISHED"
        with self.assertRaises(publish_manager.CandidateStoreError):
            publish_manager._atomic_save_candidate(candidate)

        saved = self.read_candidates()[0]
        self.assertEqual(saved["candidate_claim_sha256"], "a" * 64)
        self.assertNotEqual(saved.get("facebook_publishing_status"), "PUBLISHED")

    def test_dry_run_makes_no_real_http_requests(self):
        candidate = self.make_candidate("cand_dry")
        with mock.patch("requests.Session.request") as http, mock.patch.object(
            publish_manager.live_publish_limit,
            "reserve_live_publish",
        ) as reserve:
            result = publish_manager.publish_candidate(
                candidate,
                public_url_resolver=self.public_url_resolver,
                dry_run=True,
            )

        http.assert_not_called()
        reserve.assert_not_called()
        self.assertEqual(result["facebook"]["status"], "DRY_RUN")
        self.assertEqual(result["instagram"]["status"], "DRY_RUN")

    def test_truncated_candidate_refused_before_any_http_or_reservation(self):
        candidate = self.make_candidate("cand_truncated")
        candidate["validation_status"] = "NEEDS_REVIEW"
        candidate["completeness"] = "TRUNCATED"
        with mock.patch("requests.Session.request") as http, mock.patch.object(
            publish_manager.live_publish_limit,
            "reserve_live_publish",
        ) as reserve:
            result = publish_manager.publish_candidate(
                candidate,
                public_url_resolver=self.public_url_resolver,
                dry_run=True,
            )

        http.assert_not_called()
        reserve.assert_not_called()
        self.assertEqual(
            result.get("error_code"), "CANDIDATE_EXTRACTION_INCOMPLETE"
        )
        reservation = (
            Path(self.base_dir)
            / "output"
            / "publishing"
            / "live_publish_reservation.json"
        )
        self.assertFalse(reservation.exists())
        saved = self.read_candidates()
        self.assertEqual(
            saved[0]["facebook_publishing_status"], "NOT_STARTED"
        )

    def test_publishing_disabled_prevents_real_publishing(self):
        candidate = self.make_candidate("cand_disabled")
        with mock.patch.object(
            publish_manager, "is_publishing_enabled", return_value=False
        ), mock.patch("requests.Session.request") as http, mock.patch.object(
            publish_manager.live_publish_limit,
            "reserve_live_publish",
        ) as reserve:
            result = publish_manager.publish_candidate(
                candidate, public_url_resolver=self.public_url_resolver
            )

        http.assert_not_called()
        reserve.assert_not_called()
        self.assertEqual(result["facebook"]["status"], "DISABLED")
        self.assertEqual(result["instagram"]["status"], "DISABLED")

    def test_live_graph_request_is_disabled_before_network_reservation_or_write(self):
        candidate = self.make_candidate("cand_live_graph")
        original = self.candidate_file.read_bytes()
        with mock.patch.object(
            publish_manager, "is_publishing_enabled", return_value=True
        ), mock.patch("requests.Session.request") as http, mock.patch.object(
            publish_manager.live_publish_limit,
            "reserve_live_publish",
        ) as reserve:
            result = publish_manager.publish_candidate(
                candidate, public_url_resolver=self.public_url_resolver,
                dry_run=False,
            )

        http.assert_not_called()
        reserve.assert_not_called()
        self.assertEqual(
            result.get("error_code"), "LEGACY_GRAPH_PUBLISHING_DISABLED"
        )
        self.assertEqual(result["facebook"]["status"], "DISABLED")
        self.assertEqual(result["instagram"]["status"], "DISABLED")
        self.assertEqual(self.candidate_file.read_bytes(), original)

    def test_live_graph_disabled_result_never_contains_credentials(self):
        candidate = self.make_candidate("cand_live_graph_secrets")
        with mock.patch.object(
            publish_manager, "is_publishing_enabled", return_value=True
        ):
            result = publish_manager.publish_candidate(
                candidate, dry_run=False
            )
        rendered = json.dumps(result)
        self.assertNotIn("fb_token_1", rendered)
        self.assertNotIn("ig_token_1", rendered)


class PublishManagerSafetyTests(unittest.TestCase):
    """Direct publish_candidate calls must be fail-closed (2A/2B).

    Every case relocates BASE_DIR/CANDIDATE_FILE to a temp directory and
    inspects the production reservation path read-only. No device command,
    no real HTTP and no production write is performed.
    """

    PUBLISH_ENV_KEYS = (
        "PUBLISHING_ENABLED",
        "PUBLISHING_DRY_RUN",
        "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED",
        "FB_PAGE_ID",
        "FB_PAGE_ACCESS_TOKEN",
        "IG_BUSINESS_ACCOUNT_ID",
        "IG_ACCESS_TOKEN",
        "IG_PUBLIC_IMAGE_BASE_URL",
    )

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.base_dir = self.root / "SocialAI-Zero"
        self.content_dir = self.base_dir / "output" / "content"
        self.candidate_file = (
            self.base_dir / "output" / "trends" / "captured_posts.json"
        )
        self.candidate_file.parent.mkdir(parents=True, exist_ok=True)
        self.content_dir.mkdir(parents=True, exist_ok=True)

        for target, attribute, value in (
            (content_writer, "BASE_DIR", self.base_dir),
            (content_generator, "BASE_DIR", self.base_dir),
            (content_generator, "CANDIDATE_FILE", self.candidate_file),
            (publish_manager, "BASE_DIR", self.base_dir),
        ):
            patcher = mock.patch.object(target, attribute, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.env_patcher = mock.patch.dict(os.environ, {}, clear=False)
        self.env = self.env_patcher.start()
        self.addCleanup(self.env_patcher.stop)
        for key in self.PUBLISH_ENV_KEYS:
            self.env.pop(key, None)

    def make_candidate(self, candidate_id="cand_safety"):
        folder = self.content_dir / candidate_id
        folder.mkdir(parents=True, exist_ok=True)
        content_path = folder / "full_content.txt"
        content_path.write_text(sample_content(), encoding="utf-8")
        image_path = folder / "image.png"
        image_path.write_bytes(b"image")
        candidate = {
            "candidate_id": candidate_id,
            "author": "@alice",
            "text": "A relevant AI safety post.",
            "content_paths": {
                "facebook": str(content_path),
                "instagram": str(content_path),
            },
            "generated_content_path": str(content_path),
            "generated_image_path": str(image_path),
            "facebook_publishing_status": "NOT_STARTED",
            "instagram_publishing_status": "NOT_STARTED",
            "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
            "stitch_status": "STITCH_VERIFIED",
            "capture_evidence": {
                "status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "capture_status": "CAPTURE_COMPLETE_SINGLE_SCREEN",
                "stitch_status": "STITCH_VERIFIED",
                "review_reasons": [],
            },
        }
        self.candidate_file.write_text(
            json.dumps([candidate], indent=2), encoding="utf-8"
        )
        return candidate

    @staticmethod
    def _production_reservation_snapshot():
        """Read-only snapshot of production reservation state.

        A real, already-reconciled publication may legitimately leave a
        reservation on disk. Tests must not create OR modify it, so the
        invariant is "unchanged", not "absent".
        """
        path = (
            Path.home()
            / "SocialAI-Zero"
            / "output"
            / "publishing"
            / "live_publish_reservation.json"
        )
        return path.read_bytes() if path.is_file() else None

    def _assert_no_publish_side_effects(self, env, dry_run, candidate_id):
        production_before = self._production_reservation_snapshot()
        for key in self.PUBLISH_ENV_KEYS:
            self.env.pop(key, None)
        self.env.update(env)
        candidate = self.make_candidate(candidate_id)
        with mock.patch.object(
            requests.Session, "request"
        ) as http, mock.patch.object(
            publish_manager.live_publish_limit, "reserve_live_publish"
        ) as reserve:
            result = publish_manager.publish_candidate(
                candidate, dry_run=dry_run
            )

        http.assert_not_called()
        reserve.assert_not_called()
        self.assertNotIn("COMPLETED", result["facebook"].values())
        self.assertNotIn("COMPLETED", result["instagram"].values())
        temp_reservation = (
            self.base_dir
            / "output"
            / "publishing"
            / "live_publish_reservation.json"
        )
        self.assertFalse(temp_reservation.exists())
        self.assertEqual(
            self._production_reservation_snapshot(),
            production_before,
            "Tests must not create or modify the production live reservation.",
        )

    HOSTILE_ENVIRONMENTS = {
        "enabled_and_dry_run": {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "1",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        },
        "enabled_and_malformed_dry_run": {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "not-a-boolean",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        },
        "malformed_enabled_and_live_dry_run": {
            "PUBLISHING_ENABLED": "maybe",
"PUBLISHING_DRY_RUN": "0",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        },
        "enabled_without_dry_run_flag": {
            "PUBLISHING_ENABLED": "1",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        },
        "dry_run_off_without_enablement": {
            "PUBLISHING_DRY_RUN": "0",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        },
        "empty_values": {
            "PUBLISHING_ENABLED": "",
            "PUBLISHING_DRY_RUN": "",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        },
        "no_configuration": {},
    }

    LIVE_ENVIRONMENT = {
        "PUBLISHING_ENABLED": "1",
"PUBLISHING_DRY_RUN": "0",
        "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
    }

    def test_explicit_dry_run_true_blocks_every_hostile_environment(self):
        for label, env in self.HOSTILE_ENVIRONMENTS.items():
            with self.subTest(environment=label):
                self._assert_no_publish_side_effects(
                    env, True, "cand_explicit_" + label
                )
        # An explicitly live environment must not defeat a caller-supplied
        # dry_run=True; that argument is itself a hard stop.
        self._assert_no_publish_side_effects(
            self.LIVE_ENVIRONMENT, True, "cand_explicit_live_env"
        )

    def test_dry_run_none_blocks_every_hostile_environment(self):
        for label, env in self.HOSTILE_ENVIRONMENTS.items():
            with self.subTest(environment=label):
                self._assert_no_publish_side_effects(
                    env, None, "cand_implicit_" + label
                )

    def test_is_publishing_enabled_delegates_to_fail_closed_guard(self):
        self.env.update(
            {
                "PUBLISHING_ENABLED": "1",
                "PUBLISHING_DRY_RUN": "not-a-boolean",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            }
        )
        self.assertFalse(publish_manager.is_publishing_enabled())
        self.assertTrue(publish_manager.is_dry_run())

    def test_enabled_cannot_override_explicit_dry_run_flag(self):
        self.env.update(
            {
                "PUBLISHING_ENABLED": "1",
                "PUBLISHING_DRY_RUN": "1",
                "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
            }
        )
        self.assertFalse(publish_manager.is_publishing_enabled())
        self.assertTrue(publish_manager.is_dry_run())

    def test_guard_is_single_source_of_truth_for_state(self):
        from publishing import dry_run_guard as guard

        hostile = {
            "PUBLISHING_ENABLED": "1",
            "PUBLISHING_DRY_RUN": "1",
            "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
        }
        self.assertEqual(
            publish_manager.is_publishing_enabled(),
            guard.is_publishing_enabled(hostile),
        )
        self.assertEqual(publish_manager.is_dry_run(), guard.is_dry_run(hostile))


if __name__ == "__main__":
    unittest.main()
