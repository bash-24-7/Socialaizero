"""Single shared Google Gemini REST client for SocialAI Zero.

Consolidates the two previously duplicated ask_gemini implementations.
Model, endpoint, environment variable name, timeouts and bounded retries are
preserved. Select the system prompt with ``system_instruction`` or
``system_file``; all other callers keep their existing call signatures.
"""

import os
import time
from pathlib import Path

import requests

from secrets_loader import get_secret

BASE_DIR = Path.home() / "SocialAI-Zero"
DEFAULT_SYSTEM_FILE = BASE_DIR / "ai" / "system_prompt.txt"

GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    f"{GEMINI_MODEL}:generateContent"
)
REQUEST_TIMEOUT = 90
MAX_RETRIES = 3
RETRYABLE_STATUSES = (429, 500, 502, 503, 504)



def get_api_key():
    """Read the configured Gemini key without ever printing its value."""
    return get_secret("GEMINI_API_KEY")


def _resolve_instructions(system_instruction, system_file):
    if system_instruction is not None:
        instructions = str(system_instruction).strip()
        if not instructions:
            raise ValueError("System instructions cannot be empty.")
        return instructions

    instructions_file = Path(system_file) if system_file else DEFAULT_SYSTEM_FILE
    if not instructions_file.is_file():
        raise FileNotFoundError(
            f"Gemini system instructions not found: {instructions_file}"
        )
    return instructions_file.read_text(encoding="utf-8").strip()


def ask_gemini(
    prompt,
    max_tokens=1200,
    system_instruction=None,
    system_file=None,
    temperature=0.7,
):
    """Send one prompt to the configured Gemini model and return its text."""
    api_key = get_api_key()
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is missing from the process environment, private "
            "secrets file, or legacy project .env."
        )

    instructions = _resolve_instructions(system_instruction, system_file)

    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }
    payload = {
        "systemInstruction": {"parts": [{"text": instructions}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        },
    }

    for attempt in range(MAX_RETRIES):
        try:
            response = requests.post(
                GEMINI_URL,
                headers=headers,
                json=payload,
                timeout=REQUEST_TIMEOUT,
            )

            if response.status_code in RETRYABLE_STATUSES:
                if attempt < MAX_RETRIES - 1:
                    wait = 3 * (attempt + 1)
                    print(
                        f"Gemini temporarily unavailable. "
                        f"Retrying in {wait} seconds...",
                        flush=True,
                    )
                    time.sleep(wait)
                    continue

            if not response.ok:
                raise RuntimeError(
                    f"Gemini API HTTP {response.status_code}: "
                    f"{response.text[:1000]}"
                )

            data = response.json()
            candidates = data.get("candidates", [])
            if not candidates:
                feedback = data.get("promptFeedback", {})
                raise RuntimeError(
                    "Gemini returned no response candidate. "
                    f"Feedback: {feedback}"
                )

            parts = candidates[0].get("content", {}).get("parts", [])
            answer = "\n".join(
                part.get("text", "") for part in parts if part.get("text")
            ).strip()
            if not answer:
                raise RuntimeError("Gemini returned an empty text response.")

            return answer

        except requests.RequestException as error:
            if attempt < MAX_RETRIES - 1:
                wait = 3 * (attempt + 1)
                print(f"Network error. Retrying in {wait} seconds...")
                time.sleep(wait)
                continue
            raise RuntimeError(
                f"Gemini network request failed: {error}"
            ) from error

    raise RuntimeError("Gemini request failed after all retries.")


def ask_gemini_with_payload(payload, api_key=None):
    """Send a fully built ``generateContent`` payload and return text.

    Shared by ``ask_gemini`` and the multimodal vision path. The payload is
    returned as-is (never mutated by logging); caller is responsible for
    payload shape (systemInstruction/contents/generationConfig).
    """
    api_key = api_key or get_api_key()
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is missing from the process environment, private "
            "secrets file, or legacy project .env."
        )
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }
    for attempt in range(MAX_RETRIES):
        try:
            response = requests.post(
                GEMINI_URL,
                headers=headers,
                json=payload,
                timeout=REQUEST_TIMEOUT,
            )
            if response.status_code in RETRYABLE_STATUSES:
                if attempt < MAX_RETRIES - 1:
                    wait = 3 * (attempt + 1)
                    time.sleep(wait)
                    continue
            if not response.ok:
                raise RuntimeError(
                    f"Gemini API HTTP {response.status_code}: "
                    f"{response.text[:1000]}"
                )
            data = response.json()
            candidates = data.get("candidates", [])
            if not candidates:
                feedback = data.get("promptFeedback", {})
                raise RuntimeError(
                    "Gemini returned no response candidate. "
                    f"Feedback: {feedback}"
                )
            parts = candidates[0].get("content", {}).get("parts", [])
            answer = "\n".join(
                part.get("text", "") for part in parts if part.get("text")
            ).strip()
            if not answer:
                raise RuntimeError("Gemini returned an empty text response.")
            return answer
        except requests.RequestException as error:
            if attempt < MAX_RETRIES - 1:
                time.sleep(3 * (attempt + 1))
                continue
            raise RuntimeError(
                f"Gemini network request failed: {error}"
            ) from error
    raise RuntimeError("Gemini request failed after all retries.")
