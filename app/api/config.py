"""Paths and limits. Everything is relative to the project root.

Set REEL_STUDIO_ROOT to point the API at another folder (the tests do this).
"""
from __future__ import annotations

import os
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]  # code location (engine/, workers/, venvs)


class Settings:
    def __init__(self, root: Path | None = None):
        self.root = Path(root or os.environ.get("REEL_STUDIO_ROOT") or PROJECT_DIR).resolve()
        self.code = PROJECT_DIR

    # data folders (under root)
    @property
    def episodes(self) -> Path: return self.root / "episodes"
    @property
    def characters(self) -> Path: return self.root / "characters"
    @property
    def presets(self) -> Path: return self.root / "presets"
    @property
    def voices(self) -> Path: return self.root / "voices"
    @property
    def raw(self) -> Path: return self.root / "raw"
    @property
    def converted(self) -> Path: return self.root / "converted"
    @property
    def videos(self) -> Path: return self.root / "videos"
    @property
    def jobs(self) -> Path: return self.root / "jobs"
    @property
    def assets_user(self) -> Path: return self.root / "assets" / "user"
    @property
    def tmp(self) -> Path: return self.root / "jobs" / "tmp"

    # model environments (under code dir)
    @property
    def svara_python(self) -> Path: return self.code / "svara-env" / "bin" / "python"
    @property
    def seedvc_dir(self) -> Path: return self.code / "seed-vc"
    @property
    def seedvc_python(self) -> Path: return self.code / "seed-vc" / ".venv" / "bin" / "python"
    @property
    def app_python(self) -> Path: return self.code / "app-env" / "bin" / "python"
    @property
    def workers(self) -> Path: return self.code / "workers"
    @property
    def setup_sh(self) -> Path: return self.code / "setup.sh"


settings = Settings()

HOST = "127.0.0.1"
PORT = 8765

MB = 1024 * 1024
MAX_AUDIO_UPLOAD = 60 * MB          # one recording / reference voice
MAX_TEXT_UPLOAD = 2 * MB            # episode yaml/json/txt
MAX_ZIP_UPLOAD = 500 * MB           # zip of recordings / episode pack
MAX_ZIP_ENTRIES = 2000
MAX_ZIP_TOTAL = 1024 * MB           # total uncompressed size
MAX_ZIP_RATIO = 200                 # per entry compression ratio (zip bomb guard)

AUDIO_EXTS = {".wav", ".m4a", ".mp3"}
PACK_AUDIO_EXTS = {".wav", ".m4a", ".mp3", ".ogg", ".flac", ".aac"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
DATA_EXTS = {".yaml", ".yml", ".json"}
IGNORED_EXTS = {".md", ".txt"}      # allowed in packs but not used (readme / notes)

# recording quality thresholds
SILENT_PEAK = 0.02
CLIP_LEVEL = 0.99
CLIP_FRACTION = 0.001
MIN_SECONDS = 0.3
MAX_SECONDS = 20.0

SVARA_LANGS = ["Hindi", "Bengali", "Marathi", "Telugu", "Kannada", "Tamil", "Malayalam", "Gujarati",
               "Punjabi", "Assamese", "Bhojpuri", "Magahi", "Maithili", "Chhattisgarhi", "Bodo", "Dogri",
               "Nepali", "Sanskrit"]
SVARA_SPEAKERS = [f"{l} ({g})" for l in SVARA_LANGS for g in ("Male", "Female")] + [
    "English (Indian) (Male)", "English (Indian) (Female)"]
DEFAULT_VOICE_TEXT = {
    "hindi": "अरे भाई, कल क्लास में क्या हुआ पता है? मैं तो बस चुपचाप बैठा था, और अचानक सर ने मेरा नाम ले लिया!",
    "english": "You won't believe what happened yesterday. I was just sitting quietly, and suddenly everyone turned to look at me!",
}
