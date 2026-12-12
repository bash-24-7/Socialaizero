"""Credential-free Kimi HTTP transport. Callers inject configuration and secrets."""
from __future__ import annotations

import json
import logging
import random
import time
import uuid

import requests

LOGGER = logging.getLogger("socialai.kimi")
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


class KimiError(RuntimeError):
    def __init__(self, code, message, *, retryable=False, status=None):
        self.code, self.retryable, self.status = code, retryable, status
        super().__init__(message)


def classify_status(status):
    if status in (401, 403):
        return "KIMI_AUTHENTICATION_FAILED", False
    if status == 429:
        return "KIMI_RATE_LIMITED", True
    if status in RETRYABLE_STATUSES:
        return "KIMI_PROVIDER_UNAVAILABLE", True
    if status == 400:
        return "KIMI_REQUEST_INVALID", False
    if status == 404:
        return "KIMI_MODEL_OR_ENDPOINT_NOT_FOUND", False
    if status == 422:
        return "KIMI_UPSTREAM_ERROR_422", False
    return "KIMI_HTTP_ERROR", False


def _delay(attempt, headers, random_fn, status=None):
    value = (headers or {}).get("Retry-After")
    retry_after = int(value) if value and str(value).isdigit() else 0
    if status == 503:
        # Provider overload queue (e.g. NVIDIA router max_wait_ms):
        # hold a full 10s before retrying the SAME request in place,
        # instead of restarting work or hammering with 1-4s backoff.
        return min(30.0, max(10.0, float(retry_after)))
    if retry_after:
        return min(30, retry_after)
    return min(30.0, 1.5 * (2 ** attempt)) * (0.5 + float(random_fn()))


def _upstream_detail(response):
    """Short sanitized upstream error detail for 422 surfacing."""
    try:
        data = response.json()
    except Exception:
        data = None
    detail = ""
    if isinstance(data, dict):
        for key in ("message", "detail", "title"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                detail = value.strip()
                break
        if not detail and isinstance(data.get("error"), dict):
            value = data["error"].get("message")
            if isinstance(value, str) and value.strip():
                detail = value.strip()
    if not detail:
        try:
            detail = " ".join(str(getattr(response, "text", "") or "").split())
        except Exception:
            detail = ""
    return detail[:300]


def request_kimi(
    prompt, instructions, *, model, base_url, api_key, max_tokens=2400,
    temperature=0.4, json_mode=False, timeout=90, attempts=3, sleep_fn=None,
    random_fn=None, session=None, usage_logger=None,
):
    # NVIDIA NIM Kimi K3.1 Pro rejects non-1.0 temperatures with
    # HTTP 503 (verified live: 0.4 -> 503, 1.0 -> 200 for
    # moonshotai/kimi-k3.1-pro; sampling is fixed at temperature 1.0).
    # Moonshot-direct calls keep caller temperature unchanged.
    if "kimi-k3.1" in (model or "").lower() and "integrate.api.nvidia.com" in (base_url or ""):
        temperature = 1.0
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": instructions},
            {"role": "user", "content": prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    sleep, random_value = sleep_fn or time.sleep, random_fn or random.random
    client = session or requests
    request_id = uuid.uuid4().hex
    log = usage_logger or (lambda event: LOGGER.info(json.dumps(event, sort_keys=True)))
    started = time.monotonic()
    for attempt in range(attempts):
        try:
            response = client.post(
                base_url + "/chat/completions", headers=headers, json=payload,
                timeout=timeout,
            )
            status = response.status_code
            if status in RETRYABLE_STATUSES and attempt < attempts - 1:
                sleep(_delay(attempt, response.headers, random_value, status=status))
                continue
            if not response.ok:
                code, retryable = classify_status(status)
                message = f"Kimi API returned HTTP {status}"
                if status == 422:
                    detail = _upstream_detail(response)
                    if detail:
                        message = f"Kimi API HTTP 422 upstream error: {detail}"
                raise KimiError(code, message, retryable=retryable, status=status)
            data = response.json()
            choices = data.get("choices") if isinstance(data, dict) else None
            if not isinstance(choices, list) or not choices:
                raise KimiError("KIMI_INVALID_RESPONSE", "Kimi returned no choices.")
            content = choices[0].get("message", {}).get("content")
            if not isinstance(content, str) or not content.strip():
                raise KimiError("KIMI_EMPTY_RESPONSE", "Kimi returned empty content.")
            usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            usage = {key: value for key, value in usage.items() if key in {
                "prompt_tokens", "completion_tokens", "total_tokens",
            }}
            provider_request_id = response.headers.get("x-request-id")
            log({
                "request_id": request_id,
                "provider_request_id": provider_request_id if isinstance(provider_request_id, str) else None,
                "model": model, "attempts": attempt + 1,
                "latency_ms": round((time.monotonic() - started) * 1000), "usage": usage,
            })
            return {"content": content.strip(), "model": model, "usage": usage,
                    "request_id": request_id, "attempts": attempt + 1}
        except requests.Timeout as error:
            if attempt >= attempts - 1:
                raise KimiError("KIMI_TIMEOUT", "Kimi network request failed: Timeout", retryable=True) from error
            sleep(_delay(attempt, {}, random_value))
        except requests.RequestException as error:
            if attempt >= attempts - 1:
                raise KimiError("KIMI_NETWORK_ERROR", f"Kimi network request failed: {type(error).__name__}", retryable=True) from error
            sleep(_delay(attempt, {}, random_value))
        except ValueError as error:
            raise KimiError("KIMI_INVALID_JSON", "Kimi returned invalid response JSON.") from error
    raise KimiError("KIMI_RETRY_EXHAUSTED", "Kimi request failed after all retries.", retryable=True)


def validate_connection(*, model, base_url, api_key, timeout=90, session=None):
    """Check credentials and model availability without generating content."""
    client = session or requests
    response = client.get(
        base_url + "/models", headers={"Authorization": f"Bearer {api_key}"},
        timeout=timeout,
    )
    if not response.ok:
        code, retryable = classify_status(response.status_code)
        raise KimiError(code, f"Kimi model validation returned HTTP {response.status_code}", retryable=retryable, status=response.status_code)
    data = response.json()
    models = {item.get("id") for item in data.get("data", []) if isinstance(item, dict)}
    if model not in models:
        raise KimiError("KIMI_MODEL_UNAVAILABLE", "Configured Kimi model is not available.", status=404)
    return {"ok": True, "model": model}
