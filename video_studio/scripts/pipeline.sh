#!/usr/bin/env bash
# Standalone compatibility entry point (runs INSIDE proot Debian).
# Integrated jobs bypass this legacy OpenCode flow and call build.sh directly.
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
set -a; [ -f .env ] && . ./.env; set +a
export PATH="${VIDEO_STUDIO_VENV:-$HOME/venv}/bin:$PATH"

# Integrated jobs already contain a validated Gemini script. Never invoke
# OpenCode or require the legacy EXPORTED marker for these jobs.
if [ -n "${JOB_DIR:-}" ]; then
  [ -d "$JOB_DIR" ] || { echo "FATAL: JOB_DIR does not exist"; exit 2; }
  exec bash scripts/build.sh
fi

OUT_DIR="${OUTPUT_DIR:-/sdcard/Download}"
RAW="${RAW_TWEET:-$OUT_DIR/raw_tweet.json}"
mkdir -p logs build out
LOG="logs/run-$(date +%Y%m%d-%H%M%S).log"
exec > >(tee -a "$LOG") 2>&1
echo "== pipeline start $(date -Is) =="

# ---- single-instance lock (stale after 3h) -------------------------------
LOCK=/tmp/viral-short.lock
if ! mkdir "$LOCK" 2>/dev/null; then
  if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +180 2>/dev/null)" ]; then
    echo "removing stale lock"; rmdir "$LOCK"; mkdir "$LOCK"
  else
    echo "another run is active, exiting"; exit 20
  fi
fi
trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT

# ---- preflight -------------------------------------------------------------
# The Android bot writes the raw tweet into /sdcard/Download. If that folder is
# not visible inside Debian the storage symlink is missing, so check it before
# the raw tweet, otherwise the error message points at the wrong thing.
if [ ! -d "$OUT_DIR" ]; then
  echo "FATAL: $OUT_DIR is not visible inside Debian."
  echo "       Run 'termux-setup-storage' in Termux, then re-run scripts/termux_setup.sh."
  exit 14
fi
[ -w "$OUT_DIR" ] || { echo "FATAL: $OUT_DIR is not writable inside Debian"; exit 14; }

[ -s "$RAW" ] || { echo "missing or empty $RAW"; exit 10; }
python3 -c 'import json,sys; json.load(open(sys.argv[1], encoding="utf-8-sig"))' "$RAW" \
  || { echo "raw tweet is not valid JSON"; exit 11; }
[ -n "${NVIDIA_API_KEY:-}" ] || { echo "NVIDIA_API_KEY missing in .env"; exit 12; }

FREE_MB=$(df -Pm "$ROOT" | awk 'NR==2{print $4}')
[ "${FREE_MB:-0}" -ge 1500 ] || echo "WARNING: only ${FREE_MB} MB free, render may fail"

# ---- clean previous run, stage input ---------------------------------------
rm -f build/script.json build/prepare_report.json out/viral_short.mp4 out/EXPORTED
cp "$RAW" build/raw_tweet.json

# ---- AI brain (OpenCode + NVIDIA NIM), 2 attempts ---------------------------
# Attempt 1 uses the model from opencode.json. If NVIDIA NIM is down or rate
# limited, attempt 2 switches to the fallback model (EDGE_CASES.md).
PRIMARY_MODEL="${NVIDIA_MODEL:-}"
FALLBACK_MODEL="${NVIDIA_FALLBACK_MODEL:-nvidia/moonshotai/kimi-k3}"
for attempt in 1 2; do
  echo "-- opencode attempt $attempt --"
  ARGS=(--agent video-producer)
  if [ "$attempt" -ge 2 ] && [ -n "$FALLBACK_MODEL" ]; then
    echo "-- retrying with the fallback model $FALLBACK_MODEL --"
    ARGS+=(--model "$FALLBACK_MODEL")
  elif [ -n "$PRIMARY_MODEL" ]; then
    ARGS+=(--model "$PRIMARY_MODEL")
  fi
  timeout 1500 opencode run "${ARGS[@]}" "Build viral short from $RAW" \
    || echo "opencode exited non-zero"
  [ -s build/script.json ] && break
  sleep 5
done

# ---- deterministic safety net ----------------------------------------------
if [ ! -f out/EXPORTED ]; then
  if [ -s build/script.json ]; then
    echo "agent did not finish the export, running build.sh directly"
    bash scripts/build.sh || { echo "build failed"; exit 30; }
  else
    echo "no script.json produced after 2 attempts"; exit 13
  fi
fi
echo "== pipeline OK $(date -Is) =="
