"""Reusable, fail-closed Kimi configuration and structured response API."""
from __future__ import annotations

import json
import os
from pathlib import Path

import requests  # Kept as a compatibility patch point for existing offline tests.

from video.kimi_transport import KimiError, request_kimi, validate_connection as _validate_connection
import secrets_loader

DEFAULT_BASE_URL = "https://api.moonshot.ai/v1"
DEFAULT_MODEL = "kimi-k3.1-pro"
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}
MAX_RETRIES = 3


def _bounded_int(env, name, default, minimum, maximum):
    try:
        return max(minimum, min(maximum, int(env.get(name, default))))
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be an integer") from error


def _base_url(env):
    value = env.get("KIMI_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    if not value.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        raise ValueError("KIMI_BASE_URL must use HTTPS or localhost.")
    return value


def get_kimi_api_key(environ=None):
    env = os.environ if environ is None else environ
    base_url = env.get("KIMI_BASE_URL", DEFAULT_BASE_URL)
    names = ["KIMI_API_KEY", "MOONSHOT_API_KEY"]
    if any(host in base_url for host in ("integrate.api.nvidia.com", "localhost", "127.0.0.1")):
        names.append("NVIDIA_API_KEY")
    for name in names:
        value = env.get(name)
        if not value:
            try:
                value = secrets_loader.get_secret(name)
            except secrets_loader.SecretConfigurationError:
                value = None
        if value:
            return value
    raise KimiError(
        "KIMI_CREDENTIALS_MISSING",
        "Kimi credentials are missing: set KIMI_API_KEY or MOONSHOT_API_KEY "
        "in the process environment or private secrets file.",
    )


def _instructions(system_instruction, system_file):
    if system_instruction is not None:
        text = str(system_instruction).strip()
    elif system_file:
        text = Path(system_file).read_text(encoding="utf-8").strip()
    else:
        raise ValueError("Kimi generation requires explicit production instructions.")
    if not text:
        raise ValueError("Kimi production instructions must not be empty.")
    return text


def ask_kimi_detailed(prompt, *, system_instruction=None, system_file=None, environ=None, **kwargs):
    env = os.environ if environ is None else environ
    return request_kimi(
        prompt, _instructions(system_instruction, system_file),
        model=env.get("KIMI_MODEL", DEFAULT_MODEL), base_url=_base_url(env),
        api_key=get_kimi_api_key(env),
        timeout=_bounded_int(env, "KIMI_TIMEOUT_SECONDS", 90, 1, 600),
        # Cap raised 5 -> 12: provider-overload 503s hold 10s per retry
        # in transport, so only a dozen in-place retries ride out a
        # queue-limit window instead of failing the stage outright.
        attempts=_bounded_int(env, "KIMI_MAX_RETRIES", MAX_RETRIES, 1, 12), **kwargs,
    )


def ask_kimi(prompt, **kwargs):
    """Compatibility API used by the existing phone-side staged adapter."""
    return ask_kimi_detailed(prompt, **kwargs)["content"]


def ask_kimi_json(prompt, *, validator=None, **kwargs):
    result = ask_kimi_detailed(prompt, json_mode=True, **kwargs)
    try:
        value = json.loads(result["content"])
    except json.JSONDecodeError as error:
        raise KimiError("KIMI_CONTENT_JSON_INVALID", "Kimi content was not strict JSON.") from error
    if not isinstance(value, dict):
        raise KimiError("KIMI_CONTENT_SCHEMA_INVALID", "Kimi JSON must be an object.")
    if validator is not None:
        validator(value)
    result["json"] = value
    return result


def validate_connection(*, environ=None, session=None):
    env = os.environ if environ is None else environ
    return _validate_connection(
        model=env.get("KIMI_MODEL", DEFAULT_MODEL), base_url=_base_url(env),
        api_key=get_kimi_api_key(env),
        timeout=_bounded_int(env, "KIMI_TIMEOUT_SECONDS", 90, 1, 600), session=session,
    )
