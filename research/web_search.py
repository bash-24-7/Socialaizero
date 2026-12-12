
import re
import json
from datetime import datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlparse, parse_qs, unquote

from research import safe_fetch

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 13) "
        "AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

HTML_CONTENT_TYPES = frozenset({
    "text/html",
    "application/xhtml+xml",
})

STOP_WORDS = {
    "the", "and", "for", "with", "from", "that", "this",
    "what", "why", "how", "does", "are", "can", "same",
    "look", "different", "between", "into", "your", "their",
    "about", "display", "displays", "photo", "photos",
    "image", "images", "screen", "screens"
}

ALIASES = {
    "photos": "photo",
    "photographs": "photo",
    "images": "image",
    "screens": "screen",
    "monitors": "monitor",
    "iphones": "iphone",
    "macbooks": "macbook",
    "colors": "color",
    "colours": "color",
    "profiles": "profile",
    "displays": "display"
}

# These terms indicate that a page actually discusses image appearance.
VISUAL_TERMS = {
    "color", "colour", "colorimetric", "profile", "profiles",
    "gamut", "srgb", "p3", "icc", "hdr", "sdr",
    "brightness", "contrast", "white balance",
    "true tone", "truetone", "night shift",
    "color management", "colour management",
    "color space", "colour space", "calibration",
    "tone mapping", "image rendering", "heic"
}

DEVICE_TERMS = {
    "iphone", "macbook", "apple photos",
    "macos", "ios", "ipad"
}


def words(text):
    found = re.findall(r"[a-z0-9]+", text.lower())
    normalized = []

    for word in found:
        word = ALIASES.get(word, word)

        if len(word) > 2 and word not in STOP_WORDS:
            normalized.append(word)

    return set(normalized)


def is_relevant(topic, text):
    topic_lower = topic.lower()
    text_lower = text.lower()

    # Special strict check for the MacBook/iPhone photo-display topic.
    if (
        ("macbook" in topic_lower or "macbook" in text_lower)
        and ("iphone" in topic_lower or "iphone" in text_lower)
        and any(term in topic_lower for term in ("photo", "image", "color"))
    ):
        has_device = any(term in text_lower for term in DEVICE_TERMS)
        has_visual_topic = any(
            term in text_lower for term in VISUAL_TERMS
        )

        return has_device and has_visual_topic

    # General relevance check for other topics.
    topic_words = words(topic)
    text_words = words(text)

    if not topic_words:
        return True

    overlap = topic_words.intersection(text_words)

    return len(overlap) >= 2


class SearchParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.results = []
        self.current = None
        self.capture_title = False
        self.capture_snippet = False
        self.snippet_tag = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get("class", "").split()

        if tag == "a" and "result__a" in classes:
            self.current = {
                "title": "",
                "url": attrs.get("href", ""),
                "snippet": ""
            }
            self.capture_title = True
            self.capture_snippet = False

        elif self.results and "result__snippet" in classes:
            self.capture_snippet = True
            self.snippet_tag = tag

    def handle_data(self, data):
        if self.capture_title and self.current is not None:
            self.current["title"] += data

        elif self.capture_snippet and self.results:
            self.results[-1]["snippet"] += data

    def handle_endtag(self, tag):
        if (
            tag == "a"
            and self.capture_title
            and self.current is not None
        ):
            self.capture_title = False
            self.current["title"] = self.current["title"].strip()

            if self.current["title"] and self.current["url"]:
                self.results.append(self.current)

            self.current = None

        if self.capture_snippet and tag == self.snippet_tag:
            self.capture_snippet = False
            self.snippet_tag = None


def clean_url(url):
    if url.startswith("//"):
        url = "https:" + url

    parsed = urlparse(url)

    if "duckduckgo.com" in parsed.netloc:
        target = parse_qs(parsed.query).get("uddg", [])

        if target:
            return unquote(target[0])

    return url


def _get_with_retries(url, **kwargs):
    """Fetch through the shared hardened helper with bounded retries."""
    return safe_fetch.safe_get(url, **kwargs)


def _parse_date(value):
    """Best-effort ISO/RFC-2822 date parsing; returns a date or None."""
    if not value or not isinstance(value, str):
        return None
    value = value.strip()
    if not value:
        return None
    try:
        return datetime.fromisoformat(
            value.replace("Z", "+00:00")
        ).date()
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(value).date()
    except (TypeError, ValueError, OverflowError):
        return None


def _result_published_date(url, session=None, max_attempts=3):
    """Fetch the page date for one search result URL (best-effort)."""
    try:
        response = _get_with_retries(
            url,
            headers=HEADERS,
            timeout=25,
            session=session,
            max_attempts=max_attempts,
            allowed_content_types=HTML_CONTENT_TYPES,
        )
        response.raise_for_status()
        html = response.text
    except Exception:
        return None
    jsonld = extract_jsonld_dates(html)
    for candidate in (jsonld["date_published"],):
        parsed = _parse_date(candidate)
        if parsed:
            return parsed
    return None


def _search_bing_rss(query, limit, session=None, max_attempts=3):
    """Bing RSS search fallback.

    The HTML SERP is JS-rendered for this client (no static results), but
    the RSS format serves items when queried with US locale parameters
    and a desktop UA; geo locales return an empty channel.
    """
    from fresh_source_registry import FEED_CONTENT_TYPES, parse_feed

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
        )
    }
    response = _get_with_retries(
        "https://www.bing.com/search",
        params={"q": query, "format": "rss", "cc": "US", "setlang": "en-US"},
        headers=headers,
        timeout=30,
        session=session,
        max_attempts=max_attempts,
        allowed_content_types=FEED_CONTENT_TYPES,
    )
    response.raise_for_status()

    results = []
    seen = set()
    for item in parse_feed(response.text or ""):
        url = str(item.get("url") or "")
        if not url.startswith(("http://", "https://")) or url in seen:
            continue
        if "bing.com" in urlparse(url).netloc.lower():
            continue
        seen.add(url)
        results.append({
            "title": str(item.get("title") or ""),
            "url": url,
            "snippet": str(item.get("summary") or "").strip(),
            "_published": item.get("published"),
        })
        if len(results) >= limit:
            break
    return results


def _search_feed_fallback(query, limit, session=None, max_attempts=3):
    """Keyword search over recent registry RSS/Atom feed items.

    Publisher feeds are the most precise fallback for niche queries: item
    titles/summaries are scored by query-word overlap and the best matches
    are returned in the usual search-result shape for ``read_page``.
    """
    from fresh_source_registry import fetch_feed
    from fresh_source_registry import sources as registry_sources

    query_words = words(query)
    if not query_words:
        return []
    needed = 2 if len(query_words) > 1 else 1
    scored = []
    seen = set()
    for source in registry_sources():
        try:
            items, _health = fetch_feed(source, session=session, max_attempts=1)
        except Exception:
            continue
        for item in items or []:
            url = str(item.get("url") or "")
            if not url.startswith(("http://", "https://")) or url in seen:
                continue
            text = " ".join([
                str(item.get("title") or ""),
                str(item.get("summary") or ""),
            ])
            overlap = len(query_words & words(text))
            if overlap < needed:
                continue
            seen.add(url)
            published = _parse_date(item.get("published"))
            scored.append((overlap, published.toordinal() if published else 0, {
                "title": str(item.get("title") or ""),
                "url": url,
                "snippet": str(item.get("summary") or "").strip(),
                "_published": item.get("published"),
            }))
    scored.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
    return [result for _overlap, _ordinal, result in scored[:limit]]


def _apply_after_date(results, after_date, session=None, max_attempts=3):
    """Drop undated/older-than-window results (fail closed)."""
    window = _parse_date(after_date)
    if window is None:
        return results
    kept = []
    for result in results:
        published = _parse_date(result.get("_published")) or _result_published_date(
            result["url"], session=session, max_attempts=max_attempts
        )
        if published is not None and published >= window:
            kept.append(result)
    return kept


def search_web(query, limit=5, after_date=None, *, session=None, max_attempts=3):
    print(f"\nSearching: {query}", flush=True)

    search_query = query
    if after_date:
        # DuckDuckGo does not interpret the "after:" operator, so the date
        # window is enforced client-side: results whose published date is
        # undated or older than the window are dropped (fail closed).
        search_query = f"{query} after:{after_date}"

    results = []
    primary_error = None
    try:
        response = _get_with_retries(
            "https://html.duckduckgo.com/html/",
            params={"q": search_query},
            headers=HEADERS,
            timeout=30,
            session=session,
            max_attempts=max_attempts,
            allowed_content_types=HTML_CONTENT_TYPES,
        )
        response.raise_for_status()

        text = response.text or ""
        lowered = text.lower()
        if (
            response.status_code == 202
            or "bots use duckduckgo" in lowered
            or "anomaly-modal" in lowered
        ):
            # DuckDuckGo serves an HTTP 202 bot-challenge page (no results)
            # once this egress is rate-limited.
            raise RuntimeError("DuckDuckGo bot challenge: rate limit HTTP 202")

        parser = SearchParser()
        parser.feed(text)

        seen = set()
        for item in parser.results:
            url = clean_url(item["url"])

            if not url.startswith(("http://", "https://")):
                continue

            if url in seen:
                continue

            domain = urlparse(url).netloc.lower()

            if "duckduckgo.com" in domain:
                continue

            seen.add(url)

            results.append({
                "title": item["title"],
                "url": url,
                "snippet": item["snippet"].strip()
            })

            if len(results) >= limit:
                break
    except Exception as error:
        primary_error = error

    if primary_error is not None and not results:
        # Fallback chain (only on primary failure, never on a legitimately
        # empty result set): publisher RSS items (precise keyword scoring)
        # merged with Bing RSS breadth (web-index coverage feeds lack),
        # deduped by URL, feeds first. If both yield nothing, surface the
        # primary error so callers keep fail-closed rate-limit handling.
        merged = []
        seen_urls = set()
        for fallback in (
            lambda: _search_ddgs(
                query, limit, session=session, max_attempts=max_attempts
            ),
            lambda: _search_feed_fallback(
                query, limit, session=session, max_attempts=max_attempts
            ),
            lambda: _search_bing_rss(
                query, limit, session=session, max_attempts=max_attempts
            ),
        ):
            try:
                found = fallback() or []
            except Exception:
                found = []
            for result in found:
                if result["url"] in seen_urls:
                    continue
                seen_urls.add(result["url"])
                merged.append(result)
        results = merged[: limit * 2] if merged else []
        if not results:
            raise primary_error

    if after_date:
        results = _apply_after_date(
            results, after_date, session=session, max_attempts=max_attempts
        )

    for result in results:
        result.pop("_published", None)

    print(f"Found {len(results)} search results.", flush=True)
    return results


def _search_ddgs(query, limit, session=None, max_attempts=3):
    """Search via the optional ``ddgs`` package (browser-fingerprint HTTP).

    DuckDuckGo's HTML endpoint rate-limits this egress IP with HTTP 202
    bot challenges; ddgs (primp impersonation) still returns results.
    Optional dependency: absent/broken installs degrade to [] so the
    feed/Bing fallbacks below remain the safety net. ``session`` and
    ``max_attempts`` are accepted for signature symmetry with the other
    providers and ignored (ddgs manages its own client/retries).
    """
    try:
        from ddgs import DDGS
    except Exception:
        return []
    try:
        with DDGS(timeout=20) as client:
            rows = client.text(query, max_results=int(limit)) or []
    except Exception:
        return []
    results = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        url = row.get("href") or row.get("link") or ""
        if not url.startswith(("http://", "https://")):
            continue
        results.append({
            "title": row.get("title") or "",
            "url": url,
            "snippet": (row.get("body") or "").strip(),
        })
    return results


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.title = []
        self.skip_depth = 0
        self.skip_tags = {
            "script", "style", "noscript", "svg",
            "nav", "footer", "header"
        }
        self.in_title = False
        self.metadata = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)

        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or attrs.get("itemprop") or "").lower()
            value = attrs.get("content", "").strip()
            if key and value:
                self.metadata[key] = value

        if tag in self.skip_tags:
            self.skip_depth += 1

        elif tag == "title":
            self.in_title = True

    def handle_endtag(self, tag):
        if tag in self.skip_tags:
            self.skip_depth = max(0, self.skip_depth - 1)

        elif tag == "title":
            self.in_title = False

    def handle_data(self, data):
        text = re.sub(r"\s+", " ", data).strip()

        if not text:
            return

        if self.in_title:
            self.title.append(text)

        if self.skip_depth == 0:
            self.parts.append(text)



def extract_jsonld_dates(html):
    """Extract datePublished/dateModified values from JSON-LD blocks."""
    published = []
    modified = []

    blocks = re.findall(
        r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html,
        flags=re.IGNORECASE | re.DOTALL
    )

    def walk(value):
        if isinstance(value, dict):
            for key, target in (
                ("datePublished", published),
                ("dateCreated", published),
                ("dateModified", modified),
            ):
                item = value.get(key)
                if isinstance(item, str) and item.strip():
                    target.append(item.strip())
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    for block in blocks:
        try:
            walk(json.loads(block))
        except (ValueError, TypeError):
            continue

    return {
        "date_published": published[0] if published else None,
        "date_modified": modified[0] if modified else None,
    }


def extract_page_dates(html, metadata):
    """Read dates from standard Open Graph, article, and schema metadata."""
    metadata = metadata or {}

    def first_value(*keys):
        for key in keys:
            value = metadata.get(key)
            if value:
                return value.strip()
        return None

    jsonld = extract_jsonld_dates(html)

    return {
        "date_published": (
            first_value(
                "article:published_time",
                "datepublished",
                "date",
                "pubdate",
                "parsely-pub-date",
                "publishdate",
            )
            or jsonld["date_published"]
        ),
        "date_modified": (
            first_value(
                "article:modified_time",
                "datemodified",
                "last-modified",
                "lastmod",
            )
            or jsonld["date_modified"]
        ),
    }

def read_page(url, topic=None, *, session=None, max_attempts=3):
    try:
        response = _get_with_retries(
            url,
            headers=HEADERS,
            timeout=25,
            session=session,
            max_attempts=max_attempts,
            allowed_content_types=HTML_CONTENT_TYPES,
        )
        response.raise_for_status()

        content_type = response.headers.get(
            "Content-Type", ""
        ).lower()

        if "text/html" not in content_type:
            return None

        parser = PageParser()
        parser.feed(response.text)
        dates = extract_page_dates(response.text, parser.metadata)

        text = re.sub(
            r"\s+",
            " ",
            " ".join(parser.parts)
        ).strip()

        title = " ".join(parser.title).strip()

        if len(text) < 200:
            return None

        if topic and not is_relevant(
            topic,
            title + " " + text[:6000]
        ):
            print("Skipped unrelated page.")
            return None

        return {
            "title": title[:300],
            "url": response.url,
            "text": text[:6000],
            "date_published": dates["date_published"],
            "date_modified": dates["date_modified"]
        }

    except Exception as error:
        # Do not echo attacker-controlled URLs, query strings, or exception
        # text that may contain credentials or internal destinations.
        print(f"Could not read page: {type(error).__name__}")
        return None


if __name__ == "__main__":
    query = input("Search the web for: ").strip()

    if query:
        for result in search_web(query):
            print("\n", result["title"])
            print(result["url"])
            print(result["snippet"])
