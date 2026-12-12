import argparse
import hashlib
import csv
import json
import re
import subprocess
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from xml.etree import ElementTree
from PIL import Image, ImageOps

import candidate_store
from screen_analyzer import classify_text
from android_control import capture_screen

PROJECT = Path(__file__).parent
SCREENSHOT = PROJECT / "output/screenshots/latest_screen.png"
SAVE_FILE = PROJECT / "output/trends/captured_posts.json"

THRESHOLD = 35
TOP_LIMIT = 150
BOTTOM_LIMIT = 2380
MIN_CONFIDENCE = 20

# X (Twitter) post URL pattern for extracting native post identity from
# hierarchy link nodes. X Android app renders post timestamps and share
# controls as clickable links whose URLs follow this pattern.  Both platform
# names and their subdomains are aliases for the same publishing platform.
X_PLATFORM_NAME = "X"
X_PLATFORM_DOMAIN = "x.com"
_X_POST_URL_RE = re.compile(
    r"https?://(?:[a-z0-9-]+\.)*(?:x\.com|twitter\.com)"
    r"(?::\d+)?/([^/]+)/status/(\d+)",
    re.IGNORECASE,
)


def _ensure_x_platform_identity(post):
    """Attach the canonical X platform identity to a captured post."""
    if not isinstance(post, dict):
        return post
    post["platform"] = X_PLATFORM_NAME
    post["platform_domain"] = X_PLATFORM_DOMAIN
    return post


def _extract_x_post_identity(nodes, handle):
    """Extract status_id and post_url from X hierarchy link nodes.

    Scans region nodes for X post URL patterns
    (https://x.com/{handle}/status/{status_id}). Returns (status_id, post_url)
    or (None, None) when no matching link is found.
    """
    if not handle:
        return None, None
    handle_lower = handle.lstrip("@").lower()
    for node in nodes:
        text = (node.get("text") or "").strip()
        desc = (node.get("desc") or "").strip()
        for value in (text, desc):
            match = _X_POST_URL_RE.search(value)
            if match:
                matched_handle = match.group(1).lower()
                status_id = match.group(2)
                if matched_handle == handle_lower:
                    return status_id, (
                        f"https://x.com/{match.group(1)}/status/{status_id}"
                    )
    return None, None



def remove_media_words(path, words):
    image = Image.open(path).convert("RGB")
    width, height = image.size

    active_rows = []

    for y in range(height):
        pixels = [image.getpixel((x, y)) for x in range(165, min(1050, width))]
        if not pixels:
            continue

        ratio = sum(max(pixel) > 18 for pixel in pixels) / len(pixels)

        if ratio >= 0.80:
            active_rows.append(y)

    regions = []

    for y in active_rows:
        if not regions or y > regions[-1][1] + 1:
            regions.append([y, y])
        else:
            regions[-1][1] = y

    regions = [
        (start, end)
        for start, end in regions
        if end - start + 1 >= 100
    ]

    image.close()

    return [
        word for word in words
        if not any(start <= word["top"] <= end for start, end in regions)
    ]


def extract_words(path):
    # Grayscale autocontrast keeps colored controls such as X's blue
    # "Show more" readable to Tesseract without changing coordinates.
    with Image.open(path) as image:
        processed = ImageOps.autocontrast(image.convert("L"))

    try:
        (PROJECT / "output").mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=PROJECT / "output") as temp_dir:
            ocr_path = Path(temp_dir) / "ocr.png"
            processed.save(ocr_path, format="PNG")
            try:
                result = subprocess.run(
                    [
                        "tesseract",
                        str(ocr_path),
                        "stdout",
                        "-l",
                        "eng",
                        "--psm",
                        "6",
                        "tsv",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
            except subprocess.TimeoutExpired as error:
                raise RuntimeError(
                    f"OCR timed out on screenshot: {path}"
                ) from error
    finally:
        processed.close()

    if result.returncode:
        raise RuntimeError(result.stderr or "OCR failed")

    words = []
    lines = result.stdout.splitlines()

    for line in lines[1:]:
        fields = line.split("\t", 11)
        if len(fields) != 12 or fields[0] != "5":
            continue

        text = fields[11].replace("\t", " ").strip()
        if not text:
            continue

        try:
            word = {
                "text": text,
                "left": int(fields[6]),
                "top": int(fields[7]),
            "width": int(fields[8]),
                "height": int(fields[9]),
                "confidence": float(fields[10])
            }
        except (ValueError, TypeError):
            continue

        if TOP_LIMIT <= word["top"] <= BOTTOM_LIMIT:
            if word["confidence"] >= MIN_CONFIDENCE:
                words.append(word)

    return sorted(words, key=lambda w: (w["top"], w["left"]))


def group_lines(words):
    lines = []

    for word in words:
        target = None

        for line in reversed(lines[-4:]):
            if abs(line["top"] - word["top"]) <= 22:
                target = line
                break

        if target is None:
            target = {"top": word["top"], "words": []}
            lines.append(target)

        target["words"].append(word)

    for line in lines:
        line["words"].sort(key=lambda w: w["left"])
        line["text"] = " ".join(w["text"] for w in line["words"])

    return sorted(lines, key=lambda line: line["top"])



def clean_ocr_line(line):
    words = line["words"]

    # Remove unusually tall interface icons misread as text.
    words = [
        word for word in words
        if word["height"] <= 60
    ]

    # Remove detached interface symbols, not valid handles.
    words = [
        word for word in words
        if word["text"] not in {"]", "o)", "o]", "ﬁ", "Q", "¥", "-y", "@", "["}
    ]

    tokens = []
    for word in words:
        token = word["text"]

        # Repair this exact OCR merge without changing other words.
        if token.lower() == "arequest":
            tokens.extend(["a", "request"])
        elif (
            token.lower() == "al"
            and words.index(word) + 1 < len(words)
            and words[words.index(word) + 1]["text"].lower() == "teammates"
        ):
            tokens.append("AI")
        else:
            tokens.append(token)

    cleaned = " ".join(tokens).strip()

    # Remove exact expansion controls from post text. A trailing "Show more"
    # is removed wherever it occurs in the OCR line. An exact standalone
    # "View more" is also removed: X uses it as an unresolved expansion
    # control, so it must not leak into post text. "View more" embedded in
    # ordinary prose remains content.
    cleaned = re.sub(
        r"\bshow\s+more\s*$", "", cleaned, flags=re.IGNORECASE
    ).strip()
    if re.fullmatch(r"view\s+more", cleaned, flags=re.IGNORECASE):
        cleaned = ""

    return cleaned



def detect_show_more_button(line):
    """Find the complete Show more control using live OCR coordinates."""
    words = line["words"]

    for i in range(len(words) - 1):
        first = words[i]
        second = words[i + 1]

        if first["text"].strip().lower() != "show":
            continue
        if second["text"].strip().lower() != "more":
            continue
        if first["confidence"] < 70 or second["confidence"] < 70:
            continue

        first_center_y = first["top"] + first["height"] / 2
        second_center_y = second["top"] + second["height"] / 2

        gap = second["left"] - (
            first["left"] + first["width"]
        )

        if abs(first_center_y - second_center_y) > 20:
            continue
        if not -5 <= gap <= 60:
            continue

        left = min(first["left"], second["left"])
        right = max(
            first["left"] + first["width"],
            second["left"] + second["width"]
        )
        top = min(first["top"], second["top"])
        bottom = max(
            first["top"] + first["height"],
            second["top"] + second["height"]
        )

        return {
            "left": left,
            "top": top,
            "right": right,
            "bottom": bottom,
            "center_x": round((left + right) / 2),
            "center_y": round((top + bottom) / 2),
            "confidence": min(
                first["confidence"], second["confidence"]
            )
        }

    return None


def _is_exact_expandable_control(control):
    """True only for a verified, exact ``Show more`` control."""
    return (
        isinstance(control, dict)
        and str(control.get("text") or "").strip().lower() == "show more"
        and control.get("tap_available") is not False
    )


def _unresolved_view_more_control(source):
    """Describe an exact standalone X ``View more`` control safely.

    The control is intentionally not tappable: no coordinates are emitted,
    and callers must fail closed rather than guessing a tap target.
    """
    return {
        "text": "View more",
        "source": source,
        "tap_available": False,
        "reason": (
            "unresolved standalone X View more expansion control; "
            "no verified tap target"
        ),
    }


def detect_posts(lines):
    posts = []
    current = None
    previous_bottom = None

    for line in lines:
        text = line["text"]
        lower = text.lower()
        is_view_more_control = lower.strip() == "view more"
        top = line["top"]
        bottom = top + max(w["height"] for w in line["words"])

        has_handle = any(
            word["text"].startswith("@")
            and any(
                char.isalnum() or char == "_"
                for char in word["text"][1:]
            )
            for word in line["words"]
        )

        has_age = bool(re.search(
            r"\b(?:\d+\s*[smhdw]|now|yesterday)\b",
            lower
        ))

        is_author = (
            has_handle
            and has_age
            and any(c.isalpha() for c in text)
            and not any(
                x in lower for x in ["follow", "reply", "share"]
            )
        )

        gap = (
            previous_bottom is not None
            and top - previous_bottom > 250
        )

        if current and (is_author or gap):
            posts.append(current)
            current = None

        if current is None:
            if not is_author:
                previous_bottom = bottom
                continue

            current = {
                "author": text,
                "top": top,
                "bottom": bottom,
                "lines": [],
                "body_line_count": 0,
                "last_body_bottom": None,
                # An explicit state is always recorded: a post is only
                # truncated when a truncation control is actually seen.
                "completeness": "COMPLETE",
            }

        current["lines"].append(text)

        if not is_author and top > current["top"]:
            cleaned = clean_ocr_line(line)
            button = detect_show_more_button(line)

            if is_view_more_control:
                # Exact standalone X control: preserve the unresolved state,
                # remove its label from content, and never manufacture a tap
                # target from it.
                current["show_more"] = _unresolved_view_more_control(
                    "ocr-standalone"
                )
                current["completeness"] = "TRUNCATED"

            if button is not None:
                last_body_bottom = current["last_body_bottom"]
                inline_body_text = bool(cleaned)
                close_to_body = (
                    last_body_bottom is not None
                    and 0 <= top - last_body_bottom <= 100
                )

                if current["body_line_count"] > 0 and (
                    inline_body_text or close_to_body
                ):
                    current["show_more"] = button

            if cleaned:
                current["body_line_count"] += 1
                current["last_body_bottom"] = bottom

        current["bottom"] = bottom
        previous_bottom = bottom

    if current:
        posts.append(current)

    return posts

def detect_article_cards(lines, existing_posts):
    """Detect article previews using a publisher domain and nearby headline."""
    domain_pattern = re.compile(
        r"^(?:(?:from|via)\s+)?(?:https?://)?(?:www\.)?"
        r"([a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
        r"(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+)/?$",
        re.IGNORECASE,
    )

    occupied = [
        (post["top"], post["bottom"])
        for post in existing_posts
    ]
    cards = []

    for index, line in enumerate(lines):
        match = domain_pattern.fullmatch(line["text"].strip())
        if not match:
            continue

        publisher_top = line["top"]
        if any(top <= publisher_top <= bottom for top, bottom in occupied):
            continue

        domain = match.group(1).lower()
        headline_lines = []

        for previous in reversed(lines[max(0, index - 3):index]):
            if publisher_top - previous["top"] > 120:
                break
            if any(
                top <= previous["top"] <= bottom
                for top, bottom in occupied
            ):
                break

            text = clean_ocr_line(previous).strip()
            if not text or "@" in text:
                continue
            if domain_pattern.fullmatch(text):
                continue
            if re.fullmatch(r"(?i)(show more|follow|reply|share|like)", text):
                continue

            headline_lines.append((previous["top"], text))

        if not headline_lines:
            continue

        headline_lines.reverse()
        headline = " ".join(text for _, text in headline_lines).strip()
        words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'-]*", headline)

        if len(words) < 5:
            continue

        cards.append({
            "author": f"ARTICLE_CARD | {domain}",
            "text": headline,
            "top": headline_lines[0][0],
            "bottom": publisher_top + max(
                word["height"] for word in line["words"]
            ),
            "type": "ARTICLE_CARD",
            "publisher_domain": domain,
            "completeness": "COMPLETE",
        })

    return cards


def _load_saved_posts(save_file=None):
    """Load and validate the saved candidate list without modifying it."""
    save_file = Path(save_file) if save_file is not None else SAVE_FILE
    # CandidateStoreError remains a RuntimeError for compatibility, while
    # also exposing the shared fail-closed error type to new callers.
    return candidate_store.load_candidates(save_file)


def _write_saved_posts(posts, save_file=None):
    """Atomically replace the saved candidate list under the shared lock."""
    save_file = Path(save_file) if save_file is not None else SAVE_FILE
    candidate_store.write_candidates(save_file, posts)


def compute_candidate_id(author, text):
    """Return a stable candidate ID from author/text only.

    Uses a JSON array so separators inside author/text cannot produce
    ambiguous identities. Deliberately excludes timestamps, screen data,
    and random values.
    """
    return candidate_store.compute_candidate_id(author, text)


def _ensure_candidate_id(post):
    """Assign a deterministic candidate_id when one is missing."""
    if not isinstance(post, dict):
        return post

    existing = post.get("candidate_id")
    if isinstance(existing, str) and existing.strip():
        return post

    post["candidate_id"] = compute_candidate_id(
        post.get("author"), post.get("text")
    )
    return post


def save_posts(posts):
    """Append valid new posts in one locked read-modify-write transaction."""
    if not isinstance(posts, list):
        raise ValueError("Posts to save must be a list.")

    def apply(existing):
        known = {
            (item.get("author"), item.get("text"))
            for item in existing
        }
        added = 0

        for post in posts:
            if not isinstance(post, dict):
                continue
            identity = (post.get("author"), post.get("text"))

            if not all(
                isinstance(value, str) and value.strip()
                for value in identity
            ):
                continue

            _ensure_candidate_id(post)
            _ensure_x_platform_identity(post)
            candidate_store.bind_candidate_claim(post)

            if identity in known:
                continue

            saved_post = dict(post)
            saved_post["captured_at"] = datetime.now(timezone.utc).isoformat()

            existing.append(saved_post)
            known.add(identity)
            added += 1

        return added

    return candidate_store.mutate_candidates(SAVE_FILE, apply)


def update_saved_posts(posts):
    """Merge enriched fields into existing records without adding new ones."""
    if not isinstance(posts, list):
        raise ValueError("Posts to update must be a list.")

    def apply(existing):
        if not existing:
            return 0

        index = {
            (item.get("author"), item.get("text")): position
            for position, item in enumerate(existing)
        }

        updated = 0
        for post in posts:
            if not isinstance(post, dict):
                continue
            identity = (post.get("author"), post.get("text"))
            position = index.get(identity)
            if position is None:
                continue

            _ensure_candidate_id(post)
            _ensure_x_platform_identity(post)
            current = existing[position]
            merged = dict(current)
            merged.update(post)

            current_id = current.get("candidate_id")
            if isinstance(current_id, str) and current_id.strip():
                merged["candidate_id"] = current_id
            candidate_store.bind_candidate_claim(merged)
            # If current has no valid ID, keep the incoming valid ID already
            # merged from `post`; if both are missing, generate deterministically.

            existing[position] = merged
            index[identity] = position
            updated += 1

        for item in existing:
            before = item.get("candidate_id")
            if not (isinstance(before, str) and before.strip()):
                item["candidate_id"] = compute_candidate_id(
                    item.get("author"), item.get("text")
                )

        return updated

    return candidate_store.mutate_candidates(SAVE_FILE, apply)


def backfill_candidate_ids(save_file=None):
    """Backfill deterministic candidate IDs for legacy records.

    Assigns ``compute_candidate_id(author, text)`` to records that lack a
    non-empty ``candidate_id``. Existing IDs are kept unchanged. The file
    is written atomically only when at least one record changed.

    Returns a list of ``{"index": int, "candidate_id": str}`` entries for
    each record that received a new ID.
    """
    save_file = Path(save_file) if save_file is not None else SAVE_FILE
    assigned = []

    def apply(posts):
        for index, post in enumerate(posts):
            if not isinstance(post, dict):
                continue

            author = post.get("author")
            text = post.get("text")
            if not (
                isinstance(author, str)
                and author.strip()
                and isinstance(text, str)
                and text.strip()
            ):
                continue

            existing = post.get("candidate_id")
            if isinstance(existing, str) and existing.strip():
                continue

            _ensure_candidate_id(post)

            after = post.get("candidate_id")
            if isinstance(after, str) and after.strip():
                assigned.append({"index": index, "candidate_id": after})
        return assigned

    return candidate_store.mutate_candidates(save_file, apply)


def analyze(path, dry_run=False, return_details=False):
    if not path.is_file():
        raise FileNotFoundError(path)


    screenshot_hash = hashlib.sha256(path.read_bytes()).hexdigest()

    words = extract_words(path)
    words = remove_media_words(path, words)
    lines = group_lines(words)
    posts = detect_posts(lines)
    posts.extend(detect_article_cards(lines, posts))
    all_candidates = []
    qualified = []
    expansion_candidates = []

    print("\n========== POST CLASSIFICATION ==========")

    for index, post in enumerate(posts, 1):
        if post.get("type") == "ARTICLE_CARD":
            cleaned_author = post["author"]
            content = post["text"]
        else:
            cleaned_lines = []
            for line in lines:
                if not post["top"] <= line["top"] <= post["bottom"]:
                    continue

                cleaned = clean_ocr_line(line)
                if cleaned:
                    cleaned_lines.append(cleaned)

                # Stop only at the control attached to this post.
                button = post.get("show_more")
                if (
                    button is not None
                    and button["top"] <= line["top"] <= button["bottom"]
                ):
                    break

            cleaned_author = clean_ocr_line(
                next(
                    line for line in lines
                    if line["top"] == post["top"]
                )
            )

            content = " ".join(
                line for line in cleaned_lines
                if line and line != cleaned_author and line != "-"
            ).strip()

        result = classify_text(content)

        print(f"\nPOST {index}")
        print("Author:", cleaned_author)
        print("Text:", content)
        print("Categories:", result["categories"])
        print("Matched terms:", result["matched_terms"])
        print("Screening score:", result["relevance_score"], "/ 100")

        candidate = {
            "author": cleaned_author,
            "source_type": post.get("type", "SOCIAL_POST"),
            "publisher_domain": post.get("publisher_domain"),
            "platform": X_PLATFORM_NAME,
            "platform_domain": X_PLATFORM_DOMAIN,
            "text": content,
            "categories": result["categories"],
            "matched_terms": result["matched_terms"],
            "relevance_score": result["relevance_score"],
            "score_type": result["score_type"],
            "strong_matches": result["strong_matches"],
            "context_matches": result["context_matches"],
            "word_count": result["word_count"],
            "is_likely_ad": result["is_likely_ad"],
            "is_likely_spam": result["is_likely_spam"],
            "local_decision": result["decision"],
            "ai_review_status": "PENDING",
            "screen_region": {
                "top": post["top"],
                "bottom": post["bottom"]
            },
            "show_more": post.get("show_more"),
            "completeness": post.get("completeness"),
            "screenshot_sha256": screenshot_hash
        }
        _ensure_candidate_id(candidate)
        # Record the extraction validation state on the candidate itself.
        # Downstream gates require an explicit VALID extraction and a
        # COMPLETE post; a missing state is never treated as usable.
        candidate["validation_status"] = validate_post_record(
            candidate
        )["validation_status"]
        all_candidates.append(candidate)

        if (
            result["relevance_score"] >= THRESHOLD
            and not result["is_likely_ad"]
            and not result["is_likely_spam"]
        ):
            qualified.append(candidate)

        relevant_category = any(
            category in ("AI & Machine Learning", "Technology News")
            for category in result["categories"]
        )
        expansion_control = post.get("show_more")
        expansion_is_exact_show_more = _is_exact_expandable_control(
            expansion_control
        )
        if (
            post.get("type") != "ARTICLE_CARD"
            and expansion_is_exact_show_more
            and result["relevance_score"] >= 10
            and relevant_category
            and not result["is_likely_ad"]
            and not result["is_likely_spam"]
        ):
            expansion_candidate = dict(candidate)
            expansion_candidate["expansion_eligible"] = True
            expansion_candidates.append(expansion_candidate)


    print("\n========== SCREEN DECISION ==========")

    if qualified:
        print("CANDIDATES_FOR_AI_REVIEW")
        print("Qualifying posts:", len(qualified))

        if dry_run:
            print("DRY RUN: Nothing was saved.")
        else:
            added = save_posts(qualified)
            print("New posts saved:", added)
            print("File:", SAVE_FILE)
    else:
        print("SCROLL_RECOMMENDED")
        if not posts:
            print("Reason: No posts detected.")
        else:
            print("Reason: Every post scored below", THRESHOLD, "%.")

    if return_details:
        return {
            "qualified": qualified,
            "expansion_candidates": expansion_candidates,
            "posts": all_candidates,
        }
    return qualified


# --- Hierarchy-based extraction (Parts C4/D) --------------------------
#
# Real-device evidence (2026-11-23, output/audit_2026-11-23/
# device_evidence/): X renders each post as a header row (display name,
# @handle, "· age"), full-text body nodes, and an engagement row of
# Reply/Repost/Like/Impressions content-desc nodes with adjacent count
# text nodes. The hierarchy gives complete text and correct attribution;
# OCR is a complementary fallback only.

_HANDLE_RE = re.compile(r"^@[A-Za-z0-9_]{1,30}$")
_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
_ENGAGEMENT_LABELS = {
    "reply": "replies",
    "repost": "reposts",
    "like": "likes",
    "impressions": "views",
}
_AD_MARKERS = {"ad", "promoted", "sponsored"}
_MEDIA_DESCS = {"image": "image", "video": "video", "gif": "gif"}
_CONTROL_TEXTS = {
    "show more", "view more", "follow", "following", "reply", "share"
}

# A header above this row is a partially scrolled-in post (cropped).
HIERARCHY_TOP_CROP = 40


def _parse_hierarchy_nodes(xml):
    """Parse uiautomator XML into flat node dicts; [] when malformed."""
    if not isinstance(xml, str) or not xml.strip():
        return []
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return []
    # Only a document whose root is the Android <hierarchy> root is
    # trustworthy as UI evidence; other roots never establish identity.
    if root.tag != "hierarchy":
        return []
    nodes = []
    for element in root.iter("node"):
        match = _BOUNDS_RE.search(element.get("bounds", ""))
        if not match:
            continue
        left, top, right, bottom = (int(value) for value in match.groups())
        nodes.append({
            "text": element.get("text", ""),
            "desc": element.get("content-desc", ""),
            "left": left,
            "top": top,
            "right": right,
            "bottom": bottom,
            "clickable": element.get("clickable") == "true",
            "selected": element.get("selected") == "true",
        })
    return nodes


def _same_row(first, second, tolerance=15):
    return abs(first["top"] - second["top"]) <= tolerance


def _engagement_unavailable():
    return {
        key: {"value": None, "source": "unavailable", "status": "unavailable"}
        for key in ("replies", "reposts", "likes", "views")
    }


def extract_posts_from_hierarchy(xml):
    """Extract structured post records from the Android UI hierarchy.

    Boundaries come from author header rows (@handle + age); text,
    timestamp, and engagement are attributed only within their own
    post region. Quoted posts are kept separate. Missing metadata stays
    None — nothing is invented. Returns [] for empty/malformed XML.
    """
    nodes = _parse_hierarchy_nodes(xml)
    if not nodes:
        return []

    headers = []
    for index, node in enumerate(nodes):
        text = node["text"].strip()
        if not _HANDLE_RE.fullmatch(text):
            continue
        name = None
        age = None
        for other in nodes:
            if other is node or not other["text"].strip():
                continue
            if not _same_row(other, node):
                continue
            other_text = other["text"].strip()
            if (
                other["left"] < node["left"]
                and other["left"] >= 150
                and not other_text.startswith(("@", "·"))
                and not re.fullmatch(r"\d+[KMBkmb]?", other_text)
            ):
                if name is None or other["left"] > name["left"]:
                    name = other
            elif other["left"] > node["left"] and other_text.startswith("·"):
                age = other
        headers.append({
            "handle_node": node,
            "handle": text,
            "name": name["text"].strip() if name else None,
            "age": age["text"].strip() if age else None,
            "top": node["top"],
            "bottom": node["bottom"],
        })

    headers.sort(key=lambda header: header["top"])
    screen_bottom = max(node["bottom"] for node in nodes)

    # A header appearing before the previous post's engagement row is a
    # quoted post inside that post, not a new standalone post.
    engagement_tops = []
    for index, header in enumerate(headers):
        next_top = (
            headers[index + 1]["top"]
            if index + 1 < len(headers) else screen_bottom
        )
        row_tops = [
            node["top"] for node in nodes
            if node["desc"].strip().lower() in _ENGAGEMENT_LABELS
            and header["bottom"] <= node["top"] < next_top
        ]
        engagement_tops.append(min(row_tops) if row_tops else next_top)
    nested = [
        index > 0 and header["top"] <= engagement_tops[index - 1]
        for index, header in enumerate(headers)
    ]

    posts = []
    for index, header in enumerate(headers):
        if nested[index]:
            continue
        region_end = screen_bottom
        for other_index in range(index + 1, len(headers)):
            if not nested[other_index]:
                region_end = headers[other_index]["top"]
                break
        region = [
            node for node in nodes
            if header["top"] <= node["top"] < region_end
        ]

        # A nested handle row inside the region is a quoted post.
        quoted = None
        inner_headers = [
            other for other in headers
            if other is not header
            and header["top"] < other["top"] < region_end
        ]
        text_end = region_end
        if inner_headers:
            inner = inner_headers[0]
            text_end = inner["top"]
            inner_region = [
                node for node in nodes
                if inner["top"] <= node["top"] < region_end
            ]
            quoted_text = " ".join(
                node["text"] for node in inner_region
                if node["text"].strip()
                and node["top"] > inner["bottom"]
                and node["left"] >= 150
                and node["text"].strip().lower() not in _CONTROL_TEXTS
            ).strip()
            quoted = {
                "author_name": inner["name"],
                "author_handle": inner["handle"],
                "timestamp_display": inner["age"],
                "text": quoted_text or None,
            }

        # Engagement: count text nodes beside the labeled desc nodes.
        engagement = _engagement_unavailable()
        engagement_tops = []
        for node in region:
            label = _ENGAGEMENT_LABELS.get(node["desc"].strip().lower())
            if not label:
                continue
            engagement_tops.append(node["top"])
            for other in region:
                if (
                    other["text"].strip()
                    and _same_row(other, node, tolerance=12)
                    and other["left"] >= node["right"] - 5
                    and other["left"] <= node["right"] + 130
                ):
                    engagement[label] = {
                        "value": other["text"].strip(),
                        "source": "hierarchy",
                        "status": "extracted",
                    }
                    break

        body_parts = []
        media_type = None
        is_ad = False
        show_more = None
        body_bottom = header["bottom"]
        for node in region:
            desc_low = node["desc"].strip().lower()
            text_low = node["text"].strip().lower()
            if desc_low in _MEDIA_DESCS and node["top"] > header["bottom"]:
                media_type = _MEDIA_DESCS[desc_low]
            if text_low in _AD_MARKERS or desc_low in _AD_MARKERS:
                is_ad = True
            if node["top"] <= header["bottom"] or node["top"] >= text_end:
                continue
            if any(abs(node["top"] - top) <= 12 for top in engagement_tops):
                continue
            expansion_text_low = (
                text_low
                if text_low in {"show more", "view more"}
                else desc_low
            )
            if expansion_text_low in {"show more", "view more"}:
                control_text = node["text"].strip() or node["desc"].strip()
                if expansion_text_low == "show more":
                    show_more = {
                        "text": control_text,
                        "left": node["left"],
                        "top": node["top"],
                        "right": node["right"],
                        "bottom": node["bottom"],
                        "center_x": round((node["left"] + node["right"]) / 2),
                        "center_y": round((node["top"] + node["bottom"]) / 2),
                        "source": "hierarchy",
                    }
                else:
                    # Exact standalone X control. It is unresolved and
                    # non-tappable; omitting coordinates prevents any caller
                    # from turning a control label into an arbitrary tap.
                    show_more = _unresolved_view_more_control(
                        "hierarchy-standalone"
                    )
                continue
            if not node["text"].strip():
                continue
            if text_low in _AD_MARKERS:
                continue
            if text_low in _CONTROL_TEXTS:
                continue
            if node["left"] < 150:
                continue
            if quoted and node["top"] >= text_end:
                continue
            body_parts.append(node["text"])
            body_bottom = max(body_bottom, node["bottom"])

        text = " ".join(part.strip() for part in body_parts).strip()

        # Real device evidence (2026-11-23): X sometimes renders the
        # expansion control INSIDE the post's own text node, e.g.
        # "...interested in getting hands-on. Show more". Strip only an
        # exact trailing "Show more" (never an inline "View more" phrase,
        # never a mid-sentence phrase) and record it as a non-tappable
        # control:
        # the hierarchy has no separate bounds for it, so the expansion
        # path's coordinate/confidence checks fail closed instead of
        # tapping the middle of the paragraph.
        if show_more is None and re.search(
            r"\bshow\s+more\s*$", text, flags=re.IGNORECASE
        ):
            text = re.sub(
                r"\bshow\s+more\s*$", "", text, flags=re.IGNORECASE
            ).rstrip()
            show_more = {
                "text": "Show more",
                "source": "hierarchy-inline",
                "tap_available": False,
                "reason": (
                    "inline control: no separate bounds in the UI hierarchy"
                ),
            }

        if show_more is not None:
            completeness = "TRUNCATED"
        elif header["top"] < HIERARCHY_TOP_CROP or body_bottom >= BOTTOM_LIMIT:
            completeness = "INCOMPLETE"
        else:
            completeness = "COMPLETE"

        posts.append({
            "author_name": header["name"],
            "author_handle": header["handle"],
            "author": (
                f"{header['name']} {header['handle']}".strip()
                if header["name"] else header["handle"]
            ),
            "timestamp_display": header["age"],
            "text": text,
            "engagement": engagement,
            "media_type": media_type,
            "is_ad": is_ad,
            "quoted_post": quoted,
            "show_more": show_more,
            "completeness": completeness,
            "author_association": "trusted",
            "extraction_source": "hierarchy",
            "platform": X_PLATFORM_NAME,
            "platform_domain": X_PLATFORM_DOMAIN,
            "screen_region": {
                "top": header["top"],
                "bottom": max(body_bottom, region_end - 1),
            },
        })
        # Extract native X post identity from hierarchy link nodes.
        status_id, post_url = _extract_x_post_identity(region, header.get("handle"))
        posts[-1]["status_id"] = status_id
        posts[-1]["post_url"] = post_url

    return posts


def capture_is_verified(record):
    """Shared fail-closed predicate for a complete, verified capture.

    Positive ``capture_evidence`` is mandatory. Status labels by themselves
    are not proof, and records without evidence are not silently grandfathered
    as legacy captures. Evidence must additionally prove that the capture did
    not end in review and, for the method-independent label, that the
    hierarchy proof succeeded.
    """
    if not isinstance(record, dict):
        return False
    # Repair (XML-first milestone): a post with a recorded completeness
    # state must be COMPLETE. TRUNCATED/INCOMPLETE/NEEDS_REVIEW can never
    # count as verified, so they never reach downstream gates.
    completeness = record.get("completeness")
    if completeness is not None and completeness != "COMPLETE":
        return False
    # Repair: an unresolved expansion control (e.g. hierarchy-inline
    # "Show more" or standalone "View more", tap_available=False)
    # invalidates the capture.
    show_more = record.get("show_more")
    if isinstance(show_more, dict) and show_more.get("tap_available") is False:
        return False
    if record.get("stitch_status") != "STITCH_VERIFIED":
        return False
    if record.get("capture_status") not in {
        "CAPTURE_COMPLETE_SINGLE_SCREEN",
        "CAPTURE_COMPLETE_MULTISCREEN",
        "CAPTURE_COMPLETE_VERIFIED",
    }:
        return False
    evidence = record.get("capture_evidence")
    if not isinstance(evidence, dict) or not evidence:
        # Label-only records are not capture proof. There is intentionally no
        # implicit legacy migration path here: arbitrary records must not be
        # accepted merely because they carry successful-looking labels.
        return False
    if evidence.get("status") not in {
        "CAPTURE_COMPLETE_SINGLE_SCREEN",
        "CAPTURE_COMPLETE_MULTISCREEN",
        "CAPTURE_COMPLETE_VERIFIED",
        "STITCH_VERIFIED",
    }:
        return False
    if evidence.get("review_reasons"):
        return False
    if (
        evidence.get("status") == "CAPTURE_COMPLETE_VERIFIED"
        or evidence.get("capture_status") == "CAPTURE_COMPLETE_VERIFIED"
    ):
        proof = evidence.get("hierarchy_proof") or {}
        if proof.get("verified") is not True:
            return False
    return True


def promote_capture_completeness(post, capture):
    """Promote a truncated post only on positively verified full capture.

    Never changes identity or completeness when the author association is
    uncertain, the stitch is unverified, the capture stopped at a screen
    budget, contamination/coverage review is pending, or the beginning/end
    of the post was not proven. ``capture_status`` alone is not enough:
    multi-screen captures always carry that label even when incomplete.
    Original evidence is attached for audit; the caller still runs every
    downstream validation gate.
    """
    out = dict(post)
    _ensure_x_platform_identity(out)
    if not isinstance(capture, dict):
        return out
    # Always preserve capture evidence for audit, even when it does not earn
    # promotion; downstream gates must see the unverified state.
    out["capture_status"] = capture.get("capture_status")
    out["stitch_status"] = capture.get("stitch_status")
    out["capture_evidence"] = capture
    if capture.get("reason"):
        out["capture_reason"] = capture.get("reason")
    if capture.get("review_reasons"):
        out["capture_review_reasons"] = list(capture["review_reasons"])
    if out.get("author_association") != "trusted":
        return out
    if capture.get("capture_status") not in {
        "CAPTURE_COMPLETE_SINGLE_SCREEN",
        "CAPTURE_COMPLETE_MULTISCREEN",
        "CAPTURE_COMPLETE_VERIFIED",
    }:
        return out
    if capture.get("stitch_status") != "STITCH_VERIFIED":
        return out
    if capture.get("status") not in {
        "CAPTURE_COMPLETE_SINGLE_SCREEN",
        "STITCH_VERIFIED",
        "CAPTURE_COMPLETE_VERIFIED",
    }:
        return out
    if capture.get("capture_status") == "CAPTURE_COMPLETE_VERIFIED":
        # Method-independent promotion requires an explicit, positively
        # proven hierarchy result (author, identity, beginning/middle/end,
        # boundary and reading order). The status label alone is insufficient.
        proof = capture.get("hierarchy_proof") or {}
        if proof.get("verified") is not True:
            return out
        if proof.get("reasons"):
            return out
        if capture.get("coverage", {}).get("middle") is not True:
            return out
    if capture.get("end_reason") in {"max_screens", "interrupted"}:
        return out
    coverage = capture.get("coverage") or {}
    if coverage.get("beginning") is not True or coverage.get("end") is not True:
        return out
    if capture.get("review_reasons"):
        return out
    # A known-truncated post cannot be proven complete from OCR alone: the
    # final visible line may still be the collapsed tail. Only hierarchy
    # text (post-expansion) or a post never known to be truncated may
    # promote from OCR.
    if (
        capture.get("text_source") == "ocr"
        and (
            out.get("show_more")
            or out.get("completeness") == "TRUNCATED"
        )
    ):
        return out
    text = str(capture.get("text") or out.get("text") or "").strip()
    if not text:
        return out
    out["text"] = text
    out["completeness"] = "COMPLETE"
    out["capture_status"] = capture["capture_status"]
    out["stitch_status"] = capture["stitch_status"]
    out["capture_evidence"] = capture
    return out


def post_fingerprint(record):
    """Deterministic dedup key: source ID first, else normalized identity.

    Normalization (lowercase, collapsed whitespace) makes the key stable
    across OCR case/spacing noise without merging genuinely different
    posts. The original text is never modified.
    """
    status_id = record.get("status_id")
    if isinstance(status_id, str) and status_id.strip():
        return "id:" + status_id.strip()
    handle = (record.get("author_handle") or "").strip().lower()
    name = " ".join((record.get("author_name") or "").split()).lower()
    author = handle or name
    text = " ".join((record.get("text") or "").split()).lower()
    text = re.sub(r"\bshow\s+more\s*$", "", text).strip()
    identity = json.dumps([author, text], separators=(",", ":"), ensure_ascii=False)
    return "fp:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]


def validate_post_record(record, topic_terms=None):
    """Validation gates (Part D1). Returns status + explicit reasons.

    REJECTED records must never be promoted to candidates; NEEDS_REVIEW
    records are stored separately for human inspection. Links and media
    alone are not rejection reasons — the actual post is evaluated.
    """
    reasons = []
    review_reasons = []

    region = record.get("screen_region")
    if not (
        isinstance(region, dict)
        and isinstance(region.get("top"), (int, float))
        and isinstance(region.get("bottom"), (int, float))
    ):
        reasons.append("NO_POST_BOUNDARY")

    text = (record.get("text") or "").strip()
    if not text:
        reasons.append("NO_TEXT")

    evidence = record.get("screenshot_sha256")
    hierarchy_evidence = record.get("hierarchy_evidence")
    if not (
        (isinstance(evidence, str) and len(evidence) == 64)
        or hierarchy_evidence
    ):
        reasons.append("NO_SOURCE_EVIDENCE")

    if record.get("is_ad") or record.get("is_likely_ad"):
        reasons.append("PROMOTED_AD")
    if record.get("is_likely_spam"):
        reasons.append("SPAM")

    completeness = record.get("completeness")
    if completeness == "INCOMPLETE":
        reasons.append("INCOMPLETE_POST")
    elif completeness == "TRUNCATED":
        review_reasons.append("TRUNCATED_POST")
    elif completeness != "COMPLETE":
        # A missing or malformed completeness state is never usable: such a
        # record is not promoted to a candidate.
        review_reasons.append("COMPLETENESS_UNKNOWN")

    if record.get("author_association") == "uncertain":
        review_reasons.append("UNCERTAIN_AUTHOR_ASSOCIATION")

    if topic_terms and text:
        from screen_analyzer import ocr_match_repair
        normalized = ocr_match_repair(
            re.sub(r"\s+", " ", text.lower()).strip()
        )
        relevant = any(
            re.search(
                r"(?<!\w)" + re.escape(str(term).lower()) + r"(?!\w)",
                normalized,
            )
            for term in topic_terms
            if str(term).strip()
        )
        if not relevant:
            reasons.append("NOT_RELEVANT_TO_TOPIC")

    if reasons:
        status = "REJECTED"
    elif review_reasons:
        status = "NEEDS_REVIEW"
    else:
        status = "VALID"
    return {
        "validation_status": status,
        "rejection_reasons": reasons + review_reasons,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Analyze posts without saving them"
    )
    parser.add_argument(
        "--capture",
        action="store_true",
        help="Capture a fresh Android screenshot before analysis"
    )
    args = parser.parse_args()

    try:
        screenshot = capture_screen() if args.capture else SCREENSHOT
        analyze(screenshot, dry_run=args.dry_run)
    except Exception as error:
        print("ERROR:", error)
