"""Hierarchy-based X post extraction, validation, and dedup (Parts C4/D).

Fixtures are modeled on real device hierarchy evidence captured
2026-11-23 (output/audit_2026-11-23/device_evidence/): X renders posts
as display-name + @handle + "· age" header rows, full-text body nodes,
and Reply/Repost/Like/Impressions content-desc engagement rows.

No device actions; pure parsing/validation tests.
"""

import unittest

import post_detector as pd


def node(text="", desc="", bounds="[0,0][1080,100]", clickable=False,
         selected=False, cls="android.view.View"):
    return (
        f'<node index="0" text="{text}" resource-id="" class="{cls}" '
        f'package="com.twitter.android" content-desc="{desc}" '
        f'checkable="false" checked="false" clickable="{str(clickable).lower()}" '
        f'enabled="true" focusable="false" focused="false" scrollable="false" '
        f'long-clickable="false" password="false" selected="{str(selected).lower()}" '
        f'bounds="{bounds}" />'
    )


def wrap(inner):
    return (
        "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
        '<hierarchy rotation="0">' + inner + "</hierarchy>"
    )


def post_block(name, handle, age, text, top, body_bottom,
               replies="1", reposts="2", likes="3", views="4",
               media=None, ad=False, show_more=False):
    """One post modeled on the real X hierarchy layout."""
    header_bottom = top + 49
    parts = [
        node(desc=name, bounds=f"[22,{top}][145,{top+123}]", clickable=True),
        node(text=name, bounds=f"[165,{top}][400,{header_bottom}]"),
        node(text=handle, bounds=f"[410,{top}][600,{header_bottom}]"),
        node(text=f"· {age}", bounds=f"[610,{top}][700,{header_bottom}]"),
        node(desc="Post options", bounds=f"[967,{top}][1080,{top+123}]",
             clickable=True),
    ]
    if ad:
        parts.append(node(text="Ad", bounds=f"[165,{header_bottom}][220,{header_bottom+40}]"))
    body_top = header_bottom + 5
    parts.append(node(text=text, bounds=f"[165,{body_top}][1049,{body_bottom}]"))
    if show_more:
        parts.append(node(text="Show more", bounds=f"[165,{body_bottom}][350,{body_bottom+45}]"))
    if media:
        parts.append(node(desc=media, bounds=f"[165,{body_bottom+5}][1049,{body_bottom+400}]"))
    eng_top = body_bottom + (405 if media else 50)
    for label, count, left in (
        ("Reply", replies, 164), ("Repost", reposts, 350),
        ("Like", likes, 536), ("Impressions", views, 722),
    ):
        parts.append(node(desc=label, bounds=f"[{left},{eng_top}][{left+47},{eng_top+47}]"))
        parts.append(node(text=count, bounds=f"[{left+57},{eng_top+2}][{left+110},{eng_top+45}]"))
    return "".join(parts), eng_top + 47


class HierarchyExtractionTests(unittest.TestCase):
    def test_two_posts_keep_separate_authors_text_and_engagement(self):
        block_a, end_a = post_block(
            "Alice", "@alice", "3h", "New AI model released today", 100, 300,
            replies="10", reposts="20", likes="30", views="40",
        )
        block_b, end_b = post_block(
            "Bob", "@bob", "5m", "Chip benchmark results are out", end_a + 30,
            end_a + 230, replies="1", reposts="2", likes="3", views="4",
        )
        posts = pd.extract_posts_from_hierarchy(wrap(block_a + block_b))
        self.assertEqual(len(posts), 2)
        a, b = posts
        self.assertEqual(a["author_handle"], "@alice")
        self.assertEqual(a["author_name"], "Alice")
        self.assertEqual(a["timestamp_display"], "· 3h")
        self.assertEqual(a["text"], "New AI model released today")
        self.assertEqual(b["author_handle"], "@bob")
        self.assertEqual(b["text"], "Chip benchmark results are out")
        self.assertEqual(a["engagement"]["likes"]["value"], "30")
        self.assertEqual(a["engagement"]["likes"]["source"], "hierarchy")
        self.assertEqual(b["engagement"]["replies"]["value"], "1")
        self.assertEqual(a["extraction_source"], "hierarchy")

    def test_media_indicator_detected(self):
        block, _ = post_block("A", "@a", "1h", "Watch this", 100, 200,
                              media="Video")
        posts = pd.extract_posts_from_hierarchy(wrap(block))
        self.assertEqual(posts[0]["media_type"], "video")

    def test_ad_marker_flags_post(self):
        block, _ = post_block("Brand", "@brand", "1h", "Buy now", 100, 200,
                              ad=True)
        posts = pd.extract_posts_from_hierarchy(wrap(block))
        self.assertTrue(posts[0]["is_ad"])

    def test_show_more_marks_truncated_and_locates_control(self):
        block, _ = post_block("A", "@a", "1h", "Long post text", 100, 300,
                              show_more=True)
        posts = pd.extract_posts_from_hierarchy(wrap(block))
        self.assertEqual(posts[0]["completeness"], "TRUNCATED")
        self.assertIsNotNone(posts[0]["show_more"])
        self.assertEqual(posts[0]["show_more"]["text"], "Show more")

    def test_view_more_is_not_an_expansion_control(self):
        block, _ = post_block("A", "@a", "1h", "Text View more", 100, 300)
        xml = wrap(block).replace(
            'text="Text View more"', 'text="Text View more"'
        )
        posts = pd.extract_posts_from_hierarchy(xml)
        self.assertIsNone(posts[0]["show_more"])
        self.assertIn("View more", posts[0]["text"])

    def test_inline_trailing_show_more_is_stripped_and_marks_truncated(self):
        """Real device evidence (2026-11-23, Redmi Note 9S).

        X sometimes renders the truncation control INSIDE the post's
        single text node: "...packed with robotics resources for anyone
        interested in getting hands-on. Show more". Without this rule the
        control text leaked into the post text and the post was reported
        COMPLETE, so a truncated post passed validation as a full post.
        """
        block, _ = post_block(
            "A", "@a", "1h", "Body text ending here. Show more", 100, 300
        )
        posts = pd.extract_posts_from_hierarchy(wrap(block))
        record = posts[0]
        self.assertEqual(record["text"], "Body text ending here.")
        self.assertEqual(record["completeness"], "TRUNCATED")

        marker = record["show_more"]
        self.assertIsNotNone(marker)
        self.assertEqual(marker["text"], "Show more")
        # An inline control has no sub-node bounds in the hierarchy, so it
        # must never be tap-ready: the expansion path requires center
        # coordinates and must fail closed.
        self.assertNotIn("left", marker)
        self.assertNotIn("center_x", marker)

        validation = pd.validate_post_record(
            {**record, "hierarchy_evidence": "evidence.xml"}
        )
        self.assertEqual(validation["validation_status"], "NEEDS_REVIEW")
        self.assertIn("TRUNCATED_POST", validation["rejection_reasons"])

    def test_inline_trailing_show_more_is_case_insensitive(self):
        block, _ = post_block(
            "A", "@a", "1h", "Release notes end here. show more", 100, 300
        )
        record = pd.extract_posts_from_hierarchy(wrap(block))[0]
        self.assertEqual(record["text"], "Release notes end here.")
        self.assertEqual(record["completeness"], "TRUNCATED")

    def test_inline_show_more_mid_sentence_is_content_not_control(self):
        block, _ = post_block(
            "A", "@a", "1h", "Show more details about the release below", 100, 300
        )
        record = pd.extract_posts_from_hierarchy(wrap(block))[0]
        self.assertEqual(
            record["text"], "Show more details about the release below"
        )
        self.assertIsNone(record["show_more"])
        self.assertEqual(record["completeness"], "COMPLETE")

    def test_inline_view_more_stays_in_text_and_is_not_a_control(self):
        block, _ = post_block(
            "A", "@a", "1h", "Body text ends with View more", 100, 300
        )
        record = pd.extract_posts_from_hierarchy(wrap(block))[0]
        self.assertIn("View more", record["text"])
        self.assertIsNone(record["show_more"])
        self.assertEqual(record["completeness"], "COMPLETE")

    def test_cropped_bottom_post_marked_incomplete(self):
        block, _ = post_block("A", "@a", "1h", "Cut off text", 2200, 2399)
        posts = pd.extract_posts_from_hierarchy(wrap(block))
        self.assertEqual(posts[0]["completeness"], "INCOMPLETE")

    def test_cropped_top_post_marked_incomplete(self):
        # Header above the usable content area: partial post.
        block, _ = post_block("A", "@a", "1h", "Partial", 20, 200)
        posts = pd.extract_posts_from_hierarchy(wrap(block))
        self.assertEqual(posts[0]["completeness"], "INCOMPLETE")

    def test_missing_metadata_is_null_not_invented(self):
        xml = wrap(
            node(text="@solo", bounds="[165,100][300,149]")
            + node(text="· 2h", bounds="[310,100][400,149]")
            + node(text="Some text", bounds="[165,154][1049,250]")
        )
        posts = pd.extract_posts_from_hierarchy(xml)
        self.assertEqual(len(posts), 1)
        self.assertIsNone(posts[0]["author_name"])
        self.assertIsNone(posts[0]["engagement"]["likes"]["value"])
        self.assertEqual(posts[0]["engagement"]["likes"]["status"], "unavailable")

    def test_quoted_post_kept_separate(self):
        # Outer commentary, then an inner quoted header + text inside the
        # same post region (real X quote layout).
        outer, end_outer = post_block(
            "Outer", "@outer", "1h", "Look at this", 100, 250,
        )
        inner_header = (
            node(text="Inner", bounds="[200,300][400,349]")
            + node(text="@inner", bounds="[410,300][600,349]")
            + node(text="· 2d", bounds="[610,300][700,349]")
            + node(text="Quoted body text", bounds="[200,354][1000,450]")
        )
        posts = pd.extract_posts_from_hierarchy(wrap(outer + inner_header))
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["author_handle"], "@outer")
        self.assertEqual(posts[0]["text"], "Look at this")
        self.assertIsNotNone(posts[0]["quoted_post"])
        self.assertEqual(posts[0]["quoted_post"]["author_handle"], "@inner")
        self.assertEqual(posts[0]["quoted_post"]["text"], "Quoted body text")
        self.assertNotIn("Quoted body", posts[0]["text"])

    def test_empty_hierarchy_returns_no_posts(self):
        self.assertEqual(pd.extract_posts_from_hierarchy(wrap("")), [])

    def test_malformed_hierarchy_returns_no_posts(self):
        self.assertEqual(pd.extract_posts_from_hierarchy("not xml"), [])


class FingerprintTests(unittest.TestCase):
    def test_fingerprint_stable_across_case_and_whitespace(self):
        a = {"author_handle": "@Alice", "text": "New  AI model\nreleased"}
        b = {"author_handle": "@alice", "text": "new ai model released"}
        self.assertEqual(pd.post_fingerprint(a), pd.post_fingerprint(b))

    def test_different_posts_have_different_fingerprints(self):
        a = {"author_handle": "@alice", "text": "Post one"}
        b = {"author_handle": "@alice", "text": "Post two"}
        self.assertNotEqual(pd.post_fingerprint(a), pd.post_fingerprint(b))

    def test_status_id_preferred_when_available(self):
        a = {"status_id": "123", "author_handle": "@a", "text": "x"}
        b = {"status_id": "123", "author_handle": "@b", "text": "y"}
        self.assertEqual(pd.post_fingerprint(a), pd.post_fingerprint(b))

    def test_fingerprint_uses_name_when_handle_missing(self):
        a = {"author_name": "Alice", "text": "Hello"}
        b = {"author_name": "alice", "text": "hello"}
        self.assertEqual(pd.post_fingerprint(a), pd.post_fingerprint(b))


class CaptureCompletenessTests(unittest.TestCase):
    def _post(self, **overrides):
        post = {
            "author": "Google DeepMind @GoogleDeepMind",
            "author_handle": "@GoogleDeepMind",
            "text": "Quantum computers could transform chemistry if the algorithms are efficient enough.",
            "completeness": "TRUNCATED",
            "author_association": "trusted",
            "extraction_source": "hierarchy",
            "screen_region": {"top": 2336, "bottom": 2400},
        }
        post.update(overrides)
        return post

    def _capture(self, **overrides):
        capture = {
            "capture_status": "CAPTURE_COMPLETE_MULTISCREEN",
            "stitch_status": "STITCH_VERIFIED",
            "status": "STITCH_VERIFIED",
            "end_reason": "no_further_content",
            "coverage": {"beginning": True, "end": True},
            "review_reasons": [],
            "text": "Quantum computers could transform chemistry if the algorithms are efficient enough. Full conclusion here.",
            "originals": ["original_00.png", "original_01.png"],
            "hashes": {"original_00.png": "a" * 64},
            "stitched_path": "stitched.png",
        }
        capture.update(overrides)
        return capture

    def test_verified_multiscreen_capture_promotes_completeness(self):
        out = pd.promote_capture_completeness(self._post(), self._capture())
        self.assertEqual(out["completeness"], "COMPLETE")
        self.assertEqual(out["capture_status"], "CAPTURE_COMPLETE_MULTISCREEN")
        self.assertEqual(out["stitch_status"], "STITCH_VERIFIED")
        self.assertEqual(out["text"], self._capture()["text"])

    def test_max_screens_capture_is_never_promoted(self):
        out = pd.promote_capture_completeness(
            self._post(),
            self._capture(
                status="TRUNCATED",
                end_reason="max_screens",
                coverage={"beginning": True, "end": False},
            ),
        )
        self.assertEqual(out["completeness"], "TRUNCATED")

    def test_contaminated_capture_is_never_promoted(self):
        out = pd.promote_capture_completeness(
            self._post(),
            self._capture(
                status="NEEDS_REVIEW",
                review_reasons=[
                    "adjacent-post contamination: @other, @another"
                ],
            ),
        )
        self.assertEqual(out["completeness"], "TRUNCATED")

    def test_missing_end_coverage_is_never_promoted(self):
        out = pd.promote_capture_completeness(
            self._post(),
            self._capture(coverage={"beginning": True, "end": False}),
        )
        self.assertEqual(out["completeness"], "TRUNCATED")

    def test_interrupted_capture_is_never_promoted(self):
        out = pd.promote_capture_completeness(
            self._post(),
            self._capture(
                status="CAPTURE_IN_PROGRESS",
                end_reason="interrupted",
                coverage={"beginning": True, "end": False},
            ),
        )
        self.assertEqual(out["completeness"], "TRUNCATED")

    def test_unverified_stitch_keeps_truncated(self):
        out = pd.promote_capture_completeness(
            self._post(),
            self._capture(stitch_status="STITCH_UNVERIFIED"),
        )
        self.assertEqual(out["completeness"], "TRUNCATED")
        self.assertEqual(out["stitch_status"], "STITCH_UNVERIFIED")

    def test_uncertain_author_is_never_promoted(self):
        out = pd.promote_capture_completeness(
            self._post(author_association="uncertain"), self._capture()
        )
        self.assertEqual(out["completeness"], "TRUNCATED")
        self.assertEqual(out["author_association"], "uncertain")

    def test_corrupted_ocr_author_is_never_promoted(self):
        post = self._post(
            extraction_source="ocr_fallback",
            author="Google DeepMind #% @GoogleD... - 3h (I",
            author_association="uncertain",
        )
        out = pd.promote_capture_completeness(post, self._capture())
        self.assertEqual(out["completeness"], "TRUNCATED")
        self.assertEqual(out["author_association"], "uncertain")


class ValidationGateTests(unittest.TestCase):
    def _valid(self):
        return {
            "author_handle": "@alice",
            "author_name": "Alice",
            "text": "A new AI model was released with benchmark results.",
            "timestamp_display": "· 3h",
            "completeness": "COMPLETE",
            "extraction_source": "hierarchy",
            "is_ad": False,
            "is_likely_spam": False,
            "engagement": {},
            "screen_region": {"top": 100, "bottom": 400},
            "screenshot_sha256": "a" * 64,
        }

    def test_valid_record_passes(self):
        result = pd.validate_post_record(self._valid(), topic_terms=["ai", "model"])
        self.assertEqual(result["validation_status"], "VALID")
        self.assertEqual(result["rejection_reasons"], [])

    def test_ad_rejected(self):
        record = self._valid()
        record["is_ad"] = True
        result = pd.validate_post_record(record, topic_terms=["ai"])
        self.assertEqual(result["validation_status"], "REJECTED")
        self.assertIn("PROMOTED_AD", result["rejection_reasons"])

    def test_incomplete_rejected(self):
        record = self._valid()
        record["completeness"] = "INCOMPLETE"
        result = pd.validate_post_record(record, topic_terms=["ai"])
        self.assertEqual(result["validation_status"], "REJECTED")
        self.assertIn("INCOMPLETE_POST", result["rejection_reasons"])

    def test_truncated_needs_review_not_promoted(self):
        record = self._valid()
        record["completeness"] = "TRUNCATED"
        result = pd.validate_post_record(record, topic_terms=["ai"])
        self.assertEqual(result["validation_status"], "NEEDS_REVIEW")
        self.assertIn("TRUNCATED_POST", result["rejection_reasons"])

    def test_irrelevant_rejected(self):
        record = self._valid()
        record["text"] = "Celebrity gossip about a movie star"
        result = pd.validate_post_record(record, topic_terms=["ai", "model"])
        self.assertEqual(result["validation_status"], "REJECTED")
        self.assertIn("NOT_RELEVANT_TO_TOPIC", result["rejection_reasons"])

    def test_missing_text_rejected(self):
        record = self._valid()
        record["text"] = ""
        result = pd.validate_post_record(record, topic_terms=["ai"])
        self.assertEqual(result["validation_status"], "REJECTED")
        self.assertIn("NO_TEXT", result["rejection_reasons"])

    def test_missing_boundary_rejected(self):
        record = self._valid()
        record["screen_region"] = None
        result = pd.validate_post_record(record, topic_terms=["ai"])
        self.assertEqual(result["validation_status"], "REJECTED")
        self.assertIn("NO_POST_BOUNDARY", result["rejection_reasons"])

    def test_missing_evidence_rejected(self):
        record = self._valid()
        record["screenshot_sha256"] = None
        result = pd.validate_post_record(record, topic_terms=["ai"])
        self.assertEqual(result["validation_status"], "REJECTED")
        self.assertIn("NO_SOURCE_EVIDENCE", result["rejection_reasons"])

    def test_untrustworthy_author_association_needs_review(self):
        record = self._valid()
        record["author_association"] = "uncertain"
        result = pd.validate_post_record(record, topic_terms=["ai"])
        self.assertEqual(result["validation_status"], "NEEDS_REVIEW")
        self.assertIn("UNCERTAIN_AUTHOR_ASSOCIATION", result["rejection_reasons"])

    def test_link_or_media_alone_not_rejected(self):
        record = self._valid()
        record["text"] = "New AI model released https://t.co/abc benchmark"
        record["media_type"] = "image"
        result = pd.validate_post_record(record, topic_terms=["ai", "model"])
        self.assertEqual(result["validation_status"], "VALID")


if __name__ == "__main__":
    unittest.main()