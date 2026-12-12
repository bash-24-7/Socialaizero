# AutoX Migration Phase 1 — Shizuku/rish Dependency Inventory

Date: 2026-11-30  
Repository: `~/SocialAI-Zero`  
Device: Redmi Note 9S, Android 13, MIUI  
Status: **Phase 1 audit only. No migration implementation, Shizuku removal, or destructive Git operation performed.**

This inventory was compiled before making further implementation changes. The repository already contained pre-existing tracked modifications and untracked runtime/report files from earlier work; all were preserved. Shizuku and rish remain installed and available.

---

## 1. Device-confirmed facts

These were verified on the actual device with read-only/probe-safe commands while Shizuku remained installed.

| Item | Verified value |
|---|---|
| AutoX package | `org.autojs.autoxjs.v6` |
| AutoX version | `6.5.5` (`versionCode=655`) |
| AutoX accessibility service | `org.autojs.autoxjs.v6/com.stardust.autojs.core.accessibility.AccessibilityService` |
| Accessibility state | Enabled and bound; `dumpsys accessibility` shows `Autox.js v6` in bound services |
| AutoX exported launch activities | `org.autojs.autoxjs.v6/org.autojs.autojs.external.open.RunIntentActivity`, `EditIntentActivity`, `ImportIntentActivity` |
| Observed intent actions | Standard `android.intent.action.VIEW` and `android.intent.action.EDIT`; no custom result broadcast action observed |
| Installed AutoX scripts | `/sdcard/Download/socialai_autox_picker.js`, `socialai_autox_set_clipboard.js`, `socialai_autox_read_clipboard.js` match repository copies byte-for-byte |
| Termux `am` | `/data/data/com.termux/files/usr/bin/am`, termux-am `0.8.1` |
| Direct Termux → AutoX invocation | `am start -n org.autojs.autoxjs.v6/org.autojs.autojs.external.open.RunIntentActivity -d file:///sdcard/Download/socialai_autox_api_probe.js -t text/javascript` succeeded without rish and updated the result file |
| AutoX result channel actually used | Shared JSON files under `/sdcard/Download/` and `/sdcard/Download/socialai_autox_bridge/`; no HTTP/socket/broadcast result channel found |
| Device-confirmed AutoX API probe result | `/sdcard/Download/socialai_autox_api_probe2.json` reports each of the following as `function`: `auto.waitFor`, `app.launch`, `click`, `swipe`, `text`, `desc`, `className`, `selector.find`, `selector.findOnce`, `selector.waitFor`, `requestScreenCapture`, `captureScreen`, `images.save`, `currentActivity`, `currentPackage`, `files.read`, `files.write`, `files.ensureDir`, `sleep` |
| Shizuku package | `moe.shizuku.privileged.api` |
| Shizuku version | `13.6.0.r1086.2650830c` |
| Shizuku status | Installed; not disabled or removed |

### Actual AutoX supported interfaces used by existing code

The following are already exercised by repository scripts and are supported by the installed AutoX version:

- Accessibility readiness: `auto.waitFor()`
- App launch: `app.launch(package)`
- UI selectors: `className(...).find()`, `text(...)`, `desc(...)`
- Node reads: `text`, `desc`, `className`, `id`, `bounds`, `clickable`, `scrollable`
- Input: `click(x, y)`, `swipe(...)`
- Screen capture: `requestScreenCapture(false)`, `captureScreen()`, `images.save(...)`
- Foreground/activity reads: `currentPackage()`, `currentActivity()`
- Files: `files.read`, `files.write`, `files.ensureDir`, `files.exists`
- Timing: `sleep(...)`
- Java/Android clipboard from AutoX scripts: `context.getSystemService(CLIPBOARD_SERVICE)`, `ClipData.newPlainText(...)`

Unsupported/unverified assumptions must not be introduced. No undocumented custom AutoX broadcast action is available from the installed package manifest.

---

## 2. Central Shizuku/rish transport

### `android_control.py` — production-critical

Central dependency:

- `RISH = Path.home() / "bin" / "rish"` at line 23.
- `_RISH_LOCK` serializes in-process rish calls at lines 28–33.
- Shizuku error taxonomy at lines 72–126.
- `_invoke_rish()` executes `[rish, "-c", command]` at lines 236–284.
- `_run_rish()` validates and dispatches commands at lines 287–300.
- `_run_rish_read_only()` retries only transport-unavailable/timeout errors at lines 303–324.

Elevated/currently-rish command strings in `android_control.py`:

| Lines | Command / operation |
|---:|---|
| 333–369 | `screencap -p`, SHA-256 validation, screenshot copy |
| 386–435 | `_guarded_input()`, `input tap`, `settings get system` |
| 468 | `wm user-rotation lock 0` |
| 494–497 | `settings put system accelerometer_rotation 0`, `settings put system user_rotation 0` |
| 539–544 | `cmd package resolve-activity --brief ...` |
| 589 | `am start -W -n {component}` |
| 686–716 | `uiautomator dump`, digest-backed hierarchy read |
| 762–764 | `input swipe ...` |
| 978–983 | show-more expansion tap and `screencap -p` |
| 1255–1258 | X search via `am start -a VIEW -d https://x.com/search...` |
| 1369–1370 | `input tap` for Latest tab |
| 1435–1436, 1478–1479, 1498–1499 | `input swipe` for X scrolling/swiping |

### `foreground_guard.py` — production-critical

- Uses `_run_rish_read_only()` for `dumpsys window windows` and `dumpsys activity activities` (lines 51–68, 138–152).
- Uses `_run_rish()` to dispatch exactly one validated input command (lines 226–303).
- `ensure_foreground_app()` may launch one app through `android_control.launch_app()` (lines 306–335).

---

## 3. Wake, readiness, boot, and diagnostics dependencies

### `android/device_wake_controller.py` — production-critical

Shizuku-dependent operations:

- `_default_runner()` uses `android_control._run_rish` (lines 102–105).
- `probe_shizuku()` checks `~/bin/rish`, runs `echo socialai-rish-probe`, and requires exact marker (lines 156–182).
- Display state: `dumpsys power`, `dumpsys display` (lines 199–205).
- Wake: `input keyevent KEYCODE_WAKEUP` (line 62); only sent when display verification says asleep.
- Keyguard: `dumpsys window` parsing (lines 293–296).
- Non-secure dismissal: `wm dismiss-keyguard` only when `secure is False` (lines 318–387).
- Timeout: `settings get/put system screen_off_timeout` (lines 433–451, 482–545).
- Forbidden denylist: `KEYCODE_SLEEP`, `KEYCODE_POWER`, `input keyevent 26` (line 64).

### `android/device_readiness.py` — production-critical

- Default AutoX detector delegates to `publishing.autox_mbs_picker.detect_environment()` (lines 50–55).
- MBS package check uses `pm list packages`, `resolve_launcher_component()`, and rish (lines 58–94).
- Foreground reader uses `get_foreground_activity()` → `dumpsys window` (lines 104–107).
- Hierarchy reader uses `android_control.capture_ui_hierarchy()` (lines 110–113).
- Network check uses `settings get global airplane_mode_on` and `dumpsys connectivity` (lines 116–142).
- `prepare()` calls Shizuku probe, wake/readiness, network, AutoX, MBS launch, foreground, hierarchy, and identity checks (lines 233–349).

### `android/boot_wait.py` — production-critical

- `wait_for_shizuku()` performs bounded attempts/delay (lines 18–52).
- CLI probes via `DeviceWakeController().probe_shizuku` (lines 55–71).

### `android/device_diagnostics.py` — diagnostic-only

- Defaults to `DeviceWakeController().probe_shizuku` (lines 109–112).
- Reports whitelisted Shizuku state only: `ok`, `error_code`, `rish_path_present`, `transport` (lines 133–136).

### Boot/launch scripts — production-critical

- `termux_boot_socialai_zero.sh` waits for Shizuku with `python -m android.boot_wait`; if unavailable, writes `BOOT_BLOCKED`/`SHIZUKU_UNAVAILABLE` and does not start the supervisor (lines 20–33).
- `termux_supervisor_launch.sh` takes a CPU wake lock via `termux-wake-lock`, starts `python supervisor.py "$@"`, forwards `TERM`/`INT`, and releases the wake lock. This is not Shizuku/rish.

---

## 4. Supervisor call chain

`supervisor.py` is production-critical and is the only persistent scheduler/watchdog.

```text
termux_boot_socialai_zero.sh
  -> android.boot_wait._cli
  -> DeviceWakeController.probe_shizuku
  -> android_control._run_rish("echo socialai-rish-probe")

supervisor.main
  -> Supervisor.start
  -> Supervisor._ensure_device_gate
  -> DeviceReadinessGate.restore_orphaned_timeout
  -> DeviceWakeController.restore_orphaned_timeout
  -> android_control._run_rish("settings ...")

supervisor.Supervisor.poll
  -> DeviceReadinessGate.prepare
     -> DeviceWakeController.probe_shizuku
     -> DeviceWakeController.ensure_interactive
        -> input keyevent KEYCODE_WAKEUP
        -> wm dismiss-keyguard only for non-secure keyguard
        -> dumpsys power/display/window
     -> pm list packages / cmd package resolve-activity
     -> settings get global airplane_mode_on / dumpsys connectivity
     -> AutoX detect_environment
     -> MBS launch via android_control.launch_app
     -> dumpsys window / capture_ui_hierarchy / identity checks
  -> production_orchestrator.run_scheduled_cycle(run_id=...)
  -> gate.restore() in finally
```

Critical supervisor safeguards to preserve:

- Single-instance `flock` at lines 290–308; second instance returns `ALREADY_RUNNING` at lines 342–347.
- No catch-up: only `startup_at < scheduled_at <= now` is eligible (lines 448–455).
- Startup grace and cooldown at lines 430–440.
- Exact `run_id` passed to orchestrator at lines 536–544.
- In-process workflow lock at lines 481–483; no overlapping wake/UI workflow.
- Readiness failures produce bounded deferral and no cycle invocation (lines 497–520).
- Uncertain cycle results are never replayed (lines 67–73, 414–421, 456–458, 554–557).
- Whitelisted heartbeat/report payloads (lines 75–84, 607–611).
- `finally` restores device state and clears `workflow_active` (lines 566–574).

---

## 5. Orchestrator, scheduler, and publishing dependency chain

### `production_orchestrator.py` — production-critical

- `run_scheduled_cycle()` at lines 1862–1877 delegates to `_run_scheduled_cycle_impl`.
- Scheduler activation report wrapper defaults `scheduler_activated: false` (lines 1850–1859).
- Policy authorization required at lines 1884–1889.
- Scheduler activation/reconciliation gate at lines 1894–1935.
- Exact `run_id` targeting at lines 1954–1964; non-due target returns `RUN_NOT_DUE`.
- Claim uses a process claim token at lines 1965–1967.
- Publish stage gates at lines 1444–1591.
- Verification and proof-gated reservation release at lines 1594–1728.

### Shizuku-dependent downstream stages

- Discovery: `automation_runner.py` → `x_collection.py` → `android_control` capture/scroll/tap/hierarchy helpers.
- X touch/search: `android_control.open_x_search`, `select_latest_tab`, `scroll_x_results`, `tap_at_coordinates`.
- Media export: `media_indexer.index_and_verify()` uses local `termux-media-scan` plus rish `content query`.
- MBS attach: `publishing/meta_business_suite_attachment.py` uses `dumpsys window`, `screencap`, `input tap`.
- MBS caption: `publishing/meta_business_suite_caption.py` launches the AutoX clipboard bridge through rish and uses `input keycombination 113 29`, `input keyevent 279`.
- MBS publisher: `publishing/meta_business_suite_publisher.py` uses `dumpsys input_method`, `input keyevent 4`, `input swipe`, and attachment taps.
- Content-section verification: `publishing/mbs_content_verification.py` uses `android_control.swipe_screen(...)`.
- Live caption preflight: `live_caption_preflight_runner.py` uses `dumpsys input_method`, `input keyevent 4`, `input swipe`.

### Not Shizuku-dependent

- `termux-media-scan` is a local Termux binary and must not be deleted.
- Policy, scheduler, dry-run guard, reconciliation, reservation, identity, content verification, and records-store modules are adapter-agnostic.

---

## 6. Existing AutoX integration inventory

### Repository AutoX scripts

| File | Role |
|---|---|
| `autox/probe_api.js` | Generic capability inventory |
| `autox/socialai_autox_api_probe.js` | Writes device-backed API probe JSON |
| `autox/socialai_autox_nodes_probe.js` | Accessibility node probe |
| `autox/socialai_autox_picker.js` | Bounded MBS image attachment executor |
| `autox/socialai_autox_read_clipboard.js` | Reads clipboard to result JSON |
| `autox/socialai_autox_set_clipboard.js` | Sets clipboard from Python-owned payload |

### Python AutoX integrations

| File | Role |
|---|---|
| `publishing/autox_mbs_picker.py` | AutoX environment detection, bridge launch, control/result protocol, fail-closed result validation |
| `publishing/autox_attachment_flow.py` | Python-owned phase sequencer; never captions or publishes |
| `publishing/autox_visual_identity.py` | Device-free visual matcher for album/thumbnail/preview evidence |
| `autox_attachment_runner.py` | Attachment-only verification runner; no publish, no scheduler state |
| `publishing/meta_business_suite_caption.py` | AutoX clipboard bridge invocation and pasted-caption verification |
| `publishing/meta_business_suite_publisher.py` | Opt-in AutoX attachment seam at lines 1393–1407 and 1880–1914 |
| `android/device_readiness.py` | Consumes AutoX detector/API probe |
| `android/device_diagnostics.py` | Safe AutoX diagnostics |

### Existing bridge protocol

- Root: `/sdcard/Download/socialai_autox_bridge`
- Request JSON, result JSON, and control JSON.
- Python writes request and control files; AutoX polls control and writes result/staging files.
- Python `wait_for_result()` rejects stale/future and mismatched `request_id` results.
- Python `validate_result()` forbids AutoX from claiming caption verification, final preflight, or publish.
- `FINAL` from the picker is only a completion signal; the independent handoff gate in `autox_attachment_flow.py` is authoritative.

### Existing AutoX-covered MBS operations

- Accessibility readiness.
- MBS launch.
- Composer navigation.
- Photo/video picker opening.
- Accessibility node observation.
- Bounded taps and swipes for album dropdown, album selection, thumbnails, Done, and preview.
- AutoX screenshots.
- Foreground hold until Python `handoff_release`.
- Clipboard set/read.

---

## 7. Elevated Android commands inventory by category

| Category | Commands currently used through rish | Current owner |
|---|---|---|
| Input | `input tap`, `input swipe`, `input keyevent`, `input keycombination` | `android_control.py`, `foreground_guard.py`, publisher/caption modules, wake controller |
| Display/system settings | `settings get/put system ...`, `settings get global airplane_mode_on`, `wm user-rotation lock 0`, `wm dismiss-keyguard` | wake controller, orientation helpers, readiness |
| Screen/hierarchy | `screencap -p`, `uiautomator dump`, `cat`, `sha256sum` | `android_control.py`, AutoX picker bridge |
| Foreground/package | `dumpsys window`, `dumpsys activity activities`, `dumpsys accessibility`, `dumpsys power`, `dumpsys display`, `dumpsys connectivity`, `dumpsys input_method`, `pm list packages`, `cmd package resolve-activity` | readiness, foreground guard, AutoX detector, publisher |
| App process | `am start`, `am start -W`, `am force-stop` | launcher helpers, AutoX bridge |
| MediaStore | `content query`, `content insert` | `media_indexer.py`, `autox_mbs_picker.py` |

Explicitly searched and not found in production Python/sh:

- `adb shell`
- `su`, `sudo`
- `appops`
- `service call`
- `deviceidle`
- active `monkey` usage (only stale documentation references)

---

## 8. Test inventory relevant to replacement

Test-only Shizuku/rish coverage includes:

- `tests/test_shizuku_reliability.py`
- `tests/test_android_control_orientation.py`
- `tests/test_android_control_dry_run.py`
- `tests/test_android_control_foreground_integration.py`
- `tests/test_device_wake_controller.py`
- `tests/test_device_readiness.py`
- `tests/test_boot_wait.py`
- `tests/test_device_diagnostics.py`
- `tests/test_foreground_guard.py`
- `tests/test_autox_mbs_picker.py`
- `tests/test_autox_handoff_lifecycle.py`
- `tests/test_meta_business_suite_attachment.py`
- `tests/test_meta_business_suite_caption.py`
- `tests/test_meta_business_suite_publisher.py`
- `tests/test_live_caption_preflight_runner.py`
- `tests/test_x_hierarchy_capture.py`
- `tests/test_x_search_navigation.py`
- `tests/test_x_collection_session.py`
- `tests/test_x_post_scroll_reverification.py`
- `tests/test_x_search_provenance.py`
- `tests/test_x_session_flow.py`
- `tests/test_supervisor.py`
- `tests/test_production_orchestrator.py`

AutoX-specific hermetic tests:

- `tests/test_autox_picker_script.py`
- `tests/test_autox_mbs_picker.py`
- `tests/test_autox_attachment_flow.py`
- `tests/test_autox_handoff_lifecycle.py`
- `tests/test_autox_visual_identity.py`

Existing preserved on-device evidence includes a successful attachment-only AutoX handoff at `output/evidence/autox_handoff/live_attachment_only_fixed_1795849734/` and a failed handoff that stopped before caption entry. These prove attachment-only behavior, not Shizuku-free full production operation.

---

## 9. Production safeguards baseline

| Property | Current baseline |
|---|---|
| Policy schema/version | v2 |
| Policy fingerprint | `ef9a831a5443834c77fd25f2df3f2da8d200b1963e7afb861c5fd4b79f578ed9` |
| Migration ID | `policy_migration_8081c0b6eee2a02d` |
| Sessions | `sg`, `lon`, `nyc`, all 09:00 local |
| Daily combined FB+IG limit | 3 |
| Authorized Facebook destination | `Randomly Wired` |
| Authorized Instagram destination | `wiredrandomly` |
| Scheduler activation | `allowed: true`, activated at `2026-11-29T07:03:59.527897+00:00` |
| Supervisor | stopped; `cycles_executed = 0` |
| Active scheduler run | `active_run_id = null` |
| Active publish reservation | absent |
| Publish flags | live config `PUBLISHING_ENABLED=1`, `PUBLISHING_DRY_RUN=0`; all migration tests must force dry-run |

Durable publication hashes that must remain unchanged during testing:

| File | SHA-256 |
|---|---|
| `output/publishing/publishing_records.json` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` |
| `output/publishing/publish_reconciliation_records.json` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` |
| `output/publishing/live_publish_reservation_history.json` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` |
| `output/publishing/live_publish_lifecycle.json` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` |
| `output/publishing/final_publish_reconciliation_summary.json` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` |

---

## 10. Phase 1 conclusion and open migration risks

The AutoX-specific surface is already bounded: Python owns all publish authorization, identity, evidence, reconciliation, reservation, scheduler, and policy decisions; AutoX owns bounded UI steps and clipboard setting. The following rish-dependent areas must be migrated or explicitly documented before Shizuku removal:

1. **Supervisor wake/readiness gate** currently requires Shizuku probe, `dumpsys` display/keyguard/network checks, `input keyevent KEYCODE_WAKEUP`, `wm dismiss-keyguard`, and `settings` timeout handling.
2. **Background activity start** — direct `am start` from foreground Termux worked, but Android 13 background-start behavior for an unattended background supervisor remains to be tested.
3. **Display wake without Shizuku** — a legitimate AutoX/Android mechanism must be verified on device; no assumption is allowed.
4. **Foreground/activity identity** currently uses `dumpsys window`; AutoX `currentPackage()`/`currentActivity()` must be validated as authoritative enough or supplemented by hierarchy evidence.
5. **Hierarchy/screenshot capture** currently uses `uiautomator dump` and `screencap`; AutoX node access and `captureScreen()` are candidates but need parity tests.
6. **MediaProjection consent** still uses `uiautomator dump` plus `input tap` outside AutoX.
7. **MediaStore query/insert** uses `content query`/`content insert`; a non-rish path must be validated without weakening image-identity gates.
8. **Input/keyevent/swipe** used by X discovery, MBS caption, publisher, verification, and Content-section refresh must be replaced with AutoX actions or another legitimate non-root mechanism.
9. **Boot wait** currently waits for Shizuku; it must become an AutoX/accessibility readiness wait.
10. **Script deployment** is assumed, not implemented: Python expects AutoX scripts already copied to `/sdcard/Download/`.

Acceptance for Shizuku removal is **not met**. Shizuku remains installed and must not be removed until every gate in Phase 6 passes.
