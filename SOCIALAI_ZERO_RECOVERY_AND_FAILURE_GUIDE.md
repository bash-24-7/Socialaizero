# SocialAI Zero — Recovery & Failure Guide

Date: 2026-12-02  
Scope: safe failure behavior and restart recovery without catch-up or live publishing.

## 1. Core invariants

- **No catch-up:** a missed/expired trigger is recorded for bookkeeping only and is never executed later.
- **Missed triggers do not block current sessions:** `next_due_runs` excludes `missed=true`; a current claimable session proceeds.
- **Durable claim authorization:** production claims require a registered, supervisor-issued in-process capability. Caller booleans and timestamps are never trusted.
- **No overlap:** one active workflow/run at a time; active or uncertain runs block new claims.
- **No blind retry:** any uncertain publish/share outcome is never automatically retried.
- **Proof-gated release:** reservation release occurs only after publication verification/reconciliation.
- **Fail closed:** malformed flags, ambiguous device/UI evidence, or forged/stale/cross-supervisor authorization stop the action.

## 2. Restart recovery

- `automation_scheduler.plan_day`/`plan_sessions` is idempotent.
- `recover_missed` marks missed/interrupted runs and increments recovery counts; it never claims or executes a run.
- On supervisor restart, only triggers with `startup_at < scheduled_at <= now` and within the configured startup grace/cooldown are eligible.
- Older missed triggers stay bookkeeping-only and cannot be claimed by a later process.
- An `INTERRUPTED` run is only reclaimable if no-catch-up, uncertainty, overlap, and cooldown checks all pass.

Recovery-related tests:

```bash
PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1 python3 -m unittest \
  tests.test_automation_scheduler tests.test_scheduler_no_catchup_hardening \
  tests.test_supervisor
```

## 3. Supervisor heartbeat and locks

- Single-instance lock: non-blocking `flock` on the supervisor lock file.
- Heartbeat/report payloads are whitelisted; credentials are never written.
- Workflow lock prevents concurrent cycles in one supervisor.
- Boot-id/heartbeat recovery detects stale process state.

Diagnostics (safe; no publication):

```bash
python3 supervisor.py --status
python3 supervisor.py --diagnostics
```

## 4. Device readiness failures

- Wake/display/readiness failure is recorded as a device deferral with error code and bounded retry count.
- Deferrals never consume publication quota.
- Foreground verification failures produce zero input.
- Secure-keyguard and unattended device reliability remain **unverified**; do not assume them from unit tests.

## 5. Content/research/image failures

- Ineligible captures (`NEEDS_REVIEW`, `STITCH_UNVERIFIED`) are never promoted or published.
- `CURRENT`/`BACKGROUND`/`DATE_UNKNOWN` classification gates freshness claims; no snippet-only recency assertions.
- Gemini API failures → `AI_REVIEW_ERROR`; no invented facts.
- Missing/empty/unopenable/wrong candidate images fail closed.
- Image provider failures do not retry paid/alternate providers; zero-budget provider set is preserved.

## 6. Publishing failures

- Wrong identity or destination fails before any tap.
- Wrong candidate image or caption mismatch fails before any tap.
- Uncertain publish/share result blocks all further automatic action.
- Three FB+IG combined publications/day cap is enforced by reservation/lifecycle records.
- Reservation release requires proof; never manually mutate protected production records.
- One Publish/Share tap per candidate; no blind retry.

## 7. Reboot / Termux:Boot

Current state:

- `com.termux.boot` is **not installed** on the device.
- `~/.termux/boot/socialai-zero-supervisor.sh` exists and is byte-identical to `termux_boot_socialai_zero.sh`.
- No real reboot test was performed.
- Do not classify boot-time autostart or reboot recovery as verified.

Operator steps: install Termux:Boot, authorize startup, reboot, then verify boot metadata/log and scheduler heartbeat show no catch-up burst.

## 8. Safe recovery checklist

1. `python3 supervisor.py --status` / `--diagnostics`.
2. Verify `active_run_id` and `uncertain_runs` in scheduler state.
3. Verify protected production hashes unchanged (see test report).
4. Run focused scheduler/supervisor tests.
5. Run full suite before any production start.
6. Only after explicit authorization, start supervisor in probe/dry mode first.
7. Never `git reset --hard`, `git clean`, stash, stage, commit, or push as part of recovery.
8. Never delete `output/publishing/*`, scheduler state, or captured evidence.
