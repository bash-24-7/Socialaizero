# Phase 4 — Candidate Render Service

`video.render_service.render_video(candidate, hero_path)` builds a staged Kimi production package, writes one deterministic job under `output/video_jobs/<candidate_id>/`, and returns a `RenderResult`. It does not import publishing code or modify the candidate store.

## Lifecycle

1. Validate the candidate ID and supplied PNG/JPEG hero; write `script.json` and `raw_tweet.json` with durable JSON helpers.
2. Hash the exact inputs, hero, studio build scripts, dimensions, and FPS. Reuse only a report with `status=OK`, the same `input_hash`, and an MP4 whose current SHA-256 matches the report. Render and JSON lock files default to Termux-private storage because shared Android/FUSE storage may not support `flock`; job media remains in `output/video_jobs/`.
3. Acquire the nonblocking `output/video_jobs/render.lock`, then require battery ≥30% or charging, temperature <42°C, ≥3 GiB free storage, ≥1.5 GiB MemAvailable, and no supervisor `workflow_active` state.
4. Hold the Termux wake lock and invoke proot Debian with an argv list and minimal environment. Bind the job, the studio when in bind-mount mode, and an existing configured voice sample. Set 1080×1920, 30 fps, concurrency 1.
5. On timeout or exit, clean the dedicated process group with TERM and, if still present, KILL. Release the wake lock in `finally`.
6. Require H.264, an audio stream, exact dimensions, 25–45 seconds, FPS in {24,30,60}, ≤100 MiB, and `moov` before `mdat`. Record SHA-256, media metadata, timings, TTS engine, fallbacks, and structured step events.

`OK` is newly validated output, `REUSED` is hash-proven idempotent reuse, and `FAILED` has a typed `error_code`. Unexpected operational exceptions also fail closed.

## Exit and retry taxonomy

| Source | Result code | Automatic behavior |
|---|---|---|
| Script/tweet exit 2 | `VIDEO_INPUT_INVALID` | Terminal. |
| TTS exit 3 | `VIDEO_TTS_FAILED` | One retry with configurable backoff, then terminal for that invocation. |
| Render exits 40–42 | `VIDEO_RENDER_FAILED` | No extra wrapper retry; build.sh already retries at 30 fps/concurrency 1. |
| Tool exit 44 | `VIDEO_TOOLCHAIN_UNAVAILABLE` | Terminal. |
| Storage exit 45 | `VIDEO_STORAGE_LOW` | Terminal. |
| Hard timeout | `VIDEO_RENDER_TIMEOUT` | Process-group cleanup; no render retry. |
| Other nonzero exit | `VIDEO_RENDER_EXIT_<code>` | Terminal. |

Thresholds are environment-configurable with the `VIDEO_*` keys in `.env.example`. `render_events.jsonl` contains only candidate ID, step, timing, status, and error codes—no candidate text or secrets.

## One real developer render

On the phone, after USB deployment and with an existing generated candidate:

```bash
cd /sdcard/saz/SocialAI-Zero
PUBLISHING_ENABLED=0 PUBLISHING_DRY_RUN=1 \
  python3 scripts/dev_render_candidate.py <candidate_id>
```

## Real candidate attempt

Candidate `cand_c77325cc680c5bb000b1a38e11fc7a8d` was selected from a private snapshot after verifying that no supervisor process was running. It has captured identity plus content and hero files, but the existing `build_context()` gate rejects it with `Research report binds a different candidate claim.` The wrapper correctly stopped before Gemini or rendering. No MP4 or publication was produced. A follow-up scan of all 7 records found only that one content-and-hero-ready record and zero candidates eligible under the same source checks. Later home-feed candidates are also disqualified: the authoritative discovery contract requires verified topic search and Latest, not Home. The legacy topic-search route uses a URL intent that the current AutoX boundary rejects, so the next discovery work must use real UI hierarchy evidence and preserve query/Latest verification. A valid candidate from that verified workflow is required before claiming real-render acceptance.

The CLI loads `output/trends/captured_posts.json`, uses `generated_image_path` as the hero (or an explicit `--hero` override), prints the `RenderResult` JSON, and never publishes. It exits 0 only for `OK` or `REUSED`. Public settings are process-injected and secrets use the existing private store; it does not load the owner-incompatible shared-storage legacy `.env` on Android/FUSE. If the production store itself is on shared storage, `fcntl.flock` may be unsupported there. With the supervisor stopped, use a private snapshot via `--candidate-store`; never weaken the lock or modify the original store. The real candidate render is separate from the mocked tests and has not been claimed by this documentation.
