"""Freshness of every line and the state of each Studio card (GET /api/episodes/{ep}/pipeline).

Pure reads + small records; the Director (director.py) acts on `decide()`. JSON shape: docs/PIPELINE_API.md.
"""
from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

from . import cast as castmod
from . import config, records, reels, store, vc_engines
from . import engine_bridge as eng
from .config import settings
from .jobs import is_active
from .records import hash_obj, read_record, sha1_cached, write_record
from .styles import infer_style

ORDER = ["setup", "episode", "cast", "record", "process", "render", "publish"]
ACTION_STATES = ("ready", "error", "stale", "paused")
BUSY_STATES = ("running", "waiting")
CLEAN_VERSION = 2   # 2: trim threshold follows the take's own level (quiet whispers kept)
USABLE = ("ok", "accepted")
SECONDS_PER_CONVERT = 8.0   # rough ETA per line (Seed-VC on an M-series Mac)
SECONDS_PER_CLEAN = 1.0

# Manual starts waiting for the Director: {ep: {"process": {"lines": [..] | None}, "render": {}, "now": bool}}
RUN_REQUESTS: dict[str, dict] = {}
REQ_LOCK = threading.RLock()


# ------------------------------------------------------------------ clean settings
_ML: dict = {"v": None}
CLEAN_FALLBACK = {"dfn": ("mossformer2", "iso", "afftdn"), "mossformer2": ("iso", "afftdn"), "iso": ("afftdn",)}


def _probe_ml_cleaners() -> frozenset:
    """Which MLX cleaners (config.ML_CLEANERS) can run here: svara-env with the mlx_audio model package and the
    model in the Hugging Face cache (the worker runs offline). REEL_ML_CLEANERS="dfn,mossformer2" (or "") pins it."""
    env = os.environ.get("REEL_ML_CLEANERS")
    if env is not None:
        return frozenset(x.strip() for x in env.split(",") if x.strip())
    if not settings.svara_python.exists():
        return frozenset()
    from .setup_status import _hf_cached, hf_hub_dir
    sites = list((settings.code / "svara-env" / "lib").glob("python*/site-packages/mlx_audio/sts/models"))
    hub = hf_hub_dir()
    return frozenset(name for name, (pkg, model) in config.ML_CLEANERS.items()
                     if any((d / pkg).is_dir() for d in sites) and _hf_cached(hub, model))


def ml_cleaners() -> frozenset:
    """Cached for the life of the process (no TTL): a cleaner that comes and goes would change every clean
    fingerprint and make Autopilot re-clean and re-convert every reel. A restart picks up an install."""
    if _ML["v"] is None:
        _ML["v"] = _probe_ml_cleaners()
    return _ML["v"]


def dfn_available() -> bool:
    return "dfn" in ml_cleaners()


def clean_available(engine: str) -> bool:
    if engine in config.ML_CLEANERS:
        return engine in ml_cleaners()
    if engine == "iso":
        return settings.iso_bin.exists()   # tools/iso/iso (./setup.sh iso)
    return True


def clean_cfg(style: str) -> dict:
    """Resolved clean settings for a line style (config.CLEAN_DEFAULTS; REEL_CLEAN_ENGINE overrides every
    style). An engine that is not installed falls back along CLEAN_FALLBACK."""
    d = config.CLEAN_DEFAULTS
    st = d["styles"].get(style) or d["styles"]["normal"]
    engine = os.environ.get("REEL_CLEAN_ENGINE") or st.get("engine") or d.get("engine") or "auto"
    if engine not in config.CLEAN_ENGINES:  # "auto" (or a typo): the best classic one that is installed
        engine = "iso"
    engine = next((e for e in (engine, *CLEAN_FALLBACK.get(engine, ())) if clean_available(e)), "afftdn")
    cfg = {"engine": engine, "highpass_hz": d["highpass_hz"], "peak_dbfs": d["peak_dbfs"],
           "max_gain_db": d["max_gain_db"], "sample_rate": d["sample_rate"], "trim": dict(d["trim"])}
    if engine == "iso":
        cfg["iso_mix"] = st.get("iso_mix", 100)
    elif engine == "afftdn":
        cfg.update(afftdn_nr=st.get("afftdn_nr", 10), afftdn_nf=d["afftdn_nf"])
    elif engine == "mossformer2":
        cfg["model"] = config.MOSSFORMER2_MODEL
    elif engine == "dfn":
        cfg["model"] = config.DFN_MODEL
    return cfg


def clean_cfg_hash(cfg: dict) -> str:
    return hash_obj({"v": CLEAN_VERSION, **cfg})[:16]


# ------------------------------------------------------------------ context (per compute call)
class Ctx:
    """Caches for one pass: studio state, active jobs of the episode, voice meta per character."""

    def __init__(self, ep: str | None, st: dict | None = None, active: list[dict] | None = None):
        self.ep = ep
        self.st = st if st is not None else records.load_state()
        if active is None:
            active = []
            if ep:
                from .runtime import jobs
                active = [d for d in jobs().list(episode=ep, limit=200) if is_active(d)]
        self.active = active
        self._voice: dict[str, dict] = {}

    def voice(self, cid: str) -> dict:
        if cid not in self._voice:
            try:
                self._voice[cid] = store.voice_meta(cid)
            except Exception:  # noqa: BLE001
                self._voice[cid] = {"exists": False, "locked": False, "engine": vc_engines.DEFAULT,
                                    "engine_opts": dict(vc_engines.DEFAULT_OPTS), "styles": {}}
        return self._voice[cid]

    def job_lines(self, kind: str) -> set[str]:
        out = set()
        for d in self.active:
            if d.get("kind") == kind:
                out.update((d.get("params") or {}).get("lines") or [])
        return out

    def active_job(self, *kinds: str) -> dict | None:
        hits = [d for d in self.active if d.get("kind") in kinds]
        hits.sort(key=lambda d: (d.get("status") != "running", d.get("created", 0)))
        return hits[0] if hits else None


# ------------------------------------------------------------------ one line
def conv_expect(ep: str, shot: dict, style: str, clean_fresh: bool, raw_sha: str | None,
                ctx: Ctx) -> tuple[dict | None, Path | None, str]:
    """Expected converted-record fingerprint now (None when the speaker has no voice)."""
    spk = shot.get("speaker")
    vpath, vstyle = store.voice_for_line(spk, style)
    vsha = sha1_cached(vpath)
    if vsha is None:
        return None, None, vstyle
    vm = ctx.voice(spk)
    engine = vm.get("engine") or vc_engines.DEFAULT
    opts = vm.get("engine_opts") or {}
    if clean_fresh:
        src_kind, src_sha = "clean", sha1_cached(store.clean_path(ep, shot["id"]))
    else:
        src_kind, src_sha = "raw", raw_sha
    exp = {"src_kind": src_kind, "src_sha1": src_sha, "voice_sha1": vsha, "voice_style": vstyle,
           "speaker": spk, "engine": engine, "opts_hash": vc_engines.opts_hash(engine, opts)}
    if vm.get("fx_hash"):  # the character's line effect (absent when none: older records stay fresh)
        exp["fx_hash"] = vm["fx_hash"]
    return exp, vpath, vstyle


CONV_KEYS = ("src_kind", "src_sha1", "voice_sha1", "speaker", "engine", "opts_hash", "fx_hash")
BASE_KEYS = tuple(k for k in CONV_KEYS if k != "fx_hash")   # the Seed-VC part (before the line effect)


def dry_matches(rec: dict | None, exp: dict | None) -> bool:
    """A record (converted line without effect, or its .dry copy) is the Seed-VC output this line needs now."""
    return bool(rec and exp) and not rec.get("invalid") and not rec.get("legacy") and not rec.get("fx_hash") \
        and all(rec.get(k) == exp.get(k) for k in BASE_KEYS)


def conv_matches(rec: dict | None, exp: dict | None, raw_sha: str | None) -> bool:
    if not rec or not exp or rec.get("invalid"):
        return False
    same = all(rec.get(k) == exp.get(k) for k in ("voice_sha1", "speaker", "engine", "opts_hash", "fx_hash"))
    if rec.get("legacy"):  # converted before records existed: accepted while its take and voice are unchanged
        return same and rec.get("src_sha1") == raw_sha
    return same and all(rec.get(k) == exp.get(k) for k in CONV_KEYS)


def line_state(ep: str, shot: dict, ctx: Ctx | None = None) -> dict:
    """{id, speaker, style, dialogue, direction, raw: missing|ok|warn|accepted, quality,
        clean: missing|stale|fresh|running|failed, voice: missing|stale|fresh|running|failed, error, ...internal}"""
    ctx = ctx or Ctx(ep)
    lid, spk = shot["id"], shot.get("speaker")
    style = infer_style(shot)
    d = {"id": lid, "speaker": spk, "style": style, "dialogue": shot.get("dialogue", ""),
         "direction": shot.get("direction", ""), "raw": "missing", "quality": None, "clean": "missing",
         "voice": "missing", "error": None, "raw_sha1": None, "raw_mtime": None, "clean_fp": None,
         "conv_fp": None, "conv_exp": None, "voice_style": None, "has_voice": False}
    raw, cp, conv = store.raw_path(ep, lid), store.clean_path(ep, lid), store.conv_path(ep, lid)
    raw_sha = sha1_cached(raw)
    if raw_sha:
        d["raw_sha1"] = raw_sha
        try:
            d["raw_mtime"] = raw.stat().st_mtime
        except OSError:
            pass
        q = records.quality_cached(raw)
        d["quality"] = q
        acc = ((ctx.st.get("accepted") or {}).get(ep) or {}).get(lid)
        d["raw"] = "ok" if not q.get("warnings") else ("accepted" if acc == raw_sha else "warn")

    # clean
    cfg = clean_cfg(style)
    ch = clean_cfg_hash(cfg)
    crec = read_record(cp)
    cexists = cp.exists()
    clean_fresh = bool(raw_sha and cexists and crec and not crec.get("invalid")
                       and crec.get("src_sha1") == raw_sha and crec.get("cfg_hash") == ch)
    d["clean_fp"] = f"{raw_sha}:{ch}" if raw_sha else None
    d["clean_cfg"] = cfg
    d["clean"] = "fresh" if clean_fresh else ("stale" if cexists else "missing")
    if lid in ctx.job_lines("clean"):
        d["clean"] = "running"
    elif not clean_fresh and raw_sha and records.is_failed(ctx.st, ep, "clean", lid, d["clean_fp"]):
        d["clean"] = "failed"
        d["error"] = (records.failed_memo(ctx.st, ep, "clean", lid) or {}).get("error")

    # voice
    exp, vpath, vstyle = conv_expect(ep, shot, style, clean_fresh, raw_sha, ctx) if spk else (None, None, "normal")
    d["has_voice"] = exp is not None
    d["voice_style"] = vstyle if exp else None
    d["voice_path"] = str(vpath) if vpath else None
    d["conv_exp"] = exp
    d["conv_fp"] = hash_obj(exp)[:16] if exp and raw_sha else None
    fresh = False
    if conv.exists():
        rec = read_record(conv)
        if rec is None and exp and raw_sha:
            rec = _legacy_accept(raw, conv, vpath, exp, raw_sha)
        fresh = bool(raw_sha) and conv_matches(rec, exp, raw_sha)
        d["voice"] = "fresh" if fresh else "stale"
    if lid in ctx.job_lines("convert"):
        d["voice"] = "running"
    elif not fresh and d["conv_fp"] and records.is_failed(ctx.st, ep, "convert", lid, d["conv_fp"]):
        d["voice"] = "failed"
        d["error"] = (records.failed_memo(ctx.st, ep, "convert", lid) or {}).get("error")
    return d


def _legacy_accept(raw: Path, conv: Path, voice: Path | None, exp: dict, raw_sha: str) -> dict | None:
    """A converted file from before records existed counts as fresh when it is newer than its take and
    voice; a legacy record is written so the decision sticks (and survives renames)."""
    try:
        newest = max(raw.stat().st_mtime, voice.stat().st_mtime if voice and voice.exists() else 0)
        if conv.stat().st_mtime < newest:
            return None
    except OSError:
        return None
    # never claims a line effect: a file from before records was not made with one
    rec = {**{k: v for k, v in exp.items() if k != "fx_hash"}, "src_kind": "raw", "src_sha1": raw_sha,
           "legacy": True, "time": time.time()}
    try:
        write_record(conv, rec)
    except OSError:
        pass
    return rec


def ensure_legacy_record(ep: str, lid: str, speaker_guess: str | None) -> None:
    """Before a rename (renumber): pin a record on a converted file that has none, using the speaker the
    file was made for (from its old id), so the renamed file cannot pass as another speaker's audio."""
    conv = store.conv_path(ep, lid)
    if not conv.exists() or read_record(conv) is not None:
        return
    raw = store.raw_path(ep, lid)
    raw_sha = sha1_cached(raw)
    ok = False
    if raw_sha and speaker_guess:
        try:
            vpath = store.voice_wav(speaker_guess)
            vsha = sha1_cached(vpath)
            ok = bool(vsha) and conv.stat().st_mtime >= max(raw.stat().st_mtime, vpath.stat().st_mtime)
        except Exception:  # noqa: BLE001
            ok = False
    if ok:
        engine = vc_engines.DEFAULT
        write_record(conv, {"src_kind": "raw", "src_sha1": raw_sha, "voice_sha1": vsha, "voice_style": "normal",
                            "speaker": speaker_guess, "engine": engine,
                            "opts_hash": vc_engines.opts_hash(engine, {}), "legacy": True, "time": time.time()})
    else:
        write_record(conv, {"invalid": True, "speaker": speaker_guess, "time": time.time()})


def invalidate(wav: Path) -> None:
    """Mark audio as out of date (force a redo) without deleting it."""
    if Path(wav).exists():
        rec = read_record(wav) or {}
        write_record(wav, {**rec, "invalid": True, "time": time.time()})


# ------------------------------------------------------------------ render fingerprint
def _strip_beeps(obj):
    if isinstance(obj, dict):
        return {k: _strip_beeps(v) for k, v in obj.items() if k != "beep"}
    if isinstance(obj, list):
        return [_strip_beeps(v) for v in obj]
    return obj


def has_beeps(data: dict) -> bool:
    return any(s.get("beep") for s in data.get("shots") or [] if isinstance(s, dict))


def wanted_variants(data: dict) -> list[str]:
    return ["uncensored", "clean"] if has_beeps(data) else ["uncensored"]


def _chars_sha(data: dict) -> str:
    ids = list(dict.fromkeys(list(data.get("characters") or [])
                             + [s.get("speaker") for s in data.get("shots") or [] if isinstance(s, dict)
                                and s.get("speaker")]))
    out = {}
    for cid in ids:
        try:
            c = store.load_character(cid)
            c = {k: v for k, v in c.items() if k != "voice"} if isinstance(c, dict) else c
            out[str(cid)] = c
        except Exception as e:  # noqa: BLE001
            out[str(cid)] = f"error: {e}"
    return hash_obj(out)[:16]


def _preset_sha(data: dict) -> str | None:
    try:
        pre = eng.rooted("presets", "load_preset")(data.get("genre"))
        # without craft_version 2 the S1 craft keys are never read: hash the preset as it was before them, so old
        # reels keep their render fingerprint (an engine without render_view: the whole preset, as before S1)
        view = getattr(eng.get("presets"), "render_view", None)
        return hash_obj(view(pre, data) if view else pre)[:16]
    except Exception:  # noqa: BLE001
        return None


def _renderer_v() -> str | None:
    try:
        r = eng.get("render")
    except Exception:  # noqa: BLE001
        return None
    return str(getattr(r, "RENDERER_VERSION", None) or getattr(r, "__version__", None) or "1")


def _sounds_sha(data: dict) -> str | None:
    """My sounds an episode uses (engine/soundlib.sounds_sha): None for reels without library sounds, so their
    old render records (no such key) still match."""
    try:
        return eng.get("soundlib").sounds_sha(data, settings.root)
    except Exception:  # noqa: BLE001
        return None


_PIC_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def _pictures_sha(data: dict) -> str | None:
    """The pack places and objects an episode uses (locations/_user/<id>.yaml + assets/locations/<id>/*.png,
    props/_user/<id>.yaml + assets/props/<id>.png): a new or replaced pack picture makes the video out of date
    (Update video). None for reels that use none, so their old render records (no such key) still match."""
    words: set[str] = set()

    def walk(x):
        if isinstance(x, str):
            if _PIC_ID.match(x):
                words.add(x)
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(data.get("shots") or [])
    root = Path(settings.root)
    parts = []
    for w in sorted(words):
        for doc, files in ((root / "locations" / "_user" / f"{w}.yaml",
                            sorted((root / "assets" / "locations" / w).glob("*.png"))),
                           (root / "props" / "_user" / f"{w}.yaml", [root / "assets" / "props" / f"{w}.png"])):
            if not doc.is_file():
                continue
            for f in [doc, *files]:
                try:
                    stt = f.stat()
                    parts.append((str(f.relative_to(root)), stt.st_size, stt.st_mtime_ns))
                except (OSError, ValueError):
                    pass
    return hash_obj(parts)[:16] if parts else None


def render_expect(data: dict, audio: dict[str, str | None], audio_kind: str = "converted") -> dict:
    """{variant: fingerprint} for the variants this episode wants."""
    base = {"chars_sha": _chars_sha(data), "preset_sha": _preset_sha(data), "renderer_v": _renderer_v(),
            "audio": dict(audio), "audio_kind": audio_kind, "sounds_sha": _sounds_sha(data),
            "pictures_sha": _pictures_sha(data)}
    out = {}
    for v in store.VARIANTS:
        ep_data = data if v == "clean" else _strip_beeps(data)
        out[v] = {**base, "episode_sha": hash_obj(ep_data)[:16]}
    return out


def render_summary(variants: list[str]) -> str:
    """'Up to date', or 'Up to date · uncensored + beeped' when there are two versions (one plain version is just
    the video: calling it 'uncensored' made a reel with no beeped words sound censored somewhere)."""
    if len(variants) < 2:
        return "Up to date"
    return "Up to date · " + " + ".join({"clean": "beeped"}.get(v, v) for v in variants)


RENDER_KEYS = ("episode_sha", "chars_sha", "preset_sha", "audio", "audio_kind", "renderer_v", "sounds_sha",
               "pictures_sha")


def render_matches(rec: dict | None, exp: dict) -> bool:
    return bool(rec) and all(rec.get(k) == exp.get(k) for k in RENDER_KEYS)


def read_render_record(ep: str) -> dict:
    return records.read_json(store.render_record_path(ep)) or {}


# ------------------------------------------------------------------ setup
_setup_cache: dict = {"t": 0.0, "root": None, "v": None}
SETUP_TTL = 5.0


def setup_state() -> dict:
    """setup_status.status(), cached a few seconds (it touches many paths)."""
    from . import setup_status
    now = time.time()
    c = _setup_cache
    if c["v"] is None or now - c["t"] > SETUP_TTL or c["root"] != settings.root:
        try:
            v = setup_status.status()
        except Exception as e:  # noqa: BLE001
            v = {"ready": False, "items": [{"key": "status", "label": f"Setup check failed: {e}", "ok": False,
                                            "fix": None, "group": "tools"}]}
        c.update(t=now, root=settings.root, v=v)
    return c["v"]


def clear_setup_cache() -> None:
    _setup_cache["v"] = None


# ------------------------------------------------------------------ whole episode
def _name(cid: str) -> str:
    try:
        return store.load_character(cid).get("name") or cid.title()
    except Exception:  # noqa: BLE001
        return cid.title()


def _look(cid: str) -> str | None:
    """Short hash of the character's look (everything but the voice block): avatar cache key."""
    try:
        c = store.load_character(cid)
        return hash_obj({k: v for k, v in c.items() if k != "voice"})[:10] if isinstance(c, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _reel_fields(ep: str, data: dict | None) -> dict:
    """sections.episode: domain (sidecar, or a guess from the genre), its label, notes, brief."""
    try:
        side = reels.load_sidecar(ep)
        dom, guessed = reels.reel_domain(ep, data, side)
        info = reels.domain_info(dom)
        return {"domain": dom, "domain_label": info["label"], "domain_guessed": guessed,
                "has_notes": reels.direction_path(ep).exists(), "brief": dom if info["brief"] else None}
    except Exception:  # noqa: BLE001
        return {"domain": None, "domain_label": None, "has_notes": False, "brief": None}


def _missing_sounds(ep: str, sids: list[str]) -> list[dict]:
    """[{id, name, shots: [3], can_restore, days_left}] for the deleted sounds a reel still uses."""
    if not sids:
        return []
    try:
        from . import sounds
        gone = {r["id"]: r for r in sounds.trash()}
    except Exception:  # noqa: BLE001
        gone = {}
    out = []
    for sid in sids:
        r = gone.get(sid) or {}
        shots = [n for u in r.get("used_in") or [] if u.get("ep") == ep for n in u.get("shot_n") or []]
        out.append({"id": sid, "name": r.get("name") or sid, "shots": shots, "in_trash": bool(r),
                    "can_restore": bool(r.get("can_restore")), "days_left": r.get("days_left")})
    return out


def analyse(ep: str | None, now: float | None = None, ctx: Ctx | None = None) -> dict:
    """Everything the cards and the Director need (internal shape; compute() turns it into the API JSON)."""
    now = time.time() if now is None else now
    ctx = ctx or Ctx(ep)
    A: dict = {"ep": ep, "now": now, "ctx": ctx, "st": ctx.st, "data": None, "errors": [], "lines": [],
               "setup": setup_state(), "exists": False}
    if ep:
        try:
            A["data"] = store.load_episode(ep)
            A["exists"] = True
        except store.NotFound:
            A["exists"] = False
        except Exception as e:  # noqa: BLE001
            A["errors"] = [str(e).splitlines()[0]]
            A["exists"] = True
            # a reel that only fails because it uses a deleted sound: keep its title and lines on screen (the
            # Story card offers Restore sound); every later step stays locked as for any script problem
            sids = store.missing_sound_ids(str(e))
            if sids:
                try:
                    A["view"] = store.load_episode_without_sounds(ep, sids)
                    A["missing_sounds"] = sids
                except Exception:  # noqa: BLE001
                    A.pop("view", None)
    data = A["data"]
    if data is not None:
        try:
            A["errors"] = store.validate(data, allow_empty=True)
        except Exception as e:  # noqa: BLE001
            A["errors"] = [f"Could not validate: {e}"]
        A["lines"] = [line_state(ep, s, ctx) for s in store.spoken_shots(data)]
    lines = A["lines"]
    A["autopilot"] = records.autopilot(ep, ctx.st) if ep else {"on": False, "process": True, "render": True}

    # cast: speakers, characters placed in shots, extras (reels.reel_cast); only speakers gate the flow
    rows = []
    if ep and data is not None:
        try:
            rows = reels.reel_cast(data, reels.load_sidecar(ep))
        except Exception:  # noqa: BLE001
            rows = [{"id": c, "source": "speaks", "lines": 0, "speaks": True}
                    for c in dict.fromkeys(l["speaker"] for l in lines if l["speaker"])]
    cast = []
    vjobs = []
    if rows:
        from .runtime import jobs
        vjobs = [d for d in jobs().list(active_only=True, limit=200) if d.get("kind") in ("voice", "whisperize")]
        lib = castmod.Lib()
        ros = castmod.load_roster()
        starred = set(castmod.load_my_voices())
    for r in rows:
        cid = r["id"]
        vm = ctx.voice(cid)
        styles = {s: {"exists": bool(((vm.get("styles") or {}).get(s) or {}).get("exists")),
                      "mtime": ((vm.get("styles") or {}).get(s) or {}).get("mtime")} for s in store.VOICE_STYLES}
        job = next((d for d in vjobs if (d.get("params") or {}).get("cid") == cid), None)
        engine = vm.get("engine") or vc_engines.DEFAULT
        try:
            vi = castmod.voice_info(cid, lib, vm)
        except Exception:  # noqa: BLE001
            vi = {"key": None, "persona": None, "library_id": None, "name": None, "in_library": False}
        ro = ros.get(cid) or {}
        cast.append({"id": cid, "name": _name(cid), "look": _look(cid), "mtime": vm.get("mtime"),
                     "role": ro.get("role"), "tags": ro.get("tags") or [],
                     "source": r["source"], "lines": r["lines"], "speaks": r["speaks"],
                     "has_voice": bool(vm.get("exists")),
                     "locked": bool(vm.get("locked")), "engine": engine,
                     "engine_label": vc_engines.ENGINES.get(engine, {}).get("label", engine),
                     "engine_installed": vc_engines.installed(engine),
                     "fx": vm.get("fx"),
                     "styles": styles,
                     "voice": {k: vi.get(k) for k in ("key", "library_id", "name", "persona", "in_library")}
                     | {"starred": bool(vi.get("library_id") in starred)},
                     "conflict": None,
                     "needs": sorted({l["style"] for l in lines if l["speaker"] == cid},
                                     key=store.VOICE_STYLES.index),
                     "job": job["id"] if job else None})
    shared = []   # [(a, b)] speakers sharing one voice
    for c in cast:
        key, persona = c["voice"]["key"], c["voice"]["persona"]
        same = [d["id"] for d in cast if d is not c and key and d["voice"]["key"] == key]
        near = [d["id"] for d in cast if d is not c and persona and d["voice"]["key"] != key
                and d["voice"]["persona"] == persona]
        if same:
            c["conflict"] = {"kind": "same_voice", "with": same}
            for d in cast:
                if d["id"] in same and c["speaks"] and d["speaks"] and (d["id"], c["id"]) not in shared:
                    shared.append((c["id"], d["id"]))
        elif near:
            c["conflict"] = {"kind": "same_persona", "with": near}
    A["cast"] = cast
    A["shared_voices"] = shared

    blockers = []
    if not A["setup"].get("ready"):
        blockers.append("Setup is not finished")
    if ep and data is not None:
        if A["errors"]:
            n = len(A["errors"])
            blockers.append(f"The script has {n} problem{'s' if n != 1 else ''}")
        if not lines:
            blockers.append("The script has no lines")
        names = {c["id"]: c["name"] for c in cast}
        for c in cast:
            if not c["speaks"]:
                continue
            if not c["has_voice"]:
                blockers.append(f"{c['name']} has no voice")
            elif not c["locked"]:
                blockers.append(f"{c['name']}'s voice is not locked")
            elif not c["engine_installed"]:
                blockers.append(f"{c['engine_label']} is not installed")
        for a_, b_ in shared:
            blockers.append(f"{names[a_]} and {names[b_]} share a voice")
    elif ep:
        blockers.append("Episode not found")
    else:
        blockers.append("No episode")
    A["blockers"] = blockers

    # timing + fingerprints
    raw_times = [l["raw_mtime"] for l in lines if l["raw_mtime"]]
    A["last_raw_change"] = max(raw_times) if raw_times else 0.0
    A["all_recorded"] = bool(lines) and all(l["raw"] != "missing" for l in lines)
    A["all_fresh"] = bool(lines) and all(l["voice"] == "fresh" for l in lines)
    usable = [l for l in lines if l["raw"] in USABLE]
    A["process_fp"] = hash_obj([(l["id"], l["clean_fp"], l["conv_fp"]) for l in usable])[:16]

    # render
    A["variants"] = wanted_variants(data) if data else ["uncensored"]
    A["render_rec"] = read_render_record(ep) if ep and data is not None else {}
    A["videos"] = {}
    A["stale_variants"] = []
    A["render_fp"] = None
    A["changed"] = []
    if ep and data is not None:
        audio = {l["id"]: sha1_cached(store.conv_path(ep, l["id"])) for l in lines}
        exp = render_expect(data, audio)
        A["render_exp"] = exp
        A["render_fp"] = hash_obj({v: exp[v] for v in A["variants"]})[:16]
        for v in store.VARIANTS:
            p = store.video_path(ep, v)
            ex = p.exists()
            fresh = ex and render_matches(A["render_rec"].get(v), exp[v])
            A["videos"][v] = {"exists": ex, "fresh": bool(fresh), "wanted": v in A["variants"],
                              "mtime": p.stat().st_mtime if ex else None, "size": p.stat().st_size if ex else None}
            if v in A["variants"] and not fresh:
                A["stale_variants"].append(v)
        old = (A["render_rec"].get("uncensored") or {}).get("audio") or {}
        if A["render_rec"].get("uncensored"):
            A["changed"] = [l["id"] for l in lines if old.get(l["id"]) != audio.get(l["id"])
                            or l["voice"] != "fresh"]
        conv_times = []
        for l in lines:
            try:
                conv_times.append(store.conv_path(ep, l["id"]).stat().st_mtime)
            except OSError:
                pass
        try:
            ep_mtime = store.episode_file(ep).stat().st_mtime
        except Exception:  # noqa: BLE001
            ep_mtime = 0.0
        A["last_change"] = max([ep_mtime, *conv_times])
    else:
        A["last_change"] = 0.0
    A["decide"] = decide(A, now)
    return A


def paused(st: dict, ep: str, stage: str, fp: str | None) -> bool:
    return bool(fp) and (st.get("paused") or {}).get(f"{ep}:{stage}") == fp


def decide(A: dict, now: float) -> dict:
    """What should start now (pure: no side effects). Used by the Director and to show 'Starts in N s'."""
    ep, ctx, st = A["ep"], A["ctx"], A["st"]
    out = {"clean": [], "convert": [], "render": [], "starts_in_s": None, "render_starts_in_s": None,
           "process_left": False, "render_left": False}
    if not ep or A["data"] is None:
        return out
    with REQ_LOCK:
        req = dict(RUN_REQUESTS.get(ep) or {})
    ap = A["autopilot"]
    blocked = bool(A["blockers"])
    auto_p = ap["on"] and ap["process"] and not blocked
    auto_r = ap["on"] and ap["render"] and not blocked
    active_clean = ctx.active_job("clean")
    active_conv = ctx.active_job("convert")
    active_render = ctx.active_job("render")
    lines = A["lines"]

    # a manual start ("process" / "render" in req) runs as if Autopilot were on, but never past a blocker
    # (an unlocked voice being changed, script errors, setup): the API answers 409 for those
    if (auto_p and not paused(st, ep, "process", A["process_fp"])) or ("process" in req and not blocked):
        sel = (req.get("process") or {}).get("lines")
        manual = "process" in req
        pool = [l for l in lines if l["raw"] in USABLE and (sel is None or l["id"] in sel)]
        clean_todo = [l for l in pool if l["clean"] in ("missing", "stale")]
        conv_todo = [l for l in pool if l["clean"] == "fresh" and l["has_voice"]
                     and l["voice"] in ("missing", "stale")]
        out["process_left"] = bool(clean_todo or conv_todo or active_clean or active_conv)
        if clean_todo and not active_clean:
            out["clean"] = [l["id"] for l in clean_todo
                            if manual or not l["raw_mtime"] or now - l["raw_mtime"] >= config.CLEAN_SETTLE_S]
        # convert waits for takes still being cleaned, so they go in one batch (Seed-VC loads its models once
        # per job); cleaning takes about a second per take
        if conv_todo and not active_conv and not (clean_todo or active_clean):
            quiet = now - A["last_raw_change"]
            if manual or req.get("now") or A["all_recorded"] or quiet >= config.CONVERT_QUIET_S:
                out["convert"] = [l["id"] for l in conv_todo]
            else:
                out["starts_in_s"] = round(max(0.0, config.CONVERT_QUIET_S - quiet), 1)
    if (auto_r and not paused(st, ep, "render", A["render_fp"])) or ("render" in req and not blocked):
        manual = "render" in req
        failed = records.is_failed(st, ep, "render", "all", A["render_fp"] or "")
        out["render_left"] = bool(A["stale_variants"]) or bool(active_render)
        if A["all_fresh"] and A["stale_variants"] and not (active_clean or active_conv or active_render) \
                and (manual or not failed):
            if manual or now - A["last_change"] >= config.RENDER_SETTLE_S:
                out["render"] = list(A["stale_variants"])
            else:
                out["render_starts_in_s"] = round(max(0.0, config.RENDER_SETTLE_S - (now - A["last_change"])), 1)
    return out


# ------------------------------------------------------------------ cards
def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _sections(A: dict, lite: bool) -> dict:
    ep, ctx, st, data, lines = A["ep"], A["ctx"], A["st"], A["data"], A["lines"]
    D = A["decide"]
    S: dict = {}

    # setup
    su = A["setup"]
    missing = [{"key": i["key"], "label": i["label"], "fix": i.get("fix")} for i in su.get("items", [])
               if not i.get("ok") and i.get("group") not in ("voices", "optional")]
    from .runtime import jobs
    setup_job = next(iter(jobs().list(kind="setup", active_only=True, limit=5)), None)
    S["setup"] = {"state": "running" if setup_job and missing else ("done" if su.get("ready") else "error"),
                  "missing": missing, "job": setup_job["id"] if setup_job else None}

    # episode
    if not ep or not A["exists"]:
        S["episode"] = {"state": "ready", "id": ep if A["exists"] else None, "title": None, "genre": None,
                        "lines": 0, "errors": [], "summary": None, "domain": None, "domain_label": None,
                        "has_notes": False, "brief": None}
    else:
        view = data if data is not None else A.get("view")
        n = len(lines) if data is not None else len(store.spoken_shots(view)) if view else 0
        state = "error" if A["errors"] else ("ready" if n == 0 else "done")
        title = (view or {}).get("title") or ep
        S["episode"] = {"state": state, "id": ep, "title": title, "genre": (view or {}).get("genre"), "lines": n,
                        "errors": A["errors"],
                        "missing_sounds": _missing_sounds(ep, A.get("missing_sounds") or []),
                        "summary": f"{title} · {_plural(n, 'line')}" + (f" · {view.get('genre')}" if view and
                                                                         view.get("genre") else ""),
                        **_reel_fields(ep, view)}
    ep_done = S["episode"]["state"] == "done"

    # cast (only speakers count; with no lines yet the card is open so voices can be picked early)
    cast = A["cast"]
    speakers = [c for c in cast if c["speaks"]]
    names = {c["id"]: c["name"] for c in cast}
    if not ep or not A["exists"] or A["errors"] or data is None:
        cstate = "locked"
    elif not lines:
        cstate = "ready"
    elif A["shared_voices"]:
        cstate = "error"
    else:
        todo = [c for c in speakers if not (c["has_voice"] and c["locked"])]
        if not todo:
            cstate = "done"
        elif any(not c["job"] for c in todo):
            cstate = "ready"
        else:
            cstate = "running"
    S["cast"] = {"state": cstate, "chars": cast,
                 "shared": [[names[a], names[b]] for a, b in A["shared_voices"]],
                 "summary": (f"{_plural(len(speakers), 'voice')} locked · " + ", ".join(c["name"] for c in speakers))
                 if cstate == "done" else None}
    cast_done = cstate == "done"

    # record
    total = len(lines)
    recorded = sum(1 for l in lines if l["raw"] != "missing")
    warn = {l["id"]: list((l["quality"] or {}).get("warnings") or []) for l in lines if l["raw"] == "warn"}
    nxt = next((l for l in lines if l["raw"] in ("missing", "warn")), None)
    rstate = "locked" if not ep_done else ("ready" if nxt else "done")
    n_warn_kept = sum(1 for l in lines if l["raw"] == "accepted")
    S["record"] = {"state": rstate, "recorded": recorded, "total": total,
                   "next_line": nxt["id"] if nxt else None,
                   "next_index": (lines.index(nxt) + 1) if nxt else None,
                   "warnings": warn,
                   "summary": f"{recorded}/{total} takes" + (f" · {n_warn_kept} kept with a warning"
                                                             if n_warn_kept else "")}
    if not lite:
        S["record"]["lines"] = [{"id": l["id"], "speaker": l["speaker"], "dialogue": l["dialogue"],
                                 "direction": l["direction"], "style": l["style"], "raw": l["raw"],
                                 "messages": (l["quality"] or {}).get("messages") or [],
                                 "duration": (l["quality"] or {}).get("duration"),
                                 "has_prev": store.prev_raw_path(ep, l["id"]).exists()} for l in lines]

    # process (clean + voice)
    usable = [l for l in lines if l["raw"] in USABLE]
    fresh = sum(1 for l in lines if l["voice"] == "fresh")
    job = ctx.active_job("convert", "clean")
    failed = [l for l in lines if "failed" in (l["clean"], l["voice"])]
    ap = A["autopilot"]
    auto_p = ap["on"] and ap["process"] and not A["blockers"]
    todo_p = [l for l in usable if l["clean"] != "fresh" or l["voice"] != "fresh"]
    if job:  # first: a running job always shows (with its Stop button), even if a card above is not done
        pstate = "running"
    elif not usable and not fresh:
        pstate = "locked"
    elif failed:
        pstate = "error"
    elif paused(st, ep, "process", A["process_fp"]) and todo_p:
        pstate = "paused"
    elif todo_p:
        pstate = "waiting" if auto_p else ("stale" if any(l["voice"] == "stale" for l in todo_p) else "ready")
    elif any(l["raw"] in ("missing", "warn") for l in lines):
        # every usable take is voiced; the rest waits for a take (or a Keep this take). With Autopilot off nothing
        # starts by itself: the step waits for step 3, it is not "starting soon"
        pstate = "waiting" if auto_p else "locked"
    else:
        pstate = "done"
    if not cast_done and pstate not in ("running", "done"):
        # work is waiting for the voices to be locked again. A finished step stays done: unlocking a voice
        # changes nothing by itself, so the voiced lines and the video stay reachable.
        pstate = "locked"
    left_conv = sum(1 for l in usable if l["voice"] != "fresh")
    left_clean = sum(1 for l in usable if l["clean"] != "fresh")
    eta = (int(left_conv * SECONDS_PER_CONVERT + left_clean * SECONDS_PER_CLEAN) or None) \
        if pstate in BUSY_STATES else None
    starts = D["starts_in_s"]
    if pstate == "waiting" and starts is None and D["clean"] == [] and todo_p and auto_p:
        starts = config.CLEAN_SETTLE_S
    S["process"] = {"state": pstate, "auto": bool(ap["process"]), "progress": round(fresh / total, 3) if total else 0.0,
                    "done": fresh, "total": total, "todo": len(todo_p),
                    "todo_voice": sum(1 for l in todo_p if l["voice"] != "fresh"),
                    "message": job.get("message") if job else None, "job": job["id"] if job else None,
                    "eta_s": eta, "starts_in_s": starts if pstate == "waiting" else None,
                    "paused": pstate == "paused",
                    "error": (failed[0]["error"] or "Failed") if failed else None,
                    "lines": {l["id"]: {"raw": l["raw"], "clean": l["clean"], "voice": l["voice"],
                                        "error": l["error"], "style": l["style"], "voice_style": l["voice_style"],
                                        "n": i, "speaker": l["speaker"], "audio": _audio_tags(ep, l)}
                              for i, l in enumerate(lines, 1)},
                    "summary": f"{_plural(fresh, 'line')} in character voice" if pstate == "done" else None}

    # render
    rjob = ctx.active_job("render")
    auto_r = ap["on"] and ap["render"] and not A["blockers"]
    rfailed = records.failed_memo(st, ep, "render", "all") if ep else None
    rfailed_now = bool(rfailed and rfailed.get("fp") == A["render_fp"])
    if rjob:
        vstate = "running"
    elif not A["all_fresh"] or pstate != "done":
        vstate = "locked"
    elif rfailed_now:
        vstate = "error"
    elif A["stale_variants"] and paused(st, ep, "render", A["render_fp"]):
        vstate = "paused"
    elif A["stale_variants"]:
        if auto_r:
            vstate = "waiting"
        else:
            vstate = "stale" if any(A["videos"][v]["exists"] for v in A["stale_variants"]) else "ready"
    else:
        vstate = "done"
    if not cast_done and vstate not in ("running", "done", "locked"):
        # cannot be made again until the voices are locked; an existing video stays watchable (out of date)
        vstate = "stale" if any(A["videos"][v]["exists"] for v in A["variants"]) else "locked"
    vids = A["videos"]
    S["render"] = {"state": vstate, "auto": bool(ap["render"]), "job": rjob["id"] if rjob else None,
                   "progress": rjob.get("progress") if rjob else None, "message": rjob.get("message") if rjob else None,
                   "starts_in_s": D["render_starts_in_s"] if vstate == "waiting" else None,
                   "videos": vids, "wanted": A["variants"], "stale": A["stale_variants"], "changed": A["changed"],
                   "has_beeps": has_beeps(data) if data else False, "paused": vstate == "paused",
                   "error": rfailed.get("error") if rfailed_now else None,
                   "summary": render_summary(A["variants"]) if vstate == "done" else None}

    # publish
    pub = {"state": "ready" if vstate == "done" else "locked"}
    if not lite and ep and data is not None:
        try:
            p = store.load_publish(ep)
            pub.update(caption=p.get("caption", ""), hashtags=p.get("hashtags", ""), saved=bool(p.get("saved")))
        except Exception:  # noqa: BLE001
            pub.update(caption="", hashtags="", saved=False)
    S["publish"] = pub
    return S


def _audio_tags(ep: str, l: dict) -> dict:
    """Short content hashes of a line's audio files (None = no file): cache-busters for the players
    (?v=<tag>), so a new take / clean / conversion is always re-fetched."""
    def tag(p):
        h = sha1_cached(p)
        return h[:10] if h else None
    return {"raw": (l["raw_sha1"] or "")[:10] or None, "clean": tag(store.clean_path(ep, l["id"])),
            "converted": tag(store.conv_path(ep, l["id"]))}


def next_step(P: dict) -> dict:
    """Pure: the one card the user should look at, and a short label. First card in ORDER whose state is
    ready / error / stale / paused; else the first running / waiting card; else publish."""
    S = P["sections"]
    pick = next((n for n in ORDER if S.get(n, {}).get("state") in ACTION_STATES), None)
    if pick is None:
        pick = next((n for n in ORDER if S.get(n, {}).get("state") in BUSY_STATES), "publish")
    return {"section": pick, "state": S.get(pick, {}).get("state"), "text": _next_text(pick, S)}


def _next_text(name: str, S: dict) -> str:
    s = S.get(name, {})
    state = s.get("state")
    if name == "setup":
        return "Working: setting up" if state == "running" else \
            f"Fix setup: {(s.get('missing') or [{'label': 'tools'}])[0]['label']}"
    if name == "episode":
        if not s.get("id"):
            return "New reel"
        if state == "error":
            gone = s.get("missing_sounds") or []
            if gone and any(g.get("can_restore") for g in gone):
                return (f"Restore the deleted sound {gone[0]['name']}" if len(gone) == 1 else
                        f"Restore {len(gone)} deleted sounds")
            if gone:
                return (f"Remove the deleted sound {gone[0]['name']} from this reel" if len(gone) == 1 else
                        f"Remove {len(gone)} deleted sounds from this reel")
            return f"Fix the script ({_plural(len(s.get('errors') or []), 'problem')})"
        return "Paste a script"
    if name == "cast":
        chars = [c for c in s.get("chars") or [] if c.get("speaks", True)]
        if state == "error" and s.get("shared"):
            a, b = s["shared"][0]
            return f"Pick another voice for {a} or {b}"
        if state == "running":
            c = next((c for c in chars if c.get("job")), None)
            return f"Working: making {c['name']}'s voice" if c else "Working: making voices"
        c = next((c for c in chars if not c["has_voice"] and not c.get("job")), None)
        if c:
            return f"Pick a voice for {c['name']}"
        return "Lock all voices"
    if name == "record":
        lid = s.get("next_line")
        i, n = s.get("next_index"), s.get("total")
        if lid and lid in (s.get("warnings") or {}):
            w = (s["warnings"][lid] or ["warning"])[0]
            return f"Check line {i}: {SHORT_WARN.get(w, w)}"
        return f"Record line {i} of {n}"
    if name == "process":
        todo = s.get("todo") or 0
        if state == "running":
            eta = s.get("eta_s")
            return "Working: Clean & voice" + (f" (~{eta} s left)" if eta else "")
        if state == "waiting":
            if s.get("starts_in_s") is not None:
                return f"Clean & voice starts in {int(round(s['starts_in_s']))} s"
            return "Clean & voice waits for the rest of the takes"
        if state == "error":
            return "Clean & voice failed on some lines: try again"
        if state == "paused":
            return "Paused: resume Clean & voice"
        if state == "stale":
            return f"Redo {_plural(s.get('todo_voice') or todo, 'changed line')}"
        if not s.get("todo_voice", todo):  # voices already fresh (e.g. converted before the clean step)
            return f"Clean {_plural(todo, 'take')}"
        return f"Clean & voice {_plural(todo, 'line')}"
    if name == "render":
        if state == "running":
            return "Working: making the video"
        if state == "waiting":
            return "Video starts in a moment"
        if state == "error":
            return "The video failed: try again"
        if state == "paused":
            return "Paused: resume the video"
        if state == "stale":
            k = len(s.get("changed") or [])
            return "Update video" + (f" ({_plural(k, 'line')} changed)" if k else "")
        return "Make video"
    return "Download and post"


SHORT_WARN = {"silent": "almost silent", "clipped": "too loud", "too_short": "too short", "too_long": "too long",
              "noisy": "mostly noise", "unreadable": "unreadable"}


def _activity(A: dict) -> str | None:
    act = A["ctx"].active
    if not act:
        return None
    running = [d for d in act if d.get("status") == "running"]
    queued = len(act) - len(running)
    words = {"clean": "Cleaning", "convert": "Converting", "render": "Rendering", "voice": "Making a voice",
             "whisperize": "Making a whisper voice"}
    parts = []
    for d in running:
        msg = d.get("message") or ""
        parts.append(msg if msg and msg not in ("Starting", "Waiting in line") else words.get(d.get("kind"), d.get("kind")))
    text = " + ".join(parts) if parts else "Waiting"
    return text + (f" · {queued} queued" if queued else "")


VOLATILE = ("progress", "message", "eta_s", "starts_in_s")


def _rev(P: dict) -> str:
    def strip(o):
        if isinstance(o, dict):
            return {k: strip(v) for k, v in o.items() if k not in VOLATILE and k != "activity"}
        if isinstance(o, list):
            return [strip(v) for v in o]
        return o
    return hash_obj(strip(P))[:12]


def compute(ep: str | None, lite: bool = False, now: float | None = None) -> dict:
    """The GET /pipeline JSON (docs/PIPELINE_API.md)."""
    A = analyse(ep, now)
    sections = _sections(A, lite)
    P = {"episode": ep if A["exists"] else None, "order": list(ORDER), "sections": sections,
         "autopilot": {**A["autopilot"], "allowed": not A["blockers"], "blockers": A["blockers"]},
         "activity": _activity(A)}
    P["next"] = next_step(P)
    P["rev"] = _rev(P)
    P["lite"] = bool(lite)
    return P
