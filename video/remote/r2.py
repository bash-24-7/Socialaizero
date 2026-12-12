"""Minimal S3-compatible object store adapter using AWS Signature Version 4.

Works with Cloudflare R2 (region ``auto``, origin-only endpoint) and with
free no-card alternatives such as Supabase Storage (path-style endpoint
``https://<ref>.storage.supabase.co/storage/v1/s3`` plus the project
region). Env names keep their historical ``R2_*`` spelling; ``R2_REGION``
selects the signing region (default ``auto``).
"""
from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timezone
from urllib.parse import quote, urlparse

import requests

from video.remote.store import StoreConflict, StoredObject


def _sign(key, value):
    return hmac.new(key, value.encode("utf-8"), hashlib.sha256).digest()


class R2ObjectStore:
    """Private R2 bucket access; redirects are never followed with credentials."""

    def __init__(self, endpoint, bucket, access_key_id, secret_access_key, *, prefix="socialai", session=None, timeout=90, region="auto"):
        parsed = urlparse(endpoint)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username:
            raise ValueError("R2_ENDPOINT_must_be_an_https_origin")
        self.endpoint_path = parsed.path.rstrip("/")
        self.region = str(region or "auto").strip() or "auto"
        if not bucket or not access_key_id or not secret_access_key:
            raise ValueError("R2_credentials_or_bucket_missing")
        self.endpoint = endpoint.rstrip("/")
        self.bucket = bucket
        self.access_key_id = access_key_id
        self.secret_access_key = secret_access_key.encode("utf-8")
        self.prefix = prefix.strip("/")
        self.session = session or requests
        self.timeout = timeout

    @classmethod
    def from_environ(cls, env, **kwargs):
        return cls(
            env["R2_ENDPOINT"], env["R2_BUCKET"], env["R2_ACCESS_KEY_ID"],
            env["R2_SECRET_ACCESS_KEY"], prefix=env.get("R2_PREFIX", "socialai"),
            region=kwargs.pop("region", None) or env.get("R2_REGION") or env.get("S3_REGION") or "auto",
            **kwargs,
        )

    def _key(self, key):
        if not isinstance(key, str) or key.startswith(("/", "\\")) or ".." in key.split("/"):
            raise ValueError("object_key_invalid")
        return f"{self.prefix}/{key}" if self.prefix else key

    def _request(self, method, key, data=b"", conditional=None):
        object_key = self._key(key)
        host = urlparse(self.endpoint).netloc
        canonical_uri = quote(f"{self.endpoint_path}/{self.bucket}/{object_key}", safe="/-_.~")
        now = datetime.now(timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        payload_hash = hashlib.sha256(data).hexdigest()
        headers = {
            "host": host, "x-amz-content-sha256": payload_hash, "x-amz-date": amz_date,
        }
        if conditional:
            headers.update({name.lower(): value for name, value in conditional.items()})
        signed_names = sorted(headers)
        canonical_headers = "".join(f"{name}:{' '.join(headers[name].split())}\n" for name in signed_names)
        signed_headers = ";".join(signed_names)
        canonical = "\n".join([
            method, canonical_uri, "", canonical_headers, signed_headers, payload_hash,
        ])
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        string_to_sign = "\n".join([
            "AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        ])
        date_key = _sign(("AWS4" + self.secret_access_key.decode("utf-8")).encode("utf-8"), date_stamp)
        region_key = _sign(date_key, self.region)
        service_key = _sign(region_key, "s3")
        signing_key = _sign(service_key, "aws4_request")
        signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        headers["authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self.access_key_id}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )
        origin = f"{urlparse(self.endpoint).scheme}://{host}"
        response = self.session.request(
            method, origin + canonical_uri, headers=headers, data=data,
            timeout=self.timeout, allow_redirects=False,
        )
        if response.status_code in (409, 412):
            raise StoreConflict(key)
        if response.status_code == 404:
            raise KeyError(key)
        if response.status_code not in (200, 201, 204):
            raise RuntimeError(f"R2 request failed with HTTP {response.status_code}")
        return response

    def get_bytes(self, key):
        response = self._request("GET", key)
        etag = (response.headers.get("etag") or response.headers.get("ETag") or "").strip('"')
        if not etag:
            raise RuntimeError("R2 response omitted ETag")
        return StoredObject(response.content, etag)

    def put_bytes(self, key, data, *, expected_etag=None, if_none_match=False):
        if not isinstance(data, bytes):
            raise TypeError("object data must be bytes")
        conditional = {}
        if expected_etag is not None:
            conditional["If-Match"] = expected_etag
        if if_none_match:
            conditional["If-None-Match"] = "*"
        response = self._request("PUT", key, data, conditional)
        etag = (response.headers.get("etag") or response.headers.get("ETag") or "").strip('"')
        if not etag:
            raise RuntimeError("R2 response omitted ETag")
        return StoredObject(data, etag)
