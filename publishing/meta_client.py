"""Shared Meta Graph API client.

Credentials are never printed or logged. All HTTP errors, Meta API errors,
network errors and timeouts are converted to structured exceptions.
"""

import os
import requests
from pathlib import Path

from publishing import dry_run_guard
from secrets_loader import get_secret, load_public_environment

BASE_DIR = Path.home() / "SocialAI-Zero"
# Retained for compatibility with isolated-test path redirection. Credential
# resolution itself is owned by :mod:`secrets_loader`.
ENV_FILE = BASE_DIR / ".env"
load_public_environment()


class MetaAPIError(Exception):
    """Base error for Meta Graph API failures."""


class MetaHTTPError(MetaAPIError):
    """HTTP-level Meta Graph API error."""


class MetaAPIErrorWithStatus(MetaHTTPError):
    """Meta API error containing an HTTP status and body."""


class MetaNetworkError(MetaAPIError):
    """Network-level Meta Graph API error."""


class MetaNetworkTimeoutError(MetaNetworkError):
    """Meta Graph API request timed out."""


class LegacyGraphPublishingDisabled(MetaAPIError):
    """Raised when a retired direct Graph publication action is attempted.

    SocialAI Zero's canonical publication path is the Meta Business Suite
    Android workflow. The historical Graph coordinator bypassed that path's
    exact-image, reservation, identity, and reconciliation controls, so
    mutating Graph requests are quarantined rather than treated as a second
    production publisher.
    """


class MetaClient:
    def __init__(self, version=None, timeout=None):
        self.version = version or os.getenv("META_GRAPH_API_VERSION", "v22.0")
        self.timeout = timeout or float(os.getenv("META_REQUEST_TIMEOUT", "30"))
        self.session = requests.Session()

    @staticmethod
    def _redact(text, token):
        if not token:
            return str(text)
        return str(text).replace(token, "[REDACTED]")

    def request(self, method, path, token, params=None, json_body=None):
        # Direct Graph publication is retired. Keep a read-only GET facility
        # for compatibility, but reject every mutating request before the
        # shared dry-run guard or the HTTP boundary can be reached. The
        # canonical publisher is Meta Business Suite Android.
        if str(method).strip().upper() != "GET":
            raise LegacyGraphPublishingDisabled(
                "Direct Meta Graph API publishing is disabled; use the "
                "Meta Business Suite Android publisher."
            )
        # Lowest HTTP boundary: even a read-only direct caller cannot issue
        # a request in dry-run or malformed configuration.
        dry_run_guard.assert_publish_action_allowed(action="meta_graph_request")
        if not isinstance(token, str) or not token.strip():
            raise ValueError("Access token is required.")

        if not path.startswith("/"):
            path = "/" + path

        url = f"https://graph.facebook.com/{self.version}{path}"
        body = dict(json_body or {})
        body["access_token"] = token

        try:
            response = self.session.request(
                method.upper(),
                url,
                params=params,
                json=body,
                timeout=self.timeout,
            )
        except requests.Timeout as error:
            raise MetaNetworkTimeoutError(
                f"Meta API request timed out after {self.timeout}s: "
                f"{self._redact(error, token)}"
            ) from error
        except requests.RequestException as error:
            raise MetaNetworkError(
                f"Meta API request failed: {self._redact(error, token)}"
            ) from error

        if response.status_code >= 400:
            text = self._redact(response.text, token)[:500]
            raise MetaHTTPError(
                f"Meta API HTTP {response.status_code}: {text}"
            )

        try:
            result = response.json()
        except (ValueError, TypeError):
            result = response.text

        if isinstance(result, dict) and result.get("error"):
            error = result["error"]
            message = self._redact(
                str(error.get("message", "")), token
            )[:500]
            raise MetaAPIError(
                f"Meta API error code={error.get('code', 'unknown')} "
                f"type={error.get('type', 'unknown')}: {message}"
            )

        return result

    def post_feed(self, page_id, message, access_token):
        return self.request(
            "POST",
            f"/{page_id}/feed",
            access_token,
            json_body={"message": message},
        )

    def post_page_photo(self, page_id, image_url, caption, access_token):
        return self.request(
            "POST",
            f"/{page_id}/photos",
            access_token,
            json_body={
                "published": 1,
                "image_url": image_url,
                "caption": caption or "",
            },
        )

    def create_instagram_media(self, account_id, image_url, caption, access_token):
        return self.request(
            "POST",
            f"/{account_id}/media",
            access_token,
            json_body={
                "image_url": image_url,
                "caption": caption or "",
                "is_carousel_item": False,
            },
        )

    def publish_instagram_media(self, account_id, creation_id, access_token):
        return self.request(
            "POST",
            f"/{account_id}/media_publish",
            access_token,
            json_body={"creation_id": creation_id},
        )


def get_meta_config(name, required=True):
    value = get_secret(name)
    if required and (value is None or not str(value).strip()):
        raise ValueError(f"{name} is required for Meta publishing.")
    return value
