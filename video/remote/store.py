"""Durable object storage and optimistic remote-job repository."""
from __future__ import annotations

import hashlib
import json
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from video.remote.protocol import JobProtocolError, canonical_json, validate_transition


class StoreConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class StoredObject:
    data: bytes
    etag: str


class LocalObjectStore:
    """Deterministic test/development backend; production uses R2ObjectStore."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _path(self, key):
        if not isinstance(key, str) or key.startswith(("/", "\\")) or ".." in Path(key).parts:
            raise ValueError("object_key_invalid")
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise ValueError("object_key_outside_store")
        return path

    def get_bytes(self, key):
        path = self._path(key)
        try:
            data = path.read_bytes()
        except FileNotFoundError as error:
            raise KeyError(key) from error
        return StoredObject(data, hashlib.sha256(data).hexdigest())

    def put_bytes(self, key, data, *, expected_etag=None, if_none_match=False):
        if not isinstance(data, bytes):
            raise TypeError("object data must be bytes")
        path = self._path(key)
        with self._lock:
            exists = path.exists()
            if if_none_match and exists:
                raise StoreConflict(key)
            if expected_etag is not None:
                if not exists or hashlib.sha256(path.read_bytes()).hexdigest() != expected_etag:
                    raise StoreConflict(key)
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(path.name + f".tmp-{threading.get_ident()}")
            temporary.write_bytes(data)
            os.replace(temporary, path)
        return StoredObject(data, hashlib.sha256(data).hexdigest())


class JobRepository:
    def __init__(self, store):
        self.store = store

    def _request_key(self, job_id):
        return f"jobs/{job_id}/request.json"

    def _state_key(self, job_id):
        return f"jobs/{job_id}/state.json"

    def create(self, envelope):
        body = envelope["job"]
        key = self._request_key(body["job_id"])
        payload = canonical_json(envelope)
        try:
            existing = self.store.get_bytes(key)
        except KeyError:
            existing = None
        if existing is not None:
            current = json.loads(existing.data.decode("utf-8"))
            if current["job"]["idempotency_key"] != body["idempotency_key"]:
                raise StoreConflict("idempotency_key_reused_for_different_job")
            self._ensure_state(body)
            return current, False
        try:
            self.store.put_bytes(key, payload, if_none_match=True)
        except StoreConflict:
            current, _ = self.get_request(body["job_id"])
            if current["job"]["idempotency_key"] != body["idempotency_key"]:
                raise StoreConflict("idempotency_key_reused_for_different_job")
            return current, False
        self._ensure_state(body)
        return envelope, True

    def _ensure_state(self, body):
        try:
            self.get_state(body["job_id"])
            return
        except KeyError:
            pass
        state = {
            "schema_version": 1, "job_id": body["job_id"], "candidate_id": body["candidate_id"],
            "idempotency_key": body["idempotency_key"], "state": "CREATED",
            "revision": 0, "heartbeat": 0, "history": ["CREATED"],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "diagnostics": [], "artifacts": {},
        }
        self.store.put_bytes(self._state_key(body["job_id"]), canonical_json(state), if_none_match=True)
        self.transition(body["job_id"], "QUEUED", expected_revision=0)

    def get_request(self, job_id):
        stored = self.store.get_bytes(self._request_key(job_id))
        return json.loads(stored.data.decode("utf-8")), stored.etag

    def get_state(self, job_id):
        stored = self.store.get_bytes(self._state_key(job_id))
        return json.loads(stored.data.decode("utf-8")), stored.etag

    def transition(self, job_id, target, *, expected_revision=None, diagnostic=None):
        state, etag = self.get_state(job_id)
        if expected_revision is not None and state["revision"] != expected_revision:
            raise StoreConflict("job_revision_conflict")
        validate_transition(state["state"], target)
        state["state"] = target
        state["revision"] += 1
        state["heartbeat"] += 1
        state["history"].append(target)
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        if diagnostic:
            safe = {"type": str(diagnostic.get("type", "job"))[:80],
                    "message": str(diagnostic.get("message", ""))[:500]}
            state["diagnostics"].append(safe)
        self.store.put_bytes(self._state_key(job_id), canonical_json(state), expected_etag=etag)
        return state

    def heartbeat(self, job_id):
        state, etag = self.get_state(job_id)
        if state["state"] in {"COMPLETED", "FAILED", "REVIEW_REQUIRED", "CANCELLED"}:
            raise JobProtocolError("terminal_job_cannot_heartbeat")
        state["heartbeat"] += 1
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        self.store.put_bytes(self._state_key(job_id), canonical_json(state), expected_etag=etag)
        return state

    def put_artifact(self, job_id, name, data, content_type):
        if not isinstance(name, str) or not name or "/" in name or "\\" in name or name.startswith("."):
            raise ValueError("artifact_name_invalid")
        digest = hashlib.sha256(data).hexdigest()
        key = f"jobs/{job_id}/artifacts/{name}"
        self.store.put_bytes(key, data)
        state, etag = self.get_state(job_id)
        state["artifacts"][name] = {
            "key": key, "sha256": digest, "size": len(data), "content_type": content_type,
        }
        state["revision"] += 1
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        self.store.put_bytes(self._state_key(job_id), canonical_json(state), expected_etag=etag)
        return state["artifacts"][name]

    def get_artifact(self, job_id, name):
        state, _ = self.get_state(job_id)
        metadata = state["artifacts"].get(name)
        if metadata is None:
            raise KeyError(name)
        stored = self.store.get_bytes(metadata["key"])
        if len(stored.data) != metadata["size"] or hashlib.sha256(stored.data).hexdigest() != metadata["sha256"]:
            raise JobProtocolError("artifact_checksum_mismatch")
        return stored.data, metadata

