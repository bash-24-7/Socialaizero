# Scheduler Recovery Readiness Report

Date: 2026-12-01  
Repository: `/data/data/com.termux/files/home/SocialAI-Zero`  
Mode: read-only inspection + isolated temporary-copy test. **No production scheduler recovery, supervisor startup, production launcher, catch-up execution, live publishing, or production state mutation occurred.**

## 1. Executive outcome

**READY FOR OPERATOR APPROVAL**

The supported `automation_scheduler.recover_missed(...)` API can safely mark the inspected overdue, unexecuted sessions missed on a temporary copy. Actual scheduler implementation and timezone-aware conversions were used. No active/claimed/uncertain production run exists; no associated reservation/reconciliation/publication evidence exists for these run IDs. The proposed recovery call does not claim or execute work and does not modify publication records, reservations, reconciliation, lifecycle, counters, policy, or active slot state.

**Important nuance:** `recover_missed()` is **not** a cancellation API. It sets `missed=true`, increments `recovery_count`, appends `MISSED_TRIGGER_RECOVERED`, leaves `status="PLANNED"`, and does not remove runs from `DUE_STATUSES`. Raw `next_due_runs()` still returns overdue `PLANNED` entries. No-catch-up is enforced by `supervisor.py`, not by marking `missed`. `Supervisor.poll()` executes only runs with `startup_at < scheduled_at <= instant`, with startup grace, cooldown, no-overlap locking, and `scheduled_at` unchanged. Therefore the exact production sequence must include **not** calling `claim_run`/`next_due_runs` for execution after recovery, and relying on `supervisor.py` no-catch-up. This task performs no production recovery or startup.

No unexpected production changes were found. Temporary test side effects are listed exactly in §7; the scheduler API itself can create current-day sessions and mark them missed if genuinely overdue, which is supported behavior but must be included in operator review.

## 2. Latest device-readiness evidence reviewed

Read `SHIZUKU_SCREENSHOT_AND_DEVICE_READINESS_REPORT.md`. Relevant changes inspected in current tree:

- `android_control.py`: `SHIZUKU_SCREENSHOT_VALIDATED = True` (`grep` line 46).
- Historical `SHIZUKU_SCREENSHOT_COMMAND` unchanged:
  ```text
  screencap -p /sdcard/socialai_zero_capture.png && sha256sum /sdcard/socialai_zero_capture.png
  ```
- `_is_privileged_command()` routes `screencap ` through Shizuku/rish; no AutoX screenshot-permission route.
- `capture_screen()` remains fail-closed per call:
  - `.png` target;
  - bounded invocation + `_raise_for_invocation`;
  - requires `SHIZUKU_SCREENSHOT_VALIDATED is True`;
  - requires `_first_digest(combined)` 64-hex digest;
  - reads `SHARED_SCREENSHOT`;
  - requires sha256 digest equality;
  - writes target;
  - `_validate_captured_screenshot()`.
- `_validate_captured_screenshot()` requires existing file, size >=128, PIL `verify()`, `PNG`, width>=100, height>=100.
- Device-readiness report evidence: actual rish `screencap`, exit 0, PNG signature `89504e470d0a1a0a`, nonzero size, PIL decode, **1080x2400**, digest match, cleanup, transport recheck; `capture_screen()` passed; `probe_transport()` `ok=true`, `shizuku.ok=true`, `autox.ok=true`; `ensure_interactive()` no rotation/timeout/power change; AutoX accessibility + hierarchy passed; harmless MBS + return Termux passed. No repeated device operations performed in this scheduler review.
- `tests/test_capture_screen.py` (existing untracked test file): `test_capture_screen_blocked_until_operator_validation` still asserts `ctx.exception.error_code == 'SCREENSHOT_TRANSPORT_BLOCKED'`, explicitly mocks `ac.SHIZUKU_SCREENSHOT_VALIDATED=False`, and uses `_invoke_device_command` returning success. It does not weaken assertions. `test_capture_screen_validates_saved_file` separately patches flag true and validates saved PNG. 
- No unrelated production behavior was changed by this scheduler review. Worktree is not clean; unrelated modified/untracked work preserved. No git reset/clean/stash/staging/commit/push.

## 3. Current UTC time and production scheduler state

**Current UTC timestamp for review:** `2026-12-01T13:34:49Z` (read `2026-12-01T13:34Z`; proposed `now` below is a future operator-reviewed cutoff, not an invented historical timestamp).

Production file: `output/analysis/automation_scheduler_state.json`.

| Check | Value |
|---|---|
| schema_version | `1` |
| production SHA-256 before | `3d0b369d1f555d4ef9bbf7745adb7ff383fc0158582614fb10eff4538050b38d` |
| production SHA-256 after | `3d0b369d1f555d4ef9bbf7745adb7ff383fc0158582614fb10eff4538050b38d` |
| production size | `418178` bytes |
| `updated_at` before/after | `2026-11-29T07:36:20.654153+00:00` |
| `active_run_id` before/after | `null` |
| number of persisted runs before | `5`; after `5`; unchanged |
| number of days before | `4`; after `4`; unchanged |
| supervisor process | not running; no `supervisor.py` process; no production launcher |
| production scheduler heartbeat | `STOPPED`, `workflow_active` not active, `cycles_executed=0`, no last run/cycle; unchanged |
| supervisor lock | `output/analysis/supervisor.lock`, empty; not started in this task |

### Policy scheduler state

`sessions` (persisted):
- `sg`, label `Asia-Pacific`, `Asia/Singapore`, `09:00`
- `lon`, label `Europe`, `Europe/London`, `09:00`
- `nyc`, label `Americas`, `America/New_York`, `09:00`

`automation_scheduler._config()` uses base `SOCIALAI_SCHEDULE_TZ` (default `UTC`), `SOCIALAI_SCHEDULE_SESSIONS` or persisted sessions, `SOCIALAI_SCHEDULE_FALLBACK_TIMES` (default `08:00,20:00`), `SOCIALAI_SCHEDULE_MIN_SEPARATION_MINUTES`, `SOCIALAI_SCHEDULE_RECOVERY_GRACE_MINUTES`, and `SOCIALAI_SCHEDULE_STATE_PATH`. `DEFAULT_RECOVERY_GRACE_MINUTES = 10`. `automation_policy.json` scheduler values are not credentials; no `.env` read/printed. `activation.policy_sha256=ef9a831a5443834c77fd25f2df3f2da8d200b1963e7afb861c5fd4b79f578ed9`, `posts_per_day=3`. 

### Actual timezone handling / DST

`automation_scheduler` uses `zoneinfo.ZoneInfo(name)`, with documented built-in DST fallback `_BUILTIN_DST_ZONES`, `_tzinfo_for`, `_localize`, `_coerce_now`. `_coerce_now` parses ISO, treats naive as scheduler timezone, converts to UTC. `_localize` resolves local `09:00`, handles nonexistent local times by shifting forward + `DST_GAP_SHIFTED` + `dst_adjusted=true`, ambiguous folds by `fold=0` + `DST_AMBIGUOUS_FIRST_FOLD` + `dst_ambiguous=true`. Stored `scheduled_at` is UTC ISO; `scheduled_local`, `utc_offset`, `timezone` are preserved. No fixed offsets assumed for London/New York.

Verified read-only examples with actual scheduler:
- `Asia/Singapore` 2026-12-01 09:00 +08:00 -> `2026-12-01T01:00Z`.
- `Europe/London` 2026-12-01 09:00 +00:00 -> `2026-12-01T09:00Z`.
- `America/New_York` 2026-12-01 09:00 -05:00 (EST) -> `2026-12-01T14:00Z`.
- `Europe/London` 2026-03-29 09:00 +01:00 (BST) -> `2026-03-29T08:00Z`.
- `America/New_York` 2026-03-08 09:00 -04:00 (EDT) -> `2026-03-08T13:00Z`.
- Nonexistent `Europe/London` 2026-03-29 01:30 -> `02:00 +01:00` -> `2026-03-29T01:00Z`, `dst_adjusted=true`.
- Nonexistent `America/New_York` 2026-03-08 02:30 -> `03:00 -04:00` -> `2026-03-08T07:00Z`, `dst_adjusted=true`.
- Ambiguous `America/New_York` 2026-11-01 01:30 -> `fold=0` -> `2026-11-01T01:00-05:00` -> `2026-11-01T06:00Z`, `dst_ambiguous=true`.
- 2026-11-29 London `nyc`? `Europe/London` 2026-11-29 09:00 +00:00 -> `2026-11-29T09:00Z`; `America/New_York` 2026-11-29 09:00 -05:00 -> `2026-11-29T14:00Z`.

### `_ensure_session_days` behavior

`recover_missed()` calls `_ensure_session_days` before missed-marking. It uses `day=instant.astimezone(base_tz).date()`, **not** `day=null`. With `now=2026-12-01T13:45Z`, default UTC base, it ensures current-day `20261201-*` sessions before checking `scheduled + grace`. It does not create next-day `sg`. `_merge_session_plan` uses `setdefault`, no duplicate run IDs, no moving scheduled windows for claimed runs.

## 4. Current run inventory

Production currently has **5 runs**; none is active/claimed/uncertain/potentially executing. `active_run_id=null`; no `CLAIMED`; no `STATUS_INTERRUPTED`; `interrupted=false`; no `heartbeat_at`; no `claim_token`; no `started_at`/`finished_at` for overdue runs; no `result`. No scheduler recovery has been applied to production.

### 4.1 `20261126-s1`

- Exact run ID: `20261126-s1`
- Day `2026-11-26`; session_id `null`; slot `0`.
- Source `fallback`; reason `ANALYTICS_UNAVAILABLE`.
- Scheduled UTC: **`2026-11-26T02:00:00+00:00`**.
- Scheduled local: **`2026-11-26T08:00:00+06:00`**.
- Timezone: **`Asia/Dhaka`** (`UTC+06:00`, no DST).
- Status: `PLANNED`.
- `missed=true`, `recovery_count=1`, `interrupted=false`.
- Claim/start/finish/result: `claimed_at=null`, `started_at=null`, `finished_at=null`, `result=null`, `claim_token` absent/null.
- History: `PLANNED`, then `MISSED_TRIGGER_RECOVERED` at `2026-11-29T07:29:16.408713+00:00`, `trigger elapsed before scheduler observed it`.
- Workflow began? **No.**
- Reservation/reconciliation/publication evidence? **No** run-ID matches in protected publishing files; no active reservation.
- Safe classification: **already missed + overdue + unexecuted**; `recover_missed` would not re-mark it.
- Existing supported recovery API: `recover_missed` is idempotent; no operation needed for this already-missed run. **Do not execute/catch up.**

### 4.2 `20261126-s2`

- Exact run ID: `20261126-s2`
- Day `2026-11-26`; session_id `null`; slot `1`.
- Source `fallback`; reason `ANALYTICS_UNAVAILABLE`.
- Scheduled UTC: **`2026-11-26T14:00:00+00:00`**.
- Scheduled local: **`2026-11-26T20:00:00+06:00`**.
- Timezone: **`Asia/Dhaka`**.
- Status `PLANNED`, `missed=true`, `recovery_count=1`, `interrupted=false`.
- Claim/start/finish/result null; no claim token; no heartbeat.
- History: `PLANNED`, `MISSED_TRIGGER_RECOVERED` at `2026-11-29T07:29:16.408713+00:00`.
- Workflow began? **No.**
- Reservation/reconciliation/publication evidence? **No.**
- Safe classification: **already missed + overdue + unexecuted**; no re-mark needed; no catch-up.
- Existing supported recovery API: `recover_missed` idempotent; no direct JSON.

### 4.3 `20261129-lon-s1`

- Exact run ID: `20261129-lon-s1`
- Day `2026-11-29`; session_id `lon`; slot `0`.
- Source `iana_session`; reason `IANA_SESSION_SCHEDULED`.
- Scheduled UTC: **`2026-11-29T09:00:00+00:00`**.
- Scheduled local: **`2026-11-29T09:00:00+00:00`**.
- Timezone: **`Europe/London`**. 2026-11-29 London `09:00` is `GMT/UTC+00`, no DST; not fixed-year UTC+1.
- Status `PLANNED`, `missed=false`, `recovery_count=0`, `interrupted=false`.
- Claim/start/finish/result null; `claimed_at=null`, `claim_token=null`, `heartbeat_at=null`.
- History only `PLANNED` at `2026-11-29T07:29:16.413289+00:00`.
- Workflow began? **No** (`started_at=null`, `finished_at=null`, `result=null`; no `CLAIMED`/`RECORDED`).
- Reservation/reconciliation/publication evidence? **No run-ID match**; no active reservation.
- Safe classification after strict evidence review: **overdue, unexecuted, safe to mark missed after operator approval**; not already missed.
- Existing supported recovery API: `automation_scheduler.recover_missed(now=<cutoff>, state_path=<prod>, env=<prod>)`; **do not** `claim_run`, `record_run`, `production_orchestrator`, catch-up.
- Proposed effect in temp test: `missed=true`, `recovery_count=1`, append `MISSED_TRIGGER_RECOVERED`, `status=PLANNED`, no claims/execution.

### 4.4 `20261129-nyc-s1`

- Exact run ID: `20261129-nyc-s1`
- Day `2026-11-29`; session_id `nyc`; slot `0`.
- Source `iana_session`; reason `IANA_SESSION_SCHEDULED`.
- Scheduled UTC: **`2026-11-29T14:00:00+00:00`**.
- Scheduled local: **`2026-11-29T09:00:00-05:00`**.
- Timezone: **`America/New_York`**. 2026-11-29 New York `09:00` is `EST/UTC-05`, no DST; not fixed UTC-4.
- Status `PLANNED`, `missed=false`, `recovery_count=0`, `interrupted=false`.
- Claim/start/finish/result null; `claimed_at=null`, `claim_token=null`, `heartbeat_at=null`.
- History only `PLANNED` at `2026-11-29T07:29:16.413863+00:00`.
- Workflow began? **No.**
- Reservation/reconciliation/publication evidence? **No.**
- Safe classification after strict evidence review: **overdue, unexecuted, safe to mark missed after operator approval**; not already missed.
- Existing supported recovery API: `recover_missed`; no claim/execute/catch-up.
- Proposed effect in temp test: `missed=true`, `recovery_count=1`, append `MISSED_TRIGGER_RECOVERED`, `status=PLANNED`, no claims/execution.

### 4.5 Not an overdue-unexecuted candidate: `20261129-sg-s1`

- `20261129-sg-s1`, `sg`, `Asia/Singapore`, scheduled `2026-11-29T01:00Z`, local `2026-11-29T09:00+08:00`.
- Status `SKIPPED` (final); `missed=true`, `recovery_count=1`, `interrupted=false`.
- Workflow began historically: `claimed_at=2026-11-29T07:29:16.472130Z`, `claim_token` present, `started_at=finished_at=2026-11-29T07:29:16.483193Z`; `active_run_id` null after `RECORDED`.
- Result `status=SKIPPED`, `publish_stage=NOT_RUN`, no eligible candidate; no live publishing in this run.
- `recover_missed` only affects `PLANNED` (and interrupted claims under active-claim recovery); `FINAL_STATUSES` cannot be claimed; **not included** in proposed overdue list; history intact.

### Publication/reservation checks for overdue runs

Checked actual files:
- `output/publishing/publishing_records.json`
- `output/publishing/publish_reconciliation_records.json`
- `output/publishing/live_publish_reservation_history.json`
- `output/publishing/live_publish_lifecycle.json`
- `output/publishing/final_publish_reconciliation_summary.json`

No `20261126-s1`, `20261126-s2`, `20261129-lon-s1`, `20261129-nyc-s1`, or `20261129-sg-s1` match in those files. No active `output/publishing/live_publish_reservation.json`. No active or uncertain production reservation for these runs. Historical `FAILED_UNRESOLVED`, `UNCERTAIN`, `RECONCILED`, `PUBLISHED`, `SKIPPED` records remain intact; no candidate/run association to overdue scheduler entries. No reservation release/reconciliation called. No reconstruction of fabricated publication records.

## 5. Scheduler migration and recovery history

Reviewed `automation_scheduler.py` and tests `tests/test_automation_scheduler.py`, `tests/test_three_session_scheduler.py`, `tests/test_supervisor.py`, and read prior `LIVE_OPERATIONS_BLOCKER_RESOLUTION_REPORT.md` / `LIVE_OPERATIONS_STABILIZATION_REPORT.md` / `SHIZUKU_SCREENSHOT_AND_DEVICE_READINESS_REPORT.md` where present.

Implementation facts:
- `recover_missed()` docstring: recover missed triggers and interrupted claims after restart; returns recovery records; repeated calls idempotent; **nothing claimed or executed**.
- Active claim recovery: only `state.active_run_id == run_id`, `STATUS_CLAIMED`, no `finished_at`, `claimed_at`, `instant - claimed_at >= grace`; sets `INTERRUPTED`, `interrupted=true`, `active_run_id=null`, `recovery_count++`, `INTERRUPTED_RECOVERY`. **No active claim in production**, so this branch is not used.
- Missed trigger recovery: `STATUS_PLANNED`, `not missed`, `instant - scheduled_at >= grace`; sets `missed=true`, `recovery_count++`, appends `MISSED_TRIGGER_RECOVERED`, reason `MISSED_TRIGGER`. Does **not** set final status; does not claim; does not execute.
- `DUE_STATUSES=(PLANNED,INTERRUPTED)`; `FINAL_STATUSES=(COMPLETED,SKIPPED,FAILED)`.
- `next_due_runs` returns `scheduled_at <= instant`, no `missed` filter, oldest first; it can call `_ensure_session_days`; it does not claim. It is not safe to treat raw due list as execution list.
- `claim_run` is separate, atomic; `ERROR_OVERLAP=OVERLAP_ACTIVE_RUN`; active `CLAIMED` blocks another active run; `FINAL_STATUSES` cannot claim; interrupted recovered can reclaim. **Not called** in this task.
- `Supervisor.start` calls `scheduler.recover_missed` only if prior heartbeat `status=RUNNING` (recover stale claims/missed triggers; nothing claimed/published), then `startup_at` fresh. Current production prior status `STOPPED`, so no production recover invoked here. 
- `Supervisor.poll` startup grace `DEFAULT_STARTUP_GRACE_SECONDS=120`, min cycle `DEFAULT_MIN_CYCLE_INTERVAL_SECONDS=300`, filter `startup_at < scheduled <= instant`, drop `scheduled_at` before startup, no catch-up; `uncertain_runs` not replayed; `workflow_lock` non-blocking; one cycle; `gate.restore`; no overlapping workflow. `probe_only`/`probe_device` no cycle in probe-only. 
- Single-instance `flock`; `supervisor.lock`; no production start in this task.
- Legacy fallback `20261126` uses `Asia/Dhaka` + `_localize`; not re-opened. 

## 6. Safe recovery cutoff analysis

### Next desired session

After current `2026-12-01T13:34Z`, already-overdue unexecuted entries are marked missed candidates, not next eligible. The **next not-yet-due desired session** is:

- Run ID: `20261201-nyc-s1`
- Day `2026-12-01`
- Session `nyc`, label `Americas`
- Timezone **`America/New_York`**
- Local scheduled time **`2026-12-01T09:00:00-05:00`** (`09:00`, EST; New York UTC-5 on this date)
- UTC equivalent **`2026-12-01T14:00:00+00:00`** (`2026-12-01T14:00Z`)
- Source `iana_session`, `reason_code=IANA_SESSION_SCHEDULED`.

Following `nyc`, next `sg` is `20261202-sg-s1`, `Asia/Singapore`, `2026-12-02T09:00+08`, `2026-12-02T01:00Z`. This is conditional because production `nyc` is not currently persisted; `recover_missed` may create it.

### Grace rule from actual code

`grace_minutes` = `SOCIALAI_SCHEDULE_RECOVERY_GRACE_MINUTES`, default **10**, `positive_int`. `recover_missed` marks a `PLANNED` run missed iff:

```python
instant - datetime.fromisoformat(run["scheduled_at"]) >= timedelta(minutes=grace_minutes)
```

Thus `nyc` missed boundary is **`scheduled_at + grace` = `2026-12-01T14:10Z`** for grace=10. `next_due_runs` due time is separately `scheduled_at <= instant`. No-catch-up for execution uses `scheduled_at > startup_at`, independent of `missed`. The task's "recovery/grace boundary" is not the due time.

### Proposed UTC cutoff

**`approved_utc_iso = "2026-12-01T13:45:00+00:00"`** (`2026-12-01T13:45Z`).

Reasoning:
- Current review UTC `2026-12-01T13:34Z`; `13:45` is after current and not an arbitrary historical timestamp.
- `13:45Z` < `nyc` `2026-12-01T14:00Z`.
- `13:45Z` < `nyc` missed boundary `2026-12-01T14:10Z` (grace=10).
- strictly before boundary, not equal.
- operator must invoke at a real timestamp `< 2026-12-01T14:10Z`; **if grace differs, recompute** `scheduled_at + grace`, and recheck no active run / no new `nyc` state.
- This cutoff does not require suppressing `nyc`; it preserves `20261201-nyc-s1` `missed=false`, but no execution is authorized.
- If operator delays past `14:10Z`, `nyc` would no longer be protected; then `nyc` should not be assumed safe and next session would shift. **BLOCK** if no safe cutoff can be revalidated; do not use historical timestamp tricks.

### Exactly what this cutoff would affect

On a temp copy of current production state at `2026-12-01T13:45Z`, default UTC base + persisted sessions + grace=10 + no env sessions override, `recover_missed` produced:

1. **`20261129-lon-s1`**: `missed=false -> true`, `recovery_count=0 -> 1`, `MISSED_TRIGGER_RECOVERED`, no claims, `scheduled_at` unchanged. `20261129-lon-s1` not previously missed.
2. **`20261129-nyc-s1`**: `missed=false -> true`, `recovery_count=0 -> 1`, `MISSED_TRIGGER_RECOVERED`, no claims, `scheduled_at` unchanged.
3. **`20261201-sg-s1`**: newly created current-day `sg` `2026-12-01T01:00Z`, local `2026-12-01T09:00+08`, then `missed=true`, `recovery_count=1`, `MISSED_TRIGGER_RECOVERED`; no claims. It is genuinely overdue and unexecuted; not `nyc`.
4. **`20261201-lon-s1`**: newly created current-day `lon` `2026-12-01T09:00Z`, local `2026-12-01T09:00+00`, then `missed=true`, `recovery_count=1`, `MISSED_TRIGGER_RECOVERED`; no claims. Genuinely overdue and unexecuted; not `nyc`.

Not affected:
- `20261126-s1`, `20261126-s2`: already `missed=true`, `recovery_count=1`; not returned again.
- `20261129-sg-s1`: `SKIPPED`, not `PLANNED`; not affected.
- **`20261201-nyc-s1`**: created if absent; `status=PLANNED`, `missed=false`, `recovery_count=0`, `scheduled_at=2026-12-01T14:00Z`, no claim; **not marked missed**.
- no active/uncertain run.
- no `scheduled_at`/`scheduled_local`/`timezone` rewritten; no `claimed_at`, `started_at`, `finished_at`, `result`, `claim_token`, `active_run_id`, reservation/publication/counter changes.

**No safe-cutoff issue found for grace=10, UTC base, current persisted `nyc`, no active run.** If production `SOCIALAI_SCHEDULE_TZ`, `SOCIALAI_SCHEDULE_RECOVERY_GRACE_MINUTES`, `SOCIALAI_SCHEDULE_SESSIONS`, or state differs, recompute; if cannot establish safe cutoff, BLOCK.

## 7. Temporary-copy recovery test

### Invocation

Unique temporary evidence directory:

```text
/data/data/com.termux/files/usr/tmp/opencode/socialai_scheduler_recovery_review_wigz68o2
```

Input preserved: `before.json`; output preserved: `after.json`; working copy `scheduler_state.working.json`; alias output `scheduler_state.after.json`. No JSON manually edited. Production source never passed as `state_path`.

Temporary initial copy SHA-256 **matches** production before:

```text
3d0b369d1f555d4ef9bbf7745adb7ff383fc0158582614fb10eff4538050b38d
```

Supported API only:

```python
automation_scheduler.recover_missed(
    now="2026-12-01T13:45:00+00:00",  # approved_utc_iso
    state_path="/data/data/com.termux/files/usr/tmp/opencode/socialai_scheduler_recovery_review_wigz68o2/scheduler_state.working.json",
    env={
        "SOCIALAI_SCHEDULE_STATE_PATH": "/data/data/com.termux/files/usr/tmp/opencode/socialai_scheduler_recovery_review_wigz68o2/scheduler_state.working.json"
    },
)
```

Isolated test environment for this test: `SOCIALAI_SCHEDULE_STATE_PATH=<temp>`, no production publishing vars needed; scheduler does not publish. `recover_missed` does not read `.env`. Production operation should pass actual production env **without printing secrets**, with `SOCIALAI_SCHEDULE_STATE_PATH=output/analysis/automation_scheduler_state.json`, and state path exact production. 

### Recovered result returned by API

```json
[
  {"run_id":"20261129-lon-s1","scheduled_at":"2026-11-29T09:00:00+00:00","reason_code":"MISSED_TRIGGER","recovery_count":1},
  {"run_id":"20261129-nyc-s1","scheduled_at":"2026-11-29T14:00:00+00:00","reason_code":"MISSED_TRIGGER","recovery_count":1},
  {"run_id":"20261201-sg-s1","scheduled_at":"2026-12-01T01:00:00+00:00","reason_code":"MISSED_TRIGGER","recovery_count":1},
  {"run_id":"20261201-lon-s1","scheduled_at":"2026-12-01T09:00:00+00:00","reason_code":"MISSED_TRIGGER","recovery_count":1}
]
```

### Before/after temporary-state comparison

| Metric | Before | After |
|---|---:|---:|
| temp sha256 | `3d0b369d1f555d4ef9bbf7745adb7ff383fc0158582614fb10eff4538050b38d` | `a7737916dbbb8f2f1463a6d72559d5e64f5085ecbbd17c82f8c69e5be33021e7` |
| runs | 5 | 8 |
| days | 4 | 7 |
| `active_run_id` | null | null |
| `updated_at` | `2026-11-29T07:36:20.654153+00:00` | `2026-12-01T13:27:16.315529+00:00` (real `_utcnow`, history uses supplied `now`) |
| `schema_version` | 1 | 1 |

Added day keys: `sg|2026-12-01`, `lon|2026-12-01`, `nyc|2026-12-01`. Added runs `20261201-sg-s1`, `20261201-lon-s1`, `20261201-nyc-s1`. No runs removed; no days removed. `updated_at` and new `generated_at` change. 

Verified on temp:
- only genuinely overdue, unexecuted `PLANNED` runs changed `missed/recovery_count/history`;
- no active or uncertain run altered; `active_run_id` remains null; no `CLAIMED`, `started_at`, `finished_at`, `result`, `claim_token`;
- no run claimed, started, executed; `claim_run` not called; `record_run` not called; `production_orchestrator` not called; no publication/reservation/reconciliation/counter file touched;
- no `scheduled_at` changed; no `scheduled_local`, `timezone`, `slot`, `day`, `session_id`, `source`, `reason_code` rewritten;
- no new session incorrectly marked missed: `nyc` `missed=false`, `recovery_count=0`; `scheduled_at=14:00Z`; current-day `sg/lon` marked only because actually past + grace and unexecuted; `nyc` not returned in `recovered`;
- no catch-up burst scheduled: `scheduled_at` unchanged; no `CLAIMED`; no execution. Raw `next_due_runs` still returns due entries; **not execution**. 
- `active_run_id=null`, no overlap. 

### No-catch-up + no-overlap isolated probe

On a second temp copy, after `recover_missed`, instantiated `supervisor.Supervisor` with temp heartbeat/lock/state, `probe_only=true`, `startup_grace_seconds=0`, `min_cycle_interval_seconds=0`, fake no-op `cycle_fn` raising if called, fake `restore_orphaned_timeout`, no device gate, `start(now=13:45Z)`, `poll(now=13:45Z)`. Result: `NO_ELIGIBLE_RUN`, `calls=[]`, `cycles_executed=0`, `last_would_execute=null`, `workflow_active=false`. No production scheduler. `nyc` at `14:00Z` not yet due at `13:45Z`, and overdue `scheduled_at < startup_at` filtered.

### `next_due_runs` on recovered temp

Called `next_due_runs(now=13:45Z, state_path=<temp>, env=<temp>)`; no catch-up execution. Temp hash before/after unchanged (`a773...`; no new planning). `due_count=6`; `scheduled_at` unchanged; all due `claimed_at=null`, `started_at=null`, `finished_at=null`, `result=null`. This is why §1 says `missed` is not cancellation. 

## 8. Bounded non-production tests

No broad production test command. All scheduler tests use temp state. Protected hashes rechecked after. `PUBLISHING_ENABLED` not set to live; no `production_orchestrator`. No `.env`. 

### Relevant focused commands and exact results

1. Scheduler inspection snippets (read-only actual implementation + `_localize`, `_tzinfo_for`, `_coerce_now`): passed; no state path writes for inspection.
2. Temporary API test snippet in §7: `recover_missed(... state_path=<temp> ...)` returned 4 records; production sha unchanged; no errors. 
3. Temporary no-catch-up `Supervisor` probe in §7: `NO_ELIGIBLE_RUN`; no calls. 
4. `next_due_runs` temp check: `due_count=6`, temp unchanged, no claims. 
5. `python -m unittest tests.test_automation_scheduler.AutomationSchedulerTests.test_04_missed_triggers_recovered_after_restart tests.test_automation_scheduler.AutomationSchedulerTests.test_07_overlap_blocked_until_active_run_completes tests.test_automation_scheduler.AutomationSchedulerTests.test_14_interrupted_claim_recovered_without_duplicate tests.test_automation_scheduler.AutomationSchedulerTests.test_15_unclaimed_plan_can_be_refined_by_performance_history tests.test_automation_scheduler.AutomationSchedulerTests.test_16_claim_and_record_honor_env_state_path tests.test_three_session_scheduler.ThreeSessionSchedulerTests.test_restart_recovery_interrupts_and_reclaims_once tests.test_three_session_scheduler.ThreeSessionSchedulerTests.test_global_overlap_blocks_another_timezone tests.test_supervisor.SupervisorTests.test_startup_never_executes_already_past_runs tests.test_supervisor.RealSchedulerIsolatedTests.test_real_due_runs_are_filtered_by_startup_time tests.test_supervisor.SupervisorTests.test_min_cycle_interval_prevents_burst tests.test_supervisor.SupervisorTests.test_workflow_lock_blocks_parallel_ui_workflow tests.test_supervisor.SupervisorTests.test_uncertain_cycle_is_never_replayed tests.test_supervisor.SupervisorTests.test_readiness_failure_preserves_publication_quota -v` -> **Ran 13 tests, OK**.
   - Same semantic list was first run with an invalid extra `tests.test_supervisor.SupervisorTests.test_real_due_runs_are_filtered_by_startup_time`; **1 loader error `AttributeError`, corrected to `tests.test_supervisor.RealSchedulerIsolatedTests...`**; corrected run passed. No production effect.
6. `python -m unittest tests.test_automation_scheduler tests.test_three_session_scheduler tests.test_supervisor` -> **Ran 47 tests, OK**. No skipped count printed; no failures/errors. Supervisor prints harmless `NOT_RUNNING` JSON from CLI test but command succeeds.
7. Prior focused screenshot checks from readiness report remain: `tests.test_capture_screen` 6 OK; combined 92 OK. Not repeated in scheduler review.

### Recovery contract test mapping

- `tests.test_automation_scheduler.test_04_missed_triggers_recovered_after_restart`: missed triggers, `MISSED_TRIGGER`, `missed`, `recovery_count`, `next_due_runs` doesn't catch up automatically; passed. Note test asserts raw due list; no execution.
- `tests.test_automation_scheduler.test_14_interrupted_claim_recovered_without_duplicate`: active claim recovery, idempotent, reclaim once, no duplicate run; passed. Not triggered production because no active claim.
- `tests.test_three_session_scheduler.test_restart_recovery_interrupts_and_reclaims_once`: restart recovery + reclaim once; passed.
- `tests.test_supervisor.test_startup_never_executes_already_past_runs`: already-past run never executes; passed.
- `tests.test_supervisor.RealSchedulerIsolatedTests.test_real_due_runs_are_filtered_by_startup_time`: real scheduler + startup filter; passed.
- `tests.test_supervisor.test_reboot_recovery_records_prior_instance_without_catchup` (in full `tests.test_supervisor`): reboot recovery no catch-up; passed.
- `tests.test_supervisor.test_min_cycle_interval_prevents_burst`: no burst; passed.
- `tests.test_automation_scheduler.test_07_overlap_blocked_until_active_run_completes`: `OVERLAP_ACTIVE_RUN`; passed.
- `tests.test_three_session_scheduler.test_global_overlap_blocks_another_timezone`: global no-overlap; passed.
- `tests.test_supervisor.test_workflow_lock_blocks_parallel_ui_workflow`: `WORKFLOW_ACTIVE`, non-blocking; passed.
- `tests.test_supervisor.test_uncertain_cycle_is_never_replayed`: uncertain runs not replayed; passed.
- `tests.test_supervisor.test_readiness_failure_preserves_publication_quota`: readiness failure no cycle/quota; passed.
- `tests.test_supervisor.test_single_instance_blocks_second_supervisor` (full suite): `ALREADY_RUNNING`; passed.
- No test skipped in these runs.

## 9. Production invariants / protected hashes

Five protected production files unchanged **before and after** this task; no hashes were overwritten/repaired; no baseline discrepancy found.

| File | Required SHA-256 | Before | After | Match |
|---|---|---|---|---|
| `output/publishing/publishing_records.json` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` | Yes |
| `output/publishing/publish_reconciliation_records.json` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` | Yes |
| `output/publishing/live_publish_reservation_history.json` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` | Yes |
| `output/publishing/live_publish_lifecycle.json` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` | Yes |
| `output/publishing/final_publish_reconciliation_summary.json` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` | Yes |

Production scheduler-state sha256 before/after **`3d0b369d1f555d4ef9bbf7745adb7ff383fc0158582614fb10eff4538050b38d`**; no production scheduler mutation. No publication counters/reservations/reconciliation/lifecycle mutation. No production launcher/supervisor. No `.env` read/printed. No credentials exposed. No unrelated worktree work reverted.

## 10. Unexpected behavior / discrepancies / remaining blockers

- **No baseline hash discrepancy**; no unexpected publication/scheduler mutation.
- `recover_missed` leaves `status=PLANNED`, doesn't remove `DUE_STATUSES`, doesn't set final `SKIPPED`/`FAILED`, and `next_due_runs` raw returns due. No-catch-up relies on `supervisor.py`. Operator must not treat `missed=true` alone as cancellation or execution prevention outside supervisor.
- `recover_missed` also creates current-day sessions and can mark genuinely overdue created `sg/lon` missed in addition to the four inspected entries; exact temp effects in §7. Not hidden; requires approval.
- `updated_at`, `generated_at`, `history` change in temp; `_utcnow` used for `updated_at/generated_at`, supplied `now` for recovery event. 
- `recover_missed` uses `grace` for **missed marking**; `next_due_runs` due uses `scheduled_at <= instant`; supervisor no-catch-up uses `scheduled_at > startup_at`; don't conflate.
- Base `SOCIALAI_SCHEDULE_TZ` / actual `SOCIALAI_SCHEDULE_RECOVERY_GRACE_MINUTES` / env session overrides / `SOCIALAI_SCHEDULE_SESSIONS` in production not read from `.env` in this review. Proposed `13:45Z` safe under inspected persisted state + default UTC + grace=10; operator must revalidate actual env. If not, BLOCK.
- `nyc` is currently not persisted in production but `_ensure_session_days` can create it. Safe because scheduled `14:00Z`, `missed=false`, no claims. Not currently "next session" persisted until supported `_ensure_session_days` runs. 
- **No production recovery applied.** Remaining blocker is only operator approval of exact operation. Secure keyguard, app restart, reboot recovery, off-to-on wake, MBS picker visibility, and live authorization remain outside this scheduler review (see readiness report), and no production live cycle is authorized. 
- Prior E2E/harness status in earlier reports not re-litigated; no scheduler code changed by this task.

## 11. Exact proposed production change list (FOR OPERATOR APPROVAL; NOT EXECUTED)

After operator revalidates current UTC `<2026-12-01T14:10Z`, `approved_utc_iso=2026-12-01T13:45Z` (or a recomputed safe `<scheduled+grace`), no active/uncertain run, production scheduler stopped, no other scheduler mutation, unchanged protected hashes, and actual scheduler env/grace/sessions:

1. **Backup for audit only:** copy `output/analysis/automation_scheduler_state.json` to a timestamped **non-production backup file**. Do not edit production JSON. Backup does not replace read-back verification.
2. **One supported production API call**, exactly on production path; no production orchestrator, no `claim_run`, no `record_run`, no `next_due_runs` for execution, no `publish`, no `production_orchestrator`, no supervisor startup:
   ```python
   import automation_scheduler

   automation_scheduler.recover_missed(
       now="<approved_utc_iso>",  # proposed: 2026-12-01T13:45:00+00:00
       state_path="output/analysis/automation_scheduler_state.json",
       env=<actual production environment; scheduler keys; no secrets printed>,
   )
   ```
   `SOCIALAI_SCHEDULE_STATE_PATH` should match `state_path`.
3. **Expected scheduler-only effects at proposed cutoff** (based on current production + defaults + temp test):
   - `20261129-lon-s1`: `missed=true`, `recovery_count=1`, `MISSED_TRIGGER_RECOVERED`, no claims; `20261129-nyc-s1` same. 
   - `20261126-s1/s2`: already missed `recovery_count=1`, not re-marked. 
   - `_ensure_session_days` creates `20261201-sg-s1`, `20261201-lon-s1`, `20261201-nyc-s1` (+ day keys) if absent; `sg/lon` then marked missed `recovery_count=1`; **`20261201-nyc-s1` remains `missed=false`, `recovery_count=0`**. 
   - `updated_at` / generated/history timestamps change; `scheduled_at`, `scheduled_local`, `timezone`, `status`, `active_run_id`, no publication fields change. `active_run_id=null`. `20261129-sg-s1` unchanged. 
4. **No publication changes:** no `output/publishing/*`; no `publishing_records`, `publish_reconciliation_records`, `live_publish_reservation`, `live_publish_reservation_history`, `live_publish_lifecycle`, `final_publish_reconciliation_summary`, `daily_usage`, `live_publish_limit`, `automation_policy`, MBS identity changes. No `claim_run`, no `record_run`, no `recover_missed` on publication records, no reservation release/reconciliation. 
5. **Verify read-back:** production scheduler sha changes only as expected; run diff exactly §7; no active/uncertain run; no claimed/started/finished/result added; no extra history; `nyc` safe; protected five hashes unchanged; scheduler activation/policy unchanged; production scheduler remains stopped unless **separate** authorization. 
6. **No-catch-up reliance:** separately authorize any future `supervisor.py` start only after reviewing `startup_at`, `startup_grace`, `min_cycle_interval`, no active run, no uncertain runs, `startup_at < scheduled_at`, no device blockers, production publishing gates. **No catch-up in this recovery task.**

### Stop condition

No further action is required by this review. Stop. Do not apply `recover_missed`, start supervisor, invoke launcher, claim/execute `nyc`, catch up `20261126`/`20261129`, or publish. 

## 12. Final confirmation

**READY FOR OPERATOR APPROVAL** — the safe recovery proposal above is ready for separate explicit operator authorization.

Confirmed explicitly: **no production scheduler recovery was performed; no production scheduler state was edited; no supervisor was started; no production scheduler launcher was invoked; no catch-up execution occurred; no production_orchestrator run; no live publishing; no reservation/reconciliation/release/counter/policy/publication mutation; all five protected hashes unchanged.** Temporary tests used unique non-production copies. Unrelated working-tree changes preserved.
