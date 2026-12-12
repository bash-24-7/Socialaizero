# SocialAI Zero — Test and Verification Report

Date: 2026-12-02
Environment: Termux, Redmi Note 9S, Android 13 / SDK 33
Test isolation: `PUBLISHING_ENABLED=0` `PUBLISHING_DRY_RUN=1`, temporary scheduler/orchestrator state
Production supervisor: not started. Live publishing: not executed.

---

## 1. Baseline (before this session's changes)

Command:

```bash
PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1 \
python3 -m unittest discover -s tests -p 'test_*.py'
```

Result: `Ran 1812 tests`, `FAILED (failures=4, errors=1, skipped=1)`.

These were **pre-existing failures caused by incomplete reconciliation of the
in-progress scheduler hardening plus one isolation bug**, not a clean baseline:

| Failure | Cause |
|---|---|
| `test_full_automation_e2e.setUpClass` — `CLAIM_AUTHORIZATION_REQUIRED` | Production-path detection used the current `SOCIALAI_SCHEDULE_STATE_PATH`; the sandbox's temp override was wrongly classified as production, so its explicitly isolated legacy claim was rejected. |
| `test_production_orchestrator.SchedulerIntegrationTests` — `claimed` false | Test called the production `run_scheduled_cycle` without a test authorization; also its chosen `now` was 60 min after the session, which the new no-catch-up rule correctly rejects as missed. |
| `test_production_orchestrator.SchedulerFailureReportingTests` — `claimed` false | Same as above (12:00 UTC was after both SG and LON sessions had expired). |
| `test_production_integration_lifecycle.StageContractSmokeTests` — `6 != 8` | Test still expected publish/verify runners to be invoked while publishing is disabled; the safety behavior correctly skips them. |
| `test_foreground_guard.ApiContractTests` — signature mismatch | `validate_foreground`/`guarded_input` gained the intentional `run_rish` compatibility alias; the contract test was stale. |

No failure was hidden, deleted, or reclassified as "expected" to obtain green.

---

## 2. Fixes applied

1. **`automation_scheduler._is_production_state_path`** — production is now
   determined from the repository's own `output/` tree (plus a chdir defence),
   not from the mutable environment variable. Resolution failures fail closed.
2. **`automation_scheduler.next_due_runs`** — recovered `missed=true` triggers
   are bookkeeping-only and are no longer surfaced as due. This prevents an
   older missed session from permanently blocking a current session at the
   claim boundary.
3. **`automation_scheduler.issue_test_claim_authorization`** — fixed a latent
   `str + timedelta` crash in the test-only issuer.
4. **`automation_runner.run_scheduled_session`** — aligned with the same
   repository-based production-path check.
5. Reconciled stale tests to the hardened, no-catch-up contract (details in
   §4).

### 2.1 Independent-review fixes

An independent `code-reviewer` subagent reviewed the hardening. Two genuine
issues were found and fixed; each has a regression test:

1. **Critical — unauthorized idempotent claim bypass.** `claim_run` returned
   `claimed=True, idempotent=True` for an already-CLAIMED production run before
   validating authorization, and `automation_runner` executed any claim marked
   claimed. Fixed by validating the capability before idempotent success,
   requiring a matching non-empty token in production mode, and having the
   runner skip idempotent claims.
   - `test_unauthorized_idempotent_claim_fails_closed`
   - `test_isolated_idempotent_claim_requires_matching_token`
2. **Warning — supervisor retry stripped authorization.** A legacy/injected
   `cycle_fn` raising `TypeError` on `claim_authorization` was retried without
   the capability. Fixed by failing closed as
   `CLAIM_AUTHORIZATION_UNSUPPORTED_CYCLE_FN`.
   - `test_legacy_cycle_typeerror_never_retries_without_authorization`
3. **Medium — isolated-fixture token ownership.** A token-less fixture caller
   could inherit an already-CLAIMED run whose record had an owner token.
   Fixed by requiring the recorded token to match whenever present.
   - extended `test_isolated_idempotent_claim_requires_matching_token`

---

## 3. Final full regression

```bash
PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1 \
python3 -m unittest discover -s tests -p 'test_*.py'
```

Result:

```
Ran 1828 tests in 178.489s
OK (skipped=1)
```

Exit code `0`.

---

## 4. Focused suites (final)

| Area | Command modules | Result |
|---|---|---|
| Scheduler hardening | `test_scheduler_no_catchup_hardening` | **23 tests, OK** |
| Scheduler / supervisor / runner | `test_automation_scheduler`, `test_three_session_scheduler`, `test_supervisor`, `test_automation_runner` | **58 tests, OK** |
| Content strategy / writing / caption | `test_content_strategy`, `test_caption_quality`, `test_natural_writing`, `test_six_section_contract` | **70 tests, OK** |
| Research / classification / evidence | `test_classification`, `test_evidence_and_approval`, `test_pipeline_integration`, `test_research_eligibility` | **99 tests, OK** |
| Image / media | `test_image_generation_error_paths`, `test_cloudflare_workers_ai`, `test_media_indexer`, `test_content_asset_linking` | **41 tests, OK** |
| Android / AutoX / MBS attachment | `test_autox_mbs_picker`, `test_autox_attachment_flow`, `test_meta_business_suite_attachment`, `test_autox_visual_identity` | **79 tests, OK** |
| Publishing safety / reconciliation / cap | `test_publish_reconciliation`, `test_reservation_lifecycle`, `test_three_publication_cap`, `test_live_publish_limit` | **83 tests, OK** |
| End-to-end dry run | `test_full_automation_e2e`, `test_e2e_dry_run`, `test_three_session_integration`, `test_three_session_simulation` | **27 tests, OK** |

---

## 5. Test-matrix coverage (required cases)

### Scheduler
Covered by `tests/test_scheduler_no_catchup_hardening.py` and the scheduler/supervisor suites:

- valid future run rejected until due; historical/missed run rejected; expired planned run rejected
- startup boundary (`startup_at < scheduled_at`); 120 s startup grace; 300 s cooldown
- duplicate/same-token idempotency; concurrent/different-token claim rejected
- active workflow overlap; uncertain publication blocked
- forged / stale / cross-supervisor / cross-run authorization rejected
- production caller without authorization fails closed
- test-only authorization rejected on production path
- `recover_missed` never claims/executes
- **new:** a missed older trigger does not block a current claimable session

### Content and research
Covered by classification/evidence/caption suites: current source, background source,
undated source, contradictory evidence, unsupported claims, missing/malformed sections,
wrong hashtag count, invented statistics, manufactured urgency/popularity.

### Image and media
Covered by image/media suites: generation error paths, missing/empty/unopenable image,
wrong candidate image, unsafe candidate IDs, hash/metadata mismatch, MediaStore insertion,
duplicate rows, ambiguous records, picker identity/attachment gating.

### Android / AutoX
Covered hermetically: environment detection, accessibility disabled, MBS launch marker,
hierarchy failure, caption-entry ordering, picker wrong album/ambiguous/preview mismatch,
attachment proof, identity failure, timeout/recovery fail-closed.

### Publishing safety
Covered by publishing suites: wrong identity, wrong destination, candidate mismatch,
invalid image, missing preflight, duplicate attempt, uncertain result, reconciliation,
proof-gated reservation release, three-publication daily cap.

---

## 6. Protected production data verification

Before implementation and after final regression (all unchanged):

| File | SHA-256 |
|---|---|
| `output/publishing/publishing_records.json` | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` |
| `output/publishing/publish_reconciliation_records.json` | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` |
| `output/publishing/live_publish_reservation_history.json` | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` |
| `output/publishing/live_publish_lifecycle.json` | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` |
| `output/publishing/final_publish_reconciliation_summary.json` | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` |
| `output/analysis/automation_scheduler_state.json` | `5e6e541a78e56d74cd5c6eda8102f1270d82c9e4207144c850fa01d6068a0a77` |

Scheduler state detail: `active_run_id=null`, `last_cycle_at=null`, 8 persisted runs, unchanged.

---

## 7. What these tests do NOT prove

- No real Android command, tap, screenshot, or MBS interaction was performed in this session.
- No live publication, reservation, reconciliation, or daily-counter mutation was performed.
- No production supervisor was started.
- No device reboot or Termux:Boot autostart was exercised.

Device-level and unattended acceptance remain operator-gated. Historical device
evidence is recorded in the existing project reports but was not re-executed here.
