"""Reel Studio API. Run: app-env/bin/uvicorn app.api.main:app --host 127.0.0.1 --port 8765"""
from __future__ import annotations

import copy
import json
import re
import shutil
from pathlib import Path
from typing import Any

import yaml
from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import config, packs, setup_status, store, tasks
from . import engine_bridge as eng
from .config import settings
from .jobs import JobManager
from .safety import (UnsafeError, audio_quality, check_line_id, check_slug, normalise_audio, save_upload,
                     tmpdir, upload_ext, WARNING_TEXT)

app = FastAPI(title="Reel Studio API", version="1.0")

_jobs: JobManager | None = None


def jobs() -> JobManager:
    global _jobs
    if _jobs is None or _jobs.dir != settings.jobs:
        _jobs = JobManager(settings.jobs)
    return _jobs


def reset_for_tests(root: Path):
    """Point the API at another data root (tests)."""
    global _jobs
    settings.root = Path(root).resolve()
    _jobs = None


# ------------------------------------------------------------------ errors
@app.exception_handler(packs.PackError)
async def _pack_err(_req: Request, e: packs.PackError):
    return JSONResponse({"detail": str(e), "errors": e.errors}, status_code=422)


@app.exception_handler(UnsafeError)
async def _unsafe(_req: Request, e: UnsafeError):
    code = 413 if e.__class__.__name__ == "TooLarge" else 400
    return JSONResponse({"detail": str(e)}, status_code=code)


@app.exception_handler(store.NotFound)
async def _nf(_req: Request, e: store.NotFound):
    return JSONResponse({"detail": str(e)}, status_code=404)


@app.exception_handler(eng.EngineUnavailable)
async def _eng(_req: Request, e: eng.EngineUnavailable):
    return JSONResponse({"detail": str(e).splitlines()[0], "engine_error": str(e)}, status_code=503)


def busy(episode: str | None = None, kind: str | None = None, key: str | None = None):
    for d in jobs().list(episode=episode, kind=kind, active_only=True, limit=100):
        if key is None or d.get("params", {}).get("key") == key:
            raise HTTPException(409, f"A {d['kind']} job is already running or waiting ({d['id']}).")


# ------------------------------------------------------------------ basics
@app.get("/api/health")
def health():
    return {"ok": True, "root": str(settings.root)}


@app.get("/api/setup/status")
def get_setup_status():
    return setup_status.status()


@app.post("/api/setup/fix/{step}")
def setup_fix(step: str):
    if step not in tasks.SETUP_STEPS:
        raise HTTPException(404, f"Unknown setup step '{step}'")
    busy(kind="setup", key=step)
    return jobs().submit("setup", tasks.setup_job(step), queue_name="setup", title=tasks.SETUP_STEPS[step],
                         params={"key": step})


@app.get("/api/setup/steps")
def setup_steps():
    return tasks.SETUP_STEPS


@app.get("/api/options")
def options():
    return eng.options()


@app.get("/api/speakers")
def speakers():
    return {"speakers": config.SVARA_SPEAKERS, "default_text": config.DEFAULT_VOICE_TEXT}


# ------------------------------------------------------------------ jobs
@app.get("/api/jobs")
def list_jobs(episode: str | None = None, kind: str | None = None, active: bool = False, limit: int = 30):
    return jobs().list(episode=episode, kind=kind, active_only=active, limit=min(limit, 200))


@app.get("/api/jobs/{jid}")
def get_job(jid: str, tail: int = 40):
    j = jobs().get(jid)
    if not j:
        raise HTTPException(404, "Job not found")
    return {**j.data, "log_tail": jobs().log_tail(jid, min(tail, 500))}


@app.get("/api/jobs/{jid}/log")
def get_job_log(jid: str):
    j = jobs().get(jid)
    if not j or not j.log_path.exists():
        raise HTTPException(404, "No log")
    return FileResponse(j.log_path, media_type="text/plain", filename=f"{jid}.log")


@app.post("/api/jobs/{jid}/cancel")
def cancel_job(jid: str):
    d = jobs().cancel(jid)
    if not d:
        raise HTTPException(404, "Job not found")
    return d


# ------------------------------------------------------------------ characters
def _char_summary(cid: str) -> dict:
    out = {"id": cid, "voice": store.voice_meta(cid)}
    try:
        c = store.load_character(cid)
        out.update(name=c.get("name", cid), kind=c.get("kind"), data=c)
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)
    return out


@app.get("/api/characters")
def list_characters():
    return [_char_summary(c) for c in store.list_characters()]


@app.post("/api/characters")
def create_character(data: dict = Body(...)):
    cid = check_slug(data.get("id") or "", "character id")
    if cid in store.list_characters():
        raise HTTPException(409, f"Character '{cid}' already exists")
    store.save_character(data)
    return _char_summary(cid)


@app.get("/api/characters/{cid}")
def get_character(cid: str):
    return _char_summary(check_slug(cid, "character id"))


@app.put("/api/characters/{cid}")
def put_character(cid: str, data: dict = Body(...)):
    check_slug(cid, "character id")
    data = {**data, "id": cid}
    store.save_character(data)
    return _char_summary(cid)


@app.delete("/api/characters/{cid}")
def delete_character(cid: str):
    p = store.character_file(cid)
    if not p.exists():
        raise HTTPException(404, f"Character '{cid}' not found")
    if store.voice_meta(cid).get("locked"):
        raise HTTPException(409, "Unlock the voice before deleting this character")
    used = []
    for eid in store.list_episode_ids():
        try:
            if cid in (store.load_episode(eid).get("characters") or []):
                used.append(eid)
        except Exception:  # noqa: BLE001
            pass
    if used:
        raise HTTPException(409, f"Character is used by episode(s): {', '.join(used)}")
    p.unlink()
    return {"deleted": cid, "voice_kept": store.voice_wav(cid).exists()}


def _png_response(fn) -> Response:
    out = tmpdir("png_") / "preview.png"
    try:
        fn(out)
        return Response(out.read_bytes(), media_type="image/png")
    finally:
        shutil.rmtree(out.parent, ignore_errors=True)


@app.get("/api/characters/{cid}/preview.png")
def character_preview(cid: str, mood: str = "idle"):
    c = store.load_character(cid)
    return _png_response(lambda out: eng.get("characters").render_character_png(c, out, mood=mood))


@app.post("/api/characters/preview.png")
def character_preview_unsaved(data: dict = Body(...), mood: str = "idle"):
    return _png_response(lambda out: eng.get("characters").render_character_png(data, out, mood=mood))


@app.get("/api/characters/{cid}/voice")
def voice_info(cid: str):
    return store.voice_meta(cid)


@app.get("/api/characters/{cid}/voice.wav")
def voice_audio(cid: str):
    p = store.voice_wav(cid)
    if not p.exists():
        raise HTTPException(404, "No voice yet")
    return FileResponse(p, media_type="audio/wav")


class VoiceGen(BaseModel):
    speaker: str
    text: str = Field(min_length=2, max_length=600)
    seed: int | None = None


@app.post("/api/characters/{cid}/voice/generate")
def voice_generate(cid: str, req: VoiceGen):
    check_slug(cid, "character id")
    if req.speaker not in config.SVARA_SPEAKERS:
        raise HTTPException(400, f"Unknown Svara speaker '{req.speaker}'")
    if store.voice_meta(cid).get("locked"):
        raise HTTPException(409, "This voice is locked. Unlock it first to regenerate.")
    busy(kind="voice", key=cid)
    return jobs().submit("voice", tasks.make_voice_job(cid, req.speaker, req.text, req.seed), queue_name="gpu",
                         title=f"Voice for {cid} ({req.speaker})", params={"key": cid, "speaker": req.speaker})


@app.post("/api/characters/{cid}/voice/upload")
async def voice_upload(cid: str, file: UploadFile = File(...), permission: bool = Form(False)):
    check_slug(cid, "character id")
    if not permission:
        raise HTTPException(400, "Please confirm you have permission to use this voice.")
    if store.voice_meta(cid).get("locked"):
        raise HTTPException(409, "This voice is locked. Unlock it first to replace it.")
    upload_ext(file.filename, config.AUDIO_EXTS)
    work = tmpdir("vup_")
    try:
        src = await save_upload(file, work / ("in" + Path(file.filename).suffix.lower()), config.MAX_AUDIO_UPLOAD)
        norm = work / "voice.wav"
        await run_in_threadpool(normalise_audio, src, norm)
        q = audio_quality(norm)
        if "silent" in q["warnings"]:
            raise HTTPException(400, "That file is silent.")
        store.backup_voice(cid)
        dest = store.voice_wav(cid)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(norm), dest)
        meta = store.save_voice_meta(cid, source="upload", speaker=None, text=None, seed=None,
                                     permission_confirmed=True, original_name=Path(file.filename).name[:120])
        return {**meta, "quality": q}
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/characters/{cid}/voice/lock")
def voice_lock(cid: str, locked: bool = Body(..., embed=True)):
    if locked and not store.voice_wav(cid).exists():
        raise HTTPException(400, "There is no voice to lock yet")
    return store.save_voice_meta(cid, locked=bool(locked))


# ------------------------------------------------------------------ presets
@app.get("/api/presets")
def list_presets():
    return eng.get("presets").list_presets()


@app.get("/api/presets/{name}")
def get_preset(name: str):
    check_slug(name, "preset name")
    try:
        return eng.get("presets").load_preset(name)
    except FileNotFoundError:
        raise HTTPException(404, f"Preset '{name}' not found")


@app.put("/api/presets/{name}")
def put_preset(name: str, data: dict = Body(...)):
    check_slug(name, "preset name")
    eng.get("presets").save_preset(name, data)
    return {"saved": name}


# ------------------------------------------------------------------ episodes
class NewEpisode(BaseModel):
    id: str | None = None
    title: str = Field(min_length=1, max_length=200)
    genre: str = "comedy"
    language: str = "hinglish"
    target_seconds: int = Field(35, ge=5, le=600)
    series: str | None = None
    part: int | None = 1
    captions: bool = False
    characters: list[str] = []


@app.get("/api/episodes")
def list_episodes():
    return [store.episode_summary(e) for e in store.list_episode_ids()]


@app.post("/api/episodes")
def create_episode(req: NewEpisode):
    eid = check_slug(req.id or packs.slugify(req.title, "episode"), "episode id")
    if store.episode_file(eid):
        raise HTTPException(409, f"Episode '{eid}' already exists")
    data = {"format": 1, "id": eid, "title": req.title, "series": req.series or "", "part": req.part,
            "genre": req.genre, "language": req.language, "target_seconds": req.target_seconds,
            "captions": req.captions, "characters": [check_slug(c, "character id") for c in req.characters],
            "shots": []}
    warnings = store.save_episode(data, eid)
    return {"id": eid, "warnings": warnings}


@app.get("/api/episodes/{ep}")
def get_episode(ep: str):
    data = store.load_episode(ep)
    try:
        errors = store.validate(data)
    except Exception as e:  # noqa: BLE001
        errors = [f"Could not validate: {e}"]
    return {"episode": data, "errors": errors, "line_ids": store.line_ids(data)}


@app.put("/api/episodes/{ep}")
def put_episode(ep: str, data: dict = Body(...)):
    if not store.episode_file(ep):
        raise HTTPException(404, f"Episode '{ep}' not found")
    if not isinstance(data.get("shots", []), list):
        raise HTTPException(400, "shots must be a list")
    ids = [s.get("id") for s in data.get("shots", []) if isinstance(s, dict)]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise HTTPException(400, f"Duplicate shot ids: {', '.join(sorted(map(str, dup)))}")
    warnings = store.save_episode(data, ep)
    return {"id": ep, "warnings": warnings, "episode": store.load_episode(ep)}


@app.delete("/api/episodes/{ep}")
def delete_episode(ep: str):
    store.delete_episode(ep)
    return {"deleted": ep, "note": "Recordings in raw/ and converted/ were kept."}


@app.post("/api/episodes/{ep}/duplicate")
def duplicate_episode(ep: str, new_id: str = Body(..., embed=True), copy_audio: bool = Body(False, embed=True)):
    check_slug(new_id, "episode id")
    if store.episode_file(new_id):
        raise HTTPException(409, f"Episode '{new_id}' already exists")
    data = copy.deepcopy(store.load_episode(ep))
    data["id"] = new_id
    data["title"] = (data.get("title") or ep) + " (copy)"
    warnings = store.save_episode(data, new_id)
    if copy_audio:
        for base in (settings.raw, settings.converted):
            src = base / ep
            if src.is_dir():
                shutil.copytree(src, base / new_id, dirs_exist_ok=True)
    return {"id": new_id, "warnings": warnings}


@app.get("/api/episodes/{ep}/export")
def export_episode(ep: str, fmt: str = "yaml"):
    data = store.load_episode(ep)
    if fmt == "json":
        return Response(json.dumps(data, indent=2, ensure_ascii=False), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{ep}.json"'})
    if fmt != "yaml":
        raise HTTPException(400, "fmt must be yaml or json")
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    return Response(text, media_type="application/x-yaml",
                    headers={"Content-Disposition": f'attachment; filename="{ep}.yaml"'})


@app.post("/api/episodes/import")
async def import_episode(file: UploadFile = File(...), new_id: str = Form(""), overwrite: bool = Form(False)):
    upload_ext(file.filename, {".yaml", ".yml", ".json", ".txt"})
    work = tmpdir("imp_")
    try:
        src = await save_upload(file, work / ("script" + Path(file.filename).suffix.lower()), config.MAX_TEXT_UPLOAD)
        return await run_in_threadpool(packs.import_script, src, Path(file.filename).name, new_id or None, overwrite)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/episodes/import-pack")
async def import_pack(file: UploadFile = File(...), new_id: str = Form(""), overwrite: bool = Form(False),
                      overwrite_characters: bool = Form(False), dry_run: bool = Form(False)):
    upload_ext(file.filename, {".zip"})
    if new_id:
        check_slug(new_id, "episode id")
    work = tmpdir("pkz_")
    try:
        src = await save_upload(file, work / "pack.zip", config.MAX_ZIP_UPLOAD)
        return await run_in_threadpool(lambda: packs.import_pack(
            src, ep_id=new_id or None, overwrite=overwrite, overwrite_characters=overwrite_characters,
            dry_run=dry_run))
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/episodes/{ep}/validate")
def validate_episode(ep: str, data: dict | None = Body(None)):
    return {"errors": store.validate(data if data else store.load_episode(ep))}


@app.post("/api/episodes/{ep}/renumber")
def renumber(ep: str):
    data = store.load_episode(ep)
    mapping = store.renumber(data, ep)
    warnings = store.save_episode(data, ep)
    return {"renamed": mapping, "warnings": warnings}


@app.post("/api/episodes/{ep}/reorder")
def reorder(ep: str, order: list[str] = Body(..., embed=True), renumber_ids: bool = Body(False, embed=True)):
    data = store.load_episode(ep)
    shots = data.get("shots") or []
    by_id = {s.get("id"): s for s in shots}
    if sorted(order) != sorted(by_id):
        raise HTTPException(400, "order must list every shot id exactly once")
    data["shots"] = [by_id[i] for i in order]
    mapping = store.renumber(data, ep) if renumber_ids else {}
    warnings = store.save_episode(data, ep)
    return {"renamed": mapping, "warnings": warnings}


class PreviewReq(BaseModel):
    shot_index: int = 0
    t: float | None = None
    episode: dict[str, Any] | None = None


@app.post("/api/episodes/{ep}/preview-shot")
def preview_shot(ep: str, req: PreviewReq):
    data = req.episode or store.load_episode(ep)
    n = len(data.get("shots") or [])
    if not 0 <= req.shot_index < n:
        raise HTTPException(400, f"shot_index out of range (episode has {n} shots)")
    render = eng.get("render")
    return _png_response(lambda out: render.render_shot_preview(data, req.shot_index, out, t=req.t,
                                                                root=settings.root))


# ------------------------------------------------------------------ recordings
def _line_status(ep: str, shot: dict) -> dict:
    lid = shot["id"]
    raw, conv = store.raw_path(ep, lid), store.conv_path(ep, lid)
    voice = store.voice_wav(shot["speaker"])
    d = {"id": lid, "speaker": shot.get("speaker"), "dialogue": shot.get("dialogue", ""),
         "direction": shot.get("direction", ""), "raw": raw.exists(), "converted": conv.exists(),
         "voice": voice.exists(), "quality": None, "converted_up_to_date": False}
    if raw.exists():
        try:
            d["quality"] = audio_quality(raw)
            d["quality"]["messages"] = [WARNING_TEXT[w] for w in d["quality"]["warnings"]]
        except Exception as e:  # noqa: BLE001
            d["quality"] = {"warnings": ["unreadable"], "messages": [f"Cannot read file: {e}"]}
        d["raw_mtime"] = raw.stat().st_mtime
    if conv.exists():
        newest = max([raw.stat().st_mtime if raw.exists() else 0, voice.stat().st_mtime if voice.exists() else 0])
        d["converted_up_to_date"] = conv.stat().st_mtime >= newest
    return d


@app.get("/api/episodes/{ep}/recordings")
def recordings(ep: str):
    data = store.load_episode(ep)
    lines = [_line_status(ep, s) for s in store.spoken_shots(data)]
    return {"lines": lines, "missing": [l["id"] for l in lines if not l["raw"]],
            "warnings": {l["id"]: l["quality"]["warnings"] for l in lines if l["quality"] and l["quality"]["warnings"]},
            "not_converted": [l["id"] for l in lines if l["raw"] and not l["converted_up_to_date"]]}


@app.post("/api/episodes/{ep}/recordings/{line_id}")
async def upload_recording(ep: str, line_id: str, file: UploadFile = File(...)):
    data = store.load_episode(ep)
    store.require_line(data, line_id)
    ext = upload_ext(file.filename or "recording.wav", config.AUDIO_EXTS | {".webm", ".ogg"})
    work = tmpdir("rec_")
    try:
        src = await save_upload(file, work / ("in" + ext), config.MAX_AUDIO_UPLOAD)
        rep = await run_in_threadpool(packs.store_recording, ep, line_id, src)
        rep["messages"] = [WARNING_TEXT[w] for w in rep["warnings"]]
        return rep
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.delete("/api/episodes/{ep}/recordings/{line_id}")
def delete_recording(ep: str, line_id: str):
    check_line_id(line_id)
    removed = []
    for p in (store.raw_path(ep, line_id), store.conv_path(ep, line_id)):
        if p.exists():
            p.unlink()
            removed.append(str(p.relative_to(settings.root)))
    return {"removed": removed}


@app.post("/api/episodes/{ep}/recordings-zip")
async def upload_recordings_zip(ep: str, file: UploadFile = File(...)):
    store.load_episode(ep)
    upload_ext(file.filename, {".zip"})
    work = tmpdir("rz_")
    try:
        src = await save_upload(file, work / "rec.zip", config.MAX_ZIP_UPLOAD)
        return await run_in_threadpool(packs.import_recordings_zip, ep, src)
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.get("/api/episodes/{ep}/audio/{kind}/{line_id}")
def get_audio(ep: str, kind: str, line_id: str):
    if kind not in ("raw", "converted"):
        raise HTTPException(400, "kind must be raw or converted")
    p = store.raw_path(ep, line_id) if kind == "raw" else store.conv_path(ep, line_id)
    if not p.exists():
        raise HTTPException(404, "No audio")
    return FileResponse(p, media_type="audio/wav", headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------ convert
class ConvertReq(BaseModel):
    lines: list[str] | None = None
    force: bool = False
    diffusion_steps: int = Field(30, ge=4, le=100)


@app.post("/api/episodes/{ep}/convert/plan")
def convert_plan(ep: str, req: ConvertReq):
    data = store.load_episode(ep)
    for lid in req.lines or []:
        store.require_line(data, lid)
    plan = tasks.plan_convert(ep, data, req.lines, req.force)
    return {**plan, "todo": [i["id"] for i in plan["todo"]]}


@app.post("/api/episodes/{ep}/convert")
def convert(ep: str, req: ConvertReq):
    data = store.load_episode(ep)
    for lid in req.lines or []:
        store.require_line(data, lid)
    busy(episode=ep, kind="convert")
    plan = tasks.plan_convert(ep, data, req.lines, req.force)
    job = jobs().submit("convert", tasks.convert_job(ep, plan["todo"], req.diffusion_steps), queue_name="gpu",
                        title=f"Convert {len(plan['todo'])} line(s) of {ep}", episode=ep,
                        params={"lines": [i["id"] for i in plan["todo"]], "force": req.force})
    return {"job": job, "plan": {**plan, "todo": [i["id"] for i in plan["todo"]]}}


# ------------------------------------------------------------------ render
class RenderReq(BaseModel):
    variants: list[str] = ["uncensored"]
    audio: str = "converted"


@app.post("/api/episodes/{ep}/render")
def render_episode(ep: str, req: RenderReq):
    store.load_episode(ep)
    variants = [v for v in dict.fromkeys(req.variants)]
    if not variants or any(v not in ("clean", "uncensored") for v in variants):
        raise HTTPException(400, "variants must be a non-empty list of clean / uncensored")
    if req.audio not in ("converted", "raw"):
        raise HTTPException(400, "audio must be converted or raw")
    busy(episode=ep, kind="render")
    job = jobs().submit("render", tasks.render_job(ep, variants, req.audio), queue_name="render",
                        title=f"Render {ep} ({', '.join(variants)})", episode=ep,
                        params={"variants": variants, "audio": req.audio})
    return {"job": job}


@app.get("/api/episodes/{ep}/videos")
def list_videos(ep: str):
    out = {}
    for v in ("uncensored", "clean"):
        p = store.video_path(ep, v)
        if p.exists():
            out[v] = {"file": p.name, "size": p.stat().st_size, "mtime": p.stat().st_mtime}
    return out


@app.get("/api/episodes/{ep}/video/{variant}")
def get_video(ep: str, variant: str, download: bool = False):
    p = store.video_path(ep, variant)
    if not p.exists():
        raise HTTPException(404, "Not rendered yet")
    return FileResponse(p, media_type="video/mp4", filename=p.name if download else None)


# ------------------------------------------------------------------ publish kit
class PublishReq(BaseModel):
    caption: str = Field("", max_length=2200)
    hashtags: str = Field("", max_length=1000)


@app.get("/api/episodes/{ep}/publish")
def get_publish(ep: str):
    return store.load_publish(ep)


@app.put("/api/episodes/{ep}/publish")
def put_publish(ep: str, req: PublishReq):
    return store.save_publish(ep, req.caption, req.hashtags)


@app.delete("/api/episodes/{ep}/publish")
def reset_publish(ep: str):
    p = store.publish_file(ep)
    if p.exists():
        p.unlink()
    return store.load_publish(ep)


# ------------------------------------------------------------------ beep
def estimate_words(dialogue: str, wav: Path | None) -> dict:
    """Approximate word timings by spreading the voiced part of the line over the words (by length).
    Times are relative to the first voiced sample (the renderer trims leading silence the same way)."""
    words = re.findall(r"\S+", dialogue or "")
    dur = speech = None
    if wav and wav.exists():
        import numpy as np
        import soundfile as sf
        a, sr = sf.read(str(wav), dtype="float32", always_2d=True)
        a = a.mean(axis=1)
        idx = np.where(np.abs(a) > config.SILENT_PEAK)[0]
        dur = len(a) / sr
        speech = (idx[-1] - idx[0] + 1) / sr if len(idx) else 0.0
    total = speech if speech else max(0.4, 0.33 * len(words))
    weights = [len(re.sub(r"\W", "", w)) + 1 for w in words]
    tot_w = sum(weights) or 1
    out, t = [], 0.0
    for i, (w, wt) in enumerate(zip(words, weights)):
        d = total * wt / tot_w
        out.append({"index": i, "word": w, "clean": re.sub(r"[^\w']", "", w), "start": round(t, 2),
                    "end": round(t + d, 2)})
        t += d
    return {"words": out, "duration": dur, "speech_seconds": speech, "estimated_from_audio": speech is not None}


@app.get("/api/episodes/{ep}/beep/{line_id}")
def get_beep(ep: str, line_id: str):
    data = store.load_episode(ep)
    store.require_line(data, line_id)
    shot = store.shot_by_id(data, line_id)
    conv, raw = store.conv_path(ep, line_id), store.raw_path(ep, line_id)
    src = conv if conv.exists() else raw if raw.exists() else None
    est = estimate_words(shot.get("dialogue", ""), src)
    return {"line_id": line_id, "dialogue": shot.get("dialogue", ""), "beep": shot.get("beep") or [],
            "audio": "converted" if src == conv else "raw" if src else None, **est}


@app.put("/api/episodes/{ep}/beep/{line_id}")
def put_beep(ep: str, line_id: str, beep: list[dict] = Body(..., embed=True)):
    data = store.load_episode(ep)
    store.require_line(data, line_id)
    clean = []
    for b in beep:
        if "word" in b and str(b["word"]).strip():
            clean.append({"word": str(b["word"]).strip()[:60]})
        elif "start" in b and "end" in b:
            s, e = float(b["start"]), float(b["end"])
            if not (0 <= s < e <= 60):
                raise HTTPException(400, f"Bad time range {s}-{e}")
            clean.append({"start": round(s, 3), "end": round(e, 3)})
        else:
            raise HTTPException(400, "Each beep needs a word or start+end")
    shot = store.shot_by_id(data, line_id)
    if clean:
        shot["beep"] = clean
    else:
        shot.pop("beep", None)
    warnings = store.save_episode(data, ep)
    return {"beep": clean, "warnings": warnings}
