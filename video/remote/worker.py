"""Recoverable Codespaces production worker. Trusted code executes JSON plans."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import threading
import time

from video.remote.artifacts import build_artifact_package, upload_artifact_package
from video.remote.asset_ledger import AssetRightsError
from video.remote.audio_production import AudioProducer
from video.remote.cost_guard import CostGuard, CostLimitExceeded
from video.remote.creative_review import apply_scene_corrections
from video.remote.protocol import TERMINAL_STATES, TRANSITIONS, verify_job_envelope
from video.remote.qa import run_production_qa
from video.remote.subtitles import build_srt


class QualityReviewRequired(RuntimeError):
    pass


class _Heartbeat:
    def __init__(self, worker, interval):
        self.worker, self.interval = worker, interval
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
                with self.worker.repository_lock:
                    self.worker.repository.heartbeat(self.worker.job_id)
            except Exception:
                return

    def __exit__(self, *_):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=2)


class RemoteProductionWorker:
    def __init__(
        self, repository, director, collector_factory, audio_factory, engine,
        reviewer, work_root, package_root, signing_key, *, cost_guard=None,
        qa_fn=run_production_qa, heartbeat_seconds=60, environ=None,
    ):
        self.repository = repository
        self.director = director
        self.collector_factory = collector_factory
        self.audio_factory = audio_factory
        self.engine = engine
        self.reviewer = reviewer
        self.work_root, self.package_root = Path(work_root), Path(package_root)
        self.signing_key = signing_key
        self.cost = cost_guard or CostGuard()
        self.qa_fn = qa_fn
        self.heartbeat_seconds = heartbeat_seconds
        self.environ = dict(os.environ if environ is None else environ)
        self.repository_lock = threading.RLock()
        self.job_id = None

    @staticmethod
    def _json(path, value):
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)

    def _advance(self, target):
        with self.repository_lock:
            state, _ = self.repository.get_state(self.job_id)
            if state["state"] == "CANCELLED":
                raise QualityReviewRequired("job_cancelled")
            if state["state"] != target:
                self.repository.transition(self.job_id, target)

    def _checkpoint(self, checkpoint, stage):
        if stage not in checkpoint["stages"]:
            checkpoint["stages"].append(stage)
        self._json(self.work_dir / "checkpoint.json", checkpoint)
        self._json(self.work_dir / "cost_report.json", self.cost.report())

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
            envelope, _ = self.repository.get_request(job_id)
            self.job = verify_job_envelope(envelope, self.signing_key)
            if self.job["candidate_id"] != state["candidate_id"]:
                raise ValueError("candidate_binding_mismatch")
            with _Heartbeat(self, self.heartbeat_seconds):
                self._execute()
            state, _ = self.repository.get_state(job_id)
            return state
        except CostLimitExceeded as error:
            return self._terminal("REVIEW_REQUIRED", error)
        except (QualityReviewRequired, AssetRightsError) as error:
            return self._terminal("REVIEW_REQUIRED", error)
        except Exception as error:
            retryable = bool(getattr(error, "retryable", False))
            return self._terminal("RETRY_REQUIRED" if retryable else "FAILED", error)
        finally:
            lock_handle.close()

    def _execute(self):
        checkpoint_path = self.work_dir / "checkpoint.json"
        cost_path = self.work_dir / "cost_report.json"
        if cost_path.is_file():
            self.cost.restore(json.loads(cost_path.read_text(encoding="utf-8")).get("usage", {}))
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8")) if checkpoint_path.is_file() else {"stages": []}
        current, _ = self.repository.get_state(self.job_id)
        if current["state"] == "QUEUED":
            self._advance("STARTING_WORKER")
        if "KIMI_ANALYSIS" not in checkpoint["stages"]:
            self._advance("KIMI_ANALYSIS")
            analysis, manifest = self.director.create_manifest(self.job)
            self.cost.kimi(
                calls=getattr(self.director, "calls", 2),
                tokens=getattr(self.director, "total_tokens", 0),
            )
            self._json(self.work_dir / "analysis.json", analysis)
            self._json(self.work_dir / "production_manifest.json", manifest)
            self._checkpoint(checkpoint, "KIMI_ANALYSIS")
        manifest = json.loads((self.work_dir / "production_manifest.json").read_text(encoding="utf-8"))
        if "ASSET_RESEARCH" not in checkpoint["stages"]:
            self._advance("ASSET_RESEARCH")
            collector = self.collector_factory(self.work_dir, self.job["candidate_id"])
            collector.collect(manifest)
            if collector.unresolved:
                self._advance("ASSET_GENERATION")
                collector.apply_original_fallbacks(manifest)
            ledger = collector.ledger.to_dict()
            collector.ledger.require_verified()
            self.cost.assets(sum(entry["size"] for entry in ledger["assets"]))
            self._json(self.work_dir / "asset_ledger.json", ledger)
            self._json(self.work_dir / "production_manifest.json", manifest)
            self._checkpoint(checkpoint, "ASSET_RESEARCH")
        ledger = json.loads((self.work_dir / "asset_ledger.json").read_text(encoding="utf-8"))
        if "AUDIO_GENERATION" not in checkpoint["stages"]:
            self._advance("AUDIO_GENERATION")
            producer = self.audio_factory(self.work_dir)
            report = producer.produce(manifest)
            srt_text, _ = build_srt(manifest)
            (self.work_dir / "subtitles.srt").write_text(srt_text, encoding="utf-8")
            self._json(self.work_dir / "audio_report.json", report)
            self._json(self.work_dir / "production_manifest.json", manifest)
            self._checkpoint(checkpoint, "AUDIO_GENERATION")
        self._render_validate_review(manifest, ledger, checkpoint)
        self._advance("PACKAGING")
        render_result = json.loads((self.work_dir / "render_result.json").read_text(encoding="utf-8"))
        qa_report = json.loads((self.work_dir / "qa_report.json").read_text(encoding="utf-8"))
        self._json(self.work_dir / "cost_report.json", self.cost.report())
        if (self.package_dir / "artifact_checksums.json").is_file():
            package = self.package_dir
        else:
            package = build_artifact_package(
                self.work_dir, self.package_dir, self.job, manifest, ledger, qa_report,
                (self.work_dir / "subtitles.srt").read_text(encoding="utf-8"), render_result,
            )
        upload_artifact_package(self.repository, self.job_id, package)
        self.cost.artifacts(sum(path.stat().st_size for path in package.rglob("*") if path.is_file()))
        self._checkpoint(checkpoint, "PACKAGING")
        self._advance("COMPLETED")

    def _render_validate_review(self, manifest, ledger, checkpoint):
        if "KIMI_REVIEW" in checkpoint["stages"]:
            return
        corrections = 0
        maximum = min(
            self.cost.limits["correction_iterations"],
            manifest["quality_requirements"].get("max_correction_iterations", 0),
        )
        while True:
            self._advance("RENDERING")
            started = time.monotonic()
            scene_results = [
                self.engine.render_scene(manifest, scene["scene_id"], self.work_dir, {
                    entry["asset_id"]: {"path": entry["local_path"], "media_type": entry["media_type"]}
                    for entry in ledger["assets"]
                }) for scene in manifest["video"]["scenes"]
            ]
            render_result = self.engine.assemble(manifest, scene_results, self.work_dir)
            self.cost.rendering(time.monotonic() - started)
            self._json(self.work_dir / "render_result.json", render_result)
            self._advance("VALIDATING")
            qa_report = self.qa_fn(
                manifest, ledger, self.work_dir / "final_video.mp4",
                self.work_dir / "subtitles.srt", self.work_dir,
            )
            if qa_report["status"] != "PASS":
                raise QualityReviewRequired("deterministic_qa_failed")
            self._advance("KIMI_REVIEW")
            frames = [item["path"] for item in qa_report.get("preview_frames", []) if item.get("passed")]
            review = self.reviewer.review(
                manifest, self.job["evidence_package"], qa_report, frames,
            )
            self.cost.kimi(
                calls=getattr(self.reviewer, "calls", 1),
                tokens=getattr(self.reviewer, "total_tokens", 0),
            )
            qa_report["creative_review"] = review
            self._json(self.work_dir / "qa_report.json", qa_report)
            if review["status"] == "PASS":
                self._checkpoint(checkpoint, "KIMI_REVIEW")
                return
            if corrections >= maximum:
                raise QualityReviewRequired("creative_review_not_approved")
            changed = apply_scene_corrections(manifest, review)
            if not changed:
                raise QualityReviewRequired("creative_review_not_approved")
            self.cost.correction()
            corrections += 1
            self._json(self.work_dir / "production_manifest.json", manifest)


def main():
    from video.remote.asset_collector import AssetCollector
    from video.remote.creative_director import CodespacesCreativeDirector
    from video.remote.creative_review import KimiCreativeReviewer
    from video.remote.engines import RemotionEngine
    from video.remote.r2 import R2ObjectStore
    from video.remote.store import JobRepository

    parser = argparse.ArgumentParser()
    parser.add_argument("--job-id", required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    signing_key = os.environ.get("JOB_SIGNING_KEY")
    if not signing_key:
        raise SystemExit("JOB_SIGNING_KEY is required")
    if not any(os.environ.get(name) for name in ("KIMI_API_KEY", "MOONSHOT_API_KEY", "NVIDIA_API_KEY")):
        raise SystemExit("Codespaces Kimi credential is required")
    repository = JobRepository(R2ObjectStore.from_environ(os.environ))
    worker = RemoteProductionWorker(
        repository=repository,
        director=CodespacesCreativeDirector(),
        collector_factory=lambda work, candidate: AssetCollector(work, candidate),
        audio_factory=lambda work: AudioProducer(work),
        engine=RemotionEngine(root / "video_studio"),
        reviewer=KimiCreativeReviewer(),
        work_root=root / "output" / "remote_jobs",
        package_root=root / "output" / "video_production",
        signing_key=signing_key,
        cost_guard=CostGuard.from_environ(),
    )
    state = worker.run(args.job_id)
    print(json.dumps({"job_id": args.job_id, "state": state["state"], "revision": state["revision"]}))


if __name__ == "__main__":
    main()

