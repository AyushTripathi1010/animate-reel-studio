"""Paths and limits. Everything is relative to the project root.

Set REEL_STUDIO_ROOT to point the API at another folder (the tests do this).
"""
from __future__ import annotations

import os
import shlex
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
    @property
    def clean(self) -> Path: return self.root / "clean"          # cleaned takes + records
    @property
    def state(self) -> Path: return self.root / "state"          # studio.json (never under episodes/)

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
    @property
    def iso_bin(self) -> Path: return self.code / "tools" / "iso" / "iso"
    @property
    def indic_ckpt_dir(self) -> Path: return self.code / "lab" / "ckpt" / "indic"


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
NOISE_RANGE_DB = 6.0      # "mostly noise": level range (p90 - p10 of 30 ms windows) below this ...
NOISE_FLATNESS = 0.3      # ... and a flat (hiss-like) spectrum

SVARA_LANGS = ["Hindi", "Bengali", "Marathi", "Telugu", "Kannada", "Tamil", "Malayalam", "Gujarati",
               "Punjabi", "Assamese", "Bhojpuri", "Magahi", "Maithili", "Chhattisgarhi", "Bodo", "Dogri",
               "Nepali", "Sanskrit"]
SVARA_SPEAKERS = [f"{l} ({g})" for l in SVARA_LANGS for g in ("Male", "Female")] + [
    "English (Indian) (Male)", "English (Indian) (Female)"]
DEFAULT_VOICE_TEXT = {
    "hindi": "अरे भाई, कल क्लास में क्या हुआ पता है? मैं तो बस चुपचाप बैठा था, और अचानक सर ने मेरा नाम ले लिया!",
    "english": "You won't believe what happened yesterday. I was just sitting quietly, and suddenly everyone turned to look at me!",
}

# ---------------------------------------------------------------- clean step (workers/clean_audio.py)
# engine: "auto" (= "iso" when tools/iso/iso is built, else "afftdn") | "iso" | "mossformer2" | "afftdn" | "off".
# Per style (normal | whisper | loud) the engine can be overridden and has its own strength.
# A voice bake-off picks the final values: change them here. Any change re-cleans (and so re-converts)
# the affected lines, because the settings are part of each cleaned take's fingerprint.
CLEAN_DEFAULTS = {
    "engine": os.environ.get("REEL_CLEAN_ENGINE") or "auto",
    "styles": {
        "normal": {"engine": None, "iso_mix": 100, "afftdn_nr": 10},
        "loud": {"engine": None, "iso_mix": 100, "afftdn_nr": 10},
        "whisper": {"engine": None, "iso_mix": 70, "afftdn_nr": 6},
    },
    "highpass_hz": 70,
    "afftdn_nf": -50,
    "peak_dbfs": -3.0,
    "max_gain_db": 12.0,
    "sample_rate": 44100,
    # silence trim: threshold = max(noise + above_noise_db, min(floor_dbfs, loudest - floor_rel_db)); never cut
    # more than (1 - min_keep) of the windows clearly above the noise (quiet whispers stay whole)
    "trim": {"window_ms": 30, "floor_dbfs": -45.0, "floor_rel_db": 40.0, "above_noise_db": 10.0, "min_keep": 0.6,
             "pre_ms": 120, "post_ms": 200},
}
CLEAN_ENGINES = ("iso", "mossformer2", "afftdn", "off")
MOSSFORMER2_MODEL = "starkdmi/MossFormer2-SE-fp16"
STYLES = ("normal", "whisper", "loud")

# ---------------------------------------------------------------- shared GPU
# Command prefix for every subprocess of a "gpu" queue job (Svara, Seed-VC, MossFormer2), so app jobs take
# turns with other model jobs on this machine. Empty = run directly. Example:
#   REEL_GPU_LOCK_CMD="python3 lab/tools/gpu_lock.py"   (an exclusive flock around the command)
# Relative paths are resolved against the project folder (jobs run in other folders, e.g. seed-vc/).
def _gpu_lock_cmd(text: str) -> list[str]:
    out = []
    for i, tok in enumerate(shlex.split(text or "")):
        if i and not os.path.isabs(tok) and not tok.startswith("-") and (PROJECT_DIR / tok).exists():
            tok = str(PROJECT_DIR / tok)
        out.append(tok)
    return out


GPU_LOCK_CMD: list[str] = _gpu_lock_cmd(os.environ.get("REEL_GPU_LOCK_CMD", ""))
GPU_LOCK_MAX_WAIT_S = 6 * 3600   # waiting this long for the GPU lock fails the job (the wait is not job time)

# ---------------------------------------------------------------- browser safety
# The API only answers requests addressed to these host names (blocks DNS rebinding), and refuses
# state-changing requests sent by a web page from another origin (only the local Studio UI may send them).
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def allowed_hosts() -> set[str]:
    extra = {h.strip() for h in os.environ.get("REEL_ALLOWED_HOSTS", "").split(",") if h.strip()}
    return set(LOCAL_HOSTS) | extra


# ---------------------------------------------------------------- autopilot timing (seconds)
CONVERT_QUIET_S = 15.0     # start converting after this long with no new take (or when all lines are recorded)
CLEAN_SETTLE_S = 1.0       # a take must be this old before it is cleaned
RENDER_SETTLE_S = 3.0      # wait after the last change before rendering
JOB_KEEP = 200             # job history: keep at most this many ...
JOB_KEEP_DAYS = 14         # ... and nothing older than this
