# Redmi Note 9S — Current Integration Boundary

The authoritative Phase 1 layout, job contract, and USB procedure are in:

- `docs/integration/LAYOUT.md`
- `docs/integration/SYNC.md`

The studio now lives at `video_studio/` inside SocialAI Zero. Use `video_studio/scripts/redmi_usb.ps1` for additive USB deployment and `video_studio/scripts/termux_setup.sh` for path-aware Debian setup. The setup uses the existing checkout; it never clones a repository or copies PC dependencies.

`run_daily.sh` is retained only as a manual standalone compatibility wrapper. It is not installed by setup or USB deployment and must not replace `supervisor.py`, the only persistent scheduler. Phase 1 does not wire candidates, rendering, or publishing into the orchestrator.

Use 30 fps and concurrency 1 for initial phone validation. Keep at least 3 GB free before real renders and do not render while AutoX is driving the UI. A local model process was reported by the owner; confirm its memory use and stop overlap before benchmarking. Pocket TTS and faster-whisper can require substantial additional RAM.

Secrets, voice samples, generated media, models, output, logs, dependencies, virtual environments, and session data remain phone-local. No render or publish has been validated by Phase 1.
