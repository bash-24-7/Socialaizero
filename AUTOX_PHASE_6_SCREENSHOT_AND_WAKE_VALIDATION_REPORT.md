# AUTOX Phase 6 Screenshot and Wake Validation Report

Date: 2026-11-30  
Repository: `/data/data/com.termux/files/home/SocialAI-Zero`  
Device: Redmi Note 9S, Android 13, Termux  
Scope: Phase 6 milestone only — screenshot recovery diagnosis/fix attempt and real-device wake validation. **Phase 6 is NOT complete. Shizuku removal NOT started.**

## Safety / preservation confirmation

- **Shizuku kept installed and unchanged**: `moe.shizuku.privileged.api` present; no uninstall/disable/permission revocation/service termination.
- **No live publishing / no reservation / no publication counter change**: no production launcher run; no live MBS publish/share action; supervisor validation was probe-only with isolated temp state and fake scheduler/cycle.
- **Protected durable hashes unchanged** (before and after this milestone):

| File | SHA-256 |
|---|---|
| `output/publishing/publishing_records.json` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` |
| `output/publishing/publish_reconciliation_records.json` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` |
| `output/publishing/live_publish_reservation_history.json` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` |
| `output/publishing/live_publish_lifecycle.json` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` |
| `output/publishing/final_publish_reconciliation_summary.json` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` |

- **No destructive Git operations** performed. Existing unrelated user changes/untracked files were left untouched.

## Task 1 — AutoX screenshot failure diagnosis

### Observed failure
Prior probe reported `capture_screen` returning `SCREENSHOT_FAILED`/no file. Actual-device diagnosis confirmed:

- AutoX 6.5.5 exposes `captureScreen` / `images.captureScreen` and `requestScreenCapture`.
- Calling `requestScreenCapture(false)` can block for user consent and is unsafe for unattended operation; a probe that invoked it did not complete.
- Calling `images.captureScreen()` without an already-granted capture permission fails with:
  - `JavaException: java.lang.SecurityException: No screen capture permission`
- This is an Android/AutoX permission restriction, not a missing file path or bridge encoding bug in the previous probe.

### Implemented fix (bounded, documented behavior)
- `autox/socialai_autox_device_agent.js` `capture_screen`:
  - Removed `requestScreenCapture()` from unattended path (no blocking consent prompt).
  - Uses `images.captureScreen()`/`captureScreen()` only when permission already granted.
  - Returns structured `SCREENSHOT_PERMISSION_REQUIRED` on SecurityException.
  - Validates saved file exists and has minimum size before reporting success.
  - Does not expose screen content in logs.
- `android_control.py` `capture_screen`:
  - Replaced legacy shell screencap+sha256 shared-file path with bounded AutoX `capture_screen` call.
  - Added `ScreenshotCaptureError` with explicit error codes.
  - Added `_validate_captured_screenshot`: file exists, minimum size, PNG decode/verify, format PNG, minimum dimensions.
  - Never reports success without validation. No privileged/undocumented shell fallback.

### Actual-device screenshot test
- Command: `android_control.capture_screen(destination=output/analysis/phase6_screenshot_validation/actual_screen.png)`
- Result: **FAILED (expected under current permission state)**
  - `error_code`: `SCREENSHOT_PERMISSION_REQUIRED`
  - `message`: `Screenshot capture failed: SCREENSHOT_PERMISSION_REQUIRED`
- Foreground/hierarchy evidence captured at same time:
  - Foreground: `com.google.android.inputmethod.latin` / `com.google.android.apps.inputmethod.latin.preference.SettingsActivity` (device was on settings/input screen during probe window)
  - Hierarchy length: 8584 chars (saved to `output/analysis/phase6_screenshot_validation/foreground_hierarchy.xml`)
- Screenshot-content-vs-hierarchy comparison: **Blocked** because capture permission is not granted; no screenshot image was produced, so no false-positive screenshot evidence was recorded.

### Screenshot limitation / blocker
- **Blocker**: AutoX screen-capture permission is not currently granted for unattended capture on this device/session. Until granted through the supported AutoX/Android UI flow, screenshot evidence cannot be produced unattended. The code now fails closed with `SCREENSHOT_PERMISSION_REQUIRED` rather than misreporting success.

## Task 2 — Actual screen wake validation

### Initial state (actual device)
Recorded via AutoX wake controller / device agent / settings probe:

- `probe_transport`: OK, `autox_accessibility`, boot_id `9204fe16-ba00-4028-8d66-091b3544070b`, `screen_on=False`
- `read_display_state`: `awake=False`, `interactive=False`, `wakefulness=Asleep`, `screen_state=OFF`, `display_state=1`, `error_code=DISPLAY_WAKE_TIMEOUT` (state read ok but not awake)
- `read_keyguard`: `showing=False`, `secure=False`, `ok=True`
- Power/rotation settings: `screen_off_timeout=30000`, `accelerometer_rotation=0`, `user_rotation=0`, `stay_on_while_plugged_in=0`

The display was already off/asleep at probe time (not artificially claimed as sleep test from awake state). I triggered wake through the controlled AutoX wake mechanism.

### Wake test result
- `wake()` result: **SUCCESS**
  - `ok=True`, `status=DISPLAY_WAKE_SUCCESS`, `error_code=null`
  - `attempts=1`, `command_sent=true`
  - verified display: `awake=True`, `interactive=True`, `screen_state=ON`, `display_state=2`, boot_id unchanged
- Post wake `read_keyguard`: `showing=False`, `secure=False`
- `ensure_interactive()`: `ok=True`, `status=DISPLAY_ALREADY_INTERACTIVE`, keyguard not showing, no dismissal action needed
- Post settings: `accelerometer_rotation=0`, `user_rotation=0` unchanged
- Foreground after wake was readable by AutoX (`device_state`/foreground probes OK).

### Secure auth / keyguard handling
- No secure authentication was bypassed. The keyguard was not showing and was non-secure/absent in this observation.
- **Not fully validated on this run**: ordinary non-secure keyguard dismissal path and secure-auth-required blocking path were not exercised on an actual locked screen during this milestone because the device was asleep with no showing keyguard. Hermetic tests cover these paths; actual-device locked-keyguard validation remains required.

### Power settings restoration
- No power/rotation settings were changed by the wake controller. Readback before/after shows rotation settings unchanged; wake controller uses AutoX wake/verification and does not emit sleep/power toggle key events.

## Task 3 — Failure reporting improvements

Implemented explicit statuses/errors in `android/device_wake_controller.py` and propagated through `android/device_readiness.py`:

| Condition | Status / Error |
|---|---|
| Display already interactive | `DISPLAY_ALREADY_INTERACTIVE` |
| Display successfully awakened | `DISPLAY_WAKE_SUCCESS` |
| Wake request denied / permission denied / unverified wake command | `WAKE_REQUEST_DENIED` |
| Display wake timed out / not awake after bounded verification | `DISPLAY_WAKE_TIMEOUT` |
| Ordinary non-secure keyguard detected | `ORDINARY_NON_SECURE_KEYGUARD_DETECTED` (and dismiss result states) |
| Secure authentication required | `SECURE_AUTH_REQUIRED` |
| AutoX unavailable | `AUTOX_UNAVAILABLE` |
| Device state unknown / unverifiable | `DEVICE_STATE_UNKNOWN` |

Compatibility aliases retained for existing callers where needed (`ERROR_AUTOX_TIMEOUT`, `ERROR_DISPLAY_NOT_AWAKE`, etc.) mapped to new explicit codes.

`device_readiness.py` now fails closed on interactive/wake check failure before any MBS launch beyond readiness flow; it returns the wake controller error code, preventing publication reservation/submission by upstream gates when readiness is not ok.

## Task 4 — Tests run

| Test | Type | Result |
|---|---|---:|
| `tests/test_capture_screen.py` (new) | Unit/hermetic | **5 OK** |
| `tests/test_device_wake_controller.py` | Unit/hermetic | **12 OK** (included in combined run) |
| `tests/test_device_readiness.py` | Unit/hermetic | **9 OK** (included) |
| `tests/test_supervisor.py` | Unit/hermetic | **19 OK** (included) |
| `tests/test_boot_wait.py` | Unit/hermetic | **3 OK** (included) |
| `tests/test_autox_device_agent.py` | Unit/hermetic | **11 OK** (included) |
| Combined command: `python -m unittest tests.test_capture_screen tests.test_device_wake_controller tests.test_device_readiness tests.test_supervisor tests.test_boot_wait` | Hermetic | **51 OK** |
| Extended combined including `tests.test_autox_device_agent` earlier | Hermetic | **59 OK** |
| Actual-device screenshot test (`android_control.capture_screen`) | Actual device | **Blocked/Fail-closed**: `SCREENSHOT_PERMISSION_REQUIRED` |
| Actual-device screen-off/wake test | Actual device | **Pass**: asleep -> `DISPLAY_WAKE_SUCCESS`, interactive verified, settings unchanged |
| Supervisor probe-only isolated temp-state test | Simulated/hermetic isolation | **Pass**: `WOULD_EXECUTE`, 0 cycle calls, STOPPED |

Not run: live MBS publication, full 1769-suite, Phase D no-submission composer workflow, background-launch unattended due-run test, actual reboot.

## Files changed in this milestone

- `autox/device_agent.py` — deploy-on-execute stale-script fix; `media_insert`/`media_delete` wrappers and allowlist.
- `autox/socialai_autox_device_agent.js` — wake verification details, `boot_id`/`display_state`; bounded `media_insert`/`media_delete`; screenshot capture made non-blocking and permission-aware with structured errors.
- `android_control.py` — bounded AutoX screenshot capture with strict validation and `ScreenshotCaptureError`.
- `android/device_wake_controller.py` — explicit wake/readiness status/error taxonomy; boot/display metadata.
- `android/device_readiness.py` — explicit error aliases/mapping; fail-closed on wake/readiness errors.
- `android/boot_wait.py` — boot_id in wait result; Path import fix.
- `termux_boot_socialai_zero.sh` and `~/.termux/boot/socialai-zero-supervisor.sh` — idempotent boot metadata/status recording, same-boot reentry protection, no catch-up/direct publish.
- `tests/test_boot_wait.py` — updated for AutoX transport contract.
- `tests/test_device_wake_controller.py` — updated for explicit status taxonomy.
- `tests/test_capture_screen.py` — new hermetic screenshot validation tests.

## Limitations / exact remaining blockers

1. **AutoX screen-capture permission not granted**: actual screenshot capture fails closed with `SCREENSHOT_PERMISSION_REQUIRED`. This blocks Phase D screenshot evidence and visual MBS composer validation until granted via supported AutoX/Android flow.
2. **Real-sleep wake validated from observed asleep state; keyguard dismissal not exercised on-device**: wake succeeded from asleep screen, but no ordinary non-secure keyguard was showing and no secure keyguard challenge was present. Actual-device non-secure dismiss and secure-auth-required block still need controlled validation.
3. **Phase B background launch / unattended due-run**: not validated. Android background activity-start restrictions and structured Termux-visible due-run execution need a documented mechanism and isolated probe.
4. **Phase C Termux:Boot / actual reboot**: Termux:Boot package not installed (`com.termux.boot` missing). Boot script/metadata improved, but actual reboot/autoboot recovery cannot be claimed.
5. **Phase D MBS no-submission validation**: incomplete. Need screenshot permission, foreground/composer/hierarchy/screenshot parity, `ACTION_SET_TEXT` readback in non-submitted field, image attachment workflow, dialog detection, safe exit without Publish/Share.
6. **Phase E MediaStore integration**: primitive insert/delete probe passed, but `media_indexer.py`/end-to-end MBS gallery visibility workflow not fully integrated/validated per acceptance criteria.
7. **Phase F report/integration/regression**: full required test order and `AUTOX_PHASE_6_UNATTENDED_DEVICE_AUTOMATION_REPORT.md` still pending after remaining Phase 6 criteria are met.

## Recommendation / next milestone

Do **not** remove Shizuku. Next milestone should: grant/confirm AutoX screen-capture permission through supported UI, re-run actual screenshot+hierarchy comparison, perform controlled ordinary non-secure keyguard validation if possible, then implement/validate background launch, Termux:Boot actual reboot (if package installed), and complete MBS no-submission + MediaStore integration before Phase F final report.