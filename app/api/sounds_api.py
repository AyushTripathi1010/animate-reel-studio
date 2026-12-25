"""Routes of My sounds (docs/SOUND_LIBRARY_SPEC.md 4). Included by main.py, so the local-only middleware and the
exception handlers apply. Logic: app/api/sounds.py (library, drafts, usage, shot edits), app/api/sound_import.py
(safe decoding), engine/soundlib.py (index, DSP, bake rule, built-ins)."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import config, runtime, sound_import, sounds
from .config import settings
from .safety import TooLarge, UnsafeError, extract_zip, rmtree_quiet, save_upload, tmpdir

router = APIRouter()


class Origin(BaseModel):
    kind: str = "own"
    source_name: str | None = None
    licence: str | None = None
    url: str | None = None
    author: str | None = None
    credit: str | None = None
    copied_from: str | None = None
    rights: dict | None = None


class SaveSound(BaseModel):
    name: str = ""
    category: str = "other"
    tags: list[str] = []
    genres: list[str] = []
    description: str = ""
    has_voice: bool | None = None
    gain_db: float | None = 0.0
    origin: Origin = Origin()
    ai_catalog: bool | None = None
    edit: dict = {}
    replace: str | None = None
    allow_duplicate: bool = False


class PatchSound(BaseModel):
    name: str | None = None
    category: str | None = None
    tags: list[str] | None = None
    genres: list[str] | None = None
    description: str | None = None
    has_voice: bool | None = None
    gain_db: float | None = None
    ai_catalog: bool | None = None
    origin: Origin | None = None


class PreviewReq(BaseModel):
    category: str = "other"
    edit: dict = {}


class CleanupReq(BaseModel):
    mode: str = "speech"


class AddSfx(BaseModel):
    sound: str | None = None
    name: str | None = None
    at: Any = 0
    gain_db: float | None = None


class EditSfx(BaseModel):
    expect: dict = {}
    at: Any = None
    gain_db: float | None = None


def _wav(p: Path) -> FileResponse:
    return FileResponse(p, media_type="audio/wav", headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------ library
@router.get("/api/sounds/meta")
def sounds_meta():
    return sounds.meta()


@router.get("/api/sounds")
def sounds_list(q: str = "", category: list[str] = Query(default=[]), tag: list[str] = Query(default=[]),
                origin: list[str] = Query(default=[]), genre: str | None = None, bake: str | None = None,
                sort: str = "new", limit: int = 30, offset: int = 0):
    return sounds.list_sounds(q, category, tag, origin, genre, bake, sort, limit, offset)


# drafts come before /api/sounds/{sid} so "drafts" is never read as a sound id
@router.get("/api/sounds/drafts")
def drafts_list():
    return {"drafts": sounds.list_drafts()}


@router.post("/api/sounds/drafts")
async def drafts_create(files: list[UploadFile] = File(...), how: str = Form("upload"), offset: float = Form(0.0)):
    if how not in ("upload", "recording"):
        raise sounds.SoundError(400, "how must be upload or recording")
    if len(files) > config.SOUND_MAX_FILES:
        raise sounds.SoundError(400, f"At most {config.SOUND_MAX_FILES} files at a time")
    if offset < 0 or offset > config.SOUND_MAX_INPUT_S:
        raise sounds.SoundError(400, "Start at is outside the file")
    drafts, errors = [], []
    seen: dict[str, str] = {}
    too_large = False
    for up in files:
        label = sound_import.clean_name(up.filename)
        work = tmpdir("sndimp_")
        try:
            try:
                src = await save_upload(up, work / "in.bin", config.SOUND_MAX_UPLOAD)
            except TooLarge:
                too_large = True
                errors.append({"file": label, "message": f"This file is too large (limit "
                                                         f"{config.SOUND_MAX_UPLOAD // config.MB} MB)."})
                continue
            except UnsafeError:
                errors.append({"file": label, "message": "This file is empty."})
                continue
            if _is_zip(src):
                d, e = await run_in_threadpool(_import_zip, src, work, label, how, seen)
                drafts += d
                errors += e
                continue
            try:
                res = await run_in_threadpool(sound_import.import_file, src, work, label, offset)
            except UnsafeError as ex:
                errors.append({"file": label, "message": str(ex)})
                continue
            v = _draft_once(res, how, seen, drafts)
            if v:
                drafts.append(v)
        finally:
            rmtree_quiet(work)
    if not drafts and errors:
        status = 413 if too_large and len(errors) == 1 else 400
        return JSONResponse({"detail": errors[0]["message"], "drafts": [], "errors": errors}, status_code=status)
    return {"drafts": drafts, "errors": errors}


def _is_zip(p: Path) -> bool:
    try:
        with open(p, "rb") as f:
            return f.read(4) == b"PK\x03\x04"
    except OSError:
        return False


def _draft_once(res: dict, how: str, seen: dict, drafts: list) -> dict | None:
    if res["content_sha"] in seen:
        for d in drafts:
            if d["draft_id"] == seen[res["content_sha"]] and "duplicate_in_batch" not in d["warnings"]:
                d["warnings"].append("duplicate_in_batch")
                d["messages"].append(sounds.WARNING_TEXT["duplicate_in_batch"])
                m = sounds.draft_meta(d["draft_id"])
                m["warnings"] = d["warnings"]
                sounds._write_meta(d["draft_id"], m)
        return None
    v = sounds.new_draft(res, how)
    seen[res["content_sha"]] = v["draft_id"]
    return v


def _import_zip(src: Path, work: Path, label: str, how: str, seen: dict) -> tuple[list, list]:
    drafts, errors = [], []
    try:
        entries = extract_zip(src, work / "zip", config.SOUND_EXTS | {".zip"}, ignore_unknown=True,
                              unique_names=True, max_entries=config.SOUND_ZIP_MAX_ENTRIES,
                              max_total=config.SOUND_ZIP_MAX_TOTAL)
    except UnsafeError as ex:
        return [], [{"file": label, "message": str(ex)}]
    base = (work / "zip").resolve()
    for p in entries:
        rel = p.resolve().relative_to(base).as_posix()
        name = f"zip:{rel}"
        if p.suffix.lower() == ".zip":
            errors.append({"file": name, "message": "A zip inside a zip is skipped: unpack it first."})
            continue
        ew = work / f"e{len(drafts) + len(errors)}"
        ew.mkdir()
        try:
            shutil.move(str(p), str(ew / "in.bin"))
            res = sound_import.import_file(ew / "in.bin", ew, rel)
            v = _draft_once(res, "zip" if how == "upload" else how, seen, drafts)
            if v:
                drafts.append(v)
        except UnsafeError as ex:
            errors.append({"file": name, "message": str(ex)})
        finally:
            rmtree_quiet(ew)
    if not entries:
        errors.append({"file": label, "message": "No sound files in this zip."})
    return drafts, errors


@router.get("/api/sounds/drafts/{did}")
def draft_get(did: str):
    return sounds.draft_view(sounds.draft_meta(did))


@router.delete("/api/sounds/drafts/{did}")
def draft_delete(did: str):
    sounds.delete_draft(did)
    return {"deleted": did}


@router.get("/api/sounds/drafts/{did}/audio")
def draft_audio(did: str, variant: str = "source", h: str | None = None):
    return _wav(sounds.draft_file(did, variant, h))


@router.get("/api/sounds/drafts/{did}/peaks")
def draft_peaks(did: str, bins: int = 600, variant: str = "source"):
    return sounds.peaks_of(sounds.draft_file(did, "cleaned" if variant == "cleaned" else "source"), bins)


@router.post("/api/sounds/drafts/{did}/preview")
async def draft_preview(did: str, req: PreviewReq):
    return await run_in_threadpool(sounds.preview, did, req.category, req.edit)


@router.post("/api/sounds/drafts/{did}/cleanup")
def draft_cleanup(did: str, req: CleanupReq):
    from . import pipeline, tasks
    if req.mode != "speech":
        raise sounds.SoundError(400, "mode must be speech")
    sounds.draft_meta(did)
    if not pipeline.dfn_available():
        raise sounds.SoundError(409, "Speech cleanup needs the voice cleaner (Setup: Svara environment)")
    job = runtime.jobs().submit("sound_cleanup", tasks.sound_cleanup_job(did), queue_name="gpu",
                                title=f"Speech cleanup ({did[:6]})", params={"key": did, "draft": did},
                                unique=True)
    return {"job": job}


@router.post("/api/sounds/drafts/{did}/save", status_code=201)
async def draft_save(did: str, req: SaveSound):
    return await run_in_threadpool(sounds.save, did, req.model_dump())


# ------------------------------------------------------------------ one sound
@router.get("/api/sounds/trash")
def sound_trash():
    """Deleted sounds that can be restored for 30 days (Sounds > Deleted sounds in the UI)."""
    return {"trash": sounds.trash(), "days": config.SOUND_TRASH_DAYS}


@router.get("/api/sounds/{sid}")
def sound_get(sid: str):
    return sounds.with_usage(sounds.get_entry(sid))


@router.get("/api/sounds/{sid}/audio")
async def sound_audio(sid: str, v: str | None = None):
    return _wav(await run_in_threadpool(sounds.audio_file, sid))


@router.get("/api/sounds/{sid}/peaks")
async def sound_peaks(sid: str, bins: int = 600):
    p = await run_in_threadpool(sounds.audio_file, sid)
    return sounds.peaks_of(p, bins)


@router.patch("/api/sounds/{sid}")
async def sound_patch(sid: str, req: PatchSound):
    body = {k: v for k, v in req.model_dump(exclude_unset=True).items()}
    return await run_in_threadpool(sounds.patch, sid, body)


@router.post("/api/sounds/{sid}/reedit")
async def sound_reedit(sid: str):
    return {"draft": await run_in_threadpool(sounds.reedit, sid)}


@router.get("/api/sounds/{sid}/usage")
def sound_usage(sid: str):
    sounds.get_entry(sid)
    return {"used_in": sounds.usage().get(sid) or []}


@router.delete("/api/sounds/{sid}")
def sound_delete(sid: str, force: bool = False):
    return sounds.delete(sid, force)


@router.post("/api/sounds/{sid}/restore")
def sound_restore(sid: str):
    return sounds.restore(sid)


# ------------------------------------------------------------------ sounds in a reel
def _render_busy(ep: str) -> None:
    d = runtime.jobs().find_active(episode=ep, kind="render")
    if d:
        raise sounds.SoundError(409, "This reel is being rendered: wait for it to finish.")


@router.get("/api/episodes/{ep}/sfx")
def episode_sfx(ep: str):
    return sounds.episode_sfx(ep)


@router.post("/api/episodes/{ep}/shots/{shot_id}/sfx")
def episode_sfx_add(ep: str, shot_id: str, req: AddSfx):
    _render_busy(ep)
    return sounds.add_sfx(ep, shot_id, req.model_dump())


@router.patch("/api/episodes/{ep}/shots/{shot_id}/sfx/{i}")
def episode_sfx_edit(ep: str, shot_id: str, i: int, req: EditSfx):
    _render_busy(ep)
    return sounds.edit_sfx(ep, shot_id, i, req.model_dump(exclude_unset=True))


@router.delete("/api/episodes/{ep}/shots/{shot_id}/sfx/{i}")
def episode_sfx_delete(ep: str, shot_id: str, i: int, expect_sound: str | None = None,
                       expect_name: str | None = None, expect_file: str | None = None):
    _render_busy(ep)
    return sounds.remove_sfx(ep, shot_id, i, {"sound": expect_sound, "name": expect_name, "file": expect_file})


@router.post("/api/episodes/{ep}/sounds/{sid}/remove")
def episode_drop_missing_sound(ep: str, sid: str):
    """Remove a deleted sound from every shot of a reel (the reel cannot be opened while it names it)."""
    _render_busy(ep)
    return sounds.drop_missing_sound(ep, sid)


@router.get("/api/episodes/{ep}/cues")
def episode_cues(ep: str, variant: str = "uncensored"):
    return sounds.cues(ep, variant)


__all__ = ["router", "settings"]
