# AutoX + Termux Shizuku Replacement Feasibility Report

**Date:** 2026-11-30  
**Device:** Redmi Note 9S, Android 13 (SDK 33)  
**Scope:** Investigate whether AutoX 6.5.5 plus its newly enabled Termux command-execution permission can safely replace Shizuku/rish for every SocialAI Zero Android capability.  
**Outcome:** **OUTCOME B — REPLACEMENT NOT VERIFIED**  
**Final architecture decision:** **RETAIN SHIZUKU + AUTOX HYBRID ARCHITECTURE. STOP THE REPLACEMENT MIGRATION. DO NOT PROCEED TO PHASE 7.**

---

## 0. Safety and baseline record

### Constraints observed

- Shizuku remained installed. `pm list packages moe.shizuku.privileged.api` returned `package:moe.shizuku.privileged.api`.
- `$HOME/bin/rish` remained present and executable (`-rwx------`). It was not removed, modified, disabled, or bypassed.
- No Shizuku permission dialog was automated and no simulated consent was used.
- No live Facebook or Instagram publication was attempted.
- No reservation, publication, reconciliation, lifecycle, historical, or daily-counter mutation was performed.
- The production launcher was not invoked.
- Scheduler validation used isolated `--probe-only --dry-run --once` state only.
- No destructive Git operation was used: no `reset`, `clean`, `stash`, `stage`, `commit`, or `push`.
- No `.env`, API key, password, token, or private credential was read or printed.
- The earlier in-progress architecture rewrite was reverted. `android_control.py` is back to its exact pre-task diff (`1390 insertions, 106 deletions` against `HEAD`). The investigation produced no net production-code change.

### Git baseline

At the start of the task:

- Branch: `main...origin/main`
- 24 modified tracked files, including the pre-existing AutoX-only `android_control.py`
- Untracked reports/probe directories already present
- 0 staged changes

Final Git status has the same tracked/untracked posture plus this report. No staged changes were created.

### Protected-state hashes

All five protected files matched exactly at task start and at final verification:

| File | Expected SHA-256 | Actual SHA-256 | Match |
|---|---|---|---|
| `output/publishing/publishing_records.json` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` | Yes |
| `output/publishing/publish_reconciliation_records.json` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` | Yes |
| `output/publishing/live_publish_reservation_history.json` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` | Yes |
| `output/publishing/live_publish_lifecycle.json` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` | Yes |
| `output/publishing/final_publish_reconciliation_summary.json` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` | Yes |

---

## 1. AutoX Termux permission details

### What was found

1. **AutoX `shell()` is not a Termux bridge.**  
   The installed AutoX 6.5.5 APK contains its own shell implementation:
   - `com.stardust.autojs.core.util.Shell`
   - `com.stardust.autojs.core.util.ProcessShell`
   - `com.stericson.RootShell`
   - `shell_preferences`, `pref_shell_default`, `getUseShell`, `setUseShell`
   - `var sh = new Shell(true);`

   No `com.termux` class or `com.termux.RUN_COMMAND` extra constants were found in the AutoX dex files. A Termux permission-description string is present in AutoX resources, but presence of that string does not constitute use of the Termux `RUN_COMMAND` service.

2. **AutoX `shell()` ran as the AutoX app UID.**  
   `id` returned `uid=10514(u0_a514) ... context=u:r:untrusted_app_27:s0:c512,c768`. It did not run as the Termux UID.

3. **The documented Termux path was tested separately.**  
   The documented integration is:
   - permission: `com.termux.permission.RUN_COMMAND`
   - service: `com.termux/com.termux.app.RunCommandService`
   - action: `com.termux.RUN_COMMAND`
   - mandatory Termux property: `allow-external-apps = true` in `~/.termux/termux.properties`

   AutoX successfully called `context.startService(intent)` for this path, but no command output file was produced. Termux logged:
   - `Termux.RunCommandService: Processing plugin execution error for: SocialAI Zero bounded capability probe`

   The mandatory `allow-external-apps = true` line is currently commented out in `$HOME/.termux/termux.properties`. This alone blocks third-party `RUN_COMMAND`.

4. **Permission grant status is unknown, not assumed.**  
   `pm check-permission` and `cmd package check-permission` are unavailable in the Termux shell on this device (`Unknown command: check-permission`). No app-info permission screen was automated or clicked. Therefore the grant state for AutoX's `com.termux.permission.RUN_COMMAND` was not verified.

### What was not established

- No evidence that the “newly enabled AutoX permission” changed `shell()` to run in Termux context.
- No evidence that AutoX launches Termux for command execution.
- No evidence of inherited Termux environment or PATH.
- No evidence of project-directory access from AutoX shell.
- No evidence that the documented `RUN_COMMAND` service executes commands successfully from AutoX.
- No root, Shizuku privilege, or security bypass was observed or used.

---

## 2. Execution identity and command test results

Probe scripts were written only to `/sdcard/Download` and launched through AutoX's documented `RunIntentActivity`. They performed no UI action, no publication work, and no secret access.

### Basic bounded command probe

Request ID: `autox-termux-probe-1796047204898-616816`  
Execution package: `org.autojs.autoxjs.v6`  
`typeof shell`: `function`

| Category | Command | Result | Elapsed | Interpretation |
|---|---|---:|---:|---|
| `pwd` | `pwd` | `/` | 7 ms | AutoX shell root directory, not Termux home |
| `id` | `id` | `uid=10514(u0_a514) gid=10514(u0_a514) ... context=u:r:untrusted_app_27:s0:c512,c768` | 17 ms | AutoX UID, untrusted app SELinux context |
| `whoami` | `whoami` | `u0_a514` | 14 ms | AutoX UID |
| marker | `echo AUTOX_TERMUX_BRIDGE_OK` | `AUTOX_TERMUX_BRIDGE_OK` | 8 ms | Marker proves echo only, not Termux |
| python | `python --version 2>&1` | `sh: <stdin>[1]: python: inaccessible or not found` | 9 ms | No Termux PATH/python |
| home | `echo HOME=$HOME` | `HOME=` | 7 ms | No Termux HOME |
| path | `echo PATH=$PATH` | `/product/bin:/apex/com.android.runtime/bin:/apex/com.android.art/bin:/system_ext/bin:/system/bin:/system/xbin:/odm/bin:/vendor/bin:/vendor/xbin` | 7 ms | Android system PATH, not Termux `$PREFIX/bin` |
| project dir | `test -d /data/data/com.termux/files/home/SocialAI-Zero && echo PROJECT_ACCESS_OK` | empty | 7 ms | No `PROJECT_ACCESS_OK` evidence |
| python inline | `python -c 'print(6*7)' 2>&1` | `sh: <stdin>[1]: python: inaccessible or not found` | 11 ms | No Termux python |
| invalid command | `socialai_zero_nonexistent_command_xyz` | empty | 19 ms | No usable stderr/exit status |

For every command, AutoX's result object exposed `result` but `stdout`, `stderr`, and `exitCode` were `null`. Missing exit status is treated as a fail-closed reliability defect, not success.

### Exit-code and timeout probe

Request ID: `autox-shell-limits-1796047361573-149332`

| Command | Result | Elapsed | Finding |
|---|---|---:|---|
| `false; echo RC=$?` | `RC=1` | 25 ms | Exit status must be echoed manually; no native `exitCode` |
| `true; echo RC=$?` | `RC=0` | 6 ms | Same |
| `sleep 4; echo SLEEP_DONE` | `SLEEP_DONE` | 4044 ms | Default AutoX shell call completed after 4 s |
| `sleep 4; echo SLEEP_DONE` with third argument `1000` | `SLEEP_DONE` | 4021 ms | Tested third argument did **not** enforce a 1 s timeout |

The Python bridge can bound the overall subprocess wait, but the AutoX shell API itself did not demonstrate a usable per-command timeout in the tested form.

### Termux `RUN_COMMAND` probe

- AutoX status: `start_service_ok=true`, `error=null`
- Result file: created but remained `0` bytes after bounded polling
- Termux log: plugin execution error
- Mandatory `allow-external-apps=true` setting: commented out
- Conclusion: **not verified / unsupported on this device state**

### Failure behavior

- Missing output, missing exit status, unexpected identity, and malformed results were treated as failure or unknown.
- No invalid command was retried.
- No permission or consent dialog was clicked.
- No undocumented API, root, or bypass was used.

---

## 3. Android capability matrix

Statuses: **Supported** = device-verified for the tested case; **Conditional** = API/implementation exists but essential parity is unvalidated; **Unsupported** = no legitimate working path observed; **Unknown** = not tested and must not be classified as supported.

| Capability | AutoX + Termux implementation / evidence | Execution identity | Actual-device result | Failure behavior | Requires Shizuku privileges historically? |
|---|---|---|---|---|---|
| Wake screen | AutoX `device.wakeUp()` then `device.isScreenOn()` | AutoX accessibility | `method=already_on`, `screen_on=true`; off→on transition not tested | `WAKE_UNVERIFIED` if screen_on not true; no power/sleep toggle | Yes (`input keyevent KEYCODE_WAKEUP`) |
| Verify display interactive state | `device.isScreenOn()` + `Display.getState()` | AutoX app API | `screen_on=true`, `display_state=2` | Unknown state fails closed | Yes (`dumpsys power/display`) |
| Read screen state | Same as above | AutoX app API | Verified current ON/interactive state | No silent fallback | Yes |
| Read screen timeout | AutoX agent allowlist contains only `accelerometer_rotation`, `user_rotation`; shell `settings` returned empty | AutoX UID / accessibility | **Unsupported** | `SETTING_NOT_ALLOWED` from agent; empty shell output | Yes (`settings get system screen_off_timeout`) |
| Read rotation settings | `agent.system_settings([...])` | AutoX accessibility | `accelerometer_rotation=0`, `user_rotation=0` | Unverified value fails closed | Yes (`settings get system ...`) |
| Inspect power-related settings | No working AutoX equivalent observed | AutoX UID | **Unsupported** | Fail closed | Yes |
| Detect boot ID | AutoX device agent reads `/proc/sys/kernel/random/boot_id`; Termux reads same locally | AutoX / Termux | `9204fe16-ba00-4028-8d66-091b3544070b` | Missing value becomes unknown | No (local read) |
| Keyguard showing | `KeyguardManager.isKeyguardLocked()` | AutoX app API | `locked=false`, `available=true` | Unknown state fails closed | Yes (`dumpsys window`) |
| Secure authentication required | `KeyguardManager.isKeyguardSecure()` | AutoX app API | `secure=false` currently; secure branch not live-tested | Secure/unknown must block; never bypass | Yes |
| Distinguish ordinary vs secure keyguard | API fields exist; only non-secure state observed | AutoX app API | **Conditional** | Ambiguous state must block | Yes |
| Launch MBS | AutoX `app.launch` via device agent | AutoX accessibility | MBS installed/launchable; launch verified; foreground became `com.facebook.pages.app/...BizAppRootActivity`; returned to Termux | No composer opened; no publish action | Historically shell launch with rotation enforcement |
| Inspect installed package info | AutoX `package_info` | AutoX app API | `com.facebook.pages.app`, version `580.0.0.64.106`, launchable | Missing/unlaunchable fails closed | Yes (`pm list packages`, resolve-activity) |
| Inspect foreground application | AutoX `currentPackage/currentActivity` | AutoX accessibility | Verified Termux and MBS foreground | Mismatch/Termux/IME/overlay must block input | Yes (`dumpsys window/activity`) |
| Inspect accessibility service status | Capability probe + live `device_state` bridge | AutoX | Capability probe `ok=true`; all required APIs supported; bridge `ok=true` | Missing probe/service fails closed | Historically `settings get secure ...`, `dumpsys accessibility` |
| Supported system diagnostics | AutoX `device_state`: display, boot id, keyguard, foreground, network | AutoX | Wi-Fi connected, display state 2, boot id, keyguard data verified | Privileged `dumpsys/settings/pm/wm` not available through AutoX shell | Yes |
| Screenshot | AutoX `images.captureScreen()` attempt; documented Termux `RUN_COMMAND` attempt | AutoX / Termux service | AutoX: `SCREENSHOT_PERMISSION_REQUIRED`; `RUN_COMMAND`: no output + plugin error | **Unsupported**; no visual proof fabricated | Yes (`screencap -p ... && sha256sum ...`) |
| UI hierarchy | AutoX accessibility hierarchy | AutoX | Verified for Termux; no shell `uiautomator` needed | Missing/truncated hierarchy fails closed | Historically yes |
| Authorized project file read/write | Termux can read project; AutoX shell cannot access project dir | Termux vs AutoX UID | AutoX project access probe returned no `PROJECT_ACCESS_OK` | Path allowlist and digest deployment remain required | No |
| MediaStore insert | AutoX `media_insert` | AutoX ContentResolver | Inserted and verified a 32×32 PNG in `Pictures/SocialAI-Zero` | Duplicate name/invalid path/mime/size fails closed | Historically content/privileged path |
| MediaStore query | AutoX `media_query` | AutoX ContentResolver | Exact row found; `_id=1000001583` | Ambiguous rows fail closed | Historically content query |
| MediaStore delete | AutoX `media_delete` | AutoX ContentResolver | Deleted 1 row; cleanup verified | Missing target fails closed | Historically content delete |
| Gallery visibility to MBS picker | Not tested because it would require MBS picker/composer work | — | **Unknown** | Must not be assumed | No direct Shizuku, but MBS UI proof required |
| Background script execution | AutoX script launched, Termux foregrounded, script continued | AutoX | Completed in 3026 ms; `command_result=AUTOX_BACKGROUND_OK`; foreground at end `com.termux` | Result file still required; no trust without evidence | No |
| AutoX app restart survival | Not tested | — | **Unknown** | Must not be classified supported | No |
| Reboot survival / Termux:Boot | Not tested; no boot config changed | — | **Unknown** | Reboot recovery remains unverified | Historically involved boot wait |

---

## 4. Shizuku-to-AutoX replacement mapping

Historical commands are reconstructed from the known-good backup, dependency inventories, migration reports, and the previously recovered historical implementation. Not every rarely used command was re-extracted byte-for-byte in this investigation run; all entries below are treated conservatively.

| Existing operation | Historical Shizuku / rish implementation | AutoX + Termux alternative | Actual-device result / decision |
|---|---|---|---|
| Shizuku/rish probe | `pm list packages moe.shizuku.privileged.api && echo socialai-rish-probe` | AutoX device-state probe / capability probe | AutoX probe verified; rish still fails `Server is not running`. Hybrid readiness must require both transports. |
| Screenshot + digest | `screencap -p /sdcard/socialai_zero_capture.png && sha256sum /sdcard/socialai_zero_capture.png` | AutoX `images.captureScreen()` or Termux `RUN_COMMAND` | AutoX permission required; `RUN_COMMAND` produced no output. **Unsupported.** |
| Post-tap screenshot | `input tap ...; sleep 2; screencap -p ...` | Guarded AutoX tap + blocked capture | Tap support exists; screenshot blocks proof. |
| UI hierarchy dump | `rm -f /sdcard/socialai_zero_ui.xml && uiautomator dump ... && sha256sum ... && cat ...` | AutoX accessibility hierarchy | AutoX hierarchy verified for Termux; valid replacement for application-level hierarchy only. |
| Rotation read | `settings get system accelerometer_rotation`; `settings get system user_rotation` | AutoX `system_settings` | Device-verified `0/0`; read-only replacement viable. |
| Rotation write | `settings put system accelerometer_rotation 0`; `settings put system user_rotation 0` | AutoX `Settings.System` | `canWrite=false`; AutoX shell untrusted. **Unsupported.** |
| WM rotation lock | `wm user-rotation lock 0` | No AutoX equivalent observed | **Unsupported.** Fail closed. |
| Display/power state | `dumpsys power`, `dumpsys display` | AutoX `device.isScreenOn()` + `Display.getState()` | Current state verified; privileged parity not proven. Conditional. |
| Wake | `input keyevent KEYCODE_WAKEUP` | AutoX `device.wakeUp()` | Already-on path verified; off→on unknown. Conditional. |
| Keyguard inspect | `dumpsys window` | KeyguardManager API | Current non-secure state verified; secure branch untested. Conditional. |
| Keyguard dismiss | `wm dismiss-keyguard` only when provably non-secure | AutoX Back global action only when `secure is False` | Not live-tested; must remain fail-closed. |
| Screen-off timeout | `settings get/put system screen_off_timeout` | AutoX allowlist excludes it | **Unsupported.** |
| Foreground validation | `dumpsys window windows`, `dumpsys activity activities` | AutoX `currentPackage/currentActivity` | Verified for Termux and MBS root; full guard parity requires more live testing. |
| Keyboard/IME state | `dumpsys input_method` | AutoX `InputMethodManager` | Hermetic support exists; live privileged parity not proven. |
| Network/airplane mode | `settings get global airplane_mode_on`, `dumpsys connectivity` | AutoX `ConnectivityService` | Wi-Fi state verified; airplane shell parity unproven. |
| AutoX environment detection | `pm list packages`, `dumpsys package`, `settings get secure ...`, `dumpsys accessibility` | Capability probe + bridge `device_state` | Capability/accessibility support verified; shell diagnostics not equivalent. |
| Package resolve/install | `pm list packages`, `cmd package resolve-activity --brief ...` | AutoX `package_info` / `resolve_launcher_component` | Package info verified; full resolve parity not exhaustively tested. |
| App launch | `am start -W -n {component}` | AutoX `app.launch` | MBS launch verified; no composer; background unattended start still a blocker. |
| URL/search launch | `am start -a VIEW -d ... -p com.twitter.android` | AutoX ACTION_VIEW intent | Implemented; live unattended parity not tested here. |
| AutoX bridge launch | `am start -n .../RunIntentActivity ...` | Direct Termux argv launch | Verified repeatedly; digest-versioned deployment retained. |
| Force-stop MBS | `am force-stop com.facebook.pages.app` | No safe AutoX replacement used | Must remain blocked/fail-closed. |
| Tap/swipe | `input tap`, `input swipe` | AutoX `click`/`swipe` with foreground guard | Device-supported; no coordinate shell replacement. |
| Back | `input keyevent 4` | AutoX `press("back")` | Implemented; live invocation not part of this task. |
| Power/sleep keyevents | `input keyevent 26`, `keyevent keycode_power`, `keyevent keycode_sleep` | None; explicitly rejected | Must never be used. |
| Caption entry | `input keycombination 113 29`, `input keyevent 279` | AutoX focused-editable `ACTION_SET_TEXT` + readback | Hermetic support; live MBS composer validation prohibited here. |
| MediaStore query | content query | AutoX `media_query` | Device-verified. |
| MediaStore insert/delete | content insert/delete | AutoX `media_insert`/`media_delete` | Device-verified with cleanup; MBS picker visibility unknown. |
| Boot id | `/proc/sys/kernel/random/boot_id` | Same local read | Device-verified. |
| Termux media scan / wake lock | `termux-media-scan`, `termux-wake-lock` | Same Termux-local mechanisms | No Shizuku required; not changed in this task. |

---

## 5. Actual-device evidence summary

- Shizuku package installed; rish executable present; service unavailable (`Server is not running`, exit 1).
- AutoX package `org.autojs.autoxjs.v6` installed; capability probe reported all required APIs supported.
- AutoX bridge `device_state` succeeded:
  - `screen_on=true`
  - `display_state=2`
  - boot ID `9204fe16-ba00-4028-8d66-091b3544070b`
  - keyguard `locked=false`, `secure=false`, `available=true`
  - foreground `com.termux`
  - network Wi-Fi connected
- AutoX `wake` succeeded with `method=already_on`.
- AutoX `system_settings` verified `accelerometer_rotation=0`, `user_rotation=0`; `screen_off_timeout` is not allowlisted.
- AutoX `package_info` verified MBS installed/launchable, version `580.0.0.64.106`.
- AutoX `launch_app` launched MBS root; foreground became `com.facebook.pages.app/...BizAppRootActivity`; execution returned safely to Termux. No composer or publish control was opened.
- AutoX UI hierarchy captured successfully for Termux.
- AutoX screenshot attempt failed with `SCREENSHOT_PERMISSION_REQUIRED`.
- MediaStore insert/query/delete verified with a harmless 32×32 PNG; the test row was deleted.
- AutoX script continued after Termux was foregrounded and completed its bounded shell probe.
- Termux `RUN_COMMAND` intent from AutoX accepted at `startService` level but produced no command output; Termux logged a plugin execution error.

---

## 6. Unattended execution results

### Verified

- Repeated AutoX script launches completed with distinct request IDs and structured result files.
- An AutoX script survived Termux being foregrounded and completed after a 3-second wait.
- The supervisor ran in isolated `--probe-only --dry-run --once` mode with:
  - `probe_only=true`
  - `probe_device=false`
  - `cycles_executed=0`
  - `last_run_id=null`
  - `last_cycle_at=null`
  - `workflow_active=false`
  - final status `STOPPED`
- Hermetic supervisor tests verified single-instance behavior, exact `run_id`, startup grace, no catch-up, and no overlapping workflow in the focused suite.

### Not verified / unknown

- AutoX application restart survival.
- Device reboot survival / Termux:Boot recovery.
- Off-to-on wake transition.
- Secure keyguard branch.
- Non-secure keyguard dismissal.
- Unattended MBS background activity start reliability.
- MBS composer caption entry and live publication flow.
- MBS gallery picker visibility of MediaStore rows.
- Full parity of `dumpsys`, `settings`, `pm`, `wm`, and `cmd package` reads.

Unknown capabilities are not classified as supported.

---

## 7. Screenshot limitations

- AutoX 6.5.5 accessibility screenshot remains unavailable in this configuration. The live device attempt returned `SCREENSHOT_PERMISSION_REQUIRED`.
- Prior feasibility work found `AccessibilityService.takeScreenshot()` unavailable: AutoX 6.5.5 lacks `android:canTakeScreenshot="true"` and capability bit `0x80`; observed capability mask was `0x29`.
- The documented Termux `RUN_COMMAND` route produced no screenshot or output; mandatory `allow-external-apps=true` is not currently enabled.
- The historical Shizuku command is known: `screencap -p /sdcard/socialai_zero_capture.png && sha256sum /sdcard/socialai_zero_capture.png`. It was not revalidated live because the Shizuku service is not running.
- No screenshot evidence was fabricated. A UI hierarchy is not treated as visual proof.
- Screenshot-dependent operations must remain blocked until an operator validates an exact, digest-checked capture on the device.

---

## 8. Test results

### Focused relevant hermetic suite

Command:

```sh
python -m unittest \
  tests.test_shizuku_reliability \
  tests.test_device_wake_controller \
  tests.test_device_readiness \
  tests.test_boot_wait \
  tests.test_media_indexer \
  tests.test_autox_device_agent \
  tests.test_supervisor \
  tests.test_android_control_dry_run \
  tests.test_android_control_orientation \
  tests.test_capture_screen \
  tests.test_x_hierarchy_capture \
  tests.test_foreground_guard
```

Result: **Ran 184 tests — 181 passed, 1 failure, 2 errors.**

| Module | Tests | Result |
|---|---:|---|
| `tests.test_shizuku_reliability` | 21 | 1 error (HEAD test expects Shizuku classified screenshot runner; starting worktree is AutoX-only) |
| `tests.test_device_wake_controller` | 12 | OK |
| `tests.test_device_readiness` | 10 | OK |
| `tests.test_boot_wait` | 3 | OK |
| `tests.test_media_indexer` | 8 | OK |
| `tests.test_autox_device_agent` | 18 | OK |
| `tests.test_supervisor` | 21 | OK |
| `tests.test_android_control_dry_run` | 7 | OK |
| `tests.test_android_control_orientation` | 39 | OK |
| `tests.test_capture_screen` | 5 | OK |
| `tests.test_x_hierarchy_capture` | 15 | 1 failure, 1 error (same screenshot-transport mismatch) |
| `tests.test_foreground_guard` | 25 | OK |

The three failures/errors reproduce the pre-existing mismatch between unmodified HEAD screenshot tests and the AutoX-only worktree baseline. They are not caused by the investigation and were not “fixed” by changing production code.

### Full forced-dry-run suite

Command:

```sh
PUBLISHING_ENABLED=1 PUBLISHING_DRY_RUN=1 \
  python -m unittest discover -s tests -p 'test_*.py' -q
```

Result: **Ran 1779 tests — 1771 passed, 4 failures, 3 errors, 1 skipped.**

Observed failures/errors:

- `setUpClass (test_full_automation_e2e.FullAutomationE2ETests)`: `validate_foreground() got an unexpected keyword argument 'run_rish'`
- `test_capture_screen_uses_classified_runner`: HEAD Shizuku-runner expectation vs AutoX-only worktree
- `test_verified_screenshot_is_saved`: same screenshot mismatch
- `test_swapped_screenshot_fails_closed`: same screenshot mismatch
- `test_candidate_multi_node_capture_promotes_only_with_proof`: `NEEDS_REVIEW` vs expected promotion
- `test_candidate_proof_preserves_provenance_and_promotes_completeness`: `TRUNCATED` vs expected `COMPLETE`
- `test_stage_names_and_resume_behaviour_are_preserved`: `6 != 8`

These are unrelated baseline/worktree drift items; no production safeguard was weakened to make them pass.

### Isolated supervisor probe

Command used isolated heartbeat/lock/state/report paths under `/data/data/com.termux/files/usr/tmp/opencode/supervisor_probe/` with `--probe-only --dry-run --once`.

Result: clean `STOPPED` report with zero cycles, no `run_id`, no readiness workflow, and no publication action.

---

## 9. Protected hash comparison

All five protected files matched exactly before and after all investigation activity. No unexpected hash change occurred. If any had changed, the investigation would have stopped.

---

## 10. Explicit final architecture decision

### **RETAIN SHIZUKU + AUTOX HYBRID ARCHITECTURE**

This is **OUTCOME B — REPLACEMENT NOT VERIFIED**.

At least one essential capability fails or remains unknown:

- AutoX `shell()` runs as AutoX UID, not Termux UID.
- Termux environment, PATH, and project directory are not available through AutoX shell.
- Documented Termux `RUN_COMMAND` did not execute the bounded command on-device.
- Mandatory `allow-external-apps=true` is not enabled.
- AutoX cannot write rotation settings or apply WM rotation lock.
- AutoX cannot provide validated screenshot evidence in this configuration.
- Screen-off timeout and privileged `dumpsys/settings/pm/wm/cmd` diagnostics are not replaced.
- Off-to-on wake, secure-keyguard behavior, app restart, reboot recovery, and MBS picker/composer parity remain unverified.
- AutoX shell lacks native exit status and demonstrated timeout enforcement.

Therefore AutoX + Termux has **not** replaced Shizuku/rish for every required Android operation. Unknown capabilities are not supported. No migration plan for removing Shizuku was prepared.

---

## 11. Remaining blockers and required follow-up

1. **Shizuku service:** start and authorize Shizuku for Termux manually; do not automate permission dialogs. rish must return a bounded marker successfully before hybrid live validation can proceed.
2. **Termux external apps:** if the operator chooses to investigate `RUN_COMMAND` further, enable `allow-external-apps = true` intentionally and re-run the same harmless probe. This report did not modify the setting.
3. **Screenshot:** obtain a validated, digest-checked capture from an explicitly approved transport. Until then, screenshot-dependent operations remain blocked.
4. **Privileged operations:** keep wake/display/keyguard/settings/diagnostics/package/system operations on the Shizuku/rish path or fail closed.
5. **UI operations:** keep MBS foreground interaction, hierarchy, focus-aware text entry, tap/scroll, attachment picker, and content-section verification on AutoX Accessibility. Do not substitute shell coordinate automation.
6. **Unattended lifecycle:** validate AutoX app restart, device reboot recovery, off-to-on wake, keyguard branch behavior, and background MBS launch only in isolated safe tests.
7. **Publication safeguards:** Policy v2 fingerprint, global daily cap, preflight, identity fingerprint, reservation lifecycle, single Publish/Share, uncertain no-retry, content-section-only verification, and proof-gated reconciliation remain unchanged.
8. **Test baseline:** reconcile the pre-existing HEAD/worktree mismatches in separate work; do not weaken safeguards to force green tests.
9. **Phase 7:** remains unauthorized. Do not uninstall or disable Shizuku, do not remove rish, and do not declare replacement successful.

**Migration status: STOPPED. Production architecture remains Shizuku + AutoX hybrid.**
