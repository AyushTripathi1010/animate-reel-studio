#!/usr/bin/env bash
# Copy the subset of repo assets the Space needs into hf_space/assets/.
# Run this from the repo root BEFORE pushing hf_space/ to Hugging Face.
# When running `streamlit run hf_space/app.py` locally, this script is NOT
# required — the app falls back to the originals one level up.

set -euo pipefail

cd "$(dirname "$0")"
DEST="assets"

rm -rf "$DEST"
mkdir -p "$DEST/characters/sheets" "$DEST/characters/design" "$DEST/pack_kit/characters" "$DEST/samples/v2"

cp ../characters/*.yaml                  "$DEST/characters/"
cp ../characters/sheets/*.png            "$DEST/characters/sheets/"
cp ../characters/design/*.md             "$DEST/characters/design/" 2>/dev/null || true
cp ../characters/design/*.png            "$DEST/characters/design/" 2>/dev/null || true
cp ../pack_kit/characters/*.md           "$DEST/pack_kit/characters/"
cp ../samples/*_sample.yaml              "$DEST/samples/"           2>/dev/null || true
cp ../samples/v2/*.yaml                  "$DEST/samples/v2/"

echo "Synced into $DEST/:"
find "$DEST" -maxdepth 3 -type d | sort
echo
echo "Total files: $(find "$DEST" -type f | wc -l | tr -d ' ')"
