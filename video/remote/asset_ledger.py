"""Candidate-bound asset rights and integrity ledger."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from urllib.parse import urlsplit

ALLOWED_LICENSES = {
    "CC0-1.0", "CC-BY-4.0", "CC-BY-SA-4.0", "Public-Domain",
    "Pexels-License", "Manufacturer-Editorial-Permission", "User-Owned",
    "Original-Generated",
}
REQUIRED_FIELDS = {
    "asset_id", "source_url", "creator", "license", "attribution_requirements",
    "downloaded_at", "local_path", "candidate_id", "permitted_usage",
    "verification_status", "sha256", "size", "media_type",
}


class AssetRightsError(ValueError):
    pass


def file_digest(data):
    return hashlib.sha256(data).hexdigest()


def validate_asset_url(url):
    if url.startswith(("generated://", "user://")):
        return url
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host or parsed.username:
        raise AssetRightsError("asset_source_url_invalid")
    if host in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be"}:
        raise AssetRightsError("arbitrary_youtube_download_forbidden")
    return url


class AssetRightsLedger:
    def __init__(self, candidate_id):
        self.candidate_id = candidate_id
        self.entries = []

    def register(
        self, asset_id, source_url, creator, license_name, attribution,
        local_path, permitted_usage, data, media_type, *, verified=False,
        downloaded_at=None,
    ):
        validate_asset_url(source_url)
        if license_name not in ALLOWED_LICENSES:
            raise AssetRightsError("asset_license_unverified")
        if verified and license_name in {"Manufacturer-Editorial-Permission", "User-Owned"} and not attribution.strip():
            raise AssetRightsError("asset_permission_evidence_required")
        if not isinstance(permitted_usage, str) or not permitted_usage.strip():
            raise AssetRightsError("asset_usage_required")
        if not isinstance(local_path, str) or ".." in local_path.replace("\\", "/").split("/"):
            raise AssetRightsError("asset_local_path_invalid")
        entry = {
            "asset_id": asset_id, "source_url": source_url, "creator": creator,
            "license": license_name, "attribution_requirements": attribution,
            "downloaded_at": downloaded_at or datetime.now(timezone.utc).isoformat(),
            "local_path": local_path, "candidate_id": self.candidate_id,
            "permitted_usage": permitted_usage,
            "verification_status": "VERIFIED" if verified else "REVIEW_REQUIRED",
            "sha256": file_digest(data), "size": len(data), "media_type": media_type,
        }
        if any(item["asset_id"] == asset_id for item in self.entries):
            raise AssetRightsError("asset_id_duplicate")
        self.entries.append(entry)
        return entry

    def require_verified(self):
        unresolved = [entry["asset_id"] for entry in self.entries if entry["verification_status"] != "VERIFIED"]
        if unresolved:
            raise AssetRightsError("asset_rights_unresolved:" + ",".join(unresolved))
        return self.entries

    def to_dict(self):
        return {
            "schema_version": 1, "candidate_id": self.candidate_id,
            "assets": list(self.entries),
        }

    @classmethod
    def validate(cls, value, candidate_id):
        if not isinstance(value, dict) or value.get("candidate_id") != candidate_id:
            raise AssetRightsError("ledger_candidate_mismatch")
        seen = set()
        for entry in value.get("assets", []):
            if set(entry) != REQUIRED_FIELDS:
                raise AssetRightsError("ledger_fields_invalid")
            if entry["candidate_id"] != candidate_id or entry["asset_id"] in seen:
                raise AssetRightsError("ledger_identity_invalid")
            seen.add(entry["asset_id"])
            validate_asset_url(entry["source_url"])
            if entry["license"] not in ALLOWED_LICENSES:
                raise AssetRightsError("ledger_license_invalid")
            if entry["verification_status"] not in {"VERIFIED", "REVIEW_REQUIRED", "REJECTED"}:
                raise AssetRightsError("ledger_status_invalid")
        return True
