# Live Operations Restoration Checkpoint Report

Date: 2026-12-01 (system) / 2026-11-30 (UTC)  
Repository: `/data/data/com.termux/files/home/SocialAI-Zero`  
Task mode: READ-ONLY inspection. No production workflow, scheduler, publication, reservation, reconciliation, counter, policy, or protected file was mutated.

## 1. Architecture status

- Production architecture remains **Shizuku + AutoX hybrid**.
- Restoration outcome (authoritative): **OUTCOME B — replacement not verified; retain Shizuku + AutoX hybrid.**
- Source of restoration: `backups/autox_20261128/android_control.py` selectively restored into current `android_control.py` and wake controller.
- Shizuku/rish is the privileged transport for probe, display/power, wake, keyguard, timeout, settings, diagnostics, package/launcher operations.
- AutoX Accessibility remains the transport for MBS foreground, hierarchy, taps, swipes, navigation, caption entry, attachment, and content-section verification.
- No AutoX-only migration, Shizuku removal, disabling, replacement, or bypass was performed.
- Phase 7 remains unauthorized. No live cycle was started.

## 2. Shizuku and rish validation

- Shizuku package installed: `moe.shizuku.privileged.api` (`pm list packages` returned the package).
- rish wrapper present and executable: `$HOME/bin/rish`, mode `-rwx------`.
- Harmless rish probe succeeded:
  - Command: `$HOME/bin/rish -c "pm list packages moe.shizuku.privileged.api && echo socialai-rish-probe"`
  - Result: `package:moe.shizuku.privileged.api` and `socialai-rish-probe`; exit `0`.
- Harmless read-only rish inspection succeeded:
  - `mWakefulness=Awake`
  - `Display State=ON` / `mScreenState=ON`
  - `isKeyguardShowing=false`
  - screen-off timeout reported as `1800000 ms`
- Shizuku service is currently running and authorized for this inspection.
- Remaining limitation: screenshot capture remains blocked by `SHIZUKU_SCREENSHOT_VALIDATED = False`; the historical `screencap` command has not been operator-validated on this device.

## 3. AutoX accessibility validation

- AutoX package installed: `org.autojs.autoxjs.v6`.
- Accessibility service enabled and bound:
  - `settings get secure enabled_accessibility_services` = `org.autojs.autoxjs.v6/com.stardust.autojs.core.accessibility.AccessibilityService`
  - `dumpsys accessibility` lists AutoX among enabled services.
- Prior device evidence (restoration report) confirmed capability probe `ok=true`, AutoX bridge `device_state` OK, MBS package installed/launchable (`com.facebook.pages.app`, version `580.0.0.64.106`), and MBS foreground launch/return to Termux without opening composer or Publish/Share.
- MBS picker visibility, off-to-on wake, secure-keyguard branch, app restart survival, and reboot recovery remain unverified.

## 4. Supervisor process and heartbeat status

- Supervisor process: **not running** (`pgrep -af supervisor.py` returned no process).
- Lock file present but empty: `output/analysis/supervisor.lock` (0 bytes).
- Heartbeat/report file: `output/analysis/supervisor_heartbeat.json` / `supervisor_report.json`.
- Last heartbeat status: `STOPPED`.
- `instance_id`: `193bf0b2b4dd4fef9e6b26339de525ab`
- `pid`: `24115` (not alive as supervisor)
- `started_at`: `2026-11-29T18:58:52.550935+00:00`
- `stopped_at`: `2026-11-29T19:11:48.780651+00:00`
- `last_poll_at`: `2026-11-29T19:10:52.732395+00:00`
- `last_cycle_at`: `null`
- `last_run_id`: `null`
- `cycles_executed`: `0`
- `workflow_active`: not active / no cycle executed.
- `probe_only`: `false` for the recorded persistent run.
- No scheduler configuration was changed during this inspection.

## 5. Last completed run

- Last successful live publication and reconciliation:
  - Candidate: `cand_dcbd962bfcae28750f3bb3d92b42062e`
  - Reconciliation ID: `recon_c4c1ccfb69802fdee85163b2`
  - Status: `PUBLISHED` / `RECONCILED`
  - Platforms: Facebook Page + Instagram Business
  - Reconciled at: `2026-11-29T05:43:21.119921+00:00`
  - Lifecycle released at: `2026-11-29T05:43:21.149840+00:00`
- Prior successful run:
  - Candidate: `cand_c77325cc680c5bb000b1a38e11fc7a8d`
  - Reconciliation ID: `recon_c62db14d867b48b793eed731`
  - Reconciled at: `2026-11-28T11:47:04.970870+00:00`
- Scheduler state:
  - `20261129-sg-s1`: `SKIPPED` (no eligible candidate; discovery ran but no candidate promoted).
  - `20261129-lon-s1` and `20261129-nyc-s1`: `PLANNED`, not executed.
  - `20261126-s1` / `20261126-s2`: `PLANNED`, marked missed.

## 6. Next scheduled session with timezone

- Persisted scheduler state contains no future-day sessions. `updated_at` is `2026-11-29T07:36:20.654153+00:00`.
- Overdue persisted sessions:
  - `20261129-lon-s1`: `2026-11-29T09:00:00+00:00` (`Europe/London`, local 09:00) — `PLANNED`, now in the past.
  - `20261129-nyc-s1`: `2026-11-29T14:00:00+00:00` (`America/New_York`, local 09:00) — `PLANNED`, now in the past.
- Policy-configured sessions (from `automation_policy.json`, v2):
  - `sg` — Asia-Pacific — `Asia/Singapore` — 09:00 local
  - `lon` — Europe — `Europe/London` — 09:00 local
  - `nyc` — Americas — `America/New_York` — 09:00 local
  - Fallback timezone: `Asia/Dhaka`, fallback times `08:00` and `20:00`.
- Based on policy and recovery behavior, once the supervisor is explicitly started it will plan the next day's sessions; the next would-be session is `sg` at `09:00 Asia/Singapore` on `2026-12-01` (`01:00 UTC`), subject to operator authorization and recovery outcome. No session is currently authorized or scheduled by this inspection.

## 7. Reservation and reconciliation status

- Reservation history: `output/publishing/live_publish_reservation_history.json` (428 JSON array entries).
- Reconciliation records: `output/publishing/publish_reconciliation_records.json` (4 records).
  - `recon_b1ce61d6d1c8efb6d332dbeb`: `cand_c77325cc680c5bb000b1a38e11fc7a8d`, `PUBLISH_RESULT_UNCERTAIN`, `UNRECONCILED`.
  - `recon_c62db14d867b48b793eed731`: `cand_c77325cc680c5bb000b1a38e11fc7a8d`, `PUBLISHED`, `RECONCILED`.
  - `recon_7c00514263ee39aaf227108f`: `cand_dcbd962bfcae28750f3bb3d92b42062e`, `PUBLISH_RESULT_UNCERTAIN`, `UNRECONCILED`.
  - `recon_c4c1ccfb69802fdee85163b2`: `cand_dcbd962bfcae28750f3bb3d92b42062e`, `PUBLISHED`, `RECONCILED`.
- Lifecycle file contains two `RELEASED_FROM_ACTIVE_SLOT` events, both successfully released.
- Final reconciliation summary: `output/publishing/final_publish_reconciliation_summary.json` present.
- No reservation, publication, reconciliation, release, or lifecycle mutation was performed.

## 8. Daily publication count and remaining capacity

- Policy daily limit: `posts_per_day = 3` (v2 policy).
- Durable published records in `output/publishing/publishing_records.json`: 97 total records; 2 with status `PUBLISHED`.
  - `cand_c77325cc680c5bb000b1a38e11fc7a8d` — `2026-11-28T11:47:04.934500+00:00`
  - `cand_dcbd962bfcae28750f3bb3d92b42062e` — `2026-11-29T05:43:21.057126+00:00`
- Published on current UTC day (`2026-11-30`): `0`.
- Remaining daily capacity: `3` of `3` (UTC day basis used by `live_publish_limit`).
- `production_orchestrator_state.json.daily_usage`: `{}` (empty).
- No daily counter or historical record was modified.

## 9. Policy and identity fingerprints

- Active policy fingerprint: `ef9a831a5443834c77fd25f2df3f2da8d200b1963e7afb861c5fd4b79f578ed9`
  - Recomputed from current `automation_policy.json` via `automation_policy.policy_fingerprint()` and matches persisted state/activation report.
  - Policy schema version: `2`; `posts_per_day`: `3`; sessions: `sg`, `lon`, `nyc`.
- MBS identity fingerprint (from reconciliation records):
  - `mbsid1:3b4614709760043b9a0938efc22a36175696f8d7f58eb8136ecb3a0151f4d808`
  - Recorded as `expected_fingerprint` and `identity_fingerprint_verified_before_publish` in reconciliation records.
- Destination identity verified as `Randomly Wired` (Facebook Page) with `wiredrandomly` (Instagram account) in the last reconciliation evidence.

## 10. Protected hash verification

All five protected files match the established baseline:

| File | SHA-256 | Match |
|---|---|---|
| `output/publishing/publishing_records.json` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` | Yes |
| `output/publishing/publish_reconciliation_records.json` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` | Yes |
| `output/publishing/live_publish_reservation_history.json` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` | Yes |
| `output/publishing/live_publish_lifecycle.json` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` | Yes |
| `output/publishing/final_publish_reconciliation_summary.json` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` | Yes |

No protected file was modified.

## 11. Existing test-suite failures and errors

Focused hybrid-transport suites pass:
- `tests.test_shizuku_rish_transport`, `tests.test_device_wake_controller`, `tests.test_capture_screen`, `tests.test_x_hierarchy_capture`, `tests.test_shizuku_reliability`, `tests.test_android_control_orientation`: `107 tests OK` (current run).
- Targeted runs under `PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1`:
  - `tests.test_meta_publishing`: passes in dry-run mode.
  - `tests.test_full_automation_e2e`: `1 error` — `setUpClass` failed because interrupted capture did not expose resume state (`AssertionError`).
  - `tests.test_multi_node_hierarchy_capture`: `2 failures`:
    - `test_candidate_multi_node_capture_promotes_only_with_proof`: `NEEDS_REVIEW` vs expected `CAPTURE_COMPLETE_VERIFIED`.
    - `test_candidate_proof_preserves_provenance_and_promotes_completeness`: `TRUNCATED` vs expected `COMPLETE`.
- These failures are pre-existing/environmental and are not caused by the hybrid transport restoration. They are not publication-safeguard regressions.
- The repository `.env` currently sets `PUBLISHING_ENABLED=1` and `PUBLISHING_DRY_RUN=0` (production live mode). Lower-level guard tests require dry-run mode, as documented in the restoration report.

## 12. Blockers to the next controlled live cycle

1. Supervisor is stopped and no scheduler process is running; no future sessions are persisted. Operator authorization is required to start it; this inspection did not invoke `termux_supervisor_launch.sh`.
2. Screenshot capture remains blocked: `SHIZUKU_SCREENSHOT_VALIDATED = False`. The historical digest-checked `screencap` command must be operator-validated before screenshot-dependent operations.
3. Overdue `lon` and `nyc` sessions from `2026-11-29` remain in `PLANNED` state and must be handled by recovery logic on the next authorized supervisor start.
4. Pre-existing test failures (`FullAutomationE2ETests` interrupted-capture resume state; multi-node hierarchy capture promotion) should be reconciled separately before claiming a clean test baseline.
5. Unverified live items remain: off-to-on wake, secure-keyguard branch, non-secure keyguard dismissal, MBS picker visibility of MediaStore rows, app restart survival, and reboot recovery.
6. Phase 7 remains unauthorized; Shizuku must remain installed/enabled and rish must remain in use.

## Final decision

**NOT READY — BLOCKERS REMAIN**

Evidence supports Shizuku/rish transport availability, AutoX accessibility availability, intact protected hashes, matching policy fingerprint, verified MBS identity fingerprint, and remaining daily capacity. However, the supervisor is inactive, screenshot capture remains unvalidated, overdue sessions require recovery, and pre-existing test failures remain unresolved. No live cycle was started. Awaiting explicit authorization.