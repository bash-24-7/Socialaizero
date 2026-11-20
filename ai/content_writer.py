import time
from pathlib import Path

from ai.gemini_client import ask_gemini  # re-exported for existing callers

BASE_DIR = Path.home() / "SocialAI-Zero"
ENV_FILE = BASE_DIR / ".env"
SYSTEM_PROMPT = BASE_DIR / "ai" / "system_prompt.txt"
OUTPUT_DIR = BASE_DIR / "output" / "posts"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def generate_content(topic, trend_context=""):
    if not topic or not topic.strip():
        raise ValueError("Please provide a topic.")

    prompt = f"""Create an original social media content package.

TOPIC:
{topic.strip()}

ADDITIONAL TREND CONTEXT:
{trend_context or "No additional context supplied. Do not assume this topic is trending."}

REQUIREMENTS:
- Follow every section in your system instructions, including Facebook, Instagram, YouTube and the single IMAGE PROMPT.
- Never invent facts, statistics, popularity, or audience reactions.
- Do not call something viral or trending unless the supplied evidence supports it.
- Keep the hook interesting but honest.
- Make the caption natural, useful, and emotionally engaging.
- Use relevant hashtags only.
- Make the image prompt visually specific and suitable for an image-generation model.
- If research is unavailable, still create a cautious, useful package based on the topic. Focus on analysis, context, practical implications and open questions rather than unverified news details.
- If the supplied context is insufficient, do not invent specifics; clearly label uncertainty and omit unsupported claims.

Create the content package now.
"""

    print("\nSocialAI Zero is creating content with Gemini...", flush=True)

    return ask_gemini(prompt, max_tokens=1200)


def save_content(topic, content):
    filename = OUTPUT_DIR / f"post_{time.time_ns()}.txt"

    filename.write_text(
        f"TOPIC: {topic}\n\n{content}\n",
        encoding="utf-8",
    )

    print("\nContent saved to:")
    print(filename)

    return filename


def generate_caption(topic, platform="Facebook", tone="inspiring"):
    context = (
        f"Target platform: {platform}. "
        f"Preferred tone: {tone}."
    )
    return generate_content(topic, context)


def save_caption(topic, caption, platform="Facebook"):
    return save_content(
        topic,
        f"PLATFORM: {platform}\n\n{caption}",
    )


def generate_research_draft(report_path):
    """Create an unpublished draft grounded in a completed research report."""
    import json

    report_file = Path(report_path)
    if not report_file.is_file():
        raise FileNotFoundError(f"Research report not found: {report_file}")

    data = json.loads(report_file.read_text(encoding="utf-8"))
    if data.get("status") != "completed":
        raise ValueError("Only completed research reports can be used.")

    report = data.get("report") or {}
    sources = data.get("sources") or []
    if not report or not sources:
        raise ValueError("The report or its source list is empty.")

    source_details = []
    for index, source in enumerate(sources, 1):
        source_details.append(
            f"{index}. {source.get('title', 'Untitled source')}\n"
            f"URL: {source.get('url', 'Unavailable')}\n"
            f"Relevant text: {(source.get('page_text') or source.get('search_snippet') or 'No extracted text')[:1800]}"
        )

    prompt = f"""Create an original, useful social media content package
based ONLY on the supplied research report.

RESEARCH TOPIC:
{data.get('topic', 'Not specified')}

RESEARCH FINDINGS:
{json.dumps(report, ensure_ascii=False, indent=2)}

SOURCE DETAILS:
{chr(10).join(source_details)}

CONTENT RULES:
- Do not present an unsupported ranking, superlative, or popularity claim as fact.
- Reframe rankings into practical task-based guidance where appropriate.
- Do not claim that the sources prove a broad trend.
- Do not invent features, statistics, comparisons, or audience reactions.
- Distinguish supported facts from suggestions or opinions.
- If a product name or claim is not clearly supported, flag it for verification.
- Do not describe a source as confirming a claim unless its supplied details support that exact claim.
- Make the post useful without exaggeration.
- Include a concise source and verification note.
- This is a draft for human review, not an approved publication.

Return these sections:
TREND ANGLE:
AUDIENCE INTEREST:
HONEST HOOK:
FACEBOOK CAPTION:
5 HASHTAGS:
INSTAGRAM CAPTION:
INSTAGRAM VISUAL CONCEPT:
YOUTUBE TITLE:
YOUTUBE DESCRIPTION:
YOUTUBE KEYWORDS:
IMAGE PROMPT:
CLAIMS OR NAMES TO VERIFY:
SOURCE NOTES:

Create the draft now.
"""

    system_instruction = """You are an evidence-conscious social media editor.
Use only the supplied research. Never invent facts or present unsupported
claims as established. Preserve uncertainty and flag verification needs."""

    print("\nCreating an unpublished research-based draft with Gemini...", flush=True)
    draft = ask_gemini(
        prompt,
        max_tokens=1800,
        system_instruction=system_instruction,
    )

    output_dir = BASE_DIR / "output" / "research_drafts"
    output_dir.mkdir(parents=True, exist_ok=True)
    filename = output_dir / f"research_draft_{time.time_ns()}.txt"

    filename.write_text(
        "STATUS: NOT VERIFIED FOR PUBLICATION\n"
        f"RESEARCH REPORT: {report_file}\n"
        f"TOPIC: {data.get('topic', 'Not specified')}\n\n"
        "=== AI-GENERATED DRAFT — HUMAN REVIEW REQUIRED ===\n\n"
        f"{draft}\n",
        encoding="utf-8",
    )

    print("\nUnpublished research draft saved to:")
    print(filename)
    return filename


if __name__ == "__main__":
    topic = input("Enter a topic: ").strip()

    if not topic:
        print("Please enter a topic.")
    else:
        try:
            content = generate_content(topic)
            print("\n" + content)
            save_content(topic, content)
        except Exception as error:
            print("\nERROR:", error)
