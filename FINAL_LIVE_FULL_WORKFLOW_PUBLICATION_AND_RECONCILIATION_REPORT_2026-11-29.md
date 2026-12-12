# Final live full-workflow publication and reconciliation report (2026-11-29)

## Scope and authorization
- Real Publish/Share was explicitly authorized by the user. Scheduler activation remained out of scope and was never performed (`active_run_id=null`, no claimed/running runs).
- No delete/reset/rewrite/fabrication of transaction records. All publication, reconciliation, reservation-history and lifecycle writes are append-only.
- No `reconcile_reservation(confirm=True)` used as a generic unlock. Each use was explicitly authorized for one exact failed reservation; the successful attempt was closed only by `release_reconciled_reservation()` with full proof.
- No Git reset/clean/stash/stage/commit/push.

## Exact candidate published
- Candidate: `cand_dcbd962bfcae28750f3bb3d92b42062e` (`@OpenAI`, "Randomly Wired" / `wiredrandomly`).
- Caption: `output/content/cand_dcbd962bfcae28750f3bb3d92b42062e/caption.txt`
  - sha256 `0f03c90f81fb6174456c8994bdf82d52b9e50ce43a8c49a757c0b5c8614b2c21`
- Image: `output/content/cand_dcbd962bfcae28750f3bb3d92b42062e/image_1795901750107547596_d984c7b0.jpg`
  - sha256 `ce2eec2b58c6e81654e037e9b88994773510e816a5000e23a70c5e9e4c5128b5`
- Content fingerprint: `9e1c49169994923281b62c616997c2c7c4c58e379eb286afe083f50ef435bc9d`
- MBS identity fingerprint (fresh composer evidence): `mbsid1:3b4614709760043b9a0938efc22a36175696f8d7f58eb8136ecb3a0151f4d808`
- Offline caption preflight: OK. Isolated orchestrator ledger and candidate store used; canonical state remains unusable because of its stored/computed policy fingerprint mismatch.

## Attempt timeline (before the successful publish)
1. `AMBIGUOUS_THUMBNAIL` — picker duplicate resolution failed before caption/submit. Failed reservation explicitly reconciled after user authorization.
2. `AMBIGUOUS_THUMBNAIL` on a fresh export — same failure; evidence showed identical wrapper crops offset by a few pixels. Root cause: raw-crop comparison in duplicate-cluster resolution. Fix: normalize to an inset fixed-size center crop (`publishing/autox_visual_identity.py`) without lowering `DUPLICATE_CONTENT_SIMILARITY` or any threshold. RED test added first, then GREEN. Failed reservation explicitly reconciled after user authorization.
3. `UNEXPECTED_SCREEN` after image attachment and exact caption entry — evidence showed the composer never navigated away; a single foreground-activity read transiently missed `BizComposerEditActivity`. Fix: `_composer_edit_active_with_retry()` (3 bounded samples, fail-closed) in `publishing/meta_business_suite_publisher.py`. RED test `test_transient_composer_activity_miss_does_not_stop_publish` added first; the existing persistent-miss test still fails closed. Failed reservation explicitly reconciled after user authorization.
4. Successful real Publish/Share. The publisher's 30-second poll saw the post-publish Content library screen (`BizAppRootActivity`) and classified it as `APP_HOME`, so it returned `PUBLISH_RESULT_UNCERTAIN` / `PUBLISH_TIMEOUT`. This was a result-detection miss, not a failed publish — the post was live.

## Independent publication proof
Preserved under `output/evidence/post_verify_20261129_cand_dcbd/`:
- `home_published_list`: two Published cards with the exact caption and timestamp `November 29, 2026 11:31 AM` — one with `0 People reached` (Facebook Page) and one with `0 viewers` (Instagram). `extract_visible_caption` = `CAPTION_EXACT_MATCH`.
- `post_detail`: exact caption, `Post · Sun Nov 29, 11:31am`, and Facebook/Instagram cross-posting insight tabs.
- `post_media_viewer`: `View Instagram content` and `View Facebook content` actions for the same post.
- `business_assets`: two assets — `Randomly Wired` (Facebook Page) and `wiredrandomly` (Instagram account).
- `post_detail_imageproof`: fresh screenshot/hierarchy with `extract_image_association` = `MATCHED`, score `0.945152`, bounds `[82,421,247,586]`.

## Reconciliation and proof-gated release
- Terminal PUBLISHED record appended at `2026-11-29T05:43:21.057126+00:00` with notes stating it reconciles the earlier uncertain result and is not a new publish attempt.
- Exact reservation (`reserved_at=2026-11-29T05:29:26.868384+00:00`) transitioned to `COMPLETED` via `mark_outcome`.
- `transaction_status` = `RECONCILED` (`published_record_match`, `no_unresolved_attempt`, `reservation_completed`).
- Reconciliation record `recon_c4c1ccfb69802fdee85163b2` appended with `final_status=RECONCILED`, both destinations `VERIFIED`, full evidence references, and expected fingerprint.
- `release_reconciled_reservation()` returned `released=true`, `idempotent=false`, with all 18 gates passed:
  candidate_match, reservation_completed, reconciliation_candidate, reconciliation_id_match, reconciliation_operation, reconciliation_verified, transaction_reconciled, destinations_verified, policy_destinations, authorized_identities, identity_fingerprint, reconciliation_content_hashes, no_unresolved_submission, published_record_match, duplicate_protection, daily_limit, audit_appended, active_slot_unlinked.
- Lifecycle event: `lifecycle_ddbc1f145d8eaa328e3f2a85`.

## Final state
- Active live publish reservation: `None`.
- `is_published(cand_dcbd962bfcae28750f3bb3d92b42062e)` = `True`; exactly one PUBLISHED record for the candidate.
- Reconciliations for the candidate: one historical `UNRECONCILED` from the timeout, then `RECONCILED` (append-only history preserved).
- Historical publication untouched: `recon_c62db14d867b48b793eed731`, `RECONCILED`, candidate `cand_c77325cc680c5bb000b1a38e11fc7a8d`.
- Daily published count for 2026-11-29: 1 of 2 allowed.
- Scheduler inactive.

## Validation notes
- Focused tests for both code fixes pass; `py_compile` and `git diff --check` pass.
- Full `unittest discover -s tests` run: 1657 tests, 2 failures in `test_multi_node_hierarchy_capture` and 1 `setUpClass` error in `test_full_automation_e2e`. All three reproduce in isolation and are unrelated to the two files changed here.
- AutoX caveat remains: publisher validates exported-image identity but does not pass `attachment_identity` into the AutoX handoff; exact exported-image identity is enforced by the prepare/attach path.
