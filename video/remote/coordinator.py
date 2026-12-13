"""Supervisor-owned asynchronous remote production coordination."""
from __future__ import annotations

import json
import os
from pathlib import Path
from unittest import mock

import candidate_store
import secrets_loader
from video.remote.protocol import create_job_envelope
from video.remote.codespaces import CodespacesConfig, CodespacesController
from video.remote.evidence import (
    EvidenceGateError,
    build_evidence_package,
    require_production_eligible,
)
from video.remote.phone_client import RemoteJobClient
from video.remote.r2 import R2ObjectStore
from video.remote.store import JobRepository


# Downstream direction appended to the phone Gemini video prompt for the
# Kaggle/OpenCode production agent (Kimi 3.1 Pro via NVIDIA). Gemini must
# supply the verified facts; this only fixes format, style archetypes,
# and toolchain expectations - it never adds facts of its own.
VIDEO_DIRECTION = (
    "Video direction (tech/AI news, Randomly Wired): vertical 1080x1920, "
    "30fps, about 35 seconds, five scenes (s1 hook, s2 what happened, "
    "s3 the numbers or how it works, s4 why it matters, s5 takeaway). "
    "On-screen text must use only verified facts, dates and numbers from "
    "the evidence package, verbatim. Pick ONE visual archetype that fits "
    "the story: kinetic-type explainer (bang-motion), vox collage "
    "(vox-explainer), product teardown (labelled part-by-part reveal), "
    "anatomy diagram (labelled system/cutaway), factory process "
    "(step-by-step how-it-is-made flow), tiny-charts (animated bar/line/"
    "comparison charts for every number), seecode diagram (animated "
    "system/code-flow diagram), or anima-style character motion. Render "
    "with the remotion/animate engines available in the kernel. Voice: "
    "Pocket TTS narration at a clear newsreader pace under the on-screen "
    "text. Music: calm lofi bed (open-lofi) under narration, ducked. "
    "SFX: short whoosh/pop/tick cues on scene changes and chart reveals "
    "only - never over narration words. Distinguish company-reported "
    "claims from independently verified results on screen when both exist. "
    "Palette (Laser Arcade Nights, every video): background #101020, "
    "neon mint #12E2A3, cyan #2CE8F5, magenta #FF006E, amber #FFBE0B: "
    "derive all graphics, text highlights, charts and glows from it. "
    "No em dashes in narration or on-screen text. Hook headline visible "
    "from frame 0, a motion beat at least every 3 seconds, and the final "
    "scene must end with a follow instruction (Follow Randomly Wired "
    "for daily AI news) shown on screen. Use the full engine toolset "
    "per scene: givemotion (captions/charts), hyperframes (kinetic "
    "titles), motion canvas (diagrams), remotion/animate/bang-motion/"
    "vox-explainer/seecode as fits the story."
)


class RemoteProductionCoordinator:
    def __init__(self, candidate_file, editorial, client, *, submissions_per_poll=1, downloads_per_poll=1,
                 download_with_media=True, phone_content_enabled=False):
        self.candidate_file = Path(candidate_file)
        self.editorial = editorial
        self.client = client
        self.submissions_per_poll = submissions_per_poll
        self.downloads_per_poll = downloads_per_poll
        self.download_with_media = download_with_media
        self.phone_content_enabled = phone_content_enabled

    @classmethod
    def from_environ(cls, environ=None):
        env = dict(os.environ if environ is None else environ)
        backend = str(env.get("VIDEO_REMOTE_BACKEND") or "codespaces").strip().lower()
        secret_names = (
            "JOB_SIGNING_KEY", "R2_ENDPOINT", "R2_BUCKET",
            "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY",
        )
        if backend == "kaggle":
            secret_names += (
                "KAGGLE_USERNAME", "KAGGLE_KEY", "KAGGLE_SECRETS_DATASET",
                "KAGGLE_ACCESS_TOKEN", "KAGGLE_API_TOKEN", "KAGGLE_GPU",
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
        if backend == "kaggle":
            from video.remote.kaggle import KaggleConfig, KaggleController, load_access_token

            controller = KaggleController(KaggleConfig(
                username=env.get("KAGGLE_USERNAME", ""),
                api_key=env.get("KAGGLE_KEY") or env.get("KAGGLE_API_KEY", ""),
                access_token=load_access_token(env),
                secrets_dataset=str(env.get("KAGGLE_SECRETS_DATASET") or "").strip(),
                gpu=str(env.get("KAGGLE_GPU") or "").strip().lower() in ("1", "true", "yes"),
                repo_url=env.get(
                    "SOCIALAI_VIDEO_REPO_URL",
                    "https://github.com/bash-24-7/Socialaizero.git",
                ),
                branch=env.get("CODESPACE_BRANCH", "main"),
            ))
            require_free_quota = False
        elif backend == "codespaces":
            controller = CodespacesController(CodespacesConfig(
                repository=env["CODESPACE_REPOSITORY"], branch=env["CODESPACE_BRANCH"],
                workspace=env.get("CODESPACE_WORKSPACE", "/workspaces/Socialaizero"),
                python=env.get("CODESPACE_PYTHON", "/usr/local/bin/python"),
                codespace_name=env.get("CODESPACE_NAME") or None,
                machine=env.get("CODESPACE_MACHINE") or None,
            ))
            require_free_quota = env.get("COST_REQUIRE_FREE_QUOTA", "1") == "1"
        else:
            raise ValueError(f"VIDEO_REMOTE_BACKEND must be codespaces or kaggle: {backend!r}")
        base = Path(env.get("SOCIALAI_ROOT", str(Path.home() / "SocialAI-Zero")))
        client = RemoteJobClient(
            repository, controller, base / "output" / "video_production",
            signing_key=env["JOB_SIGNING_KEY"],
            require_free_quota=require_free_quota,
            min_codespace_minutes=int(env.get("COST_MIN_CODESPACE_MINUTES", "45")),
            codespace_core_multiplier=int(env.get("CODESPACE_CORE_MULTIPLIER", "1")),
        )
        return cls(
            base / env.get("CANDIDATE_FILE", "output/trends/captured_posts.json"),
            None, client,
            download_with_media=env.get("ANDROID_MEDIA_REGISTRATION", "1") == "1",
            phone_content_enabled=(backend == "kaggle"),
        )

    def _build_phone_video_content(self, candidate):
        """Phone-side Gemini text (caption/hashtags/video prompt) for the
        signed job envelope. Text only — no image is generated on the phone
        in remote-video mode. Any failure falls back to an empty envelope
        payload so the remote worker still receives the evidence job."""
        try:
            from ai import content_generator as generator
            from ai import content_writer as writer

            candidate_id = candidate["candidate_id"]
            with mock.patch.object(generator, "CANDIDATE_FILE", self.candidate_file):
                generator.generate_approved_content(
                    require_verification=True,
                    generate_images=False,
                    target_candidate_id=candidate_id,
                )
            record, _digest = candidate_store.get_candidate_snapshot(
                self.candidate_file, candidate_id
            )
            if not isinstance(record, dict) or record.get("content_generation_status") != "COMPLETED":
                return {}, {}
            content_path = record.get("generated_content_path")
            if not content_path:
                return {}, {}
            text = Path(content_path).read_text(encoding="utf-8")
            sections = writer.extract_platform_sections(text)
            image_prompt = writer.extract_section(text, "IMAGE PROMPT") or ""
            video_prompt = ""
            if image_prompt:
                video_prompt = f"{image_prompt}\n{VIDEO_DIRECTION}"
            phone_content = {
                "caption": sections.get("facebook") or "",
                "instagram_caption": sections.get("instagram") or "",
                "hashtags": sections.get("hashtags") or [],
                "video_prompt": video_prompt,
            }
            phone_content = {k: v for k, v in phone_content.items() if v}
            initial_brief = (
                {"video_prompt": video_prompt, "source_caption": sections.get("facebook") or ""}
                if video_prompt else {}
            )
            return phone_content, initial_brief
        except Exception:
            return {}, {}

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
                    existing_state, _ = self.client.repository.get_state(
                        known[candidate_id]
                    )
                    # A terminally FAILED job must not block a later
                    # resubmission (e.g. after a provider outage fix);
                    # CANCELLED is an intentional operator stop and
                    # must stay stopped (supervisor polls would
                    # otherwise resurrect it every cycle).
                    if existing_state.get("state") != "FAILED":
                        continue
                except KeyError:
                    pass
            if self.editorial is not None and candidate.get("content_generation_status") != "COMPLETED":
                continue
            if candidate.get("evidence_verdict") != "VERIFIED_FOR_CONTENT":
                continue
            try:
                evidence = require_production_eligible(build_evidence_package(candidate))
            except EvidenceGateError as error:
                # One gate-blocked verified candidate (e.g. missing
                # post_url identity) must not abort the whole poll and
                # starve every later eligible candidate.
                print(
                    f"Skipping gate-blocked candidate {candidate_id}: {error}"
                )
                continue
            if self.editorial is None:
                phone_content, initial_brief = ({}, {})
                if self.phone_content_enabled:
                    phone_content, initial_brief = self._build_phone_video_content(candidate)
                envelope = create_job_envelope(
                    candidate_id, evidence, phone_content, initial_brief, {"duration_seconds": 35},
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
