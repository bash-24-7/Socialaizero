"""Focused SSRF/egress regression tests for the shared safe fetch helper.

All HTTP and DNS interactions are fakes; these tests never use the network.
"""

import socket
import ssl
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import requests
import urllib3
import urllib3.connectionpool
from requests.structures import CaseInsensitiveDict

from research import safe_fetch
from research.safe_fetch import (
    CompressedResponseError,
    InvalidRedirectError,
    ResponseTooLargeError,
    SafeFetchError,
    TLSVerificationError,
    TooManyRedirectsError,
    UnsafeCredentialError,
    UnsafeHostError,
    UnsafeProxyError,
    UnsafeURLError,
    UnsupportedContentTypeError,
    safe_get,
)


PUBLIC_IP = "93.184.216.34"


def public_resolver(host, port, *args, **kwargs):
    """Resolve every test hostname to a public address without DNS/network."""
    return [
        (
            socket.AF_INET,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            (PUBLIC_IP, port),
        )
    ]


class FakeResponse:
    def __init__(self, status=200, headers=None, chunks=(), url=None):
        self.status_code = status
        self.headers = dict(headers or {})
        self._chunks = list(chunks)
        self.url = url
        self.closed = False

    def iter_content(self, chunk_size=1):
        del chunk_size
        for chunk in self._chunks:
            yield chunk

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if not self.responses:
            raise AssertionError("unexpected HTTP request")
        return self.responses.pop(0)


class FakeUrllib3Response:
    """Minimal stand-in for ``urllib3.response.HTTPResponse``."""

    def __init__(self, status=200, headers=None, body=b"", peer=PUBLIC_IP):
        self.status = status
        self.headers = CaseInsensitiveDict(headers or {})
        self._body = bytes(body)
        self._closed = False
        self._connection = SimpleNamespace(
            sock=SimpleNamespace(getpeername=lambda: (peer, 443))
        )

    def read(self, amt=None, decode_content=None, cache_content=False):
        del decode_content, cache_content
        if amt is None:
            data, self._body = self._body, b""
            return data
        data, self._body = self._body[:amt], self._body[amt:]
        return data

    def close(self):
        self._closed = True


def patch_pool_urlopen(records, response):
    """Record pinned-transport requests instead of using the network."""

    def fake_urlopen(self, method, url, **kwargs):
        records.append({
            "pool": self,
            "method": method,
            "url": url,
            "kwargs": kwargs,
        })
        return response

    return mock.patch.object(
        urllib3.connectionpool.HTTPConnectionPool, "urlopen", fake_urlopen
    )


class SafeFetchURLTests(unittest.TestCase):
    def test_rejects_loopback_private_link_local_and_mapped_ipv6(self):
        blocked = (
            "http://127.0.0.1/resource",
            "http://10.0.0.1/resource",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::ffff:127.0.0.1]/resource",
        )
        session = FakeSession([])
        for url in blocked:
            with self.subTest(url=url):
                with self.assertRaises(UnsafeHostError):
                    safe_get(
                        url,
                        session=session,
                        resolver=public_resolver,
                        max_attempts=1,
                    )
        self.assertEqual(session.calls, [])

    def test_rejects_dns_name_that_resolves_to_private_address(self):
        session = FakeSession([])
        with self.assertRaises(UnsafeHostError):
            safe_get(
                "https://internal.example/resource",
                session=session,
                resolver=lambda *args, **kwargs: [
                    (socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     ("192.168.1.20", 443))
                ],
                max_attempts=1,
            )
        self.assertEqual(session.calls, [])

    def test_rejects_unsupported_scheme_userinfo_unsafe_port_and_bad_host(self):
        blocked = (
            "file:///etc/passwd",
            "https://user:secret@example.com/resource",
            "https://example.com:8443/resource",
            "https://exa_mple.com/resource",
        )
        session = FakeSession([])
        for url in blocked:
            with self.subTest(url=url):
                with self.assertRaises(UnsafeURLError):
                    safe_get(
                        url,
                        session=session,
                        resolver=public_resolver,
                        max_attempts=1,
                    )
        self.assertEqual(session.calls, [])


class SafeFetchRequestTests(unittest.TestCase):
    def test_redirect_to_private_address_is_rejected_before_second_request(self):
        redirect = FakeResponse(
            status=302,
            headers={"Location": "http://127.0.0.1/admin"},
            url="https://public.example/start",
        )
        session = FakeSession([redirect])
        with self.assertRaises(UnsafeHostError):
            safe_get(
                "https://public.example/start",
                session=session,
                resolver=public_resolver,
                max_attempts=1,
            )
        self.assertEqual(len(session.calls), 1)
        self.assertTrue(redirect.closed)

    def test_redirect_cap_is_enforced(self):
        session = FakeSession([
            FakeResponse(
                status=302,
                headers={"Location": "https://public.example/two"},
                url="https://public.example/one",
            ),
            FakeResponse(
                status=302,
                headers={"Location": "https://public.example/three"},
                url="https://public.example/two",
            ),
            FakeResponse(
                status=302,
                headers={"Location": "https://public.example/four"},
                url="https://public.example/three",
            ),
        ])
        with self.assertRaises(TooManyRedirectsError):
            safe_get(
                "https://public.example/one",
                session=session,
                resolver=public_resolver,
                max_redirects=2,
                max_attempts=1,
            )
        self.assertEqual(len(session.calls), 3)

    def test_oversized_streamed_body_is_rejected_and_closed(self):
        response = FakeResponse(
            headers={"Content-Type": "text/html"},
            chunks=[b"safe", b"x" * 32],
            url="https://public.example/large",
        )
        session = FakeSession([response])
        with self.assertRaises(ResponseTooLargeError):
            safe_get(
                "https://public.example/large",
                session=session,
                resolver=public_resolver,
                max_body_bytes=16,
                max_attempts=1,
            )
        self.assertTrue(response.closed)

    def test_oversized_content_length_is_rejected_without_reading_body(self):
        response = FakeResponse(
            headers={"Content-Length": "1000", "Content-Type": "text/html"},
            chunks=[b"should not be read"],
            url="https://public.example/large",
        )
        session = FakeSession([response])
        with self.assertRaises(ResponseTooLargeError):
            safe_get(
                "https://public.example/large",
                session=session,
                resolver=public_resolver,
                max_body_bytes=16,
                max_attempts=1,
            )
        self.assertTrue(response.closed)

    def test_compressed_response_is_rejected_without_reading_body(self):
        response = FakeResponse(
            headers={"Content-Encoding": "gzip", "Content-Type": "text/html"},
            chunks=[b"compressed bytes"],
            url="https://public.example/compressed",
        )
        session = FakeSession([response])
        with self.assertRaises(CompressedResponseError):
            safe_get(
                "https://public.example/compressed",
                session=session,
                resolver=public_resolver,
                max_attempts=1,
            )
        self.assertTrue(response.closed)

    def test_redirect_without_location_is_rejected(self):
        response = FakeResponse(
            status=302,
            headers={"Content-Type": "text/html"},
            url="https://public.example/one",
        )
        session = FakeSession([response])
        with self.assertRaises(InvalidRedirectError):
            safe_get(
                "https://public.example/one",
                session=session,
                resolver=public_resolver,
                max_attempts=1,
            )
        self.assertEqual(len(session.calls), 1)
        self.assertTrue(response.closed)

    def test_missing_or_disallowed_content_type_is_rejected(self):
        for headers in (
            {},
            {"Content-Type": "application/octet-stream"},
        ):
            with self.subTest(headers=headers):
                response = FakeResponse(
                    headers=headers,
                    chunks=[b"payload"],
                    url="https://public.example/object",
                )
                session = FakeSession([response])
                with self.assertRaises(UnsupportedContentTypeError):
                    safe_get(
                        "https://public.example/object",
                        session=session,
                        resolver=public_resolver,
                        max_attempts=1,
                    )
                self.assertTrue(response.closed)

    def test_credential_bearing_session_and_headers_are_rejected(self):
        session = FakeSession([])
        session.headers = {"Authorization": "Bearer secret"}
        with self.assertRaises(UnsafeCredentialError):
            safe_get(
                "https://public.example/article",
                session=session,
                resolver=public_resolver,
                max_attempts=1,
            )
        self.assertEqual(session.calls, [])

        clean_session = FakeSession([])
        with self.assertRaises(UnsafeCredentialError):
            safe_get(
                "https://public.example/article",
                headers={"Authorization": "Bearer secret"},
                session=clean_session,
                resolver=public_resolver,
                max_attempts=1,
            )
        self.assertEqual(clean_session.calls, [])

    def test_explicit_proxy_and_disabled_tls_are_rejected(self):
        proxy_session = FakeSession([])
        proxy_session.proxies = {"https": "http://proxy.example:8080"}
        with self.assertRaises(UnsafeProxyError):
            safe_get(
                "https://public.example/article",
                session=proxy_session,
                resolver=public_resolver,
                max_attempts=1,
            )
        self.assertEqual(proxy_session.calls, [])

        tls_session = FakeSession([])
        tls_session.verify = False
        with self.assertRaises(TLSVerificationError):
            safe_get(
                "https://public.example/article",
                session=tls_session,
                resolver=public_resolver,
                max_attempts=1,
            )
        self.assertEqual(tls_session.calls, [])

    def test_public_session_disables_ambient_environment_configuration(self):
        response = FakeResponse(
            headers={"Content-Type": "text/html"},
            chunks=[b"<html></html>"],
            url="https://public.example/article",
        )
        session = FakeSession([response])
        session.trust_env = True
        session.proxies = {}
        session.verify = True
        safe_get(
            "https://public.example/article",
            session=session,
            resolver=public_resolver,
            max_attempts=1,
        )
        self.assertFalse(session.trust_env)
        self.assertEqual(session.proxies, {})
        self.assertTrue(session.verify)
        self.assertEqual(session.calls[0][1]["proxies"], {})

    def test_successful_public_fetch_uses_streaming_and_effective_url(self):
        response = FakeResponse(
            headers={"Content-Type": "text/html; charset=utf-8"},
            chunks=[b"<html>", b"public article</html>"],
            url="https://public.example/article",
        )
        session = FakeSession([response])
        result = safe_get(
            "https://public.example/article",
            headers={"User-Agent": "test"},
            session=session,
            resolver=public_resolver,
            timeout=(2, 3),
            max_body_bytes=1024,
            max_attempts=1,
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.url, "https://public.example/article")
        self.assertEqual(result.text, "<html>public article</html>")
        self.assertEqual(len(session.calls), 1)
        _, kwargs = session.calls[0]
        self.assertFalse(kwargs["allow_redirects"])
        self.assertTrue(kwargs["stream"])
        self.assertEqual(kwargs["timeout"], (2, 3))

    def test_read_page_uses_redirected_effective_url_for_provenance(self):
        from research import web_search

        session = FakeSession([
            FakeResponse(
                status=302,
                headers={"Location": "https://public.example/final"},
                url="https://public.example/start",
            ),
            FakeResponse(
                headers={"Content-Type": "text/html"},
                chunks=[b"<html>" + (b"public evidence " * 30) + b"</html>"],
                url="https://public.example/final",
            ),
        ])
        with mock.patch(
            "research.safe_fetch.socket.getaddrinfo", public_resolver
        ):
            page = web_search.read_page(
                "https://public.example/start",
                session=session,
                max_attempts=1,
            )
        self.assertIsNotNone(page)
        self.assertEqual(page["url"], "https://public.example/final")


class SafeFetchIntegrationTests(unittest.TestCase):
    def test_web_search_uses_shared_helper_instead_of_direct_requests(self):
        from research import web_search

        response = FakeResponse(
            headers={"Content-Type": "text/html"},
            chunks=[b"<html></html>"],
            url="https://html.duckduckgo.com/html/?q=test",
        )
        session = FakeSession([response])
        with mock.patch(
            "research.safe_fetch.socket.getaddrinfo", public_resolver
        ):
            web_search.search_web(
                "test", limit=1, session=session, max_attempts=1
            )
        self.assertEqual(len(session.calls), 1)
        self.assertFalse(session.calls[0][1]["allow_redirects"])

    def test_feed_registry_uses_shared_helper_instead_of_direct_requests(self):
        from fresh_source_registry import fetch_feed

        response = FakeResponse(
            headers={"Content-Type": "application/rss+xml"},
            chunks=[b"<rss><channel></channel></rss>"],
            url="https://public.example/feed.xml",
        )
        session = FakeSession([response])
        with mock.patch(
            "research.safe_fetch.socket.getaddrinfo", public_resolver
        ):
            items, health = fetch_feed(
                {"name": "Public feed", "url": "https://public.example/feed.xml"},
                session=session,
                max_attempts=1,
            )
        self.assertEqual(items, [])
        self.assertEqual(health["status"], "empty")
        self.assertEqual(len(session.calls), 1)
        self.assertFalse(session.calls[0][1]["allow_redirects"])

    def test_fresh_discovery_records_effective_article_url(self):
        import json

        import fresh_topic_discovery as discovery

        now = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)
        requested_url = "https://public.example/start"
        final_url = "https://public.example/final"
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            outcome = discovery.discover(
                root=root,
                now=now,
                env={"SOCIALAI_TOPIC_MAX_AGE_DAYS": "14"},
                search_fn=lambda query, limit: [{
                    "title": "OpenAI releases new reasoning model",
                    "url": requested_url,
                    "snippet": "search snippet only",
                }],
                read_fn=lambda url, topic=None: {
                    "title": "OpenAI releases new reasoning model",
                    "url": final_url,
                    "text": (
                        "The company announced a new AI model today with "
                        "improved reasoning benchmarks. Official documentation "
                        "describes the release and independent reporting confirms "
                        "the announced capabilities for developers worldwide."
                    ),
                    "date_published": (now - timedelta(days=1)).isoformat(),
                    "date_modified": None,
                },
                sources=[],
            )
            self.assertEqual(outcome["status"], "DISCOVERED")
            stored = json.loads(
                (root / "output/trends/fresh_topics.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(stored[0]["url"], final_url)


class PublicDownloadPathTests(unittest.TestCase):
    def test_trend_feed_uses_public_helper_with_feed_content_policy(self):
        from collectors import trend_collector
        from research.safe_fetch import SafeResponse

        feed = (
            b'<feed xmlns="http://www.w3.org/2005/Atom">'
            b'<entry><title>Example</title>'
            b'<link href="https://public.example/story"/>'
            b'<content>Summary</content></entry></feed>'
        )
        response = SafeResponse(
            status_code=200,
            headers={"Content-Type": "application/atom+xml"},
            content=feed,
            url="https://www.reddit.com/r/technology/hot.rss?limit=25",
        )
        with mock.patch(
            "collectors.trend_collector.safe_fetch.safe_get",
            return_value=response,
        ) as get:
            rows = trend_collector.collect_subreddit("technology")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], "https://public.example/story")
        kwargs = get.call_args.kwargs
        self.assertEqual(
            kwargs["allowed_content_types"],
            trend_collector.FEED_CONTENT_TYPES,
        )
        self.assertEqual(kwargs["max_body_bytes"], trend_collector.MAX_FEED_BYTES)
        self.assertNotIn("session", kwargs)

    def test_trend_feed_rejects_invalid_name_and_dtd(self):
        from collectors import trend_collector
        from research.safe_fetch import SafeResponse

        with mock.patch(
            "collectors.trend_collector.safe_fetch.safe_get"
        ) as get:
            with self.assertRaises(ValueError):
                trend_collector.collect_subreddit("../private")
        get.assert_not_called()

        response = SafeResponse(
            status_code=200,
            headers={"Content-Type": "application/atom+xml"},
            content=(
                b'<!DOCTYPE feed [<!ENTITY x "expanded">]>'
                b'<feed xmlns="http://www.w3.org/2005/Atom"/>'
            ),
            url="https://www.reddit.com/r/technology/hot.rss?limit=25",
        )
        with mock.patch(
            "collectors.trend_collector.safe_fetch.safe_get",
            return_value=response,
        ):
            with self.assertRaises(ValueError):
                trend_collector.collect_subreddit("technology")

    def test_provider_image_url_uses_unauthenticated_public_helper(self):
        import image.image_generator as image_generator
        from research.safe_fetch import SafeResponse

        png = (
            b"\x89PNG\r\n\x1a\n"
            + b"synthetic-image-bytes"
        )
        response = SafeResponse(
            status_code=200,
            headers={"Content-Type": "image/png"},
            content=png,
            url="https://images.public.example/generated.png",
        )
        with mock.patch(
            "image.image_generator.safe_fetch.safe_get",
            return_value=response,
        ) as get, mock.patch.object(
            image_generator.session, "get"
        ) as provider_get:
            with tempfile.TemporaryDirectory() as temp_dir:
                path = image_generator.find_and_save_image(
                    {"url": "https://images.public.example/generated.png"},
                    directory=temp_dir,
                )
                self.assertTrue(Path(path).is_file())
        provider_get.assert_not_called()
        kwargs = get.call_args.kwargs
        self.assertNotIn("session", kwargs)
        self.assertEqual(
            kwargs["allowed_content_types"],
            image_generator.IMAGE_CONTENT_TYPES,
        )
        self.assertNotIn(
            "Authorization",
            image_generator.session.headers,
        )

    def test_provider_image_content_type_must_match_image_bytes(self):
        import image.image_generator as image_generator
        from research.safe_fetch import SafeResponse

        response = SafeResponse(
            status_code=200,
            headers={"Content-Type": "image/png"},
            content=b"not-a-png",
            url="https://images.public.example/generated.png",
        )
        with mock.patch(
            "image.image_generator.safe_fetch.safe_get",
            return_value=response,
        ):
            with self.assertRaises(ValueError):
                image_generator._download_public_image(
                    "https://images.public.example/generated.png"
                )


class SafeFetchPinnedTransportTests(unittest.TestCase):
    """The production transport must connect to the validated address."""

    def _html_response(self):
        return FakeUrllib3Response(
            headers={"Content-Type": "text/html"},
            body=b"<html></html>",
        )

    def test_production_transport_binds_validated_ip_and_preserves_host_and_tls_name(self):
        records = []
        with patch_pool_urlopen(records, self._html_response()):
            result = safe_get(
                "https://public.example/article",
                resolver=public_resolver,
                max_attempts=1,
            )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(records), 1)

        pool = records[0]["pool"]
        self.assertEqual(pool.host, PUBLIC_IP)
        self.assertEqual(pool.port, 443)
        self.assertEqual(pool.conn_kw["server_hostname"], "public.example")

        headers = records[0]["kwargs"]["headers"]
        self.assertEqual(headers.get("Host"), "public.example")
        self.assertEqual(records[0]["method"], "GET")
        self.assertEqual(records[0]["url"], "/article")
        self.assertFalse(records[0]["kwargs"]["redirect"])
        self.assertFalse(records[0]["kwargs"]["preload_content"])
        self.assertFalse(records[0]["kwargs"]["decode_content"])

    def test_tls_context_keeps_strict_hostname_verification(self):
        context = safe_fetch._ssl_context()
        self.assertIs(context.check_hostname, True)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertIs(context.hostname_checks_common_name, False)

    def test_connection_is_pinned_to_the_validated_address(self):
        records = []
        resolutions = []

        def rebinding_resolver(host, port, *args, **kwargs):
            resolutions.append(host)
            address = PUBLIC_IP if len(resolutions) == 1 else "127.0.0.1"
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))
            ]

        with patch_pool_urlopen(records, self._html_response()):
            result = safe_get(
                "https://public.example/article",
                resolver=rebinding_resolver,
                max_attempts=1,
            )
        self.assertEqual(result.status_code, 200)
        # The resolver is consulted once and the socket is bound to exactly
        # that address, so a second (rebound) answer cannot be used.
        self.assertEqual(len(resolutions), 1)
        self.assertEqual(records[0]["pool"].host, PUBLIC_IP)

    def test_production_path_does_not_use_a_requests_session(self):
        records = []
        with patch_pool_urlopen(records, self._html_response()):
            with mock.patch.object(
                requests.Session,
                "get",
                side_effect=AssertionError("requests session must not be used"),
            ):
                safe_get(
                    "https://public.example/article",
                    resolver=public_resolver,
                    max_attempts=1,
                )
        self.assertEqual(len(records), 1)

    def test_unicode_hostname_uses_one_canonical_idna_representation(self):
        records = []
        resolutions = []

        def recording_resolver(host, port, *args, **kwargs):
            resolutions.append(host)
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port))
            ]

        with patch_pool_urlopen(records, self._html_response()):
            safe_get(
                "https://faß.de/article",
                resolver=recording_resolver,
                max_attempts=1,
            )
        # The ``idna`` package form is used everywhere; the built-in codec
        # would have produced "fass.de" and pointed at a different host.
        self.assertEqual(resolutions, ["xn--fa-hia.de"])
        self.assertNotIn("fass.de", resolutions)

        pool = records[0]["pool"]
        self.assertEqual(pool.conn_kw["server_hostname"], "xn--fa-hia.de")
        headers = records[0]["kwargs"]["headers"]
        self.assertEqual(headers.get("Host"), "xn--fa-hia.de")

    def test_uppercase_hostname_is_canonicalised_consistently(self):
        records = []
        resolutions = []

        def recording_resolver(host, port, *args, **kwargs):
            resolutions.append(host)
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port))
            ]

        with patch_pool_urlopen(records, self._html_response()):
            safe_get(
                "https://PUBLIC.Example/article",
                resolver=recording_resolver,
                max_attempts=1,
            )
        self.assertEqual(resolutions, ["public.example"])
        self.assertEqual(records[0]["pool"].conn_kw["server_hostname"], "public.example")
        headers = records[0]["kwargs"]["headers"]
        self.assertEqual(headers.get("Host"), "public.example")

    def test_ambiguous_unicode_hostname_is_rejected(self):
        for host in (
            "example\u200b.com",
            "exa\u00admple.com",
            "example\ufeff.com",
        ):
            with self.subTest(host=host):
                session = FakeSession([])
                with self.assertRaises(UnsafeURLError):
                    safe_get(
                        f"https://{host}/article",
                        session=session,
                        resolver=public_resolver,
                        max_attempts=1,
                    )
                self.assertEqual(session.calls, [])

    def test_socket_timeouts_are_clamped_to_the_remaining_deadline(self):
        records = []
        with patch_pool_urlopen(records, self._html_response()):
            safe_get(
                "https://public.example/article",
                resolver=public_resolver,
                timeout=(30, 60),
                max_duration=5,
                max_attempts=1,
            )
        timeout = records[0]["kwargs"]["timeout"]
        self.assertGreater(timeout.connect_timeout, 0)
        self.assertGreater(timeout.read_timeout, 0)
        self.assertLessEqual(timeout.connect_timeout, 5)
        self.assertLessEqual(timeout.read_timeout, 5)

    def test_non_finite_limits_are_rejected(self):
        session = FakeSession([])
        for overrides in (
            {"max_duration": float("inf")},
            {"max_duration": float("nan")},
            {"max_body_bytes": float("inf")},
            {"max_body_bytes": 0},
            {"max_redirects": -1},
            {"max_redirects": 2.5},
            {"max_attempts": 0},
            {"max_attempts": 1.5},
            {"timeout": (float("inf"), 1)},
            {"timeout": (1, float("nan"))},
        ):
            with self.subTest(overrides=overrides):
                call_kwargs = {
                    "session": session,
                    "resolver": public_resolver,
                    "max_attempts": 1,
                }
                call_kwargs.update(overrides)
                with self.assertRaises(ValueError):
                    safe_get("https://public.example/article", **call_kwargs)
        self.assertEqual(session.calls, [])

    def test_transport_can_bind_the_tls_server_name(self):
        # The pinned HTTPS transport needs urllib3 to separate the peer
        # address from the TLS server name.
        self.assertTrue(safe_fetch._supports_tls_server_name())


class SafeFetchSessionPolicyTests(unittest.TestCase):
    """A caller supplied session may not weaken the public-fetch policy."""

    def test_session_verify_must_be_exactly_true(self):
        for value in (False, None, 0, "", "/path/to/ca-bundle.pem", 1, "yes"):
            with self.subTest(value=value):
                session = FakeSession([])
                session.verify = value
                with self.assertRaises(TLSVerificationError):
                    safe_get(
                        "https://public.example/article",
                        session=session,
                        resolver=public_resolver,
                        max_attempts=1,
                    )
                self.assertEqual(session.calls, [])

    def test_client_certificates_are_rejected(self):
        session = FakeSession([])
        session.cert = ("client.pem", "client.key")
        with self.assertRaises(TLSVerificationError):
            safe_get(
                "https://public.example/article",
                session=session,
                resolver=public_resolver,
                max_attempts=1,
            )
        self.assertEqual(session.calls, [])

    def test_session_params_and_hooks_are_rejected(self):
        for attribute, value in (
            ("params", {"token": "secret"}),
            ("hooks", {"response": [lambda response, *args, **kwargs: response]}),
        ):
            with self.subTest(attribute=attribute):
                session = FakeSession([])
                setattr(session, attribute, value)
                with self.assertRaises(UnsafeCredentialError):
                    safe_get(
                        "https://public.example/article",
                        session=session,
                        resolver=public_resolver,
                        max_attempts=1,
                    )
                self.assertEqual(session.calls, [])

    def test_post_configuration_state_is_verified(self):
        class StubbornSession(FakeSession):
            @property
            def trust_env(self):
                return True

            @trust_env.setter
            def trust_env(self, value):
                raise AttributeError("trust_env is read-only")

        session = StubbornSession([])
        with self.assertRaises(UnsafeProxyError):
            safe_get(
                "https://public.example/article",
                session=session,
                resolver=public_resolver,
                max_attempts=1,
            )
        self.assertEqual(session.calls, [])


class SafeFetchHeaderPolicyTests(unittest.TestCase):
    """Only safe request headers are accepted and forwarded."""

    def test_disallowed_request_header_is_rejected(self):
        for headers in (
            {"X-Api-Key": "secret"},
            {"Cookie": "session=abc"},
            {"Referer": "https://public.example/"},
            {"Host": "internal.example"},
            {"Proxy-Authorization": "Basic abc"},
        ):
            with self.subTest(headers=headers):
                session = FakeSession([])
                with self.assertRaises(UnsafeCredentialError):
                    safe_get(
                        "https://public.example/article",
                        headers=headers,
                        session=session,
                        resolver=public_resolver,
                        max_attempts=1,
                    )
                self.assertEqual(session.calls, [])

    def test_allowed_request_headers_are_forwarded(self):
        response = FakeResponse(
            headers={"Content-Type": "text/html"},
            chunks=[b"ok"],
            url="https://public.example/article",
        )
        session = FakeSession([response])
        safe_get(
            "https://public.example/article",
            headers={"User-Agent": "test", "Accept": "text/html"},
            session=session,
            resolver=public_resolver,
            max_attempts=1,
        )
        sent = {
            name.lower(): value
            for name, value in session.calls[0][1]["headers"].items()
        }
        self.assertEqual(sent["user-agent"], "test")
        self.assertEqual(sent["accept"], "text/html")

    def test_cross_origin_redirect_drops_non_safe_headers(self):
        session = FakeSession([
            FakeResponse(
                status=302,
                headers={"Location": "https://other.example/final"},
                url="https://public.example/start",
            ),
            FakeResponse(
                headers={"Content-Type": "text/html"},
                chunks=[b"ok"],
                url="https://other.example/final",
            ),
        ])
        safe_get(
            "https://public.example/start",
            headers={"User-Agent": "test", "If-None-Match": "etag"},
            session=session,
            resolver=public_resolver,
            max_attempts=1,
        )
        first = {
            name.lower(): value
            for name, value in session.calls[0][1]["headers"].items()
        }
        second = {
            name.lower(): value
            for name, value in session.calls[1][1]["headers"].items()
        }
        self.assertIn("if-none-match", first)
        self.assertNotIn("if-none-match", second)
        self.assertEqual(second["user-agent"], "test")

    def test_same_origin_redirect_preserves_headers(self):
        session = FakeSession([
            FakeResponse(
                status=302,
                headers={"Location": "https://public.example/final"},
                url="https://public.example/start",
            ),
            FakeResponse(
                headers={"Content-Type": "text/html"},
                chunks=[b"ok"],
                url="https://public.example/final",
            ),
        ])
        safe_get(
            "https://public.example/start",
            headers={"User-Agent": "test", "If-None-Match": "etag"},
            session=session,
            resolver=public_resolver,
            max_attempts=1,
        )
        second = {
            name.lower(): value
            for name, value in session.calls[1][1]["headers"].items()
        }
        self.assertIn("if-none-match", second)
        self.assertEqual(second["user-agent"], "test")


class SafeFetchRedirectPolicyTests(unittest.TestCase):
    """Redirects may not weaken the transport guarantees."""

    def test_https_to_http_redirect_is_rejected(self):
        redirect = FakeResponse(
            status=302,
            headers={"Location": "http://public.example/final"},
            url="https://public.example/start",
        )
        session = FakeSession([redirect])
        with self.assertRaises(InvalidRedirectError):
            safe_get(
                "https://public.example/start",
                session=session,
                resolver=public_resolver,
                max_attempts=1,
            )
        self.assertEqual(len(session.calls), 1)
        self.assertTrue(redirect.closed)

    def test_redirect_to_unsupported_scheme_is_rejected(self):
        redirect = FakeResponse(
            status=302,
            headers={"Location": "file:///etc/passwd"},
            url="https://public.example/start",
        )
        session = FakeSession([redirect])
        with self.assertRaises(InvalidRedirectError):
            safe_get(
                "https://public.example/start",
                session=session,
                resolver=public_resolver,
                max_attempts=1,
            )
        self.assertEqual(len(session.calls), 1)


if __name__ == "__main__":
    unittest.main()
