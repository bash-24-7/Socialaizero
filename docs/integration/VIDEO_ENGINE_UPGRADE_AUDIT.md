# Video Engine Upgrade — Phase 1 Audit + Phase 2 Evaluation

Date: 2026-12-13 · Scope: audit + evaluation only. **No code changed, nothing
staged/committed for this task yet.** Palette and existing repos are kept
(Laser Arcade Nights stays; vendor engines/tools stay installed).

## Phase 1 — Existing architecture (verified by inspection + live runs)

### Who does what, where

| Stage | Where | Implementation |
|---|---|---|
| Scheduling | Phone (Termux supervisor, detached, dry-run publishing) | `supervisor.py` → `automation_scheduler` (sg/lon/nyc windows) → `production_orchestrator` stages with ledger + policy guards |
| Discovery + collection | Phone → native X app (AutoX + Shizuku `rish`) | `x_collection.run_collection_session`: short provider queries (model names mapped to providers at `build_queries`), verified Latest only, fast-skip no-results, relevance-gated Show-more expansion, Share→Copy-link `post_url` capture at promotion |
| Review / research / evidence | Phone | `trend_reviewer` (retryable `AI_REVIEW_ERROR`) → `research_coordinator` (Gemini-planned short queries; DDG-HTML primary, `ddgs` provider, feed/Bing fallbacks; Pexels-ready) → `evidence_verifier` (≥2 independent CURRENT direct confirmations, fail-closed) |
| Content | Phone | Gemini default (`content_generator`); Kimi opt-in via `kimi_client` (`ask_kimi`). Six-section contract + `VIDEO PROMPT DETAILS` (validator tolerates the extra headings) |
| Submission | Phone → Supabase store | `coordinator` signed envelope (HMAC, idempotency key) → generic S3 SigV4 store (Cloudflare R2 **or** free Supabase Storage, region-aware) |
| Cloud production (Kaggle) | Kaggle kernel (clone of this repo) | Bootstrap: secrets dataset (`/kaggle/input/**/secrets.env`) → clone → pinned engine sync + tool clones + Pocket TTS pip + OpenCode install → backend select: `opencode_worker` if `codespaces/opencode.json` present, else legacy `video.remote.worker` |
| Cloud production (Codespaces) | Codespaces workspace | `launcher.worker_module()` → same two workers; workspace in `codespaces/` (also in this repo now) |
| Creative direction (legacy) | Cloud worker | `creative_director` → `kimi_client.ask_kimi_json` staged brief/storyboard/metadata (`ai/kimi_production_prompt.txt`, Laser Arcade Nights palette) → trusted Remotion scenes (`engines.RemotionEngine`, schema-v3 manifest) |
| Creative direction (agent) | Cloud worker | `opencode_worker` → OpenCode agent `socialai-video-producer` (text-only; writes code with vendor engines + claude-remotion-skill) → manifest/ledger/social gates + ffprobe/QA before upload |
| Images | Phone + render prepare | Cloudflare Workers AI `@cf/black-forest-labs/flux-1-schnell` preserved (`image/image_generator.py`, policy allowlist); Pexels B-roll in `prepare_assets` + remote `AssetCollector` (key plumbing complete, key itself pending user signup) |
| Audio | Render prepare | Pocket TTS (kernel) / Piper / edge-tts fallback (local PASS used edge); narration timing measured, subtitles from word timings |
| Render (local phone) | Phone Termux → proot Debian | `RenderService` (proot argv env passthrough fixed) → `video_studio/scripts/build.sh` → prepare → Remotion render → faststart → QA (`validate_video_file` contact frames) |
| Return to phone | Supabase → phone | `download_completed`: envelope verification, artifact download, ffprobe/full-decode QA, MediaStore registration → `READY_FOR_REVIEW`. **No auto-publish** (MBS/YouTube prep only; `MEDIA_MODE=video` still needs `MBS_VIDEO_UI_VERIFIED`) |

### What is verified working (evidence this week)
- Local phone render **PASSED** end-to-end (36.5s, 1080×1920, QA PASS,
  `output/video_jobs/cand_89665526ae51ec9aafd5ce93b5eb67b5/viral_short.mp4`,
  kept out of git by `.gitignore`).
- Kaggle kernel bootstrap (secrets/clone/installs) **PASSED** repeatedly;
  coordinator submission + Supabase state machine **PASSED**.
- X collection with stored queries collected fresh candidates with
  captured `post_url`s at promotion (Share→Copy-link live-proven).
- Research→evidence produced a `VERIFIED_FOR_CONTENT` candidate
  (PaoAI87, 2 independent confirmations) after the ddgs/relevance fixes.

### Incomplete / unreliable
- **Agent path on NVIDIA**: repeated `UnknownError` (provider queue 503
  on large agent requests) — kernel attempts fail before writing outputs;
  supervisor auto-resubmits after FAILED. Legacy Kimi path is more
  robust (transport: 503 holds 10s and retries in place; 422 surfaces
  upstream detail and stops).
- **Old candidates lack `post_url`** (pre-fix captures) → evidence gate
  blocks them; supervisor now skips gate-blocked candidates per-candidate.
- **Pexels key not yet filled** → B-roll falls back to animated grid.
- **Pocket TTS on phone**: not installed (native deps); edge-tts fallback.
- **Per-query status enum** in collection reports is partial (global
  budget/target flags + exhausted list + error strings).
- `codespaces/vendor/` + `tools/` are runtime-fetched (gitignored);
  kernel clones them per run (minutes of install overhead per job).

## Phase 2 — Repository evaluation (official metadata + READMEs, 2026-12-12)

| Repo | License | Stars | Last push | Runtime needs | Agent story | Verdict |
|---|---|---|---|---|---|---|
| **heygen-com/hyperframes** | Apache-2.0 | 99,064 | 2026-12-12 | Node ≥22.19, FFmpeg, Chrome (auto) | First-class: `hyperframes skills`, CLI `init/preview/render`, deterministic HTML→MP4, catalog blocks (data-chart etc.), Remotion-port examples | **Primary candidate for POC** — needs Node 22+ (Termux node 26 ✓ native; proot node 20.19 ✗ → tarball upgrade like kernel bootstrap) |
| **givemotion/givemotion** | MIT | 531 | 2026-12-12 | Node 20+, FFmpeg, Chrome auto-download (`givemotion install`) | Built for agents: skill install (`npx givemotion skill`), frame-inspection loop (`check`/`snapshot`/`render`), zero npm deps, partial re-render | **POC candidate — runs on proot Node 20 today**; styles proven with Gemini agent (10–45 min per 12s clip, token-heavy) |
| **motion-canvas/motion-canvas** | MIT | 20,915 | 2026-07-02 | Node (lerna/vite monorepo) | Editor-centric, no agent skills | **Defer** — stale vs the other two, no clear reason to install now (per brief §3) |

Existing engines stay (per instruction): pinned `remotion` (vendor +
studio), `animate`, `bang-motion`, `openmontage` (AGPL, isolated),
`vox-explainer`, plus `claude-remotion-skill`, `SeeCode`, `open-lofi`
tools. New engines are **additions** for comparison, selected by
rendered evidence (Phase 3/4 POCs), not by README claims.

## Phases 3–5 — POC renders + engine decision (2026-12-13, actual renders)

Same Andon Labs storyboard (`script.json` scenes/narration, Laser
Arcade Nights palette) rendered three ways on this phone:

| | Legacy Remotion (baseline) | HyperFrames POC | givemotion POC |
|---|---|---|---|
| Runtime | proot Debian, Node 20, Remotion 4.0.483 studio | proot Debian + Node 22.20 tarball, CLI 0.10.39 | proot Debian, Node 22 (also works Node 20), CLI via npx |
| Output | 36.5s, 7.8 MB, QA PASS | 35.0s, 2.1 MB, probe OK | 38.3s (narration-measured), 5.9 MB, probe OK |
| Render time | ~8 min execute | 1m53s (screenshot capture; BeginFrame fallback noted) | 3m21s (5.7 fps capture) |
| Visuals | Rich kinetic scenes, karaoke captions, hero/broll fallbacks | Clean kinetic type; typography-only POC scenes; check warns dead-stretch holds | Word-by-word highlighted captions, cards/bars/counters, camera moves, ducked lofi + narration mixed |
| Gates | schema/ledger/social/QA PASS | `hyperframes check` 0 errors in proot (Android path-safety check blocks native Termux runs) | `givemotion check` 0 errors; snapshot sheet inspected |
| Deps | existing studio | Node ≥22.19, Chrome auto-download | zero npm deps, Node 20+, Chrome auto-download |

**Decision:** integrate **givemotion** as the additional agent engine
(`OPENCODE_ENGINES` + kernel tool clone + agent guidance). It runs on
the kernel's Node 20 today, has the frame-inspection loop our QC needs,
and produced the strongest caption/chart scenes. HyperFrames remains a
documented alternative (proven renderable in proot with Node 22
tarball, but Android path-safety check blocks native Termux runs and
its dead-stretch warnings need authoring care). Motion Canvas deferred
(stale, editor-centric). Legacy Remotion stays the fallback.

Local agent proof (same day): `opencode run --agent
socialai-video-producer --model opencode/muse-ember-1.1-free` in
`codespaces/` produced a complete package in the job workdir
(manifest/ledger/social/subtitles + 11.6 MB MP4, self-QA PASS) using
vendor engines + skill — independent validation of its outputs is
part of Phase 6 integration tests.

## Next phases (not yet implemented)

- **Phase 3:** HyperFrames isolated POC in `/tmp` — Node 22+ (Termux
  native or proot tarball), `npx hyperframes init`, build the Andon
  storyboard (existing `script.json` scenes/narration) as HTML/JS
  composition in Laser Arcade Nights palette, headless render, contact
  sheet + technical QA vs the legacy render.
- **Phase 4:** givemotion isolated POC — `npx givemotion init`, skill
  install into the POC, same brief/storyboard, `check`/`snapshot`
  frame loop, render.
- **Phase 5:** choose primary by rendered comparison (visual quality,
  readability, render time/reliability on this phone + kernel, deps).
- **Phase 6+:** integrate winner into `opencode_worker` engine
  allowlist + codespaces workspace (new engine entry + sync), keep
  legacy Remotion fallback; QC pipeline (contact sheet, PASS/REVISE/
  REJECT) already partially exists in `qa.py`/`validate_video_file` —
  extend with per-scene frame checks from the POCs.

## Safety state

No publishing touched (dry-run everywhere). No credentials printed or
committed. Working tree changes from earlier today remain uncommitted
except where explicitly committed/pushed with user go-ahead.
