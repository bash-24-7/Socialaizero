"""Deterministic quality gates for the final MBS platform caption.

These helpers are intentionally device-free. They check the exact text that
will be pasted into the composer: five relevant hashtags appended once,
preserved paragraph breaks, a specific/truthful hook, readable paragraphs,
numbers grounded in verified facts, and a meaningful interaction prompt.
"""

from __future__ import annotations

import re
from collections import Counter

_HASHTAG_RE = re.compile(r"#([A-Za-z0-9_]+)")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")

_OFF_TOPIC_TERMS = (
    "celebrity", "gossip", "sports", "football", "movie", "film", "music",
    "fashion", "travel", "food", "recipe", "dating", "horoscope", "lottery",
)

_TECH_TERMS = frozenset({
    "ai", "artificial", "intelligence", "machine", "learning", "deep",
    "software", "engineering", "developer", "code", "coding", "tech",
    "technology", "research", "science", "scientific", "experiment",
    "model", "models", "transformer", "llm", "data", "automation",
    "robot", "robotics", "security", "privacy", "chip", "hardware",
    "neural", "network", "networks", "computer", "computing",
    "benchmark", "evaluation", "open", "source",
    "protein", "proteins", "biotech", "biotechnology", "biology",
    "biological", "molecular", "molecule", "molecules", "binder",
    "binders", "antibody", "antibodies", "drug", "genome", "genomic",
    "genomics", "gpt", "gpt6",
})

_TAG_SYNONYMS = {
    "ai": ("ai", "model", "models", "claude", "llm", "gpt", "openai"),
    "artificial": ("ai", "model", "models", "claude", "llm", "gpt", "openai"),
    "intelligence": ("ai", "model", "models", "claude", "llm", "gpt", "openai"),
    "open": ("open", "openai", "source"),
    "machine": ("machine", "model", "models", "ai"),
    "learning": ("learning", "model", "models", "training", "ai"),
    "software": ("software", "code", "script", "developer"),
    "engineering": ("engineering", "developer", "code", "model"),
    "tech": ("tech", "technology", "ai"),
    "technology": ("technology", "tech", "ai"),
    "research": (
        "research", "researchers", "study", "paper", "report", "reporting",
        "experiment", "experiments",
    ),
    "science": ("science", "scientific", "research"),
    "scientific": ("scientific", "science", "research"),
    "experiment": ("experiment", "test", "benchmark"),
    "protein": ("protein", "proteins", "binder", "binders", "antibody"),
    "biotech": ("biotech", "biotechnology", "biology", "biological", "protein"),
    "biotechnology": ("biotechnology", "biotech", "biology", "biological", "protein"),
    "biology": ("biology", "biological", "protein", "biotech"),
    "biological": ("biological", "biology", "protein", "biotech"),
    "molecular": ("molecular", "molecule", "protein"),
    "binder": ("binder", "binders", "protein", "antibody"),
    "antibody": ("antibody", "antibodies", "protein", "binder"),
    "gpt": ("gpt", "gpt-6", "gpt6", "model"),
    "gpt6": ("gpt6", "gpt-6", "gpt"),
}

_VAGUE_HOOK_MARKERS = (
    "this is interesting",
    "something interesting",
    "interesting development",
    "recently caught the attention",
    "caught the attention",
    "a new thing",
    "things are changing",
)

_URGENCY_MARKERS = (
    "right now", "last chance", "act now", "before it is too late",
    "before it's too late", "don't miss", "do not miss", "hurry",
)
_POPULARITY_MARKERS = (
    "everyone is talking", "going viral", "viral across", "trending now",
    "all over the internet", "caught the attention", "the whole industry",
)
_BAD_CLAIM_PATTERNS = (
    r"\bbest ever\b", r"\bguaranteed\b", r"\b100x\b",
    r"\balways\b", r"\bnever fails\b", r"\bevery workflow\b",
)
_GENERIC_CTA_MARKERS = (
    "like and share", "like, follow, comment and share",
    "like follow comment share", "like, share and follow",
    "like, share, and follow", "follow, like, and share",
    "smash that", "subscribe now",
)

_ENGAGEMENT_ACTIONS = ("FOLLOW", "REACT", "SHARE", "COMMENT")

_ENGAGEMENT_PATTERNS = {
    "FOLLOW": re.compile(r"\bfollow(?:s|ing|ed)?\b(?![-/])", re.IGNORECASE),
    "REACT": re.compile(
        r"\breact(?:s|ed|ion|ions)?\b|\blike this\b|\blike if\b",
        re.IGNORECASE,
    ),
    "SHARE": re.compile(
        r"\bshar(?:e|es|ed|ing)\b(?!\s+your\s+(?:view|views|thoughts|take)\b)"
        r"|\bpass (?:it|this) (?:along|on)\b"
        r"|\bsend (?:it|this|them) (?:(?:their|the) way|to a teammate)\b"
        r"|\bsend (?:it|this|them)(?:\s+\w+){0,3}\s+(?:their|the) way\b"
        r"|\bmight find this useful\b|\bcould use this\b",
        re.IGNORECASE,
    ),
    "COMMENT": re.compile(
        r"\bcomments?\b|\bshare your (?:view|views|thoughts|take)\b",
        re.IGNORECASE,
    ),
}

_FINAL_QUESTION_RE = re.compile(r"\?")

# Source quotations, URLs and inline code are not the caption author's prose.
# Mask them before measuring punctuation or phrasing habits.
_PROTECTED_SPAN_RE = re.compile(
    r"`[^`\n]*`|https?://\S+|[\"“][^\"”\n]*[\"”]"
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_WORD_RE = re.compile(r"[A-Za-z0-9']+")

_GENERIC_AI_PATTERNS = (
    re.compile(r"\bin a world where\b", re.IGNORECASE),
    re.compile(r"\bin today'?s fast[- ]?paced\b", re.IGNORECASE),
    re.compile(r"\bgame[- ]?chang(?:er|ing)\b", re.IGNORECASE),
    re.compile(r"\bhere'?s why it matters\b", re.IGNORECASE),
    re.compile(r"\bthe future is here\b", re.IGNORECASE),
    re.compile(r"\brevolutioniz(?:e|es|ing|ed)\b", re.IGNORECASE),
    re.compile(r"\btransforming the landscape\b", re.IGNORECASE),
    re.compile(r"\bit'?s worth noting\b", re.IGNORECASE),
    re.compile(r"\bin conclusion\b", re.IGNORECASE),
    re.compile(r"\bto sum up\b", re.IGNORECASE),
    re.compile(r"\bthe bottom line is\b", re.IGNORECASE),
    re.compile(r"\bonly time will tell\b", re.IGNORECASE),
    re.compile(r"\bthis is just the beginning\b", re.IGNORECASE),
    re.compile(r"\bexciting times ahead\b", re.IGNORECASE),
    re.compile(r"\blet'?s dive in\b", re.IGNORECASE),
    re.compile(r"\bdelve into\b", re.IGNORECASE),
    re.compile(r"\btapestry\b", re.IGNORECASE),
    re.compile(r"\btestament to\b", re.IGNORECASE),
    re.compile(r"\bnot just\b.{0,60}\bbut also\b", re.IGNORECASE | re.DOTALL),
)

_UNNATURAL_TRANSITION_PATTERNS = (
    re.compile(r"\bin a world where\b", re.IGNORECASE),
    re.compile(r"\bin today'?s fast[- ]?paced\b", re.IGNORECASE),
    re.compile(r"\blet'?s dive in\b", re.IGNORECASE),
    re.compile(r"\bhere'?s why it matters\b", re.IGNORECASE),
    re.compile(r"\bnow more than ever\b", re.IGNORECASE),
    re.compile(r"\bwith the rise of\b", re.IGNORECASE),
    re.compile(r"\bthat'?s where\b.{0,60}\bcomes in\b", re.IGNORECASE | re.DOTALL),
)

_GENERIC_CONCLUSION_PATTERNS = (
    re.compile(r"\bin conclusion\b", re.IGNORECASE),
    re.compile(r"\bto sum up\b", re.IGNORECASE),
    re.compile(r"\bthe bottom line is\b", re.IGNORECASE),
    re.compile(r"\bonly time will tell\b", re.IGNORECASE),
    re.compile(r"\bthis is just the beginning\b", re.IGNORECASE),
    re.compile(r"\bexciting times ahead\b", re.IGNORECASE),
    re.compile(r"\bthe future looks bright\b", re.IGNORECASE),
    re.compile(r"\bstay tuned\b", re.IGNORECASE),
)

_INTENSIFIER_RE = re.compile(
    r"\b(?:very|really|truly|incredibly|extremely|absolutely|completely|"
    r"amazingly|insanely|super)\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Factual grounding audit
# ---------------------------------------------------------------------------
# Numeric overlap alone cannot prove that a caption is grounded: a caption can
# repeat a verified number and still assert an invented, non-numeric claim.
# The audit below is deliberately conservative.  It only inspects sentences
# that make a checkable factual assertion and it only fails a sentence whose
# content is not supported by the evidence-bound verified facts.  A detected
# ungrounded claim always blocks publication (fail closed).

# A sentence must be supported by at least this share of its content tokens.
# The threshold is calibrated so a faithful paraphrase of the verified facts
# passes, while a sentence whose content is largely absent from the evidence
# is rejected.
GROUNDING_MIN_SUPPORT_RATIO = 0.30

# Sentences with fewer content tokens carry too little signal to audit.
GROUNDING_MIN_CONTENT_TOKENS = 4

_GROUNDING_WORD_RE = re.compile(r"[a-z0-9][a-z0-9'\u2019.,-]*")

_GROUNDING_STOPWORDS = frozenset({
    "about", "above", "after", "again", "against", "along", "already",
    "also", "although", "always", "among", "another", "around", "because",
    "been", "before", "being", "below", "between", "both", "bring", "came",
    "can", "cannot", "come", "comes", "could", "did", "does", "doing", "done",
    "down", "during", "each", "either", "else", "enough", "even", "ever",
    "every", "everyone", "everything", "few", "find", "first", "for", "from",
    "further", "gets", "give", "given", "gives", "goes", "going", "gone",
    "good", "got", "had", "has", "have", "having", "her", "here", "hers",
    "herself", "him", "himself", "his", "how", "however", "into", "its",
    "itself", "just", "keep", "kept", "know", "known", "last", "later",
    "least", "less", "let", "like", "likely", "made", "make", "makes",
    "many", "may", "maybe", "mean", "means", "might", "more", "most",
    "much", "must", "myself", "need", "needs", "never", "new", "next",
    "none", "nor", "not", "now", "often", "once", "only", "onto", "other",
    "others", "our", "ours", "out", "over", "own", "part", "perhaps",
    "put", "rather", "said", "same", "saw", "say", "says", "see", "seen",
    "several", "shall", "she", "should", "since", "so", "some", "someone",
    "something", "still", "such", "take", "taken", "than", "that", "the",
    "their", "theirs", "them", "themselves", "then", "there", "these",
    "they", "thing", "things", "think", "this", "those", "though", "three",
    "through", "thus", "told", "too", "took", "toward", "towards", "two",
    "under", "until", "up", "upon", "us", "use", "used", "uses", "using",
    "very", "want", "was", "way", "we", "well", "went", "were", "what",
    "when", "where", "whether", "which", "while", "who", "whom", "whose",
    "why", "will", "with", "within", "without", "would", "yet", "you",
    "your", "yours",
})

# Common technical acronyms are not treated as evidence-specific names.
_GROUNDING_ACRONYMS = frozenset({
    "ai", "ml", "llm", "llms", "api", "apis", "gpu", "gpus", "cpu",
    "nlp", "rag", "sdk", "cli", "os", "it", "qa", "rl", "agi", "arxiv",
    "doi", "url", "urls", "ui", "ux", "sql", "web", "app", "apps", "vs",
    "etc", "us", "uk", "eu", "un", "ie", "eg", "pdf", "csv", "json", "http",
    "https", "www", "com", "org", "net", "io",
})

# Number words carry a quantity and are audited like digits.
_GROUNDING_NUMBER_WORDS = frozenset({
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "dozen", "hundred", "thousand", "million",
    "billion", "first", "second", "third", "fourth", "fifth", "half",
    "double", "triple", "twice",
})

# Words that assert a notable outcome.  A sentence containing one of them
# makes a checkable factual claim even when it carries no number.  Merely
# reporting language ("the authors report") is not a notable outcome: it
# describes how a finding was communicated, not what was found.
_GROUNDING_CLAIM_MARKERS = (
    "reproduced",
    "reproduces",
    "confirmed",
    "confirms",
    "verified",
    "proved",
    "proven",
    "demonstrated",
    "announced",
    "acquired",
    "approved",
    "banned",
    "recalled",
    "replaced",
    "eliminated",
    "outperformed",
    "surpassed",
    "flawless",
    "perfect",
    "impossible",
    "unprecedented",
    "breakthrough",
    "revolutionary",
    "unlimited",
)

# Absolute quantifiers make a sentence checkable, but they are too common
# to be used on their own to decide that a named subject is fabricated.
_GROUNDING_QUANTIFIER_MARKERS = (
    "every",
    "always",
    "never",
    "nobody",
    "entirely",
    "completely",
)


def parse_hashtags(text):
    """Return hashtag tokens in display order, preserving case."""
    if not isinstance(text, str):
        return []
    return [f"#{match.group(1)}" for match in _HASHTAG_RE.finditer(text)]


def strip_trailing_hashtag_block(text):
    """Remove trailing hashtag-only lines while preserving internal breaks."""
    if not isinstance(text, str):
        return ""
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


def build_final_caption(caption, hashtags):
    """Append one idempotent hashtag block to an existing caption."""
    base = strip_trailing_hashtag_block(caption)
    seen = set()
    tags = []
    for tag in hashtags or []:
        if not tag:
            continue
        token = tag if str(tag).startswith("#") else f"#{tag}"
        key = token.lower()
        if key in seen:
            continue
        seen.add(key)
        tags.append(token)
    if not tags:
        return base
    block = " ".join(tags)
    return f"{base}\n\n{block}" if base else block


def has_duplicate_hashtag_block(caption):
    """True when hashtag tokens repeat or more than one hashtag-only line exists."""
    tags = parse_hashtags(caption)
    if len(tags) != len({tag.lower() for tag in tags}):
        return True
    hashtag_lines = [
        line for line in (caption or "").splitlines()
        if line.strip()
        and all(
            token.startswith("#") and len(token) > 1
            for token in line.split()
        )
    ]
    return len(hashtag_lines) > 1


def _tag_words(tag):
    stem = tag[1:] if tag.startswith("#") else str(tag)
    stem = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", stem)
    stem = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", stem)
    return [word for word in re.split(r"[^A-Za-z0-9]+", stem.lower()) if word]


def _is_relevant_hashtag(tag, caption, strategy):
    words = _tag_words(tag)
    if not words:
        return False
    if any(term in " ".join(words) for term in _OFF_TOPIC_TERMS):
        return False
    if not any(word in _TECH_TERMS for word in words):
        return False
    facts = (strategy or {}).get("key_facts") or []
    caption_body = strip_trailing_hashtag_block(caption)
    context = " ".join(
        [caption_body, str((strategy or {}).get("central_development") or "")]
        + [str(fact) for fact in facts]
    ).lower()
    context_tokens = set(_WORD_RE.findall(context))
    for word in words:
        if len(word) > 2 and word in context_tokens:
            return True
        for synonym in _TAG_SYNONYMS.get(word, ()):
            synonym_tokens = _WORD_RE.findall(synonym.lower())
            if synonym_tokens and all(
                token in context_tokens for token in synonym_tokens
            ):
                return True
    return False


def _numbers(text):
    return {match.replace(",", "") for match in _NUMBER_RE.findall(text or "")}


def _stem(token):
    """Return a light, deterministic stem used for support comparisons."""
    if token.endswith("ies") and len(token) > 4:
        return token[:-3] + "y"
    if token.endswith("ing") and len(token) > 5:
        return token[:-3]
    if token.endswith("ed") and len(token) > 4:
        return token[:-2]
    if token.endswith("es") and len(token) > 4:
        return token[:-2]
    if token.endswith("s") and not token.endswith("ss") and len(token) > 3:
        return token[:-1]
    return token


def _grounding_token_key(token):
    """Return the comparable key of one grounding token."""
    if any(character.isdigit() for character in token):
        return token.replace(",", "").strip(".")
    return _stem(token)


def _grounding_token_keys(token):
    """Return every comparable key of one grounding token.

    A hyphenated compound is compared both as a whole and through its
    parts, so ``protein-design`` in the evidence supports ``protein
    designs`` in a caption and ``weight-space`` matches ``weight``.
    """
    if any(character.isdigit() for character in token):
        return {token.replace(",", "").strip(".")}
    keys = {_stem(token)}
    if "-" in token:
        for part in token.split("-"):
            if part:
                keys.add(_stem(part))
    return keys


def _grounding_tokens(text):
    """Return the content tokens of one text for grounding comparisons."""
    tokens = []
    for raw in _GROUNDING_WORD_RE.findall(str(text or "").lower()):
        token = raw.strip(".,-'\u2019")
        if not token:
            continue
        if any(character.isdigit() for character in token):
            tokens.append(token)
            continue
        if len(token) < 3:
            continue
        if token in _GROUNDING_STOPWORDS:
            continue
        if token in _GROUNDING_ACRONYMS:
            continue
        if token in _GROUNDING_NUMBER_WORDS:
            continue
        tokens.append(token)
    return tokens


def _evidence_token_keys(facts):
    """Return the comparable evidence tokens of the verified facts."""
    keys = set()
    for fact in facts or []:
        for token in _grounding_tokens(str(fact)):
            keys.update(_grounding_token_keys(token))
    return keys


def _looks_like_name(word):
    """Return True when a token is shaped like a name rather than a word.

    An all-capital token (``NASA``) or a camel-case token (``OpenAI``) is a
    name even when it starts a sentence.  An ordinary capitalized word
    (``Researchers``) is not.
    """
    letters = [character for character in word if character.isalpha()]
    if len(letters) < 2:
        return False
    if all(character.isupper() for character in letters):
        return True
    return any(character.isupper() for character in word[1:])


def _proper_nouns(sentence):
    """Return the evidence-specific names used in one sentence."""
    names = []
    words = re.findall(r"[A-Za-z][A-Za-z0-9'\u2019.-]*", sentence or "")
    for index, word in enumerate(words):
        if not word[:1].isupper():
            continue
        if index == 0 and not _looks_like_name(word):
            # A sentence-initial capital is not a name.
            continue
        if word.lower() in _GROUNDING_ACRONYMS:
            continue
        names.append(word)
    return names


def _has_claim_marker(sentence):
    """Return True when one sentence asserts a notable, checkable outcome."""
    lowered = str(sentence or "").lower()
    return any(
        re.search(r"\b" + marker + r"\b", lowered)
        for marker in _GROUNDING_CLAIM_MARKERS
    )


def _unsupported_proper_nouns(sentence, evidence_keys):
    """Return the names of one sentence that the evidence never mentions."""
    unsupported = []
    for name in _proper_nouns(sentence):
        if not (_grounding_token_keys(name.lower()) & evidence_keys):
            unsupported.append(name)
    return unsupported


def _is_engagement_sentence(sentence):
    """Return True when one sentence only invites the reader to engage.

    An invitation to follow, react, share or comment makes no factual
    assertion, so it is never audited as a claim.
    """
    lowered = str(sentence or "").lower()
    return any(
        pattern.search(lowered) for pattern in _ENGAGEMENT_PATTERNS.values()
    )


def _is_auditable_claim(sentence):
    """Return True when one sentence makes a checkable factual assertion."""
    text = str(sentence or "").strip()
    if not text:
        return False
    if text.endswith("?"):
        # A question invites the reader; it asserts nothing.
        return False
    lowered = text.lower()
    has_number = bool(_NUMBER_RE.search(text)) or any(
        re.search(r"\b" + marker + r"\b", lowered)
        for marker in _GROUNDING_NUMBER_WORDS
    )
    has_marker = _has_claim_marker(text)
    has_quantifier = any(
        re.search(r"\b" + marker + r"\b", lowered)
        for marker in _GROUNDING_QUANTIFIER_MARKERS
    )
    if has_number or has_marker or has_quantifier:
        return True
    if _proper_nouns(text):
        # A named subject can still be an invitation rather than a claim.
        if not _is_engagement_sentence(text):
            return True
    return False


def validate_factual_grounding(caption, verified_facts=None, strategy=None):
    """Audit non-numeric factual claims against evidence-bound facts.

    The audit is conservative: only sentences that make a checkable factual
    assertion are inspected, and a sentence is only rejected when its
    content is not supported by the verified facts.  Any detected
    ungrounded claim blocks publication (fail closed).

    When no evidence-bound fact is available there is nothing to audit
    against; numeric grounding is still enforced by the caller.
    """
    facts = verified_facts
    if facts is None:
        facts = (strategy or {}).get("key_facts") or []
    evidence_keys = _evidence_token_keys(facts)
    if not evidence_keys:
        return {
            "ok": True,
            "reasons": [],
            "audited": False,
            "ungrounded_claims": [],
            "evidence_token_count": 0,
        }

    body = strip_trailing_hashtag_block(caption)
    ungrounded = []
    for sentence in _sentences(body):
        if not _is_auditable_claim(sentence):
            continue
        tokens = _grounding_tokens(sentence)
        if len(tokens) < GROUNDING_MIN_CONTENT_TOKENS:
            continue
        supported = [
            token for token in tokens
            if _grounding_token_keys(token) & evidence_keys
        ]
        ratio = len(supported) / len(tokens)
        # A claim about a subject the evidence never mentions is never
        # grounded, however much surrounding vocabulary it repeats.
        unknown_names = _unsupported_proper_nouns(sentence, evidence_keys)
        if _has_claim_marker(sentence) and unknown_names:
            ungrounded.append({
                "sentence": sentence[:200],
                "supported_tokens": len(supported),
                "total_tokens": len(tokens),
                "support_ratio": round(ratio, 3),
                "unsupported_names": unknown_names,
            })
            continue
        if ratio >= GROUNDING_MIN_SUPPORT_RATIO and supported:
            continue
        ungrounded.append({
            "sentence": sentence[:200],
            "supported_tokens": len(supported),
            "total_tokens": len(tokens),
            "support_ratio": round(ratio, 3),
            "unsupported_names": unknown_names,
        })

    return {
        "ok": not ungrounded,
        "reasons": ["ungrounded_claim"] if ungrounded else [],
        "audited": True,
        "ungrounded_claims": ungrounded,
        "evidence_token_count": len(evidence_keys),
    }


def validate_engagement_distribution(caption, strategy=None):
    """Inspect where follow/react/share/comment invitations appear.

    Device-free and read-only. Absence of an action is reported in
    ``missing_actions`` but is not a blocking reason by itself: short or
    technical captions may legitimately omit an invitation. Blocking reasons
    are reserved for patterns that damage readability or manipulate readers.
    """
    body = strip_trailing_hashtag_block(caption)
    checked = _mask_protected_spans(body)
    paragraphs = [part.strip() for part in checked.split("\n\n") if part.strip()]
    low_body = checked.lower()

    occurrences = {action: [] for action in _ENGAGEMENT_ACTIONS}
    grouped = []
    for index, paragraph in enumerate(paragraphs, 1):
        present = [
            action for action, pattern in _ENGAGEMENT_PATTERNS.items()
            if pattern.search(paragraph)
        ]
        # A question mark is a comment invitation only in the closing
        # paragraph; rhetorical questions in the body are not COMMENT CTAs.
        if (
            index == len(paragraphs)
            and _FINAL_QUESTION_RE.search(paragraph)
            and "COMMENT" not in present
        ):
            present.append("COMMENT")
        for action in present:
            occurrences[action].append(index)
        if len(present) >= 3:
            grouped.append(index)

    missing = [action for action in _ENGAGEMENT_ACTIONS if not occurrences[action]]
    placements = [
        {"action": action, "paragraph": occurrences[action][0]}
        for action in _ENGAGEMENT_ACTIONS if occurrences[action]
    ]

    reasons = []
    if any(marker in low_body for marker in _GENERIC_CTA_MARKERS):
        reasons.append("generic_cta")
    if grouped:
        reasons.append("grouped_ctas")
    if any(marker in low_body for marker in _URGENCY_MARKERS):
        reasons.append("manufactured_urgency")
    if any(marker in low_body for marker in _POPULARITY_MARKERS):
        reasons.append("manufactured_popularity")

    sentences = [
        part.strip().lower()
        for part in re.split(r"[.!?]+", checked) if part.strip()
    ]
    cta_sentences = [
        sentence for sentence in sentences
        if any(pattern.search(sentence) for pattern in _ENGAGEMENT_PATTERNS.values())
    ]
    if len(cta_sentences) != len(set(cta_sentences)):
        reasons.append("duplicated_cta_sentence")

    if len(paragraphs) >= 4:
        only_final = all(
            set(indexes) == {len(paragraphs)}
            for indexes in occurrences.values() if indexes
        ) and any(occurrences.values())
        if only_final:
            reasons.append("final_paragraph_only")
        if missing:
            reasons.append("missing_actions")

    blocking = [
        reason for reason in reasons
        if reason not in ("missing_actions", "final_paragraph_only")
    ]
    return {
        "ok": not blocking,
        "blocking_reasons": blocking,
        "reasons": reasons,
        "actions": occurrences,
        "placements": placements,
        "missing_actions": missing,
        "all_actions_present": not missing,
        "paragraph_count": len(paragraphs),
        "grouped_paragraphs": grouped,
        "strategy": (strategy or {}).get("primary_type") if isinstance(strategy, dict) else None,
    }


def _mask_protected_spans(text):
    """Blank quoted text, URLs and inline code while preserving line breaks."""
    def _blank(match):
        return re.sub(r"[^\n]", " ", match.group(0))

    return _PROTECTED_SPAN_RE.sub(_blank, text or "")


def _sentences(text):
    return [
        part.strip()
        for part in _SENTENCE_SPLIT_RE.split(text or "") if part.strip()
    ]


def _opening_words(text, count=3):
    return tuple(word.lower() for word in _WORD_RE.findall(text or "")[:count])


def _matched_phrases(text, patterns):
    return sorted({
        match.group(0).strip().lower()
        for pattern in patterns
        for match in pattern.finditer(text or "")
    })


def validate_naturalness(caption, strategy=None):
    """Report AI-like writing habits without rewriting the caption.

    Mild habits are warnings with a targeted correction. Only repeated,
    structural habits are blocking. Quoted text, URLs and inline code are
    ignored so a legitimate punctuation mark does not fail a technical post.
    """
    body = strip_trailing_hashtag_block(caption)
    checked = _mask_protected_spans(body)
    paragraphs = [part.strip() for part in checked.split("\n\n") if part.strip()]
    sentences = _sentences(checked)
    words = _WORD_RE.findall(checked)
    word_count = len(words)

    em_dashes = checked.count("—")
    semicolons = checked.count(";")
    punctuation_limit = max(3, (word_count // 90) + 1)

    blocking = []
    warnings = []
    corrections = []

    if em_dashes >= punctuation_limit:
        blocking.append("excessive_em_dashes")
        corrections.append("Replace em dashes with commas or separate sentences.")
    elif em_dashes:
        warnings.append("em_dash_default")
        corrections.append("Check whether the em dash is essential; a comma or period usually reads better.")

    if semicolons >= punctuation_limit:
        blocking.append("excessive_semicolons")
        corrections.append("Break semicolon chains into commas or full sentences.")
    elif semicolons:
        warnings.append("semicolon_default")
        corrections.append("Prefer a comma or period unless the clauses are closely tied.")

    generic_hits = _matched_phrases(checked, _GENERIC_AI_PATTERNS)
    if len(generic_hits) >= 3:
        blocking.append("generic_ai_phrases")
    elif generic_hits:
        warnings.append("generic_ai_phrases")
    if generic_hits:
        corrections.append("Replace stock AI phrasing with a specific observation from the evidence.")

    transition_hits = _matched_phrases(checked, _UNNATURAL_TRANSITION_PATTERNS)
    if len(transition_hits) >= 2:
        blocking.append("unnatural_transition")
    elif transition_hits:
        warnings.append("unnatural_transition")
    if transition_hits:
        corrections.append("Open with the concrete detail instead of a stock transition.")

    last = paragraphs[-1].lower() if paragraphs else ""
    conclusion_hits = [
        phrase for pattern in _GENERIC_CONCLUSION_PATTERNS
        for phrase in _matched_phrases(last, (pattern,))
    ]
    if conclusion_hits:
        warnings.append("generic_conclusion")
        corrections.append("End on a specific implication or question instead of a summary cliché.")

    openers = [
        _opening_words(sentence, 3) for sentence in sentences
        if len(_opening_words(sentence, 3)) >= 2
    ]
    opener_counts = Counter(openers)
    max_opener_count = max(opener_counts.values(), default=0)
    if max_opener_count >= 4:
        blocking.append("repeated_sentence_openers")
    elif max_opener_count >= 3:
        warnings.append("repeated_sentence_openers")
    if max_opener_count >= 3:
        corrections.append("Vary how sentences begin so the rhythm does not sound generated.")

    consecutive_openers = 1
    max_consecutive = 1
    for previous, current in zip(openers, openers[1:]):
        consecutive_openers = consecutive_openers + 1 if current == previous else 1
        max_consecutive = max(max_consecutive, consecutive_openers)
    if max_consecutive >= 3:
        blocking.append("repeated_sentence_openers")

    paragraph_openers = [
        _opening_words(paragraph, 2) for paragraph in paragraphs
    ]
    paragraph_opener_counts = Counter(paragraph_openers)
    sentence_counts = [len(_sentences(paragraph)) for paragraph in paragraphs]
    uniform_rhythm = (
        len(paragraphs) >= 5
        and len(set(sentence_counts)) == 1
        and sentence_counts[0] in (1, 2)
    )
    dominant_opener_count = max(paragraph_opener_counts.values(), default=0)
    if len(paragraphs) >= 4 and (dominant_opener_count >= 3 or uniform_rhythm):
        warnings.append("formulaic_paragraph_structure")
    if dominant_opener_count >= 4 and uniform_rhythm:
        blocking.append("formulaic_paragraph_structure")
    if "formulaic_paragraph_structure" in warnings or "formulaic_paragraph_structure" in blocking:
        corrections.append("Break the repeated paragraph shape with a different sentence count or opening.")

    intensifiers = len(_INTENSIFIER_RE.findall(checked))
    if intensifiers >= 4:
        warnings.append("intensifier_stack")
        corrections.append("Let the specific fact carry the emphasis instead of stacking intensifiers.")

    engagement = validate_engagement_distribution(caption, strategy)
    if "duplicated_cta_sentence" in engagement["reasons"]:
        blocking.append("duplicate_cta_sentence")
        corrections.append("Use each engagement invitation once; do not repeat the same sentence.")

    warnings = [item for item in dict.fromkeys(warnings) if item not in blocking]
    corrections = list(dict.fromkeys(corrections))
    return {
        "ok": not blocking,
        "blocking_reasons": blocking,
        "warnings": warnings,
        "reasons": blocking + warnings,
        "corrections": corrections,
        "metrics": {
            "word_count": word_count,
            "em_dashes": em_dashes,
            "semicolons": semicolons,
            "punctuation_limit": punctuation_limit,
            "intensifiers": intensifiers,
            "sentence_count": len(sentences),
            "paragraph_count": len(paragraphs),
        },
        "generic_phrases": generic_hits,
        "unnatural_transitions": transition_hits,
        "generic_conclusions": conclusion_hits,
        "sentence_openers": [
            " ".join(opener) for opener, count in opener_counts.most_common(5)
        ],
        "engagement_reasons": engagement["reasons"],
    }


def validate_final_caption(caption, strategy=None, verified_facts=None):
    """Validate the exact final caption. Any uncertainty fails closed."""
    reasons = []
    body = strip_trailing_hashtag_block(caption)
    tags = parse_hashtags(caption)
    paragraphs = [part.strip() for part in body.split("\n\n") if part.strip()]
    low_body = body.lower()

    checks = {}

    count_ok = len(tags) == 5
    checks["hashtag_count"] = "PASS" if count_ok else "FAIL"
    if not count_ok:
        reasons.append("hashtag_count")

    duplicate = has_duplicate_hashtag_block(caption)
    checks["duplicate_hashtags"] = "FAIL" if duplicate else "PASS"
    if duplicate:
        reasons.append("duplicate_hashtag")

    relevance_ok = bool(tags) and all(
        _is_relevant_hashtag(tag, body, strategy) for tag in tags
    )
    checks["hashtag_relevance"] = "PASS" if relevance_ok else "FAIL"
    if not relevance_ok:
        reasons.append("irrelevant_hashtag")

    hook = paragraphs[0] if paragraphs else ""
    hook_ok = (
        len(hook.split()) >= 8
        and not any(marker in hook.lower() for marker in _VAGUE_HOOK_MARKERS)
        and bool(re.search(r"\d|research|study|model|test|experiment", hook.lower()))
    )
    checks["hook_quality"] = "PASS" if hook_ok else "FAIL"
    if not hook_ok:
        reasons.append("vague_hook")

    if any(marker in low_body for marker in _URGENCY_MARKERS):
        reasons.append("manufactured_urgency")
    if any(marker in low_body for marker in _POPULARITY_MARKERS):
        reasons.append("manufactured_popularity")

    readability_ok = (
        3 <= len(paragraphs) <= 8
        and all(len(part.split()) <= 90 for part in paragraphs)
    )
    checks["readability"] = "PASS" if readability_ok else "FAIL"
    if not readability_ok:
        reasons.append("readability")

    facts = verified_facts
    if facts is None:
        facts = (strategy or {}).get("key_facts") or []
    fact_text = " ".join(str(fact) for fact in facts)
    ungrounded = sorted(_numbers(body) - _numbers(fact_text))
    number_grounding_ok = not ungrounded
    if not number_grounding_ok:
        reasons.append("ungrounded_number")

    # Numbers alone do not prove grounding: an invented non-numeric claim
    # must fail closed as well.
    claim_grounding = validate_factual_grounding(caption, facts, strategy)
    checks["claim_grounding"] = "PASS" if claim_grounding["ok"] else "FAIL"
    reasons.extend(claim_grounding["reasons"])
    checks["factual_grounding"] = (
        "PASS" if number_grounding_ok and claim_grounding["ok"] else "FAIL"
    )

    unsupported = [
        pattern for pattern in _BAD_CLAIM_PATTERNS
        if re.search(pattern, low_body)
    ]
    if unsupported:
        reasons.append("unsupported_claim")

    has_question = any("?" in part for part in paragraphs)
    last = paragraphs[-1].lower() if paragraphs else ""
    generic_cta = any(marker in last for marker in _GENERIC_CTA_MARKERS)
    interaction_ok = has_question and not generic_cta
    checks["interaction_prompt"] = "PASS" if interaction_ok else "FAIL"
    if not interaction_ok:
        reasons.append("interaction_prompt")

    engagement = validate_engagement_distribution(caption, strategy)
    checks["engagement_distribution"] = "PASS" if engagement["ok"] else "FAIL"
    reasons.extend(engagement["blocking_reasons"])

    naturalness = validate_naturalness(caption, strategy)
    if naturalness["blocking_reasons"]:
        checks["naturalness"] = "FAIL"
    elif naturalness["warnings"]:
        checks["naturalness"] = "WARN"
    else:
        checks["naturalness"] = "PASS"
    reasons.extend(naturalness["blocking_reasons"])

    return {
        "ok": not reasons,
        "reasons": reasons,
        "checks": checks,
        "hashtags": tags,
        "paragraph_count": len(paragraphs),
        "duplicated_hashtag_block": duplicate,
        "ungrounded_numbers": ungrounded,
        "claim_grounding": claim_grounding,
        "engagement": engagement,
        "naturalness": naturalness,
    }
