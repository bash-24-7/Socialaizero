import argparse
import hashlib
import csv
import json
import re
import subprocess
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from PIL import Image, ImageOps

from screen_analyzer import classify_text
from android_control import capture_screen

PROJECT = Path(__file__).parent
SCREENSHOT = PROJECT / "output/screenshots/latest_screen.png"
SAVE_FILE = PROJECT / "output/trends/captured_posts.json"

THRESHOLD = 35
TOP_LIMIT = 150
BOTTOM_LIMIT = 2380
MIN_CONFIDENCE = 20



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

    # Remove the feed's expansion control from post text. Tolerate OCR case
    # and spacing variants, but match ONLY the exact "show more" control.
    # "View more" is a false positive and must stay in the post text.
    cleaned = re.sub(
        r"\bshow\s+more\s*$", "", cleaned, flags=re.IGNORECASE
    ).strip()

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


def detect_posts(lines):
    posts = []
    current = None
    previous_bottom = None

    for line in lines:
        text = line["text"]
        lower = text.lower()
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
                "last_body_bottom": None
            }

        current["lines"].append(text)

        if not is_author and top > current["top"]:
            cleaned = clean_ocr_line(line)
            button = detect_show_more_button(line)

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
        })

    return cards


def _load_saved_posts():
    """Load and validate the saved candidate list without modifying it."""
    SAVE_FILE.parent.mkdir(parents=True, exist_ok=True)

    if not SAVE_FILE.exists():
        return []

    try:
        existing = json.loads(SAVE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(
            f"Existing capture file cannot be read safely: {error}"
        )

    if not isinstance(existing, list):
        raise RuntimeError(
            "Existing capture file is not a JSON list. Original preserved."
        )

    if not all(isinstance(item, dict) for item in existing):
        raise RuntimeError(
            "Existing capture file contains invalid entries. Original preserved."
        )

    return existing


def _write_saved_posts(posts):
    """Atomically replace the saved candidate list."""
    temporary_file = SAVE_FILE.with_suffix(".json.tmp")
    try:
        temporary_file.write_text(
            json.dumps(posts, indent=2, ensure_ascii=False),
            encoding="utf-8"
        )
        temporary_file.replace(SAVE_FILE)
    finally:
        if temporary_file.exists():
            temporary_file.unlink()


def save_posts(posts):
    existing = _load_saved_posts()

    known = {
        (item.get("author"), item.get("text"))
        for item in existing
    }

    updated = list(existing)
    added = 0

    for post in posts:
        identity = (post.get("author"), post.get("text"))

        if not all(isinstance(value, str) and value.strip() for value in identity):
            continue

        if identity in known:
            continue

        saved_post = dict(post)
        saved_post["captured_at"] = datetime.now(timezone.utc).isoformat()

        updated.append(saved_post)
        known.add(identity)
        added += 1

    if added:
        _write_saved_posts(updated)

    return added


def update_saved_posts(posts):
    """Merge enriched fields into existing records without adding new ones."""
    existing = _load_saved_posts()
    if not existing:
        return 0

    index = {
        (item.get("author"), item.get("text")): item
        for item in existing
    }

    updated = 0
    for post in posts:
        identity = (post.get("author"), post.get("text"))
        current = index.get(identity)
        if current is None:
            continue

        merged = dict(current)
        merged.update(post)
        index[identity] = merged
        updated += 1

    if updated:
        _write_saved_posts(list(index.values()))

    return updated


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
            "screenshot_sha256": screenshot_hash
        }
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
        if (
            post.get("type") != "ARTICLE_CARD"
            and post.get("show_more") is not None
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
