"""Security regression tests for the Reddit trend collector.

Every HTTP interaction is faked; these tests never use the network.
"""

import unittest
from unittest import mock
from xml.sax.saxutils import quoteattr

from collectors import trend_collector
from research.safe_fetch import SafeResponse


FEED_URL = "https://www.reddit.com/r/technology/hot.rss?limit=25"


def _response(content, content_type="application/atom+xml"):
    return SafeResponse(
        status_code=200,
        headers={"Content-Type": content_type},
        content=content,
        url=FEED_URL,
    )


def _collect(content):
    with mock.patch(
        "collectors.trend_collector.safe_fetch.safe_get",
        return_value=_response(content),
    ):
        return trend_collector.collect_subreddit("technology")


def _feed_with_link(href):
    return (
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        "<entry><title>Example</title>"
        f"<link href={quoteattr(href)}/>"
        "<content>Summary</content></entry></feed>"
    ).encode("utf-8")


DTD_DOCUMENT = (
    '<!DOCTYPE feed [<!ENTITY x "expanded">]>'
    '<feed xmlns="http://www.w3.org/2005/Atom"/>'
)

ENTITY_DOCUMENT = (
    '<!ENTITY x "expanded">'
    '<feed xmlns="http://www.w3.org/2005/Atom"/>'
)


class TrendCollectorXmlTests(unittest.TestCase):
    """DTD and entity declarations are refused in every encoding."""

    def test_ascii_dtd_is_rejected(self):
        with self.assertRaises(ValueError):
            _collect(DTD_DOCUMENT.encode("ascii"))

    def test_utf16_dtd_is_rejected(self):
        for encoding in ("utf-16", "utf-16-le", "utf-16-be"):
            with self.subTest(encoding=encoding):
                with self.assertRaises(ValueError):
                    _collect(DTD_DOCUMENT.encode(encoding))

    def test_utf32_dtd_is_rejected(self):
        for encoding in ("utf-32", "utf-32-le", "utf-32-be"):
            with self.subTest(encoding=encoding):
                with self.assertRaises(ValueError):
                    _collect(DTD_DOCUMENT.encode(encoding))

    def test_utf16_entity_declaration_is_rejected(self):
        for encoding in ("utf-16", "utf-16-le", "utf-16-be"):
            with self.subTest(encoding=encoding):
                with self.assertRaises(ValueError):
                    _collect(ENTITY_DOCUMENT.encode(encoding))

    def test_utf32_entity_declaration_is_rejected(self):
        for encoding in ("utf-32", "utf-32-le", "utf-32-be"):
            with self.subTest(encoding=encoding):
                with self.assertRaises(ValueError):
                    _collect(ENTITY_DOCUMENT.encode(encoding))

    def test_malformed_feed_is_rejected(self):
        with self.assertRaises(ValueError):
            _collect(b"<feed><entry></feed>")

    def test_plain_feed_is_still_accepted(self):
        feed = (
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            "<entry><title>Example</title>"
            '<link href="https://public.example/story"/>'
            "<content>Summary</content></entry></feed>"
        ).encode("utf-8")
        rows = _collect(feed)
        self.assertEqual(len(rows), 1)


class TrendCollectorLinkTests(unittest.TestCase):
    """Feed links are validated before they are stored."""

    def test_valid_public_link_is_stored(self):
        rows = _collect(_feed_with_link("https://public.example/story"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], "https://public.example/story")

    def test_non_http_links_are_not_stored(self):
        for href in (
            "javascript:alert(1)",
            "file:///etc/passwd",
            "data:text/html,plain",
            "//public.example/story",
            "/relative/story",
            "ftp://public.example/file",
        ):
            with self.subTest(href=href):
                self.assertEqual(_collect(_feed_with_link(href)), [])

    def test_private_and_loopback_links_are_not_stored(self):
        for href in (
            "http://127.0.0.1/admin",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.5/internal",
            "http://192.168.1.10/admin",
            "http://[::1]/admin",
        ):
            with self.subTest(href=href):
                self.assertEqual(_collect(_feed_with_link(href)), [])

    def test_links_with_embedded_credentials_are_not_stored(self):
        href = "https://user:secret@public.example/story"
        self.assertEqual(_collect(_feed_with_link(href)), [])

    def test_links_with_unsafe_ports_are_not_stored(self):
        href = "https://public.example:8443/story"
        self.assertEqual(_collect(_feed_with_link(href)), [])


if __name__ == "__main__":
    unittest.main()
