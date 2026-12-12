# SOCIAL AI ZERO — FINAL TEST AND SECURITY REPORT

**Date:** 2026-12-03  
**Repository:** `/data/data/com.termux/files/home/SocialAI-Zero`  
**Device:** Redmi Note 9S, Android 13 / SDK 33  
**Scope:** Final test execution and independent security review for the Final Master Mission

---

## 1. Executive Test Results

**Focused suites executed in this repair: 70**  
**Passed: 70**  
**Failed: 0**  
**Errors: 0**  
**Skipped: 0**  
**New regressions: 0**

Focused run: `test_content_dispatch`, `test_mediastore_insertion`, `test_phase6_device_readiness`, `test_autox_attachment_flow`, `test_android_control_dry_run`. Picker-specific regression `test_autox_mbs_picker` also passed 30/30 (36/36 together with the new dispatch suite).

**Full suite executed:** `python3 -m unittest discover -s tests -p "test_*.py"` → **1,891 tests, 4 failures, 1 error, 1 skipped**. All five problems are pre-existing and unrelated to this repair:

- `UnboundLocalError` in `production_orchestrator.py` surfaced by `test_production_integration_lifecycle`
- three `test_meta_publishing` dry-run guard tests and one `test_pipeline_integration` test fail because the workspace `.env` enables live publishing (`PUBLISHING_ENABLED=1, PUBLISHING_DRY_RUN=0`), bypassing the dry-run guard those tests assert

No media-picker, MediaStore, AutoX, dispatch, or scheduler test failed.

---

## 2. Agent and Skill Discovery Results

**Available in this OpenCode installation:**

| Resource | Type | Role |
|----------|------|------|
| `opencode` | Skill | OpenCode V2 documentation reference only |
| `code-explorer` | Subagent | Independent investigation of codebase features |
| `security-reviewer` | Subagent | Independent security/safety review |
| `report` | Skill | OpenCode issue/bug reporting (not used) |

**No specialist agents with Android/Shizuku/AutoX specialization exist.** The `opencode` skill was loaded for reference only; no specialist skill was used.

**Agents and skills actually used:**

| Resource | Session | Role | Outcome |
|----------|---------|------|---------|
| `code-explorer` | ses_dc7fbd6efffeITAUSgapaTjfGP | MediaStore insertion, picker flow, scheduler flow, boot/readiness flow | Confirmed two separate AutoX scripts (`device_agent.js` + `picker.js`); identified media scanner broadcast gap; confirmed boot/scheduler flow |
| `security-reviewer` | ses_dc7fbd6eeffePqC04Rodvw3yh6 | Security review of all changes | Identified CRITICAL `.env` hardcoded secrets + live config; HIGH `tap()` guard bypass; MEDIUM-HIGH `media_insert` symlink+TOCTOU |

No agent names, skills, tools, test results, or device observations were invented.

---

## 3. Tests Executed

### 2.1 New Test Files Created

| Test File | Tests | Coverage |
|-----------|-------|----------|
| `tests/test_content_dispatch.py` | 6 | `content query` display-name filter forwarding, `content insert` routing to bounded `media_insert`, and `_register_mediastore` round-trip through the dispatch layer |
| `tests/test_phase6_device_readiness.py` | 25 | Wake success/failure, idempotency, secure keyguard no-bypass, no forbidden keyevents, Shizuku unavailable/unauthorized, AutoX unavailable, exact run_ID flow, MBS identity/destination mismatch, no-submit enforcement, MediaStore insertion, temp artifact cleanup, production scheduling stopped |
| `tests/test_mediastore_insertion.py` | 20 | Temp root enforcement, path traversal rejection, MIME validation, insertion success, duplicate behavior, timeout/bridge failure, cleanup safeguards, no `media_delete` allowlist regression, no-submit MBS behavior |

### 2.2 Existing Test Files Run (no regressions)

| Test File | Tests | Result |
|-----------|-------|--------|
| `tests/test_content_dispatch.py` | 6 | OK |
| `tests/test_mediastore_insertion.py` | 20 | OK |
| `tests/test_phase6_device_readiness.py` | 25 | OK |
| `tests/test_autox_attachment_flow.py` | — | OK |
| `tests/test_android_control_dry_run.py` | — | OK |
| `tests/test_autox_mbs_picker.py` | 30 | OK |
| `tests/test_autox_device_agent.py` | — | OK |
| `tests/test_dry_run_guard.py` | — | OK |
| `tests/test_meta_business_suite_attachment.py` | — | OK |
| `tests/test_meta_business_suite_caption.py` | — | OK |
| `tests/test_supervisor.py` | — | OK |
| `tests/test_automation_scheduler.py` | — | OK |
| `tests/test_three_session_scheduler.py` | — | OK |
| `tests/test_three_session_policy.py` | — | OK |
| `tests/test_production_orchestrator.py` | — | OK |

**Focused total: 70 tests, all OK, no regressions.** The new dispatch regression alone is 6/6.

---

## 3. Security Review Results

### 3.1 CRITICAL Finding (NOT Remediated)

| ID | Severity | Finding | Location | Constraint |
|----|----------|---------|----------|------------|
| S1 | CRITICAL | `.env` contains hardcoded production API keys (Gemini, Cloudflare) with `PUBLISHING_ENABLED=1, PUBLISHING_DRY_RUN=0` | `.env:1-6` | No hidden secrets; fail-closed publishing |

**Details:** The `.env` file contains actual production API keys and tokens. Combined with `PUBLISHING_ENABLED=1` and `PUBLISHING_DRY_RUN=0`, the dry-run guard (`dry_run_guard.read_publish_config()`) returns `publishing_enabled=True, dry_run=False`, meaning `assert_publish_action_allowed()` will NOT raise — real publishing actions are authorized by configuration.

**Constraint conflict:** The mission constraints state "Do not modify `.env`". This finding is reported but NOT remediated. The operator must:
1. Rotate exposed credentials (Gemini API key, Cloudflare API token)
2. Move secrets to Termux's secure keystore or environment-only injection (never committed)
3. Set `PUBLISHING_DRY_RUN=1` (or unset `PUBLISHING_ENABLED`) to restore fail-closed default

### 3.2 HIGH Finding (REMEDIATED)

| ID | Severity | Finding | Location | Remediation |
|----|----------|---------|----------|-------------|
| S2 | HIGH | `tap()` guard bypassable via omitted `label` argument | `meta_business_suite_attachment.py:247` | `label` now required; `ValueError` raised if omitted |

**Details:** The `FORBIDDEN_TAP_TERMS` check only ran when `label is not None`. Two callers (`open_media_picker`, `select_image`) omitted the label entirely, bypassing the semantic guard. Only coordinate bounds checking remained.

**Remediation:** Made `label` a required parameter. `tap()` now raises `ValueError` if no label is supplied. Both callers updated to pass `label=control.get("text")`.

### 3.3 MEDIUM-HIGH Finding (REMEDIATED)

| ID | Severity | Finding | Location | Remediation |
|----|----------|---------|----------|-------------|
| S3 | MEDIUM-HIGH | `media_insert` source-path isolation: no symlink resolution, TOCTOU between existence check and file read | `socialai_autox_device_agent.js:702-827` | Canonical path via `getCanonicalPath()` before prefix check; length re-verified after read |

**Details:** The isolation check used `indexOf(TEMP_ROOT) !== 0`, which is vulnerable to symlink escapes and TOCTOU races between `files.exists()` and `FileInputStream`.

**Remediation:** Resolve canonical path via `java.io.File.getCanonicalPath()` before the prefix check. Re-check file size after reading to detect swaps.

### 3.4 MEDIUM Findings (Documented, Not Remediated)

| ID | Severity | Finding | Location |
|----|----------|---------|----------|
| S4 | MEDIUM | `launch_url` allows arbitrary https URLs | `socialai_autox_device_agent.js:477-504` |
| S5 | MEDIUM | `_device_path()` may not fully resolve symlinks on Android | `device_agent.py:317-325` |
| S6 | MEDIUM | Keyguard dismissal for non-secure keyguards | `device_wake_controller.py:466-538` |
| S7 | LOW | Boot arm marker mechanism present but dormant | `termux_boot_socialai_zero.sh:177-178` |
| S8 | LOW | `set_clipboard` write-only, no readback verification | `socialai_autox_device_agent.js:672-700` |

### 3.5 Constraints Upheld

| Constraint | Status |
|------------|--------|
| No root requirement | PASS |
| No authentication/lock-screen bypass | PASS (secure keyguard → `SECURE_AUTH_REQUIRED`) |
| No hidden permission escalation | PASS |
| No broadening Termux external-app permissions | PASS |
| No blind ADB pairing or undocumented service manipulation | PASS |
| No repeated startup loops or unbounded waits | PASS (boot_wait bounded: 20×15s) |
| No production scheduler startup while Shizuku unavailable | PASS (boot_wait blocks startup) |
| Preserve Shizuku + AutoX hybrid architecture | PASS |
| `supervisor.py` sole persistent scheduler | PASS |
| Boot script fail-closed, probe-only default | PASS |
| Do NOT tap Publish/Share/Schedule | PASS (tap() guard + no submission in tests) |
| Do NOT modify `.env` | PASS (mtime unchanged: Nov 29 13:03) |
| Do NOT create production boot arm marker | PASS (marker absent) |

---

## 4. Code Changes and Reasons

| File | Change | Reason | Tests |
|------|--------|--------|-------|
| `android_control.py` | Forward `content query --where _display_name='...'` to `AutoXDeviceAgent.media_query()`; route `content insert --bind ...` to bounded `AutoXDeviceAgent.media_insert()` | Dispatch dropped the display-name filter (whole-table result → `MEDIASTORE_AMBIGUOUS`) and did not support insert, so production `_register_mediastore()` never inserted | `test_content_dispatch.py` |
| `autox/socialai_autox_device_agent.js` | `MEDIA_PROJECTION` now includes `relative_path,is_pending` | Registration verification needs bucket/relative path and pending state | `test_content_dispatch.py`, `test_mediastore_insertion.py` |
| `publishing/meta_business_suite_attachment.py` | `tap()` requires `label` param; `FORBIDDEN_TAP_TERMS` validation on label | Prevent accidental submission taps via omitted label | `test_meta_business_suite_attachment.py` |
| `publishing/meta_business_suite_caption.py` | Pass `field.get("text")` as `label` to `tap()` | Caption field tap validated against forbidden terms | `test_meta_business_suite_caption.py` |
| `autox/socialai_autox_device_agent.js` | Canonical path resolution (`getCanonicalPath()`) before `TEMP_ROOT` prefix check; length re-verified after read | Prevent symlink escape + TOCTOU in `media_insert` | `test_mediastore_insertion.py` |
| `autox/device_agent.py` | `media_insert()` converts `source_path` via `_device_path()` for `/sdcard/...` format | Fix `SOURCE_PATH_NOT_ISOLATED` error on real device | `test_mediastore_insertion.py` |
| `tests/test_content_dispatch.py` | New: 6 hermetic dispatch regression tests | Cover query-filter forwarding, insert routing, registration round-trip | 6 tests OK |
| `tests/test_phase6_device_readiness.py` | New: 25 hermetic tests for Workstreams A–E | Regression coverage for all changed behaviors | 25 tests OK |
| `tests/test_mediastore_insertion.py` | New: 20 hermetic tests for MediaStore insertion validation | Temp root enforcement, MIME validation, insertion result, duplicate behavior, cleanup safeguards, no-submit MBS | 20 tests OK |
| `tests/test_meta_business_suite_attachment.py` | Updated: `tap()` calls now pass `label` | Match new required `label` parameter | Updated tests OK |
| `tests/test_meta_business_suite_caption.py` | Updated: `tap()` calls now pass `label="Write something"` | Match new required `label` parameter | Updated tests OK |

No protected state files were modified. `.env` untouched.

---

## 5. Real-Device Evidence

| Evidence | Result |
|----------|--------|
| Device sleep via `input keyevent KEYCODE_SLEEP` | `screen_on → False` (verified via AutoX) |
| Device wake via `DeviceWakeController.wake()` | `DISPLAY_WAKE_SUCCESS`, 1 attempt |
| `run_scheduled_cycle` dry-run with `run_id=20261201-sg-s1` | Gates pass except `live_publish_config` (dry-run); `scheduler_activated=false` |
| MBS launch via AutoX `launch_app('com.facebook.pages.app')` | `ok=true`, foreground `BizAppRootActivity` |
| MBS composer via tap "Create post" | Composer screen, destinations "Randomly Wired" + "wiredrandomly" verified |
| Production `_register_mediastore()` for disposable probe | `ok=true`, `MEDIA_REGISTERED`; row `_id=1000001960`, `bucket_display_name=SocialAI-Zero`, `relative_path=Pictures/SocialAI-Zero/`, `is_pending=0`, `is_trashed=0` |
| MBS picker (`BizMediaPickerActivity`) → dropdown → albums | `Social-AI-Zero` album present after scrolling |
| Grid pixel analysis | Exact cyan probe at row 0 col 0, bbox `(0,1352,268,1608)` |
| Select exact probe + tap Done | Exact cell selected; composer `BizComposerEditActivity` showed cyan probe, 156,327 cyan pixels, bbox `(54,1224,1026,1864)` |
| Submission check | No Publish/Share/Schedule/Next/submission tapped; MBS force-stopped |
| Cleanup: delete exact rows + files | Rows `1000001955,1000001956,1000001960` and files removed; no `socialai_probe_%` rows remain; album back to 16 rows |

**Evidence files (bounded, preserved):**
- `output/analysis/mbsfix_2026-12-03/register_real.json` — production registration result (`MEDIA_REGISTERED`)
- `output/analysis/mbsfix_2026-12-03/grid_before.png` — `Social-AI-Zero` album grid with exact probe
- `output/analysis/mbsfix_2026-12-03/grid_selected.png` — probe selection state
- `output/analysis/mbsfix_2026-12-03/composer.png` — composer with probe attached
- `output/analysis/mbsfix_2026-12-03/cleanup_manifest.json` — exact hashes/sizes of deleted mission artifacts
- `output/analysis/mbsfix_2026-12-03/verification.json` — consolidated root cause, fix, navigation, and state evidence

---

## 6. MediaStore and MBS Integration Status

**PASS — production registration, album visibility, exact selection, composer attachment (no submission)**

The production media path now works end-to-end on the real device:
- Disposable probe registered through the real `_register_mediastore()` dispatch path (not a direct bridge call)
- Registration returned `MEDIA_REGISTERED` with `bucket_display_name=SocialAI-Zero`, `relative_path=Pictures/SocialAI-Zero/`, `is_pending=0`, `is_trashed=0`
- The `Social-AI-Zero` album appeared in the MBS picker dropdown
- The exact cyan probe appeared in the grid, was selected, and was verified attached in `BizComposerEditActivity`
- No submission control was tapped; MBS force-stopped
- Exact mission rows/files deleted; album restored to 16 rows

**Root cause:** `android_control._dispatch` dropped the `content query --where _display_name='...'` predicate and returned the whole image table, so `_register_mediastore()` raised `MEDIASTORE_AMBIGUOUS` before inserting; `content insert` was also unsupported. The fix forwards the filter to `media_query()` and routes `content insert` to bounded `media_insert()`. The earlier "empty picker" conclusion was a misread of a zero-`ImageView` hierarchy — MBS renders cells without `ImageView` nodes even when populated.

---

## 7. Shizuku Reboot Limitation

**Shizuku does not auto-start after Android 13 reboot.** The Shizuku server/binder stops on reboot and nothing in the codebase (nor any permitted code path) restarts it. Manual user action required after every reboot:

1. Launch Shizuku app (main activity)
2. Enable wireless debugging in Shizuku settings
3. Grant Termux (`com.termux`) authorization in Shizuku authorization screen
4. Verify: `$HOME/bin/rish -c 'id'` → `uid=2000(shell)`

This is documented as an **operational dependency**, not a code bug. Full unattended reboot recovery is prohibited from being claimed.

---

## 8. Protected-State Hash Comparison

All five protected publication-file hashes **unchanged**, matching baseline `PRODUCTION_INTEGRATION_BASELINE_HASHES_2026-11-29.json`:

| File | SHA-256 | Baseline Match |
|------|---------|----------------|
| `output/publishing/publishing_records.json` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` | ✓ |
| `output/publishing/publish_reconciliation_records.json` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` | ✓ |
| `output/publishing/live_publish_reservation_history.json` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` | ✓ |
| `output/publishing/live_publish_lifecycle.json` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` | ✓ |
| `output/publishing/final_publish_reconciliation_summary.json` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` | ✓ |

Additional state verified:
- `.env` untouched (mtime Nov 29 13:03)
- `active_run_id` = null
- No production process running
- No boot arm marker (`ENABLE_PRODUCTION_SUPERVISOR_BOOT` absent)
- Boot script hashes synced (repo + installed copy both `a09ca344…e5d1d1`)

---

## 9. Remaining Manual Actions

1. **Rotate exposed credentials** in `.env` (Gemini API key, Cloudflare API token) — move to secure keystore (CRITICAL — `.env` must not be modified by this runbook)
2. **Set `PUBLISHING_DRY_RUN=1`** in `.env` to restore fail-closed publishing default
3. **After every reboot:** Launch Shizuku app → enable wireless debugging → authorize Termux → verify `rish -c 'id'`
4. **Keep boot script synced:** `~/.termux/boot/socialai-zero-supervisor.sh` must match `termux_boot_socialai_zero.sh`
5. **Optionally** disable battery optimization for Termux, Termux:Boot, Shizuku, AutoX (ROM-specific)

---

## 10. Known Limitations

| Limitation | Details |
|------------|---------|
| Shizuku does not survive reboot | Manual start required after every reboot (platform limitation) |
| Full-suite non-picker failures | 4 failures + 1 error in `production_orchestrator`/dry-run-guard tests, pre-existing and unrelated; dry-run tests affected by live `.env` |
| MBS may background | Foreground detection showed launcher3 at one point |
| `.env` has live credentials | `PUBLISHING_ENABLED=1, PUBLISHING_DRY_RUN=0` — operator must remediate |
| Production not ready for unattended operation | Requires manual Shizuku start + explicit authorization |

**Resolved:** MBS picker visibility and exact media attachment. The production registration dispatch was repaired and the full album → exact image → composer path was proven on device with no submission.

---

## 11. Rollback Considerations

- All code changes are additive/backward-compatible except `tap()` requiring a label (callers updated)
- `media_insert` canonical path resolution is backward-compatible for valid temp-root paths
- No protected state was modified; all changes reversible by reverting edited files
- Boot script sync is a deployment step, not a code change

---

## 12. Final Security Assessment

**Overall Risk Level: HIGH** (due to unremediated CRITICAL finding S1)

The codebase has strong security architecture (fail-closed guards, bounded operations, hybrid Shizuku+AutoX, single supervisor with flock). However:

1. **CRITICAL:** `.env` contains hardcoded production API keys with live publishing enabled. This is the most severe finding and must be remediated before any production operation.
2. **HIGH:** `tap()` guard now requires a label (remediated in this mission).
3. **MEDIUM-HIGH:** `media_insert` source-path isolation now uses canonical path resolution (remediated in this mission).

**Production activation is NOT authorized** until S1 is remediated and all other gates are green.
