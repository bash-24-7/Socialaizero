"""Tests for engagement validation additions (RED->GREEN)."""

import unittest

import content_strategy as cs


def _strat(primary="AI_BREAKTHROUGH"):
    s = cs.classify_story({"title": "x", "text": "x", "facts": ["x"], "verified": True})
    s["primary_type"] = primary
    return s


class TestFollowInvitation(unittest.TestCase):
    def test_follow_invitation_for_each_type(self):
        for t in cs.STORY_TYPES:
            if t == "NEEDS_REVIEW":
                continue
            inv = cs.follow_invitation_for(t)
            self.assertTrue(inv)
            self.assertIn("Randomly Wired", inv)

    def test_follow_invitation_needs_review_empty(self):
        self.assertEqual(cs.follow_invitation_for("NEEDS_REVIEW"), "")


class TestValidateCaption(unittest.TestCase):
    def test_valid_caption_ok(self):
        caption = "Hook line here.\n\nBody text follows.\n\nWhat would you use it for?"
        ok, reasons = cs.validate_caption(caption, _strat())
        self.assertTrue(ok, reasons)
        self.assertEqual(reasons, [])

    def test_empty_rejected(self):
        ok, reasons = cs.validate_caption("", _strat())
        self.assertFalse(ok)
        self.assertIn("empty_caption", reasons)

    def test_cta_overload_rejected(self):
        caption = ("Hook.\n\nBody.\n\nLike this! Comment below! Share now! Follow us! Subscribe!")
        ok, reasons = cs.validate_caption(caption, _strat())
        self.assertFalse(ok)
        self.assertIn("cta_overload", reasons)

    def test_repetition_rejected(self):
        caption = ("Hook.\n\nSame line repeated. Same line repeated. Same line repeated.")
        ok, reasons = cs.validate_caption(caption, _strat())
        self.assertFalse(ok)
        self.assertIn("repetition", reasons)

    def test_generic_cta_rejected(self):
        caption = "Hook.\n\nBody.\n\nLike, follow, comment and share!"
        ok, reasons = cs.validate_caption(caption, _strat())
        self.assertFalse(ok)
        self.assertIn("generic_cta", reasons)

    def test_missing_hook_rejected(self):
        caption = "\n\nBody only."
        ok, reasons = cs.validate_caption(caption, _strat())
        self.assertFalse(ok)
        self.assertIn("missing_hook", reasons)

    def test_too_long_rejected(self):
        caption = "Hook.\n\n" + ("word " * 400)
        ok, reasons = cs.validate_caption(caption, _strat())
        self.assertFalse(ok)
        self.assertIn("too_long", reasons)


if __name__ == "__main__":
    unittest.main()
