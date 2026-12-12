#!/usr/bin/env bash
# Turn a phone recording of YOUR voice into the clone sample (voice/my_voice.wav).
# Run inside proot Debian:
#   bash video_studio/scripts/prepare_voice.sh /path/to/recording.m4a
#
# How to record (this decides the quality):
#  - 15 to 30 seconds, one speaker (you), natural energetic reading of a news-style text
#  - quiet room, phone 20 cm from your mouth, no music, no echo, no background noise
set -euo pipefail
cd "$(dirname "$0")/.."
IN="${1:-}"
[ -f "$IN" ] || { echo "usage: bash scripts/prepare_voice.sh /path/to/recording.(m4a|mp3|wav)"; exit 1; }
command -v ffmpeg >/dev/null 2>&1 || { echo "ffmpeg is missing (apt install ffmpeg inside proot Debian)"; exit 1; }
mkdir -p voice

SRC_DUR=$(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 "$IN" 2>/dev/null || echo 0)
ffmpeg -y -loglevel error -i "$IN" -t 30 -ac 1 -ar 24000 \
  -af "highpass=f=80,lowpass=f=11000,loudnorm=I=-18:TP=-2:LRA=7" voice/my_voice.wav
DUR=$(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 voice/my_voice.wav)
echo "voice/my_voice.wav ready (${DUR}s)"

PROBLEMS=0
note() { echo "WARNING: $1"; PROBLEMS=$((PROBLEMS + 1)); }

# ---- length ----------------------------------------------------------------
if awk "BEGIN{exit !(${DUR:-0} < 15)}"; then
  if awk "BEGIN{exit !(${DUR:-0} < 8)}"; then
    note "under 8 s, the clone will sound bad. Re-record 15-30 s in a quiet room."
  else
    note "under 15 s, the clone will sound thin. Re-record 15-30 s in a quiet room."
  fi
fi
if awk "BEGIN{exit !(${SRC_DUR:-0} > 31)}"; then
  note "the recording was ${SRC_DUR}s long, only the first 30 s were used."
fi

# ---- level and clipping ----------------------------------------------------
VOL=$(ffmpeg -i voice/my_voice.wav -af volumedetect -f null - 2>&1 || true)
MEAN=$(printf '%s\n' "$VOL" | sed -n 's/.*mean_volume: \(-*[0-9.]*\) dB.*/\1/p' | head -1)
MAX=$(printf '%s\n' "$VOL" | sed -n 's/.*max_volume: \(-*[0-9.]*\) dB.*/\1/p' | head -1)
if [ -n "${MAX:-}" ] && awk "BEGIN{exit !(${MAX} > -0.5)}"; then
  note "the recording is clipping (peak ${MAX} dB). Move the phone further away and re-record."
fi
if [ -n "${MEAN:-}" ] && awk "BEGIN{exit !(${MEAN} < -30)}"; then
  note "the recording is very quiet (mean ${MEAN} dB). Background noise will be amplified; re-record closer to the phone."
fi

if [ "$PROBLEMS" -gt 0 ]; then
  echo "Fix the warnings above, then re-run this script, or accept a lower quality clone."
fi

echo "RAM note: Pocket TTS plus faster-whisper can use 1 GB or more while rendering."
echo "           On a small phone set TTS_ENGINE=piper or TTS_WHISPER=0 in .env."
echo "Keep this file out of public repos (it is git-ignored)."
echo "Only clone your own voice, or a voice you have written permission to use."
