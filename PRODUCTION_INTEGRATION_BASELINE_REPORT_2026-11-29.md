# Production integration baseline — 2026-11-29 (pre-change)

## Scope

Read-only inspection only. No records, counters, files, or scheduler state were
changed. A byte-level hash manifest of 236 relevant files was written to
`PRODUCTION_INTEGRATION_BASELINE_HASHES_2026-11-29.json` before any edits.

## Authoritative record files

| File | Bytes | SHA-256 |
|---|---:|---|
| `output/publishing/publish_reconciliation_records.json` | 50,911 | `63ab7b4d74854c52b1e4ee12128e418abcf126cebf6e6e55978a0459bd4a8362` |
| `output/publishing/publishing_records.json` | 57,557 | `ff55e68ea163398fa4733925463b11208788edc8abdbbf7c2476c3caaa061347` |
| `output/publishing/live_publish_reservation_history.json` | 12,572 | `9b138aa4c7521cc47e2673df34312404bb9778ef4db986b54c91281c43416990` |
| `output/publishing/live_publish_lifecycle.json` | 3,438 | `c85710cfeaa3d53ecacc8a712efb9715ec447dcacb305ecdf585b8d7fb89c828` |
| `output/publishing/final_publish_reconciliation_summary.json` | 25,490 | `3d0876f461951e7dcb6ef31aca23b4f123001d06d9e7fa23e13f7acb6c2f315c` |
| `automation_policy.json` | 1,824 | `ca0020892b2bb2c7` (short prefix in manifest; full value in manifest) |
| `automation_policy.py` | 9,319 | `12b489b28431a9e3` (short prefix in manifest; full value in manifest) |
| `output/analysis/automation_scheduler_state.json` | 3,610 | `dd5f00e0213e1f97` (short prefix in manifest; full value in manifest) |

`output/publishing/live_publish_reservation.json` does **not** exist: there is no
active reservation. Zero-byte advisory lock files remain in
`output/publishing/locks/`.

## Verified reconciliations

### `recon_c62db14d867b48b793eed731`

- Candidate: `cand_c77325cc680c5bb000b1a38e11fc7a8d`
- `publish_outcome=PUBLISHED`, `final_status=RECONCILED`
- `transaction.status=RECONCILED`, all three transaction checks passed
- Both destinations `VERIFIED` (`Randomly Wired`, `wiredrandomly`)
- Caption SHA `c60a60b148acd732abc835b757b84f1c6bc2b1d8484094da0b9d0b02909cb07b`
  recomputed from stripped `facebook.md`/`instagram.md`
- Image SHA `0be246e3b38c1e79711fc5db440672a6df31b91fd7f7eab18fda1f6a7bbf3b10`
- Content fingerprint `8861a40c37e13e0857fc955c17851ff084b689b622e6fb1e61c7fb83f195c3f0`
- MBS identity fingerprint
  `mbsid1:3b4614709760043b9a0938efc22a36175696f8d7f58eb8136ecb3a0151f4d808`
- All recorded evidence screenshot/hierarchy hashes match bytes on disk
- Reservation `COMPLETED`, released `2026-11-28T21:18:25.009233+00:00`,
  lifecycle event `lifecycle_be513c366406508438db08a4`, 16 persisted release
  checks all passed
- Earlier append-only records preserved: `recon_b1ce61d6d1c8efb6d332dbeb`
  (`UNRECONCILED`) plus 22 failed/unresolved and 1 uncertain reservation

### `recon_c4c1ccfb69802fdee85163b2`

- Candidate: `cand_dcbd962bfcae28750f3bb3d92b42062e`
- `publish_outcome=PUBLISHED`, `final_status=RECONCILED`
- `transaction.status=RECONCILED`, all three transaction checks passed
- Both destinations `VERIFIED`, exact caption match, two matching cross-post cards
- Caption SHA `0f03c90f81fb6174456c8994bdf82d52b9e50ce43a8c49a757c0b5c8614b2c21`
- Image SHA `ce2eec2b58c6e81654e037e9b88994773510e816a5000e23a70c5e9e4c5128b5`
- Content fingerprint `9e1c49169994923281b62c616997c2c7c4c58e379eb286afe083f50ef435bc9d`
- Same MBS identity fingerprint as above
- All recorded evidence hashes match bytes on disk
- Reservation `COMPLETED`, released `2026-11-29T05:43:21.149840+00:00`,
  lifecycle event `lifecycle_ddbc1f145d8eaa328e3f2a85`, 16 persisted release
  checks all passed
- Earlier append-only records preserved: `recon_7c00514263ee39aaf227108f`
  (`UNRECONCILED`) plus 3 failed/unresolved reservations

## Publication ledger and daily count

- 97 total publishing records; exactly two terminal `PUBLISHED` records:
  - `2026-11-28T11:47:04.934500+00:00` for `cand_c77325cc...`
  - `2026-11-29T05:43:21.057126+00:00` for `cand_dcbd962b...`
- Current UTC day `2026-11-29`: published count **1**, policy limit **2**
- `is_published()` is `True` and `has_unresolved_attempt()` is `False` for both
  published candidates
- `final_publish_reconciliation_summary.json` is a historical snapshot from
  before `recon_c4c1...` was appended; its embedded hashes are intentionally
  stale and are preserved unchanged

## Scheduler and publish configuration baseline

- `output/analysis/automation_scheduler_state.json`: `active_run_id=None`;
  runs `20261126-s1` and `20261126-s2`, both `PLANNED`; no claimed/running runs
- `publishing.dry_run_guard.read_publish_config()`:
  `publishing_enabled=False`, `dry_run=True`, `config_error=None`
- Scheduler activation gates: all checks pass except
  `live_publish_config=LIVE_PUBLISH_CONFIG_DISABLED`
- `automation_policy.json`: `limits.posts_per_day=2`, destinations
  `Randomly Wired` / `wiredrandomly`, scheduler enabled

## Test baseline

- Focused policy/scheduler/publishing/reservation/orchestrator: **153 tests, OK**
- Full suite: **1683 tests**, 2 failures in `test_multi_node_hierarchy_capture`
  and 1 `setUpClass` error in `test_full_automation_e2e` (known unrelated)
- Project-wide `py_compile`: **265 modules, 0 errors**
- Git: no staged changes

No changes have been made to historical records, counters, fingerprints, or
scheduler state.
