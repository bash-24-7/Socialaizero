#!/usr/bin/env bash
# Offline Remotion toolchain proof. From Termux this delegates to the battery wrapper.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -n "${TERMUX_VERSION:-}" ] && [ "${SMOKE_INSIDE_PROOT:-0}" != "1" ]; then
  exec bash "$SCRIPT_DIR/smoke_test_termux.sh"
fi
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT"

export REMOTION_FPS="${REMOTION_FPS:-30}"
export REMOTION_CONCURRENCY="${REMOTION_CONCURRENCY:-1}"
export PUPPETEER_EXECUTABLE_PATH="${PUPPETEER_EXECUTABLE_PATH:-/usr/bin/chromium}"
export RENDER_TIMEOUT="${RENDER_TIMEOUT:-5400}"
WORK_DIR="${SMOKE_WORK_DIR:-$ROOT/build/smoke}"
OUT_DIR="$ROOT/out/smoke"
export BENCH_RESULTS="$WORK_DIR/results.tsv"
export BENCH_VERSIONS="$WORK_DIR/versions.txt"
export BENCHMARK_FILE="${BENCHMARK_FILE:-$ROOT/../docs/integration/RENDER_BENCHMARK.md}"
export BATTERY_BEFORE_FILE="${BATTERY_BEFORE_FILE:-}"
export BATTERY_AFTER_FILE="${BATTERY_AFTER_FILE:-}"

if [ "${1:-}" = "--finalize" ]; then
  python3 "$ROOT/scripts/benchmark_report.py"
  exit 0
fi

mkdir -p "$WORK_DIR" "$OUT_DIR"
LOCK_DIR="${TMPDIR:-/tmp}/socialai-video-smoke.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  echo "FATAL: another smoke render holds $LOCK_DIR; investigate before removing a stale lock" >&2
  exit 20
fi
write_report() {
  SMOKE_EXIT="$1" python3 "$ROOT/scripts/benchmark_report.py"
}
on_exit() {
  rc=$?
  trap - EXIT
  if ! write_report "$rc"; then
    echo "FATAL: could not write $BENCHMARK_FILE" >&2
    if [ "$rc" -eq 0 ]; then rc=70; fi
  fi
  rmdir "$LOCK_DIR" 2>/dev/null || true
  exit "$rc"
}
trap on_exit EXIT

for tool in node npm python3 ffmpeg ffprobe /usr/bin/time; do
  command -v "$tool" >/dev/null 2>&1 || { echo "FATAL: missing $tool (run termux_setup.sh)"; exit 44; }
done
command -v "$PUPPETEER_EXECUTABLE_PATH" >/dev/null 2>&1 || {
  echo "FATAL: Chromium not found at $PUPPETEER_EXECUTABLE_PATH"; exit 44;
}
CLI="$ROOT/node_modules/@remotion/cli/remotion-cli.js"
[ -f "$CLI" ] || { echo "FATAL: Remotion CLI missing; run npm install in $ROOT"; exit 44; }
FREE_MB="$(df -Pm "$ROOT" | awk 'NR==2{print $4}')"
[ "${FREE_MB:-0}" -ge 3072 ] || { echo "FATAL: at least 3072 MB free storage is required"; exit 45; }
MEM_MB="$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo 2>/dev/null || true)"
if [ -n "${MEM_MB:-}" ] && [ "$MEM_MB" -lt 1500 ]; then
  echo "WARNING: only ${MEM_MB} MB MemAvailable; concurrency remains 1"
  export REMOTION_CONCURRENCY=1
fi

: > "$BENCH_RESULTS"
{
  echo "node=$(node --version)"
  echo "npm=$(npm --version)"
  echo "python=$(python3 --version 2>&1)"
  echo "ffmpeg=$(ffmpeg -version 2>/dev/null | sed -n '1p')"
  echo "ffprobe=$(ffprobe -version 2>/dev/null | sed -n '1p')"
  echo "chromium=$($PUPPETEER_EXECUTABLE_PATH --version)"
  echo "remotion=$(node "$CLI" --version)"
  echo "time=$(/usr/bin/time --version 2>&1 | sed -n '1p')"
} | tee "$BENCH_VERSIONS"

npm run typecheck

# Isolated public assets: all audio is generated silence; no user file is replaced.
SMOKE_PUBLIC="$WORK_DIR/public"
mkdir -p "$SMOKE_PUBLIC"
export REMOTION_PUBLIC_DIR="$SMOKE_PUBLIC"
ffmpeg -y -loglevel error -f lavfi -i anullsrc=r=44100:cl=mono -t 30 \
  -c:a libmp3lame "$SMOKE_PUBLIC/bg_music.mp3"
for effect in whoosh pop; do
  ffmpeg -y -loglevel error -f lavfi -i anullsrc=r=44100:cl=mono -t 1.2 \
    -c:a libmp3lame "$SMOKE_PUBLIC/$effect.mp3"
done
PROPS="$ROOT/src/props.json"
python3 - "$PROPS" <<'PY'
import json
import sys
from pathlib import Path
props = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
assert props["heroImage"] is None and props["brollVideo"] is None
assert all(scene["audio"] is None for scene in props["scenes"].values())
assert props["totalDuration"] == 25
PY

run_bench() {
  local name="$1" artifact="$2"
  shift 2
  local time_log="$WORK_DIR/$name.time.txt" run_log="$WORK_DIR/$name.log"
  local started ended rc peak
  started="$(date +%s)"
  set +e
  /usr/bin/time -v -o "$time_log" "$@" > "$run_log" 2>&1
  rc=$?
  set -e
  ended="$(date +%s)"
  peak="$(awk '/Maximum resident set size/{print $6}' "$time_log" | tail -n 1)"
  printf '%s\t%s\t%s\t%s\t%s\n' "$name" "$rc" "$((ended - started))" "${peak:-0}" "$artifact" >> "$BENCH_RESULTS"
  if [ "$rc" -ne 0 ]; then
    echo "FATAL: $name failed ($rc); see $run_log" >&2
    return "$rc"
  fi
}

run_bench still_frame "out/smoke/still.png" \
  timeout --kill-after=30s "$RENDER_TIMEOUT" node "$CLI" still src/index.ts NewsShort "$OUT_DIR/still.png" \
  --frame=0 "--props=$PROPS" --log=warn
run_bench slice_4s "out/smoke/slice_4s.mp4" \
  timeout --kill-after=30s "$RENDER_TIMEOUT" node "$CLI" render src/index.ts NewsShort "$OUT_DIR/slice_4s.mp4" \
  --frames=0-119 "--props=$PROPS" --log=warn
run_bench full_25s "out/smoke/full_25s.mp4" \
  timeout --kill-after=30s "$RENDER_TIMEOUT" node "$CLI" render src/index.ts NewsShort "$OUT_DIR/full_25s.mp4" \
  "--props=$PROPS" --log=warn

for artifact in "$OUT_DIR/still.png" "$OUT_DIR/slice_4s.mp4" "$OUT_DIR/full_25s.mp4"; do
  [ -s "$artifact" ] || { echo "FATAL: missing/empty $artifact"; exit 40; }
done
ffprobe -v error -show_entries format=duration -show_entries stream=codec_name,width,height,r_frame_rate \
  -of json "$OUT_DIR/full_25s.mp4"
echo "Smoke renders complete. Benchmark: $BENCHMARK_FILE"
