"""Replaceable scene-engine contract and trusted Remotion implementation."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

from video.remote.protocol import ID_RE, canonical_json


class RenderError(RuntimeError):
    pass


class RemotionEngine:
    name = "remotion"
    renderer_revision = "directed-v3"

    def __init__(self, studio_dir, *, runner=None, environ=None, timeout=1800, concurrency=1):
        self.studio_dir = Path(studio_dir)
        self.runner = runner or subprocess
        self.environ = dict(os.environ if environ is None else environ)
        self.timeout = timeout
        self.concurrency = concurrency

    def _run(self, args, timeout=None):
        env = {
            "PATH": self.environ.get("PATH", os.defpath),
            "HOME": self.environ.get("HOME", str(Path.home())),
            "REMOTION_FPS": "30", "REMOTION_CONCURRENCY": str(self.concurrency),
            "PUPPETEER_EXECUTABLE_PATH": self.environ.get("PUPPETEER_EXECUTABLE_PATH", "/usr/bin/chromium"),
        }
        completed = self.runner.run(
            [str(item) for item in args], cwd=self.studio_dir, env=env,
            capture_output=True, text=True, timeout=timeout or self.timeout, check=False,
        )
        if completed.returncode != 0:
            detail = ((completed.stderr or completed.stdout or "").strip())[-1000:]
            raise RenderError(f"render_command_failed:{args[0]}:returncode={completed.returncode!r}:{detail}")
        return completed

    def _prepare(self, manifest, work_dir, assets):
        job_id = manifest["job_id"]
        if not ID_RE.fullmatch(job_id):
            raise RenderError("job_id_invalid")
        public = self.studio_dir / "public" / "directed" / job_id
        public.mkdir(parents=True, exist_ok=True)
        props_manifest = copy.deepcopy(manifest)
        asset_props = {}
        for asset_id, item in assets.items():
            source = Path(item["path"])
            if not source.is_file():
                raise RenderError(f"asset_missing:{asset_id}")
            target = public / "assets" / source.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            asset_props[asset_id] = {
                "path": f"directed/{job_id}/assets/{source.name}",
                "media_type": item["media_type"],
            }
        for scene in props_manifest["video"]["scenes"]:
            audio = scene.get("narration_audio")
            if audio:
                source = Path(audio)
                if not source.is_file():
                    raise RenderError(f"narration_missing:{scene['scene_id']}")
                target = public / "audio" / f"{scene['scene_id']}.mp3"
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                scene["narration_audio"] = f"directed/{job_id}/audio/{scene['scene_id']}.mp3"
        return props_manifest, asset_props

    @staticmethod
    def _scene_hash(scene, props_manifest, assets):
        digests = {}
        for asset_id, item in assets.items():
            path = Path(item["path"])
            digests[asset_id] = hashlib.sha256(path.read_bytes()).hexdigest()
        audio = scene.get("narration_audio")
        if audio:
            digests["narration"] = hashlib.sha256(Path(audio).read_bytes()).hexdigest()
        return hashlib.sha256(canonical_json({
            "scene": scene, "assets": digests, "renderer": RemotionEngine.renderer_revision,
            "video": {key: value for key, value in props_manifest["video"].items() if key != "scenes"},
        })).hexdigest()

    def render_scene(self, manifest, scene_id, work_dir, assets):
        work_dir = Path(work_dir)
        render_dir = work_dir / "render"
        render_dir.mkdir(parents=True, exist_ok=True)
        original = next((item for item in manifest["video"]["scenes"] if item["scene_id"] == scene_id), None)
        if original is None:
            raise RenderError("scene_not_found")
        props_manifest, asset_props = self._prepare(manifest, work_dir, assets)
        scene_hash = self._scene_hash(original, props_manifest, assets)
        output = render_dir / f"{scene_id}.mp4"
        report_path = render_dir / f"{scene_id}.json"
        if output.is_file() and report_path.is_file():
            report = json.loads(report_path.read_text(encoding="utf-8"))
            if report.get("scene_hash") == scene_hash and hashlib.sha256(output.read_bytes()).hexdigest() == report.get("sha256"):
                return {"path": str(output), "reused": True, "scene_hash": scene_hash}
        props = {
            "manifest": props_manifest, "assets": asset_props, "sceneId": scene_id,
            "transitionAudio": "whoosh.mp3" if (self.studio_dir / "public" / "whoosh.mp3").is_file() else None,
        }
        props_path = render_dir / f"{scene_id}.props.json"
        props_path.write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
        executable = self.studio_dir / "node_modules" / ".bin" / "remotion"
        cli = self.studio_dir / "node_modules" / "@remotion" / "cli" / "remotion-cli.js"
        prefix = [str(executable)] if executable.is_file() else ["node", str(cli)]
        if not executable.is_file() and not cli.is_file():
            raise RenderError("remotion_cli_unavailable")
        self._run(prefix + [
            "render", "src/index.ts", "DirectedScene", str(output),
            f"--props={props_path}", "--log=warn",
        ])
        if not output.is_file() or len(output.read_bytes()) < 16 or output.read_bytes()[4:8] != b"ftyp":
            raise RenderError("render_output_invalid")
        report = {"scene_hash": scene_hash, "sha256": hashlib.sha256(output.read_bytes()).hexdigest()}
        report_path.write_text(json.dumps(report), encoding="utf-8")
        return {"path": str(output), "reused": False, "scene_hash": scene_hash}

    def assemble(self, manifest, scene_results, work_dir):
        """Join scene segments, add ducked original music, normalize, and export."""
        work_dir = Path(work_dir)
        joined = work_dir / "render" / "joined.mp4"
        final = work_dir / "final_video.mp4"
        concat = work_dir / "render" / "segments.txt"
        concat.parent.mkdir(parents=True, exist_ok=True)
        concat.write_text("".join(
            "file '" + str(Path(item["path"]).resolve()).replace("'", "'\\''") + "'\n"
            for item in scene_results
        ), encoding="utf-8")
        self._run([
            "ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
            "-i", str(concat), "-c", "copy", str(joined),
        ])
        duration = float(manifest["video"]["duration_seconds"])
        filters = (
            "[1:a]volume=0.06[music];"
            "[music][0:a]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=300[ducked];"
            "[0:a][ducked]amix=inputs=2:normalize=0,loudnorm=I=-16:TP=-1.5:LRA=11[audio]"
        )
        self._run([
            "ffmpeg", "-y", "-loglevel", "error", "-i", str(joined),
            "-f", "lavfi", "-i", f"sine=frequency=110:duration={duration}",
            "-filter_complex", filters, "-map", "0:v:0", "-map", "[audio]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-r", "30", "-fps_mode", "cfr", "-c:a", "aac", "-t", str(duration),
            "-movflags", "+faststart", str(final),
        ])
        if not final.is_file() or len(final.read_bytes()) < 16 or final.read_bytes()[4:8] != b"ftyp":
            raise RenderError(f"assembled_video_invalid:size={final.stat().st_size if final.is_file() else 0}")
        thumbnail = work_dir / "thumbnail.jpg"
        self._run([
            "ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5", "-i", str(final),
            "-frames:v", "1", "-q:v", "2", str(thumbnail),
        ], timeout=120)
        return {
            "video_path": str(final), "thumbnail_path": str(thumbnail),
            "sha256": hashlib.sha256(final.read_bytes()).hexdigest(),
            "scene_hashes": [item["scene_hash"] for item in scene_results],
        }

