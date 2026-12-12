"""Controlled Meta Business Suite caption entry.

Selects the existing generated caption for an approved, fully-generated
candidate and enters it into the Meta Business Suite
(com.facebook.pages.app) Android composer's caption field.

Hard boundaries of this module:
- No "Next", "Publish", "Post", "Share", "Schedule" taps; no submission,
  confirmation, or scheduling of any post.
- No destination selection (Meta auto-publishes to the Page and
  Instagram Business account; Threads is never involved).
- No Meta API calls.
- Candidate statuses, records, and generated assets are never modified.
- Captions are entered as-is (no rewriting of the generated text), except for
  the deterministic, idempotent append of the generated five-hashtag block.
"""

import hashlib
import json
import re
import time
from pathlib import Path

import content_strategy
import candidate_store
from ai.content_approval import check_content_approval
from ai.content_generator import CANDIDATE_FILE
from ai.content_writer import (
    BASE_DIR,
    CONTENT_OUTPUT_DIR,
    extract_platform_sections,
    safe_candidate_directory_name,
)
from android_control import (
    ShizukuError,
    capture_ui_hierarchy,
)
from autox import device_agent as autox_device_agent
from publishing.dry_run_guard import (
    assert_publish_action_allowed as _assert_device_action_allowed,
)
from publishing import caption_quality
from publishing.path_safety import resolve_within
from research.research_agent import filter_verified_facts_against_sources
from publishing.meta_business_suite_attachment import (
    capture_screenshot,
    get_foreground_activity,
    get_ocr_words,
    identify_photo_video_control,
    is_composer_edit_active,
    tap,
)
from screen_analyzer import ocr_match_repair

COMPOSER_ACTIVITY = "BizComposerEditActivity"

# Marker words/phrases that identify the composer's caption input area.
CAPTION_MARKERS = [
    "write something",
    "write a caption",
    "add a caption",
    "type a message",
    "type your message",
    "what's on your mind",
    "share your thoughts",
    "start typing",
    "say something",
    "post something",
    "compose a post",
    "caption",
    "write",
]

CAPTION_SELECTED = "CAPTION_SELECTED"


def _as_word_text(word):
    return " ".join(str(word.get("text", "")).split())


def _fail(error_code, candidate_id=None, caption_verified=False, evidence=None):
    result = {
        "success": False,
        "error_code": error_code,
        "candidate_id": candidate_id,
        "caption_verified": caption_verified,
    }
    if evidence is not None:
        result["evidence"] = evidence
    return result


def _ai_review_status(candidate):
    status = candidate.get("ai_review_status")
    if status:
        return status
    review = candidate.get("ai_review")
    if isinstance(review, dict):
        return review.get("status")
    return None


def _verified_for_content(candidate):
    return (
        candidate.get("evidence_verification_status") == "COMPLETED"
        and candidate.get("evidence_verdict") == "VERIFIED_FOR_CONTENT"
    )


def load_candidate_snapshot_by_id(candidate_id):
    """Read one candidate and its exact store digest under the shared lock."""
    if not safe_candidate_directory_name(candidate_id):
        return None, None
    if not CANDIDATE_FILE.is_file():
        return None, None
    try:
        return candidate_store.get_candidate_snapshot(
            CANDIDATE_FILE, candidate_id
        )
    except candidate_store.CandidateStoreError:
        return None, None


def load_candidate_by_id(candidate_id):
    """Read one candidate under the shared candidate-store lock."""
    record, _digest = load_candidate_snapshot_by_id(candidate_id)
    return record


def _resolve_content_path(candidate):
    """Resolve the generated-content file for a candidate (read-only)."""
    raw = candidate.get("generated_content_path")
    if not raw:
        content_paths = candidate.get("content_paths")
        if isinstance(content_paths, dict):
            raw = content_paths.get("full_content")
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        path = Path(BASE_DIR) / path
    return path if path.is_file() else None


def _quality_context(candidate):
    """Build a deterministic strategy/fact context for caption validation."""
    evidence = {
        "title": candidate.get("title") or candidate.get("topic") or "",
        "text": candidate.get("text") or "",
        "facts": candidate.get("facts") or [],
        "verified": candidate.get("evidence_verdict") == "VERIFIED_FOR_CONTENT",
    }
    strategy = content_strategy.classify_story(evidence)

    verified_facts = []
    report_sources = []
    raw = candidate.get("research_report")
    expected_report_digest = candidate.get("research_report_sha256")
    expected_claim_digest = candidate.get("candidate_claim_sha256")
    if (
        isinstance(raw, str)
        and raw.strip()
        and isinstance(expected_report_digest, str)
        and len(expected_report_digest) == 64
        and isinstance(expected_claim_digest, str)
        and len(expected_claim_digest) == 64
    ):
        report_path = Path(raw)
        if not report_path.is_absolute():
            report_path = BASE_DIR / report_path
        try:
            report_path = resolve_within(report_path, BASE_DIR)
        except (ValueError, OSError):
            report_path = None
        if report_path and report_path.is_file():
            try:
                report_bytes = report_path.read_bytes()
                if (
                    hashlib.sha256(report_bytes).hexdigest()
                    != expected_report_digest
                ):
                    raise ValueError("Research report digest mismatch.")
                data = json.loads(report_bytes.decode("utf-8"))
                if (
                    not isinstance(data, dict)
                    or data.get("candidate_id") != candidate.get("candidate_id")
                    or data.get("candidate_claim_sha256")
                    != expected_claim_digest
                ):
                    raise ValueError("Research report binding mismatch.")
            except (OSError, UnicodeError, ValueError, TypeError):
                data = {}
            report = data.get("report") if isinstance(data, dict) else {}
            raw_sources = data.get("sources") if isinstance(data, dict) else None
            if isinstance(raw_sources, list):
                report_sources = [
                    source for source in raw_sources if isinstance(source, dict)
                ]
            facts = report.get("verified_facts") if isinstance(report, dict) else None
            if isinstance(facts, list):
                verified_facts = [
                    str(fact).strip() for fact in facts if str(fact).strip()
                ]

    # Never let an unverified LLM-written fact become the grounding authority.
    # Every retained fact must be supported by the collected source evidence.
    strategy_facts = [
        str(fact).strip()
        for fact in (strategy.get("key_facts") or [])
        if str(fact).strip()
    ]
    if report_sources:
        verified_facts = filter_verified_facts_against_sources(
            verified_facts, report_sources
        )
        strategy_facts = filter_verified_facts_against_sources(
            strategy_facts, report_sources
        )
    else:
        verified_facts = []
        strategy_facts = []

    verified_facts = list(dict.fromkeys(verified_facts + strategy_facts))
    if verified_facts:
        strategy["key_facts"] = verified_facts
    return strategy, verified_facts


def select_caption(candidate):
    """Select the existing generated caption for an approved candidate.

    Gates: candidate validity, approval, content-generation completeness,
    caption-file existence/readability, a non-empty caption, exactly five
    generated hashtags, and the final-caption quality gate. Returns a
    structured result; never modifies any data.

    Failure codes: INVALID_CANDIDATE, CANDIDATE_REJECTED,
    CANDIDATE_NEEDS_VERIFICATION, CANDIDATE_CONTENT_NOT_COMPLETE,
    CAPTION_FILE_MISSING, CAPTION_DIR_MISMATCH, CAPTION_EMPTY,
    CAPTION_QUALITY_FAILED.
    """
    if not isinstance(candidate, dict):
        return _fail("INVALID_CANDIDATE")

    candidate_id = candidate.get("candidate_id")
    if not safe_candidate_directory_name(candidate_id):
        return _fail("INVALID_CANDIDATE", candidate_id=candidate_id)

    approval = check_content_approval(candidate)
    if not approval["approved"]:
        return _fail("CANDIDATE_REJECTED", candidate_id=candidate_id)

    if (
        _ai_review_status(candidate) == "NEEDS_VERIFICATION"
        and not _verified_for_content(candidate)
    ):
        return _fail("CANDIDATE_NEEDS_VERIFICATION", candidate_id=candidate_id)

    if candidate.get("content_generation_status") != "COMPLETED":
        return _fail("CANDIDATE_CONTENT_NOT_COMPLETE", candidate_id=candidate_id)

    content_path = _resolve_content_path(candidate)
    if content_path is None:
        return _fail("CAPTION_FILE_MISSING", candidate_id=candidate_id)

    if candidate_id:
        candidate_dir = CONTENT_OUTPUT_DIR / safe_candidate_directory_name(candidate_id)
        # Canonical containment (G3): lexical checks accept ".." traversal
        # and symlink escapes. Pin the containment root inside
        # CONTENT_OUTPUT_DIR and read via the resolved canonical path.
        try:
            resolve_within(candidate_dir, CONTENT_OUTPUT_DIR)
            content_path = resolve_within(content_path, candidate_dir)
        except ValueError:
            return _fail("CAPTION_DIR_MISMATCH", candidate_id=candidate_id)

    try:
        content = content_path.read_text(encoding="utf-8")
    except OSError:
        return _fail("CAPTION_FILE_MISSING", candidate_id=candidate_id)

    if not content.strip():
        return _fail("CAPTION_EMPTY", candidate_id=candidate_id)

    sections = extract_platform_sections(content)
    hashtags = sections.get("hashtags") or []
    facebook_caption = (sections.get("facebook") or "").strip()
    instagram_caption = (sections.get("instagram") or "").strip()
    # A platform section that carries nothing but the generated hashtag
    # block is not a caption.
    if not caption_quality.strip_trailing_hashtag_block(facebook_caption):
        facebook_caption = ""
    if not caption_quality.strip_trailing_hashtag_block(instagram_caption):
        instagram_caption = ""
    base_caption = (facebook_caption or instagram_caption or "").strip()

    if not base_caption:
        return _fail("CAPTION_EMPTY", candidate_id=candidate_id)

    # The six-section contract is mandatory.  The generated hashtag block is
    # appended exactly once and the final-caption quality gate always runs.
    # A legacy caption without a five-hashtag section is never accepted and
    # no hashtags are ever invented here.
    caption = caption_quality.build_final_caption(base_caption, hashtags)
    strategy, verified_facts = _quality_context(candidate)
    quality = caption_quality.validate_final_caption(
        caption, strategy, verified_facts
    )
    if not quality["ok"]:
        return _fail(
            "CAPTION_QUALITY_FAILED",
            candidate_id=candidate_id,
            evidence=quality,
        )

    return {
        "success": True,
        "error_code": CAPTION_SELECTED,
        "candidate_id": candidate_id,
        "caption": caption,
        "caption_source": "facebook" if facebook_caption else "instagram",
        "caption_characters": len(caption),
        "hashtags": caption_quality.parse_hashtags(caption),
        "paragraph_count": len(
            [part for part in caption.split("\n\n") if part.strip()]
        ),
        "duplicated_hashtag_block": caption_quality.has_duplicate_hashtag_block(
            caption
        ),
        "quality": quality,
    }


def identify_caption_field(words, photo_control=None):
    """Identify the composer caption field from OCR words.

    Requires marker evidence (placeholder/label text) and, when a media
    row is visible, places the field above the media row. Returns the
    marker word with center_x/center_y, or None when identification is not
    reliable (the caller must fail safely).
    """
    media_top = photo_control["top"] if photo_control else None
    best = None

    for word in words:
        confidence = word.get("confidence") or 0.0
        if confidence < 60:
            continue
        text = _as_word_text(word).lower()
        if not text or not any(marker in text for marker in CAPTION_MARKERS):
            continue
        top = word.get("top") or 0
        if media_top is not None and top >= media_top - 80:
            continue
        if best is None or top > best["top"]:
            best = word

    if best is None:
        return None

    best["center_x"] = (best["left"] or 0) + (best["width"] or 0) / 2
    best["center_y"] = (best["top"] or 0) + (best["height"] or 0) / 2
    return best


def identify_caption_field_from_hierarchy(xml):
    """Identify the composer caption field from the UI hierarchy.

    Used as a fallback when OCR cannot read the placeholder text. The
    composer renders the caption input area with a placeholder such as
    "Write something…"; its bounds are authoritative even when OCR misses it.
    """
    try:
        from post_detector import _parse_hierarchy_nodes
    except Exception:
        return None
    nodes = _parse_hierarchy_nodes(xml or "")
    candidates = []
    for node in nodes:
        text = (node.get("text") or "").strip().lower()
        if not text:
            continue
        if any(marker in text for marker in CAPTION_MARKERS):
            top = node.get("top") or 0
            bottom = node.get("bottom") or 0
            left = node.get("left") or 0
            right = node.get("right") or 0
            if bottom - top < 20 or right - left < 20:
                continue
            candidates.append((node, top, left, right, bottom))
    if not candidates:
        return None
    # Prefer the lowest caption marker above the media row, matching OCR logic.
    candidates.sort(key=lambda item: item[1])
    node, top, left, right, bottom = candidates[-1]
    return {
        "text": node.get("text", ""),
        "left": left,
        "top": top,
        "right": right,
        "bottom": bottom,
        "center_x": (left + right) / 2,
        "center_y": (top + bottom) / 2,
        "confidence": 95.0,
        "source": "hierarchy",
    }


def _extract_caption_text(words, photo_control=None):
    """Extract caption-region text from OCR words (matching only)."""
    media_top = photo_control["top"] if photo_control else None
    parts = []
    for word in words:
        top = word.get("top") or 0
        if media_top is not None and top >= media_top - 80:
            continue
        text = _as_word_text(word)
        if text:
            parts.append(text)
    return " ".join(parts).strip()


def _collapsed_text(text):
    """Collapse every whitespace run into one space."""
    return " ".join(str(text or "").split())


def _hierarchy_carries_caption(caption, hierarchy_xml):
    """Return True when one hierarchy node carries the expected caption.

    The comparison is exact or strong and always happens inside a single
    node.  Unrelated nodes are never concatenated, so text assembled from
    several unrelated fields can never be mistaken for the entered caption.
    """
    expected = str(caption or "")
    if not expected.strip():
        return False
    if not isinstance(hierarchy_xml, str) or not hierarchy_xml.strip():
        return False

    try:
        from post_detector import _parse_hierarchy_nodes

        nodes = _parse_hierarchy_nodes(hierarchy_xml)
    except Exception:
        return False

    try:
        from publishing import live_caption_verification as lcv

        exact = lcv.verify_displayed_caption(expected, hierarchy_xml)
        if isinstance(exact, dict) and exact.get("status") == (
            "CAPTION_EXACT_MATCH"
        ):
            return True
    except Exception:
        pass

    collapsed_expected = _collapsed_text(expected)
    if not collapsed_expected:
        return False
    for node in nodes:
        for key in ("text", "desc"):
            observed = _collapsed_text(node.get(key))
            if not observed:
                continue
            if observed == collapsed_expected:
                return True
            # A strong match keeps the whole expected caption inside one
            # node (for example a field that also shows a character count).
            if collapsed_expected in observed:
                return True
    return False


def verify_caption_entry(caption, words, photo_control=None):
    """Verify the entered caption matches the intended caption (OCR-based).

    Detection rules: empty entry -> CAPTION_ENTRY_EMPTY; missing expected
    tokens (>= half of expected tokens) -> CAPTION_MISMATCH; otherwise
    verified. Comparison uses ocr_match_repair on both sides so OCR
    misreads like "Al"/"AI" do not cause false mismatches.
    """
    region_text = _extract_caption_text(words, photo_control)
    expected_tokens = {
        token
        for token in re.findall(r"[a-z0-9'-]+", ocr_match_repair(caption.lower()))
        if token
    }
    observed_tokens = {
        token
        for token in re.findall(
            r"[a-z0-9'-]+", ocr_match_repair(region_text.lower())
        )
        if token
    }

    if not region_text.strip() or not observed_tokens:
        # OCR can miss the entered caption (rendered in a field Tesseract
        # does not read). Fall back to the UI hierarchy: if the caption's
        # first words now appear in a text node, entry succeeded.
        try:
            xml = capture_ui_hierarchy()
        except Exception:
            xml = None
        if xml and _hierarchy_carries_caption(caption, xml):
            return {
                "success": True,
                "error_code": "CAPTION_ENTERED",
                "caption_verified": True,
                "ocr_text": region_text.strip()[:200],
                "missing_tokens": [],
                "expected_word_count": len(expected_tokens),
            }
        return {
            "success": False,
            "error_code": "CAPTION_ENTRY_EMPTY",
            "caption_verified": False,
            "ocr_text": region_text.strip()[:200],
            "expected_word_count": len(expected_tokens),
        }

    missing = expected_tokens - observed_tokens
    if missing and len(missing) >= (len(expected_tokens) + 1) // 2:
        # OCR may have misread the entered caption even though the field
        # contains it. Fall back to the UI hierarchy before declaring a
        # mismatch.
        try:
            xml = capture_ui_hierarchy()
        except Exception:
            xml = None
        if xml and _hierarchy_carries_caption(caption, xml):
            return {
                "success": True,
                "error_code": "CAPTION_ENTERED",
                "caption_verified": True,
                "ocr_text": region_text.strip()[:200],
                "missing_tokens": sorted(missing)[:20],
                "expected_word_count": len(expected_tokens),
            }
        return {
            "success": False,
            "error_code": "CAPTION_MISMATCH",
            "caption_verified": False,
            "ocr_text": region_text.strip()[:200],
            "missing_tokens": sorted(missing)[:20],
            "expected_word_count": len(expected_tokens),
        }

    return {
        "success": True,
        "error_code": "CAPTION_ENTERED",
        "caption_verified": True,
        "ocr_text": region_text.strip()[:200],
        "missing_tokens": sorted(missing)[:20],
        "expected_word_count": len(expected_tokens),
    }


def _capture_words_with_retry(max_attempts=3):
    """Read-only screenshot/OCR with bounded transport-only retries."""
    for attempt in range(max_attempts):
        try:
            return get_ocr_words(capture_screenshot())
        except ShizukuError:
            if attempt == max_attempts - 1:
                raise
            time.sleep(1)


def _wait_for_composer_focus(timeout=12):
    """Wait until MBS is foreground again after the bounded AutoX clipboard run."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if is_composer_edit_active(get_foreground_activity()):
                return True
        except Exception:
            pass
        time.sleep(0.25)
    return False


def _input_caption_text(caption):
    """Replace the focused caption field's exact text through accessibility.

    The installed AutoX 6.5.5 runtime has no keycode-injection API, so the
    former Ctrl+A/KEYCODE_PASTE path cannot survive Shizuku removal.
    Accessibility ``ACTION_SET_TEXT`` sets the complete value in one bounded
    operation, preserving Unicode and blank lines. The existing verbatim OCR
    and hierarchy checks still decide whether entry succeeded, and the caption
    is never rewritten.
    """
    _assert_device_action_allowed(action="android_set_text")
    outcome = autox_device_agent.AutoXDeviceAgent().set_text(caption)
    if not outcome.get("ok"):
        raise RuntimeError(
            "CAPTION_SET_TEXT_FAILED: "
            + str(outcome.get("error_code") or "AUTOX_UNVERIFIED")
        )
    if not _wait_for_composer_focus():
        raise RuntimeError("COMPOSER_FOCUS_LOST_AFTER_SET_TEXT")
    time.sleep(0.5)


def enter_caption_in_composer(caption, post_entry=None):
    """Enter the caption into the Meta Business Suite composer.

    Safe path: verify composer activity, identify the caption field via
    OCR, tap it, type the caption, and verify via OCR. Never taps
    Next/Publish/Post/Schedule. An optional ``post_entry`` callback may
    settle the UI (for example dismiss the keyboard) before verification.
    Failure codes: WRONG_ACTIVITY, CAPTION_FIELD_NOT_FOUND, CAPTION_EMPTY,
    ANDROID_COMMAND_FAILED, and the verification codes from
    verify_caption_entry().
    """
    if not isinstance(caption, str) or not caption.strip():
        return _fail("CAPTION_EMPTY", caption_verified=False)

    activity = get_foreground_activity()
    if not is_composer_edit_active(activity):
        return _fail(
            "WRONG_ACTIVITY",
            caption_verified=False,
            evidence={"activity": activity},
        )

    words = _capture_words_with_retry()
    photo_control = identify_photo_video_control(words)
    field = identify_caption_field(words, photo_control)
    if field is None:
        # OCR may miss the placeholder (light/low-contrast text). Fall back
        # to the authoritative UI hierarchy, which still exposes the field's
        # bounds.
        try:
            xml = capture_ui_hierarchy()
        except Exception:
            xml = None
        field = identify_caption_field_from_hierarchy(xml)
    if field is None:
        return _fail(
            "CAPTION_FIELD_NOT_FOUND",
            caption_verified=False,
            evidence={"ocr_word_count": len(words)},
        )

    try:
        tap(field["center_x"], field["center_y"], label=field.get("text"))
        _input_caption_text(caption)
    except Exception as error:
        return _fail(
            "ANDROID_COMMAND_FAILED",
            caption_verified=False,
            evidence={"error": str(error)[:500]},
        )

    if callable(post_entry):
        post_entry()

    post_words = _capture_words_with_retry()
    verification = verify_caption_entry(caption, post_words, photo_control)

    return {
        "success": verification["success"],
        "error_code": verification["error_code"],
        "caption_verified": verification["caption_verified"],
        "caption": caption,
        "field_evidence": {
            "text": field["text"],
            "top": field["top"],
            "left": field["left"],
            "center_x": field["center_x"],
            "center_y": field["center_y"],
            "confidence": field["confidence"],
        },
        "verification": verification,
    }


def enter_caption_for_candidate(candidate_id):
    """End-to-end: load the approved candidate, select its caption, enter it."""
    record = load_candidate_by_id(candidate_id)
    if record is None:
        return _fail("CANDIDATE_NOT_FOUND", candidate_id=candidate_id)

    selected = select_caption(record)
    if not selected["success"]:
        return selected

    entered = enter_caption_in_composer(selected["caption"])
    result = dict(selected)
    result.update(entered)
    result["candidate_id"] = candidate_id
    return result


def assert_no_publishing_actions():
    """Test helper: assert the caption module defines no publishing actions."""
    import inspect
    import io
    import tokenize

    forbidden = {
        "publish": re.compile(r"\bpublish\b", re.IGNORECASE),
        "submit": re.compile(r"\bsubmit\b", re.IGNORECASE),
        "schedule": re.compile(r"\bschedule\b", re.IGNORECASE),
        "post(": re.compile(r"\bpost\s*\(", re.IGNORECASE),
        "go_live": re.compile(r"\bgo_live\b", re.IGNORECASE),
        # Match the exact verb only.  Words such as ``shared`` describe the
        # candidate store and are not publication actions.
        "share": re.compile(r"\bshare\b", re.IGNORECASE),
    }
    module = __import__(__name__, fromlist=[__name__])
    for name, member in inspect.getmembers(module, inspect.isfunction):
        if name == "assert_no_publishing_actions":
            continue
        if getattr(member, "__module__", None) != module.__name__:
            continue
        raw_source = inspect.getsource(member)
        has_docstring = bool(member.__doc__)
        source_tokens = []
        docstring_skipped = False
        try:
            for token in tokenize.generate_tokens(io.StringIO(raw_source).readline):
                if token.type == tokenize.COMMENT:
                    continue
                if token.type == tokenize.STRING:
                    # The first string in a function source is its docstring.
                    # Remove only that prose; preserve later string literals so
                    # a forbidden tap label such as ``tap("Publish")`` is still
                    # detected.
                    if has_docstring and not docstring_skipped:
                        docstring_skipped = True
                        continue
                source_tokens.append(token.string)
        except tokenize.TokenError:
            source_tokens = [raw_source]
        source = " ".join(source_tokens).replace("publishing", "")
        for action, pattern in forbidden.items():
            if pattern.search(source):
                raise AssertionError(
                    f"Publishing action found in caption function {name!r}: {action}"
                )
