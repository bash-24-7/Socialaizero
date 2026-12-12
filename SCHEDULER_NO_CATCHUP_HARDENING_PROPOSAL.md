# Scheduler No-Catch-Up Hardening Proposal

Status: **INSPECTION AND DESIGN ONLY — NOT IMPLEMENTED**  
Repository: `/data/data/com.termux/files/home/SocialAI-Zero`  
Scheduler remains **`supervisor.py` as sole persistent scheduler**; `automation_scheduler.py` is persistence/atomic-claim utility; `production_orchestrator.py` remains workflow/orchestrator, not a scheduler.

No code changes, production scheduler changes, supervisor start, launcher, orchestrator, Android/MBS operation, publication, reservation, reconciliation, release, policy/`.env`, or Git operation occurred. No production state was read for mutation or tested as writable fixture.

## 1. Executive finding

`supervisor.py` already enforces no-catch-up **at its scheduler boundary**:

```python
startup_at < scheduled <= instant
```

with `startup_at < scheduled_at`, startup grace, cooldown, `uncertain_runs`, `device_deferrals`, `_workflow_lock`, then `production_orchestrator.run_scheduled_cycle(...)`. 

But `automation_scheduler.claim_run()` itself **does not enforce no-catch-up**. It accepts `run` + `now`, reads `scheduled_at`, but does not require scheduled time to be past/future relative to `now`, does not know `startup_at`, does not require supervisor authorization, does not filter `missed`, and does not independently reject active uncertain publication state. `automation_scheduler.next_due_runs()` returns overdue runs, does not filter `missed`, and does not apply `startup_at`. `missed=true` **is not cancellation**. `DUE_STATUSES=(STATUS_PLANNED, STATUS_INTERRUPTED)`. 

Exact current production path is safe only because `production_orchestrator.run_scheduled_cycle()` is called by `supervisor.py` after `Supervisor.poll()` filtering. Direct calls to `claim_run`, `next_due_runs`, or `run_scheduled_cycle` bypass `Supervisor`. `automation_runner.run_scheduled_session()` also calls `claim_run` after `plan_day` over all planned windows; see exact below; it has no catch-up filter. 

**Proposal:** add a lower-level **`claim_scheduled_run` / `claim_run(..., no_catchup=..., startup_at=..., not_before=..., supervisor_authorization=...)`** atomic path, and use it from `production_orchestrator`, while preserving `Supervisor.poll`. Do not silently tighten current `claim_run` for all callers; minimal safe rollout can leave `claim_run` compatible but require explicit `no_catchup` context on production scheduled claims. If objective later demands no direct claims, make no-catch-up default in a separate reviewed major version and audit callers. 

## 2. Exact current code-path findings

### 2.1 `automation_scheduler.claim_run(run, *, state_path=None, now=None, env=None, claim_token=None)`

`automation_scheduler.py`, lines ~1202-1286.

1. Accepts `run` dict or `run_id`.
2. Rejects blank/unknown `run_id` `ERROR_UNKNOWN_RUN`.
3. Uses `_resolve_state_path(state_path, env)`.
4. Acquires `_state_lock(path)` (`fcntl.flock LOCK_EX|LOCK_NB`, `LOCK_TIMEOUT_SECONDS=10`, `_LOCK_POLL_SECONDS=.05`).
5. `_load_state`.
6. `record = state["runs"].get(run_id)`.
7. **Final statuses** `FINAL_STATUSES=(STATUS_COMPLETED, STATUS_SKIPPED, STATUS_FAILED)` -> `ERROR_ALREADY_FINALIZED`.
8. **`STATUS_CLAIMED` + `claimed_at`**:
   - `claim_token is not None`, persisted token present, and different token -> `ERROR_ALREADY_CLAIMED`;
   - otherwise -> `claimed=true`, `idempotent=true`, `error_code=null`, original `claimed_at`, `active_run_id`, run snapshot. **Same caller/token can receive idempotent `claimed=true`, but no second `CLAIMED` transition.**
9. `active_id=state["active_run_id"]`; if active and different `active_id`, active `STATUS_CLAIMED`, no `finished_at` -> `ERROR_OVERLAP` (`OVERLAP_ACTIVE_RUN`). 
10. `claimed_at = _coerce_now(now, _tzinfo_for(record["timezone"])).isoformat()`. `now` defaults `_utcnow`; naive `now` is interpreted in **run timezone**, then UTC; not scheduled time. 
11. Sets `record["status"]=STATUS_CLAIMED`, `claimed_at`, `claim_token`, appends `CLAIMED` or `RECLAIMED_AFTER_INTERRUPTION`, `state["active_run_id"]=run_id`, `updated_at`, `_write_state`. 
12. No `missed` check, no `scheduled_at` time check, no `scheduled_at <= now`, no `startup_at`, no `startup_grace`, no `not_before`, no `last_cycle`, no catch-up authorization, no scheduler `uncertain` check, no `STATUS_INTERRUPTED` rejection, no publication uncertainty check, no production candidate/policy check. 
13. **`STATUS_INTERRUPTED` is claimable** (`DUE_STATUSES`). `interrupted=true` + `RECLAIMED_AFTER_INTERRUPTION`. Recovery does not execute. `STATUS_CLAIMED` not claimable by new token; `STATUS_COMPLETED/SKIPPED/FAILED` not. There is no scheduler `STATUS_UNCERTAIN` in current `automation_scheduler` statuses; publication uncertainty is represented by `production_orchestrator`, `Supervisor`, `live_publish_limit`, and publishing records. 
14. `_state_lock` + read-modify-write + atomic `_write_state` (`json.tmp`, `fsync`, `replace`, directory `fsync`) serializes concurrent claims across processes. `_state_lock` failure `LOCK_UNAVAILABLE`. 

### 2.2 `automation_scheduler.next_due_runs(now=None, state_path=None, env=None)`

`automation_scheduler.py`, ~1170-1200. 

- `_config`, `_resolve`; `_coerce_now(now, base_tz)`, `_tzinfo_for`. 
- `_ensure_session_days` or `_plan_into_state`, `_merge_plan`, `_merge_session_plan`, `_write_state` if planning adds current-day sessions. It **can write scheduler state**, but it does not claim. In this audit, not called on production. 
- `DUE_STATUSES=(STATUS_PLANNED, STATUS_INTERRUPTED)`. 
- `scheduled=datetime.fromisoformat(run["scheduled_at"])`, `scheduled <= instant`, `scheduled_at` ISO UTC. 
- `status not in DUE_STATUSES` rejected. `FINAL_STATUSES`, `CLAIMED` excluded. 
- **`missed` not checked.** `claimed_at`, `started_at`, `finished_at`, `result`, `interrupted`, `recovery_count`, active `active_run_id` not checked here. 
- No `startup_at`, no `startup_grace`, no `min_cycle`, no `uncertain`, no publication check. 
- **No `scheduled_at > startup_at` filter.** No-catch-up must not rely on raw `next_due_runs`. 
- `due.sort((scheduled_at,run_id))`, oldest first. Never claims/runs. 

### 2.3 Related eligibility / time / recovery

- `_coerce_now` `datetime.fromisoformat(... replace Z)`, naive -> `tz`, `.astimezone(timezone.utc)`. 
- `_tzinfo_for` `zoneinfo.ZoneInfo`, built-in DST fallback. `_localize`, `_build_session_plan`, `_ensure_session_days`, `_merge_session_plan`, `_merge_plan`. `_localize` handles DST gap shift/fold=0. No changes proposed. 
- `recover_missed(now=None,state_path=None,env=None)`, ~1342-1430. Acquires `_state_lock`; `_ensure_session_days`; `grace_minutes` default 10 (`SOCIALAI_SCHEDULE_RECOVERY_GRACE_MINUTES`). 
  - **Active-claim recovery:** `active_run_id==run_id`, `STATUS_CLAIMED`, no `finished_at`, `claimed_at`, `instant-claimed_at>=grace` -> `STATUS_INTERRUPTED`, `interrupted=true`, `recovery_count++`, `INTERRUPTED_RECOVERY`, `active_run_id=null`. No claim/publish. 
  - **Missed trigger:** `STATUS_PLANNED`, `not missed`, `instant-scheduled_at>=grace` -> `missed=true`, `recovery_count++`, `MISSED_TRIGGER_RECOVERED`. No status cancellation, no claim/publish, `scheduled_at` unchanged. 
  - repeated calls idempotent for already-missed/recovered. 
- `record_run` separate, requires existing run; `started_at`, `finished_at`, `result`, scheduler status `SKIPPED`/`FAILED`/`COMPLETED`/`INTERRUPTED`; clears `active_run_id`. `result.status=UNCERTAIN` + `finished_at` does not create scheduler `STATUS_UNCERTAIN`; publication safety is separate. 

### 2.4 `Supervisor.start()`

`supervisor.py`, ~339-381. 

- `instant=_parse(now or _now)`. 
- `_acquire_instance_lock` first; `_lock_handle`, `flock LOCK_EX|LOCK_NB`, `ALREADY_RUNNING`. 
- `_load_prior_heartbeat`; fresh heartbeat; `started_at=_iso(instant)`, **`startup_at=_iso(instant)`**, `last_heartbeat`, `cycles=0`, etc. 
- `startup_at` is **this supervisor instance startup**, not scheduled time; set before `_write_heartbeat`. 
- `startup_grace_seconds` default `DEFAULT_STARTUP_GRACE_SECONDS=120`, CLI `--startup-grace`, no negative. 
- `min_cycle_interval_seconds=300`, `poll_interval=60`, CLI min `30`, `MIN...`, `CYCLE_COOLDOWN`, `STARTUP_GRACE`. 
- If prior `STATUS_RUNNING`, `_recovery_reason`, `recovered_from`, `scheduler.recover_missed(...)`. **No claim**; `recover_missed` only; prior `STOPPED` no recovery. 
- `restore_orphaned_timeout`, `STATUS_RUNNING`.  no catch-up. 
- `__enter__` `start`, `__exit__` `shutdown`. 

### 2.5 `Supervisor.poll()`

`supervisor.py`, ~423-574. 

Order:
1. `STATUS_RUNNING` check `ERROR_NOT_STARTED`.
2. `instant=_parse(now or _now)`, `last_poll_at`.
3. `startup_at=_parse(...)`, `STARTUP_GRACE` `instant-startup_at < startup_grace`.
4. `last_cycle_at`, `CYCLE_COOLDOWN` `instant-last_cycle_at < min_cycle_interval`.
5. `scheduler.next_due_runs(...)`.
6. For each run `_parse(scheduled_at)`, invalid skipped; **`if not (startup_at < scheduled <= instant): continue`**.
7. `run_id in uncertain_runs` skipped; `_deferral_reason` skipped.
8. `eligible`; at most `eligible[0]`, `max one trigger per poll`. 
9. `probe_only and not probe_device` -> `WOULD_EXECUTE`, no cycle; `probe_device` -> `gate.prepare`, no cycle. 
10. `_workflow_lock.acquire(blocking=False)` -> `ERROR_WORKFLOW_ACTIVE`.
11. `workflow_active`, `gate.prepare`, `production_orchestrator.run_scheduled_cycle(... run_id...)`, `_safe_result`, `uncertain_runs`, `_workflow_lock.release`, `gate.restore`. 
12. `probe_only` no publication.  

`Supervisor.poll` `last_cycle_at` set only after actual cycle, not `WOULD_EXECUTE`.  

### 2.6 `production_orchestrator.run_scheduled_cycle()`

`production_orchestrator.py`, ~1857-2009 (wrapper + `_run_scheduled_cycle_impl`). 

- `policy=automation_policy.load_policy`, `_effective_environment`, `policy["authorization"].scheduler is true`. 
- `scheduler_activation_gate` before scheduler mutations/cycle. `candidate`, `policy`, `records`, `scheduler_state`, `reconciliation`, `env`, `now`, `active_run_id`, `stale_claim`. 
- `recover_missed(now=now,...)`, `plan_sessions`/`plan_day`. 
- `target_day`, `next_due_runs`, `target_day`, optional `run_id` targeted; `RUN_NOT_DUE`. 
- `claim_run(run, now=now, env=effective_env, claim_token=_PROCESS_CLAIM_TOKEN)`. 
- **No `startup_at` passed.** Relies on `Supervisor` pre-filter. `claim_run` scheduled `scheduled<=now`. 
- `run_cycle`, exception -> `STATUS_FAILED`, `record_run`, `STATUS_BLOCKED/FAILED` scheduler result -> `STATUS_FAILED`. 
- No catch-up itself. 

### 2.7 `production_orchestrator` scheduler activation + publication gates

`scheduler_activation_gate` `publishing/publish_reconciliation.py`, ~475-...: `verified=FINAL_RECONCILED`, `transaction=TXN_RECONCILED`, destinations verified, `idempotent`, `no_duplicates`, `within_limit=published_today<limit`, `no_reservation`, `scheduler_ready`, `scheduler_authorized`, `live_config`, policy, etc. `scheduler_ready` `active_run_id in (None,"")`, no stale `CLAIMED`. No `missed`, `startup_at`, `scheduled_at` no-catch-up at this layer because `Supervisor` + `next_due`. No publication change proposed. 

`run_cycle` `scheduler_activation_gate`; `automation_scheduler.should_publish`, `dry_run_guard`, `live_publish_limit.get_reservation`, `is_published`, `has_unresolved_attempt`, `export`, `normalize_attachment_identity`, `reserve_daily_usage`, `publish_candidate`, `record...`. 

**No automatic retry uncertain publication:** `Supervisor.uncertain_runs`, `_UNCERTAIN_ERROR_CODES`, `production_orchestrator.has_unresolved_attempt`, `scheduler_activation_gate._later_unresolved`, `live_publish_limit` `STATUS_UNCERTAIN`, `STATUS_FAILED_UNRESOLVED`, `ERROR_UNRESOLVED_SUBMISSION`, `ERROR_UNCERTAIN_RESULT`, `ERROR_PARTIAL_PUBLICATION`, `retry_uncertain`, `publish_attempted`, `meta_business_suite_publisher` no re-tap.  

### 2.8 Publishing safeguards

`publishing.meta_business_suite_publisher`:
- `check_eligibility` read-only candidate/stitch/capture/image/approval/evidence/research/content/caption/image/dedup. 
- `_publish_candidate_flow` per-candidate lock, `dry_run_guard`, `reserve_live_publish` before Android, `attachment_identity`, `confirm_post_matches_candidate`, `verify_review_identity`, `verify_publish_control`, `dry_run_guard.assert_publish_action_allowed("final_publish")`, one `attachment.tap`, `verify_publication_in_content_section`, no retry, `STATUS_UNCERTAIN`, `reconciliation`. 
- **No changes proposed.** 

`publishing.live_publish_limit` single slot `flock`, `reserve_live_publish`, no release on uncertain, `reconcile_reservation`, `release_reconciled_reservation` proof, `posts_per_day=3`. `production_orchestrator.reserve_daily_usage`. `scheduler_activation_gate`.  No new proposal weakens. 

## 3. Every caller of `claim_run` / every path that can claim

`grep` entire repo (excluding caches; audit included) finds public `claim_run` definition + `claim_run(...)`. 

### Production/scheduler code

1. **`production_orchestrator.py::_run_scheduled_cycle_impl`** `~1965`, `automation_scheduler.claim_run(run, now=now, env=effective_env, claim_token=_PROCESS_CLAIM_TOKEN)`. Called by `run_scheduled_cycle`, called by `supervisor.py::Supervisor.poll`, **and directly** (`production_orchestrator.py::_cli --scheduled`, other callers). Production `supervisor.py` does not itself call `claim_run`. `Supervisor` no-catchup filter does **not** apply to direct `run_scheduled_cycle`. 
2. **`automation_runner.py::run_scheduled_session`** `~215`, `plan_day`, iterate planned windows, `claim_run(window, now=now, env=env)`, run `run_automated_session`, `record_run`. **No no-catch-up `startup_at`, `missed` check, `uncertain` check, `run_id` filter, or `Supervisor` involvement.** `production_orchestrator` does not call this `run_scheduled_session` in inspected path; still public scheduler consumer. 
3. **`automation_scheduler.py`** direct public `claim_run` callers. 
4. **`scheduler_simulation.py`** `claim_run` simulations on `env` temporary path; no production in this audit. 
5. **`output/audit_2026-11-23/full_automation_e2e.py`** `sched.claim_run` `~1048/1059`, **temp `sb.schedule_state`**, no production; not current production. 

### Caller semantic compatibility matrix

Caller| Current behavior| Proposed handling
---|---|---
`supervisor.py::Supervisor.poll` -> `production_orchestrator` -> `claim_run`| scheduler filter + grace + cooldown + lock + uncertain + workflow| preserve; pass `no_catchup=true`, `startup_at`, `not_before`, token; claim re-checks. 
`production_orchestrator.run_scheduled_cycle` direct| currently can claim `missed`, past, pre-startup; `scheduled<=now`, | require safe `no_catchup`; `scheduler_activation_gate` + no direct manual. 
`automation_runner.run_scheduled_session`| planned windows, no catch-up.| either `no_catchup=false` explicitly for legacy + separate safe scheduler path, or update with explicit `startup_at/not_before`; do not silently break. 
tests / `scheduler_simulation` / audit E2E| temp states, | run existing contract tests; new no-catchup tests; no production; `recover_missed` test updated not to require  
`recover_missed`| does not call `claim_run`.| unchanged. 
`record_run`| separate; no claiming.| unchanged. 

No caller relies on `missed=true` + `claim_run` success in **production `supervisor.py`**; `Supervisor` filters scheduled before  Current  

## 4. Precise lower-level claim weakness

Current `claim_run` permits `no catch-up`; exact  

- `missed=true`, `status=PLANNED`, scheduled past -> `claimed=true`. 
- `missed=false`, `status=PLANNED`, scheduled past -> `claimed=true`. 
- `scheduled_at == now`, `scheduled_at > now`, `scheduled_at < startup_at`, `startup_at+grace` etc not evaluated. 
- `STATUS_INTERRUPTED`, `missed`, `recovery_count`, `result` not blocked. 
-  
- Direct `production_orchestrator.run_scheduled_cycle` can call `recover_missed`, `next_due`, `claim_run` without `Supervisor.startup_at`. 
-  

**No-catch-up currently = `Supervisor.poll` filter only.** `claim_run` atomicity prevents duplicate claims, not temporal catch-up.  

## 5. Recommended lower-level eligibility contract

### API shape (proposal; not implemented)

Preserve `claim_run` signature/backwards-compatible defaults **and** add keyword-only safe scheduled wrapper:

```python
def claim_scheduled_run(
    run,
    *,
    state_path=None,
    now=None,
    env=None,
    claim_token=None,
    no_catchup=True,
    startup_at=None,                 # required when no_catchup=True
    not_before=None,                 # usually max(startup_at, startup_at+grace); supervisor-issued
    startup_grace_seconds=0,         # informational/rechecked, not reduce startup boundary
    not_after=None,                  # optional, default now
    supervisor_instance_id=None,     # non-secret context
    supervisor_authorization=None,   # opaque token; required on production scheduled path
    last_cycle_at=None,
    min_cycle_interval_seconds=0,
    uncertain_runs=frozenset(),
    workflow_active=False,           # advisory only; lock remains authoritative
) -> dict: ...
```

Simpler minimal implementation can extend `claim_run(..., no_catchup=False, startup_at=None, not_before=None, supervisor_authorization=None)`, leaving default `no_catchup=False` for existing direct callers. `production_orchestrator` always uses `no_catchup=true`. `Supervisor` retains its own filter. **Do not invent a scheduler inside `claim_run`.** `workflow_active` is advisory; `_state_lock` + `active_run_id` + `Supervisor._workflow_lock` remain authoritative.  

### Atomic claim invariants

Under `_state_lock`, reload `_load_state`, then claim only if **all** true.  

1. `run_id` valid; `record` exists. 
2. `record["status"] in DUE_STATUSES` (`PLANNED`/`INTERRUPTED`) **and no-catchup rejects `missed=true`**; no `CLAIMED` new claim, no `COMPLETED/SKIPPED/FAILED`, no `STATUS_UNCERTAIN`/`uncertain`, no `FINAL_STATUSES`. 
3. no active run: `active_run_id in (None,"")`, or idempotent same `claim_token` handling preserved; no active `CLAIMED`, no unfinished `started_at`, no `active_run_id==run_id`, no `ERROR_OVERLAP`. 
4. no `interrupted` uncertain publication / `uncertain_runs`; no `result` `UNCERTAIN`/`UNRESOLVED`/`PUBLISH_UNCERTAIN`/`SHARE_UNCERTAIN`; **not replay if `uncertain_runs`; no `retry_uncertain`.** Publication `live_publish_limit`/`scheduler_activation_gate` still independently re-check. 
5. **temporal no-catch-up**, not just `scheduled <= now`:
   - `scheduled_at` valid aware UTC ISO; `scheduled_at` unchanged; 
   - `scheduled_at <= now`; `scheduled_at > not_before/startup_at`; 
   - `scheduled_at > startup_at`; 
   - `startup_at + startup_grace <= now`; 
   - `not_before <= now`, `now >= scheduled_at`, `not_after`. 
   - **future scheduled `scheduled_at > now` rejected.** 
   - **historical/expired `scheduled_at <= not_before/startup_at` rejected.** 
   - `missed=true` rejected; `missed=false` not sufficient. 
   - no-catch-up re-check uses `startup_at < scheduled_at <= now`, not a caller-supplied `now` string alone.  
   - `scheduled_at == now` allowed only after `startup_at < scheduled_at` and grace + cooldown.  
   - no relabeling expired as  
6. `claimed_at` not already set; `claim_token` conflict rejected; same `claim_token` **idempotent** only if already `CLAIMED`, no second `CLAIMED`, no second execution; `active_run_id` unchanged;  
7. `last_cycle_at + min_cycle_interval <= now` re-check under lock.  
8. no publication mutation inside `claim_run`. 

### Context required

`no_catchup=true` requires `startup_at`, `not_before`, `now`, `supervisor_instance_id`, `supervisor_authorization`. `not_before=max(startup_at, startup_at+startup_grace, last_cycle_at+min_cycle_interval, now for actual claim?)`. Actual condition is `startup_at < scheduled_at <= now`, **not** `not_before <= scheduled_at` for scheduled time; `not_before` applies to `now`, not `scheduled_at`.   

**Supervisor-issued authorization** is required for production scheduled claim. `Supervisor.start` issues non-secret `instance_id`, `startup_at`, `startup_grace`, `min_cycle`, `workflow lock`, `claim_token`, `run_id`, `day`, `scheduled_at`. `claim_run` verifies `supervisor_instance_id` + `supervisor_authorization` + `scheduled` + `run_id` + no catch-up. It does not grant publication; `production_orchestrator` + `dry_run_guard` + `live_publish_limit` still.  

**Compatibility:** `no_catchup=false` default preserves current `claim_run` for tests/legacy low-level, but production scheduled uses safe wrapper. If safe no-catchup must be unconditional at `claim_run`, make it `no_catchup=true` default **and** require explicit legacy `no_catchup=false`, after updating `automation_runner`, `full_automation_e2e`, `scheduler_simulation`,   

### Case matrix

- **historical `missed=true`** -> reject `MISSED_SESSION_NOT_CLAIMABLE`; no write. 
- **`PLANNED` expired non-missed** -> reject `SESSION_EXPIRED`; no write. 
- **scheduled before supervisor `startup_at`** -> reject `SESSION_BEFORE_STARTUP`/`NO_CATCHUP`; no write. 
- **after startup before grace** -> reject `STARTUP_GRACE`; no write. 
- **scheduled future** -> reject `SESSION_NOT_DUE`; no write. 
- **`scheduled_at == now`** -> eligible if `startup_at < scheduled_at`, `scheduled_at <= now`, grace+cooldown+all other checks; no catchup if `startup_at==scheduled_at`. 
- **already claimed** -> `ALREADY_CLAIMED`, no new `claimed_at`; same token `idempotent` only; **not claimed twice**. 
- **`COMPLETED/SKIPPED/FAILED`** -> `ALREADY_FINALIZED`.  
- **`UNCERTAIN`/`uncertain`/`result.UNCERTAIN`** -> `UNCERTAIN_RUN`; no replay.  
- **`INTERRUPTED`** -> only `recover_missed` recovered + no-catchup + no uncertain publication + no active + no catch-up.  
- **active `active_run_id`/`CLAIMED`/`workflow_active`** -> `OVERLAP_ACTIVE_RUN`, no claim.  
- **active `uncertain` publication** -> `UNRESOLVED_PUBLICATION_ATTEMPT`, no claim; no `reconciliation` inside claim.  
- **second simultaneous claim** -> serialized `_state_lock`; first wins; second rejects or same-token `idempotent`, no double `CLAIMED`, no double execution.  
- **uncertain publication outcome** -> `Supervisor.uncertain_runs`, `scheduler_activation_gate`, `live_publish_limit`, no catch-up.  
- **normal future session** ->; `scheduled_at > startup_at`, `scheduled_at <= now`, grace+cooldown+no active+no uncertain+no missed+no publication + `Supervisor` authorization; claimable.  

## 6. Preserve exactly

Do not change schedule, timezones, run IDs, recovery semantics,  

- `startup_at < scheduled_at <= now`, `scheduled_at` strict after `startup_at`, no catch-up, no catch-up. 
- `startup_at` fresh `Supervisor.start`, `STARTUP_GRACE=120`, `instant-startup_at`, no work before. 
- `min_cycle_interval=300`, `CYCLE_COOLDOWN`, `last_cycle_at`. 
- `poll_interval=60`, CLI `30`, at most one `eligible[0]` per poll, no burst. 
- `probe_only`/`probe_device` no cycle;  
- `Supervisor` `_workflow_lock`, `ERROR_WORKFLOW_ACTIVE`,  
- `Supervisor` `uncertain_runs`, `_UNCERTAIN...`,  
- `_acquire_instance_lock` `flock LOCK_EX|LOCK_NB`, `ALREADY_RUNNING`, `STOP_WAIT`, `shutdown`,  
- scheduler `_state_lock` `flock`, `_write_state` atomic  
- `claim_run` `FINAL_STATUSES`, `STATUS_CLAIMED`, `ERROR_ALREADY_CLAIMED`, `ERROR_OVERLAP`, `no catch-up`.  
- `recover_missed` `grace=10`, `MISSED_TRIGGER`, `INTERRUPTED`, `missed`, `recovery_count`, no claim/publish, `no catch-up`.  
- `scheduler_activation_gate`, `scheduler_ready`, `no_reservation`, `no_unresolved`, `no catch-up`.  
- `dry_run_guard`, `check_eligibility`, `confirm`, `verify_review`, `verify_publish`, `no catch-up`. 
- `live_publish_limit`, `STATUS_UNCERTAIN`, `FAILED_UNRESOLVED`, `no catch-up`. 
- one final `Publish/Share` tap, `no catch-up`. 
- daily `posts_per_day=3`, combined FB+IG, no changes. 
-  

No `no catch-up`.  

## 7. Proposed isolated test matrix

**Only `tempfile`, copied scheduler state, isolated `state_path`, temp heartbeat/lock, fake `DeviceGate`, no-publish `cycle_fn`, no `production_orchestrator`, no MBS, no catch-up production.** No production read-for-write. `PUBLISHING_ENABLED=0`, `PUBLISHING_DRY_RUN=1`. 

Test| Setup| Expected
---|---|---
1 Historical missed run cannot claim| `missed=true`, `PLANNED`, scheduled before, no active| `claimed=false`, `MISSED_SESSION_NOT_CLAIMABLE`; no `CLAIMED`, no catch-up; `scheduled_at` unchanged; 
2 Expired non-missed `PLANNED`| `missed=false`,, scheduled `<now`, no active| `claimed=false`, `SESSION_EXPIRED`, no catch-up. `no catch-up`. 
3 scheduled before supervisor startup| `scheduled < startup_at`,, `no catch-up`.| `SESSION_BEFORE_STARTUP`, no catch-up.  
4 inside startup grace| `startup_at < scheduled`, `no catch-up`, `scheduled==now` early| `STARTUP_GRACE`, no claim. `no catch-up`.  
5 future not early| `scheduled_at > now`, `no catch-up`, | `SESSION_NOT_DUE`, no claim. `no mutation`. `no catch-up`. 
6 future correct boundary+grace| `startup_at < scheduled`, `no catch-up`, `scheduled<=now`, grace+cooldown+no active+no catch-up, no missed, no catch-up.| `claimed=true` once;  `no catch-up`. 
7 cooldown| `last_cycle_at`, `no catch-up`, `no mutation`.| `CYCLE_COOLDOWN`, no claim. `no catch-up`. 
8 active/uncertain| active `CLAIMED`, `active_run_id`, `no catch-up`, `no mutation`.| `OVERLAP_ACTIVE_RUN`, no claim. `no catch-up`. 
9 uncertain| `STATUS_UNCERTAIN`, `result=UNCERTAIN`, `uncertain_runs`, `no catch-up`.| `UNCERTAIN_RUN`, no catch-up, no replay. `no mutation`. 
10 concurrent| two processes/threads same temp `no catch-up`, `no mutation`.| one `CLAIMED`; second `ALREADY_CLAIMED`/`OVERLAP` or same-token `idempotent`, **no double**, `no mutation`. 
11 uncertain publication not replayed| `no catch-up`, `no mutation`, no-publish fake returns `UNCERTAIN`, `no catch-up`.| `Supervisor.uncertain_runs`, no second call, no catch-up, no `retry`. 
12 normal future session| `no catch-up`, `no mutation`.| claimable under valid `Supervisor` auth + no catch-up +  
13 recovery not execute| `no catch-up`, `no mutation`, `recover_missed` on temp.| no `CLAIMED`, `no catch-up`, `active=null`, `scheduled` unchanged, no catch-up; `missed`, `recovery_count`, `no mutation`. 
14 `missed=true` not cancellation in legacy| `no catch-up`, `no mutation`.| legacy `no_catchup=false` current semantics preserved, but production `no_catchup=true` rejects; no silent change. 

No `no catch-up`.  

## 8. Minimal implementation plan (reviewable steps; NOT IMPLEMENTED)

1. **Document `no_catchup` contract**; no schedule/timezone/policy changes. 
2. Add `_claim_ineligible_reason` under `_state_lock` reading fresh record + `no catch-up`, `no mutation`. 
3. Add `claim_scheduled_run` / keyword args `no_catchup`, `startup_at`, `not_before`, `supervisor_instance_id`, `supervisor_authorization`, `last_cycle`, `min_cycle`, `uncertain_runs`, `no catch-up`. Preserve `claim_run` default for compatibility. 
4. Update `production_orchestrator.run_scheduled_cycle` to `no_catchup=true`, pass `Supervisor.startup_at`, `startup_grace`, `no catch-up`, `scheduled`, `no mutation`. `Supervisor` passes context.  
5. Audit `automation_runner.run_scheduled_session`, `scheduler_simulation`, `full_automation_e2e`, `no catch-up`. `no mutation`. 
6. Keep `_state_lock`, `_write_state`, `active_run_id`, `claim_token`, `no catch-up`. no `no mutation`. 
7. Add tests matrix §7 temp only. 
8. No change `no catch-up`. 

No implementation in this task. 

## 9. Commands for later relevant testing only

Do not run production supervisor/orchestrator; no catch-up. 

```sh
PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1 \
python -m unittest tests.test_automation_scheduler tests.test_three_session_scheduler
```

```sh
PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1 \
python -m unittest tests.test_supervisor
```

```sh
PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1 \
python -m unittest tests.test_automation_scheduler tests.test_three_session_scheduler tests.test_supervisor
```

After implementation, run new `tests/test_scheduler_no_catchup_hardening.py` with `tempfile`; `no catch-up`. 

## 10. Worktree drift observation (inspection-time)

This inspection found **in-progress, uncommitted implementation changes already present** in `automation_scheduler.py` (untracked in git status; modified earlier in session context). Current `claim_run` signature is `claim_run(..., claim_authorization=None, require_claim_authorization=True)` and defaults to fail-closed `ERROR_CLAIM_AUTHORIZATION` when no registered capability is provided. `claim_scheduled_run` and `issue_test_claim_authorization` helpers exist. `next_due_runs` remains unchanged in behavior. 

**Compatibility/risk:** existing callers (`production_orchestrator.run_scheduled_cycle`, `automation_runner.run_scheduled_session`, `scheduler_simulation.py`, `output/audit_2026-11-23/full_automation_e2e.py`, and scheduler tests) still call `claim_run` without a capability and will fail closed under the new default. This means the in-progress hardening is **not safely complete** and must not be treated as production-ready. The proposal below still describes the required lower-level contract; any implementation must be reconciled against these callers, isolated tests, and the fail-closed authorization design.

## 11. Confirmation

**No implementation was performed in this inspection pass.** No production scheduler state or publication-related file was modified. Protected hashes verified unchanged: scheduler `5e6e541a78e56d74cd5c6eda8102f1270d82c9e4207144c850fa01d6068a0a77`, publishing records `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347`, reconciliation `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362`, reservation history `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990`, lifecycle `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828`, final reconciliation summary `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c`. No `.env`/credentials/config edited. No supervisor start. No `termux_supervisor_launch.sh`. No `production_orchestrator`. No scheduled run/catch-up. No Android/MBS. No publishing/reservation/reconciliation/release. No daily counter/policy/run ID/timezone change. No Git reset/clean/stash/stage/commit/push. Unrelated working tree/untracked files preserved. **Stop.**
