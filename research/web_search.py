
import re
import json
import requests
from html.parser import HTMLParser
from urllib.parse import urlparse, parse_qs, unquote

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 13) "
        "AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36"
    )
}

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


def search_web(query, limit=5, after_date=None):
    print(f"\nSearching: {query}", flush=True)

    search_query = query
    if after_date:
        search_query = f"{query} after:{after_date}"

    response = requests.get(
        "https://html.duckduckgo.com/html/",
        params={"q": search_query},
        headers=HEADERS,
        timeout=30
    )
    response.raise_for_status()

    parser = SearchParser()
    parser.feed(response.text)

    results = []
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

    print(f"Found {len(results)} search results.", flush=True)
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

def read_page(url, topic=None):
    try:
        response = requests.get(
            url,
            headers=HEADERS,
            timeout=25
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
            print("Skipped unrelated page:", response.url)
            return None

        return {
            "title": title[:300],
            "url": response.url,
            "text": text[:6000],
            "date_published": dates["date_published"],
            "date_modified": dates["date_modified"]
        }

    except Exception as error:
        print(f"Could not read {url}: {error}")
        return None


if __name__ == "__main__":
    query = input("Search the web for: ").strip()

    if query:
        for result in search_web(query):
            print("\n", result["title"])
            print(result["url"])
            print(result["snippet"])
