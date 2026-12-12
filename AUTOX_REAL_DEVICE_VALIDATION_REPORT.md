# AutoX Real Device Validation Report

Date: 2026-11-30  
Device path: Termux on Android, workspace `/data/data/com.termux/files/home/SocialAI-Zero`  
Runtime: AutoX `org.autojs.autoxjs.v6` 6.5.5  
Safety posture: probe-only/read-only; forced dry-run; isolated temporary scheduler state.

## Status categories

- **Implemented** — validation harness/script exists.
- **Unit-tested** — hermetic coverage only.
- **Simulated** — no real device side effect.
- **Verified on actual Android device** — executed against AutoX 6.5.5 with observed results.
- **Verified after Shizuku removal** — not performed.
- **Not tested/still limited** — not proven or intentionally avoided.

---

## Implemented

Validation used the repository's bounded `AutoXDeviceAgent` and audited JavaScript agent rather than ad-hoc shell commands.

Artifacts:

- `autox/device_agent.py`
- `autox/socialai_autox_device_agent.js`
- `autox/socialai_autox_capability_probe.js`
- read-only Java/keyboard/keyevent/shell/focus probes under `autox/`

All launches used:

```text
org.autojs.autoxjs.v6/org.autojs.autojs.external.open.RunIntentActivity
-d file:///sdcard/Download/<hash-versioned-script>.js
-t text/javascript
```

No `rish` binary, Shizuku binder call, root shell, or unrestricted AutoX shell command was used.

---

## Unit-tested

Hermetic bridge tests verify:

- direct `am start` argv contains no `rish` or `-c`;
- request ID and freshness rejection;
- ambiguous/failed status never becomes success;
- sensitive text is excluded from request/result JSON and stored only in `payload.txt`;
- default deployment filename changes with script digest;
- extended operations pass structured parameters.

Focused suite result: **431 tests OK**. Full forced-dry-run suite result: **1769 tests, 3 failures, 1 error, 1 skipped**, matching the pre-existing unrelated baseline.

---

## Simulated

A supervisor probe was executed with `--probe-only --probe-device --dry-run --once` and isolated temp paths for heartbeat, lock, report, and copied scheduler state.

Observed heartbeat:

```json
{
  "status": "STOPPED",
  "cycles_executed": 0,
  "last_cycle_at": null,
  "last_run_id": null,
  "last_would_execute": null,
  "last_readiness": null,
  "workflow_active": false,
  "probe_only": true,
  "probe_device": true
}
```

The copied scheduler state remained byte-identical to the live state. No publication, reservation, reconciliation, or daily usage mutation occurred.

---

## Verified on actual Android device

### Runtime and deployment

| Check | Result |
|---|---|
| AutoX installed | `org.autojs.autoxjs.v6` |
| AutoX version | `6.5.5` |
| Accessibility | bound; every probe completed `auto.waitFor()` |
| Shizuku installed | `moe.shizuku.privileged.api` still present |
| MBS installed/launchable | `com.facebook.pages.app`, version `580.0.0.64.106` |
| Deployed agent SHA-256 | `94a3891a6e3ac1b623081823361cf3b26963aa0661d859c62d2b0b559536070b` |

### Bounded read-only operations

| Operation | Observed data | Status |
|---|---|---|
| `device_state` | `screen_on=true`, Wi-Fi connected, keyguard unlocked/non-secure, foreground `com.termux` | OK |
| `foreground` | `com.termux/com.termux.app.TermuxActivity` | OK |
| `ui_hierarchy` | 5503-character hierarchy, foreground `com.termux` | OK |
| `system_settings` | `accelerometer_rotation=0`, `user_rotation=0` | OK |
| `keyboard_state` | `accepting_text=false`, `active=false`, `visible=false` | OK |
| `resolve_launcher_component` | `org.autojs.autoxjs.v6/org.autojs.autojs.ui.splash.SplashActivity` | OK |
| `package_info` | MBS installed/launchable, version `580.0.0.64.106` | OK |
| `media_query` | exact nonexistent-name query returned zero rows | OK |

### Confirmed API limitations

- `typeof keyevent === "undefined"` on AutoX 6.5.5.
- `press(x, y, duration)` is a coordinate long-press, not a keycode injector.
- Back/Home/Recents are available only as accessibility global actions.
- AutoX shell (`uid=10514(u0_a514)`, untrusted app) returned empty output for `settings get`, `dumpsys window`, and `cmd package resolve-activity`; Java APIs were used instead.
- `Settings.System.canWrite(context)=false`, so rotation-writing is fail-closed.
- No focused editable was present during the keyboard probe; no caption text was entered.

### Harmless bridge observations

- One early `media_query` run returned `OPERATION_FORBIDDEN` from a stale/cached AutoX instance. A fresh instance with hash-versioned URI reached the handler; the query implementation was then corrected to literal MediaStore column names and re-verified OK.
- No live Publish/Share, post composer, reservation, reconciliation, daily-limit, or scheduler activation state was changed.

---

## Verified after Shizuku removal

Not performed. Shizuku remains installed intentionally. Phase 6 acceptance has untested device conditions; see the final verification report.

---

## Not tested/still limited

- Wake from actual sleep and non-secure keyguard dismissal.
- Reboot/autoboot with Termux:Boot; the app is not installed.
- Background activity start from an unattended supervisor process.
- `set_text` against a real MBS composer.
- Any live publication path.
- MediaStore insertion; query/verification only.

---

## Durable state unchanged

All five publication/reconciliation/reservation/lifecycle hashes remain identical to the protected baseline. No live post was created and no test modified these files.
