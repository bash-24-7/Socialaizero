"""Deterministic tests for exact displayed-caption verification."""

import unittest

from post_detector import _parse_hierarchy_nodes
from publishing import live_caption_verification as lcv


CAPTION = (
    "Opening sentence with detail.\n\n"
    "Second paragraph remains distinct.\n\n"
    "Third paragraph carries the evidence.\n\n"
    "Fourth paragraph explains the result.\n\n"
    "Closing question invites discussion."
)


def _hierarchy(text):
    escaped = (text.replace("&", "&amp;").replace("<", "&lt;")
               .replace(">", "&gt;").replace('"', "&quot;")
               .replace("\n", "&#10;"))
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<hierarchy rotation="0">'
        '<node index="0" text="" class="android.widget.FrameLayout" '
        'bounds="[0,0][1080,2400]">'
        '<node index="0" text="' + escaped + '" '
        'class="android.widget.EditText" bounds="[40,300][1040,1200]"/>'
        '</node></hierarchy>'
    )


class LiveCaptionVerificationTests(unittest.TestCase):
    def test_exact_caption_with_paragraph_breaks_is_verified(self):
        result = lcv.verify_displayed_caption(CAPTION, _hierarchy(CAPTION))
        self.assertEqual(result["status"], "CAPTION_EXACT_MATCH")
        self.assertEqual(result["paragraph_count"], 5)
        self.assertEqual(result["paragraph_break_count"], 4)
        self.assertEqual(result["hashtag_tokens"], [])

    def test_concatenated_paragraphs_are_rejected(self):
        flat = CAPTION.replace("\n\n", " ")
        result = lcv.verify_displayed_caption(CAPTION, _hierarchy(flat))
        self.assertEqual(result["status"], "CAPTION_NOT_EXACTLY_VISIBLE")

    def test_truncated_caption_is_rejected(self):
        result = lcv.verify_displayed_caption(
            CAPTION, _hierarchy(CAPTION[:-40])
        )
        self.assertEqual(result["status"], "CAPTION_NOT_EXACTLY_VISIBLE")

    def test_appended_hashtag_block_is_rejected(self):
        altered = CAPTION + "\n\n#Generated #Hashtags"
        result = lcv.verify_displayed_caption(CAPTION, _hierarchy(altered))
        self.assertEqual(result["status"], "CAPTION_NOT_EXACTLY_VISIBLE")

    def test_missing_hierarchy_fails_closed(self):
        result = lcv.verify_displayed_caption(CAPTION, None)
        self.assertEqual(result["status"], "CAPTION_HIERARCHY_UNAVAILABLE")

    def test_hierarchy_parser_sees_the_text_used_by_verifier(self):
        nodes = _parse_hierarchy_nodes(_hierarchy(CAPTION))
        self.assertTrue(any((n.get("text") or "") == CAPTION for n in nodes))


if __name__ == "__main__":
    unittest.main()
