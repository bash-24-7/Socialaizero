"""Version-3 executable production manifest with declarative scene controls."""
from __future__ import annotations

import hashlib
import json
import re

SCHEMA_VERSION = 3
SCENE_ID_RE = re.compile(r"^scene-[0-9]{2}$")
ENGINES = {"remotion"}
VISUAL_TYPES = {"footage", "image", "diagram", "typography", "collage", "ui_demo"}
CAMERA_TYPES = {"static", "push_in", "pull_out", "pan_left", "pan_right", "parallax"}
TRANSITION_TYPES = {"cut", "fade", "wipe", "slide"}
FORBIDDEN_KEYS = {"code", "javascript", "html", "shell", "command", "script", "eval"}
SCENE_TEXT_FIELDS = (
    "narration", "on_screen_text", "purpose", "main_visual_subject",
    "visual_composition", "image_generation_prompt", "camera_movement",
    "animation_instructions", "motion_graphics", "lighting", "depth_and_parallax",
    "transition",
)
SCENE_LIST_FIELDS = (
    "required_real_footage", "required_image_assets", "colour_palette",
    "audio_cues", "subtitle_timing", "asset_ids", "evidence_claim_ids",
)


class ProductionManifestError(ValueError):
    def __init__(self, violations):
        self.violations = list(violations)
        super().__init__("production_manifest_invalid:" + ",".join(self.violations))


def _number(value):
    return not isinstance(value, bool) and isinstance(value, (int, float))


def _text_list(value):
    return isinstance(value, list) and all(isinstance(item, str) and item.strip() for item in value)


def _scan_forbidden(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in FORBIDDEN_KEYS:
                yield f"generated_code_forbidden:{key}"
            yield from _scan_forbidden(item)
    elif isinstance(value, list):
        for item in value:
            yield from _scan_forbidden(item)


def _validate_subtitles(scene, violations):
    start, end = scene.get("start_seconds", 0), scene.get("end_seconds", 0)
    for index, cue in enumerate(scene.get("subtitle_timing", [])):
        if not isinstance(cue, dict) or set(cue) != {"start_seconds", "end_seconds", "text"}:
            violations.append(f"subtitle_fields:{scene.get('scene_id')}:{index}")
            continue
        if not isinstance(cue["text"], str) or not cue["text"].strip():
            violations.append(f"subtitle_text:{scene.get('scene_id')}:{index}")
        elif "—" in cue["text"] or "–" in cue["text"]:
            violations.append(f"subtitle_em_dash:{scene.get('scene_id')}:{index}")
        if not _number(cue["start_seconds"]) or not _number(cue["end_seconds"]):
            violations.append(f"subtitle_time_type:{scene.get('scene_id')}:{index}")
        elif not start <= cue["start_seconds"] < cue["end_seconds"] <= end:
            violations.append(f"subtitle_bounds:{scene.get('scene_id')}:{index}")


def _validate_scene(scene, index, cursor, purposes, asset_ids, evidence_ids, violations, engines):
    if not isinstance(scene, dict):
        violations.append(f"scene_type:{index}")
        return cursor
    sid = scene.get("scene_id")
    if not isinstance(sid, str) or not SCENE_ID_RE.fullmatch(sid):
        violations.append(f"scene_id:{index}")
    for field in SCENE_TEXT_FIELDS:
        if not isinstance(scene.get(field), str) or not scene[field].strip():
            violations.append(f"scene_{field}:{sid}")
    # No em/en dashes in spoken or on-screen text (house style: commas,
    # colons or periods instead). Subtitle cues are checked separately.
    for field in ("narration", "on_screen_text"):
        value = scene.get(field)
        if isinstance(value, str) and ("—" in value or "–" in value):
            violations.append(f"scene_em_dash:{sid}")
            break
    for field in SCENE_LIST_FIELDS:
        if not isinstance(scene.get(field), list):
            violations.append(f"scene_{field}_type:{sid}")
    for field in ("required_real_footage", "required_image_assets", "colour_palette", "audio_cues", "asset_ids", "evidence_claim_ids"):
        if isinstance(scene.get(field), list) and not _text_list(scene[field]):
            violations.append(f"scene_{field}_items:{sid}")
    purpose = scene.get("purpose")
    if isinstance(purpose, str):
        normalized = purpose.strip().casefold()
        if normalized in purposes:
            violations.append(f"scene_repeated_purpose:{sid}")
        purposes.add(normalized)
    start, end, duration = scene.get("start_seconds"), scene.get("end_seconds"), scene.get("duration_seconds")
    if not all(_number(value) for value in (start, end, duration)):
        violations.append(f"scene_time_type:{sid}")
        return cursor
    if abs(start - cursor) > 0.001 or end <= start or abs((end - start) - duration) > 0.001:
        violations.append(f"scene_continuity:{sid}")
    if scene.get("start_frame") != round(start * 30) or scene.get("end_frame") != round(end * 30):
        violations.append(f"scene_frames:{sid}")
    if scene.get("engine") not in engines:
        violations.append(f"scene_engine_unavailable:{sid}")
    if scene.get("visual_type") not in VISUAL_TYPES:
        violations.append(f"scene_visual_type:{sid}")
    if scene.get("camera") not in CAMERA_TYPES:
        violations.append(f"scene_camera:{sid}")
    if scene.get("transition_type") not in TRANSITION_TYPES:
        violations.append(f"scene_transition:{sid}")
    if scene.get("visual_type") in {"diagram", "collage"} and not scene.get("required_real_footage"):
        disclosure = scene.get("generated_imagery_disclosure")
        if not isinstance(disclosure, str) or "not actual footage" not in disclosure.lower():
            violations.append(f"scene_generated_disclosure:{sid}")
    for asset_id in scene.get("asset_ids", []):
        if asset_id not in asset_ids:
            violations.append(f"scene_unknown_asset:{sid}:{asset_id}")
    for claim_id in scene.get("evidence_claim_ids", []):
        if evidence_ids is not None and claim_id not in evidence_ids:
            violations.append(f"scene_unknown_claim:{sid}:{claim_id}")
    _validate_subtitles(scene, violations)
    return end


def validate_production_manifest(manifest, evidence_package=None, engines=None):
    allowed_engines = ENGINES if engines is None else frozenset(engines)
    if not isinstance(manifest, dict):
        return ["manifest_type"]
    violations = list(_scan_forbidden(manifest))
    required = {"schema_version", "job_id", "candidate_id", "model", "editorial", "video", "audio", "assets", "quality_requirements"}
    if set(manifest) != required:
        violations.append("manifest_fields")
    if manifest.get("schema_version") != SCHEMA_VERSION:
        violations.append("schema_version")
    for field in ("job_id", "candidate_id", "model"):
        if not isinstance(manifest.get(field), str) or not manifest[field].strip():
            violations.append(f"manifest_{field}")
    if not isinstance(manifest.get("editorial"), dict) or not isinstance(manifest.get("audio"), dict):
        violations.append("manifest_editorial_audio")
    video = manifest.get("video") if isinstance(manifest.get("video"), dict) else {}
    expected = (1080, 1920, 30, "mp4", "h264", "aac")
    actual = tuple(video.get(field) for field in ("width", "height", "fps", "format", "codec", "audio_codec"))
    if actual != expected:
        violations.append("video_format")
    duration = video.get("duration_seconds")
    if not _number(duration) or not 25 <= duration <= 45:
        violations.append("video_duration")
        duration = 0
    scenes = video.get("scenes")
    if not isinstance(scenes, list) or not 3 <= len(scenes) <= 10:
        violations.append("scene_count")
        scenes = []
    assets = manifest.get("assets")
    if not isinstance(assets, list):
        violations.append("assets_type")
        assets = []
    asset_ids = set()
    for index, asset in enumerate(assets):
        fields = {"asset_id", "kind", "search_instructions", "generation_prompt", "usage", "source_requirements"}
        if not isinstance(asset, dict) or set(asset) != fields:
            violations.append(f"asset_fields:{index}")
            continue
        asset_id = asset["asset_id"]
        if not isinstance(asset_id, str) or not asset_id.strip() or asset_id in asset_ids:
            violations.append(f"asset_id:{index}")
        asset_ids.add(asset_id)
        for field in ("kind", "search_instructions", "usage", "source_requirements"):
            if not isinstance(asset[field], str) or not asset[field].strip():
                violations.append(f"asset_{field}:{asset_id}")
        if not isinstance(asset["generation_prompt"], str):
            violations.append(f"asset_generation_prompt:{asset_id}")
    evidence_ids = None
    if evidence_package is not None:
        claims = evidence_package.get("verified_claims", evidence_package.get("claims", []))
        evidence_ids = {claim.get("claim_id") for claim in claims if isinstance(claim, dict)}
    cursor = 0.0
    purposes = set()
    for index, scene in enumerate(scenes):
        cursor = _validate_scene(scene, index, cursor, purposes, asset_ids, evidence_ids, violations, allowed_engines)
    if scenes and abs(cursor - duration) > 0.001:
        violations.append("scene_total_duration")
    quality = manifest.get("quality_requirements") if isinstance(manifest.get("quality_requirements"), dict) else {}
    if not 0 <= quality.get("max_correction_iterations", -1) <= 2:
        violations.append("correction_limit")
    return list(dict.fromkeys(violations))


def assert_valid_production_manifest(manifest, evidence_package=None, engines=None):
    violations = validate_production_manifest(manifest, evidence_package, engines=engines)
    if violations:
        raise ProductionManifestError(violations)
    return manifest


def manifest_digest(manifest):
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()

