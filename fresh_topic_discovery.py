"""Bounded external discovery of fresh technology/AI topics.

Uses the project's existing free web-search infrastructure and existing topic
vocabulary. Discovered topics are persisted as trend-style records in
``output/trends/fresh_topics.json`` and consumed by ``topic_discovery`` through
its normal inventory path. No X collection, research, content or publishing.
"""

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import topic_discovery as td
from research import safe_fetch, web_search

FRESH_TOPICS_FILE = "output/trends/fresh_topics.json"
DEFAULT_MAX_RESULTS_PER_QUERY = 3
_MAX_PAGE_EXCERPT = 1200

_NON_DEVELOPMENT_MARKERS = (
    "guide", "cheat sheet", "archives", "category", "faq", "overview",
    "what is", "press release archives", "wikipedia", "upcoming",
    "best tech products", "top 10", "resources", "documentation index",
)

_GENERIC_TITLE_WORDS = {
    "technology", "tech", "news", "update", "latest", "announced",
    "announces", "new", "the", "a", "an", "and", "of", "in", "for",
    "from", "with", "to", "by", "says", "released", "launch", "launched",
}


def _config(env=None):
    return td._Config(env if env is not None else os.environ)


def _queries(root, env=None):
    """Build bounded queries from existing user-defined niche data only."""
    from x_collection import DEFAULT_TOPICS
    primary = set(td._primary_niches(_config(env)))
    queries = []
    for config in DEFAULT_TOPICS:
        if not isinstance(config, dict) or config.get("topic") not in primary:
            continue
        for field in ("primary_query", "alternatives"):
            value = config.get(field, [])
            values = [value] if isinstance(value, str) else list(value or [])
            for item in values:
                if isinstance(item, str) and item.strip():
                    queries.append(" ".join(item.split()))
    return list(dict.fromkeys(queries))[:8]


def _read_existing(path):
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _atomic_write(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(
        json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    temp.replace(path)


def _publisher(url):
    try:
        return (urlparse(url).hostname or "").lower()
    except (TypeError, ValueError):
        return ""


def _specific_development(title, inventory, url=""):
    """Reject bare categories and reference/guide pages without a development."""
    lowered = (title + " " + str(url)).lower()
    if any(marker in lowered for marker in _NON_DEVELOPMENT_MARKERS):
        return False
    normalized = td.normalize_topic(title)
    if not normalized or normalized in {
        td.normalize_topic(n) for n in inventory.get("niches", [])
    }:
        return False
    tokens = [t for t in normalized.split() if t not in _GENERIC_TITLE_WORDS]
    return len(set(tokens)) >= 2


def _already_known(title, url, existing, config):
    normalized = td.normalize_topic(title)
    for record in existing:
        if not isinstance(record, dict):
            continue
        known_url = str(record.get("url") or "")
        if url and known_url and url.rstrip("/") == known_url.rstrip("/"):
            return True
        known_title = str(record.get("topic") or record.get("title") or "")
        if known_title and td.topic_similarity(title, known_title) >= config.similarity_threshold:
            return True
    return False


def _write_record(title, url, page, published, inventory, config, now):
    date_iso = published.isoformat()
    return {
        "topic": title,
        "title": title,
        "url": url,
        "published": date_iso,
        "date_published": date_iso,
        "publisher_domain": _publisher(url),
        "source": "fresh_topic_discovery",
        "source_file": FRESH_TOPICS_FILE,
        "source_name": "fresh_web_page",
        "source_rank": 1,
        "snippet": "",
        "page_text_excerpt": str(page.get("text") or "")[:_MAX_PAGE_EXCERPT],
        "discovered_at": now.isoformat(),
        "evidence": {"type": "fresh_web_page", "title": page.get("title") or title},
        "is_new_development": True,
    }


def _bounded_read(url, timeout=20):
    """Single full-page read with a hard deadline (no internal retry storm)."""
    import signal
    alarm = getattr(signal, "SIGALRM", None)
    if alarm is None:
        return web_search.read_page(url, None)

    def _timeout(_signum, _frame):
        raise TimeoutError("article read deadline exceeded")

    previous = signal.signal(alarm, _timeout)
    signal.setitimer(signal.ITIMER_REAL, timeout)
    try:
        return web_search.read_page(url, None)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(alarm, previous)


def _rate_limited_error(error):
    text = str(error).lower()
    return any(marker in text for marker in (
        "429", "403", "503", "rate limit", "too many requests", "forbidden"
    ))


def discover(root=None, now=None, env=None, search_fn=None, read_fn=None,
             max_results_per_query=DEFAULT_MAX_RESULTS_PER_QUERY,
             sources=None, feed_fn=None, sleep_fn=None,
             max_feed_items_per_source=3, max_feed_items_total=5,
             article_read_timeout=20):
    """Run one bounded multi-source discovery pass.

    Channels: free web search (existing) + public RSS/Atom feeds from official
    newsrooms and technology publishers. Full article evidence is still
    required for every accepted topic.
    """
    import time
    import fresh_source_registry as registry

    root = Path(root).expanduser() if root is not None else Path.home() / "SocialAI-Zero"
    root = root.resolve()
    config = _config(env)
    if now is None:
        now = datetime.now(timezone.utc)
    elif isinstance(now, str):
        now = datetime.fromisoformat(now.replace("Z", "+00:00"))
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    inventory = td.build_inventory(root)
    path = root / FRESH_TOPICS_FILE
    existing = _read_existing(path)
    search = search_fn or web_search.search_web
    read = read_fn or (lambda url, topic=None: _bounded_read(
        url, article_read_timeout))
    injected = search_fn is not None or read_fn is not None
    feed_sources = sources if sources is not None else (
        [] if injected else registry.sources(env)
    )
    sleep = sleep_fn or time.sleep
    try:
        delay = float((env or os.environ).get(
            "SOCIALAI_DISCOVERY_SOURCE_DELAY_SECONDS", "0.5"))
    except (TypeError, ValueError):
        delay = 0.5

    accepted = []
    rejected = []
    health = []
    seen_urls = set()

    def process(item, channel, feed_date=None, channel_source=None):
        if not isinstance(item, dict):
            return
        title = str(item.get("title") or "").strip()
        url = str(item.get("url") or "").strip()
        if not title or not url or not url.startswith(("http://", "https://")):
            rejected.append(f"missing title/url: {title[:60]}")
            return
        if url in seen_urls:
            return
        seen_urls.add(url)
        if not _specific_development(title, inventory, url):
            rejected.append(f"generic category without development: {title[:60]}")
            return
        page = None
        try:
            page = read(url, None)
        except Exception:
            page = None
        if not isinstance(page, dict) or not str(page.get("text") or "").strip():
            rejected.append(f"no readable article evidence: {title[:60]}")
            return
        # ``read_page`` records the effective final URL after redirects.  Use
        # it for provenance so accepted records never cite a stale pre-redirect
        # URL.
        effective_url = str(page.get("url") or url).strip()
        if not effective_url or (
            effective_url != url and effective_url in seen_urls
        ):
            rejected.append(f"duplicate or missing final URL: {title[:60]}")
            return
        try:
            safe_fetch.validate_url(effective_url)
        except safe_fetch.UnsafeURLError:
            rejected.append(f"unsafe final URL: {title[:60]}")
            return
        published = web_search._parse_date(
            page.get("date_published") or page.get("date_modified")
            or feed_date
        )
        if published is None:
            rejected.append(f"undated source: {title[:60]}")
            return
        age_days = (now.date() - published).days
        if age_days < 0:
            rejected.append(f"future-dated source: {title[:60]}")
            return
        if age_days > config.max_age_days:
            rejected.append(f"stale source ({age_days} days): {title[:60]}")
            return
        # Alignment/niche scoring uses title + feed summary/snippet: many
        # publisher headlines carry no technology keywords on their own
        # (e.g. "New updates to SynthID Detector") while their summary does.
        alignment_text = " ".join([
            title,
            str(item.get("summary") or item.get("snippet") or "")[:500],
        ]).strip()
        niche, _hits = td._infer_niche(alignment_text, inventory)
        candidate = {
            "topic": alignment_text, "niche": niche, "hits": [],
            "date": datetime.combine(published, datetime.min.time(),
                                     tzinfo=timezone.utc),
            "kind": "trend", "record": {"url": effective_url},
        }
        aligned, reason = td._topic_alignment_eligible(
            candidate, inventory, config, candidate["date"]
        )
        if not aligned:
            rejected.append(f"not tech/AI aligned: {title[:60]} ({reason})")
            return
        if _already_known(title, effective_url, existing + accepted, config):
            rejected.append(f"duplicate topic: {title[:60]}")
            return
        record = _write_record(
            title, effective_url, page, published, inventory, config, now
        )
        record["discovery_channel"] = channel
        record["feed_source"] = channel_source
        seen_urls.add(effective_url)
        accepted.append(record)

    # Channel 1: free web search (bounded queries).
    search_count = 0
    search_status = "empty"
    search_error = None
    for query in _queries(root, env):
        try:
            results = search(query, max_results_per_query) or []
            search_count += len(results)
            search_status = "ok" if results else search_status
            for item in results:
                process(item, "web_search")
        except Exception as error:
            search_error = error
            search_status = (
                "rate_limited" if _rate_limited_error(error) else "unavailable"
            )
            rejected.append(
                f"search failed for {query!r}: {search_status} "
                f"({type(error).__name__})"
            )
            break  # avoid repeated requests to an unavailable provider
    health.append({
        "name": "ddg_search", "status": search_status,
        "count": search_count, "reason": type(search_error).__name__
        if search_error else None,
    })

    # Channel 2: public RSS/Atom feeds (independent of search engine).
    for index, source in enumerate(feed_sources):
        if index:
            sleep(max(0.0, delay))
        if feed_fn is not None:
            items, feed_health = feed_fn(source)
        else:
            items, feed_health = registry.fetch_feed(source)
        health.append(dict(feed_health))
        source_name = str(source.get("name") or source.get("url") or "feed")
        processed_for_source = 0
        for item in items or []:
            if processed_for_source >= max_feed_items_per_source:
                break
            if len(accepted) >= max_feed_items_total:
                break
            if not isinstance(item, dict):
                continue
            processed_for_source += 1
            process(item, "rss_atom_feed", item.get("published"), source_name)

    if accepted:
        _atomic_write(path, existing + accepted)

    statuses = [entry.get("status") for entry in health]
    if accepted:
        status = "DISCOVERED"
    elif "rate_limited" in statuses:
        status = "DISCOVERY_INCOMPLETE_RATE_LIMITED"
    elif "unavailable" in statuses:
        status = "DISCOVERY_INCOMPLETE"
    else:
        status = "NO_ELIGIBLE_TOPIC"

    return {
        "status": status,
        "topics": accepted,
        "rejected": rejected,
        "source_health": health,
        "counts": {
            "accepted": len(accepted), "rejected": len(rejected),
            "sources_ok": sum(1 for s in statuses if s in {"ok", "empty"}),
        },
        "coverage": {"search_queries": len(_queries(root, env)),
                     "feed_sources": len(feed_sources)},
        "path": str(path),
    }


if __name__ == "__main__":
    outcome = discover()
    print(json.dumps({
        "status": outcome["status"],
        "accepted": outcome["counts"]["accepted"],
        "rejected": outcome["counts"]["rejected"],
        "path": outcome["path"],
    }, indent=2))
