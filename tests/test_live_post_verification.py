"""Deterministic, device-free tests for read-only post-publish evidence.

Every hierarchy, screenshot path, OCR word list and visual match below is
synthetic or mocked. No device command, launch, capture, publishing action or
record write is performed.
"""

import hashlib
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import quoteattr

from publishing import autox_visual_identity as avi
from publishing import live_post_verification as lpv
from publishing import mbs_identity as ident


CAPTION = "First paragraph line.\n\nSecond paragraph line.\n\nThird paragraph line."
BIG_BOUNDS = [41, 1046, 1039, 2048]
SMALL_BOUNDS = [92, 368, 215, 491]
POST_URL = "https://www.facebook.com/RandomlyWired/posts/1234567890123456"


def _node(text="", desc="", cls="TextView", resource_id="", bounds="[0,0][200,80]",
          selected=False, checked=False):
    attributes = [
        "class=" + quoteattr(cls),
        "text=" + quoteattr(text),
        "content-desc=" + quoteattr(desc),
        "resource-id=" + quoteattr(resource_id),
        "selected=\"true\"" if selected else "selected=\"false\"",
        "checked=\"true\"" if checked else "checked=\"false\"",
        "enabled=\"true\"",
        "bounds=" + quoteattr(bounds),
    ]
    return "<node " + " ".join(attributes) + " />"


def _hierarchy(nodes, extra=""):
    return (
        "<hierarchy package=" + quoteattr(ident.DEFAULT_PACKAGE) + extra + ">"
        + "".join(nodes)
        + "</hierarchy>"
    )


def _identity_nodes():
    return [
        _node("Account: Randomly Wired",
              resource_id="com.facebook.pages.app:id/account_name", selected=True),
        _node("Selected Page: Randomly Wired",
              resource_id="com.facebook.pages.app:id/composer_page",
              selected=True, checked=True),
        _node("Write something...",
              resource_id="com.facebook.pages.app:id/composer_input"),
        _node("Instagram Business: wiredrandomly",
              resource_id="com.facebook.pages.app:id/ig_destination",
              selected=True, checked=True),
        _node("Connected", resource_id="com.facebook.pages.app:id/ig_connection_status"),
        _node("Review post", resource_id="com.facebook.pages.app:id/review_header"),
    ]


def _post_nodes(include_url=True, include_card=True, include_timestamp=True):
    nodes = []
    if include_card:
        nodes.append(_node(CAPTION, cls="android.widget.LinearLayout",
                           resource_id="com.facebook.pages.app:id/post_card",
                           bounds="[40,300][1040,1600]", selected=True))
    if include_url:
        nodes.append(_node(POST_URL))
    nodes.append(_node("", cls="android.widget.ImageView", bounds="[41,1046][1039,2048]"))
    if include_timestamp:
        nodes.append(_node("2 hours ago"))
        nodes.append(_node("Transaction ID: TXN-9876543210"))
    nodes.append(_node("Your post is live"))
    return nodes


def _full_hierarchy(**kwargs):
    return _hierarchy(_identity_nodes() + _post_nodes(**kwargs))


def _observation(xml, *, screenshot="/evidence/shot.png", screenshot_sha="shotsha",
                 hierarchy="/evidence/hierarchy.xml", hierarchy_sha="xmlsha",
                 captured_at=None, words=None):
    return {
        "screenshot": screenshot,
        "screenshot_sha256": screenshot_sha,
        "hierarchy": hierarchy,
        "hierarchy_xml": xml,
        "hierarchy_sha256": hierarchy_sha,
        "captured_at": time.time() if captured_at is None else captured_at,
        "words": [] if words is None else words,
        "activity": "BizComposerEditActivity",
    }


def _verified_match(score=0.98, bounds=None):
    return {
        "status": "PREVIEW_VERIFIED",
        "score": score,
        "bounds": bounds if bounds is not None else BIG_BOUNDS,
        "best": {"score": score, "bounds": bounds if bounds is not None else BIG_BOUNDS},
    }


def _words(*texts):
    return [{"text": text} for text in texts]


def _nodes(xml):
    from post_detector import _parse_hierarchy_nodes
    return _parse_hierarchy_nodes(xml)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


class ConstantsAndSafetyTests(unittest.TestCase):
    def test_required_constants(self):
        self.assertEqual(lpv.EXPECTED_DESTINATIONS, {
            "Facebook Page": "Randomly Wired",
            "Instagram Business": "wiredrandomly",
        })
        self.assertEqual(lpv.DESTINATION_VERIFIED, "VERIFIED")
        self.assertEqual(lpv.DESTINATION_UNKNOWN, "UNKNOWN")
        for pattern in (lpv.POST_ID_RE, lpv.TRANSACTION_RE, lpv.TIMESTAMP_RE):
            self.assertTrue(hasattr(pattern, "search"))
            self.assertTrue(pattern.pattern)

    def test_module_contains_no_device_action_sources(self):
        source = Path(lpv.__file__).read_text(encoding="utf-8")
        for forbidden in (
            "input tap",
            "launch_",
            "publish_candidate",
            "reserve_live_publish",
            "reconcile_reservation",
            "attach_image_with_autox",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)


class CaptureObservationTests(unittest.TestCase):
    def test_copies_and_hashes_evidence_without_touching_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            screenshot = root / "source.png"
            screenshot.write_bytes(b"screen-bytes")
            xml = _hierarchy([_node("Published")])
            words = [{"text": "Published"}]
            with mock.patch.object(avi, "match_preview") as matcher:
                observation = lpv.capture_post_observation(
                    evidence_dir=root,
                    prefix="published",
                    capture_screenshot=lambda: screenshot,
                    capture_hierarchy=lambda: xml,
                    get_words=lambda path: words + [{"text": path}],
                    get_activity=lambda: "SomeActivity",
                    now=lambda: 1234.5,
                )
                matcher.assert_not_called()

            self.assertEqual(set(observation), {
                "screenshot", "screenshot_sha256", "hierarchy", "hierarchy_xml",
                "hierarchy_sha256", "captured_at", "words", "activity",
            })
            self.assertEqual(observation["screenshot"], str(root / "published_screenshot.png"))
            self.assertEqual(observation["hierarchy"], str(root / "published_hierarchy.xml"))
            self.assertEqual(observation["screenshot_sha256"], _sha(b"screen-bytes"))
            self.assertEqual(observation["hierarchy_sha256"], _sha(xml.encode("utf-8")))
            self.assertEqual(observation["captured_at"], 1234.5)
            self.assertEqual(observation["activity"], "SomeActivity")
            self.assertEqual(observation["words"][0], words[0])
            self.assertEqual(observation["words"][1]["text"], observation["screenshot"])
            self.assertEqual((root / "published_screenshot.png").read_bytes(), b"screen-bytes")
            self.assertEqual((root / "published_hierarchy.xml").read_text(), xml)

    def test_capture_failures_return_structured_none_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(avi, "match_preview") as matcher:
                observation = lpv.capture_post_observation(
                    evidence_dir=Path(directory),
                    capture_screenshot=mock.Mock(side_effect=RuntimeError("no device")),
                    capture_hierarchy=mock.Mock(return_value=None),
                    get_words=mock.Mock(side_effect=RuntimeError("no ocr")),
                    get_activity=mock.Mock(side_effect=RuntimeError("no activity")),
                    now=lambda: 7.0,
                )
                matcher.assert_not_called()
            self.assertIsNone(observation["screenshot"])
            self.assertIsNone(observation["screenshot_sha256"])
            self.assertIsNone(observation["hierarchy"])
            self.assertIsNone(observation["hierarchy_xml"])
            self.assertIsNone(observation["hierarchy_sha256"])
            self.assertEqual(observation["words"], [])
            self.assertIsNone(observation["activity"])
            self.assertEqual(observation["captured_at"], 7.0)
            self.assertEqual(len(list(Path(directory).iterdir())), 0)


class DestinationIdentityTests(unittest.TestCase):
    def test_role_labelled_nodes_verify_both_destinations(self):
        xml = _hierarchy(_identity_nodes() + [_node("Your post is live")])
        results = lpv.extract_destination_identity(_nodes(xml),
                                                   _words("Randomly Wired", "wiredrandomly"))
        self.assertEqual(set(results), set(lpv.EXPECTED_DESTINATIONS))
        for platform, expected_name in lpv.EXPECTED_DESTINATIONS.items():
            entry = results[platform]
            self.assertEqual(entry["status"], lpv.DESTINATION_VERIFIED)
            self.assertEqual(entry["observed_name"], expected_name)
            self.assertEqual(entry["source"], "hierarchy+ocr")
            self.assertIsNone(entry["reason_code"])
            self.assertIsInstance(entry["node"], dict)

    def test_combined_header_requires_post_publish_context(self):
        header = _node("Randomly Wired, wiredrandomly")
        with_context = _nodes(_hierarchy([header, _node("Your post is live")]))
        without_context = _nodes(_hierarchy([header, _node("Composer")]))
        results = lpv.extract_destination_identity(with_context)
        self.assertTrue(all(entry["status"] == lpv.DESTINATION_VERIFIED
                            for entry in results.values()))
        results = lpv.extract_destination_identity(without_context)
        self.assertTrue(all(entry["status"] == lpv.DESTINATION_UNKNOWN
                            for entry in results.values()))

    def test_ocr_only_mentions_are_unknown(self):
        results = lpv.extract_destination_identity(
            [], _words("Randomly Wired", "wiredrandomly"))
        for entry in results.values():
            self.assertEqual(entry["status"], lpv.DESTINATION_UNKNOWN)
            self.assertEqual(entry["reason_code"], "OCR_ONLY_EVIDENCE")
            self.assertEqual(entry["source"], "ocr-only")
            self.assertIsNone(entry["node"])

    def test_wrong_role_name_is_mismatch(self):
        nodes = _nodes(_hierarchy([
            _node("Facebook Page: Wrong Page",
                  resource_id="com.facebook.pages.app:id/page_label"),
            _node("Instagram Business: wiredrandomly",
                  resource_id="com.facebook.pages.app:id/ig_destination"),
        ]))
        results = lpv.extract_destination_identity(nodes)
        facebook = results["Facebook Page"]
        self.assertEqual(facebook["status"], lpv.DESTINATION_UNKNOWN)
        self.assertEqual(facebook["reason_code"], "DESTINATION_MISMATCH")
        self.assertEqual(results["Instagram Business"]["status"], lpv.DESTINATION_VERIFIED)


class PostIdentityTests(unittest.TestCase):
    def test_hierarchy_url_is_found(self):
        result = lpv.extract_post_identity(_nodes(_hierarchy([_node(POST_URL)])))
        self.assertEqual(result["status"], "FOUND")
        self.assertEqual(result["source"], "hierarchy")
        self.assertEqual(result["post_id"], "1234567890123456")
        self.assertEqual(result["permalink"], POST_URL)
        self.assertEqual(result["raw"], POST_URL)
        self.assertIsNone(result["reason_code"])

    def test_bare_post_id_in_hierarchy_is_found(self):
        result = lpv.extract_post_identity(
            _nodes(_hierarchy([_node("Post ID: 123456789012345")])))
        self.assertEqual(result["status"], "FOUND")
        self.assertEqual(result["post_id"], "123456789012345")

    def test_ocr_only_post_id_is_unknown(self):
        result = lpv.extract_post_identity([], _words("See " + POST_URL))
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["source"], "ocr")
        self.assertEqual(result["reason_code"], "OCR_ONLY_EVIDENCE")
        self.assertIsNone(result["post_id"])

    def test_unique_post_card_reports_post_id_not_visible(self):
        nodes = [
            {"text": CAPTION, "desc": "", "class": "android.widget.LinearLayout",
             "resource_id": "com.facebook.pages.app:id/post_card",
             "left": 40, "top": 300, "right": 1040, "bottom": 1600},
            {"text": "Your post", "desc": "", "class": "android.widget.TextView",
             "resource_id": "", "left": 40, "top": 240, "right": 300, "bottom": 290},
        ]
        result = lpv.extract_post_identity(nodes)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "POST_ID_NOT_VISIBLE")
        self.assertIsNone(result["post_id"])
        self.assertIsNone(result["source"])


class CaptionTests(unittest.TestCase):
    def test_exact_caption_node(self):
        result = lpv.extract_visible_caption(
            _nodes(_hierarchy([_node(CAPTION)])), CAPTION)
        self.assertEqual(result["status"], "CAPTION_EXACT_MATCH")

    def test_ordered_paragraph_nodes_with_interleaving(self):
        nodes = _nodes(_hierarchy([
            _node(CAPTION.split("\n\n")[0]),
            _node("Like"),
            _node(CAPTION.split("\n\n")[1]),
            _node("", desc="Photo"),
            _node(CAPTION.split("\n\n")[2]),
        ]))
        self.assertEqual(lpv.extract_visible_caption(nodes, CAPTION)["status"],
                         "CAPTION_EXACT_MATCH_PARAGRAPHS")

    def test_wrong_order_truncation_and_ellipsis_fail(self):
        parts = CAPTION.split("\n\n")
        cases = [
            [parts[1], parts[0], parts[2]],
            [parts[0] + "…", parts[1], parts[2]],
            [parts[0], parts[2]],
            [CAPTION.replace("\n\n", " ")],
        ]
        for observed in cases:
            with self.subTest(observed=observed):
                nodes = _nodes(_hierarchy([_node(text) for text in observed]))
                self.assertEqual(lpv.extract_visible_caption(nodes, CAPTION)["status"],
                                 "CAPTION_NOT_EXACTLY_VISIBLE")

    def test_missing_hierarchy_fails_closed(self):
        self.assertEqual(lpv.extract_visible_caption(None, CAPTION)["status"],
                         "CAPTION_HIERARCHY_UNAVAILABLE")
        self.assertEqual(lpv.extract_visible_caption([], CAPTION)["status"],
                         "CAPTION_HIERARCHY_UNAVAILABLE")


class ImageAssociationTests(unittest.TestCase):
    def test_largest_image_bounds_and_exact_match_request(self):
        observation = _observation(_hierarchy([]), screenshot="/tmp/shot.png",
                                   screenshot_sha="abc123", captured_at=111.0)
        nodes = [
            {"text": "", "desc": "", "class": "android.widget.ImageView",
             "left": SMALL_BOUNDS[0], "top": SMALL_BOUNDS[1],
             "right": SMALL_BOUNDS[2], "bottom": SMALL_BOUNDS[3]},
            {"text": "", "desc": "", "class": "android.widget.ImageView",
             "left": BIG_BOUNDS[0], "top": BIG_BOUNDS[1],
             "right": BIG_BOUNDS[2], "bottom": BIG_BOUNDS[3]},
        ]
        with mock.patch.object(avi, "match_preview",
                               return_value=_verified_match()) as matcher:
            result = lpv.extract_image_association(
                observation, nodes, expected_image_path="/tmp/expected.png",
                expected_image_sha256="deadbeef")
        matcher.assert_called_once_with({
            "screenshot": "/tmp/shot.png",
            "screenshot_sha256": "abc123",
            "captured_at": 111.0,
            "preview": {"id": "published-post", "bounds": BIG_BOUNDS},
        }, "/tmp/expected.png", "deadbeef")
        self.assertEqual(result, {
            "status": "MATCHED",
            "reason_code": None,
            "score": 0.98,
            "bounds": BIG_BOUNDS,
            "expected_sha256": "deadbeef",
            "screenshot_sha256": "abc123",
        })

    def test_full_screen_background_is_not_selected_as_post_image(self):
        observation = _observation(_hierarchy([]), screenshot="/tmp/shot.png",
                                   screenshot_sha="abc123", captured_at=111.0)
        background = [0, 255, 1080, 2338]
        thumbnail = [82, 421, 247, 586]
        nodes = [
            {"text": "", "desc": "", "class": "android.widget.ImageView",
             "left": background[0], "top": background[1],
             "right": background[2], "bottom": background[3]},
            {"text": "", "desc": "", "class": "android.widget.ImageView",
             "left": thumbnail[0], "top": thumbnail[1],
             "right": thumbnail[2], "bottom": thumbnail[3]},
            {"text": "", "desc": "", "class": "android.widget.ImageView",
             "left": 535, "top": 281, "right": 576, "bottom": 322},
        ]
        with mock.patch.object(avi, "match_preview",
                               return_value=_verified_match()) as matcher:
            result = lpv.extract_image_association(
                observation, nodes, expected_image_path="/tmp/expected.png",
                expected_image_sha256="deadbeef")
        self.assertEqual(result["bounds"], thumbnail)
        self.assertEqual(matcher.call_args.args[0]["preview"]["bounds"], thumbnail)

    def test_image_bounds_fall_back_to_hierarchy_xml(self):
        xml = _hierarchy([_node("", cls="android.widget.ImageView",
                                bounds="[41,1046][1039,2048]")])
        observation = _observation(xml)
        with mock.patch.object(avi, "match_preview",
                               return_value=_verified_match()) as matcher:
            result = lpv.extract_image_association(
                observation, _nodes(xml), expected_image_path="/tmp/expected.png",
                expected_image_sha256="deadbeef")
        self.assertEqual(result["bounds"], BIG_BOUNDS)
        self.assertEqual(matcher.call_args.args[0]["preview"]["bounds"], BIG_BOUNDS)

    def test_no_match_and_low_score_fail_closed(self):
        observation = _observation(_hierarchy([]))
        nodes = [{"text": "", "class": "android.widget.ImageView",
                  "left": BIG_BOUNDS[0], "top": BIG_BOUNDS[1],
                  "right": BIG_BOUNDS[2], "bottom": BIG_BOUNDS[3]}]
        cases = [
            ({"status": "NO_MATCH", "best": {"score": 0.74}}, "NO_MATCH"),
            ({"status": "PREVIEW_VERIFIED", "score": 0.88}, "IMAGE_SCORE_BELOW_THRESHOLD"),
            ({}, "IMAGE_NOT_VERIFIED"),
        ]
        for match, reason in cases:
            with self.subTest(match=match):
                with mock.patch.object(avi, "match_preview", return_value=match):
                    result = lpv.extract_image_association(
                        observation, nodes, expected_image_path="/tmp/expected.png",
                        expected_image_sha256="deadbeef")
                self.assertEqual(result["status"], "UNKNOWN")
                self.assertEqual(result["reason_code"], reason)

    def test_missing_hashes_skip_matcher(self):
        observation = _observation(_hierarchy([]), screenshot_sha=None)
        nodes = [{"text": "", "class": "android.widget.ImageView",
                  "left": BIG_BOUNDS[0], "top": BIG_BOUNDS[1],
                  "right": BIG_BOUNDS[2], "bottom": BIG_BOUNDS[3]}]
        with mock.patch.object(avi, "match_preview",
                               return_value=_verified_match()) as matcher:
            result = lpv.extract_image_association(
                observation, nodes, expected_image_path="/tmp/expected.png",
                expected_image_sha256="deadbeef")
        matcher.assert_not_called()
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "EVIDENCE_HASH_MISSING")


class TimestampTransactionTests(unittest.TestCase):
    def test_timestamp_hierarchy_then_ocr(self):
        xml = _hierarchy([_node("Posted 2 hours ago")])
        result = lpv.extract_timestamp(_nodes(xml))
        self.assertEqual(result["status"], "FOUND")
        self.assertEqual(result["value"], "2 hours ago")
        self.assertEqual(result["source"], "hierarchy")
        self.assertIsInstance(result["node"], dict)
        ocr = lpv.extract_timestamp([], _words("Seen 4 minutes ago"))
        self.assertEqual(ocr["status"], "FOUND")
        self.assertEqual(ocr["source"], "ocr")
        self.assertIsNone(ocr["node"])

    def test_transaction_hierarchy_then_ocr(self):
        xml = _hierarchy([_node("Transaction ID: TXN-9876543210")])
        result = lpv.extract_transaction(_nodes(xml))
        self.assertEqual(result["status"], "FOUND")
        self.assertEqual(result["id"], "TXN-9876543210")
        self.assertEqual(result["source"], "hierarchy")
        self.assertEqual(result["raw"], "Transaction ID: TXN-9876543210")
        ocr = lpv.extract_transaction([], _words("txn: ABC1234567"))
        self.assertEqual(ocr["status"], "FOUND")
        self.assertEqual(ocr["source"], "ocr")
        self.assertEqual(ocr["id"], "ABC1234567")

    def test_absent_evidence_is_unknown(self):
        self.assertEqual(lpv.extract_timestamp([])["status"], "UNKNOWN")
        self.assertEqual(lpv.extract_transaction([])["status"], "UNKNOWN")


class VerifyPublishedDestinationsTests(unittest.TestCase):
    def _verify(self, xml, *, expected_fingerprint=None, match=None, **obs_kwargs):
        observation = _observation(xml, **obs_kwargs)
        with mock.patch.object(avi, "match_preview",
                               return_value=match or _verified_match()):
            return lpv.verify_published_destinations(
                observation, caption=CAPTION, image_path="/tmp/expected.png",
                image_sha256="deadbeef", expected_fingerprint=expected_fingerprint)

    def test_all_gates_pass(self):
        xml = _full_hierarchy()
        identity = ident.verify_publish_identity([], xml, screen="review")
        self.assertTrue(identity["verified"], identity)
        result = self._verify(xml, expected_fingerprint=identity["fingerprint"])
        self.assertTrue(result["all_verified"])
        self.assertEqual(result["hierarchy_parse"]["status"], "OK")
        self.assertEqual(result["hierarchy_parse"]["node_count"], len(_nodes(xml)))
        for entry in result["destinations"]:
            self.assertEqual(entry["status"], lpv.DESTINATION_VERIFIED)
            self.assertIsNone(entry["reason_code"])
            self.assertEqual(entry["caption"]["status"], "CAPTION_EXACT_MATCH")
            self.assertEqual(entry["image"]["status"], "MATCHED")
            self.assertEqual(entry["post_identity"]["status"], "FOUND")
            self.assertEqual(entry["screen_confirmation"], {
                "observed": True, "source": "hierarchy", "role": "corroboration_only",
            })
            self.assertEqual(set(entry["evidence"]), {
                "screenshot", "screenshot_sha256", "hierarchy", "hierarchy_sha256",
                "captured_at",
            })
            self.assertEqual(entry["evidence"]["screenshot_sha256"], "shotsha")
            self.assertEqual(entry["timestamp"]["value"], "2 hours ago")
            self.assertEqual(entry["transaction"]["id"], "TXN-9876543210")

    def test_post_id_not_visible_with_unique_card_can_still_verify(self):
        xml = _full_hierarchy(include_url=False)
        identity = ident.verify_publish_identity([], xml, screen="review")
        result = self._verify(xml, expected_fingerprint=identity["fingerprint"])
        self.assertTrue(result["all_verified"])
        for entry in result["destinations"]:
            self.assertEqual(entry["status"], lpv.DESTINATION_VERIFIED)
            self.assertIsNone(entry["reason_code"])
            self.assertEqual(entry["post_identity"]["status"], "UNKNOWN")
            self.assertEqual(entry["post_identity"]["reason_code"],
                             "POST_ID_NOT_VISIBLE")

    def test_confirmation_screen_alone_is_never_enough(self):
        xml = _hierarchy([_node("Published successfully"), _node("Your post is live")])
        result = self._verify(xml, expected_fingerprint="mbsid1:irrelevant")
        self.assertFalse(result["all_verified"])
        for entry in result["destinations"]:
            self.assertEqual(entry["status"], lpv.DESTINATION_UNKNOWN)
            self.assertEqual(entry["reason_code"], "CONFIRMATION_ONLY")
            self.assertTrue(entry["screen_confirmation"]["observed"])
            self.assertEqual(entry["screen_confirmation"]["role"], "corroboration_only")

    def test_fingerprint_mismatch_blocks_verification(self):
        xml = _full_hierarchy()
        result = self._verify(xml, expected_fingerprint="mbsid1:wrong")
        self.assertFalse(result["all_verified"])
        for entry in result["destinations"]:
            self.assertEqual(entry["status"], lpv.DESTINATION_UNKNOWN)
            self.assertEqual(entry["reason_code"], "FINGERPRINT_MISMATCH")

    def test_missing_evidence_hash_blocks_verification(self):
        xml = _full_hierarchy()
        result = self._verify(xml, screenshot_sha=None)
        self.assertFalse(result["all_verified"])
        for entry in result["destinations"]:
            self.assertEqual(entry["status"], lpv.DESTINATION_UNKNOWN)
            self.assertEqual(entry["reason_code"], "EVIDENCE_HASH_MISSING")

    def test_image_mismatch_blocks_verification(self):
        xml = _full_hierarchy()
        result = self._verify(xml, match={"status": "NO_MATCH", "score": 0.74})
        self.assertFalse(result["all_verified"])
        for entry in result["destinations"]:
            self.assertEqual(entry["status"], lpv.DESTINATION_UNKNOWN)
            self.assertEqual(entry["reason_code"], "NO_MATCH")

    def test_missing_post_card_blocks_verification(self):
        xml = _full_hierarchy(include_card=False, include_url=False)
        identity = ident.verify_publish_identity([], xml, screen="review")
        result = self._verify(xml, expected_fingerprint=identity["fingerprint"])
        self.assertFalse(result["all_verified"])
        for entry in result["destinations"]:
            self.assertEqual(entry["status"], lpv.DESTINATION_UNKNOWN)
            self.assertEqual(entry["reason_code"], "POST_CARD_NOT_ASSOCIATED")

    def test_timestamp_and_transaction_are_not_required(self):
        xml = _full_hierarchy(include_timestamp=False)
        identity = ident.verify_publish_identity([], xml, screen="review")
        result = self._verify(xml, expected_fingerprint=identity["fingerprint"])
        self.assertTrue(result["all_verified"])
        for entry in result["destinations"]:
            self.assertEqual(entry["timestamp"]["status"], "UNKNOWN")
            self.assertEqual(entry["transaction"]["status"], "UNKNOWN")

    def test_unavailable_and_unreadable_hierarchy_report(self):
        unavailable = self._verify(None)
        self.assertEqual(unavailable["hierarchy_parse"],
                         {"status": "UNAVAILABLE", "node_count": 0})
        unreadable = self._verify("<hierarchy><node")
        self.assertEqual(unreadable["hierarchy_parse"],
                         {"status": "UNREADABLE", "node_count": 0})
        for result in (unavailable, unreadable):
            self.assertFalse(result["all_verified"])


if __name__ == "__main__":
    unittest.main()
