"""Episode / character / voice / publish storage on disk."""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
from pathlib import Path

import yaml

from . import engine_bridge as eng
from .config import settings
from .safety import LINE_ID_RE, UnsafeError, check_line_id, check_slug, safe_join

_lock = threading.RLock()
EP_EXTS = (".yaml", ".yml", ".json")


class NotFound(LookupError):
    pass


# ------------------------------------------------------------------ episodes
def episode_file(ep_id: str) -> Path | None:
    check_slug(ep_id, "episode id")
    for ext in EP_EXTS:
        p = safe_join(settings.episodes, ep_id + ext)
        if p.exists():
            return p
    return None


def list_episode_ids() -> list[str]:
    if not settings.episodes.exists():
        return []
    ids = set()
    for p in settings.episodes.iterdir():
        if p.suffix in EP_EXTS and not p.name.endswith((".publish.yaml",)) and p.is_file():
            stem = p.stem
            try:
                check_slug(stem)
                ids.add(stem)
            except UnsafeError:
                pass
    return sorted(ids)


def read_raw_file(p: Path) -> dict:
    text = p.read_text(encoding="utf-8")
    data = json.loads(text) if p.suffix == ".json" else yaml.safe_load(text)
    if not isinstance(data, dict):
        raise UnsafeError(f"{p.name}: expected a mapping at the top level")
    return data


def load_episode(ep_id: str) -> dict:
    p = episode_file(ep_id)
    if not p:
        raise NotFound(f"Episode '{ep_id}' not found")
    schema = eng.get("schema")
    try:
        return schema.load_episode(p)
    except getattr(schema, "EpisodeError", ValueError) as e:
        raise UnsafeError(f"Episode file {p.name} is invalid: {e}")


def episode_summary(ep_id: str) -> dict:
    p = episode_file(ep_id)
    out = {"id": ep_id, "file": p.name if p else None}
    try:
        data = load_episode(ep_id)
        ids = line_ids(data)
        out.update(title=data.get("title", ""), genre=data.get("genre"), language=data.get("language"),
                   series=data.get("series"), part=data.get("part"),
                   shots=len(data.get("shots") or []), lines=len(ids),
                   recorded=sum(1 for i in ids if raw_path(ep_id, i).exists()),
                   converted=sum(1 for i in ids if conv_path(ep_id, i).exists()), ok=True)
    except Exception as e:  # noqa: BLE001
        out.update(ok=False, error=str(e).splitlines()[0])
    return out


def validate(data: dict, with_root: bool = True) -> list[str]:
    schema = eng.get("schema")
    return list(schema.validate_episode(data, settings.root if with_root else None) or [])


def save_episode(data: dict, ep_id: str | None = None) -> list[str]:
    """Write episodes/<id>.yaml (always YAML; removes a .json twin). Returns validation errors (warnings)."""
    ep_id = check_slug(ep_id or data.get("id", ""), "episode id")
    data = dict(data)
    data["id"] = ep_id
    schema = eng.get("schema")
    settings.episodes.mkdir(parents=True, exist_ok=True)
    dest = safe_join(settings.episodes, ep_id + ".yaml")
    with _lock:
        tmp = dest.with_name(f".{ep_id}.tmp.yaml")  # keeps a .yaml suffix for the engine writer
        schema.dump_episode(data, tmp)
        tmp.replace(dest)
        for ext in (".yml", ".json"):
            twin = safe_join(settings.episodes, ep_id + ext)
            if twin.exists():
                twin.unlink()
    try:
        return validate(data)
    except Exception as e:  # noqa: BLE001
        return [f"Could not validate: {e}"]


def delete_episode(ep_id: str) -> None:
    p = episode_file(ep_id)
    if not p:
        raise NotFound(f"Episode '{ep_id}' not found")
    p.unlink()
    pub = publish_file(ep_id)
    if pub.exists():
        pub.unlink()


def line_ids(data: dict) -> list[str]:
    try:
        return list(eng.get("schema").line_ids(data))
    except eng.EngineUnavailable:
        return [s["id"] for s in data.get("shots") or [] if s.get("speaker") and LINE_ID_RE.match(s.get("id", ""))]


def spoken_shots(data: dict) -> list[dict]:
    ids = set(line_ids(data))
    return [s for s in data.get("shots") or [] if s.get("id") in ids]


def shot_by_id(data: dict, line_id: str) -> dict:
    for s in data.get("shots") or []:
        if s.get("id") == line_id:
            return s
    raise NotFound(f"Line '{line_id}' not in episode")


def require_line(data: dict, line_id: str) -> str:
    check_line_id(line_id)
    if line_id not in line_ids(data):
        raise NotFound(f"Line '{line_id}' is not a spoken line of episode '{data.get('id')}'")
    return line_id


def raw_path(ep_id: str, line_id: str) -> Path:
    return safe_join(settings.raw, check_slug(ep_id), check_line_id(line_id) + ".wav")


def conv_path(ep_id: str, line_id: str) -> Path:
    return safe_join(settings.converted, check_slug(ep_id), check_line_id(line_id) + ".wav")


def video_path(ep_id: str, variant: str) -> Path:
    if variant not in ("clean", "uncensored"):
        raise UnsafeError("variant must be clean or uncensored")
    suffix = "_clean" if variant == "clean" else ""
    return safe_join(settings.videos, check_slug(ep_id) + suffix + ".mp4")


def renumber(data: dict, ep_id: str) -> dict:
    """Give spoken lines ids NN_<speaker> in their current order and rename raw/converted audio to match.
    Silent shots keep ids (made unique). Returns {old_id: new_id} for changed ids."""
    shots = data.get("shots") or []
    width = 3 if len(shots) > 99 else 2
    mapping = {}
    used = set()
    for i, s in enumerate(shots, 1):
        old = s.get("id") or ""
        if s.get("speaker"):
            new = f"{i:0{width}d}_{s['speaker']}"
        else:
            tail = re.sub(r"^\d+_", "", old) or "silent"
            new = f"{i:0{width}d}_{tail}"
        while new in used:
            new += "_b"
        used.add(new)
        if new != old:
            mapping[old] = new
            s["id"] = new
    # two-phase rename so 01->02, 02->01 swaps work
    for base in (settings.raw, settings.converted):
        d = safe_join(base, ep_id)
        if not d.exists():
            continue
        staged = []
        for old, new in mapping.items():
            if not old or not LINE_ID_RE.match(old):
                continue
            src = d / f"{old}.wav"
            if src.exists():
                tmp = d / f".renum_{old}.wav"
                src.rename(tmp)
                staged.append((tmp, d / f"{new}.wav"))
        for tmp, dst in staged:
            tmp.rename(dst)
    return mapping


# ------------------------------------------------------------------ characters
def character_file(cid: str) -> Path:
    return safe_join(settings.characters, check_slug(cid, "character id") + ".yaml")


def list_characters() -> list[str]:
    return list(eng.get("characters").list_characters())


def load_character(cid: str) -> dict:
    check_slug(cid, "character id")
    try:
        return eng.get("characters").load_character(cid)
    except (FileNotFoundError, KeyError):
        raise NotFound(f"Character '{cid}' not found")
    except Exception as e:  # noqa: BLE001  (engine CharacterError)
        if "not found" in str(e):
            raise NotFound(str(e))
        raise UnsafeError(str(e))


def save_character(data: dict) -> None:
    check_slug(data.get("id", ""), "character id")
    chars = eng.get("characters")
    validate = getattr(chars, "validate_character", None)
    errs = list(validate(data) or []) if validate else []
    if errs:
        raise UnsafeError("; ".join(errs))
    try:
        chars.save_character(data)
    except (OSError, TypeError):
        raise
    except Exception as e:  # noqa: BLE001  (engine CharacterError)
        raise UnsafeError(str(e))


def character_voice_block(cid: str) -> dict:
    """The 'voice' mapping inside characters/<id>.yaml (speaker, text, locked), if the engine is available."""
    try:
        v = load_character(cid).get("voice")
        return v if isinstance(v, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


# ------------------------------------------------------------------ voices
def voice_wav(cid: str) -> Path:
    return safe_join(settings.voices, check_slug(cid, "character id") + ".wav")


def voice_meta_path(cid: str) -> Path:
    return safe_join(settings.voices, check_slug(cid, "character id") + ".json")


def voice_meta(cid: str) -> dict:
    p = voice_meta_path(cid)
    meta = {"locked": False, "source": None, "speaker": None, "text": None, "seed": None,
            "permission_confirmed": False, "updated": None}
    cv = character_voice_block(cid)
    meta["speaker"] = cv.get("speaker")
    meta["text"] = cv.get("text")
    if p.exists():
        try:
            meta.update({k: v for k, v in json.loads(p.read_text()).items() if v is not None})
        except Exception:  # noqa: BLE001
            pass
    meta["locked"] = bool(meta.get("locked") or cv.get("locked"))
    w = voice_wav(cid)
    meta["exists"] = w.exists()
    meta["mtime"] = w.stat().st_mtime if w.exists() else None
    return meta


def save_voice_meta(cid: str, **kw) -> dict:
    meta = voice_meta(cid)
    meta.update(kw)
    meta["updated"] = time.time()
    meta.pop("exists", None)
    meta.pop("mtime", None)
    settings.voices.mkdir(parents=True, exist_ok=True)
    voice_meta_path(cid).write_text(json.dumps(meta, indent=1))
    _sync_character_voice(cid, meta)
    return voice_meta(cid)


def _sync_character_voice(cid: str, meta: dict) -> None:
    """Keep characters/<id>.yaml voice: {speaker, text, locked} in step (best effort)."""
    try:
        c = load_character(cid)
    except Exception:  # noqa: BLE001
        return
    v = dict(c.get("voice") or {}) if isinstance(c.get("voice"), dict) else {}
    new = dict(v, locked=bool(meta.get("locked")))
    if meta.get("source") == "svara" and meta.get("speaker"):
        new.update(speaker=meta["speaker"], text=meta.get("text") or v.get("text"))
    if new != v:
        try:
            save_character({**c, "voice": new})
        except Exception:  # noqa: BLE001
            pass


def backup_voice(cid: str) -> None:
    w = voice_wav(cid)
    if w.exists():
        bdir = settings.voices / ".backup"
        bdir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(w, bdir / f"{cid}_{time.strftime('%Y%m%d-%H%M%S')}.wav")


# ------------------------------------------------------------------ publish kit
GENRE_TAGS = {
    "comedy": "#comedy #funny #desicomedy #hinglish #collegelife #animation #reels #indianreels",
    "horror": "#horror #horrorstory #scary #bhoot #hindihorror #animation #reels #indianreels",
    "thriller": "#thriller #suspense #mystery #twist #animation #reels #indianreels",
    "drama": "#drama #emotional #story #hindistory #animation #reels #indianreels",
    "romance": "#romance #lovestory #pyaar #couplegoals #animation #reels #indianreels",
    "motivational": "#motivation #inspiration #success #mindset #hindimotivation #animation #reels",
    "kids": "#kidsstory #moralstory #cartoon #bachchon #animation #reels",
    "mythology": "#mythology #indianmythology #itihaas #animation #reels #indianreels",
}


def publish_file(ep_id: str) -> Path:
    return safe_join(settings.episodes, check_slug(ep_id) + ".publish.yaml")


def default_publish(data: dict) -> dict:
    genre = data.get("genre") or ""
    tags = None
    try:
        preset = eng.get("presets").load_preset(genre)
        pub = preset.get("publish") or {}
        tags = pub.get("hashtags")
        if isinstance(tags, list):
            tags = " ".join(t if t.startswith("#") else "#" + t for t in tags)
    except Exception:  # noqa: BLE001
        pass
    tags = tags or GENRE_TAGS.get(genre, "#story #animation #reels #indianreels")
    title = data.get("title") or data.get("id", "")
    series, part = data.get("series"), data.get("part")
    head = f"{series} - Part {part}: {title}" if series and part else title
    caption = f"{head}\n\nFollow for the next part!"
    if part:
        caption += f"\nPart {int(part) + 1} coming soon." if str(part).isdigit() else ""
    return {"caption": caption, "hashtags": tags}


def load_publish(ep_id: str) -> dict:
    p = publish_file(ep_id)
    if p.exists():
        d = yaml.safe_load(p.read_text()) or {}
        if isinstance(d, dict):
            d.setdefault("caption", "")
            d.setdefault("hashtags", "")
            d["saved"] = True
            return d
    d = default_publish(load_episode(ep_id))
    d["saved"] = False
    return d


def save_publish(ep_id: str, caption: str, hashtags: str) -> dict:
    if not episode_file(ep_id):
        raise NotFound(f"Episode '{ep_id}' not found")
    p = publish_file(ep_id)
    p.write_text(yaml.safe_dump({"caption": caption, "hashtags": hashtags}, allow_unicode=True, sort_keys=False))
    return load_publish(ep_id)
