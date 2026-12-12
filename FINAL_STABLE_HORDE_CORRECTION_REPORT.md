# SocialAI Zero — Stable Horde Correction Report (corrected to AI Horde v2)

**Date:** 2026-11-24
**Final classification:** `CODE COMPLETE — LIVE API EVIDENCE INCOMPLETE (anonymous submission proven; registered key detected but rejected with 401)`

## 1. Corrections applied

- **Env var:** provider now reads `STABLE_HORDE_API_KEY` (env or `~/SocialAI-Zero/.env`); fallback `"0000000000"` only when absent. (`image/image_generator.py:_horde_key`)
- **Endpoints:** use the official API base `https://stablehorde.net/api` with spec paths `/v2/generate/async`, `/v2/generate/check/{id}`, `/v2/generate/status/{id}`. (`HORDE_API_BASE`, `HORDE_BASE_URL`)
- **Client-Agent:** added header identifying SocialAI Zero.
- **Verification of the key:** new `horde_api_key_status()` — reports `registered_key_present: true/false` without displaying any value.
- **Tests:** `tests/test_stable_horde_provider.py`, `tests/test_stable_horde_key_env.py` — RED/GREEN with mocked endpoints (submission, 429/500 retry, invalid image, missing id).

## 2. Live-API evidence

- **Anonymous submission (real API):** `POST https://stablehorde.net/api/v2/generate/async` (key `0000000000`) → `{"id": "76fff5e5-...", "kudos": 8.0}` — submission works, returns job id.
- **Registered key:** `horde_api_key_status()` → `{"registered_key_present": true, "fallback_in_use": false}`. Live POST with the registered key → **HTTP 401 Unauthorized** (key rejected by API). Value not displayed per security rules.
- **Real provider test (`/usr/tmp/opencode/horde_real_api_test.json`):** job `6414e2df-62a9-473c-98ec-d0c8b32867f9` submitted; status endpoint reachable (`{"waiting":1, "done":false, "wait_time":974, "queue_position":446, "is_possible":false, "eligible_workers":0}`); generation did not complete within the 150s bounded deadline → reported as timeout, **no false success**.

## 3. HTTP error handling in the provider

`generate_image_horde` raises on: missing id, 404/429/500, faulted jobs, timeouts, invalid image bytes (`ValueError` from `_detect_image_magic`). 429/502/503/504 during polling are retried within the bounded poll deadline.

## 4. Files changed (corrections)

- `image/image_generator.py` — Stable Horde integration, `STABLE_HORDE_API_KEY`, Client-Agent, status helper.
- `tests/test_stable_horde_provider.py`, `tests/test_stable_horde_key_env.py` (new).
- Docs: `SOCIALAI_ZERO_OPERATIONS_GUIDE.md` (provider note).

## 5. Remaining limitations (honest)

1. Anonymous submissions queue; the real run observed `is_possible=false`, `eligible_workers=0` — generation cannot be shown to complete right now; the provider correctly reports timeout rather than success.
2. The registered key in `.env` was detected but rejected (401) — users should register a valid key or use the anonymous path (add to `.env` when available).
