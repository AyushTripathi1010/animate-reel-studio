#!/bin/bash
# Reel Studio one-time setup. Safe to run again: every step skips what is already done.
#   bash setup.sh             run every step
#   bash setup.sh <step>...   run some steps: brew uv app svara svara-model seedvc seedvc-models iso manim voices
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
export HOMEBREW_NO_AUTO_UPDATE=1
SEEDVC_REPO="https://github.com/Plachtaa/seed-vc"
SEEDVC_COMMIT="51383efd921027683c89e5348211d93ff12ac2a8"

say() { printf '\n==> %s\n' "$*"; }

step_brew() {
  command -v brew >/dev/null || { echo "Install Homebrew first: https://brew.sh"; exit 1; }
  for pkg in git ffmpeg cairo pkg-config gh portaudio; do
    if brew list --versions "$pkg" >/dev/null 2>&1; then echo "ok: $pkg"; else say "brew install $pkg"; brew install "$pkg"; fi
  done
}

step_uv() {
  if command -v uv >/dev/null; then echo "ok: uv $(uv --version)"; else say "brew install uv"; brew install uv; fi
}

step_app() {
  step_uv
  [ -x app-env/bin/python ] || { say "creating app-env"; uv venv -p 3.11 app-env; }
  say "app-env packages"
  VIRTUAL_ENV="$PWD/app-env" uv pip install -r app/requirements.txt
}

step_svara() {
  step_uv
  [ -x svara-env/bin/python ] || { say "creating svara-env"; uv venv -p 3.11 svara-env; }
  say "svara-env packages"
  VIRTUAL_ENV="$PWD/svara-env" uv pip install "mlx-audio[tts]" soundfile numpy
}

step_svara_model() {
  [ -x svara-env/bin/python ] || step_svara
  say "downloading / checking the Svara model (about 6.6 GB the first time)"
  svara-env/bin/python -c "from mlx_audio.tts.utils import load_model; load_model('mlx-community/svara-tts-v1'); print('svara model ready')"
}

step_seedvc() {
  step_uv
  if [ ! -d seed-vc/.git ]; then
    say "cloning Seed-VC"
    git clone "$SEEDVC_REPO" seed-vc
  fi
  if [ "$(git -C seed-vc rev-parse HEAD)" != "$SEEDVC_COMMIT" ]; then
    say "pinning Seed-VC to $SEEDVC_COMMIT"
    git -C seed-vc fetch --quiet origin || true
    git -C seed-vc checkout --quiet "$SEEDVC_COMMIT"
  fi
  [ -x seed-vc/.venv/bin/python ] || { say "creating seed-vc/.venv"; uv venv -p 3.10 seed-vc/.venv; }
  say "seed-vc packages (torch 2.8 pinned; newer torchaudio needs torchcodec to save audio)"
  local req; req="$(mktemp)"
  grep -v -E '^(--extra-index-url|torch|torchvision|torchaudio)([ =<>]|$)' seed-vc/requirements-mac.txt > "$req"
  VIRTUAL_ENV="$PWD/seed-vc/.venv" uv pip install torch==2.8.0 torchaudio==2.8.0 torchvision==0.23.0 -r "$req"
  rm -f "$req"
}

step_seedvc_models() {
  [ -x seed-vc/.venv/bin/python ] || step_seedvc
  say "downloading / checking Seed-VC models"
  (cd seed-vc && PYTORCH_ENABLE_MPS_FALLBACK=1 .venv/bin/python -c "
import inference
from types import SimpleNamespace as N
inference.load_models(N(fp16=False, f0_condition=False, checkpoint=None, config=None))
print('seed-vc models ready')")
}

step_iso() {
  # Apple voice isolation (AUSoundIsolation) as a command line filter, used by the clean step.
  command -v swiftc >/dev/null || { echo "swiftc missing: install the Xcode command line tools (xcode-select --install)"; exit 1; }
  if [ -x tools/iso/iso ] && [ tools/iso/iso -nt tools/iso/iso.swift ]; then echo "ok: tools/iso/iso"; return; fi
  say "building tools/iso/iso"
  swiftc -O tools/iso/iso.swift -o tools/iso/iso.tmp
  mv tools/iso/iso.tmp tools/iso/iso
  echo "ok: tools/iso/iso"
}

step_manim() {
  # Optional: Manim Community in its own venv for data-insert shots (engine/inserts.py renders them through
  # tools/manim/insert_scene.py). Without it the same inserts are drawn by the built-in cairo templates.
  step_uv
  [ -x tools/manim/.venv/bin/python ] || { say "creating tools/manim/.venv"; uv venv -p 3.11 tools/manim/.venv; }
  if tools/manim/.venv/bin/python -c "import manim, sys; sys.exit(0 if manim.__version__.startswith('0.22') else 1)" 2>/dev/null; then
    echo "ok: manim $(tools/manim/.venv/bin/python -c 'import manim; print(manim.__version__)')"; return
  fi
  say "installing manim 0.22 into tools/manim/.venv"
  VIRTUAL_ENV="$PWD/tools/manim/.venv" uv pip install "manim==0.22.1"
}

step_voices() {
  [ -x svara-env/bin/python ] || step_svara
  say "creating the original four voices (skips ones that exist)"
  for pair in "bunty:Hindi (Male)" "pappu:Bhojpuri (Male)" "sir:Maithili (Male)" "principal:Marathi (Male)"; do
    id="${pair%%:*}"; spk="${pair#*:}"
    if [ -f "voices/$id.wav" ]; then echo "ok: voices/$id.wav"; continue; fi
    svara-env/bin/python workers/make_voice.py --speaker "$spk" --out "voices/$id.wav" \
      --text "अरे भाई, कल क्लास में क्या हुआ पता है? मैं तो बस चुपचाप बैठा था, और अचानक सर ने मेरा नाम ले लिया!"
  done
}

run_step() {
  case "$1" in
    brew) step_brew ;;
    uv) step_uv ;;
    app) step_app ;;
    svara) step_svara ;;
    svara-model) step_svara_model ;;
    seedvc) step_seedvc ;;
    seedvc-models) step_seedvc_models ;;
    iso) step_iso ;;
    manim) step_manim ;;
    voices) step_voices ;;
    *) echo "unknown step: $1 (brew uv app svara svara-model seedvc seedvc-models iso manim voices)"; exit 2 ;;
  esac
}

if [ $# -eq 0 ]; then
  for s in brew uv app svara seedvc svara-model seedvc-models voices; do run_step "$s"; done
  (run_step iso) || echo "(optional) the Apple voice cleaner was not built; the ffmpeg cleaner is used instead"
  (run_step manim) || echo "(optional) Manim was not installed; data inserts use the built-in templates"
  say "Done. Start the app with: ./run.sh"
else
  for s in "$@"; do run_step "$s"; done
fi
