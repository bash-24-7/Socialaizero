"""Phone-owned remote submission, monitoring, recovery, and artifact verification."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import zipfile
from datetime import datetime, timezone

from video.remote.protocol import TERMINAL_STATES, TRANSITIONS, verify_job_envelope
from video.remote.store import StoreConflict


class PhoneRemoteError(RuntimeError):
    pass


class PhoneJobRegistry:
    def __init__(self, path):
        self.path = Path(path)

    def _read(self):
        if not self.path.is_file():
            return {"schema_version": 1, "jobs": {}}
        value = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(value.get("jobs"), dict):
            raise PhoneRemoteError("phone_job_registry_invalid")
        return value

    def upsert(self, envelope):
        body = envelope["job"]
        value = self._read()
        current = value["jobs"].get(body["job_id"])
        record = {"candidate_id": body["candidate_id"], "idempotency_key": body["idempotency_key"]}
        if current and current != record:
            raise StoreConflict("phone_job_registry_conflict")
        value["jobs"][body["job_id"]] = record
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(temporary, self.path)

    def jobs(self):
        return dict(self._read()["jobs"])


class RemoteJobClient:
    def __init__(self, repository, codespaces, output_root, *, signing_key, clock=None, stale_seconds=None,
                 require_free_quota=False, min_codespace_minutes=45, codespace_core_multiplier=1):
        self.repository = repository
        self.codespaces = codespaces
        self.output_root = Path(output_root)
        self.signing_key = signing_key
        self.require_free_quota = require_free_quota
        self.min_codespace_minutes = min_codespace_minutes
        self.codespace_core_multiplier = codespace_core_multiplier
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.stale_seconds = stale_seconds or {
            "STARTING_WORKER": 600, "KIMI_ANALYSIS": 900, "ASSET_RESEARCH": 1800,
            "ASSET_GENERATION": 1800, "AUDIO_GENERATION": 900, "RENDERING": 3600,
            "VALIDATING": 900, "KIMI_REVIEW": 900, "PACKAGING": 900,
        }
        self.registry = PhoneJobRegistry(self.output_root / "remote_job_registry.json")

    def _check_codespace_quota(self):
        if not self.require_free_quota:
            return
        usage = self.codespaces.billing_usage()
        included = usage.get("total_included_minutes")
        used = usage.get("total_minutes_used")
        if not isinstance(included, (int, float)) or not isinstance(used, (int, float)):
            raise PhoneRemoteError("CODESPACES_FREE_QUOTA_UNAVAILABLE")
        remaining = (included - used) / max(1, self.codespace_core_multiplier)
        if remaining < self.min_codespace_minutes:
            raise PhoneRemoteError("CODESPACES_FREE_QUOTA_INSUFFICIENT")

    def submit(self, envelope):
        self._check_codespace_quota()
        body = verify_job_envelope(envelope, self.signing_key)
        self.registry.upsert(envelope)
        _, created = self.repository.create(envelope)
        state, _ = self.repository.get_state(body["job_id"])
        if created or state["state"] == "RETRY_REQUIRED":
            try:
                self.codespaces.launch(body["job_id"])
            except Exception as error:
                if state["state"] == "RETRY_REQUIRED":
                    raise PhoneRemoteError("codespaces_resume_failed") from error
                state = self.repository.transition(
                    body["job_id"], "RETRY_REQUIRED",
                    diagnostic={"type": type(error).__name__, "message": "Codespaces worker launch failed"},
                )
        return state

    def monitor(self, job_id, *, resume=False):
        state, _ = self.repository.get_state(job_id)
        name = state["state"]
        if name in TERMINAL_STATES:
            return state
        if name == "RETRY_REQUIRED":
            if resume:
                self.codespaces.launch(job_id)
            return state
        updated = datetime.fromisoformat(state["updated_at"].replace("Z", "+00:00"))
        age = (self.clock() - updated).total_seconds()
        limit = self.stale_seconds.get(name)
        if limit is not None and age > limit:
            if "RETRY_REQUIRED" in TRANSITIONS[name]:
                return self.repository.transition(
                    job_id, "RETRY_REQUIRED",
                    diagnostic={"type": "WORKER_HEARTBEAT_TIMEOUT", "message": f"No worker heartbeat for {int(age)} seconds"},
                )
            raise PhoneRemoteError("active_job_state_cannot_be_retried")
        if resume and name == "QUEUED" and age > self.stale_seconds["STARTING_WORKER"]:
            self.codespaces.launch(job_id)
        return state

    def recover(self, *, max_jobs=3):
        states = []
        for job_id in sorted(self.registry.jobs())[:max_jobs]:
            states.append(self.monitor(job_id, resume=True))
        return states

    def cancel(self, job_id):
        state, _ = self.repository.get_state(job_id)
        if state["state"] in TERMINAL_STATES:
            raise PhoneRemoteError("terminal_job_cannot_be_cancelled")
        return self.repository.transition(job_id, "CANCELLED")

    def download_completed(self, job_id, *, proot=True, video_validator=None, max_video_bytes=100 * 1024 * 1024,
                         register_media=False):
        state, _ = self.repository.get_state(job_id)
        if state["state"] != "COMPLETED":
            raise PhoneRemoteError("job_not_completed")
        envelope, _ = self.repository.get_request(job_id)
        body = verify_job_envelope(envelope, self.signing_key)
        destination = self.output_root / job_id
        ready = destination / "review_status.json"
        if ready.is_file():
            status = json.loads(ready.read_text(encoding="utf-8"))
            if status.get("job_id") == job_id and status.get("status") == "READY_FOR_REVIEW":
                if not register_media or (destination / "media_index.json").is_file():
                    return status
                from autox.device_agent import AutoXDeviceAgent
                from video.remote.media_store import register_video
                media = register_video(
                    destination / "final_video.mp4", job_id, body["candidate_id"], AutoXDeviceAgent(),
                    Path.home() / "storage" / "shared" / "Download" / "socialai_autox_bridge" / "tmp",
                )
                (destination / "media_index.json").write_text(json.dumps(media, indent=2), encoding="utf-8")
                from video.remote.publishing import prepare_publishing
                prepare_publishing(destination)
                return status
            raise PhoneRemoteError("existing_job_output_identity_mismatch")
        if destination.exists():
            raise PhoneRemoteError("job_output_already_exists_without_review_status")
        temporary = self.output_root / f".{job_id}.download"
        temporary.mkdir(parents=True, exist_ok=True)
        checksum_data, _ = self.repository.get_artifact(job_id, "artifact_checksums.json")
        checksums = json.loads(checksum_data.decode("utf-8"))
        if checksums.get("job_id") != job_id or checksums.get("candidate_id") != body["candidate_id"]:
            raise PhoneRemoteError("artifact_manifest_identity_mismatch")
        (temporary / "artifact_checksums.json").write_bytes(checksum_data)
        names = (
            "final_video.mp4", "thumbnail.jpg", "caption.txt", "hashtags.txt",
            "youtube_metadata.json", "subtitles.srt", "production_manifest.json",
            "asset_ledger.json", "qa_report.json", "preview_frames.zip",
        )
        for name in names:
            data, metadata = self.repository.get_artifact(job_id, name)
            expected = checksums["files"].get(name)
            if not expected or hashlib.sha256(data).hexdigest() != expected:
                raise PhoneRemoteError(f"artifact_checksum_mismatch:{name}")
            if len(data) != metadata["size"]:
                raise PhoneRemoteError(f"artifact_size_mismatch:{name}")
            if name == "final_video.mp4" and (not data or len(data) > max_video_bytes or data[4:8] != b"ftyp"):
                raise PhoneRemoteError("artifact_video_type_or_size_invalid")
            target = temporary / name
            part = target.with_name(target.name + ".part")
            part.write_bytes(data)
            os.replace(part, target)
        for name in ("cost_report.json", "audio_report.json"):
            if name not in checksums["files"]:
                continue
            data, metadata = self.repository.get_artifact(job_id, name)
            if hashlib.sha256(data).hexdigest() != checksums["files"][name] or len(data) != metadata["size"]:
                raise PhoneRemoteError(f"artifact_checksum_mismatch:{name}")
            (temporary / name).write_bytes(data)
        production = json.loads((temporary / "production_manifest.json").read_text(encoding="utf-8"))
        if production.get("job_id") != job_id or production.get("candidate_id") != body["candidate_id"]:
            raise PhoneRemoteError("production_candidate_or_job_mismatch")
        with zipfile.ZipFile(temporary / "preview_frames.zip") as archive:
            for info in archive.infolist():
                normalized = info.filename.replace("\\", "/")
                if normalized.startswith("/") or ".." in Path(normalized).parts or not normalized.startswith("preview_frames/"):
                    raise PhoneRemoteError("preview_zip_path_unsafe")
                if info.is_dir():
                    continue
                data = archive.read(info)
                if checksums["files"].get(normalized) != hashlib.sha256(data).hexdigest():
                    raise PhoneRemoteError("preview_frame_checksum_mismatch")
                target = temporary / normalized
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        if video_validator is None:
            from video.quality_assurance import validate_video_file
            video_validator = validate_video_file
        local_qa = video_validator(
            temporary / "final_video.mp4", job_dir=temporary, full_decode=True, proot=proot,
        )
        local_qa.update({"job_id": job_id, "candidate_id": body["candidate_id"]})
        (temporary / "phone_qa_report.json").write_text(json.dumps(local_qa, indent=2), encoding="utf-8")
        if local_qa.get("status") != "PASS":
            raise PhoneRemoteError("phone_video_qa_failed")
        status = {
            "status": "READY_FOR_REVIEW", "job_id": job_id,
            "candidate_id": body["candidate_id"], "package_path": str(destination),
            "verified_at": self.clock().isoformat(), "live_publishing": False,
        }
        (temporary / "review_status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
        self.output_root.mkdir(parents=True, exist_ok=True)
        os.replace(temporary, destination)
        status["package_path"] = str(destination)
        ready = destination / "review_status.json"
        if register_media:
            try:
                from autox.device_agent import AutoXDeviceAgent
                from video.remote.media_store import register_video
                media = register_video(
                    destination / "final_video.mp4", job_id, body["candidate_id"], AutoXDeviceAgent(),
                    Path.home() / "storage" / "shared" / "Download" / "socialai_autox_bridge" / "tmp",
                )
                (destination / "media_index.json").write_text(json.dumps(media, indent=2), encoding="utf-8")
            except Exception as error:
                status["status"] = "REVIEW_REQUIRED"
                status["media_error"] = type(error).__name__
                ready.write_text(json.dumps(status, indent=2), encoding="utf-8")
                raise PhoneRemoteError("candidate_video_mediastore_failed") from error
        ready.write_text(json.dumps(status, indent=2), encoding="utf-8")
        from video.remote.publishing import prepare_publishing
        prepare_publishing(destination)
        return status

