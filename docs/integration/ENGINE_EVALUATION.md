# Specialist video-engine evaluation

Date: 2026-12-09. Repository pages, licenses, and named source files were
inspected. No repository was installed or executed.

## Decision matrix

| Engine | Evidence inspected | Compatibility decision |
|---|---|---|
| Remotion | Existing project source, pinned 4.0.483 dependencies, official repository/license docs, previous real render reports | **Integrated as primary.** React/TypeScript, scene-level compositions, H.264/AAC, existing phone toolchain. Commercial/team licensing must still match actual use. |
| Animate | `tools/build.mjs`, `tools/export.mjs`, README, MIT license | **Deferred optional adapter.** Deterministic `window.renderFrame`, Playwright and FFmpeg can run without Claude. However build concatenates/compiles JavaScript scene parts. Kimi-generated code is forbidden here, so only separately reviewed trusted scene kits could be adapted. |
| Bang Motion | `scripts/export-frames.mjs`, `assets/starter-explainer.html`, README, MIT license | **Deferred.** Puppeteer deterministic seeking is useful, but the starter is agent-authored HTML/GSAP with external fonts/CDN and a 1920x1080 default. Direct generated HTML violates the trust boundary; a new reviewed declarative kit would be required. |
| OpenMontage | `docs/ARCHITECTURE.md`, AGPL-3.0 LICENSE, repository page | **Not integrated.** Its documented control plane is the AI coding agent, with no runtime Python orchestrator. This conflicts with the phone/worker architecture. AGPL and broad provider/dependency/cost surface require separate review before copying or adapting any code. |
| Vox Explainer | `docs/spec.md`, `voraussetzungen.sh`, README, MIT license | **Best future collage candidate, currently deferred.** JSON spec supports panels, camera path, audio and captions without Claude. It adds HyperFrames, GSAP, FFmpeg, Node, PIL/numpy and optional rembg/Whisper. GSAP is downloaded separately and has its own terms. An isolated source-pinned proof is required first. |

## Common interface actually implemented

`video/remote/engines.py` defines the trusted Remotion scene operations:
`render_scene(manifest, scene_id, work_dir, assets)` and
`assemble(manifest, scene_results, work_dir)`. Scene content and asset/audio
hashes determine cache reuse. Schema v3 currently allows only `engine=remotion`;
a future engine cannot be selected until its adapter is registered and its
source/license/smoke proof is accepted.

This avoids installing every engine and avoids allowing Kimi to emit executable
HTML/JavaScript/shell. Real footage and original Remotion diagrams already cover
the initial hardware, AI-product, research, robotics, cybersecurity, and
historical explanation styles without an unnecessary dependency expansion.

## 2026-12-10 OpenCode separation update

The new `video.remote.opencode_worker` is a separate Codespaces-only backend,
not a change to the legacy validator/worker. It accepts `remotion`, `animate`,
`bang_motion`, `openmontage`, and `vox_explainer` in its own engine allowlist.
The sources are full-SHA pinned in `codespaces/repositories.lock.json` and are
never installed on the phone. The default legacy schema validation remains
Remotion-only.

OpenCode may use the specialist repositories' production techniques and tools
inside Codespaces. This does not claim that every third-party provider or engine
has passed a live render. Each job must still satisfy the trusted identity,
metadata, rights, ffprobe/full-decode, subtitle, frame, and artifact gates before
the phone can receive it.

## Future optional proof requirements

1. Pin and review exact source and transitive dependencies.
2. Preserve copyright/license notices and resolve network-use obligations.
3. Use a separately maintained trusted scene kit, never generated code.
4. Bind only a job's approved assets; no ambient credentials or public arbitrary
   browser navigation.
5. Produce a 9:16 test scene and pass the same media/rights/editorial QA.
6. Demonstrate scene-level caching and correction before enabling schema engine
   selection.
