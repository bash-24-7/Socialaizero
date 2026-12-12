# SocialAI Zero — End-to-End Workflow Guide

Complete pipeline walk-through: topic → X → capture → research → Gemini → image → MBS publish. Evidence paths and boundaries. Zero-budget. Android via Shizuku/rish.

## 1. Pipeline entry points

- **Automated (2 runs/day):** `python3 automation_scheduler.py --once` → plan_day → claim_run → run_scheduled_session → run_automated_session → record_run.
- **Manual (dry run):** `python3 x_session.py --dry-run --max-duration 600`.
- **Full pipeline (dry):** `python3 pipeline_orchestrator.py` (publish gated by `dry_run_guard`).

## 2. Stage-by-stage flow

1. **Topic selection:** `topic_discovery.select_topic` (state: `output/trends/topic_discovery_state.json`, `.bak`).
2. **X search:** `android_control.open_x_search` + `select_latest_tab` (hierarchy-verified).
3. **Continuous scan:** `x_collection.run_collection_session` — per-query bounded loop with `screen_analyzer.classify_text` screening; calls `complete_fn` (`automation_runner.default_complete_fn`) for incomplete posts.
4. **Capture:** `full_post_capture.capture_full_post` — expands exact "Show more" via `android_control.expand_x_post_control`, archives originals + hierarchies, verifies overlap and boundaries; `STITCH_VERIFIED` required.
5. **Research:** `research/research_agent.research_topic` + `evidence_verifier` (2 independent CURRENT sources).
6. **Gemini:** `ai/content_generator.generate_approved_content` → `ai/content_writer.save_content` (facebook/instagram files).
7. **Image:** `image/image_generator.generate_image` — tries `_generate_with_base` (old Space), then `generate_image_sd3` (`stabilityai/stable-diffusion-3-medium`).
8. **Association:** `ai/content_generator` updates candidate + manifest (`output/content/<safe_id>/manifest.json`).
9. **MBS:** `publishing/meta_business_suite_publisher` — hierarchy-authoritative identity + account verification.
10. **Publish:** `publish_candidate` with reservation + locks; `_settle_live_limit`.
11. **Recovery:** `automation_scheduler.recover_missed`, `capture_full_post` resume, two-phase topic commit.

## 3. Evidence & state artifacts

- Screenshots/XML: `output/screenshots/`, `output/analysis/hierarchy/`
- Candidates: `output/trends/captured_posts.json`
- Research: `output/research/research_*.json`
- Content: `output/content/`
- Records: `output/publishing/publishing_records.json`, `live_publish_reservation.json`
- Scheduler: `output/analysis/automation_scheduler_state.json`

## 4. Safety boundaries

- Dry-run default; live publish requires `PUBLISHING_ENABLED=true` + `PUBLISHING_DRY_RUN=0` + one-time authorization.
- No publishing during scans; one controlled tap per operation.
