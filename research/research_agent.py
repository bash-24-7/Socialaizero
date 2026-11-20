import json
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

from ai.gemini_client import ask_gemini
from research.web_search import search_web, read_page

BASE_DIR = Path.home() / "SocialAI-Zero"
SYSTEM_FILE = BASE_DIR / "research" / "research_system.txt"
ENV_FILE = BASE_DIR / ".env"
OUTPUT_DIR = BASE_DIR / "output" / "research"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

load_dotenv(dotenv_path=ENV_FILE)

RESEARCH_TEMPERATURE = 0.3

MAX_PAGES = 4
MAX_TEXT_PER_PAGE = 1800


def clean_queries(raw, topic):
    """Extract up to two useful search queries from Gemini's response."""

    queries = []

    for line in raw.splitlines():
        line = line.strip()
        line = re.sub(r"^[\s\-*0-9.)]+", "", line)
        line = line.strip().strip('"').strip("'")

        if not line:
            continue

        if len(line) < 12 or len(line) > 180:
            continue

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


def compact_sources(sources):
    """Prepare dated, freshness-labeled evidence for Gemini."""

    return [
        {
            "title": source["title"][:160],
            "url": source["url"],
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

    if not raw_date:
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


def save_report(topic, report, sources, status, error=None):
    filename = OUTPUT_DIR / f"research_{time.time_ns()}.json"

    data = {
        "topic": topic,
        "status": status,
        "research_completed_at": time.strftime(
            "%Y-%m-%d %H:%M:%S"
        ),
        "report": report,
        "sources": sources,
        "error": error
    }

    filename.write_text(
        json.dumps(data, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )

    return filename


def research_topic(topic, extra_context=""):
    if not os.getenv("GEMINI_API_KEY"):
        raise RuntimeError(
            "Gemini API key not found. Check SocialAI-Zero/.env"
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
                    limit=5,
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
                    page = read_page(url, topic=topic)
                except Exception as page_error:
                    print("Page error:", page_error)
                    continue

                if not page or not page.get("text"):
                    continue

                final_url = page.get("url") or url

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

                sources.append({
                    "title": (
                        page.get("title")
                        or result.get("title", "")
                    ),
                    "url": final_url,
                    "publisher_domain": final_host,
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

        report = {
            "topic": topic,
            "summary": summary,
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
            "sources_used": [
                source["url"] for source in sources
            ]
        }

    filename = save_report(
        topic,
        report,
        sources,
        status,
        error_message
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
