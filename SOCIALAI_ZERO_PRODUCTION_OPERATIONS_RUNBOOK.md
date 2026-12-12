# SOCIAL AI ZERO — PRODUCTION OPERATIONS RUNBOOK

**Date:** 2026-12-06  
**Repository:** `/data/data/com.termux/files/home/SocialAI-Zero`  
**Device:** Redmi Note 9S, Android 13 / SDK 33  
**Classification:** Operational documentation — dry-run only until explicit production authorization

---

## 1. Purpose

This runbook documents how to operate the SocialAI Zero content-automation system safely: installation prerequisites, device setup, Shizuku/AutoX configuration, Termux:Boot behavior, manual post-reboot recovery, safe diagnostics, dry-run operation, scheduler behavior, MBS account verification, media attachment workflow, failure recovery, and how to verify the system is stopped.

**This runbook does NOT authorize production publishing.** All operations described here are dry-run / probe-only unless a separate, explicit operator authorization is given for a live cycle.

---

## 2. Installation Prerequisites

| Component | Package | Version | Required? |
|-----------|---------|---------|-----------|
| Termux | `com.termux` | 0.119.0-beta.3 (F-Droid) | Yes |
| Termux:Boot | `com.termux.boot` | 0.8.1 | Yes (for reboot recovery) |
| Shizuku | `moe.shizuku.privileged.api` | 13.6.x | Yes (privileged Android ops) |
| AutoX | `org.autojs.autoxjs.v6` | 6.5.5 | Yes (accessibility + MBS UI) |
| Meta Business Suite | `com.facebook.pages.app` | 581.0.0.119.104 | Yes (MBS publishing target) |

**Installation order:**
1. Install Termux from F-Droid (same signing key as Termux:Boot)
2. Install Termux:Boot from F-Droid (signature-matched to Termux)
3. Install Shizuku from official source
4. Install AutoX from official source
5. Install Meta Business Suite from official source

**Do not install from untrusted sources.** Verify APK signatures before installation.

### 2.1 Credential and publishing configuration

Credentials are loaded with this strict precedence:

1. the process environment;
2. `~/.config/socialai-zero/secrets.env`;
3. the legacy project `.env` file.

The private secrets file must be a regular file owned by the current user,
mode `0600`, inside a current-user-owned directory with no group/world
access. The project `.env` is public configuration only: it contains no
credential values and is loaded into the process environment only for the
explicit non-secret allowlist. The live marker
`SOCIALAI_LIVE_PUBLISHING_AUTHORIZED` is never inherited from either file.

The repository `.env` is now fail closed:

```text
PUBLISHING_ENABLED=0
PUBLISHING_DRY_RUN=1
```

A real publication requires all three independent conditions in the process
environment for that operation:

```text
PUBLISHING_ENABLED=1
PUBLISHING_DRY_RUN=0
SOCIALAI_LIVE_PUBLISHING_AUTHORIZED=1
```

The live marker must be the literal string `1`; whitespace variants,
aliases, malformed values, and non-string values fail closed. The boot
script deliberately clears an ambient live marker.

**Do not print, copy, hash, or commit the private secrets file.** Use the
secret-free audit instead:

```bash
python3 scripts/secret_exposure_audit.py --root .
```

The audit reports paths and variable names only, never values. The current
protected historical summary
`output/publishing/final_publish_reconciliation_summary.json` still contains
exact credential values that were present when it was created. It is protected
evidence and must not be rewritten during this hardening work; the safe
remediation is provider-side credential rotation, followed by a fresh
secret-free audit. A non-zero audit result limited to that protected file does
not authorize publication.

---

## 3. Device Setup

### 3.1 Termux
- Grant Termux storage permission: `termux-setup-storage`
- Disable battery optimization for Termux (ROM-specific)
- Add Termux to deviceidle whitelist if needed

### 3.2 AutoX Accessibility
- Enable AutoX accessibility service in Android Settings → Accessibility → AutoX
- Verify: `python3 -c "from autox import device_agent; print(device_agent.AutoXDeviceAgent().execute('device_state')['ok'])"` → `True`

### 3.3 Shizuku
- Launch Shizuku app (main activity) to start the service/binder
- Enable wireless debugging in Shizuku settings (Android 13 non-rooted: starts via ADB/wireless debugging)
- Grant Termux (`com.termux`) authorization in Shizuku authorization screen
- Verify: `$HOME/bin/rish -c 'id'` → `uid=2000(shell)`

**Shizuku does NOT survive reboot.** Steps 1–4 must be repeated after every reboot.

---

## 4. Termux:Boot Behavior

### 4.1 Boot Script
- Location: `termux_boot_socialai_zero.sh` (repo) and `~/.termux/boot/socialai-zero-supervisor.sh` (installed copy)
- The two copies must be byte-identical (SHA-256 match).
- Current installation status (2026-12-06): Termux:Boot is installed, both copies
  are mode `0700`, and their SHA-256 values match
  (`4f376dc5c95ce2c2bae1875c2f1c2da76d5306fdbea5362ff439e5155e7b26bc`).
- Re-verify both the content hash and `bash -n` syntax after any boot-script
  change. Synchronization is a deployment action; it does not start a
  supervisor or authorize publication.

### 4.2 Boot Flow (fail-closed)
1. Termux:Boot invokes `~/.termux/boot/socialai-zero-supervisor.sh`.
2. The script clears any ambient `SOCIALAI_LIVE_PUBLISHING_AUTHORIZED` value.
3. It validates the private boot authorization record at
   `~/.config/socialai-zero/boot-authorization.json`. The record must be a
   regular current-user-owned file, mode `0600`, schema version `1`, exact
   `production` scope, explicitly acknowledged, and carry timezone-aware
   `issued_at`/`expires_at` timestamps with a future expiry.
4. It checks an independent explicit boot intent: the
   `output/analysis/ENABLE_PRODUCTION_SUPERVISOR_BOOT` marker or
   `SOCIALAI_BOOT_PRODUCTION=1`.
5. **Both** the valid authorization record and explicit intent are required
   to select the production supervisor. The marker or environment flag alone
   always remains probe-only.
6. It acquires `flock` on `output/analysis/termux_boot.lock` (single
   instance) and runs `python -m android.boot_wait` (20 attempts × 15s, about
   five minutes maximum). `boot_wait` requires a usable Android transport.
7. If transport is ready and both production selectors are valid, it starts
   the production supervisor. Otherwise it runs
   `termux_supervisor_launch.sh --probe-only --dry-run --once` with isolated
   state.
8. If transport is unavailable, it exits `BOOT_BLOCKED` (exit 3), writes the
   blocker evidence, and starts no supervisor.

The boot audit metadata contains only the decision, reason, authorization
identifier, authorization-model version/fingerprint, and intent status. It
never contains the authorization document, nonce, or credentials.

### 4.3 Production Selection State (NOT currently set)
- Private authorization record:
  `~/.config/socialai-zero/boot-authorization.json` — absent in the current
  fail-closed installation.
- Explicit intent marker:
  `output/analysis/ENABLE_PRODUCTION_SUPERVISOR_BOOT` — must remain absent.
- Intent environment flag: `SOCIALAI_BOOT_PRODUCTION` — must not be `1`.
- Neither selector is currently present. Do not create either without
  explicit operator authorization.

Scheduler activation also records the authorization model version and
fingerprint. A legacy activation record without those fields is stale and is
rejected without being rewritten.

---

## 5. Manual Post-Reboot Recovery

After **every** Android reboot, perform these steps **before** the supervisor can run:

1. **Launch the Shizuku app** (its main activity) so the Shizuku service/binder starts
2. **Enable wireless debugging** in Shizuku settings (Shizuku 13.x on non-rooted devices; service persists only until reboot)
3. **Grant Termux (`com.termux`) authorization** in the Shizuku app's authorization screen — this is a user-facing dialog that cannot be automated
4. **Verify:** `$HOME/bin/rish -c 'id'` → `uid=2000(shell)`, context `u:r:shell:s0`
5. **Restore portrait:** run `python3 -c "from android_control import ensure_auto_rotate_disabled; print(ensure_auto_rotate_disabled())"` — this re-applies `accelerometer_rotation=0`, `user_rotation=0`, `wm user-rotation lock 0`, and `wm fixed-to-user-rotation enabled`, with read-back verification, and fails closed if it cannot verify. Do this before any app launch after a reboot.
6. **(Deployment) Re-sync the fixed boot script:** copy `termux_boot_socialai_zero.sh` to `~/.termux/boot/socialai-zero-supervisor.sh`, then verify matching SHA-256 values and run `bash -n` on the installed copy.
7. **Optionally** disable battery optimization for Termux, Termux:Boot, Shizuku, AutoX (ROM-specific).

Until Shizuku is running and Termux authorized, `boot_wait` fails closed (exit 3, `BOOT_BLOCKED`) and **no production supervisor/scheduler/orchestrator/publisher starts**.

---

## 6. Safe Diagnostic Commands

All commands below are read-only / probe-only. None modify production state.

### 6.1 Check System Status
```bash
# Device uptime
uptime

# Shizuku probe
python3 -c "from android_control import _probe_shizuku; import json; print(json.dumps(_probe_shizuku(), indent=2))"

# AutoX device state
python3 -c "from autox import device_agent; s=device_agent.AutoXDeviceAgent().execute('device_state'); print(json.dumps(s.get('data',{}), indent=2))"

# Hybrid transport probe
python3 -c "from android.device_wake_controller import DeviceWakeController; import json; print(json.dumps(DeviceWakeController().probe_transport(), indent=2))"
```

### 6.2 Check Scheduler State (read-only)
```bash
python3 -c "
import json
d=json.load(open('output/analysis/automation_scheduler_state.json'))
print('active_run_id:', d.get('active_run_id'))
print('updated_at:', d.get('updated_at'))
for rid, r in d.get('runs',{}).items():
    print(rid, '|', r.get('status'), '|', r.get('timezone'))
"
```

### 6.3 Check Supervisor Status (read-only)
```bash
python3 supervisor.py --status --heartbeat-path output/analysis/supervisor_heartbeat.json
```

### 6.4 Check Protected Publication Hashes
```bash
sha256sum output/publishing/publishing_records.json \
          output/publishing/publish_reconciliation_records.json \
          output/publishing/live_publish_reservation_history.json \
          output/publishing/live_publish_lifecycle.json \
          output/publishing/final_publish_reconciliation_summary.json
```
Compare against baseline `PRODUCTION_INTEGRATION_BASELINE_HASHES_2026-11-29.json`.

### 6.5 Check Rotation / Portrait Lock (read-only)
```bash
# Expect: accelerometer_rotation=0, user_rotation=0,
# wm user-rotation=lock 0, wm fixed-to-user-rotation=enabled
python3 -c "
from android_control import _run_device_command_read_only as r
for c in ['settings get system accelerometer_rotation',
          'settings get system user_rotation',
          'wm user-rotation',
          'wm fixed-to-user-rotation']:
    print(c, '->', r(c).strip())
"
# Display orientation must be portrait:
# dumpsys display | grep -m1 mCurrentOrientation   -> mCurrentOrientation=0
```
Note: this only reads state. To enforce portrait after a reboot or any state change, run `ensure_auto_rotate_disabled()` (see Section 5, step 5).

### 6.6 Run Safe Diagnostics
```bash
python android/device_diagnostics.py --heartbeat-path output/analysis/supervisor_heartbeat.json
```

### 6.7 Run Probe-Only Supervisor (isolated, dry-run)
```bash
# Uses isolated temp paths — does NOT touch production state
python supervisor.py \
  --heartbeat-path /tmp/opencode/heartbeat.json \
  --lock-path /tmp/opencode/supervisor.lock \
  --state-path /tmp/opencode/scheduler_state.json \
  --report-path /tmp/opencode/report.json \
  --poll-interval 30 --startup-grace 0 \
  --probe-only --probe-device --dry-run --once
```

Expected output: `status=STOPPED`, `cycles_executed=0`, `last_run_id=null`.

---

## 7. Dry-Run Operation

The boot script and all validation use `--dry-run` by default:
- `supervisor.py --dry-run` forces `PUBLISHING_DRY_RUN=1`
- `termux_boot_socialai_zero.sh` default path uses `--probe-only --dry-run --once`
- `dry_run_guard.is_publishing_enabled()` returns `False` under `--dry-run`

**Dry-run is the safe default.** A live run requires all three explicit
process values: `PUBLISHING_ENABLED=1`, `PUBLISHING_DRY_RUN=0`, and
`SOCIALAI_LIVE_PUBLISHING_AUTHORIZED=1`. The marker is not stored in `.env`
and is never inherited from the private secrets file.

**Per-operation publisher capability.** Even after the three process values are
present, the production orchestrator must complete its static, candidate-specific
preflight before it can issue the publisher's opaque short-lived capability.
The capability is bound to the candidate ID, exact locked candidate-store
digest, exact caption digest, exact generated-content digest, exact
evidence/research-report digest, authorized destination identities, current
policy fingerprint, policy-timezone logical day, exact exported attachment
identity (path, filename, SHA-256, and dimensions), and the canonical authorized
MBS identity. It is single-use, expires quickly, and must never be written to
logs, durable records, reports, or command lines. The publisher verifies the
complete binding before caption entry and verifies the MBS identity again on
the review screen. A missing, partial, expired, reused, or mismatched
capability stops before the irreversible action.

**Current project `.env` state:** `PUBLISHING_ENABLED=0`,
`PUBLISHING_DRY_RUN=1`; it contains no credential values. Credentials live
in `~/.config/socialai-zero/secrets.env` with owner-only permissions. Before
any production operation, the operator must still:

1. Rotate any credential that has ever appeared outside the private secrets
   source (including values preserved in protected historical evidence);
2. verify the private secrets file permissions and the secret-free exposure
   audit;
3. give explicit authorization for the specific live cycle by injecting all
   three live configuration values only into that process.

---

## 8. Scheduler Behavior

### 8.1 Sessions
Three timezone-aware daily sessions:
| Session | Timezone | Local Time | UTC Time |
|---------|----------|------------|----------|
| sg | Asia/Singapore | 09:00 | 01:00Z |
| lon | Europe/London | 09:00 | 09:00Z (winter) / 08:00Z (summer) |
| nyc | America/New_York | 09:00 | 14:00Z (winter) / 13:00Z (summer) |

### 8.2 No-Catch-Up Safeguards
- Triggers scheduled before supervisor startup are never executed
- `startup_grace_seconds=120` delays even newly due triggers
- `min_cycle_interval_seconds=300` enforces cooldown between cycles
- `recover_missed()` marks triggers recoverable but never auto-claims
- Overdue sessions require separate explicit authorization

### 8.3 Single-Instance Locking
- `fcntl.flock(LOCK_EX | LOCK_NB)` on `supervisor.lock`
- Second supervisor instance returns `ALREADY_RUNNING`
- Lock released on clean shutdown or process death

### 8.4 Workflow Locking
- `_workflow_lock.acquire(blocking=False)` prevents overlapping UI workflows
- `workflow_active` heartbeat field tracks in-flight workflow
- Graceful SIGTERM/SIGINT shutdown waits for in-flight cycle to finish

### 8.5 One-Cycle Live Authorization
- The live marker is never persisted in scheduler, supervisor, or publication
  state.
- A supervisor may use an explicitly injected live marker for the one cycle it
  is currently executing, then must remove it from its reusable environment so
  a later poll cannot inherit live authority.
- A marker supplied while the supervisor is merely polling is not a durable
  activation grant. The boot script clears it, and boot production selection
  additionally requires the private expiring authorization record plus explicit
  boot intent.
- If the one-cycle consumption mechanism is unavailable or ambiguous, the cycle
  remains blocked; the safe behavior is never to carry live authority forward.

---

## 9. MBS Account Verification

Before any MBS interaction, verify the authorized account and destinations:

```bash
python3 -c "
from autox import device_agent
agent = device_agent.AutoXDeviceAgent()
# Launch MBS
agent.launch_app('com.facebook.pages.app')
# Check foreground
s = agent.execute('device_state')
d = s.get('data', {})
print('Package:', d.get('package'))
print('Foreground:', d.get('foreground'))
# Capture hierarchy for identity verification
h = agent.execute('ui_hierarchy')
print('Hierarchy length:', h.get('data',{}).get('length'))
"
```

**Expected verified identities:**
| Platform | Expected Identity |
|----------|-------------------|
| Facebook Page | "Randomly Wired" |
| Instagram Business | "wiredrandomly" |

Do not proceed if the active account does not match these identities. Do not change account identity or destination.

---

## 10. Media Attachment Workflow (No-Submit)

The media attachment workflow operates in pre-submit mode only. The exact
path was proven on the real device: the picker/media path on 2026-12-03, and
the complete candidate-specific image + caption preflight on 2026-11-28 with
`status=STOPPED_BEFORE_PUBLISH`, `submission_action_taken=false`, and
`publishing_record_created=false`. No fresh composer launch is claimed by this
certification.

1. **Generate disposable test image** (isolated temp directory only)
2. **Register through the production path** — `publishing/autox_mbs_picker.py`
   `_register_mediastore()` → `android_control.py` `content insert` →
   bounded AutoX `media_insert()` (temp-root isolation, album copy,
   `IS_PENDING 1→0`)
3. **Verify registration** — `content query --where _display_name='<exact name>'`
   must return exactly one row with `bucket_display_name=SocialAI-Zero`,
   `relative_path=Pictures/SocialAI-Zero/`, `is_pending=0`, `is_trashed=0`
4. **Open MBS** via AutoX `launch_app('com.facebook.pages.app')`
5. **Navigate:** Create post (bottom-centre **+**) → Photo/Video → dropdown
   down-arrow → scroll albums → select the canonical `SocialAI-Zero` album
   (exact spelling; MediaStore relative path `Pictures/SocialAI-Zero/`)
6. **Confirm album visibility** — the inserted image must appear in the grid.
   MBS exposes no `ImageView` nodes even for populated grids; use screenshot /
   pixel analysis, not hierarchy node counts
7. **Select the exact disposable image** — verify its distinctive color/bbox
   before tapping
8. **Tap Done** and verify the correct image is attached in
   `BizComposerEditActivity`
9. **Verify the exact image** — the preview must match the candidate image
   SHA-256/visual identity; a gallery thumbnail or generic preview is not
   sufficient
10. **Enter and verify the caption only in an explicitly authorized no-submit
    preflight** — verify the displayed text exactly matches the canonical
    six-section publishing caption and remains associated with that candidate
11. **Exit without saving/scheduling/publishing** — never tap
    Publish/Share/Schedule/Next/Confirm
12. **Cleanup** — remove only the exact test artifact files and their exact
    MediaStore rows; verify no `socialai_probe_%` rows or files remain

**Registration diagnostic:** if `_register_mediastore()` returns
`MEDIASTORE_AMBIGUOUS`, the `content query` display-name filter is not reaching
`media_query()` (dispatch regression). If `content insert` is reported
unsupported, the dispatch layer is not routing to `media_insert()`. Both are
regression-tested by `tests/test_content_dispatch.py`.

**Prohibited:**
- Tapping Publish, Share, Schedule, Next, or any submission control
- Entering production caption text
- Using production candidates
- Creating real scheduled posts
- Modifying publication records

### 10.1 Current no-submit evidence

The preserved full no-submit workflow evidence is
`output/screenshots/caption_preflight_20261128/live_workflow_result.json`.
It records this bounded sequence:

```text
REUSE_VERIFIED_ATTACHMENT_REQUESTED
MBS_HANDOFF_VERIFIED
IMAGE_ATTACHMENT_VERIFIED
CAPTION_ENTRY_STARTED
CAPTION_VERIFIED
CONTENT_QUALITY_VERIFIED
FINAL_PREFLIGHT_PASSED
STOPPED_BEFORE_PUBLISH
```

The artifact binds candidate `cand_c77325cc680c5bb000b1a38e11fc7a8d`
to its exact exported image SHA-256, records an exact caption match and all
candidate-specific gates as `PASS`, and confirms `published=false`,
`submission_action_taken=false`, and `publishing_record_created=false`.
The associated attachment evidence records
`IMAGE_ATTACHMENT_VERIFIED`; the independent content-card evidence is the
basis for reconciliation and must never be inferred from pre-publication
identity alone.

The preserved artifacts are evidence only; they do not authorize a live
operation. The 2026-12-03 probe established the MediaStore → canonical album →
exact image → composer path. The 2026-11-28 artifact established the
candidate-specific caption preflight and stopped before publication.

### 10.2 Reconciliation and duplicate prevention

- Reconciliation must come from the exact observed MBS Content card for the
  candidate. Expected destination names are authorization inputs, not proof
  that a destination was published.
- A missing, ambiguous, or unobserved destination leaves the publication
  unconfirmed/uncertain and blocks reservation release.
- Duplicate checks use the candidate identity plus caption/image/content
  fingerprints. Existing publishing and reconciliation records are never
  edited or deleted to force a retry.
- `PUBLISHING_IN_PROGRESS`, `UNCERTAIN`, `publish_attempted=true`, an active
  reservation, or an ambiguous MBS state must never receive a blind retry.
  Escalate to manual reconciliation instead.
- A reservation may be released only after the controlled reconciliation path
  proves the exact candidate, content, and observed destinations.
- The five protected publication files are evidence. Never regenerate,
  truncate, migrate, or manually edit them to make a run or test pass.

---

## 11. Failure Recovery

| Failure | Diagnostic | Recovery Action |
|---------|-----------|-----------------|
| Device asleep | `screen_on=False` | `DeviceWakeController.wake()` → verify interactive |
| Device not interactive | `awake=False` | Wake + keyguard check; secure keyguard → `SECURE_AUTH_REQUIRED` (stop) |
| Shizuku unavailable | `_probe_shizuku()` → ok=false | Boot script blocks; manual Shizuku start required |
| Shizuku unauthorized | `SHIZUKU_UNAUTHORIZED` | Grant Termux authorization in Shizuku app |
| AutoX unavailable | `device_state` → ok=false | Check accessibility service enabled |
| MBS not installed | `package_info` → installed=false | Install MBS from official source |
| Wrong account | Identity verification fails | Stop — do not change account |
| Wrong destination | Identity verification fails | Stop — do not change destination |
| Empty media picker | No thumbnails in screenshot/pixel analysis | Stop — report picker blocker (note: zero `ImageView` nodes alone is NOT empty) |
| Album not listed | `SocialAI-Zero` absent from picker dropdown | Check registration row `bucket_display_name` + `relative_path` |
| Registration ambiguous | `_register_mediastore()` → `MEDIASTORE_AMBIGUOUS` | Dispatch query filter regression — run `tests/test_content_dispatch.py` |
| Content insert unsupported | Dispatch error on `content insert` | Dispatch routing regression — run `tests/test_content_dispatch.py` |
| Media insertion failure | `media_insert` → ok=false | Check source-path isolation, temp root |
| URI access failure | `media_query` → 0 rows | Check MediaStore indexing, retry after delay |
| Network loss | `network_checker` → ok=false | Defer cycle, retry on next poll |
| App interruption | Foreground not MBS | Defer, wait for MBS foreground |
| Process termination | Supervisor not running | Restart via approved process (no catch-up) |
| Lock contention | `ALREADY_RUNNING` | Wait for existing instance to finish |
| Duplicate run request | `claim_run` refused | Do not force-claim |
| Uncertain publication | `uncertain_runs` non-empty | Never auto-retry; manual reconciliation required |

**Every failure must have:** clear diagnostic, bounded timeout, safe stop condition, documented recovery action, no blind retry, no unintended submission.

---

## 12. Log Locations

| Log | Path | Purpose |
|-----|------|---------|
| Boot log | `output/analysis/termux_boot.log` | Boot handoff events |
| Boot metadata | `output/analysis/termux_boot_metadata.json` | Boot status, boot_id, reason |
| Boot blocker | `output/analysis/termux_boot_blocker.json` | Blocker error code + detail |
| Boot wait output | `output/analysis/termux_boot_wait.json` | Readiness wait result |
| Supervisor heartbeat | `output/analysis/supervisor_heartbeat.json` | Supervisor status, cycles, run_id |
| Supervisor report | `output/analysis/supervisor_report.json` | Cycle results, readiness |
| Scheduler state | `output/analysis/automation_scheduler_state.json` | Run plans, statuses, active_run_id |
| Production orchestrator state | `output/analysis/production_orchestrator_state.json` | Stage ledger, policy fingerprint |

**All log files are secret-free — no credentials, API keys, or tokens.**

---

## 13. How to Verify the System is Stopped

```bash
# 1. No supervisor process
ps -A | grep -iE 'supervisor|orchestrat|automation_scheduler'
# (expect: no output)

# 2. active_run_id is null
python3 -c "import json; print(json.load(open('output/analysis/automation_scheduler_state.json')).get('active_run_id'))"
# (expect: None)

# 3. Supervisor status is STOPPED
python3 supervisor.py --status --heartbeat-path output/analysis/supervisor_heartbeat.json
# (expect: status=STOPPED, cycles_executed=0)

# 4. No boot arm marker
ls output/analysis/ENABLE_PRODUCTION_SUPERVISOR_BOOT
# (expect: No such file or directory)

# 5. Protected hashes match baseline (compare only these five files)
sha256sum \
  output/publishing/publishing_records.json \
  output/publishing/publish_reconciliation_records.json \
  output/publishing/live_publish_reservation_history.json \
  output/publishing/live_publish_lifecycle.json \
  output/publishing/final_publish_reconciliation_summary.json
# Compare with PRODUCTION_INTEGRATION_BASELINE_HASHES_2026-11-29.json.
```

---

## 14. How to Authorize a Future Live Operation

A live production cycle requires ALL of the following, in order:

1. **Explicit operator authorization** — separate from this runbook and scoped to
   one publication operation
2. **Credentials rotated** — any credential ever exposed outside the private
   secrets source must be rotated provider-side, including values preserved in
   protected historical evidence
3. **Private credential source verified** — only
   `~/.config/socialai-zero/secrets.env`, mode `0600`, in a mode-`0700`
   current-user-owned directory; the project `.env` remains credential-free
4. **Fail-closed public configuration verified** — `PUBLISHING_ENABLED=0` and
   `PUBLISHING_DRY_RUN=1` in the project `.env`
5. **All three live values injected only into the authorized operation** —
   `PUBLISHING_ENABLED=1`, `PUBLISHING_DRY_RUN=0`, and the literal
   `SOCIALAI_LIVE_PUBLISHING_AUTHORIZED=1`; the supervisor must consume that
   marker for one cycle/operation and never carry it into later cycles
6. **Shizuku running and authorized** — `$HOME/bin/rish -c 'id'` → `uid=2000(shell)`
7. **AutoX accessibility enabled** — verified via `device_state`
8. **MBS account verified** — Facebook "Randomly Wired", Instagram "wiredrandomly"
9. **All 5 protected publication-file hashes match baseline**
10. **`active_run_id` = null**
11. **No production process running**
12. **No boot arm marker and no boot authorization record**
13. **Media picker path verified** — PASS on 2026-12-03: `SocialAI-Zero` album
    visible, exact disposable image selected, correct image in composer, no
    submission, cleanup verified
14. **Latest certified focused and full test suites pass** — exact commands and
    counts are recorded in `SOCIALAI_ZERO_FINAL_TEST_AND_SECURITY_REPORT.md`
15. **Rotation / portrait lock verified** — `ensure_auto_rotate_disabled()` returns `portrait_verified=true`, `wm_user_rotation=lock 0`, `wm_fixed_to_user_rotation=enabled`; re-verified after any reboot once Shizuku is authorized (Section 5, step 5)

Only after ALL gates are green may a separate, explicit operator authorization proceed to a controlled live cycle.

---

## 15. Backup and Recovery Considerations

- All state files are JSON under `output/analysis/` and `output/publishing/`
- No git operations (`reset`, `clean`, `stash`, `add`, `commit`, `push`) are permitted by this runbook
- Related uncommitted/untracked work must be preserved
- Boot script copies must be synchronized after any script change
- The project `.env` must remain credential-free and fail closed; live values
  are injected only into an explicitly authorized operation

---

## 16. Emergency Stop

If any of the following occur, stop immediately:

- `active_run_id` is not null (unexpected active run)
- A production process is running unexpectedly
- A boot arm marker appears unexpectedly
- Any protected publication-file hash changes unexpectedly
- MBS picker shows a submission control unexpectedly
- Any submission control (Publish, Share, Schedule, Next) is about to be tapped
- Rotation state changes unexpectedly (display landscape, `accelerometer_rotation=1`, `wm user-rotation` not `lock 0`, or `wm fixed-to-user-rotation` not `enabled`) despite the guard — re-run `ensure_auto_rotate_disabled()` and investigate before operating

**Recovery:** Do not force-clear state. Investigate the cause. Document findings. Resume only after explicit operator review.
