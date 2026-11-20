import json
import re
from datetime import datetime, timezone
from pathlib import Path

from ai.content_approval import check_content_approval
from ai.content_writer import generate_content, save_content

BASE_DIR = Path.home() / "SocialAI-Zero"
CANDIDATE_FILE = BASE_DIR / "output" / "trends" / "captured_posts.json"


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def extract_image_prompt(content):
    """Return the IMAGE PROMPT section of generated content, if present."""
    if not isinstance(content, str):
        return None

    match = re.search(
        r"^[ \t]*IMAGE PROMPT:[ \t]*\r?\n(.*?)"
        r"(?=^[A-Z][A-Z0-9 ()/-]*:|\Z)",
        content,
        flags=re.IGNORECASE | re.MULTILINE | re.DOTALL,
    )
    if not match:
        return None

    prompt = re.sub(r"\s+", " ", match.group(1)).strip()
    return prompt or None


def _load_research(post):
    """Load completed research if available; never block content on it."""
    report_path = post.get("research_report")

    if not report_path:
        return None, "No research report was completed."

    research_file = Path(report_path)

    if not research_file.is_file():
        return None, f"Research report not found: {research_file}"

    try:
        research = load_json(research_file)
    except (OSError, json.JSONDecodeError) as error:
        return None, f"Research report could not be read: {error}"

    if research.get("status") != "completed":
        return None, "Research report is not completed."

    return research, None


def build_context(post):
    """Build the content prompt context from AI review and optional research."""
    research, research_error = _load_research(post)

    verification = post.get("evidence_verification")
    if not isinstance(verification, dict) or not verification:
        verification = None

    ai_review = post.get("ai_review")
    if not isinstance(ai_review, dict):
        ai_review = {}

    sources = []
    if research:
        sources = [
            {
                "title": source.get("title", ""),
                "url": source.get("url", ""),
                "page_text": source.get("page_text", "")[:1800],
            }
            for source in research.get("sources", [])
            if isinstance(source, dict)
        ]

    report = research.get("report", {}) if research else {}
    if not isinstance(report, dict):
        report = {}

    editorial_rules = [
        "Do not repeat unsupported claims from the original post.",
        "Do not describe a topic as trending without trend evidence.",
        "Do not invent dates, statistics, quotations, or product features.",
        "If evidence is insufficient for a specific claim, omit that claim.",
        "Create original, useful content rather than copying the source.",
    ]

    if research:
        editorial_rules.insert(
            0,
            "Use only facts supported by the research evidence.",
        )
    else:
        editorial_rules.insert(
            0,
            "No independent research is available. Treat the original post as "
            "an unverified tip, not as established fact.",
        )
        editorial_rules.append(
            "Avoid specific numbers, dates, quotations, product features, and "
            "absolute claims unless they are explicitly present in the "
            "original post; label them as unverified or omit them."
        )

    if ai_review.get("misleading_or_unverifiable_claim"):
        editorial_rules.append(
            "The AI reviewer flagged a misleading or unverifiable claim. Do "
            "not repeat it as fact; clearly label the uncertainty or omit it."
        )

    context = {
        "original_post": post.get("text", ""),
        "ai_review": {
            "status": post.get("ai_review_status") or ai_review.get("status"),
            "reason": ai_review.get("reason", ""),
            "topic_relevance": ai_review.get("topic_relevance"),
            "trend_evidence": ai_review.get("trend_evidence"),
            "freshness": ai_review.get("freshness"),
            "factual_reliability": ai_review.get("factual_reliability"),
            "content_opportunity": ai_review.get("content_opportunity"),
            "misleading_or_unverifiable_claim": ai_review.get(
                "misleading_or_unverifiable_claim", False
            ),
            "evidence_limitations": ai_review.get("evidence_limitations", []),
        },
        "research_available": research is not None,
        "research_error": research_error,
        "research_report": report,
        "verified_evidence": verification,
        "sources": sources,
        "editorial_rules": editorial_rules,
    }

    return json.dumps(context, ensure_ascii=False, indent=2)


def save_candidates(posts):
    temporary = CANDIDATE_FILE.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(posts, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    temporary.replace(CANDIDATE_FILE)


def generate_approved_content(generate_images=True, require_verification=None):
    if not CANDIDATE_FILE.is_file():
        raise FileNotFoundError(CANDIDATE_FILE)

    posts = load_json(CANDIDATE_FILE)

    if not isinstance(posts, list):
        raise ValueError("Candidate file must contain a JSON list.")

    generated = 0
    blocked = 0
    errors = 0

    for index, post in enumerate(posts):
        if not isinstance(post, dict):
            continue

        if post.get("content_generation_status") == "COMPLETED":
            continue

        approval = check_content_approval(
            post,
            require_verification=require_verification,
        )

        if not approval["approved"]:
            blocked += 1
            post["content_approval"] = approval
            post["content_approval_mode"] = approval["mode"]
            post["content_approval_status"] = approval["status"]
            save_candidates(posts)

            print(f"\nCandidate {index + 1}: BLOCKED")
            for reason in approval["reasons"]:
                print("-", reason)
            continue

        print(f"\nCandidate {index + 1}: APPROVED")
        print("Approval mode:", approval["mode"])
        for note in approval["notes"]:
            print("Note:", note)
        print("Preparing original content...")

        post["content_approval"] = approval
        post["content_approval_mode"] = approval["mode"]
        post["content_approval_status"] = approval["status"]
        post["content_approved_at"] = datetime.now(timezone.utc).isoformat()

        try:
            context = build_context(post)
            topic = post.get("text", "").strip()

            if not topic:
                raise ValueError("Candidate has no topic text.")

            content = generate_content(topic, context)

            if not isinstance(content, str) or len(content.strip()) < 100:
                raise ValueError("Generated content is empty or too short.")

            output_path = save_content(topic, content)

            post["content_generation_status"] = "COMPLETED"
            post["content_generated_at"] = datetime.now(timezone.utc).isoformat()
            post["generated_content_path"] = str(output_path)

            if generate_images:
                image_prompt = extract_image_prompt(content)
                if not image_prompt:
                    post["image_generation_status"] = "NO_PROMPT"
                    print("No IMAGE PROMPT section found; image skipped.")
                else:
                    try:
                        # Imported lazily: image generation uses the Hugging
                        # Face Space only for approved content.
                        from image.image_generator import generate_image

                        image_path = generate_image(image_prompt)
                        post["image_generation_status"] = "COMPLETED"
                        post["generated_image_path"] = str(image_path)
                        print("Image saved:", image_path)
                    except Exception as image_error:
                        post["image_generation_status"] = "ERROR"
                        post["image_generation_error"] = str(image_error)[:500]
                        print("Image generation error:", image_error)

            save_candidates(posts)

            generated += 1
            print("Content saved:", output_path)

        except Exception as error:
            post["content_generation_status"] = "ERROR"
            post["content_generation_error"] = str(error)[:500]
            save_candidates(posts)

            errors += 1
            print("Generation error:", error)

    print("\nContent generation summary")
    print("Generated:", generated)
    print("Blocked:", blocked)
    print("Errors:", errors)
    print("Nothing was published.")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description=(
            "Generate review-ready content for approved candidates. "
            "Nothing is published."
        )
    )
    parser.add_argument(
        "--strict-evidence",
        action="store_true",
        default=None,
        help=(
            "Require completed research and VERIFIED_FOR_CONTENT evidence. "
            "Default: AI review only."
        ),
    )
    parser.add_argument(
        "--no-images",
        action="store_true",
        help="Skip Hugging Face image generation.",
    )
    args = parser.parse_args()

    generate_approved_content(
        generate_images=not args.no_images,
        require_verification=args.strict_evidence,
    )
