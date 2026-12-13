import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import artifact_safety
from ai.gemini_client import ask_gemini  # re-exported for verification callers
from video.kimi_client import ask_kimi

BASE_DIR = Path.home() / "SocialAI-Zero"
ENV_FILE = BASE_DIR / ".env"
SYSTEM_PROMPT = BASE_DIR / "ai" / "system_prompt.txt"
OUTPUT_DIR = BASE_DIR / "output" / "posts"
CONTENT_OUTPUT_DIR = BASE_DIR / "output" / "content"

REQUIRED_SECTIONS = (
    "TREND ANGLE",
    "AUDIENCE INTEREST",
    "HONEST HOOK",
    "FACEBOOK CAPTION",
    "5 HASHTAGS",
    "IMAGE PROMPT",
)
REQUIRED_HASHTAG_COUNT = 5


def safe_candidate_directory_name(candidate_id):
    """Return a safe directory name, or None if the ID is not safe."""
    if not isinstance(candidate_id, str):
        return None
    cleaned = candidate_id.strip()
    if not cleaned or cleaned in {".", ".."}:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_-]+", cleaned):
        return None
    return cleaned


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _relative_path(path):
    try:
        return Path(path).relative_to(BASE_DIR).as_posix()
    except ValueError:
        return str(path)


def extract_section(content, section_name):
    """Extract one generated section without inventing content."""
    if not isinstance(content, str):
        return None
    pattern = re.compile(
        rf"^[ \t]*{re.escape(section_name)}:[ \t]*\r?\n(.*?)"
        r"(?=^[A-Za-z0-9][A-Za-z0-9 ()/-]*:|\Z)",
        flags=re.IGNORECASE | re.MULTILINE | re.DOTALL,
    )
    match = pattern.search(content)
    if not match:
        return None
    text = match.group(1).strip()
    return text or None


def _join_sections(*values):
    parts = [value for value in values if value]
    return "\n\n".join(parts).strip() or None


def parse_hashtags(value):
    """Return hashtag tokens from a generated section, preserving order."""
    if not value:
        return None
    tags = re.findall(r"#[A-Za-z0-9_]+", str(value))
    return tags or None


def _strip_trailing_hashtag_block(text):
    """Remove trailing hashtag-only lines without touching paragraph breaks."""
    if not isinstance(text, str):
        return text
    lines = text.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    changed = True
    while changed and lines:
        changed = False
        tokens = lines[-1].strip().split()
        if tokens and all(
            token.startswith("#") and len(token) > 1 for token in tokens
        ):
            lines.pop()
            changed = True
            while lines and not lines[-1].strip():
                lines.pop()
    return "\n".join(lines).strip()


def _append_hashtags_once(text, hashtags):
    """Append one hashtag line to a caption, removing any trailing copy first."""
    base = _strip_trailing_hashtag_block(text)
    tags = [tag for tag in (hashtags or []) if tag]
    if not tags:
        return base or None
    block = " ".join(tags)
    return f"{base}\n\n{block}" if base else block


def _section_headings(content):
    """Return the ordered section headings present in generated content."""
    if not isinstance(content, str):
        return []
    pattern = re.compile(
        r"^[ \t]*([A-Za-z0-9][A-Za-z0-9 ()/-]*):[ \t]*$",
        flags=re.MULTILINE,
    )
    return [match.group(1).strip().upper() for match in pattern.finditer(content)]


def validate_generated_content(content):
    """Validate the restored six-section contract without rewriting content."""
    headings = _section_headings(content)
    reasons = []
    if not isinstance(content, str) or not content.strip():
        return {
            "ok": False, "section_count": 0, "headings": [],
            "hashtags": [], "reasons": ["empty_content"],
        }

    for section in REQUIRED_SECTIONS:
        if section not in headings:
            reasons.append("missing_section")
    # Optional video-detail subsections may appear after IMAGE PROMPT
    # (the prompt asks for labeled VIDEO PROMPT DETAILS lines; models
    # sometimes emit them as headings). They do not break the contract.
    _core_headings = [
        h for h in headings if h not in ("VIDEO PROMPT DETAILS", "SCENES")
    ]
    if headings and _core_headings != list(REQUIRED_SECTIONS):
        reasons.append("section_order")

    tags = parse_hashtags(extract_section(content, "5 HASHTAGS"))
    if tags is None or len(tags) != REQUIRED_HASHTAG_COUNT:
        reasons.append("hashtag_count")
    if tags and len({tag.lower() for tag in tags}) != len(tags):
        reasons.append("duplicate_hashtag")
    if tags and any(not re.fullmatch(r"#[A-Za-z0-9_]+", tag) for tag in tags):
        reasons.append("invalid_hashtag")

    return {
        "ok": not reasons,
        "section_count": len(headings),
        "headings": headings,
        "hashtags": tags or [],
        "reasons": reasons,
    }


def extract_platform_sections(content):
    """Split generated content into platform captions.

    The restored six-section contract contains one Facebook caption and a
    five-hashtag section.   Legacy expanded content with Instagram/YouTube
    sections is still parsed without invention.
    """
    facebook_base = extract_section(content, "FACEBOOK CAPTION")
    instagram_base = extract_section(content, "INSTAGRAM CAPTION")
    visual = extract_section(content, "INSTAGRAM VISUAL CONCEPT")
    youtube = _join_sections(
        extract_section(content, "YOUTUBE TITLE"),
        extract_section(content, "YOUTUBE DESCRIPTION"),
        extract_section(content, "YOUTUBE KEYWORDS"),
    )
    hashtags = parse_hashtags(extract_section(content, "5 HASHTAGS"))
    five_tags = hashtags if hashtags and len(hashtags) == REQUIRED_HASHTAG_COUNT else None

    if five_tags:
        base = _strip_trailing_hashtag_block(facebook_base) if facebook_base else None
        facebook = _append_hashtags_once(base, five_tags)
        if instagram_base:
            instagram_caption = _append_hashtags_once(
                _strip_trailing_hashtag_block(instagram_base), five_tags
            )
            instagram = _join_sections(instagram_caption, visual)
        else:
            # The six-section contract has a single caption; reuse it for the
            # Instagram platform file rather than inventing new wording.
            instagram = _append_hashtags_once(base, five_tags)
    else:
        facebook = (
            _strip_trailing_hashtag_block(facebook_base) if facebook_base else None
        )
        instagram = _join_sections(
            _strip_trailing_hashtag_block(instagram_base), visual
        )

    return {
        "facebook": facebook,
        "instagram": instagram,
        "youtube": youtube,
        "hashtags": hashtags,
    }


def _write_json_atomic(path, data, base_dir=None):
    """Atomically write JSON with a unique owner-only temporary file."""
    target = Path(path)
    root = Path(base_dir) if base_dir is not None else CONTENT_OUTPUT_DIR
    artifact_safety.atomic_write_text(
        target,
        json.dumps(data, indent=2, ensure_ascii=False),
        root,
    )


def _write_file_atomically(path, text, base_dir=None):
    """Atomically write ``text`` with a unique owner-only temporary file."""
    target = Path(path)
    root = Path(base_dir) if base_dir is not None else CONTENT_OUTPUT_DIR
    artifact_safety.atomic_write_text(target, text, root)


def read_content_manifest(candidate_id):
    """Read a candidate's content manifest, or None."""
    safe_id = safe_candidate_directory_name(candidate_id)
    if safe_id is None:
        return None
    manifest_path = CONTENT_OUTPUT_DIR / safe_id / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def update_content_manifest(
    candidate_id,
    content_status=None,
    image_status=None,
    image_path=None,
    last_error=None,
    platform_updates=None,
):
    """Atomically update a candidate manifest after content/image storage."""
    safe_id = safe_candidate_directory_name(candidate_id)
    if safe_id is None:
        return None
    manifest_path = CONTENT_OUTPUT_DIR / safe_id / "manifest.json"
    if not manifest_path.is_file():
        return None
    lock_path = CONTENT_OUTPUT_DIR / ".locks" / f"{safe_id}.lock"
    with artifact_safety.artifact_lock(lock_path):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(manifest, dict):
            return None
        manifest["updated_at"] = _utc_now()
        if content_status is not None:
            manifest["content_status"] = content_status
        if image_status is not None:
            manifest["image_status"] = image_status
        if image_path is not None:
            manifest["image_path"] = _relative_path(image_path)
        if last_error is not None:
            manifest["last_error"] = last_error
        elif image_status == "COMPLETED":
            manifest["last_error"] = None
        if isinstance(platform_updates, dict):
            manifest.update(platform_updates)
        _write_json_atomic(
            manifest_path,
            manifest,
            CONTENT_OUTPUT_DIR,
        )
    return manifest


def _ask_content_model(prompt, *, max_tokens=1200, system_file=None, system_instruction=None):
    """Generate content text with the configured creative model.

    Default is Google AI Studio (Gemini), already configured for
    review/research/evidence. Set SOCIALAI_CONTENT_PROVIDER=kimi to opt
    back into the Moonshot/Kimi client.
    """
    provider = os.environ.get("SOCIALAI_CONTENT_PROVIDER", "gemini").strip().lower()
    if provider == "kimi":
        print("\nSocialAI Zero is creating content with Kimi...", flush=True)
        return ask_kimi(
            prompt,
            max_tokens=max_tokens,
            system_file=system_file,
            system_instruction=system_instruction,
        )
    if provider != "gemini":
        raise ValueError(f"Unsupported SOCIALAI_CONTENT_PROVIDER: {provider!r}")
    print(
        "\nSocialAI Zero is creating content with Gemini (Google AI Studio)...",
        flush=True,
    )
    return ask_gemini(
        prompt,
        max_tokens=max_tokens,
        system_file=system_file,
        system_instruction=system_instruction,
    )


def generate_content(topic, trend_context=""):
    if not topic or not topic.strip():
        raise ValueError("Please provide a topic.")

    prompt = f"""Create an original social media content package.

TOPIC:
{topic.strip()}

ADDITIONAL TREND CONTEXT:
{trend_context or "No additional context supplied. Do not assume this topic is trending."}

REQUIREMENTS:
- Follow the six-section format in your system instructions exactly.
- Use the post-type-specific psychological strategy in the supplied context.
- Return exactly five relevant hashtags in the `5 HASHTAGS:` section and append them once to the final platform caption.
- Never invent facts, statistics, popularity, or audience reactions.
- Use only dates, statistics, numbers and model versions found in the verified facts from research. Do not lift them from the suggested hook, trend angle or unverified claims.
- Do not call something viral or trending unless the supplied evidence supports it.
- Keep the hook specific, natural, truthful, and interesting; never manufacture urgency, popularity, virality, scarcity, or facts.
- Write natural conversational English. Sound like an informed technology enthusiast explaining the story to another person, not like a polished press release.
- Ground the opening in a specific observation from the evidence and end naturally on an implication or question, not a generic summary.
- Vary sentence length and paragraph rhythm. Use direct explanations, simple words and natural transitions instead of a fixed caption formula.
- Prefer commas for natural pauses and periods for clear boundaries. Avoid em dashes and unnecessary semicolons. Use colons only for a real explanation or list, and keep parentheses rare. Do not add grammatical mistakes on purpose.
- Source quotations, code, technical identifiers and URLs are exempt from those punctuation defaults.
- Avoid generic AI phrases, stock transitions and repeated "Here's why it matters" phrasing. Specific detail beats exaggerated adjectives.
- In the FACEBOOK CAPTION, write six short paragraphs when the story has room: paragraph 1 is the hook, paragraph 2 carries FOLLOW, paragraph 3 carries REACT, paragraph 4 carries SHARE, paragraph 5 adds context or limits, and paragraph 6 closes with the COMMENT question.
- Vary paragraph length so the caption does not become six one-sentence invitations; at least two middle paragraphs should carry two or three natural sentences.
- In paragraph 2, use an explicit follow phrase such as "follow Randomly Wired for more breakdowns" or "you can follow Randomly Wired"; do not replace it with a passive statement about where you write.
- In paragraph 3, use an explicit reaction phrase such as "a reaction is enough" or "let me know with a reaction"; do not replace it with a general statement of curiosity.
- In paragraph 4, use an explicit share phrase such as "send this to a teammate" or "worth sharing with someone"; do not replace it with a passive statement about who might appreciate the post.
- Use the distributed engagement plan in the supplied context: invite readers to FOLLOW for relevant technology content, invite a natural REACT, explain who could benefit from a SHARE, and close with a meaningful story-specific COMMENT question.
- Place these invitations in different paragraphs when the story has room; never put all four in one paragraph, never demand all four to participate, and omit any invitation that would interrupt a technical explanation.
- Treat the planned invitations as intentions, not fixed wording. Rewrite them into the conversation so they do not all open the same way. Do not use generic filler such as "like, share and follow", fake urgency, or unsupported promises about future content.
- Preserve paragraph breaks and never append a duplicate hashtag block.
- Make the image prompt visually specific and suitable for an image-generation model.
- If research is unavailable, still create a cautious, useful package based on the topic. Focus on analysis, context, practical implications and open questions rather than unverified news details.
- If the supplied context is insufficient, do not invent specifics; clearly label uncertainty and omit unsupported claims.

Create the content package now.
"""

    return _ask_content_model(prompt, max_tokens=1200, system_file=str(SYSTEM_PROMPT))


def save_content(topic, content, candidate_id=None):
    safe_id = (
        safe_candidate_directory_name(candidate_id)
        if candidate_id is not None
        else None
    )
    if candidate_id is not None and safe_id is None:
        raise ValueError("Invalid candidate_id for content directory.")

    if safe_id is None:
        filename = OUTPUT_DIR / f"post_{time.time_ns()}.txt"
        artifact_safety.atomic_write_text(
            filename,
            f"TOPIC: {topic}\n\n{content}\n",
            OUTPUT_DIR,
        )
        print("\nContent saved to:")
        print(filename)
        return filename

    content_dir = CONTENT_OUTPUT_DIR / safe_id
    content_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    content_dir = artifact_safety.resolve_within(
        content_dir,
        CONTENT_OUTPUT_DIR,
    )
    lock_path = CONTENT_OUTPUT_DIR / ".locks" / f"{safe_id}.lock"
    with artifact_safety.artifact_lock(lock_path):
        full_path = content_dir / "full_content.txt"
        _write_file_atomically(full_path, content, CONTENT_OUTPUT_DIR)

        platform_files = {
            "facebook": "facebook.md",
            "instagram": "instagram.md",
            "youtube": "youtube.md",
        }
        sections = extract_platform_sections(content)
        paths = {
            "full_content": _relative_path(full_path)
        }
        for key, filename in platform_files.items():
            section = sections.get(key)
            if section:
                file_path = content_dir / filename
                _write_file_atomically(
                    file_path,
                    section + "\n",
                    CONTENT_OUTPUT_DIR,
                )
                paths[key] = _relative_path(file_path)

        # The restored six-section contract has one caption plus hashtags;
        # Instagram is derived from that caption. YouTube is optional legacy
        # output and must not make a valid six-section package look incomplete.
        required_missing = [
            key for key in ("facebook", "instagram") if key not in paths
        ]
        now = _utc_now()
        manifest = {
            "candidate_id": safe_id,
            "created_at": now,
            "updated_at": now,
            "content_status": "PARTIAL" if required_missing else "COMPLETED",
            "image_status": "NOT_STARTED",
            "content_paths": {
                "full_content": paths.get("full_content"),
                "facebook": paths.get("facebook"),
                "instagram": paths.get("instagram"),
                "youtube": paths.get("youtube"),
            },
            "image_path": None,
            "last_error": None,
        }
        _write_json_atomic(
            content_dir / "manifest.json",
            manifest,
            CONTENT_OUTPUT_DIR,
        )

    print("\nContent saved to:")
    print(full_path)
    if required_missing:
        print("Missing platform files:", ", ".join(required_missing))

    return full_path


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
- Use the six-section package format, then add the two verification sections below.
- Include exactly five relevant hashtags in `5 HASHTAGS:` and append that block once to the final platform caption.
- Hooks must be specific, natural, and truthful; never manufacture urgency, popularity, virality, scarcity, or facts.
- For technology/AI news, analyze before writing: what changed, who claimed or shipped it, the concrete numbers/dates/versions supported by the report, the comparison baseline, company-reported versus independently verified status, the main limitation, and why the audience should care.
- `IMAGE PROMPT:` must start with one detailed image-generation prompt, then labeled `VIDEO PROMPT DETAILS:` lines for a vertical 1080x1920, about-35-second news video: `Hook:` exact 3-5 word on-screen hook; `Scenes:` s1 hook / s2 what happened / s3 numbers or how-it-works / s4 why it matters / s5 takeaway, each with exact on-screen text (verified facts only) and a short visual idea; `Archetype:` exactly one of kinetic-type explainer, vox collage, product teardown, anatomy diagram, factory process, tiny-charts, seecode diagram, anima-style character motion; `Charts:` chart type and verbatim values for every number, or `none - no supported numbers`; `Voiceover tone:` Pocket TTS newsreader pace/tone; `Music/SFX:` lofi mood and any whoosh/pop/tick cues, never over narration words. Use the Laser Arcade Nights palette (#101020 background, #12E2A3 mint, #2CE8F5 cyan, #FF006E magenta, #FFBE0B amber) for image/video visuals in every draft. Assign each video scene an engine (givemotion captions/charts, hyperframes kinetic titles, motion canvas diagrams, remotion/animate/bang-motion/vox-explainer/seecode as fits) and use the whole toolset on every video.

Return these sections:
TREND ANGLE:
AUDIENCE INTEREST:
HONEST HOOK:
FACEBOOK CAPTION:
5 HASHTAGS:
IMAGE PROMPT:
CLAIMS OR NAMES TO VERIFY:
SOURCE NOTES:

Create the draft now.
"""

    system_instruction = """You are an evidence-conscious social media editor.
Use only the supplied research. Never invent facts or present unsupported
claims as established. Preserve uncertainty and flag verification needs."""

    draft = _ask_content_model(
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
