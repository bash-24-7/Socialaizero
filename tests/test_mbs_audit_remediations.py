"""Focused Android/MBS audit regression tests.

All device boundaries are mocked. The real dry-run guard remains in the
authorization path, and no test performs an app launch, capture, tap, or
publication against a device.
"""

import hashlib
import os
import unittest
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import quoteattr

from publishing import mbs_content_verification as content_gates
from publishing import meta_business_suite_attachment as attachment
from publishing.dry_run_guard import PublishingSafetyError


CAPTION = "An exact candidate caption for the Content card."
CAPTION_SHA = hashlib.sha256(CAPTION.encode("utf-8")).hexdigest()
DESTINATIONS = ["Randomly Wired", "wiredrandomly"]
PICKER_ACTIVITY = (
    "com.facebook.pages.app/"
    "com.facebook.pages.bizapp_di.media.activity.BizMediaPickerActivity"
)
COMPOSER_ACTIVITY = (
    "com.facebook.pages.app/"
    "com.facebook.pages.bizapp_di.root.activity.BizComposerEditActivity"
)
LIVE_ENV = {
    "PUBLISHING_ENABLED": "1",
    "PUBLISHING_DRY_RUN": "0",
    "SOCIALAI_LIVE_PUBLISHING_AUTHORIZED": "1",
}


def word(text, top, left, width=120, height=30, confidence=95.0):
    return {
        "text": text,
        "top": top,
        "left": left,
        "width": width,
        "height": height,
        "confidence": confidence,
    }


def node(text="", desc="", bounds="[0,0][200,80]", resource_id="",
         selected=False, checked=False, clickable=True):
    attributes = [
        "class=" + quoteattr("android.widget.TextView"),
        "text=" + quoteattr(text),
        "content-desc=" + quoteattr(desc),
        "resource-id=" + quoteattr(resource_id),
        "selected=" + quoteattr("true" if selected else "false"),
        "checked=" + quoteattr("true" if checked else "false"),
        "enabled=\"true\"",
        "clickable=" + quoteattr("true" if clickable else "false"),
        "bounds=" + quoteattr(bounds),
        "package=\"com.facebook.pages.app\"",
    ]
    return "<node " + " ".join(attributes) + " />"


def hierarchy(*nodes):
    return '<hierarchy rotation="0">' + "".join(nodes) + "</hierarchy>"


def content_observation(*nodes):
    xml = hierarchy(*nodes)
    return {
        "screenshot": "/content.png",
        "screenshot_sha256": "shot",
        "hierarchy": "/content.xml",
        "hierarchy_xml": xml,
        "hierarchy_sha256": "xml",
        "captured_at": 1795930558.0,
        "words": [],
        "activity": "BizAppRootActivity",
    }


def content_card(caption=CAPTION, *, top=562, include_destinations=True):
    result = [
        node("Content", bounds="[144,134][686,220]"),
        node("Posts", desc="Posts", bounds="[41,255][181,368]"),
        node("Content", desc="Content", bounds="[254,2204][402,2338]"),
        node("Published", desc="Published", bounds="[82,424][266,477]"),
        node(
            caption,
            desc=caption,
            bounds=f"[237,{top}][935,{top + 100}]",
            resource_id="com.facebook.pages.app:id/post_text",
        ),
    ]
    if include_destinations:
        result.extend([
            node(
                "Facebook Page: Randomly Wired",
                bounds=f"[42,{top + 110}][420,{top + 145}]",
            ),
            node(
                "Instagram Business: wiredrandomly",
                bounds=f"[430,{top + 110}][900,{top + 145}]",
            ),
        ])
    return result


class ActionScopedAuthorizationTests(unittest.TestCase):
    def test_generic_attachment_tap_still_rejects_done(self):
        control = {"text": "Done", "center_x": 900, "center_y": 2200}
        with mock.patch.dict(os.environ, LIVE_ENV, clear=True), mock.patch.object(
            attachment, "_run_device_command"
        ) as command:
            with self.assertRaises(ValueError):
                attachment.tap(
                    control["center_x"], control["center_y"], label="Done"
                )
        command.assert_not_called()

    def test_authorization_requires_exact_intent_label_screen_and_control(self):
        control = {
            "text": "Photo/video",
            "action_label": "Photo/video",
            "center_x": 300,
            "center_y": 500,
        }
        authorization = attachment.authorize_tap_action(
            intent=attachment.ACTION_OPEN_MEDIA_PICKER,
            label="Photo/video",
            control=control,
            screen=attachment.SCREEN_NEW_POST_COMPOSER,
        )
        self.assertEqual(
            authorization["intent"], attachment.ACTION_OPEN_MEDIA_PICKER
        )
        self.assertEqual(authorization["label"], "Photo/video")

        invalid = (
            (attachment.ACTION_OPEN_MEDIA_PICKER, "Photo/video more",
             attachment.SCREEN_NEW_POST_COMPOSER, control),
            (attachment.ACTION_OPEN_MEDIA_PICKER, "Photo/video",
             attachment.SCREEN_IMAGE_PICKER, control),
            (attachment.ACTION_OPEN_MEDIA_PICKER, "Photo/video",
             attachment.SCREEN_NEW_POST_COMPOSER,
             {**control, "text": "Gallery"}),
            ("UNSCOPED_ACTION", "Photo/video",
             attachment.SCREEN_NEW_POST_COMPOSER, control),
        )
        for intent, label, screen, evidence in invalid:
            with self.subTest(intent=intent, label=label, screen=screen):
                with self.assertRaises(ValueError):
                    attachment.authorize_tap_action(
                        intent=intent,
                        label=label,
                        control=evidence,
                        screen=screen,
                    )

    def test_scoped_tap_uses_real_dry_run_guard_before_device_command(self):
        control = {
            "text": "Photo/video",
            "action_label": "Photo/video",
            "center_x": 300,
            "center_y": 500,
        }
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            attachment, "_run_device_command"
        ) as command:
            with self.assertRaises(PublishingSafetyError):
                attachment.authorized_tap(
                    control,
                    intent=attachment.ACTION_OPEN_MEDIA_PICKER,
                    screen=attachment.SCREEN_NEW_POST_COMPOSER,
                )
        command.assert_not_called()

    def test_scoped_tap_allows_only_exact_authorized_action(self):
        control = {
            "text": "Photo/video",
            "action_label": "Photo/video",
            "center_x": 300,
            "center_y": 500,
        }
        with mock.patch.dict(os.environ, LIVE_ENV, clear=True), mock.patch.object(
            attachment, "_run_device_command"
        ) as command, mock.patch.object(
            attachment, "capture_screen", return_value=Path("/after.png")
        ), mock.patch.object(attachment.time, "sleep"):
            attachment.authorized_tap(
                control,
                intent=attachment.ACTION_OPEN_MEDIA_PICKER,
                screen=attachment.SCREEN_NEW_POST_COMPOSER,
            )
        command.assert_called_once_with("input tap 300 500", timeout=15)

    def test_attachment_rules_exclude_submission_actions(self):
        labels = {
            label.casefold()
            for rules in attachment._AUTHORIZED_ACTION_RULES.values()
            for label in rules["labels"]
        }
        self.assertFalse(labels & {"publish", "share", "schedule", "next", "post"})
        self.assertFalse(hasattr(attachment, "ACTION_FINAL_PUBLISH"))
        self.assertFalse(hasattr(attachment, "ACTION_NEXT"))


class PickerAlbumAndFooterTests(unittest.TestCase):
    def test_canonical_album_name_is_preserved(self):
        self.assertEqual(attachment.EXPECTED_ALBUM, "SocialAI-Zero")

    def test_album_is_selected_and_verified_with_scoped_actions(self):
        picker = {
            "screenshot": Path("/picker.png"),
            "activity": PICKER_ACTIVITY,
            "controls": [],
            "words": [word("Gallery", 120, 120)],
        }
        popup = [word("SocialAI-Zero", 500, 100)]
        selected = [word("SocialAI-Zero", 120, 120)]
        with mock.patch.object(
            attachment, "get_foreground_activity", return_value=PICKER_ACTIVITY
        ), mock.patch.object(
            attachment, "get_ocr_words", side_effect=[popup, selected]
        ), mock.patch.object(
            attachment,
            "authorized_tap",
            side_effect=[Path("/album_popup.png"), Path("/album_selected.png")],
        ) as action_tap, mock.patch.object(
            attachment, "tap"
        ) as generic_tap:
            result = attachment.select_socialai_zero_album(picker)

        self.assertTrue(result["album_verified"])
        self.assertEqual(result["album"], "SocialAI-Zero")
        self.assertEqual(
            [call.kwargs["intent"] for call in action_tap.call_args_list],
            [attachment.ACTION_OPEN_ALBUM, attachment.ACTION_SELECT_ALBUM],
        )
        self.assertEqual(
            [call.kwargs["label"] for call in action_tap.call_args_list],
            ["Gallery", "SocialAI-Zero"],
        )
        self.assertEqual(
            [call.kwargs["screen"] for call in action_tap.call_args_list],
            [attachment.SCREEN_IMAGE_PICKER, attachment.SCREEN_IMAGE_PICKER],
        )
        generic_tap.assert_not_called()

    def test_ambiguous_album_fails_before_any_action(self):
        picker = {
            "screenshot": Path("/picker.png"),
            "activity": PICKER_ACTIVITY,
            "controls": [],
            "words": [
                word("SocialAI-Zero", 120, 120),
                word("SocialAI-Zero", 160, 120),
            ],
        }
        with mock.patch.object(
            attachment, "get_foreground_activity", return_value=PICKER_ACTIVITY
        ), mock.patch.object(
            attachment, "authorized_tap"
        ) as action_tap:
            with self.assertRaises(ValueError) as raised:
                attachment.select_socialai_zero_album(picker)
        self.assertEqual(raised.exception.args[0], "ALBUM_CONTROL_AMBIGUOUS")
        action_tap.assert_not_called()

    def test_album_is_verified_before_image_search(self):
        candidate = {"candidate_id": "cand_audit"}
        order = []
        picker = {
            "screenshot": Path("/picker.png"),
            "activity": PICKER_ACTIVITY,
            "controls": [],
            "words": [word("SocialAI-Zero", 120, 120)],
        }
        selected_picker = {**picker, "album_verified": True}
        image_control = {
            "text": "image_cand_audit.png",
            "action_label": "image_cand_audit.png",
            "center_x": 200,
            "center_y": 300,
        }
        with mock.patch.object(
            attachment, "validate_candidate_image", return_value=Path("/image.png")
        ), mock.patch.object(
            attachment, "get_foreground_activity", return_value=COMPOSER_ACTIVITY
        ), mock.patch.object(
            attachment, "capture_screenshot", return_value=Path("/composer.png")
        ), mock.patch.object(
            attachment, "get_ocr_words", return_value=[word("Photo/video", 1000, 100)]
        ), mock.patch.object(
            attachment, "identify_photo_video_control",
            return_value={
                "text": "Photo/video",
                "action_label": "Photo/video",
                "center_x": 150,
                "center_y": 1000,
            },
        ), mock.patch.object(
            attachment, "open_media_picker", return_value=picker
        ), mock.patch.object(
            attachment,
            "select_socialai_zero_album",
            side_effect=lambda value: order.append("album") or selected_picker,
        ), mock.patch.object(
            attachment,
            "find_generated_image_in_picker",
            side_effect=lambda *args, **kwargs: order.append("image") or image_control,
        ), mock.patch.object(
            attachment, "select_image", return_value=Path("/selected.png")
        ), mock.patch.object(
            attachment,
            "confirm_picker_selection",
            return_value={
                "screenshot": Path("/confirmed.png"),
                "activity": COMPOSER_ACTIVITY,
                "composer_verified": True,
            },
        ), mock.patch.object(
            attachment,
            "verify_attachment",
            return_value={"text": "image_cand_audit.png", "confidence": 95},
        ):
            result = attachment.attach_candidate_image(candidate)

        self.assertTrue(result["success"])
        self.assertEqual(order, ["album", "image"])

    def test_unique_picker_footer_done_is_confirmed_before_composer_return(self):
        footer_xml = hierarchy(node(
            "Done",
            bounds="[840,2180][1010,2280]",
            resource_id="com.facebook.pages.app:id/picker_done",
        ))
        with mock.patch.object(
            attachment, "capture_ui_hierarchy", return_value=footer_xml
        ), mock.patch.object(
            attachment, "get_foreground_activity",
            side_effect=[PICKER_ACTIVITY, COMPOSER_ACTIVITY],
        ), mock.patch.object(
            attachment, "get_ocr_words", return_value=[]
        ), mock.patch.object(
            attachment, "authorized_tap", return_value=Path("/composer.png")
        ) as tap:
            result = attachment.confirm_picker_selection(Path("/selected.png"))

        self.assertTrue(result["composer_verified"])
        self.assertEqual(result["activity"], COMPOSER_ACTIVITY)
        call = tap.call_args
        self.assertEqual(call.kwargs["intent"], attachment.ACTION_PICKER_CONFIRM)
        self.assertEqual(call.kwargs["screen"], attachment.SCREEN_IMAGE_PICKER)
        self.assertEqual(call.kwargs["control"]["action_label"], "Done")

    def test_duplicate_picker_done_footer_is_rejected(self):
        footer_xml = hierarchy(
            node("Done", bounds="[40,2180][210,2280]"),
            node("Done", bounds="[840,2180][1010,2280]"),
        )
        with mock.patch.object(
            attachment, "capture_ui_hierarchy", return_value=footer_xml
        ), mock.patch.object(
            attachment, "get_foreground_activity", return_value=PICKER_ACTIVITY
        ), mock.patch.object(
            attachment, "get_ocr_words", return_value=[]
        ), mock.patch.object(attachment, "authorized_tap") as tap:
            with self.assertRaises(ValueError) as raised:
                attachment.confirm_picker_selection(Path("/selected.png"))
        self.assertEqual(raised.exception.args[0], "PICKER_FOOTER_AMBIGUOUS")
        tap.assert_not_called()

    def test_non_exact_done_label_is_rejected(self):
        footer_xml = hierarchy(node("Done now", bounds="[840,2180][1010,2280]"))
        with mock.patch.object(
            attachment, "capture_ui_hierarchy", return_value=footer_xml
        ), mock.patch.object(
            attachment, "get_foreground_activity", return_value=PICKER_ACTIVITY
        ), mock.patch.object(
            attachment, "get_ocr_words", return_value=[]
        ), mock.patch.object(attachment, "authorized_tap") as tap:
            with self.assertRaises(ValueError) as raised:
                attachment.confirm_picker_selection(Path("/selected.png"))
        self.assertEqual(raised.exception.args[0], "PICKER_FOOTER_NOT_FOUND")
        tap.assert_not_called()

    def test_footer_confirmation_does_not_retry_without_composer(self):
        footer_xml = hierarchy(node("Done", bounds="[840,2180][1010,2280]"))
        with mock.patch.object(
            attachment, "capture_ui_hierarchy", return_value=footer_xml
        ), mock.patch.object(
            attachment, "get_foreground_activity", return_value=PICKER_ACTIVITY
        ), mock.patch.object(
            attachment, "get_ocr_words", return_value=[]
        ), mock.patch.object(
            attachment, "authorized_tap", return_value=Path("/still_picker.png")
        ) as tap:
            with self.assertRaises(ValueError) as raised:
                attachment.confirm_picker_selection(Path("/selected.png"))
        self.assertEqual(raised.exception.args[0], "COMPOSER_NOT_ACTIVE")
        tap.assert_called_once()


class ContentEvidenceTests(unittest.TestCase):
    def classify(self, *nodes):
        return content_gates.classify_content_observation(
            content_observation(*nodes),
            caption=CAPTION,
            expected_caption_sha256=CAPTION_SHA,
            expected_destinations=DESTINATIONS,
        )

    def test_exactly_one_exact_candidate_card_is_required(self):
        observation = content_observation(
            *content_card(),
            *content_card(top=862),
        )
        result = content_gates.classify_content_observation(
            observation,
            caption=CAPTION,
            expected_caption_sha256=CAPTION_SHA,
            expected_destinations=DESTINATIONS,
        )
        self.assertEqual(result["status"], content_gates.PUBLISH_RESULT_UNCERTAIN)
        self.assertEqual(result["reason_code"], "AMBIGUOUS_CANDIDATE_MATCH")
        self.assertEqual(result["match_count"], 2)

    def test_published_card_without_destination_evidence_stays_unconfirmed(self):
        result = self.classify(*content_card(include_destinations=False))
        self.assertEqual(result["status"], content_gates.PUBLISHED_UNCONFIRMED)
        self.assertEqual(result["reason_code"], "DESTINATION_ROLE_NOT_VISIBLE")
        for entry in result["destinations"].values():
            self.assertEqual(entry["status"], "UNKNOWN")
            self.assertEqual(entry["reason_code"], "DESTINATION_ROLE_NOT_VISIBLE")

    def test_card_local_destination_evidence_can_verify_destinations(self):
        result = self.classify(*content_card())
        self.assertEqual(result["status"], content_gates.PUBLISHED)
        self.assertTrue(result["destinations_verified"])
        self.assertEqual(result["destination_evidence_mode"], "observational")
        for entry in result["destinations"].values():
            self.assertEqual(entry["status"], "VERIFIED")
            self.assertEqual(entry["source"], "hierarchy")

    def test_bare_destination_identity_is_not_role_evidence(self):
        nodes = content_card(include_destinations=False)
        nodes.extend([
            node("Randomly Wired", bounds="[42,672][420,707]"),
            node("wiredrandomly", bounds="[430,672][900,707]"),
        ])
        result = self.classify(*nodes)
        self.assertEqual(result["status"], content_gates.PUBLISHED_UNCONFIRMED)
        self.assertFalse(result["destinations_verified"])


if __name__ == "__main__":
    unittest.main()
