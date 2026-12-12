"""Hardened HTTP(S) fetching for research and discovery code.

The helper is deliberately conservative: it accepts only HTTP(S), validates
URL structure and DNS results, performs redirects manually, disables automatic
redirects, rejects compressed responses, and streams bodies under a strict
size cap.  It is intended for public web content, not authenticated endpoints.

Transport policy
----------------

The production transport binds the connection to the *validated* address:

* the resolver is consulted once per request and every returned address must
  be globally routable;
* the socket is opened against exactly the address that was validated, so a
  second (attacker controlled) DNS answer cannot move the connection to an
  internal host -- this closes the DNS-rebinding window that a
  "validate then connect" design leaves open;
* the canonical hostname is still used for the ``Host`` header and for TLS
  SNI plus certificate hostname verification, so virtual hosting and
  certificate validation keep working;
* no proxy, ``netrc``, ambient credential, client certificate, session hook or
  session query parameter can influence the request.

Injected sessions exist only as a test seam.  They are checked against the
same policy, but they never replace the pinned production transport.
"""

from __future__ import annotations

import inspect
import ipaddress
import math
import re
import socket
import ssl
import time
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable, Mapping
from urllib.parse import quote, urlencode, urljoin, urlsplit, urlunsplit

import requests
import urllib3
import urllib3.connection
from requests.structures import CaseInsensitiveDict
from urllib3.exceptions import HTTPError as Urllib3HTTPError
from urllib3.exceptions import SSLError as Urllib3SSLError
from urllib3.util import Timeout as Urllib3Timeout

try:  # pragma: no cover - ``idna`` ships with requests, but stay defensive.
    import idna as _idna
except ImportError:  # pragma: no cover
    _idna = None


ALLOWED_SCHEMES = frozenset({"http", "https"})
ALLOWED_PORTS = frozenset({80, 443})
REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
MAX_RESPONSE_BODY_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5
DEFAULT_CONNECT_TIMEOUT = 5.0
DEFAULT_READ_TIMEOUT = 20.0
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_MAX_DURATION = 60.0

# Successful public responses must identify a supported media type.  Callers
# narrow this set further (for example, feeds require XML and image downloads
# require an image media type).  Error responses are classified by status
# without requiring a body media type so callers can still distinguish a
# provider throttle from an unavailable endpoint.
DEFAULT_ALLOWED_CONTENT_TYPES = frozenset({
    "text/html",
    "application/xhtml+xml",
    "text/plain",
    "text/xml",
    "application/xml",
    "application/rss+xml",
    "application/atom+xml",
    "application/feed+json",
    "application/json",
    "application/json+xml",
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
})

# Request headers a caller may set.  A safe allowlist is used instead of a
# denylist so that unknown, credential-bearing or stateful headers can never
# be attached to a public request.
ALLOWED_REQUEST_HEADERS = frozenset({
    "accept",
    "accept-language",
    "cache-control",
    "if-modified-since",
    "if-none-match",
    "pragma",
    "range",
    "user-agent",
})

# A caller supplied ``requests`` style session may additionally carry the
# harmless transport headers that ``requests`` installs by default.
_SESSION_HEADER_ALLOWLIST = ALLOWED_REQUEST_HEADERS | frozenset({
    "accept-encoding",
    "connection",
})

# Headers that stay attached when a redirect crosses an origin boundary.
CROSS_ORIGIN_SAFE_HEADERS = frozenset({
    "accept",
    "accept-language",
    "user-agent",
})

_SENSITIVE_REQUEST_HEADERS = frozenset({
    "authorization",
    "proxy-authorization",
    "cookie",
    "cookie2",
    "x-api-key",
    "x-goog-api-key",
    "apikey",
    "api-key",
})

_HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_CHARSET_RE = re.compile(r"charset\s*=\s*[\"']?([^;\s\"']+)", re.IGNORECASE)
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_UNRESERVED_CHARACTERS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
)
_TARGET_SAFE_CHARACTERS = "!#$%&'()*+,/:;=?@[]~"


class SafeFetchError(Exception):
    """Base class for deliberately redacted safe-fetch failures."""


class UnsafeURLError(SafeFetchError):
    """The URL is malformed or uses an unsupported/dangerous component."""


class UnsafeHostError(SafeFetchError):
    """The host is malformed, local, or otherwise not globally routable."""


class ResponseTooLargeError(SafeFetchError):
    """The response body exceeded the configured hard limit."""


class CompressedResponseError(SafeFetchError):
    """The response used an unsupported compressed transfer encoding."""


class TooManyRedirectsError(SafeFetchError):
    """The redirect chain exceeded the configured hard limit."""


class FetchRequestError(SafeFetchError):
    """A network request failed after the configured bounded retries."""


class FetchDeadlineError(SafeFetchError):
    """The complete public fetch exceeded its wall-clock deadline."""


class UnsafeCredentialError(SafeFetchError):
    """Credential-bearing headers/session state are not allowed."""


class UnsafeHeaderError(UnsafeCredentialError):
    """A request header is outside the safe allowlist."""


class UnsafeProxyError(SafeFetchError):
    """Explicit proxy configuration is not allowed for public fetches."""


class TLSVerificationError(SafeFetchError):
    """TLS certificate verification cannot be guaranteed."""


class UnsupportedContentTypeError(SafeFetchError):
    """The response media type is missing or outside the caller's allowlist."""


class InvalidRedirectError(SafeFetchError):
    """A redirect response did not contain a valid Location target."""


@dataclass(frozen=True)
class SafeResponse:
    """A detached, size-bounded response returned by :func:`safe_get`."""

    status_code: int
    headers: Mapping[str, str]
    content: bytes
    url: str
    encoding: str = "utf-8"

    @property
    def text(self):
        try:
            return self.content.decode(self.encoding or "utf-8", errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")

    @property
    def ok(self):
        return self.status_code < 400

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)
        return None


@dataclass(frozen=True)
class _Destination:
    """A validated request target bound to a globally routable address."""

    url: str
    scheme: str
    host: str
    port: int
    address: str
    target: str
    origin: tuple


def _reject_control_characters(value):
    return any(ord(char) <= 32 or ord(char) == 127 for char in value)


def _reject_header_control_characters(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in str(value))


def _reject_ambiguous_host_characters(hostname):
    """Reject invisible/format characters that make a host ambiguous.

    Characters such as a zero-width space or a soft hyphen are silently
    dropped by IDNA normalisation.  Accepting them would let one spelling of a
    host mean different things to different consumers, so they are refused.
    """
    for char in hostname:
        if ord(char) < 128:
            continue
        if unicodedata.category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp", "Zs"}:
            return True
    return False


def _canonical_ascii_hostname(hostname):
    """Return the single canonical ASCII hostname used by every layer.

    The ``idna`` package (the same implementation ``urllib3``/``requests``
    use) produces the punycode form.  The built-in ``"idna"`` codec is *not*
    used because it disagrees with it -- for example ``faß.de`` becomes
    ``fass.de`` there but ``xn--fa-hia.de`` here.
    """
    if hostname.isascii():
        return hostname.lower()

    if _idna is None:  # pragma: no cover - defensive only.
        raise UnsafeURLError("URL host is malformed")

    if _reject_ambiguous_host_characters(hostname):
        raise UnsafeURLError("URL host contains ambiguous characters")

    try:
        remapped = _idna.uts46_remap(
            hostname, std3_rules=True, transitional=False
        )
        encoded = _idna.encode(remapped, uts46=True, std3_rules=True)
        canonical = encoded.decode("ascii").lower()
        decoded = _idna.decode(canonical)
    except Exception as error:
        raise UnsafeURLError("URL host is malformed") from error

    if decoded.lower() != remapped.lower():
        raise UnsafeURLError("URL host is ambiguous")
    return canonical


def _validated_hostname(raw_hostname):
    """Return an ASCII hostname/IP literal or reject malformed input."""
    if not isinstance(raw_hostname, str) or not raw_hostname:
        raise UnsafeURLError("URL host is missing or malformed")
    if _reject_control_characters(raw_hostname):
        raise UnsafeURLError("URL host contains invalid characters")

    hostname = raw_hostname.rstrip(".")
    if not hostname:
        raise UnsafeURLError("URL host is missing or malformed")

    # IPv6 literals must be parsed as addresses rather than IDNA hostnames.
    if ":" in hostname:
        try:
            return str(ipaddress.ip_address(hostname)), True
        except ValueError as error:
            raise UnsafeURLError("URL host is malformed") from error

    ascii_hostname = _canonical_ascii_hostname(hostname)

    labels = ascii_hostname.split(".")
    if len(ascii_hostname) > 253 or any(not label for label in labels):
        raise UnsafeURLError("URL host is malformed")
    if any(not _HOST_LABEL_RE.fullmatch(label) for label in labels):
        raise UnsafeURLError("URL host is malformed")

    # A dotted numeric host that is not a valid IP literal is ambiguous and
    # must not be treated as an ordinary DNS name.
    if all(label.replace("-", "").isdigit() for label in labels):
        try:
            return str(ipaddress.ip_address(ascii_hostname)), True
        except ValueError as error:
            raise UnsafeURLError("URL host is malformed") from error

    # A single-label DNS name is commonly resolved through local search
    # domains and is not an appropriate public-web destination.
    if len(labels) < 2:
        raise UnsafeURLError("URL host is malformed")

    return ascii_hostname, False


def validate_url(url):
    """Validate URL structure and return ``(parsed_url, host, is_ip_literal)``.

    The returned host is the canonical ASCII hostname (or IP literal) that
    every transport layer must use.  This function does not perform DNS
    resolution.  Network-capable callers must use :func:`safe_get`, which
    additionally validates every resolved address and every redirect target.
    """
    if not isinstance(url, str) or not url or _reject_control_characters(url):
        raise UnsafeURLError("URL is missing or malformed")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except (TypeError, ValueError) as error:
        raise UnsafeURLError("URL is malformed") from error

    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UnsafeURLError("URL scheme is not allowed")
    if parsed.username is not None or parsed.password is not None:
        raise UnsafeURLError("URL userinfo is not allowed")
    if not parsed.netloc:
        raise UnsafeURLError("URL host is missing or malformed")

    if port is not None and port not in ALLOWED_PORTS:
        raise UnsafeURLError("URL port is not allowed")
    if port is not None:
        expected_port = 443 if scheme == "https" else 80
        if port != expected_port:
            raise UnsafeURLError("URL port is not allowed for its scheme")

    host, is_ip_literal = _validated_hostname(parsed.hostname)
    return parsed, host, is_ip_literal


def _address_is_global(address):
    """Return whether an IPv4/IPv6 address is safe for public egress."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False

    # IPv4-mapped IPv6 is accepted by some socket stacks as an alternate IPv4
    # route.  Reject it outright so it cannot bypass IPv4 classification.
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return False
        # Transition/synthesis forms can tunnel an embedded IPv4 address.
        # They are not needed for ordinary public-web research and would make
        # address classification ambiguous.
        if ip.sixtofour is not None or ip.teredo is not None:
            return False
        if ip in ipaddress.ip_network("64:ff9b::/96"):
            return False

    if (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    return bool(ip.is_global)


def resolve_public_addresses(host, port, resolver=None):
    """Resolve a host and reject the entire result if any address is unsafe."""
    resolve = resolver or socket.getaddrinfo
    try:
        try:
            results = resolve(host, port, type=socket.SOCK_STREAM)
        except TypeError:
            # Keep simple two-argument resolver fakes injectable while using
            # the standard socket API in production.
            results = resolve(host, port)
    except (OSError, TypeError, ValueError) as error:
        raise UnsafeHostError("Host could not be resolved safely") from error
    if not results:
        raise UnsafeHostError("Host could not be resolved safely")

    addresses = []
    for result in results:
        try:
            sockaddr = result[4]
            address = sockaddr[0]
        except (IndexError, TypeError) as error:
            raise UnsafeHostError("Host resolution returned malformed data") from error
        if not _address_is_global(address):
            raise UnsafeHostError("Host resolved to a non-public address")
        if address not in addresses:
            addresses.append(address)

    if not addresses:
        raise UnsafeHostError("Host could not be resolved safely")
    return addresses


def _validate_destination(url, resolver):
    parsed, host, is_ip_literal = validate_url(url)
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    if is_ip_literal:
        if not _address_is_global(host):
            raise UnsafeHostError("Host resolved to a non-public address")
        return parsed, host
    resolve_public_addresses(host, port, resolver=resolver)
    return parsed, host


def _authority(host, port, scheme):
    """Return the URL authority for a canonical host."""
    value = f"[{host}]" if ":" in host else host
    default_port = 443 if scheme == "https" else 80
    if port != default_port:
        value = f"{value}:{port}"
    return value


def _requote_target(value):
    """Percent-encode a URI component while preserving valid escapes."""
    if not value:
        return value
    parts = value.split("%")
    rebuilt = [parts[0]]
    for chunk in parts[1:]:
        escape = chunk[:2]
        if (
            len(escape) != 2
            or escape[0] not in _HEX_DIGITS
            or escape[1] not in _HEX_DIGITS
        ):
            raise UnsafeURLError("URL contains an invalid percent-escape")
        decoded = chr(int(escape, 16))
        if decoded in _UNRESERVED_CHARACTERS:
            rebuilt.append(decoded + chunk[2:])
        else:
            rebuilt.append("%" + chunk)
    return quote("".join(rebuilt), safe=_TARGET_SAFE_CHARACTERS)


def _append_query_params(url, params):
    """Append caller supplied query parameters to a URL."""
    if params is None:
        return url
    if isinstance(params, str):
        encoded = params
    else:
        try:
            encoded = urlencode(params, doseq=True)
        except (TypeError, ValueError) as error:
            raise UnsafeURLError("URL query parameters are malformed") from error
    if not encoded:
        return url
    separator = "&" if urlsplit(url).query else "?"
    return f"{url}{separator}{encoded}"


def _prepare_destination(url, resolver):
    """Validate ``url`` and bind it to a globally routable address.

    The resolver is consulted exactly once here.  The returned address is the
    only address the transport is allowed to connect to.
    """
    parsed, host, is_ip_literal = validate_url(url)
    scheme = parsed.scheme.lower()
    port = parsed.port or (443 if scheme == "https" else 80)

    if is_ip_literal:
        if not _address_is_global(host):
            raise UnsafeHostError("Host resolved to a non-public address")
        address = host
    else:
        addresses = resolve_public_addresses(host, port, resolver=resolver)
        address = addresses[0]

    path = _requote_target(parsed.path or "/")
    query = _requote_target(parsed.query) if parsed.query else ""
    target = path + (f"?{query}" if query else "")
    canonical_url = urlunsplit(
        (scheme, _authority(host, port, scheme), path, query, "")
    )
    return _Destination(
        url=canonical_url,
        scheme=scheme,
        host=host,
        port=port,
        address=address,
        target=target,
        origin=(scheme, host, port),
    )


def _require_finite_positive(value, name):
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be a positive number") from error
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{name} must be a positive number")
    return number


def _require_bounded_int(value, name, minimum):
    """Return ``value`` as an integer that is finite and at least ``minimum``."""
    try:
        number = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be an integer") from error
    try:
        exact = float(value) == number
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be an integer") from error
    if not exact or number < minimum:
        raise ValueError(f"{name} must be an integer of at least {minimum}")
    return number


def _supports_tls_server_name():
    """Return whether urllib3 can separate the peer address from the TLS name.

    urllib3 1.x derives the TLS server name from the connection host, which
    would send the pinned IP address as SNI and break certificate
    verification.  The pinned transport refuses to run in that case.
    """
    try:
        parameters = inspect.signature(
            urllib3.connection.HTTPSConnection.__init__
        ).parameters
    except (TypeError, ValueError):  # pragma: no cover - defensive only.
        return False
    return "server_hostname" in parameters


def _normalised_timeout(timeout):
    if isinstance(timeout, (tuple, list)):
        if len(timeout) != 2:
            raise ValueError("timeout must contain connect and read values")
        connect_timeout, read_timeout = timeout
    else:
        connect_timeout = DEFAULT_CONNECT_TIMEOUT
        read_timeout = timeout

    try:
        connect_timeout = float(connect_timeout)
        read_timeout = float(read_timeout)
    except (TypeError, ValueError) as error:
        raise ValueError("timeout values must be positive numbers") from error
    if not math.isfinite(connect_timeout) or not math.isfinite(read_timeout):
        raise ValueError("timeout values must be finite")
    if connect_timeout <= 0 or read_timeout <= 0:
        raise ValueError("timeout values must be positive numbers")
    return connect_timeout, read_timeout


def _close_response(response):
    close = getattr(response, "close", None)
    if callable(close):
        close()


def _content_encoding(response):
    headers = CaseInsensitiveDict(getattr(response, "headers", {}) or {})
    value = headers.get("Content-Encoding", "")
    if value is None:
        return ""
    return str(value).strip().lower()


def _content_length(response):
    headers = CaseInsensitiveDict(getattr(response, "headers", {}) or {})
    value = headers.get("Content-Length")
    if value is None:
        return None
    try:
        length = int(str(value).strip())
    except (TypeError, ValueError) as error:
        raise SafeFetchError("Response Content-Length is malformed") from error
    if length < 0:
        raise SafeFetchError("Response Content-Length is malformed")
    return length


def _response_encoding(response):
    headers = CaseInsensitiveDict(getattr(response, "headers", {}) or {})
    match = _CHARSET_RE.search(str(headers.get("Content-Type", "")))
    if match:
        return match.group(1).strip("\"'") or "utf-8"
    encoding = getattr(response, "encoding", None)
    return str(encoding or "utf-8")


def _response_content_type(response):
    """Return the normalized response media type, or ``None`` if absent."""
    headers = CaseInsensitiveDict(getattr(response, "headers", {}) or {})
    value = headers.get("Content-Type")
    if value is None:
        return None
    media_type = str(value).split(";", 1)[0].strip().lower()
    if not media_type or "/" not in media_type:
        raise UnsupportedContentTypeError(
            "Response Content-Type is missing or malformed"
        )
    left, right = media_type.split("/", 1)
    if not left or not right or any(char.isspace() for char in media_type):
        raise UnsupportedContentTypeError(
            "Response Content-Type is missing or malformed"
        )
    return media_type


def _validate_content_type(response, allowed_content_types):
    """Require a successful response to use one approved media type."""
    allowed = frozenset(
        str(item).strip().lower()
        for item in (allowed_content_types or ())
        if str(item).strip()
    )
    if not allowed:
        raise UnsupportedContentTypeError(
            "No response media type is allowed for this fetch"
        )
    media_type = _response_content_type(response)
    if media_type is None or media_type not in allowed:
        raise UnsupportedContentTypeError(
            "Response media type is not allowed for this fetch"
        )
    return media_type


def _tighten_read_timeout(response, remaining):
    """Best effort: shorten the socket timeout to the remaining budget."""
    raw = getattr(response, "raw", None)
    connection = getattr(raw, "_connection", None)
    sock = getattr(connection, "sock", None)
    setter = getattr(sock, "settimeout", None)
    if not callable(setter):
        return
    try:
        setter(max(0.001, float(remaining)))
    except (OSError, TypeError, ValueError):
        pass


def _read_bounded_body(response, max_body_bytes, deadline=None):
    """Stream at most ``max_body_bytes`` bytes from a response."""
    content_encoding = _content_encoding(response)
    if content_encoding and content_encoding not in {"identity", "none"}:
        raise CompressedResponseError("Compressed responses are not allowed")

    content_length = _content_length(response)
    if content_length is not None and content_length > max_body_bytes:
        raise ResponseTooLargeError("Response body exceeds the configured limit")

    body = bytearray()
    iterator = response.iter_content(chunk_size=64 * 1024)
    for chunk in iterator:
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise FetchDeadlineError("Public fetch deadline exceeded")
            _tighten_read_timeout(response, remaining)
        if not chunk:
            continue
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            raise SafeFetchError("Response body is malformed")
        chunk = bytes(chunk)
        if len(body) + len(chunk) > max_body_bytes:
            raise ResponseTooLargeError("Response body exceeds the configured limit")
        body.extend(chunk)
    if deadline is not None and time.monotonic() >= deadline:
        raise FetchDeadlineError("Public fetch deadline exceeded")
    return bytes(body)


def _effective_url(response, fallback):
    effective_url = getattr(response, "url", None)
    if not isinstance(effective_url, str) or not effective_url:
        return fallback
    return effective_url


def _validate_connected_peer(response):
    """Reject a connection that landed on a non-public peer address.

    This is defense-in-depth for the pinned transport: the pool is created for
    the validated address, so the peer must be that address.  Test doubles and
    some custom adapters do not expose a peer socket, in which case the
    pre-connect DNS validation remains authoritative.
    """
    raw = getattr(response, "raw", None)
    connection = getattr(raw, "_connection", None)
    sock = getattr(connection, "sock", None)
    getpeername = getattr(sock, "getpeername", None)
    if not callable(getpeername):
        return
    try:
        peer = getpeername()
        address = peer[0]
    except (OSError, TypeError, IndexError) as error:
        raise UnsafeHostError("Connected peer could not be validated") from error
    if not _address_is_global(address):
        raise UnsafeHostError("Connected peer is not a public address")


def _header_names(headers):
    """Return normalized header names from a mapping-like object."""
    try:
        return {
            str(name).strip().lower()
            for name in (headers or {})
        }
    except (TypeError, ValueError):
        return set()


def _mapping_has_entries(mapping):
    """Return whether a mapping-like object carries any usable entry."""
    if mapping is None:
        return False
    try:
        if not mapping:
            return False
    except TypeError:
        return True
    try:
        items = list(mapping.items())
    except AttributeError:
        return True
    return bool(items)


def _session_has_hooks(hooks):
    """Return whether a hook mapping registers at least one callback."""
    if not hooks:
        return False
    try:
        items = list(hooks.items())
    except AttributeError:
        return True
    for _name, callbacks in items:
        if callbacks:
            return True
    return False


def _validated_request_headers(headers):
    """Apply the safe request-header allowlist."""
    validated = {}
    if not headers:
        return validated
    if hasattr(headers, "items"):
        try:
            items = list(headers.items())
        except (AttributeError, TypeError, ValueError) as error:
            raise UnsafeHeaderError("Request headers are malformed") from error
    else:
        try:
            items = [(name, value) for name, value in headers]
        except (TypeError, ValueError) as error:
            raise UnsafeHeaderError("Request headers are malformed") from error
    for name, value in items:
        header_name = str(name).strip()
        if not header_name:
            raise UnsafeHeaderError("Request header name is malformed")
        if header_name.lower() not in ALLOWED_REQUEST_HEADERS:
            raise UnsafeHeaderError(
                f"Request header {header_name!r} is not allowed"
            )
        if _reject_header_control_characters(value):
            raise UnsafeHeaderError(
                f"Request header {header_name!r} has an invalid value"
            )
        validated[header_name] = value
    return validated


def _reject_public_credentials(session, headers):
    """Fail closed if a public request could carry ambient credentials."""
    request_header_names = _header_names(headers)
    sensitive = request_header_names.intersection(_SENSITIVE_REQUEST_HEADERS)
    if sensitive:
        raise UnsafeCredentialError(
            "Credential-bearing request headers are not allowed"
        )

    session_headers = getattr(session, "headers", None)
    session_header_names = _header_names(session_headers)
    sensitive = session_header_names.intersection(_SENSITIVE_REQUEST_HEADERS)
    if sensitive:
        raise UnsafeCredentialError(
            "Credential-bearing session headers are not allowed"
        )

    disallowed = session_header_names.difference(_SESSION_HEADER_ALLOWLIST)
    if disallowed:
        raise UnsafeHeaderError(
            "Session headers are not allowed for public fetches"
        )

    if getattr(session, "auth", None):
        raise UnsafeCredentialError(
            "Authenticated public sessions are not allowed"
        )
    cookies = getattr(session, "cookies", None)
    try:
        has_cookies = bool(cookies)
    except TypeError:
        has_cookies = True
    if has_cookies:
        raise UnsafeCredentialError(
            "Cookie-bearing public sessions are not allowed"
        )


def _configure_public_session(session):
    """Apply the no-proxy/no-ambient-credential/TLS-verification policy."""
    _reject_public_credentials(session, None)

    if _mapping_has_entries(getattr(session, "proxies", None)):
        raise UnsafeProxyError(
            "Explicit proxy configuration is not allowed for public fetches"
        )

    # ``verify`` must be exactly ``True``: a CA bundle path, a truthy proxy
    # object or any other value is not something this helper can reason about.
    if getattr(session, "verify", True) is not True:
        raise TLSVerificationError(
            "TLS certificate verification must remain enabled"
        )

    if getattr(session, "cert", None):
        raise TLSVerificationError(
            "Client certificates are not allowed for public fetches"
        )

    if _mapping_has_entries(getattr(session, "params", None)):
        raise UnsafeCredentialError(
            "Session query parameters are not allowed for public fetches"
        )

    if _session_has_hooks(getattr(session, "hooks", None)):
        raise UnsafeCredentialError(
            "Session hooks are not allowed for public fetches"
        )

    # requests consults HTTP(S)_PROXY, netrc, and other ambient configuration
    # only when trust_env is true.  Disabling it prevents both proxy credential
    # leakage and implicit netrc authentication.
    try:
        session.trust_env = False
    except (AttributeError, TypeError):
        pass
    try:
        session.verify = True
    except (AttributeError, TypeError):
        pass
    try:
        session.proxies = {}
    except (AttributeError, TypeError):
        pass

    _verify_public_session_state(session)
    return session


def _verify_public_session_state(session):
    """Re-check the session after configuration.

    A session that refuses to give up ambient configuration must not be used
    for a public fetch, so the state is verified rather than assumed.
    """
    if getattr(session, "trust_env", False) is not False:
        raise UnsafeProxyError(
            "Ambient proxy or netrc configuration could not be disabled"
        )
    if getattr(session, "verify", None) is not True:
        raise TLSVerificationError(
            "TLS certificate verification must remain enabled"
        )
    if _mapping_has_entries(getattr(session, "proxies", None)):
        raise UnsafeProxyError(
            "Explicit proxy configuration is not allowed for public fetches"
        )
    if getattr(session, "cert", None):
        raise TLSVerificationError(
            "Client certificates are not allowed for public fetches"
        )
    if _mapping_has_entries(getattr(session, "params", None)):
        raise UnsafeCredentialError(
            "Session query parameters are not allowed for public fetches"
        )
    if _session_has_hooks(getattr(session, "hooks", None)):
        raise UnsafeCredentialError(
            "Session hooks are not allowed for public fetches"
        )


class _Transport:
    """Minimal transport interface used by the fetch loop."""

    # ``True`` when the transport controls the effective URL itself.
    trusts_response_url = False

    def request(self, destination, *, headers, timeout, deadline):
        raise NotImplementedError


class _SessionTransport(_Transport):
    """Transport backed by an injected session (test seam only)."""

    trusts_response_url = False

    def __init__(self, session):
        self._session = session

    def request(self, destination, *, headers, timeout, deadline):
        connect_timeout, read_timeout = timeout
        kwargs = {
            "headers": dict(headers),
            "timeout": (connect_timeout, read_timeout),
            "stream": True,
            "allow_redirects": False,
            "proxies": {},
        }
        return self._session.get(destination.url, **kwargs)


class _PinnedResponse:
    """Response facade over a urllib3 response for the pinned transport."""

    def __init__(self, raw, pool, destination):
        self._raw = raw
        self._pool = pool
        self._destination = destination
        self.status_code = int(getattr(raw, "status", 0) or 0)
        self.headers = CaseInsensitiveDict(getattr(raw, "headers", {}) or {})
        self.url = destination.url
        self.closed = False

    @property
    def raw(self):
        return self._raw

    def iter_content(self, chunk_size=1):
        size = chunk_size if isinstance(chunk_size, int) and chunk_size > 0 else 1
        while True:
            chunk = self._raw.read(size)
            if not chunk:
                break
            yield chunk

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            close = getattr(self._raw, "close", None)
            if callable(close):
                close()
        finally:
            close = getattr(self._pool, "close", None)
            if callable(close):
                close()


_SSL_CONTEXT = None


def _ssl_context():
    """Return the shared, strictly verifying TLS context.

    ``check_hostname`` stays enabled, so the TLS stack itself matches the
    certificate against the SNI name that the transport supplies (the
    canonical hostname, never the pinned IP address).  ``commonName`` fallback
    is disabled so only subjectAltName entries are accepted.
    """
    global _SSL_CONTEXT
    if _SSL_CONTEXT is None:
        try:
            context = ssl.create_default_context(cafile=requests.certs.where())
        except (OSError, ssl.SSLError):  # pragma: no cover - defensive only.
            context = ssl.create_default_context()
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        try:
            context.hostname_checks_common_name = False
        except (AttributeError, TypeError):  # pragma: no cover - defensive only.
            pass
        _SSL_CONTEXT = context
    return _SSL_CONTEXT


class _PinnedTransport(_Transport):
    """Production transport that connects to a validated public address.

    The connection pool is created for the validated IP address, so the socket
    can only ever reach that address.  The canonical hostname is still used
    for the ``Host`` header and as the TLS server name, which is also the name
    the certificate is verified against.
    """

    trusts_response_url = True

    def _create_pool(self, destination, connect_timeout, read_timeout):
        timeout = Urllib3Timeout(connect=connect_timeout, read=read_timeout)
        if destination.scheme == "https":
            if not _supports_tls_server_name():
                raise SafeFetchError(
                    "The installed urllib3 cannot bind the TLS server name to "
                    "the canonical hostname"
                )
            return urllib3.HTTPSConnectionPool(
                host=destination.address,
                port=destination.port,
                timeout=timeout,
                maxsize=1,
                block=False,
                retries=False,
                ssl_context=_ssl_context(),
                cert_reqs="CERT_REQUIRED",
                server_hostname=destination.host,
            )
        return urllib3.HTTPConnectionPool(
            host=destination.address,
            port=destination.port,
            timeout=timeout,
            maxsize=1,
            block=False,
            retries=False,
        )

    def request(self, destination, *, headers, timeout, deadline):
        connect_timeout, read_timeout = timeout
        pool = self._create_pool(destination, connect_timeout, read_timeout)
        request_headers = dict(headers)
        request_headers["Host"] = _authority(
            destination.host, destination.port, destination.scheme
        )
        try:
            raw = pool.urlopen(
                "GET",
                destination.target,
                headers=request_headers,
                redirect=False,
                assert_same_host=False,
                preload_content=False,
                decode_content=False,
                retries=False,
                timeout=Urllib3Timeout(
                    connect=connect_timeout, read=read_timeout
                ),
            )
        except Exception:
            pool.close()
            raise
        return _PinnedResponse(raw, pool, destination)


def _fetch_once(
    url,
    *,
    headers,
    timeout,
    params,
    max_body_bytes,
    max_redirects,
    resolver,
    transport,
    allowed_content_types,
    deadline,
):
    current_url = url
    redirect_count = 0
    first_request = True
    request_headers = dict(headers)
    origin = None
    prepared = None

    while True:
        if time.monotonic() >= deadline:
            raise FetchDeadlineError("Public fetch deadline exceeded")

        if prepared is not None:
            destination = prepared
            prepared = None
        else:
            request_url = current_url
            if first_request and params is not None:
                request_url = _append_query_params(current_url, params)
            destination = _prepare_destination(request_url, resolver)
        first_request = False

        if origin is None:
            origin = destination.origin
        elif destination.origin != origin:
            # A redirect that crosses an origin boundary must not carry
            # request state (or headers) to a different origin.
            request_headers = {
                name: value
                for name, value in request_headers.items()
                if str(name).strip().lower() in CROSS_ORIGIN_SAFE_HEADERS
            }

        connect_timeout, read_timeout = timeout
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise FetchDeadlineError("Public fetch deadline exceeded")
        connect_timeout = min(connect_timeout, remaining)
        read_timeout = min(read_timeout, remaining)

        response = transport.request(
            destination,
            headers=request_headers,
            timeout=(connect_timeout, read_timeout),
            deadline=deadline,
        )

        status = int(getattr(response, "status_code", 0) or 0)

        if status in REDIRECT_STATUS_CODES:
            response_headers = getattr(response, "headers", {}) or {}
            location = response_headers.get("Location")

            if not location:
                _close_response(response)
                raise InvalidRedirectError(
                    "Redirect response did not include a Location target"
                )
            if redirect_count >= max_redirects:
                _close_response(response)
                raise TooManyRedirectsError("Redirect limit exceeded")
            next_url = urljoin(destination.url, str(location))
            _close_response(response)

            next_scheme = urlsplit(next_url).scheme.lower()
            if next_scheme not in ALLOWED_SCHEMES:
                raise InvalidRedirectError(
                    "Redirect target uses a scheme that is not allowed"
                )

            # The next destination is validated (scheme, host and resolved
            # address) before another request is made.
            prepared = _prepare_destination(next_url, resolver)
            if destination.scheme == "https" and prepared.scheme == "http":
                raise InvalidRedirectError(
                    "Redirect downgraded an HTTPS request to HTTP"
                )

            current_url = next_url
            redirect_count += 1
            continue

        try:
            _validate_connected_peer(response)
            if status < 400:
                _validate_content_type(response, allowed_content_types)
            body = _read_bounded_body(
                response,
                max_body_bytes,
                deadline=deadline,
            )
            effective_url = _effective_url(response, destination.url)
            # A proxy or custom adapter should not be able to replace the
            # effective URL with an unvalidated destination.
            if not transport.trusts_response_url:
                _validate_destination(effective_url, resolver)
            headers_copy = CaseInsensitiveDict(
                getattr(response, "headers", {}) or {}
            )
            return SafeResponse(
                status_code=status,
                headers=headers_copy,
                content=body,
                url=effective_url,
                encoding=_response_encoding(response),
            )
        finally:
            _close_response(response)


def safe_get(
    url,
    *,
    headers=None,
    timeout=DEFAULT_READ_TIMEOUT,
    params=None,
    max_body_bytes=MAX_RESPONSE_BODY_BYTES,
    max_redirects=MAX_REDIRECTS,
    max_attempts=DEFAULT_MAX_ATTEMPTS,
    retry_delay=1.0,
    session=None,
    resolver=None,
    sleep_fn=None,
    allowed_content_types=DEFAULT_ALLOWED_CONTENT_TYPES,
    max_duration=DEFAULT_MAX_DURATION,
):
    """Fetch a public HTTP(S) URL with SSRF and resource-exhaustion guards.

    DNS is resolved and checked before each request and redirect, and the
    connection is then bound to the validated address so that the host cannot
    be re-pointed between validation and connection.  Automatic redirects are
    disabled; each ``Location`` target is validated separately and an
    HTTPS-to-HTTP downgrade is refused.  Response bodies are streamed under a
    hard byte limit and compressed responses are rejected.  Public sessions
    are unauthenticated, ignore ambient proxy/netrc configuration, and retain
    TLS verification.  Network failures are retried a bounded number of
    times; policy, credential, TLS, content-type, deadline, and size failures
    are not retried.
    """
    if max_body_bytes <= 0:
        raise ValueError("max_body_bytes must be positive")
    max_body_bytes = _require_finite_positive(max_body_bytes, "max_body_bytes")
    max_redirects = _require_bounded_int(max_redirects, "max_redirects", 0)
    max_attempts = _require_bounded_int(max_attempts, "max_attempts", 1)
    max_duration = _require_finite_positive(max_duration, "max_duration")

    connect_timeout, read_timeout = _normalised_timeout(timeout)
    request_timeout = (connect_timeout, read_timeout)
    sleep = sleep_fn or time.sleep

    request_headers = _validated_request_headers(headers)

    if session is None:
        transport = _PinnedTransport()
    else:
        _reject_public_credentials(session, request_headers)
        _configure_public_session(session)
        transport = _SessionTransport(session)

    deadline = time.monotonic() + max_duration
    for attempt in range(max_attempts):
        try:
            return _fetch_once(
                url,
                headers=request_headers,
                timeout=request_timeout,
                params=params,
                max_body_bytes=max_body_bytes,
                max_redirects=max_redirects,
                resolver=resolver,
                transport=transport,
                allowed_content_types=allowed_content_types,
                deadline=deadline,
            )
        except (Urllib3SSLError, requests.exceptions.SSLError, ssl.SSLError):
            # Certificate failures are security failures, not transient
            # transport failures.  Never retry them.
            raise FetchRequestError(
                "Public HTTPS request failed TLS verification"
            ) from None
        except (requests.RequestException, Urllib3HTTPError, OSError):
            if attempt + 1 < max_attempts:
                try:
                    delay = max(0.0, float(retry_delay)) * (2 ** attempt)
                except (TypeError, ValueError):
                    delay = float(attempt + 1)
                if not math.isfinite(delay) or time.monotonic() + delay >= deadline:
                    break
                sleep(delay)

    # Redact request-library exception text, which can contain full URLs,
    # query strings, or proxy credentials.
    raise FetchRequestError("HTTP request failed after bounded retries") from None


__all__ = [
    "ALLOWED_PORTS",
    "ALLOWED_REQUEST_HEADERS",
    "ALLOWED_SCHEMES",
    "CROSS_ORIGIN_SAFE_HEADERS",
    "CompressedResponseError",
    "DEFAULT_ALLOWED_CONTENT_TYPES",
    "DEFAULT_CONNECT_TIMEOUT",
    "DEFAULT_MAX_ATTEMPTS",
    "DEFAULT_MAX_DURATION",
    "DEFAULT_READ_TIMEOUT",
    "FetchDeadlineError",
    "FetchRequestError",
    "InvalidRedirectError",
    "MAX_REDIRECTS",
    "MAX_RESPONSE_BODY_BYTES",
    "ResponseTooLargeError",
    "SafeFetchError",
    "SafeResponse",
    "TLSVerificationError",
    "TooManyRedirectsError",
    "UnsafeCredentialError",
    "UnsafeHeaderError",
    "UnsafeHostError",
    "UnsafeProxyError",
    "UnsafeURLError",
    "UnsupportedContentTypeError",
    "resolve_public_addresses",
    "safe_get",
    "validate_url",
]
