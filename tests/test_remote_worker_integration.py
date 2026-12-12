"""Mocked end-to-end worker integration; no claim of a real render or live API."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.remote_production_fixture import analysis, manifest
from video.remote.asset_collector import AssetCollector
from video.remote.audio_production import AudioProducer
from video.remote.cost_guard import CostGuard
from video.remote.protocol import create_job_envelope
from video.remote.store import JobRepository, LocalObjectStore
from video.remote.worker import RemoteProductionWorker


class FakeEngine:
    def __init__(self):
        self.hashes = {}
        self.rendered = []
        self.assemblies = 0

    def render_scene(self, production, scene_id, work, assets):
        scene = next(item for item in production["video"]["scenes"] if item["scene_id"] == scene_id)
        digest = hashlib.sha256(json.dumps(scene, sort_keys=True).encode()).hexdigest()
        path = Path(work) / "render" / f"{scene_id}.mp4"
        path.parent.mkdir(exist_ok=True)
        reused = self.hashes.get(scene_id) == digest and path.is_file()
        if not reused:
            path.write_bytes(b"0000ftyp-scene")
            self.hashes[scene_id] = digest
            self.rendered.append(scene_id)
        return {"path": str(path), "scene_hash": digest, "reused": reused}

    def assemble(self, production, scenes, work):
        self.assemblies += 1
        video, thumbnail = Path(work) / "final_video.mp4", Path(work) / "thumbnail.jpg"
        video.write_bytes(b"0000ftyp-final-video")
        thumbnail.write_bytes(b"thumbnail")
        return {"video_path": str(video), "thumbnail_path": str(thumbnail),
                "sha256": hashlib.sha256(video.read_bytes()).hexdigest(),
                "scene_hashes": [item["scene_hash"] for item in scenes]}


def pass_qa(production, ledger, video, srt, work):
    frames = Path(work) / "preview_frames"
    frames.mkdir(exist_ok=True)
    frame = frames / "start.png"
    frame.write_bytes(b"\x89PNG\r\n\x1a\nframe")
    report = {"status": "PASS", "preview_frames": [{"path": str(frame), "passed": True}], "checks": []}
    (Path(work) / "qa_report.json").write_text(json.dumps(report), encoding="utf-8")
    return report


def approved(*args, **kwargs):
    return {"status": "PASS", "overall_assessment": "Approved", "factual_consistency": True,
            "visual_relevance": True, "continuity": True, "text_placement": True,
            "subtitle_composition": True, "scene_findings": []}


class RemoteWorkerIntegrationTests(unittest.TestCase):
    def make_worker(self, root, director=None, reviewer=None, engine=None):
        repository = JobRepository(LocalObjectStore(root / "store"))
        evidence = {"verified_claims": [{"claim_id": "claim-1", "statement": "Supported"}]}
        social = {"instagram_caption": "Caption", "hashtags": ["#Technology"],
                  "youtube_title": "Title", "youtube_description": "Description"}
        brief = {"concept": "Measured explanation"}
        envelope = create_job_envelope(
            "cand_test", evidence, social, brief, {"duration_seconds": 35},
            "signing-secret", job_id="job_test",
        )
        repository.create(envelope)
        director = director or mock.Mock()
        if isinstance(director, mock.Mock):
            director.create_manifest.return_value = (analysis(), manifest())
        runner = mock.Mock()
        runner.run.return_value = mock.Mock(returncode=0, stdout='{"format":{"duration":"5.0"}}')

        def synth(text, destination, voice):
            Path(destination).write_bytes(b"audio")
            return [{"text": word, "start": index, "end": index + 0.5}
                    for index, word in enumerate(text.split())]

        reviewer = reviewer or mock.Mock(review=mock.Mock(side_effect=approved))
        for _cost_mock, _calls in ((director, 2), (reviewer, 1)):
            if isinstance(_cost_mock, mock.Mock):
                _cost_mock.calls = _calls
                _cost_mock.total_tokens = 0
        worker = RemoteProductionWorker(
            repository, director,
            lambda work, candidate: AssetCollector(work, candidate, environ={}),
            lambda work: AudioProducer(work, runner=runner, synth_fn=synth),
            engine or FakeEngine(), reviewer,
            root / "work", root / "packages", "signing-secret",
            cost_guard=CostGuard(), qa_fn=pass_qa, heartbeat_seconds=0,
        )
        return worker, director

    def test_mocked_pipeline_completes_real_artifact_protocol(self):
        with tempfile.TemporaryDirectory() as temp:
            worker, director = self.make_worker(Path(temp))
            state = worker.run("job_test")
            self.assertEqual(state["state"], "COMPLETED")
            self.assertIn("KIMI_ANALYSIS", state["history"])
            self.assertIn("KIMI_REVIEW", state["history"])
            data, _ = worker.repository.get_artifact("job_test", "final_video.mp4")
            self.assertEqual(data, b"0000ftyp-final-video")
            director.create_manifest.assert_called_once()
            self.assertEqual(worker.run("job_test")["state"], "COMPLETED")
            director.create_manifest.assert_called_once()

    def test_scene_correction_does_not_rerender_unchanged_scenes(self):
        with tempfile.TemporaryDirectory() as temp:
            engine = FakeEngine()
            blocking = {"status": "REVIEW_REQUIRED", "overall_assessment": "Camera correction",
                        "factual_consistency": True, "visual_relevance": False, "continuity": True,
                        "text_placement": True, "subtitle_composition": True,
                        "scene_findings": [{"scene_id": "scene-02", "severity": "blocking",
                                            "issue": "camera", "correction": {"camera": "pull_out"}}]}
            reviewer = mock.Mock(review=mock.Mock(side_effect=[blocking, approved()]))
            worker, _ = self.make_worker(Path(temp), reviewer=reviewer, engine=engine)
            self.assertEqual(worker.run("job_test")["state"], "COMPLETED")
            self.assertEqual(engine.rendered, ["scene-01", "scene-02", "scene-03", "scene-02"])
            self.assertEqual(engine.assemblies, 2)


if __name__ == "__main__":
    unittest.main()

