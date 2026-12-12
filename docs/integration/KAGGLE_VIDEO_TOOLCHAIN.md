# Kaggle video toolchain (tech/AI news)

The Kaggle kernel is the full video studio. The phone only discovers,
verifies evidence, writes Gemini content, signs the job, and receives the
finished package back through R2.

```
Phone (Gemini analysis + captions + VIDEO PROMPT DETAILS)
  -> coordinator.build_phone_video_content (VIDEO_DIRECTION appended)
  -> KaggleController (Bearer KGAT access token, REST kernels/push)
  -> Kaggle kernel bootstrap (this repo: video/remote/kaggle.py)
       -> OpenCode + Kimi 3.1 Pro via NVIDIA (preferred)
          or legacy Kimi worker + trusted Remotion (fallback)
       -> pinned engines + extra tool clones + Pocket TTS voice
  -> R2 artifacts -> phone checksum/full QA -> READY_FOR_REVIEW
```

## Kaggle account / kernel setup (once, in the Kaggle UI)

1. Kaggle account with a verified phone (required for API tokens/kernel
   limits), `VIDEO_REMOTE_BACKEND=kaggle` phone-side, phone access token
   at `~/.kaggle/access_token` (see `scripts/kaggle_video.py check`).
2. Kernel must have **Internet on** (bootstrap installs and clones at
   every run; CPU is enough - Remotion/Chromium rendering and Pocket TTS
   are CPU workloads, no GPU needed).
3. Deliver the **kernel secrets** below. Kaggle UI secrets are stored
   account-level and must be attached per kernel in the Notebook Editor;
   kernels pushed via the API (every job here) do **not** carry them and
   the push API has no field to attach secret labels (Kaggle issue
   #582, still open). The working channel is a **private dataset**:
   create `annialisa/socialai-secrets` (visibility: private) containing
   one file `secrets.env` with `KEY=value` lines for every name below,
   and set phone-side `KAGGLE_SECRETS_DATASET=annialisa/socialai-secrets`.
   The controller then puts it in kernel metadata `dataset_sources` and
   the bootstrap reads `/kaggle/input/socialai-secrets/secrets.env` as a
   fallback (UI secrets, if ever attached manually, win). Never make
   that dataset public, and keep its values identical to the phone
   secrets where names overlap (`JOB_SIGNING_KEY`, `R2_*`):

   | Secret | Purpose |
   |---|---|
   | `NVIDIA_API_KEY` | Preferred. Kimi 3.1 Pro via NVIDIA NIM (`moonshotai/kimi-k3.1-pro`); bootstrap defaults `KIMI_BASE_URL=https://integrate.api.nvidia.com/v1`, `KIMI_MODEL=moonshotai/kimi-k3.1-pro` |
   | `KIMI_API_KEY` or `MOONSHOT_API_KEY` | Alternative direct-Moonshot path |
   | `KIMI_BASE_URL`, `KIMI_MODEL` | Optional overrides |
   | `OPENCODE_MODEL` | Optional OpenCode model override (default `nvidia/moonshotai/kimi-k3.1-pro` with NVIDIA key, else `moonshot/kimi-k3.1-pro`) |
   | `GH_TOKEN` | Optional now: the kernel clones public `bash-24-7/Socialaizero` (no token needed). If kept, scope it to Socialaizero Contents read-only |
   | `PEXELS_API_KEY` | Free royalty-free stock video (pexels.com/api signup, no card). Enables relevant portrait B-roll downloads in prepare/asset collection; without it renders fall back to animated grid. Same key also goes in phone secrets for local renders |
   | `JOB_SIGNING_KEY`, `R2_*` | Signed job envelope + artifact upload (must match phone secrets). `R2_*` is any S3-compatible store: Cloudflare R2 (free tier needs a payment method on file to activate), or free no-card Supabase Storage (`R2_ENDPOINT=https://<ref>.storage.supabase.co/storage/v1/s3`, `R2_REGION=<project-region>`; free limits 1 GB storage, 50 MB max file, project pauses after 1 week idle) |

## What the kernel installs per job (fail-soft)

Core clone failure is fatal (existing behavior); everything below is
best-effort so one dead install never kills a renderable job:

1. Node 20 tarball if missing, Remotion studio `npm install` +
   `remotion browser ensure`.
2. Pinned specialist engines via `codespaces/scripts/sync_repositories.py`
   + `repositories.lock.json` **when present in the clone** (full-SHA
   verified): `remotion-dev/remotion`, `cth9191/animate`,
   `bangtutorial/bang-motion`, `OpenMontageInc/OpenMontage` (AGPL-3.0 -
   keep isolated, owner license review), `CK42BB/vox-explainer-skill`.
   The kernel clones public `bash-24-7/Socialaizero` by default; until a
   `codespaces/` workspace exists there this step is skipped and the
   legacy Remotion worker below renders the video.
3. Extra toolchain clones into `/tmp/socialai-tools/`:
   `haidrrrry/claude-remotion-skill` (Remotion motion-graphics skill,
   incl. `gen-sfx.mjs`/`gen-track.mjs` for SFX/music cues),
   `Aryanutkarsh/SeeCode` (animated JSON-spec diagrams),
   `btahir/open-lofi` (public-domain lofi beds).
4. `pip install pocket-tts` (CPU TTS voice, `kyutai-labs/pocket-tts`).
5. OpenCode CLI (`npm i -g opencode-ai`). If present, an agent key
   (NVIDIA/Kimi/Moonshot) exists, **and** `codespaces/opencode.json`
   exists in the clone, the job runs `video.remote.opencode_worker`
   (agent `socialai-video-producer`, NVIDIA provider defined in that
   config). Otherwise it falls back to the legacy
   `video.remote.worker` trusted-Remotion path (Kimi via NVIDIA env
   defaults still apply). Either way the existing
   identity/rights/ffprobe/QA gates still decide what reaches the store.

## Visual archetypes (styles, not extra repos)

`teardown`, `anatomy`, `factory-skill`, `tiny charts`, `anima` matched
no GitHub repository, so they are implemented as **style presets** the
Gemini prompt and the kernel agent choose between, rendered with the
pinned engines above:

| Archetype | Use when | Rendered with |
|---|---|---|
| kinetic-type explainer | breaking announcement, strong hook | bang-motion / remotion |
| vox collage | story with photos, places, people | vox-explainer |
| product teardown | hardware/product reveal | remotion labels + part reveals |
| anatomy diagram | system, chip, model architecture | remotion / SeeCode labels |
| factory process | how something is made/works step-by-step | remotion flow steps |
| tiny-charts | benchmarks, prices, growth numbers | animated chart scenes |
| seecode diagram | code pipelines, data flow | SeeCode JSON-spec diagrams |
| anima-style character motion | character-led explanation | animate |

If any of those names was meant as a specific repository, add its exact
`owner/repo` to `TOOL_REPOS` in `video/remote/kaggle.py` - one line each.

## How Gemini is instructed (phone side)

- `ai/system_prompt.txt` + `ai/content_writer.py`: before writing, Gemini
  analyzes tech/AI news like a newsroom (what changed, who claimed/shipped
  it, supported numbers/dates/versions, comparison baseline, company-
  reported vs independently verified, main limitation, audience value).
  Its `IMAGE PROMPT:` section must then contain the image prompt **plus**
  `VIDEO PROMPT DETAILS:` - hook, five scene beats s1-s5 with exact
  verified on-screen text, one archetype, chart specs with verbatim
  values (`none - no supported numbers` when empty), Pocket TTS voiceover
  tone, lofi/SFX direction. No invented facts, ever.
- `video/remote/coordinator.py` `VIDEO_DIRECTION`: appended downstream -
  fixes 1080x1920/30fps/~35s format, archetype list, Pocket TTS voice,
  ducked lofi bed, SFX only between narration, and the
  company-claim-vs-verified on-screen rule.
- `ai/phone_editorial_prompt.txt` (legacy staged path): same archetype +
  audio direction inside `initial_video_brief`.

Note: the phone legacy image path reuses `IMAGE PROMPT:`; the extra
`VIDEO PROMPT DETAILS:` lines ride along in that prompt. In Kaggle remote
mode phone image generation is off, so this only affects legacy images.

## Verify before enabling production

1. Phone: `python3 scripts/kaggle_video.py check` ->
   `auth_mode: access_token`, `username: annialisa`.
2. Kaggle UI: secrets above set, Internet on.
3. One demo/manual job only (owner go-ahead) - watch the kernel log for
   the toolchain installs, then confirm the R2 package passes phone QA
   before `VIDEO_REMOTE_BACKEND=kaggle` is used unattended.
