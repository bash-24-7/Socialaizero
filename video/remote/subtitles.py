"""Sentence/word-synchronized SRT generation and deterministic timing checks."""
from __future__ import annotations

import re
import textwrap


def srt_timestamp(seconds):
    milliseconds = max(0, int(round(float(seconds) * 1000)))
    hours, milliseconds = divmod(milliseconds, 3600000)
    minutes, milliseconds = divmod(milliseconds, 60000)
    secs, milliseconds = divmod(milliseconds, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{milliseconds:03d}"


def _group_words(words):
    groups, current = [], []
    for word in words:
        current.append(word)
        characters = sum(len(item["text"]) + 1 for item in current)
        if len(current) >= 5 or characters > 34 or re.search(r"[.!?]$", current[-1]["text"]):
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    return groups


def _estimated_words(scene):
    narration = scene["narration"].split()
    if not narration:
        return []
    start, end = scene["start_seconds"], scene["end_seconds"]
    usable_start, usable_end = start + 0.25, max(start + 0.3, end - 0.25)
    step = (usable_end - usable_start) / len(narration)
    return [{"text": word, "start": usable_start + index * step,
             "end": usable_start + (index + 1) * step} for index, word in enumerate(narration)]


def cues_from_scene(scene):
    words = scene.get("word_timings") or _estimated_words(scene)
    offset = scene["start_seconds"] if scene.get("word_timings") else 0
    cues = []
    for group in _group_words(words):
        start = max(scene["start_seconds"], group[0]["start"] + offset)
        end = min(scene["end_seconds"], group[-1]["end"] + offset)
        if end <= start:
            end = min(scene["end_seconds"], start + 0.5)
        text = " ".join(item["text"] for item in group)
        cues.append({"start_seconds": start, "end_seconds": end,
                     "text": "\n".join(textwrap.wrap(text, width=32, max_lines=2, placeholder="…"))})
    return cues


def build_srt(manifest):
    cues = []
    for scene in manifest["video"]["scenes"]:
        cues.extend(cues_from_scene(scene))
    if not cues:
        raise ValueError("subtitles_empty")
    previous_end = 0.0
    lines = []
    for index, cue in enumerate(cues, 1):
        if cue["start_seconds"] < previous_end or cue["end_seconds"] <= cue["start_seconds"]:
            raise ValueError(f"subtitle_overlap:{index}")
        if len(cue["text"].splitlines()) > 2:
            raise ValueError(f"subtitle_lines:{index}")
        previous_end = cue["end_seconds"]
        lines.extend([
            str(index), f"{srt_timestamp(cue['start_seconds'])} --> {srt_timestamp(cue['end_seconds'])}",
            cue["text"], "",
        ])
    return "\n".join(lines), cues
