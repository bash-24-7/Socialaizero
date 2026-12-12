#!/usr/bin/env bash
# Render the sanitized synthetic story through the full production pipeline.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SOCIALAI_ROOT="${SOCIALAI_ROOT:-$(cd "$ROOT/.." && pwd)}"
JOB_DIR="${JOB_DIR:-$SOCIALAI_ROOT/output/video_jobs/verified_sample}"
mkdir -p "$JOB_DIR"
cp "$ROOT/samples/verified_story/script.json" "$JOB_DIR/script.json"
cp "$ROOT/samples/verified_story/raw_tweet.json" "$JOB_DIR/raw_tweet.json"

# Keep provider secrets out of this fixture. No Cloudflare hero or Pexels key is
# required; existing fallbacks are part of the test. edge-tts supplies real voice.
export SOCIALAI_ENV_FILE=/dev/null
export TTS_ENGINE="${TTS_ENGINE:-edge}"
export CHANNEL_HANDLE="${CHANNEL_HANDLE:-@RandomlyWired}"
export REMOTION_FPS=30
export REMOTION_CONCURRENCY=1
export JOB_DIR

bash "$ROOT/scripts/build.sh"
python3 "$SOCIALAI_ROOT/scripts/check_video_quality.py" \
  "$JOB_DIR/viral_short.mp4" --job-dir "$JOB_DIR" --candidate-id verified_sample
printf 'VIDEO=%s\nREPORT=%s\n' \
  "$JOB_DIR/viral_short.mp4" "$JOB_DIR/VALIDATION_REPORT.md"
