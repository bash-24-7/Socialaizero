# SocialAI Zero — Termux:Boot and Reboot Verification Report

**Date:** 2026-12-02  
**Scope:** Termux:Boot availability/installation readiness, boot-script safety hardening, safe dry-run validation, reboot-readiness checklist.  
**No live publishing. No production supervisor activation. No protected production mutation.**

## 1. Executive status

| Area | Status | Evidence |
|---|---|---|
| Scheduler hardening (Workstream A) | **COMPLETE / TEST GREEN** | Prior report: 1828 tests OK (1 skipped); protected hashes unchanged. Not re-run. |
| Boot script configured in repo and `~/.termux/boot/` | **CONFIGURED** | Byte-identical SHA-256 `9f1f50bd03a702cc31c8d61e113564e76ea6bc43f7f5326d4576f90762ddf359`. |
| Boot script safe default (no production launch) | **TESTED (isolated)** | `tests/test_boot_wait.py` 5 tests OK; default path uses `--probe-only --dry-run --once` with isolated state. |
| Termux:Boot package installed | **NOT INSTALLED / BLOCKED** | `pm list packages` shows no `com.termux.boot`; `dumpsys package com.termux.boot` empty. |
| Real reboot recovery | **NOT VERIFIED** | No reboot performed. Cannot be claimed without actual reboot evidence. |
| Production supervisor | **NOT STARTED** | `supervisor.py --status` => STOPPED; no supervisor process. |
| Live publishing | **NOT PERFORMED** | No publish/share tap, no reservation/reconciliation/counter mutation. |

**Classification:** `CONFIGURED / DRY-RUN TESTED / REBOOT NOT VERIFIED / EXTERNAL PREREQUISITES PENDING`

## 2. Current device/runtime state (read-only)

- **Device:** Redmi Note 9S, Android 13 / SDK 33.
- **Termux:** `com.termux` 0.119.0-beta.3 (1022), F-Droid release, installer `com.android.packageinstaller`.
- **Termux:Boot:** **absent**.
- **Shizuku package:** installed (`moe.shizuku.privileged.api`), but **server not running**; `rish` probe returns `Server is not running`.
- **rish:** present at `$HOME/bin/rish` (`rish_shizuku.dex` present), wrapper targets `com.termux`.
- **AutoX:** `org.autojs.autoxjs.v6` installed.
- **MBS:** `com.facebook.pages.app` installed.
- **Battery/device idle:** Termux appears in deviceidle whitelist (`user,com.termux,10525`). Full appops/dumpsys restricted by Android shell permissions.
- **Boot script locations:**
  - `~/SocialAI-Zero/termux_boot_socialai_zero.sh`
  - `~/.termux/boot/socialai-zero-supervisor.sh` (identical)
- **Supervisor:** STOPPED, stale heartbeat from 2026-11-29, no process, `cycles_executed=0`, `active_run_id=null`.
- **Protected hashes (unchanged):**
  - `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347  output/publishing/publishing_records.json`
  - `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362  output/publishing/publish_reconciliation_records.json`
  - `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990  output/publishing/live_publish_reservation_history.json`
  - `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828  output/publishing/live_publish_lifecycle.json`
  - `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c  output/publishing/final_publish_reconciliation_summary.json`
  - `5e6e541a78e56d74cd5c6eda8102f1270d82c9e4207144c850fa01d6068a0a77  output/analysis/automation_scheduler_state.json`

## 3. Termux:Boot installation evidence / blocker

### 3.1 Trusted source and signature match

Termux:Boot 0.8.1 (versionCode 1000) was located from the official F-Droid repository metadata:

- Source: `https://f-droid.org/repo/com.termux.boot_1000.apk`
- F-Droid index sha256: `6f7cf9b94f539d3efd4af3544ff819947b49395275d8cfa7e5f80de14f3d9cf8`
- Downloaded APK sha256: `6f7cf9b94f539d3efd4af3544ff819947b49395275d8cfa7e5f80de14f3d9cf8` (**match**)
- APK signing cert SHA-256 (extracted from APK): `228fb2cfe90831c1499ec3ccaf61e96e8e1ce70766b9474672ce427334d41c42`
- Installed Termux APK (`/storage/emulated/0/Download/com.termux_1022.apk`, present on device) signing cert SHA-256: `228fb2cfe90831c1499ec3ccaf61e96e8e1ce70766b9474672ce427334d41c42` (**match**)

This confirms the F-Droid Termux:Boot APK is from the same signing identity as the installed Termux APK. **No mismatched APK was installed.**

### 3.2 Installation status

`com.termux.boot` is **not installed**. Installation requires user interaction (Android Package Installer confirmation). I did **not** install it silently.

### 3.3 Exact manual installation steps (safe)

1. Verify the downloaded APK exists and hash matches:
   ```bash
   sha256sum /data/data/com.termux/files/usr/tmp/opencode/termux_boot_install/com.termux.boot_1000.apk
   # expected: 6f7cf9b94f539d3efd4af3544ff819947b49395275d8cfa7e5f80de14f3d9cf8
   ```
2. Open installer (requires user tap to confirm install):
   ```bash
   termux-open /data/data/com.termux/files/usr/tmp/opencode/termux_boot_install/com.termux.boot_1000.apk
   ```
   Alternatively install from F-Droid app if you use the same F-Droid-signed Termux channel.
3. After install, verify:
   ```bash
   pm list packages | grep com.termux.boot
   ```
4. Launch Termux:Boot once so Android registers it (if required by your ROM), then grant any requested boot/startup permission.
5. Disable battery optimization / allow background startup for Termux and Termux:Boot per ROM settings (manufacturer-specific; cannot be fully automated safely here).

**Do not claim Termux:Boot installed until `pm list packages` shows `com.termux.boot`.**

## 4. Boot-script hardening (implemented)

File: `termux_boot_socialai_zero.sh` (also copied identically to `~/.termux/boot/socialai-zero-supervisor.sh`).

### Safety properties

- **Fail-safe default:** starts supervisor in `--probe-only --dry-run --once` with isolated state/heartbeat/report/lock paths. It does **not** start production scheduling.
- **Production arm required:** non-probe production boot only if `SOCIALAI_BOOT_PRODUCTION=1` or arm marker `output/analysis/ENABLE_PRODUCTION_SUPERVISOR_BOOT` exists. This is **not** the authorized reboot validation path.
- **No catch-up:** supervisor startup grace and no-catch-up invariants remain in `supervisor.py`; boot script does not execute missed triggers.
- **No direct publishing:** boot script only waits for readiness and launches supervisor via existing launcher.
- **Single instance:** `flock -n` on `output/analysis/termux_boot.lock`; second invocation exits `BOOT_ALREADY_ACTIVE`.
- **Accurate blocker reporting:** boot wait failure reports actual `error_code` from `android.boot_wait` (e.g. `SHIZUKU_UNAVAILABLE`), not hardcoded AutoX.
- **Idempotent metadata:** boot metadata JSON updated atomically; re-entry recorded.
- **Logging:** appends startup/blocker events to `output/analysis/termux_boot.log`; no secrets.
- **Absolute/predictable paths:** uses `$HOME/SocialAI-Zero` default, sets PATH, `cd` before work.
- **Dependency fail-closed:** missing python or readiness blocker exits without starting supervisor.

## 5. Dry-run / isolated validation (TESTED)

| Check | Result | Evidence |
|---|---:|---|
| `bash -n termux_boot_socialai_zero.sh` | PASS | syntax=0 |
| `bash -n termux_supervisor_launch.sh` | PASS | syntax=0 |
| Boot script hash repo == `~/.termux/boot/` | PASS | `9f1f50bd...` identical |
| `tests/test_boot_wait.py` | **5 OK** | includes default fail-safe probe-only, actual blocker code, single-instance |
| Isolated supervisor probe-only dry-run once | PASS | STOPPED, `probe_only=true`, `cycles_executed=0`, isolated temp paths |
| `android.boot_wait --attempts 1 --delay 0` on current device | **Fail-closed (expected)** | `SHIZUKU_UNAVAILABLE`, exit 3; no supervisor started |
| Production files unchanged | PASS | all 6 protected hashes unchanged |

## 6. Pre-reboot checklist (must be satisfied before any real reboot test)

**Current checklist status: NOT READY FOR REBOOT VERIFICATION** (Termux:Boot not installed; Shizuku server not running; AutoX accessibility not verified).

Before reboot, confirm:

- [ ] `com.termux.boot` installed from trusted, signature-matched source.
- [ ] `~/.termux/boot/socialai-zero-supervisor.sh` identical to repo script and hash recorded.
- [ ] No production supervisor process running (`ps` + `supervisor.py --status`).
- [ ] No active/uncertain production run (`active_run_id=null`, no CLAIMED/RUNNING, no uncertain runs).
- [ ] No active reservation (live_publish_reservation_history has no active-like entries).
- [ ] Publishing remains disabled in `.env` (do not print values; check booleans only).
- [ ] Protected hashes recorded (the 6 files above).
- [ ] Shizuku service running and `rish` probe passes as the expected Termux identity.
- [ ] AutoX accessibility enabled and responsive.
- [ ] User can regain access to Termux after reboot (screen unlock, no unattended keyguard assumption).
- [ ] Boot script remains in fail-safe probe-only mode (no production arm marker/env).

**I did not trigger a reboot.** A real reboot requires manual action on this device. After you install Termux:Boot and satisfy the checklist, reboot the device manually, then I can perform post-reboot read-only verification.

## 7. Post-reboot verification plan (to run only after actual reboot)

1. Confirm boot log/metadata show Termux:Boot executed the script.
2. Confirm no duplicate supervisor process and flock prevented re-entry.
3. Confirm Shizuku/rish and AutoX readiness after boot.
4. Confirm supervisor heartbeat is probe-only/STOPPED-after-once or safe expected state; no production cycles executed.
5. Confirm `active_run_id` unchanged/null, no new claimed runs, no publication/reservation/reconciliation/counter mutations.
6. Compare all 6 protected hashes to pre-reboot values.
7. Classify as **VERIFIED AFTER REBOOT** only with concrete evidence.

## 8. Failure/recovery coverage (safe)

- **Shizuku unavailable:** boot wait returns `SHIZUKU_UNAVAILABLE`, exit 3; boot script records blocker and does not start supervisor. Tested by isolated unit and live probe.
- **AutoX unavailable / dependency unavailable:** blocker propagated; supervisor not started. Covered by unit tests.
- **Duplicate launch:** flock/idempotent lock exits with `BOOT_ALREADY_ACTIVE`. Tested.
- **Boot script failure:** set -u + explicit checks; no unsafe fallback to production.
- **Lock contention:** supervisor uses non-blocking flock; returns ALREADY_RUNNING. Existing supervisor tests cover.
- **Unexpected termination:** supervisor writes heartbeat; recovery path fail-closed (existing tests).

No production state was corrupted for testing.

## 9. Stop conditions observed

- **Termux:Boot absent** — external blocker. Installation instructions provided; no untrusted source used.
- **Shizuku server not running** — `rish` probe fails; boot wait correctly fail-closed. No authorization bypass.
- **.env not in safe production-boot publishing state** — boot default hardened to probe-only so reboot cannot activate production publishing.
- **No reboot performed** — cannot claim reboot recovery.

## 10. Remaining manual steps (operator)

1. Install Termux:Boot (signature-matched F-Droid APK) and verify package.
2. Start/authorize Shizuku and confirm `~/bin/rish -c 'id'` works.
3. Enable/verify AutoX accessibility service.
4. Disable battery optimization/background restrictions for Termux, Termux:Boot, AutoX, Shizuku as needed.
5. Reboot device manually for real verification.
6. After reboot, run post-reboot verification checklist and update this report with evidence.
7. Only after explicit operator authorization: run supervised probe-only supervisor, then consider production startup. Keep `PUBLISHING_ENABLED=0` and `PUBLISHING_DRY_RUN=1` until a separately authorized live action.

**Production supervisor remains stopped. Production launcher not invoked. No live MBS publication performed.**
