# Viral Shorts Integration — Progress

## 2026-12-08 — Phase 0 / Audit

- **Status:** Phase 0 approved by the owner on 2026-12-08; USB confirmed as the current sync transport. PHONE baseline and manifest comparison remain pending.
- **Completed:** Mapped separate SocialAI-Zero/studio layouts; inspected collisions and Git state; documented real orchestration, generation, media, publishing, scheduler, and configuration interfaces; added deterministic source manifest tool.
- **PC evidence:** Manifest `bash -n` passed; final manifest generation exited 0 with 352 hashes; shell script is LF-only. No CRLF found in the reviewed shell scripts. Studio TypeScript previously passed direct local `tsc --noEmit` before Phase 0.
- **Not run:** Full Python baseline (no working PC Python interpreter), phone filesystem/sync inspection, phone tests, rendering, Android actions, and publishing.
- **Files touched:** `docs/integration/AUDIT.md`, `docs/integration/PROGRESS.md`, `scripts/make_manifest.sh`.
- **Next step:** Phase 1 isolation on `feature/viral-shorts-integration`; owner supplies PHONE manifest/test results when available.
- **Safety:** No phone commands executed by the agent; no live publishing; no reset, clean, stash, push, or overwrite of pre-existing work.

## 2026-12-08 — Phase 1 / Isolate, relocate, and make sync safe

- **Status:** PC implementation complete; PHONE baseline/regression and real render remain pending. Phase 2 has not started.
- **Completed:** Created `feature/viral-shorts-integration`; preserved unrelated work; relocated the studio to `video_studio/`; merged OpenCode/env/ignore settings additively; added LF rules; implemented `JOB_DIR`, supplied-hero reuse, job-local YouTube metadata, faststart export, render reports, path-aware Debian setup, and additive USB sync.
- **PC evidence:** `npm install --ignore-scripts` completed inside `video_studio/`; `npm run typecheck` passed twice; all studio shell scripts passed Git Bash `bash -n`; `redmi_usb.ps1` passed PowerShell parsing; OpenCode JSON parsed; LF checks passed. No existing shell script had CRLF. npm reports 8 high-severity dependency advisories; no force upgrade was applied.
- **Not run:** Full Python suite and studio Python self-test (no PC interpreter), phone setup/tests, rendering, Android actions, and publishing. Phase 0 PHONE baseline was not supplied, so regression equality cannot yet be claimed.
- **Files touched:** `.env.example`, `.gitattributes`, `.gitignore`, `.opencode/`, `opencode.json`, `video_studio/`, `docs/integration/LAYOUT.md`, `docs/integration/SYNC.md`, and this progress file. Original SocialAI orchestration/publishing code was not changed.
- **Next step:** Owner performs USB deployment and PHONE checks from `SYNC.md`, supplies baseline/current test totals and manifest results, then decides whether to approve Phase 1.
- **Safety:** No phone/ADB command, render, push, reset, clean, stash, orchestrator wiring, or publication was executed.


## 2026-12-08 — Phase 2 / Phone toolchain proof tools

- **Status:** Complete on the real phone. Full 25-second render passed in 309 seconds with 583.9 MiB peak RSS at 1080x1920/30 fps. Phase 3 may proceed; no quality reduction is needed.
- **Completed:** Added offline still/4-second/full-sample benchmark, isolated silent assets, 30 fps/concurrency-1 defaults, single-render lock, disk/RAM checks, GNU time metrics, Termux battery/wake-lock wrapper, Markdown report generation, phantom-process documentation and rollback, and USB/setup/run instructions.
- **PC evidence:** All shell scripts pass `bash -n`; TypeScript passes after adding the verified `Config.setPublicDir` hook; USB PowerShell parsing passes; installed Remotion CLI source contains the frame flags used; new files are LF-only. No output artifacts or Remotion processes remain from the CLI probe.
- **PHONE evidence:** Node 20.19.2, Python 3.13.5, Chromium 156, Remotion 4.0.483. Still: 27 s/670.5 MiB; 4-second slice: 71 s/563.9 MiB; full 25-second render: 309 s/583.9 MiB. All exited 0. ffprobe: H.264, 1080x1920, 30 fps, AAC, 25.045333 s. Battery 100%→99%, 32.1→34.2 C. Keep full resolution, 30 fps, concurrency 1.
- **Files touched:** `video_studio/scripts/smoke_test.sh`, `smoke_test_termux.sh`, `benchmark_report.py`, `termux_setup.sh`, `redmi_usb.ps1`, `video_studio/remotion.config.ts`, `docs/integration/ANDROID_PREREQS.md`, `RENDER_BENCHMARK.md`, and this progress file.
- **Next step:** Phase 3 content adapter using the verified full-resolution 30-fps baseline.
- **Safety:** No orchestrator changes, scheduler changes, rendering automation, publishing, push, reset, clean, stash, or phone command execution.

## 2026-12-08 — Phase 3 / Candidate-to-video content adapter

- **Status:** Complete. Full PHONE regression comparison proves 14 added passing tests and no new failures. No live Gemini call was made.
- **Completed:** Added `video/` package, captured-field mapping, six-section preflight, existing `build_context`/`ask_gemini` reuse, strict JSON parsing, deterministic validation, at most two repairs, and typed `VIDEO_SCRIPT_INVALID` failure. Prompt: `ai/video_script_prompt.txt`.
- **Tests added:** `tests/test_video_content_adapter.py` with 14 offline test methods and 25 violation subcases, sanitized production-shaped candidate fixtures, numeric normalization, no-number behavior, repair success/failure, and six-section fail-closed coverage. No network/render/Android calls.
- **PC evidence:** Static file review and `git diff --check`; no PC Python interpreter is available, so Python execution used the proven phone runtime over owner-authorized USB.
- **PHONE evidence:** Baseline without adapter: 2,255 tests, 4 failures, 23 errors, 1 skipped in 370.235 s. Full suite: 2,269 tests, 4 failures, 23 errors, 1 skipped in 285.395 s. All 27 failure/error IDs are identical; see `docs/integration/REGRESSION.md`. Existing failures were preserved, not repaired.
- **Files touched:** `video/__init__.py`, `video/content_adapter.py`, `ai/video_script_prompt.txt`, `.opencode/skills/viral-motion-video/SKILL.md`, `tests/test_video_content_adapter.py`, `docs/integration/REGRESSION.md`, and this progress file. Legacy six-section validation and orchestration were not modified.
- **Next step:** Phase 4 render service wrapper using the proven full-resolution 30-fps/concurrency-1 settings.
- **Safety:** No candidate store writes, orchestrator wiring, live network generation, rendering, publishing, push, reset, clean, or stash. Offline regression commands ran over owner-authorized USB.


## 2026-12-08 — Phase 4 / Render service wrapper

- **Status:** Wrapper and full regression complete; 27/27 targeted PHONE tests pass. Real candidate rendering remains blocked by a verified research/claim mismatch, not by a wrapper or regression failure.
- **Completed:** Added deterministic jobs, exact input/MP4 hashes, idempotent reuse, all preflight gates, private-storage render/JSON locks, AutoX heartbeat check, filtered proot environment, Debian ffprobe, wake lock, process-group TERM/KILL cleanup, exit taxonomy, one TTS retry, full ffprobe/faststart validation, structured events, legacy in-memory digest backfill, and `scripts/dev_render_candidate.py`.
- **PHONE evidence:** Adapter and render tests: 27 tests, OK in 1.274 s; compilation exited 0. Four guarded-input compatibility tests also pass. Final full suite: 2,286 tests in 278.027 s with 4 failures, 23 errors, and 1 skipped. All 27 failure/error IDs are identical to the 2,269-test Phase 3 baseline; the +17 new tests introduced no regression.
- **Real-render blocker:** Candidate `cand_c77325cc680c5bb000b1a38e11fc7a8d` has valid content/hero files and captured identity, but `build_context()` reports `Research report binds a different candidate claim.` A complete scan found 7 records, 1 content-and-hero-ready record, and 0 eligible candidates. The wrapper fails closed before Gemini or rendering. Owner-approved fresh generation used a Termux-private workspace and private secret store without modifying the production store. Subsequent home-feed candidates were rejected by Gemini, but **those candidates are also disqualified from this integration because the authoritative workflow requires verified topic search followed by Latest; Home is not an acceptable search-result substitute.** The legacy topic-search route uses a URL intent that the current AutoX boundary rejects, so discovery must be repaired through real UI hierarchy evidence rather than another home-feed fallback. The guarded input parser fix and its tests pass but remain uncommitted to avoid including a large unrelated pre-existing rewrite. No MP4 was produced or published.
- **Files touched:** `video/render_service.py`, `video/content_adapter.py`, `video/__init__.py`, `scripts/dev_render_candidate.py`, `tests/test_video_render_service.py`, `tests/test_video_content_adapter.py`, `secrets_loader.py`, `.env.example`, `docs/integration/RENDER_SERVICE.md`, and this progress file. No orchestration or publishing code was changed.
- **Next step:** Restore and verify the X topic-search workflow: intended query, visible search-state verification, Latest selected and verified, then bounded capture. Apply the mandatory source/claim/freshness/editorial release boundary in `docs/integration/VERIFICATION.md`; no Home-feed candidate or unverified claim may reach Gemini. After a valid candidate exists, run the developer CLI and inspect its MP4/report.
- **Safety:** Unit tests use fakes. Real attempts made no publish/UI action and did not modify the candidate store or research. No successful live Gemini call, MP4 output, push, reset, clean, or stash occurred.


## 2026-12-09 — Kimi editorial and video production

- **Status:** Version-2 staged production, full regression, and a real synthetic end-to-end render pass. Live provider/candidate validation and verified X discovery remain pending.
- **Architecture:** `docs/integration/PRODUCTION.md`. Kimi is now the primary creative backend for the canonical six-section writer and staged video production. Verification remains independent. Defaults are Moonshot `kimi-k3.1-pro`, 25-45 seconds (target 35), and 5-8 relevant hashtags.
- **Completed:** Added bounded OpenAI-compatible Kimi client, editorial brief, storyboard, metadata stages with independent repairs, version-2 validation, exact scene/frame continuity, original writer backend migration, and storyboard-aware render timing. Legacy `gemini_fn` remains an explicit compatibility path only.
- **PHONE evidence:** 41 targeted tests passed in 1.666 s, including import-order, provider payload/retry behavior, staged repairs, scene gaps/durations, metadata failures, hashtags, candidate compatibility, and canonical writer backend. Final full suite: 2,306 tests in 311.038 s with 4 failures, 23 errors, and 1 skipped; all 27 failure/error IDs are identical to the hardened baseline. The writer/provider mock migration remains uncommitted with the larger pre-existing writer rewrite. No live Kimi request was made.
- **Files touched:** `video/kimi_client.py`, `video/production_adapter.py`, `video/content_adapter.py`, `video/render_service.py`, `ai/content_writer.py`, `ai/kimi_production_prompt.txt`, `.opencode/skills/viral-motion-video/SKILL.md`, related tests/config/docs.
- **Next step:** Owner adds a direct Moonshot/Kimi credential to the existing private secret store, then run the read-only model availability check. Full regression is complete; a source-valid candidate is still required before production rendering.
- **End-to-end evidence:** `verified_sample` rendered successfully in 492 s: 37.76 s, 1080x1920, 30 fps, H.264, audible AAC, edge TTS. Full decode, faststart, no black/frozen frames, frame extraction, all scene sync, storyboard, and candidate identity passed. Reports: `docs/integration/VALIDATION_REPORT.md` and `quality_report.json`.
- **Safety:** Offline mocks and the sanitized synthetic fixture were used. No live Kimi call, discovery change, candidate-store write, or publishing occurred. The actual sample MP4 was rendered inside proot Debian.

## 2026-12-10 — Guided MBS and YouTube video-flow evidence

- **Status:** Submission-free evidence tooling complete; real owner-guided MBS/YouTube captures and upload automation remain pending.
- **Completed:** Added a guided recorder for MBS, YouTube, and YouTube Studio. It uses only package inspection, app launch, hierarchy capture, and screenshot capture. Every step verifies foreground identity, writes XML/PNG evidence immediately, records SHA-256/size, prevents session overwrite, and persists ABORTED or REVIEW_REQUIRED outcomes. Added owner instructions and five hermetic tests.
- **PC evidence:** The combined recorder, MediaStore, and remote-publishing run passed 9 tests in 0.152 s. CLI help and direct compilation of all three Python files passed in an isolated Python 3.12 runtime. `git diff --check` reported no errors.
- **PHONE evidence:** The four new source/documentation files were deployed over the existing USB route. MBS and regular YouTube are installed; YouTube Studio remains absent. The attempted Termux test launch produced no result file because no shell command was accepted, so no phone test result is claimed. No evidence recorder or publishing action ran.
- **Next step:** Owner follows `docs/integration/UI_EVIDENCE.md`, installs Studio through a trusted source if choosing that app, runs the guided flows without final submission, and supplies the complete manifest directories for selector-specific implementation.
- **Files touched:** `video/ui_evidence.py`, `scripts/dev_guided_ui_evidence.py`, `tests/test_guided_ui_evidence.py`, `docs/integration/UI_EVIDENCE.md`, `docs/integration/YOUTUBE_PUBLISHING.md`, and this progress file.
- **Safety:** No MBS/YouTube navigation, text entry, Publish, Share, Upload, live API request, git push, reset, clean, stash, credential access, or protected runtime-state modification occurred. USB deployment copied only the four explicitly listed new files available at that time.

## 2026-12-10 — Codespaces-only OpenCode video generation

- **Status:** Separated backend implementation complete; live Codespaces/OpenCode setup and real video generation remain pending. Phone collection/evidence and publishing preparation contracts are preserved.
- **Completed:** New evidence-only phone submissions require no completed phone content and load no phone creative key. OpenCode mode defers phone content/image/publish stages after evidence. Added a dedicated `codespaces/` OpenCode workspace, full-SHA pins for Remotion/Animate/Bang Motion/OpenMontage/Vox Explainer, safe repository synchronization, a new complete-package worker, bounded argv execution, identity/social/rights/media QA, heartbeat locking, and legacy rollback.
- **PC evidence:** 38 compatible tests passed in 1.735 s, including evidence-only candidates without phone content, multi-engine manifests, complete artifact packaging, idempotent completion, repository pins, and legacy protocols. Seven Python files compiled, two OpenCode JSON files parsed, and both reviewed shell scripts passed `bash -n`.
- **Compatibility limits:** The older two-worker mock integration tests fail before production because an unconfigured Mock is used as a numeric call count. Broader orchestrator/secret tests are not reliable on this Windows PC because the project requires Android/Linux `getuid`, `fchmod`, `O_DIRECTORY`, and Unix mode semantics. No regression is claimed from those environment-incompatible runs.
- **Not run:** No live OpenCode call, Codespaces creation, third-party repository installation, real render, R2 upload, phone download, MBS action, YouTube Studio action, or publication occurred.
- **Next step:** Push the approved branch, configure Codespaces encrypted NVIDIA/JOB_SIGNING/R2 secrets, run the devcontainer/repository setup, execute one sanitized evidence-only job, and inspect the returned MP4/package on the phone before enabling production.
- **Files touched:** `codespaces/`, `video/remote/opencode_worker.py`, `coordinator.py`, `launcher.py`, `production_schema.py`, `production_orchestrator.py`, `secrets_loader.py`, `.devcontainer/`, `.env.example`, `.gitignore`, remote-production docs, and focused tests.
- **Safety:** Existing signed envelopes, R2 artifacts, phone checksum/full-video QA, MediaStore, MBS/YouTube preparation, account identity, reservation, and reconciliation interfaces remain intact. No git push, reset, clean, stash, credential read, phone UI action, or publication occurred.

## 2026-12-10 — Standalone video-production repository

- **Repository:** Created and pushed the private `bash-24-7/socialai-video-production` repository on `main` at `https://github.com/bash-24-7/socialai-video-production` with initial commit `869133f`.
- **Standalone validation:** 15 Python tests passed in 0.585 s; TypeScript type checking and all reviewed shell syntax checks passed. A credential-pattern scan passed. Phone-only scripts/docs and generated/runtime files were excluded. GitHub Actions CI was added.
- **Integration:** The phone example configuration now targets `bash-24-7/socialai-video-production`, branch `main`, and `/workspaces/socialai-video-production`. Direct Moonshot is the default OpenCode provider (`KIMI_API_KEY`, `KIMI_BASE_URL=https://api.moonshot.ai/v1`, `OPENCODE_MODEL=moonshot/kimi-k3.1-pro`).
- **Blocker:** Codespace creation requires the missing `codespace` OAuth scope. Repository creation/push succeeded, but the Codespace and its live setup have not been created or verified.
- **Next step:** Owner grants `read:org,codespace`, creates the Codespace, adds Kimi/JOB_SIGNING/R2 secrets manually, and runs the documented offline checks before enabling the three-stage pipeline.
