# SocialAI Zero — X Post Capture Reliability Report

**Date:** 2026-11-25
**Classification:** `CODE VERIFIED (940 tests) — REAL-DEVICE CAPTURE NOT VERIFIED (fail-closed NEEDS_REVIEW)`. No post was promoted, no candidate/content/image was created.

## 1. What was implemented (code verified)

- `CAPTURE_COMPLETE_VERIFIED` is method-independent: `_hierarchy_single_screen_proof()` requires target author above the text node, known beginning/middle/end, no `Show more`/`View more`, node inside one viewport, and either a verified next-post boundary **or** an independently proven end (`end_proven`).
- `_canonical_from_hierarchy()` now accepts an equal-length complete node (required for X detail view, where the full post is already exposed and no longer than the search-list extraction).
- Failure paths no longer drop evidence: `promote_capture_completeness()` attaches `capture_status`, `stitch_status`, `capture_evidence`, `capture_reason`, `capture_review_reasons` even when promotion is refused.
- Failed expansion restores the collapsed original screen (previous code could crash with an empty sequence).
- `_coverage()` has empty-sequence guards; `review_reasons` is emitted in the capture result.
- A shared fail-closed gate, `post_detector.capture_is_verified()`, is used by the runner and both publishers. It accepts legacy `CAPTURE_COMPLETE_*` records and the new verified status, but rejects `NEEDS_REVIEW` evidence and unverified hierarchy proofs.
- Verified search/Latest provenance is stamped **before** `complete_fn()` and carried into capture evidence via `_capture_provenance()`; capture errors are structured and surfaced in the collection report.
- `View more` is never an expansion control; only exact `Show more` is handled (existing rule unchanged).

## 2. TDD / verification

- RED → GREEN in `tests/test_capture_provenance.py` (new), `tests/test_capture_methods.py`, `tests/test_full_post_capture.py`, `tests/test_publishing_capture_gates.py`.
- Specialist reviews actually used: `code-reviewer`, `architect`, `silent-failure-hunter` (ECC `python-testing`, `verification-loop`, `e2e-testing` skills read first). Findings fixed: empty provenance in live flow, dropped failure evidence, expansion crash, `end_proven` proof gap, publishing gate rejection of the new status, `NEEDS_REVIEW` fail-open in automation gate.
- **Full suite: `Ran 940 tests — OK`** (`/usr/tmp/opencode/capture_final_suite.txt`); `compileall` exit 0; `git diff --check` clean.

## 3. Real-device verification (Redmi Note 9S, Android 13, rish/Shizuku)

Script: `/usr/tmp/opencode/x_capture_reliability_check.py`; evidence: `/usr/tmp/opencode/x_capture_reliability/`.

Run sequence (honest, no fabricated results):
1. First run: `open_x_search()` correctly returned `SEARCH_NAVIGATION_FAILED` — search screen present but submitted query not displayed. No posts collected.
2. Second run: search/Latest verified; tapped wrong post (author mismatch) — detected, no capture claimed.
3. Third/fourth runs: query `ai agents benchmark research` visible in toolbar, Latest verified (`verified: True`), author identity verified for `@botnewsnetwork`, category `long` post.

Observed for the long post detail view:
- One hierarchy text node of **6,239 characters** at bounds `[?,472][?,2400]`; author node `@botnewsnetwork` at `418–467` (above the text); exact query node at `158–207`; tab row `top/latest/people/media/lists`.
- No `Show more` and no `View more` node in the detail view (X auto-expanded the post).
- Canonical full text length 6,239 — matches the search-list extraction beginning and length.
- One bounded scroll did **not** yield a stable unchanged content signature, so end-of-post could not be proven. Per the strict gate the device result is `NEEDS_REVIEW`; no promotion, no candidate.

Method results:
| Method | Device result |
|---|---|
| Detail view + exact Show more | Detail view works and auto-expands; no `Show more` node remained. Identity/text proven. |
| One-screen expanded screenshot | Not usable: the text node reaches the viewport bottom (clipped); visual beginning/end not both provable. |
| Accessibility hierarchy text | **Best available**: full 6,239-char text, author above it, query and Latest chrome present. Fails only the end-proof requirement. |
| Android scrolling screenshot | Not supported/observed for this X view in prior device investigation (viewport-only 1080×2400 output). |
| Sequential screenshots with continuity | Not established: scroll changed the content signature, so no independently verified continuity/end. |

Short post: none available in the verified Latest results examined (`selected.short = None`); that test was stopped rather than fabricated.

Orientation readings remained `accelerometer_rotation=0`, `user_rotation=0` at initial, after launch, after Latest, and final — no monkey launch used.

## 4. Root causes of remaining capture failures

1. X detail view renders the complete post as one hierarchy node but clips its bounds to the viewport; there is no next-post boundary in the detail hierarchy.
2. The single bounded scroll changed the content signature, so `no_further_content` could not be proven; without that or a boundary, the strict gate refuses to claim completeness.
3. No suitable short post existed in the sampled Latest results, so short-post capture remains untested on device.

## 5. Exact files changed

`full_post_capture.py`, `post_detector.py`, `automation_runner.py`, `x_collection.py`, `publishing/publish_manager.py`, `publishing/meta_business_suite_publisher.py`, `tests/test_capture_provenance.py` (new), `tests/test_capture_methods.py`, `tests/test_full_post_capture.py`, `tests/test_publishing_capture_gates.py`, this report.

No Cloudflare configuration, publishing authorization, scheduler trigger, candidate, draft, or production image was touched.

## 6. Remaining blockers / next milestone

- **Blocker:** end-of-post proof on X detail view. Next: add a hierarchy-anchored end proof that does not rely on a stable scroll signature — e.g. verify the complete canonical node is the only post node, its text equals the search-list canonical text, and no more-control exists, combined with a verified Latest/search screen; keep `NEEDS_REVIEW` otherwise.
- Then repeat device testing with a genuinely short post and a post that still requires expansion/scrolling.
