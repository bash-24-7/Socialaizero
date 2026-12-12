"""Hermetic flow tests for the AutoX attachment orchestrator.

All device stages, image matching and identity checks are scripted or mocked.
These tests do not prove live-device behavior and never publish.
"""

import hashlib
import time
import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from publishing import autox_attachment_flow as flow
import autox_attachment_runner


class ScriptedBridge:
    def __init__(self, stages, approval_error=None):
        self.stages = list(stages)
        self.controls = []
        self.request = None
        self.index = 0
        self.approval_timeout = None
        self.approval_error = approval_error
        self.cleanup_calls = []

    def start(self, request):
        self.request = request
        return Path("/tmp/socialai_autox_request.json")

    def approve_media_projection(self, timeout=3, poll_interval=0.25):
        self.approval_timeout = timeout
        if self.approval_error:
            raise self.approval_error
        return False

    def wait_for_step(self, request_id, after_step, timeout=30, poll_interval=0.1):
        while self.index < len(self.stages):
            stage = self.stages[self.index]
            self.index += 1
            if stage["step"] > after_step:
                return stage
        raise AssertionError("scripted bridge exhausted")

    def write_control(self, request_id, action, **kwargs):
        self.controls.append({"request_id": request_id, "action": action, **kwargs})

    def cleanup_staged_script(self, request_id):
        self.cleanup_calls.append(request_id)
        return True


def _stage(step, name, **data):
    result = {"step": step, "stage": name, "captured_at": time.time()}
    result.update(data)
    return result


def _happy_stages():
    return [
        _stage(1, "AUTOX_READY"),
        _stage(2, "MBS_READY", activity="com.facebook.pages.app/.MainActivity", screenshot="/sdcard/Download/mbs.png"),
        _stage(3, "COMPOSER_READY", activity="com.facebook.pages.app/com.facebook.pages.app.composer.activity.edit.base.BizComposerEditActivity", screenshot="/sdcard/Download/composer.png"),
        _stage(4, "PICKER_READY", activity="com.facebook.pages.app/com.facebook.pages.app.composer.activity.mediapicker.BizMediaPickerActivity", screenshot="/sdcard/Download/picker.png"),
        _stage(5, "ALBUM_DROPDOWN_READY", album_candidates=[{"text": "Gallery", "bounds": [0, 0, 300, 80]}, {"text": "SocialAI-Zero", "bounds": [0, 120, 400, 200]}], screenshot="/sdcard/Download/albums.png"),
        _stage(6, "ALBUM_SELECTED", album="SocialAI-Zero", screenshot="/sdcard/Download/album.png"),
        _stage(7, "GRID_OBSERVATION", thumbnails=[{"id": "thumb-0", "bounds": [100, 200, 340, 440]}], screenshot="/sdcard/Download/grid.png"),
        _stage(8, "IMAGE_SELECTED", selection={"tapped": True, "selected": False}, screenshot="/sdcard/Download/selected.png"),
        _stage(9, "CONFIRMED", selection={"tapped": True, "selected": False, "confirmed": True, "returned_to_composer": True}, screenshot="/sdcard/Download/confirmed.png"),
        _stage(10, "COMPOSER_PREVIEW", preview={"id": "preview-0", "bounds": [300, 600, 780, 1000]}, screenshot="/sdcard/Download/preview.png"),
        _stage(11, "FINAL", album="SocialAI-Zero", activity="com.facebook.pages.app/com.facebook.pages.app.composer.activity.edit.base.BizComposerEditActivity", screenshot="/sdcard/Download/preview.png", screenshots={"picker": "/sdcard/Download/grid.png", "composer": "/sdcard/Download/preview.png"}, screenshot_hashes={"picker": "a" * 64, "composer": "b" * 64}, match={"status": "UNIQUE_MATCH", "bounds": [100, 200, 340, 440], "score": 0.98, "runner_up_score": 0.42, "thumbnail_id": "thumb-0"}, selection={"tapped": True, "confirmed": True, "returned_to_composer": True}, preview={"verified": True, "score": 0.97, "bounds": [300, 600, 780, 1000]}),
    ]


def _materialize_screenshots(stages, root):
    """Replace device-only screenshot names with real local evidence files."""
    evidence = Path(root) / "flow_screenshots"
    evidence.mkdir(parents=True, exist_ok=True)
    mapping = {}
    for stage in stages:
        original = stage.get("screenshot")
        if not isinstance(original, str) or not original:
            continue
        if original not in mapping:
            target = evidence / Path(original).name
            target.write_bytes(f"evidence:{Path(original).name}".encode())
            mapping[original] = str(target)
        stage["screenshot"] = mapping[original]
        stage["screenshot_sha256"] = hashlib.sha256(
            Path(mapping[original]).read_bytes()
        ).hexdigest()
    for stage in stages:
        if stage.get("stage") != "FINAL":
            continue
        screenshots = stage.get("screenshots") or {}
        stage["screenshots"] = {
            key: mapping.get(value, value) for key, value in screenshots.items()
        }
        stage["screenshot_hashes"] = {
            key: hashlib.sha256(Path(value).read_bytes()).hexdigest()
            for key, value in stage["screenshots"].items()
            if Path(value).is_file()
        }
    return stages


def _prepared(expected_sha256=None, dimensions=(16, 16)):
    expected_sha256 = expected_sha256 or "c" * 64
    filename = "socialai_cand_test.png"
    return {
        "ok": True,
        "image_prepared": True,
        "mediastore_verified": True,
        "sha256": expected_sha256,
        "width": int(dimensions[0]),
        "height": int(dimensions[1]),
        "filename": filename,
        "canonical_export_path": f"/storage/emulated/0/Pictures/SocialAI-Zero/{filename}",
        "shared_path": f"/storage/emulated/0/Pictures/SocialAI-Zero/{filename}",
    }


def _identity_ok(*args, **kwargs):
    return {"verified": True, "fingerprint": "fp-1"}


def _attachment_identity(private_path, export_path):
    digest = hashlib.sha256(Path(private_path).read_bytes()).hexdigest()
    return {
        "filename": Path(export_path).name,
        "sha256": digest,
        "dimensions": [16, 16],
        "export_path": str(export_path),
    }


def _authorized_action_guard(action=None):
    """Return an explicit test-only live attachment authorization.

    Production keeps the fail-closed default guard.  Hermetic tests must
    opt in explicitly instead of relying on ambient process configuration.
    """
    return {
        "publishing_enabled": True,
        "dry_run": False,
        "live_authorized": True,
        "action": action,
    }


MATCH_OK = {"status": "UNIQUE_MATCH", "best": {"id": "thumb-0", "bounds": [100, 200, 340, 440], "score": 0.98}, "runner_up": {"score": 0.42}}
PREVIEW_OK = {"status": "PREVIEW_VERIFIED", "preview": {"id": "preview-0", "bounds": [300, 600, 780, 1000], "score": 0.97}}


class AlbumDropdownBoundsTests(unittest.TestCase):
    def test_single_gallery_word_yields_dropdown_arrow_bounds(self):
        words = [{"text": "Gallery", "left": 33, "top": 1245, "width": 138, "height": 43}]
        with mock.patch.object(flow.mbs_attachment, "get_ocr_words", return_value=words):
            self.assertEqual(
                flow._album_dropdown_bounds("/sdcard/Download/picker.png"),
                [186, 1245, 231, 1288],
            )

    def test_ambiguous_or_missing_gallery_fails_closed(self):
        with mock.patch.object(flow.mbs_attachment, "get_ocr_words", return_value=[]):
            self.assertIsNone(flow._album_dropdown_bounds("/sdcard/Download/picker.png"))
        words = [
            {"text": "Gallery", "left": 33, "top": 1245, "width": 138, "height": 43},
            {"text": "Gallery", "left": 33, "top": 1345, "width": 138, "height": 43},
        ]
        with mock.patch.object(flow.mbs_attachment, "get_ocr_words", return_value=words):
            self.assertIsNone(flow._album_dropdown_bounds("/sdcard/Download/picker.png"))


TEST_COMPOSER_ACTIVITY = (
    "com.facebook.pages.app/"
    "com.facebook.pages.app.composer.activity.edit.base.BizComposerEditActivity"
)
TEST_COMPOSER_HIERARCHY = (
    '<?xml version="1.0" encoding="UTF-8"?><hierarchy rotation="0">'
    '<node text="New post" package="com.facebook.pages.app" '
    'bounds="[439,148][642,208]" />'
    '<node text="Randomly Wired, wiredrandomly" '
    'package="com.facebook.pages.app" bounds="[323,373][926,485]" />'
    "</hierarchy>"
)


def _handoff_observation(_evidence_dir):
    """A device-free composer observation used only by hermetic tests."""
    evidence_dir = Path(_evidence_dir)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    screenshot = evidence_dir / "handoff.png"
    screenshot.write_bytes(b"handoff-evidence")
    return {
        "status": "PREVIEW_VERIFIED",
        "error_code": None,
        "hierarchy_xml": TEST_COMPOSER_HIERARCHY,
        "hierarchy_sha256": "d" * 64,
        "screenshot": str(screenshot),
        "screenshot_sha256": hashlib.sha256(
            screenshot.read_bytes()
        ).hexdigest(),
        "bounds": [41, 1046, 1039, 2044],
        "match": {
            "status": "PREVIEW_VERIFIED",
            "preview": {"score": 0.97, "bounds": [41, 1046, 1039, 2044]},
        },
    }


class AttachmentRunnerGuardTests(unittest.TestCase):
    def test_runner_builds_exact_export_attachment_identity(self):
        prepared = {
            "ok": True,
            "export": {
                "shared_path": "/storage/emulated/0/Pictures/SocialAI-Zero/socialai_cand_test.png",
                "sha256": "a" * 64,
                "width": 1024,
                "height": 1024,
            },
        }
        with mock.patch.object(
            autox_attachment_runner, "restricted_prepare", return_value=prepared
        ) as prepare:
            identity = autox_attachment_runner._export_attachment_identity(
                {"id": "cand_test", "fingerprint": "fp-1"},
                Path("/private/image.png"),
                "cand_test",
            )
        prepare.assert_called_once()
        self.assertEqual(
            identity,
            {
                "filename": "socialai_cand_test.png",
                "sha256": "a" * 64,
                "dimensions": (1024, 1024),
                "export_path": "/storage/emulated/0/Pictures/SocialAI-Zero/socialai_cand_test.png",
            },
        )

    def test_runner_has_no_device_guard_bypass(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as raised:
                autox_attachment_runner.main(["--no-device-guard"])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("--no-device-guard", stderr.getvalue())


class AttachmentFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.image = Path(self.temp.name) / "image.png"
        self.image.write_bytes(b"image-bytes")
        self.export = Path(self.temp.name) / "socialai_cand_test.png"
        self.export.write_bytes(self.image.read_bytes())
        self.attachment_identity = _attachment_identity(self.image, self.export)
        self.sha256 = hashlib.sha256(self.image.read_bytes()).hexdigest()

    def _run(self, stages, *, match=MATCH_OK, preview=PREVIEW_OK, identity=_identity_ok, max_album_swipes=3, max_grid_swipes=3, approval_error=None, corrupt_final_digest=False, materialize=True, bridge_factory=None):
        if materialize:
            stages = _materialize_screenshots(stages, self.temp.name)
        if corrupt_final_digest:
            final = next(stage for stage in stages if stage.get("stage") == "FINAL")
            final["screenshot_hashes"]["picker"] = "f" * 64
        bridge = (bridge_factory(stages) if bridge_factory is not None
                  else ScriptedBridge(stages, approval_error=approval_error))
        candidate = {"id": "cand_test", "fingerprint": "fp-1"}
        with mock.patch.object(
            flow, "restricted_prepare", return_value=_prepared(self.sha256)
        ), \
             mock.patch.object(flow, "_album_dropdown_bounds", return_value=[20, 1230, 200, 1300]), \
             mock.patch.object(flow.avi, "match_thumbnails", return_value=match), \
             mock.patch.object(flow.avi, "match_preview", return_value=preview):
            result = flow.attach_image_with_autox(
                candidate, self.image, identity_verifier=identity,
                bridge=bridge, max_album_swipes=max_album_swipes,
                max_grid_swipes=max_grid_swipes,
                foreground_reader=lambda: TEST_COMPOSER_ACTIVITY,
                preview_observation_builder=_handoff_observation,
                handoff_timeout=0.5,
                handoff_poll_interval=0.01,
                handoff_evidence_dir=Path(self.temp.name) / "handoff",
                release_on_exit=False,
                action_guard=_authorized_action_guard,
                attachment_identity=self.attachment_identity,
            )
        return result, bridge

    def test_missing_attachment_guard_blocks_preparation(self):
        bridge = ScriptedBridge(_happy_stages())
        with mock.patch.object(flow, "restricted_prepare") as prepare:
            result = flow.attach_image_with_autox(
                {"id": "cand_test", "fingerprint": "fp-1"},
                self.image,
                identity_verifier=_identity_ok,
                bridge=bridge,
                action_guard=lambda action=None: {
                    "publishing_enabled": False,
                    "dry_run": True,
                    "action": action,
                },
            )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "AUTOX_ACTION_GUARD_INVALID")
        prepare.assert_not_called()
        self.assertEqual(bridge.controls, [])

    def test_guard_requires_live_authorization_and_exact_action(self):
        for authorization in (
            {
                "publishing_enabled": True,
                "dry_run": False,
                "live_authorized": False,
                "action": flow.AUTOX_ATTACHMENT_ACTION,
            },
            {
                "publishing_enabled": True,
                "dry_run": False,
                "live_authorized": True,
                "action": "publish",
            },
        ):
            with self.subTest(authorization=authorization):
                bridge = ScriptedBridge(_happy_stages())
                with mock.patch.object(flow, "restricted_prepare") as prepare:
                    result = flow.attach_image_with_autox(
                        {"id": "cand_test", "fingerprint": "fp-1"},
                        self.image,
                        identity_verifier=_identity_ok,
                        bridge=bridge,
                        action_guard=lambda action=None, value=authorization: value,
                        attachment_identity=self.attachment_identity,
                    )
                self.assertFalse(result["ok"])
                self.assertEqual(result["error_code"], "AUTOX_ACTION_GUARD_INVALID")
                prepare.assert_not_called()
                self.assertIsNone(bridge.request)

    def test_guard_is_rechecked_before_mediastore_device_phase(self):
        bridge = ScriptedBridge(_happy_stages())
        calls = []

        def guard(action=None):
            calls.append(action)
            if len(calls) == 1:
                return {
                    "publishing_enabled": True,
                    "dry_run": False,
                    "live_authorized": True,
                    "action": action,
                }
            return {
                "publishing_enabled": False,
                "dry_run": True,
                "live_authorized": False,
                "action": action,
            }

        with mock.patch.object(flow, "restricted_prepare") as prepare:
            result = flow.attach_image_with_autox(
                {"id": "cand_test", "fingerprint": "fp-1"},
                self.image,
                identity_verifier=_identity_ok,
                bridge=bridge,
                action_guard=guard,
                attachment_identity=self.attachment_identity,
            )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "AUTOX_ACTION_GUARD_INVALID")
        prepare.assert_not_called()
        self.assertIsNone(bridge.request)
        self.assertGreaterEqual(len(calls), 2)

    def test_exact_capability_bound_export_is_registered_and_requested(self):
        stages = _materialize_screenshots(_happy_stages(), self.temp.name)
        bridge = ScriptedBridge(stages)
        captured = {}

        def prepare(request, device_runner=None):
            captured.update(request)
            return {
                "ok": True,
                "image_prepared": True,
                "mediastore_verified": True,
                "sha256": self.sha256,
                "width": 16,
                "height": 16,
                "filename": self.export.name,
                "canonical_export_path": flow.canonical_export_path(self.export.name),
                "shared_path": flow.canonical_export_path(self.export.name),
            }

        with mock.patch.object(flow, "restricted_prepare", side_effect=prepare), \
             mock.patch.object(flow, "_album_dropdown_bounds", return_value=[20, 1230, 200, 1300]), \
             mock.patch.object(flow.avi, "match_thumbnails", return_value=MATCH_OK), \
             mock.patch.object(flow.avi, "match_preview", return_value=PREVIEW_OK):
            result = flow.attach_image_with_autox(
                {"id": "cand_test", "fingerprint": "fp-1"},
                self.image,
                identity_verifier=_identity_ok,
                bridge=bridge,
                expected_candidate_id="cand_test",
                expected_fingerprint="fp-1",
                foreground_reader=lambda: TEST_COMPOSER_ACTIVITY,
                preview_observation_builder=_handoff_observation,
                handoff_timeout=0.5,
                handoff_poll_interval=0.01,
                handoff_evidence_dir=Path(self.temp.name) / "handoff",
                release_on_exit=False,
                action_guard=_authorized_action_guard,
                attachment_identity=self.attachment_identity,
            )

        self.assertTrue(result["ok"])
        self.assertEqual(captured["operation"], "register_mediastore")
        self.assertEqual(captured["shared_path"], str(self.export))
        self.assertEqual(captured["sha256"], self.sha256)
        self.assertEqual(captured["expected_candidate_id"], "cand_test")
        self.assertEqual(captured["width"], 16)
        self.assertEqual(captured["height"], 16)
        self.assertEqual(bridge.request["expected_filename"], self.export.name)
        self.assertEqual(bridge.request["expected_sha256"], self.sha256)
        self.assertEqual(bridge.request["expected_dimensions"], [16, 16])
        self.assertEqual(
            bridge.request["canonical_export_path"],
            flow.canonical_export_path(self.export.name),
        )
        self.assertEqual(
            bridge.request["guard"]["canonical_export_path"],
            flow.canonical_export_path(self.export.name),
        )
        self.assertEqual(
            bridge.request["guard"]["expected_sha256"], self.sha256
        )

    def test_changed_private_source_cannot_replace_bound_export(self):
        bridge = ScriptedBridge(_happy_stages())
        self.image.write_bytes(b"changed-image-bytes")
        with mock.patch.object(flow, "restricted_prepare") as prepare:
            result = flow.attach_image_with_autox(
                {"id": "cand_test", "fingerprint": "fp-1"},
                self.image,
                identity_verifier=_identity_ok,
                bridge=bridge,
                action_guard=_authorized_action_guard,
                attachment_identity=self.attachment_identity,
            )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "ATTACHMENT_SOURCE_MISMATCH")
        prepare.assert_not_called()
        self.assertIsNone(bridge.request)

    def test_attachment_identity_is_required_before_device_work(self):
        bridge = ScriptedBridge(_happy_stages())
        with mock.patch.object(flow, "restricted_prepare") as prepare:
            result = flow.attach_image_with_autox(
                {"id": "cand_test", "fingerprint": "fp-1"},
                self.image,
                identity_verifier=_identity_ok,
                bridge=bridge,
                action_guard=_authorized_action_guard,
            )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "ATTACHMENT_IDENTITY_REQUIRED")
        prepare.assert_not_called()
        self.assertIsNone(bridge.request)

    def test_happy_path_allows_caption_but_never_publishes(self):
        result, bridge = self._run(_happy_stages())
        self.assertTrue(result["ok"])
        self.assertTrue(result["allow_caption_entry"])
        self.assertIn("IMAGE_ATTACHMENT_VERIFIED", result["sequence"])
        self.assertNotIn("PUBLISH", result["sequence"])
        actions = [control["action"] for control in bridge.controls]
        self.assertNotIn("publish", actions)
        self.assertNotIn("caption", actions)
        self.assertIn("tap_text", actions)
        self.assertIn("select_bounds", actions)
        self.assertIn("finish", actions)
        self.assertEqual(len(bridge.cleanup_calls), 1)

    def test_signed_executor_result_is_preserved_separately(self):
        stages = _happy_stages()
        final_stage = next(
            stage for stage in stages if stage.get("stage") == "FINAL"
        )
        final_stage["signature"] = "f" * 64
        final_stage["signature_version"] = "hmac-sha256-result-v1"
        result, _bridge = self._run(stages)
        self.assertTrue(result["ok"])
        self.assertEqual(
            result["autox_result"]["executor_result"]["signature"], "f" * 64
        )
        self.assertNotIn("signature", result["autox_result"])

    def test_confirmed_stage_requires_composer_return(self):
        stages = _happy_stages()
        stages[8]["selection"] = {
            "tapped": True,
            "selected": False,
            "confirmed": True,
            "returned_to_composer": False,
        }
        result, _bridge = self._run(stages)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "EXPECTED_IMAGE_NOT_SELECTED")
        self.assertNotIn("EXPECTED_IMAGE_SELECTED", result["sequence"])
        self.assertNotIn("IMAGE_ATTACHMENT_VERIFIED", result["sequence"])

    def test_tap_dispatch_is_not_reported_as_observed_selection(self):
        result, _bridge = self._run(_happy_stages())
        self.assertTrue(result["ok"])
        self.assertIn("EXPECTED_IMAGE_TAPPED", result["sequence"])
        # The sequence marker follows confirmed composer return, while the
        # executor's direct selected-state observation remains false.
        self.assertIn("EXPECTED_IMAGE_SELECTED", result["sequence"])
        self.assertLess(
            result["sequence"].index("EXPECTED_IMAGE_TAPPED"),
            result["sequence"].index("EXPECTED_IMAGE_SELECTED"),
        )
        self.assertFalse(result["autox_result"]["selection"]["selected"])
        self.assertTrue(result["autox_result"]["selection"]["tapped"])
        self.assertTrue(result["autox_result"]["selection"]["confirmed"])
        self.assertTrue(result["autox_result"]["selection"]["returned_to_composer"])

    def test_live_thumbnail_must_still_match_signed_id_and_bounds(self):
        mismatched = {
            "status": "UNIQUE_MATCH",
            "best": {
                "id": "thumb-changed",
                "bounds": [600, 200, 840, 440],
                "score": 0.98,
            },
            "runner_up": {"score": 0.42},
        }
        result, bridge = self._run(_happy_stages(), match=mismatched)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "LIVE_THUMBNAIL_CHANGED")
        self.assertNotIn(
            "select_bounds", [control["action"] for control in bridge.controls]
        )

    def test_same_package_wrong_root_activity_is_rejected(self):
        stages = _happy_stages()
        stages[1]["activity"] = (
            "com.facebook.pages.app/.NotAllowedMbsActivity"
        )
        result, bridge = self._run(stages)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "MBS_NOT_LAUNCHED")
        self.assertNotIn(
            "tap_bounds", [control["action"] for control in bridge.controls]
        )

    def test_same_package_wrong_composer_activity_is_rejected(self):
        stages = _happy_stages()
        stages[2]["activity"] = (
            "com.facebook.pages.app/.NotAllowedComposerActivity"
        )
        result, bridge = self._run(stages)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "UNEXPECTED_SCREEN")
        self.assertNotIn(
            "tap_text", [control["action"] for control in bridge.controls]
        )

    def test_same_package_wrong_picker_activity_is_rejected(self):
        stages = _happy_stages()
        stages[3]["activity"] = (
            "com.facebook.pages.app/.NotAllowedPickerActivity"
        )
        result, bridge = self._run(stages)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "PICKER_NOT_OPENED")
        self.assertNotIn(
            "tap_text", [control["action"] for control in bridge.controls]
        )

    def test_foreign_activity_text_cannot_prove_mbs_foreground(self):
        stages = _happy_stages()
        stages[1]["activity"] = "com.example.foreign/com.example.foreign.MainActivity"
        result, bridge = self._run(stages)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "MBS_NOT_LAUNCHED")
        actions = [control["action"] for control in bridge.controls]
        self.assertNotIn("tap_bounds", actions)
        self.assertNotIn("tap_text", actions)
        self.assertNotIn("select_bounds", actions)

    def test_supplied_screenshot_digest_mismatch_fails_closed(self):
        result, _bridge = self._run(
            _happy_stages(), corrupt_final_digest=True,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "SCREENSHOT_HASH_MISMATCH")

    def test_missing_signed_match_digest_fails_closed(self):
        stages = _materialize_screenshots(_happy_stages(), self.temp.name)
        stages[6].pop("screenshot_sha256", None)
        result, _bridge = self._run(stages, materialize=False)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "SCREENSHOT_HASH_MISSING")

    def test_match_time_screenshot_replacement_fails_final_recomputation(self):
        stages = _materialize_screenshots(_happy_stages(), self.temp.name)
        grid_path = Path(stages[6]["screenshot"])

        class ReplacingBridge(ScriptedBridge):
            def wait_for_step(self, request_id, after_step, timeout=30, poll_interval=0.1):
                if self.index >= 1 and self.stages[self.index]["stage"] == "FINAL":
                    grid_path.write_bytes(b"replaced-after-match")
                return super().wait_for_step(
                    request_id, after_step, timeout=timeout,
                    poll_interval=poll_interval,
                )

        result, _bridge = self._run(
            stages,
            materialize=False,
            bridge_factory=ReplacingBridge,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "SCREENSHOT_HASH_MISMATCH")

    def test_mbs_root_activity_is_accepted_as_launch_marker(self):
        stages = _happy_stages()
        stages[1]["activity"] = (
            "com.facebook.pages.app/"
            "com.facebook.pages.bizapp_di.root.activity.BizAppRootActivity"
        )
        result, bridge = self._run(stages)
        self.assertTrue(result["ok"])
        self.assertIn("MBS_LAUNCHED", result["sequence"])
        self.assertNotIn("publish", [c["action"] for c in bridge.controls])

    def test_proven_duplicate_cluster_allows_selection_without_publishing(self):
        ambiguous = {
            "status": "AMBIGUOUS", "threshold": 0.9,
            "candidates": [
                {"id": "thumb-0", "bounds": [100, 200, 340, 440], "score": 0.98},
                {"id": "thumb-1", "bounds": [600, 200, 840, 440], "score": 0.98},
            ],
            "best": {"id": "thumb-0", "bounds": [100, 200, 340, 440], "score": 0.98},
        }
        resolved = {
            "status": "DUPLICATE_CLUSTER_RESOLVED",
            "best": {"id": "thumb-1", "bounds": [600, 200, 840, 440], "score": 0.98},
            "min_pairwise_similarity": 0.995,
        }
        stages = _happy_stages()
        stages[6]["thumbnails"].append({
            "id": "thumb-1", "bounds": [600, 200, 840, 440],
        })
        with mock.patch.object(
            flow.avi, "resolve_duplicate_cluster", return_value=resolved
        ) as resolver:
            result, bridge = self._run(stages, match=ambiguous)
        self.assertTrue(resolver.called)
        self.assertTrue(result["ok"])
        self.assertIn("EXPECTED_IMAGE_FOUND", result["sequence"])
        self.assertNotIn("PUBLISH", result["sequence"])
        self.assertEqual(
            next(c for c in bridge.controls if c["action"] == "select_bounds")["bounds"],
            [600, 200, 840, 440],
        )

    def test_album_swipe_stays_inside_the_popup(self):
        stages = _happy_stages()
        stages.insert(4, _stage(
            5, "ALBUM_DROPDOWN_READY",
            album_candidates=[{"text": "Gallery", "bounds": [0, 0, 100, 50]}],
            screenshot="/sdcard/Download/albums.png",
        ))
        for offset, stage in enumerate(stages[4:], start=5):
            stage["step"] = offset
        _, bridge = self._run(stages)
        swipe = next(c for c in bridge.controls if c["action"] == "swipe_album")
        self.assertEqual(swipe["start"], (320, 1780))
        self.assertEqual(swipe["end"], (320, 1420))

    def test_media_projection_consent_has_time_to_appear(self):
        _, bridge = self._run(_happy_stages())
        self.assertGreaterEqual(bridge.approval_timeout, 10)

    def test_media_projection_approval_error_fails_closed(self):
        result, bridge = self._run(
            _happy_stages(),
            approval_error=RuntimeError("MEDIA_PROJECTION_HIERARCHY_INVALID"),
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "MEDIA_PROJECTION_APPROVAL_FAILED")
        self.assertFalse(bridge.controls)

    def test_wrong_album_fails_before_selection(self):
        stages = _happy_stages()
        stages[4] = _stage(5, "ALBUM_DROPDOWN_READY", album_candidates=[{"text": "Gallery", "bounds": [0, 0, 300, 80]}], screenshot="/sdcard/Download/albums.png")
        result, bridge = self._run(stages, max_album_swipes=0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "ALBUM_NOT_FOUND")
        self.assertNotIn("select_bounds", [c["action"] for c in bridge.controls])

    def test_ambiguous_thumbnail_fails_closed(self):
        ambiguous = {"status": "AMBIGUOUS", "candidates": [{"score": 0.98}, {"score": 0.97}]}
        result, bridge = self._run(_happy_stages(), match=ambiguous)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "AMBIGUOUS_THUMBNAIL")
        self.assertNotIn("select_bounds", [c["action"] for c in bridge.controls])

    def test_preview_mismatch_blocks_caption(self):
        result, bridge = self._run(_happy_stages(), preview={"status": "NO_MATCH"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "COMPOSER_PREVIEW_NOT_VERIFIED")
        self.assertNotIn("finish", [c["action"] for c in bridge.controls])

    def test_identity_failure_blocks_any_attachment_action(self):
        def identity_fail(*args, **kwargs):
            return {"verified": False, "error_code": "IDENTITY_NOT_VERIFIED"}

        result, bridge = self._run(_happy_stages(), identity=identity_fail)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "IDENTITY_NOT_VERIFIED")
        self.assertNotIn("select_bounds", [c["action"] for c in bridge.controls])


if __name__ == "__main__":
    unittest.main()
