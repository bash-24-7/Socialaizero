# Final report — single-instance Termux supervisor for unattended runtime (2026-11-29)

## 1. Scope and outcome
- Added a genuine long-running, single-instance supervisor (`supervisor.py`) plus a Termux launcher (`termux_supervisor_launch.sh`).
- The supervisor polls the authoritative scheduler, writes a durable heartbeat, enforces one instance, recovers after process loss/reboot, and shuts down gracefully.
- It **never publishes by itself**: eligible triggers are passed to `production_orchestrator.run_scheduled_cycle()`, which re-runs every production gate before any device action.
- No live publication, no production scheduler-state rewrite, and no secret exposure occurred during this work.

## 2. Implementation details

### `supervisor.py`
| Property | Implementation |
|---|---|
| Single instance | Non-blocking `flock` on `output/analysis/supervisor.lock`; a second instance returns `ALREADY_RUNNING` without touching state. |
| Safe polling | Default 60 s; CLI enforces `>= 30 s`. Polls in 1 s slices so signals are handled promptly. |
| Heartbeat | Atomic replace of `output/analysis/supervisor_heartbeat.json` with instance id, pid, boot id, status, startup time, last poll/cycle, cycle count, and recovered-from details. |
| No immediate publish | `startup_at` is recorded at launch. Any trigger whose `scheduled_at <= startup_at` is never executed. Additional `--startup-grace` (default 120 s) delays all execution after startup. |
| No catch-up burst | At most one cycle per poll plus `--min-cycle-interval` (default 300 s). Old triggers are recovered through `scheduler.recover_missed()` but not executed. |
| Graceful shutdown | `SIGTERM`/`SIGINT` set a stop event; the current cycle finishes, then a `STOPPED` heartbeat is written and the lock is released. |
| Reboot recovery | On startup, a stale `RUNNING` heartbeat is compared by boot id and pid liveness; `recovered_from` records the reason (`BOOT_ID_CHANGED`, `PROCESS_EXIT`, `STALE_HEARTBEAT`) and scheduler recovery is called via the public API. |
| Probe mode | `--probe-only` polls and heartbeats but never invokes a cycle — used for safe on-device verification. |
| Dry-run override | `--dry-run` sets the existing flags `PUBLISHING_ENABLED=1`, `PUBLISHING_DRY_RUN=1`; no new variables were invented. |
| Secret redaction | Only a whitelist of cycle-result keys (`status`, `error_code`, `claimed`, `run_id`) is persisted. Environment values are never written to heartbeat or report. |

### `production_orchestrator.py`
- `run_scheduled_cycle(..., run_id=None)` can target one specific durable trigger. This prevents the supervisor from accidentally executing an older catch-up trigger. All activation, reconciliation, duplicate, identity and daily-limit gates remain unchanged.

### `termux_supervisor_launch.sh`
- Executable Termux launcher: changes to the project directory, optionally takes a wake lock, forwards signals to the Python supervisor, and releases the wake lock on exit.

## 3. Preservation verified after implementation
- Scheduler activation: **present**, policy fingerprint `ef9a831a5443834c77fd25f2df3f2da8d200b1963e7afb861c5fd4b79f578ed9`, `posts_per_day=3`, sessions `sg/lon/nyc`, `active_run_id=None`.
- Policy: schema **2**, limit **3**, three IANA sessions.
- Publishing records: 97 records, 2 PUBLISHED, hash `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` unchanged.
- Reconciliation records: 4 records, both prior reconciliations RECONCILED, hash `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` unchanged.
- Reservation history hash `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` unchanged; no active reservation.
- Orchestrator `daily_usage = {}` unchanged. The full-suite run added harmless `__cycle__` scratch checkpoints to orchestrator state; no historical candidate, publication, counter or reservation was modified.

## 4. Simulated tests (isolated temporary state; no live publication)
- New `tests/test_supervisor.py`: **12 tests OK**, covering:
  - past-due triggers never executed at startup;
  - startup grace delays newly due triggers;
  - targeted `run_id` execution;
  - single-instance lock rejection;
  - graceful shutdown and lock release;
  - stop during an in-flight cycle;
  - reboot recovery from stale heartbeat without catch-up;
  - probe-only never calls the cycle;
  - secrets absent from heartbeat and report;
  - minimum cycle interval prevents a burst;
  - real scheduler module used only with temp state.
- Focused regression suites: **167 tests OK** (supervisor, orchestrator, scheduler, activation, reconciliation, cap, reservation, discovery integration).
- `python -m py_compile`: **OK**. `git diff --check`: **OK**.
- Full suite with forced dry-run: 1724 tests, 3 known unrelated failures plus one environment-sensitive smoke test. That smoke test (`StageContractSmokeTests`) expects live policy flags and fails only because dry-run was forced; it passes with normal configuration (verified separately). No live publication was attempted in any test.

## 5. Actual Android / Termux verification (not simulated)
Performed with `--probe-only --dry-run`, an isolated temporary scheduler state path, and no cycle invocation:

| Check | Result |
|---|---|
| Background process started | `RUNNING`, heartbeat written |
| Second instance | rejected with `ALREADY_RUNNING` |
| Abrupt process loss (`SIGKILL`) then restart | new instance `RUNNING`; `recovered_from.reason = PROCESS_EXIT`; no catch-up execution |
| Graceful shutdown (`SIGTERM`) | final report `STOPPED`, `stopped_at` recorded, `cycles_executed = 0` |
| Production scheduler/publishing/reservation files | SHA-256 unchanged |
| Termux launcher script | `--once --probe-only --dry-run` exited `STOPPED`, `cycles_executed = 0`, no stderr |

This verifies real Termux process behaviour, locking, heartbeat, recovery and signal handling on the device. It does **not** constitute a live publication test or a full device reboot test.

## 6. Simulated vs actual reboot distinction
- **Simulated:** boot-id change and stale-heartbeat recovery paths are covered by unit tests with synthetic heartbeats and different boot ids.
- **Actual (on Android):** process-loss recovery (`PROCESS_EXIT`) was exercised by killing and restarting the supervisor process.
- **Not performed:** an actual device reboot. The supervisor will recover correctly when launched again after a reboot, but automatic launch after boot is not installed here (see blockers).

## 7. Safety during verification
- All tests used temp scheduler/orchestrator/heartbeat paths or fakes.
- The on-device probe used `--probe-only` and `--dry-run`; `run_scheduled_cycle` was never called there.
- No test post, no repeated publication, no counter reset, no historical rewrite, no reservation release, no identity/preflight bypass, no uncertain retry.
- No secrets were printed or written; heartbeat/report payloads are whitelisted and a unit test asserts secret values are absent.

## 8. Remaining blockers / operational notes
1. **Automatic start after device reboot is not installed.** Supervisor recovery works when started, but true boot-time autostart requires a Termux boot mechanism (e.g., Termux:Boot or termux-services), which is outside this repository. No such daemon was configured here.
2. **Actual device reboot not exercised.** Only process-level restart was verified on-device; boot-id change remains simulated.
3. **Full-suite dry-run artifact.** Forced dry-run intentionally changes one smoke-test expectation; it is not a product regression.
4. **Orchestrator scratch checkpoints.** The full suite left two harmless `__cycle__` entries; they do not affect publication, counters, reservations or next sessions.

## 9. Recommended safe activation sequence (user-controlled)
1. Safe probe:
   `bash termux_supervisor_launch.sh --probe-only --dry-run --poll-interval 60`
2. Verify heartbeat/report, then start the genuine unattended runtime:
   `bash termux_supervisor_launch.sh`
3. Stop gracefully with `SIGTERM`; never `SIGKILL` in normal operation.

## 10. Git state
- No destructive Git operation performed; all changes remain unstaged/uncommitted.
