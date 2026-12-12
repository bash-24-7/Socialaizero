# SocialAI Zero — X Post-Scroll Hierarchy Reverification Report

**Date:** 2026-11-25  
**Classification:** `LIVE_DEVICE_PARTIALLY_VERIFIED`

## 1. Initial repository state

- Branch: `main`
- HEAD: `1ff3ae3`
- Working tree: heavily modified/untracked before this milestone; all pre-existing work preserved. No reset/clean/stash/stage/commit/push/delete/overwrite performed.
- This milestone's code changes (uncommitted, preserved): `x_collection.py`, `android_control.py`, `tests/test_x_post_scroll_reverification.py` (new).
- Pre-existing unrelated modified/untracked files remain untouched.

## 2. Diagnostic evidence and confirmed root cause

Source: `FINAL_X_HIERARCHY_VERIFICATION_DIAGNOSTIC_REPORT.md` and `/data/data/com.termux/files/usr/tmp/opencode/diag/`.

- Device: Redmi Note 9S, Android 13; X `12.45.1-prod.01`; package `com.twitter.android`.
- 4-screen diagnostic (`Jensen Huang NVIDIA`): hierarchy acquisition succeeded on all screens; foreground remained X; Top+Latest tab row present on all screens.
- Screen 1: query visible + Latest selected = verified.
- Screens 2-4: query node absent above toolbar (`query_not_visible`), while Latest selection remained exposed as a selected sibling indicator node matching the Latest tab horizontal span. `android_control.find_search_tabs` previously did not recognize this indicator form, causing false `latest_not_selected`/`unverified screen`.

**Confirmed root cause (partially identified, device-evidenced):** after scrolling, X collapses the search query text node from the accessibility tree; Latest selection can be represented as a selected sibling indicator rather than a selected wrapper. The collector correctly failed closed. The missing piece was bounded fresh-snapshot reverification plus correct Latest-indicator parsing, without weakening query/Latest proof.

## 3. Exact files and functions changed

### `android_control.py`
- **`_tab_has_selected_indicator(node)`** (new, ~`1064`): accepts a selected sibling/descendant indicator only when `selected="true"`, horizontal span matches tab within 2px, and bounds lie within the tab's vertical band. Prevents arbitrary selected nodes from proving Latest.
- **`find_search_tabs(xml)`** (~`1098`): when wrapper/parent selection is not positive, consults `_tab_has_selected_indicator`. Selection is still never inferred from position or tab presence alone.

### `x_collection.py`
- **Constants**: `MAX_CHROME_RECHECK_ATTEMPTS` (`X_MAX_CHROME_RECHECK_ATTEMPTS`, default 3), `CHROME_RECHECK_INTERVAL_SECONDS` (`X_CHROME_RECHECK_INTERVAL_SECONDS`, default 1.0), `CHROME_RECHECK_TIMEOUT_SECONDS` (`X_CHROME_RECHECK_TIMEOUT_SECONDS`, default 5.0); `_env_float`.
- **`_chrome_snapshot_state(xml, query)`**: returns `(reason_or_None, results_present, query_visible, latest_selected)`. Requires real tab row, exact query visible above toolbar, and positively selected Latest on the same snapshot.
- **`_hierarchy_package(xml)`**: best-effort package name for diagnostics only.
- **`_reverify_search_screen(...)`**: bounded fresh-snapshot reverification. Attempt 1 uses `initial_hierarchy` (scroll/recovery snapshot); every retry calls `capture_fn()` for a new hierarchy. Never reuses prior screen proof. Requires exact query + positively selected Latest on the same snapshot. Returns `verified`, `hierarchy`, `attempts`, `reason`, `timed_out`, `elapsed_seconds`, `attempt_details`, and booleans. Fail-closed on empty/malformed/capture-failed/unavailable chrome/timeout.
- **`run_collection_session(...)`**: adds report fields `chrome_reverification_attempts/failures/recoveries/events`. Records initial screen as verified initial event. For `screen_index > 0`, runs `_reverify_search_screen` before extraction; on success updates hierarchy/screenshot/signature and records recovery if attempts>1; on failure archives failed hierarchy with unique label, appends precise error (`SEARCH_NAVIGATION_FAILED: post-scroll search chrome not verified...; no posts collected`), sets `query_finished=False`, and `break`s query while preserving prior candidates. Existing pre-extraction `_verified_search_screen`/`_latest_selected` guards remain as defense-in-depth.

### `tests/test_x_post_scroll_reverification.py` (new)
- 27 tests: 4 parser/indicator tests, 12 bounded reverification unit tests, 11 collection integration tests covering RED/GREEN requirements.

## 4. TDD RED evidence

Command:
```bash
python -m unittest tests.test_x_post_scroll_reverification
```
Result before production fix: **Ran 27 tests in 0.036s — FAILED (failures=6, errors=19)**. Failures/errors were `AttributeError: module 'x_collection' has no attribute '_reverify_search_screen'` and missing report fields/behavior, confirming RED against existing implementation.

After GREEN implementation (and one precision fix for timeout reason): **Ran 27 tests in 1.956s — OK**.

## 5. Implementation and bounded retry configuration

- Defaults: 3 attempts, 1.0s interval, 5.0s total timeout (`X_MAX_CHROME_RECHECK_ATTEMPTS`, `X_CHROME_RECHECK_INTERVAL_SECONDS`, `X_CHROME_RECHECK_TIMEOUT_SECONDS`).
- Attempt 1 consumes the scroll/recovery snapshot (`initial_hierarchy`) — no extra capture before first check.
- Retries: capture new hierarchy via injectable `capture_fn`; sleep bounded by remaining timeout/interval; stop immediately on verified same-snapshot proof.
- Timeout is deterministic with injected clock/sleep in tests; production uses `time.monotonic`/`time.sleep`.
- Persistent failure breaks the query, records precise reason, preserves previously collected candidates and audit details.

## 6. Fresh-snapshot guarantees

- `initial_hierarchy` is used only for attempt 1; retries never reuse it.
- Every retry invokes `capture_fn()` (default `ac.capture_ui_hierarchy`) for a new snapshot.
- Prior screen proof is not reused: post-scroll path always runs reverification and updates `hierarchy` only from verified result.
- Stale snapshot test: `test_stale_snapshot_is_not_reused_for_a_retry` passes.
- Integration test: `test_reverification_uses_the_scroll_snapshot_not_the_previous_screen` proves attempt 1 receives the scroll snapshot, not `VALID_XML`.

## 7. Fail-closed behavior

- Missing/empty/malformed hierarchy: fails closed with precise reason (`hierarchy_unavailable` / `search_results_not_present`).
- Capture exception: recorded as `hierarchy_capture_failed`; bounded retries continue/fail closed.
- Query missing but Latest selected: `query_not_visible` — fail closed.
- Latest missing but query visible: `latest_not_selected` — fail closed.
- Different query: `query_not_visible` — fail closed.
- Another tab selected: `latest_not_selected` — fail closed.
- Timeout with evidence: preserves concrete reason + `timed_out=true`.
- No posts extracted from unverified post-scroll screen; query breaks after persistent failure; earlier candidates preserved.
- Existing initial navigation/Latest verification and pre-extraction guards remain unchanged and fail closed.

## 8. Observability and evidence paths

Per reverification event (report `chrome_reverification_events`): screen, screen_index, source (`initial`/`post_scroll`), attempts, reason, verified, timed_out/recovered, elapsed_seconds, search_results_present, query_visible, latest_selected, attempt_details, hierarchy_package, hierarchy_evidence (for failures).

Live evidence (unique paths, no overwrite of prior artifacts):
- Final live run: `/data/data/com.termux/files/usr/tmp/opencode/reverify_final_20261125T095921/`
  - `live_summary.json`
  - `preflight_hierarchy.xml`, `preflight_screen.png`
  - `post_run_hierarchy.xml`, `post_run_screen.png`
  - `hierarchy/20261125T040120534912_AI_Machine_Learning_Jensen_Huang_NVIDIA_screen1.xml`
  - `hierarchy/20261125T040138551010_AI_Machine_Learning_Jensen_Huang_NVIDIA_screen2_chrome_unver.xml`
  - `archive/20261125T040120511732_AI_Machine_Learning_Jensen_Huang_NVIDIA_screen1.png`
  - `screenshots/latest_screen.png` (inside evidence dir only)
  - `run_live_reverification.py`
- Earlier live run (before timeout-reason precision tweak): `/data/data/com.termux/files/usr/tmp/opencode/reverify_20261125T095346/`
- Diagnostic baseline: `/data/data/com.termux/files/usr/tmp/opencode/diag/`

## 9. Actual Redmi Note 9S test results

Device: Redmi Note 9S, Android 13, X `12.45.1-prod.01`. Shizuku/rish used; X foreground confirmed. No `monkey` launch.

Live production path: `x_collection.run_collection_session` with `save=False`, `expand_posts=False`, `max_screens_per_query=4`, `max_queries_per_topic=1`, `max_duration_seconds=120`, `min_target_candidates=99` (to force scrolling), query `Jensen Huang NVIDIA`.

Preflight: `open_x_search` verified, `select_latest_tab` verified, fresh hierarchy proved `search_results_present=True, query_visible=True, latest_selected=True`.

Run result:
- `screens_inspected=2`, `posts_detected=2`, `candidates_collected=0`
- `duplicates_skipped=0`, `extraction_failures=0`, `search_retries=0`
- `chrome_reverification_attempts=2`, `chrome_reverification_failures=1`, `chrome_reverification_recoveries=0`
- `latest_verified_queries=1`, `latest_verification_failures=0`
- Error: `SEARCH_NAVIGATION_FAILED: post-scroll search chrome not verified for 'Jensen Huang NVIDIA' after 2 fresh snapshot(s) (query_not_visible; timed_out); no posts collected.`

Post-run hierarchy/screenshot (evidence dir): still `query_not_visible`, `latest_selected=True`, `search_results_present=True`, foreground `com.twitter.android`.

## 10. Per-screen query and Latest verification outcomes

| Screen | Source | Attempts | Search results | Query visible | Latest selected | Verified | Outcome |
|---|---:|---:|---:|---:|---:|---:|---|
| 1 | initial | 1 | true | true | true | true | Extracted; 2 posts detected; 0 candidates |
| 2 | post_scroll | 2 | true | false | true | false | `query_not_visible; timed_out`; failed hierarchy archived; query stopped fail-closed |

Attempt details (screen 2): attempt 1 and 2 both fresh snapshots, `hierarchy_length=40903`, same concrete reason `query_not_visible`, `latest_selected=true`; `timed_out=true`.

## 11. Posts detected, preserved, rejected, and deduplicated

- Detected: 2 posts on screen 1.
- Preserved in rejection details (not promoted): `GaiaEx @gaiaex_official` — `TRUNCATED_POST`; `Cointelegraph @Cointelegraph` — `BELOW_SCREENING_THRESHOLD`.
- Candidates collected: 0. No candidate promotion/creation.
- Duplicates skipped: 0.
- No posts extracted from unverified screen 2.

## 12. Exact test commands and results

| Command | Exit | Result | Type |
|---|---:|---|---|
| `python -m unittest tests.test_x_post_scroll_reverification` (RED baseline) | 1 | Ran 27, FAILED (failures=6, errors=19) | Mocked |
| `python -m unittest tests.test_x_post_scroll_reverification` (GREEN) | 0 | Ran 27, OK | Mocked |
| `python -m unittest tests.test_x_collection_session tests.test_x_search_navigation tests.test_x_search_provenance tests.test_x_post_scroll_reverification` | 0 | Ran 99, OK | Mocked |
| `python -m unittest -q tests.test_full_post_capture tests.test_gemini_capture_handoff tests.test_capture_methods tests.test_capture_provenance tests.test_long_post_capture tests.test_x_capture_save_roundtrip tests.test_x_hierarchy_capture tests.test_x_post_extraction tests.test_android_control_orientation tests.test_android_control_dry_run` | 0 | Ran 174, OK | Mocked |
| `python -m unittest discover -s tests -p "test_*.py" -q` | 0 | Ran 976, OK | Mocked |
| `python -m unittest -q tests.test_x_post_scroll_reverification tests.test_x_collection_session tests.test_x_search_navigation tests.test_x_search_provenance` (after timeout-reason precision fix) | 0 | Ran 99, OK | Mocked |
| `python -m compileall -q x_collection.py android_control.py tests/test_x_post_scroll_reverification.py` | 0 | OK | Static |
| `git diff --check` | 0 | OK | Static |
| Live Redmi Note 9S production collection (scripted, `save=False`, unique evidence dir) | 0 | Preflight verified; 2 screens, 2 posts detected, 0 candidates, 1 fail-closed chrome reverification failure | Real device |

## 13. ECC skills and actual specialist reviews

- ECC Universal Harness version observed: `2.2.3` (`node_modules/ecc-universal/package.json`).
- Canonical skills read/used as guidance: `verification-loop`, `tdd-workflow`, `python-testing`, `e2e-testing`, `android-clean-architecture`, `automation-audit-ops`, `production-audit`, `security-review`.
- Specialist subagent attempts (actual): `architect` (`ses_def215c56ffecISn2QiO0YA3mO`), `code-reviewer` (`ses_def215c54ffeI0mYWcPk3VJJar`), `silent-failure-hunter` (`ses_def215c51ffeGzFO3MRMRYrO5I`), `security-reviewer` (`ses_def215c50ffekOIaOiElbEF71m`) — all returned error: "Free usage limit reached... switch models." **No specialist review findings were received; no review claims are made.**

## 14. Backups and changes made

- No files overwritten/deleted. No git reset/clean/stash/stage/commit/push.
- New test file created: `tests/test_x_post_scroll_reverification.py`.
- Production code modified in place (uncommitted): `x_collection.py`, `android_control.py`.
- Live evidence written only to unique `/data/data/com.termux/files/usr/tmp/opencode/reverify_*` directories and existing test temp dirs; no overwrite of `output/screenshots/latest_screen.png` project evidence or prior diag artifacts.
- `output/images/image_1795578607817260893_61c95a2f.png`, `output/images/image_1795578607833906414_7b2b2ceb.png`, `output/images/image_1795578645065267181_18dd4b94.png`, `output/trends/captured_posts.json` were modified during the full test suite run (timestamps during `unittest discover`); they are pre-existing tracked/untracked workspace artifacts not part of this reverification fix and were not intentionally changed by this milestone code.

## 15. Limitations and remaining uncertainties

- **No successful live recovery observed.** On the Redmi Note 9S/X 12.45.1, post-scroll screen 2 continued to expose `query_not_visible` with `latest_selected=true` across 2 fresh bounded snapshots until timeout. The fix correctly failed closed; it did not manufacture recovery.
- Query absence appears to be real X accessibility behavior after scrolling (consistent with diagnostic). Bounded reverification cannot prove a query that the accessibility tree does not expose.
- `save=False` used for live run; no candidate persistence path exercised. Successful-screen hierarchy archives are still created by existing code.
- Specialist agent reviews could not be completed due provider usage limit; manual/static review was performed during implementation, but independent agent review is outstanding.
- Full suite was run as mocked/unit/integration tests; real-device evidence is limited to the single production collection run above.

## 16. Confirmation: publishing/Gemini/images/candidates/scheduler untouched

- No Gemini calls, no content generation, no image generation, no Cloudflare Neurons calls.
- No candidate promotion/creation; `candidates_collected=0`, `save=False`.
- No drafts created, no publishing, no Meta Business Suite changes.
- No scheduler activation/modification, no publishing authorization changes.
- No rejected/blocked candidate reuse. No unrelated research/topic discovery/provider changes.

## 17. One recommended next milestone

Implement a bounded, fail-closed **scroll-chrome restoration probe** for the specific `query_not_visible + latest_selected=true + search_results_present=true` state: after reverification failure, attempt a minimal, evidence-gated UI recovery (e.g., small upward scroll/re-focus or search-bar reveal gesture) only when X foreground/query-intent are still proven, then re-run fresh-snapshot reverification; if query chrome still cannot be positively proven, keep fail-closed and stop the query. Validate on Redmi Note 9S with unique evidence before any downstream workflow.