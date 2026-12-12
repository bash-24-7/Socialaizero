"""Lightweight, dependency-free validation of renderer-facing storyboards."""
from __future__ import annotations

SCENE_IDS = ("s1", "s2", "s3", "s4", "s5")


def validate_production_fields(pkg):
    """Return deterministic production violations without importing pipeline code."""
    violations = []
    production = pkg.get("production")
    if not isinstance(production, dict):
        return ["production_type"]
    duration = production.get("duration_seconds")
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 25 <= duration <= 45:
        violations.append("production_duration")
    if production.get("width") != 1080 or production.get("height") != 1920:
        violations.append("production_dimensions")
    if production.get("fps") != 30:
        violations.append("production_fps")
    if production.get("format") != "mp4":
        violations.append("production_format")
    scenes = production.get("scenes")
    if not isinstance(scenes, list) or len(scenes) != 5:
        return violations + ["production_scenes"]
    cursor = 0.0
    narration = pkg.get("narration") if isinstance(pkg.get("narration"), dict) else {}
    required_text = ("narration", "on_screen_text", "visual_prompt", "animation", "transition")
    for index, scene in enumerate(scenes):
        if not isinstance(scene, dict):
            violations.append(f"production_scene_type:{index}")
            continue
        expected_id = SCENE_IDS[index]
        if scene.get("scene_id") != expected_id:
            violations.append(f"production_scene_id:{expected_id}")
        start, end = scene.get("start_seconds"), scene.get("end_seconds")
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in (start, end)):
            violations.append(f"production_scene_times:{expected_id}")
            continue
        if start != cursor or end <= start:
            violations.append(f"production_scene_order:{expected_id}")
        cursor = end
        if scene.get("start_frame") != int(round(start * 30)) or scene.get("end_frame") != int(round(end * 30)):
            violations.append(f"production_scene_frames:{expected_id}")
        for field in required_text:
            if not isinstance(scene.get(field), str) or not scene[field].strip():
                violations.append(f"production_scene_{field}:{expected_id}")
        if narration.get(expected_id) != scene.get("narration"):
            violations.append(f"production_scene_narration_match:{expected_id}")
    if isinstance(duration, (int, float)) and cursor != duration:
        violations.append("production_scene_duration_sum")
    return violations
