"""Convert verified SocialAI Zero candidates into validated video scripts."""
from __future__ import annotations

import json
import math
import re
import hashlib
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit

import candidate_store

from ai.content_generator import build_context
from ai.content_writer import validate_generated_content
from ai.gemini_client import ask_gemini

SCENE_IDS = ("s1", "s2", "s3", "s4", "s5")
MAX_REPAIRS = 2
PROMPT_FILE = Path(__file__).resolve().parent.parent / "ai" / "video_script_prompt.txt"
BASE_DIR = Path.home() / "SocialAI-Zero"
BANNED_HOOK_STARTS = ("hello", "hey guys", "today in tech news", "welcome")
HASHTAG_RE = re.compile(r"#[A-Za-z0-9_]+$")
URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
MENTION_RE = re.compile(r"(?<![\w])@[A-Za-z0-9_]+")


class VideoPackageError(RuntimeError):
    """A typed, fail-closed video package error."""

    def __init__(self, code, violations=None):
        self.code = code
        self.violations = list(violations or [])
        suffix = f": {', '.join(self.violations)}" if self.violations else ""
        super().__init__(code + suffix)


def _text_value(mapping, *keys):
    if not isinstance(mapping, dict):
        return None
    for key in keys:
        value = mapping.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _captured_handle(candidate):
    value = _text_value(candidate, "author_handle", "handle", "username")
    author = candidate.get("author") if isinstance(candidate, dict) else None
    if not value and isinstance(author, dict):
        value = _text_value(author, "handle", "username", "screen_name")
    if not value and isinstance(author, str) and author.strip().startswith("@"):
        value = author.strip()
    if not value:
        url = _text_value(candidate, "post_url")
        if url:
            parts = urlsplit(url)
            host = (parts.hostname or "").lower()
            if host in {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}:
                segment = parts.path.strip("/").split("/", 1)[0]
                if segment.lower() not in {"", "home", "explore", "search", "status"}:
                    value = segment
    if not value:
        return None
    handle = value.strip().lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,30}", handle):
        return None
    return "@" + handle


def candidate_to_raw_tweet(candidate):
    """Map captured fields only; missing identity fails instead of inventing it."""
    if not isinstance(candidate, dict):
        raise VideoPackageError("VIDEO_SOURCE_INVALID", ["candidate_type"])
    text = _text_value(candidate, "text", "full_text")
    text = re.sub(r"https?://t\.co/\S+", "", text or "", flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip()
    handle = _captured_handle(candidate)
    violations = []
    if not text:
        violations.append("source_text")
    if not handle:
        violations.append("source_handle")
    if violations:
        raise VideoPackageError("VIDEO_SOURCE_INVALID", violations)

    author = candidate.get("author")
    name = _text_value(candidate, "author_name", "name", "display_name")
    if not name and isinstance(author, dict):
        name = _text_value(author, "name", "display_name", "displayName")
    if not name and isinstance(author, str) and not author.strip().startswith("@"):
        name = author.strip()
    if not name:
        name = handle
    capture = candidate.get("capture_evidence")
    verified = candidate.get("verified") is True or candidate.get("is_verified") is True
    if isinstance(capture, dict):
        verified = verified or capture.get("verified") is True
    created_at = _text_value(candidate, "created_at", "date", "timestamp_display")
    return {
        "name": name,
        "handle": handle,
        "text": text,
        "created_at": created_at,
        "verified": verified,
        "avatar": None,
    }


def _load_six_section_content(candidate):
    if candidate.get("content_generation_status") != "COMPLETED":
        raise VideoPackageError("VIDEO_CONTENT_INVALID", ["content_generation_status"])
    path = _text_value(candidate, "generated_content_path")
    content_paths = candidate.get("content_paths")
    if not path and isinstance(content_paths, dict):
        path = _text_value(content_paths, "full_content")
    if not path:
        raise VideoPackageError("VIDEO_CONTENT_INVALID", ["generated_content_path"])
    content_path = Path(path)
    if not content_path.is_absolute():
        content_path = BASE_DIR / content_path
    try:
        content = content_path.read_text(encoding="utf-8")
    except OSError as error:
        raise VideoPackageError("VIDEO_CONTENT_INVALID", ["generated_content_unreadable"]) from error
    result = validate_generated_content(content)
    if not result["ok"]:
        raise VideoPackageError("VIDEO_CONTENT_INVALID", result["reasons"])
    return content


_UNIT_ALIASES = {
    "%": "%", "percent": "%", "percentage": "%",
    "x": "x", "times": "x", "fold": "x",
    "s": "seconds", "sec": "seconds", "secs": "seconds", "second": "seconds", "seconds": "seconds",
    "min": "minutes", "minute": "minutes", "minutes": "minutes",
    "h": "hours", "hour": "hours", "hours": "hours",
    "day": "days", "days": "days", "year": "years", "years": "years",
    "kb": "kb", "kilobyte": "kb", "kilobytes": "kb",
    "mb": "mb", "megabyte": "mb", "megabytes": "mb",
    "gb": "gb", "gigabyte": "gb", "gigabytes": "gb",
    "tb": "tb", "terabyte": "tb", "terabytes": "tb",
}
_UNIT_PATTERN = "|".join(re.escape(unit) for unit in sorted(_UNIT_ALIASES, key=len, reverse=True))
NUMBER_UNIT_RE = re.compile(
    rf"(?<![\w.])(-?\d[\d,]*(?:\.\d+)?)(?:\s*({_UNIT_PATTERN}))?(?![\w])",
    re.IGNORECASE,
)


def _decimal(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        return None
    try:
        result = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _canonical_unit(value):
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if cleaned in _UNIT_ALIASES:
        return _UNIT_ALIASES[cleaned]
    first = cleaned.split(maxsplit=1)[0] if cleaned else ""
    return _UNIT_ALIASES.get(first)


def _source_numbers(text):
    numbers = {}
    for match in NUMBER_UNIT_RE.finditer(text or ""):
        number = _decimal(match.group(1))
        if number is None:
            continue
        unit = _canonical_unit(match.group(2))
        numbers.setdefault(number, set()).add(unit)
    return numbers


def _number_supported(value, unit, source_numbers):
    number = _decimal(value)
    if number is None or number not in source_numbers:
        return False
    canonical = _canonical_unit(unit)
    return canonical is None or canonical in source_numbers[number]


def _valid_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _description_body(description):
    lines = description.strip().splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    while lines:
        tokens = lines[-1].strip().split()
        if not tokens or not all(HASHTAG_RE.fullmatch(token) for token in tokens):
            break
        lines.pop()
        while lines and not lines[-1].strip():
            lines.pop()
    return [line.strip() for line in lines if line.strip()]


def _validate_youtube_description(package, handle, violations):
    description = package.get("yt_description")
    if not isinstance(description, str) or not description.strip():
        violations.append("yt_description")
        return
    if len(description) > 4500:
        violations.append("yt_description_length")
    expected_credit = f"Source: {handle} on X" if handle else None
    if not expected_credit or expected_credit not in description:
        violations.append("yt_source_credit")
    tags = re.findall(r"#[A-Za-z0-9_]+", description)
    package_tags = package.get("hashtags")
    if not isinstance(package_tags, list):
        package_tags = []
    if len(tags) != (len(package_tags) + 1 if package.get("schema_version") == 2 else 5) or tags[:len(package_tags)] != package_tags or tags[-1].lower() != "#shorts":
        violations.append("yt_description_hashtags")
    if not description.rstrip().endswith("#Shorts"):
        violations.append("yt_description_shorts")
    body = _description_body(description)
    if not 2 <= len(body) <= 4:
        violations.append("yt_description_lines")
    if any(re.search(r"#[A-Za-z0-9_]+", line) for line in body):
        violations.append("yt_description_body_hashtags")


def _validate_numeric_fields(package, candidate, violations):
    source_text = _text_value(candidate, "text", "full_text") or ""
    if not source_text:
        violations.append("source_text")
    source_numbers = _source_numbers(source_text)
    stats = package.get("stats")
    if not isinstance(stats, list):
        violations.append("stats_type")
        stats = []
    if len(stats) > 3:
        violations.append("stats_count")
    for item in stats:
        if not isinstance(item, dict):
            violations.append("stats_item_type")
            continue
        if not isinstance(item.get("label"), str) or not item["label"].strip():
            violations.append("stats_label")
        value = item.get("value")
        if not _valid_number(value):
            violations.append("stats_value_type")
            continue
        for field in ("prefix", "suffix"):
            if field in item and not isinstance(item[field], str):
                violations.append("stats_unit_type")
        if "decimals" in item and (
            not isinstance(item["decimals"], int) or isinstance(item["decimals"], bool)
            or not 0 <= item["decimals"] <= 2
        ):
            violations.append("stats_decimals")
        if not _number_supported(value, item.get("suffix"), source_numbers):
            violations.append(f"unsupported_number:stats:{value}")

    comparison = package.get("comparison")
    if comparison is not None and not isinstance(comparison, dict):
        violations.append("comparison_type")
        comparison = None
    if isinstance(comparison, dict):
        if not isinstance(comparison.get("title"), str):
            violations.append("comparison_title")
        bars = comparison.get("bars")
        if not isinstance(bars, list):
            violations.append("comparison_bars")
            bars = []
        if not 2 <= len(bars) <= 4:
            violations.append("comparison_bar_count")
        for bar in bars:
            if not isinstance(bar, dict):
                violations.append("comparison_bar_type")
                continue
            if not isinstance(bar.get("label"), str) or not bar["label"].strip():
                violations.append("comparison_label")
            value = bar.get("value")
            if not _valid_number(value):
                violations.append("comparison_value_type")
                continue
            if not _number_supported(value, bar.get("display"), source_numbers):
                violations.append(f"unsupported_number:comparison:{value}")
            display = bar.get("display", "")
            if not isinstance(display, str):
                violations.append("comparison_display_type")
            else:
                for match in NUMBER_UNIT_RE.finditer(display):
                    if not _number_supported(match.group(1), match.group(2), source_numbers):
                        violations.append(f"unsupported_number:display:{match.group(1)}")
            if "highlight" in bar and not isinstance(bar["highlight"], bool):
                violations.append("comparison_highlight_type")

    if not source_numbers:
        if stats:
            violations.append("numbers_without_source")
        if comparison is not None:
            violations.append("comparison_without_source")
        if not isinstance(package.get("key_point"), str) or not package["key_point"].strip():
            violations.append("key_point_required")


from video.production_schema import validate_production_fields as _validate_production_fields


def _validate_version2_identity(pkg, candidate):
    violations = []
    if pkg.get("candidate_id") != candidate.get("candidate_id"):
        violations.append("candidate_id")
    if not isinstance(pkg.get("model"), str) or not pkg.get("model").strip():
        violations.append("model")
    if not isinstance(pkg.get("story_brief"), dict):
        violations.append("story_brief_type")
    else:
        for field in ("summary", "why_it_matters", "what_is_new", "audience_value", "editorial_angle", "factual_limitations", "video_concept"):
            if not isinstance(pkg["story_brief"].get(field), str) or not pkg["story_brief"][field].strip():
                violations.append(f"story_brief_{field}")
    if not isinstance(pkg.get("title_options"), list) or len(pkg["title_options"]) != 5:
        violations.append("title_options")
    if not isinstance(pkg.get("hook_options"), list) or len(pkg["hook_options"]) != 3:
        violations.append("hook_options")
    if pkg.get("recommended_title") not in pkg.get("title_options", []):
        violations.append("recommended_title")
    if pkg.get("recommended_hook") not in pkg.get("hook_options", []):
        violations.append("recommended_hook")
    if pkg.get("yt_title") != pkg.get("recommended_title"):
        violations.append("selected_title_mismatch")
    if pkg.get("hook") != pkg.get("recommended_hook"):
        violations.append("selected_hook_mismatch")
    if not isinstance(pkg.get("selection_reason"), str) or not pkg["selection_reason"].strip():
        violations.append("selection_reason")
    if not isinstance(pkg.get("alternative_opening_lines"), list) or len(pkg["alternative_opening_lines"]) != 2:
        violations.append("alternative_opening_lines")
    if not isinstance(pkg.get("pinned_comment"), str):
        violations.append("pinned_comment_type")
    return violations


def validate_video_package(pkg, candidate):
    """Return deterministic violations; an empty list is the only success."""
    if not isinstance(pkg, dict):
        return ["package_type"]
    if not isinstance(candidate, dict):
        return ["candidate_type"]
    violations = []
    for field in (
        "hook", "hero_prompt", "takeaway", "key_point", "broll_query",
        "outro_line", "ig_caption", "yt_title",
    ):
        if not isinstance(pkg.get(field), str) or not pkg[field].strip():
            violations.append(f"{field}_required")

    hook = pkg.get("hook")
    if isinstance(hook, str):
        words = hook.split()
        if not 3 <= len(words) <= 5:
            violations.append("hook_words")
        lowered = hook.strip().lower()
        if any(lowered.startswith(prefix) for prefix in BANNED_HOOK_STARTS):
            violations.append("hook_greeting")

    narration = pkg.get("narration")
    if not isinstance(narration, dict):
        violations.append("narration_type")
        narration = {}
    narration_words = 0
    for scene_id in SCENE_IDS:
        text = narration.get(scene_id)
        if not isinstance(text, str) or not text.strip():
            violations.append(f"narration_empty:{scene_id}")
            continue
        narration_words += len(text.split())
        if URL_RE.search(text):
            violations.append(f"narration_url:{scene_id}")
        if MENTION_RE.search(text):
            violations.append(f"narration_mention:{scene_id}")
    required_words = (75, 140) if pkg.get("schema_version") == 2 else (55, 100)
    if not required_words[0] <= narration_words <= required_words[1]:
        violations.append("narration_words")

    takeaway = pkg.get("takeaway")
    if isinstance(takeaway, str):
        if len(takeaway.split()) > 12:
            violations.append("takeaway_words")
        if not re.search(r"\*[^*\n]+\*", takeaway):
            violations.append("takeaway_highlight")
    key_point = pkg.get("key_point")
    if isinstance(key_point, str) and len(key_point.split()) > 12:
        violations.append("key_point_words")

    tags = pkg.get("hashtags")
    if not isinstance(tags, list):
        violations.append("hashtags_type")
        tags = []
    expected_hashtags = (5, 8) if pkg.get("schema_version") == 2 else (4, 4)
    if not expected_hashtags[0] <= len(tags) <= expected_hashtags[1]:
        violations.append("hashtag_count")
    if any(not isinstance(tag, str) or not HASHTAG_RE.fullmatch(tag) for tag in tags):
        violations.append("hashtag_format")
    if len({tag.lower() for tag in tags if isinstance(tag, str)}) != len(tags):
        violations.append("hashtag_duplicate")

    caption = pkg.get("ig_caption")
    if isinstance(caption, str):
        if len(caption.strip().splitlines()) > 2:
            violations.append("ig_caption_lines")
        if len(caption) >= 220:
            violations.append("ig_caption_length")
        if re.search(r"#[A-Za-z0-9_]+", caption):
            violations.append("ig_caption_hashtags")

    title = pkg.get("yt_title")
    if isinstance(title, str):
        if len(title) >= 55:
            violations.append("yt_title_length")
        if "#" in title:
            violations.append("yt_title_hashtags")

    _validate_numeric_fields(pkg, candidate, violations)
    _validate_youtube_description(pkg, _captured_handle(candidate), violations)
    if pkg.get("schema_version") == 2:
        violations.extend(_validate_version2_identity(pkg, candidate))
        violations.extend(_validate_production_fields(pkg))
    return list(dict.fromkeys(violations))


def _reject_json_constant(value):
    raise ValueError(f"non-standard JSON constant: {value}")


def _parse_package(response):
    if not isinstance(response, str):
        raise ValueError("Gemini response is not text")
    raw = response.strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\s*```$", "", raw)
    package = json.loads(raw, parse_constant=_reject_json_constant)
    if not isinstance(package, dict):
        raise ValueError("video package must be a JSON object")
    return package


def _initial_prompt(raw_tweet, source_context, six_section_content):
    return json.dumps({
        "task": "Create one video package as strict JSON following the system schema.",
        "raw_tweet": raw_tweet,
        "verified_source_context": source_context,
        "six_section_package": six_section_content,
    }, ensure_ascii=False)


def _repair_prompt(raw_tweet, source_context, six_section_content, response, violations):
    return json.dumps({
        "task": "Repair the video package and return only strict JSON.",
        "violations_to_fix": violations,
        "invalid_response": response,
        "raw_tweet": raw_tweet,
        "verified_source_context": source_context,
        "six_section_package": six_section_content,
        "rules": "Fix every listed violation without adding facts, numbers, sources, URLs, or mentions.",
    }, ensure_ascii=False)


def _with_integrity_digests(candidate):
    """Backfill missing legacy digests in memory; never alter the store."""
    normalized = dict(candidate)
    if not normalized.get("candidate_claim_sha256"):
        normalized["candidate_claim_sha256"] = candidate_store.candidate_claim_sha256(normalized)
    report = normalized.get("research_report")
    if report and not normalized.get("research_report_sha256"):
        path = Path(report)
        if not path.is_absolute():
            path = BASE_DIR / path
        normalized["research_report_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    return normalized


def _legacy_build_video_package(candidate, gemini_fn=None):
    """Generate and validate one package, with at most two repair calls."""
    six_section_content = _load_six_section_content(candidate)
    raw_tweet = candidate_to_raw_tweet(candidate)
    source_candidate = _with_integrity_digests(candidate)
    try:
        source_context = json.loads(build_context(source_candidate))
    except (OSError, TypeError, ValueError) as error:
        raise VideoPackageError("VIDEO_SOURCE_INVALID", ["source_context"]) from error
    if not PROMPT_FILE.is_file():
        raise VideoPackageError("VIDEO_PROMPT_MISSING", [str(PROMPT_FILE)])
    call_gemini = gemini_fn or ask_gemini
    prompt = _initial_prompt(raw_tweet, source_context, six_section_content)
    violations = []
    for attempt in range(MAX_REPAIRS + 1):
        response = call_gemini(
            prompt,
            max_tokens=2400,
            system_file=str(PROMPT_FILE),
            temperature=0.4,
        )
        try:
            package = _parse_package(response)
        except (TypeError, ValueError, json.JSONDecodeError):
            package = response
            violations = ["invalid_json"]
        else:
            violations = validate_video_package(package, candidate)
            if not violations:
                return package
        if attempt < MAX_REPAIRS:
            prompt = _repair_prompt(
                raw_tweet, source_context, six_section_content, response, violations,
            )
    raise VideoPackageError("VIDEO_SCRIPT_INVALID", violations)


def build_video_package(candidate, kimi_fn=None, gemini_fn=None):
    """Build staged Kimi output by default; retain the explicit legacy alias."""
    if gemini_fn is not None and kimi_fn is None:
        return _legacy_build_video_package(candidate, gemini_fn=gemini_fn)
    from video.production_adapter import build_video_package as staged_build
    return staged_build(candidate, kimi_fn=kimi_fn)
