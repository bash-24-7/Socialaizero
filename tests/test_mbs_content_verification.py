"""Device-free tests for MBS Content-section post-publication status checks.

The publisher must decide the result from the refreshed Content section
alone. Every hierarchy below is synthetic and all device actions are injected.
"""

import hashlib
import unittest
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import quoteattr

from publishing import mbs_content_verification as content_gates
from publishing import meta_business_suite_attachment as attachment
from publishing import meta_business_suite_publisher as publisher


CAPTION = (
    "OpenAI recently reported that its GPT-6 family of models can design new "
    "protein structures and amino-acid sequences using reasoning."
)
OLD_CAPTION = "Randomly Wired updated their profile picture."
CAPTION_SHA = hashlib.sha256(CAPTION.encode("utf-8")).hexdigest()
DESTINATIONS = ["Randomly Wired", "wiredrandomly"]


def _node(text="", desc="", cls="android.widget.TextView", bounds="[0,0][200,80]",
          selected=False, checked=False, resource_id=""):
    attributes = [
        "class=" + quoteattr(cls),
        "text=" + quoteattr(text),
        "content-desc=" + quoteattr(desc),
        "resource-id=" + quoteattr(resource_id),
        "selected=\"true\"" if selected else "selected=\"false\"",
        "checked=\"true\"" if checked else "checked=\"false\"",
        "enabled=\"true\"",
        "clickable=\"true\"",
        "bounds=" + quoteattr(bounds),
        "package=\"com.facebook.pages.app\"",
    ]
    return "<node " + " ".join(attributes) + " />"


def _hierarchy(*nodes):
    return "<hierarchy rotation=\"0\">" + "".join(nodes) + "</hierarchy>"


def _content_nodes(caption=CAPTION, status="Published", card_count=1,
                   status_on_card=False, include_status=True,
                   include_destinations=True):
    nodes = [
        _node("Content", bounds="[144,134][686,220]"),
        _node("Posts", desc="Posts", bounds="[41,255][181,368]"),
        _node("Content", desc="Content", bounds="[254,2204][402,2338]"),
    ]
    if include_status:
        nodes.append(
            _node(status, desc=status, bounds="[82,424][266,477]")
        )
    for index in range(card_count):
        top = 562 + index * 300
        nodes.append(_node(
            caption,
            desc=caption,
            bounds=f"[237,{top}][935,{top + 100}]",
            resource_id="com.facebook.pages.app:id/post_text",
        ))
        if status_on_card:
            nodes.append(_node(
                status, bounds=f"[42,{top + 110}][220,{top + 150}]"
            ))
        if include_destinations:
            nodes.extend([
                _node(
                    "Facebook Page: Randomly Wired",
                    bounds=f"[42,{top + 160}][420,{top + 195}]",
                ),
                _node(
                    "Instagram Business: wiredrandomly",
                    bounds=f"[430,{top + 160}][900,{top + 195}]",
                ),
            ])
    return nodes


def _observation(xml, activity="BizAppRootActivity"):
    return {
        "screenshot": "/content.png",
        "screenshot_sha256": "shot",
        "hierarchy": "/content.xml",
        "hierarchy_xml": xml,
        "hierarchy_sha256": "xml",
        "captured_at": 1795930558.0,
        "words": [],
        "activity": activity,
    }


def _published_observation(**kwargs):
    return _observation(_hierarchy(*_content_nodes(**kwargs)))


def _classify(observation):
    return content_gates.classify_content_observation(
        observation,
        caption=CAPTION,
        expected_caption_sha256=CAPTION_SHA,
        expected_destinations=DESTINATIONS,
    )


class ContentStatusClassificationTests(unittest.TestCase):
    def test_constants_match_existing_project_vocabulary(self):
        self.assertEqual(content_gates.PUBLISHED, "PUBLISHED")
        self.assertEqual(content_gates.SCHEDULED, "SCHEDULED")
        self.assertEqual(content_gates.NOT_PUBLISHED, "NOT_PUBLISHED")
        self.assertEqual(content_gates.FAILED, "FAILED")
        self.assertEqual(content_gates.NOT_VISIBLE_UNCONFIRMED, "NOT_VISIBLE_UNCONFIRMED")
        self.assertEqual(
            content_gates.PUBLISH_RESULT_UNCERTAIN, "PUBLISH_RESULT_UNCERTAIN"
        )

    def test_exact_candidate_card_with_published_status(self):
        result = _classify(_published_observation(status_on_card=True))
        self.assertEqual(result["status"], content_gates.PUBLISHED)
        self.assertEqual(result["match_count"], 1)
        self.assertEqual(result["status_source"], "card")

    def test_published_status_from_content_tab_is_enough(self):
        result = _classify(_published_observation())
        self.assertEqual(result["status"], content_gates.PUBLISHED)
        self.assertEqual(result["status_source"], "content_tab")

    def test_scheduled_card_returns_scheduled(self):
        result = _classify(_published_observation(status="Scheduled"))
        self.assertEqual(result["status"], content_gates.SCHEDULED)

    def test_draft_card_does_not_return_published(self):
        result = _classify(_published_observation(status="Drafts"))
        self.assertEqual(result["status"], content_gates.NOT_PUBLISHED)
        self.assertNotEqual(result["status"], content_gates.PUBLISHED)

    def test_failed_card_returns_failed(self):
        result = _classify(_published_observation(status="Failed"))
        self.assertEqual(result["status"], content_gates.FAILED)

    def test_missing_candidate_card_is_not_visible_unconfirmed(self):
        observation = _observation(_hierarchy(*_content_nodes(caption=OLD_CAPTION)))
        result = _classify(observation)
        self.assertEqual(result["status"], content_gates.NOT_VISIBLE_UNCONFIRMED)
        self.assertEqual(result["reason_code"], "CANDIDATE_CARD_NOT_FOUND")

    def test_ambiguous_cards_fail_closed(self):
        result = _classify(_published_observation(card_count=3))
        self.assertEqual(result["status"], content_gates.PUBLISH_RESULT_UNCERTAIN)
        self.assertEqual(result["reason_code"], "AMBIGUOUS_CANDIDATE_MATCH")

    def test_two_exact_caption_cards_are_ambiguous(self):
        result = _classify(_published_observation(card_count=2))
        self.assertEqual(result["status"], content_gates.PUBLISH_RESULT_UNCERTAIN)
        self.assertEqual(result["reason_code"], "AMBIGUOUS_CANDIDATE_MATCH")
        self.assertEqual(result["match_count"], 2)

    def test_unreadable_status_fails_closed(self):
        result = _classify(_published_observation(include_status=False))
        self.assertEqual(result["status"], content_gates.PUBLISH_RESULT_UNCERTAIN)
        self.assertEqual(result["reason_code"], "STATUS_UNREADABLE")

    def test_conflicting_card_statuses_fail_closed(self):
        nodes = _content_nodes(status="Published", card_count=1, status_on_card=True)
        nodes.append(_node("Failed", bounds="[42,700][220,740]"))
        observation = _observation(_hierarchy(*nodes))
        result = _classify(observation)
        self.assertEqual(result["status"], content_gates.PUBLISH_RESULT_UNCERTAIN)
        self.assertEqual(result["reason_code"], "CONFLICTING_CARD_STATUS")

    def test_ocr_only_destination_text_is_not_verification_evidence(self):
        observation = _observation(_hierarchy(*_content_nodes(
            include_destinations=False
        )))
        observation["words"] = [
            {"text": "Facebook Page: Randomly Wired"},
            {"text": "Instagram Business: wiredrandomly"},
        ]
        result = _classify(observation)
        self.assertEqual(result["status"], content_gates.PUBLISHED_UNCONFIRMED)
        self.assertFalse(result["destinations_verified"])
        self.assertEqual(result["destination_evidence_mode"], "observational")

    def test_candidate_mapping_mismatch_fails_closed(self):
        result = content_gates.classify_content_observation(
            _published_observation(),
            caption=CAPTION,
            expected_caption_sha256="wrong-sha",
            expected_destinations=DESTINATIONS,
        )
        self.assertEqual(result["status"], content_gates.PUBLISH_RESULT_UNCERTAIN)
        self.assertEqual(result["reason_code"], "CANDIDATE_MAPPING_MISMATCH")

    def test_no_image_post_id_or_permalink_is_required(self):
        result = _classify(_published_observation())
        self.assertEqual(result["status"], content_gates.PUBLISHED)
        self.assertNotIn("image", result)
        self.assertNotIn("post_reference", result)


class ContentRefreshConfigurationTests(unittest.TestCase):
    def test_refresh_window_is_short_bounded_and_configurable(self):
        self.assertEqual(publisher.content_status_timing({}), (12.0, 2.0))
        self.assertEqual(
            publisher.content_status_timing({
                "MBS_CONTENT_STATUS_TIMEOUT_SECONDS": "7.5",
                "MBS_CONTENT_STATUS_INTERVAL_SECONDS": "0.5",
            }),
            (7.5, 0.5),
        )
        timeout, interval = publisher.content_status_timing({
            "MBS_CONTENT_STATUS_TIMEOUT_SECONDS": "9999",
            "MBS_CONTENT_STATUS_INTERVAL_SECONDS": "-1",
        })
        self.assertEqual(timeout, 60.0)
        self.assertEqual(interval, 0.25)


class ContentSectionDriverTests(unittest.TestCase):
    def _verify(self, captures, *, monotonic=None, **kwargs):
        sequence = list(captures)
        capture = mock.MagicMock(side_effect=lambda prefix: sequence.pop(0))
        refresh = mock.MagicMock()
        tap = mock.MagicMock()
        sleep = mock.MagicMock()
        clock = monotonic or mock.MagicMock(side_effect=[0.0, 0.0, 1.0, 1.0, 2.0])
        result = content_gates.verify_publication_in_content_section(
            "cand_test",
            caption=CAPTION,
            expected_caption_sha256=CAPTION_SHA,
            expected_destinations=DESTINATIONS,
            evidence_dir=Path("/evidence"),
            timeout=10.0,
            interval=1.0,
            max_attempts=2,
            capture=capture,
            refresh=refresh,
            tap=tap,
            sleep=sleep,
            monotonic=clock,
            **kwargs,
        )
        return result, capture, refresh, tap, sleep

    def test_content_section_is_refreshed_after_single_submission(self):
        observation = _published_observation()
        result, capture, refresh, tap, sleep = self._verify(
            [observation, observation]
        )
        self.assertEqual(result["status"], content_gates.PUBLISHED)
        refresh.assert_called_once_with()
        tap.assert_not_called()
        self.assertIn(mock.call(1.0), sleep.call_args_list)
        self.assertTrue(capture.call_args.kwargs["prefix"].startswith("content_status_"))

    def test_already_visible_content_section_is_still_refreshed(self):
        observation = _published_observation()
        result, _capture, refresh, tap, _sleep = self._verify(
            [observation, observation]
        )
        self.assertEqual(result["status"], content_gates.PUBLISHED)
        self.assertEqual(result["navigation_taps"], [])
        refresh.assert_called_once_with()
        tap.assert_not_called()

    def test_navigates_to_content_section_when_not_visible(self):
        home = _observation(_hierarchy(
            _node("Home", desc="Home", bounds="[41,2215][189,2328]"),
            _node("Content", desc="Content", bounds="[254,2204][402,2338]"),
            _node("Create", desc="Create post", bounds="[841,121][1049,234]"),
        ))
        result, _capture, refresh, tap, _sleep = self._verify(
            [home, _published_observation(), _published_observation()]
        )
        self.assertEqual(result["status"], content_gates.PUBLISHED)
        # The only tap is the exact bottom Content tab, scoped by intent,
        # label, expected screen, and hierarchy control evidence.
        tap.assert_called_once()
        call = tap.call_args
        self.assertEqual(
            call.kwargs["intent"], attachment.ACTION_CONTENT_NAVIGATION
        )
        self.assertEqual(call.kwargs["label"], "Content")
        self.assertEqual(
            call.kwargs["screen"], attachment.SCREEN_POST_PUBLICATION
        )
        self.assertEqual(call.kwargs["control"]["center_x"], 328)
        self.assertEqual(call.kwargs["control"]["center_y"], 2271)
        refresh.assert_called_once_with()
        self.assertEqual(len(result["navigation_taps"]), 1)

    def test_content_navigation_is_never_retried_blindly(self):
        home = _observation(_hierarchy(
            _node("Home", desc="Home", bounds="[41,2215][189,2328]"),
            _node("Content", desc="Content", bounds="[254,2204][402,2338]"),
        ))
        result, _capture, refresh, tap, _sleep = self._verify([home, home])
        self.assertEqual(result["status"], content_gates.NOT_VISIBLE_UNCONFIRMED)
        self.assertEqual(result["reason_code"], "CONTENT_NAVIGATION_UNCONFIRMED")
        tap.assert_called_once()
        refresh.assert_not_called()

    def test_missing_card_after_bounded_refresh_is_unconfirmed(self):
        old = _observation(_hierarchy(*_content_nodes(caption=OLD_CAPTION)))
        result, _capture, refresh, _tap, _sleep = self._verify([old, old, old, old])
        self.assertEqual(result["status"], content_gates.NOT_VISIBLE_UNCONFIRMED)
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(refresh.call_count, 2)

    def test_ambiguous_content_card_does_not_repeat_refresh(self):
        observation = _published_observation(card_count=3)
        result, _capture, refresh, _tap, _sleep = self._verify(
            [observation, observation]
        )
        self.assertEqual(result["status"], content_gates.PUBLISH_RESULT_UNCERTAIN)
        refresh.assert_called_once_with()

    def test_content_library_screen_is_not_a_publish_timeout(self):
        observation = _published_observation()
        result, _capture, refresh, _tap, _sleep = self._verify(
            [observation, observation]
        )
        self.assertEqual(result["status"], content_gates.PUBLISHED)
        self.assertNotIn("error_code", result)
        self.assertEqual(result["activity"], "BizAppRootActivity")

    def test_no_second_publish_tap_or_extra_verification_screens(self):
        observation = _published_observation()
        result, capture, refresh, tap, _sleep = self._verify(
            [observation, observation]
        )
        self.assertEqual(result["status"], content_gates.PUBLISHED)
        self.assertNotIn((900, 2200), [tuple(call.args) for call in tap.call_args_list])
        self.assertEqual(capture.call_count, 2)
        for call in capture.call_args_list:
            self.assertTrue(call.kwargs["prefix"].startswith("content_"))

    def test_default_refresh_uses_the_guarded_swipe_path(self):
        with mock.patch.object(
            content_gates.dry_run_guard, "assert_publish_action_allowed"
        ) as guard, mock.patch.object(
            content_gates.android_control, "swipe_screen"
        ) as swipe, mock.patch.object(content_gates.time, "sleep") as sleep:
            content_gates._default_refresh()
        guard.assert_called_once_with(action="content_refresh")
        swipe.assert_called_once_with(540, 700, 540, 1550, 500)
        sleep.assert_called_once_with(0.6)

    def test_module_does_not_perform_unrelated_post_publication_checks(self):
        source = Path(content_gates.__file__).read_text(encoding="utf-8")
        for forbidden in (
            "verify_published_destinations",
            "business_assets",
            "media_viewer",
            "extract_image_association",
            "extract_post_identity",
            "permalink",
            "thumbnail",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
