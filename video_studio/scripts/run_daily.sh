#!/data/data/com.termux/files/usr/bin/bash
# Manual standalone compatibility entry point. This never publishes content and
# is not installed as a scheduler; supervisor.py remains the only persistent scheduler.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STUDIO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
PROJECT_DIR="$(cd "$STUDIO_DIR/.." && pwd)"
STUDIO_REAL="$(readlink -f "$STUDIO_DIR")"
PROJECT_REAL="$(readlink -f "$PROJECT_DIR")"
VIDEO_STUDIO_HOME="${VIDEO_STUDIO_HOME:-/root/video_studio}"
SOCIALAI_ENV_FILE="${SOCIALAI_ENV_FILE:-/saz_project/.env}"
case "$STUDIO_REAL" in
  /sdcard/*|/storage/emulated/0/*) STUDIO_MODE=debian-copy ;;
  *) STUDIO_MODE=bind-mount ;;
esac

termux-wake-lock 2>/dev/null || true
cleanup() { termux-wake-unlock 2>/dev/null || true; }
trap cleanup EXIT INT TERM

# The Note 9S is ARM64 but has limited CPU/RAM for Remotion. Start gently.
# Override before invocation only if you have tested a quality render:
#   VTS_FPS_OVERRIDE=60 VTS_CONCURRENCY_OVERRIDE=1 bash ~/.termux/tasker/run_daily.sh
FPS_OVERRIDE="${VTS_FPS_OVERRIDE:-}"
CONC_OVERRIDE="${VTS_CONCURRENCY_OVERRIDE:-}"
if [ "$(getprop ro.product.model 2>/dev/null)" = "Redmi Note 9S" ]; then
  FPS_OVERRIDE="${FPS_OVERRIDE:-30}"
  CONC_OVERRIDE="${CONC_OVERRIDE:-1}"
  echo "Redmi Note 9S profile: rendering at ${FPS_OVERRIDE} fps with concurrency ${CONC_OVERRIDE}"
fi

# Android exposes battery temperature in millidegrees Celsius.
BAT_TEMP=""
for f in /sys/class/power_supply/battery/temp /sys/class/power_supply/*/temp; do
  [ -r "$f" ] || continue
  raw=$(cat "$f" 2>/dev/null || true)
  case "$raw" in ''|*[!0-9-]*) continue ;; esac
  BAT_TEMP=$(( raw / 1000 ))
  break
done
if [ -n "$BAT_TEMP" ] && [ "$BAT_TEMP" -ge 42 ]; then
  echo "battery is ${BAT_TEMP}C -> rendering at 30 fps with concurrency 1"
  FPS_OVERRIDE=30
  CONC_OVERRIDE=1
fi

MEM_MB=$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo 2>/dev/null || true)
if [ -n "${MEM_MB:-}" ] && [ "$MEM_MB" -lt 1500 ]; then
  echo "only $MEM_MB MB RAM available -> rendering at 30 fps with concurrency 1"
  FPS_OVERRIDE=30
  CONC_OVERRIDE=1
fi

export VTS_FPS_OVERRIDE="$FPS_OVERRIDE"
export VTS_CONCURRENCY_OVERRIDE="$CONC_OVERRIDE"

PROOT_ARGS=(login debian --shared-tmp --bind "$PROJECT_REAL:/saz_project")
if [ "$STUDIO_MODE" = "bind-mount" ]; then
  PROOT_ARGS+=(--bind "$STUDIO_REAL:$VIDEO_STUDIO_HOME")
fi
if [ -n "${JOB_DIR:-}" ]; then
  [ -d "$JOB_DIR" ] || { echo "FATAL: JOB_DIR does not exist"; exit 2; }
  PROOT_ARGS+=(--bind "$JOB_DIR:$JOB_DIR")
fi
proot-distro "${PROOT_ARGS[@]}" -- env \
  VIDEO_STUDIO_HOME="$VIDEO_STUDIO_HOME" \
  SOCIALAI_ENV_FILE="$SOCIALAI_ENV_FILE" \
  JOB_DIR="${JOB_DIR:-}" \
  VTS_FPS_OVERRIDE="$FPS_OVERRIDE" \
  VTS_CONCURRENCY_OVERRIDE="$CONC_OVERRIDE" \
  bash "$VIDEO_STUDIO_HOME/scripts/pipeline.sh"
rc=$?
exit $rc
