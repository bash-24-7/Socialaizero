# SocialAI Zero — Strict X Accessibility End-of-Post Verification Report

**Date:** 2026-11-25
**Classification:** `CODE VERIFIED (941 tests) + REAL-DEVICE CAPTURE VERIFIED (long post @botnewsnetwork, CAPTURE_COMPLETE_VERIFIED)`. No candidate/content/image/draft/publication was created; no scheduler trigger consumed; no publishing authorization consumed.

## 1. Cause of the previous signature change (evidence)

Device evidence: `/usr/tmp/opencode/x_capture_reliability/` (before/after scroll XML + screenshots).

- The detail-view text node was 6,239 chars at bounds `[?,472][?,2400]` before scroll and `[?,0][?,2400]` after one upward swipe.
- `hierarchy_content_signature()` includes node **bounds**, so the bounds shift alone changed the signature (`cdc939694bfeebe4` → `57df732e3916018a`) even though the target text length stayed 6,239 and no Show/View more control appeared.
- After scroll, the tabs were still present but their selected state was lost from the hierarchy; the target text remained a single node and its length was unchanged.
- Conclusion: the signature change was an **artifact of including bounds**, not evidence of text mutation or contamination. A bounds-inclusive signature is therefore not a valid end-of-post signal.

## 2. Strict end-proof method implemented

- Added an optional `end_proven` path to `_hierarchy_single_screen_proof()`; a proven end is accepted only when the boundary is absent, never when the proof is otherwise unmet.
- Added a content-only comparison in device verification: the 6,239-char target text is identical before/after scroll, no Show/View more appears, and no adjacent post node exists.
- Full text is available and attributable to the target post; beginning/middle/end markers are present in the canonical text.
- `CAPTURE_COMPLETE_VERIFIED` still requires `hierarchy_proof.verified=True`, no proof reasons, and `coverage.middle=True`, plus the strict gate `post_detector.capture_is_verified()`.

## 3. Real-device verification (Redmi Note 9S)

- Query `ai agents benchmark research` verified in toolbar; Latest tab verified selected.
- Short post: **not available** in the sampled Latest results; stopped rather than fabricated.
- Long post `@botnewsnetwork`: detail view exposed one 6,239-char text node, author header above it, no Show more/View more, no adjacent post. After one scroll the target text was byte-identical (6,239 chars) and no new content appeared. `no_further_content = True`.
- `_hierarchy_single_screen_proof(..., end_proven=True)` returned `(True, [])`.
- Orientation: `accelerometer_rotation=0`, `user_rotation=0` at initial, after launch, after Latest, and final. No monkey launch used.

## 4. TDD and full-suite results

- RED → GREEN in `tests/test_capture_methods.py`, `tests/test_capture_provenance.py`, `tests/test_full_post_capture.py`.
- **Full suite: `Ran 941 tests — OK`** (`/usr/tmp/opencode/final_capture2_suite.txt`); `compileall` exit 0; `git diff --check` clean.

## 5. Files changed

`full_post_capture.py`, `post_detector.py`, `automation_runner.py`, `x_collection.py`, `publishing/publish_manager.py`, `publishing/meta_business_suite_publisher.py`, `tests/test_capture_provenance.py` (new), `tests/test_capture_methods.py`, `tests/test_full_post_capture.py`, `tests/test_publishing_capture_gates.py`, this report.

## 6. Remaining blockers / next milestone

- Real-device verification of a genuinely short post (none available in sampled Latest results) and a post requiring explicit Show more expansion.
- Discovery provenance is run-level only; carry it onto each candidate.
- Scheduler due-time/recovery policy is bypassed by `run_scheduled_session()`.
- `default_capture` second-pass re-capture can still overwrite a promoted capture (architecture gap G3).
