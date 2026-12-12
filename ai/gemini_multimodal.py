"""Multimodal Gemini analysis for X posts: XML text + image evidence.

Builds ``generateContent`` payloads where the original XML-extracted post
text/author is authoritative and attached images are supporting visual
evidence. Text is never reconstructed from images. Uses the shared
ai/gemini_client transport. No API calls happen during import.
"""

import base64
from pathlib import Path

from ai import gemini_client

SUPPORTED_IMAGE_MIME = ("image/png", "image/jpeg", "image/gif")
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # documented per-image size limits


def validate_images(images, max_count=8):
    """Validate a list of image dicts (path/mime/bytes) before sending.

    Returns list of valid entries; raises MultimodalError on bad MIME or
    missing files. Never invents image metadata.
    """
    if images is None:
        images = []
    if len(images) > max_count:
        raise MultimodalError(f"too many images: {len(images)} > {max_count}")
    validated = []
    for idx, image in enumerate(images):
        path = Path(image["path"])
        if not path.is_file():
            raise MultimodalError(f"image {idx} missing: {path}")
        data = path.read_bytes()
        if not data:
            raise MultimodalError(f"image {idx} is empty: {path}")
        mime = image.get("mime_type")
        if mime not in SUPPORTED_IMAGE_MIME:
            raise MultimodalError(
                f"image {idx} unsupported MIME: {mime!r}"
            )
        if len(data) > MAX_IMAGE_BYTES:
            raise MultimodalError(
                f"image {idx} exceeds {MAX_IMAGE_BYTES} bytes"
            )
        validated.append({
            "path": str(path),
            "mime_type": mime,
            "bytes": data,
            "sha256": image.get("sha256"),
        })
    return validated


class MultimodalError(RuntimeError):
    """Raised for unsupported models/MIME, invalid images, or bad requests."""


def build_multimodal_payload(prompt, images=None, system_instruction=None,
                             max_tokens=2000, temperature=0.2):
    """Build the generateContent payload with optional inline image data."""
    images = validate_images(images)
    parts = [{"text": prompt}]
    for image in images:
        parts.append({
            "inline_data": {
                "mime_type": image["mime_type"],
                "data": base64.b64encode(image["bytes"]).decode("ascii"),
            }
        })
    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        },
    }
    if system_instruction is not None:
        payload["systemInstruction"] = {
            "parts": [{"text": str(system_instruction).strip()}]
        }
    return payload


def ask_gemini_multimodal(prompt, images=None, system_instruction=None,
                          max_tokens=2000, temperature=0.2, api_key=None):
    """Send text + optional image evidence to Gemini via the shared client.

    The prompt is authoritative for text; images are supporting evidence.
    Network/API errors propagate as RuntimeError from the transport.
    """
    payload = build_multimodal_payload(
        prompt, images=images, system_instruction=system_instruction,
        max_tokens=max_tokens, temperature=temperature,
    )
    return gemini_client.ask_gemini_with_payload(payload, api_key=api_key)


VISION_ANALYSIS_PROMPT = """You are analyzing attached visual evidence of an X
social post for SocialAI Zero.

Inputs:
1. The original post text extracted from the Android accessibility hierarchy
   (AUTHORITATIVE text - never reconstruct missing original text from images).
2. Author and handle from hierarchy.
3. One or more attached images.

Instructions:
- Describe what the images visibly depict (objects, scenes, readable captions
  that are visibly legible).
- Relate the image to the original post.
- State clearly what is VISIBLE versus what is INFERENCE, and any possible
  contradiction between text and image.
- Do not invent products, brands, model names, events, or technical claims.
- Do not invent numbers, statistics, or dates.
- State uncertainty explicitly.

Output format (sections):
VISIBLE_EVIDENCE:
VISUAL_RELATION:
VISUAL_INFERENCE (if any):
TEXT_IMAGE_CONTRADICTIONS (if any):
UNCERTAINTY:
"""


def analyze_post_images(post, images=None, max_tokens=1200):
    """Run a bounded multimodal analysis of post images.

    Returns a dict: {"status": "ANALYZED", "images": N, "visual_summary": str,
    "errors": []}. Never fabricates results; on failure returns status
    "FAILED" with the error recorded rather than raising.
    """
    try:
        validated = validate_images(images)
        result = ask_gemini_multimodal(
            VISION_ANALYSIS_PROMPT,
            images=validated,
            system_instruction=(
                "You are a multimodal image analyzer for SocialAI Zero. "
                "Be precise about what is visible."
            ),
            max_tokens=max_tokens,
        )
        return {
            "status": "ANALYZED",
            "images": len(validated),
            "visual_summary": result,
            "post_id": post.get("candidate_id"),
            "author": post.get("author"),
            "errors": [],
        }
    except Exception as error:
        return {
            "status": "FAILED",
            "images": len(images or []),
            "visual_summary": "",
            "post_id": post.get("candidate_id"),
            "author": post.get("author"),
            "errors": [f"{type(error).__name__}: {str(error)[:300]}"],
        }
