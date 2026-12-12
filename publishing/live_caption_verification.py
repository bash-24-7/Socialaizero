"""Exact verification of a caption displayed in the live MBS composer.

OCR alone cannot prove paragraph boundaries or detect a duplicated appended
hashtag block. The UI hierarchy exposes the caption field's text verbatim, so
it is authoritative here; OCR evidence is attached by the caller separately.
"""

from __future__ import annotations

import re

from post_detector import _parse_hierarchy_nodes


def _normalize(text):
    """Normalize only line endings and trailing spaces, never content."""
    if not isinstance(text, str):
        return ""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in normalized.split("\n")).strip()


def verify_displayed_caption(caption, hierarchy_xml, words=None):
    """Require the exact expected caption text, including blank-line breaks.

    Returns a structured result. Any uncertainty fails closed. ``words`` is
    accepted for evidence completeness but never weakens the hierarchy check.
    """
    expected = _normalize(caption)
    if not expected:
        return {"status": "CAPTION_EMPTY"}
    if not isinstance(hierarchy_xml, str) or not hierarchy_xml.strip():
        return {"status": "CAPTION_HIERARCHY_UNAVAILABLE"}

    try:
        nodes = _parse_hierarchy_nodes(hierarchy_xml)
    except Exception as error:
        return {"status": "CAPTION_HIERARCHY_UNREADABLE", "error": str(error)[:300]}

    observed = []
    for node in nodes:
        text = _normalize(node.get("text"))
        if text:
            observed.append(text)
        desc = _normalize(node.get("desc"))
        if desc and desc != text:
            observed.append(desc)

    exact = [text for text in observed if text == expected]
    if not exact:
        return {
            "status": "CAPTION_NOT_EXACTLY_VISIBLE",
            "observed_text_nodes": len(observed),
            "expected_characters": len(expected),
            "expected_paragraph_breaks": expected.count("\n\n"),
        }

    paragraphs = expected.split("\n\n")
    return {
        "status": "CAPTION_EXACT_MATCH",
        "verified": True,
        "expected_characters": len(expected),
        "observed_characters": len(exact[0]),
        "paragraph_count": len(paragraphs),
        "paragraph_break_count": len(paragraphs) - 1,
        "paragraph_lengths": [len(part) for part in paragraphs],
        "hashtag_tokens": [
            token for token in expected.split() if token.startswith("#")
        ],
        "matching_node_count": len(exact),
        "ocr_word_count": len(words) if isinstance(words, list) else 0,
    }
