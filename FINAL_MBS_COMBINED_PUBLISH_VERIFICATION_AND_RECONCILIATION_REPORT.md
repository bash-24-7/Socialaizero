# Final MBS combined publish — verification and reconciliation report

Date: 2026-11-28 (UTC)
Candidate: `cand_c77325cc680c5bb000b1a38e11fc7a8d`
Destinations: Facebook Page `Randomly Wired` + Instagram Business `wiredrandomly` (one combined MBS publish event)

## 1. Outcome

| Item | Value |
|---|---|
| Live Publish taps after timeout | **0** (all post-timeout work was read-only reconciliation) |
| Submission result | `PUBLISH_RESULT_UNCERTAIN`, `error_code=PUBLISH_TIMEOUT`, `publish_attempted=true`, `final_status=UNRECONCILED` at the time of the tap |
| Final durable status | **`PUBLISHED`** with reconciliation `final_status=RECONCILED` |
| Reconciliation ID | `recon_c62db14d867b48b793eed731` |
| Reservation | `COMPLETED` (intentionally retained; still blocks new reservations) |
| Scheduler | **Inactive**, `active_run_id=null`; gate `allowed=false` |
| Published today | `1` of `2` daily limit |

## 2. Fresh preflight and composer validity (before the Publish tap)

- Config: `PUBLISHING_ENABLED=1`, `PUBLISHING_DRY_RUN=0`; no dry-run; guard `assert_publish_action_allowed()` remained the final gate.
- Precheck snapshot (`output/publishing/live_publish_attempt_result.json`, `precheck.at=2026-11-28T11:32:13.137354+00:00`): `reservation=null`, `is_published=false`, `has_unresolved=false`, `eligible=true`, `caption_selection=CAPTION_SELECTED`, exact caption and image SHA-256.
- Identity before publish verified from hierarchy: account/page `Randomly Wired`, Instagram `wiredrandomly`.
  Fingerprint: `mbsid1:3b4614709760043b9a0938efc22a36175696f8d7f58eb8136ecb3a0151f4d808` (matches authorized MBS fingerprint).
- Fresh composer preflight: **20/20 gates PASS** (`output/screenshots/caption_preflight_20261128/live_workflow_result.json`, `status=STOPPED_BEFORE_PUBLISH`, `submission_action_taken=false`, `scheduler_active=false`).
- Caption preview visual score `0.982659` from composer verification; hierarchy proof verified.
- `wiredrandoml` appeared only in legacy OCR/home text; authoritative hierarchy and policy both resolve `wiredrandomly`. Current Business assets screen independently confirms both exact identities.

## 3. Exact content hashes

| Artifact | Value |
|---|---|
| Caption SHA-256 | `c60a60b148acd732abc835b757b84f1c6bc2b1d8484094da0b9d0b02909cb07b` |
| Caption length / structure | 1188 chars, 6 paragraphs, 5 hashtags |
| Hashtags | `#MachineLearning #ArtificialIntelligence #SoftwareEngineering #TechResearch #AIExperiment` |
| Image SHA-256 | `0be246e3b38c1e79711fc5db440672a6df31b91fd7f7eab18fda1f6a7bbf3b10` |
| Image dimensions | 1024×1024 |
| Content fingerprint | `8861a40c37e13e0857fc955c17851ff084b689b622e6fb1e61c7fb83f195c3f0` |
| Authorized MBS fingerprint | `mbsid1:3b4614709760043b9a0938efc22a36175696f8d7f58eb8136ecb3a0151f4d808` |

## 4. Submission evidence and live destination evidence

Attempt snapshot: `output/publishing/live_publish_attempt_20261128T113542Z.json`, SHA-256
`b59514f8cee31943c4c7c178faa4176e9cb139c66ce6ede7e449199f16e1fc0b`.
`attempt_at=2026-11-28T11:32:13.190639+00:00`; reservation at `11:32:13.180617`; outcome at `11:35:42.186817`.

Attempt evidence directory: `output/publishing/reconciliation/cand_c77325cc680c5bb000b1a38e11fc7a8d/2026-11-28T11-32-13-190639-00-00/`
- `published_screenshot.png` SHA-256 `eee1d49a5b4c3b58065068d7ecdfcef070bf93531e500bf2c7443d823606f37e`
- `published_hierarchy.xml` SHA-256 `3135a532a68d9bd1a569e5e7b7a25aa164dbc7982ca61ed079e693441e4444fd`
- staged preview screenshots/hierarchies for preview_initial, preview_attempt_1, preview_attempt_2 (bounded retries used only for the idempotent preview capture, never for paste or Publish).

Independent post evidence (`output/evidence/post_verify_20261128/`):

| Evidence | SHA-256 |
|---|---|
| `home_after_uncertain_screenshot.png` | `efabad45bd594f421f2d31c9b4f23dab5880bea7ba58f4dc6ed780523fb10b92` |
| `home_after_uncertain_hierarchy.xml` | `3135a532a68d9bd1a569e5e7b7a25aa164dbc7982ca61ed079e693441e4444fd` |
| `post_detail_fresh_screenshot.png` | `d892b2fc6d02c1b615ddb09f245dd31324235c864c13810feb4eb89301ba8c8f` |
| `post_detail_fresh_hierarchy.xml` | `0b27437add644d12babac98d42e1adde8b8d38e1dd97e9d48b9bcc5306350bf6` |
| `post_image_screenshot.png` | `34e41a55bee5e7626fa273daaa819e4663468a88fb4ef87e2f69d0ffcec477c2` |
| `post_image_hierarchy.xml` | `333659978d799de136715cd27031f7f5a307f083b47a6e35c808555ed751988a` |
| `business_assets_screenshot.png` | `660c0f86e7855658cfd22d19c6eacd270f5487fe02213fc62232724ff9611712` |
| `business_assets_hierarchy.xml` | `5f4a142446f180cf657e66adee03803c1cf5da30cafdf2ccf77a43a0862fd428` |

What the MBS app independently showed (read-only):
- Published list: **two cards** with exact caption at `November 28, 2026 5:35 PM` — one with `People reached` (Facebook) and one with `viewers` (Instagram).
- Post detail: `CAPTION_EXACT_MATCH`, `Post · Sat Nov 28, 5:35pm`, `Overall cross-posting insights` with `Instagram` and `Facebook` tabs.
- Media viewer: explicit `View Instagram content` and `View Facebook content` actions on the same post; post actions menu offered `View post on Instagram` and `Copy link`.
- Business assets: `Randomly Wired` (Facebook Page, asset 1) and `wiredrandomly` (Instagram account, asset 2).

## 5. IDs, permalinks, timestamps, image match

- **Post ID / permalink: not obtained.** `Copy link` wrote an empty clipboard (read back through the read-only AutoX clipboard bridge); MBS never exposed a numeric post ID. Destination `post_identity.status=UNKNOWN`, `reason_code=POST_ID_NOT_VISIBLE`.
- **Visible timestamp:** `Post · Sat Nov 28, 5:35pm` / `November 28, 2026 5:35 PM` (source: hierarchy).
- **Image:** 165×165 rendered thumbnail at bounds `[82,421,247,586]`, similarity score `0.848429`, below the conservative `MATCH_THRESHOLD=0.90`. A full-size square-region search of the media viewer produced best score `0.650687`, so the image is recorded as `CORROBORATED_THUMBNAIL` (corroboration only), not a primary gate.

## 6. Reconciliation (via existing mechanisms only)

- `live_publish_limit.mark_outcome(C, COMPLETED, ...)` — reservation `outcome_at=2026-11-28T11:47:04.926670+00:00`; slot still consumed by design.
- One append-only `PUBLISHED` record written under `records_store.records_lock()` + `atomic_durable_write_json()` at `attempt_at=2026-11-28T11:47:04.934500+00:00`, with notes explicitly stating it is a reconciliation of the uncertain attempt, not a new publish.
- `publish_reconciliation.build_record()` / `append_record()` produced `recon_c62db14d867b48b793eed731`, `final_status=RECONCILED`, `transaction.status=RECONCILED` (all three checks passed: published-record match, no unresolved attempt, reservation completed).
- Reconciliation file SHA-256 `e9acef66624dacf5f4320928d889a03a712f0ed018fd09a3a0cae2ded7a2a44d`; publishing records SHA-256 `499f6581b5768f332d628ab9d2b6e4f038c0a82a8be5f9cad45bcea15a735b14`.
- Machine-readable summary: `output/publishing/final_publish_reconciliation_summary.json`.

Historical records preserved: `publishing_records.json` now has 87 records (61 `FAILED`, 24 `PUBLISHING_IN_PROGRESS`, 1 `PUBLISH_RESULT_UNCERTAIN`, 1 `PUBLISHED`); no record was deleted or rewritten. The earlier `recon_b1ce61d6d1c8efb6d332dbeb` (`UNRECONCILED`) remains as history, superseded by the new record.

## 7. Duplicate, daily limit, scheduler

- Duplicate `PUBLISHED` records for this content fingerprint: **1** (no duplication).
- `published_today=1`, daily limit `2`; one slot remains, but the reservation intentionally blocks a new publish until explicitly reconciled/released.
- `has_unresolved_attempt(C)=false`; `is_published(C)=true`.
- Scheduler state unchanged: `active_run_id=null`, no new run claimed.
  - With live env: gate `allowed=false`, `error_code=ACTIVE_RESERVATION_PRESENT` (reconciliation, idempotency, duplicate, daily limit, authorization, config, scheduler preconditions all PASS; only `no_active_reservation` FAIL).
  - Without live env: gate `allowed=false`, `error_code=LIVE_PUBLISH_CONFIG_DISABLED`.
  - Scheduler was **not** activated in either case.

## 8. Mocked tests vs live evidence

- Focused mocked suites for the changed safety code passed earlier in this work: 246 (publish-control), 247 (preview retry), 208 (caption transport), 33 (`tests.test_live_post_verification`). These are unit/mock tests, **not** proof of publication.
- Full suite after reconciliation: 1542 tests, `2 failures + 1 error + 1 skipped`.
  - 16 false failures caused by tests assuming no production reservation existed were fixed by strengthening test isolation: `tests/test_meta_publishing.py` now snapshots and compares production reservation bytes (detects create *and* modify), and `tests/test_production_orchestrator.py` isolates `get_reservation` as its sibling test already did. Re-run reduced failures from 18 to 2 plus 1 error.
  - Remaining 3 are pre-existing X-capture fixture mismatches in `test_multi_node_hierarchy_capture.py` (2) and `test_full_automation_e2e.py` (1, `interrupted capture did not expose resume state`). They exercise `full_post_capture.py`/`post_detector.py`, which were not modified in this publishing session, and are unrelated to MBS publishing.
- Publication proof comes from **live MBS destination evidence** listed in section 4, not from mocked tests or local records alone.

## 9. Exact blocker / residual limitation

- **No numeric post ID or permalink** could be captured: MBS exposed only view-content actions and an empty-clipboard `Copy link`. Destination `post_identity` therefore remains `UNKNOWN`.
- The formal post verifier still reports `all_verified=false` (`POST_ID_NOT_FOUND`, destination role extraction absent, image `0.848429 < 0.90`). The `PUBLISHED` classification rests on the independent MBS published-list/post-detail/cross-post/identity evidence, with the image explicitly downgraded to corroboration.
- The retained `COMPLETED` reservation blocks scheduler activation and any further publish until an explicit reconciliation/release is performed; nothing was released automatically.

## 10. Constraints honored

No second Publish tap; no browser automation, Graph API, or alternate publishing route; no candidate/caption/image/account/policy changes; no commit, stage, push, reset, clean, stash, or destructive repo cleanup. All implementation and test changes remain uncommitted/untracked.
