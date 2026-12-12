
import ipaddress
import json
import re
import time
import xml.etree.ElementTree as ET

from pathlib import Path
from datetime import datetime, timezone
from html import unescape

from research import safe_fetch

BASE_DIR = Path.home() / "SocialAI-Zero"
OUTPUT_DIR = BASE_DIR / "output" / "trends"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# Configured niche: technology news, science news and AI news.
SUBREDDITS = [
    "technology",
    "science",
    "artificial",
    "MachineLearning",
    "technews",
    "Futurology"
]

HEADERS = {
    "User-Agent": "SocialAI-Zero/1.0 (personal trend research)"
}

ATOM = "{http://www.w3.org/2005/Atom}"
FEED_CONTENT_TYPES = frozenset({
    "application/atom+xml",
    "application/rss+xml",
    "application/xml",
    "text/xml",
})
MAX_FEED_BYTES = 2 * 1024 * 1024
MAX_FETCH_DURATION_SECONDS = 30.0
_SUBREDDIT_RE = re.compile(r"^[A-Za-z0-9_]{1,50}$")

# XML markup declarations (DTD, entity, element, attribute-list, notation)
# are refused outright.  A bare ASCII scan is not enough: the same
# declaration can be encoded as UTF-16 or UTF-32, where the ASCII bytes are
# interleaved with NUL bytes.
_XML_DECLARATION_RE = re.compile(
    r"<!\s*(doctype|entity|element|attlist|notation)\b",
    re.IGNORECASE,
)
_XML_SCAN_ENCODINGS = ("utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be")


def _decoded_variants(content):
    """Yield the decodings of ``content`` that could hide a declaration."""
    yield content.decode("utf-8", errors="replace")
    if b"\x00" not in content:
        # UTF-16/UTF-32 encoded XML always carries NUL bytes for the ASCII
        # characters that spell out a declaration, so without a NUL byte no
        # wide encoding can be hiding one.
        return
    for encoding in _XML_SCAN_ENCODINGS:
        yield content.decode(encoding, errors="replace")


def reject_xml_declarations(content):
    """Raise ``ValueError`` when the payload contains a DTD or entity."""
    for variant in _decoded_variants(content):
        if _XML_DECLARATION_RE.search(variant):
            raise ValueError(
                "Feed contains a prohibited DTD or entity declaration."
            )


def validated_public_link(href):
    """Return ``href`` when it is a public HTTP(S) URL, otherwise ``None``.

    Feed entries are attacker influenced, so a link is only stored when it is
    a syntactically valid public web address.  Anything else (non HTTP(S)
    schemes, embedded credentials, private/loopback literals, malformed
    hosts) is dropped instead of being persisted for later retrieval.
    """
    if not isinstance(href, str):
        return None
    candidate = href.strip()
    if not candidate:
        return None
    try:
        _parsed, host, is_ip_literal = safe_fetch.validate_url(candidate)
    except safe_fetch.SafeFetchError:
        return None
    if is_ip_literal:
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            return None
        if not address.is_global:
            return None
    return candidate


def clean_text(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def collect_subreddit(name):
    if not isinstance(name, str) or not _SUBREDDIT_RE.fullmatch(name):
        raise ValueError("Invalid subreddit name.")
    url = f"https://www.reddit.com/r/{name}/hot.rss?limit=25"

    print(f"\nCollecting r/{name} ...")

    response = safe_fetch.safe_get(
        url,
        headers=HEADERS,
        timeout=(5, 25),
        max_body_bytes=MAX_FEED_BYTES,
        max_duration=MAX_FETCH_DURATION_SECONDS,
        allowed_content_types=FEED_CONTENT_TYPES,
        max_attempts=1,
    )

    response.raise_for_status()
    content = response.content
    if len(content) > MAX_FEED_BYTES:
        raise ValueError("Feed exceeds the configured size limit.")
    reject_xml_declarations(content)

    try:
        root = ET.fromstring(content)
    except ET.ParseError as error:
        raise ValueError("Feed is not well-formed XML.") from error
    entries = root.findall(f"{ATOM}entry")

    results = []

    for position, entry in enumerate(entries, start=1):
        title = entry.findtext(f"{ATOM}title", default="")

        link_element = entry.find(f"{ATOM}link")
        link = (
            link_element.get("href", "")
            if link_element is not None
            else ""
        )

        published = entry.findtext(
            f"{ATOM}published",
            default=""
        )

        summary = entry.findtext(
            f"{ATOM}content",
            default=""
        )

        if not summary:
            summary = entry.findtext(
                f"{ATOM}summary",
                default=""
            )

        if not title or not link:
            continue

        safe_link = validated_public_link(link)
        if safe_link is None:
            continue

        results.append({
            "topic": clean_text(title),
            "source": f"r/{name}",
            "source_rank": position,
            "published": published,
            "url": safe_link,
            "summary": clean_text(summary),
            "collected_at": datetime.now(
                timezone.utc
            ).isoformat()
        })

    print(f"Found {len(results)} posts.")
    return results


def collect_all():
    all_posts = []
    failed_sources = []

    for subreddit in SUBREDDITS:
        try:
            posts = collect_subreddit(subreddit)
            all_posts.extend(posts)

            # Avoid sending requests too quickly.
            time.sleep(2)

        except Exception as error:
            print(f"Could not collect r/{subreddit}: {error}")
            failed_sources.append({
                "source": subreddit,
                "error": str(error)
            })

    # Remove duplicate links.
    unique = {}
    for post in all_posts:
        unique[post["url"]] = post

    all_posts = list(unique.values())

    # Keep the original order from each hot feed.
    all_posts.sort(
        key=lambda item: item["source_rank"]
    )

    output = {
        "collected_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "total_posts": len(all_posts),
        "failed_sources": failed_sources,
        "posts": all_posts
    }

    filename = OUTPUT_DIR / "latest_trends.json"

    filename.write_text(
        json.dumps(output, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )

    print("\n==============================")
    print("TREND COLLECTION COMPLETE")
    print("==============================")
    print("Total posts:", len(all_posts))
    print("Saved to:", filename)

    for number, post in enumerate(all_posts[:15], start=1):
        print(
            f"\n{number}. {post['topic']}\n"
            f"   Source: {post['source']}\n"
            f"   Link: {post['url']}"
        )

    if failed_sources:
        print("\nSome sources could not be accessed.")
        print("Check the errors above.")

    return filename


if __name__ == "__main__":
    collect_all()
