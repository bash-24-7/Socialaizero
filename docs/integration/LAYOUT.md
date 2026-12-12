# Phase 1 — Video Studio Layout and Job Contract

## Layout

- `video_studio/package.json`, `package-lock.json`, `tsconfig.json`, `remotion.config.ts`: Remotion/TypeScript project.
- `video_studio/src/`: composition and unchanged standalone sample `props.json`.
- `video_studio/scripts/`: asset preparation, build, setup, manual compatibility, USB, and offline self-test tools.
- `video_studio/public/`, `voice/`: static asset locations. Generated media, audio, voice samples, and local model files remain ignored.
- `video_studio/docs/`: standalone studio documentation.
- `.opencode/agents/video-producer.md` and `.opencode/skills/viral-motion-video/SKILL.md`: additive prompt tooling. The integrated runtime will use the existing Gemini integration in Phase 3, not OpenCode.
- Root `.env.example`: the only configuration example. Root `package.json` remains the SocialAI Zero package and is unrelated to `video_studio/package.json`.

No orchestrator, scheduler, publisher, candidate reader, or production configuration was wired to the studio in Phase 1. `MEDIA_MODE=image` and `YOUTUBE_ENABLED=false` remain the defaults.

## `JOB_DIR` contract

The caller creates one deterministic, writable directory per candidate. Phase 4 will own the production path `output/video_jobs/<candidate_id>/`; Phase 1 does not create production jobs.

Required inputs:

| File | Meaning |
|---|---|
| `script.json` | Validated video script, including `yt_description` and `hashtags`. |
| `raw_tweet.json` | Captured source fields only. |
| `hero.png` or `hero.jpg` | Optional validated image from the existing SocialAI Zero image stage. If present, it is copied to the studio public directory and Cloudflare is never called. |

In job mode, Cloudflare is not called even if the hero is absent; the composition uses its existing gradient fallback. The caller must not put credentials in the job directory.

Generated outputs:

| File | Meaning |
|---|---|
| `props.json` | Remotion props for this job. The sample `src/props.json` is not overwritten. |
| `ig_caption.txt` | Short Meta caption with exactly four hashtags. |
| `yt_title.txt` | YouTube title capped at 55 characters. |
| `yt_description.txt` | Description body, four hashtags, then `#Shorts`; maximum 4,500 characters. |
| `prepare_report.json` | Asset/TTS fallbacks and preparation details. |
| `viral_short.mp4` | Verified H.264 output, atomically replaced after faststart processing. |
| `render_report.json` | Status, exit code, elapsed seconds, FPS, TTS engine, scene durations, and fallbacks. |

Run inside the prepared Debian environment:

```bash
JOB_DIR=/path/to/one/job bash video_studio/scripts/build.sh
```

Job mode never reads the legacy `/sdcard/Download/raw_tweet.json`, invokes OpenCode, requires `EXPORTED`, or exports to shared Download storage. Without `JOB_DIR`, the standalone `build/` input and `out/`/configured-export behavior remains available.

## Phone storage modes

`video_studio/scripts/termux_setup.sh` resolves the real studio path:

- **bind-mount:** the checkout is in Termux-private storage; Debian binds the existing studio and installs dependencies there.
- **debian-copy:** the checkout resolves under `/sdcard` or `/storage/emulated/0`; Debian copies only first-party studio source to `VIDEO_STUDIO_HOME` and installs dependencies inside Debian. Re-run setup after USB source updates.

The default Debian studio home is `/root/video_studio`, configurable through `VIDEO_STUDIO_HOME`. The Python environment defaults to `$HOME/venv`, configurable through `VIDEO_STUDIO_VENV`. PC `node_modules` is never deployed or reused.

Setup does not clone a repository, install OpenCode, create a second `.env.example`, install a Tasker hook, or start rendering. `supervisor.py` remains the only persistent scheduler.
