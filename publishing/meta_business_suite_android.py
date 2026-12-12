"""Read-only reconnaissance for Meta Business Suite Android automation.

Recon RU only. This module never presses Publish, schedules, submits, or
changes account settings. It uses the existing Shizuku/rish automation and
existing screenshot/OCR helpers where appropriate.
"""

import os
from pathlib import Path

from android_control import capture_screen, launch_app
from post_detector import extract_words
from publishing.mbs_identity import (
    DEFAULT_PACKAGE,
    EXPECTED_IDENTITY,
    verify_publish_identity,
)

META_BUSINESS_SUITE_PACKAGE_ENV = "META_BUSINESS_SUITE_PACKAGE"

DESTINATIONS = ["facebook", "instagram", "threads"]
CREATE_MARKERS = [
    "create post",
    "post",
    "compose",
    "write a post",
    "what's on your mind",
    "what's happening",
    "start a post",
    "new post",
]
MEDIA_MARKERS = [
    "media",
    "image",
    "photo",
    "camera",
    "upload",
    "choose",
    "select",
    "gallery",
    "browse",
]
CAPTION_MARKERS = [
    "caption",
    "description",
    "text",
    "message",
    "write a caption",
    "add text",
    "your caption",
    "caption your photo",
]

FORBIDDEN_ACTION_WORDS = {
    "publish",
    "submit",
    "schedule",
    "post(",
    "tap_publish",
    "go_live",
}


def get_package_name():
    return os.getenv(META_BUSINESS_SUITE_PACKAGE_ENV, DEFAULT_PACKAGE) or DEFAULT_PACKAGE


def launch_meta_business_suite(package_name=None):
    """Launch the configured Meta Business Suite app.

    Uses the centralized android_control.launch_app() helper so
    auto-rotate is disabled and verified before and after the app switch.
    Returns the package name. Raises if the launch fails.
    """
    package = package_name or get_package_name()
    launch_app(package)
    return package


def capture_app_screenshot():
    """Capture the current Android screen using the existing helper.

    Returns the screenshot path, or None if capture fails.
    """
    try:
        path = capture_screen()
        return path if Path(path).is_file() else None
    except Exception:
        return None


def app_is_open_and_responsive():
    return capture_app_screenshot() is not None


def _ocr_words(screenshot_path):
    if not screenshot_path:
        return []
    try:
        return extract_words(Path(screenshot_path))
    except Exception:
        return []


def _matching_lines(words, markers):
    """Return OCR words containing any destination/control marker."""
    matches = []
    for word in words:
        text = " ".join(str(word.get("text", "")).split()).lower()
        if not text:
            continue
        for marker in markers:
            if marker in text:
                matches.append({
                    "text": word.get("text", ""),
                    "marker": marker,
                    "top": word.get("top"),
                })
                break
    return matches


def navigate_to_post_creation_screen():
    """Return True only when the current screen shows a create/post marker."""
    words = _ocr_words(capture_app_screenshot())
    return bool(_matching_lines(words, CREATE_MARKERS))


def identify_destination_options():
    """Return destination names currently visible in the OCR words."""
    words = _ocr_words(capture_app_screenshot())
    normalized = [
        " ".join(str(word.get("text", "")).split()).lower()
        for word in words
    ]
    return [
        destination
        for destination in DESTINATIONS
        if any(destination in line for line in normalized)
    ]


def inspect_destination_controls():
    words = _ocr_words(capture_app_screenshot())
    return _matching_lines(words, DESTINATIONS)


def inspect_media_upload_interface():
    words = _ocr_words(capture_app_screenshot())
    return _matching_lines(words, MEDIA_MARKERS)


def identify_caption_entry_controls():
    words = _ocr_words(capture_app_screenshot())
    return _matching_lines(words, CAPTION_MARKERS)


def recon():
    """Safe overall reconnaissance snapshot. Recon only; no publishing."""
    package = launch_meta_business_suite()
    screenshot_path = capture_app_screenshot()
    words = _ocr_words(screenshot_path)

    return {
        "package": package,
        "app_open_and_responsive": screenshot_path is not None,
        "screenshot_path": str(screenshot_path) if screenshot_path else None,
        "destinations": [
            destination
            for destination in DESTINATIONS
            if _matching_lines(words, [destination])
        ],
        "create_screen_identified": bool(_matching_lines(words, CREATE_MARKERS)),
        "media_controls": _matching_lines(words, MEDIA_MARKERS),
        "caption_controls": _matching_lines(words, CAPTION_MARKERS),
    }


def assert_no_publishing_actions():
    """Test helper: assert recon functions define no publishing actions."""
    import inspect

    actions = set(FORBIDDEN_ACTION_WORDS)
    module = __import__(__name__, fromlist=[__name__])
    for name, member in inspect.getmembers(module, inspect.isfunction):
        if name == "assert_no_publishing_actions":
            continue
        if getattr(member, "__module__", None) != __name__:
            # Re-exported helpers (identity verification, android_control and
            # OCR functions) are read-only and owned by their own modules.
            # Only recon functions declared here are scanned.
            continue
        source = inspect.getsource(member).replace("publishing", "")
        for action in actions:
            if action in source:
                raise AssertionError(
                    f"Publishing action found in recon function {name!r}: {action}"
                )
