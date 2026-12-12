# SocialAI Zero — Fresh Live Redmi Note 9S X Search-Chrome Restoration Verification Report

**Date:** 2026-11-25
**Classification:** `LIVE_DEVICE_RESTORATION_VERIFIED`

## 1. Initial repository state

- Branch: `main`
- HEAD: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (recorded in `.probe_evidence_live3/initial_head.txt`; initial status: 129 lines — final status is identical plus the new report file).
- This milestone: read-only production path; no code, test, or git changes. Pre-existing changes preserved.
- Read first: `FINAL_X_POST_SCROLL_HIERARCHY_REVERIFICATION_REPORT.md`, `FINAL_X_SEARCH_CHROME_RESTORATION_PROBE_REPORT.md`, `FINAL_X_DEVICE_CONNECTIVITY_DIAGNOSIS_AND_RECOVERY_REPORT.md` (backups in `.probe_evidence_live3/`).

## 2. Device connectivity and identity (verified this milestone, read-only via proven route)

Route: `$HOME/bin/rish -c '...'` (Shizuku shell via app_process).

- `$HOME/bin/rish -c 'id; getprop ro.product.model; getprop ro.build.version.sdk; echo RISH_IDENTITY_OK'` → **exit 0, `RISH_IDENTITY_OK` present**
  - `id`: `uid=2000(shell) gid=2000(shell) ... context=u:r:shell:s0`
  - `ro.product.model`: **Redmi Note 9S**
  - `ro.build.version.sdk`: **33** (Android 13)
- `pm list packages` (read-only): `package:com.twitter.android` (X) installed — read-only check, exit via rish OK (PACKAGE_CHECK_DONE observed).

## 3. Production navigation (existing supported method)

`ac.open_x_search("Jensen Huang NVIDIA")` (orientation-safe launch via `am start -a android.intent.action.VIEW -d "https://x.com/search?q=Jensen%20Huang%20NVIDIA" -p com.twitter.android`), then `ac.select_latest_tab()`.

Preflight (verified, from `live_summary.json`):

```
{"open_search_verified": true, "verified_query": "Jensen Huang NVIDIA", "latest_verified": true,
 "search_results_present": true, "query_visible": true, "latest_selected": true, "failure_reason": null, "verified": true}
```

## 4. Run (production path, real device, no mocks)

- Driver: `/data/data/com.termux/files/usr/tmp/live_restore3_1795620862/run_live3.py` (unique dir; instrumentation wraps `xc._default_restoration_gesture` and `ac.capture_ui_hierarchy` — production logic unchanged).
- Command: `PYTHONPATH=/data/data/com.termux/files/home/SocialAI-Zero python /data/data/com.termux/files/usr/tmp/live_restore3_1795620862/run_live3.py /data/data/com.termux/files/usr/tmp/live_restore3_1795620862` → **lish_exit=0**.
- Production call: `x_collection.run_collection_session(topics=[AI & Machine Learning topic], max_duration_seconds=150, max_screens_per_query=5, max_queries_per_topic=1, max_extraction_retries=1, min_target_candidates=99, save=False, expand_posts=False)`.

Stats (from `live_summary.json`): `screens_inspected=5`, `posts_detected=11`, `candidates_collected=0`, `duplicates_skipped=2`, `extraction_failures=0`, `search_retries=0`, `latest_verified_queries` n/a (0 failures), `errors=[]`.

## 5. Restoration eligibility condition and gesture

Eligibility (production gate `_search_chrome_restoration_eligible`): X foreground ok, failure reason `query_not_visible`, `search_results_present=true`, `query_visible=false`, `latest_selected=true` — the exact target condition. All 4 restoration events were evaluated as eligible (below).

Permitted gestures (1 per event, bounded): `swipe 540 560 540 980 350` (recorded as `gesture: swipe_down_results_area_540_560_540_980_350ms`).

## 6. Restoration results — independently verified (4 probes)

Production restoration events (`chrome_restoration_events`, screens 2–5):

```
screen_index=2 eligible=True actions=1 reason="restored" restored=True verified=True srp=True qv=True ls=True fg.ok=True fg.pkg=com.twitter.android
screen_index=3 eligible=True actions=1 reason="restored" restored=True verified=True srp=True qv=True ls=True fg.ok=True fg.pkg=com.twitter.android
screen_index=4 eligible=True actions=1 reason="restored" restored=True verified=True srp=True qv=True ls=True fg.ok=True fg.pkg=com.twitter.android
screen_index=5 eligible=True actions=1 reason="restored" restored=True verified=True srp=True qv=True ls=True fg.ok=True fg.pkg=com.twitter.android
attempts=4 failures=0 successes=4
```

Independent parse (Termux, `x_collection._chrome_snapshot_state`) of each fresh post-gesture hierarchy in `/data/data/com.termux/files/usr/tmp/live_restore3_1795620862/probe/`:

| Probe | Gesture | Foreground (before/after) | Pre-state | Post-state (indep.) | Query grep in post-hierarchy |
|---|---|---|---|---|---|
| 1 (20261125T153738990455) | swipe_down_results_area_540_560_540_980_350ms | ok / ok | query_not_visible, srp=true, qv=false, ls=true | (None, True, True, True) | 1 |
| 2 (20261125T153807511707) | same | ok / ok | query_not_visible, srp=true, qv=false, ls=true | (None, True, True, True) | 1 |
| 3 (20261125T153836175367) | same | ok / ok | query_not_visible, srp=true, qv=false, ls=true | (None, True, True, True) | 1 |
| 4 (20261125T153904965068) | same | ok / ok | query_not_visible, srp=true, qv=false, ls=true | (None, True, True, True) | 1 |

Each probe's post hierarchy contains the string `Jensen Huang NVIDIA` (grep -c = 1). Post hierarchies saved as `20261125T..._probeN_post_hierarchy.xml`; pre as `..._pre_hierarchy.xml`; records as `..._record.json`.

So: **query and Latest were positively visible in fresh post-gesture hierarchies, X stayed foreground. Restoration genuinely verified.**

## 7. Collection outcome

- Collection resumed: yes — `screens_inspected=5`; reverify events (screens 2–5): `attempts=3, reason="query_not_visible"` each (pre-restoration); restoration then reported `restored/verified=true` per §6.
- Posts: `posts_detected=11`, `duplicates_skipped=2`, `extraction_failures=0`, `errors=[]`. Rejections: `BELOW_SCREENING_THRESHOLD: 3`, `TRUNCATED_POST: 5`, `INCOMPLETE_POST: 1`. Candidates collected: 0 (save=False).
- Final post-run state: `query_not_visible, srp=true, ls=true` (X continues to hide the query; bounded probe, no further action).

## 8. Regression checks (mocked — distinct from §2-§7 real-device evidence)

| Command | Exit | Result |
|---|---:|---|
| `python -m unittest tests.test_x_search_chrome_restoration_probe tests.test_x_post_scroll_reverification` | 0 | Ran 45 — OK |
| `python -m unittest -q tests.test_x_collection_session tests.test_x_search_navigation tests.test_x_search_provenance tests.test_x_post_scroll_reverification tests.test_x_search_chrome_restoration_probe` | 0 | OK |
| `python -m compileall -q x_collection.py android_control.py` | 0 | OK |
| `git diff --check` | 0 | OK |

## 9. Repository integrity

- HEAD unchanged: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e` (initial = final).
- Status delta vs initial: additive only (new report file). Tracked files unmodified. Stash empty.

## 10. Confirmations

- No device settings/permissions/services touched (read-only route: rish + pm + getprop).
- No X interaction beyond production navigation/scroll/capture; no gestures beyond the 4 permitted restoration swipes.
- No credentials/tokens/cookies accessed or recorded.
- No production code/test/downstream changes.

## 11. Remaining limitations

- X 12.45.1 behavior (query hidden after scrolling) remains present at the end of the run — bounded restoration can verify but is not a cure for other X versions.
- Historical note: this milestone is a fresh run; previous live reports (Run D, restore_probe_fixed2_*) remain untouched as backups.

## 12. Recommended next milestone

Extend to a repeated-session matrix: same flow across 2–3 tech/AI queries on Redmi Note 9S, with per-probe evidence; also test restoration under different X collapse patterns.
