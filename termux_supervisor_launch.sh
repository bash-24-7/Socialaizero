#!/data/data/com.termux/files/usr/bin/bash
# Termux launcher for the single-instance SocialAI Zero supervisor.
# Use --probe-only --dry-run for a safe runtime check before unattended use.
set -u

PROJECT="${SOCIALAI_ZERO_DIR:-$HOME/SocialAI-Zero}"
cd "$PROJECT" || exit 1

WAKE_LOCK_HELD=0
if command -v termux-wake-lock >/dev/null 2>&1; then
    termux-wake-lock >/dev/null 2>&1 && WAKE_LOCK_HELD=1
fi

python supervisor.py "$@" &
child=$!

cleanup() {
    if [ "$WAKE_LOCK_HELD" = "1" ] && command -v termux-wake-unlock >/dev/null 2>&1; then
        termux-wake-unlock >/dev/null 2>&1 || true
    fi
}

terminate() {
    kill -TERM "$child" >/dev/null 2>&1 || true
    wait "$child" >/dev/null 2>&1 || true
    cleanup
    exit 0
}
trap terminate TERM INT

wait "$child"
status=$?
cleanup
exit "$status"
