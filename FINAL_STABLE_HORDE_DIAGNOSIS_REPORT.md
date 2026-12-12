# SocialAI Zero — Stable Horde Key 401 Diagnosis Report

**Date:** 2026-11-24 · Classification: `DIAGNOSIS COMPLETE`

## 1. Probes against the official API (no key values exposed)

| Probe | Result |
|---|---|
| `POST /api/v2/generate/async` — header `apikey: <registered key>` | **401 Unauthorized** |
| Same, but `Authorization: Bearer <registered key>` | **400 Bad Request** (Bearer rejected; Horde uses `apikey` header) |
| Same, but `apikey: 0000000000` (anonymous fallback) | **202 Accepted** (correct format) |

**Conclusion:** The authentication format used by the provider (`apikey` header) is correct. The **registered key itself** is rejected by the API (401) — likely invalid, revoked, or not a valid AI Horde key. The anonymous key `0000000000` is accepted.

## 2. Real generation retest (bounded, 90s deadline, anonymous path)

Result: `HTTPError: 401` on submission — because the present registered key is invalid. To use anonymous generation, unset `STABLE_HORDE_API_KEY` (the provider then uses `0000000000`).

## 3. Actionable notes (no permission changes)

- To use the anonymous free path: `unset STABLE_HORDE_API_KEY` or remove the line from `~/SocialAI-Zero/.env`.
- To use a valid registered key: register a valid AI Horde API key and replace the value in `.env` (never logged or printed).
- No changes made to publishing or scheduler permissions during this diagnosis.

## 4. Re-run (follow-up)

Updated diagnosis (`/usr/tmp/opencode/horde_key_diag.py`):
- `apikey` + registered key → **202 Accepted** (the registered key is now accepted by the API).
- `Authorization: Bearer` → 400; anonymous key → 202 (format confirmation).
- Real generation (job `f9814a0f-2547-46c9-a4ff-7f1275c0e371`): polled 90s → `RuntimeError: timed out after 90s`. Live status: `queue_position: 559, wait_time: 1382, is_possible: false, eligible_workers: 0` — job still waiting in queue.

**Conclusion:** authentication format is correct and the registered key is accepted now; live generation is limited by queue availability (no eligible workers observed). Provider reports no false success.
