# AutoX Phase 6 Screenshot Permission Resolution and Visual Evidence Validation Report

Date: 2026-11-30  
Repository: `/data/data/com.termux/files/home/SocialAI-Zero`  
Device: Redmi Note 9S, Android 13, Termux  
Runtime: AutoX `org.autojs.autoxjs.v6` 6.5.5, MBS `com.facebook.pages.app`  
Scope: Phase 6 screenshot permission investigation only. **Phase 6 is NOT complete. Shizuku removal was NOT started. Phase 7 was NOT started.**

## 1. Safety and preservation summary

- Shizuku remained installed: `moe.shizuku.privileged.api` is still present. It was not uninstalled, disabled, revoked, or bypassed.
- No rish, subprocess transport, or privileged Shizuku execution was restored or used.
- No live Facebook/Instagram publication, reservation, reconciliation, counter, publication-record, or historical publishing-state mutation occurred.
- The production launcher was not invoked.
- All scheduler/orchestration checks used isolated temporary state or hermetic fakes.
- `supervisor.py` remains the only persistent scheduler.
- All five protected durable hashes remained unchanged (section 8).
- Git operations were non-destructive: no `reset`, `clean`, `stash`, `add`, `commit`, or `push`.
- Unrelated pre-existing user changes were not touched. Current status remains branch `main...origin/main` with 24 modified and 241 untracked pre-existing entries; staged-file count is 0.
- No sensitive screen content, account text, credentials, or private messages were logged into this report.

## 2. Files inspected before changes

- `AUTOX_PHASE_6_SCREENSHOT_AND_WAKE_VALIDATION_REPORT.md` (latest existing Phase 6 report found; the previously referenced `AUTOX_PHASE_6_SCREENSHOT_PERMISSION_VALIDATION_REPORT.md` was not present in the workspace)
- `autox/device_agent.py`
- `autox/socialai_autox_device_agent.js`
- `android/device_readiness.py`
- `android/device_wake_controller.py`
- `tests/test_capture_screen.py`
- `android_control.py` (`ScreenshotCaptureError`, `_validate_captured_screenshot`, `capture_screen`)
- `supervisor.py`
- `autox/socialai_autox_capability_probe.js`
- AutoX documentation fetched from `https://raw.githubusercontent.com/feifadaima/AutoJs-Docs/master/api/images.md`

## 3. Initial and current permission state

### Actual-device evidence

| Check | Result |
|---|---|
| AutoX package | installed, launchable, version `6.5.5` |
| MBS package | installed |
| Shizuku package | installed (retained intentionally) |
| Termux:Boot package | absent |
| Boot ID | `9204fe16-ba00-4028-8d66-091b3544070b` |
| Display | on/interactive during probes |
| Keyguard | not showing, non-secure |
| Foreground during capture probes | `com.termux` / `com.termux.app.TermuxActivity` (harmless) |
| Network | connected via Wi-Fi |
| `android_control.capture_screen()` before setup | `SCREENSHOT_PERMISSION_REQUIRED`; no file created |
| `android_control.capture_screen()` after reported grants | `SCREENSHOT_PERMISSION_REQUIRED`; no file created |

The exact structured failure code remained `SCREENSHOT_PERMISSION_REQUIRED`. No screenshot file was ever created by the bridge path.

## 4. AutoX API and documentation evidence

### Documentation evidence

From the AutoJS `images` API documentation:

- `requestScreenCapture([width, height])` asks the system for screenshot permission.
- The first use shows a screenshot permission request; the documentation recommends choosing “总是允许” (“Always allow”).
- `requestScreenCapture()` only requests permission; `captureScreen()` performs the actual capture.
- `requestScreenCapture()` only needs to be executed once in a screenshot script.
- If “Always allow” was chosen on first request, subsequent executions of `requestScreenCapture()` usually complete in under 200 ms on the documentation’s test device.
- `captureScreen()` throws `SecurityException` when screenshot permission is absent.
- Documentation recommends running `requestScreenCapture()` from the AutoX app interface; running it from another software interface can cause display artifacts.

### Installed-runtime evidence

The device-generated capability probe (`socialai_autox_capability_probe2.json`) contains:

- `APIs.captureScreen`: `function`
- `APIs.requestScreenCapture`: `function`
- `APIs.images.save`: `function`
- `device.wakeUp`: `function`
- `device.isScreenOn`: `function`

The installed APK also contains the AutoX screen-capture classes and the literal error text `No screen capture permission`, confirming that the observed exception originates from the installed runtime.

### Additional finding: capability verifier schema mismatch

`autox/device_agent.py::verify_capability_probe()` currently reads flat keys via `_nested_value(probe, key)`, but the device-generated probe stores APIs under nested `APIs` and `device` objects. As a result, `verify_capability_probe()` reported `AUTOX_CAPABILITY_INCOMPLETE` and listed `captureScreen`, `requestScreenCapture`, `images.save`, and other APIs as missing even though the actual device probe reports them as `function`.

This was **not changed** during this milestone because it is outside the screenshot-permission fix and changing it without a dedicated regression pass could affect readiness behavior. No readiness gate was weakened. This should be treated as a separate Phase 6 defect to fix with explicit tests before relying on `_default_autox_detector()` in an actual readiness run.

## 5. Manual permission setup investigation

A supported user-controlled grant path exists in AutoX/documentation:

1. Open the AutoX app.
2. Open or create a script.
3. Call `requestScreenCapture()`.
4. Accept the Android media-projection/screen-capture dialog yourself.
5. Choose “Always allow” if offered.

Constraints observed:

- The unattended bridge path continues to **not** call `requestScreenCapture()`; calling it can block on a consent dialog and is unsafe in a scheduled run.
- No dialog was automatically clicked, simulated, bypassed, or suppressed.
- No Android security control was bypassed.
- No unnecessary permission was requested.
- No workaround outside the documented AutoX/Android flow was attempted.

## 6. Actual-device permission tests

### A. Pre-setup fail-closed capture

Command/operation: `android_control.capture_screen(destination=<shared Download>/socialai_phase6_visual_probe/before_permission.png)`

Result:

- `exists_before`: `False`
- `capture_status`: `FAILED`
- `error_code`: `SCREENSHOT_PERMISSION_REQUIRED`
- `message`: `Screenshot capture failed: SCREENSHOT_PERMISSION_REQUIRED`
- `exists_after`: `False`

### B. User-reported grants and bridge rechecks

The user was asked three times to grant permission manually. The user reported:

1. “Yes — granted” using `requestScreenCapture()` and “Always allow”.
2. A successful manual grant from inside AutoX.
3. That a helper result file had been created after a third attempt.

After each reported grant, the bridge capture was retried with a fresh AutoX script execution:

- `after_grant.png`: `SCREENSHOT_PERMISSION_REQUIRED`, no file.
- `after_probe.png`: `SCREENSHOT_PERMISSION_REQUIRED`, no file.
- `after_manual_grant.png`: `SCREENSHOT_PERMISSION_REQUIRED`, no file.

The user-controlled helper result file `manual_grant_result.json` was checked multiple times and did **not** exist on device. Because the device-side evidence did not corroborate the reported grant, the stop condition at “screenshot content or capture state cannot be validated” was applied. No further workaround was attempted.

### C. Controlled `requestScreenCapture()` probes

With explicit user authorization, one foreground probe calling only `requestScreenCapture()` was launched through `RunIntentActivity`:

- launch: `ok=true`, return code 0
- result: `status=RETURNED_FALSE`, `returned=false`
- no dialog was clicked by the automation

With the same authorization, one foreground probe calling `requestScreenCapture()` followed by `images.captureScreen()` was launched:

- launch: `ok=true`, return code 0
- `request_returned=false`
- `capture.ok=false`, `capture.error=request_not_granted`
- no image file was created

A helper script was written to shared storage for the user to run from the AutoX app itself. It only called `requestScreenCapture()` and wrote a small JSON status file. The expected result file was never observed, as noted above.

### D. Permission persistence

| Scenario | Status | Evidence |
|---|---|---|
| Before any reported grant | Tested | Fail closed with `SCREENSHOT_PERMISSION_REQUIRED`, no file |
| After reported grants, fresh bridge script instance | Tested | Still `SCREENSHOT_PERMISSION_REQUIRED`, no file |
| AutoX script restart persistence | Not established | Every bridge operation launches a fresh script instance; none succeeded after grant claims |
| AutoX application restart persistence | Not tested | Not performed; would require explicit authorization and could disrupt the accessibility service |
| Device reboot persistence | Not tested | Requires separate explicit authorization; not performed |
| Explicit revocation through Android controls | Not tested | Only denial/unavailable behavior was exercised |
| Denial/unavailable detection | Tested | Reliably returns `SCREENSHOT_PERMISSION_REQUIRED` |
| Capture without opening consent dialog in scheduled path | Tested | Bridge never calls `requestScreenCapture()`; no dialog was observed from bridge probes |

### E. Interaction with other device functions

- Wake/keyguard/readiness: unchanged by screenshot probes. `device_state` remained `ok=true` with `screen_on=true` and keyguard `locked=false`, `secure=false`.
- Display rotation/power settings: no rotation or power-setting mutation was performed by this milestone.
- Supervisor lifecycle: no persistent supervisor was started; isolated probe-only checks were shut down with status `STOPPED`.
- Secure authentication was never bypassed.

## 7. Screenshot validation and hierarchy comparison

No successful screenshot was produced on the actual device, so the following could not be validated with real device evidence:

- successful capture return;
- file existence after success;
- bounded nonzero file size;
- PNG decode success;
- plausible bounded dimensions;
- freshness versus current request;
- correct device-state/timestamp association;
- screenshot-versus-hierarchy comparison on the harmless screen.

Hermetic coverage for file validation exists in `tests/test_capture_screen.py`:

- valid PNG decode/dimensions succeeds;
- missing file fails with `SCREENSHOT_FILE_MISSING`;
- invalid PNG fails with `SCREENSHOT_DECODE_FAILED`;
- agent permission failure propagates as `SCREENSHOT_PERMISSION_REQUIRED`;
- saved PNG is validated before success.

No fabricated screenshot success was recorded. No screenshot content was saved or displayed in reports.

Temporary probe artifacts were cleaned from `Download/socialai_phase6_visual_probe`; final file count under that path was 0.

## 8. Regression testing

### Focused hermetic tests

Command:

```sh
PUBLISHING_DRY_RUN=1 python -m unittest tests.test_capture_screen tests.test_autox_device_agent tests.test_device_wake_controller tests.test_device_readiness tests.test_supervisor tests.test_boot_wait
```

Exact result:

```text
................................................................
----------------------------------------------------------------------
Ran 64 tests in 4.668s

OK
```

The trailing test output included a hermetic screenshot write to a temporary directory and a supervisor status printer showing `{"status": "NOT_RUNNING", "pid": 28504}`; no device screenshot or production cycle occurred.

### Isolated supervisor probe-only test

A temporary-state `Supervisor` was constructed with a fake scheduler, a forbidden cycle callback, fixed clock, `probe_only=True`, `probe_device=False`, and temp heartbeat/lock/state paths.

Exact key result:

```json
{
  "action": {
    "run_id": "20261130-nyc-s1",
    "status": "WOULD_EXECUTE",
    "would_execute": "20261130-nyc-s1"
  },
  "calls": [],
  "heartbeat": {
    "cycles_executed": 0,
    "last_cycle_at": null,
    "last_run_id": null,
    "last_would_execute": "20261130-nyc-s1",
    "probe_only": true,
    "probe_device": false,
    "status": "STOPPED"
  }
}
```

No cycle function was called. No production publishing cycle ran.

## 9. Protected hash comparison

Baseline and final values matched exactly:

| File | Baseline and final SHA-256 | Match |
|---|---|---|
| `output/publishing/publishing_records.json` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` | Yes |
| `output/publishing/publish_reconciliation_records.json` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` | Yes |
| `output/publishing/live_publish_reservation_history.json` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` | Yes |
| `output/publishing/live_publish_lifecycle.json` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` | Yes |
| `output/publishing/final_publish_reconciliation_summary.json` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` | Yes |

## 10. Code changes in this milestone

No source-code changes were made in this pass. The only repository file created was this report:

- `AUTOX_PHASE_6_SCREENSHOT_PERMISSION_VALIDATION_REPORT.md`

Temporary device probe scripts/results were created under shared `Download/socialai_phase6_visual_probe` for controlled investigation and then removed. No protected durable file was modified.

## 11. Remaining limitations and blockers

1. **Screenshot permission remains unresolved.** Actual-device capture still fails closed with `SCREENSHOT_PERMISSION_REQUIRED`.
2. **No verifiable manual grant evidence exists on device.** The helper result file expected from a user-run AutoX script was never present. User attestations could not be treated as device evidence.
3. **No successful screenshot validation was possible.** File/decode/dimension/freshness/state-association and screenshot/hierarchy comparison remain unvalidated on the real device.
4. **Persistence is unestablished.** Script-restart, AutoX app restart, device reboot, and explicit revocation persistence remain untested or unproven.
5. **Capability verifier schema mismatch remains.** `verify_capability_probe()` does not read the actual nested probe schema, causing false `AUTOX_CAPABILITY_INCOMPLETE` despite installed APIs being present.
6. **Phase B/C/D/E/F items from prior reports remain incomplete**, including unattended background due-run launch, Termux:Boot actual reboot (package absent), MBS no-submission composer validation, MediaStore end-to-end integration, and the final Phase F report.
7. Phase 6 must not be declared complete, Shizuku must not be removed, and Phase 7 must not begin.

## 12. Recommended next milestone

First, with explicit user participation, produce verifiable on-device evidence of a successful manual grant: run `requestScreenCapture()` from inside the AutoX app, accept the system dialog manually, choose “Always allow”, and confirm that a result file is created. Then retry bounded bridge capture and complete screenshot/hierarchy parity on the harmless screen.

Separately, fix and hermetically test the capability-probe schema mismatch without weakening readiness gates. Only after successful screenshot evidence and persistence checks should Phase 6 continue to background launch, boot validation, MBS no-submission validation, and MediaStore integration.
