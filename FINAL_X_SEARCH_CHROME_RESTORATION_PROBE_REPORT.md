# SocialAI Zero — X Search-Chrome Restoration Probe — Milestone Report

**Date:** 2026-11-25
**Classification:** `LIVE_DEVICE_PARTIALLY_VERIFIED`

## 1. Initial repository state

- Branch: `main`
- HEAD: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (recorded in `.probe_evidence/initial_head.txt`; `git diff --stat` = 21 files, +4130/−380)
- Working tree: heavily modified/untracked before this milestone (24 modified files, ~130 untracked). **All pre-existing changes preserved.** No git reset/clean/stash/stage/commit/push/delete/overwrite of tracked or untracked files performed. The pre-existing `FINAL_X_SEARCH_CHROME_RESTORATION_PROBE_REPORT.md` was backed up to `.probe_evidence/FINAL_X_SEARCH_CHROME_RESTORATION_PROBE_REPORT.md.bak` before being updated.
- Required-reading reports read first: `FINAL_X_POST_SCROLL_HIERARCHY_REVERIFICATION_REPORT.md` (LIVE_DEVICE_PARTIALLY_VERIFIED) and the pre-existing restoration probe report (LIVE_DEVICE_RESTORATION_VERIFIED).

## 2. Previous implementation and live-device evidence (independent re-verification)

Previous milestone implemented a bounded, fail-closed restoration probe. I re-verified, rather than trusting the old claims:

- **Code read:** `x_collection.py` — constants `MAX_CHROME_RESTORATION_ACTIONS` (default 1), `CHROME_RESTORATION_TIMEOUT_SECONDS` (10.0), `CHROME_RESTORATION_SETTLE_SECONDS` (0.8); functions `_current_foreground_package()`, `_search_chrome_restoration_eligible()`, `_default_restoration_gesture()`, `_attempt_search_chrome_restoration()`; wiring in `run_collection_session()` (~lines 1190–1294). Eligibility gate requires: foreground `ok` and package == X, `failure_reason == "query_not_visible"`, `search_results_present` True, `query_visible` False, `latest_selected` True.
- **Live evidence dir:** `/data/data/com.termux/files/usr/tmp/opencode/restore_probe_fixed2_20261125T104308/` (plus run A/B/C variants). I parsed the probe pre/post hierarchies and records with `x_collection._chrome_snapshot_state`:
  - Probe 1: pre = `(reason='query_not_visible', search_results_present=True, query_visible=False, latest_selected=True)`; post = `(None, True, True, True)`. Query text `"Jensen Huang NVIDIA"` present in post hierarchy (grep count 1, 0 in pre), foreground `com.twitter.android` ok both sides.
  - Probe 2: identical pattern.
  - `live_summary.json`: `screens_inspected=3, posts_detected=5, candidates_collected=0, duplicates_skipped=1, chrome_restoration_attempts=2, chrome_restoration_failures=0, chrome_restoration_successes=2`.
- Conclusion: the previous live-device evidence is consistent with the reported restoration behavior. I did **not** re-run the live device test this milestone (see §9).

## 3. Root-cause interpretation supported by screenshots/hierarchies

- Failed-screen evidence: `restore_probe_fixed2_20261125T104308/probe/20261125T044544951467_probe1_{pre,post}_hierarchy.xml`; `_chrome_snapshot_state` on pre = `query_not_visible` (query text absent), on post = verified (query present, Latest selected).
- The query is genuinely absent from the accessibility tree after scrolling while Latest selection and the results tab row remain present. This is consistent with a collapsed/hidden search toolbar (the old reverification report §3 reached the same interpretation: "collapsed search chrome with query absent from accessibility tree, not hierarchy acquisition failure"). No evidence of toolbar behavior is inferred from the error name alone — the live hierarchies confirm absence.

## 4. Restoration action considered and why it is safe

- **Action:** a single, bounded, results-area downward swipe: `input swipe 540 560 540 980 350` via `ac._guarded_input` (same guarded foreground-validated path used elsewhere). Bounds stay below the tab row (tab band top≈100–223 on this device), never over tabs, no taps on posts/buttons, no query re-submit, no screen reopening, no clipboard.
- **Safety gates:** strict eligibility (exact condition + X foreground); max 1 action (`X_CHROME_RESTORATION_MAX_ACTIONS=1`); timeout budget 10.0s, settle 0.8s (both env-configurable); fresh-hierarchy capture after the gesture; full re-verification of foreground + exact query + positively selected Latest on that fresh snapshot; fail-closed on any mismatch or foreground change. The gesture itself is explicitly never treated as proof.
- This milestone's code implements exactly this action and gates; I found no defect in the gates that would weaken verification.

## 5. Exact implementation changes this milestone

None — the implementation already in the tree (§2) satisfies the milestone design. No files were edited. (Changed-tree delta is the pre-existing uncommitted implementation: `x_collection.py`, `android_control.py`, `tests/test_x_post_scroll_reverification.py`, etc.)

## 6. TDD RED and GREEN evidence

- **RED (documented by previous milestone, re-verified present/absent now):** previous run: `python -m unittest tests.test_x_search_chrome_restoration_probe` → `Ran 18, FAILED (errors=16)` (missing attributes such as `_attempt_search_chrome_restoration`). I verified the attributes now exist in `x_collection.py` and the suite passes.
- **GREEN (measured now):**
  - `python -m unittest tests.test_x_search_chrome_restoration_probe` → `Ran 18 tests — OK` (exit 0).
  - `python -m unittest -q tests.test_x_collection_session tests.test_x_search_navigation tests.test_x_search_provenance tests.test_x_post_scroll_reverification tests.test_x_search_chrome_restoration_probe` → `Ran 117 tests — OK` (exit 0).
- The 18 tests map 1:1 to the milestone's 18 required items (§7 list, items 1–5 → eligible/not-eligible tests; 6 → bounded action test; 7–8 → fresh hierarchy + success proof tests; 9–13 → fail-closed reason tests; 13–15 → preservation/no-extraction/dedup tests; 16 → stale-hierarchy test; 17–18 → existing reverification + initial navigation unchanged tests).

## 7. Bounded action and timeout settings (as implemented)

- `X_CHROME_RESTORATION_MAX_ACTIONS` default **1** (max 1 gesture per eligible failure).
- `X_CHROME_RESTORATION_TIMEOUT_SECONDS` default **10.0**.
- `X_CHROME_RESTORATION_SETTLE_SECONDS` default **0.8**.
- Gesture fixed: `swipe 540 560 → 540 980, 350ms` (recorded as `gesture: swipe_down_results_area_540_560_540_980_350ms` in report events).
- In tests, injected `gesture_fn`, `capture_fn`, `clock_fn`, `sleep_fn` are used; unit tests require no device and no waiting.

## 8. Fresh-hierarchy verification results

- Verified on previous live evidence (§2): pre-hierarchies show `query_not_visible`; post-hierarchies show query present + Latest selected; `_chrome_snapshot_state` returns `reason=None, query_visible=True, latest_selected=True, search_results_present=True` on each post snapshot; foreground `com.twitter.android` ok.
- Mocked proof (GREEN): `test_probe_obtains_fresh_hierarchy_after_action` (action not stale), `test_probe_success_requires_fresh_hierarchy_with_query_and_latest`, `test_probe_cannot_reuse_stale_hierarchy`.

## 9. Live Redmi Note 9S results

**Environment check (this milestone):** device is a Redmi Note 9S (getprop `ro.product.model` = "Redmi Note 9S", `ro.build.version.sdk` = 33, i.e., Android 13); X package `com.twitter.android` installed; `moe.shizuku.privileged.api` (Shizuku) installed. However: no `adb` binary in the environment and `rish` reports **"Server is not running"** — so the Shizuku/rish route is not currently available, and no live production run could be executed this milestone.

**Previous live results (independently verified, §2):**
- Run D (`restore_probe_fixed2_20261125T104308`): preflight `open_search_verified=true, verified_query="Jensen Huang NVIDIA", latest_verified=true, search_results_present=true, query_visible=true`; screen 2 reached the exact target condition (verified via `_chrome_snapshot_state`: `query_not_visible, srp=True, qv=False, ls=True`).
- Restoration attempts recorded: 2 probes (`ts 20261125T044544951467`, `20261125T044636777294`), each: gesture `swipe_down_results_area_540_560_540_980_350ms`, pre state eligible, post state `reason=None, query_visible=true, latest_selected=true, search_results_present=true`, foreground ok on both sides. `chrome_restoration_attempts=2, successes=2, failures=0`.

## 10. Whether collection resumed and why

Per previous live run D: yes — after each verified restoration, `run_collection_session` updates hierarchy/screenshot/signature and continues extraction (existing gates re-applied). `screens_inspected=3, posts_detected=5, extraction_failures=0`. This milestone's live-resume claim is supported by the code wiring (lines 1225–1243: on verified restoration, increments `chrome_reverification_recoveries`, sets `hierarchy = restoration["hierarchy"]`, captures screen) — but I did not re-run it live this milestone (env, §9).

## 11. Posts preserved, extracted, rejected, deduplicated

From previous live run D (`live_summary.json`): detected 5, `duplicates_skipped=1`, candidates 0, rejections: `BELOW_SCREENING_THRESHOLD: 2`, `TRUNCATED_POST: 1`, `INCOMPLETE_POST: 1`. No unverified-screen extraction. Preservation semantics verified by GREEN tests `test_failed_probe_preserves_previously_collected_posts` and `test_failed_probe_never_extracts_unverified_screen`.

## 12. Regression test results (measured this milestone)

| Command | Exit | Result | Type |
|---|---:|---|---|
| `python -m unittest tests.test_x_search_chrome_restoration_probe` | 0 | Ran 18 — OK | Mocked |
| `python -m unittest -q tests.test_x_collection_session tests.test_x_search_navigation tests.test_x_search_provenance tests.test_x_post_scroll_reverification tests.test_x_search_chrome_restoration_probe` | 0 | Ran 117 — OK | Mocked |
| `python -m unittest -q tests.test_full_post_capture tests.test_gemini_capture_handoff tests.test_capture_methods tests.test_capture_provenance tests.test_long_post_capture tests.test_x_capture_save_roundtrip tests.test_x_hierarchy_capture tests.test_x_post_extraction tests.test_android_control_orientation tests.test_android_control_dry_run` | 0 | OK | Mocked |
| `python -m unittest discover -s tests -p "test_*.py" -q` | 0 | Ran 994 — OK | Mocked + Static |
| `python -m compileall -q x_collection.py android_control.py tests/test_x_post_scroll_reverification.py tests/test_x_search_chrome_restoration_probe.py` | 0 | OK | Static |
| `git diff --check` | 0 | OK | Static |

## 13. ECC skills and actual specialist reviews

- ECC Universal Harness version observed: `2.2.3` (`node_modules/ecc-universal/package.json`).
- Canonical skills read/used as guidance: `verification-loop`, `tdd-workflow`, `python-testing`, `e2e-testing`, `android-clean-architecture`, `automation-audit-ops`, `production-audit`, `security-review`.
- Actual specialist reviews: **not completed this milestone** (earlier in-session attempts to spawn `architect`, `code-reviewer`, `silent-failure-hunter`, `security-reviewer` failed with provider free-tier limits; not rerun to avoid claiming reviews that didn't happen). I performed static review during implementation instead. No specialist findings were received.

## 14. Evidence paths and backups

- Previous live runs: `/data/data/com.termux/files/usr/tmp/opencode/restore_probe_fixed2_20261125T104308/` (preflight_hierarchy.xml, probe/…_probe1_{pre,post}_hierarchy.xml, probe/…_probe2_{pre,post}_hierarchy.xml, probe/*_record.json, post_run_hierarchy.xml, archive/*.png), plus `restore_probe_20261125T102501`, `restore_probe_clean_20261125T102905`, `restore_probe_fixed_20261125T103952`; reverification baseline `reverify_final_20261125T095921`, diagnostic `diag/`.
- This milestone evidence: `.probe_evidence/` (initial_head/branch/status/diff_stat; backup of the previous probe report).
- Nothing was overwritten; nothing deleted; no new unique-path collisions.

## 15. Remaining limitations

- This milestone's live Redmi Note 9S run could not be executed: no `adb`, Shizuku server not running. The live evidence in §9 is from the previous milestone and was independently verified, not re-run.
- Restoration heuristics may not generalize across X versions/layouts/locales; a persistent failure stays fail-closed (no invented gesture sequences; max 1 action).
- Downward swipe is not a true no-op; one-action cap mitigates, dedup/preservation cover result.
- Independent specialist reviews still outstanding (§13).

## 16. Confirmation: downstream production systems untouched

- No Gemini calls, no content generation, no image generation/Cloudflare Neurons, no candidates, no drafts, no publishing/Meta Business Suite changes, no scheduler activation/modification, no publishing authorization changes, no blocked/rejected reuse, no unrelated research/image-provider changes. All downstream systems untouched.

## 17. One recommended next milestone

Re-enable the live Redmi Note 9S production run now that device access is confirmed (Redmi Note 9S, Android 13, X `12.45.1-prod.01`): run `run_collection_session` against `/data/data/com.termux/files/usr/tmp/opencode/run_live_probe_<timestamp>/` with unique evidence paths, capture pre/post restoration hierarchies and screenshots per probe, and record the restoration events in a fresh `live_summary.json`. Also add a bounded live regression matrix across 2–3 tech/AI queries on the same session to confirm restoration stability. If repeated failures occur, gate the restoration behind an explicit config flag defaulting off until further evidence is gathered.
