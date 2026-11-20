import json
from pathlib import Path

from research.research_agent import research_topic

BASE_DIR = Path.home() / "SocialAI-Zero"
CANDIDATE_FILE = BASE_DIR / "output" / "trends" / "captured_posts.json"

ELIGIBLE_STATUSES = {
    # Both statuses mean the AI review found the topic relevant. Research is
    # grounding; the default content gate trusts the AI review, while strict
    # mode can still require evidence verification.
    "APPROVED_FOR_RESEARCH",
    "NEEDS_VERIFICATION",
}


def save_candidates(posts):
    temporary = CANDIDATE_FILE.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(posts, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    temporary.replace(CANDIDATE_FILE)


def research_candidates():
    if not CANDIDATE_FILE.exists():
        raise FileNotFoundError(CANDIDATE_FILE)

    posts = json.loads(
        CANDIDATE_FILE.read_text(encoding="utf-8")
    )

    if not isinstance(posts, list):
        raise ValueError("Candidate file must contain a JSON list.")

    processed = 0

    for index, post in enumerate(posts):
        if not isinstance(post, dict):
            continue

        ai_status = post.get("ai_review_status")

        if ai_status not in ELIGIBLE_STATUSES:
            continue

        if post.get("research_status") in {
            "COMPLETED",
            "COMPLETED_PENDING_VERIFICATION",
            "PARTIAL",
        }:
            continue

        text = str(post.get("text", "")).strip()

        if not text:
            post["research_status"] = "SKIPPED_EMPTY_TEXT"
            save_candidates(posts)
            continue

        print(f"\n{'=' * 55}")
        print(f"Researching candidate {index + 1}/{len(posts)}")
        print("AI review:", ai_status)
        print("Post:", text[:350])

        try:
            context = (
                "This topic came from a captured social media post. "
                "The post itself is not proof of a trend. "
                "Find independent evidence, official announcements, "
                "reliable reporting, and relevant publication dates. "
                "Do not assume its claims are true. "
                "Assess whether the underlying subject is real and timely."
            )

            report, filename = research_topic(
                topic=text,
                extra_context=context,
            )

            report_path = Path(filename)
            saved_data = json.loads(
                report_path.read_text(encoding="utf-8")
            )
            research_status = saved_data.get("status", "partial")

            post["research_report"] = str(report_path)
            post["research_sources_count"] = len(
                saved_data.get("sources", [])
            )

            if research_status == "completed":
                # Research completed; evidence verification is optional.
                post["research_status"] = "COMPLETED"
            else:
                post["research_status"] = "PARTIAL"

            post.pop("research_error", None)

            print("Research status:", post["research_status"])
            print("Sources collected:", post["research_sources_count"])
            print("Saved report:", report_path)

        except Exception as error:
            post["research_status"] = "RESEARCH_ERROR"
            post["research_error"] = str(error)[:500]
            print("Research failed:", error)

        save_candidates(posts)
        processed += 1

    print(f"\nResearch pass finished. Processed: {processed}")
    print("Research is grounding only; the AI trend review is the approval gate.")
    print(
        "Run the pipeline with --strict-evidence to require independent "
        "evidence verification."
    )
    print("No content was generated or published.")


if __name__ == "__main__":
    research_candidates()
