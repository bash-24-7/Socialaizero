# Final report — Content-section-only post-publication verification

## Scope and outcome

Implemented the requested simplification with RED → GREEN TDD. After the
publisher taps the final Publish/Share control **exactly once**, the only
post-submission status check is now the refreshed Meta Business Suite **Content**
section. No second submission is possible from this flow.

No real publication was performed during this task. The completed live
publication and its independent reconciliation were not repeated or modified.

## New post-submit flow

`publishing/meta_business_suite_publisher.py` now calls
`publishing.mbs_content_verification.verify_publication_in_content_section()`
immediately after the single final tap. The sequence is:

1. Refresh the MBS Content section (navigating to its bottom-nav **Content** tab
   first only if the section is not already visible).
2. Wait for the refreshed view to load.
3. Capture fresh screenshot/UI-hierarchy evidence.
4. Locate the exact candidate card from its caption/candidate mapping.
5. Read that card's displayed status (or the Content status tab containing it).
6. Return one bounded classification.

Removed from the post-submission decision path:
- `_poll_for_publish_result()` and `PUBLISH_TIMEOUT` inference from old screen markers;
- `verify_published_destinations()` and its destination-identity gates;
- account/Page identity screens;
- media viewer actions;
- view-content links and separate destination detail screens;
- Business-assets checks;
- thumbnail/image similarity scoring;
- post ID and permalink extraction.

All pre-publication identity, authorization, caption, image, preview and safety
gates remain unchanged.

## Refresh method and configuration

- Refresh uses the supported guarded input path:
  `android_control.swipe_screen(540, 700, 540, 1550, 500)` after
  `dry_run_guard.assert_publish_action_allowed(action="content_refresh")`.
- Navigation to Content, when needed, uses the existing `attachment.tap()` helper
  on the bottom Content tab only. Publish/Share/Create is never tapped again.
- The bounded window is configurable through environment variables:
  - `MBS_CONTENT_STATUS_TIMEOUT_SECONDS` — default `12`, bounded to `1…60`
  - `MBS_CONTENT_STATUS_INTERVAL_SECONDS` — default `2`, bounded to `0.25…10`

## Candidate matching logic

`classify_content_observation()`:
- parses the fresh UI hierarchy;
- requires the Content section to be visible;
- verifies the supplied caption SHA against the candidate mapping;
- finds nodes whose visible caption exactly matches the candidate;
- de-duplicates nested caption nodes;
- accepts at most the expected two cross-posted cards;
- rejects ambiguous matches, conflicting card statuses and unreadable status tabs.

The preserved live Content hierarchy was re-read in a read-only check: it produced
two matching cross-post cards and classified as `PUBLISHED` without requiring any
post ID, permalink, image proof or extra screen.

## Status classification

| Content evidence | Classification | Publisher handling |
|---|---|---|
| exact candidate card shows `Published` | `PUBLISHED` | terminal PUBLISHED record + existing reconciliation flow |
| exact card shows `Scheduled` | `SCHEDULED` | non-published/unresolved, `CONTENT_STATUS_SCHEDULED` |
| exact card shows `Draft`/`Drafts` | `NOT_PUBLISHED` | non-published, `CONTENT_STATUS_DRAFT` |
| exact card shows `Failed` | `FAILED` | non-published, `CONTENT_STATUS_FAILED` |
| no card after bounded refresh | `NOT_VISIBLE_UNCONFIRMED` | unresolved, `CONTENT_CARD_NOT_VISIBLE` |
| ambiguous cards or unreadable/conflicting status | `PUBLISH_RESULT_UNCERTAIN` | unresolved, `CONTENT_STATUS_UNCERTAIN` |

Timeout/uncertain results never trigger a second submission and never release a
reservation. Reconciliation destinations are derived only from the already
authorized pre-publication baseline when the Content card itself says
`Published`; no new post-publication identity evidence is read.

## TDD and test results

New RED → GREEN coverage was added in `tests/test_mbs_content_verification.py`
and `tests/test_meta_business_suite_publisher.py`, including:
- refresh after submission and already-visible Content refresh;
- Published/Scheduled/Draft/Failed classification;
- missing card after bounded refresh;
- ambiguous cards and unreadable/conflicting status fail closed;
- Content library not treated as a timeout;
- exactly one final Publish/Share tap;
- no account, media, Business-assets, post-ID, permalink or thumbnail checks;
- uncertain results preserving the reservation and blocking retry;
- reconciliation and duplicate protection remaining intact.

Commands run:
- `python -m unittest tests.test_mbs_content_verification tests.test_meta_business_suite_publisher` — **155 tests, OK**
- `python -m unittest tests.test_reservation_lifecycle tests.test_publish_reconciliation tests.test_live_publish_limit tests.test_production_orchestrator` — **114 tests, OK**
- `python -m unittest tests.test_e2e_dry_run` — **9 tests, OK**
- `python -m unittest discover -s tests -p 'test_*.py'` — **1683 tests**, only the three known unrelated failures remain:
  - `test_multi_node_hierarchy_capture.CandidateOneRegressionTests.test_candidate_multi_node_capture_promotes_only_with_proof`
  - `test_multi_node_hierarchy_capture.CandidateOneRegressionTests.test_candidate_proof_preserves_provenance_and_promotes_completeness`
  - `test_full_automation_e2e.FullAutomationE2ETests` `setUpClass` error
- `python -m py_compile ...` — OK
- `git diff --check` — OK

`output/audit_2026-11-23/e2e_dry_run.py` was updated only to patch the new
Content-section seam instead of the removed poll seam, preserving its existing
dry-run assertions.

## Preservation checks

Read-only verification after the changes confirmed:
- active reservation: `None`
- `is_published("cand_dcbd962bfcae28750f3bb3d92b42062e")`: `True`
- exactly one PUBLISHED publishing record for that candidate, at
  `2026-11-29T05:43:21.057126+00:00`
- reconciliation records still contain
  `recon_c4c1ccfb69802fdee85163b2` and `recon_c62db14d867b48b793eed731`
- daily published count: `1` of `2`
- scheduler `active_run_id`: `None`, with no claimed/running runs
- `automation_scheduler.should_publish()` remains read-only and inactive

No Git reset, clean, stash, stage, commit or push was performed.
