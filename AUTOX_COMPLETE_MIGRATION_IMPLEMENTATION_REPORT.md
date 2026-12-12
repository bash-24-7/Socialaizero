# AutoX Complete Migration Implementation Report

Date: 2026-11-30  
Repository: `/data/data/com.termux/files/home/SocialAI-Zero`  
Baseline commit: `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e SOCIALAI ZERO - VERIFIED PRE-DEVELOPMENT BASELINE`

## Decision summary

The active Android automation path has been migrated to AutoX Accessibility. No active Python component executes `rish`, starts `app_process`, or requires a Shizuku service. `supervisor.py` remains the only persistent scheduler, and all authorization, policy, reservation, reconciliation, and publication records remain in Python.

Shizuku was **not removed**. Phase 6 has remaining untested device conditions, so Phase 7 is gated. See `SHIZUKU_REMOVAL_AND_FINAL_VERIFICATION_REPORT.md`.

## Status categories used in this report

- **Implemented** — code changed in the repository.
- **Unit-tested** — hermetic Python/JS tests executed.
- **Simulated** — probe-only/dry-run execution with isolated state; no live publication.
- **Verified on actual Android device** — executed against the installed AutoX 6.5.5 runtime, read-only unless explicitly noted.
- **Verified after Shizuku removal** — not applicable in this report; Shizuku is still installed.
- **Not tested/still limited** — not proven on this device or intentionally out of scope.

---

## Implemented

### Transport and bridge

- `autox/device_agent.py`
  - Allowlisted AutoX operations only: `device_state`, `wake`, `tap`, `swipe`, `press`, `capture_screen`, `ui_hierarchy`, `foreground`, `package_info`, `launch_app`, `launch_url`, `resolve_launcher_component`, `keyboard_state`, `system_settings`, `media_query`, `set_clipboard`, `set_text`.
  - File-based JSON request/result bridge under `/sdcard/Download/socialai_autox_bridge/device_agent`.
  - Sensitive text is written only to `payload.txt`; request and result JSON are scrubbed.
  - Results are rejected on mismatched `request_id`, stale timestamps, invalid schema, or failed status.
  - Direct `am start` of `org.autojs.autoxjs.v6/org.autojs.autojs.external.open.RunIntentActivity`; no `rish` in any argv.
  - Default deployment is content-hash versioned so AutoX URI caching cannot reuse an older script.

- `autox/socialai_autox_device_agent.js`
  - Confirmed AutoX 6.5.5 APIs only.
  - Read-only device/foreground/keyboard/settings/launcher/MediaStore/hierarchy operations.
  - Bounded `tap`, `swipe`, clipboard, and focused-editable `ACTION_SET_TEXT`.
  - Back/Home/Recents are accessibility global actions only.
  - No keycode injection: `keyevent` is undefined on this runtime, and `press()` is a coordinate long-press, so neither is used as a keyevent.
  - MediaStore projection uses literal column names and an exact display-name filter.

- `android_control.py`
  - `_dispatch()` translates legacy bounded command strings to AutoX adapter calls and fails closed on everything else.
  - No `subprocess`, `os.killpg`, `signal`, `RISH` path, or process-group cleanup remains.
  - Canonical error classes are `AutoXDeviceError`, `AutoXUnavailableError`, `AutoXTimeoutError`, `AutoXCommandError`, and `AutoXOutputError`; historical `Shizuku*` names are source-compatible aliases only.
  - Added `query_media_store()` so MediaStore reads use structured agent data instead of interpolated shell commands.
  - `ensure_auto_rotate_disabled()` is now read-only portrait verification: it returns `portrait_verified=True`, `wm_user_rotation_locked=False`, and refuses to proceed unless both rotation settings are already `0`.

### Wake, readiness, boot, diagnostics, supervisor

- `android/device_wake_controller.py` — AutoX-backed wake/readiness with legacy alias parameters and stale timeout-state cleanup.
- `android/device_readiness.py` — defaults to AutoX agent and capability-probe checks; `AUTOX_UNAVAILABLE` is the blocker.
- `android/boot_wait.py` — `wait_for_transport()` with legacy `wait_for_shizuku()` alias.
- `android/device_diagnostics.py` — reports structured `transport` plus legacy `shizuku` compatibility output.
- `termux_boot_socialai_zero.sh` and `~/.termux/boot/socialai-zero-supervisor.sh` — wait for AutoX and use `AUTOX_UNAVAILABLE`.
- `supervisor.py` — unchanged as the sole persistent scheduler; probe-only isolation and `--dry-run` remain available.

### Publishing/UI seams

- `publishing/meta_business_suite_caption.py` — caption entry uses one bounded `AutoXDeviceAgent().set_text(caption)` action behind the dry-run guard; the former Ctrl+A/`KEYCODE_PASTE` path was removed.
- `foreground_guard.py`, `media_indexer.py`, `live_caption_preflight_runner.py`, `publishing/*`, and `x_session.py` — active runner symbols renamed to `device_runner`/`_run_device_command` and routed through the AutoX translator.
- Legacy command strings are accepted only where they map to a bounded AutoX operation. Unsupported commands fail closed.

### Preserved invariants

- Three sessions/time zones, policy v2 fingerprint, daily cap 3, candidate preflight, Facebook `Randomly Wired`, Instagram `wiredrandomly`, reservation/reconciliation lifecycle, single Publish/Share submission, Content-section-only verification, startup grace/no catch-up, and no overlapping UI workflows were not changed.
- `run_scheduled_cycle(..., run_id=...)` remains exact-run targeted; the supervisor never publishes directly.

---

## Unit-tested

### Focused hermetic suite

Command:

```sh
python -m unittest tests.test_autox_device_agent tests.test_device_wake_controller \
  tests.test_device_readiness tests.test_boot_wait tests.test_device_diagnostics \
  tests.test_android_control_orientation tests.test_android_control_dry_run \
  tests.test_android_control_foreground_integration tests.test_foreground_guard \
  tests.test_x_hierarchy_capture tests.test_x_search_navigation \
  tests.test_meta_business_suite_attachment tests.test_meta_business_suite_caption \
  tests.test_meta_business_suite_publisher tests.test_live_caption_preflight_runner \
  tests.test_media_indexer tests.test_shizuku_reliability tests.test_autox_mbs_picker -q
```

Result: **431 tests OK**.

JS syntax check:

```sh
node --check autox/socialai_autox_device_agent.js
```

Result: `JS_OK` (exit 0).

### Full forced-dry-run suite

Command:

```sh
PUBLISHING_ENABLED=1 PUBLISHING_DRY_RUN=1 python -m unittest discover -s tests -p 'test_*.py' -q
```

Result: **1769 tests, 3 failures, 1 error, 1 skipped**.

These are the same pre-existing unrelated baseline failures observed before the final rename pass:

- `test_full_automation_e2e.FullAutomationE2ETests` setUpClass: `interrupted capture did not expose resume state`.
- `test_multi_node_hierarchy_capture` — two capture/completeness expectations.
- `test_production_integration_lifecycle.StageContractSmokeTests` — stage-name/resume expectation.

Without forced dry-run, additional `.env`-driven guard tests fail because live config contains `PUBLISHING_ENABLED=1` and `PUBLISHING_DRY_RUN=0`. All migration validation used forced dry-run or probe-only isolation.

---

## Simulated

A safe supervisor probe was run with an isolated temporary state path, heartbeat, lock, and report; no live state file was written.

```sh
python supervisor.py \
  --heartbeat-path <temp>/heartbeat.json \
  --lock-path <temp>/supervisor.lock \
  --state-path <temp>/scheduler_state.json \
  --report-path <temp>/report.json \
  --poll-interval 30 --startup-grace 0 \
  --probe-only --probe-device --dry-run --once
```

Observed:

- `status = STOPPED`
- `cycles_executed = 0`
- `last_would_execute = null`
- `last_readiness = null`
- `active_run_id` not targeted
- copied schedule state byte-identical to live state
- no Publish/Share, reservation, reconciliation, or publication-record mutation.

---

## Verified on actual Android device

Runtime facts:

- AutoX: `org.autojs.autoxjs.v6`, version `6.5.5`, accessibility service bound (`auto.waitFor()` succeeded in every probe).
- Shizuku: `moe.shizuku.privileged.api` remains installed; version previously confirmed as `13.6.0.r1086.2650830c`.
- MBS: `com.facebook.pages.app`, installed/launchable, version `580.0.0.64.106`.

Deployed agent digest:

`94a3891a6e3ac1b623081823361cf3b26963aa0661d859c62d2b0b559536070b`

Read-only device operations all returned `ok=true`:

| Operation | Evidence |
|---|---|
| `device_state` | screen on, network Wi-Fi connected, keyguard unlocked/non-secure, foreground `com.termux` |
| `foreground` | `com.termux/com.termux.app.TermuxActivity` |
| `ui_hierarchy` | 5503-character hierarchy with matching foreground |
| `system_settings` | `accelerometer_rotation=0`, `user_rotation=0` |
| `keyboard_state` | `accepting_text=false`, `active=false`, `visible=false` |
| `resolve_launcher_component` | `org.autojs.autoxjs.v6/org.autojs.autojs.ui.splash.SplashActivity` |
| `package_info` | MBS installed and launchable, version `580.0.0.64.106` |
| `media_query` | exact nonexistent-name query returned zero rows |

Earlier read-only capability probes also confirmed:

- `shell("id", false)` runs as untrusted `uid=10514(u0_a514)`.
- AutoX shell cannot read `settings`, `dumpsys window`, or `cmd package resolve-activity` usefully; Java APIs were used instead.
- `Settings.System.canWrite(context)=false`, so rotation is verified read-only and fails closed if not already portrait.
- `typeof keyevent === "undefined"`; `press()` is a coordinate long-press requiring three arguments.
- Keyboard probe found no focused editable; no text was entered on a live composer.

No live post, live reservation, daily-usage change, publication-record change, reconciliation-history change, or global navigation action was performed.

---

## Verified after Shizuku removal

Not performed. Shizuku remains installed by instruction because Phase 6 is not fully satisfied.

---

## Not tested/still limited

- Actual display wake from sleep and non-secure keyguard dismissal: device was already `Awake`, `mScreenState=ON`, `showing=false`, `secure=false`.
- Actual reboot/autoboot path: Termux:Boot app is not installed; only `~/.termux/boot/socialai-zero-supervisor.sh` was created.
- Background activity start from an unattended background supervisor: untested.
- Focused-editable `set_text` against a real MBS composer: not tested because no live composer/post was opened.
- Publish/scheduler/policy/reservation/reconciliation through the device agent: intentionally impossible; those decisions remain Python-only.
- Legacy `content insert` MediaStore registration remains fail-closed because no AutoX insertion path was implemented; indexing/verification via `termux-media-scan` plus AutoX `media_query` was validated read-only.
- Full suite still has the pre-existing unrelated failures listed above.

---

## Preservation evidence

Durable hashes are unchanged after all implementation, test, and probe activity:

| File | SHA-256 |
|---|---|
| `output/publishing/publishing_records.json` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` |
| `output/publishing/publish_reconciliation_records.json` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` |
| `output/publishing/live_publish_reservation_history.json` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` |
| `output/publishing/live_publish_lifecycle.json` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` |
| `output/publishing/final_publish_reconciliation_summary.json` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` |

Git state: no reset, clean, stash, stage, commit, or push was performed. `git diff --cached --name-only` is empty. Working tree has 24 modified tracked files and 236 untracked paths, including the user's pre-existing unrelated changes.
