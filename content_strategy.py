"""Post-type-aware content strategy for SocialAI Zero.

Classifies verified source stories into story types and produces a strategy
object (psychology, hook, caption structure, hashtags, image prompt, etc.).
Classification uses verified source evidence, never headline wording alone.
No external API calls; deterministic.
"""

from __future__ import annotations

import hashlib
import re

STORY_TYPES = (
    "AI_BREAKTHROUGH",
    "PRODUCT_LAUNCH_OR_FEATURE",
    "CYBERSECURITY_OR_PRIVACY",
    "COMPANY_OR_INDUSTRY_DEVELOPMENT",
    "ROBOTICS_OR_AUTOMATION",
    "RESEARCH_OR_SCIENTIFIC_DISCOVERY",
    "STATISTICS_OR_INDUSTRY_REPORT",
    "SOFTWARE_OR_PLATFORM_UPDATE",
    "CHIP_OR_HARDWARE_DEVELOPMENT",
    "MYSTERY_OR_UNEXPLAINED",
    "OTHER_TECHNOLOGY_NEWS",
    "NEEDS_REVIEW",
)

KEYWORD_SIGNALS = {
    "AI_BREAKTHROUGH": ("new ai", "breakthrough", "llm", "model released", "ai model", "foundation model", "generative ai", "neural"),
    "PRODUCT_LAUNCH_OR_FEATURE": ("launches", "introduces", "new feature", "announced", "unveils", "rolls out", "now available", "product"),
    "CYBERSECURITY_OR_PRIVACY": ("breach", "vulnerability", "cve", "security", "privacy", "hack", "phishing", "leak", "ransomware", "exploit"),
    "ROBOTICS_OR_AUTOMATION": ("robot", "robotics", "automation", "autonomous", "drone", "warehouse", "assembly"),
    "RESEARCH_OR_SCIENTIFIC_DISCOVERY": ("study", "research", "paper", "discovery", "findings", "scientific", "journal", "arxiv", "peer-reviewed"),
    "STATISTICS_OR_INDUSTRY_REPORT": ("report", "survey", "statistics", "market share", "percent", "growth rate", "forecast", "data shows"),
    "SOFTWARE_OR_PLATFORM_UPDATE": ("update", "patch", "version", "software", "platform", "ios", "android", "windows", "macos"),
    "CHIP_OR_HARDWARE_DEVELOPMENT": ("chip", "semiconductor", "gpu", "cpu", "processor", "silicon", "hardware", "tsmc", "nvidia", "amd"),
    "COMPANY_OR_INDUSTRY_DEVELOPMENT": ("acquisition", "merger", "funding", "layoffs", "reorg", "ceo", "company", "industry"),
    "MYSTERY_OR_UNEXPLAINED": ("mystery", "mysterious", "unexplained", "unsolved", "unknown cause", "puzzling"),
}

PSYCHOLOGY = {
    "AI_BREAKTHROUGH": ("wonder", "discovery", "possibility"),
    "PRODUCT_LAUNCH_OR_FEATURE": ("curiosity", "practical value", "desire to understand"),
    "CYBERSECURITY_OR_PRIVACY": ("risk awareness", "personal relevance", "self-protection"),
    "COMPANY_OR_INDUSTRY_DEVELOPMENT": ("competition", "consequences", "anticipation"),
    "ROBOTICS_OR_AUTOMATION": ("human relevance", "transformation", "possibility"),
    "RESEARCH_OR_SCIENTIFIC_DISCOVERY": ("intellectual curiosity", "discovery", "surprising implications"),
    "STATISTICS_OR_INDUSTRY_REPORT": ("comparison", "evidence", "unexpected insight"),
    "SOFTWARE_OR_PLATFORM_UPDATE": ("usefulness", "curiosity", "practical consequences"),
    "CHIP_OR_HARDWARE_DEVELOPMENT": ("technical progress", "capability", "competition", "real-world implications"),
    "OTHER_TECHNOLOGY_NEWS": ("curiosity", "understanding"),
    "MYSTERY_OR_UNEXPLAINED": ("honest suspense", "uncertainty", "careful curiosity"),
    "NEEDS_REVIEW": ("uncertainty",),
}

# Requested psychological intents, expressed as honest reader drivers rather
# than manufactured reactions. Mystery is the only intent that explicitly
# requires the caption to state what remains unknown.
PSYCHOLOGICAL_STRATEGY = {
    "interesting_development": {
        "drivers": ("curiosity", "discovery", "grounded novelty"),
        "rule": "Reveal a specific verified development and let its real significance create interest.",
        "require_uncertainty": False,
    },
    "useful_technology_news": {
        "drivers": ("practical value", "relevance", "usefulness"),
        "rule": "Explain what changed and what a reader can actually do or evaluate differently.",
        "require_uncertainty": False,
    },
    "scientific_discovery": {
        "drivers": ("surprise", "explanation", "evidence"),
        "rule": "Pair the surprising finding with a clear explanation and its stated limits.",
        "require_uncertainty": False,
    },
    "mystery": {
        "drivers": ("suspense", "uncertainty", "careful curiosity"),
        "rule": "Frame the unknown honestly; never imply a resolution the evidence does not support.",
        "require_uncertainty": True,
    },
}

_INTENT_BY_TYPE = {
    "AI_BREAKTHROUGH": "interesting_development",
    "PRODUCT_LAUNCH_OR_FEATURE": "useful_technology_news",
    "CYBERSECURITY_OR_PRIVACY": "useful_technology_news",
    "COMPANY_OR_INDUSTRY_DEVELOPMENT": "interesting_development",
    "ROBOTICS_OR_AUTOMATION": "interesting_development",
    "RESEARCH_OR_SCIENTIFIC_DISCOVERY": "scientific_discovery",
    "STATISTICS_OR_INDUSTRY_REPORT": "scientific_discovery",
    "SOFTWARE_OR_PLATFORM_UPDATE": "useful_technology_news",
    "CHIP_OR_HARDWARE_DEVELOPMENT": "interesting_development",
    "MYSTERY_OR_UNEXPLAINED": "mystery",
    "OTHER_TECHNOLOGY_NEWS": "interesting_development",
    "NEEDS_REVIEW": "mystery",
}

HASHTAG_STRATEGY = (
    "Use exactly five topic-relevant hashtags (hashtag_count=5), append the "
    "block once to the final platform caption, and never use trending, viral, "
    "or popularity claims as hashtags."
)


def psychological_strategy_for(story_type):
    """Return the honest psychological intent/drivers for a story type."""
    intent = _INTENT_BY_TYPE.get(story_type, "interesting_development")
    config = PSYCHOLOGICAL_STRATEGY[intent]
    return {
        "intent": intent,
        "drivers": list(config["drivers"]),
        "rule": config["rule"],
        "require_uncertainty": config["require_uncertainty"],
    }

HOOKS = {
    "AI_BREAKTHROUGH": "Reveal a genuinely new capability or important development.",
    "PRODUCT_LAUNCH_OR_FEATURE": "Highlight the most meaningful new feature or change.",
    "CYBERSECURITY_OR_PRIVACY": "Explain who or what could be affected.",
    "COMPANY_OR_INDUSTRY_DEVELOPMENT": "Explain what changed and why it matters.",
    "ROBOTICS_OR_AUTOMATION": "Show what task or process could change.",
    "RESEARCH_OR_SCIENTIFIC_DISCOVERY": "Introduce the finding and its real significance.",
    "STATISTICS_OR_INDUSTRY_REPORT": "Lead with a verified statistic or meaningful comparison.",
    "SOFTWARE_OR_PLATFORM_UPDATE": "Explain what users can now do differently.",
    "CHIP_OR_HARDWARE_DEVELOPMENT": "Highlight the meaningful performance, capability, or manufacturing development.",
    "OTHER_TECHNOLOGY_NEWS": "Explain what happened and why it matters.",
    "MYSTERY_OR_UNEXPLAINED": "State what is known, then name the unknown without inventing an answer.",
    "NEEDS_REVIEW": "State uncertainty explicitly; do not overclaim.",
}

IMAGE_CONCEPTS = {
    "AI_BREAKTHROUGH": "Clear, compelling representation of the actual innovation (conceptual, no invented logos).",
    "PRODUCT_LAUNCH_OR_FEATURE": "Product-focused visual accurately representing the announcement (no invented UI).",
    "CYBERSECURITY_OR_PRIVACY": "Communicate the real threat without fabricated danger or sensationalism.",
    "COMPANY_OR_INDUSTRY_DEVELOPMENT": "Relevant companies, products, or industry concepts without misleading brand representations.",
    "ROBOTICS_OR_AUTOMATION": "Depict the actual application or process that could change.",
    "RESEARCH_OR_SCIENTIFIC_DISCOVERY": "Make the research understandable without presenting speculation as fact.",
    "STATISTICS_OR_INDUSTRY_REPORT": "Clear data-led visual based only on verified numbers.",
    "SOFTWARE_OR_PLATFORM_UPDATE": "Relevant interface or conceptual illustration, without inventing actual UI.",
    "CHIP_OR_HARDWARE_DEVELOPMENT": "Hardware-focused, technically relevant visual.",
    "OTHER_TECHNOLOGY_NEWS": "Clear, topic-aligned visual.",
    "MYSTERY_OR_UNEXPLAINED": "Show the known evidence and the open question without a fabricated answer.",
    "NEEDS_REVIEW": "Neutral, minimal visual; no claim.",
}

CAPTION_STRUCTURES = {
    "AI_BREAKTHROUGH": ["hook line (new capability)", "what changed", "why it matters", "verified facts", "engagement question"],
    "PRODUCT_LAUNCH_OR_FEATURE": ["hook line (meaningful feature)", "what's new", "practical value", "verified facts", "engagement question"],
    "CYBERSECURITY_OR_PRIVACY": ["hook line (who/what affected)", "risk facts", "who is affected", "what to do", "uncertainty"],
    "COMPANY_OR_INDUSTRY_DEVELOPMENT": ["hook line (what changed)", "facts", "consequences", "uncertainty"],
    "ROBOTICS_OR_AUTOMATION": ["hook line (task/process change)", "what changes", "human relevance", "verified facts"],
    "RESEARCH_OR_SCIENTIFIC_DISCOVERY": ["hook line (finding)", "finding", "significance", "limits"],
    "STATISTICS_OR_INDUSTRY_REPORT": ["hook line (verified stat)", "stat", "comparison", "source", "uncertainty"],
    "SOFTWARE_OR_PLATFORM_UPDATE": ["hook line (what users can do now)", "changes", "compatibility", "verified facts"],
    "CHIP_OR_HARDWARE_DEVELOPMENT": ["hook line (performance/capability)", "development", "implications", "verified facts", "uncertainty"],
    "OTHER_TECHNOLOGY_NEWS": ["hook line", "facts", "context"],
    "MYSTERY_OR_UNEXPLAINED": ["honest hook", "known facts", "explicit unknown", "what would resolve it"],
    "NEEDS_REVIEW": ["uncertainty statement", "no publishable claim"],
}

ENGAGEMENT = {
    "AI_BREAKTHROUGH": "Ask how the development could change a real workflow.",
    "PRODUCT_LAUNCH_OR_FEATURE": "Ask whether the new feature solves a real problem.",
    "CYBERSECURITY_OR_PRIVACY": "Ask readers to check their own exposure or habits.",
    "COMPANY_OR_INDUSTRY_DEVELOPMENT": "Ask what the change means for the sector.",
    "ROBOTICS_OR_AUTOMATION": "Ask which tasks people would hand over.",
    "RESEARCH_OR_SCIENTIFIC_DISCOVERY": "Ask what surprised the reader.",
    "STATISTICS_OR_INDUSTRY_REPORT": "Ask which number stood out.",
    "SOFTWARE_OR_PLATFORM_UPDATE": "Ask whether users will adopt it.",
    "CHIP_OR_HARDWARE_DEVELOPMENT": "Ask which capability matters most.",
    "OTHER_TECHNOLOGY_NEWS": "Ask for the reader's view.",
    "MYSTERY_OR_UNEXPLAINED": "Ask what evidence would help, without implying a known answer.",
    "NEEDS_REVIEW": "Do not post; request verification.",
}

PROHIBITED = [
    "false urgency", "fabricated controversy", "unsupported superlatives",
    "misleading fear", "fake scarcity", "invented statistics",
    "misrepresented capabilities", "clickbait",
]


def _text_blob(evidence):
    parts = []
    for key in ("title", "headline", "text", "summary", "body", "facts", "claims"):
        v = evidence.get(key)
        if isinstance(v, str):
            parts.append(v)
        elif isinstance(v, (list, tuple)):
            parts.extend(str(x) for x in v)
    for src in evidence.get("sources", []) or []:
        if isinstance(src, dict):
            parts.append(str(src.get("title", "")))
            parts.append(str(src.get("page_text", ""))[:500])
    return " ".join(parts).lower()


def _score_types(evidence):
    blob = _text_blob(evidence)
    scores = {t: 0 for t in STORY_TYPES if t not in ("OTHER_TECHNOLOGY_NEWS", "NEEDS_REVIEW")}
    for t, kws in KEYWORD_SIGNALS.items():
        for kw in kws:
            if kw in blob:
                scores[t] += 1
    # evidence-quality boost: if facts list present, prefer types with high score
    facts = evidence.get("facts") or []
    if isinstance(facts, list) and len(facts) >= 2:
        for t in scores:
            if scores[t] > 0:
                scores[t] += 1
    return scores


def classify_story(evidence):
    """Return a strategy dict for verified source evidence.

    evidence: dict with keys title/headline/text/summary/body/facts/claims/
    sources. Returns strategy with primary_type, secondary_type, confidence,
    reasons, and all strategy fields. NEEDS_REVIEW if evidence insufficient.
    """
    if not isinstance(evidence, dict):
        return _needs_review("evidence is not a dict")
    text = _text_blob(evidence)
    if not text.strip():
        return _needs_review("no source text")
    facts = evidence.get("facts") or evidence.get("claims") or []
    if not isinstance(facts, list):
        facts = [facts]
    if len(facts) < 1 and not evidence.get("text") and not evidence.get("summary"):
        return _needs_review("insufficient verified facts")

    scores = _score_types(evidence)
    # filter zero
    nonzero = {t: s for t, s in scores.items() if s > 0}
    if not nonzero:
        primary = "OTHER_TECHNOLOGY_NEWS"
        secondary = None
        confidence = 0.4
        reasons = ["no keyword signal; classified as general tech news"]
    else:
        sorted_types = sorted(nonzero.items(), key=lambda kv: (-kv[1], kv[0]))
        primary = sorted_types[0][0]
        secondary = sorted_types[1][0] if len(sorted_types) > 1 and sorted_types[1][1] >= sorted_types[0][1] - 1 else None
        top_score = sorted_types[0][1]
        confidence = min(0.95, 0.5 + top_score * 0.12)
        reasons = [f"{t} score={s}" for t, s in sorted_types[:3]]

    if confidence < 0.55 and not evidence.get("verified"):
        primary = "NEEDS_REVIEW"
        secondary = None
        confidence = 0.3
        reasons = ["low confidence and unverified evidence"]

    return _build_strategy(primary, secondary, evidence, facts, confidence, reasons)


def _needs_review(reason):
    return _build_strategy("NEEDS_REVIEW", None, {}, [], 0.0, [reason])


def _build_strategy(primary, secondary, evidence, facts, confidence, reasons):
    facts_clean = [str(f).strip() for f in (facts or []) if str(f).strip()]
    central = facts_clean[0] if facts_clean else (evidence.get("title") or evidence.get("headline") or "").strip()
    audience = evidence.get("audience") or "technology professionals and enthusiasts"
    why = evidence.get("why_it_matters") or "It may change how teams build, secure, or use technology."
    psychological = psychological_strategy_for(primary)
    return {
        "primary_type": primary,
        "secondary_type": secondary,
        "central_development": central,
        "key_facts": facts_clean,
        "audience": audience,
        "why_it_matters": why,
        "psychology": list(PSYCHOLOGY.get(primary, ("curiosity",))),
        "hook_approach": HOOKS.get(primary, "Explain what happened and why it matters."),
        "image_concept": IMAGE_CONCEPTS.get(primary, "Clear, topic-aligned visual."),
        "caption_structure": list(CAPTION_STRUCTURES.get(primary, CAPTION_STRUCTURES["OTHER_TECHNOLOGY_NEWS"])),
        "engagement_approach": ENGAGEMENT.get(primary, "Ask for the reader's view."),
        "hashtag_strategy": HASHTAG_STRATEGY,
        "psychological_intent": psychological["intent"],
        "psychological_drivers": psychological["drivers"],
        "psychological_rule": psychological["rule"],
        "require_uncertainty": psychological["require_uncertainty"],
        "uncertainties": list(evidence.get("uncertainties") or []),
        "prohibited_claims": list(PROHIBITED),
        "confidence": round(confidence, 2),
        "reasons": reasons,
        "publication_ready": primary != "NEEDS_REVIEW" and confidence >= 0.55,
    }


def build_image_prompt(strategy, verified_facts=None):
    """Build a story-specific image prompt from a strategy."""
    verified_facts = verified_facts or strategy.get("key_facts", [])
    facts = " ".join(verified_facts[:3])
    return (
        f"{strategy.get('image_concept', '')} "
        f"Subject: {strategy.get('central_development', '')}. "
        f"Context: {facts}. "
        "Clear focal subject, strong visual hierarchy, mobile-feed readable, "
        "no invented logos or statistics, no text-heavy image, no fake UI."
    ).strip()


def build_caption_structure_text(strategy):
    return "\n".join(
        f"{i+1}. {s}" for i, s in enumerate(strategy.get("caption_structure", []))
    )


def is_eligible_for_generation(strategy):
    if not isinstance(strategy, dict):
        return False
    if strategy.get("primary_type") == "NEEDS_REVIEW":
        return False
    if not strategy.get("publication_ready"):
        return False
    if float(strategy.get("confidence", 0)) < 0.5:
        return False
    return True


_FOLLOW_INVITATIONS = {
    "AI_BREAKTHROUGH": "If these AI breakdowns are useful, follow Randomly Wired.",
    "PRODUCT_LAUNCH_OR_FEATURE": "If you want practical feature notes like this, follow Randomly Wired.",
    "CYBERSECURITY_OR_PRIVACY": "If you want more security and privacy breakdowns, follow Randomly Wired.",
    "COMPANY_OR_INDUSTRY_DEVELOPMENT": "If industry analysis like this is useful, follow Randomly Wired.",
    "ROBOTICS_OR_AUTOMATION": "If you want more robotics and automation notes, follow Randomly Wired.",
    "RESEARCH_OR_SCIENTIFIC_DISCOVERY": "If you want research breakdowns with caveats intact, follow Randomly Wired.",
    "STATISTICS_OR_INDUSTRY_REPORT": "If evidence-led reporting like this is useful, follow Randomly Wired.",
    "SOFTWARE_OR_PLATFORM_UPDATE": "If you want more software and platform explanations, follow Randomly Wired.",
    "CHIP_OR_HARDWARE_DEVELOPMENT": "If you want more hardware breakdowns, follow Randomly Wired.",
    "OTHER_TECHNOLOGY_NEWS": "If you want more technology news broken down like this, follow Randomly Wired.",
    "MYSTERY_OR_UNEXPLAINED": "If you want open questions explained without guesses, follow Randomly Wired.",
    "NEEDS_REVIEW": "",
}


def follow_invitation_for(story_type):
    return _FOLLOW_INVITATIONS.get(story_type, _FOLLOW_INVITATIONS["OTHER_TECHNOLOGY_NEWS"])


# Engagement invitations are grouped by the honest psychological intent of the
# story, not by a fixed paragraph slot. Several variants per action prevent
# identical wording from repeating across posts. Every option is optional for
# the reader, fits the subject, and makes no promise about future content.
_ENGAGEMENT_INVITATIONS = {
    "interesting_development": {
        "FOLLOW": (
            "Follow Randomly Wired if this kind of breakdown is useful.",
            "If you want more context on changes like this, follow Randomly Wired.",
            "If these technical details are worth keeping, follow Randomly Wired.",
            "If you want similar developments explained, follow Randomly Wired.",
        ),
        "REACT": (
            "If that caught you off guard, a reaction is enough.",
            "Did that shift how you see the trade-off? A reaction will tell me.",
            "That result surprised me, so I'm curious how it lands with you.",
            "If the detail stuck with you, let me know with a reaction.",
        ),
        "SHARE": (
            "Send this to someone working through the same problem.",
            "If you know a teammate weighing this approach, send it their way.",
            "If it could save a reader some digging, share it with them.",
            "Pass it along if someone you know is stuck on the same trade-off.",
        ),
        "COMMENT": (
            "Ask which detail in the result feels least explained, and invite a concrete answer in the comments.",
            "Ask how this would change a real workflow, without pretending it already has.",
            "Ask what readers would check next, and keep the invitation specific.",
        ),
    },
    "useful_technology_news": {
        "FOLLOW": (
            "If plain-language tech notes help, follow Randomly Wired.",
            "If you want more practical write-ups like this, follow Randomly Wired.",
            "If you want updates explained without the marketing gloss, follow Randomly Wired.",
            "If the useful bits are what you want, follow Randomly Wired.",
        ),
        "REACT": (
            "If this solves something you have hit, a reaction makes sense.",
            "Did this clear up a question you had? Let me know with a reaction.",
            "The practical bit is the part I care about, so I'm curious if it landed.",
            "If you would actually try this, give it a reaction.",
        ),
        "SHARE": (
            "If a teammate keeps hitting this limit, pass it along.",
            "If someone is choosing between tools, share this detail with them.",
            "This is easier to explain with the numbers in front of you, so share it if that helps.",
            "If your group is weighing this update, send them the concrete part.",
        ),
        "COMMENT": (
            "Ask what a reader would test first, tied to the specific change.",
            "Ask which limitation matters most in their setup.",
            "Ask whether this fixes a problem they actually have, and keep it concrete.",
        ),
    },
    "scientific_discovery": {
        "FOLLOW": (
            "If you want research breakdowns with caveats included, follow Randomly Wired.",
            "If method details matter as much as the result, follow Randomly Wired.",
            "If you want more evidence-led write-ups, follow Randomly Wired.",
            "If you want the limits kept in view, follow Randomly Wired.",
        ),
        "REACT": (
            "If the result surprised you, a reaction is a fair response.",
            "I had to reread that number, so I'm curious what you think.",
            "The method is the interesting part to me. Did it land that way for you?",
            "If this shifted your view, let me know with a reaction.",
        ),
        "SHARE": (
            "If someone follows this line of research, share the method with them, not just the headline.",
            "If you know a reader who checks caveats, this is worth passing on.",
            "The limits matter here, so share it with someone who will read them.",
            "If a colleague is comparing evidence, send them this exact result.",
        ),
        "COMMENT": (
            "Ask which limitation readers would want tested next.",
            "Ask what part of the method makes the finding believable, and why.",
            "Ask what would change their mind, tied to the evidence.",
        ),
    },
    "mystery": {
        "FOLLOW": (
            "If you want unresolved questions explained without filled gaps, follow Randomly Wired.",
            "If you prefer the unknown stated plainly, follow Randomly Wired.",
            "If you want more careful treatment of open questions, follow Randomly Wired.",
            "If you want these gaps covered when evidence is thin, follow Randomly Wired.",
        ),
        "REACT": (
            "If the missing piece is what got you, a reaction says it nicely.",
            "I'm not convinced either way, so I'm curious where you land.",
            "That uncertainty is the hook for me. Did it bother you too?",
            "If this feels as unresolved as it sounds, let me know.",
        ),
        "SHARE": (
            "If someone enjoys a careful mystery, share this one with them.",
            "Pass it along if you know someone who separates evidence from guesswork.",
            "If someone is tracking the same open question, share this with them.",
            "If a friend likes unresolved cases, send them the known facts.",
        ),
        "COMMENT": (
            "Ask what evidence would settle the question, without implying we already know.",
            "Ask which explanation readers find best supported and why.",
            "Ask what remains unknown to them after reading, specifically.",
        ),
    },
}

_ACTIONS = ("FOLLOW", "REACT", "SHARE", "COMMENT")


def invitation_for(action, strategy, salt=None):
    """Return one natural, deterministic invitation for an engagement action.

    The variant is keyed on story intent, central development and an optional
    salt so repeated generations do not reuse identical wording. No option
    demands participation or promises future posts.
    """
    if action not in _ACTIONS or not isinstance(strategy, dict):
        return ""
    story_type = strategy.get("primary_type", "OTHER_TECHNOLOGY_NEWS")
    intent = psychological_strategy_for(story_type)["intent"]
    variants = _ENGAGEMENT_INVITATIONS.get(
        intent, _ENGAGEMENT_INVITATIONS["interesting_development"]
    )[action]
    seed = "|".join((
        story_type,
        str(strategy.get("central_development") or ""),
        str(salt or ""),
    ))
    digest = int(hashlib.sha256(seed.encode("utf-8")).hexdigest(), 16)
    return variants[digest % len(variants)]


def engagement_plan(strategy, paragraph_count=None):
    """Choose where each engagement action fits in a caption.

    The first paragraph is always a clean hook. For captions with five or more
    paragraphs all four actions are placed in different paragraphs: follow in
    paragraph two, reaction in three, share in four, and the discussion
    question in the final paragraph. Shorter captions defer lower-priority
    actions instead of crowding them together, and NEEDS_REVIEW gets no plan.
    """
    if not isinstance(strategy, dict):
        return []
    if strategy.get("primary_type") == "NEEDS_REVIEW":
        return []

    if paragraph_count is None:
        structure = strategy.get("caption_structure") or []
        paragraph_count = min(8, max(5, len(structure) + 1))
    try:
        count = max(1, min(8, int(paragraph_count)))
    except (TypeError, ValueError):
        return []
    if count < 2:
        return []

    if count >= 5:
        slots = {"FOLLOW": 2, "REACT": 3, "SHARE": 4, "COMMENT": count}
    else:
        middle = list(range(2, count))
        chosen = ("FOLLOW", "SHARE", "REACT")[:len(middle)]
        slots = {action: para for action, para in zip(chosen, middle)}
        slots["COMMENT"] = count

    story_type = strategy.get("primary_type", "OTHER_TECHNOLOGY_NEWS")
    focus = ENGAGEMENT.get(story_type, "Ask for the reader's view.")
    plan = []
    for action in _ACTIONS:
        if action not in slots:
            continue
        plan.append({
            "action": action,
            "paragraph": slots[action],
            "invitation": invitation_for(action, strategy),
            "focus": focus if action == "COMMENT" else None,
        })
    plan.sort(key=lambda item: item["paragraph"])
    return plan


def engagement_guidance(strategy, paragraph_count=None):
    """Writer-facing text describing the distributed engagement plan."""
    plan = engagement_plan(strategy, paragraph_count)
    if not plan:
        return (
            "Engagement: do not add any call to action; keep the caption "
            "factual and state the uncertainty plainly."
        )
    lines = [
        "Distributed engagement plan (adapt it to the paragraph count you actually write):"
    ]
    for item in plan:
        suffix = f" Focus: {item['focus']}" if item.get("focus") else ""
        lines.append(
            f"- Paragraph {item['paragraph']} ({item['action']}): "
            f"{item['invitation']}{suffix}"
        )
    lines.append(
        "Keep paragraph 1 a clean, honest hook with no call to action. Place "
        "the follow, reaction and share invitations in different middle "
        "paragraphs and keep a meaningful, story-specific question in the "
        "final paragraph for comments. Never group all four requests in one "
        "paragraph, never require readers to do all four, and omit any "
        "invitation that would interrupt a technical explanation."
    )
    lines.append(
        "Treat these invitations as intentions, not fixed wording. Rewrite "
        "them into natural, conversational English that fits the sentence "
        "around them, but keep an explicit \"follow Randomly Wired\" in the "
        "FOLLOW paragraph, an explicit reaction phrase in the REACT paragraph, "
        "and an explicit share phrase in the SHARE paragraph. Do not replace "
        "any of them with a passive statement about where you write, general "
        "curiosity, or who might appreciate the post. Do not open every invitation with "
        "'If' or 'For readers.' Keep the tone like one enthusiast explaining "
        "the story to another person."
    )
    return "\n".join(lines)


_CTA_ACTION_RE = re.compile(
    r"\b(likes?|comments?|shares?|follows?|subscribes?|taps?|smash(?:es)?|reactions?)\b",
    re.IGNORECASE,
)

_CTA_ACTION_BASE = {
    "like": "like", "comment": "comment", "share": "share",
    "follow": "follow", "subscribe": "subscribe", "tap": "tap",
    "smash": "smash", "react": "react",
}


def _sentence_start(text, index):
    """True when ``index`` begins a sentence (start or after .!?)."""
    cursor = index - 1
    while cursor >= 0 and text[cursor].isspace():
        cursor -= 1
    return cursor < 0 or text[cursor] in ".!?"


def _cta_count(text):
    """Count distinct CTA actions, so one invitation per action is not overload.

    "Like" is only treated as an invitation at the start of a sentence; the
    preposition in "experiments like this" is ordinary prose, not a CTA.
    """
    found = set()
    for match in _CTA_ACTION_RE.finditer(text or ""):
        token = match.group(1).lower()
        if token.startswith("like") and not _sentence_start(text, match.start()):
            continue
        base = (
            _CTA_ACTION_BASE.get(token)
            or (token[:-1] if token.endswith("s") else None)
            or token
        )
        found.add(base if base in _CTA_ACTION_BASE else token)
    return len(found)


def validate_caption(caption, strategy=None):
    """Deterministic caption quality validation. Returns (ok, reasons)."""
    reasons = []
    if not isinstance(caption, str) or not caption.strip():
        return False, ["empty_caption"]
    lines = [l for l in caption.splitlines() if l.strip()]
    if not lines:
        return False, ["empty_caption"]
    raw_first = caption.split("\n", 1)[0].strip()
    if not raw_first:
        reasons.append("missing_hook")
    if not lines[0].strip():
        reasons.append("missing_hook")
    # repetition
    seen = set()
    dup = 0
    for l in lines:
        key = l.strip().lower()
        if key in seen:
            dup += 1
        seen.add(key)
    if dup > 0:
        reasons.append("repetition")
    # word-level repetition: any 3-word phrase repeated 3+ times
    words = caption.lower().split()
    phrases = {}
    for i in range(len(words) - 2):
        ph = " ".join(words[i:i+3])
        phrases[ph] = phrases.get(ph, 0) + 1
    if any(v >= 3 for v in phrases.values()):
        reasons.append("repetition")
    # generic cta
    low = caption.lower()
    if "like, follow, comment and share" in low or "like follow comment share" in low:
        reasons.append("generic_cta")
    # cta overload
    if _cta_count(caption) > 4:
        reasons.append("cta_overload")
    # unsupported claims
    bad = ("best ever", "guaranteed", "100x", "always", "never fails")
    if any(b in low for b in bad):
        reasons.append("unsupported_claim")
    # length
    target = adaptive_caption_length(
        (strategy or {}).get("primary_type", "OTHER_TECHNOLOGY_NEWS"),
        fact_count=max(1, len((strategy or {}).get("key_facts", []) or [1])),
    )
    if len(caption) > int(target * 2.5) + 200:
        reasons.append("too_long")
    if len(caption) < 20:
        reasons.append("too_short")
    ok = len(reasons) == 0
    return ok, reasons


ENGAGEMENT_OBJECTIVES = ["LIKE", "COMMENT", "SHARE", "FOLLOW"]

_OBJECTIVE_MAP = {
    "AI_BREAKTHROUGH": ["COMMENT", "SHARE"],
    "PRODUCT_LAUNCH_OR_FEATURE": ["COMMENT", "LIKE"],
    "CYBERSECURITY_OR_PRIVACY": ["SHARE", "COMMENT"],
    "COMPANY_OR_INDUSTRY_DEVELOPMENT": ["COMMENT", "SHARE"],
    "ROBOTICS_OR_AUTOMATION": ["COMMENT", "SHARE"],
    "RESEARCH_OR_SCIENTIFIC_DISCOVERY": ["COMMENT", "SHARE"],
    "STATISTICS_OR_INDUSTRY_REPORT": ["COMMENT", "SHARE"],
    "SOFTWARE_OR_PLATFORM_UPDATE": ["COMMENT", "LIKE"],
    "CHIP_OR_HARDWARE_DEVELOPMENT": ["COMMENT", "SHARE"],
    "OTHER_TECHNOLOGY_NEWS": ["COMMENT"],
    "MYSTERY_OR_UNEXPLAINED": ["COMMENT"],
    "NEEDS_REVIEW": [],
}


def engagement_objectives_for(story_type):
    if story_type not in _OBJECTIVE_MAP:
        return ["COMMENT"]
    return list(_OBJECTIVE_MAP.get(story_type, ["COMMENT"]))


def reading_structure(strategy):
    base = ["hook", "context", "key_development", "why_it_matters", "engagement"]
    if strategy.get("primary_type") not in ("NEEDS_REVIEW",):
        base.append("follow_invitation")
    return base


def adaptive_caption_length(story_type, fact_count=1, max_chars=1400):
    base = 280
    fact_count = max(1, int(fact_count or 1))
    increment = 90 if story_type in ("STATISTICS_OR_INDUSTRY_REPORT", "RESEARCH_OR_SCIENTIFIC_DISCOVERY") else 70
    length = base + increment * (fact_count - 1)
    return max(80, min(max_chars, length))


def is_english_only(text):
    if not isinstance(text, str):
        return False
    try:
        text.encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def _repetition_ratio(text):
    lines = [l.strip().lower() for l in text.splitlines() if l.strip()]
    if not lines:
        return 1.0
    seen = set()
    dup = 0
    for l in lines:
        if l in seen:
            dup += 1
        seen.add(l)
    return dup / len(lines) if lines else 0.0


def score_content_quality(caption, strategy):
    if not isinstance(caption, str) or not caption.strip():
        return {"hook": 0.0, "density": 0.0, "readability": 0.0,
                "repetition": 0.0, "cta": 0.0, "overall": 0.0,
                "pass": False, "hook_first": False}
    lines = [l.strip() for l in caption.splitlines() if l.strip()]
    words = caption.split()
    wc = len(words)
    hook_first = bool(lines)
    # repetition
    rep_ratio = _repetition_ratio(caption)
    repetition_score = max(0.0, 1.0 - rep_ratio * 2)
    # density: words per paragraph
    paras = [p for p in caption.split("\n\n") if p.strip()]
    density_score = 1.0 if 3 <= len(paras) <= 6 else (0.6 if len(paras) in (2, 7) else 0.3)
    # readability: avg sentence length
    avg = wc / max(1, len(paras))
    readability = 1.0 if 15 <= avg <= 60 else 0.7
    # cta: generic CTA list detection
    lower = caption.lower()
    generic_cta = "like, follow, comment and share" in lower or "like follow comment share" in lower
    cta_score = 0.0 if generic_cta else 0.9
    # hook
    hook_score = 1.0 if hook_first and len(lines[0].split()) >= 3 else 0.5
    # unsupported claims
    bad_claims = ["best ever", "guaranteed", "100x", "always", "never fails"]
    if any(b in lower for b in bad_claims):
        hook_score = min(hook_score, 0.3)
        cta_score = min(cta_score, 0.3)
    # length suitability (adaptive)
    target = adaptive_caption_length(
        strategy.get("primary_type", "OTHER_TECHNOLOGY_NEWS") if isinstance(strategy, dict) else "OTHER_TECHNOLOGY_NEWS",
        fact_count=max(1, len((strategy or {}).get("key_facts", []) or [1])),
    )
    length_score = 1.0 if 0.5 * target <= len(caption) <= 1.6 * target else 0.6
    overall = (hook_score + density_score + readability + repetition_score + cta_score + length_score) / 6.0
    passed = (
        overall >= 0.6 and not generic_cta and hook_first
        and not any(b in lower for b in bad_claims)
    )
    return {
        "hook": round(hook_score, 2),
        "density": round(density_score, 2),
        "readability": round(readability, 2),
        "repetition": round(repetition_score, 2),
        "cta": round(cta_score, 2),
        "length": round(length_score, 2),
        "overall": round(overall, 2),
        "pass": passed,
        "hook_first": hook_first,
    }
