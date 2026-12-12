# Verified synthetic render fixture

This is a **synthetic, sanitized test story**, not a real news claim or a live Kimi response. All names and evidence are invented solely for offline production validation. The version-2 `script.json` is the expected package shape validated by the offline tests. It is used to prove the actual asset/TTS/Remotion/QA pipeline without using production candidates, secrets, or live model output.

Run inside proot Debian after `termux_setup.sh`:

```bash
bash video_studio/scripts/render_verified_sample.sh
```

The script renders to `output/video_jobs/verified_sample/` and writes `viral_short.mp4`, `render_report.json`, `quality_report.json`, and `VALIDATION_REPORT.md`. It never publishes.
