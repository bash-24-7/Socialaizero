"""Topic-based X search collection orchestration (Parts C/D/E/F).

Replaces the untargeted home-feed sampler with a bounded, evidence-driven
workflow:

1. Process the configured topic list (screen_analyzer.CATEGORIES keys).
2. Search each topic with a primary query plus bounded alternatives,
   through the Android X app workflow (no paid APIs).
3. Explicitly select Latest and VERIFY selection from the UI hierarchy;
   never collect from an unverified tab.
4. Extract posts from the hierarchy (OCR fallback marked uncertain),
   validate them, deduplicate across screens/queries/topics/sessions,
   and rank valid candidates with an explained score.
5. Continue searching when results are poor: scroll with change
   detection, retry loading states, rotate queries, move to the next
   topic — all within a configurable budget.
6. Persist valid candidates through the existing candidate store and
   rejected/needs-review extractions separately. Never invent metadata.

The session report distinguishes "results exhausted" from "budget
reached" — it never claims the feed has no suitable posts when the
configured limit was merely hit.
"""

import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import android_control as ac
import candidate_store
import post_detector as pd
from screen_analyzer import CATEGORIES, classify_text

PROJECT = Path(__file__).parent
REJECTED_FILE = PROJECT / "output" / "trends" / "rejected_extractions.json"
STATE_FILE = PROJECT / "output" / "trends" / "collection_state.json"
HIERARCHY_ARCHIVE_DIR = PROJECT / "output" / "analysis" / "hierarchy"


def _env_int(name, default):
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _env_float(name, default):
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


# Configurable collection budget (project env-var convention).
MAX_DURATION_SECONDS = _env_int("X_MAX_DURATION_SECONDS", 180)
MAX_SCREENS_PER_QUERY = _env_int("X_MAX_SCREENS_PER_QUERY", 8)
MAX_QUERIES_PER_TOPIC = _env_int("X_MAX_QUERIES_PER_TOPIC", 3)
MAX_EXTRACTION_RETRIES = _env_int("X_MAX_EXTRACTION_RETRIES", 2)
MIN_TARGET_CANDIDATES = _env_int("X_MIN_TARGET_CANDIDATES", 3)
MAX_TOTAL_CANDIDATES = _env_int("X_MAX_TOTAL_CANDIDATES", 10)
MAX_UNCHANGED_SCREENS = _env_int("X_MAX_UNCHANGED_SCREENS", 2)
MAX_SEARCH_RETRIES = _env_int("X_MAX_SEARCH_RETRIES", 2)
# Queries stay short and relevant: cap each search to a few significant
# words instead of forwarding long topic/headline phrases to X search.
MAX_QUERY_WORDS = _env_int("X_MAX_QUERY_WORDS", 5)

# Bounded post-scroll search-chrome reverification. A scrolled X screen can
# transiently lose its query/tab evidence while the UI settles. Every retry
# must acquire a NEW hierarchy snapshot and must prove BOTH the exact query
# and a positively selected Latest; persistent absence stays fail-closed.
MAX_CHROME_RECHECK_ATTEMPTS = _env_int("X_MAX_CHROME_RECHECK_ATTEMPTS", 3)
CHROME_RECHECK_INTERVAL_SECONDS = _env_float(
    "X_CHROME_RECHECK_INTERVAL_SECONDS", 1.0
)
CHROME_RECHECK_TIMEOUT_SECONDS = _env_float(
    "X_CHROME_RECHECK_TIMEOUT_SECONDS", 5.0
)

# Bounded restoration probe for the specific post-scroll collapse where the
# search query text is absent from the accessibility tree but the results
# tab row and a positively selected Latest remain present. The probe is a
# small, controlled downward swipe in the results area (never over tabs) to
# reveal a potentially collapsed search toolbar. It is attempted only for
# the exact eligible condition, with strict action/time bounds, foreground
# verification, fresh-hierarchy capture, and full query+Latest reverification.
# The gesture itself is never proof.
MAX_CHROME_RESTORATION_ACTIONS = _env_int("X_CHROME_RESTORATION_MAX_ACTIONS", 1)
CHROME_RESTORATION_TIMEOUT_SECONDS = _env_float(
    "X_CHROME_RESTORATION_TIMEOUT_SECONDS", 10.0
)
CHROME_RESTORATION_SETTLE_SECONDS = _env_float(
    "X_CHROME_RESTORATION_SETTLE_SECONDS", 0.8
)

# Primary queries are specific enough to avoid broad noise; alternatives
# stay within the topic's meaning. Terms come from the configured
# screening vocabulary, so relevance gating matches the project's topics.
DEFAULT_TOPICS = [
    {
        "topic": "AI & Machine Learning",
        "primary_query": "OpenAI new model",
        "alternatives": ["Anthropic new model", "Google new model"],
    },
    {
        "topic": "Technology News",
        "primary_query": "semiconductor announcement",
        "alternatives": ["chip launch", "tech product announced"],
    },
    {
        "topic": "Cybersecurity",
        "primary_query": "security vulnerability disclosed",
        "alternatives": ["data breach confirmed", "security patch released"],
    },
    {
        "topic": "Software Engineering",
        "primary_query": "open source project released",
        "alternatives": ["developer tools release", "software update released"],
    },
    {
        "topic": "Consumer Technology",
        "primary_query": "smartphone launch announced",
        "alternatives": ["laptop released", "wearable announced"],
    },
    {
        "topic": "Science & Discoveries",
        "primary_query": "research breakthrough published",
        "alternatives": ["peer reviewed study", "space mission launched"],
    },
    {
        "topic": "World News",
        "primary_query": "government policy announced",
        "alternatives": ["central bank announced", "ceasefire agreement"],
    },
]

_SENSATIONAL_PATTERNS = [
    r"\bworthless\b", r"\balready dead\b", r"\bshocking\b",
    r"\byou won'?t believe\b", r"\bdestroy(?:ed|s)?\b",
    r"\bgame[- ]?changer\b", r"\bbreaking\b", r"\bexposed\b",
    r"\bgoes viral\b", r"\bmind[- ]?blowing\b",
]
_ENGAGEMENT_BAIT = [
    "comment yes", "comment below", "like and share", "retweet to win",
    "follow to win", "follow me to win", "check your dms", "dm me",
]


_TOPIC_STOPWORDS = {
    "the", "a", "an", "and", "or", "for", "to", "of", "in", "on", "with",
    "by", "new", "from", "via", "is", "are", "be", "this", "that",
}


def topic_terms(topic_name, extra_terms=None):
    """Significant screening vocabulary for a configured or dynamic topic.

    ``extra_terms`` lets runner-discovered topics participate in validation
    without silently mutating the established CATEGORIES vocabulary.
    """
    terms = set()
    phrases = list(CATEGORIES.get(topic_name, []))
    if extra_terms:
        phrases.extend(
            phrase for phrase in extra_terms if isinstance(phrase, str)
        )
    for phrase in phrases:
        for word in re.findall(r"[a-z0-9][a-z0-9'-]*", phrase.lower()):
            if word not in _TOPIC_STOPWORDS and len(word) >= 2:
                terms.add(word)
    return sorted(terms)


# Specific AI model names map to their provider: searches target the
# provider's recent launches ("OpenAI new model"), never a named model
# ("GPT-5 released" / "Gemini 2.5 Pro released" in stored/discovered
# queries). Generic wording ("AI model benchmark") is not a model name
# and passes through unchanged.
_MODEL_PROVIDER_PATTERNS = (
    (re.compile(r"\bgemini\b|\bgemma\b", re.IGNORECASE), "Google"),
    (re.compile(r"\bgpt\b|\bchatgpt\b", re.IGNORECASE), "OpenAI"),
    (re.compile(r"\bclaude\b", re.IGNORECASE), "Anthropic"),
    (re.compile(r"\bllama\b", re.IGNORECASE), "Meta"),
    (re.compile(r"\bqwen\b", re.IGNORECASE), "Alibaba"),
    (re.compile(r"\bgrok\b", re.IGNORECASE), "xAI"),
    (re.compile(r"\bdeepseek\b", re.IGNORECASE), "DeepSeek"),
    (re.compile(r"\bmistral\b|\bmixtral\b", re.IGNORECASE), "Mistral"),
    (re.compile(r"\bphi\s*\d|\bcopilot\b", re.IGNORECASE), "Microsoft"),
)


def provider_query_for_model(query):
    """Map a model-named query to ``"<Provider> new model"`` or None."""
    for pattern, provider in _MODEL_PROVIDER_PATTERNS:
        if pattern.search(query or ""):
            return f"{provider} new model"
    return None


def build_queries(topic_config, max_queries=None):
    """Primary query first, then bounded meaning-preserving alternatives.

    Queries are capped to ``MAX_QUERY_WORDS`` significant words so each
    X search stays short and relevant instead of forwarding long topic
    or headline phrases. Model-named queries (from stored/discovered
    topics) are rewritten to short provider launch queries.
    """
    if max_queries is None:
        max_queries = MAX_QUERIES_PER_TOPIC
    queries = []
    for query in [topic_config.get("primary_query")] + list(
        topic_config.get("alternatives", [])
    ):
        if not isinstance(query, str):
            continue
        cleaned = " ".join(query.split())
        mapped = provider_query_for_model(cleaned)
        if mapped:
            cleaned = mapped
        else:
            words = cleaned.split()
            if len(words) > MAX_QUERY_WORDS:
                cleaned = " ".join(words[:MAX_QUERY_WORDS]).strip(" ,")
        if cleaned and cleaned.lower() not in {q.lower() for q in queries}:
            queries.append(cleaned)
        if len(queries) >= max_queries:
            break
    return queries


_NO_RESULTS_PHRASES = (
    "no results found",
    "no results for",
    "try a different search",
    "try searching for something else",
    "try different keywords",
    "nothing found",
)


def _search_shows_no_results(xml):
    """True when a verified search screen explicitly shows no results.

    A no-results screen must skip straight to the next query: retrying
    navigation or tapping Latest on an empty result set only burns the
    collection budget. An absent/empty hierarchy is NOT evidence of a
    no-results screen (loading races stay on the normal bounded path).
    """
    if not isinstance(xml, str) or not xml.strip():
        return False
    texts = " ".join(
        re.findall(r'(?:text|content-desc)="([^"]*)"', xml)
    ).lower()
    return any(phrase in texts for phrase in _NO_RESULTS_PHRASES)


def parse_display_age_seconds(timestamp_display):
    """Parse X's displayed relative age; None when unavailable/unparseable.

    Never invents a timestamp: absolute dates without a year are not
    converted to epoch values.
    """
    if not isinstance(timestamp_display, str):
        return None
    text = timestamp_display.strip().lstrip("·").strip().lower()
    match = re.fullmatch(r"(\d+)\s*([smhdw])", text)
    if match:
        value, unit = int(match.group(1)), match.group(2)
        return value * {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
    if text in ("now", "just now"):
        return 0
    if text == "yesterday":
        return 86400
    return None


def rank_candidate(record, screening=None):
    """Explainable ranking (Part E). Engagement is a small optional signal.

    Returns {"rank_score", "breakdown", "explanation"}. A high like count
    can never outweigh relevance, completeness, and information value;
    sensational/engagement-bait content is penalized.
    """
    if screening is None:
        screening = classify_text(record.get("text") or "")
    breakdown = {}
    explanation = []

    relevance = min(screening.get("relevance_score", 0), 100) * 0.45
    breakdown["topic_relevance"] = round(relevance, 2)
    explanation.append(
        f"Topic relevance {screening.get('relevance_score', 0)}/100 "
        f"(weight 45%) -> {relevance:.1f}"
    )

    age = parse_display_age_seconds(record.get("timestamp_display"))
    if age is None:
        recency_raw, recency_note = 3, "timestamp unavailable (neutral)"
    elif age <= 600:
        recency_raw, recency_note = 10, "within 10 minutes"
    elif age <= 3600:
        recency_raw, recency_note = 9, "within 1 hour"
    elif age <= 86400:
        recency_raw, recency_note = 7, "within 24 hours"
    elif age <= 3 * 86400:
        recency_raw, recency_note = 4, "within 3 days"
    else:
        recency_raw, recency_note = 2, "older than 3 days"
    breakdown["recency"] = round(recency_raw * 1.5, 2)
    explanation.append(f"Recency: {recency_note} -> {recency_raw * 1.5:.1f}")

    completeness = record.get("completeness")
    completeness_raw = {"COMPLETE": 10, "TRUNCATED": 4}.get(completeness, 0)
    breakdown["completeness"] = completeness_raw
    explanation.append(f"Completeness {completeness} -> {completeness_raw}")

    text = record.get("text") or ""
    words = re.findall(r"\b[\w'-]+\b", text)
    info_raw = 0
    if len(words) >= 12:
        info_raw += 5
    if re.search(r"\d", text):
        info_raw += 3
    if re.search(r"https?://|t\.co/", text):
        info_raw += 2
    info_raw = min(info_raw, 10)
    breakdown["information_value"] = info_raw
    explanation.append(
        f"Information value ({len(words)} words, numbers/links) -> {info_raw}"
    )

    evidence_raw = 0
    if re.search(r"https?://|t\.co/", text):
        evidence_raw += 4
    if re.search(r"\b(?:study|report|benchmark|data|according to|published)\b",
                 text.lower()):
        evidence_raw += 3
    if record.get("quoted_post"):
        evidence_raw += 2
    if record.get("media_type"):
        evidence_raw += 1
    evidence_raw = min(evidence_raw, 10)
    breakdown["evidence_potential"] = evidence_raw
    explanation.append(f"Evidence potential -> {evidence_raw}")

    credibility_raw = 3 if record.get("author_verified") else 0
    breakdown["source_credibility"] = credibility_raw
    explanation.append(
        "Source credibility: verified badge" if credibility_raw
        else "Source credibility: not assessable from evidence"
    )

    engagement_raw = 0
    engagement = record.get("engagement") or {}
    likes = (engagement.get("likes") or {}).get("value")
    views = (engagement.get("views") or {}).get("value")
    for value in (likes, views):
        if isinstance(value, str):
            match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([KMB]?)", value.strip())
            if match:
                number = float(match.group(1)) * {
                    "": 1, "K": 1e3, "M": 1e6, "B": 1e9
                }[match.group(2)]
                engagement_raw = max(
                    engagement_raw, min(5, len(str(int(number))) - 1)
                )
    breakdown["engagement_optional"] = engagement_raw
    explanation.append(
        f"Engagement (optional signal, capped) -> {engagement_raw}"
    )

    penalty = 0
    lowered = text.lower()
    for pattern in _SENSATIONAL_PATTERNS:
        if re.search(pattern, lowered):
            penalty -= 8
    uppercase = sum(1 for char in text if char.isupper())
    if len(text) > 20 and uppercase / max(1, len(text)) > 0.3:
        penalty -= 6
    if any(phrase in lowered for phrase in _ENGAGEMENT_BAIT):
        penalty -= 20
    if screening.get("is_likely_ad") or record.get("is_ad"):
        penalty -= 30
    if screening.get("is_likely_spam"):
        penalty -= 30
    breakdown["quality_penalty"] = penalty
    if penalty:
        explanation.append(f"Quality penalty (sensational/bait/ad) -> {penalty}")

    total = (
        relevance + recency_raw * 1.5 + completeness_raw + info_raw
        + evidence_raw + credibility_raw + engagement_raw + penalty
    )
    total = max(0, min(100, total))
    return {
        "rank_score": round(total, 2),
        "breakdown": breakdown,
        "explanation": explanation,
    }


def _atomic_json_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    try:
        temporary.write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _load_json_list(path, errors=None):
    path = Path(path)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        message = (
            f"corrupt JSON state preserved: {path.name}: "
            f"{type(error).__name__}: {str(error)[:200]}"
        )
        if errors is not None:
            errors.append(message)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        backup = path.with_name(f"{path.name}.corrupt-{stamp}")
        try:
            path.replace(backup)
        except OSError as backup_error:
            if errors is not None:
                errors.append(
                    f"corrupt state backup failed: {path.name}: "
                    f"{str(backup_error)[:200]}"
                )
        return []
    return data if isinstance(data, list) else []


def historical_fingerprints(save_file=None, errors=None):
    """Fingerprints of already-saved candidates (cross-session dedup).

    Candidate-store corruption is fail-closed.  Unlike auxiliary collection
    state, the candidate store is never quarantined or replaced as a side
    effect of reading it.
    """
    save_file = Path(save_file) if save_file else pd.SAVE_FILE
    try:
        records = candidate_store.load_candidates(save_file)
    except candidate_store.CandidateStoreError as error:
        if errors is not None:
            errors.append(
                "candidate store unreadable; original preserved: "
                f"{type(error).__name__}"
            )
        raise
    fingerprints = set()
    for record in records:
        if isinstance(record, dict):
            fingerprints.add(pd.post_fingerprint(record))
            candidate_id = record.get("candidate_id")
            if isinstance(candidate_id, str) and candidate_id:
                fingerprints.add("cand:" + candidate_id)
    return fingerprints


def _archive_hierarchy(xml, label):
    HIERARCHY_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", str(label))[:60]
    path = HIERARCHY_ARCHIVE_DIR / f"{stamp}_{safe}.xml"
    path.write_text(xml or "", encoding="utf-8")
    return path


def _ocr_fallback_records(screenshot):
    """LEGACY:Conservative OCR fallback — disabled in the X pipeline.

    .. deprecated:: XML-first milestone
        The X pipeline now uses hierarchy extraction exclusively
        (``pd.extract_posts_from_hierarchy``) and never calls this
        function. Kept for legacy tests; no X production call sites.
    """
    try:
        analysis = pd.analyze(screenshot, dry_run=True, return_details=True)
    except Exception:
        return []
    records = []
    for post in analysis.get("posts", []):
        region = post.get("screen_region") or {}
        top, bottom = region.get("top"), region.get("bottom")
        cropped = (
            not isinstance(top, (int, float))
            or not isinstance(bottom, (int, float))
            or top <= pd.TOP_LIMIT + 10
            or bottom >= pd.BOTTOM_LIMIT - 10
        )
        records.append({
            "author_name": None,
            "author_handle": None,
            "author": post.get("author"),
            "timestamp_display": None,
            "text": post.get("text") or "",
            "engagement": pd._engagement_unavailable(),
            "media_type": None,
            "is_ad": bool(post.get("is_likely_ad")),
            "is_likely_spam": bool(post.get("is_likely_spam")),
            "quoted_post": None,
            "show_more": post.get("show_more"),
            "completeness": (
                "TRUNCATED" if post.get("show_more")
                else "INCOMPLETE" if cropped else "UNKNOWN"
            ),
            "author_association": "uncertain",
            "extraction_source": "ocr_fallback",
            "status_id": None,
            "post_url": None,
            "screen_region": region or None,
        })
    return records


def _verified_search_screen(xml, query):
    """True only when this exact screen proves the submitted search."""
    if not isinstance(xml, str) or not xml.strip():
        return False
    return (ac._search_results_present(xml)
            and ac.search_query_visible(xml, query))


def _latest_selected(xml):
    """True only when the real Latest tab is positively selected."""
    return any(
        tab["name"] == "latest" and tab["selected"]
        for tab in ac.find_search_tabs(xml)
    )


def _chrome_snapshot_state(xml, query):
    """Return precise search-chrome evidence for one hierarchy snapshot.

    The first element is ``None`` only when the real results tab row, the
    exact submitted query, and a positively selected Latest are all proven
    on this snapshot. Otherwise it is a stable failure reason.
    """
    if not isinstance(xml, str) or not xml.strip():
        return "hierarchy_unavailable", False, False, False
    results_present = ac._search_results_present(xml)
    if not results_present:
        return "search_results_not_present", False, False, False
    query_visible = ac.search_query_visible(xml, query)
    latest_selected = _latest_selected(xml)
    if not query_visible:
        return "query_not_visible", True, False, latest_selected
    if not latest_selected:
        return "latest_not_selected", True, True, False
    return None, True, True, True


def _hierarchy_package(xml):
    """Best-effort package name from a hierarchy, for diagnostics only."""
    if not isinstance(xml, str):
        return None
    match = re.search(r'package="([^"]+)"', xml)
    return match.group(1) if match else None


def _reverify_search_screen(
    query,
    initial_hierarchy=None,
    *,
    capture_fn=None,
    sleep_fn=None,
    clock_fn=None,
    max_attempts=None,
    interval_seconds=None,
    timeout_seconds=None,
):
    """Prove the exact query and Latest on fresh post-scroll snapshots.

    ``initial_hierarchy`` is the snapshot produced by the scroll/recovery
    action that triggered the recheck. It is used only for the first
    attempt; every retry calls ``capture_fn`` for a new snapshot, so a
    stale or previously verified tree can never satisfy a later attempt.

    Both the exact query and a positively selected Latest are required on
    the SAME snapshot. Failure is bounded by attempt count and elapsed
    time and is returned to the caller as fail-closed evidence.
    """
    capture_fn = capture_fn or ac.capture_ui_hierarchy
    sleep_fn = sleep_fn or time.sleep
    clock_fn = clock_fn or time.monotonic
    attempts_limit = max(1, int(
        MAX_CHROME_RECHECK_ATTEMPTS
        if max_attempts is None else max_attempts
    ))
    interval = max(0.0, float(
        CHROME_RECHECK_INTERVAL_SECONDS
        if interval_seconds is None else interval_seconds
    ))
    timeout = max(0.0, float(
        CHROME_RECHECK_TIMEOUT_SECONDS
        if timeout_seconds is None else timeout_seconds
    ))

    started = clock_fn()
    deadline = started + timeout
    attempts = 0
    last_xml = None
    last_reason = "hierarchy_unavailable"
    last_flags = (False, False, False)
    attempt_details = []
    timed_out = False

    for attempt in range(attempts_limit):
        attempts = attempt + 1
        if attempt == 0 and initial_hierarchy is not None:
            xml = initial_hierarchy
        else:
            try:
                xml = capture_fn()
            except Exception as error:
                xml = None
                last_reason = "hierarchy_capture_failed"
                last_flags = (False, False, False)
                attempt_details.append({
                    "attempt": attempts,
                    "reason": last_reason,
                    "error_type": type(error).__name__,
                    "search_results_present": False,
                    "query_visible": False,
                    "latest_selected": False,
                    "hierarchy_length": 0,
                })

        if xml is not None:
            last_xml = xml
            reason, results_present, query_visible, latest_selected = (
                _chrome_snapshot_state(xml, query)
            )
            last_flags = (results_present, query_visible, latest_selected)
            attempt_details.append({
                "attempt": attempts,
                "reason": reason or "verified",
                "search_results_present": results_present,
                "query_visible": query_visible,
                "latest_selected": latest_selected,
                "hierarchy_length": len(xml) if isinstance(xml, str) else 0,
            })
            if reason is None:
                return {
                    "verified": True,
                    "hierarchy": xml,
                    "attempts": attempts,
                    "reason": None,
                    "elapsed_seconds": round(clock_fn() - started, 3),
                    "attempt_details": attempt_details,
                    "search_results_present": results_present,
                    "query_visible": query_visible,
                    "latest_selected": latest_selected,
                }
            last_reason = reason

        now = clock_fn()
        if now >= deadline:
            timed_out = True
            if not attempt_details:
                last_reason = "timeout"
            break
        if attempt + 1 >= attempts_limit:
            break
        delay = min(interval, max(0.0, deadline - now))
        if delay > 0:
            sleep_fn(delay)
        if clock_fn() >= deadline:
            timed_out = True
            if not attempt_details:
                last_reason = "timeout"
            break

    return {
        "verified": False,
        "hierarchy": last_xml,
        "attempts": attempts,
        "reason": last_reason,
        "timed_out": timed_out,
        "elapsed_seconds": round(clock_fn() - started, 3),
        "attempt_details": attempt_details,
        "search_results_present": last_flags[0],
        "query_visible": last_flags[1],
        "latest_selected": last_flags[2],
    }


def _current_foreground_package():
    """Best-effort foreground state for restoration preconditions."""
    try:
        import foreground_guard as fg
        state = fg.current_foreground()
    except Exception as error:
        return {
            "ok": False,
            "package": None,
            "reason": f"foreground_check_failed:{type(error).__name__}",
        }
    if isinstance(state, dict):
        return state
    return {"ok": False, "package": None, "reason": "foreground_unknown"}


def _search_chrome_restoration_eligible(
    *,
    failure_reason,
    search_results_present,
    query_visible,
    latest_selected,
    foreground,
):
    """True only for the narrow, evidence-gated restoration condition.

    Eligible only when the exact query is missing while the real search
    results tab row and a positively selected Latest remain present on the
    same fresh snapshot, and X is foreground. Any other condition is not a
    safe restoration target.
    """
    if not isinstance(foreground, dict):
        return False, "foreground_unknown"
    pkg = foreground.get("package")
    if not foreground.get("ok") or pkg != ac.X_PACKAGE:
        return False, "foreground_not_verified"
    if failure_reason != "query_not_visible":
        return False, "ineligible_failure_reason"
    if not search_results_present:
        return False, "search_results_not_present"
    if query_visible:
        return False, "query_visible"
    if not latest_selected:
        return False, "latest_not_selected"
    return True, None


def _default_restoration_gesture():
    """Small downward swipe below tab row to reveal collapsed search chrome.

    The gesture is bounded and never targets the tab row (top ~100-223 on
    Redmi Note 9S). It is not proof of restoration; callers must capture a
    fresh hierarchy and reverify query + Latest.
    """
    ac._guarded_input("input swipe 540 560 540 980 350")


def _attempt_search_chrome_restoration(
    query,
    initial_hierarchy=None,
    *,
    capture_fn=None,
    sleep_fn=None,
    clock_fn=None,
    gesture_fn=None,
    foreground_fn=None,
    max_actions=None,
    timeout_seconds=None,
    settle_seconds=None,
):
    """Attempt one bounded restoration probe for collapsed search chrome.

    Only the exact eligible condition may be probed. The action is never
    proof: after the gesture, a fresh hierarchy is captured and the exact
    query and positively selected Latest must be verified on that fresh
    snapshot. Any ambiguity or state change fails closed.
    """
    capture_fn = capture_fn or ac.capture_ui_hierarchy
    sleep_fn = sleep_fn or time.sleep
    clock_fn = clock_fn or time.monotonic
    gesture_fn = gesture_fn or _default_restoration_gesture
    foreground_fn = foreground_fn or _current_foreground_package
    max_actions = max(0, int(
        MAX_CHROME_RESTORATION_ACTIONS if max_actions is None else max_actions
    ))
    timeout = max(0.0, float(
        CHROME_RESTORATION_TIMEOUT_SECONDS
        if timeout_seconds is None else timeout_seconds
    ))
    settle = max(0.0, float(
        CHROME_RESTORATION_SETTLE_SECONDS
        if settle_seconds is None else settle_seconds
    ))

    started = clock_fn()
    deadline = started + timeout
    actions = 0
    details = []
    last_xml = initial_hierarchy
    last_reason = "not_attempted"
    last_flags = (False, False, False)

    # Evaluate the initial state.
    if isinstance(initial_hierarchy, str):
        reason, srp, qv, ls = _chrome_snapshot_state(initial_hierarchy, query)
        last_flags = (srp, qv, ls)
        last_reason = reason or "verified"
    else:
        reason, srp, qv, ls = ("hierarchy_unavailable", False, False, False)
        last_flags = (srp, qv, ls)
        last_reason = reason

    fg_state = foreground_fn()
    eligible, ineligible_reason = _search_chrome_restoration_eligible(
        failure_reason=reason if reason is not None else "verified",
        search_results_present=srp,
        query_visible=qv,
        latest_selected=ls,
        foreground=fg_state,
    )
    if not eligible:
        return {
            "restored": False,
            "verified": reason is None,
            "hierarchy": last_xml,
            "actions": 0,
            "reason": ineligible_reason or last_reason,
            "elapsed_seconds": round(clock_fn() - started, 3),
            "attempt_details": details,
            "foreground": fg_state,
            "search_results_present": srp,
            "query_visible": qv,
            "latest_selected": ls,
        }

    for _ in range(max_actions):
        if clock_fn() >= deadline:
            last_reason = "timeout"
            break
        fg_state = foreground_fn()
        eligible, ineligible_reason = _search_chrome_restoration_eligible(
            failure_reason=last_reason,
            search_results_present=last_flags[0],
            query_visible=last_flags[1],
            latest_selected=last_flags[2],
            foreground=fg_state,
        )
        if not eligible:
            last_reason = ineligible_reason or last_reason
            break

        try:
            gesture_fn()
            actions += 1
            gesture_error = None
        except Exception as error:
            actions += 1
            gesture_error = f"{type(error).__name__}: {str(error)[:150]}"
            details.append({
                "action": actions,
                "gesture_error": gesture_error,
                "reason": "gesture_failed",
            })
            last_reason = "gesture_failed"
            break

        if settle > 0:
            sleep_fn(min(settle, max(0.0, deadline - clock_fn())))

        timed_out_before_capture = clock_fn() >= deadline
        try:
            fresh = capture_fn()
        except Exception as error:
            details.append({
                "action": actions,
                "reason": "hierarchy_capture_failed",
                "error_type": type(error).__name__,
            })
            last_reason = "hierarchy_capture_failed"
            last_xml = None
            last_flags = (False, False, False)
            if timed_out_before_capture:
                last_reason = "timeout"
                break
            continue

        last_xml = fresh
        reason, srp, qv, ls = _chrome_snapshot_state(fresh, query)
        last_flags = (srp, qv, ls)
        fg_state = foreground_fn()
        details.append({
            "action": actions,
            "reason": reason or "verified",
            "search_results_present": srp,
            "query_visible": qv,
            "latest_selected": ls,
            "foreground_package": fg_state.get("package") if isinstance(fg_state, dict) else None,
            "hierarchy_length": len(fresh) if isinstance(fresh, str) else 0,
        })
        if fg_state.get("package") != ac.X_PACKAGE or not fg_state.get("ok"):
            last_reason = "foreground_not_verified"
            return {
                "restored": False,
                "verified": False,
                "hierarchy": fresh,
                "actions": actions,
                "reason": last_reason,
                "elapsed_seconds": round(clock_fn() - started, 3),
                "attempt_details": details,
                "foreground": fg_state,
                "search_results_present": srp,
                "query_visible": qv,
                "latest_selected": ls,
            }
        if reason is None:
            return {
                "restored": True,
                "verified": True,
                "hierarchy": fresh,
                "actions": actions,
                "reason": "restored",
                "elapsed_seconds": round(clock_fn() - started, 3),
                "attempt_details": details,
                "foreground": fg_state,
                "search_results_present": srp,
                "query_visible": qv,
                "latest_selected": ls,
            }
        last_reason = reason
        if timed_out_before_capture:
            if last_reason != "foreground_not_verified":
                last_reason = "timeout"
            break
        if not (reason == "query_not_visible" and srp and ls and not qv):
            break

    return {
        "restored": False,
        "verified": False,
        "hierarchy": last_xml,
        "actions": actions,
        "reason": last_reason,
        "elapsed_seconds": round(clock_fn() - started, 3),
        "attempt_details": details,
        "foreground": fg_state if isinstance(fg_state, dict) else None,
        "search_results_present": last_flags[0],
        "query_visible": last_flags[1],
        "latest_selected": last_flags[2],
    }


def _search_state_verified(opened, query):
    """True only when the navigation result proves this exact query.

    A result that explicitly reports an unverified screen, or whose
    verified query differs from the query being collected, can never be
    treated as a search results screen (Home feed contamination).
    """
    if not isinstance(opened, dict):
        return False
    if opened.get("search_verified") is not True:
        return False
    verified_query = opened.get("verified_query")
    if verified_query is not None and verified_query != query:
        return False
    return True


def _collect_post_image_evidence(
    post, hierarchy, screenshot, label, *, hierarchy_path=None,
    hierarchy_sha256=None, screenshot_path=None, screenshot_sha256=None,
    viewport=None, errors=None,
):
    """Attach only post-scoped, provenance-complete image evidence.

    Attachment nodes are accepted only when the target post's verified XML
    container/region proves ownership. Every crop is bound to the hierarchy
    and screenshot captured in this same collection step. Failures are
    reported through ``errors``; they are never silently treated as success.
    """
    diagnostics = errors if isinstance(errors, list) else []
    if not hierarchy or not screenshot:
        return []
    shot_path = Path(screenshot_path or screenshot)
    try:
        from image_evidence import (
            build_image_evidence_record, crop_to_bounds, find_attachment_nodes,
            image_dimensions,
        )
    except Exception as error:
        diagnostics.append(
            f"IMAGE_EVIDENCE_UNAVAILABLE: {type(error).__name__}: {str(error)[:200]}"
        )
        return []
    if viewport is None:
        try:
            viewport = image_dimensions(shot_path)
        except Exception as error:
            diagnostics.append(
                f"IMAGE_EVIDENCE_VIEWPORT_FAILED: "
                f"{type(error).__name__}: {str(error)[:200]}"
            )
            return []
    try:
        nodes = find_attachment_nodes(hierarchy, post, viewport=viewport)
    except Exception as error:
        diagnostics.append(
            f"IMAGE_EVIDENCE_ASSOCIATION_FAILED: "
            f"{type(error).__name__}: {str(error)[:200]}"
        )
        return []
    if not nodes:
        return []
    hierarchy_digest = hierarchy_sha256 or hashlib.sha256(
        hierarchy.encode("utf-8")
    ).hexdigest()
    shot_digest = screenshot_sha256 or hashlib.sha256(
        shot_path.read_bytes()
    ).hexdigest()
    stamp = time.strftime("%Y%m%dT%H%M%S")
    session_id = f"{stamp}_{label.replace(' ', '_')[:40]}_{os.getpid()}"
    session = {
        "id": session_id,
        "capture_session_id": session_id,
        "capture_label": label,
        "started_at": stamp,
        "hierarchy_path": str(hierarchy_path) if hierarchy_path else None,
        "hierarchy_sha256": hierarchy_digest,
        "screenshot_path": str(shot_path),
        "screenshot_sha256": shot_digest,
        "viewport": list(viewport) if viewport else None,
    }
    out_dir = Path(__file__).parent / "output" / "x_image_evidence"
    records = []
    for node, decision in nodes[:5]:  # bounded: at most 5 per post
        try:
            crop_path, meta = crop_to_bounds(
                shot_path, node.bounds, out_dir,
                f"{session['id']}_img{len(records)}",
            )
        except Exception as error:
            diagnostics.append(
                f"IMAGE_EVIDENCE_CROP_FAILED: {node.bounds}: "
                f"{type(error).__name__}: {str(error)[:200]}"
            )
            continue  # unreadable attachment: record nothing
        records.append(build_image_evidence_record(
            post, node, crop_path, meta, session, decision=decision,
        ))
    return records


def run_collection_session(
    topics=None,
    max_duration_seconds=None,
    max_screens_per_query=None,
    max_queries_per_topic=None,
    max_extraction_retries=None,
    min_target_candidates=None,
    max_total_candidates=None,
    save=True,
    resume=False,
    expand_posts=False,
    complete_fn=None,
):
    """Run the bounded topic search collection workflow.

    Returns (candidates, report). Android boundaries are the real
    android_control functions; tests mock them. No publishing occurs.
    """
    if topics is None:
        topics = DEFAULT_TOPICS
    if max_duration_seconds is None:
        max_duration_seconds = MAX_DURATION_SECONDS
    if max_screens_per_query is None:
        max_screens_per_query = MAX_SCREENS_PER_QUERY
    if max_queries_per_topic is None:
        max_queries_per_topic = MAX_QUERIES_PER_TOPIC
    if max_extraction_retries is None:
        max_extraction_retries = MAX_EXTRACTION_RETRIES
    if min_target_candidates is None:
        min_target_candidates = MIN_TARGET_CANDIDATES
    if max_total_candidates is None:
        max_total_candidates = MAX_TOTAL_CANDIDATES

    started = time.monotonic()
    report = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "topics_attempted": [],
        "queries_attempted": [],
        "screens_inspected": 0,
        "posts_detected": 0,
        "screens_without_posts": 0,
        "posts_rejected": {},
        "rejection_details": [],
        "extraction_failures": 0,
        "search_retries": 0,
        "duplicates_skipped": 0,
        "repeated_screens_skipped": 0,
        "latest_verified_queries": 0,
        "latest_verification_failures": 0,
        "chrome_reverification_attempts": 0,
        "chrome_reverification_failures": 0,
        "chrome_reverification_recoveries": 0,
        "chrome_reverification_events": [],
        "chrome_restoration_attempts": 0,
        "chrome_restoration_failures": 0,
        "chrome_restoration_successes": 0,
        "chrome_restoration_events": [],
        "results_exhausted_queries": [],
        "budget_reached": False,
        "target_met": False,
        "candidates_collected": 0,
        "errors": [],
    }

    seen = historical_fingerprints(errors=report["errors"])
    state = {}
    if resume and STATE_FILE.is_file():
        try:
            state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            seen.update(state.get("seen_fingerprints", []))
        except (OSError, ValueError):
            state = {}
    completed_queries = set(state.get("completed_queries", []))

    candidates = []
    rejected_records = []

    def _reject(record, reasons, topic, query):
        for reason in reasons:
            report["posts_rejected"][reason] = (
                report["posts_rejected"].get(reason, 0) + 1
            )
        rejected_records.append({
            **record,
            "search_topic": topic,
            "search_query": query,
            "rejection_reasons": reasons,
            "rejected_at": datetime.now(timezone.utc).isoformat(),
        })
        report["rejection_details"].append({
            "author": record.get("author"),
            "text_preview": (record.get("text") or "")[:120],
            "reasons": reasons,
        })

    def _budget_left():
        return time.monotonic() - started < max_duration_seconds

    stop = False
    for topic_config in topics:
        if stop or not _budget_left():
            report["budget_reached"] = report["budget_reached"] or not _budget_left()
            break
        topic = topic_config["topic"]
        report["topics_attempted"].append(topic)
        terms = topic_terms(topic, topic_config.get("terms"))
        queries = build_queries(topic_config, max_queries_per_topic)

        for query in queries:
            if stop or not _budget_left():
                report["budget_reached"] = report["budget_reached"] or not _budget_left()
                stop = True
                break
            if resume and query in completed_queries:
                continue
            # X rejects queries longer than 100 characters. Validate at the
            # last safe point before any device interaction; a rejected query
            # is recorded and skipped, never silently truncated here.
            if not isinstance(query, str) or not query.strip():
                report["errors"].append("empty search query; skipped")
                continue
            if len(query) > 100:
                report["errors"].append(
                    f"search query too long ({len(query)} chars); skipped: "
                    f"{query[:80]}"
                )
                continue
            report["queries_attempted"].append({"topic": topic, "query": query})

            # Navigate with bounded retries; a failed query never
            # corrupts the session. A navigation timeout (no verified
            # results screen appeared) skips straight to the next query
            # instead of burning the remaining retries on a dead search.
            opened = None
            for attempt in range(MAX_SEARCH_RETRIES + 1):
                try:
                    opened = ac.open_x_search(query)
                    break
                except Exception as error:
                    report["search_retries"] += 1
                    report["errors"].append(
                        f"search navigation failed ({query}): "
                        f"{type(error).__name__}: {str(error)[:200]}"
                    )
                    if "SEARCH_NAVIGATION_FAILED" in str(error):
                        break
                    time.sleep(1)
            if opened is None:
                continue
            if not _search_state_verified(opened, query):
                report["errors"].append(
                    "SEARCH_NAVIGATION_FAILED: unverified search screen "
                    f"for query {query!r}; no posts collected."
                )
                continue
            if _search_shows_no_results(opened.get("hierarchy")):
                # Explicit no-results screen: skip this search now and
                # move straight to the next query - no Latest tap, no
                # retries, no collection from an empty result set.
                report["search_skipped_no_results"] = (
                    report.get("search_skipped_no_results", 0) + 1
                )
                report["errors"].append(
                    f"search skipped (no results) for query {query!r}; "
                    "moving to next search."
                )
                continue

            latest = ac.select_latest_tab()
            if not latest.get("verified"):
                report["latest_verification_failures"] += 1
                report["errors"].append(
                    f"Latest not verified for {query!r}: "
                    f"{latest.get('reason')}; no posts collected."
                )
                # One safe navigation retry before giving up the query.
                try:
                    opened = ac.open_x_search(query)
                    if not _search_state_verified(opened, query):
                        opened = None
                        latest = {"verified": False}
                    else:
                        latest = ac.select_latest_tab()
                except Exception as error:
                    report["errors"].append(
                        f"latest retry failed: {type(error).__name__}: "
                        f"{str(error)[:150]}"
                    )
                    opened = None
                    latest = {"verified": False}
                if opened is None or not latest.get("verified"):
                    continue
            report["latest_verified_queries"] += 1

            # open_x_search captured its screen BEFORE the Latest tap. When
            # the navigation result carries a positively verified query,
            # never collect from that pre-Latest (typically Top) hierarchy:
            # require a fresh screen proving the query and a selected Latest.
            screen_query = (
                opened.get("verified_query") or opened.get("query") or query
            )
            if opened.get("verified_query") is None:
                # Legacy/scripted navigation boundary without provenance:
                # still require a positively verified search + Latest screen.
                hierarchy = opened.get("hierarchy")
                screenshot = opened.get("screenshot")
                current_xml = hierarchy
                if not (_verified_search_screen(current_xml, screen_query)
                        and _latest_selected(current_xml)):
                    report["errors"].append(
                        "SEARCH_NAVIGATION_FAILED: legacy navigation result "
                        f"did not prove the verified Latest screen for "
                        f"{query!r}; no posts collected."
                    )
                    continue
            else:
                try:
                    current_xml = ac.capture_ui_hierarchy()
                except Exception as error:
                    report["errors"].append(
                        "post-Latest screen capture failed: "
                        f"{type(error).__name__}: {str(error)[:150]}"
                    )
                    current_xml = None
                if not _verified_search_screen(current_xml, screen_query):
                    report["errors"].append(
                        "SEARCH_NAVIGATION_FAILED: search screen not "
                        f"verified after Latest selection for {query!r}; "
                        "no posts collected."
                    )
                    continue
                if not _latest_selected(current_xml):
                    report["errors"].append(
                        f"LATEST_NOT_VERIFIED after tap for {query!r}; "
                        "no posts collected."
                    )
                    continue
                hierarchy = current_xml
                screenshot = ac.capture_screen()
            previous_signature = (
                ac.hierarchy_content_signature(hierarchy) if hierarchy else None
            )
            unchanged_count = 0
            query_exhausted = False
            last_processed_signature = None
            previous_screen_unchanged = False
            query_finished = True
            min_target_reached = False

            for screen_index in range(max_screens_per_query):
                if not _budget_left():
                    report["budget_reached"] = True
                    query_finished = False
                    stop = True
                    break
                report["screens_inspected"] += 1
                label = f"{topic}_{query}_screen{screen_index + 1}"

                if screen_index == 0:
                    # The initial screen was positively verified before the
                    # loop (query + Latest). Record it for a complete
                    # per-screen audit trail without re-capturing.
                    report["chrome_reverification_events"].append({
                        "screen": label,
                        "screen_index": screen_index + 1,
                        "source": "initial",
                        "attempts": 1,
                        "reason": None,
                        "verified": True,
                        "recovered": False,
                        "elapsed_seconds": 0.0,
                        "search_results_present": True,
                        "query_visible": True,
                        "latest_selected": True,
                        "hierarchy_package": _hierarchy_package(hierarchy),
                    })
                else:
                    # A scrolled/recovered screen must prove the exact query
                    # and Latest on a fresh snapshot. The scroll result is
                    # attempt 1; every retry captures a new hierarchy. The
                    # previous screen's proof is never reused.
                    reverify = _reverify_search_screen(
                        screen_query,
                        initial_hierarchy=hierarchy,
                    )
                    report["chrome_reverification_attempts"] += (
                        reverify["attempts"]
                    )
                    event = {
                        "screen": label,
                        "screen_index": screen_index + 1,
                        "source": "post_scroll",
                        "attempts": reverify["attempts"],
                        "reason": reverify["reason"],
                        "verified": reverify["verified"],
                        "timed_out": reverify.get("timed_out", False),
                        "recovered": bool(
                            reverify["verified"]
                            and reverify["attempts"] > 1
                        ),
                        "elapsed_seconds": reverify["elapsed_seconds"],
                        "search_results_present": (
                            reverify["search_results_present"]
                        ),
                        "query_visible": reverify["query_visible"],
                        "latest_selected": reverify["latest_selected"],
                        "attempt_details": reverify["attempt_details"],
                        "hierarchy_package": _hierarchy_package(
                            reverify.get("hierarchy")
                        ),
                    }
                    if reverify["verified"]:
                        if event["recovered"]:
                            report["chrome_reverification_recoveries"] += 1
                            previous_screen_unchanged = False
                            unchanged_count = 0
                        hierarchy = reverify["hierarchy"]
                        screenshot = ac.capture_screen()
                        refreshed_signature = ac.hierarchy_content_signature(
                            hierarchy
                        )
                        if refreshed_signature is not None:
                            previous_signature = refreshed_signature
                        report["chrome_reverification_events"].append(event)
                    else:
                        # Bounded restoration probe only for the exact
                        # collapsed-toolbar condition. The gesture is never
                        # proof; success requires fresh query+Latest proof.
                        fg_state = _current_foreground_package()
                        eligible, ineligible_reason = _search_chrome_restoration_eligible(
                            failure_reason=reverify["reason"],
                            search_results_present=reverify["search_results_present"],
                            query_visible=reverify["query_visible"],
                            latest_selected=reverify["latest_selected"],
                            foreground=fg_state,
                        )
                        restoration = None
                        if eligible:
                            restoration = _attempt_search_chrome_restoration(
                                screen_query,
                                initial_hierarchy=reverify.get("hierarchy"),
                                foreground_fn=lambda: _current_foreground_package(),
                            )
                            report["chrome_restoration_attempts"] += 1
                            report["chrome_restoration_events"].append({
                                "screen": label,
                                "screen_index": screen_index + 1,
                                "eligible": True,
                                "actions": restoration.get("actions", 0),
                                "reason": restoration.get("reason"),
                                "restored": restoration.get("restored", False),
                                "verified": restoration.get("verified", False),
                                "elapsed_seconds": restoration.get("elapsed_seconds"),
                                "search_results_present": restoration.get("search_results_present"),
                                "query_visible": restoration.get("query_visible"),
                                "latest_selected": restoration.get("latest_selected"),
                                "foreground": restoration.get("foreground"),
                                "attempt_details": restoration.get("attempt_details", []),
                                "gesture": "swipe_down_results_area_540_560_540_980_350ms",
                            })
                            if restoration.get("verified"):
                                report["chrome_restoration_successes"] += 1
                                event["restoration"] = {
                                    "attempted": True,
                                    "restored": True,
                                    "reason": restoration.get("reason"),
                                    "actions": restoration.get("actions", 0),
                                }
                                report["chrome_reverification_recoveries"] += 1
                                previous_screen_unchanged = False
                                unchanged_count = 0
                                hierarchy = restoration["hierarchy"]
                                screenshot = ac.capture_screen()
                                refreshed_signature = ac.hierarchy_content_signature(
                                    hierarchy
                                )
                                if refreshed_signature is not None:
                                    previous_signature = refreshed_signature
                                report["chrome_reverification_events"].append(event)
                            else:
                                report["chrome_restoration_failures"] += 1
                                event["restoration"] = {
                                    "attempted": True,
                                    "restored": False,
                                    "reason": restoration.get("reason"),
                                    "actions": restoration.get("actions", 0),
                                }
                        if not (restoration and restoration.get("verified")):
                            if restoration is None:
                                event["restoration"] = {
                                    "attempted": False,
                                    "eligible": False,
                                    "reason": ineligible_reason,
                                }
                            report["chrome_reverification_failures"] += 1
                            failed_path = None
                            failed_xml = (
                                restoration.get("hierarchy")
                                if restoration else reverify.get("hierarchy")
                            )
                            fail_reason = (
                                restoration.get("reason")
                                if restoration else reverify["reason"]
                            )
                            if failed_xml:
                                try:
                                    failed_path = _archive_hierarchy(
                                        failed_xml,
                                        f"{label}_chrome_unverified_"
                                        f"{fail_reason}",
                                    )
                                    failed_path = (
                                        str(failed_path) if failed_path else None
                                    )
                                except Exception as error:
                                    report["errors"].append(
                                        "failed-screen hierarchy archive failed "
                                        f"({label}): {str(error)[:200]}"
                                    )
                            event["hierarchy_evidence"] = failed_path
                            report["chrome_reverification_events"].append(event)
                            report["errors"].append(
                                "SEARCH_NAVIGATION_FAILED: post-scroll search "
                                f"chrome not verified for {screen_query!r} after "
                                f"{reverify['attempts']} fresh snapshot(s) "
                                f"({reverify['reason']}"
                                f"{'; timed_out' if reverify.get('timed_out') else ''}"
                                f"{'; restoration_attempted=' + str(restoration.get('actions', 0)) + ' reason=' + str(fail_reason) if restoration else ''}"
                                "); no posts collected."
                            )
                            query_finished = False
                            break

                current_signature = (
                    ac.hierarchy_content_signature(hierarchy)
                    if hierarchy
                    else None
                )
                # A scroll that reported no change, with an unchanged
                # recheck, means this content was already processed:
                # skip re-archiving/re-extraction/re-validation and go
                # straight to the next scroll attempt (bounded by
                # MAX_UNCHANGED_SCREENS below).
                repeated_screen = (
                    previous_screen_unchanged
                    and current_signature is not None
                    and current_signature == last_processed_signature
                )

                screenshot_hash = None
                archived_shot = None
                hierarchy_path = None
                hierarchy_refreshed = False
                if repeated_screen:
                    report["repeated_screens_skipped"] += 1
                    posts = []
                else:
                    # Preserve raw evidence for audit.
                    screenshot_hash = None
                    archived_shot = None
                    if screenshot is not None and Path(screenshot).is_file():
                        screenshot_hash = hashlib.sha256(
                            Path(screenshot).read_bytes()
                        ).hexdigest()
                        try:
                            archived_shot = ac.archive_screenshot(
                                screenshot, label
                            )
                        except Exception as error:
                            archived_shot = None
                            report["errors"].append(
                                f"screenshot evidence archive failed "
                                f"({label}): {str(error)[:200]}"
                            )

                    # Extract with bounded retries; hierarchy first. The
                    # archive is created AFTER extraction so the cited XML
                    # is the exact content that produced these posts.
                    posts = []
                    if not _verified_search_screen(hierarchy, screen_query):
                        report["errors"].append(
                            "SEARCH_NAVIGATION_FAILED: unverified screen "
                            f"for {screen_query!r}; no posts collected."
                        )
                        continue
                    # Latest must remain selected on EVERY screen, not just
                    # the one captured right after the tap.
                    if not _latest_selected(hierarchy):
                        report["errors"].append(
                            f"LATEST_NOT_VERIFIED on screen {label!r}; "
                            "no posts collected."
                        )
                        continue
                    screen_latest_verified = True
                    for attempt in range(max_extraction_retries + 1):
                        posts = pd.extract_posts_from_hierarchy(hierarchy or "")
                        if posts:
                            break
                        report["extraction_failures"] += 1
                        try:
                            refreshed = ac.capture_ui_hierarchy()
                            (
                                refresh_reason,
                                results_present,
                                query_visible,
                                latest_selected,
                            ) = _chrome_snapshot_state(
                                refreshed, screen_query
                            )
                            if refresh_reason is None:
                                # A refresh is a new provenance boundary. It
                                # may replace the extraction hierarchy only
                                # when that exact hierarchy independently
                                # proves the query/tab row and Latest.
                                hierarchy = refreshed
                                hierarchy_refreshed = True
                                refreshed_sig = (
                                    ac.hierarchy_content_signature(refreshed)
                                )
                                if refreshed_sig is not None:
                                    previous_signature = refreshed_sig
                            else:
                                screen_latest_verified = False
                                if (
                                    results_present
                                    and query_visible
                                    and not latest_selected
                                ):
                                    report["latest_verification_failures"] += 1
                                    report["errors"].append(
                                        "LATEST_NOT_VERIFIED on hierarchy "
                                        f"refresh ({label}); exact query and "
                                        "tab row were verified, but Latest "
                                        "selection was absent; no posts "
                                        "collected."
                                    )
                                else:
                                    report["errors"].append(
                                        "SEARCH_NAVIGATION_FAILED on hierarchy "
                                        f"refresh ({label}): {refresh_reason}; "
                                        "no posts collected."
                                    )
                                # Never fall back to extracting the previous
                                # hierarchy after a failed refresh: the empty
                                # screen must collect nothing and must never
                                # inherit the prior screen's Latest proof.
                                break
                        except Exception as error:
                            screen_latest_verified = False
                            report["errors"].append(
                                f"hierarchy refresh failed ({label}): "
                                f"{type(error).__name__}: {str(error)[:150]}"
                            )
                            break
                    hierarchy_path = (
                        _archive_hierarchy(hierarchy, label)
                        if hierarchy
                        else None
                    )
                    # XML-first: the X pipeline never falls back to OCR.
                    # Hierarchy extraction is the only source of post
                    # text/author; when it returns nothing on a verified
                    # screen, the screen is skipped with an explicit error.
                    if not posts:
                        report["screens_without_posts"] = (
                            report.get("screens_without_posts", 0) + 1
                        )
                        if hierarchy:
                            report["errors"].append(
                                "hierarchy extraction returned no posts; "
                                "X pipeline is XML-only (OCR disabled)."
                            )

                    last_processed_signature = (
                        ac.hierarchy_content_signature(hierarchy)
                        if hierarchy
                        else current_signature
                    )

                report["posts_detected"] += len(posts)

                for post in posts:
                    # Attempt verified full-post capture for incomplete
                    # extractions before any validation or promotion. The
                    # Stamp verified search/Latest provenance BEFORE capture,
                    # so the capture record itself is self-describing.
                    post.update({
                        "search_topic": topic,
                        "search_query": query,
                        "search_verified": True,
                        "verified_search_query": (
                            opened.get("verified_query") or query
                        ),
                        "search_screen_verified_at": opened.get("verified_at"),
                        "latest_verified": screen_latest_verified,
                        "discovery_provenance": topic_config.get("provenance"),
                    })
                    # Preserve the region that produced this screen's XML
                    # before any expansion/capture can replace the post.
                    _evidence_region = dict(post.get("screen_region") or {})
                    # Relevance gate for expansion: only tap "Show more"
                    # (inline or via full-post capture) on posts whose
                    # visible text already screens relevant. Irrelevant
                    # truncated posts are skipped here and rejected by
                    # the authoritative screening below, saving device
                    # time for the next relevant search result.
                    _prelim_screening = classify_text(post.get("text") or "")
                    _relevant_prelim = (
                        _prelim_screening["relevance_score"] >= pd.THRESHOLD
                        and not _prelim_screening["is_likely_ad"]
                        and not _prelim_screening["is_likely_spam"]
                    )
                    if not _relevant_prelim and post.get("completeness") != "COMPLETE":
                        report["expansion_skipped_irrelevant"] = (
                            report.get("expansion_skipped_irrelevant", 0) + 1
                        )
                    # Single-tap inline "Show more" expansion (XML-first):
                    # when the post is TRUNCATED, tap the verified target
                    # post body exactly once via XML-derived coordinates,
                    # then verify expansion on a fresh hierarchy. An
                    # unresolved control (for example exact standalone X
                    # "View more") has no verified target and is never tapped.
                    if post.get("completeness") == "TRUNCATED" and _relevant_prelim:
                        expansion_hint = post.get("show_more")
                        unresolved_control = (
                            isinstance(expansion_hint, dict)
                            and expansion_hint.get("tap_available") is False
                        )
                        if unresolved_control:
                            post["expansion_verified"] = False
                            report["expansion_skipped_unresolved"] = (
                                report.get("expansion_skipped_unresolved", 0)
                                + 1
                            )
                            report["expansion_errors"] = report.get(
                                "expansion_errors", []
                            ) + [
                                f"expansion skipped ({label}): unresolved "
                                "expansion control has no verified tap target"
                            ]
                        else:
                            try:
                                import x_touch
                                pre_h = ac.capture_ui_hierarchy(timeout=20)
                                pre_reason, _, _, _ = _chrome_snapshot_state(
                                    pre_h, screen_query
                                )
                                if pre_reason is not None:
                                    screen_latest_verified = False
                                    post["expansion_verified"] = False
                                    report["expansion_failures"] = (
                                        report.get("expansion_failures", 0)
                                        + 1
                                    )
                                    report["errors"].append(
                                        "SEARCH_NAVIGATION_FAILED before "
                                        f"expansion ({label}): {pre_reason}; "
                                        "no expansion tap executed."
                                    )
                                else:
                                    body_node = x_touch.body_tap_node(
                                        pre_h, post,
                                        display_dims=x_touch.display_dims(),
                                    )
                                    fresh = x_touch.tap_and_verify(
                                        pre_h, body_node,
                                        capture_fn=ac.capture_ui_hierarchy,
                                    )
                                    fresh_reason, _, _, _ = (
                                        _chrome_snapshot_state(
                                            fresh, screen_query
                                        )
                                    )
                                    if fresh_reason is not None:
                                        screen_latest_verified = False
                                        post["expansion_verified"] = False
                                        report["expansion_failures"] = (
                                            report.get("expansion_failures", 0)
                                            + 1
                                        )
                                        report["errors"].append(
                                            "SEARCH_NAVIGATION_FAILED after "
                                            f"expansion ({label}): "
                                            f"{fresh_reason}; refreshed "
                                            "hierarchy was not extracted."
                                        )
                                    else:
                                        posts_expanded = (
                                            pd.extract_posts_from_hierarchy(
                                                fresh or ""
                                            )
                                        )
                                        same = next(
                                            (p for p in posts_expanded
                                             if (p.get("author_handle") or "")
                                             .strip() == (
                                                 post.get("author_handle") or ""
                                             ).strip()),
                                            None,
                                        )
                                        if same and len(
                                            (same.get("text") or "")
                                        ) > len((post.get("text") or "")):
                                            post["text"] = same["text"]
                                            post["completeness"] = same.get(
                                                "completeness"
                                            )
                                            post["expansion_verified"] = True
                                            report["expansion_successes"] = (
                                                report.get(
                                                    "expansion_successes", 0
                                                ) + 1
                                            )
                                        else:
                                            post["expansion_verified"] = False
                                            report["expansion_failures"] = (
                                                report.get(
                                                    "expansion_failures", 0
                                                ) + 1
                                            )
                            except Exception as error:
                                report["expansion_failures"] = (
                                    report.get("expansion_failures", 0) + 1
                                )
                                report["expansion_errors"] = report.get(
                                    "expansion_errors", []
                                ) + [
                                    f"single-tap expansion failed ({label}): "
                                    f"{type(error).__name__}: {str(error)[:150]}"
                                ]
                    # completion helper cannot weaken identity/completeness.
                    if (
                        complete_fn is not None
                        and _relevant_prelim
                        and post.get("completeness") != "COMPLETE"
                    ):
                        try:
                            captured = complete_fn(post)
                        except Exception as error:
                            report["errors"].append(
                                f"full-post capture failed: {type(error).__name__}: "
                                f"{str(error)[:150]}"
                            )
                        else:
                            if isinstance(captured, dict):
                                post = captured
                            if post.get("capture_error"):
                                report["errors"].append(
                                    f"full-post capture failed for "
                                    f"{post.get('author_handle')!r}: "
                                    f"{post['capture_error']}"
                                )
                    fingerprint = pd.post_fingerprint(post)
                    if fingerprint in seen:
                        report["duplicates_skipped"] += 1
                        continue
                    seen.add(fingerprint)

                    # Bind evidence to the FINAL candidate identity. Building
                    # it earlier would predate expansion/complete_fn and
                    # produce UNVERIFIED records (or a stale candidate_id).
                    final_candidate_id = pd.compute_candidate_id(
                        post.get("author"), post.get("text")
                    )
                    post["candidate_id"] = final_candidate_id
                    if hierarchy_refreshed and screenshot is not None:
                        # The XML was replaced after the screenshot was
                        # captured. Their SHA values would be internally
                        # consistent but would certify two different captures.
                        # Never build image evidence from such a pair.
                        post["image_evidence"] = []
                        post["image_evidence_paths"] = []
                        report["errors"].append(
                            "IMAGE_EVIDENCE_SKIPPED_CROSS_CAPTURE: hierarchy "
                            f"refreshed after screenshot capture ({label}); "
                            "media association is unverified."
                        )
                    elif screenshot is not None and hierarchy:
                        evidence_post = dict(post)
                        evidence_post.update({
                            "candidate_id": final_candidate_id,
                            "fingerprint": fingerprint,
                            "screen_region": (
                                _evidence_region or post.get("screen_region")
                            ),
                        })
                        _evidence_shot = archived_shot or screenshot
                        _evidence_shot_hash = screenshot_hash or (
                            hashlib.sha256(
                                Path(_evidence_shot).read_bytes()
                            ).hexdigest()
                        )
                        _image_evidence = _collect_post_image_evidence(
                            evidence_post,
                            hierarchy,
                            _evidence_shot,
                            label,
                            hierarchy_path=str(hierarchy_path) if hierarchy_path else None,
                            hierarchy_sha256=hashlib.sha256(
                                hierarchy.encode("utf-8")
                            ).hexdigest(),
                            screenshot_path=str(_evidence_shot),
                            screenshot_sha256=_evidence_shot_hash,
                            errors=report["errors"],
                        )
                        post["image_evidence"] = _image_evidence
                        post["image_evidence_paths"] = [
                            rec["crop"]["path"]
                            for rec in _image_evidence if rec.get("crop")
                        ]

                    text = post.get("text") or ""
                    screening = classify_text(text)
                    post.update({
                        "search_topic": post.get("search_topic") or topic,
                        "search_query": post.get("search_query") or query,
                        "search_verified": True,
                        "verified_search_query": (
                            post.get("verified_search_query")
                            or opened.get("verified_query") or query
                        ),
                        "search_screen_verified_at": (
                            post.get("search_screen_verified_at")
                            or opened.get("verified_at")
                        ),
                        "latest_verified": screen_latest_verified,
                        "collected_at": datetime.now(timezone.utc).isoformat(),
                        "screenshot_sha256": (
                            post.get("screenshot_sha256") or screenshot_hash
                        ),
                        "screenshot_reference": (
                            post.get("screenshot_reference")
                            or (str(archived_shot) if archived_shot else None)
                        ),
                        "hierarchy_evidence": (
                            post.get("hierarchy_evidence")
                            or (str(hierarchy_path) if hierarchy_path else None)
                        ),
                        "fingerprint": fingerprint,
                        "expanded": False,
                        # Preserve any verified full-post capture performed
                        # by complete_fn; only posts that were never captured
                        # keep the in-progress marker. Publishing gates still
                        # require CAPTURE_COMPLETE_* + STITCH_VERIFIED.
                        "capture_status": (
                            post.get("capture_status")
                            or "CAPTURE_IN_PROGRESS"
                        ),
                        "stitch_status": post.get("stitch_status"),
                        "expanded": bool(
                            (post.get("capture_evidence") or {})
                            .get("expansion", {})
                            .get("action") == "expanded_once"
                        ),
                        "categories": screening["categories"],
                        "matched_terms": screening["matched_terms"],
                        "relevance_score": screening["relevance_score"],
                        "score_type": screening["score_type"],
                        "strong_matches": screening["strong_matches"],
                        "context_matches": screening["context_matches"],
                        "word_count": screening["word_count"],
                        "is_likely_ad": screening["is_likely_ad"],
                        "is_likely_spam": screening["is_likely_spam"],
                        "local_decision": screening["decision"],
                    })

                    validation = pd.validate_post_record(post, topic_terms=terms)
                    post["validation_status"] = validation["validation_status"]
                    post["rejection_reasons"] = validation["rejection_reasons"]

                    if validation["validation_status"] != "VALID":
                        _reject(post, validation["rejection_reasons"], topic, query)
                        continue
                    if (
                        screening["relevance_score"] < pd.THRESHOLD
                        or screening["is_likely_ad"]
                        or screening["is_likely_spam"]
                    ):
                        reasons = ["BELOW_SCREENING_THRESHOLD"]
                        if screening["is_likely_ad"]:
                            reasons.append("PROMOTED_AD")
                        if screening["is_likely_spam"]:
                            reasons.append("SPAM")
                        _reject(post, reasons, topic, query)
                        continue

                    ranking = rank_candidate(post, screening)
                    post["rank_score"] = ranking["rank_score"]
                    post["rank_breakdown"] = ranking["breakdown"]
                    post["rank_explanation"] = ranking["explanation"]
                    post["ai_review_status"] = "PENDING"
                    # Canonical identity at promotion: X search
                    # hierarchies rarely expose status URLs, and the
                    # evidence gate requires post_url. Capture it via
                    # Share -> Copy link (bounded, fail-soft: a failed
                    # capture is recorded and the candidate is kept
                    # with post_url unset rather than guessed).
                    if not post.get("post_url"):
                        try:
                            post["post_url"] = ac.capture_post_url_via_share(post)
                            _status_match = re.search(
                                r"/status/(\d+)", post["post_url"]
                            )
                            if _status_match:
                                post["status_id"] = _status_match.group(1)
                            report["post_url_captured"] = (
                                report.get("post_url_captured", 0) + 1
                            )
                        except Exception as error:
                            report["errors"].append(
                                f"post_url capture failed ({label}): "
                                f"{type(error).__name__}: {str(error)[:150]}"
                            )
                    candidates.append(post)
                    report["candidates_collected"] = len(candidates)

                    if len(candidates) >= max_total_candidates:
                        stop = True
                        break
                    if len(candidates) >= min_target_candidates:
                        report["target_met"] = True
                        min_target_reached = True
                        break

                if stop:
                    query_finished = False
                    break
                if min_target_reached:
                    break

                # Scroll and continue when results are insufficient.
                try:
                    scrolled = ac.scroll_x_results(
                        previous_signature=previous_signature
                    )
                except Exception as error:
                    report["errors"].append(
                        f"scroll failed ({query}): {str(error)[:200]}"
                    )
                    report["search_retries"] += 1
                    time.sleep(1)
                    try:
                        hierarchy = ac.capture_ui_hierarchy()
                        screenshot = ac.capture_screen()
                        refreshed = ac.hierarchy_content_signature(hierarchy)
                        if refreshed is not None:
                            previous_signature = refreshed
                        previous_screen_unchanged = False
                        continue
                    except Exception as recovery_error:
                        report["errors"].append(
                            f"scroll recovery failed ({query}): "
                            f"{str(recovery_error)[:200]}"
                        )
                        query_finished = False
                        break
                previous_signature = scrolled["signature"]
                hierarchy = scrolled["hierarchy"]
                screenshot = scrolled["screenshot"]
                if not scrolled["changed"]:
                    previous_screen_unchanged = True
                    unchanged_count += 1
                    # Wait for possible loading, then recheck once.
                    time.sleep(1.5)
                    try:
                        recheck = ac.capture_ui_hierarchy()
                        if (
                            ac.hierarchy_content_signature(recheck)
                            != previous_signature
                        ):
                            hierarchy = recheck
                            screenshot = ac.capture_screen()
                            previous_signature = (
                                ac.hierarchy_content_signature(recheck)
                            )
                            previous_screen_unchanged = False
                            unchanged_count = 0
                            continue
                    except Exception as recheck_error:
                        report["errors"].append(
                            f"recheck capture failed ({query}): "
                            f"{str(recheck_error)[:200]}"
                        )
                    if unchanged_count >= MAX_UNCHANGED_SCREENS:
                        query_exhausted = True
                        break
                else:
                    previous_screen_unchanged = False
                    unchanged_count = 0

            if len(candidates) >= min_target_candidates:
                report["target_met"] = True
                stop = True
            if query_exhausted:
                report["results_exhausted_queries"].append(
                    {"topic": topic, "query": query}
                )
            if query_finished:
                completed_queries.add(query)

    report["budget_reached"] = (
        report["budget_reached"] or not _budget_left()
    )
    report["elapsed_seconds"] = round(time.monotonic() - started, 1)
    report["finished_at"] = datetime.now(timezone.utc).isoformat()

    candidates.sort(key=lambda item: item.get("rank_score", 0), reverse=True)

    if save:
        if candidates:
            added = pd.save_posts(candidates)
            report["candidates_persisted"] = added
        # Refresh the durable dedup set from the locked candidate store.  A
        # candidate inserted concurrently after the initial historical read
        # must be present in the next session's seen set as well.
        try:
            seen.update(historical_fingerprints(errors=report["errors"]))
        except candidate_store.CandidateStoreError:
            pass
        existing = _load_json_list(REJECTED_FILE, errors=report["errors"])
        if rejected_records:
            known = {
                item.get("fingerprint") for item in existing
                if isinstance(item, dict)
            }
            for record in rejected_records:
                if record.get("fingerprint") not in known:
                    existing.append(record)
                    known.add(record.get("fingerprint"))
            _atomic_json_write(REJECTED_FILE, existing[-500:])
        _atomic_json_write(STATE_FILE, {
            "seen_fingerprints": sorted(seen),
            "completed_queries": sorted(completed_queries),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })

    report["candidates_collected"] = len(candidates)
    return candidates, report


def review_collected_candidates(candidates, strict_evidence=False, save=True):
    """Pass validated candidates through the existing review/research gates.

    Mirrors x_session's gates: AI review, research for eligible statuses,
    evidence verification when strict, and content approval. Rejected or
    failed-extraction records are never processed here.

    Each stage patches only its own fields in the shared locked candidate
    store.  It never replaces a stale in-memory whole-list snapshot, so a
    concurrent collection or stage update cannot be lost.
    """
    from ai.trend_reviewer import review_post
    from research.research_agent import research_topic
    from ai.content_approval import check_content_approval

    eligible_statuses = {"APPROVED_FOR_RESEARCH", "NEEDS_VERIFICATION"}
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        if candidate.get("validation_status") not in (None, "VALID"):
            continue
        candidate_id = candidate.get("candidate_id")
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            continue
        if save:
            try:
                current, claim_digest = (
                    candidate_store.ensure_candidate_claim_binding(
                        pd.SAVE_FILE,
                        candidate_id,
                    )
                )
            except candidate_store.CandidateStoreError:
                continue
            if not isinstance(current, dict) or not claim_digest:
                continue
        else:
            current = dict(candidate)
            try:
                claim_digest = candidate_store.bind_candidate_claim(
                    current,
                    require_complete=True,
                )
            except candidate_store.CandidateStoreError:
                continue
        candidate.update(current)

        def persist(updates, remove=(), expected=None):
            if not save:
                return True
            updated = candidate_store.patch_candidate(
                pd.SAVE_FILE,
                candidate_id,
                updates,
                remove=remove,
                expected=expected,
            )
            return updated is not None

        try:
            review = review_post(candidate)
        except Exception as error:
            updates = {
                "ai_review_status": "AI_REVIEW_ERROR",
                "ai_review_error": str(error)[:500],
            }
            if not persist(
                updates,
                expected={"ai_review_status": current.get("ai_review_status")},
            ):
                continue
            candidate.update(updates)
            continue

        review_updates = {
            "ai_review": review,
            "ai_review_status": review["status"],
        }
        if not persist(
            review_updates,
            remove=("ai_review_error",),
            expected={"ai_review_status": current.get("ai_review_status")},
        ):
            continue
        current.update(review_updates)
        candidate.update(review_updates)
        candidate.pop("ai_review_error", None)

        if candidate.get("ai_review_status") not in eligible_statuses:
            continue
        research_updates = {}
        try:
            _report_data, report_path = research_topic(
                topic=candidate.get("text", ""),
                extra_context=json.dumps(
                    candidate.get("ai_review", {}), ensure_ascii=False
                ),
                candidate_id=candidate.get("candidate_id"),
                candidate_claim_sha256=claim_digest,
            )
            report_path = Path(report_path)
            report_bytes = report_path.read_bytes()
            report_digest = hashlib.sha256(report_bytes).hexdigest()
            research_data = json.loads(report_bytes.decode("utf-8"))
            if not isinstance(research_data, dict):
                raise ValueError("Research report must contain a JSON object.")
            if research_data.get("candidate_id") != candidate_id:
                raise ValueError(
                    "Research report candidate_id does not match the candidate."
                )
            if research_data.get("candidate_claim_sha256") != claim_digest:
                raise ValueError(
                    "Research report candidate claim digest does not match "
                    "the candidate."
                )
            research_updates = {
                "research_report": str(report_path),
                "research_report_sha256": report_digest,
                "research_sources_count": len(
                    research_data.get("sources", [])
                    if isinstance(research_data.get("sources", []), list)
                    else []
                ),
                "research_status": (
                    "COMPLETED"
                    if research_data.get("status") == "completed"
                    else "PARTIAL"
                ),
                "research_candidate_id": research_data.get("candidate_id"),
                "candidate_claim_sha256": claim_digest,
                "research_data": research_data,
            }
            # Make the successful research state visible before an optional
            # evidence-verification request.  If verification fails, research
            # completion must not be rewritten as a research failure.
            candidate.update(research_updates)
            if strict_evidence:
                if (
                    research_data.get("status") == "completed"
                    and research_data.get("sources")
                ):
                    from research.evidence_verifier import verify_research_data
                    verification = verify_research_data(
                        candidate,
                        research_data,
                        research_report_sha256=report_digest,
                    )
                    research_updates.update({
                        "evidence_verification": verification,
                        "evidence_verification_status": "COMPLETED",
                        "evidence_verdict": verification["verdict"],
                    })
                else:
                    research_updates.update({
                        "evidence_verification_status": "INCOMPLETE",
                        "evidence_verdict": "NEEDS_FURTHER_RESEARCH",
                    })
            else:
                research_updates["evidence_verification_status"] = "SKIPPED"
        except Exception as error:
            if research_updates:
                research_updates = dict(research_updates)
                research_updates["research_error"] = str(error)[:500]
            else:
                research_updates = {
                    "research_status": "RESEARCH_ERROR",
                    "research_error": str(error)[:500],
                }

        if not persist(
            research_updates,
            expected={
                "research_status": current.get("research_status"),
                "candidate_claim_sha256": current.get(
                    "candidate_claim_sha256"
                ),
            },
        ):
            continue
        current.update(research_updates)
        candidate.update(research_updates)
        if "research_error" not in research_updates:
            candidate.pop("research_error", None)

        approval = check_content_approval(
            candidate, require_verification=strict_evidence
        )
        approval_updates = {
            "content_approval": approval,
            "content_approval_mode": approval["mode"],
            "content_approval_status": approval["status"],
        }
        if not persist(
            approval_updates,
            expected={
                "content_approval_status": current.get(
                    "content_approval_status"
                )
            },
        ):
            continue
        current.update(approval_updates)
        candidate.update(approval_updates)

    return candidates


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Topic-based X search collection. No publishing."
    )
    parser.add_argument("--duration", type=float, default=None)
    parser.add_argument("--max-screens-per-query", type=int, default=None)
    parser.add_argument("--min-target", type=int, default=None)
    parser.add_argument("--max-total", type=int, default=None)
    parser.add_argument("--no-save", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--review", action="store_true")
    parser.add_argument("--strict-evidence", action="store_true")
    args = parser.parse_args()

    collected, session_report = run_collection_session(
        max_duration_seconds=args.duration,
        max_screens_per_query=args.max_screens_per_query,
        min_target_candidates=args.min_target,
        max_total_candidates=args.max_total,
        save=not args.no_save,
        resume=args.resume,
    )
    if args.review and collected:
        review_collected_candidates(
            collected, strict_evidence=args.strict_evidence,
            save=not args.no_save,
        )
    print(json.dumps(session_report, indent=2, ensure_ascii=False))