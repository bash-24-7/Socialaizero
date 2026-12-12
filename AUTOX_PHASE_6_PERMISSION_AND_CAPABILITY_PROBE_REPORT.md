# AutoX Phase 6 Permission Evidence and Capability-Probe Schema Fix Report

Date: 2026-11-30  
Repository: `/data/data/com.termux/files/home/SocialAI-Zero`  
Device: Redmi Note 9S, Android 13, Termux  
Runtime: AutoX `org.autojs.autoxjs.v6` 6.5.5, MBS `com.facebook.pages.app`  
Scope: Phase 6 permission evidence and capability-probe correction only. **Phase 6 is NOT complete. Shizuku was NOT removed. Phase 7 was NOT started.**

## 1. Safety and preservation summary

- Shizuku `moe.shizuku.privileged.api` remained installed and was not disabled, bypassed, uninstalled, or removed.
- No `rish`, subprocess privileged transport, or Shizuku execution path was restored.
- No live Facebook/Instagram publication, reservation, reconciliation, lifecycle, counter, or historical-state mutation occurred.
- The production launcher was not invoked.
- No Android permission dialog was clicked, dismissed, or automated.
- No secure authentication was bypassed.
- All scheduler/orchestration tests used isolated temporary state or hermetic fakes.
- `supervisor.py` remains the only persistent scheduler.
- No destructive Git operation was performed: no `reset`, `clean`, `stash`, `add`, `commit`, or `push`.
- Protected state hashes were unchanged (section 10).
- Git status baseline and final: branch `main...origin/main`, 24 modified and 242 untracked pre-existing entries, staged-file count 0. The extra untracked entry is this report.
- No sensitive account content, messages, credentials, or screenshot contents were recorded.

## 2. Files inspected before changes

- `AUTOX_PHASE_6_SCREENSHOT_PERMISSION_VALIDATION_REPORT.md`
- `autox/device_agent.py`
- `autox/socialai_autox_device_agent.js`
- `android/device_readiness.py`
- `android/device_wake_controller.py`
- `tests/test_autox_device_agent.py`
- `tests/test_capture_screen.py`
- `autox/socialai_autox_capability_probe.js`
- Device-generated probe: `/sdcard/Download/socialai_autox_capability_probe2.json`
- AutoX documentation: `https://raw.githubusercontent.com/feifadaima/AutoJs-Docs/master/api/images.md`
- Installed APK string/class evidence from `/data/app/.../org.autojs.autoxjs.v6.../base.apk`

Baseline protected hashes were recorded before changes and are compared in section 10.

## 3. AutoX permission API evidence

### Documented API

From the AutoJS `images` API documentation:

- Supported invocation: `requestScreenCapture()` or `requestScreenCapture(width, height)`.
- It requests screen-capture permission and returns whether the request succeeded.
- The documentation states that the first use shows a permission request and recommends the persistent option if the user chooses it.
- It only requests permission; `captureScreen()` performs the actual capture.
- `captureScreen()` throws `SecurityException` when permission is absent.
- The documentation recommends running `requestScreenCapture()` from the AutoX app interface; running from other interfaces can cause display artifacts.

### Installed-runtime evidence

- `APIs.requestScreenCapture`: `function`
- `APIs.captureScreen`: `function`
- `APIs.images.save`: `function`
- Installed APK contains `ScreenCaptureRequestActivity`, `ScreenCaptureRequester`, `ScreenCapturer`, `createScreenCaptureIntent`, `ALWAYS_ALLOW`, and the literal `No screen capture permission`.
- No documented or installed JavaScript API for independently querying a boolean “screen capture granted” state was found. Internal Java `getProjection` exists in the APK but is not a documented AutoX JS API and was not used.

### Boolean-return interpretation

The Boolean return from `requestScreenCapture()` was not treated as sufficient permission evidence. Prior bounded probes calling it through `RunIntentActivity` returned `false`. Per the task constraint, no success state was inferred from that value alone.

### Foreground requirement

The documentation recommends the AutoX app interface. Prior `RunIntentActivity` probes from Termux did not produce a verifiable dialog/result. The new diagnostic was therefore designed for explicit user execution from inside AutoX.

## 4. Actual Android dialog behavior

Two previously captured device hierarchies were inspected read-only:

- `/sdcard/media_projection2.xml`
- `/sdcard/socialai_media_projection.xml`

Both show the same Android dialog:

- Title: `Start recording or casting with Autox.js v6?`
- Body warns that Autox.js v6 will have access to visible screen/audio information, including passwords, payment details, photos, messages, and audio.
- Visible buttons: `Cancel` and `Start now`.

No `Always allow` option is visibly present in those captured dialogs on this device. Therefore this report does not instruct the user to select `Always allow`.

During this milestone, the user reported that a dialog appeared and was not tapped. However, the uniquely identifiable diagnostic script did not produce its before-request marker or result file, so the dialog observation could not be tied to the new diagnostic request. No dialog was touched by automation.

## 5. User-controlled foreground permission experiment

A uniquely identified diagnostic script was created at:

`Download/socialai_phase6_permission_probe/permission_diagnostic_pcap-1796044832838-838483f7.js`

It was designed to:

- write a before-request marker before permission invocation;
- call only documented `requestScreenCapture()`;
- pause at the native dialog without automation;
- independently verify permission with documented `captureScreen()` and discard the image without saving it;
- write a uniquely identified result containing request ID, AutoX version, boot ID, timestamp, invocation result, and explicit `GRANTED` / `DENIED` / `UNKNOWN` / `UNSUPPORTED` state.

The user was asked twice to run it from inside AutoX and leave the dialog visible. The user reported “Dialog appeared — not tapped” and then “Re-ran; dialog visible”, but did not provide the exact button labels in the response. Device checks found:

- before-request marker: absent;
- result file: absent;
- foreground at check time: `com.termux` / `com.termux.app.TermuxActivity`;
- hierarchy at check time: Termux keyboard controls, not the permission dialog.

Because the result file did not exist and did not belong to the current request, permission could not be independently verified. Per stop conditions, no workaround, loop, or alternate permission mechanism was attempted. The temporary diagnostic script was removed; final probe-directory file count was 0.

## 6. Permission persistence evidence

| Scenario | Status | Evidence |
|---|---|---|
| Documented manual request path exists | Established | AutoX docs and installed API probe |
| Actual dialog can appear on this device | Established from saved hierarchies | Buttons `Cancel`, `Start now`; no `Always allow` visible in saved evidence |
| Current diagnostic request actually ran | Not established | Before-request marker and result file absent |
| User-approved grant independently verified | Not established | No structured result; no successful `captureScreen()` evidence |
| Boolean return alone accepted | No | Explicitly rejected |
| Persists across AutoX script restart | Untested/unproven | No successful grant to test |
| Persists across AutoX application restart | Untested | Not performed |
| Persists across device reboot | Untested | Not performed |
| Denial/unavailable detection | Established | Bridge returns `SCREENSHOT_PERMISSION_REQUIRED` |

## 7. Bounded screenshot retry

Because permission was not independently verified as granted, no successful screenshot retry was attempted as success. A bounded confirmation call was made through the existing bridge path:

- path: isolated shared-storage probe path;
- result: `FAILED`;
- error code: `SCREENSHOT_PERMISSION_REQUIRED`;
- file created: no;
- temporary file cleaned: yes.

No screenshot was saved, decoded for content, compared with hierarchy, or included in this report. Screenshot validation requirements (fresh request identity, bounded size, PNG decode, dimensions, timestamp/device association) remain unmet on the real device because no successful image was produced.

## 8. Capability-probe schema mismatch

### Root cause

The producer writes global API types as dotted keys inside one `APIs` object:

```json
{"APIs": {"auto.waitFor": "function", "files.read": "function"}}
```

The consumer `verify_capability_probe()` used `_nested_value(probe, key)`, which correctly handled flat keys and truly nested objects such as `device.wakeUp`, but split dotted names into nested path components. It therefore looked for `probe["APIs"]["auto"]["waitFor"]` instead of `probe["APIs"]["auto.waitFor"]`.

Additional gaps found:

- the producer did not emit global `sleep`, although the device agent uses it;
- the producer did not emit `setText`, although it is a required capability.

### Code changes

1. `autox/device_agent.py`
   - Added explicit capability states: `supported`, `unsupported`, `denied`, `unknown`.
   - Added `_capability_evidence()`:
     - reads dotted keys directly from `probe["APIs"]`;
     - preserves legacy flat-key support;
     - preserves existing nested `device.*` lookup.
   - Added `_classify_capability_value()`:
     - only exact string `function` is `supported`;
     - `undefined`, `unavailable`, wrong types, and malformed values become `unsupported` or `unknown`;
     - explicit denied/security values become `denied`.
   - Rewrote `verify_capability_probe()` to report `supported`, `unsupported`, `denied`, `unknown`, and compatibility `missing`, and to fail closed unless every required capability is exactly `function`.

2. `autox/socialai_autox_capability_probe.js`
   - Added producer evidence for global `sleep`.
   - Added producer evidence for `setText`.

3. `tests/test_autox_device_agent.py`
   - Added `CapabilityProbeTests` with five hermetic tests covering:
     - actual producer nested/dotted schema;
     - legacy flat schema;
     - malformed nested schema;
     - unsupported/denied/unknown distinction;
     - capability-name presence alone is not support.

The fresh device-generated probe after the producer update reports all required APIs as `function`, including `sleep` and `setText`. `verify_capability_probe()` now returns:

```json
{"ok": true, "missing": [], "unsupported": {}, "denied": {}, "unknown": {}}
```

No readiness gate requirement was changed. Publishing readiness still requires exact `function` evidence for every required API.

## 9. Regression tests and supervisor probe-only result

### Focused hermetic tests

Command:

```sh
PUBLISHING_DRY_RUN=1 python -m unittest tests.test_capture_screen tests.test_autox_device_agent tests.test_device_wake_controller tests.test_device_readiness tests.test_supervisor tests.test_boot_wait
```

Exact result:

```text
.....................................................................
----------------------------------------------------------------------
Ran 69 tests in 4.600s

OK
```

The previous focused count was 64; the five new capability-probe tests account for the increase.

### Isolated supervisor probe-only test

Temporary heartbeat/lock/state paths, fake scheduler, fixed clock, forbidden cycle callback, `probe_only=True`, `probe_device=False`.

Exact key result:

```json
{
  "action": {
    "run_id": "20261130-nyc-s1",
    "status": "WOULD_EXECUTE",
    "would_execute": "20261130-nyc-s1"
  },
  "calls": [],
  "cycles_executed": 0,
  "heartbeat_status": "STOPPED",
  "last_would_execute": "20261130-nyc-s1",
  "probe_only": true,
  "shutdown_status": "STOPPED"
}
```

No production publishing cycle ran.

## 10. Protected hash comparison

Baseline and final values matched exactly:

| File | SHA-256 | Match |
|---|---|---|
| `output/publishing/publishing_records.json` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` | Yes |
| `output/publishing/publish_reconciliation_records.json` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` | Yes |
| `output/publishing/live_publish_reservation_history.json` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` | Yes |
| `output/publishing/live_publish_lifecycle.json` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` | Yes |
| `output/publishing/final_publish_reconciliation_summary.json` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` | Yes |

## 11. Files changed

- `autox/device_agent.py` — capability evidence/classification fix and rewritten verifier.
- `autox/socialai_autox_capability_probe.js` — added `sleep` and `setText` evidence.
- `tests/test_autox_device_agent.py` — added five capability-probe regression tests.
- `AUTOX_PHASE_6_PERMISSION_AND_CAPABILITY_PROBE_REPORT.md` — this report.

No protected durable file was modified. Temporary device probe artifacts were removed.

## 12. Remaining Phase 6 blockers

1. AutoX screen-capture permission remains unverified and bridge capture still fails closed with `SCREENSHOT_PERMISSION_REQUIRED`.
2. The uniquely identified diagnostic did not produce verifiable before-request/result evidence, so the user-observed dialog cannot be credited as a valid grant for this request.
3. Actual Android dialog evidence from saved hierarchies shows only `Cancel` and `Start now` on this device; no `Always allow` option should be assumed.
4. Permission persistence across script/app/reboot remains untested or unproven.
5. No actual screenshot has been captured and validated, so screenshot/hierarchy parity remains blocked.
6. Prior Phase B/C/D/E/F work remains incomplete, including background due-run launch, Termux:Boot reboot validation (package absent), MBS no-submission validation, MediaStore end-to-end integration, and final Phase F reporting.
7. Phase 6 is not complete; Shizuku must remain installed; Phase 7 must not begin.

## 13. Recommended next milestone

With the user physically present, produce a verifiable diagnostic run from inside AutoX where the before-request marker and uniquely identified result file are both created. Record the exact visible dialog options before the user acts, then let the user grant or deny manually. Only independently verified `GRANTED` state should trigger bounded screenshot retry and harmless-screen hierarchy comparison. The capability-probe fix can be considered complete based on the hermetic tests and fresh device probe, but it does not make screenshot capture unattended-ready.
