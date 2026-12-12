"""Supervisor-owned asynchronous remote production coordination."""
from __future__ import annotations

import json
import os
from pathlib import Path

import candidate_store
import secrets_loader
from video.remote.protocol import create_job_envelope
from video.remote.codespaces import CodespacesConfig, CodespacesController
from video.remote.evidence import build_evidence_package, require_production_eligible
from video.remote.phone_client import RemoteJobClient
from video.remote.r2 import R2ObjectStore
from video.remote.store import JobRepository


class RemoteProductionCoordinator:
    def __init__(self, candidate_file, editorial, client, *, submissions_per_poll=1, downloads_per_poll=1,
                 download_with_media=True):
        self.candidate_file = Path(candidate_file)
        self.editorial = editorial
        self.client = client
        self.submissions_per_poll = submissions_per_poll
        self.downloads_per_poll = downloads_per_poll
        self.download_with_media = download_with_media

    @classmethod
    def from_environ(cls, environ=None):
        env = dict(os.environ if environ is None else environ)
        secret_names = (
            "JOB_SIGNING_KEY", "R2_ENDPOINT", "R2_BUCKET",
            "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY",
        )
        for name in secret_names:
            if not env.get(name):
                try:
                    value = secrets_loader.get_secret(name)
                except secrets_loader.SecretConfigurationError:
                    value = None
                if value:
                    env[name] = value
        repository = JobRepository(R2ObjectStore.from_environ(env))
        codespaces = CodespacesController(CodespacesConfig(
            repository=env["CODESPACE_REPOSITORY"], branch=env["CODESPACE_BRANCH"],
            workspace=env.get("CODESPACE_WORKSPACE", "/workspaces/Socialaizero"),
            python=env.get("CODESPACE_PYTHON", "/usr/local/bin/python"),
            codespace_name=env.get("CODESPACE_NAME") or None,
            machine=env.get("CODESPACE_MACHINE") or None,
        ))
        base = Path(env.get("SOCIALAI_ROOT", str(Path.home() / "SocialAI-Zero")))
        client = RemoteJobClient(
            repository, codespaces, base / "output" / "video_production",
            signing_key=env["JOB_SIGNING_KEY"],
            require_free_quota=env.get("COST_REQUIRE_FREE_QUOTA", "1") == "1",
            min_codespace_minutes=int(env.get("COST_MIN_CODESPACE_MINUTES", "45")),
            codespace_core_multiplier=int(env.get("CODESPACE_CORE_MULTIPLIER", "1")),
        )
        return cls(
            base / env.get("CANDIDATE_FILE", "output/trends/captured_posts.json"),
            None, client,
            download_with_media=env.get("ANDROID_MEDIA_REGISTRATION", "1") == "1",
        )

    def _known_candidate_jobs(self):
        result = {}
        for job_id, record in self.client.registry.jobs().items():
            result[record["candidate_id"]] = job_id
        return result

    def submit_eligible(self):
        known = self._known_candidate_jobs()
        records, _ = candidate_store.load_candidates_snapshot(self.candidate_file)
        submitted = []
        for candidate in records:
            candidate_id = candidate.get("candidate_id")
            if candidate_id in known:
                try:
                    self.client.repository.get_state(known[candidate_id])
                    continue
                except KeyError:
                    pass
            if self.editorial is not None and candidate.get("content_generation_status") != "COMPLETED":
                continue
            if candidate.get("evidence_verdict") != "VERIFIED_FOR_CONTENT":
                continue
            evidence = require_production_eligible(build_evidence_package(candidate))
            if self.editorial is None:
                envelope = create_job_envelope(
                    candidate_id, evidence, {}, {}, {"duration_seconds": 35},
                    self.client.signing_key,
                )
            else:
                _, envelope = self.editorial.build(
                    candidate_id, evidence["raw_post"], evidence,
                    job_signing_key=self.client.signing_key,
                    production_settings={"duration_seconds": 35},
                )
            submitted.append(self.client.submit(envelope))
            known[candidate_id] = envelope["job"]["job_id"]
            if len(submitted) >= self.submissions_per_poll:
                break
        return submitted

    def poll(self):
        submissions = self.submit_eligible()
        states, downloads = [], []
        for job_id in sorted(self.client.registry.jobs()):
            state = self.client.monitor(job_id)
            states.append({"job_id": job_id, "state": state["state"]})
            if state["state"] == "COMPLETED" and len(downloads) < self.downloads_per_poll:
                downloads.append(self.client.download_completed(job_id, register_media=self.download_with_media))
        return {"submissions": submissions, "jobs": states, "downloads": downloads}

    def recover(self):
        return self.client.recover(max_jobs=3)
