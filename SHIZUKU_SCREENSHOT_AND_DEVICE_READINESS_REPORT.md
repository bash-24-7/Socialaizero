# Shizuku Screenshot and Device Readiness Report

Date: 2026-12-01 (system)  
Repository: `/data/data/com.termux/files/home/SocialAI-Zero`  
Mode: bounded read-only device validation. **No live publishing, no composer, no Publish/Share, no production supervisor start, no scheduler recovery/state mutation, no publication-record/daily-counter mutation, no APK/system-permission/device-configuration changes, no AutoX screenshot-permission route.**

Final `SHIZUKU_SCREENSHOT_VALIDATED` value: **True**  
Reason: an actual Shizuku/rish `screencap` PNG passed every validation step below on this device, and the existing Python `android_control.capture_screen()` integration subsequently passed with cleanup. Per-call transport/digest/PNG validation remains fail-closed.

## 1. Rish / Shizuku transport

Passed:

- `$HOME/bin/rish -c "echo __RISH_OK__"` -> stdout `__RISH_OK__`, **exit code 0**.
- `$HOME/bin/rish` exists and is executable: mode `-rwx------`, owner `u0_a525`, path `/data/data/com.termux/files/home/bin/rish`. No rish modification.
- `rish -c "pm list packages moe.shizuku.privileged.api && echo ..."` succeeds after restart; `pm list packages moe.shizuku.privileged.api` returns `package:moe.shizuku.privileged.api`.
- `DeviceWakeController.probe_shizuku()` passed:
  - `ok=true`
  - `rish_path_present=true`
  - `rish_executable=true`
  - `package_installed=true`
  - `service_available=true`
  - `authorized=true`
  - `marker_verified=true`
- Final `DeviceWakeController.probe_transport()` passed for both transports:
  - `transport=hybrid_shizuku_autox`
  - `ok=true`, `error_code=null`
  - `shizuku.ok=true`
  - `autox.ok=true`, `autox_available=true`
  - `screen_on=true`
  - `marker_verified=true`, `authorized=true`, `service_available=true`
- Shizuku transport rechecked **after** screenshot capture and cleanup: `__RISH_OK__`, rc 0; `probe_transport().ok=true`.
- Transport rechecked again after MBS launch/return-to-Termux: `probe_transport().ok=true`, `shizuku.ok=true`, `autox.ok=true`.

Notes / observed transient:

- One early `probe_transport()` call immediately after manual capture returned `ok=false`, `error_code=AUTOX_RESULT_REJECTED`, `autox.ok=false`, while `shizuku.ok=true`. A subsequent direct `device_state` check and repeated `probe_transport()` calls passed. Final status is pass; transient failure recorded honestly.
- Direct `AutoXDeviceAgent.execute("capability_probe")` returned `AUTOX_OPERATION_FORBIDDEN`, but this is not accessibility loss and was not used as screenshot evidence. Persisted `autox.load_capability_probe()` + `verify_capability_probe()` passed `ok=true`, and `device_state` passed.

## 2. Bounded display and keyguard inspection

Passed (read-only):

- `dumpsys power`: `mWakefulness=Awake`, `mHoldingDisplaySuspendBlocker=true`.
- `dumpsys display`: `Display State=ON`, `mScreenState=ON`, `mPendingState=ON`, `mActualState=ON`, `mState=ON`.
- `dumpsys window`: `mCurrentFocus=Window{... com.termux/com.termux.app.TermuxActivity}`, `mFocusedApp=... com.termux/.app.TermuxActivity` before MBS test.
- Keyguard via `DeviceWakeController.ensure_interactive()`:
  - `keyguard.ok=true`
  - `status=KEYGUARD_NOT_SHOWING`
  - `showing=false`
  - `secure=false`
  - `dismissed=false`
- AutoX `device_state` keyguard:
  - `locked=false`, `secure=false`, `available=true`.
- `ensure_interactive()`:
  - `ok=true`, `status=DISPLAY_ALREADY_INTERACTIVE`, `error_code=null`
  - `wake.command_sent=false`, `attempts=0`
  - `wake.ok=true`, `wakefulness=Awake`, `screen_state=ON`, `interactive=true`, `awake=true`, `display_state=2`.
- No keyguard dismissal invoked. **Secure-keyguard branch remains untested** on a secure locked device; only non-secure `KEYGUARD_NOT_SHOWING` observed.

## 3. Temporary screenshot capture through Shizuku + `screencap`

Passed.

### 3.1 Bounded manual rish + `screencap` test

- Transport: existing `$HOME/bin/rish`.
- Command shape: `screencap -p /sdcard/socialai_screenshot_readiness_probe.png && sha256sum /sdcard/socialai_screenshot_readiness_probe.png`.
- Command exit status: **0**, stderr empty.
- `sha256sum` output matches downloaded PNG bytes: `65bbbf8edac161c223cff14f3cb131f74dd6254875648bc21bd4752e5cffeb53`.
- Temporary device file removed: `/sdcard/socialai_screenshot_readiness_probe.png`.
- Temporary local copy removed.
- **PNG signature:** `89 50 4E 47 0D 0A 1A 0A` (`89504e470d0a1a0a`).
- **Nonzero file size:** 239,912 bytes in manual test.
- **Image decoding:** PIL `Image.open(...).verify()` passed.
- **Actual image dimensions:** **1080 x 2400**.
- **Format:** PNG; **mode:** RGBA.
- No production screenshot file was overwritten in this manual test.

### 3.2 Existing Python integration `android_control.capture_screen()`

- Existing command retained exactly: `screencap -p /sdcard/socialai_zero_capture.png && sha256sum /sdcard/socialai_zero_capture.png`.
- `_is_privileged_command(...)=true`; `_invoke_device_command` routes `screencap` through Shizuku/rish (not AutoX screenshot permission).
- `SHIZUKU_SCREENSHOT_VALIDATED` changed from `False` to **True** only after real PNG validation evidence.
- Called `android_control.capture_screen(destination=<tempdir>/readiness_screenshot.png, timeout=45)`.
- Result printed: `Screenshot captured successfully. Resolution: (1080, 2400). Format: PNG`.
- Returned temp target exists.
- **PNG signature:** `89504e470d0a1a0a`.
- **Nonzero size:** 242,469 bytes.
- `_validate_captured_screenshot()` passed:
  - `ok=true`
  - `format=PNG`
  - `mode=RGBA`
  - `width=1080`, `height=2400`
  - `size_bytes=242469`.
- Existing digest check passed: captured device sha256 equals bytes read back from `SHARED_SCREENSHOT`.
- Existing fail-closed validation retained (transport classification, `SCREENSHOT_TRANSPORT_BLOCKED` when `SHIZUKU_SCREENSHOT_VALIDATED=False`, digest requirement, `_validate_captured_screenshot`, `.png`, min size 128, PIL verify, PNG, min 100x100).
- **Cleanup:** temp output directory removed; `/sdcard/socialai_zero_capture.png` removed; only my temporary diagnostic screenshots removed. No unrelated `socialai_*` production artifacts removed.

## 4. `ensure_interactive()` without changing rotation/timeout/power

Passed.

Before/after `DeviceWakeController.ensure_interactive()` snapshot read-only:

| Setting | Before | After | Changed? |
|---|---|---|---|
| `screen_off_timeout` | `1800000` | `1800000` | No |
| `accelerometer_rotation` | `0` | `0` | No |
| `user_rotation` | `0` | `0` | No |
| `mWakefulness` | `mWakefulness=Awake` | `mWakefulness=Awake` | No |

- `command_sent=false`; `DISPLAY_ALREADY_INTERACTIVE`.
- No `settings put`, no power command, no rotation command, no `wm dismiss-keyguard`, no screen-timeout restoration needed in this already-awake case.
- `hold_display_on()` was not used for this test, so no timeout write path was triggered.
- `ensure_interactive()` itself does not change rotation/timeout/power in observed evidence.

## 5. AutoX accessibility verification

Passed:

- AutoX package `org.autojs.autoxjs.v6` installed.
- `settings get secure enabled_accessibility_services` contains `org.autojs.autoxjs.v6/com.stardust.autojs.core.accessibility.AccessibilityService`.
- `settings get secure accessibility_enabled=1`.
- `AutoXDeviceAgent.execute("device_state")` -> `ok=true`, `error_code=null`, `screen_on=true`, `keyguard={locked=false,secure=false,available=true}`, `network.connected=true`.
- `AutoXDeviceAgent.execute("foreground")` -> `ok=true`.
- `AutoXDeviceAgent.execute("ui_hierarchy")` -> `ok=true`, hierarchy XML non-empty.
- Persisted capability probe verifies `ok=true`, supported APIs present; no rejected AutoX screenshot route invoked.
- `probe_transport().autox_available=true`, `autox.ok=true`.

## 6. Harmless MBS foreground + hierarchy test

Passed. No composer, no Publish/Share.

- Launch package: `com.facebook.pages.app`.
- `AutoXDeviceAgent.launch_app("com.facebook.pages.app")` -> `ok=true`.
- Foreground after launch:
  - package `com.facebook.pages.app`
  - activity `com.facebook.pages.bizapp_di.root.activity.BizAppRootActivity`.
- Accessibility hierarchy capture: `ui_hierarchy.ok=true`, `error_code=null`, non-empty XML (`xml_len=25345` in run).
- Composer markers not found in captured hierarchy: `BizComposerEditActivity`, `BizComposerSettingActivity`, `biz_composer` absent.
- **No composer opened; no tap; no caption entry; no Publish/Share; no publication.**
- The hierarchy may contain labels; no claim is made that labels were invoked.

## 7. Return safely to Termux

Passed:

- `AutoXDeviceAgent.launch_app("com.termux")` -> `ok=true`.
- Final `execute("foreground")` -> `com.termux`, `com.termux.app.TermuxActivity`.
- `probe_transport()` after return -> `ok=true`, `shizuku.ok=true`, `autox.ok=true`, foreground Termux not required for transport but observed separately.

## 8. Checks passed / failed / untested

### Passed

- rish exit code 0, `__RISH_OK__`.
- Shizuku package/service/auth/marker.
- bounded read-only display/keyguard inspection.
- temporary `screencap` capture rc 0.
- PNG signature, nonzero size, PIL decode, PNG format, actual 1080x2400 dimensions.
- readable by `android_control._validate_captured_screenshot`.
- readable by `android_control.capture_screen`.
- digest match, cleanup, transport recheck after capture.
- `DeviceWakeController.probe_transport()` both transports.
- `ensure_interactive()`, no rotation/timeout/power changes in observed case.
- AutoX accessibility enabled/bound + `device_state` + hierarchy.
- harmless MBS launch, foreground, hierarchy, no composer/publish/share.
- safe return to Termux.
- `SHIZUKU_SCREENSHOT_VALIDATED=True` actual-device condition.
- focused tests: `tests.test_capture_screen` 6 OK; combined `tests.test_capture_screen test_shizuku_rish_transport test_shizuku_reliability test_android_control_orientation test_device_wake_controller` 92 OK.

### Failed / observed negative evidence

- Transient `AUTOX_RESULT_REJECTED` on one early `probe_transport()`; subsequent rechecks passed. Not hidden.
- Direct `execute("capability_probe")` -> `AUTOX_OPERATION_FORBIDDEN`; not used; persisted verified probe + `device_state` used. Not a screenshot route.
- `test_capture_screen_blocked_until_operator_validation` needed explicit `SHIZUKU_SCREENSHOT_VALIDATED=False` mock after production default became true; assertion unchanged; test then passed.
- Prior unrelated focused E2E issues in earlier reports not re-litigated here; no production changes made for them in this task.

### Untested / not verified in this task

- **Secure-keyguard branch** (PIN/pattern/password/biometric) untested. Observed keyguard non-secure only.
- **App restart recovery** untested.
- **Reboot recovery** untested.
- **Off-to-on wake** (screen initially OFF) not tested; display was already ON.
- **`hold_display_on()` timeout-write path** not invoked; no power/timeout changes tested because already awake. Existing code/test suite not used to claim device proof here.
- **Production scheduler recovery / overdue sessions** not tested or mutated here.
- No live publishing / MBS composer / Publish/Share.
- MBS picker MediaStore visibility not tested in this task.

## 9. Production safety / protected hashes

No production records, scheduler state, policy, publishing reservation, reconciliation, lifecycle, daily counter, APK, permission, accessibility setting, protected file, or system setting mutated. No `termux_supervisor_launch.sh`; no `supervisor.py`; no `recover_missed` on production state; no scheduler recovery.

Scheduler check (read-only): `output/analysis/automation_scheduler_state.json` sha256 `3d0b369d1f555d4ef9bbf7745adb7ff383fc0158582614fb10eff4538050b38d`, `updated_at=2026-11-29T07:36:20.654153+00:00`, `active_run_id=null` unchanged.

Five protected hashes unchanged before/after:

| File | SHA-256 | Match |
|---|---|---|
| `output/publishing/publishing_records.json` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` | Yes |
| `output/publishing/publish_reconciliation_records.json` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` | Yes |
| `output/publishing/live_publish_reservation_history.json` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` | Yes |
| `output/publishing/live_publish_lifecycle.json` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` | Yes |
| `output/publishing/final_publish_reconciliation_summary.json` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` | Yes |

## 10. Code changes in this task

- `android_control.py`: `SHIZUKU_SCREENSHOT_VALIDATED=False -> True` after actual PNG validation; updated adjacent comments/docstring. Capture remains fail-closed per call. No AutoX screenshot route. No APK/system permission changes.
- `tests/test_capture_screen.py`: `test_capture_screen_blocked_until_operator_validation` now explicitly mocks `SHIZUKU_SCREENSHOT_VALIDATED=False` to test blocked state; assertion `SCREENSHOT_TRANSPORT_BLOCKED` preserved; not weakened.
- This report created. No scheduler recovery or production state edits.

## 11. Recommended next action

Report results to operator. Do **not** start production supervisor or publish. Previously noted blockers outside this task (Shizuku lifecycle long-term stability, overdue scheduler recovery approval, E2E harness cleanliness in prior reports) should be handled separately. Secure keyguard, app restart, reboot, off-to-on wake recovery remain explicitly unverified.
