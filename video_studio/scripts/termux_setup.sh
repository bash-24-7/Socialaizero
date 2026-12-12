#!/data/data/com.termux/files/usr/bin/bash
# One-time/idempotent setup for the existing SocialAI-Zero checkout. Run in Termux:
#   bash video_studio/scripts/termux_setup.sh
# Remotion renders inside proot Debian because it has no Android/bionic build.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STUDIO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
STUDIO_REAL="$(readlink -f "$STUDIO_DIR")"
VIDEO_STUDIO_HOME="${VIDEO_STUDIO_HOME:-/root/video_studio}"
INSTALL_LOCAL_TTS="${INSTALL_LOCAL_TTS:-1}"

case "$STUDIO_REAL" in
  /sdcard/*|/storage/emulated/0/*)
    STUDIO_MODE=debian-copy
    ;;
  *)
    STUDIO_MODE=bind-mount
    ;;
esac
printf 'Studio source: %s\nDebian home: %s\nMode: %s\n' \
  "$STUDIO_REAL" "$VIDEO_STUDIO_HOME" "$STUDIO_MODE"

pkg update -y
pkg install -y proot-distro git curl termux-api
termux-setup-storage || true
proot-distro install debian || true

INNER="${TMPDIR:-$PREFIX/tmp}/socialai_video_setup_inner.sh"
cat > "$INNER" <<'INNER_EOF'
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y curl ca-certificates git ffmpeg python3 python3-pip python3-venv \
  nodejs npm chromium fonts-montserrat fonts-noto-color-emoji procps unzip time

if [ "$STUDIO_MODE" = "debian-copy" ]; then
  mkdir -p "$VIDEO_STUDIO_HOME"
  tar --exclude='./.env' --exclude='./.git' --exclude='./node_modules' \
    --exclude='./build' --exclude='./out' --exclude='./logs' \
    --exclude='./scripts/__pycache__' --exclude='./public/audio' \
    --exclude='./public/hero.*' --exclude='./public/broll.mp4' \
    --exclude='./public/avatar.jpg' --exclude='./voice/*.wav' \
    --exclude='./voice/*.onnx' --exclude='./voice/*.onnx.json' \
    -C /saz_studio -cf - . | tar -C "$VIDEO_STUDIO_HOME" -xf -
fi
cd "$VIDEO_STUDIO_HOME"

python3 -m venv "$HOME/venv"
"$HOME/venv/bin/pip" install --upgrade pip
"$HOME/venv/bin/pip" install requests "edge-tts>=7.0.0" scipy
if [ "$INSTALL_LOCAL_TTS" = "1" ]; then
  "$HOME/venv/bin/pip" install pocket-tts faster-whisper || \
    echo "WARNING: local TTS install failed; edge-tts remains available"
  "$HOME/venv/bin/pip" install piper-tts || true
  "$HOME/venv/bin/python" -c "from pocket_tts import TTSModel; TTSModel.load_model()" || true
  "$HOME/venv/bin/python" -c "from faster_whisper import WhisperModel; WhisperModel('tiny.en', device='cpu', compute_type='int8')" || true
fi

npm install || npm install --no-bin-links
mkdir -p logs build out
echo "--- versions ---"
node -v
npm -v
ffmpeg -version | head -1
chromium --version || true
INNER_EOF

PROOT_ARGS=(login debian --shared-tmp --bind "$STUDIO_REAL:/saz_studio")
if [ "$STUDIO_MODE" = "bind-mount" ]; then
  PROOT_ARGS+=(--bind "$STUDIO_REAL:$VIDEO_STUDIO_HOME")
fi
proot-distro "${PROOT_ARGS[@]}" -- env \
  VIDEO_STUDIO_HOME="$VIDEO_STUDIO_HOME" \
  STUDIO_MODE="$STUDIO_MODE" \
  INSTALL_LOCAL_TTS="$INSTALL_LOCAL_TTS" \
  bash "$INNER"
rm -f "$INNER"

cat <<MSG

Setup complete; no repository was cloned and no scheduler was installed.
Mode: $STUDIO_MODE
Debian studio: $VIDEO_STUDIO_HOME

Set secrets only on the phone. The integrated build reads SOCIALAI_ENV_FILE or
its parent SocialAI-Zero .env. In debian-copy mode, set SOCIALAI_ENV_FILE to the
bound phone configuration when running a job; never copy secrets to the PC.
After a USB source update in debian-copy mode, re-run this setup script to
refresh the Debian source copy. Dependencies and voice samples stay phone-local.
MSG
