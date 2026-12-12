"""Maintainable registry and parsers for free public tech/AI discovery feeds.

No paid APIs, no API keys, no scraping bypass. Sources are public RSS/Atom
feeds from official newsrooms, engineering blogs and reputable technology
publications. The default list is a starting point; operators can extend or
replace it with ``SOCIALAI_DISCOVERY_SOURCES`` without code changes.
"""

import os
from urllib.parse import urlparse
from xml.etree import ElementTree

from research import safe_fetch
from research.web_search import HEADERS

FEED_CONTENT_TYPES = frozenset({
    "application/rss+xml",
    "application/atom+xml",
    "application/xml",
    "text/xml",
})

DEFAULT_SOURCES = (
    ("OpenAI News", "https://openai.com/news/rss.xml", "rss", "OpenAI"),
    ("Google AI Blog", "https://blog.google/technology/ai/rss/", "rss", "Google"),
    ("DeepMind Blog", "https://deepmind.google/blog/rss.xml", "rss", "Google DeepMind"),
    ("Microsoft Blog", "https://blogs.microsoft.com/feed/", "rss", "Microsoft"),
    ("NVIDIA Newsroom", "https://nvidianews.nvidia.com/releases.xml", "rss", "NVIDIA"),
    ("TechCrunch", "https://techcrunch.com/feed/", "rss", "TechCrunch"),
    ("The Verge", "https://www.theverge.com/rss/index.xml", "rss", "The Verge"),
    ("Ars Technica", "https://feeds.arstechnica.com/arstechnica/index", "rss", "Ars Technica"),
    ("The Register", "https://www.theregister.com/headlines.atom", "atom", "The Register"),
    ("SecurityWeek", "https://www.securityweek.com/feed/", "rss", "SecurityWeek"),
)


def _local(tag):
    return tag.rsplit("}", 1)[-1].lower()


def _text(node, *names):
    for child in node:
        if _local(child.tag) in names and (child.text or "").strip():
            return child.text.strip()
    return ""


def _link(node):
    for child in node:
        if _local(child.tag) == "link":
            href = child.attrib.get("href", "").strip()
            if href:
                return href
            if (child.text or "").strip():
                return child.text.strip()
    return ""


def parse_feed(xml):
    """Return list of {title,url,published,summary,summary_only=True}."""
    if not isinstance(xml, str) or not xml.strip():
        return []
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return []
    items = []
    for node in root.iter():
        if _local(node.tag) not in {"item", "entry"}:
            continue
        title = _text(node, "title")
        url = _link(node)
        published = _text(node, "pubdate", "published", "updated", "date")
        summary = _text(node, "description", "summary", "content")
        if not title or not url:
            continue
        items.append({
            "title": title,
            "url": url,
            "published": published,
            "summary": summary,
            # Feed summaries are never treated as full article evidence.
            "summary_only": True,
        })
    return items


def sources(env=None):
    """Default registry plus optional SOCIALAI_DISCOVERY_SOURCES overrides.

    Format: ``Name|URL|rss|Publisher;Name2|URL2|atom|Publisher2``.
    Empty URL disables a default source by matching its name.
    """
    registry = [
        {"name": name, "url": url, "kind": kind, "publisher": publisher}
        for name, url, kind, publisher in DEFAULT_SOURCES
    ]
    env = env if env is not None else os.environ
    raw = env.get("SOCIALAI_DISCOVERY_SOURCES", "")
    for part in str(raw).split(";"):
        if not part.strip():
            continue
        fields = [field.strip() for field in part.split("|")]
        if len(fields) < 2 or not fields[1].startswith(("http://", "https://")):
            continue
        name, url = fields[0], fields[1]
        kind = fields[2] if len(fields) > 2 and fields[2] else "rss"
        publisher = fields[3] if len(fields) > 3 and fields[3] else urlparse(url).netloc
        registry = [s for s in registry if s["name"] != name]
        registry.append({"name": name, "url": url, "kind": kind,
                         "publisher": publisher})
    return registry


def fetch_feed(source, fetch_fn=None, timeout=20, *, session=None, max_attempts=3):
    """Fetch one public feed; return (items, health)."""
    name = source.get("name") or source.get("url")
    url = source.get("url")
    health = {"name": name, "url": url, "status": "ok",
              "count": 0, "reason": None}
    try:
        if fetch_fn is not None:
            response = fetch_fn(url, headers=HEADERS, timeout=timeout)
        else:
            response = safe_fetch.safe_get(
                url,
                headers=HEADERS,
                timeout=timeout,
                session=session,
                max_attempts=max_attempts,
                allowed_content_types=FEED_CONTENT_TYPES,
            )
    except Exception as error:
        health["status"] = "unavailable"
        health["reason"] = type(error).__name__
        return [], health
    status = int(getattr(response, "status_code", 0) or 0)
    if status in {403, 429, 503}:
        health["status"] = "rate_limited"
        health["reason"] = f"HTTP {status}"
        return [], health
    if status >= 400:
        health["status"] = "unavailable"
        health["reason"] = f"HTTP {status}"
        return [], health
    headers = getattr(response, "headers", {}) or {}
    content_type = str(headers.get("Content-Type", "")).split(";", 1)[0]
    content_type = content_type.strip().lower()
    if content_type not in FEED_CONTENT_TYPES:
        health["status"] = "unavailable"
        health["reason"] = "UnsupportedContentTypeError"
        return [], health
    items = parse_feed(getattr(response, "text", "") or "")
    health["count"] = len(items)
    if not items:
        health["status"] = "empty"
    return items, health
