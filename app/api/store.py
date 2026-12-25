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
SIDECAR_SUFFIXES = (".publish.yaml", ".reel.yaml", ".pack.yaml")   # episodes/<ep>.<kind>.yaml (never an episode)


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
        if p.suffix in EP_EXTS and not p.name.endswith(SIDECAR_SUFFIXES) and p.is_file():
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


# The engine refuses an episode without shots. A new reel has none until its script is pasted: the Studio treats
# that one error as "no lines yet" (load + validate), everywhere else (import, script upload, render) it stays.
EMPTY_SHOTS_ERR = "'shots' must be a non-empty list"


def is_empty_reel(data) -> bool:
    """A reel with no shots yet (`shots: []` or no `shots` key)."""
    return isinstance(data, dict) and data.get("shots") in (None, [])


def _only_empty_shots(errors) -> bool:
    errs = list(errors) if isinstance(errors, (list, tuple)) else [str(errors)]
    return bool(errs) and all(EMPTY_SHOTS_ERR in str(x) for x in errs)


def _empty_episode(raw: dict, p: Path) -> dict:
    """The engine's normalised form of a reel without shots (defaults filled, shots [])."""
    data = {**raw, "shots": []}
    data["_dir"] = str(p.parent.resolve())
    try:
        out = eng.rooted("schema", "normalize_episode")(data)
    except Exception:  # noqa: BLE001  (an engine without normalize_episode: the raw file with defaults)
        out = dict(data)
        out.setdefault("id", p.stem)
        out.setdefault("title", out["id"])
        out.setdefault("genre", "comedy")
        out.setdefault("language", "hinglish")
        out["characters"] = [c for c in out.get("characters") or [] if isinstance(c, str)]
    out["shots"] = []
    out["_warnings"] = []
    return out


def load_episode(ep_id: str) -> dict:
    p = episode_file(ep_id)
    if not p:
        raise NotFound(f"Episode '{ep_id}' not found")
    schema = eng.get("schema")
    try:
        return eng.rooted("schema", "load_episode")(p)
    except getattr(schema, "EpisodeError", ValueError) as e:
        errs = e.args[0] if e.args and isinstance(e.args[0], (list, tuple)) else [str(e)]
        if _only_empty_shots(errs):
            try:
                raw = read_raw_file(p)
            except Exception:  # noqa: BLE001
                raw = None
            if is_empty_reel(raw):
                return _empty_episode(raw, p)
        raise UnsafeError(f"Episode file {p.name} is invalid: {e}")


MISSING_SOUND_RE = re.compile(r"sfx sound '([^']+)' is not in My sounds")


def missing_sound_ids(msg: str) -> list[str]:
    """Ids of My sounds an episode error names as missing (usually: deleted), in order, no repeats."""
    out: list[str] = []
    for sid in MISSING_SOUND_RE.findall(str(msg or "")):
        if sid not in out and not sid.startswith("builtin."):
            out.append(sid)
    return out


def load_episode_without_sounds(ep_id: str, sids: list[str]) -> dict:
    """The episode as it loads with the sfx of these (deleted) sounds left out, or EpisodeError / UnsafeError when
    something else is wrong too. Only for SHOWING a reel that waits for Restore sound (its title, its lines):
    never saved, never rendered."""
    p = episode_file(ep_id)
    if not p:
        raise NotFound(f"Episode '{ep_id}' not found")
    raw = read_raw_file(p)
    gone = set(sids)
    for s in raw.get("shots") or []:
        if isinstance(s, dict) and isinstance(s.get("sfx"), list):
            s["sfx"] = [x for x in s["sfx"] if not (isinstance(x, dict) and x.get("sound") in gone)]
            if not s["sfx"]:
                s.pop("sfx")
    raw["_dir"] = str(p.parent.resolve())
    errs, warns = eng.rooted("schema", "check_episode")(raw)
    if errs:
        raise UnsafeError(f"Episode file {p.name} is invalid: {errs[0]}")
    out = eng.rooted("schema", "normalize_episode")(raw)
    out["_warnings"] = warns
    return out


def episode_summary(ep_id: str) -> dict:
    p = episode_file(ep_id)
    out = {"id": ep_id, "file": p.name if p else None}
    from . import reels
    out.update(reels.summary_fields(ep_id, p))
    try:
        data = load_episode(ep_id)
        ids = line_ids(data)
        out.update(title=data.get("title", ""), genre=data.get("genre"), language=data.get("language"),
                   series=data.get("series"), part=data.get("part"),
                   shots=len(data.get("shots") or []), lines=len(ids),
                   recorded=sum(1 for i in ids if raw_path(ep_id, i).exists()),
                   converted=_fresh_count(ep_id, data), ok=True)
    except Exception as e:  # noqa: BLE001
        out.update(ok=False, error=str(e).splitlines()[0])
        try:   # the reel list still shows its title (e.g. a reel that waits for a deleted sound), never the id
            raw = read_raw_file(p) if p else {}
            if isinstance(raw.get("title"), str) and raw["title"].strip():
                out.update(title=raw["title"].strip(), genre=raw.get("genre"))
        except Exception:  # noqa: BLE001
            pass
    return out


def _fresh_count(ep_id: str, data: dict) -> int:
    """Lines whose converted audio is up to date (not merely present)."""
    from . import pipeline
    try:
        return sum(1 for s in spoken_shots(data) if pipeline.line_state(ep_id, s)["voice"] == "fresh")
    except Exception:  # noqa: BLE001
        return 0


def validate(data: dict, with_root: bool = True, allow_empty: bool = False) -> list[str]:
    """Engine validation errors. allow_empty: a reel with no shots yet is not an error (the Studio's view of a
    reel; imports, script uploads and the render keep the engine's rule)."""
    schema = eng.get("schema")
    errs = list(schema.validate_episode(data, settings.root if with_root else None) or [])
    if allow_empty and is_empty_reel(data):
        errs = [e for e in errs if EMPTY_SHOTS_ERR not in str(e)]
    return errs


def _leaf_end(node) -> int:
    """Where a node's own text ends (a block collection ends at its last leaf, not at the next line's token: the
    comments and blank lines after it stay outside)."""
    if isinstance(node, yaml.MappingNode) and not node.flow_style and node.value:
        return _leaf_end(node.value[-1][1])
    if isinstance(node, yaml.SequenceNode) and not node.flow_style and node.value:
        return _leaf_end(node.value[-1])
    return node.end_mark.index


def _dump_at(value, node) -> str | None:
    """value written in the place of node: one flow line for a flow node, a block indented to the node's column, a
    plain scalar for a scalar."""
    if isinstance(node, yaml.ScalarNode) and isinstance(value, (str, int, float, bool)):
        t = yaml.safe_dump(value, allow_unicode=True, width=10 ** 6)
        t = t[:-5] if t.endswith("\n...\n") else t
        return t.strip() if "\n" not in t.strip() else None
    if not isinstance(value, (dict, list)) or not isinstance(node, (yaml.MappingNode, yaml.SequenceNode)) \
            or not value:
        return None
    if node.flow_style:
        return yaml.safe_dump(value, sort_keys=False, allow_unicode=True, default_flow_style=True,
                              width=10 ** 6).strip()
    block = yaml.safe_dump(value, sort_keys=False, allow_unicode=True, width=110).rstrip("\n")
    return block.replace("\n", "\n" + " " * node.start_mark.column)


def _patch_node(node, old, new, spans: list) -> bool:
    """Collect the text edits (start, end, replacement) that turn node (read as `old`) into `new`, touching only
    what changed: a mapping or list is entered, a key added to a block mapping (an item added to a block list) is
    written after its last line, anything else changed is written again in its own style. False: not possible."""
    if old == new:
        return True
    if isinstance(node, yaml.MappingNode) and isinstance(old, dict) and isinstance(new, dict) \
            and set(old) <= set(new) and (set(old) == set(new) or not node.flow_style):
        keys = {k.value: v for k, v in node.value if isinstance(k, yaml.ScalarNode)}
        if set(keys) == set(old) and len(keys) == len(node.value):
            for k in old:
                if old[k] != new[k] and not _patch_node(keys[k], old[k], new[k], spans):
                    return False
            more = {k: new[k] for k in new if k not in old}
            if more:
                rep = _dump_at(more, node)
                if rep is None:
                    return False
                at = _leaf_end(node)
                spans.append((at, at, "\n" + " " * node.start_mark.column + rep))
            return True
    if isinstance(node, yaml.SequenceNode) and isinstance(old, list) and isinstance(new, list) \
            and len(node.value) == len(old) and (len(new) == len(old) or (len(new) > len(old) > 0
                                                                            and not node.flow_style)):
        for n, a, b in zip(node.value, old, new):
            if a != b and not _patch_node(n, a, b, spans):
                return False
        if len(new) > len(old):
            rep = _dump_at(new[len(old):], node)
            if rep is None:
                return False
            at = _leaf_end(node)
            spans.append((at, at, "\n" + " " * node.start_mark.column + rep))
        return True
    rep = _dump_at(new, node)
    if rep is None:
        return False
    spans.append((node.start_mark.index, _leaf_end(node), rep))
    return True


def patch_yaml_text(text: str, old: dict, new: dict) -> str | None:
    """The episode text with only the changed values rewritten (a key added to a cast entry, a prop added to a
    shot, a name added to `characters`), so its comments, flow lines and key order stay as the owner wrote them.
    None when that cannot be done safely (a top-level key removed, a value that would not stay one line, an
    anchor): the caller writes the whole file instead. The result always reads back as `new`, else None."""
    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError:
        return None
    if not isinstance(root, yaml.MappingNode) or root.flow_style or not set(old) <= set(new):
        return None
    spans: list = []
    if not _patch_node(root, old, new, spans):
        return None
    out = text
    for a, b, rep in sorted(spans, key=lambda x: (x[0], x[1]), reverse=True):
        out = out[:a] + rep + out[b:]
    try:
        return out if yaml.safe_load(out) == new else None
    except yaml.YAMLError:
        return None


def save_episode_edit(path: Path, text: str, old: dict, new: dict, ep_id: str) -> list[str]:
    """Save an edit of an episode read from `text`: only the changed parts are rewritten (patch_yaml_text), else the
    whole file (save_episode). Returns validation errors (warnings)."""
    if "id" in new:
        new = dict(new, id=ep_id)                     # as save_episode writes it (the file's name is the id)
    patched = patch_yaml_text(text, old, new) if path.suffix in (".yaml", ".yml") else None
    if patched is None:
        return save_episode(new, ep_id)
    dest = safe_join(settings.episodes, ep_id + ".yaml")
    with _lock:
        tmp = dest.with_name(f".{ep_id}.tmp.yaml")
        tmp.write_text(patched, encoding="utf-8")
        tmp.replace(dest)
        if path != dest and path.exists():
            path.unlink()
    try:
        return validate(new, allow_empty=True)
    except Exception as e:  # noqa: BLE001
        return [f"Could not validate: {e}"]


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
        return validate(data, allow_empty=True)
    except Exception as e:  # noqa: BLE001
        return [f"Could not validate: {e}"]


def delete_episode(ep_id: str) -> None:
    p = episode_file(ep_id)
    if not p:
        raise NotFound(f"Episode '{ep_id}' not found")
    p.unlink()
    from . import reels
    pack_meta = safe_join(settings.episodes, ep_id + ".pack.yaml")
    for side in (publish_file(ep_id), reels.sidecar_path(ep_id), reels.direction_path(ep_id), pack_meta):
        if side.exists():
            side.unlink()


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


def clean_path(ep_id: str, line_id: str) -> Path:
    return safe_join(settings.clean, check_slug(ep_id), check_line_id(line_id) + ".wav")


def conv_dry_path(ep_id: str, line_id: str) -> Path:
    """Seed-VC output before the character's line effect (kept so an effect change skips Seed-VC)."""
    return safe_join(settings.converted, check_slug(ep_id), ".dry", check_line_id(line_id) + ".wav")


def prev_raw_path(ep_id: str, line_id: str) -> Path:
    return safe_join(settings.raw, check_slug(ep_id), ".prev", check_line_id(line_id) + ".wav")


VARIANTS = ("uncensored", "clean")


def video_path(ep_id: str, variant: str) -> Path:
    """videos/<ep>/uncensored.mp4 | videos/<ep>/clean.mp4"""
    if variant not in VARIANTS:
        raise UnsafeError("variant must be clean or uncensored")
    return safe_join(settings.videos, check_slug(ep_id), variant + ".mp4")


def render_record_path(ep_id: str) -> Path:
    return safe_join(settings.videos, check_slug(ep_id), "render.json")


def migrate_videos() -> list[str]:
    """One-time move of the old videos/<ep>.mp4 and videos/<ep>_clean.mp4 into videos/<ep>/.
    Only files that belong to a known episode are moved; existing new-layout files are never replaced."""
    moved = []
    if not settings.videos.is_dir():
        return moved
    try:
        known = set(list_episode_ids())
    except Exception:  # noqa: BLE001
        return moved
    for p in sorted(settings.videos.glob("*.mp4")):
        stem = p.stem
        if stem in known:  # exact episode name first: x_clean.mp4 is episode x_clean's own video when it exists
            ep, variant = stem, "uncensored"
        elif stem.endswith("_clean") and stem[:-6] in known:
            ep, variant = stem[:-6], "clean"
        else:
            continue
        dest = video_path(ep, variant)
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        p.rename(dest)
        moved.append(f"{p.name} -> {ep}/{dest.name}")
    return moved


def sweep_temp() -> list[str]:
    """Remove leftovers of crashed jobs: jobs/tmp/*, *.part.wav, *.part.mp4 and stale record temp files."""
    removed = []
    if settings.tmp.is_dir():
        for p in settings.tmp.iterdir():
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
            removed.append(str(p.name))
    for base, pats in ((settings.raw, ("*.part.wav",)), (settings.converted, ("*.part.wav", ".*.tmp")),
                       (settings.clean, ("*.part.wav", ".*.tmp")), (settings.videos, ("*.part.mp4", ".*.tmp")),
                       (settings.voices, ("*.part.wav", "*.tmp.wav"))):
        if not base.is_dir():
            continue
        for pat in pats:
            for p in base.rglob(pat):
                if p.is_file():
                    p.unlink(missing_ok=True)
                    removed.append(str(p.relative_to(settings.root)))
    return removed


def _line_files(base: Path, ep_id: str, line_id: str) -> list[Path]:
    d = safe_join(base, ep_id)
    return [d / f"{line_id}.wav", d / f"{line_id}.json"]


def delete_line_audio(ep_id: str, line_id: str, raw: bool = True) -> list[str]:
    """Delete a line's take (optional), cleaned take, converted audio and their records."""
    check_line_id(line_id)
    removed = []
    bases = ([settings.raw] if raw else []) + [settings.clean, settings.converted]
    for base in bases:
        files = _line_files(base, ep_id, line_id)
        if base == settings.converted:
            dry = conv_dry_path(ep_id, line_id)
            files += [dry, dry.with_suffix(".json")]
        for p in files:
            if p.exists():
                p.unlink()
                removed.append(str(p.relative_to(settings.root)))
    return removed


def renumber(data: dict, ep_id: str) -> dict:
    """Give spoken lines ids NN_<speaker> in their current order and rename raw/clean/converted audio and their
    records to match (converted records keep their speaker, so a line whose speaker changed goes stale).
    A file already sitting at a new id that is not itself being renamed is moved to <dir>/.trash/.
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
    valid = {o: n for o, n in mapping.items() if o and LINE_ID_RE.match(o) and LINE_ID_RE.match(n)}
    stamp = time.strftime("%Y%m%d-%H%M%S")
    nested = (settings.raw / ep_id / ".prev", settings.converted / ep_id / ".dry")
    for base in (settings.raw, settings.clean, settings.converted, *nested):
        d = safe_join(base, ep_id) if base not in nested else base
        if not d.exists():
            continue
        for ext in (".wav", ".json"):
            staged = []
            for old, new in valid.items():
                src = d / f"{old}{ext}"
                if src.exists():
                    tmp = d / f".renum_{old}{ext}"
                    src.rename(tmp)
                    staged.append((tmp, d / f"{new}{ext}"))
            for tmp, dst in staged:
                if dst.exists():  # belongs to a shot that is not renamed: keep it, out of the way
                    trash = d / ".trash"
                    trash.mkdir(exist_ok=True)
                    dst.rename(trash / f"{dst.stem}_{stamp}{ext}")
                tmp.rename(dst)
    return mapping


# ------------------------------------------------------------------ characters
def character_file(cid: str) -> Path:
    return safe_join(settings.characters, check_slug(cid, "character id") + ".yaml")


def list_characters() -> list[str]:
    return list(eng.rooted("characters", "list_characters")())


def load_character(cid: str) -> dict:
    check_slug(cid, "character id")
    try:
        return eng.rooted("characters", "load_character")(cid)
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
        eng.rooted("characters", "save_character")(data)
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
VOICE_STYLES = ("normal", "whisper", "loud")


def check_style(style: str | None) -> str:
    style = style or "normal"
    if style not in VOICE_STYLES:
        raise UnsafeError(f"style must be one of {', '.join(VOICE_STYLES)}")
    return style


def voice_wav(cid: str, style: str = "normal") -> Path:
    """voices/<cid>.wav (normal) or voices/<cid>__<style>.wav"""
    style = check_style(style)
    suffix = "" if style == "normal" else f"__{style}"
    return safe_join(settings.voices, check_slug(cid, "character id") + suffix + ".wav")


def voice_for_line(cid: str, style: str) -> tuple[Path, str]:
    """The reference a line of this style uses: the style's own voice, else the normal one."""
    p = voice_wav(cid, style)
    if style != "normal" and p.exists():
        return p, style
    return voice_wav(cid, "normal"), "normal"


def voice_meta_path(cid: str) -> Path:
    return safe_join(settings.voices, check_slug(cid, "character id") + ".json")


def voice_meta(cid: str) -> dict:
    p = voice_meta_path(cid)
    meta = {"locked": False, "source": None, "speaker": None, "text": None, "seed": None,
            "permission_confirmed": False, "updated": None}
    cv = character_voice_block(cid)
    meta["speaker"] = cv.get("speaker")
    meta["text"] = cv.get("text")
    stored: dict = {}
    if p.exists():
        try:
            stored = json.loads(p.read_text())
            stored = stored if isinstance(stored, dict) else {}
            meta.update({k: v for k, v in stored.items() if v is not None})
        except Exception:  # noqa: BLE001
            stored = {}
    # voices/<cid>.json is the source of truth (the Studio never writes characters/); the yaml voice: block
    # is only a default for a character whose voice was never touched here
    meta["locked"] = bool(stored["locked"]) if isinstance(stored.get("locked"), bool) else bool(cv.get("locked"))
    w = voice_wav(cid)
    meta["exists"] = w.exists()
    meta["mtime"] = w.stat().st_mtime if w.exists() else None
    from . import vc_engines
    meta["engine"] = meta.get("engine") if meta.get("engine") in vc_engines.ENGINES else vc_engines.DEFAULT
    meta["engine_opts"] = vc_engines.clean_opts(meta.get("engine_opts"))
    from . import voicefx
    meta["fx"], meta["fx_hash"] = voicefx.stored(meta.get("fx"))
    styles = meta.get("styles") if isinstance(meta.get("styles"), dict) else {}
    out = {}
    for st in VOICE_STYLES:
        sw = voice_wav(cid, st)
        info = dict(styles.get(st) or {}) if st != "normal" else {
            k: meta.get(k) for k in ("source", "speaker", "text", "seed", "permission_confirmed")}
        info.update(exists=sw.exists(), mtime=sw.stat().st_mtime if sw.exists() else None)
        out[st] = info
    meta["styles"] = out
    return meta


VOICE_PROVENANCE = ("library_id", "library_name", "licence", "made_from", "fx_applied", "original_name", "persona_of")


def save_voice_meta(cid: str, style: str = "normal", **kw) -> dict:
    """Update voices/<cid>.json. style != normal: kw describes that style's reference (source, speaker, ...)."""
    meta = voice_meta(cid)
    style = check_style(style)
    if "source" in kw:  # a new reference: forget where the previous one came from
        for k in VOICE_PROVENANCE:
            kw.setdefault(k, None)
    styles = {st: {k: v for k, v in (info or {}).items() if k not in ("exists", "mtime")}
              for st, info in (meta.get("styles") or {}).items() if st != "normal"}
    if style == "normal":
        meta.update(kw)
    else:
        styles[style] = {**styles.get(style, {}), **kw, "updated": time.time()}
    meta["styles"] = styles
    meta["updated"] = time.time()
    for k in ("exists", "mtime", "fx_hash"):
        meta.pop(k, None)
    settings.voices.mkdir(parents=True, exist_ok=True)
    dest = voice_meta_path(cid)
    tmp = dest.with_name(f".{dest.name}.tmp")
    tmp.write_text(json.dumps(meta, indent=1))
    tmp.replace(dest)
    return voice_meta(cid)


def clear_style_meta(cid: str, style: str) -> dict:
    """Forget what a whisper / loud reference was made from (its file is gone)."""
    style = check_style(style)
    p = voice_meta_path(cid)
    if style != "normal" and p.exists():
        try:
            raw = json.loads(p.read_text())
        except Exception:  # noqa: BLE001
            raw = None
        if isinstance(raw, dict) and isinstance(raw.get("styles"), dict) and style in raw["styles"]:
            raw["styles"].pop(style, None)
            raw["updated"] = time.time()
            p.write_text(json.dumps(raw, indent=1))
    return voice_meta(cid)


def backup_voice(cid: str, style: str = "normal") -> None:
    w = voice_wav(cid, style)
    if w.exists():
        bdir = settings.voices / ".backup"
        bdir.mkdir(parents=True, exist_ok=True)
        tag = "" if style == "normal" else f"__{style}"
        shutil.copy2(w, bdir / f"{cid}{tag}_{time.strftime('%Y%m%d-%H%M%S')}.wav")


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
        preset = eng.rooted("presets", "load_preset")(genre)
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
