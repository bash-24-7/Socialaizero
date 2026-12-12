# Phase 0 — Viral Shorts Integration Audit

Date: 2026-12-08  
Status: PC audit complete; PHONE baseline and manifest comparison pending owner.

Evidence labels: **VERIFIED** = inspected current source or ran a current PC command. **REPORTED** = stated by the owner playbook or existing project documents. **ASSUMED** = unresolved; not used as an implementation basis.

## Repo map

- **VERIFIED:** The workspace is not one Git repository. `SocialAI-Zero/` is a Git worktree; `viral-tech-shorts/viral-tech-shorts/` is a separate non-Git studio; the workspace root is not a Git worktree.
- **VERIFIED:** SocialAI-Zero's relevant depth-three layout:
  - `ai/`: Gemini client, review/content generation, `system_prompt.txt`, content persistence/validation.
  - `android/`, `autox/`: readiness/wake/bridge and AutoX executors.
  - `collectors/`, `research/`, `image/`: discovery, evidence, and Cloudflare images.
  - `publishing/`: MBS attachment/caption/publish, capabilities, reservations, verification, reconciliation.
  - `scripts/`: `secret_exposure_audit.py` plus new Phase 0 `make_manifest.sh`.
  - `tests/`: offline `unittest` suite.
  - Root orchestration: `production_orchestrator.py`, `automation_scheduler.py`, `automation_sessions.py`, `supervisor.py`, `candidate_store.py`.
- **VERIFIED:** The studio is under `viral-tech-shorts/viral-tech-shorts/`: `.opencode/`, `opencode.json`, `package.json`, `src/`, `scripts/`, `public/`, `voice/`, `MASTER_PROMPT.md`, `EDGE_CASES.md`. It is not yet `SocialAI-Zero/video_studio/`.
- **VERIFIED:** `device-artifacts/` and SocialAI-Zero `output/`, `models/`, caches, and dependencies are runtime/evidence collections, not source-of-truth integration inputs.

## Collisions

| Path | Current owner/state | Phase 1 recovery/merge requirement |
|---|---|---|
| `scripts/` | **VERIFIED:** Separate. SocialAI-Zero has `secret_exposure_audit.py`; studio has build/setup scripts. | Move studio scripts to `video_studio/scripts/`; preserve SocialAI-Zero scripts. |
| `package.json` | **VERIFIED:** Both exist separately. SocialAI-Zero's untracked file contains `ecc-universal`; studio's contains Remotion/React/TypeScript. | Keep root dependency; use `video_studio/package.json`; overwrite neither. |
| `opencode.json` | **VERIFIED:** Both exist separately and are untracked. SocialAI-Zero has only its schema; studio has NVIDIA provider/models. | Merge additively; do not invent or replace a default model. |
| `.env.example` | **VERIFIED:** Separate files with different settings; SocialAI-Zero's is untracked. | Append integration keys to the existing example; never copy a real `.env`. |
| `.gitignore` | **VERIFIED:** SocialAI-Zero has a modified tracked file; studio has a separate file. | Append prefixed entries; delete no existing rules. |
| `.opencode/` | **VERIFIED:** Studio only. | Add root agent/skill without changing existing behavior. |
| `src/`, `public/`, `voice/` | **VERIFIED:** Studio only. | Relocate under `video_studio/`. |
| `README.md` | **VERIFIED:** SocialAI-Zero only. | Preserve; update in the later documentation phase. |
| `MASTER_PROMPT.md`, `EDGE_CASES.md` | **VERIFIED:** Studio/workspace copies only. | Move studio copies to `video_studio/docs/`. |
| `build/`, `out/`, `logs/`, `video_studio/` | **VERIFIED:** Absent from SocialAI-Zero. | Create only documented runtime paths; keep them ignored. |

- **VERIFIED:** Git history contains no tracked SocialAI-Zero `package.json`, `opencode.json`, `.env.example`, or `scripts/` files to restore. Those current SocialAI-Zero files are untracked. No evidence shows that studio files overwrote an original SocialAI-Zero file.
- **VERIFIED:** The worktree must be preserved: 28 tracked files have uncommitted diffs (9,332 insertions, 764 deletions), plus many untracked source/docs/tests. No reset, clean, stash, or broad checkout is safe.
- **VERIFIED:** All reviewed shell scripts outside dependencies/generated artifacts had no CRLF. The new manifest is explicitly LF-only.

## Sync model

- **VERIFIED:** SocialAI-Zero is on `main`, has remote name `origin`, and HEAD/baseline is `1ff3ae3749ac71f2e31dfbc2d16e3f66609e9a1e`. Its dirty worktree contains pre-existing work.
- **REPORTED:** `MOVE_MANIFEST.md` records phone canonical storage as `/storage/emulated/0/saz/SocialAI-Zero`, with `~/SocialAI-Zero` as a compatibility symlink. It records shared-storage symlink/permission limitations.
- **REPORTED:** The owner confirmed on 2026-12-08 that USB is the current PC-to-phone transport. `final.md` makes PC code authoritative and phone `saz` the runtime; phone-only files must not be overwritten. Phase 1 documents the additive USB procedure rather than assuming Git pull.
- **VERIFIED:** PC `node_modules/` must not be reused on ARM64 Debian. Phase 1 must ignore it and install dependencies on the phone.

### Manifest commands

**PC (Git Bash, from workspace `saz`):**
```bash
cd SocialAI-Zero
bash scripts/make_manifest.sh > /tmp/saz-pc-manifest.sha256
wc -l /tmp/saz-pc-manifest.sha256
```

**PHONE (Termux, after this file reaches the phone):**
```bash
cd ~/SocialAI-Zero
pwd
readlink -f .
df -h .
bash scripts/make_manifest.sh > /sdcard/Download/saz-phone-manifest.sha256
wc -l /sdcard/Download/saz-phone-manifest.sha256
```

- **VERIFIED:** PC `bash -n scripts/make_manifest.sh` exited 0; final generation produced 352 sorted hashes and exited 0. It includes tracked plus non-ignored worktree source so uncommitted differences remain visible. It excludes `.env`, dependencies/models/output/logs, venvs, caches, voice samples, public audio, and UI evidence.

## Interfaces

### Candidate schema, states, and eligibility

- **VERIFIED:** `candidate_store.py` persists a JSON list at the stage-configured path, canonically `output/trends/captured_posts.json`. `candidate_store_lock()` uses bounded `fcntl.flock`; `_read_candidates_unlocked()` rejects corrupt/non-list/non-object/duplicate-ID data; `mutate_candidates()` supplies locked read-modify-write; `compute_candidate_id(author, text)` derives identity; `candidate_claim_binding(record)` binds the exact claim.
- **VERIFIED:** There is no single closed candidate JSON schema. `production_orchestrator._STAGE_INPUT_FIELDS` defines consumed fields by stage. Identity/source fields are `candidate_id`, `fingerprint`, `post_url`, `author`, `author_handle`, `text`, `title`, `topic`, `source_type`, `publisher_domain`, `candidate_claim_sha256`, `categories`, `matched_terms`, `relevance_score`, `captured_at`, `metrics`, and `audience`.
- **VERIFIED:** Review/research/evidence fields include `ai_review_status`, `ai_review`, `research_report`, `research_report_sha256`, `research_status`, `research_candidate_id`, `research_sources_count`, `evidence_verification`, `evidence_verification_status`, and `evidence_verdict`.
- **VERIFIED:** Capture/provenance fields include `capture_status`, `stitch_status`, `completeness`, `show_more`, `capture_evidence`, and `image_evidence`. Generated fields include `content_approval_status`, `content_approval`, `content_generation_status`, `generated_content_path`, `generated_image_path`, `image_generation_status`, and `content_paths`.
- **VERIFIED:** Orchestrator states are `PENDING`, `RUNNING`, `COMPLETED`, `SKIPPED`, `DEFERRED`, `FAILED`, `BLOCKED`, `INTERRUPTED`, `UNCERTAIN`. Stages are `discover_capture`, then per candidate `ai_review`, `research`, `evidence`, `content_and_image`, `export_media`, `publish`, `verify`.
- **VERIFIED:** Eligibility is gated, not a single status: evidence must yield `VERIFIED_FOR_CONTENT` for verified facts; strategy must pass `is_eligible_for_generation`; content status must be `COMPLETED`; six-section content, provenance, caption quality, image evidence, shared export/index/identity, publication capability, quota, and reconciliation must all pass. Existing statuses must remain backward compatible.

### Content and Gemini

- **VERIFIED:** `production_orchestrator._content_and_image(context)` snapshots the exact candidate, derives strategy with `content_strategy.classify_story()`, builds `engagement_plan()`, checks eligibility, then calls `ai.content_generator.generate_approved_content(require_verification=True, image_generator_fn=ImageBudgetGuard.generate, target_candidate_id=...)`.
- **VERIFIED:** It reloads candidate bytes, calls `ai.content_writer.validate_generated_content()`, checks `content_generation_status == COMPLETED`, checks `generator.content_provenance(record)`, selects with `meta_business_suite_caption.select_caption(record)`, and validates with `caption_quality.validate_final_caption()`.
- **VERIFIED:** Exact six sections in required order: `TREND ANGLE`, `AUDIENCE INTEREST`, `HONEST HOOK`, `FACEBOOK CAPTION`, `5 HASHTAGS`, `IMAGE PROMPT`. Exactly five unique valid hashtags are required.
- **VERIFIED:** `ai.gemini_client.ask_gemini()` uses `gemini-3.5-flash-lite`, 90-second timeout, three attempts, retry statuses 429/500/502/503/504, and 3/6/9-second backoff. `ask_gemini_with_payload()` is the multimodal/shared-payload path. `_resolve_instructions()` accepts `system_instruction` or `system_file`; default prompt is `ai/system_prompt.txt`.
- **VERIFIED:** The shared Gemini client returns raw text and contains no JSON parser/repair function. The reviewed six-section path parses headings, not JSON. Phase 3 must add strict video JSON validation without pretending a shared JSON-repair API already exists.

### Cloudflare image and candidate association

- **VERIFIED:** `image/image_generator.generate_image(prompt, candidate_id=None)` calls `_prepare_directory(candidate_id)` then `generate_image_cloudflare()` as the sole active provider. The model is `@cf/black-forest-labs/flux-1-schnell`; `_cf_credentials()` uses shared secret loading; the request has a 120-second timeout.
- **VERIFIED:** `generate_image_cloudflare()` decodes `result.image` with strict base64 validation, detects bytes with `_detect_image_magic()`, and persists through `save_bytes()`. No alternate provider fallback is used.
- **VERIFIED:** `production_orchestrator._export_media()` requires `image_evidence.image_evidence_gate(record)`, exports via `shared_image_export.export_shared_image()`, indexes via `media_indexer.index_and_verify()`, and verifies identity via `mbs_media_picker.verify_shared_image()` with SHA-256 and dimensions. This validated image is the Phase 1 hero handoff; the studio must not generate a duplicate Cloudflare image.

### Publish preflight, reservation, and reconciliation

- **VERIFIED:** `_publish()` revalidates the locked candidate/store digest, MBS identity/attachment, policy fingerprint, and exact `publisher_mod.build_publication_binding()`. It reserves one `posts` unit before Android interaction and issues a short-lived capability with `publication_capability.issue_capability()`.
- **VERIFIED:** The actual call is `publish_candidate(candidate_id, require_verification=True, attachment_identity=..., publication_capability=..., expected_candidate_store_sha256=...)`. Post-tap failure or `publish_attempted=True` without verified success becomes reconciliation-required and non-retryable. There is no automatic blind resubmission.
- **VERIFIED:** `publishing/live_publish_limit.reserve_live_publish()` creates the durable reservation under a bounded lock. `get_reservation()`, `reservation_path_for()`, and `lock_path_for()` define its state. Only proof-bearing reconciliation releases it; corrupt/unread state fails closed.
- **VERIFIED:** `publishing/publish_reconciliation.classify_final()` yields `RECONCILED`, `PARTIAL`, `UNVERIFIED`, `CONTRADICTED`, `UNRECONCILED`, or `NOT_PUBLISHED`; destination states include `VERIFIED` and `UNKNOWN`. `_verify_publication()` requires final/transaction `RECONCILED` and every destination `VERIFIED`, then calls `live_publish_limit.release_reconciled_reservation()`.
- **VERIFIED:** The combined Meta quota is one `posts` reservation per candidate for `posts_per_day=3`, with external published usage included; Facebook and Instagram do not each consume an additional candidate. YouTube must later use independent per-destination state without increasing this candidate limit.

### MediaStore and MBS AutoX

- **VERIFIED:** `autox/socialai_autox_device_agent.js` inserts into `MediaStore.Images.Media.EXTERNAL_CONTENT_URI` with `RELATIVE_PATH=Pictures/SocialAI-Zero` (no trailing slash), MIME `image/png` or `image/jpeg`, `IS_PENDING=1`, full byte write, then `IS_PENDING=0`. It verifies canonical path, display name, size, MIME, dimensions, relative path, and pending state. It is image-only today.
- **VERIFIED:** `shared_image_export.py` separately validates a private image and exported copy using PIL, records SHA-256/dimensions, and targets `Pictures/SocialAI-Zero`. Do not replace this path with a video assumption in Phase 6a.
- **VERIFIED:** `publishing/autox_mbs_picker.py` defines `AUTOX_PACKAGE=org.autojs.autoxjs.v6`, `MBS_PACKAGE=com.facebook.pages.app`, source `mbs_composer_picker`, command `attach_image`, and a reviewed SHA-256 pin for `autox/socialai_autox_picker.js`. Python remains authoritative for identity, gates, and authorization.
- **VERIFIED:** The AutoX flow includes explicit MBS launch/foreground checks, create-post control discovery, album-dropdown traversal, exact attachment evidence, and hierarchy/screenshot evidence. Text entry uses focused-editable `AccessibilityNodeInfo.ACTION_SET_TEXT` and rereads for verification in `socialai_autox_device_agent.js`; it does not blindly target the first editable field.
- **REPORTED:** Existing docs identify the image album label as `Social-AI-Zero`. Video collection/album and video composer selectors are unverified and must be discovered from real phone evidence in Phase 6, never guessed.

### Supervisor and scheduler

- **VERIFIED:** `supervisor.Supervisor.poll()` selects only triggers satisfying `startup_at < scheduled <= now`, prevents catch-up, acquires `_workflow_lock`, runs `DeviceReadinessGate.prepare()`, obtains `issue_supervisor_claim_authorization()`, then invokes `production_orchestrator.run_scheduled_cycle()` directly in process. It does not launch a subprocess.
- **VERIFIED:** `run_scheduled_cycle()` rechecks reconciliation/scheduler activation, claims one due run through `automation_scheduler.claim_run()`, calls `run_cycle()`, and records completion through `record_run()`.
- **VERIFIED:** `automation_sessions.py` fixes `sg`, `lon`, `nyc` at 09:00 in `Asia/Singapore`, `Europe/London`, and `America/New_York`. `supervisor.py` uses `output/analysis/supervisor.lock` and `supervisor_heartbeat.json`; scheduler/orchestrator state remains under `output/analysis/`.
- **VERIFIED:** Canonical session run IDs are formatted `YYYYMMDD-<session_id>-s1` (for example `20261208-sg-s1`); the legacy fallback planner uses `YYYYMMDD-sN`. Scheduler runs are durable records keyed by `run_id`; planner behavior must remain unchanged. No new scheduler or render timer may be introduced outside the supervisor.

### Configuration, logs, alerts, and YouTube

- **VERIFIED:** `secrets_loader.get_secret()` precedence is process environment, private `~/.config/socialai-zero/secrets.env`, then legacy project `.env` with ownership/mode checks. `load_public_environment()` imports only an allowlist; live authorization is process-only. No `.env` contents were read during this audit.
- **VERIFIED:** Supervisor/orchestrator output is structured JSON with whitelisted/redacted fields, durable state, heartbeat/report files, and CLI JSON. `live_publish_limit` uses `logging.getLogger`. No general `termux-notification` or separate alert mechanism was found in the reviewed orchestration; Phase 8 must not add one without rechecking.
- **VERIFIED:** Tests are under `tests/test_*.py` and documented as offline `python3 -m unittest discover -s tests -v`. Existing docs report historical results, but those are not this Phase 0 baseline.
- **VERIFIED:** SocialAI-Zero has only legacy optional YouTube text parsing/writing in `ai.content_writer.extract_platform_sections()` (`YOUTUBE TITLE`, `YOUTUBE DESCRIPTION`, `YOUTUBE KEYWORDS`). No YouTube UI publisher or `YOUTUBE_ENABLED`/`YT_*` configuration was found. The standalone studio writes `yt_title.txt` but no `yt_description.txt`.

## Baseline tests

- **VERIFIED:** The full suite was **not run** on PC. `python`/`python3` resolve only to a Microsoft Store alias with no interpreter; WSL is unavailable. Node v26.14.0 and npm 11.21.3 exist. Git Bash exists at the Git installation even though `bash` is not on PATH.
- **VERIFIED:** Before Phase 0, the standalone studio's direct local `node node_modules/typescript/bin/tsc --noEmit` returned 0. This is not a SocialAI-Zero regression result or a phone render.
- **REPORTED:** `final.md` quotes 1,893 tests, 4 failures, 1 error, 1 skipped; older `SOCIALAI_ZERO_READINESS_MATRIX.md` quotes 1,828 tests, 1 skipped. Neither is accepted as the current baseline without a real run.

**PHONE — safe offline baseline (no Android/publish actions):**
```bash
cd ~/SocialAI-Zero
PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1 \
python3 -m unittest discover -s tests -p 'test_*.py' -v \
  > /tmp/phase0-tests.log 2>&1
status=$?
tail -n 40 /tmp/phase0-tests.log
printf 'TEST_EXIT=%s\n' "$status"
python3 --version
```
Paste the final summary, exit code, and every failure/error ID. Do not repair pre-existing failures during Phase 0/1.

## Runtime facts

- **REPORTED:** The owner playbook targets a Redmi Note 9S, 6 GB RAM, Android 13, heat-limited. The README reports SocialAI-Zero tested with Termux Python 3.14. The actual phone Python version and active venv require the PHONE block above.
- **VERIFIED:** No active SocialAI-Zero virtual-environment launcher was found in reviewed startup scripts; they invoke `python`/`python3` from Termux PATH. The standalone studio uses `/root/venv` inside Debian, but Phase 1 must make its home configurable.
- **REPORTED:** The owner indicated that a local model process is active; the exact process and its scheduled-session overlap remain unconfirmed. No executable Qwen/GGUF/llama.cpp runtime call was found in the reviewed root pipeline/startup files. `models/` exists but is runtime/ignored. RAM contention must be checked on the phone before rendering.
- **VERIFIED:** SocialAI-Zero writes durable output under `output/`; supervisor logs/heartbeat/state are under `output/analysis/`; boot logs are also there. Studio standalone paths are hard-coded around its own `build/`, `out/`, `/sdcard/Download/raw_tweet.json`, and `/root/viral-tech-shorts`; it has no `JOB_DIR` support yet.

## Risks

1. **VERIFIED:** Standalone setup clones a separate repo and its pipeline invokes OpenCode/NVIDIA. This conflicts with the required existing `saz` layout and Gemini decision; Phase 1 must isolate and make it job-driven, not wire the old pipeline.
2. **VERIFIED:** Standalone `prepare_assets.py` can call Cloudflare again and overwrites sample `src/props.json`; Phase 1 must consume the validated hero and write job-local props/metadata.
3. **VERIFIED:** SocialAI-Zero shared `.gitignore` lacks explicit `node_modules/`, `models/`, and studio runtime prefixes. Add them before relocation/sync.
4. **VERIFIED:** The current dirty worktree and untracked root config make broad moves/commits unsafe. Phase 1 needs path-scoped operations and must never include unrelated existing changes in integration commits.
5. **REPORTED:** Redmi heat/RAM, Android phantom-process limits, Debian Chromium mode, Pocket TTS, real Remotion rendering, video MediaStore behavior, MBS video UI, and YouTube UI are not proven. Later phases must benchmark/discover them; no production claim is justified now.
6. **VERIFIED:** No publication or orchestrator behavior changed in Phase 0. `MEDIA_MODE=image`, YouTube-off defaults, per-destination reservations, and legacy image behavior remain Phase 1+ requirements.

## Questions for the owner

1. **REPORTED:** The owner confirmed USB synchronization on 2026-12-08.
2. Run the PHONE manifest block and paste its path/`df` output plus the manifest (or its SHA-256 and differences). Confirm the phone still uses the compatibility path recorded in `MOVE_MANIFEST.md`.
3. Run the PHONE baseline block and paste the real totals, exit code, and all failing/error test IDs.
4. **REPORTED:** The owner indicated a local model process is active. Confirm its identity and whether it overlaps scheduled sessions; the Redmi Note 9S **6 GB / Android 13** profile remains reported by the playbook.
5. Confirm that Phase 1 may preserve the existing untracked root `package.json`, `opencode.json`, `.env.example`, and `scripts/secret_exposure_audit.py` while adding the studio under `video_studio/` as proposed above.

**Phase 0 acceptance:** PC audit and manifest tool complete. Waiting on owner answers/PHONE evidence; no Phase 1 work has started.



