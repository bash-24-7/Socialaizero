"""Unit tests for the strict 'Show more' expansion-control rule.

No UI actions, no file writes, no network. Synthetic OCR word data only.
"""

import unittest

from post_detector import clean_ocr_line, detect_show_more_button


def word(text, left, top, confidence=90, height=30, width=48):
    return {
        "text": text,
        "left": left,
        "top": top,
        "width": width,
        "height": height,
        "confidence": confidence,
    }


def line(words, top=500):
    return {"top": top, "words": words}


class ShowMoreButtonTests(unittest.TestCase):
    def test_exact_show_more_high_confidence(self):
        button = detect_show_more_button(
            line([word("Show", 100, 500), word("more", 150, 500)])
        )
        self.assertIsNotNone(button)
        self.assertGreaterEqual(button["confidence"], 70)
        self.assertAlmostEqual(button["center_y"], 515, delta=2)

    def test_exact_show_more_low_confidence_rejected(self):
        button = detect_show_more_button(
            line([
                word("Show", 100, 500, confidence=45),
                word("more", 150, 500, confidence=55),
            ])
        )
        self.assertIsNone(button)

    def test_view_more_is_never_a_button(self):
        for capitalization in ("View more", "view more", "VIEW MORE"):
            parts = capitalization.split()
            button = detect_show_more_button(
                line([word(parts[0], 100, 500), word(parts[1], 150, 500)])
            )
            self.assertIsNone(button, capitalization)

    def test_similar_unrelated_text_rejected(self):
        self.assertIsNone(
            detect_show_more_button(
                line([word("Show", 100, 500), word("less", 150, 500)])
            )
        )
        self.assertIsNone(
            detect_show_more_button(
                line([word("View", 100, 500), word("post", 150, 500)])
            )
        )

    def test_geometry_validation(self):
        too_far = line([word("Show", 100, 500), word("more", 400, 500)])
        self.assertIsNone(detect_show_more_button(too_far))
        misaligned = line([word("Show", 100, 500), word("more", 150, 560)])
        self.assertIsNone(detect_show_more_button(misaligned))

    def test_words_must_be_on_the_same_line(self):
        ln = line([word("Show", 100, 500)])
        self.assertIsNone(detect_show_more_button(ln))


class ControlTextCleanupTests(unittest.TestCase):
    def test_trailing_show_more_removed_case_insensitively(self):
        for control in ("Show more", "show more", "SHOW MORE", "Show   more"):
            words = [word("Interesting", 100, 500)] + [
                word(part, 250 + i * 60, 500) for i, part in enumerate(control.split())
            ]
            self.assertEqual(clean_ocr_line(line(words)), "Interesting")

    def test_view_more_is_preserved_in_text(self):
        words = [
            word("Interesting", 100, 500),
            word("View", 250, 500),
            word("more", 300, 500),
        ]
        self.assertEqual(clean_ocr_line(line(words)), "Interesting View more")

    def test_show_more_in_middle_is_preserved(self):
        words = [
            word("Show", 100, 500),
            word("more", 150, 500),
            word("details", 220, 500),
        ]
        self.assertEqual(clean_ocr_line(line(words)), "Show more details")


if __name__ == "__main__":
    unittest.main()
