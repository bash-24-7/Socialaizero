import hashlib
import ipaddress
import json
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import artifact_safety
from ai.gemini_client import ask_gemini
from research import safe_fetch
from research.web_search import is_relevant, search_web, read_page
from secrets_loader import get_secret

BASE_DIR = Path.home() / "SocialAI-Zero"
# Retained for compatibility with isolated-test path redirection. Credential
# resolution itself is owned by :mod:`secrets_loader`.
ENV_FILE = BASE_DIR / ".env"
SYSTEM_FILE = BASE_DIR / "research" / "research_system.txt"
OUTPUT_DIR = BASE_DIR / "output" / "research"

RESEARCH_TEMPERATURE = 0.3

MAX_PAGES = 6
MAX_TEXT_PER_PAGE = 1800
VERIFIED_FACT_HEADING = "VERIFIED FACTS:"
# Machine-readable section of the research report: one JSON object per
# line, each carrying the fact, the source index it was read from, and
# the exact supporting quote copied from that source.
SOURCE_FACTS_HEADING = "SOURCE FACTS:"
_REPORT_HEADING_RE = re.compile(r"^[A-Za-z][A-Za-z0-9 ()/-]{0,40}:\s*$")
_FACT_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
_FACT_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*")
_FACT_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
    "into", "is", "it", "of", "on", "or", "that", "the", "their", "this",
    "to", "was", "were", "with",
}

# A compact, dependency-free public-suffix approximation.  It covers the
# common multi-label suffixes used by publishers while deliberately grouping
# conservatively: treating an uncommon suffix as public may reject otherwise
# usable evidence, but it cannot turn two pages from one publisher into two
# independent confirmations.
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


def _normalized_hostname(value):
    """Return a normalized DNS hostname from a host, URL, or authority."""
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


def registrable_domain(value):
    """Return a conservative registrable/publisher domain.

    Explicit publisher provenance may be a URL or hostname.  When it is not
    supplied, callers can pass a page URL and this helper derives the host.
    Multi-label public suffixes are handled with a compact built-in set and
    common country-code second-level labels, avoiding a heavyweight PSL
    dependency.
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
        # A bare public suffix has no registrable owner.  Treat a normal
        # two-label hostname (example.com) as its own registrable domain.
        return hostname if len(labels) == 2 else None

    suffix_labels = 1
    suffix2 = ".".join(labels[-2:])
    if suffix2 in _MULTI_LABEL_PUBLIC_SUFFIXES:
        suffix_labels = 2
    elif (
        len(labels[-1]) == 2
        and labels[-2] in _GENERIC_COUNTRY_SECOND_LEVEL_LABELS
    ):
        # Conservatively recognize common two-label suffixes under country
        # code TLDs even when that particular ccTLD is not in the compact set.
        suffix_labels = 2

    if len(labels) <= suffix_labels:
        return None
    return ".".join(labels[-(suffix_labels + 1):])


def sha256_file(path):
    """Return the SHA-256 digest of the exact bytes in ``path``."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_evidence_text(value):
    """Return one whitespace-normalized, case-folded evidence string."""
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def source_readable_text(source):
    """Return the normalized readable text of one research source.

    The readable page text is authoritative.  Titles are included because a
    publisher headline is itself part of the quoted evidence.
    """
    if not isinstance(source, dict):
        return ""
    parts = []
    for key in ("page_text", "text", "content", "title"):
        value = source.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value)
    return normalize_evidence_text(" ".join(parts))


def _first_text(mapping, keys):
    """Return the first non-empty string value among ``keys``."""
    if not isinstance(mapping, dict):
        return ""
    for key in keys:
        value = mapping.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


# Accepted key spellings for one source-anchored fact.  The research report
# and the evidence verifier read the same structure.
FACT_STATEMENT_KEYS = ("fact", "statement", "text", "claim")
FACT_QUOTE_KEYS = ("supporting_quote", "quote", "evidence_quote")


def fact_numbers_supported_by_quote(statement, quote):
    """Return whether every number in the statement appears in the quote.

    A supporting quote must actually support the statement it is attached to.
    Comparing the numeric tokens keeps that check deterministic: a statement
    may not introduce a figure (a percentage, a count, a date) that the exact
    quote does not contain.  Statements without numbers are unaffected.
    """
    statement_numbers = _fact_numbers(statement)
    if not statement_numbers:
        return True
    quote_numbers = _fact_numbers(quote)
    return statement_numbers.issubset(quote_numbers)


def source_anchored_fact_fields(entry):
    """Return the statement, quote, and source index of one fact entry.

    ``(None, None, None)`` is returned for an entry that is not a fact
    object or that is missing a usable part.
    """
    if not isinstance(entry, dict):
        return None, None, None

    statement = _first_text(entry, FACT_STATEMENT_KEYS)
    quote = _first_text(entry, FACT_QUOTE_KEYS)
    number = entry.get("source_number", entry.get("source_index"))
    if isinstance(number, bool) or not isinstance(number, int):
        number = None

    return statement or None, quote or None, number


def resolve_research_report_path(path, base_dir=None):
    """Resolve one research-report path to a safe, readable location.

    Relative paths are resolved under the project ``BASE_DIR`` and must stay
    inside it: parent traversal ("..") and symlinked components are rejected
    by :func:`artifact_safety.resolve_within`.  Absolute paths are honoured
    as given (a report may live in an isolated audit directory) but must not
    be a symlink.

    Raises ``ValueError`` when the path is missing, empty, or not allowed.
    """
    if isinstance(path, Path):
        raw = path
    elif isinstance(path, str):
        raw = Path(path.strip())
    else:
        raise ValueError("Research report path must be a string.")

    if not str(raw).strip():
        raise ValueError("Research report path is empty.")

    base = Path(base_dir).expanduser() if base_dir is not None else BASE_DIR
    if not raw.is_absolute():
        try:
            return artifact_safety.resolve_within(base / raw, base)
        except artifact_safety.ArtifactPathError as error:
            raise ValueError(
                "Research report path is outside the project directory: "
                f"{path}"
            ) from error

    resolved = Path(os.path.abspath(str(raw)))
    if resolved.is_symlink():
        raise ValueError(f"Research report path is a symlink: {path}")
    return resolved


def extract_source_facts(summary):
    """Read the machine-readable facts listed under ``SOURCE FACTS:``.

    Each line of the section is one JSON object.  Malformed lines are
    ignored: they can never become verified facts.
    """
    if not isinstance(summary, str):
        return []

    heading_re = re.compile(
        rf"^{re.escape(SOURCE_FACTS_HEADING)}\s*$", re.IGNORECASE
    )
    facts = []
    in_section = False

    for raw_line in summary.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if heading_re.match(line):
            in_section = True
            continue
        if not in_section:
            continue
        if _REPORT_HEADING_RE.match(line):
            break
        if not line.startswith("{"):
            continue
        try:
            parsed = json.loads(line)
        except (TypeError, ValueError):
            continue
        if isinstance(parsed, dict):
            facts.append(parsed)

    return facts


def build_source_anchored_facts(facts, sources, claim_text=None):
    """Return only facts backed by an exact quote in the cited source.

    A fact is accepted only when it names a source index, carries an exact
    supporting quote, and that quote occurs verbatim (after whitespace and
    case normalization) in the cited source's readable text.  A fact that
    merely repeats the captured claim is rejected: the captured post is a
    claim, never independent evidence.

    Every accepted fact keeps its provenance: the source index, the URL, the
    publisher domain, and the source title.
    """
    if not isinstance(facts, list) or not isinstance(sources, list):
        return []

    normalized_claim = normalize_evidence_text(claim_text)
    anchored = []
    seen = set()

    for raw_fact in facts:
        if not isinstance(raw_fact, dict):
            continue

        statement, quote, number = source_anchored_fact_fields(raw_fact)

        if not statement or not quote or number is None:
            continue
        if number < 1 or number > len(sources):
            continue

        source = sources[number - 1]
        if not isinstance(source, dict):
            continue

        normalized_quote = normalize_evidence_text(quote)
        if not normalized_quote:
            continue
        if normalized_quote not in source_readable_text(source):
            continue
        if not fact_numbers_supported_by_quote(statement, quote):
            # The quote does not support the numbers the statement asserts.
            continue

        normalized_statement = normalize_evidence_text(statement)
        if not normalized_statement:
            continue
        if normalized_claim and normalized_statement in normalized_claim:
            # The captured claim is not independent evidence.
            continue

        key = (normalized_statement, number)
        if key in seen:
            continue
        seen.add(key)

        anchored.append({
            "fact": statement,
            "supporting_quote": quote,
            "source_number": number,
            "source_url": source.get("url"),
            "publisher_domain": source.get("publisher_domain"),
            "source_title": source.get("title"),
        })

    return anchored


def _fact_numbers(text):
    """Normalize numeric tokens so 1,000 and 1000 compare equal."""
    return {
        match.replace(",", "")
        for match in _FACT_NUMBER_RE.findall(text or "")
    }


def _fact_words(text):
    return {
        word.lower()
        for word in _FACT_WORD_RE.findall(text or "")
        if len(word) > 2 and word.lower() not in _FACT_STOPWORDS
    }


def filter_verified_facts_against_sources(facts, sources):
    """Keep only facts that the collected source evidence supports.

    This helper is a *heuristic filter* for untrusted text such as
    LLM-written strategy facts.  It is not a verification step and it never
    produces source-anchored evidence: a fact that merely shares numbers or
    keywords with the collected pages is not a verified fact.

    A structured fact that carries its own source index and quote is checked
    strictly instead: the quote must occur verbatim in the cited source.
    """
    if not isinstance(facts, list) or not isinstance(sources, list):
        return []

    evidence_parts = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        for key in ("page_text", "title", "date_published"):
            value = source.get(key)
            if isinstance(value, str) and value:
                evidence_parts.append(value)
    evidence = " ".join(evidence_parts)
    evidence_numbers = _fact_numbers(evidence)
    evidence_words = _fact_words(evidence)

    verified = []
    for raw_fact in facts:
        if isinstance(raw_fact, dict):
            anchored = build_source_anchored_facts([raw_fact], sources)
            if not anchored:
                continue
            fact = anchored[0]["fact"]
        else:
            fact = str(raw_fact).strip()
            if not fact:
                continue
            numbers = _fact_numbers(fact)
            if numbers and not numbers.issubset(evidence_numbers):
                continue
            words = _fact_words(fact)
            if words:
                overlap = words & evidence_words
                needed = 2 if len(words) > 1 else 1
                if len(overlap) < needed:
                    continue
        if fact not in verified:
            verified.append(fact)
    return verified


def _extract_facts_section(summary, heading):
    """Read one source-backed fact section from Gemini's report."""
    if not isinstance(summary, str):
        return []

    heading_re = re.compile(rf"^{re.escape(heading)}:\s*$", re.IGNORECASE)
    facts = []
    in_section = False
    bullet_pattern = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s*")

    for raw_line in summary.splitlines():
        line = raw_line.strip().strip("*_ \t").strip()
        if not line:
            continue
        if heading_re.match(line):
            in_section = True
            continue
        if not in_section:
            continue
        if _REPORT_HEADING_RE.match(line):
            break

        bullet = bullet_pattern.match(line)
        if bullet:
            fact = line[bullet.end():].strip()
            if fact and fact not in facts:
                facts.append(fact)
        elif raw_line[:1].isspace() and facts:
            facts[-1] = f"{facts[-1]} {line}"
        elif line not in facts:
            facts.append(line)

    return facts


def extract_verified_facts(summary):
    """Read the source-backed facts listed under VERIFIED FACTS: in Gemini's report."""
    return _extract_facts_section(summary, "VERIFIED FACTS")


def extract_research_facts(summary):
    """Combine all source-backed fact sections used for caption grounding."""
    facts = _extract_facts_section(summary, "CONFIRMED FACTS")
    for fact in _extract_facts_section(summary, "VERIFIED FACTS"):
        if fact not in facts:
            facts.append(fact)
    return facts


def clean_queries(raw, topic):
    """Extract up to two useful search queries from Gemini's response."""

    queries = []

    for line in raw.splitlines():
        line = line.strip()
        line = re.sub(r"^[\s\-*0-9.)]+", "", line)
        line = line.strip().strip('"').strip("'")

        if not line:
            continue

        if len(line) < 8:
            continue

        # Searches must stay short and relevant: cap at eight words so
        # long sentence-style queries do not dilute retrieval.
        words = line.split()
        if len(words) > 8:
            line = " ".join(words[:8])

        if line.lower() in {
            "search one", "search two", "query one",
            "query two", "none", "n/a"
        }:
            continue

        if line not in queries:
            queries.append(line)

        if len(queries) == 2:
            break

    if not queries:
        print("Gemini returned unusable search queries.")
        print("Using topic-based fallback searches.")

        queries = [
            f"{topic} technical explanation reliable sources",
            f"{topic} official documentation research"
        ]

    elif len(queries) == 1:
        queries.append(
            f"{topic} official documentation independent research"
        )

    return queries


_SHORT_QUERY_STOPWORDS = {
    "the", "a", "an", "and", "or", "for", "to", "of", "in", "on", "with",
    "by", "is", "are", "was", "were", "be", "been", "this", "that", "it",
    "its", "as", "at", "from", "into", "about",
}


def short_topic_text(topic, max_chars=140):
    """First sentence of the topic, whitespace-collapsed for relevance."""
    first = re.split(r"(?<=[.!?])\s+|\n", str(topic or "").strip(), maxsplit=1)[0]
    return " ".join(first.split())[:max_chars].strip()


def short_entity_query(topic, max_words=6):
    """Short, relevant keyword query from the topic's first sentence.

    Long/full-post queries dilute search results with unrelated pages
    that merely share generic words; a few distinctive entity words
    (names, numbers, places) retrieve on-claim reporting instead.
    """
    seen = set()
    tokens = []
    for word in re.findall(
        r"[A-Za-z0-9][A-Za-z0-9'-]*", short_topic_text(topic)
    ):
        lowered = word.lower()
        if len(word) <= 2 or lowered in _SHORT_QUERY_STOPWORDS:
            continue
        if lowered in seen:
            continue
        seen.add(lowered)
        tokens.append(word)
        if len(tokens) >= max_words:
            break
    return " ".join(tokens)


def _result_matches_short_topic(short_topic, result):
    """Strict relevance for one search result against the short topic.

    Beyond the generic overlap check, require a distinctive token
    (capitalized name or digit-bearing token from the short topic,
    e.g. ``SpaceX``/``Southaven``/``64-foot``) in the title/snippet.
    Generic-word overlap alone lets sponsored/tangential pages
    (data-center marketing, unrelated AI posts) consume read slots.
    """
    text = (
        (result.get("title") or "") + " " + (result.get("snippet") or "")
    ).lower()
    if not is_relevant(short_topic, text):
        return False
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'-]*", short_topic or "")
    distinctive = {
        word.lower()
        for word in words
        if word[:1].isupper() and len(word) > 2
    }
    # Version-like numeric tokens (2.76.0) are distinctive; bare digits
    # from splitting them ("2", "76") would substring-match everything.
    distinctive.update(
        token.lower()
        for token in re.findall(r"\d+\.\d+(?:\.\d+)?", short_topic or "")
    )
    if not distinctive:
        return True
    return any(
        re.search(r"(?<![a-z0-9])" + re.escape(token) + r"(?![a-z0-9])", text)
        for token in distinctive
    )


def compact_sources(sources):
    """Prepare dated, freshness-labeled evidence for Gemini."""

    return [
        {
            "title": source["title"][:160],
            "url": source["url"],
            "publisher_domain": source.get("publisher_domain"),
            "date_published": source.get("date_published"),
            "date_modified": source.get("date_modified"),
            "freshness": source.get("freshness", "DATE_UNKNOWN"),
            "evidence": source["page_text"][:MAX_TEXT_PER_PAGE]
        }
        for source in sources
    ]


def classify_source_freshness(date_published, date_modified, today=None):
    """Classify source age using credible publication/update metadata."""
    today = today or date.today()
    raw_date = date_modified or date_published

    if not raw_date or not isinstance(raw_date, str):
        return "DATE_UNKNOWN"

    try:
        parsed = datetime.fromisoformat(
            raw_date.replace("Z", "+00:00")
        ).date()
    except (TypeError, ValueError):
        try:
            parsed = date.fromisoformat(raw_date[:10])
        except (TypeError, ValueError):
            return "DATE_UNKNOWN"

    age_days = (today - parsed).days

    if age_days < 0:
        return "DATE_UNKNOWN"
    if age_days <= 30:
        return "CURRENT"
    return "BACKGROUND"


def source_freshness(source, today=None):
    """Classify a research source dict using its recorded dates.

    Shared helper used by the evidence verifier so freshness is recomputed
    from dates in exactly one place; a stored ``freshness`` label is ignored.
    """
    if not isinstance(source, dict):
        return "DATE_UNKNOWN"

    return classify_source_freshness(
        source.get("date_published"),
        source.get("date_modified"),
        today=today,
    )


def save_report(
    topic, report, sources, status, error=None, candidate_id=None,
    candidate_claim_sha256=None,
):
    filename = OUTPUT_DIR / f"research_{time.time_ns()}.json"

    data = {
        "candidate_id": candidate_id,
        "candidate_claim_sha256": candidate_claim_sha256,
        "topic": topic,
        "status": status,
        "research_completed_at": time.strftime(
            "%Y-%m-%d %H:%M:%S"
        ),
        "report": report,
        "sources": sources,
        "error": error
    }

    artifact_safety.atomic_write_text(
        filename,
        json.dumps(data, indent=2, ensure_ascii=False),
        OUTPUT_DIR,
    )

    return filename


def research_topic(
    topic, extra_context="", candidate_id=None, candidate_claim_sha256=None,
):
    if bool(candidate_id) != bool(candidate_claim_sha256):
        raise ValueError(
            "Candidate research requires both candidate_id and "
            "candidate_claim_sha256."
        )
    if candidate_id and not re.fullmatch(
        r"[0-9a-f]{64}", str(candidate_claim_sha256)
    ):
        raise ValueError("Candidate claim digest is invalid.")

    if not get_secret("GEMINI_API_KEY"):
        raise RuntimeError(
            "Gemini API key not found in the process environment, private "
            "secrets file, or legacy project .env."
        )

    today = date.today()
    recent_after = (today - timedelta(days=30)).isoformat()

    sources = []
    seen_urls = set()
    seen_hosts = set()
    status = "partial"
    error_message = None
    report = {}

    try:
        print("\n========== RESEARCH PLANNING ==========")
        print("Gemini is choosing search queries...", flush=True)

        planning_prompt = f"""
Research topic: {topic}
Today's date: {today.isoformat()}

Additional context:
{extra_context or "None supplied."}

Choose exactly two specific web search queries:
1. A query focused on developments, announcements, reporting, or evidence
   published within the last 30 days. Include the current year where useful.
2. A query for authoritative primary sources or official documentation
   that provides background or verifies technical details.

Prefer:
- Recent primary sources and official announcements
- Current reliable reporting with visible publication dates
- Official documentation for background verification
- Independent reliable reporting

Do not invent recent developments. Return only two search queries,
one per line. Do not number them or explain them.
"""

        planning_text = ask_gemini(
            planning_prompt,
            max_tokens=180,
            system_file=SYSTEM_FILE,
            temperature=RESEARCH_TEMPERATURE,
        )

        queries = clean_queries(planning_text, topic)

        # Always add one short entity query: long/full-post queries
        # dilute results with unrelated pages sharing generic words.
        entity_query = short_entity_query(topic)
        if entity_query and entity_query.lower() not in {
            q.lower() for q in queries
        }:
            queries.append(entity_query)
        short_topic = short_topic_text(topic)

        print("\nSelected searches:")
        for query in queries:
            print("-", query)

        print("\n========== ONLINE RESEARCH ==========")

        for query in queries:
            if len(sources) >= MAX_PAGES:
                break

            print(f"\nSearching: {query}", flush=True)

            try:
                results = search_web(
                    query,
                    limit=8,
                    after_date=recent_after if query == queries[0] else None
                )
            except Exception as search_error:
                print("Search error:", search_error)
                continue

            print("Found", len(results), "search results.")

            for result in results:
                if len(sources) >= MAX_PAGES:
                    break

                url = result.get("url", "").strip()

                if not url or url in seen_urls:
                    continue

                # Cheap relevance pre-filter on title+snippet against
                # the short topic before spending a page read on it.
                if not _result_matches_short_topic(short_topic, result):
                    print("Skipped unrelated search result.")
                    continue

                try:
                    original_host = urlsplit(url).hostname
                except (TypeError, ValueError):
                    original_host = None

                if not original_host:
                    continue

                original_host = original_host.lower().rstrip(".")
                if original_host.startswith("www."):
                    original_host = original_host[4:]

                if original_host in seen_hosts:
                    continue

                seen_urls.add(url)

                try:
                    page = read_page(url, topic=short_topic)
                except Exception as page_error:
                    print("Page error:", page_error)
                    continue

                if not page or not page.get("text"):
                    continue

                # The snippet matched but the landed page may be a
                # generic homepage/syndication shell: require the
                # distinctive token in the actual page text too.
                if not _result_matches_short_topic(
                    short_topic,
                    {
                        "title": page.get("title") or "",
                        "snippet": (page.get("text") or "")[:2000],
                    },
                ):
                    print("Skipped page without distinctive topic token.")
                    continue

                final_url = page.get("url") or url

                try:
                    safe_fetch.validate_url(final_url)
                except safe_fetch.UnsafeURLError:
                    continue

                try:
                    final_host = urlsplit(final_url).hostname
                except (TypeError, ValueError):
                    final_host = None

                if not final_host:
                    continue

                final_host = final_host.lower().rstrip(".")
                if final_host.startswith("www."):
                    final_host = final_host[4:]

                if (final_url != url and final_url in seen_urls) or final_host in seen_hosts:
                    continue

                seen_urls.add(final_url)
                seen_hosts.add(original_host)
                seen_hosts.add(final_host)

                publisher_domain = (
                    registrable_domain(final_host) or final_host
                )
                sources.append({
                    "title": (
                        page.get("title")
                        or result.get("title", "")
                    ),
                    "url": final_url,
                    # Persist publisher identity separately from the page host.
                    # The evidence verifier normalizes this value again in
                    # case an imported report supplies a subdomain.
                    "publisher_domain": publisher_domain,
                    "search_snippet": result.get("snippet", ""),
                    "date_published": (
                        page.get("date_published")
                        or result.get("date_published")
                    ),
                    "date_modified": page.get("date_modified"),
                    "freshness": classify_source_freshness(
                        page.get("date_published")
                        or result.get("date_published"),
                        page.get("date_modified")
                    ),
                    "page_text": page["text"][:3000]
                })

                print(
                    "Collected readable source:",
                    len(sources),
                    "-",
                    sources[-1]["title"][:100],
                    flush=True
                )

        print(
            "\nTotal relevant readable pages:",
            len(sources)
        )

        if not sources:
            raise RuntimeError(
                "No relevant readable pages were collected."
            )

        print("\n========== REPORT GENERATION ==========")
        print("Gemini is analyzing the evidence...", flush=True)

        evidence = compact_sources(sources)

        final_prompt = f"""
Research topic:
{topic}

Today's date: {today.isoformat()}
Recent-source window: {recent_after} through {today.isoformat()}.

Additional context:
{extra_context or "None supplied."}

Collected web evidence:
{json.dumps(evidence, ensure_ascii=False)}

Write a concise research report using only the supplied evidence.

Use these exact headings:

KEY FINDINGS:
CONFIRMED FACTS:
VERIFIED FACTS:
SOURCE FACTS:
UNCERTAINTIES:
CONTENT ANGLE:
SUGGESTED HOOK:

Important rules:
1. Base every factual claim on the supplied readable page evidence.
2. Never invent statistics, dates, quotations, or sources.
3. Do not treat search-result snippets as confirmed facts.
4. Distinguish facts from opinions and assumptions.
5. If evidence is insufficient, explicitly say so.
6. Do not claim that a subject is viral or trending.
7. Keep the suggested social media angle honest and useful.
8. Mention source titles or URLs when connecting evidence to claims.
9. Treat CURRENT sources as recent only when their publication or update
   date is explicitly recorded in the supplied evidence.
10. Treat BACKGROUND sources as background, never as proof of a new
    development or today's status.
11. Treat DATE_UNKNOWN sources as undated; do not imply they are current.
12. Clearly state if the collected evidence does not establish what is
    happening today or within the last 30 days.
13. Never invent or infer a source publication date from page content.
14. Under VERIFIED FACTS, list only source-backed factual sentences that may
   be reused in a public caption, one per line. Include exact numbers,
   dates, model version identifiers, names and comparisons from the supplied
   readable evidence. Do not include interpretations, opinions, uncertainties
   or claims that the supplied evidence does not explicitly support.
15. Under SOURCE FACTS, write one JSON object per line for every factual
   sentence that may be reused in a public caption. Every object must have
   exactly these three keys:
   "fact": the factual sentence written as a standalone statement,
   "source_number": the 1-based number of the source in the supplied
     evidence list that supports it,
   "quote": the exact sentence copied character for character from that
     source's supplied evidence text.
   A fact without an exact quote is discarded, and a quote that does not
   occur in the cited source is discarded. Never cite the captured post as a
   source: it is a claim, not evidence.
"""

        summary = ask_gemini(
            final_prompt,
            max_tokens=900,
            system_file=SYSTEM_FILE,
            temperature=RESEARCH_TEMPERATURE,
        )

        if len(summary.strip()) < 40:
            raise RuntimeError(
                "Gemini's research report was too short to use."
            )

        anchored_facts = build_source_anchored_facts(
            extract_source_facts(summary),
            sources,
            claim_text=topic,
        )

        report = {
            "topic": topic,
            "summary": summary,
            # Only source-anchored facts are published as verified facts.
            # Each statement keeps its source index, its exact supporting
            # quote, and the source provenance in ``verified_fact_evidence``.
            "verified_facts": [entry["fact"] for entry in anchored_facts],
            "verified_fact_evidence": anchored_facts,
            "sources_used": [
                source["url"] for source in sources
            ]
        }

        status = "completed"

    except Exception as error:
        error_message = str(error)
        print("\nRESEARCH PROBLEM:", error_message)

    if not report:
        report = {
            "topic": topic,
            "summary": (
                "Research is incomplete. No complete Gemini report "
                "was produced. Do not use this as verified research."
            ),
            "verified_facts": [],
            "verified_fact_evidence": [],
            "sources_used": [
                source["url"] for source in sources
            ]
        }

    filename = save_report(
        topic,
        report,
        sources,
        status,
        error_message,
        candidate_id=candidate_id,
        candidate_claim_sha256=candidate_claim_sha256,
    )

    print("\n========== RESEARCH RESULT ==========")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print("\nRelevant readable sources:", len(sources))
    print("Status:", status)
    print("Saved:", filename)

    return report, filename


if __name__ == "__main__":
    topic = input("What topic should Gemini research? ").strip()

    if topic:
        research_topic(topic)
    else:
        print("Please enter a topic.")
