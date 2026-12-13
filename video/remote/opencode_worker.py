"""Codespaces-only OpenCode production with deterministic packaging gates."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import threading

from video.remote.artifacts import build_artifact_package, upload_artifact_package
from video.remote.asset_ledger import AssetRightsLedger
from video.remote.production_schema import assert_valid_production_manifest
from video.remote.protocol import TERMINAL_STATES, TRANSITIONS, verify_job_envelope
from video.remote.qa import run_production_qa

OPENCODE_ENGINES = frozenset({
    "remotion", "animate", "bang_motion", "openmontage", "vox_explainer",
    "givemotion", "hyperframes", "motion_canvas",
})
REQUIRED_OUTPUTS = (
    "final_video.mp4", "thumbnail.jpg", "subtitles.srt",
    "production_manifest.json", "asset_ledger.json", "social_content.json",
)


class OpenCodeProductionError(RuntimeError):
    def __init__(self, code, *, retryable=False):
        self.code = code
        self.retryable = retryable
        super().__init__(code)


class _Pulse:
    def __init__(self, repository, job_id, interval, lock):
        self.repository = repository
        self.job_id = job_id
        self.interval = interval
        self.lock = lock
        self.stop_event = threading.Event()
        self.thread = None

    def __enter__(self):
        if self.interval > 0:
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
        return self

    def _run(self):
        while not self.stop_event.wait(self.interval):
            try:
                with self.lock:
                    self.repository.heartbeat(self.job_id)
            except Exception:
                return

    def __exit__(self, *_):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=2)


def _json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise OpenCodeProductionError(f"opencode_output_invalid:{Path(path).name}") from error


def _validate_social(value):
    if not isinstance(value, dict):
        raise OpenCodeProductionError("opencode_social_invalid")
    caption = value.get("instagram_caption")
    title = value.get("youtube_title")
    description = value.get("youtube_description")
    tags = value.get("hashtags")
    if not isinstance(caption, str) or not caption.strip() or len(caption) > 220:
        raise OpenCodeProductionError("opencode_caption_invalid")
    if not isinstance(title, str) or not title.strip() or len(title) >= 55 or "#" in title:
        raise OpenCodeProductionError("opencode_youtube_title_invalid")
    if not isinstance(description, str) or "Source:" not in description or not description.rstrip().endswith("#Shorts"):
        raise OpenCodeProductionError("opencode_youtube_description_invalid")
    if not isinstance(tags, list) or not 5 <= len(tags) <= 8:
        raise OpenCodeProductionError("opencode_hashtags_invalid")
    if any(not isinstance(tag, str) or not re.fullmatch(r"#[A-Za-z0-9_]+", tag) for tag in tags):
        raise OpenCodeProductionError("opencode_hashtags_invalid")
    if len({tag.casefold() for tag in tags}) != len(tags):
        raise OpenCodeProductionError("opencode_hashtags_duplicate")
    if any(description.count(tag) != 1 for tag in tags):
        raise OpenCodeProductionError("opencode_youtube_hashtags_invalid")
    return value



class OpenCodeProductionWorker:
    def __init__(
        self, repository, studio_root, work_root, package_root, signing_key, *,
        environ=None, runner=None, qa_fn=run_production_qa, heartbeat_seconds=60,
    ):
        self.repository = repository
        self.studio_root = Path(studio_root)
        self.work_root = Path(work_root)
        self.package_root = Path(package_root)
        self.signing_key = signing_key
        self.environ = dict(os.environ if environ is None else environ)
        self.runner = runner or subprocess
        self.qa_fn = qa_fn
        self.heartbeat_seconds = heartbeat_seconds
        self.timeout_seconds = int(self.environ.get("OPENCODE_TIMEOUT_SECONDS", "7200"))
        self.repository_lock = threading.RLock()
        self.job_id = None

    def _advance(self, target):
        with self.repository_lock:
            state, _ = self.repository.get_state(self.job_id)
            if state["state"] == "CANCELLED":
                raise OpenCodeProductionError("job_cancelled")
            if target not in state.get("history", []):
                self.repository.transition(self.job_id, target)

    def _terminal(self, preferred, error):
        with self.repository_lock:
            state, _ = self.repository.get_state(self.job_id)
            if state["state"] in TERMINAL_STATES:
                return state
            target = preferred if preferred in TRANSITIONS[state["state"]] else "FAILED"
            return self.repository.transition(
                self.job_id, target,
                diagnostic={"type": getattr(error, "code", type(error).__name__), "message": str(error)[:300]},
            )

    def run(self, job_id):
        self.job_id = job_id
        self.work_dir = self.work_root / job_id
        self.package_dir = self.package_root / job_id
        self.work_dir.mkdir(parents=True, exist_ok=True)
        lock_handle = (self.work_dir / "worker.lock").open("a+")
        try:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock_handle.close()
            raise RuntimeError("worker_already_active")
        try:
            state, _ = self.repository.get_state(job_id)
            if state["state"] in TERMINAL_STATES:
                return state
            if state["state"] == "RETRY_REQUIRED":
                self.repository.transition(job_id, "QUEUED")
            self.envelope, _ = self.repository.get_request(job_id)
            self.job = verify_job_envelope(self.envelope, self.signing_key)
            if self.job["candidate_id"] != state["candidate_id"]:
                raise OpenCodeProductionError("candidate_binding_mismatch")
            with _Pulse(self.repository, job_id, self.heartbeat_seconds, self.repository_lock):
                self._execute()
            return self.repository.get_state(job_id)[0]
        except OpenCodeProductionError as error:
            preferred = "RETRY_REQUIRED" if error.retryable else "REVIEW_REQUIRED"
            return self._terminal(preferred, error)
        except Exception as error:
            return self._terminal("FAILED", error)
        finally:
            lock_handle.close()

    def _produce(self):
        request_path = self.work_dir / "job_request.json"
        request_path.write_text(
            json.dumps(self.job, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        prompt = (
            "Produce the complete verified video package for this one job. "
            f"Read {request_path} and write every required artifact into {self.work_dir}. "
            "Follow the socialai-video-producer contract exactly. Do not publish anything."
        )
        command = [self.environ.get("OPENCODE_BIN", "opencode"), "run", "--agent", "socialai-video-producer"]
        if self.environ.get("OPENCODE_MODEL"):
            command.extend(["--model", self.environ["OPENCODE_MODEL"]])
        command.append(prompt)
        try:
            completed = self.runner.run(
                command, cwd=self.studio_root, env=self.environ,
                capture_output=True, text=True, timeout=self.timeout_seconds, check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise OpenCodeProductionError("opencode_timeout", retryable=True) from error
        (self.work_dir / "opencode.stdout.log").write_text(completed.stdout or "", encoding="utf-8")
        (self.work_dir / "opencode.stderr.log").write_text(completed.stderr or "", encoding="utf-8")
        if completed.returncode != 0:
            # Surface tails on stdout: in kernel/Codespaces runs the
            # work-dir log files are ephemeral, so the process log is
            # the only diagnosable record of agent failures.
            print("opencode stdout tail:\n" + (completed.stdout or "")[-3000:], flush=True)
            print("opencode stderr tail:\n" + (completed.stderr or "")[-3000:], flush=True)
            raise OpenCodeProductionError("opencode_run_failed", retryable=True)

    def _validated_outputs(self):
        missing = [name for name in REQUIRED_OUTPUTS if not (self.work_dir / name).is_file()]
        if missing:
            raise OpenCodeProductionError("opencode_outputs_missing:" + ",".join(missing))
        video = self.work_dir / "final_video.mp4"
        video_size = video.stat().st_size
        if not 16 <= video_size <= 100 * 1024 * 1024:
            raise OpenCodeProductionError("opencode_video_size_invalid")
        with video.open("rb") as stream:
            if stream.read(8)[4:8] != b"ftyp":
                raise OpenCodeProductionError("opencode_video_type_invalid")
        thumbnail = self.work_dir / "thumbnail.jpg"
        if thumbnail.stat().st_size > 10 * 1024 * 1024 or thumbnail.read_bytes()[:3] != b"\xff\xd8\xff":
            raise OpenCodeProductionError("opencode_thumbnail_invalid")
        if not (self.work_dir / "subtitles.srt").read_text(encoding="utf-8").strip():
            raise OpenCodeProductionError("opencode_subtitles_empty")
        manifest = _json(self.work_dir / "production_manifest.json")
        if manifest.get("job_id") != self.job_id or manifest.get("candidate_id") != self.job["candidate_id"]:
            raise OpenCodeProductionError("opencode_manifest_identity_mismatch")
        assert_valid_production_manifest(
            manifest, self.job["evidence_package"], engines=OPENCODE_ENGINES,
        )
        social = _validate_social(_json(self.work_dir / "social_content.json"))
        ledger = _json(self.work_dir / "asset_ledger.json")
        AssetRightsLedger.validate(ledger, self.job["candidate_id"])
        unresolved = [entry["asset_id"] for entry in ledger.get("assets", []) if entry["verification_status"] != "VERIFIED"]
        if unresolved:
            raise OpenCodeProductionError("opencode_asset_rights_unresolved")
        return manifest, ledger, social


    def _execute(self):
        self._advance("STARTING_WORKER")
        self._advance("KIMI_ANALYSIS")
        if any(not (self.work_dir / name).is_file() for name in REQUIRED_OUTPUTS):
            self._produce()
        for stage in ("ASSET_RESEARCH", "ASSET_GENERATION", "AUDIO_GENERATION", "RENDERING"):
            self._advance(stage)
        manifest, ledger, social = self._validated_outputs()
        self.job["phone_content"] = social
        self._advance("VALIDATING")
        qa_report = self.qa_fn(
            manifest, ledger, self.work_dir / "final_video.mp4",
            self.work_dir / "subtitles.srt", self.work_dir,
        )
        if qa_report.get("status") != "PASS":
            raise OpenCodeProductionError("opencode_deterministic_qa_failed")
        self._advance("PACKAGING")
        if not (self.package_dir / "artifact_checksums.json").is_file():
            build_artifact_package(
                self.work_dir, self.package_dir, self.job, manifest, ledger, qa_report,
                (self.work_dir / "subtitles.srt").read_text(encoding="utf-8"),
                {
                    "video_path": str(self.work_dir / "final_video.mp4"),
                    "thumbnail_path": str(self.work_dir / "thumbnail.jpg"),
                },
            )
        with self.repository_lock:
            upload_artifact_package(self.repository, self.job_id, self.package_dir)
        self._advance("COMPLETED")


def main():
    from video.remote.r2 import R2ObjectStore
    from video.remote.store import JobRepository

    parser = argparse.ArgumentParser()
    parser.add_argument("--job-id", required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    signing_key = os.environ.get("JOB_SIGNING_KEY")
    if not signing_key:
        raise SystemExit("JOB_SIGNING_KEY is required")
    repository = JobRepository(R2ObjectStore.from_environ(os.environ))
    worker = OpenCodeProductionWorker(
        repository=repository,
        studio_root=root / "codespaces",
        work_root=root / "output" / "remote_jobs",
        package_root=root / "output" / "video_production",
        signing_key=signing_key,
    )
    state = worker.run(args.job_id)
    print(json.dumps({"job_id": args.job_id, "state": state["state"], "revision": state["revision"]}))


if __name__ == "__main__":
    main()
