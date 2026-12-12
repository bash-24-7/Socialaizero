"""Phone-side editorial, social, and initial-brief stages for remote production."""
from __future__ import annotations

import json
import os
from pathlib import Path

from video.kimi_client import ask_kimi
from video.remote.protocol import create_job_envelope

PROMPT_FILE = Path(__file__).resolve().parent.parent / "ai" / "phone_editorial_prompt.txt"
EDITORIAL_TEXT = (
    "story_summary", "editorial_angle", "why_it_matters", "target_audience",
    "storytelling_style", "opening_hook", "main_takeaway",
)
SOCIAL_TEXT = (
    "original_headline", "short_title", "opening_hook", "instagram_caption",
    "facebook_caption", "youtube_title", "youtube_description", "pinned_comment",
    "call_to_action",
)
BRIEF_TEXT = (
    "video_concept", "visual_style", "narrative_structure", "narration_concept",
    "visual_direction", "brand_ending",
)


class PhoneEditorialError(RuntimeError):
    pass


def _text_fields(value, fields, *, allow_empty=frozenset()):
    if not isinstance(value, dict):
        raise PhoneEditorialError("response_type")
    for field in fields:
        if not isinstance(value.get(field), str) or (field not in allow_empty and not value[field].strip()):
            raise PhoneEditorialError(f"field_invalid:{field}")


def _duration(value, field):
    duration = value.get(field)
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 25 <= duration <= 45:
        raise PhoneEditorialError(f"field_invalid:{field}")


def _validate_editorial(value):
    _text_fields(value, EDITORIAL_TEXT)
    _duration(value, "recommended_duration_seconds")


def _validate_social(value):
    _text_fields(value, SOCIAL_TEXT, allow_empty=frozenset({"pinned_comment"}))
    if len(value["youtube_title"]) >= 55 or "#" in value["youtube_title"]:
        raise PhoneEditorialError("youtube_title_invalid")
    tags = value.get("hashtags")
    if not isinstance(tags, list) or not 5 <= len(tags) <= 8:
        raise PhoneEditorialError("hashtags_invalid")
    if any(not isinstance(tag, str) or not tag.startswith("#") for tag in tags):
        raise PhoneEditorialError("hashtags_invalid")
    if len({tag.casefold() for tag in tags}) != len(tags):
        raise PhoneEditorialError("hashtags_duplicate")


def _validate_brief(value):
    _text_fields(value, BRIEF_TEXT)
    _duration(value, "expected_duration_seconds")
    if value["brand_ending"] != "Randomly Wired":
        raise PhoneEditorialError("brand_ending_invalid")
    for field in ("scene_outline", "footage_requirements", "technical_details"):
        items = value.get(field)
        if not isinstance(items, list) or not all(isinstance(item, str) and item.strip() for item in items):
            raise PhoneEditorialError(f"field_invalid:{field}")
    if not 3 <= len(value["scene_outline"]) <= 10:
        raise PhoneEditorialError("scene_outline_invalid")


class PhoneEditorialPipeline:
    def __init__(self, *, call_kimi=None, environ=None, max_repairs=2):
        self.call_kimi = call_kimi or ask_kimi
        self.environ = dict(os.environ if environ is None else environ)
        self.model = self.environ.get("KIMI_MODEL", "kimi-k3.1-pro")
        self.max_repairs = max_repairs
        self.instructions = PROMPT_FILE.read_text(encoding="utf-8")

    def _stage(self, stage, payload, validator):
        prompt = json.dumps({"stage": stage, **payload}, ensure_ascii=False)
        violations = []
        for _ in range(self.max_repairs + 1):
            response = self.call_kimi(
                prompt, system_instruction=self.instructions, environ=self.environ,
                json_mode=True, max_tokens=3500,
            )
            try:
                value = json.loads(response)
                validator(value)
                return value
            except (json.JSONDecodeError, PhoneEditorialError) as error:
                violations = [str(error)]
            prompt = json.dumps({
                "stage": stage + "_repair", "original_input": payload,
                "invalid_response": response, "violations_to_fix": violations,
            }, ensure_ascii=False)
        raise PhoneEditorialError(f"{stage}_invalid:{violations[-1]}")

    def build(self, candidate_id, raw_post, evidence_package, *, job_signing_key=None, production_settings=None):
        base = {
            "candidate_id": candidate_id, "raw_post": raw_post,
            "verified_evidence": evidence_package,
        }
        editorial = self._stage("editorial_analysis", base, _validate_editorial)
        social = self._stage("social_content", {**base, "editorial": editorial}, _validate_social)
        brief = self._stage("initial_video_brief", {
            **base, "editorial": editorial, "social_content": social,
        }, _validate_brief)
        package = {
            "schema_version": 1, "candidate_id": candidate_id, "model": self.model,
            "editorial": editorial, "social": social, "initial_brief": brief,
        }
        if job_signing_key is None:
            return package
        settings = dict(production_settings or {})
        settings.setdefault("duration_seconds", brief["expected_duration_seconds"])
        envelope = create_job_envelope(
            candidate_id, evidence_package, social, brief, settings, job_signing_key,
        )
        return package, envelope
