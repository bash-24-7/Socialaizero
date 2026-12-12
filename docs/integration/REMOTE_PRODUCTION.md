# Remote OpenCode video production

## Separated control boundary

`supervisor.py` remains the only persistent scheduler. With
`REMOTE_VIDEO_ENABLED=1` and `CODESPACE_VIDEO_BACKEND=opencode`, the phone runs
only discovery, X capture, review, research, and evidence verification. It does
not run the phone editorial pipeline, caption/image generation, rendering, or
OpenCode. Phone-side `content_and_image`, `export_media`, `publish`, and `verify`
are deferred for the remote production flow.

The coordinator signs an evidence-only job with empty `phone_content` and
`initial_brief`, submits at most one eligible candidate per poll, monitors
registered jobs, and downloads at most one completed package. Legacy envelopes
and `video/phone_pipeline.py` remain available for explicit legacy rollback.
Probe-only runs never submit remote jobs. Remote mode remains disabled by
default.

## Codespaces OpenCode workspace

`codespaces/` is the dedicated OpenCode control plane. The launcher starts
`video.remote.opencode_worker` by default; `CODESPACE_VIDEO_BACKEND=legacy`
selects the previous Python/Kimi worker for rollback.

`codespaces/repositories.lock.json` pins these sources by full commit SHA:

- `remotion-dev/remotion`
- `cth9191/animate`
- `bangtutorial/bang-motion`
- `OpenMontageInc/OpenMontage`
- `CK42BB/vox-explainer-skill`

They are synchronized only under the ignored Codespaces `vendor/` directory.
OpenCode chooses the appropriate production route for each story; it does not
force every repository into every video. Third-party provider credentials,
license terms, and dependencies remain Codespaces-only. OpenMontage AGPL and
Remotion commercial terms require continuing owner review.

The worker executes OpenCode with an argv list and bounded timeout. It never
puts candidate text into a shell command. OpenCode reads the signed job data
from a file and returns the MP4, thumbnail, subtitles, schema-v3 production
manifest, candidate-bound asset ledger, and `social_content.json` containing
the hook/captions, hashtags, and YouTube metadata.

## Durable protocol and validation

R2 remains the private object-store backend. Requests live at
`jobs/<id>/request.json`, states at `jobs/<id>/state.json`, and artifacts under
`jobs/<id>/artifacts/`. Conditional writes, revisions, heartbeats, explicit
transitions, idempotency keys, and per-artifact SHA-256 checks are mandatory.
Codespaces disk is only a checkpoint/cache layer.

The worker independently checks job/candidate identity, the selected engine
allowlist, production schema, social metadata, and asset rights. It then runs
ffprobe, full decode, faststart, duration, dimensions, fps, audio, black/frozen
frame, subtitle, and representative-frame QA before packaging. Invalid output
cannot reach R2. The phone repeats checksum and full local video QA before
writing `READY_FOR_REVIEW`.

## Phone return and publishing

The return package retains the existing format: MP4, thumbnail, Meta caption,
hashtags, private YouTube title/description, subtitles, production manifest,
asset ledger, and QA evidence. The phone registers the verified MP4 in
MediaStore and writes `publishing_preparation.json` for MBS and YouTube Studio.
Synthetic disclosure requires review. No automatic upload is claimed.

Existing account identity checks, reservations, one-submission rules, and
reconciliation remain authoritative. `MEDIA_MODE=video` cannot use the legacy
image publisher and still requires separately proven `MBS_VIDEO_UI_VERIFIED=1`.

## Required owner infrastructure

The standalone private production repository is
`bash-24-7/socialai-video-production` on branch `main`. The phone controller is
configured for `CODESPACE_REPOSITORY=bash-24-7/socialai-video-production` and
`CODESPACE_WORKSPACE=/workspaces/socialai-video-production`.

Create the private R2 bucket and scoped credentials, configure GitHub CLI on
the phone, make the approved branch available to Codespaces, and configure the
encrypted secrets in `.devcontainer/README.md`. Codespaces needs the OpenCode
provider credential, job-signing key, and R2 credentials. The phone needs only
its existing collection/research credentials plus the job-signing, R2, and
GitHub controller credentials; it does not need an OpenCode/Kimi creative key.

Creating a Codespace through GitHub CLI requires the `codespace` OAuth scope.
The current PC token has not yet been granted that scope. Repository creation
and source push are complete; Codespace creation remains an owner-authorization
step.
