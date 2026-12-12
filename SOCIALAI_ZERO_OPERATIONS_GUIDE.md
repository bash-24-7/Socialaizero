# SocialAI Zero — Operations Guide

Date: 2026-12-02  
Scope: zero-budget, unattended-capable (pending external prerequisites) Android automation  
Runtime: Termux + Shizuku/rish + AutoX.js v6 + Meta Business Suite

> **Safety first.** This guide does not authorize live publishing. Production
> supervisor start, live publication, reservation/release mutation, and `.env`
> production enablement require explicit operator authorization.

## 1. Architecture

| Component | Role |
|---|---|
| `supervisor.py` | Sole persistent scheduler/watchdog. Single instance via `flock`. Polls due runs, issues claim authorization, hands off to orchestrator. |
| `automation_scheduler.py` | Durable schedule state, no-catch-up claim boundary, recovery bookkeeping. |
| `production_orchestrator.py` | Exact scheduled run execution through existing gates. |
| `automation_runner.py` | Non-publishing automation/session helpers; reconciled to fail closed on production claims. |
| `android_control.py`, `android/*` | Shizuku/rish, wake, foreground, screenshot, device readiness. |
| `publishing/*` | MBS caption/attachment/publish/verify/reconciliation with proof-gated safety. |

## 2. Preconditions

- Android device unlocked/accessible for the chosen operation mode; secure keyguard unattended operation is **not verified**.
- Packages present: `com.termux`, `moe.shizuku.privileged.api`, `org.autojs.autoxjs.v6`, `com.facebook.pages.app`.
- Shizuku running; `rish` reachable.
- AutoX accessibility enabled; AutoX screenshot unsupported by design (use `android_control`/screencap path).
- `.env` present with required API keys; publishing flags remain disabled unless explicitly authorized.
- Protected production records/scheduler state untouched.

## 3. Safe validation (no live publish)

From repo root:

```bash
cd /data/data/com.termux/files/home/SocialAI-Zero
PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1 python3 -m unittest discover -s tests -p 'test_*.py'
```

Focused scheduler check:

```bash
PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1 python3 -m unittest \
  tests.test_scheduler_no_catchup_hardening tests.test_supervisor \
  tests.test_automation_scheduler tests.test_automation_runner \
  tests.test_production_orchestrator
```

## 4. Supervisor dry-run / probe (operator-authorized runtime check)

The supervisor CLI supports safe probes. `--dry-run` sets publish flags through
the existing guard path; `--probe-only` must not execute a cycle.

```bash
cd ~/SocialAI-Zero
python supervisor.py --probe-only --dry-run --report-path output/analysis/supervisor_probe.json
python supervisor.py --status
python supervisor.py --diagnostics
```

Do **not** start `run_forever`/launcher in production without explicit operator authorization.

## 5. Termux:Boot (external prerequisite)

Current device state: `com.termux.boot` package **not installed**. Boot script is
configured and byte-identical:

- `~/SocialAI-Zero/termux_boot_socialai_zero.sh`
- `~/.termux/boot/socialai-zero-supervisor.sh`

Installation and reboot test are operator actions:

1. Install Termux:Boot from the same trusted source/channel as Termux.
2. Grant required Android permissions / disable battery optimization as appropriate.
3. Reboot device and verify boot metadata/log/heartbeat show startup without catch-up.
4. Do not claim unattended readiness until a real reboot has been observed.

## 6. Three authorized sessions

Defined in `automation_sessions.py` / policy: Singapore, London, New York —
09:00 local in each timezone, DST-aware. Daily cap: max 3 FB+IG combined
publications/day, enforced by reservation/lifecycle gates.

No-catch-up invariant: if a trigger is missed, it is recorded as missed and is
never executed later. Older missed triggers must not block a current claimable session.

## 7. Live publishing (BLOCKED pending authorization)

Before any live publish, all must be true:

- explicit operator authorization for one supervised live publication;
- `PUBLISHING_ENABLED=1` and `PUBLISHING_DRY_RUN=0` intentionally set only for that authorized run;
- preflight passes: identity fingerprint `mbsid1:3b4614709...`, exact destinations, candidate image integrity, caption/section validation, no uncertain active run;
- post-publication verification and reconciliation complete before any reservation release.

Never retry a tap on uncertain outcome. Never mutate production records in tests.

## 8. Monitoring

- `output/analysis/supervisor_heartbeat.json` (runtime; contains no secrets)
- `output/analysis/automation_scheduler_state.json` (protected production state)
- `output/publishing/` records (protected; proof-gated mutations only)
- `termux_boot_*.log` / metadata files when boot testing is authorized

## 9. Rollback / stop

- Stop supervisor: send SIGTERM to supervisor process or use supported stop path; it waits for in-flight cycle boundary.
- Do not kill mid-publish.
- Preserve state and evidence; run diagnostics before restart.
- Never `git reset --hard`, `git clean`, or delete protected output records.
