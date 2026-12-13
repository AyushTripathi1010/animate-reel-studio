#!/bin/bash
# Run once: bash setup.sh
set -e
cd "$(dirname "$0")"
command -v brew >/dev/null || { echo "Install Homebrew first: https://brew.sh"; exit 1; }
brew install python@3.10 git ffmpeg cairo pkg-config
PY="$(brew --prefix python@3.10)/bin/python3.10"

[ -d svara-env ] || "$PY" -m venv svara-env
svara-env/bin/pip install "mlx-audio[tts]" soundfile sounddevice numpy pycairo

[ -d seed-vc ] || git clone https://github.com/Plachtaa/seed-vc
[ -d seed-vc/.venv ] || "$PY" -m venv seed-vc/.venv
seed-vc/.venv/bin/pip install -r seed-vc/requirements-mac.txt

svara-env/bin/python make_voices.py
echo "Done. Listen to the files in voices/, then run: ./make.sh part1"
