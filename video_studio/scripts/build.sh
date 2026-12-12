#!/usr/bin/env bash
# prepare assets -> render -> faststart -> verify -> export. Safe to re-run.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
VIDEO_STUDIO_HOME="${VIDEO_STUDIO_HOME:-$ROOT}"
SOCIALAI_ROOT="$(cd "$ROOT/.." && pwd)"
ENV_FILE="${SOCIALAI_ENV_FILE:-$SOCIALAI_ROOT/.env}"
if [ -f "$ENV_FILE" ]; then
  set -a; . "$ENV_FILE"; set +a
elif [ -f "$ROOT/.env" ]; then
  # Standalone compatibility only; the integrated project uses its root .env.
  set -a; . "$ROOT/.env"; set +a
fi
export PATH="${VIDEO_STUDIO_VENV:-$HOME/venv}/bin:$PATH"
export PUPPETEER_EXECUTABLE_PATH="${PUPPETEER_EXECUTABLE_PATH:-/usr/bin/chromium}"
export REMOTION_FPS="${REMOTION_FPS:-30}"
export REMOTION_CONCURRENCY="${REMOTION_CONCURRENCY:-1}"

if [ -n "${JOB_DIR:-}" ]; then
  [ -d "$JOB_DIR" ] || { echo "FATAL: JOB_DIR does not exist"; exit 2; }
  JOB_DIR="$(cd "$JOB_DIR" && pwd)"
  export JOB_DIR
  PROPS_PATH="$JOB_DIR/props.json"
  PREPARE_REPORT_PATH="$JOB_DIR/prepare_report.json"
  RENDER_REPORT_PATH="$JOB_DIR/render_report.json"
else
  PROPS_PATH="$ROOT/src/props.json"
  PREPARE_REPORT_PATH="$ROOT/build/prepare_report.json"
  RENDER_REPORT_PATH="$ROOT/out/render_report.json"
fi
mkdir -p logs build out
START_EPOCH="$(date +%s)"
FPS_USED="$REMOTION_FPS"
RENDER_FALLBACKS=""
export START_EPOCH FPS_USED RENDER_FALLBACKS PROPS_PATH PREPARE_REPORT_PATH RENDER_REPORT_PATH

write_render_report() {
  python3 - <<'PY' || echo "WARNING: could not write render report" >&2
import json
import os
import time
from pathlib import Path

report_path = Path(os.environ["RENDER_REPORT_PATH"])
prepare_path = Path(os.environ["PREPARE_REPORT_PATH"])
props_path = Path(os.environ["PROPS_PATH"])
try:
    prepare = json.loads(prepare_path.read_text(encoding="utf-8"))
except (OSError, ValueError):
    prepare = {}
try:
    props = json.loads(props_path.read_text(encoding="utf-8"))
except (OSError, ValueError):
    props = {}
scenes = props.get("scenes") if isinstance(props, dict) else {}
durations = {
    key: value.get("duration")
    for key, value in scenes.items()
    if isinstance(value, dict) and isinstance(value.get("duration"), (int, float))
} if isinstance(scenes, dict) else {}
extra = [item for item in os.environ.get("RENDER_FALLBACKS", "").split(",") if item]
code = int(os.environ["BUILD_EXIT_CODE"])
report = {
    "status": "OK" if code == 0 else "FAILED",
    "fps_used": int(os.environ.get("FPS_USED", "30")),
    "seconds_taken": max(0, int(time.time()) - int(os.environ["START_EPOCH"])),
    "fallbacks_used": list(prepare.get("fallbacks") or []) + extra,
    "tts_engine": prepare.get("tts_engine"),
    "scene_durations": durations,
    "exit_code": code,
}
temporary = report_path.with_name(report_path.name + ".tmp")
temporary.write_text(json.dumps(report, indent=2), encoding="utf-8")
os.replace(temporary, report_path)
PY
}
on_exit() {
  rc=$?
  trap - EXIT
  export BUILD_EXIT_CODE="$rc" FPS_USED RENDER_FALLBACKS
  write_render_report
  exit "$rc"
}
trap on_exit EXIT

[ -f logs/build.log ] && [ "$(stat -c %s logs/build.log)" -gt 5000000 ] && : > logs/build.log
exec > >(tee -a logs/build.log) 2>&1
echo "== build start $(date -Is) =="

# The Termux wrapper may lower fps/concurrency when the phone is hot or low on
# RAM. These overrides are applied after .env so they always win.
if [ -n "${VTS_FPS_OVERRIDE:-}" ]; then
  echo "-- fps override from the Termux guard: $VTS_FPS_OVERRIDE --"
  export REMOTION_FPS="$VTS_FPS_OVERRIDE"
fi
if [ -n "${VTS_CONCURRENCY_OVERRIDE:-}" ]; then
  echo "-- concurrency override from the Termux guard: $VTS_CONCURRENCY_OVERRIDE --"
  export REMOTION_CONCURRENCY="$VTS_CONCURRENCY_OVERRIDE"
fi
FPS_USED="$REMOTION_FPS"

# ---- tools -----------------------------------------------------------------
for tool in ffmpeg ffprobe; do
  command -v "$tool" >/dev/null 2>&1 || {
    echo "FATAL: $tool is missing. Install it inside proot Debian (apt install ffmpeg)."
    exit 44
  }
done

# ---- disk / memory ---------------------------------------------------------
FREE_MB=$(df -Pm "$PWD" | awk 'NR==2{print $4}')
if [ "${FREE_MB:-0}" -lt 1500 ]; then
  echo "WARNING: only ${FREE_MB} MB free on the project disk, the render may fail"
fi
MEM_MB=$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo 2>/dev/null || true)
if [ -n "${MEM_MB:-}" ] && [ "$MEM_MB" -lt 1500 ] && [ "$REMOTION_CONCURRENCY" -gt 1 ]; then
  echo "WARNING: only ${MEM_MB} MB RAM available -> lowering concurrency to 1"
  export REMOTION_CONCURRENCY=1
fi

python3 scripts/prepare_assets.py

# ---- dependencies ----------------------------------------------------------
# npm 12 blocks install scripts unless they are in package.json#allowScripts
# (esbuild is already allowlisted there). On shared storage symlinks cannot be
# created, so --no-bin-links is the fallback and the render then calls the
# Remotion CLI through node directly.
install_deps() {
  if [ -d node_modules/remotion ]; then return 0; fi
  echo "-- installing npm dependencies --"
  npm install || npm install --no-bin-links
}
install_deps

REMOTION_CLI="node_modules/@remotion/cli/remotion-cli.js"
render() {
  local args=(render src/index.ts NewsShort out/viral_short.mp4 "--props=$PROPS_PATH" --log=warn)
  if [ -x node_modules/.bin/remotion ]; then
    timeout "${RENDER_TIMEOUT:-5400}" node_modules/.bin/remotion "${args[@]}"
  elif [ -f "$REMOTION_CLI" ]; then
    timeout "${RENDER_TIMEOUT:-5400}" node "$REMOTION_CLI" "${args[@]}"
  else
    echo "FATAL: Remotion CLI is unavailable after dependency installation"
    return 40
  fi
}

echo "-- render at ${REMOTION_FPS} fps, concurrency ${REMOTION_CONCURRENCY} --"
rm -f out/viral_short.mp4 out/viral_short.faststart.mp4
if ! render; then
  echo "render failed -> retry with concurrency 1 and 30 fps"
  RENDER_FALLBACKS="render_retry_30fps_concurrency1"
  FPS_USED=30
  rm -f out/viral_short.mp4
  export REMOTION_CONCURRENCY=1 REMOTION_FPS=30 FPS_USED RENDER_FALLBACKS
  render
fi

# Move the MP4 index to the front without re-encoding, then validate that file.
ffmpeg -y -loglevel error -i out/viral_short.mp4 -c copy -movflags +faststart \
  out/viral_short.faststart.mp4 || { echo "faststart post-processing failed"; exit 40; }
mv -f out/viral_short.faststart.mp4 out/viral_short.mp4

# ---- verify -------------------------------------------------------------------
[ -s out/viral_short.mp4 ] || { echo "render produced no file"; exit 40; }
DUR=$(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 out/viral_short.mp4 || echo 0)
VCODEC=$(ffprobe -v error -select_streams v:0 -show_entries stream=codec_name -of default=nw=1:nk=1 out/viral_short.mp4 || echo none)
echo "video: ${DUR}s codec=${VCODEC}"
awk "BEGIN{exit !(${DUR:-0} > 5)}" || { echo "video too short, refusing to export"; exit 41; }
[ "$VCODEC" = "h264" ] || { echo "unexpected codec $VCODEC"; exit 42; }

# ---- export: text files first, MP4 last -------------------------------------
if [ -n "${JOB_DIR:-}" ]; then
  cp out/viral_short.mp4 "$JOB_DIR/viral_short.mp4.part"
  mv -f "$JOB_DIR/viral_short.mp4.part" "$JOB_DIR/viral_short.mp4"
  echo "== job render complete: $JOB_DIR ($(date -Is)) =="
else
  OUT_DIR="${OUTPUT_DIR:-/sdcard/Download}"
  if ! mkdir -p "$OUT_DIR" 2>/dev/null; then
    echo "FATAL: cannot create $OUT_DIR."
    echo "       If /sdcard/Download is missing inside Debian, run 'termux-setup-storage'"
    echo "       in Termux and then re-run scripts/termux_setup.sh."
    exit 43
  fi
  cp out/ig_caption.txt "$OUT_DIR/ig_caption.txt"
  cp out/yt_title.txt "$OUT_DIR/yt_title.txt"
  cp out/yt_description.txt "$OUT_DIR/yt_description.txt"
  cp out/viral_short.mp4 "$OUT_DIR/viral_short.mp4.part"
  mv -f "$OUT_DIR/viral_short.mp4.part" "$OUT_DIR/viral_short.mp4"
  touch out/EXPORTED
  echo "== exported to $OUT_DIR ($(date -Is)) =="
fi
