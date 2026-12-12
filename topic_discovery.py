"""Dynamic, evidence-grounded topic discovery for SocialAI Zero.

The module is deliberately *offline and deterministic*: it never asks the
operator, never calls the network, and never invents a trend claim.  Every
candidate it returns is derived from stored data (Reddit trend posts,
captured X candidates, research reports) or from the project's established
niche vocabulary (``screen_analyzer.CATEGORIES`` and
``x_collection.DEFAULT_TOPICS``).  The two vocabulary sources are read with
``ast.literal_eval`` so importing this module has **no side effects** (no
output directories are created, no Android/network helpers are imported).

Public API
----------
``TopicDiscoveryError``
    Raised for invalid arguments or a state file that cannot be persisted.
``build_inventory(root=None) -> dict``
    Read-only snapshot of every stored topic source and niche vocabulary.
``normalize_topic(text) -> str``
    Stable lowercase/alphanumeric normalization used for exact dedup.
``topic_similarity(a, b) -> float``
    Deterministic containment + Jaccard similarity in ``[0, 1]``.
``select_topic(state_path=None, *, now=None, env=None, inventory=None) -> dict``
    Load persistent state, generate/score/filter candidates, persist the
    choice with reasoning and provenance, and return a status dict.

Status vocabulary (all values the caller may receive)
------------------------------------------------------
``DISCOVERED``
    New development backed by *fresh independent stored evidence*, or a new
    related subtopic discovered from CATEGORIES after stored candidates were
    exhausted.
``SELECTED``
    An ordinary stored trend/captured/research candidate was selected.
``RESEARCHED``
    A stored candidate with a completed research report was selected.
``SEARCHING``, ``COMPLETED``, ``SKIPPED``, ``FAILED``
    Reserved pipeline statuses (documented for the orchestrator; the
    selector itself only emits them for explicitly flagged error/skip paths).
``COOLDOWN``
    The only candidate(s) found are normalized/semantic duplicates inside
    their cooldown window.
``NO_ELIGIBLE_TOPIC``
    There are no candidates, no niche vocabulary to discover from, or every
    candidate failed the evidence/binding eligibility gate.

Pre-selection evidence/binding gate
-----------------------------------
Before any candidate is scored or committed, ``_evidence_eligible`` checks
that it could plausibly pass ``research.evidence_verifier.validate_result``
and ``validate_evidence_for_candidate``. A stored research report needs a
top-level ``candidate_id`` bound to a stored candidate and at least two
independent CURRENT full-page sources from distinct registrable publisher
domains and pages (DATE_UNKNOWN and BACKGROUND never count). The captured
candidate's publisher/platform domains are excluded, and unsupported
superlatives are rejected.
Captured posts with a failing stored verdict and new-development claims
without genuine fresh evidence are rejected too. Rejected topics are skipped
in favour of the next candidate; if nothing qualifies, selection returns
``NO_ELIGIBLE_TOPIC`` rather than forcing a topic.

Persistence & restart stability
-------------------------------
State is written atomically (``*.tmp`` -> ``os.replace``) with a ``*.bak``
copy of the previous good state.  A corrupt primary file falls back to the
backup; a half-written record left in ``pending`` by an interrupted run is
finalized deterministically on the next call instead of being re-selected.
"""

from __future__ import annotations

import ast
import hashlib
import ipaddress
import json
import os
import re
import shutil
import unicodedata
from collections import Counter
from copy import deepcopy
from datetime import date, datetime, timezone
from pathlib import Path

import artifact_safety
import candidate_store

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_STATE_REL = Path("output") / "trends" / "topic_discovery_state.json"
STATE_VERSION = 1

VALID_STATUSES = frozenset({
    "DISCOVERED", "SELECTED", "SEARCHING", "RESEARCHED", "COMPLETED",
    "SKIPPED", "FAILED", "COOLDOWN", "NO_ELIGIBLE_TOPIC",
})

_TREND_FILE = "output/trends/latest_trends.json"
_FRESH_TOPICS_FILE = "output/trends/fresh_topics.json"
_CAPTURED_FILE = "output/trends/captured_posts.json"
_POSTS_DIR = "output/posts"
_PUBLISHING_FILE = "output/publishing/publishing_records.json"
_CATEGORIES_FILE = "screen_analyzer.py"
_DEFAULT_TOPICS_FILE = "x_collection.py"

_STOPWORDS = {
    "the", "a", "an", "and", "or", "for", "to", "of", "in", "on", "with",
    "by", "new", "from", "via", "is", "are", "be", "this", "that",
}

# Deterministic hints used only when the stored niche keyword vocabulary
# does not match a short headline (e.g. "/r/worldnews" style titles).
_NICHE_HINTS = {
    "World News": {
        "ukraine", "donbas", "russia", "russian", "putin", "zelensky",
        "zelenskiy", "nato", "iran", "israel", "gaza", "war", "invasion",
        "ceasefire", "diplomacy", "diplomatic", "government", "election",
        "president", "minister", "talks", "border", "borders", "conflict",
        "news", "world",
    },
    "AI & Machine Learning": {
        "ai", "openai", "chatgpt", "gpt", "llm", "llms", "model", "models",
        "gemini", "claude", "anthropic", "deepseek", "qwen", "benchmark",
        "inference", "agent", "agents", "neural", "reasoning",
    },
    "Technology News": {
        "tsmc", "semiconductor", "chip", "chips", "processor", "gpu", "cpu",
        "launch", "launched", "announced", "announces", "company", "tech",
        "technology", "innovation", "patent", "datacenter", "nanometer",
    },
    "Consumer Technology": {
        "iphone", "macbook", "ipad", "android", "samsung", "pixel",
        "display", "displays", "smartphone", "laptop", "wearable", "camera",
        "battery", "apple",
    },
    "Cybersecurity": {
        "security", "vulnerability", "breach", "hacker", "malware",
        "ransomware", "exploit", "cve", "patch",
    },
    "Software Engineering": {
        "software", "developer", "developers", "api", "database", "python",
        "javascript", "opensource", "github", "framework", "repository",
    },
    "Science & Discoveries": {
        "science", "scientific", "research", "study", "quantum", "physics",
        "biology", "space", "nasa", "mission", "clinical",
    },
}

_SOURCE_HINTS = (
    ("worldnews", "World News"), ("world", "World News"),
    ("science", "Science & Discoveries"), ("cyber", "Cybersecurity"),
    ("security", "Cybersecurity"), ("technology", "Technology News"),
    ("tech", "Technology News"), ("programming", "Software Engineering"),
    ("developers", "Software Engineering"), ("android", "Consumer Technology"),
    ("apple", "Consumer Technology"), ("gadgets", "Consumer Technology"),
)

# Evidence-gate constants. These deliberately mirror the executable rules in
# ``research.evidence_verifier.validate_result`` and
# ``research.research_agent.classify_source_freshness`` so that a topic which
# could never pass those gates is never selected here. They are reimplemented
# locally (rather than imported) because importing those modules would create
# output directories / load dotenv, violating this module's no-side-effect
# guarantee.
_CURRENT_SOURCE_DAYS = 30          # verifier's CURRENT freshness window
_SUPERLATIVE_RE = re.compile(
    r"\b(?:most|best|top|number\s*one|#\s*1|strongest|greatest|leading|"
    r"ultimate|unmatched|supreme)\b", re.IGNORECASE)
_UNVERIFIABLE_RE = re.compile(
    r"(?:cannot\s+be\s+objectively\s+verified|"
    r"lack(?:s|ed)?\s+objective\s+verification|no\s+objective\s+"
    r"(?:verification|evidence|dataset)|subjective\s+ranking|"
    r"lacks?\s+metrics|not\s+objectively\s+verif|without\s+objective)",
    re.IGNORECASE)
_MEASURABLE_RE = re.compile(
    r"(?:benchmark|scor(?:e|es|ing)|criteria|measur(?:e|able|ed|ement)|"
    r"dataset|quantif|\b\d+(?:\.\d+)?\s*%|comparative\s+data)",
    re.IGNORECASE)

# Compact public-suffix approximation shared by design with
# ``research.evidence_verifier`` (which uses the same helper via
# ``research.research_agent``).  Independence is publisher-level, not
# hostname-level: ``news.example.com`` and ``docs.example.com`` are one
# publisher, while ``example.co.uk`` and ``example.org`` are two.
_MULTI_LABEL_PUBLIC_SUFFIXES = frozenset({
    "ac.uk", "co.uk", "gov.uk", "judiciary.uk", "me.uk", "mod.uk",
    "nhs.uk", "net.uk", "org.uk", "plc.uk", "police.uk", "sch.uk",
    "com.au", "asn.au", "edu.au", "gov.au", "id.au", "net.au", "org.au",
    "ac.nz", "co.nz", "govt.nz", "net.nz", "org.nz", "school.nz",
    "ac.jp", "co.jp", "go.jp", "lg.jp", "ne.jp", "or.jp",
    "ac.kr", "co.kr", "go.kr", "ne.kr", "or.kr", "pe.kr", "re.kr",
    "ac.cn", "com.cn", "edu.cn", "gov.cn", "net.cn", "org.cn",
    "com.hk", "edu.hk", "gov.hk", "idv.hk", "net.hk", "org.hk",
    "com.sg", "edu.sg", "gov.sg", "net.sg", "org.sg", "per.sg",
    "com.tw", "edu.tw", "gov.tw", "idv.tw", "net.tw", "org.tw",
    "com.br", "edu.br", "gov.br", "net.br", "org.br",
    "com.ar", "edu.ar", "gob.ar", "net.ar", "org.ar",
    "com.mx", "edu.mx", "gob.mx", "net.mx", "org.mx",
    "com.co", "edu.co", "gov.co", "net.co", "org.co",
    "com.pe", "edu.pe", "gob.pe", "net.pe", "org.pe",
    "com.tr", "edu.tr", "gov.tr", "net.tr", "org.tr",
    "com.ua", "edu.ua", "gov.ua", "in.ua", "net.ua", "org.ua",
    "com.pl", "edu.pl", "gov.pl", "net.pl", "org.pl",
    "com.es", "edu.es", "gob.es", "nom.es", "org.es",
    "com.ng", "edu.ng", "gov.ng", "net.ng", "org.ng",
    "com.pk", "edu.pk", "gov.pk", "net.pk", "org.pk",
    "com.sa", "edu.sa", "gov.sa", "net.sa", "org.sa",
    "com.eg", "edu.eg", "gov.eg", "net.eg", "org.eg",
    "com.my", "edu.my", "gov.my", "net.my", "org.my",
    "com.ph", "edu.ph", "gov.ph", "net.ph", "org.ph",
    "com.vn", "edu.vn", "gov.vn", "net.vn", "org.vn",
    "com.ec", "edu.ec", "gov.ec", "net.ec", "org.ec",
    "com.uy", "edu.uy", "gub.uy", "net.uy", "org.uy",
    "com.ve", "edu.ve", "gob.ve", "net.ve", "org.ve",
    "co.ke", "or.ke", "ne.ke", "go.ke", "ac.ke",
    "co.ug", "or.ug", "ne.ug", "go.ug", "ac.ug",
    "co.tz", "or.tz", "ne.tz", "go.tz", "ac.tz",
})
_GENERIC_COUNTRY_SECOND_LEVEL_LABELS = frozenset({
    "ac", "co", "com", "edu", "gov", "net", "org", "sch",
})
_HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


class TopicDiscoveryError(RuntimeError):
    """Invalid discovery input or unrecoverable persistence failure."""


# ---------------------------------------------------------------------------
# Small helpers: configuration, time, text
# ---------------------------------------------------------------------------
class _Config:
    """Resolve env overrides (explicit mapping wins over ``os.environ``)."""

    def __init__(self, env=None):
        source = os.environ if env is None else env
        self.env = source
        if not hasattr(source, "get"):
            raise TopicDiscoveryError("env must be a mapping or None")

        def get(name, default=None):
            try:
                return source.get(name, default)
            except Exception:
                return default

        self.cooldown_days = _pos_int(get("SOCIALAI_TOPIC_COOLDOWN_DAYS", 14))
        self.repetition_limit = _pos_int(
            get("SOCIALAI_TOPIC_REPETITION_LIMIT", 3)
        )
        self.similarity_threshold = _bounded_float(
            get("SOCIALAI_TOPIC_SIMILARITY_THRESHOLD", 0.6), 0.0, 1.0, 0.6)
        self.fresh_days = _pos_int(get("SOCIALAI_TOPIC_FRESH_DAYS", 7))
        self.discovery_enabled = _enabled(get("SOCIALAI_TOPIC_DISCOVERY_ENABLED", "1"))
        self.new_dev_enabled = _enabled(get("SOCIALAI_TOPIC_NEW_DEVELOPMENT_ENABLED", "1"))
        self.min_confirmations = _pos_int(
            get("SOCIALAI_TOPIC_MIN_INDEPENDENT_CONFIRMATIONS", 2))
        self.max_history = _pos_int(get("SOCIALAI_TOPIC_MAX_HISTORY", 200))
        self.max_age_days = _pos_int(get("SOCIALAI_TOPIC_MAX_AGE_DAYS", 14))
        root_value = get("SOCIALAI_TOPIC_ROOT") or get("SOCIALAI_ROOT")
        self.root = Path(str(root_value)).expanduser() if root_value else None


def _pos_int(value, default=1):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _bounded_float(value, low, high, default):
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return min(high, max(low, parsed))


def _enabled(value):
    return str(value).strip().lower() not in {"0", "false", "no", "off", "none", ""}


def _ensure_aware(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _coerce_now(now):
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return _ensure_aware(now)
    if isinstance(now, date):
        return datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    if isinstance(now, str):
        parsed = _parse_dt(now)
        if parsed is not None:
            return parsed
    raise TopicDiscoveryError("now must be a datetime, date, ISO string, or None")


def _parse_dt(value):
    """Parse stored dates without assuming one exact serialization."""
    if isinstance(value, datetime):
        return _ensure_aware(value)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        return _ensure_aware(datetime.fromisoformat(text.replace("Z", "+00:00")))
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def normalize_topic(text):
    """Lowercase, strip punctuation/emoji, collapse whitespace.

    ``normalize_topic(None)`` is ``""``.  Stable across restarts; used for
    exact duplicate detection and for the stored ``normalized_topic`` field.
    """
    if text is None:
        return ""
    value = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
    value = value.lower()
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def topic_similarity(a, b):
    """Return ``[0, 1]`` similarity: 0.7*containment + 0.3*Jaccard.

    ``containment`` is the fraction of the smaller token set found in the
    larger one, which makes paraphrases with extra detail (a common pattern
    in the stored research topics) compare as duplicates.  Identical
    normalized strings score exactly ``1.0``; empty input scores ``0.0``.
    """
    na, nb = normalize_topic(a), normalize_topic(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ta, tb = set(na.split()), set(nb.split())
    if not ta or not tb:
        return 0.0
    intersection = ta & tb
    union = ta | tb
    containment = len(intersection) / min(len(ta), len(tb))
    jaccard = len(intersection) / len(union)
    return round(0.7 * containment + 0.3 * jaccard, 6)


def _topic_terms(categories, niche):
    """Word-level terms for a niche (mirrors x_collection.topic_terms)."""
    terms = set()
    for phrase in categories.get(niche, []):
        for word in re.findall(r"[a-z0-9][a-z0-9'-]*", str(phrase).lower()):
            if word not in _STOPWORDS and len(word) >= 2:
                terms.add(word)
    return sorted(terms)


# ---------------------------------------------------------------------------
# Read-only vocabulary loading (no module imports / no side effects)
# ---------------------------------------------------------------------------
def _ast_literal(path, name):
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
        return None
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id == name for t in targets):
                try:
                    return ast.literal_eval(node.value)
                except (ValueError, TypeError, AttributeError):
                    return None
    return None


def _vocab_path(root, filename):
    candidate = root / filename
    if candidate.is_file():
        return candidate
    return PROJECT_ROOT / filename


def _load_vocab(root):
    categories_path = _vocab_path(root, _CATEGORIES_FILE)
    topics_path = _vocab_path(root, _DEFAULT_TOPICS_FILE)
    categories = _ast_literal(categories_path, "CATEGORIES")
    default_topics = _ast_literal(topics_path, "DEFAULT_TOPICS")
    if not isinstance(categories, dict):
        categories = {}
    if not isinstance(default_topics, list):
        default_topics = []
    return categories, default_topics, categories_path, topics_path


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None


def _relative(path, root):
    try:
        return str(Path(path).resolve().relative_to(Path(root).resolve()))
    except (ValueError, OSError):
        return str(path)


# ---------------------------------------------------------------------------
# build_inventory
# ---------------------------------------------------------------------------
def build_inventory(root=None):
    """Return a read-only inventory assembled from all stored topic sources.

    Never writes.  Missing/corrupt files are tolerated and reported through
    ``counts``/``notes``.  ``CATEGORIES``/``DEFAULT_TOPICS`` are read from the
    given root when present, otherwise from the installed project files.
    """
    root = Path(root).expanduser() if root is not None else PROJECT_ROOT
    root = root.resolve()
    categories, default_topics, categories_path, topics_path = _load_vocab(root)

    niches = [str(name) for name in categories.keys()]
    subtopics = {
        str(name): [str(phrase) for phrase in categories[name]]
        for name in categories
    }
    keywords = {str(name): _topic_terms(categories, name) for name in categories}

    related_subjects = []
    for config in default_topics:
        if not isinstance(config, dict):
            continue
        niche = str(config.get("topic", ""))
        for field in ("primary_query", "alternatives"):
            value = config.get(field, [])
            values = [value] if isinstance(value, str) else list(value or [])
            for subject in values:
                if subject:
                    related_subjects.append({
                        "subject": str(subject),
                        "niche": niche,
                        "source": "x_collection.DEFAULT_TOPICS",
                        "field": field,
                    })
        if niche and niche in subtopics:
            for subject in subtopics[niche][:5]:
                related_subjects.append({
                    "subject": subject,
                    "niche": niche,
                    "source": "screen_analyzer.CATEGORIES",
                    "field": "keyword",
                })

    # -- trends ----------------------------------------------------------
    trends_path = root / _TREND_FILE
    trends_raw = _read_json(trends_path)
    trends = []
    if isinstance(trends_raw, dict):
        posts = trends_raw.get("posts", [])
    elif isinstance(trends_raw, list):
        posts = trends_raw
    else:
        posts = []
    for post in posts:
        if not isinstance(post, dict) or not str(post.get("topic", "")).strip():
            continue
        record = dict(post)
        record["source_file"] = _relative(trends_path, root)
        trends.append(record)

    # -- externally discovered fresh topics -----------------------------
    fresh_path = root / _FRESH_TOPICS_FILE
    fresh_raw = _read_json(fresh_path)
    fresh_records = fresh_raw if isinstance(fresh_raw, list) else []
    for record in fresh_records:
        if not isinstance(record, dict) or not str(record.get("topic", "")).strip():
            continue
        item = dict(record)
        item["published"] = item.get("published") or item.get("date_published")
        item["source_file"] = str(fresh_path.relative_to(root))
        item["source_name"] = str(record.get("source") or "fresh_topic_discovery")
        trends.append(item)

    # -- captured candidates --------------------------------------------
    captured_path = root / _CAPTURED_FILE
    captured_raw = _read_json(captured_path)
    captured = []
    if isinstance(captured_raw, list):
        for post in captured_raw:
            if not isinstance(post, dict):
                continue
            record = dict(post)
            record["source_file"] = _relative(captured_path, root)
            record["derived_topic"] = _captured_topic(post)
            captured.append(record)

    # -- research reports ------------------------------------------------
    # A report is eligible only when the captured candidate itself names the
    # exact report path and digest.  Arbitrary files under output/research are
    # not evidence: they may be stale, foreign, or belong to another claim.
    researched = []
    research_dir = root / "output" / "research"
    research_files = sorted(research_dir.glob("research_*.json")) if research_dir.is_dir() else []
    seen_reports = set()
    for bound in captured:
        if not isinstance(bound, dict):
            continue
        candidate_id = bound.get("candidate_id")
        raw_report_path = bound.get("research_report")
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            continue
        if not isinstance(raw_report_path, str) or not raw_report_path.strip():
            continue
        report_path = Path(raw_report_path).expanduser()
        if not report_path.is_absolute():
            report_path = root / report_path
        try:
            report_path = artifact_safety.resolve_within(
                report_path, root, require_regular=True
            )
            report_bytes = artifact_safety.read_bytes_within(
                report_path, root, max_bytes=16 * 1024 * 1024
            )
            report = json.loads(report_bytes.decode("utf-8"))
        except (OSError, UnicodeError, ValueError, TypeError,
                json.JSONDecodeError, artifact_safety.ArtifactPathError):
            continue
        if not isinstance(report, dict):
            continue
        report_digest = hashlib.sha256(report_bytes).hexdigest()
        if bound.get("research_report_sha256") != report_digest:
            continue
        try:
            expected_claim_digest = candidate_store.candidate_claim_sha256(bound)
        except (TypeError, ValueError):
            continue
        if bound.get("candidate_claim_sha256") != expected_claim_digest:
            continue
        if report.get("candidate_id") != candidate_id:
            continue
        if report.get("candidate_claim_sha256") != expected_claim_digest:
            continue
        if bound.get("research_candidate_id") != candidate_id:
            continue
        if report_path in seen_reports:
            continue
        seen_reports.add(report_path)

        topic = report.get("topic")
        if not topic and isinstance(report.get("report"), dict):
            topic = report["report"].get("topic")
        if not topic:
            continue
        sources = report.get("sources", [])
        source_urls = []
        if isinstance(sources, list):
            for source in sources:
                if isinstance(source, dict) and source.get("url"):
                    source_urls.append(str(source["url"]))
                elif isinstance(source, str):
                    source_urls.append(source)
        report_body = report.get("report")
        report_body = report_body if isinstance(report_body, dict) else {}
        evidence = bound.get("evidence_verification")
        evidence = deepcopy(evidence) if isinstance(evidence, dict) else {}
        # Keep the full source records plus the exact claim/report/evidence
        # bindings so the executable verifier can recompute the gate rather
        # than trusting a locally mirrored approximation.
        researched.append({
            "topic": str(topic),
            "status": str(report.get("status", "")),
            "research_completed_at": report.get("research_completed_at"),
            "candidate_id": candidate_id,
            "candidate_claim_sha256": expected_claim_digest,
            "research_report_sha256": report_digest,
            "evidence_verification": evidence,
            "evidence_verdict": bound.get("evidence_verdict"),
            "sources": [dict(s) for s in sources if isinstance(s, dict)]
                       if isinstance(sources, list) else [],
            "sources_count": len(source_urls),
            "source_urls": source_urls,
            "summary": report_body.get("summary"),
            "source_file": _relative(report_path, root),
        })

    # -- published topics ------------------------------------------------
    published = []
    posts_dir = root / _POSTS_DIR
    if posts_dir.is_dir():
        for path in sorted(posts_dir.glob("*.txt")):
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                if line.lower().startswith("topic:"):
                    topic = line.split(":", 1)[1].strip()
                    if topic:
                        published.append({
                            "topic": topic,
                            "source_file": _relative(path, root),
                            "published_at": None,
                        })
                    break
    publishing_raw = _read_json(root / _PUBLISHING_FILE)
    if isinstance(publishing_raw, list):
        for entry in publishing_raw:
            if isinstance(entry, dict) and entry.get("topic"):
                published.append({
                    "topic": str(entry["topic"]),
                    "source_file": _PUBLISHING_FILE,
                    "published_at": entry.get("attempt_at"),
                })
    # NOTE: previously *selected* topics are deliberately NOT added here.
    # Cooldown/repetition limits in the persistent state govern when a stored
    # topic may be chosen again; ``published`` only means already-published
    # content, which is excluded unconditionally.

    phrases = []
    for topic in ([r.get("topic") for r in trends]
                  + [r.get("topic") for r in researched]
                  + [r.get("derived_topic") for r in captured]
                  + [r.get("topic") for r in published]):
        if topic and str(topic).strip() and str(topic) not in phrases:
            phrases.append(str(topic))
    for niche in niches:
        for phrase in subtopics[niche]:
            if phrase not in phrases:
                phrases.append(phrase)

    counts = {
        "niches": len(niches),
        "subtopics": sum(len(v) for v in subtopics.values()),
        "related_subjects": len(related_subjects),
        "phrases": len(phrases),
        "keywords": sum(len(v) for v in keywords.values()),
        "trends": len(trends),
        "researched": len(researched),
        "captured": len(captured),
        "published": len(published),
    }
    notes = []
    if not trends and not trends_path.is_file():
        notes.append("No trend file at %s" % _TREND_FILE)
    if not researched and not research_files:
        notes.append("No research reports found.")
    if not captured and not captured_path.is_file():
        notes.append("No captured candidate file at %s" % _CAPTURED_FILE)

    return {
        "root": str(root),
        "niches": niches,
        "subtopics": subtopics,
        "related_subjects": related_subjects,
        "phrases": phrases,
        "keywords": keywords,
        "trends": trends,
        "researched": researched,
        "captured": captured,
        "published": published,
        "counts": counts,
        "source_files": {
            "categories": str(categories_path),
            "default_topics": str(topics_path),
            "trends": str(trends_path),
            "captured": str(captured_path),
            "posts_dir": str(posts_dir),
            "publishing": str(root / _PUBLISHING_FILE),
        },
        "notes": notes,
    }


def _captured_topic(post):
    """Derive a concise topic phrase from a captured post's stored text."""
    text = str(post.get("text", "") or "")
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        terms = post.get("matched_terms", []) or []
        if terms:
            return " ".join(str(t) for t in terms)
        for category in (post.get("categories") or {}):
            return str(category)
        return ""
    parts = re.split(r"(?<=[.!?])\s+", text)
    topic = parts[0].strip()
    if len(topic) > 140:
        topic = topic[:137].rstrip() + "..."
    return topic


# ---------------------------------------------------------------------------
# Candidate generation, scoring and filtering
# ---------------------------------------------------------------------------
def _infer_niche(topic, inventory):
    """Return ``(niche, matching_keywords)`` using stored vocabulary only."""
    text = normalize_topic(topic)
    tokens = set(text.split())
    best_niche, best_score, best_hits = None, 0, []
    for index, niche in enumerate(inventory.get("niches", [])):
        keywords = set(inventory.get("keywords", {}).get(niche, []))
        hits = sorted(tokens & keywords)
        phrase_hits = sum(1 for kw in keywords if " " in kw and kw in text)
        score = len(hits) + phrase_hits
        if score > best_score:
            best_niche, best_score, best_hits = niche, score, hits
    for niche, hints in _NICHE_HINTS.items():
        if niche not in inventory.get("niches", []):
            continue
        hits = sorted(tokens & hints)
        score = len(hits) * 1.5
        if score > best_score:
            best_niche, best_score, best_hits = niche, score, hits
    if best_niche is None:
        source = str(inventory.get("trends", [{}])[0].get("source", "")) if inventory.get("trends") else ""
        for token, niche in _SOURCE_HINTS:
            if token in source and niche in inventory.get("niches", []):
                return niche, []
    return best_niche, best_hits


def _evidence_check(record, now, config):
    """Return ``(is_fresh_new_development, details, reason_if_not)``.

    A new development is recognized only when the *stored* record carries a
    ``VERIFIED_FOR_CONTENT`` verdict, at least the configured number of
    independent direct confirmations, and a fresh verification/evidence date.
    No claim is fabricated: the candidate text always comes from storage.
    """
    evidence = record.get("evidence_verification") or {}
    if not isinstance(evidence, dict):
        evidence = {}
    verdict = evidence.get("verdict") or record.get("evidence_verdict")
    details = {
        "verdict": verdict,
        "independent_direct_confirmations": evidence.get("independent_direct_confirmations", 0),
        "exact_subject_identified": evidence.get("exact_subject_identified"),
        "source_assessments": evidence.get("source_assessments", []),
        "evidence_date": None,
        "age_days": None,
    }
    if not config.new_dev_enabled:
        return False, details, "New-development detection is disabled."
    if verdict != "VERIFIED_FOR_CONTENT":
        return False, details, "No VERIFIED_FOR_CONTENT evidence in stored record."
    confirmations = evidence.get("independent_direct_confirmations", 0)
    try:
        confirmations = int(confirmations)
    except (TypeError, ValueError):
        confirmations = 0
    if confirmations < config.min_confirmations:
        return False, details, (
            "Only %d independent direct confirmation(s); %d required."
            % (confirmations, config.min_confirmations))
    evidence_date = _parse_dt(evidence.get("verified_at")) or _parse_dt(record.get("captured_at"))
    details["evidence_date"] = evidence_date.isoformat() if evidence_date else None
    if evidence_date is None:
        return False, details, "Evidence has no usable date; not fresh."
    age_days = (now - evidence_date).days
    details["age_days"] = age_days
    if age_days < 0 or age_days > config.fresh_days:
        return False, details, (
            "Evidence dated %s is not fresh (age %d days > %d-day window)."
            % (evidence_date.date().isoformat(), age_days, config.fresh_days))
    return True, details, None


def _make_candidate(topic, *, niche, hits, source, record, date, provenance,
                    kind, new_development=False, evidence=None):
    return {
        "topic": str(topic),
        "normalized": normalize_topic(topic),
        "niche": niche,
        "hits": sorted(set(hits or [])),
        "source": source,
        "record": record,
        "date": date,
        "provenance": provenance,
        "kind": kind,
        "new_development": bool(new_development),
        "evidence": evidence or {},
    }


def _generate_candidates(inventory, config, now):
    """Generate candidates strictly from stored data (no invented claims)."""
    candidates = []
    source_files = inventory.get("source_files", {})

    for record in inventory.get("trends", []):
        if not isinstance(record, dict):
            continue
        topic = str(record.get("topic", "")).strip()
        if not topic:
            continue
        niche, hits = _infer_niche(topic, inventory)
        date = _parse_dt(record.get("published")) or _parse_dt(record.get("collected_at"))
        source_file = record.get("source_file") or source_files.get("trends", _TREND_FILE)
        candidates.append(_make_candidate(
            topic, niche=niche, hits=hits, source="latest_trends.json",
            record=record, date=date, kind="trend",
            provenance={
                "source": "latest_trends.json",
                "source_files": [source_file],
                "record_id": record.get("url") or topic,
                "url": record.get("url"),
                "published": record.get("published"),
                "source_name": record.get("source"),
                "source_rank": record.get("source_rank"),
                "evidence": {"type": "reddit_trend_post"},
                "is_new_development": False,
            },
        ))

    for record in inventory.get("researched", []):
        if not isinstance(record, dict):
            continue
        topic = str(record.get("topic", "")).strip()
        if not topic:
            continue
        niche, hits = _infer_niche(topic, inventory)
        date = _parse_dt(record.get("research_completed_at"))
        source_file = record.get("source_file", "")
        candidates.append(_make_candidate(
            topic, niche=niche, hits=hits, source="research_report",
            record=record, date=date, kind="research",
            provenance={
                "source": "research_report",
                "source_files": [source_file] if source_file else [],
                "record_id": source_file or topic,
                "research_status": record.get("status"),
                "evidence": {
                    "type": "stored_research_report",
                    "sources_count": record.get("sources_count", 0),
                    "source_urls": record.get("source_urls", []),
                },
                "is_new_development": False,
            },
        ))

    for record in inventory.get("captured", []):
        if not isinstance(record, dict):
            continue
        topic = str(record.get("derived_topic") or _captured_topic(record)).strip()
        if not topic:
            continue
        if str(record.get("ai_review_status", "")).upper() == "REJECTED":
            continue  # rejected candidates are not eligible topic evidence
        if str(record.get("content_approval_status", "")).upper() == "BLOCKED":
            continue
        categories = record.get("categories") or {}
        niche = next((str(k) for k in categories
                      if str(k) in inventory.get("niches", [])), None)
        hits = [str(t) for t in (record.get("matched_terms") or [])]
        if niche is None:
            niche, inferred_hits = _infer_niche(topic, inventory)
            hits = list(dict.fromkeys(hits + inferred_hits))
        date = _parse_dt(record.get("captured_at"))
        is_new, evidence, _reason = _evidence_check(record, now, config)
        source_file = record.get("source_file") or source_files.get("captured", _CAPTURED_FILE)
        candidates.append(_make_candidate(
            topic, niche=niche, hits=hits, source="captured_posts.json",
            record=record, date=date, kind="captured",
            new_development=is_new, evidence=evidence,
            provenance={
                "source": "captured_posts.json",
                "source_files": [source_file],
                "record_id": record.get("candidate_id") or topic,
                "candidate_id": record.get("candidate_id"),
                "captured_at": record.get("captured_at"),
                "ai_review_status": record.get("ai_review_status"),
                "research_report": record.get("research_report"),
                "evidence": evidence,
                "is_new_development": is_new,
            },
        ))
    return candidates


# ---------------------------------------------------------------------------
# Pre-selection evidence / binding eligibility filter
# ---------------------------------------------------------------------------
def _host_from_url(url):
    """Normalized hostname from a URL, or None for a malformed/missing URL."""
    from urllib.parse import urlsplit
    try:
        hostname = urlsplit(str(url or "")).hostname
    except (TypeError, ValueError):
        return None
    if not hostname:
        return None
    hostname = hostname.lower().rstrip(".")
    if hostname.startswith("www."):
        hostname = hostname[4:]
    return hostname or None


def _normalized_hostname(value):
    """Return a normalized hostname from a host, URL, or authority."""
    from urllib.parse import urlsplit
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    try:
        parsed = urlsplit(raw if "://" in raw else "//" + raw)
        hostname = parsed.hostname
    except (TypeError, ValueError, UnicodeError):
        return None
    if not hostname:
        return None
    hostname = hostname.lower().rstrip(".")
    try:
        hostname = hostname.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    return hostname or None


def _registrable_domain(value):
    """Return a conservative registrable/publisher domain.

    This mirrors ``research.research_agent.registrable_domain`` without
    importing that module: topic discovery must remain side-effect free.
    """
    hostname = _normalized_hostname(value)
    if not hostname:
        return None
    try:
        ipaddress.ip_address(hostname)
        return hostname
    except ValueError:
        pass

    labels = hostname.split(".")
    if any(not _HOST_LABEL_RE.match(label) for label in labels):
        return None
    if len(labels) <= 2:
        # A bare public suffix has no registrable owner.
        return hostname if len(labels) == 2 else None

    suffix_labels = 1
    suffix2 = ".".join(labels[-2:])
    if suffix2 in _MULTI_LABEL_PUBLIC_SUFFIXES:
        suffix_labels = 2
    elif (
        len(labels[-1]) == 2
        and labels[-2] in _GENERIC_COUNTRY_SECOND_LEVEL_LABELS
    ):
        suffix_labels = 2
    if len(labels) <= suffix_labels:
        return None
    return ".".join(labels[-(suffix_labels + 1):])


def _source_publisher_domain(source):
    """Resolve a source's authoritative publisher identity.

    The effective URL is authoritative.  Explicit publisher metadata is
    never allowed to substitute for the URL host; the executable verifier
    separately rejects metadata that disagrees with the URL.
    """
    if not isinstance(source, dict):
        return None
    url = source.get("url")
    if not isinstance(url, str):
        return None
    return _registrable_domain(url)


def _candidate_publisher_domains(candidate):
    """Return publisher/platform domains excluded by a captured candidate.

    The captured post URL and any exposed original-publisher domain are not
    independent evidence for that same claim.  This is deliberately identical
    to the evidence verifier's exclusion set.
    """
    if not isinstance(candidate, dict):
        return set()
    excluded = set()
    for field in ("publisher_domain", "post_url", "source_url", "url"):
        value = candidate.get(field)
        if not isinstance(value, str) or not value.strip():
            continue
        domain = _registrable_domain(value)
        if domain:
            excluded.add(domain)
    return excluded


def _page_key(source, host):
    """Page identity (host + path) so two spellings of one page count once."""
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(str(source.get("url", "")))
    except (TypeError, ValueError):
        return None
    path = (parts.path or "/").rstrip("/") or "/"
    return (host, path.lower())


def _current_source_date(source, now):
    """Return the parsed CURRENT date, or None for DATE_UNKNOWN/BACKGROUND.

    A source only counts as CURRENT when it carries an explicit, non-future
    publication/update date inside the verifier's CURRENT window.  Stored
    ``freshness`` labels are never trusted, exactly as in ``validate_result``.
    """
    if not isinstance(source, dict):
        return None
    raw = source.get("date_modified") or source.get("date_published")
    parsed = _parse_dt(raw)
    if parsed is None:
        return None
    age_days = (now - parsed).days
    if age_days < 0 or age_days > _CURRENT_SOURCE_DAYS:
        return None
    return parsed


def _new_development_eligible(candidate, now, config):
    """A candidate promoted as a new development needs genuine stored evidence."""
    evidence = candidate.get("evidence") or {}
    if not isinstance(evidence, dict):
        return False, "New-development claim has no usable evidence report."
    if evidence.get("verdict") != "VERIFIED_FOR_CONTENT":
        return False, ("New-development claim lacks a VERIFIED_FOR_CONTENT "
                       "evidence verdict.")
    confirmations = evidence.get("independent_direct_confirmations", 0)
    try:
        confirmations = int(confirmations)
    except (TypeError, ValueError):
        confirmations = 0
    if confirmations < config.min_confirmations:
        return False, ("New-development claim has %d independent confirmation(s); "
                       "%d required." % (confirmations, config.min_confirmations))
    evidence_date = _parse_dt(evidence.get("evidence_date"))
    if evidence_date is None:
        return False, "New-development claim has no fresh evidence date."
    age_days = (now - evidence_date).days
    if age_days < 0 or age_days > config.fresh_days:
        return False, ("New-development evidence dated %s is not fresh "
                       "(age %d days)."
                       % (evidence_date.date().isoformat(), age_days))
    return True, None


def _research_eligible(candidate, now, inventory):
    """Gate an exact digest-bound report with the executable verifier.

    The report must be the one named by the captured candidate, its bytes
    must match the recorded digest, and its claim digest must match both the
    candidate and the stored evidence result.  The evidence result is then
    re-evaluated by ``research.evidence_verifier.validate_result`` so topic
    discovery cannot drift from the content/publishing evidence rules.
    """
    record = candidate.get("record") or {}
    if str(record.get("status", "")).lower() not in {"completed", "complete"}:
        return False, "Research report is not completed."

    candidate_id = record.get("candidate_id")
    if not isinstance(candidate_id, str) or not candidate_id.strip():
        return False, ("Research report has no top-level candidate_id "
                       "(candidate/report binding impossible).")

    captured = inventory.get("captured", []) if isinstance(inventory, dict) else []
    bound = next(
        (
            item for item in captured
            if isinstance(item, dict)
            and str(item.get("candidate_id", "")).strip() == candidate_id.strip()
        ),
        None,
    )
    if bound is None:
        return False, ("Research report candidate_id %r is not bound to any "
                       "stored captured candidate." % candidate_id)

    try:
        expected_claim_digest = candidate_store.candidate_claim_sha256(bound)
    except (TypeError, ValueError):
        return False, "Captured candidate claim cannot be hashed safely."
    if record.get("candidate_claim_sha256") != expected_claim_digest:
        return False, "Research report is not bound to the current claim digest."
    if bound.get("candidate_claim_sha256") != expected_claim_digest:
        return False, "Captured candidate has a stale claim digest."
    report_digest = record.get("research_report_sha256")
    if not isinstance(report_digest, str) or len(report_digest) != 64:
        return False, "Research report has no valid exact-byte digest."

    sources = record.get("sources")
    if not isinstance(sources, list) or not sources:
        return False, "Research report contains no sources."

    evidence = record.get("evidence_verification")
    if not isinstance(evidence, dict) or not evidence:
        return False, "Research report has no stored evidence verification."
    if evidence.get("candidate_claim_sha256") != expected_claim_digest:
        return False, "Evidence verification is not bound to the current claim."
    if evidence.get("research_report_sha256") != report_digest:
        return False, "Evidence verification is bound to different report bytes."
    if record.get("evidence_verdict") != "VERIFIED_FOR_CONTENT":
        return False, "Stored evidence is not VERIFIED_FOR_CONTENT."

    try:
        from research import evidence_verifier

        excluded_publisher_domains = evidence_verifier._candidate_publisher_domains(
            bound
        )
        rechecked = evidence_verifier.validate_result(
            deepcopy(evidence),
            sources,
            today=now.date(),
            excluded_publisher_domains=excluded_publisher_domains,
        )
    except (ImportError, TypeError, ValueError, KeyError, IndexError) as error:
        return False, "Stored evidence cannot be revalidated: %s" % error
    if rechecked.get("verdict") != "VERIFIED_FOR_CONTENT":
        current_count = int(
            rechecked.get("qualifying_current_confirmations", 0) or 0
        )
        independent_count = int(
            rechecked.get("qualifying_independent_confirmations", 0) or 0
        )
        if current_count < 2:
            return False, (
                "Research report requires at least two CURRENT full-page "
                "sources with explicit dates."
            )
        if independent_count < 2:
            return False, (
                "Research report sources do not represent two distinct "
                "host/publisher domains."
            )
        qualifying_pages = set()
        for source in sources:
            host = _host_from_url(source.get("url", ""))
            page = _page_key(source, host) if host else None
            if page:
                qualifying_pages.add(page)
        if len(qualifying_pages) < 2:
            return False, (
                "Research report sources do not represent two distinct pages."
            )
        return False, "Stored evidence no longer meets the verification requirement."

    topic = str(candidate.get("topic", ""))
    report_text = " ".join([
        topic,
        str(record.get("summary") or ""),
    ])
    if _SUPERLATIVE_RE.search(topic) and (
            _UNVERIFIABLE_RE.search(report_text)
            or not _MEASURABLE_RE.search(report_text)):
        return False, ("Unsupported superlative framing without measurable "
                       "comparative evidence.")
    return True, None


def _captured_eligible(candidate, now, config, inventory):
    """Gate captured posts that carry a stored evidence claim.

    Ordinary (unprocessed) posts are plausible stored claims and stay eligible;
    a stored verdict that is not VERIFIED_FOR_CONTENT is rejected outright.
    A new-development promotion must satisfy the genuine-evidence gate.
    """
    record = candidate.get("record") or {}
    evidence = record.get("evidence_verification")
    verdict = record.get("evidence_verdict")
    carries_claim = bool(evidence) or bool(verdict)
    if carries_claim and verdict != "VERIFIED_FOR_CONTENT":
        return False, ("Stored evidence verdict %r is not VERIFIED_FOR_CONTENT."
                       % verdict)
    if carries_claim:
        try:
            expected_claim_digest = candidate_store.candidate_claim_sha256(record)
        except (TypeError, ValueError):
            return False, "Captured candidate claim cannot be hashed safely."
        if record.get("candidate_claim_sha256") != expected_claim_digest:
            return False, "Captured candidate has a stale claim digest."
        if not isinstance(evidence, dict):
            return False, "Stored evidence report is malformed."
        if evidence.get("candidate_claim_sha256") != expected_claim_digest:
            return False, "Stored evidence is not bound to the current claim."
        if (
            record.get("research_report_sha256")
            != evidence.get("research_report_sha256")
        ):
            return False, "Stored evidence is bound to different report bytes."
    if candidate.get("new_development"):
        return _new_development_eligible(candidate, now, config)
    return True, None


# Primary content niches for SocialAI Zero. This list only selects which
# stored CATEGORIES niches may drive topic discovery; it does not replace or
# rewrite user-defined niche data. Override with SOCIALAI_PRIMARY_NICHES.
DEFAULT_PRIMARY_NICHES = (
    "AI & Machine Learning", "Technology News", "Consumer Technology",
    "Software Engineering", "Cybersecurity",
)

# Generic nouns/verbs that appear in both tech and non-tech headlines. They
# must not by themselves establish a technology connection (e.g. an "oil
# project" is not a software project).
_GENERIC_TECH_TOKENS = {
    "project", "projects", "company", "companies", "launch", "launched",
    "announced", "announces", "news", "update", "released", "release",
    "technology", "tech", "industry", "development", "developments",
    "major", "next", "new", "using", "uses", "says", "warns",
}


def _primary_niches(config=None, env=None):
    """Return the configured primary tech/AI niches (generic, not company-specific)."""
    source = env if env is not None else (
        config.env if config is not None and hasattr(config, "env") else os.environ
    )
    raw = source.get("SOCIALAI_PRIMARY_NICHES") if hasattr(source, "get") else None
    if raw:
        names = [part.strip() for part in str(raw).split(",") if part.strip()]
        if names:
            return tuple(names)
    return DEFAULT_PRIMARY_NICHES


def _topic_alignment_eligible(candidate, inventory, config, now):
    """Fail-closed niche/freshness/provenance gate for topic selection.

    Rejects unrelated general news, stale or undated items and topics with
    no technology/AI signal. Uses only the project's stored niche vocabulary
    to detect the signal, never a hardcoded company list.
    """
    niche = candidate.get("niche")
    primary = _primary_niches(config)
    # Use the topic's own tokens, not candidate["hits"] (those are scoped to
    # whichever niche was inferred and can hide a technology connection).
    tokens = set(normalize_topic(candidate.get("topic", "")).split())
    tech_tokens = set()
    for name in primary:
        tech_tokens.update(str(k) for k in inventory.get("keywords", {}).get(name, []))
        tech_tokens.update(str(k) for k in _NICHE_HINTS.get(name, set()))
    tech_hits = sorted((tokens & tech_tokens) - _GENERIC_TECH_TOKENS)

    if niche in primary:
        if not tech_hits:
            return False, (
                "Primary tech/AI niche %r has no supporting keyword evidence"
                % niche
            )
    else:
        # Outside the primary niches (e.g. World News / Science) a topic is
        # only allowed with a SUBSTANTIAL technology connection.
        if len(tech_hits) < 2:
            return False, (
                "Non-primary niche %r lacks substantial technology/AI connection "
                "(%d distinct tech keyword(s)); unrelated general news is rejected"
                % (niche, len(tech_hits))
            )

    date = candidate.get("date")
    if date is None:
        return False, "Topic has no usable publication/collection date"
    try:
        age_days = (now - date).days
    except (TypeError, ValueError):
        return False, "Topic date could not be compared for freshness"
    if age_days < 0:
        return False, "Topic date is in the future"
    if age_days > config.max_age_days:
        return False, (
            "Topic is %d days old (limit %d)" % (age_days, config.max_age_days)
        )

    if candidate.get("kind") == "trend":
        record = candidate.get("record") or {}
        if not str(record.get("url") or "").strip():
            return False, "Trend topic has no source URL provenance"
    return True, None


def _evidence_eligible(candidate, now, config, inventory):
    """Return ``(eligible, reason)`` for every candidate source kind.

    Called uniformly for research reports, trends, captured posts and
    discovered subtopics so no selection path bypasses the evidence gate.
    Plain trend posts and CATEGORIES fallback subtopics make no verification
    claim, so they remain eligible (freshness/cooldown are handled separately);
    any candidate asserting a new development must carry genuine evidence.
    """
    kind = candidate.get("kind")
    if kind == "research":
        return _research_eligible(candidate, now, inventory)
    if kind == "captured":
        return _captured_eligible(candidate, now, config, inventory)
    if candidate.get("new_development"):
        return _new_development_eligible(candidate, now, config)
    return True, None


def _within_cooldown(when, now, config):
    if when is None:
        return False
    return (now - when).days <= config.cooldown_days


def _duplicate_reason(candidate, history, published, now, config):
    """Explain why a candidate must not be selected, or return ``None``."""
    normalized = candidate["normalized"]
    exact_seen = 0
    for entry in history:
        if not isinstance(entry, dict):
            continue
        entry_topic = str(entry.get("topic", ""))
        entry_norm = entry.get("normalized_topic") or normalize_topic(entry_topic)
        entry_date = _parse_dt(entry.get("selected_at"))
        if entry_norm == normalized:
            exact_seen += 1
            if (_within_cooldown(entry_date, now, config)
                    or exact_seen >= config.repetition_limit):
                return "Exact normalized duplicate in selection history (cooldown/repetition limit)."
        elif (entry_topic
              and topic_similarity(candidate["topic"], entry_topic) >= config.similarity_threshold
              and _within_cooldown(entry_date, now, config)):
            return ("Semantic duplicate of stored topic %r within cooldown window."
                    % entry_topic[:80])
    for entry in published:
        if not isinstance(entry, dict):
            continue
        published_topic = str(entry.get("topic", ""))
        if normalize_topic(published_topic) == normalized:
            return "Topic already present in published content; not reselecting it."
    return None


def _freshness(date, now, config):
    if date is None:
        return 0.35
    age_days = (now - date).days
    if age_days < 0:
        return 0.0
    return max(0.0, 1.0 - age_days / float(config.fresh_days * 3))


def _score_candidate(candidate, history, now, config):
    """Compute the six documented score components plus a weighted total."""
    hits = candidate["hits"]
    niche = candidate["niche"]
    relevance = min(1.0, 0.2 + 0.12 * len(hits))
    freshness = _freshness(candidate["date"], now, config)
    if candidate["kind"] == "trend":
        rank = candidate["record"].get("source_rank", 5)
        try:
            rank = int(rank)
        except (TypeError, ValueError):
            rank = 5
        interest = 0.9 if rank <= 3 else 0.6
    elif candidate["kind"] == "research":
        sources = int(candidate["record"].get("sources_count", 0) or 0)
        interest = min(1.0, 0.7 + 0.1 * min(3, sources))
    else:
        evidence = candidate["evidence"]
        confirmations = evidence.get("independent_direct_confirmations", 0) or 0
        try:
            confirmations = int(confirmations)
        except (TypeError, ValueError):
            confirmations = 0
        interest = min(1.0, 0.55 + 0.1 * min(3, confirmations))

    audience = min(1.0, 0.45 + 0.08 * len(hits) + (0.15 if niche else 0.0))

    last_niche = None
    for entry in reversed(history):
        if isinstance(entry, dict) and entry.get("niche"):
            last_niche = entry.get("niche")
            break
    diversity = 1.0 if (niche and niche != last_niche) else (0.8 if last_niche is None else 0.2)

    niche_counts = Counter(
        entry.get("niche") for entry in history if isinstance(entry, dict)
    )
    niche_total = niche_counts.get(niche, 0)
    coverage = 1.0 if not history else (1.0 - niche_total / float(len(history)))

    total = (
        0.28 * relevance + 0.20 * freshness + 0.18 * interest
        + 0.12 * audience + 0.10 * diversity + 0.12 * coverage
    )
    if candidate["new_development"]:
        total += 0.30
    if candidate["kind"] == "research" and str(
            candidate["record"].get("status", "")).lower() in {"completed", "complete"}:
        total += 0.08
    scores = {
        "relevance": round(relevance, 4),
        "freshness": round(freshness, 4),
        "interest": round(interest, 4),
        "audience": round(audience, 4),
        "diversity": round(diversity, 4),
        "coverage": round(coverage, 4),
        "total": round(min(1.0, total), 4),
    }
    return scores


def _search_query(topic, inventory=None, niche=None):
    """Build a deterministic X search query for the chosen topic."""
    clean = re.sub(r"\s+", " ", str(topic).replace('"', " ")).strip()
    words = clean.split()[:14]
    phrase = " ".join(words).strip() or clean[:60]
    query = '"%s"' % phrase
    if niche and inventory:
        for related in inventory.get("related_subjects", []):
            if related.get("niche") == niche and related.get("field") == "primary_query":
                query += ' OR "%s"' % str(related["subject"]).replace('"', " ")
                break
    return query + " -filter:retweets"


def _discover_subtopics(inventory, history, now, config, published=None):
    """Discover related subtopics from CATEGORIES after stored exhaustion."""
    if not config.discovery_enabled:
        return []
    niches = [n for n in inventory.get("niches", [])
              if n in _primary_niches(config)]
    if not niches:
        return []
    used = {normalize_topic(entry.get("topic")) for entry in history
            if isinstance(entry, dict)}
    published = published or []
    used.update(normalize_topic(topic) for topic in published)
    niche_counts = Counter(
        entry.get("niche") for entry in history if isinstance(entry, dict)
    )
    last_niche = None
    for entry in reversed(history):
        if isinstance(entry, dict) and entry.get("niche"):
            last_niche = entry.get("niche")
            break
    source_files = inventory.get("source_files", {})
    discovered = []
    for niche in niches:
        phrases = list(inventory.get("subtopics", {}).get(niche, []))
        for related in inventory.get("related_subjects", []):
            if related.get("niche") == niche:
                phrases.append(related.get("subject"))
        coverage = 1.0 if not history else (
            1.0 - niche_counts.get(niche, 0) / float(len(history)))
        for index, phrase in enumerate(phrases):
            phrase = str(phrase).strip()
            if not phrase or len(phrase) < 4:
                continue
            normalized = normalize_topic(phrase)
            # A bare niche label is a category, not a fresh development.
            if normalized in {normalize_topic(n) for n in inventory.get("niches", [])}:
                continue
            if normalized in used:
                continue
            if any(topic_similarity(phrase, str(entry.get("topic", ""))) >= config.similarity_threshold
                   for entry in history if isinstance(entry, dict)):
                continue
            if any(
                topic_similarity(phrase, str(pub)) >= config.similarity_threshold
                for pub in published
            ):
                continue
            rotation = 0.4 if (last_niche and niche == last_niche) else 0.0
            score = coverage - rotation - 0.001 * index
            discovered.append({
                "topic": phrase,
                "normalized": normalized,
                "niche": niche,
                "hits": [t for t in normalized.split() if len(t) > 2],
                "source": "categories_discovery",
                "kind": "discovered",
                "date": now,
                "score": score,
                "provenance": {
                    "source": "categories_discovery",
                    "source_files": [
                        source_files.get("categories", _CATEGORIES_FILE),
                        source_files.get("default_topics", _DEFAULT_TOPICS_FILE),
                    ],
                    "record_id": "%s::%s" % (niche, phrase),
                    "niche": niche,
                    "evidence": {
                        "type": "established_niche_vocabulary",
                        "stored_candidates_exhausted": True,
                    },
                    "is_new_development": False,
                },
            })
    discovered.sort(key=lambda item: (-item["score"], item["topic"]))
    return discovered[:5]


# ---------------------------------------------------------------------------
# Persistent state (atomic writes + backup + interrupted recovery)
# ---------------------------------------------------------------------------
def _empty_state(now):
    return {
        "version": STATE_VERSION,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
        "last_selected_at": None,
        "last_niche": None,
        "niche_index": 0,
        "history": [],
        "pending": None,
        "last_result": None,
        "errors": [],
    }


def _normalize_state(data, now, config):
    if not isinstance(data, dict):
        return _empty_state(now)
    state = _empty_state(now)
    for key in state:
        if key in data:
            state[key] = data[key]
    state["version"] = STATE_VERSION
    history = []
    for entry in data.get("history", []) or []:
        if isinstance(entry, dict) and entry.get("topic"):
            entry = dict(entry)
            entry.setdefault("normalized_topic", normalize_topic(entry.get("topic")))
            history.append(entry)
    state["history"] = history[-config.max_history:]
    state["errors"] = list(data.get("errors", []) or [])
    return state


def _load_state(path, now, config):
    """Return ``(state, recovery_notes)``; never raises on corrupt JSON."""
    notes = []
    candidates = [path, path.with_name(path.name + ".bak")]
    for index, candidate in enumerate(candidates):
        if not candidate.is_file():
            continue
        raw = _read_json(candidate)
        if raw is None:
            notes.append("Could not parse state file %s; trying recovery." % candidate.name)
            continue
        state = _normalize_state(raw, now, config)
        if index == 1:
            notes.append("Recovered discovery state from backup %s." % candidate.name)
        return state, notes
    if path.exists() or candidates[1].exists():
        notes.append("Corrupt discovery state; started a fresh state safely.")
    return _empty_state(now), notes


def _write_state(path, state):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(state, indent=2, ensure_ascii=False, sort_keys=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(raw, encoding="utf-8")
        if path.is_file():
            try:
                shutil.copyfile(path, path.with_name(path.name + ".bak"))
            except OSError:
                pass  # a missing backup is acceptable; the tmp write is atomic
        os.replace(str(tmp), str(path))
    except (OSError, TypeError, ValueError) as exc:
        raise TopicDiscoveryError("Could not persist topic discovery state: %s" % exc)


def _derive_root(state_path, config):
    if config.root is not None:
        return config.root
    resolved = Path(state_path).resolve()
    if resolved.parent.name == "trends" and resolved.parent.parent.name == "output":
        return resolved.parent.parent.parent
    return Path.cwd()


def _record(candidate, *, status, now, reasoning, scores, inventory, config,
            recovered=False, extra=None):
    provenance = json.loads(json.dumps(candidate["provenance"]))  # deep JSON-safe copy
    result = {
        "topic": candidate["topic"],
        "normalized_topic": candidate["normalized"],
        "status": status,
        "niche": candidate["niche"],
        "source": candidate["source"],
        "selected_at": now.isoformat(),
        "search_query": _search_query(candidate["topic"], inventory, candidate["niche"]),
        "provenance": provenance,
        "reasoning": list(reasoning),
        "scores": scores,
        "recovered": bool(recovered),
        "cooldown_days": config.cooldown_days,
        "repetition_limit": config.repetition_limit,
    }
    if extra:
        result.update(extra)
    return result


def _commit(path, state, result, config):
    original = dict(state)
    # Two-phase durable commit: persist the pending decision first (without
    # adding it to history) so an interruption before the final write can be
    # recovered deterministically instead of re-selecting a different topic.
    pending_state = dict(original)
    pending_state["pending"] = dict(result)
    pending_state["updated_at"] = result["selected_at"]
    _write_state(path, pending_state)

    state = dict(original)
    state["history"] = list(state.get("history", [])) + [result]
    state["history"] = state["history"][-config.max_history:]
    state["last_selected_at"] = result["selected_at"]
    state["last_niche"] = result.get("niche")
    try:
        state["niche_index"] = int(state.get("niche_index", 0)) + 1
    except (TypeError, ValueError):
        state["niche_index"] = 1
    state["pending"] = None
    state["last_result"] = result
    state["updated_at"] = result["selected_at"]
    state["errors"] = list(state.get("errors", []))[-20:]
    _write_state(path, state)
    return state


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------
def select_topic(state_path=None, *, now=None, env=None, inventory=None):
    """Select one evidence-grounded topic and persist the decision.

    Parameters
    ----------
    state_path:
        Persistent JSON state file.  Defaults to
        ``output/trends/topic_discovery_state.json`` under the resolved root.
    now:
        Injected clock (datetime/date/ISO string).  Defaults to UTC "now".
    env:
        Optional mapping of ``SOCIALAI_TOPIC_*`` overrides; ``None`` uses
        ``os.environ``.  Recognized keys: ``COOLDOWN_DAYS``,
        ``REPICITION_LIMIT`` (also ``REPETITION_LIMIT``),
        ``SIMILARITY_THRESHOLD``, ``FRESH_DAYS``, ``DISCOVERY_ENABLED``,
        ``NEW_DEVELOPMENT_ENABLED``, ``MIN_INDEPENDENT_CONFIRMATIONS``,
        ``MAX_HISTORY``, ``ROOT``.
    inventory:
        Optional pre-built inventory (see :func:`build_inventory`); injected
        mainly for tests.  When omitted it is rebuilt from stored data.

    Returns
    -------
    dict with at least ``status``, ``topic``, ``selected_at``, ``search_query``,
    ``provenance``, ``reasoning`` and ``scores``.  ``status`` is always one of
    :data:`VALID_STATUSES`.
    """
    config = _Config(env)
    current = _coerce_now(now)
    if state_path is None:
        state_path = _derive_root(PROJECT_ROOT / DEFAULT_STATE_REL, config) / DEFAULT_STATE_REL
    path = Path(state_path).expanduser()
    if path.is_dir():
        raise TopicDiscoveryError("state_path must be a file, not a directory: %s" % path)
    if inventory is not None and not isinstance(inventory, dict):
        raise TopicDiscoveryError("inventory must be a dict or None")

    state, recovery_notes = _load_state(path, current, config)
    reasoning = list(recovery_notes)

    # Interrupted-run recovery: finish a selection that was started but never
    # committed, instead of silently re-selecting it or losing the decision.
    pending = state.get("pending")
    if isinstance(pending, dict) and pending.get("topic"):
        normalized_pending = pending.get("normalized_topic") or normalize_topic(pending.get("topic"))
        already = any(
            isinstance(item, dict)
            and (item.get("normalized_topic") or normalize_topic(item.get("topic", "")))
            == normalized_pending
            for item in state.get("history", [])
        )
        if not already:
            recovered_record = dict(pending)
            recovered_record["recovered"] = True
            recovered_record["reasoning"] = list(pending.get("reasoning", [])) + [
                "Recovered an interrupted selection from persistent state; "
                "it was committed deterministically without re-selecting.",
            ]
            recovered_record.setdefault("status", "SELECTED")
            recovered_record.setdefault("search_query", _search_query(pending["topic"]))
            _commit(path, state, recovered_record, config)
            return recovered_record

    history = state.get("history", [])
    if inventory is None:
        inventory = build_inventory(_derive_root(path, config))
    published = inventory.get("published", [])

    candidates = _generate_candidates(inventory, config, current)
    reasoning.append(
        "Generated %d candidate(s) strictly from stored trends, captured posts "
        "and research reports; no manual input or invented trend claim."
        % len(candidates))

    eligible = []
    blocked_reasons = []
    evidence_blocked = []
    alignment_blocked = []
    for candidate in candidates:
        reason = _duplicate_reason(candidate, history, published, current, config)
        if reason:
            blocked_reasons.append("%s -> %s" % (candidate["topic"][:60], reason))
            continue
        # Pre-selection evidence/binding gate. A candidate that could never
        # satisfy validate_result()/validate_evidence_for_candidate() is
        # skipped here and we CONTINUE to the next candidate instead of
        # committing it. This applies to every candidate source kind.
        ok, evidence_reason = _evidence_eligible(candidate, current, config, inventory)
        if not ok:
            blocked_reasons.append(
                "%s -> evidence gate: %s" % (candidate["topic"][:60], evidence_reason))
            evidence_blocked.append(evidence_reason)
            reasoning.append(
                "Evidence/binding gate rejected %s topic %r: %s"
                % (candidate["source"], candidate["topic"][:70], evidence_reason))
            continue
        # Niche alignment + freshness/provenance gate. The main niche is
        # technology, AI and latest tech news; unrelated general news is
        # rejected before selection rather than researched by accident.
        aligned, align_reason = _topic_alignment_eligible(
            candidate, inventory, config, current
        )
        if not aligned:
            alignment_blocked.append(align_reason)
            blocked_reasons.append(
                "%s -> niche/freshness gate: %s"
                % (candidate["topic"][:60], align_reason))
            reasoning.append(
                "Niche/freshness gate rejected %s topic %r: %s"
                % (candidate["source"], candidate["topic"][:70], align_reason))
            continue
        if candidate["new_development"]:
            verdict = candidate["evidence"].get("verdict")
            confirmations = candidate["evidence"].get("independent_direct_confirmations", 0)
            reasoning.append(
                "New development recognized from stored evidence: verdict=%s, "
                "%s independent confirmation(s), evidence date=%s (fresh)."
                % (verdict, confirmations, candidate["evidence"].get("evidence_date")))
        elif candidate["kind"] == "captured" and "VERIFIED_FOR_CONTENT" in str(
                candidate["record"].get("evidence_verdict", "")):
            _is_new, _details, why_not = _evidence_check(
                candidate["record"], current, config)
            if why_not:
                reasoning.append("Stored verification present but %s" % why_not)
        scores = _score_candidate(candidate, history, current, config)
        eligible.append((candidate, scores))

    # Hard rotation preference: when a candidate from a different niche
    # exists, never immediately repeat the last niche.
    last_niche = state.get("last_niche")
    if last_niche:
        rotated = [item for item in eligible if item[0]["niche"] != last_niche]
        if rotated:
            eligible = rotated

    # Discovery from the established niche vocabulary once stored candidates
    # are exhausted (used, blocked, or absent).
    if not eligible:
        discovered = _discover_subtopics(
            inventory, history, current, config, inventory.get("published", [])
        )
        # The gate applies to discovered subtopics too: a fallback item that
        # asserts a new development without genuine fresh evidence is rejected.
        checked_discovered = []
        for item in discovered:
            ok, why = _evidence_eligible(item, current, config, inventory)
            if not ok:
                evidence_blocked.append(why)
                reasoning.append(
                    "Evidence/binding gate rejected discovered topic %r: %s"
                    % (item["topic"][:70], why))
                continue
            aligned, align_reason = _topic_alignment_eligible(
                item, inventory, config, current
            )
            if not aligned:
                alignment_blocked.append(align_reason)
                reasoning.append(
                    "Niche/freshness gate rejected discovered topic %r: %s"
                    % (item["topic"][:70], align_reason))
                continue
            checked_discovered.append(item)
        discovered = checked_discovered
        if discovered:
            item = discovered[0]
            scores = {
                "relevance": 0.75, "freshness": 1.0, "interest": 0.6,
                "audience": 0.65, "diversity": 1.0,
                "coverage": round(max(0.0, min(1.0, item["score"])), 4),
                "total": round(0.8 + max(0.0, item["score"]) * 0.1, 4),
            }
            reasoning.append(
                "Stored candidates exhausted; discovered related subtopic %r "
                "from CATEGORIES/DEFAULT_TOPICS for niche %s."
                % (item["topic"][:70], item["niche"]))
            result = _record(
                item, status="DISCOVERED", now=current, reasoning=reasoning,
                scores=scores, inventory=inventory, config=config,
                extra={"stored_candidates_exhausted": True},
            )
            _commit(path, state, result, config)
            return result

        # Evidence-ineligible candidates are not a cooldown situation: no topic
        # could qualify, so the terminal outcome is NO_ELIGIBLE_TOPIC. A topic
        # blocked purely by cooldown/repetition keeps the historical COOLDOWN
        # outcome for backward compatibility.
        if evidence_blocked or alignment_blocked:
            status = "NO_ELIGIBLE_TOPIC"
        else:
            status = "COOLDOWN" if candidates else "NO_ELIGIBLE_TOPIC"
        reasoning.append(
            "No eligible topic: %d stored candidate(s) filtered (%d by the "
            "evidence/binding gate), discovery %s."
            % (len(candidates), len(evidence_blocked),
               "disabled" if not config.discovery_enabled else "empty"))
        for blocked in blocked_reasons:
            reasoning.append("Blocked candidate: %s" % blocked)
        result = {
            "topic": None,
            "normalized_topic": "",
            "status": status,
            "selected_at": current.isoformat(),
            "search_query": "",
            "provenance": {"source": "none", "source_files": [], "record_id": None,
                           "evidence": {"blocked_candidates": blocked_reasons}},
            "reasoning": reasoning,
            "scores": {},
            "recovered": bool(recovery_notes),
            "blocked_candidates": blocked_reasons,
        }
        # Terminal non-selection results intentionally do not overwrite state.
        return result

    eligible.sort(key=lambda item: (-item[1]["total"], item[0]["topic"]))
    candidate, scores = eligible[0]

    if candidate["new_development"]:
        status = "DISCOVERED"
    elif candidate["kind"] == "research" and str(
            candidate["record"].get("status", "")).lower() in {"completed", "complete"}:
        status = "RESEARCHED"
    else:
        status = "SELECTED"

    reasoning.append(
        "Selected %r from %s (niche=%s): relevance=%.2f freshness=%.2f "
        "interest=%.2f audience=%.2f diversity=%.2f coverage=%.2f."
        % (candidate["topic"][:70], candidate["source"], candidate["niche"],
           scores["relevance"], scores["freshness"], scores["interest"],
           scores["audience"], scores["diversity"], scores["coverage"]))
    reasoning.append(
        "No normalized or semantic duplicate of this topic is active inside "
        "the %d-day cooldown / %d-selection repetition limit."
        % (config.cooldown_days, config.repetition_limit))
    if last_niche and candidate["niche"] != last_niche:
        reasoning.append(
            "Rotated niche from %s to %s to avoid consecutive repetition."
            % (last_niche, candidate["niche"]))

    result = _record(
        candidate, status=status, now=current, reasoning=reasoning,
        scores=scores, inventory=inventory, config=config,
        extra={"stored_candidates_exhausted": False},
    )
    _commit(path, state, result, config)
    return result
