#!/data/data/com.termux/files/usr/bin/bash
# Termux battery/wake-lock wrapper for smoke_test.sh. No Android UI automation.
set -uo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STUDIO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
PROJECT_DIR="$(cd "$STUDIO_DIR/.." && pwd)"
STUDIO_REAL="$(readlink -f "$STUDIO_DIR")"
PROJECT_REAL="$(readlink -f "$PROJECT_DIR")"
VIDEO_STUDIO_HOME="${VIDEO_STUDIO_HOME:-/root/video_studio}"
BENCHMARK_FILE="/saz_project/docs/integration/RENDER_BENCHMARK.md"
BATTERY_BEFORE_FILE="${TMPDIR:-$PREFIX/tmp}/saz-smoke-before-$$.json"
BATTERY_AFTER_FILE="${TMPDIR:-$PREFIX/tmp}/saz-smoke-after-$$.json"

case "$STUDIO_REAL" in
  /sdcard/*|/storage/emulated/0/*) STUDIO_MODE=debian-copy ;;
  *) STUDIO_MODE=bind-mount ;;
esac
mkdir -p "$PROJECT_REAL/docs/integration"

capture_battery() {
  if command -v termux-battery-status >/dev/null 2>&1; then
    timeout 10 termux-battery-status > "$1" 2>/dev/null || printf '{}\n' > "$1"
  else
    printf '{}\n' > "$1"
  fi
}
cleanup() {
  termux-wake-unlock 2>/dev/null || true
  rm -f "$BATTERY_BEFORE_FILE" "$BATTERY_AFTER_FILE"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
termux-wake-lock 2>/dev/null || true

PROOT_ARGS=(login debian --shared-tmp --bind "$PROJECT_REAL:/saz_project")
if [ "$STUDIO_MODE" = "bind-mount" ]; then
  PROOT_ARGS+=(--bind "$STUDIO_REAL:$VIDEO_STUDIO_HOME")
fi
run_inner() {
  proot-distro "${PROOT_ARGS[@]}" -- env \
    SMOKE_INSIDE_PROOT=1 \
    SMOKE_EXIT="${SMOKE_EXIT:-1}" \
    VIDEO_STUDIO_HOME="$VIDEO_STUDIO_HOME" \
    SMOKE_WORK_DIR="$VIDEO_STUDIO_HOME/build/smoke" \
    BENCHMARK_FILE="$BENCHMARK_FILE" \
    BATTERY_BEFORE_FILE="$BATTERY_BEFORE_FILE" \
    BATTERY_AFTER_FILE="$BATTERY_AFTER_FILE" \
    REMOTION_FPS="${REMOTION_FPS:-30}" \
    REMOTION_CONCURRENCY="${REMOTION_CONCURRENCY:-1}" \
    RENDER_TIMEOUT="${RENDER_TIMEOUT:-5400}" \
    PUPPETEER_EXECUTABLE_PATH="${PUPPETEER_EXECUTABLE_PATH:-/usr/bin/chromium}" \
    bash "$VIDEO_STUDIO_HOME/scripts/smoke_test.sh" "$@"
}

printf 'Smoke mode: %s; studio: %s\n' "$STUDIO_MODE" "$VIDEO_STUDIO_HOME"
capture_battery "$BATTERY_BEFORE_FILE"
run_inner
rc=$?
capture_battery "$BATTERY_AFTER_FILE"
SMOKE_EXIT="$rc" run_inner --finalize
finalize_rc=$?
printf 'SMOKE_EXIT=%s FINALIZE_EXIT=%s\n' "$rc" "$finalize_rc"
printf 'Benchmark: %s\n' "$PROJECT_REAL/docs/integration/RENDER_BENCHMARK.md"
if [ "$rc" -ne 0 ]; then
  exit "$rc"
fi
exit "$finalize_rc"
