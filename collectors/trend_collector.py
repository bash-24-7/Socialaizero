
import json
import re
import time
import requests
import xml.etree.ElementTree as ET

from pathlib import Path
from datetime import datetime, timezone
from html import unescape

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


def clean_text(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def collect_subreddit(name):
    url = f"https://www.reddit.com/r/{name}/hot.rss?limit=25"

    print(f"\nCollecting r/{name} ...")

    response = requests.get(
        url,
        headers=HEADERS,
        timeout=25
    )

    response.raise_for_status()

    root = ET.fromstring(response.content)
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

        results.append({
            "topic": clean_text(title),
            "source": f"r/{name}",
            "source_rank": position,
            "published": published,
            "url": link,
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
