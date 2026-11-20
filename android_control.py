import subprocess
import hashlib
import difflib
import shutil
import re
from pathlib import Path
from PIL import Image

RISH = Path.home() / "bin" / "rish"
SHARED_SCREENSHOT = Path.home() / "storage" / "shared" / "socialai_zero_capture.png"
OUTPUT_DIR = Path(__file__).parent / "output" / "screenshots"


def capture_screen():
    if not RISH.is_file():
        raise FileNotFoundError(f"Shizuku rish not found: {RISH}")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    command = [
        str(RISH),
        "-c",
        "screencap -p /sdcard/socialai_zero_capture.png"
    ]

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=30
    )

    if result.returncode != 0:
        raise RuntimeError(result.stderr or "Screenshot capture failed.")

    if not SHARED_SCREENSHOT.is_file():
        raise FileNotFoundError("Screenshot was not accessible from Termux.")

    destination = OUTPUT_DIR / "latest_screen.png"
    shutil.copy2(SHARED_SCREENSHOT, destination)

    with Image.open(destination) as image:
        image.verify()

    with Image.open(destination) as image:
        print("Screenshot captured successfully.")
        print("Resolution:", image.size)
        print("Format:", image.format)
        print("Saved:", destination)

    return destination



X_PACKAGE = "com.twitter.android"


def _run_rish(command, timeout=30):
    if not RISH.is_file():
        raise FileNotFoundError(f"Shizuku rish not found: {RISH}")
    result = subprocess.run(
        [str(RISH), "-c", command],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "Shizuku command failed.")
    return result.stdout.strip()


def launch_x():
    _run_rish(
        "monkey -p com.twitter.android "
        "-c android.intent.category.LAUNCHER 1"
    )
    print("X launch command completed.")


def launch_x_and_capture():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    command = (
        "monkey -p com.twitter.android "
        "-c android.intent.category.LAUNCHER 1 >/dev/null 2>&1; "
        "sleep 3; "
        "screencap -p /sdcard/socialai_zero_capture.png"
    )
    _run_rish(command, timeout=40)

    if not SHARED_SCREENSHOT.is_file():
        raise FileNotFoundError("X screenshot was not accessible from Termux.")

    destination = OUTPUT_DIR / "latest_screen.png"
    shutil.copy2(SHARED_SCREENSHOT, destination)

    with Image.open(destination) as image:
        image.verify()

    with Image.open(destination) as image:
        print("X launch and screenshot capture completed.")
        print("Resolution:", image.size)
        print("Format:", image.format)
        print("Saved:", destination)

    return destination


def scroll_x_and_capture(start_x=540, start_y=1900, end_x=540,
                         end_y=700, duration_ms=500):
    values = (start_x, start_y, end_x, end_y, duration_ms)
    if any(type(value) is not int for value in values):
        raise TypeError("Swipe values must be integers.")
    if not (0 <= start_x <= 1079 and 0 <= end_x <= 1079):
        raise ValueError("Swipe X coordinates must be 0–1079.")
    if not (0 <= start_y <= 2399 and 0 <= end_y <= 2399):
        raise ValueError("Swipe Y coordinates must be 0–2399.")
    if not 100 <= duration_ms <= 3000:
        raise ValueError("Duration must be 100–3000 ms.")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    command = (
        "monkey -p com.twitter.android "
        "-c android.intent.category.LAUNCHER 1 >/dev/null 2>&1; "
        "sleep 3; "
        f"input swipe {start_x} {start_y} {end_x} {end_y} {duration_ms}; "
        "sleep 2; "
        "screencap -p /sdcard/socialai_zero_capture.png"
    )
    _run_rish(command, timeout=40)

    if not SHARED_SCREENSHOT.is_file():
        raise FileNotFoundError("X screenshot was not accessible from Termux.")

    destination = OUTPUT_DIR / "latest_screen.png"
    shutil.copy2(SHARED_SCREENSHOT, destination)

    with Image.open(destination) as image:
        image.verify()
    with Image.open(destination) as image:
        print("X launched, scrolled, and captured.")
        print("Resolution:", image.size)
        print("Saved:", destination)

    return destination



def _button_region_unchanged(first_path, second_path, button):
    """Compare only the Show more area, ignoring unrelated animations."""
    padding_x = 120
    padding_y = 80

    with Image.open(first_path) as first_image, Image.open(
        second_path
    ) as second_image:
        if first_image.size != second_image.size:
            return False

        width, height = first_image.size
        left = max(0, int(button["left"]) - padding_x)
        top = max(0, int(button["top"]) - padding_y)
        right = min(width, int(button["right"]) + padding_x)
        bottom = min(height, int(button["bottom"]) + padding_y)
        box = (left, top, right, bottom)

        first_region = first_image.convert("RGB").crop(box)
        second_region = second_image.convert("RGB").crop(box)

        return first_region.tobytes() == second_region.tobytes()


def expand_x_post_and_capture(candidate, screenshot_path=None, dry_run=True):
    """Verify the live X screen twice before using fresh Show more coordinates."""
    if not isinstance(candidate, dict):
        raise TypeError("Candidate must be a dictionary.")

    if candidate.get("source_type") == "ARTICLE_CARD":
        raise ValueError("Article cards cannot be expanded as X posts.")

    score = candidate.get("relevance_score")
    final_candidate = type(score) in (int, float) and score >= 35
    expansion_candidate = (
        candidate.get("expansion_eligible") is True
        and type(score) in (int, float)
        and score >= 10
    )
    if not (final_candidate or expansion_candidate):
        raise ValueError("Candidate is not eligible for expansion.")

    if candidate.get("is_likely_ad") or candidate.get("is_likely_spam"):
        raise ValueError("Ads and spam cannot be expanded.")

    original_button = candidate.get("show_more")
    if not isinstance(original_button, dict):
        raise ValueError("No detected Show more button is attached to this candidate.")

    required = (
        "left", "top", "right", "bottom",
        "center_x", "center_y", "confidence"
    )
    if any(key not in original_button for key in required):
        raise ValueError("Button metadata is incomplete.")

    for key in required:
        value = original_button[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"Invalid button coordinate or confidence: {key}")

    if original_button["confidence"] < 70:
        raise ValueError("Button detection confidence is below 70.")

    expected_hash = candidate.get("screenshot_sha256")
    if not isinstance(expected_hash, str) or len(expected_hash) != 64:
        raise ValueError("Candidate has no valid screenshot fingerprint.")

    original_path = (
        Path(screenshot_path)
        if screenshot_path
        else OUTPUT_DIR / "latest_screen.png"
    )
    if not original_path.is_file():
        raise FileNotFoundError(f"Screenshot not found: {original_path}")

    original_hash = hashlib.sha256(original_path.read_bytes()).hexdigest()
    if original_hash != expected_hash:
        raise ValueError(
            "Original screenshot changed since analysis; refusing stale candidate."
        )

    def normalize(value):
        return " ".join(
            re.sub(r"[^a-z0-9@]+", " ", str(value).lower()).split()
        )

    def author_matches(old_author, new_author):
        old_handle = re.search(r"@[a-z0-9_]+", str(old_author).lower())
        new_handle = re.search(r"@[a-z0-9_]+", str(new_author).lower())

        if old_handle and new_handle:
            return old_handle.group(0) == new_handle.group(0)

        return difflib.SequenceMatcher(
            None, normalize(old_author), normalize(new_author)
        ).ratio() >= 0.88

    def text_matches(old_text, new_text):
        old_text = normalize(old_text)
        new_text = normalize(new_text)

        if min(len(old_text), len(new_text)) < 40:
            return False

        similarity = difflib.SequenceMatcher(
            None, old_text, new_text
        ).ratio()

        return similarity >= 0.72

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # Local import avoids the android_control/post_detector import cycle.
    from post_detector import analyze

    print("Capturing current X screen without relaunching...")
    first_capture = capture_screen()

    verification_path = OUTPUT_DIR / "expansion_verification.png"
    shutil.copy2(first_capture, verification_path)

    print("\nAnalyzing fresh screen in dry-run mode...")
    fresh_analysis = analyze(
        verification_path,
        dry_run=True,
        return_details=True,
    )

    # Verify against every detected post, not only fresh expansion candidates.
    # OCR can lower a post's score between captures while the post and button
    # are still visibly unchanged.
    fresh_posts = fresh_analysis.get("posts")
    if fresh_posts is None:
        fresh_posts = fresh_analysis.get("expansion_candidates", [])

    matches = []
    for fresh in fresh_posts:
        if not author_matches(candidate.get("author"), fresh.get("author")):
            continue

        if not text_matches(candidate.get("text"), fresh.get("text")):
            continue

        fresh_button = fresh.get("show_more")
        if not isinstance(fresh_button, dict):
            continue

        if fresh_button.get("confidence", 0) < 70:
            continue

        dx = abs(
            fresh_button["center_x"] - original_button["center_x"]
        )
        dy = abs(
            fresh_button["center_y"] - original_button["center_y"]
        )

        if dx <= 40 and dy <= 40:
            matches.append(fresh)

    if len(matches) != 1:
        raise RuntimeError(
            "Fresh-screen verification failed: expected exactly one "
            f"matching post and button, found {len(matches)}. Refusing to tap."
        )

    verified_candidate = matches[0]
    fresh_button = verified_candidate["show_more"]
    x = round(fresh_button["center_x"])
    y = round(fresh_button["center_y"])

    with Image.open(verification_path) as image:
        width, height = image.size
        image.verify()

    if not (0 <= x < width and 0 <= y < height):
        raise ValueError("Fresh button coordinates are outside the screenshot.")

    print("\nFresh post verification passed.")
    print("Author:", verified_candidate["author"])
    print("Post text similarity: at least 72%")
    print("Original button:", original_button["center_x"], original_button["center_y"])
    print("Fresh button:", x, y)

    if dry_run:
        print("\nDRY RUN: No tap executed.")
        print(f"Would tap freshly verified Show more at ({x}, {y}).")
        print("Screen stability check skipped because no tap will occur.")
        return None

    # Capture once more. Only the Show more area must remain unchanged;
    # unrelated feed animations must not block a verified tap.
    print("Checking that the Show more area has not changed...")
    second_capture = capture_screen()

    if not _button_region_unchanged(
        verification_path, second_capture, fresh_button
    ):
        raise RuntimeError(
            "Show more area changed during verification; refusing to tap."
        )

    print("Show more area stability check passed.")

    # No monkey launch here: tap the verified coordinates on the unchanged screen.
    command = (
        f"input tap {x} {y}; "
        "sleep 2; "
        "screencap -p /sdcard/socialai_zero_capture.png"
    )
    _run_rish(command, timeout=30)

    if not SHARED_SCREENSHOT.is_file():
        raise FileNotFoundError(
            "Post-tap X screenshot was not accessible from Termux."
        )

    destination = OUTPUT_DIR / "latest_screen.png"
    shutil.copy2(SHARED_SCREENSHOT, destination)

    with Image.open(destination) as image:
        image.verify()

    with Image.open(destination) as image:
        print("\nVerified X expansion tap completed.")
        print("Resolution:", image.size)
        print("Saved:", destination)

    return destination

def swipe_screen(start_x=540, start_y=1900, end_x=540,
                 end_y=700, duration_ms=500):
    values = (start_x, start_y, end_x, end_y, duration_ms)
    if any(type(value) is not int for value in values):
        raise TypeError("Swipe values must be integers.")
    if not (0 <= start_x <= 1079 and 0 <= end_x <= 1079):
        raise ValueError("Swipe X coordinates must be 0–1079.")
    if not (0 <= start_y <= 2399 and 0 <= end_y <= 2399):
        raise ValueError("Swipe Y coordinates must be 0–2399.")
    if not 100 <= duration_ms <= 3000:
        raise ValueError("Duration must be 100–3000 ms.")

    _run_rish(
        f"input swipe {start_x} {start_y} {end_x} {end_y} {duration_ms}"
    )
    print("Swipe command completed.")


def launch_x_and_swipe(start_x=540, start_y=1900, end_x=540,
                       end_y=700, duration_ms=500):
    values = (start_x, start_y, end_x, end_y, duration_ms)
    if any(type(value) is not int for value in values):
        raise TypeError("Swipe values must be integers.")
    if not (0 <= start_x <= 1079 and 0 <= end_x <= 1079):
        raise ValueError("Swipe X coordinates must be 0–1079.")
    if not (0 <= start_y <= 2399 and 0 <= end_y <= 2399):
        raise ValueError("Swipe Y coordinates must be 0–2399.")
    if not 100 <= duration_ms <= 3000:
        raise ValueError("Duration must be 100–3000 ms.")

    command = (
        "monkey -p com.twitter.android "
        "-c android.intent.category.LAUNCHER 1 >/dev/null 2>&1; "
        "sleep 2; "
        f"input swipe {start_x} {start_y} {end_x} {end_y} {duration_ms}"
    )
    _run_rish(command, timeout=35)
    print("X launched and feed swipe completed.")


if __name__ == "__main__":
    try:
        capture_screen()
    except Exception as error:
        print("Android capture error:", error)
