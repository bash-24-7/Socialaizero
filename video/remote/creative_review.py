"""Bounded Kimi vision review with scene-specific declarative corrections only."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from video.kimi_client import ask_kimi_json

REVIEW_INSTRUCTIONS = """You are the Codespaces-side Kimi video review director.
Review supplied frames, verified evidence, scene specifications, and deterministic QA.
Return one strict JSON object with status (PASS or REVIEW_REQUIRED),
overall_assessment, factual_consistency, visual_relevance, continuity,
text_placement, subtitle_composition (booleans), and scene_findings. Each finding
has scene_id, severity (info or blocking), issue, and correction. correction is
an object containing only declarative on_screen_text, visual_composition, camera,
transition_type, animation_instructions, or motion_graphics changes. Never alter
facts or narration, never approve unsupported claims, and never emit code. Do not
request a full rerender for an isolated scene defect. If evidence, rights, or
quality remains inadequate, use REVIEW_REQUIRED."""
CORRECTION_FIELDS = {
    "on_screen_text", "visual_composition", "camera", "transition_type",
    "animation_instructions", "motion_graphics",
}


class CreativeReviewError(RuntimeError):
    pass


class KimiCreativeReviewer:
    def __init__(self, *, call_json=None, environ=None, max_frames=8):
        self.call_json = call_json or ask_kimi_json
        self.environ = dict(os.environ if environ is None else environ)
        self.max_frames = max_frames
        self.calls = 0
        self.total_tokens = 0

    def review(self, manifest, evidence_package, qa_report, frame_paths):
        content = [{"type": "text", "text": json.dumps({
            "production_manifest": manifest, "verified_evidence": evidence_package,
            "deterministic_qa": qa_report,
        }, ensure_ascii=False)}]
        for path in list(frame_paths)[:self.max_frames]:
            data = Path(path).read_bytes()
            if len(data) > 5 * 1024 * 1024 or data[:8] != b"\x89PNG\r\n\x1a\n":
                raise CreativeReviewError("review_frame_invalid")
            encoded = base64.b64encode(data).decode("ascii")
            content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}"}})
        result = self.call_json(
            content, system_instruction=REVIEW_INSTRUCTIONS,
            environ=self.environ, max_tokens=3500,
        )
        review = result.get("json") if isinstance(result, dict) else None
        self.calls += 1
        usage = result.get("usage", {}) if isinstance(result, dict) else {}
        self.total_tokens += int(usage.get("total_tokens") or 0)
        self.validate(review, manifest)
        return review

    @staticmethod
    def validate(review, manifest):
        if not isinstance(review, dict) or review.get("status") not in {"PASS", "REVIEW_REQUIRED"}:
            raise CreativeReviewError("review_response_invalid")
        for field in ("factual_consistency", "visual_relevance", "continuity", "text_placement", "subtitle_composition"):
            if not isinstance(review.get(field), bool):
                raise CreativeReviewError(f"review_{field}_invalid")
        if not isinstance(review.get("overall_assessment"), str) or not isinstance(review.get("scene_findings"), list):
            raise CreativeReviewError("review_fields_invalid")
        scene_ids = {scene["scene_id"] for scene in manifest["video"]["scenes"]}
        for finding in review["scene_findings"]:
            if finding.get("scene_id") not in scene_ids or finding.get("severity") not in {"info", "blocking"}:
                raise CreativeReviewError("review_scene_finding_invalid")
            correction = finding.get("correction", {})
            if not isinstance(correction, dict) or set(correction) - CORRECTION_FIELDS:
                raise CreativeReviewError("review_correction_forbidden")
        if review["status"] == "PASS" and not all(review[field] for field in (
            "factual_consistency", "visual_relevance", "continuity", "text_placement", "subtitle_composition",
        )):
            raise CreativeReviewError("review_pass_contradiction")


def apply_scene_corrections(manifest, review):
    """Apply only non-factual scene-local corrections; return changed scene IDs."""
    if not review.get("factual_consistency"):
        raise CreativeReviewError("factual_correction_requires_review")
    changed = []
    scenes = {scene["scene_id"]: scene for scene in manifest["video"]["scenes"]}
    for finding in review["scene_findings"]:
        if finding["severity"] != "blocking":
            continue
        scene = scenes[finding["scene_id"]]
        for field, value in finding.get("correction", {}).items():
            if not isinstance(value, str) or not value.strip():
                raise CreativeReviewError("correction_value_invalid")
            if field == "on_screen_text" and value.strip() not in scene.get(field, ""):
                raise CreativeReviewError("new_factual_text_requires_review")
            if scene.get(field) != value:
                scene[field] = value
                if finding["scene_id"] not in changed:
                    changed.append(finding["scene_id"])
    return changed
