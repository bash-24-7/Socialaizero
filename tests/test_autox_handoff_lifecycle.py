"""Regression tests for the AutoX-to-MBS composer handoff.

These tests drive the production attachment flow with a scripted AutoX bridge.
No device action, caption entry, reservation or publication occurs here.
"""

import hashlib
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from publishing import autox_attachment_flow as flow
from tests.test_autox_attachment_flow import (
    MATCH_OK,
    PREVIEW_OK,
    ScriptedBridge,
    _happy_stages,
    _identity_ok,
    _materialize_screenshots,
    _prepared,
    _authorized_action_guard,
    _attachment_identity,
)


COMPOSER_ACTIVITY = (
    "com.facebook.pages.app/"
    "com.facebook.pages.app.composer.activity.edit.base.BizComposerEditActivity"
)
HOME_ACTIVITY = (
    "com.facebook.pages.app/"
    "com.facebook.pages.bizapp_di.root.activity.BizAppRootActivity"
)
TERMUX_ACTIVITY = "com.termux/com.termux.app.TermuxActivity"

COMPOSER_HIERARCHY = (
    '<?xml version="1.0" encoding="UTF-8"?><hierarchy rotation="0">'
    '<node text="New post" package="com.facebook.pages.app" '
    'bounds="[439,148][642,208]" />'
    '<node text="Randomly Wired, wiredrandomly" '
    'package="com.facebook.pages.app" bounds="[323,373][926,485]" />'
    "</hierarchy>"
)
HOME_HIERARCHY = (
    '<?xml version="1.0" encoding="UTF-8"?><hierarchy rotation="0">'
    '<node text="Create post" package="com.facebook.pages.app" '
    'bounds="[439,148][642,208]" />'
    "</hierarchy>"
)


class FakeClock:
    def __init__(self, start=0.0, step=0.5):
        self.now = start
        self.step = step

    def __call__(self):
        return self.now

    def sleep(self, _seconds):
        self.now += self.step


class Sequence:
    """Return values in order, then keep the last value available."""

    def __init__(self, values):
        self.values = list(values)
        self.index = 0

    def __call__(self, *args, **kwargs):
        if not self.values:
            return None
        value = self.values[min(self.index, len(self.values) - 1)]
        self.index += 1
        return value


def handoff_observation(*, status="PREVIEW_VERIFIED", score=0.97,
                        hierarchy_xml=COMPOSER_HIERARCHY):
    verified = status == "PREVIEW_VERIFIED"
    return {
        "status": status,
        "error_code": None if verified else "PREVIEW_NOT_VERIFIED",
        "hierarchy_xml": hierarchy_xml,
        "bounds": [41, 1046, 1039, 2044],
        "screenshot": "/sdcard/Download/handoff.png",
        "screenshot_sha256": "a" * 64,
        "hierarchy_sha256": "b" * 64,
        "match": {
            "status": "PREVIEW_VERIFIED" if verified else "NO_MATCH",
            "preview": {"score": score, "bounds": [41, 1046, 1039, 2044]},
        },
    }


class AutoXHandoffLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.image = Path(self.temp.name) / "image.png"
        self.image.write_bytes(b"image-bytes")
        self.export = Path(self.temp.name) / "socialai_cand_test.png"
        self.export.write_bytes(self.image.read_bytes())
        self.attachment_identity = _attachment_identity(self.image, self.export)
        self.handoff_dir = Path(self.temp.name) / "handoff"

    def _run(self, *, foregrounds, observations=None, stages=None,
             timeout=2.0, clock=None, identity=_identity_ok,
             foreground_error=None, observation_error=None, validation=None):
        stages = stages if stages is not None else _happy_stages()
        stages = _materialize_screenshots(stages, self.temp.name)
        bridge = ScriptedBridge(stages)
        clock = clock or FakeClock()
        foreground_reader = Sequence(foregrounds)
        if foreground_error is not None:
            foreground_reader = mock.Mock(side_effect=foreground_error)
        observation_values = observations
        if observation_values is None:
            observation_values = [handoff_observation()]
        handoff_screenshot = self.handoff_dir / "handoff.png"
        handoff_screenshot.parent.mkdir(parents=True, exist_ok=True)
        handoff_screenshot.write_bytes(b"handoff-evidence")
        handoff_sha256 = hashlib.sha256(
            handoff_screenshot.read_bytes()
        ).hexdigest()
        for observation in observation_values:
            if isinstance(observation, dict):
                observation["screenshot"] = str(handoff_screenshot)
                observation["screenshot_sha256"] = handoff_sha256
        builder = Sequence(observation_values)
        if observation_error is not None:
            builder = mock.Mock(side_effect=observation_error)

        validation_patch = (
            mock.patch.object(flow, "validate_result", return_value=validation)
            if validation is not None else mock.patch.object(
                flow, "validate_result", flow.validate_result
            )
        )
        with validation_patch, \
             mock.patch.object(
                 flow,
                 "restricted_prepare",
                 return_value=_prepared(
                     hashlib.sha256(self.image.read_bytes()).hexdigest()
                 ),
             ), \
             mock.patch.object(flow, "_album_dropdown_bounds", return_value=[20, 1230, 200, 1300]), \
             mock.patch.object(flow.avi, "match_thumbnails", return_value=MATCH_OK), \
             mock.patch.object(flow.avi, "match_preview", return_value=PREVIEW_OK):
            result = flow.attach_image_with_autox(
                {"id": "cand_test", "fingerprint": "fp-1"},
                self.image,
                identity_verifier=identity,
                bridge=bridge,
                max_album_swipes=3,
                max_grid_swipes=3,
                foreground_reader=foreground_reader,
                preview_observation_builder=builder,
                handoff_timeout=timeout,
                handoff_poll_interval=0.5,
                clock=clock,
                sleeper=clock.sleep,
                handoff_evidence_dir=self.handoff_dir,
                release_on_exit=False,
                action_guard=_authorized_action_guard,
                attachment_identity=self.attachment_identity,
            )
        return result, bridge, builder, clock

    def test_1_image_selected_autox_completes_composer_foreground_after_delay(self):
        result, bridge, builder, clock = self._run(
            foregrounds=[TERMUX_ACTIVITY, COMPOSER_ACTIVITY],
        )
        self.assertTrue(result["ok"])
        self.assertTrue(result["allow_caption_entry"])
        self.assertIn("MBS_HANDOFF_VERIFIED", result["sequence"])
        self.assertTrue(result["handoff"]["verified"])
        self.assertEqual(result["handoff"]["activity"], COMPOSER_ACTIVITY)
        self.assertGreaterEqual(clock.now, flow.DEFAULT_HANDOFF_POLL_SECONDS)
        self.assertTrue(builder.index >= 1)
        self.assertNotIn("stop", [c["action"] for c in bridge.controls])

    def test_2_autox_completes_but_termux_remains_foreground(self):
        result, bridge, builder, _clock = self._run(
            foregrounds=[TERMUX_ACTIVITY],
        )
        self.assertFalse(result["ok"])
        self.assertFalse(result["allow_caption_entry"])
        self.assertEqual(result["status"], "FAILED")
        self.assertEqual(result["error_code"], "AUTOX_HANDOFF_FOREIGN_SCREEN")
        self.assertTrue(result["handoff"]["timed_out"])
        self.assertEqual(
            result["handoff"]["last_error_code"],
            "AUTOX_HANDOFF_FOREIGN_SCREEN",
        )
        self.assertEqual(builder.index, 0)
        self.assertIn("stop", [c["action"] for c in bridge.controls])

    def test_3_mbs_returns_home_instead_of_composer(self):
        result, bridge, builder, _clock = self._run(
            foregrounds=[HOME_ACTIVITY],
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "AUTOX_HANDOFF_NOT_COMPOSER")
        self.assertEqual(
            result["handoff"]["last_error_code"],
            "AUTOX_HANDOFF_NOT_COMPOSER",
        )
        self.assertEqual(builder.index, 0)

    def test_3b_same_package_wrong_activity_is_not_a_composer_handoff(self):
        result, bridge, builder, _clock = self._run(
            foregrounds=[
                "com.facebook.pages.app/.NotAllowedComposerActivity"
            ],
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "AUTOX_HANDOFF_NOT_COMPOSER")
        self.assertEqual(
            result["handoff"]["last_error_code"],
            "AUTOX_HANDOFF_NOT_COMPOSER",
        )
        self.assertEqual(builder.index, 0)
        self.assertIn("stop", [c["action"] for c in bridge.controls])

    def test_4_composer_foreground_but_preview_missing(self):
        result, bridge, _builder, _clock = self._run(
            foregrounds=[COMPOSER_ACTIVITY],
            observations=[
                handoff_observation(
                    status="PREVIEW_NOT_VERIFIED",
                    hierarchy_xml=COMPOSER_HIERARCHY,
                )
            ],
        )
        self.assertFalse(result["ok"])
        self.assertFalse(result["allow_caption_entry"])
        self.assertEqual(result["error_code"], "AUTOX_HANDOFF_PREVIEW_NOT_VERIFIED")
        self.assertIn("stop", [c["action"] for c in bridge.controls])

    def test_5_composer_foreground_with_different_image(self):
        result, _bridge, _builder, _clock = self._run(
            foregrounds=[COMPOSER_ACTIVITY],
            observations=[handoff_observation(score=0.42)],
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "AUTOX_HANDOFF_PREVIEW_MISMATCH")

    def test_6_handoff_timeout_has_explicit_reason(self):
        clock = FakeClock(start=0.0, step=5.0)
        result, _bridge, _builder, _clock = self._run(
            foregrounds=[TERMUX_ACTIVITY], timeout=0.5, clock=clock,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "AUTOX_HANDOFF_FOREIGN_SCREEN")
        self.assertTrue(result["handoff"]["timed_out"])
        self.assertEqual(
            result["handoff"]["last_error_code"],
            "AUTOX_HANDOFF_FOREIGN_SCREEN",
        )
        self.assertIn("elapsed_seconds", result["handoff"])

    def test_7_successful_handoff_still_requires_independent_preview_evidence(self):
        observation = handoff_observation(score=0.983)
        result, _bridge, builder, _clock = self._run(
            foregrounds=[COMPOSER_ACTIVITY],
            observations=[observation],
        )
        self.assertTrue(result["ok"])
        self.assertEqual(builder.index, 1)
        handoff = result["handoff"]
        self.assertTrue(handoff["verified"])
        self.assertEqual(handoff["match_score"], 0.983)
        self.assertEqual(
            handoff["screenshot_sha256"],
            hashlib.sha256(b"handoff-evidence").hexdigest(),
        )
        self.assertEqual(handoff["hierarchy_sha256"], "b" * 64)
        self.assertIn("IMAGE_ATTACHMENT_VERIFIED", result["sequence"])
        self.assertIn("identity", result)

    def test_8_transport_failure_during_handoff_fails_closed(self):
        result, bridge, _builder, _clock = self._run(
            foregrounds=[],
            foreground_error=RuntimeError("ShizukuUnavailableError"),
        )
        self.assertFalse(result["ok"])
        self.assertFalse(result["allow_caption_entry"])
        self.assertEqual(result["error_code"], "AUTOX_HANDOFF_TRANSPORT_FAILURE")
        self.assertIn("stop", [c["action"] for c in bridge.controls])

    def test_9_home_hierarchy_is_not_accepted_as_composer_preview(self):
        result, _bridge, _builder, _clock = self._run(
            foregrounds=[COMPOSER_ACTIVITY],
            observations=[handoff_observation(hierarchy_xml=HOME_HIERARCHY)],
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "AUTOX_HANDOFF_NOT_COMPOSER")
        self.assertNotIn("MBS_HANDOFF_VERIFIED", result["sequence"])

    def test_10_invalid_final_result_releases_held_executor(self):
        result, bridge, builder, _clock = self._run(
            foregrounds=[COMPOSER_ACTIVITY],
            validation={
                "ok": False,
                "status": "INVALID_AUTOX_RESULT",
                "errors": ["OUT_OF_ORDER_SEQUENCE"],
            },
        )
        self.assertFalse(result["ok"])
        self.assertFalse(result["allow_caption_entry"])
        self.assertEqual(result["error_code"], "INVALID_AUTOX_RESULT")
        self.assertEqual(builder.index, 0)
        self.assertIn("stop", [c["action"] for c in bridge.controls])


if __name__ == "__main__":
    unittest.main()
