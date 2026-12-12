# FINAL LIVE-PUBLISHING READINESS AUDIT — 2026-11-23

**Mode:** read-only audit. No files other than this report and audit evidence under `output/audit_2026-11-23/` were created or changed. No app was launched, no device command issued, no X post collected, no content/image generated, no reservation created, no Publish/Next tap, no stage/commit/push.

---

## 1. Executive conclusion

**NOT READY FOR LIVE TEST.**

The global one-post reservation, cross-process records locking, canonical path containment and collection-side timeout recovery are genuinely implemented and well tested. However, four independent review streams and direct source verification found blocking gaps that cannot be waved through:

1. **No eligible candidate exists.** All three historical candidates are `content_approval_status=BLOCKED`; none has generated content, a caption, or an image.
2. **Account/destination verification is not implemented.** "Randomly Wired" is only a Home-screen OCR marker; no code asserts the active account, the Facebook Page, the Instagram Business destination, the account identity on the final review screen, or that the final Publish control is enabled (it is OCR-only).
3. **The Android publishing stage ignores `PUBLISHING_DRY_RUN`.** `PUBLISHING_ENABLED=1` + `PUBLISHING_DRY_RUN=1` would still launch Meta Business Suite, consume the global slot and reach the Publish tap.
4. **A production-flow `str`/`Path` defect makes attachment verification unreachable**, so the intended wrong-image guard cannot execute in the live path (it fails closed, but the flow cannot publish).
5. **The complete 12-stage dry run does not exist.** Part J is a partial collection→approval dry run plus isolated G1 mechanics; research, evidence verification, content/image generation, MBS simulation and result handling are absent.
6. **Strict evidence verification is opt-in and is not propagated to the publishing stage.** Freshness, BACKGROUND and snippet rules are prompt-only, not executable gates.

A passing unit-test count (522) and a 20/20 partial dry run are **not** proof of live readiness and are not treated as such here.

---

## 2. ECC skills actually read and applied

All nine requested skills were verified on disk under `/data/data/com.termux/files/home/ECC/skills/<name>/SKILL.md` and their canonical instructions read in full.

| Skill | How applied in this audit |
|---|---|
| `verification-loop` | Separated local checks from **target acceptance** (nuisance: live device/Publish acceptance NOT PERFORMED and not authorized); required evidence rather than assumed recovery; diff-review discipline. |
| `tdd-workflow` | Used its RED/GREEN/evidence standard to assess whether tests actually pin behaviour; noted that this audit adds no code and no checkpoint commits (Git writes forbidden). |
| `python-testing` | Assessed mocking and isolation claims (mock external boundaries only; distinguish temp isolation from production writes). |
| `e2e-testing` | Used its critical-flow and artifact guidance to reject calling a collection-only/partial script a complete E2E dry run. |
| `security-review` | Reviewed secrets, input/path validation, error redaction and fail-closed contracts at the publishing boundary. |
| `production-audit` | Framed the release-surface/risk lens, evidence-vs-missing-evidence split, and ship/block recommendation without external scanners or remote calls. |
| `android-clean-architecture` | Applied the dependency/responsibility lens to `android_control` vs publisher modules; noted it is a Kotlin/KMP-oriented skill and the project is Python controlling Android via Shizuku, so only the architectural principles apply. |
| `automation-audit-ops` | Used "configured ≠ authenticated ≠ recently verified" classification for the Android/MBS automation surface; required a live proof path for every important claim. |
| `agent-introspection-debugging` | Used failure-capture/root-cause discipline where agents reported contradictions; no agent failure occurred in this audit. |

No skill was claimed without reading its `SKILL.md`. No ECC installation file was modified.

---

## 3. Specialist agents actually used

The ECC installation has 72 agent definitions (`~/ECC/agents/`). None of the five requested specialist roles exists under that exact name; the closest **actual harness subagent types** were mapped and launched with narrow, explicitly read-only briefs (no writes, no device commands, no tests that mutate production data).

| Requested role | Actual agent (session) | Scope | Outcome |
|---|---|---|---|
| Publishing Safety Auditor | `code-reviewer` (`ses_df6ea2fe1ffefLp0x4bD33vme7`) | Live boundary, G1 reservation chain, uncertain outcomes, dry-run, lower-level bypasses | G1 core VERIFIED; Android dry-run gap and HTTP-path not wired found |
| Security Auditor | `security-reviewer` (`ses_df6ea2fe0ffew0fWwAFYKoedqm`) | Locks, durability, path containment, secrets, TOCTOU | Unlocked readers, missing records-dir fsync, production `str`/`Path` image defect found |
| Research & Evidence Auditor | `general` (`ses_df6ea2fdfffer4xZSitZT0fsEO`) | Freshness, evidence verifier, approval/eligibility, candidate data | Prompt-only freshness rules; strict mode opt-in and not propagated; no eligible candidate |
| Android Automation Auditor | `general` (`ses_df6ea2fdfffd9NSCB1FkpXnhH9`) | rish/timeout/recovery, MBS identity, orientation, archived device evidence | Timeout safety VERIFIED; account/destination identity NOT IMPLEMENTED; no MBS live evidence |
| Independent QA / Integration Auditor | `general` (`ses_df6ea2fdcffeLlTzF0WbNiDUK3`) | 12-stage dry-run coverage, isolation, result handling | Complete E2E dry run NOT IMPLEMENTED; Part J partial |

Every agent completed and returned findings; none was unavailable in this audit. A prior audit (`FINAL_READINESS_AUDIT_2026-11-23.md`) records an Android agent that failed on a free-usage limit; that is a historical event, not this audit, and this audit's Android review did run.

**Reconciliation (main agent independently re-verified each critical claim in source):** all five returned code-level references were checked directly. Claims accepted: missing account verification, dry-run gap, `str`/`Path` defect, evidence strict-mode wiring gap, partial dry run, unlocked records readers. Claims qualified: G1 is robust but not a complete publish-authorization story because of the dry-run gap; prior "every reader/writer locked" and "full dry run" claims in the latest report are overstatements. Minor contradictions in the latest report (16 vs 18 live-limit tests, 21 vs 23 containment tests, "0 posts" vs archived `posts_before_wait: 2`) are documentation drift, not live-safety defects; they are listed in §10.

---

## 4. Seven-area status table

| Area | Status | One-line basis |
|---|---|---|
| A. Global one-post authorization | **PARTIALLY VERIFIED** | Reservation is durable/cross-process and on both code paths, but the Android orchestrator ignores `PUBLISHING_DRY_RUN` and lower-level primitives remain callable. |
| B. Publishing-record concurrency and durability | **PARTIALLY VERIFIED** | All writers locked and fail-closed; readers rely on atomic replace; records writer lacks parent-dir fsync. |
| C. Filesystem path containment | **PARTIALLY VERIFIED** | Canonical containment is correct, but production image verification is unreachable due to a `str`/`Path` defect and file-content TOCTOU remains. |
| D. Account and destination verification | **PARTIALLY VERIFIED** | Unique publish-control label detection exists; the required account/page/destination identity checks do not. |
| E. Research freshness and evidence integrity | **PARTIALLY VERIFIED** | ≥2-host verifier rules are deterministic; freshness/BACKGROUND/snippet rules are prompt-only and strict mode is opt-in/unpropagated. |
| F. Complete end-to-end dry run | **NOT IMPLEMENTED** | Part J covers stages 1–4 and 7 partially plus isolated G1; stages 5, 6, 8, 9, 11 are absent. |
| G. Android automation and recovery | **PARTIALLY VERIFIED** | Timeout/recovery and capture integrity are sound; no Meta Business Suite live evidence, and final Publish is OCR-only. |

---

## 5. Area-by-area evidence

### A. Global one-post authorization — PARTIALLY VERIFIED

**Demonstrated behaviour (not just function existence):**
- `publishing/meta_business_suite_publisher.py:_publish_candidate_flow:1148-1150` calls `live_publish_limit.reserve_live_publish` **before** `launch_meta_business_suite()` at `:1188` and before the durable `IN_PROGRESS` record at `:1170-1183`.
- `publishing/publish_manager.py:237-262` reserves before HTTP calls at `:282/:290/:341`, only when publishing enabled and not dry-run.
- `live_publish_limit.reserve_live_publish:150-200` returns `LIVE_LIMIT_ALREADY_RESERVED` for **any** existing state, including `FAILED_UNRESOLVED`/`UNCERTAIN`; `_write_state:117-137` uses temp+fsync+replace+directory-fsync; `_limit_lock:72-95` uses `fcntl.flock`; `reconcile_reservation:236-281` is the only `unlink` and requires `confirm is True`.
- Tests that exercise behaviour: `test_live_publish_limit.py::test_concurrent_processes_exactly_one_reservation` (6 processes, one winner), `::test_interrupted_holder_reservation_survives` (SIGKILL), `::test_failed_outcome_does_not_release_reservation`, `::test_uncertain_outcome_blocks`, `::test_reconciliation_requires_explicit_confirmation`, `::test_write_state_fsyncs_parent_directory`; `test_meta_publishing.py::test_truncated_candidate_refused_before_any_http_or_reservation`.
- Uncertain outcomes: `_settle_live_limit:965-1003` is called on every terminal path (`publish_candidate:1054,1063,1069`); post-tap exception at `:1383-1405` deliberately avoids a resolving `FAILED`; `has_unresolved_attempt:818-841` blocks retry at `:1131-1142`. There is no automatic re-tap loop (`_poll_for_publish_result:915-954` only re-screenshots).

**Limits:**
- `meta_business_suite_publisher.publish_candidate:1006` has no `dry_run` parameter and no `is_dry_run()` check; `pipeline_orchestrator.main:67-68,92-96` enables the Android stage from `is_publishing_enabled()` alone. `PUBLISHING_DRY_RUN` is read only by `publish_manager.py:48-51`. Therefore a configured dry run would still take the live Android path. **This is a blocking safety gap.**
- Lower-level primitives (`facebook_publisher.FacebookPublisher.publish_text/publish_image_url`, `instagram_publisher.InstagramPublisher.publish_image`, `meta_business_suite_attachment.tap`) can publish/tap without the reservation; no production caller was found, but `assert_no_publishing_actions` is a lexical test helper, not a runtime guard.
- `publish_manager.publish_candidate` has no production caller today; only the Android stage is wired into `pipeline_orchestrator`.
- Publication verification is app-screen acknowledgement (`_poll_for_publish_result`, `post_reference` from OCR), not an independent feed read-back; HTTP path has none.

### B. Publishing-record concurrency and durability — PARTIALLY VERIFIED

**Demonstrated behaviour:**
- Writers: `_record_publishing:756-800` and `_ensure_publishing_records_file:723-743` hold `_records_lock()` (`:655-684`, bounded `flock`, `PublishingRecordsUnavailable` on timeout); `_write_publishing_records:687-706` does temp+fsync+replace. `test_publishing_records_concurrency.py::test_concurrent_processes_do_not_lose_updates` uses real separate processes (30 appends); `::test_corrupt_records_fail_closed_and_are_not_overwritten`, `::test_missing_initialized_records_fail_closed`, `::test_write_is_atomic_durable_replace`.
- Missing/corrupt records never become "nothing published": `load_publishing_records:603-630` raises when a file exists but is unreadable/malformed or when the init marker exists but the file is gone; `live_publish_limit._load_state:98-114` fails closed on corrupt reservation state.
- Reconciliation history dedup and directory fsync are pinned by `test_live_publish_limit.py::test_reconcile_retry_does_not_duplicate_history` and `::test_write_state_fsyncs_parent_directory`.

**Limits:**
- Readers are unlocked: `load_publishing_records:603-630`, `is_published:746-753`, `has_unresolved_attempt:818-841`, the dedup read at `:558`, and Part J's audit read. They are safe against partial writes only because writers use atomic `replace`; the latest report's claim "every reader/writer goes through the lock" is inaccurate.
- `_write_publishing_records:687-706` has no parent-directory fsync (unlike `live_publish_limit._write_state`); `_mark_records_initialized:709-720` is a plain best-effort write.
- `publish_manager._atomic_save_candidate:163-166` and `ai/content_generator.save_candidates` use atomic replace without a cross-process lock; `content_writer.update_content_manifest` likewise. Concurrent HTTP publishing could lose candidate-status updates, though G1 still prevents two posts.

### C. Filesystem path containment — PARTIALLY VERIFIED

**Demonstrated behaviour:**
- `publishing/path_safety.resolve_within:16-34` resolves both path and pinned base, rejects escapes, converts `OSError`/`RuntimeError` to `ValueError`; used by `meta_business_suite_attachment.validate_candidate_image:101-145` and `meta_business_suite_caption.select_caption:118-201`. The canonical resolved path is returned and used for subsequent opens.
- `tests/test_path_containment_security.py` (23 tests) covers `..` traversal, absolute escapes, symlink file/dir/root escapes, internal symlinks, FIFOs, directories, missing files, non-dict candidate IDs, canonical return, and resolve-error contract.

**Limits (blocking):**
- `check_eligibility:567-573` returns `"image_path": str(image_path)`. `_publish_candidate_flow:1163` reuses that string and passes it at `:1278` and `:1292` to `attachment.find_generated_image_in_picker` / `verify_attachment`, which call `image_path.stem` (`attachment.py:273,313`) → `AttributeError`. In the production flow this is caught as `IMAGE_PICKER_FAILED` (`:1304-1308`); the wrong-image OCR verification therefore **never executes in the live path**. It fails closed, but the intended guard is unreachable.
- File-content TOCTOU remains: after eligibility, only the filename stem is matched; bytes can be swapped by an actor with write access to the candidate directory.
- Permission-error containment is implemented but not directly asserted by a test.

### D. Account and destination verification — PARTIALLY VERIFIED

**Implemented:** `find_publish_control_candidates:435-459` returns all plausible controls, `publish_candidate:1367-1380` refuses ambiguous (≥2) or missing controls; plausible-label rules at `:415-432` exclude navigation labels. `detect_next_button:294-407` requires hierarchy-confirmed enabled/clickable Next (tests `test_next_enabled_status_without_enabled_clickable_is_rejected`, `test_next_hierarchy_unavailable_stops_without_tap`).

**Not implemented (required by the user and therefore blocking):**
- Active account = Randomly Wired: the string appears only in `APP_HOME_MARKERS:93-96`, consumed by `_contains:117-122`/`identify_screen:125-135` as a *screen-classification* marker. No code reads or asserts account identity. `meta_business_suite_android.get_package_name:49-51` uses an env/default package name, which does not establish account identity.
- Correct Facebook Page and connected Instagram Business destination: only `EXPECTED_PLATFORMS = ["Facebook Page", "Instagram Business"]` (`:55`) copied into records/results (`:768,:1415`) — an assumption, not a device check. `meta_business_suite_android.DESTINATIONS` even includes `"threads"`.
- Final review screen identity: `identify_screen:131-132` matches generic substrings (`publish`, `share`, `schedule`, `preview`, `review`); no account/page/destination identity is checked. `confirm_post_matches_candidate:900-912` verifies caption/image content, not destination.
- Final Publish control enabled state: OCR-only `_find_control:138-158` with confidence ≥60; there is no hierarchy `enabled`/`clickable` check for the Publish control (contrast Next).
- Real device: no archived Meta Business Suite hierarchy/screenshot/identity artifact exists. The only historical mention of "Randomly Wired" is one OCR line in `output/research/live_meta_business_suite_visual_editor_recon_20261121_021503.json` (`ocr_lines[1].text`), which is not an executable check and not a current-session verification.

Per the stated rule — if the UI cannot positively establish the intended account and destinations, publishing must stop — this area alone blocks the live test.

### E. Research freshness and evidence integrity — PARTIALLY VERIFIED

**Demonstrated behaviour:**
- `research/research_agent.classify_source_freshness:90-114` deterministically labels missing/invalid/future dates `DATE_UNKNOWN`, ≤30 days `CURRENT`, older `BACKGROUND` (tests `test_classification.py::FreshnessTests`).
- `research/evidence_verifier.validate_result:163-276` is executable: every source must be assessed, counts must match classifications, contradictory evidence forces `CONTRADICTED`, and `VERIFIED_FOR_CONTENT` is downgraded to `INSUFFICIENT_EVIDENCE` unless there are ≥2 direct confirmations from ≥2 distinct normalized hosts, exact subject identification and supported central claim with no unsupported central claims. Tests: `test_evidence_and_approval.py::test_two_independent_hosts_verified`, `::test_same_host_downgraded`, `::test_contradictory_evidence_overrides`, `::test_exact_subject_required_for_verification`, `::test_central_claim_must_be_supported`.
- `pipeline_orchestrator:82-89` can run evidence verification and pass `require_verification` into content generation; `test_pipeline_integration.py::test_strict_verification_blocks_when_evidence_missing` proves the strict branch blocks.

**Limits (blocking for the intended workflow):**
- `DATE_UNKNOWN`, `BACKGROUND`, future dates and snippet-only rules exist in prompts (`research_agent.py:342-352`, `evidence_verifier.py:108-119`) but `validate_result` never reads `freshness` or `search_snippet`; a Gemini verdict can pass with stale/undated direct confirmations. Evidence independence is proxied only by hostname.
- Strict mode is opt-in via `SOCIALAI_REQUIRE_EVIDENCE_VERIFICATION`, which is **not set** in the current environment. Default branch `check_content_approval:120-129` approves with AI review only (tests `test_approved_without_research_is_approved_by_default`).
- **Wiring gap:** `pipeline_orchestrator.main:92-96` calls `publish_eligible_candidates` with no argument; `meta_business_suite_publisher.publish_eligible_candidates:1447` calls `publish_candidate(candidate_id)` with no `require_verification`. CLI `--strict-evidence` does not reach the publishing gate. `check_eligibility:533-536` only rejects an evidence status that is *present and not COMPLETED*; `INSUFFICIENT_EVIDENCE` has status `COMPLETED`, so it passes that line.
- `tests/test_evidence_and_approval.py::test_prompt_carries_dates_and_freshness_rules` asserts prompt text only, not enforcement.

### F. Complete end-to-end dry run — NOT IMPLEMENTED

`output/audit_2026-11-23/dry_run_part_j.py` was inspected directly; `dry_run_part_j.json` reports 20/20 checks PASS. Stage coverage:

1. X collection — scripted Android boundary (`ScriptedX:76-121`), real `run_collection_session` (`:198-207`) — PARTIAL.
2. Extraction/truncation — real (`post_detector`), truncated rejection asserted (`:252-257`) — PRESENT.
3. Screening — real (`classify_text`/rank) — PRESENT.
4. Review/rejection — real orchestration, mocked Gemini review (`:293-299`) — PARTIAL.
5. Research — mocked `fake_research` (`:287-299`) — ABSENT.
6. Evidence verification — skipped (`strict_evidence=False` at `:301`; `x_collection.py:864` sets SKIPPED) — ABSENT.
7. Content approval — real gate, mocked upstream (`:308-321`) — PARTIAL.
8. Text generation — not called — ABSENT.
9. Image generation — not called; `image_generation_started: 0` is a literal at `:487` — ABSENT.
10. Publishing eligibility — `publish_manager.publish_candidate(dry_run=True)` only; `meta_business_suite_publisher.check_eligibility` never called — PARTIAL.
11. MBS publishing simulation — absent; "simulated publishing" means HTTP dry-run status writes, not an MBS UI simulation — ABSENT.
12. Result handling/durable records — isolated G1 mechanics only (`:373-410`) — PARTIAL.

Additional findings: the approved candidates from `section_downstream` are never passed to `section_publishing_safety` (the publishing section uses a separate hand-built candidate), so the dry run does **not** prove a valid candidate reaches the simulated boundary. `live_actions` zeros are static literals, not measurements; only `_run_rish` calls are instrumented. Isolation itself is sound (temp `BASE_DIR`/`CANDIDATE_FILE`, publishers raising on instantiation, `_run_rish` patched to raise, no production writes). `pipeline_orchestrator.main()` is never called by the dry run; `tests/test_pipeline_integration.py:510-511,555` explicitly asserts the publish stage was not called. Describing Part J as a "complete end-to-end dry run" is not justified.

### G. Android automation and recovery — PARTIALLY VERIFIED

**Demonstrated behaviour (code + archived evidence):**
- `_run_rish:88-117` enforces timeouts/nonzero-exit errors; bounded retries in `_read_rotation_setting:136-150`, `ensure_auto_rotate_disabled:178-226`, `x_collection` search/extraction retries (`x_collection.py:512-524,608-619`); lock timeouts fail closed.
- Capture integrity: `capture_screen:29-81` and `capture_ui_hierarchy:340-381` use `rm -f`/`sha256sum` and digest verification; digest mismatch fails closed. `hierarchy_content_signature:894-899` returns `None` for empty XML and `scroll_x_results:931-934` treats unknown signatures as changed; the repeated-screen guard requires non-`None` signature equality.
- Orientation: `ensure_auto_rotate_disabled:178-226` sets and reads back `accelerometer_rotation=0`/`user_rotation=0`, applies `wm user-rotation lock 0`, fails closed after two attempts; `launch_app` enforces before and after launch. Archived `auto_rotate_measurement.json` shows 8/8 stable samples in both X-search and Home scenarios.
- Publishing timeout safety: pre-tap failures `APP_NOT_READY`/`NEXT_HIERARCHY_UNAVAILABLE` fail closed; post-tap timeout → `STATUS_UNCERTAIN`/`PUBLISH_TIMEOUT` with the IN_PROGRESS reservation blocking retries.
- Real-device artifacts: `bounded_collection_run.{json,md}`, `screen_and_match_checks.{json,md}`, `show_more_device_audit.{json,md}`, `auto_rotate_measurement.{json,md}` plus raw X hierarchies/screenshots. All are X-only.

**Limits:**
- A real timeout cut the bounded collection run after screen 1 of a 2-screen budget (`bounded_collection_run.json` shows `screens_inspected: 1`, `search_retries: 1`), so unseen posts can be skipped on the device even though the state machine reports it honestly (not false completion).
- No Meta Business Suite live measurement/identity evidence; orientation is code-verified for MBS via `launch_meta_business_suite` but not measured on that app.
- Final Publish control is OCR-only (no hierarchy enabled/clickable confirmation), unlike Next.
- Android automation tests are mocked; none proves real UI behaviour.

---

## 6. Exact source files and functions inspected

`pipeline_orchestrator.py::main`; `android_control.py::_run_rish`, `capture_screen`, `capture_ui_hierarchy`, `hierarchy_content_signature`, `scroll_x_results`, `ensure_auto_rotate_disabled`, `launch_app`; `x_collection.py::run_collection_session`, `review_collected_candidates`, `_load_json_list`, `_ocr_fallback_records`; `post_detector.py::validate_post_record`, `post_fingerprint`; `research/research_agent.py::classify_source_freshness`, `compact_sources`, `research_topic`; `research/evidence_verifier.py::build_prompt`, `validate_result`, `verify_research_data`; `ai/content_approval.py::check_content_approval`, `requires_evidence_verification`; `ai/content_generator.py::generate_approved_content`, `save_candidates`; `publishing/live_publish_limit.py::reserve_live_publish`, `mark_outcome`, `reconcile_reservation`, `_write_state`, `_limit_lock`; `publishing/publish_manager.py::publish_candidate`, `_should_attempt`, `_atomic_save_candidate`, `is_dry_run`; `publishing/meta_business_suite_publisher.py::publish_candidate`, `_publish_candidate_flow`, `check_eligibility`, `_settle_live_limit`, `_records_lock`, `_write_publishing_records`, `_ensure_publishing_records_file`, `load_publishing_records`, `has_unresolved_attempt`, `identify_screen`, `find_publish_control_candidates`, `identify_publish_control`, `confirm_post_matches_candidate`, `_poll_for_publish_result`, `publish_eligible_candidates`; `publishing/meta_business_suite_android.py::get_package_name`, `launch_meta_business_suite`; `publishing/meta_business_suite_attachment.py::validate_candidate_image`, `find_generated_image_in_picker`, `verify_attachment`; `publishing/meta_business_suite_caption.py::select_caption`; `publishing/path_safety.py::resolve_within`.

Artifacts: `output/audit_2026-11-23/dry_run_part_j.{py,json,md}`, `device_evidence/{bounded_collection_run,auto_rotate_measurement,screen_and_match_checks,show_more_device_audit}.{json,md}`, `output/research/live_meta_business_suite_visual_editor_recon_20261121_021503.json`, `FINAL_X_COLLECTION_AND_SAFETY_REPORT_2026-11-23.md`, `FINAL_READINESS_AUDIT_2026-11-23.md`.

---

## 7. Relevant test names and results

**No tests were executed during this audit** (read-only constraint). Results below are transcribed from the latest verified report and Part J artifacts; they are evidence of local test behaviour, not live readiness.

- Full suite (last verified before this audit): `python3 -m unittest discover -s tests` → `Ran 522 tests … OK`; `compileall` exit 0; `git diff --check` exit 0.
- `tests/test_live_publish_limit.py` (18 tests): `test_concurrent_processes_exactly_one_reservation`, `test_interrupted_holder_reservation_survives`, `test_corrupt_state_fails_closed_and_is_preserved`, `test_failed_outcome_does_not_release_reservation`, `test_uncertain_outcome_blocks`, `test_reconciliation_requires_explicit_confirmation`, `test_write_state_fsyncs_parent_directory`, `test_reconcile_retry_does_not_duplicate_history`, `test_flow_reserves_before_android_and_blocks_second_candidate`, `test_dry_run_publish_manager_does_not_consume_reservation`.
- `tests/test_publishing_records_concurrency.py` (6): `test_concurrent_processes_do_not_lose_updates`, `test_lock_acquisition_is_bounded_and_fails_closed`, `test_corrupt_records_fail_closed_and_are_not_overwritten`, `test_missing_initialized_records_fail_closed`, `test_write_is_atomic_durable_replace`.
- `tests/test_path_containment_security.py` (23): `test_parent_traversal_escape_rejected`, `test_symlink_escape_rejected`, `test_symlinked_directory_escape_rejected`, `test_absolute_path_outside_candidate_dir_rejected`, `test_fifo_instead_of_regular_file_rejected`, `test_symlinked_candidate_dir_itself_rejected`, `test_resolve_failure_becomes_value_error`.
- `tests/test_evidence_and_approval.py`: `test_two_independent_hosts_verified`, `test_same_host_downgraded`, `test_contradictory_evidence_overrides`, `test_strict_requires_completed_verification`, `test_truncated_extraction_is_blocked_even_when_ai_approved`, `test_prompt_carries_dates_and_freshness_rules` (prompt text only).
- `tests/test_meta_business_suite_publisher.py`: `test_next_enabled_status_without_enabled_clickable_is_rejected`, `test_next_hierarchy_unavailable_stops_without_tap`, `test_publish_control_ambiguous_stops`, `test_already_published_no_taps`, `test_reservation_written_before_first_android_launch`, `test_publish_timeout_uncertain`, `test_evidence_incomplete_blocked`, `test_missing_image_blocked`.
- `tests/test_meta_publishing.py`: `test_dry_run_makes_no_real_http_requests`, `test_truncated_candidate_refused_before_any_http_or_reservation`, `test_publishing_disabled_prevents_real_publishing`, `test_tokens_never_appear_in_errors`.
- `tests/test_pipeline_integration.py`: `test_strict_verification_blocks_when_evidence_missing`, `test_candidate_content_and_image_do_not_mix`, `test_default_does_not_publish`, `test_publishing_enabled_env_publishes` (the last two are mocked stage gates).

No test mentioned in this report was weakened or skipped by this audit.

---

## 8. Mocked versus simulated versus real-device evidence

| Class | Evidence | What it proves |
|---|---|---|
| **Real device (archived, not generated in this audit)** | `x_search_hierarchy.xml`, `x_latest_screen.png`, `x_scroll_after.{xml,png}`, `bounded_collection_run.json`, `screen_and_match_checks.json`, `show_more_device_audit.json`, `auto_rotate_measurement.json` | X search→Latest→scroll→hierarchy extraction worked on a real Redmi Note 9S (API 33); orientation stable across X/Home; candidate text/handle matched hierarchy; inline Show more non-tappable. **No MBS screens, no account identity, no Publish tap.** |
| **Simulated / scripted** | `dry_run_part_j.py` `ScriptedX`, archived XML as fixtures | Collection control flow, dedup, rejection, G1 mechanics in isolation; not real UI. |
| **Mocked** | Part J patches (Gemini review, research, publishers raising, `_run_rish` raising); unit tests for Android, HTTP, orchestrator | Boundary isolation, fail-closed branches, no production writes; not live readiness. |
| **Not performed** | Target acceptance: real Publish, real post verification, MBS account/destination confirmation, live 12-stage dry run | This audit did not and will not perform these; they remain unverified. |

---

## 9. Candidate eligibility result — no eligible candidate

Read-only inspection of `output/trends/captured_posts.json` (3 records, hash unchanged):

| Candidate | `ai_review_status` | Evidence | `content_approval` | Content/image | Eligible? |
|---|---|---|---|---|---|
| `cand_c1878fd4aba12fb06604079d8f994fff` (iPhone 18 poll) | `REJECTED` | none | `BLOCKED`, `AI_REVIEW_ONLY`, spam/engagement bait + not approved | absent | **No** |
| `cand_057e2a63a8f792eba52cc041e706b80f` (TracePurge) | `NEEDS_VERIFICATION` | `research_status=COMPLETED_PENDING_VERIFICATION`, `evidence_verification_status=COMPLETED`, `evidence_verdict=INSUFFICIENT_EVIDENCE`, 0 direct confirmations, 1 original-claim, 3 related-not-confirming | `BLOCKED` (advertisement flag) | absent | **No** |
| `cand_6d7c111167166506e028eed2e1d9d383` (ChatGPT health) | `REJECTED` | none | `BLOCKED`, advertisement + not approved | absent | **No** |

All three statuses are unchanged from the baseline; no content was generated, no image associated, no orphaned image touched, no review rerun. A candidate is not eligible merely because it was collected/ranked: none passes approval, research/evidence, content and image gates simultaneously. **The live test cannot proceed yet.**

---

## 10. Remaining blockers and risks

1. **B1 — No eligible candidate.** Nothing can legitimately enter the live pipeline (§9).
2. **B2 — Account/page/destination verification absent** (§5-D). Per the stated rule, publishing must stop.
3. **B3 — Android stage ignores dry-run configuration** (§5-A): `PUBLISHING_DRY_RUN` does not protect the MBS path; needs a runtime gate and tests before any authorization.
4. **B4 — Production image verification unreachable** (`str` vs `Path`, §5-C), plus content-TOCTOU.
5. **B5 — No complete 12-stage dry run** (§5-F); Part J must not be represented as complete.
6. **B6 — Strict evidence verification opt-in and not propagated to publishing**; freshness/BACKGROUND/snippet rules are prompt-only (§5-E).
7. **B7 — Durability/lock inconsistencies** (§5-B): unlocked readers, records writer lacks directory fsync.
8. **B8 — No MBS live evidence**; final Publish control lacks hierarchy enabled/clickable confirmation (§5-G).
9. **B9 — Timeout can skip unseen device posts** (honestly reported, not false completion) (§5-G).
10. **Documentation drift in `FINAL_X_COLLECTION_AND_SAFETY_REPORT_2026-11-23.md`** (reconciled here): says 16 live-limit tests (file has 18), 21 containment tests (file has 23), "full dry run" (partial), "every reader/writer locked" (readers unlocked), "normal verification gates" mandatory (opt-in), §12.2 "0 posts" vs archived `posts_before_wait: 2`, and omits account verification from §17 blockers. None of these overstatements was used as evidence for readiness.
11. **No lint/type gate installed** (`ruff`/`pyright`/`mypy` absent), as previously reported.
12. **Conditional future authorization noted but not exercised:** the user's permission for exactly one controlled post applies only to a later, separate task; nothing in this audit authorizes publishing.

---

## 11. Protected hash verification

Captured **before** any inspection (`output/audit_2026-11-23/live_audit_hashes_initial.txt`) and re-checked after all read-only work:

| File | Expected SHA-256 | Before | After |
|---|---|---|---|
| `output/trends/captured_posts.json` | `c8106449f7175da2ca6e3ffcbe59dcac6539d202eb70460b2247c1f3fd8d0a95` | MATCH | MATCH |
| `output/trends/latest_trends.json` | `a426227b6611ec94bd3086f853dab39012018c3839c310f614a37241717202c9` | MATCH | MATCH |
| `output/publishing/publishing_records.json` | `15727e6d915859b196fcbbb2b67b9dd0ff1cd3ff66ff7d977640dbd97004bf91` | MATCH | MATCH |
| `output/publishing/publishing_records.json.initialized` | `802aabf5559e78825cdb13fe94fdc2255aa902187cbe5157f15102d4e699936a` | MATCH | MATCH |

Publishing records: 27 entries, **27 FAILED / 0 PUBLISHED / 0 IN_PROGRESS / 0 UNCERTAIN**. No `output/publishing/live_publish_reservation.json`. No unexpected changes.

---

## 12. Initial and final Git status

- Initial: branch `main`, HEAD `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e`, `git status --short` = 49 entries, staged = 0 (`output/audit_2026-11-23/live_audit_*` snapshots).
- Final: HEAD unchanged, staged = 0, `git status --short` = 50 entries: the same 49 pre-existing entries plus exactly one new untracked file, `FINAL_LIVE_TEST_READINESS_AUDIT_2026-11-23.md` (this report). The read-only audit snapshots under `output/audit_2026-11-23/` are Git-ignored and do not appear. Nothing staged, committed, pushed, reset, cleaned or stashed.
- Source code, tests, configuration, candidate data and publishing records were not modified.

---

## 13. Final recommendation

**NOT READY FOR LIVE TEST**

Reasons: no genuinely eligible candidate; account/page/destination verification not implemented; Android publishing stage does not honour dry-run configuration; production image verification unreachable; no complete end-to-end dry run; strict evidence verification opt-in and unpropagated; several durability/lock inconsistencies; no Meta Business Suite live evidence. Any future authorization must be a separate, explicit decision after B1–B9 are closed and independently re-verified. This audit stops here; no live test was performed.
