# Scheduler No-Catch-Up Hardening — Implementation Report

Status: **IMPLEMENTED IN CODE / ISOLATED TESTS PASSING / NOT PRODUCTION-ACTIVATED**  
Date: 2026-12-02 (session)  
Scope: Workstream A only (scheduler claim-authorization hardening). No production supervisor/launcher/orchestrator started. No live Android/MBS/publication/reservation/reconciliation/counter/policy/`.env` mutation.

## Files changed

- `automation_scheduler.py` — added lower-level no-catch-up claim contract: `ClaimAuthorization` (sealed, in-process registry), `issue_supervisor_claim_authorization`, `issue_test_claim_authorization`, `claim_scheduled_run`, hardened `claim_run` with fail-closed authorization, temporal/overlap/uncertain checks under `_state_lock`.
- `supervisor.py` — `poll()` issues supervisor claim authorization via real scheduler issuer and passes `claim_authorization` to `cycle_fn`; compatibility fallback for test doubles lacking `claim_authorization` kwarg.
- `production_orchestrator.py` — `run_scheduled_cycle` / `_run_scheduled_cycle_impl` accept `claim_authorization` and `require_claim_authorization`; pass through to `automation_scheduler.claim_run`.
- `automation_runner.py` — `run_scheduled_session` accepts `claim_authorization` / `require_claim_authorization`; defaults to isolated-fixture legacy mode only when resolved scheduler state path is not production default/env path.
- `tests/test_automation_scheduler.py` — isolated-fixture claim calls marked `require_claim_authorization=False`; overlap test timing adjusted for no-early-claim invariant.
- `tests/test_three_session_scheduler.py` — isolated-fixture claim calls marked `require_claim_authorization=False`.
- `tests/test_supervisor.py` — isolated targeted run test now within recovery grace and uses `require_claim_authorization=False`.
- `scheduler_simulation.py` — isolated-fixture claim calls marked `require_claim_authorization=False`.
- `output/audit_2026-11-23/full_automation_e2e.py` — isolated-fixture claim calls marked `require_claim_authorization=False`.
- `tests/test_scheduler_no_catchup_hardening.py` — new isolated tests for required hardening cases.
- `SCHEDULER_NO_CATCHUP_HARDENING_PROPOSAL.md` — updated with inspection-time worktree drift observation and confirmation.

## Exact API/authorization contract

- `claim_run(run, *, state_path=None, now=None, env=None, claim_token=None, claim_authorization=None, require_claim_authorization=True)`
  - Default fail-closed: no valid registered authorization => `CLAIM_AUTHORIZATION_REQUIRED`.
  - `require_claim_authorization=False` allowed only for isolated non-production fixture state paths; production default/env paths still fail closed.
  - Isolated legacy mode still enforces: scheduled <= now, `missed=true + PLANNED` rejected, status/claimed/final/uncertain/active-overlap checks.
- `claim_scheduled_run(...)` — wrapper calling `claim_run(..., require_claim_authorization=True)`.
- `issue_supervisor_claim_authorization(...)` — creates registered `ClaimAuthorization` with `mode=production`, bound to supervisor instance id, state path, run id, scheduled_at, startup_at, not_before, grace, min cycle, last_cycle_at, uncertain_runs. Rejects workflow_active and pre-startup/scheduled-after-now issuance.
- `issue_test_claim_authorization(...)` — creates registered `ClaimAuthorization` with `mode=test`; `claim_run` rejects TEST mode for production default/env scheduler state paths.
- `ClaimAuthorization` cannot be constructed publicly (sealed `__init__`); registry-registered instances only.

## Before/after claim-path behavior

| Case | Before | After |
|---|---|---|
| Direct `claim_run` on overdue/missed PLANNED | Could claim (lower-level) | Fail closed without valid supervisor auth; missed+PLANNED rejected as `MISSED_SESSION_NOT_CLAIMABLE` |
| Direct production caller without auth | Possible | `CLAIM_AUTHORIZATION_REQUIRED` (production path) |
| Forged/stale/cross-supervisor/cross-run auth | N/A | `CLAIM_AUTHORIZATION_REQUIRED` |
| Scheduled before startup / grace / cooldown / future | Enforced only by `Supervisor.poll` | Rechecked at claim boundary with supervisor-issued auth |
| Active/uncertain/overlap | Partial at claim boundary | Rechecked under `_state_lock` |
| Recovery | No claim/execute | Unchanged; still no claim/execute |
| Isolated temp fixture tests | Worked | Work with `require_claim_authorization=False` or test auth; no-catch-up invariants still enforced |

## Affected callers

- `supervisor.py:poll` — issues production auth and passes to cycle_fn. **Safe.**
- `production_orchestrator.run_scheduled_cycle/_impl` — accepts/passes auth; direct production call without auth fails closed. **Safe.**
- `automation_runner.run_scheduled_session` — accepts auth params; auto-allows isolated fixture legacy only for non-production state path. **Safe for production; compatible for isolated fixtures.**
- `scheduler_simulation.py` — isolated fixture calls updated. **Safe.**
- `output/audit_2026-11-23/full_automation_e2e.py` — isolated fixture calls updated. **Safe.**
- Scheduler tests — updated to isolated fixture auth/flag. **Safe.**

## Locking/atomicity

- `_state_lock(path)` is acquired before reading/mutating scheduler state in `claim_run`; idempotence, auth validation, temporal/overlap/uncertain checks, claim mutation, and `_write_state` happen inside the same lock.
- `_write_state` remains atomic (`json.tmp`, fsync, replace, dir fsync). Write failure propagates; no claimed state is persisted on write exception.
- Supervisor has its own process flock and workflow lock; claim authorization is issued before calling cycle but claim_run still rechecks mutable state under scheduler lock. No new lock ordering inversion introduced (supervisor locks outside; scheduler state lock inside claim_run).

## Test commands and results

Environment: `PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1`

| Command | Result |
|---|---|
| `python -m unittest tests.test_automation_scheduler tests.test_three_session_scheduler` | **26 tests, OK** |
| `python -m unittest tests.test_supervisor` | **22 tests, OK** (final, includes new auth-stripping retry regression) |
| `python -m unittest tests.test_automation_runner` | **10 tests, OK** |
| `python -m unittest tests.test_scheduler_no_catchup_hardening` | **18 tests, OK** initially; **23 tests, OK** final (5 added regressions) |
| `python -m unittest tests.test_scheduler_no_catchup_hardening tests.test_supervisor tests.test_automation_runner tests.test_automation_scheduler tests.test_production_orchestrator` | **117 tests, OK** final |
| `python -m unittest discover -s tests -p 'test_*.py'` | Baseline before reconciliation: **1812 tests, FAILED (4 failures, 1 error, 1 skipped)**; final after reconciliation: **1828 tests, OK (1 skipped)** in 178.489s |

## Protected hash verification

Before and after (unchanged):

- `output/analysis/automation_scheduler_state.json`: `5e6e541a78e56d74cd5c6eda8102f1270d82c9e4207144c850fa01d6068a0a77`, `active_run_id=null`
- `output/publishing/publishing_records.json`: `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347`
- `output/publishing/publish_reconciliation_records.json`: `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362`
- `output/publishing/live_publish_reservation_history.json`: `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990`
- `output/publishing/live_publish_lifecycle.json`: `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828`
- `output/publishing/final_publish_reconciliation_summary.json`: `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c`

## Safety confirmation

- No production supervisor started.
- No `termux_supervisor_launch.sh` run.
- No production orchestrator/workflow/cycle executed.
- No Android/MBS interaction, no Publish/Share.
- No reservation/publication/reconciliation/counter/lifecycle mutation.
- No `.env`/credentials/config change.
- No git reset/clean/stash/stage/commit/push.
- Unrelated dirty/untracked work preserved.

## Final review fixes and regression coverage

Independent `code-reviewer` review found two genuine issues; both fixed:

1. **Critical — unauthorized idempotent claim bypass.** The idempotent `CLAIMED` fast path returned success before authorization validation. Fixed by validating the capability first and requiring a matching non-empty claim token in production mode. Regression: `test_unauthorized_idempotent_claim_fails_closed`, `test_isolated_idempotent_claim_requires_matching_token`.
2. **Warning — supervisor retry stripped authorization.** A legacy/injected `cycle_fn` raising `TypeError` on `claim_authorization` caused a retry without the capability. Fixed by failing closed with `CLAIM_AUTHORIZATION_UNSUPPORTED_CYCLE_FN`. Regression: `test_legacy_cycle_typeerror_never_retries_without_authorization`.

Also fixed:
- `next_due_runs` excludes `missed=true` bookkeeping runs, so older missed sessions cannot block a current claimable session. Regression: `test_missed_trigger_does_not_block_current_session`.
- Repository-based production-state detection replaced env-path detection, with chdir defence and resolution fail-closed.
- Latent `str + timedelta` crash in `issue_test_claim_authorization`.

## Remaining blockers / limitations

- Workstreams B–F are implemented per existing reports but not all re-verified on device in this session.
- `20261201-nyc-s1` remains expired/unclaimed in production scheduler state (separate operator decision required; do not catch up).
- Termux:Boot absent/unverified, reboot/app-restart/secure keyguard/MBS picker reliability unverified.
- Claim authorization is in-process registry; it prevents ordinary caller forgery but assumes same-process trust boundary. Acceptable for current architecture; do not serialize it as a public token.
- Production supervisor not started/verified unattended.

## Recommended next safe step

1. Install Termux:Boot and perform an operator-authorized reboot/startup test.
2. Authorize one supervised live publication and reconcile it independently.
3. Only after those pass, authorize production supervisor start.
4. Re-run MBS picker/AutoX device checks on the current build before first unattended day.
