# Phase 3 — Full Regression Evidence

Date: 2026-12-08. Commands ran on the phone over owner-authorized USB with `PUBLISHING_ENABLED=0`, `PUBLISHING_DRY_RUN=1`, and `PYTHONDONTWRITEBYTECODE=1`. No live Gemini, rendering, Android UI, or publishing action was performed.

## Result

| Suite | Total | Failures | Errors | Skipped | Seconds |
|---|---:|---:|---:|---:|---:|
| Current tree excluding the 14 new adapter tests | 2,255 | 4 | 23 | 1 | 370.235 |
| Full suite including the adapter | 2,269 | 4 | 23 | 1 | 285.395 |
| Difference | +14 | +0 | +0 | +0 | — |

**VERIFIED:** All 27 failure/error IDs are identical between runs. The 14 adapter tests previously passed independently in 0.030 seconds. Phase 3 therefore adds 14 passing tests and no new regression. The existing failures remain unchanged and were not repaired.

The baseline was obtained by filtering only `test_video_content_adapter` from discovery; no checkout, reset, stash, or source rollback occurred. An initial custom-runner attempt with an incorrect Python import path was discarded. The accepted run explicitly added the project working directory to `sys.path` and reported `DISCOVERED_BASELINE_TESTS=2255`.

## Phase 4 regression update

| Suite | Total | Failures | Errors | Skipped | Seconds |
|---|---:|---:|---:|---:|---:|
| Phase 3 full-suite baseline | 2,269 | 4 | 23 | 1 | 285.395 |
| Phase 4 final full suite | 2,282 | 4 | 23 | 1 | 325.942 |
| Phase 4 hardened final suite, including input compatibility | 2,286 | 4 | 23 | 1 | 278.027 |
| Difference | +17 | +0 | +0 | +0 | — |

**VERIFIED:** The final Phase 4 suite has exactly the same 27 failure/error IDs listed below. The 31 targeted adapter/render/input tests passed, and Python compilation exited 0. The +17 difference is 12 render-service tests, one legacy digest test, and four guarded-input compatibility tests. No pre-existing failure was repaired.

A real candidate render was attempted with publishing disabled. It stopped before Gemini or rendering because the candidate's research report binds a different candidate claim. Owner-approved fresh discovery produced only Gemini-rejected candidates and respected the daily generation limit. No MP4 or publication was produced; this is a source-eligibility blocker, not a regression failure.

## Kimi production regression update

| Suite | Total | Failures | Errors | Skipped | Seconds |
|---|---:|---:|---:|---:|---:|
| Previous hardened baseline | 2,286 | 4 | 23 | 1 | 278.027 |
| Kimi staged production final | 2,300 | 4 | 23 | 1 | 281.671 |
| Full media QA final | 2,306 | 4 | 23 | 1 | 311.038 |
| Difference | +20 | +0 | +0 | +0 | — |

**VERIFIED:** The final suite has exactly the same 27 failure/error IDs listed below. The +20 tests cover Kimi provider behavior, staged editorial/storyboard/metadata generation, canonical writer behavior, import order, and six full media QA tests. An initial circular-import run and a provider-mock mismatch run were corrected and are not used as baselines. No live Kimi call was made; tests forced a closed localhost endpoint.

**VERIFIED END-TO-END:** The sanitized `verified_sample` rendered in 492 seconds and passed every QA check: 37.76 seconds, 1080x1920, 30 fps, H.264, audible AAC, full decode, faststart, no black/frozen frames, synchronized voice scenes, valid storyboard, extracted start/middle/end frames, and correct candidate identity. See `docs/integration/VALIDATION_REPORT.md` and `quality_report.json`.

The writer/provider mock migration remains uncommitted with the larger pre-existing `ai/content_writer.py` rewrite to avoid mixing unrelated changes into integration commits. Current working-tree regression introduces no new failures.

## Exact pre-existing failure/error IDs

```text
ERROR: test_e2e_dry_run (unittest.loader._FailedTest.test_e2e_dry_run)
ERROR: test_full_automation_e2e (unittest.loader._FailedTest.test_full_automation_e2e)
ERROR: test_generate_image_sd3_saves_valid_image (test_image_sd3_provider.SD3ProviderTests.test_generate_image_sd3_saves_valid_image)
ERROR: test_sd3_post_payload_and_event_url (test_image_sd3_provider.SD3ProviderTests.test_sd3_post_payload_and_event_url)
ERROR: test_legacy_graph_quarantine (unittest.loader._FailedTest.test_legacy_graph_quarantine)
ERROR: test_dry_run_publish_manager_does_not_consume_reservation (test_live_publish_limit.PublisherBoundaryIntegrationTests.test_dry_run_publish_manager_does_not_consume_reservation)
ERROR: test_meta_publishing (unittest.loader._FailedTest.test_meta_publishing)
ERROR: test_exact_run_id_targeted (test_phase6_device_readiness.RunIdPropagationTests.test_exact_run_id_targeted)
ERROR: test_no_catchup_trigger_older_than_startup (test_phase6_device_readiness.RunIdPropagationTests.test_no_catchup_trigger_older_than_startup)
ERROR: test_default_does_not_publish (test_pipeline_integration.PublishingStageGateTests.test_default_does_not_publish)
ERROR: test_explicit_publish_enabled_true_does_not_enable_publication (test_pipeline_integration.PublishingStageGateTests.test_explicit_publish_enabled_true_does_not_enable_publication)
ERROR: test_live_environment_does_not_enable_manual_publication (test_pipeline_integration.PublishingStageGateTests.test_live_environment_does_not_enable_manual_publication)
ERROR: test_pipeline_orchestrator_safety (unittest.loader._FailedTest.test_pipeline_orchestrator_safety)
ERROR: test_post_scoped_image_evidence (unittest.loader._FailedTest.test_post_scoped_image_evidence)
ERROR: test_blocked_scheduled_cycle_reports_reservation_without_activation (test_production_integration_lifecycle.SchedulerGateReportingTests.test_blocked_scheduled_cycle_reports_reservation_without_activation)
ERROR: test_no_active_reservation_with_release_event_reports_released (test_production_integration_lifecycle.SchedulerGateReportingTests.test_no_active_reservation_with_release_event_reports_released)
ERROR: test_scheduler_cycle_requires_reconciliation_gate (test_production_orchestrator.PublicationVerificationTests.test_scheduler_cycle_requires_reconciliation_gate)
ERROR: test_blocked_cycle_is_recorded_as_failed (test_production_orchestrator.SchedulerFailureReportingTests.test_blocked_cycle_is_recorded_as_failed)
ERROR: test_scheduled_cycle_claims_once_and_records_result (test_production_orchestrator.SchedulerIntegrationTests.test_scheduled_cycle_claims_once_and_records_result)
ERROR: test_scheduled_cycle_finished_at_is_captured_after_cycle_finishes (test_production_orchestrator.SchedulerIntegrationTests.test_scheduled_cycle_finished_at_is_captured_after_cycle_finishes)
ERROR: test_publishing_capture_gates (unittest.loader._FailedTest.test_publishing_capture_gates)
ERROR: test_submit_async_anonymous_with_required_fields (test_stable_horde_provider.HordeSubmitTests.test_submit_async_anonymous_with_required_fields)
ERROR: test_scheduled_cycle_can_target_one_specific_run (test_supervisor.RunIdTargetingTests.test_scheduled_cycle_can_target_one_specific_run)
FAIL: test_context_includes_engagement_plan (test_distributed_engagement.EngagementGuidanceWiringTests.test_context_includes_engagement_plan)
FAIL: test_repeated_run_does_not_regenerate_completed_work (test_pipeline_integration.PipelineIntegrationTests.test_repeated_run_does_not_regenerate_completed_work)
FAIL: test_content_and_image_connects_existing_gates_in_order (test_production_integration_lifecycle.ContentAndImageIntegrationTests.test_content_and_image_connects_existing_gates_in_order)
FAIL: test_static_orchestrator_preflight_passes_without_device_evidence (test_production_orchestrator.OfflinePreflightTests.test_static_orchestrator_preflight_passes_without_device_evidence)
```
