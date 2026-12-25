"""Apply a checked reel pack v3 (docs/PACK_V3_SPEC.md 12): write characters, roster, voices, locations, props,
images, reels (+ <ep>.pack.yaml, notes, publish, takes), import.json, backups; undo; upgrades; image slots.

Everything a pack writes is data: YAML / Markdown text and re-encoded PNG images. Nothing from a pack is run.
"""
from __future__ import annotations

import copy
import json
import shutil
import time
from contextlib import contextmanager
from pathlib import Path

import yaml

from . import cast, pack_images, pack_v3, pack_vocab, packs, reels, store
from . import engine_bridge as eng
from .config import settings
from .pack_v3 import Plan, load_import, reel_meta_path
from .safety import UnsafeError, check_slug, safe_join

LAYERS = ("bg", "mg", "fg")


class ApplyError(UnsafeError):
    pass


# ------------------------------------------------------------------ paths
def user_locations() -> Path:
    return settings.root / "locations" / "_user"


def user_props() -> Path:
    return settings.root / "props" / "_user"


def loc_assets(lid: str) -> Path:
    return safe_join(settings.root / "assets" / "locations", check_slug(lid, "location id"))


def prop_assets() -> Path:
    return settings.root / "assets" / "props"


def guests_path() -> Path:
    return safe_join(settings.roster, "guests.yaml")


def design_dir() -> Path:
    return settings.characters / "design"


def _rel(p: Path) -> str:
    return str(p.resolve().relative_to(settings.root.resolve()))


def _abs(rel: str) -> Path:
    return safe_join(settings.root, *Path(rel).parts)


def _atomic(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(p)


def _dump(d) -> str:
    return yaml.safe_dump(d, sort_keys=False, allow_unicode=True, width=110)


# ------------------------------------------------------------------ backups
class Journal:
    """Every file the apply creates or overwrites: undo deletes the created ones and restores the others."""

    def __init__(self, pack_id: str):
        self.stamp = time.strftime("%Y%m%d-%H%M%S")
        self.dir = safe_join(pack_v3.packs_dir(), pack_id, "backup", self.stamp)
        self.created: list[str] = []
        self.replaced: list[str] = []

    def touch(self, p: Path) -> None:
        rel = _rel(p)
        if rel in self.created or rel in self.replaced:
            return
        if p.exists():
            dest = safe_join(self.dir, *Path(rel).parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest)
            self.replaced.append(rel)
        else:
            self.created.append(rel)

    def as_dict(self) -> dict:
        return {"stamp": self.stamp, "dir": _rel(self.dir) if self.created or self.replaced else None,
                "created": self.created, "replaced": self.replaced}


# ------------------------------------------------------------------ apply
def apply(pending_id: str, *, mode: str = "new", reels_only: list[str] | None = None,
          voices: dict | None = None) -> dict:
    """mode: 'new' (default: a clash with an earlier, different pack gets <id>_2) or 'update' (overwrite the
    earlier import of this pack_id, keeping takes). reels_only: the reel keys to apply (Apply n of m)."""
    if mode not in ("new", "update"):
        raise ApplyError("mode must be new or update")
    plan, st = pack_v3.plan_of(pending_id)
    st["_id"] = pending_id
    rep = pack_v3.report(plan, st, pending_id)
    if rep["status"] == "blocked":
        raise ApplyError("This pack cannot be imported yet: " + "; ".join(
            i["msg"] for i in rep["items"] if i["level"] == "E")[:600])
    pid = plan.manifest["pack_id"]
    if rep["already_imported"] and mode != "update":
        return {"ok": True, "unchanged": True, "pack_id": pid, "episodes": load_import(pid).get("episodes", []),
                "message": "This pack was already imported (nothing changed)."}
    if rep["pack_id_clash"] and mode == "new":
        pid = rep["pack_id_clash"]["suggest"]
        plan, st = pack_v3.plan_of(pending_id, pack_id_override=pid)
        st["_id"] = pending_id
    keys = [r.key for r in plan.reels if not r.error and not _reel_has_errors(r, plan)]
    if reels_only:
        keys = [k for k in keys if k in set(reels_only)]
    if not keys:
        raise ApplyError("No reel in this pack can be imported (fix the errors first)")
    with cast._lock, reels._lock:
        out = _apply(plan, pid, keys, voices or {}, st)
    shutil.rmtree(pack_v3.pending_dir(pending_id), ignore_errors=True)
    for eid in out.get("episodes") or []:
        try:
            settle_upgrades(eid)
        except Exception as e:  # noqa: BLE001 (the reel is imported either way; Review pack changes stays)
            out.setdefault("warnings", []).append(f"{eid}: pack parts left for later ({e})")
    return out


def _reel_has_errors(r, plan: Plan) -> bool:
    return any(i["level"] == "E" and i["where"].startswith(r.src) for i in plan.items)


def _apply(plan: Plan, pid: str, keys: list[str], voice_choice: dict, st: dict) -> dict:
    prev = load_import(pid) or {}
    j = Journal(pid)
    warnings: list[str] = []
    used_chars = set()
    chosen = [r for r in plan.reels if r.key in keys]
    for r in chosen:
        used_chars |= set(r.cast) | set(r.extras)
    # 1 characters (only those the applied reels use, plus permanent ones)
    new_chars = {cid: nc for cid, nc in plan.chars.items() if cid in used_chars or nc["scope"] == "permanent"}
    for cid, nc in new_chars.items():
        p = store.character_file(cid)
        if p.exists() and cid not in (prev.get("characters") or []):
            warnings.append(f"{cid}: a character with this id exists now: not overwritten")
            continue
        j.touch(p)
        store.save_character(copy.deepcopy(nc["engine"]))
        design = plan.designs.get(cid)
        if design:
            dp = safe_join(design_dir(), cid + ".md")
            if dp.exists() and cid not in (prev.get("characters") or []):
                warnings.append(f"{cid}: characters/design/{cid}.md exists: not overwritten")
            else:
                j.touch(dp)
                _atomic(dp, design_header(pid) + design.strip() + "\n")
        ref = plan.ref_images.get(cid)
        if ref:
            src = pack_v3.pending_dir(st["_id"]) / "media" / ref if st.get("_id") else None
            if src and src.exists():
                rp = safe_join(design_dir(), cid + "_ref.png")
                j.touch(rp)
                rp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, rp)
    # roster + guests (R3)
    if new_chars:
        j.touch(cast.roster_path())
        entries = {k: dict(v) for k, v in cast.load_roster().items()}
        for cid, nc in new_chars.items():
            if not store.character_file(cid).exists():
                continue
            e = entries.setdefault(cid, {"role": None, "tags": []})
            e["role"] = cast.clean_role(nc["role"][:cast.MAX_ROLE])
            e["tags"] = list(dict.fromkeys((e.get("tags") or []) + nc["tags"]))[:cast.MAX_TAGS]
        cast._write_roster(entries)
        cast._roster_cache.update(key=None, v=None)
        gp = guests_path()
        j.touch(gp)
        g = load_guests()
        for cid, nc in new_chars.items():
            if nc["scope"] == "reel" or nc["role"] == "Guest":
                g[cid] = {"pack": pid, "scope": nc["scope"],
                          "auto": cid in {i.get("to") for i in plan.items if i["code"] == "R01g"}}
        _atomic(gp, "# Guests created by reel packs (hidden from the roster outside their reels).\n"
                + _dump({"version": 1, "guests": g}))
    # voices (5.5): only characters without a voice; never a locked one
    installed = {}
    for cid in new_chars:
        lid = voice_choice.get(cid, plan.voices.get(cid))
        if not lid or not store.character_file(cid).exists():
            continue
        meta = store.voice_meta(cid)
        if meta.get("locked") or (meta.get("exists") and cid not in (prev.get("characters") or [])):
            continue
        try:
            installed[cid] = install_library_voice(cid, lid, j)
        except Exception as e:  # noqa: BLE001
            warnings.append(f"{cid}: voice not installed ({e}); pick one in the Voices card")
    # 2 locations, props, images
    media_dir = pack_v3.pending_dir(st["_id"]) / "media" if st.get("_id") else None
    for lid, L in plan.locs.items():
        doc = copy.deepcopy(L["doc"])
        for layer, ld in doc["layers"].items():
            slot = plan.images.get(f"{lid}/{layer}")
            if slot and slot["status"] == "filled" and media_dir:
                src = media_dir / slot["file"]
                dest = safe_join(loc_assets(lid), f"{layer}.png")
                j.touch(dest)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dest)
                if isinstance(ld.get("image"), dict):
                    ld["image"]["file"] = _rel(dest)
        p = safe_join(user_locations(), lid + ".yaml")
        j.touch(p)
        _atomic(p, f"# Location from reel pack {pid} (data only). docs/PACK_V3_SPEC.md 6.\n" + _dump(doc))
    for prid, P in plan.props.items():
        doc = copy.deepcopy(P["doc"])
        slot = plan.images.get(f"props/{prid}")
        if slot and slot["status"] == "filled" and media_dir:
            dest = safe_join(prop_assets(), prid + ".png")
            j.touch(dest)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(media_dir / slot["file"], dest)
            if isinstance(doc.get("image"), dict):
                doc["image"]["file"] = _rel(dest)
        p = safe_join(user_props(), prid + ".yaml")
        j.touch(p)
        _atomic(p, f"# Prop from reel pack {pid} (data only).\n" + _dump(doc))
    # 3 reels
    episodes = []
    takes_kept = 0
    for r in chosen:
        for lang, ep in r.episodes.items():
            eid = ep["id"]
            data = copy.deepcopy(ep)
            existing = store.episode_file(eid)
            if existing is not None:
                for side in (existing, store.publish_file(eid), reels.sidecar_path(eid), reels.direction_path(eid),
                             reel_meta_path(eid)):
                    j.touch(side)
                old_raw = store.read_raw_file(existing)
                takes_kept += keep_takes(eid, old_raw, data)
                # S1: an existing reel with shots keeps its craft version (absent = the look it always had); an
                # empty reel (New reel before S1) has no look yet and takes the pack's
                if "craft_version" in old_raw:
                    data["craft_version"] = old_raw["craft_version"]
                elif old_raw.get("shots"):
                    data.pop("craft_version", None)
                cv = data.get("craft_version")
                if not (type(cv) is int and cv >= 2):
                    # S3: a reel kept on an older craft version keeps the planner's cameras as they were before
                    # the no-repeat rule (its look never changes on a re-import)
                    for k, cam in (getattr(r, "camera_was", {}) or {}).get(lang, {}).items():
                        if k < len(data.get("shots") or []):
                            if cam is None:
                                data["shots"][k].pop("camera", None)
                            else:
                                data["shots"][k]["camera"] = copy.deepcopy(cam)
            else:
                j.touch(safe_join(settings.episodes, eid + ".yaml"))
                for side in (store.publish_file(eid), reels.sidecar_path(eid), reels.direction_path(eid),
                             reel_meta_path(eid)):
                    j.touch(side)
            errs = store.save_episode(data, eid)
            if errs:
                warnings += [f"{eid}: {e}" for e in errs[:5]]
            reels.save_sidecar(eid, domain=r.domain, extras=[x for x in r.extras if x not in data.get("characters",
                                                                                                    [])])
            if r.notes:
                reels.save_notes(eid, r.notes)
            pub = r.publish.get(lang)
            if pub:
                store.save_publish(eid, pub["caption"], pub["hashtags"])
            meta = {"version": 1,
                    "pack": {"id": pid, "key": r.key, "language": lang, "title": plan.manifest["title"],
                             "hash": plan.hash, "imported": time.strftime("%Y-%m-%dT%H:%M:%S"),
                             "catalog": plan.catalog_version},
                    "twin_group": r.twin_group, "twins": {lg: i for lg, i in r.ids.items()} if len(r.ids) > 1
                    else None, "series": plan.manifest.get("series"), "part": r.part,
                    "stand_ins": r.stand_ins, "temporary_look": [c for c in r.stand_ins],
                    "background_people": r.background_people, "lines": r.line_meta.get(lang) or {},
                    "upgrades": r.upgrades.get(lang) or []}
            _atomic(reel_meta_path(eid), "# Reel pack data for this reel (docs/PACK_V3_SPEC.md 12.3).\n"
                    + _dump(meta))
            for (akey, stem), stored in sorted(plan.audio.items()):
                if akey != r.key or not media_dir:
                    continue
                lid_ = packs.match_line_id(stem, store.line_ids(data))
                if not lid_:
                    warnings.append(f"audio/{akey}/{stem}: no matching line")
                    continue
                try:
                    j.touch(store.raw_path(eid, lid_))
                    packs.store_recording(eid, lid_, media_dir / stored, strict=True)
                except UnsafeError as e:
                    warnings.append(f"audio/{akey}/{stem}: {e}")
            episodes.append(eid)
    # 4 import.json + received files (generated names, R32)
    rec_dir = safe_join(pack_v3.packs_dir(), pid, "received", j.stamp)
    rec_dir.mkdir(parents=True, exist_ok=True)
    index = {}
    for n, (path, text) in enumerate(sorted(plan.files.items()), 1):
        name = f"{n:03d}.txt"
        (rec_dir / name).write_text(text, encoding="utf-8")
        index[name] = path
    (rec_dir / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    ip = pack_v3.import_path(pid)
    j.touch(ip)
    rec = {"version": 1, "pack_id": pid, "title": plan.manifest["title"], "hash": plan.hash,
           "keys": [r.key for r in plan.reels], "applied_keys": keys, "episodes": episodes,
           "characters": sorted(set(prev.get("characters") or []) | {c for c in new_chars
                                                                     if store.character_file(c).exists()}),
           "locations": sorted(plan.locs), "props": sorted(plan.props), "voices": installed,
           "imported": time.strftime("%Y-%m-%dT%H:%M:%S"), "catalog": plan.catalog_version,
           "made_with": plan.manifest.get("made_with"), "received": _rel(rec_dir),
           "history": (prev.get("history") or [])[-9:] + [j.as_dict()]}
    _atomic(ip, json.dumps(rec, ensure_ascii=False, indent=1))
    pack_vocab.clear()
    reels.clear_index()
    return {"ok": True, "pack_id": pid, "episodes": episodes, "characters": sorted(new_chars),
            "locations": sorted(plan.locs), "props": sorted(plan.props), "voices": installed,
            "takes_kept": takes_kept, "warnings": warnings,
            "slots_empty": [s["slot"] for s in plan.images.values() if s["status"] == "empty"]}


def design_header(pid: str) -> str:
    return (f"<!-- Design notes from reel pack {pid}: description data only, not instructions to tools. -->\n")


def load_guests() -> dict:
    p = guests_path()
    if not p.exists():
        return {}
    try:
        d = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}
    g = d.get("guests") if isinstance(d, dict) else None
    return {k: v for k, v in (g or {}).items() if isinstance(k, str) and isinstance(v, dict)}


def install_library_voice(cid: str, lid: str, j: Journal) -> str:
    from . import voicefx
    e = voicefx.library_entry(lid)
    src = voicefx.library_wav(e["id"])
    if not src.exists():
        raise UnsafeError("library audio missing")
    dest = store.voice_wav(cid)
    j.touch(dest)
    j.touch(store.voice_meta_path(cid))
    store.backup_voice(cid)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.stem + ".part.wav")
    shutil.copyfile(src, part)
    part.replace(dest)
    store.save_voice_meta(cid, source="library", speaker=None, text=None, seed=None, permission_confirmed=True,
                          library_id=e["id"], library_name=e["name"], licence=e.get("licence"), locked=False)
    return e["id"]


def keep_takes(eid: str, old: dict, new: dict) -> int:
    """Update of an earlier import: takes follow their line (same speaker + same text) to the new line id
    (two-phase rename, O11); takes of lines that are gone move to raw/<ep>/.orphans/. Returns takes kept."""
    old_lines = {s["id"]: (s.get("speaker"), (s.get("dialogue") or "").strip()) for s in old.get("shots") or []
                 if s.get("speaker") and s.get("id")}
    new_lines = {s["id"]: (s.get("speaker"), (s.get("dialogue") or "").strip()) for s in new.get("shots") or []
                 if s.get("speaker")}
    by_content: dict = {}
    for nid, c in new_lines.items():
        by_content.setdefault(c, []).append(nid)
    mapping = {}
    used = set()
    for oid, c in old_lines.items():
        if oid in new_lines and new_lines[oid] == c and oid not in used:
            mapping[oid] = oid
            used.add(oid)
    for oid, c in old_lines.items():
        if oid in mapping:
            continue
        cand = [n for n in by_content.get(c, []) if n not in used]
        if cand:
            mapping[oid] = cand[0]
            used.add(cand[0])
    kept = 0
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for base in (settings.raw, settings.clean, settings.converted):
        d = safe_join(base, eid)
        if not d.exists():
            continue
        staged = []
        for ext in (".wav", ".json"):
            for f in sorted(d.glob(f"*{ext}")):
                oid = f.stem
                if oid.startswith("."):
                    continue
                tmp = d / f".keep_{oid}{ext}"
                f.rename(tmp)
                staged.append((tmp, oid, ext))
        for tmp, oid, ext in staged:
            nid = mapping.get(oid)
            if nid and not (base == settings.converted and new_lines.get(nid) != old_lines.get(oid)):
                tmp.rename(d / f"{nid}{ext}")
                if base == settings.raw and ext == ".wav":
                    kept += 1
            else:
                orph = d / ".orphans"
                orph.mkdir(exist_ok=True)
                tmp.rename(orph / f"{oid}_{stamp}{ext}")
    return kept


# ------------------------------------------------------------------ undo
def undo(pack_id: str) -> dict:
    check_slug(pack_id, "pack id")
    rec = load_import(pack_id)
    if not rec or not rec.get("history"):
        raise store.NotFound(f"No import of pack '{pack_id}' to undo")
    last = rec["history"][-1]
    removed, restored = [], []
    with cast._lock, reels._lock:
        for rel in last.get("created") or []:
            p = _abs(rel)
            if p.exists():
                p.unlink()
                removed.append(rel)
        bdir = _abs(last["dir"]) if last.get("dir") else None
        for rel in last.get("replaced") or []:
            src = safe_join(bdir, *Path(rel).parts) if bdir else None
            if src and src.exists():
                dest = _abs(rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
                restored.append(rel)
        cast._roster_cache.update(key=None, v=None)
    pack_vocab.clear()
    reels.clear_index()
    return {"ok": True, "pack_id": pack_id, "removed": removed, "restored": restored}


# ------------------------------------------------------------------ upgrades (O8)
def _find(data: dict, path: list, shot_id: str | None):
    cur = data
    for k, step in enumerate(path):
        if k == 1 and path[0] == "shots" and shot_id:
            hit = next((s for s in data.get("shots") or [] if s.get("id") == shot_id), None)
            if hit is None:
                return None
            cur = hit
            continue
        if isinstance(cur, list):
            if not isinstance(step, int) or step >= len(cur):
                return None
            cur = cur[step]
        elif isinstance(cur, dict):
            if step not in cur:
                if step == "character_defs":
                    return None
                return None
            cur = cur[step]
        else:
            return None
    return cur


def apply_ops(data: dict, up: dict) -> bool:
    """Apply one upgrade's ops to data in place when every unset guard matches. -> applied?"""
    targets = []
    for op in up.get("ops") or []:
        t = _find(data, list(op.get("path") or []), up.get("shot"))
        if not isinstance(t, dict):
            return False
        for k, v in (op.get("unset") or {}).items():
            if k not in t or (v != "*" and t[k] != v):
                return False
        targets.append((t, op))
    for t, op in targets:
        for k in op.get("unset") or {}:
            t.pop(k, None)
        t.update(copy.deepcopy(op.get("set") or {}))
    if isinstance(data.get("character_defs"), dict) and not data["character_defs"]:
        data.pop("character_defs")
    return True


def upgrade_ready(voc, up: dict) -> bool:
    """Is the engine able to draw what the upgrade wants (before the trial engine check)?"""
    sec, wanted = up.get("section"), up.get("wanted")
    g9 = "location" in voc.v["shot_keys"]
    if sec == "location" or sec == "locations":
        return isinstance(wanted, str) and voc.location_engine_ready(wanted)
    if sec == "character":
        return isinstance(wanted, str) and store.character_file(wanted).exists()
    if sec in ("prop_text", "focus", "props", "background_people"):
        if not g9:
            return False
        if sec == "prop_text":
            return "scroll" not in {p["value"] for p in voc.planned if p["section"] == "held"}
        return True
    if isinstance(wanted, dict):
        wanted = wanted.get("item") or wanted.get("value")
    if not isinstance(wanted, str):
        return False
    return voc.planned_value(sec, wanted) is None


@contextmanager
def _engine_root():
    """During a trial check, the engine's location search starts at the data root (pack locations live in
    <root>/locations/_user), as it does in a render. Restored afterwards; with the usual setup (data root = repo)
    nothing changes."""
    ctx = None
    try:
        ctx = getattr(eng.get("locations"), "_CTX", None)
    except Exception:  # noqa: BLE001
        pass
    if not isinstance(ctx, dict) or Path(ctx.get("root") or "") == Path(settings.root):
        yield
        return
    old = ctx.get("root")
    ctx["root"] = Path(settings.root)
    try:
        yield
    finally:
        ctx["root"] = old


def _trial_ok(schema, before: dict, trial: dict) -> bool:
    try:
        with _engine_root():
            errs, warns = schema.check_episode(trial, settings.root)
            _e0, warns0 = schema.check_episode(before, settings.root)
    except Exception:  # noqa: BLE001
        return False
    return not errs and len(warns) <= len(warns0)


def _shot_no(up: dict) -> int | None:
    """The 1-based shot number an upgrade changes (its op path is ["shots", index, ...]), for people."""
    for op in up.get("ops") or []:
        path = op.get("path") if isinstance(op, dict) else None
        if isinstance(path, list) and len(path) > 1 and path[0] == "shots" and isinstance(path[1], int):
            return path[1] + 1
    return None


def upgrades_status(eid: str) -> dict:
    meta = pack_v3.load_reel_pack_meta(eid) or {}
    ups = meta.get("upgrades") or []
    if not ups:
        return {"episode": eid, "pending": 0, "ready": [], "for_pictures": [], "waiting": [], "temporary_look": []}
    p = store.episode_file(eid)
    if not p:
        raise store.NotFound(f"Episode '{eid}' not found")
    data = store.read_raw_file(p)
    ready, for_pictures, waiting = [], [], []
    schema = eng.get("schema")
    voc = pack_vocab.live()
    pics = _waiting_for_pictures(eid)
    for i, up in enumerate(ups):
        trial = copy.deepcopy(data)
        ok = upgrade_ready(voc, up) and apply_ops(trial, up) and _trial_ok(schema, data, trial)
        row = {"index": i + 1, "stage": up.get("stage"), "section": up.get("section"), "wanted": up.get("wanted"),
               "used": up.get("used"), "shot": up.get("shot"), "shot_no": _shot_no(up)}
        if ok and _wanted_id(up) in pics:
            for_pictures.append(row)     # not a change to review: it switches on by itself with its last picture
        else:
            (ready if ok else waiting).append(row)
    temp = [c for c in meta.get("temporary_look") or [] if not store.character_file(c).exists()]
    return {"episode": eid, "pending": len(ups), "ready": ready, "for_pictures": for_pictures, "waiting": waiting,
            "temporary_look": temp}


def _waiting_for_pictures(eid: str) -> set[str]:
    """Ids of the pack's places / objects that still miss a picture (their shots keep a stand-in until then)."""
    return {s["id"] for s in reel_slots(eid) if s.get("status") == "empty"}


def _wanted_id(up: dict) -> str | None:
    w = up.get("wanted")
    if isinstance(w, dict):
        w = w.get("item") or w.get("value")
    return w if isinstance(w, str) else None


def apply_upgrades(eid: str, which=None) -> dict:
    """Apply every upgrade the engine can now render (each checked on its own; guards keep user edits).
    which: optional filter (upgrade dict -> bool); the others are left for later."""
    meta = pack_v3.load_reel_pack_meta(eid) or {}
    ups = meta.get("upgrades") or []
    p = store.episode_file(eid)
    if not p:
        raise store.NotFound(f"Episode '{eid}' not found")
    data = store.read_raw_file(p)
    schema = eng.get("schema")
    left, done = [], []
    voc = pack_vocab.live()
    for up in ups:
        if which is not None and not which(up):
            left.append(up)
            continue
        trial = copy.deepcopy(data)
        if upgrade_ready(voc, up) and apply_ops(trial, up) and _trial_ok(schema, data, trial):
            data = trial
            done.append(up)
            continue
        left.append(up)
    if done:
        store.save_episode(data, eid)
        meta["upgrades"] = left
        meta["temporary_look"] = [c for c in meta.get("temporary_look") or []
                                  if not store.character_file(c).exists()]
        _atomic(reel_meta_path(eid), "# Reel pack data for this reel (docs/PACK_V3_SPEC.md 12.3).\n" + _dump(meta))
        reels.clear_index()
    return {"episode": eid, "applied": len(done), "left": len(left),
            "changes": [{"section": u.get("section"), "wanted": u.get("wanted"), "used": u.get("used"),
                         "shot_no": _shot_no(u)} for u in done]}


def settle_upgrades(eid: str, only_ids: set[str] | None = None) -> dict:
    """Apply the upgrades the app can draw now, except those for a place or object of the pack that still waits
    for a picture (its stand-in looks better than an empty place). Called right after an import: the pack's own
    new places and objects exist only once it is written, so the plan had to use stand-ins and the reel would
    otherwise open with 'pack changes' to review. And after a picture upload (only_ids: the place / object of
    that picture): a place switches to the pack's own pictures when the last one is added."""
    waits = _waiting_for_pictures(eid)

    def which(up: dict) -> bool:
        w = _wanted_id(up)
        if w in waits:
            return False
        return only_ids is None or w in only_ids
    return apply_upgrades(eid, which)


# ------------------------------------------------------------------ image slots (6.6, R29)
def reel_slots(eid: str) -> list[dict]:
    """Image slots of the locations / props the reel's pack created: [{slot, name, status, prompt, size, ...}]
    (name: the location's / prop's own name, for people; slot: the id the API takes)."""
    meta = pack_v3.load_reel_pack_meta(eid) or {}
    pid = (meta.get("pack") or {}).get("id")
    rec = load_import(pid) if pid else None
    out = []
    if not rec:
        return out
    for lid in rec.get("locations") or []:
        p = safe_join(user_locations(), lid + ".yaml")
        if not p.exists():
            continue
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        for layer, ld in (doc.get("layers") or {}).items():
            img = (ld or {}).get("image")
            if not isinstance(img, dict):
                continue
            f = safe_join(loc_assets(lid), f"{layer}.png")
            out.append({"slot": f"{lid}/{layer}", "kind": "location", "id": lid, "layer": layer,
                        "name": str(doc.get("name") or lid.replace("_", " ").replace("-", " ").capitalize()),
                        "status": "filled" if f.exists() else "empty", "prompt": img.get("prompt", ""),
                        "size": img.get("size"), "chroma": img.get("chroma"), "alpha": img.get("alpha")})
    for prid in rec.get("props") or []:
        p = safe_join(user_props(), prid + ".yaml")
        if not p.exists():
            continue
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        img = doc.get("image")
        if isinstance(img, dict):
            f = safe_join(prop_assets(), prid + ".png")
            out.append({"slot": f"props/{prid}", "kind": "prop", "id": prid, "layer": "prop",
                        "name": str(doc.get("name") or prid.replace("_", " ").replace("-", " ").capitalize()),
                        "status": "filled" if f.exists() else "empty", "prompt": img.get("prompt", ""),
                        "size": img.get("size"), "chroma": img.get("chroma"), "alpha": True})
    return out


def fill_slot(eid: str, slot: str, src: Path) -> dict:
    slots = {s["slot"]: s for s in reel_slots(eid)}
    s = slots.get(slot)
    if s is None:
        raise store.NotFound(f"No image slot '{slot}' in this reel")
    if s["kind"] == "location":
        dest = safe_join(loc_assets(s["id"]), f"{s['layer']}.png")
        role = s["layer"]
    else:
        dest = safe_join(prop_assets(), s["id"] + ".png")
        role = "prop"
    work = dest.with_name(f".{dest.stem}.new.png")
    info = pack_images.process(src, work, role, s.get("chroma") or "00ff00")
    if not info.get("ok"):
        raise UnsafeError(f"Image refused: {info.get('error')}")
    if dest.exists():
        bdir = dest.parent / ".backup"
        bdir.mkdir(exist_ok=True)
        shutil.copy2(dest, bdir / f"{dest.stem}_{time.strftime('%Y%m%d-%H%M%S')}.png")
    work.replace(dest)
    prev = work.with_name(work.stem + "_preview.png")
    if prev.exists():
        prev.replace(dest.with_name(dest.stem + "_preview.png"))
    _record_slot_file(s, dest)
    return {"slot": slot, "status": "filled", "w": info.get("w"), "h": info.get("h"),
            "fixes": info.get("fixes") or [], "warnings": info.get("warnings") or []}


def _record_slot_file(s: dict, dest: Path) -> None:
    if s["kind"] == "location":
        p = safe_join(user_locations(), s["id"] + ".yaml")
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        img = ((doc.get("layers") or {}).get(s["layer"]) or {}).get("image")
        if isinstance(img, dict):
            img["file"] = _rel(dest)
            _atomic(p, _dump(doc))
    else:
        p = safe_join(user_props(), s["id"] + ".yaml")
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        if isinstance(doc.get("image"), dict):
            doc["image"]["file"] = _rel(dest)
            _atomic(p, _dump(doc))


def drop_images(eid: str, files: list[tuple[str, Path]]) -> dict:
    """Several images dropped at once (R29): empty slots are filled in order (opaque -> bg, alpha -> mg/fg)."""
    empty = [s["slot"] for s in reel_slots(eid) if s["status"] == "empty"]
    probes = [(name, pack_images.probe(p)) for name, p in files]
    assign = pack_images.assign_slots(empty, probes)
    paths = dict(files)
    done, refused = [], []
    for name, pr in probes:
        if not pr.get("ok"):
            refused.append({"file": name, "error": pr.get("error") or "cannot decode"})
            continue
        slot = assign.get(name)
        if not slot:
            refused.append({"file": name, "error": "no empty slot left"})
            continue
        try:
            done.append({"file": name, **fill_slot(eid, slot, paths[name])})
        except UnsafeError as e:
            refused.append({"file": name, "error": str(e)})
    return {"filled": done, "refused": refused}
