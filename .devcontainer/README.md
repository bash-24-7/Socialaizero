# Codespaces production studio

The Codespace renders only phone-authorized jobs. It never publishes and never
receives Meta or YouTube credentials.

## Required encrypted Codespaces secrets

- `KIMI_API_KEY` (or the provider-specific supported equivalent)
- `KIMI_BASE_URL=https://api.moonshot.ai/v1`
- `KIMI_MODEL=kimi-k3.1-pro`
- `JOB_SIGNING_KEY` (independently stored job-envelope HMAC secret)
- `R2_ENDPOINT`, `R2_BUCKET`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`
- Optional: `PEXELS_API_KEY`, Cloudflare image credentials, cost limits

Secrets belong in GitHub Codespaces encrypted secrets, not the devcontainer,
manifests, Git history, shell commands, logs, or phone artifacts. R2 credentials
should be restricted to the private production bucket/prefix. Set object
lifecycle expiry and account budgets. Verify current Codespaces/Kimi/R2 quotas
before enabling jobs; included usage is finite.

The phone independently holds its own Kimi secret and GitHub/R2 controller
credentials. The job envelope contains only the job, evidence, content, initial
brief, settings, idempotency key, and signature.

## Worker

`.devcontainer/setup.sh` installs FFmpeg, Chromium, Node/Remotion, Python, and
Edge TTS. The phone starts `video/remote/launcher.py` using documented
`gh codespace ssh` controls. The launcher starts `video.remote.worker` for one
validated job ID. The worker downloads the signed request from R2, verifies it,
then checkpoints each stage and uploads the completed package.

No arbitrary Kimi-generated source code is executed. Only the declarative
schema-v3 fields and the Remotion engine allowlist are accepted.
