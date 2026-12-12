# Shizuku + AutoX Hybrid Architecture Restoration Report

Date: 2026-11-30  
Repository: `/data/data/com.termux/files/home/SocialAI-Zero`  
Architecture decision: **OUTCOME B — replacement not verified; retain Shizuku + AutoX hybrid.**

## 1. Historical architecture recovered

The authoritative recoverable known-good Shizuku/rish implementation was:

- `backups/autox_20261128/android_control.py`

Git HEAD was only an early 2026-11-20 baseline and did not contain the mature
Shizuku/rish transport. The backup above contains the bounded rish process
execution, process-group cleanup, serialized lock, read-only retry, digest-checked
screenshot/hierarchy capture, rotation writes, launcher resolution, and app launch
behavior used as the restoration reference.

The restoration was selective. The current hybrid seam was retained:

- `_run_device_command()`
- `_invoke_device_command()`
- `_run_device_command_read_only()`
- `_is_privileged_command()`
- AutoX error taxonomy with Shizuku compatibility aliases
- `query_media_store()`
- structured screenshot validation
- forbidden power/sleep keyevent denylist

## 2. Exact files and functions changed

### `android_control.py`

Restored real Shizuku/rish transport:

- Imports: `os`, `signal`, `subprocess`.
- Constants: `SHIZUKU_PACKAGE`, `RISH = $HOME/bin/rish`, `RISH_PROBE_MARKER`,
  `SHIZUKU_SCREENSHOT_COMMAND`, `SHIZUKU_SCREENSHOT_VALIDATED = False`.
- Error classes: real `ShizukuError`, `ShizukuUnavailableError`,
  `ShizukuAuthorizationError`, `ShizukuTimeoutError`, `ShizukuCommandError`,
  `ShizukuOutputError`.
- `_safe_output()`, `_authorization_marker()`.
- `_terminate_process_group()`.
- `_invoke_rish()`: absolute rish path, executable check, forbidden keyevent
  check, `Popen(start_new_session=True)`, process-group kill/reap, timeout
  classification.
- `_run_rish()`: validation, serialization, classification.
- `_run_rish_read_only()`: bounded one-retry transport recovery.
- `_probe_shizuku()`: fail-closed executable/package/service/authorization
  probe.
- `_is_privileged_command()`: routes privileged commands to rish.
- `_invoke_device_command()`: hybrid routing.
- `_run_device_command()`: hybrid routing.
- `capture_screen()`: historical digest-checked rish command, blocked until
  operator validation.
- `ensure_auto_rotate_disabled()`: restores settings writes and
  `wm user-rotation lock 0`.

AutoX remains the transport for application-level UI operations:

- `input tap`, `input swipe`, `input keyevent 4`
- accessibility hierarchy capture
- package launch via AutoX
- MediaStore query
- caption/attachment paths through the AutoX bridge

### `android/device_wake_controller.py`

Restored hybrid wake controller:

- Shizuku/rish is primary for probe, display power state, wake keyevent,
  keyguard dismissal, and screen-off timeout writes.
- AutoX independently verifies device state/keyguard/accessibility.
- `probe_transport()` requires both transports.
- `probe_shizuku()` probes only rish.
- `read_display_state()` parses `dumpsys power`/`dumpsys display` and confirms
  against AutoX.
- `wake()` uses `input keyevent KEYCODE_WAKEUP` only after verified asleep
  state.
- `dismiss_non_secure_keyguard()` uses `wm dismiss-keyguard` only for a
  provably non-secure keyguard.
- Display-on session reads/writes/restores `screen_off_timeout`.
- `restore_orphaned_timeout()` restores stale state.
- No power/sleep toggle keyevent is ever emitted.

### `android/boot_wait.py`

- Boot wait now requires both hybrid transports.
- Legacy aliases retained.

### Tests

Updated/added hermetic tests:

- `tests/test_device_wake_controller.py`
- `tests/test_capture_screen.py`
- `tests/test_x_hierarchy_capture.py`
- `tests/test_android_control_orientation.py`
- `tests/test_shizuku_reliability.py`
- `tests/test_shizuku_rish_transport.py` (new)

## 3. Shizuku/rish transport restoration evidence

- `RISH` is fixed to `$HOME/bin/rish`.
- `rish -c` is the only execution form.
- Missing/non-executable rish fails closed.
- Forbidden power/sleep keyevents are rejected before execution.
- Process execution uses `start_new_session=True` and process-group cleanup.
- Timeouts raise `ShizukuTimeoutError`.
- Nonzero exits raise `ShizukuCommandError`.
- Authorization markers raise `ShizukuAuthorizationError`.
- Service unavailable markers raise `ShizukuUnavailableError`.
- `_probe_shizuku()` verifies package, marker, service, and authorization.
- Read-only retry is bounded to 2 attempts.

Live device check performed:

```text
$ $HOME/bin/rish -c "pm list packages moe.shizuku.privileged.api && echo socialai-rish-probe"
Server is not running
EXIT=1
```

Shizuku is installed but the service is currently not running/authorized. Therefore
the milestone cannot claim live rish success. No Shizuku start, grant, uninstall,
or bypass was attempted.

## 4. AutoX UI transport preservation evidence

AutoX 6.5.5 remains the application-level UI transport:

- package `org.autojs.autoxjs.v6` is installed.
- Accessibility-based UI automation remains for MBS foreground, hierarchy,
  taps, scrolling, navigation, caption text, readback, attachments, and
  content-section verification.
- The AutoX bridge and digest-versioned script deployment were not replaced.
- Shell coordinate automation was not substituted for AutoX UI operations.
- `_is_privileged_command()` deliberately keeps `input tap`, `input swipe`,
  `input keyevent 4`, `uiautomator dump`, and `am start` on the AutoX path.

## 5. Actual-device test results

- Shizuku package installed: yes (`moe.shizuku.privileged.api`).
- rish wrapper present and executable: yes (`$HOME/bin/rish`, mode `rwx------`).
- rish service available/authorized: **yes** after manual Shizuku start.
  `pm list packages moe.shizuku.privileged.api && echo socialai-rish-probe`
  returned `package:moe.shizuku.privileged.api` and `socialai-rish-probe`, exit 0.
- Harmless read-only rish inspection succeeded:
  `mWakefulness=Awake`, `mHoldingDisplaySuspendBlocker=true`,
  `Display State=ON`, keyguard not showing, not secure.
- `DeviceWakeController.probe_transport()` returned `ok=True`, transport
  `hybrid_shizuku_autox`, both rish and AutoX available.
- `ensure_interactive()` returned `DISPLAY_ALREADY_INTERACTIVE`.
- AutoX package installed and capability probe OK: `org.autojs.autoxjs.v6`.
- AutoX accessibility/device state OK: screen on, display state 2, keyguard not
  showing/secure, network connected.
- MBS harmlessly launched via AutoX (`com.facebook.pages.app`); foreground
  confirmed as MBS; accessibility hierarchy captured (25078 chars); no composer
  marker present; no Publish/Share action performed.
- Returned safely to Termux foreground.
- Termux `settings get secure enabled_accessibility_services` remains denied with
  `SecurityException`; AutoX accessibility was confirmed through the AutoX bridge
  instead.
- Supervisor probe-only rerun with Shizuku available: `STOPPED`, 0 cycles,
  no workflow, no publication.

## 6. Hermetic test results

Focused suites passed:

- `tests.test_shizuku_rish_transport`: 14 tests OK.
- `tests.test_device_wake_controller`: 12 tests OK.
- `tests.test_device_readiness`: 10 tests OK.
- `tests.test_boot_wait`: 3 tests OK.
- `tests.test_capture_screen`: 6 tests OK.
- `tests.test_x_hierarchy_capture`: 15 tests OK.
- `tests.test_shizuku_reliability`: 21 tests OK.
- `tests.test_android_control_orientation`: 39 tests OK.
- `tests.test_foreground_guard`: included in focused runs, OK.
- `tests.test_autox_device_agent`: 102 tests across related AutoX/readiness
  modules OK.

Full repository discovery completed:

- `Ran 1794 tests in 128.401s`
- `FAILED (failures=6, errors=1, skipped=1)`

The six failures and one error are pre-existing/environmental and are not
caused by the hybrid transport restoration:

- `tests.test_meta_publishing` lower-level guard tests require dry-run mode;
  the repository `.env` currently sets `PUBLISHING_ENABLED=1` and
  `PUBLISHING_DRY_RUN=0`. They pass with
  `PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1`.
- `tests.test_full_automation_e2e` fails in its audit harness due an
  interrupted-capture resume-state assertion.
- `tests.test_multi_node_hierarchy_capture` reports `NEEDS_REVIEW` instead of
  `CAPTURE_COMPLETE_VERIFIED` in two proof-promotion cases.

Focused hybrid-transport suites listed above all pass. No publication safeguard
was weakened to obtain green tests.

## 7. Supervisor probe-only result

Isolated supervisor run:

```text
python supervisor.py --probe-only --probe-device --dry-run --once \
  --heartbeat-path .../hb.json --lock-path .../lock \
  --state-path .../state.json --report-path .../report.json
```

Result:

- `status`: `STOPPED`
- `cycles_executed`: `0`
- `last_run_id`: `null`
- `workflow_active`: `false`
- No workflow or publication cycle was executed.

## 8. Protected hash comparison

All protected hashes remain unchanged:

- `publishing_records.json`: `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347`
- `publish_reconciliation_records.json`: `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362`
- `live_publish_reservation_history.json`: `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990`
- `live_publish_lifecycle.json`: `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828`
- `final_publish_reconciliation_summary.json`: `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c`

No staging, commit, push, reset, or destructive Git operation was performed.

## 9. Remaining limitations

- Live rish device operations now succeed after manual Shizuku start/authorization.
- Screenshot capture remains blocked by `SHIZUKU_SCREENSHOT_VALIDATED = False`
  until an operator validates the historical `screencap` command on this device.
- Wake/keyguard/timeout behavior is hermetically tested but not live-validated.
- MBS package installation was not independently confirmed from the unprivileged
  shell; readiness uses the AutoX-backed checker.

## 10. Recommended next milestone

1. Start and authorize Shizuku manually (no automation of dialogs).
2. Run `rish -c 'pm list packages moe.shizuku.privileged.api && echo socialai-rish-probe'`.
3. Perform harmless read-only rish display/keyguard inspection.
4. Perform controlled wake test and return to Termux.
5. Validate the historical screenshot command and set
   `SHIZUKU_SCREENSHOT_VALIDATED = True` only after evidence.
6. Confirm AutoX accessibility and MBS foreground/navigation.
7. Keep publication safeguards and scheduler untouched.
