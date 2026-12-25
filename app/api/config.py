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
    @property
    def roster(self) -> Path: return self.root / "roster"        # roster.yaml: role + domain tags per character
    @property
    def directions(self) -> Path: return self.root / "directions"  # <domain>.md direction briefs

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

# Bumped whenever the UI needs routes or fields an older API does not have: the UI compares it with
# GET /api/health and asks for a restart instead of breaking (the UI hot-reloads, the API does not).
API_VERSION = 5   # 5: the Props & screens library (app/api/library_api.py)

HOST = "127.0.0.1"
PORT = 8765

MB = 1024 * 1024
MAX_AUDIO_UPLOAD = 60 * MB          # one recording / reference voice
MAX_TEXT_UPLOAD = 2 * MB            # episode yaml/json/txt
MAX_ZIP_UPLOAD = 500 * MB           # zip of recordings / episode pack
MAX_ZIP_ENTRIES = 2000
MAX_ZIP_TOTAL = 1024 * MB           # total uncompressed size
MAX_ZIP_RATIO = 200                 # per entry compression ratio (zip bomb guard)

# ---------------------------------------------------------------- My sounds (docs/SOUND_LIBRARY_SPEC.md 3.1)
SOUND_MAX_UPLOAD = 500 * MB          # one file (phone videos are big; only the audio track is read)
SOUND_MAX_FILES = 50                 # files per request
SOUND_ZIP_MAX_ENTRIES = 300          # sound zips (safety.check_zip max_entries)
SOUND_ZIP_MAX_TOTAL = 1024 * MB      # uncompressed total; MAX_ZIP_RATIO bomb guard as for other zips
SOUND_MAX_INPUT_S = 3 * 3600         # probed duration above this -> refused ("cut it shorter first")
SOUND_DECODE_WINDOW_S = 600          # at most 10 min decoded, from `offset`
SOUND_MIN_S = 0.05                   # shorter decoded audio -> refused
SOUND_PROBE_TIMEOUT_S = 20
SOUND_DECODE_TIMEOUT_S = 120
SOUND_DECODE_CPU_S = 120             # RLIMIT_CPU of the ffmpeg child
SOUND_DECODE_FSIZE = 200 * MB        # RLIMIT_FSIZE of the ffmpeg child (600 s x 48 kHz x 2 B = 57.6 MB)
SOUND_MAX_RECORDING_S = 120          # recorder upper bound (UI default 30)
SOUND_DRAFT_TTL_S = 48 * 3600
SOUND_MAX_DRAFTS = 200
SOUND_DRAFTS_MAX_BYTES = 3 * 1024 * MB
SOUND_LIBRARY_MAX = 5000
SOUND_TRASH_DAYS = 30
# demuxers ffprobe / ffmpeg may use (no playlists, concat lists, image or device demuxers); mpegts: some phones
SOUND_DEMUXERS = ("wav", "w64", "aiff", "mp3", "aac", "flac", "ogg", "mov", "matroska", "webm", "amr", "amrnb",
                  "amrwb", "caf", "asf", "au", "ac3", "eac3", "mpegts")
SOUND_DECODERS = ("pcm_s8", "pcm_u8", "pcm_s16le", "pcm_s16be", "pcm_s24le", "pcm_s24be", "pcm_s32le", "pcm_s32be",
                  "pcm_f32le", "pcm_f32be", "pcm_f64le", "pcm_f64be", "pcm_alaw", "pcm_mulaw", "adpcm_ima_wav",
                  "adpcm_ima_qt", "adpcm_ms", "mp3", "mp3float", "mp2", "mp2float", "aac", "aac_fixed", "aac_at",
                  "alac", "alac_at", "flac", "vorbis", "opus", "libopus", "amrnb", "amrwb", "amr_nb", "amr_wb",
                  "amr_nb_at", "wmav1", "wmav2", "wmapro", "ac3", "eac3", "gsm_ms")
# which zip entries are tried (each one is still probed); anything else in a sound zip is skipped
SOUND_EXTS = {".wav", ".wave", ".bwf", ".w64", ".aif", ".aiff", ".aifc", ".mp3", ".m4a", ".m4b", ".aac", ".adts",
              ".flac", ".ogg", ".oga", ".opus", ".amr", ".awb", ".3gp", ".3g2", ".webm", ".weba", ".caf", ".wma",
              ".asf", ".au", ".snd", ".mp4", ".mov", ".mkv", ".mka", ".ac3", ".ts"}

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
# engine per style: "dfn" (DeepFilterNet3, svara-env MLX) | "mossformer2" (svara-env MLX) | "iso" (Apple voice
# isolation, tools/iso/iso) | "afftdn" (ffmpeg) | "off". Bake-off winner (docs/VOICE_BAKEOFF.md): DeepFilterNet for
# normal and loud takes, MossFormer2 for whispers (DeepFilterNet removes whispers). REEL_CLEAN_ENGINE, when set,
# overrides every style (ops / tests). An engine that is not installed falls back (pipeline.clean_cfg):
# dfn -> mossformer2 -> iso -> afftdn; mossformer2 -> iso -> afftdn. Any change re-cleans (and so re-converts) the
# affected lines once, because the settings are part of each cleaned take's fingerprint.
CLEAN_DEFAULTS = {
    "engine": "auto",
    "styles": {
        "normal": {"engine": "dfn", "iso_mix": 100, "afftdn_nr": 10},
        "loud": {"engine": "dfn", "iso_mix": 100, "afftdn_nr": 10},
        "whisper": {"engine": "mossformer2", "iso_mix": 70, "afftdn_nr": 6},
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
CLEAN_ENGINES = ("dfn", "iso", "mossformer2", "afftdn", "off")
MOSSFORMER2_MODEL = "starkdmi/MossFormer2-SE-fp16"
DFN_MODEL = "mlx-community/DeepFilterNet-mlx"
ML_CLEANERS = {"dfn": ("deepfilternet", DFN_MODEL), "mossformer2": ("mossformer2_se", MOSSFORMER2_MODEL)}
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
