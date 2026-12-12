# SOCIALAI ZERO — SHIZUKU POST-REBOOT RECOVERY REPORT

**Date:** 2026-12-02 (post-reboot)  
**Scope:** Diagnose and resolve why Shizuku does not automatically run after a real Android reboot, preserving the Shizuku + AutoX + Termux architecture.  
**Constraints honored:** No root; no authentication/lock-screen bypass; no hidden permission escalation; no ADB pairing/undocumented service manipulation; no unbounded/repeated startup loops; no production scheduler while Shizuku unavailable; boot script remains fail-closed and probe-only by default.  
**Reference:** `SOCIALAI_ZERO_POST_REBOOT_VERIFICATION_REPORT.md` (latest verification report).

---

## Finish status

**BLOCKED — user action required**

Shizuku is currently running and verified (see § Shizuku service-start evidence), and the boot fails closed correctly when it is down. However, Shizuku does **not** auto-start after an Android 13 reboot; the operator must manually start the Shizuku app, enable wireless debugging, and authorize Termux after every reboot before the supervisor can proceed. Full unattended post-reboot recovery is **not** achievable under the stated constraints, and is not claimed. The fix implemented makes this failure visible and actionable rather than silent.

---

## 1. Root cause

**Shizuku does not survive a real Android 13 reboot.** On this device (Redmi Note 9S, Android 13 / SDK 33), after reboot:

- Package `moe.shizuku.privileged.api` remains installed (`pm path` works), but the Shizuku **server/binder is not running**.
- `$HOME/bin/rish -c 'id'` → `Server is not running` (rc=1) until Shizuku is manually started and authorized.

**Nothing in the codebase attempts to auto-start Shizuku.** This is by design and required by the constraints:
- `android_control.py:590-591` docstring: *"This does not start, configure, grant permission to, or otherwise bypass Shizuku."*
- `boot_wait.py:6-7` docstring: *"Shizuku is never started or authorized here."*
- `device_wake_controller.py:12-13`: *"It never starts, configures or grants Shizuku, never uses root, and never automates a permission dialog."*

A search of all `.py` and `.sh` files found **no** `shizuku start`, `am start` of Shizuku, `start-service`, wireless debugging trigger, ADB pairing, `service call`, `appops`, `su`, or `cmd deviceidle` in repository code. (A one-time manual `cmd deviceidle whitelist` was documented in `FINAL_SHIZUKU_DEVICE_RELIABILITY_REPORT.md`, not in code.)

**Conclusion:** The boot script correctly detects Shizuku unavailability (bounded wait, exit 3, `BOOT_BLOCKED`) and refuses to start the supervisor — this is safe fail-closed behavior. The residual issue is a **platform limitation**, not a code bug: Android 13 does not keep Shizuku running across reboot, and no code path (nor any permitted code path) can start it automatically. Manual user action is required after every reboot.

---

## 2. Agents and skills actually used

No separate OpenCode agent or skill with Shizuku/Android/Termux specialization exists in this environment. The following were used instead:

| Resource | Role | Outcome |
|----------|------|---------|
| `code-explorer` subagent (ses_dc820c202ffe2DeusJOq6C1e5a) | Independent investigation: Shizuku lifecycle, boot behavior, Termux:Boot integration, readiness controller | Confirmed no Shizuku auto-start code exists; boot fails closed correctly; bounded wait exits with blocker; AutoX cannot fully replace Shizuku |
| `python-reviewer` subagent (ses_dc820c201ffeyQk50PJIyPfaRy) | Independent review: readiness controller fail-closed/timeout behavior, flock idempotency, process cleanup | Confirmed boot_wait bounded (20×15s), exit 3, no supervisor on blocker; flock released on exit; no unbounded loops |
| `security-reviewer` subagent (ses_dc820c1f6ffeaZBgjTXOL14u69) | Independent security/safety review | Confirmed no auth bypass, no privilege escalation, keyguard fails closed on secure keyguard; recommended actionable blocker guidance |
| `opencode` skill | OpenCode V2 documentation reference | Only OpenCore documentation available; no specialist skill exists. This limitation is documented explicitly per instructions. |

No agent names, skills, or capabilities were invented.

---

## 3. Independent review findings

The `security-reviewer` agent challenged the design before implementation. Key findings (all constraints satisfied):

| Constraint | Status | Evidence |
|------------|--------|----------|
| No root | PASS | No root used anywhere |
| No auth/lock-screen bypass | PASS | Secure keyguard → `SECURE_AUTH_REQUIRED` (`device_wake_controller.py:487`); forbidden keyevents blocked (`android_control.py:537-544`, `device_wake_controller.py:93-98`) |
| No hidden permission escalation | PASS | Shizuku not auto-started/authorized (`android_control.py:590-591`) |
| No broadening Termux permissions | PASS | No permission modifications |
| No blind ADB pairing | PASS | No ADB used anywhere |
| No repeated startup loops / unbounded waits | PASS | `boot_wait` bounded (20 attempts); flock idempotency (`termux_boot_socialai_zero.sh:66-86`) |
| No production scheduler while Shizuku unavailable | PASS | `boot_wait` blocks startup; supervisor device gate defers cycles |
| Preserve Shizuku + AutoX hybrid | PASS | `probe_transport` requires both (`device_wake_controller.py:257-309`) |
| `supervisor.py` sole persistent scheduler | PASS | Only `supervisor.py` runs as scheduler |
| Boot script fail-closed, probe-only default | PASS | Default path uses `--probe-only --dry-run --once` |

The reviewer's recommended changes (actionable blocker guidance, accurate transport field) were implemented as the smallest justified fix. No constraint was violated.

---

## 4. Diagnosis before change (confirmed)

| Question | Answer |
|----------|--------|
| Why Shizuku doesn't survive reboot | Android 13 stops the Shizuku server; nothing restarts it (by design) |
| Startup requires manual wireless-debugging activation | Yes — Shizuku app must be launched, wireless debugging enabled, Termux authorized (cannot be automated) |
| Supported user-authorized restart procedure | Launch Shizuku app → enable wireless debugging → grant Termux (`com.termux`) authorization → `rish -c 'id'` returns `uid=2000(shell)` |
| Termux:Boot detects Shizuku unavailability without hanging | Yes — bounded wait (20×15s ≈ 5 min max), exit 3 |
| Bounded wait exits correctly with clear blocker | Yes — `BOOT_BLOCKED`, blocker JSON, exit 3, supervisor not started (verified in real post-reboot) |
| AutoX operational independently | Partially — UI/accessibility works; privileged ops (wake, settings, screencap, rotation lock) still need Shizuku |
| Unsafe boot assumptions about startup order | Assumes Shizuku already running at reboot; requires both transports; no AutoX-only degraded boot |

---

## 5. Files changed and why

Three files were touched. None are protected state (`.env`, scheduler/production state, publication/reconciliation/reservation/lifecycle records are untouched).

### 5.1 `termux_boot_socialai_zero.sh` (modified — the fix)

**Why:** The boot script's blocker file/log contained only `detail: 'supervisor_not_started'` with no guidance for the operator. After a reboot with Shizuku down, the user had no actionable message explaining what to do.

**Change:** Enhanced the `BOOT_BLOCKED` blocker `detail` field with an actionable message naming the exact manual user action (start Shizuku app, enable wireless debugging, authorize Termux). Added a distinct `SHIZUKU_UNAUTHORIZED` branch and a clearer log line (`shizuku_not_available`). Supervisor is still **not** started; exit code remains 3.

### 5.2 `android/boot_wait.py` (modified — diagnostic accuracy)

**Why:** On failure, `boot_wait` hardcoded `"transport": "autox_accessibility"` even when Shizuku was the failed transport, making diagnostics misleading (flagged by security-reviewer).

**Change:** The `transport` field now reflects the prober's actual transport (`last.get("transport", "autox_accessibility")`) so the blocker/report accurately names `hybrid_shizuku_autox` when Shizuku+AutoX was probed.

### 5.3 `tests/test_shizuku_post_reboot_recovery.py` (new — regression tests)

**Why:** Cover the recovery scenarios hermetically (no device, no Shizuku, no production process).

**Tests added (10):** unavailable Shizuku → safe blocker; unauthorized Shizuku → distinct code; bounded wait terminates (no unbounded loop); boot script exits 3 and does not start supervisor; blocker detail names the manual user action; flock prevents repeated boot invocation (idempotency); available Shizuku → ready; AutoX capability probe independent of Shizuku; secure keyguard cannot be dismissed (no auth bypass); forbidden power/sleep keyevents rejected by rish.

---

## 6. Tests run and results

All tests run with `python3 -m unittest` (hermetic; no device commands, no Shizuku service, no production process). `pytest` is not available on this platform, so `unittest` was used.

| Test file | Tests | Result |
|-----------|-------|--------|
| `tests/test_boot_wait.py` | 5 | OK |
| `tests/test_shizuku_reliability.py` | 21 | OK |
| `tests/test_shizuku_rish_transport.py` | 14 | OK |
| `tests/test_device_wake_controller.py` | 12 | OK |
| `tests/test_shizuku_post_reboot_recovery.py` (new) | 10 | OK |
| **Total** | **62** | **OK** |

The full 1,828-test suite was **not** rerun; the changed code (boot script + boot_wait) is covered by the related tests above, all passing.

Syntax checks: `bash -n termux_boot_socialai_zero.sh` → OK; `python3 -m py_compile android/boot_wait.py` → OK.

---

## 7. Shizuku service-start evidence

Shizuku **is currently running** (started manually by the operator between the earlier verification and this recovery session). Read-only probes confirm:

```
$ pm path moe.shizuku.privileged.api
package:/data/app/~~O4KGf1b9Gw1dMhD2zlwx3A==/moe.shizuku.privileged.api-.../base.apk

$ python3 -c "from android_control import _probe_shizuku; import json; print(json.dumps(_probe_shizuku(), indent=2))"
{
  "ok": true,
  "error_code": null,
  "transport": "shizuku_rish",
  "rish_path_present": true,
  "rish_executable": true,
  "package_installed": true,
  "service_available": true,
  "authorized": true,
  "marker_verified": true
}

$ python3 -c "from android.device_wake_controller import DeviceWakeController; import json; print(json.dumps(DeviceWakeController().probe_transport(), indent=2))"
{
  "ok": true,
  "error_code": null,
  "transport": "hybrid_shizuku_autox",
  "shizuku": {"ok": true, "error_code": null},
  "autox": {"ok": true, "error_code": null},
  "autox_available": true,
  "screen_on": true,
  ...
}
```

The hybrid transport (`Shizuku + AutoX`) is fully operative right now. After the next reboot, however, Shizuku will again be down until manually started.

---

## 8. "rish" identity and harmless command result

```
$ $HOME/bin/rish whoami
rc=0

$ $HOME/bin/rish -c 'id'
uid=2000(shell) gid=2000(shell) groups=2000(shell),1004(input),1007(log),
 1011(adb),1015(sdcard_rw),1028(sdcard_r),1078(ext_data_rw),1079(ext_obb_rw),
 3001(net_bt_admin),3002(net_bt),3003(inet),3006(net_bw_stats),3009(readproc),
 3011(uhid),3012(readtracefs) context=u:r:shell:s0
rc=0
```

- `rish` works and returns the **expected shell identity**: `uid=2000(shell)`, SELinux context `u:r:shell:s0`.
- The command `id` is harmless/read-only (no state change, no auth bypass).
- Earlier (immediately after reboot, during verification), `rish` returned `Server is not running` (rc=1) — confirming Shizuku was down post-reboot and has since been started manually.

---

## 9. AutoX runtime evidence

AutoX is independently operational **without Shizuku privileges** for application-level UI/accessibility:

```
$ python3 -c "
from autox import device_agent
probe = device_agent.load_capability_probe()
verified = device_agent.verify_capability_probe(probe)
print('probe is None:', probe is None)
print('verified:', verified)
state = device_agent.AutoXDeviceAgent().execute('device_state')
print('device_state ok:', state.get('ok'), 'error_code:', state.get('error_code'))
"
probe is None: False
verified: {'ok': True, 'supported': [...], 'unsupported': {}, 'denied': {}, 'missing': []}
device_state ok: True error_code: None
```

- `pm path org.autojs.autoxjs.v6` → package installed.
- AutoX capability probe verified `ok=True`; supported operations include `device.wakeUp`, `device.isScreenOn`, `click`, `swipe`, `app.launch`, `currentPackage`, `currentActivity`, `captureScreen`, `files.*`, etc.
- AutoX `device_state` returns `ok=True`.
- Limitation: AutoX cannot replace Shizuku for privileged ops (settings, rotation lock, `wm dismiss-keyguard`, `screencap` → `SCREENSHOT_PERMISSION_REQUIRED`). Hybrid architecture retained.

---

## 10. Boot wait behavior

```
$ python -m android.boot_wait --attempts 1 --delay 0
{"ready": false, "attempts": 1, "error_code": "AUTOX_RESULT_REJECTED", ...}
boot_wait rc=3
```

- `boot_wait` is **bounded** (default 20 attempts × 15s delay ≈ 5 min max). No unbounded loop, no hang.
- Exit code: `0` if ready, `3` if not ready.
- On Shizuku unavailability (the real post-reboot case at 2026-12-02T17:45:02Z): `BOOT_BLOCKED error_code=SHIZUKU_UNAVAILABLE supervisor_not_started`, blocker JSON written, **supervisor not started**.
- The boot script's blocker now includes actionable detail (see § Files changed). Boot log shows `BOOT_BLOCKED error_code=<code> shizuku_not_available supervisor_not_started`.
- `restore_orphaned_timeout()` clears stale display-timeout state when `boot_id` changes across reboot (no cross-boot leakage).

---

## 11. Protected-hash comparison

All five protected publication-file hashes remain **unchanged** and match the baseline `PRODUCTION_INTEGRATION_BASELINE_HASHES_2026-11-29.json` exactly:

| File | Current SHA-256 | Baseline match |
|------|-----------------|----------------|
| `output/publishing/publishing_records.json` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` | ✓ |
| `output/publishing/publish_reconciliation_records.json` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` | ✓ |
| `output/publishing/live_publish_reservation_history.json` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` | ✓ |
| `output/publishing/live_publish_lifecycle.json` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` | ✓ |
| `output/publishing/final_publish_reconciliation_summary.json` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` | ✓ |

No publication/reservation/reconciliation/counter mutation occurred. `.env` untouched (`PUBLISHING_ENABLED=1`, `PUBLISHING_DRY_RUN=0` — but the boot script forces `--dry-run`, so publishing cannot go live on the boot path).

**Boot-script hash note:** The repo `termux_boot_socialai_zero.sh` was intentionally modified (the fix), so its hash changed from `9f1f50bd…ddf359` to `a09ca344…e5d1d1`. The installed copy `~/.termux/boot/socialai-zero-supervisor.sh` remains `9f1f50bd…ddf359` until re-synced by the operator (see § Remaining manual actions). This is an expected, documented deployment step — not a regression.

---

## 12. Remaining manual Android actions (user action required)

After **every** reboot, the operator must perform these steps **before** the supervisor can run (none can be automated under the constraints):

1. **Launch the Shizuku app** (its main activity) so the Shizuku service/binder starts.
2. **Enable wireless debugging** in Shizuku settings (Shizuku 13.x on non-rooted devices starts via ADB/wireless debugging; the service persists only until reboot).
3. **Grant Termux (`com.termux`) authorization** in the Shizuku app's authorization screen — this is a user-facing dialog that **cannot** be automated.
4. Verify: `$HOME/bin/rish -c 'id'` → `uid=2000(shell)` (confirms Shizuku + authorization).
5. **(Deployment) Re-sync the fixed boot script:** copy `termux_boot_socialai_zero.sh` to `~/.termux/boot/socialai-zero-supervisor.sh` so Termux:Boot runs the patched version with the actionable blocker on the next boot.
6. Optionally disable battery optimization / allow background startup for Termux, Termux:Boot, Shizuku, and AutoX per ROM settings (manufacturer-specific; cannot be fully automated safely).

Until Shizuku is running and Termux authorized, `boot_wait` fails closed (exit 3, `BOOT_BLOCKED`) and **no production supervisor/scheduler/orchestrator/publisher starts**.

---

## 13. Explicit production-readiness status

| Item | Status |
|------|--------|
| Shizuku running right now | YES (verified: `_probe_shizuku()` ok=true, authorized=true) |
| `rish` works as uid=2000(shell) | YES (verified) |
| AutoX independently operational | YES (capability probe ok=True, device_state ok=True) |
| Boot fails closed when Shizuku down | YES (exit 3, `BOOT_BLOCKED`, supervisor not started) |
| Actionable blocker guidance | YES (implemented + regression tested) |
| No production arm marker | YES (`ENABLE_PRODUCTION_SUPERVISOR_BOOT` absent; `SOCIALAI_BOOT_PRODUCTION` unset) |
| No supervisor/scheduler process running | YES |
| `active_run_id` null | YES |
| Protected publication hashes unchanged | YES (all 5 match baseline) |
| Full unattended post-reboot recovery | **NO** — Shizuku requires manual start after every reboot |
| Production ready for unattended operation | **NO** — BLOCKED pending manual Shizuku start/authorization after reboot |

**No production supervisor or publisher was started. No publish was performed. No production boot arm marker was created.**

Stop before production activation or live publishing.

**BLOCKED — user action required**
