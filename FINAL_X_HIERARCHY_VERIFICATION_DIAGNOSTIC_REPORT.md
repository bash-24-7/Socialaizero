# SocialAI Zero — X Hierarchy Verification Diagnostic Report

**Date:** 2026-11-25
**Classification:** `ROOT_CAUSE_PARTIALLY_IDENTIFIED`

## 1. Initial repository state

- Branch `main`, baseline `1ff3ae3`; working tree preserved; no changes made.

## 2. Previous live-run findings

- Live collection run: 6 screens, 3 posts detected, 0 candidates, 5 `SEARCH_NAVIGATION_FAILED: unverified screen` errors.

## 3. Exact production execution path

- `x_collection.run_collection_session()` → `open_x_search` → `select_latest_tab` → per-screen `_verified_search_screen` + `_latest_selected` → extract → scroll → recheck.

## 4. Exact source of "SEARCH_NAVIGATION_FAILED"

- Emitted at `x_collection.py` when `_verified_search_screen(hierarchy, screen_query)` is False or `_latest_selected(hierarchy)` is False.
- `_verified_search_screen` requires `ac._search_results_present` (Top+Latest tabs) AND `ac.search_query_visible` (exact query node above toolbar).
- `_latest_selected` requires a tab named `latest` with `selected=True`.

## 5. Screen-by-screen failure table (diagnostic run)

| Screen | FG | Search results present | Query visible | Latest selected | Verified |
|--------|----|------------------------|---------------|-----------------|----------|
| 1 | com.twitter.android | true | true | true | true |
| 2 | com.twitter.android | true | false | false | false |
| 3 | com.twitter.android | true | false | false | false |
| 4 | com.twitter.android | true | false | false | false |

## 6. Evidence distinguishing acquisition vs query/Latest failures

- Hierarchy acquisition succeeded on all 4 screens (non-empty, ~44-52k chars).
- `_search_results_present` true on all (tab row present).
- `search_query_visible` false on screens 2-4: exact query node above toolbar absent.
- `_latest_selected` false on screens 2-4: tab selection state not exposed as selected.
- Therefore failures are search-chrome verification failures, not hierarchy acquisition failures.

## 7. Foreground, query, and Latest verification results

- Foreground remained `com.twitter.android` on all screens.
- Query `Jensen Huang NVIDIA` visible only on screen 1.
- Latest selected only on screen 1.

## 8. Retry/recovery behavior

- Production code retries scroll recovery and rechecks once; if still unverified, marks screen unverified and continues.
- Diagnostic run used 1.5s recheck; no change.

## 9. Diagnostic persistence capabilities

- `_archive_hierarchy` and `archive_screenshot` persist only verified/non-repeated screens; failed screens are skipped (`continue` before archiving).
- `save=False` additionally skips final candidate persistence but does not affect per-screen archiving of successful screens.
- Dedicated `/usr/tmp/opencode/diag` used for this run; unique filenames; no overwrites.

## 10. Real-device test details and evidence paths

- Device: Redmi Note 9S, Android 13, X 12.45.1.
- Evidence: `/data/data/com.termux/files/usr/tmp/opencode/diag/diag_screen*.xml/png`, `records.json`.
- No production source modified.

## 11. Whether any unverified screen was accidentally treated as inspected

- No. Code fails closed (`continue` before extraction) on unverified screens.

## 12. Whether detected posts remained preserved

- Yes. Posts on screen 1 preserved; unverified screens contributed no posts.

## 13. Exact likely root cause(s)

- After scrolling, the accessibility tree no longer exposes the search query text node or the selected Latest tab state, likely due to a transient UI state where the toolbar/tab row is present but unselected/not updated.
- Confidence: medium-high (consistent across 3 scrolled screens; hierarchy acquisition itself succeeded).

## 14. Minimal proposed correction(s) (not implemented)

- After scroll, wait briefly for search chrome to reappear and reverify query + Latest with bounded retries before declaring failure.
- If still unverified, fail closed (current behavior).
- Do not weaken verification.

## 15. ECC skills and actual specialist reviews used

- ECC 2.2.3; skills listed above. No code modifications; reviewers assess evidence only.

## 16. Tests or read-only checks performed

- Static trace of error string and verification functions.
- Controlled 4-screen diagnostic run with evidence preserved.

## 17. Confirmation of no code/configuration changes and no downstream operations

- Confirmed. No source, tests, config, candidates, Gemini, images, drafts, publishing, or scheduler touched.

## 18. Remaining uncertainties

- Whether a longer wait or different scroll timing would restore search chrome.
- Whether X renders tab selection state inconsistently in accessibility.

## 19. One recommended next milestone

Implement and test a bounded post-scroll search-chrome recheck (wait + retry) under TDD, preserving fail-closed behavior.
