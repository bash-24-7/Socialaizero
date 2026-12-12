# Kimi Editorial and Video Production Architecture

## Current decisions

- **Kimi is the primary creative model** for the canonical six-section writer and staged video production. Verification remains an independent gate; review/research integrations are not relabeled as creative generation.
- Verified Moonshot API defaults: `https://api.moonshot.ai/v1/chat/completions` and `kimi-k3.1-pro`. Use `KIMI_API_KEY` or `MOONSHOT_API_KEY` from the private secret store. `KIMI_BASE_URL` and `KIMI_MODEL` are configurable for another OpenAI-compatible provider; availability is not assumed.
- Target **25–45 seconds**, default 35, at **1080×1920 / 30 fps / H.264 + AAC**. Remotion is the renderer, not a text-to-video model.
- Use **5–8 relevant hashtags** in version-2 packages, superseding the earlier four-tag creative default. Platform caps still apply.
- Keep candidate and six-section schemas intact. Add a separate **schema_version 2** production package; do not replace existing candidate data.

## Three independently repairable stages

1. **Editorial brief** — verified story summary, why it matters, what is new, audience value, angle, limitations, and video concept; five title options, three hook options, and a justified selection.
2. **Narration and storyboard** — 75–140 spoken words across five scenes, flat fields used by the current renderer, plus production scenes with exact times/frames, visual prompts, motion, and transitions.
3. **Metadata** — short caption, 5–8 hashtags, YouTube title/description with captured source credit, two alternative opening lines, and an optional pinned comment.

Each stage uses strict JSON and at most two repairs for JSON or validation errors. Exhaustion returns typed errors. The explicit `gemini_fn` path remains only as a legacy compatibility alias; normal generation uses Kimi.

## Validation and rendering

- Candidate identity, `kimi-k3.1-pro`, editorial selection, source-supported numbers, captured source credit, and all JSON types are checked.
- Production scenes must be exactly s1–s5, contiguous from zero to `duration_seconds`, with exact 30-fps frame positions and narration matching the flat narration fields.
- Actual TTS durations are measured before final timing. Planned scene durations can extend scenes but never compress voice. Outputs below 25 seconds are extended only to the minimum; outputs above 45 seconds fail.
- Caption/description builders preserve 5–8 tags plus `#Shorts` where required, with platform character/tag limits.
- Existing Remotion components remain data-driven. No generated code is executed and no unnecessary package is introduced.

## Provider and device boundary

`video/kimi_client.py` supplies bounded retries, Retry-After handling, JSON mode, and no credential logging. A real account/provider availability check has **not** been performed. No live Kimi response is claimed by these tests. A read-only `/v1/models` attempt could not find a direct Kimi/Moonshot credential in the existing private store and stopped before an external request; the owner must add one locally. NVIDIA credentials are considered only when the configured endpoint is NVIDIA or localhost, never silently for Moonshot's native API.

Rendering remains sequential on the Redmi: full resolution, 30 fps, concurrency 1. Do not run a local Kimi model, another render, or AutoX publishing concurrently.

## Not yet implemented / not claimed

- Live Kimi account/provider validation and a real candidate production run.
- Automatic generation of separate Cloudflare artwork for every scene (the current hero/B-roll/voice pipeline remains).
- Kimi visual review of the finished MP4 and human visual approval. Full-decode, black/frozen-frame, audible-audio, frame extraction, synchronization, and candidate identity checks are implemented and passed by the synthetic sample.
- Verified X topic-search repair and a source-valid candidate. Home-feed candidates remain disqualified.

Those require later evidence and must not be inferred from the successful offline unit tests.
