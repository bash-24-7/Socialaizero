#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
sudo apt-get update
sudo apt-get install -y --no-install-recommends ffmpeg chromium fonts-montserrat
python -m pip install --disable-pip-version-check -r requirements.txt
python -m pip install --disable-pip-version-check edge-tts
cd video_studio
npm ci
cd "$ROOT"
mkdir -p output/remote_jobs output/video_production
printf '%s\n' 'Codespaces studio dependencies installed. Configure encrypted secrets before submitting a job.'
