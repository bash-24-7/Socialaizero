"""Bounded Edge TTS narration with measured timing and no paid-TTS assumption."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path


class AudioProductionError(RuntimeError):
    pass


async def _edge_once(text, voice, rate, destination):
    import edge_tts
    try:
        communication = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
    except TypeError:
        communication = edge_tts.Communicate(text, voice, rate=rate)
    words = []
    with Path(destination).open("wb") as output:
        async for chunk in communication.stream():
            if chunk["type"] == "audio":
                output.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                words.append({"text": chunk["text"], "start": chunk["offset"] / 1e7,
                              "end": (chunk["offset"] + chunk["duration"]) / 1e7})
    if Path(destination).stat().st_size < 1500:
        raise AudioProductionError("narration_audio_empty")
    return words


class AudioProducer:
    def __init__(self, work_dir, *, environ=None, runner=None, synth_fn=None):
        self.work_dir = Path(work_dir)
        self.audio_dir = self.work_dir / "audio"
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        self.environ = dict(os.environ if environ is None else environ)
        self.runner = runner or subprocess
        self.synth_fn = synth_fn or self._edge

    def _edge(self, text, destination, voice):
        return asyncio.run(asyncio.wait_for(
            _edge_once(text, voice, self.environ.get("TTS_RATE", "+12%"), destination), timeout=75,
        ))

    def _duration(self, path):
        completed = self.runner.run([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "json", str(path),
        ], capture_output=True, text=True, timeout=30, check=False)
        if completed.returncode != 0:
            raise AudioProductionError("narration_ffprobe_failed")
        try:
            return float(json.loads(completed.stdout)["format"]["duration"])
        except (KeyError, ValueError, TypeError) as error:
            raise AudioProductionError("narration_duration_invalid") from error

    def produce(self, manifest):
        primary = self.environ.get("TTS_VOICE", "en-US-AndrewNeural")
        voices = [primary, "en-US-JennyNeural", "en-US-GuyNeural"]
        reports = []
        for scene in manifest["video"]["scenes"]:
            sid = scene["scene_id"]
            destination = self.audio_dir / f"{sid}.mp3"
            words = None
            used_voice = None
            for voice in dict.fromkeys(voices):
                try:
                    words = self.synth_fn(scene["narration"], destination, voice)
                    used_voice = voice
                    break
                except Exception as error:
                    reports.append({"scene_id": sid, "voice": voice, "fallback": type(error).__name__})
            if used_voice is None:
                raise AudioProductionError(f"narration_failed:{sid}")
            duration = self._duration(destination)
            if duration + 0.75 > scene["duration_seconds"]:
                raise AudioProductionError(f"narration_exceeds_scene:{sid}")
            lead = max(0.1, (scene["duration_seconds"] - duration) / 2)
            if not words:
                step = duration / max(1, len(scene["narration"].split()))
                words = [{"text": word, "start": index * step, "end": (index + 1) * step}
                         for index, word in enumerate(scene["narration"].split())]
                reports.append({"scene_id": sid, "fallback": "estimated_word_timings"})
            scene["narration_audio"] = str(destination)
            scene["narration_duration_seconds"] = duration
            scene["narration_lead_seconds"] = lead
            scene["word_timings"] = [{"text": item["text"], "start": item["start"] + lead,
                                      "end": item["end"] + lead} for item in words]
            reports.append({"scene_id": sid, "voice": used_voice, "duration_seconds": duration, "lead_seconds": lead})
        return {"engine": "edge-tts", "scenes": reports}
