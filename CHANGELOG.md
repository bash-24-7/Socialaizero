# SocialAI Zero — Change Log

All changes are recorded here. Backups are created before every edit.

## 2026-11-20 — Phase 3, tranche 1

- Added `.gitignore` to prevent committing `.env`, backups, and generated outputs.
- Added `requirements.txt` documenting existing dependencies (no packages installed).
- Added `CHANGELOG.md`.
- `research/evidence_verifier.py`: pass date/freshness metadata to the Gemini auditor and add explicit rules so undated/background sources cannot support recent-development claims. (backup: `.backup_phase3_20261120_050551`)
- `x_session.py`: corrected misleading dry-run status lines to reflect actual review/research flags. (backup: `.backup_phase3_20261120_050551`)
- `post_detector.py`: made trailing expansion-control cleanup tolerant of OCR case/spacing while preserving the strict "Show more" only rule ("View more" remains non-expandable). (backup: `.backup_phase3_20261120_050551`)
- Added a stdlib `unittest` suite under `tests/` (no new dependencies).

## 2026-11-20 — Phase 3, tranche 2 (approved)

- Consolidated the two Gemini clients into `ai/gemini_client.py`; `ai/content_writer.py` and `research/research_agent.py` now use it. Model, endpoint, key name, timeout and bounded retries preserved; research keeps temperature 0.3 + `research_system.txt`, content keeps 0.7 + `ai/system_prompt.txt`.
- Added Instagram + YouTube sections to the content format and research-draft format; no video files generated.
- Wired generated IMAGE PROMPT into the existing Hugging Face Space client, with isolated error handling and `image_generation_status` / `generated_image_path` fields.
- `image/image_generator.py` now loads `.env` so an `HF_TOKEN` entry is used when present.
- Aligned Reddit sources to the confirmed niche (technology, science, AI news).
- Archived all 66 backup files into `backups/` (moved, none deleted).
- Backups for this tranche: `.backup_phase3b_20261120_051311`.

## 2026-11-20 — Phase 3, tranche 3 (full-flow handoff fix)

- Fixed the critical X→file handoff: `x_session.run_x_session()` now accepts `save_candidates` (default **False**) and passes `dry_run=not save_candidates` to detection. CLI flags added: `--duration`, `--save-candidates`, `--review`, `--research`, `--expand`.
- Added `post_detector.update_saved_posts()` to atomically merge review/research/verification fields into existing records by `(author, text)` without creating duplicates; `x_session` persists enriched candidates at session end when saving is enabled.
- Added `README.md` documenting the canonical end-to-end flow and safety gates.
- Added a clear bypass warning to the legacy `trend_pipeline.py` Reddit path.
- Tests: 51 passing (including x_session persistence and update-merge tests).
- Backups: `.backup_phase3c_20261120_051833` (x_session), `.backup_phase3c_20261120_052027` (post_detector), `.backup_phase3c_20261120_052106` (trend_pipeline).

## 2026-11-20 — Phase 3, tranche 4

- `research/research_coordinator.py`: `NEEDS_VERIFICATION` candidates are now research-eligible, matching the in-memory X session behavior. The content-approval gate is unchanged and still requires `APPROVED_FOR_RESEARCH` + `VERIFIED_FOR_CONTENT`.
- Added mocked eligibility tests. Tests: 54 passing.
- Backup: `.backup_phase3d_20261120_052252` (research_coordinator).

## 2026-11-20 — Phase 3, tranche 5

- `ai/content_approval.py`: `NEEDS_VERIFICATION` candidates may now generate content **only** when `research_status` and `evidence_verification_status` are completed and `evidence_verdict` is `VERIFIED_FOR_CONTENT`. All other gates remain strict.
- Added approval-gate tests for the conditional path. Tests: 56 passing.
- Backup: `.backup_phase3e_20261120_052422` (content_approval).

## 2026-11-20 — Phase 3, tranche 6 (AI-review default gate)

- Default content approval now trusts the Gemini trend review: `APPROVED_FOR_RESEARCH` and `NEEDS_VERIFICATION` are content-eligible; `REJECTED`, pending, review errors, spam and advertisement flags are blocked. `NEEDS_VERIFICATION` carries a human-review caution note.
- Evidence verification is now opt-in via `--strict-evidence` (or `SOCIALAI_REQUIRE_EVIDENCE_VERIFICATION=1`). Strict mode still requires completed research and `VERIFIED_FOR_CONTENT`.
- `pipeline_orchestrator.py` skips the verification stage by default; strict mode runs it.
- `ai/content_generator.py` no longer requires a research report or verification to build content context. Missing research produces cautious editorial rules instead of a hard failure. AI review flags and optional research are passed into the prompt.
- `ai/content_writer.py`: when research is unavailable, the prompt now asks for a cautious package focused on analysis, context and open questions instead of refusing to write.
- `ai/content_approval.py`: empty post text is always blocked, even when the AI status is approved.
- `x_session.py` skips evidence verification by default, computes approval even when research fails, and adds `--strict-evidence`.
- `research/research_coordinator.py` messages now describe research as grounding rather than a verification blocker. Completed research is stored as `COMPLETED`; legacy `COMPLETED_PENDING_VERIFICATION` values are still accepted.
- Added tests for the default/strict approval paths, research-free context building, pipeline stage selection, and x_session approval when research fails. Tests: 71 passing.
- Backups: `.backup_phase3f_20261120_052754`, `.backup_phase3g_20261120_053003`, `.backup_phase3g_20261120_053047`, `.backup_phase3g_20261120_053056`, `.backup_phase3h_20261120_053157`, `.backup_phase3h_20261120_053220`, `.backup_phase3i_20261120_104106`.

## 2026-11-20 — Phase 3, tranche 7 (live preview dry-run fix)

- `android_control.expand_x_post_and_capture()` now returns before the second screen-stability capture when `dry_run=True`. Preview mode no longer crashes with "Screen changed during verification"; real expansion still requires byte-identical screens before tapping.
- Added regression test `tests/test_android_control_dry_run.py`. Tests: 72 passing.
- Live preview-only X session completed without saving candidates or tapping: 1 screen scanned, 2 posts scored 5/29 (below the 35 threshold), 1 expansion candidate previewed, 0 taps.
- Backup: `.backup_phase3k_20261120_125652` (android_control).

## 2026-11-20 — Phase 3, tranche 8 (continuation + multi-expansion)

- Preview scanning now continues past low-scoring screens and past the `--duration` limit until a qualifying post is found. A 50-screen safety cap prevents endless runs; `--max-screens` changes the cap and `--stop-after-duration` restores the old time-limit stop.
- Live expansion now supports multiple verified `Show more` taps per session. `--expand` remains the explicit opt-in; `--max-expansions` controls the cap (default 3). Already-expanded posts are skipped, each tap re-verifies the exact control and unchanged screen, and the scan continues until a post qualifies.
- Preview mode still never taps; it previews one eligible expansion candidate and continues scanning.
- Updated `README.md` with the continuation, safety-cap and multi-expansion flags.
- Tests: 78 passing.
- Backups: `.backup_phase3m_20261120_130403`, `.backup_phase3n_20261120_130554`, `.backup_phase3p_20261120_131723`, `.backup_phase3q_20261120_132136`, `.backup_phase3r_20261120_133432` (candidate file), `.backup_phase3s_20261120_133454` (changelog).

## 2026-11-20 — Phase 3, tranche 9 (fresh-screen verification fix)

- `post_detector.analyze(..., return_details=True)` now also returns `posts`, the full list of detected posts, not just qualified and expansion-eligible candidates.
- `android_control.expand_x_post_and_capture()` now verifies against all detected posts. A fresh OCR pass can lower a post's score below the expansion threshold while the post and `Show more` button are still visibly unchanged; verification now matches author, ≥72% text similarity, button confidence, and stable coordinates instead of requiring fresh expansion eligibility.
- Added regression coverage in `tests/test_android_control_dry_run.py`. Tests: 79 passing.
- First live expansion attempt refused safely with "found 0" before the fix: no tap, no save, candidate file unchanged. Offline verification against the saved real screenshot now passes with identical button coordinates `(682, 1534)`.
- Backups: `.backup_phase3t_20261120_133646` (post_detector, android_control, test), `.backup_phase3u_20261120_133847` (changelog).

## 2026-11-20 — Phase 3, tranche 10 (OCR preprocessing for colored controls)

- `post_detector.extract_words()` now OCRs a grayscale autocontrast copy of the screenshot while preserving original pixel coordinates. The previous color pass intermittently missed X's blue inline `Show more` control; the processed pass recovers it reliably and is slightly faster.
- Integration check on the saved fresh screenshot: 1 post detected, 1 expansion candidate, button at `(682, 1534)`.
- Tests: 79 passing.
- Backup: `.backup_phase3v_20261120_134107` (post_detector), `.backup_phase3w_20261120_134216` (changelog).

## 2026-11-20 — Phase 3, tranche 11 (stop after live expansion)

- Live expansion now stops after the first verified `Show more` tap, whether or not the expanded post reaches the 35 threshold. The user asked the scan to “find a post”; scrolling forever on low-quality AI/spam posts was the behavior being complained about.
- `x_session.run_x_session()` returns after the first verified expansion when live expansion is enabled. Preview mode remains tap-free and continues scanning.
- `scroll_x_and_capture()` timeouts now stop the session gracefully instead of crashing.
- Live verification run: screen 1, expanded `ChatGPT #@` health post (`34/100`), one verified tap at `(622, 1894)`, “Stopping after live expansion”; no qualifying candidates saved, `captured_posts.json` unchanged.
- Tests: 82 passing.
- Backups: `.backup_phase3z_20261120_140010` (x_session), `.backup_phase3z1_20261120_140215` (README), `.backup_phase3z2_20261120_140225` (CHANGELOG), `.backup_phase3x_20261120_134328` (android_control, test).

## 2026-11-20 — Phase 3, tranche 12 (continue to a qualifying post)

- Based on the latest feedback: after a verified `Show more` tap, the session now checks whether the expanded post is fully visible, re-scores it, and if it is below the 35 threshold, continues scanning and can tap other related AI/Tech posts. It stops only when a post qualifies or the safety cap is reached.
- `x_session.run_x_session()` keeps live expansion enabled up to `--max-expansions`; already-expanded posts are skipped. `scroll_x_and_capture()` timeouts now stop the session gracefully instead of crashing.
- Tests: 82 passing.
- Backups: `.backup_phase4a_20261120_140722` (x_session), `.backup_phase4b_20261120_140926` (README), `.backup_phase4c_20261120_140934` (CHANGELOG), `.backup_phase4a_20261120_140722` (tests).
