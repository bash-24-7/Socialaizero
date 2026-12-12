"""Staged Kimi editorial and video-production package generation."""
from __future__ import annotations

import json
import os
from pathlib import Path

from video.content_adapter import (
    VideoPackageError,
    _load_six_section_content,
    _parse_package,
    _validate_numeric_fields,
    _validate_production_fields,
    _with_integrity_digests,
    candidate_to_raw_tweet,
    validate_video_package,
)
from video.kimi_client import ask_kimi
from ai.content_generator import build_context

PRODUCTION_PROMPT_FILE = Path(__file__).resolve().parent.parent / "ai" / "kimi_production_prompt.txt"
MAX_REPAIRS = 2


def _configured_model():
    return os.environ.get("KIMI_MODEL", "kimi-k3.1-pro")


def _json_call(stage, payload, call_kimi, validate=None):
    prompt = json.dumps(payload, ensure_ascii=False)
    violations = []
    for attempt in range(MAX_REPAIRS + 1):
        response = call_kimi(
            prompt,
            max_tokens=3000,
            system_file=str(PRODUCTION_PROMPT_FILE),
            temperature=0.4,
            json_mode=True,
        )
        try:
            result = _parse_package(response)
            if validate is not None:
                validate(result)
            return result
        except VideoPackageError as error:
            violations = error.violations or [error.code]
        except (TypeError, ValueError, json.JSONDecodeError):
            violations = ["invalid_json"]
        prompt = json.dumps({
            "task": f"Repair {stage} and return one complete strict JSON object.",
            "violations_to_fix": violations,
            "invalid_response": response,
            "original_input": payload,
        }, ensure_ascii=False)
    code = "VIDEO_SCRIPT_INVALID" if stage == "metadata" else f"VIDEO_{stage.upper()}_INVALID"
    raise VideoPackageError(code, violations)


def _brief_input(raw_tweet, source_context, six_section):
    return {
        "stage": "editorial_brief",
        "requirements": {
            "story_brief_fields": [
                "summary", "why_it_matters", "what_is_new", "audience_value",
                "editorial_angle", "factual_limitations", "video_concept",
            ],
            "title_options": 5,
            "hook_options": 3,
            "recommended_title_and_hook": True,
            "selection_reason": True,
        },
        "raw_tweet": raw_tweet,
        "verified_source_context": source_context,
        "six_section_package": six_section,
    }


def _storyboard_input(raw_tweet, source_context, six_section, brief):
    return {
        "stage": "narration_and_storyboard",
        "selected_title": brief["recommended_title"],
        "selected_hook": brief["recommended_hook"],
        "editorial_brief": brief["story_brief"],
        "requirements": {
            "duration_seconds": "25-45, target 35",
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "scene_count": 5,
            "continuous_frame_ranges": True,
            "narration_words": "75-140 total",
            "flat_fields": [
                "hook", "hero_prompt", "narration", "stats", "comparison",
                "takeaway", "key_point", "broll_query", "outro_line", "production",
            ],
        },
        "raw_tweet": raw_tweet,
        "verified_source_context": source_context,
        "six_section_package": six_section,
    }


def _metadata_input(raw_tweet, brief, storyboard):
    return {
        "stage": "caption_and_platform_metadata",
        "requirements": {
            "ig_caption": "1-2 lines under 220 characters, no hashtags in the body",
            "hashtags": "5-8 unique relevant hashtags",
            "yt_title": brief["recommended_title"],
            "yt_description": "2-4 body lines including captured source credit, then hashtags and #Shorts",
            "alternative_opening_lines": 2,
            "pinned_comment": "one optional audience question",
        },
        "raw_tweet": raw_tweet,
        "editorial_brief": brief["story_brief"],
        "production": storyboard["production"],
    }


def _validate_brief(brief):
    required = (
        "story_brief", "title_options", "hook_options",
        "recommended_title", "recommended_hook", "selection_reason",
    )
    if any(field not in brief for field in required):
        raise VideoPackageError("VIDEO_BRIEF_INVALID", ["brief_fields"])
    if not isinstance(brief["story_brief"], dict):
        raise VideoPackageError("VIDEO_BRIEF_INVALID", ["story_brief_type"])
    fields = (
        "summary", "why_it_matters", "what_is_new", "audience_value",
        "editorial_angle", "factual_limitations", "video_concept",
    )
    if any(not isinstance(brief["story_brief"].get(field), str) or not brief["story_brief"][field].strip() for field in fields):
        raise VideoPackageError("VIDEO_BRIEF_INVALID", ["story_brief_fields"])
    if not isinstance(brief["title_options"], list) or len(brief["title_options"]) != 5:
        raise VideoPackageError("VIDEO_BRIEF_INVALID", ["title_options"])
    if not isinstance(brief["hook_options"], list) or len(brief["hook_options"]) != 3:
        raise VideoPackageError("VIDEO_BRIEF_INVALID", ["hook_options"])
    if brief["recommended_title"] not in brief["title_options"]:
        raise VideoPackageError("VIDEO_BRIEF_INVALID", ["recommended_title"])
    if brief["recommended_hook"] not in brief["hook_options"]:
        raise VideoPackageError("VIDEO_BRIEF_INVALID", ["recommended_hook"])


def _validate_storyboard(storyboard, candidate):
    if not isinstance(storyboard.get("production"), dict):
        raise VideoPackageError("VIDEO_STORYBOARD_INVALID", ["production_type"])
    violations = _validate_production_fields(storyboard)
    _validate_numeric_fields(storyboard, candidate, violations)
    if violations:
        raise VideoPackageError("VIDEO_STORYBOARD_INVALID", violations)


def _validate_metadata(metadata, candidate, brief, storyboard):
    violations = validate_video_package({
        "schema_version": 2,
        "candidate_id": candidate["candidate_id"],
        "model": _configured_model(),
        **brief,
        **storyboard,
        **metadata,
    }, candidate)
    if violations:
        raise VideoPackageError("VIDEO_METADATA_INVALID", violations)


def build_video_package(candidate, kimi_fn=None, gemini_fn=None):
    """Create a version-2 package through three independently repaired stages."""
    six_section = _load_six_section_content(candidate)
    raw_tweet = candidate_to_raw_tweet(candidate)
    source_candidate = _with_integrity_digests(candidate)
    try:
        source_context = json.loads(build_context(source_candidate))
    except (OSError, TypeError, ValueError) as error:
        raise VideoPackageError("VIDEO_SOURCE_INVALID", ["source_context"]) from error
    if not PRODUCTION_PROMPT_FILE.is_file():
        raise VideoPackageError("VIDEO_PROMPT_MISSING", [str(PRODUCTION_PROMPT_FILE)])
    call_kimi = kimi_fn or gemini_fn or ask_kimi

    brief = _json_call("brief", _brief_input(raw_tweet, source_context, six_section), call_kimi, _validate_brief)
    storyboard = _json_call(
        "storyboard",
        _storyboard_input(raw_tweet, source_context, six_section, brief),
        call_kimi,
        lambda result: _validate_storyboard(result, candidate),
    )
    metadata = _json_call(
        "metadata",
        _metadata_input(raw_tweet, brief, storyboard),
        call_kimi,
        lambda result: _validate_metadata(result, candidate, brief, storyboard),
    )

    package = {
        "schema_version": 2,
        "candidate_id": candidate["candidate_id"],
        "model": _configured_model(),
        **brief,
        **storyboard,
        **metadata,
    }
    violations = validate_video_package(package, candidate)
    if violations:
        raise VideoPackageError("VIDEO_SCRIPT_INVALID", violations)
    return package
