"""Importing scripts, recording zips and episode packs. Data only: nothing from an upload is ever executed."""
from __future__ import annotations

import json
import os
import shutil
import zipfile
from pathlib import Path, PurePosixPath

import yaml

from . import config, store
from .config import DATA_EXTS
from . import engine_bridge as eng
from .config import settings
from .safety import (UnsafeError, audio_quality, check_slug, extract_zip,
                     normalise_audio, safe_join, slugify, tmpdir)


class PackError(UnsafeError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def parse_script(path: Path, filename: str, ep_id: str | None = None) -> dict:
    """YAML / JSON episode, or the old pipe-separated txt (via engine.schema.from_txt)."""
    ext = Path(filename).suffix.lower()
    text = path.read_text(encoding="utf-8-sig")
    if ext in (".yaml", ".yml"):
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as e:
            raise PackError([f"{filename}: not valid YAML: {e}"])
    elif ext == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise PackError([f"{filename}: not valid JSON: {e}"])
    elif ext == ".txt":
        schema = eng.get("schema")
        from_txt = getattr(schema, "from_txt", None)
        if not from_txt:
            raise PackError(["This engine version cannot import .txt scripts"])
        eid = ep_id or slugify(Path(filename).stem, "episode")
        tmp = tmpdir("txt_") / f"{eid}.txt"
        tmp.write_text(text, encoding="utf-8")
        try:
            data = from_txt(tmp)
        except TypeError:
            data = from_txt(text)
        except Exception as e:  # noqa: BLE001
            raise PackError([f"{filename}: {e}"])
        finally:
            shutil.rmtree(tmp.parent, ignore_errors=True)
        if isinstance(data, dict):
            data.setdefault("id", eid)
    else:
        raise PackError([f"{filename}: use .yaml, .json or .txt"])
    if not isinstance(data, dict):
        raise PackError([f"{filename}: the top level must be a mapping (key: value)"])
    if ep_id:
        data["id"] = ep_id
    if not data.get("id"):
        data["id"] = slugify(Path(filename).stem, "episode")
    return data


def import_script(path: Path, filename: str, ep_id: str | None, overwrite: bool) -> dict:
    data = parse_script(path, filename, ep_id)
    eid = data["id"]
    try:
        check_slug(eid, "episode id")
    except UnsafeError as e:
        raise PackError([str(e)])
    errors = store.validate(data, with_root=False)
    if errors:
        raise PackError(errors)
    if store.episode_file(eid) and not overwrite:
        raise PackError([f"Episode '{eid}' already exists. Tick 'overwrite' or choose another id."])
    warnings = store.save_episode(data, eid)
    return {"id": eid, "warnings": warnings}


def match_line_id(stem: str, ids: list[str]) -> str | None:
    """File name -> line id. Exact id, or a unique number prefix ('01', '01_take2')."""
    stem = stem.lower().strip()
    if stem in ids:
        return stem
    num = stem.split("_")[0].split("-")[0].split(" ")[0]
    if num.isdigit():
        hits = [i for i in ids if i.split("_")[0].lstrip("0") == num.lstrip("0")]
        if len(hits) == 1:
            return hits[0]
    return None


def store_recording(ep_id: str, line_id: str, src: Path, strict: bool = False) -> dict:
    """Normalise into a temp file, keep the previous take in raw/<ep>/.prev/ (for Undo), then swap the new
    take in atomically. Raises UnsafeError when the audio cannot be decoded (the old take is kept)."""
    dest = store.raw_path(ep_id, line_id)
    work = tmpdir("take_")
    try:
        new = normalise_audio(src, work / "take.wav", strict=strict)
        q = audio_quality(new)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            prev = store.prev_raw_path(ep_id, line_id)
            prev.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, prev)
        os.replace(new, dest)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {"line_id": line_id, **q}


def import_recordings_zip(ep_id: str, zpath: Path) -> dict:
    data = store.load_episode(ep_id)
    ids = store.line_ids(data)
    work = tmpdir("rzip_")
    try:
        files = extract_zip(zpath, work, config.AUDIO_EXTS, ignored_exts=config.IGNORED_EXTS)
        saved, unmatched, errors = [], [], {}
        seen = set()
        for f in sorted(files):
            lid = match_line_id(f.stem, ids)
            if not lid:
                unmatched.append(str(f.relative_to(work)))
                continue
            if lid in seen:
                errors[lid] = f"two files for this line; used the first, skipped {f.name}"
                continue
            seen.add(lid)
            try:
                saved.append(store_recording(ep_id, lid, f))
            except UnsafeError as e:
                errors[lid] = str(e)
        missing = [i for i in ids if not store.raw_path(ep_id, i).exists()]
        return {"saved": saved, "unmatched": unmatched, "errors": errors, "missing": missing}
    finally:
        shutil.rmtree(work, ignore_errors=True)


PACK_EXTS = DATA_EXTS | config.PACK_AUDIO_EXTS | config.IMAGE_EXTS
MEDIA_DIRS = {"music": config.PACK_AUDIO_EXTS, "sfx": config.PACK_AUDIO_EXTS, "images": config.IMAGE_EXTS}


def import_pack(zpath: Path, *, ep_id: str | None = None, overwrite: bool = False,
                overwrite_characters: bool = False, dry_run: bool = False) -> dict:
    """Episode pack zip:
        <episode>.yaml|.json            exactly one, at the top (or inside one wrapping folder)
        direction.md                    optional: the reel's direction notes (top level only, UTF-8, <= 32 KB);
                                        stored when the reel has none or overwrite is set. Every other .md
                                        (BRIEF.md, directions/...) is ignored, so a pack never changes the briefs.
        characters/<id>.yaml            optional
        audio/<line_id>.wav|m4a|mp3     optional pre-recorded lines -> raw/<episode>/
        music/ sfx/ images/             optional media -> assets/user/<episode>/...
    """
    work = tmpdir("pack_")
    try:
        files = extract_zip(zpath, work, PACK_EXTS, ignored_exts=config.IGNORED_EXTS)
        rels = [PurePosixPath(f.relative_to(work).as_posix()) for f in files]
        # unwrap a single top folder (zipping a folder in Finder does this)
        tops = {r.parts[0] for r in rels if len(r.parts) > 1} | {"" for r in rels if len(r.parts) == 1}
        prefix = None
        if len(tops) == 1 and "" not in tops and next(iter(tops)) not in ("characters", "audio", *MEDIA_DIRS):
            prefix = next(iter(tops))
            rels = [PurePosixPath(*r.parts[1:]) for r in rels]
        base = work / prefix if prefix else work
        errors: list[str] = []
        notes = read_pack_notes(zpath, f"{prefix}/direction.md" if prefix else "direction.md")
        ep_files = [r for r in rels if len(r.parts) == 1 and r.suffix.lower() in DATA_EXTS]
        if len(ep_files) != 1:
            raise PackError([f"The pack must contain exactly one episode .yaml or .json at the top level "
                             f"(found {len(ep_files)}: {', '.join(map(str, ep_files)) or 'none'})"])
        ep_rel = ep_files[0]
        data = parse_script(base / ep_rel, ep_rel.name, ep_id)
        eid = data["id"]
        try:
            check_slug(eid, "episode id")
        except UnsafeError as e:
            errors.append(str(e))

        chars, audio, media, unknown = [], [], [], []
        for r in rels:
            if r == ep_rel:
                continue
            top = r.parts[0] if len(r.parts) > 1 else ""
            ext = r.suffix.lower()
            if top == "characters" and len(r.parts) == 2 and ext in (".yaml", ".yml", ".json"):
                chars.append(r)
            elif top == "audio" and len(r.parts) == 2 and ext in config.PACK_AUDIO_EXTS:
                audio.append(r)
            elif top in MEDIA_DIRS and ext in MEDIA_DIRS[top]:
                media.append(r)
            else:
                unknown.append(str(r))
        if unknown:
            errors.append("Files in unexpected places: " + ", ".join(unknown[:10])
                          + (" ..." if len(unknown) > 10 else ""))

        char_data = []
        for r in chars:
            try:
                cd = store.read_raw_file(base / r)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{r}: cannot read: {e}")
                continue
            cd.setdefault("id", r.stem)
            try:
                check_slug(cd["id"], "character id")
            except UnsafeError as e:
                errors.append(f"{r}: {e}")
                continue
            char_data.append(cd)

        ids = store.line_ids(data) if isinstance(data.get("shots"), list) else []
        audio_map = {}
        for r in audio:
            if r.stem not in ids:
                errors.append(f"{r}: no spoken line with id '{r.stem}' (audio files must be named by line id)")
            elif r.stem in audio_map:
                errors.append(f"{r}: more than one audio file for line '{r.stem}'")
            else:
                audio_map[r.stem] = r

        # validate the episode (structure only; pack characters count as known)
        if not errors:
            errors += _validate_with_pack_chars(data, char_data)
        if not errors and store.episode_file(eid) and not overwrite:
            errors.append(f"Episode '{eid}' already exists. Tick 'overwrite' or give a new id.")
        if errors:
            raise PackError(errors)

        report = {"id": eid, "characters": [], "skipped_characters": [], "audio": [], "media": [],
                  "warnings": [], "dry_run": dry_run, "direction": notes is not None}
        if dry_run:
            report.update(characters=[c["id"] for c in char_data], audio=sorted(audio_map),
                          media=[str(m) for m in media])
            return report

        # write: characters, media, audio, episode
        existing = set(_safe_list_chars())
        for cd in char_data:
            if cd["id"] in existing and not overwrite_characters:
                report["skipped_characters"].append(cd["id"])
                continue
            store.save_character(cd)
            report["characters"].append(cd["id"])
        for r in media:
            dest = safe_join(settings.assets_user, eid, *r.parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(base / r, dest)
            report["media"].append(str(dest.relative_to(settings.root)))
        for lid, r in sorted(audio_map.items()):
            try:
                q = store_recording(eid, lid, base / r)
                report["audio"].append(lid)
                if q["warnings"]:
                    report["warnings"].append(f"{lid}: {', '.join(q['warnings'])}")
            except UnsafeError as e:
                report["warnings"].append(f"{lid}: {e}")
        report["warnings"] += store.save_episode(data, eid)
        if notes is not None:
            from . import reels
            if overwrite or not reels.direction_path(eid).exists():
                reels.save_notes(eid, notes)
            else:
                report["direction"] = False   # the reel keeps its own notes
        return report
    finally:
        shutil.rmtree(work, ignore_errors=True)


MAX_PACK_NOTES = 32 * 1024


def read_pack_notes(zpath: Path, name: str) -> str | None:
    """The pack's direction.md at exactly `name` (top level after the wrapper folder), or None. extract_zip has
    already refused unsafe names. Over 32 KB, not UTF-8 or with NUL bytes: the pack is refused."""
    with zipfile.ZipFile(zpath) as zf:
        info = next((i for i in zf.infolist() if i.filename == name and not i.is_dir()), None)
        if info is None:
            return None
        if info.file_size > MAX_PACK_NOTES:
            raise PackError([f"{name}: direction notes are too long (limit 32 KB)"])
        with zf.open(info) as f:
            blob = f.read(MAX_PACK_NOTES + 1)
    if len(blob) > MAX_PACK_NOTES:
        raise PackError([f"{name}: direction notes are too long (limit 32 KB)"])
    try:
        text = blob.decode("utf-8")
    except UnicodeDecodeError:
        raise PackError([f"{name}: direction notes must be UTF-8 text"])
    if "\x00" in text:
        raise PackError([f"{name}: direction notes contain NUL bytes"])
    return text


def _safe_list_chars() -> list[str]:
    try:
        return store.list_characters()
    except Exception:  # noqa: BLE001
        return []


def _validate_with_pack_chars(data: dict, char_data: list[dict]) -> list[str]:
    errors = store.validate(data, with_root=False)
    if not char_data:
        return errors
    pack_ids = {c["id"] for c in char_data}
    # drop "unknown character X" complaints for characters the pack itself brings
    return [e for e in errors
            if "character" not in e.lower() or not any(f"'{cid}'" in e for cid in pack_ids)]
