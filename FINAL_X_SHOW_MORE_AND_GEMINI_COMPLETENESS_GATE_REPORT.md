# SocialAI Zero — X Show More Expansion + Gemini Completeness Gate Repair Report

**Date:** 2026-11-25
**Classification:** `LIVE_MULTIMODAL_PARTIALLY_VERIFIED`

## 1. Repository state

- Branch: `main`
- Initial HEAD: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (`git diff --check` OK, additive only).

## 2. Root cause (evidence-led)

Live run `FINAL_ONE_LIVE_GEMINI_MULTIMODAL_VERIFICATION_REPORT.md`: post "JW 🇬🇧 @FinanceTiger", `completeness=TRUNCATED`, `show_more={text:"Show more", source:"hierarchy-inline", tap_available:False}` passed the pre-request gates and reached Gemini.

- `post_detector.extract_posts_from_hierarchy` (post_detector.py:992-1010): when a post's text ends with exact "Show more" but there is no separate XML node (X renders the control inside the text node), it strips the trailing text and sets `show_more` with `tap_available: False`. Sets `completeness = "TRUNCATED"` (line ~1013).
- `post_detector.capture_is_verified` (post_detector.py:1048): does NOT check `completeness` — TRUNCATED records pass.
- `ai/content_generator.validate_capture_for_gemini` (ai/content_generator.py:293): does NOT check `completeness` — TRUNCATED posts pass the Gemini handoff.

## 3. Phase 2 — Expansion repair

- `android_control.expand_x_post_control` (rewritten earlier): XML-only — fresh hierarchy, `find_nodes(text="Show more", exact_text=True)`, `find_clickable`, exactly-one match required, `is_within_display` + non-zero bounds validation (new), tap once via `tap_at_coordinates`, post-tap fresh hierarchy, fails closed if "Show more" still present (`RuntimeError: Show more still present after tap; expansion failed.`). "View more" never matched (no tap).

## 4. Phase 3 — Final boundary repair

- `post_detector.capture_is_verified`: rejects records with `completeness` not `COMPLETE` (covers TRUNCATED/INCOMPLETE/NEEDS_REVIEW/None) and rejects unresolved `show_more.tap_available is False`.
- `ai/content_generator.validate_capture_for_gemini`: rejects when `completeness` in post != "COMPLETE" and when unresolved Show more exists (blocks before any Gemini call).

## 5. Phase 4 — TDD RED → GREEN (new file: `tests/test_x_show_more_and_completeness_gate.py`)

RED (before repair): 12 failures + 1 error; implementation gaps: no expansion bounds validation in `expand_x_post_control`, no completeness gates in `capture_is_verified`/`validate_capture_for_gemini`.

GREEN after repair:
- `tests/test_x_show_more_and_completeness_gate.py` — 17 OK (expansion tap, still-present reject, out-of-display reject, View more ignored, capture_is_verified + validate_capture_for_gemini block TRUNCATED/INCOMPLETE/NEEDS_REVIEW/None, complete posts still pass).

## 6. Regression

- `tests.test_gemini_capture_handoff`, `test_capture_provenance`, `test_full_post_capture`, `test_long_post_capture`, `test_x_collection_session`, `test_x_post_extraction` — 152 tests OK.
- Legacy updates: `tests/test_meta_business_suite_publisher.py` (line ~366), `tests/test_publishing_capture_gates.py` (line ~192) — updated to accept the new fail-closed error code (`CANDIDATE_CAPTURE_INCOMPLETE`) while still asserting the block.
- Full discover: **1049 tests OK** (baseline was 1032; +17 new).
- `python -m compileall` exit 0; `git diff --check` exit 0.

## 7. Device verification (read-only, via `$HOME/bin/rish -c`)

- Redmi Note 9S via rish; foreground guard working (X not foreground → safety refusal).
- Live read-only hierarchy: 9369 chars, 28 nodes, 0 "show more" nodes on current screen.

## 8. Confirmations (Strict boundaries)

- Zero Gemini API requests issued this milestone (repair milestone; live Gemini re-run is out of scope — was done in the prior authorized milestone).
- No image generation/Cloudflare, no candidates/drafts/publishing/scheduler changes, no git reset/clean/stash/stage/commit/push.
- No OCR in X extraction (verified by grep).
- Remaining limitations: live re-run of expansion on device not performed this milestone (read-only hierarchy check done); X may still show hierarchy-inline controls, which now correctly block to Gemini.

## 9. Next milestone

Live expansion verification: on the device with a TRUNCATED-but-expandable post (exact separate "Show more" node), run `android_control.expand_x_post_control` via `$HOME/bin/rish -c` and confirm fresh-hierarchy expansion, then re-extract to COMPLETE.
