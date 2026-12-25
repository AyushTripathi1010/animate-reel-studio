"""Reel Studio API. Run: app-env/bin/uvicorn app.api.main:app --host 127.0.0.1 --port 8765"""
from __future__ import annotations

import copy
import json
import re
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import yaml
from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import cast, config, director, packs, pipeline, records, reels, runtime, setup_status, store, tasks, vc_engines
from . import checklist, library_api, pack_apply, pack_v3, sounds, sounds_api, voicefx
from . import engine_bridge as eng
from .pack_parse import is_v3_zip
from .config import settings
from .jobs import JobManager
from .safety import (UnsafeError, audio_quality, check_line_id, check_slug, normalise_audio, save_upload,
                     tmpdir, upload_ext, WARNING_TEXT)


def startup() -> dict:
    """Startup chores: sweep leftovers of crashed jobs, move old video files, start the Director."""
    out = {"swept": [], "moved": [], "director": False}
    try:
        out["swept"] = store.sweep_temp()
    except Exception:  # noqa: BLE001
        pass
    try:
        out["moved"] = store.migrate_videos()
    except Exception:  # noqa: BLE001
        pass
    try:
        out["sounds"] = sounds.startup()   # expired sound drafts, old trash
    except Exception:  # noqa: BLE001
        pass
    jobs()  # loads history (marks interrupted jobs) and prunes it
    out["director"] = director.start()
    return out


@asynccontextmanager
async def lifespan(_app: FastAPI):
    startup()
    yield
    director.shutdown()
    # workers run in their own process group: kill them, or a Seed-VC run would outlive the API and a
    # restart would start a second one next to it
    jobs().shutdown()


app = FastAPI(title="Reel Studio API", version="1.1", lifespan=lifespan)

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
app.include_router(sounds_api.router)
app.include_router(library_api.router)


def _host_name(host: str) -> str:
    host = (host or "").strip().lower()
    if host.startswith("["):  # [::1]:8765
        return host[1:host.find("]")] if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def local_origin(origin: str) -> bool:
    """http(s)://127.0.0.1|localhost|[::1][:port] (the Studio UI on this machine)."""
    m = re.match(r"^https?://(\[[^\]]+\]|[^/:]+)(:\d+)?/?$", (origin or "").strip().lower())
    return bool(m) and _host_name(m.group(1)) in config.allowed_hosts()


@app.middleware("http")
async def local_only(request: Request, call_next):
    """Only this machine's Studio may talk to the API: the Host must be a local name (DNS rebinding) and a
    state-changing request sent by a web page must come from a local origin (cross-site form posts)."""
    if _host_name(request.headers.get("host", "")) not in config.allowed_hosts():
        return JSONResponse({"detail": "Unknown host"}, status_code=403)
    origin = request.headers.get("origin")
    if request.method in UNSAFE_METHODS and origin is not None and not local_origin(origin):
        return JSONResponse({"detail": "Requests from other websites are not allowed"}, status_code=403)
    if request.method in UNSAFE_METHODS and origin is None \
            and request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        return JSONResponse({"detail": "Requests from other websites are not allowed"}, status_code=403)
    return await call_next(request)


def jobs() -> JobManager:
    return runtime.jobs()


def reset_for_tests(root: Path):
    """Point the API at another data root (tests)."""
    runtime.reset(root)
    with pipeline.REQ_LOCK:
        pipeline.RUN_REQUESTS.clear()
    pipeline.clear_setup_cache()
    director.install_listener()


# ------------------------------------------------------------------ errors
@app.exception_handler(packs.PackError)
async def _pack_err(_req: Request, e: packs.PackError):
    return JSONResponse({"detail": str(e), "errors": e.errors}, status_code=422)


@app.exception_handler(UnsafeError)
async def _unsafe(_req: Request, e: UnsafeError):
    code = 413 if e.__class__.__name__ == "TooLarge" else 400
    return JSONResponse({"detail": str(e)}, status_code=code)


@app.exception_handler(sounds.SoundError)
async def _snd_err(_req: Request, e: sounds.SoundError):
    return JSONResponse({"detail": e.detail, **e.extra}, status_code=e.status)


@app.exception_handler(store.NotFound)
async def _nf(_req: Request, e: store.NotFound):
    return JSONResponse({"detail": str(e)}, status_code=404)


@app.exception_handler(eng.EngineUnavailable)
async def _eng(_req: Request, e: eng.EngineUnavailable):
    return JSONResponse({"detail": str(e).splitlines()[0], "engine_error": str(e)}, status_code=503)


def busy(episode: str | None = None, kind: str | None = None, key: str | None = None):
    d = jobs().find_active(episode=episode, kind=kind, key=key)
    if d:
        raise HTTPException(409, f"A {d['kind']} job is already running or waiting ({d['id']}).")


def submit_or_409(kind: str, fn, **kw) -> dict:
    """Atomic check-and-submit for the classic routes (409 when one is already active)."""
    j = jobs().submit(kind, fn, unique=True, **kw)
    if j.get("existing"):
        raise HTTPException(409, f"A {kind} job is already running or waiting ({j['id']}).")
    return j


def episodes_using(cid: str) -> list[str]:
    """Reels whose cast (or stored characters list) has cid: over-approximates for safety actions."""
    return reels.reels_using_safe(cid)


def kick_character(cid: str) -> None:
    for eid in episodes_using(cid):
        director.kick(eid)


def voice_busy(cid: str) -> None:
    """409 while a voice job for this character, or a convert that uses it, is active (P1-12)."""
    for d in jobs().list(active_only=True, limit=200):
        p = d.get("params") or {}
        if d.get("kind") in ("voice", "whisperize") and p.get("cid") == cid:
            raise HTTPException(409, "A voice is already being made for this character.")
        if d.get("kind") == "convert" and cid in (p.get("speakers") or []):
            raise HTTPException(409, "Lines with this voice are being converted. Stop that first.")


def process_busy(ep: str) -> None:
    """409 while a clean or convert job of the episode is active (renumber / reorder)."""
    for k in ("clean", "convert"):
        if jobs().find_active(episode=ep, kind=k):
            raise HTTPException(409, "Lines are being cleaned or converted. Stop that first.")


# ------------------------------------------------------------------ basics
@app.get("/api/health")
def health():
    return {"ok": True, "root": str(settings.root), "api_version": config.API_VERSION}


@app.get("/api/setup/status")
def get_setup_status():
    return setup_status.status()


@app.post("/api/setup/fix/{step}")
def setup_fix(step: str):
    if step not in tasks.SETUP_STEPS:
        raise HTTPException(404, f"Unknown setup step '{step}'")
    pipeline.clear_setup_cache()
    return submit_or_409("setup", tasks.setup_job(step), queue_name="setup", title=tasks.SETUP_STEPS[step],
                         params={"key": step})


@app.get("/api/setup/steps")
def setup_steps():
    return tasks.SETUP_STEPS


@app.get("/api/options")
def options():
    return eng.options()


@app.get("/api/speakers")
def speakers():
    return {"speakers": config.SVARA_SPEAKERS, "default_text": config.DEFAULT_VOICE_TEXT,
            "styles": list(store.VOICE_STYLES)}


@app.get("/api/vc/engines")
@app.get("/api/vc-engines")
def list_vc_engines():
    return vc_engines.listing()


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
    kick_character(cid)
    return _char_summary(cid)


@app.delete("/api/characters/{cid}")
def delete_character(cid: str):
    p = store.character_file(cid)
    if not p.exists():
        raise HTTPException(404, f"Character '{cid}' not found")
    if store.voice_meta(cid).get("locked"):
        raise HTTPException(409, "Unlock the voice before deleting this character")
    used = reels.reels_using_safe(cid)
    if used:
        raise HTTPException(409, f"Character is used by episode(s): {', '.join(used)}")
    p.unlink()
    cast.drop_roster_entry(cid)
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
    return _png_response(lambda out: eng.rooted("characters", "render_character_png")(c, out, mood=mood))


@app.post("/api/characters/preview.png")
def character_preview_unsaved(data: dict = Body(...), mood: str = "idle"):
    return _png_response(lambda out: eng.rooted("characters", "render_character_png")(data, out, mood=mood))


@app.get("/api/characters/{cid}/voice")
def voice_info(cid: str):
    return store.voice_meta(check_slug(cid, "character id"))


@app.get("/api/characters/{cid}/voice.wav")
def voice_audio(cid: str, style: str = "normal"):
    p = store.voice_wav(check_slug(cid, "character id"), store.check_style(style))
    if not p.exists():
        raise HTTPException(404, "No voice yet")
    return FileResponse(p, media_type="audio/wav", headers={"Cache-Control": "no-store"})


class VoiceGen(BaseModel):
    speaker: str
    text: str = Field(min_length=2, max_length=600)
    seed: int | None = None
    style: Literal["normal", "whisper", "loud"] = "normal"


def _voice_job_params(cid: str, style: str, **kw) -> dict:
    return {"key": cid, "cid": cid, "style": style, **kw}


@app.post("/api/characters/{cid}/voice/generate")
def voice_generate(cid: str, req: VoiceGen):
    check_slug(cid, "character id")
    if req.speaker not in config.SVARA_SPEAKERS:
        raise HTTPException(400, f"Unknown Svara speaker '{req.speaker}'")
    if store.voice_meta(cid).get("locked"):
        raise HTTPException(409, "This voice is locked. Unlock it first to regenerate.")
    voice_busy(cid)
    j = submit_or_409("voice", tasks.make_voice_job(cid, req.speaker, req.text, req.seed, req.style),
                      queue_name="gpu", title=f"Voice for {cid} ({req.speaker}, {req.style})",
                      params=_voice_job_params(cid, req.style, speaker=req.speaker))
    return {**j, "affected": reels.affected(cid) if req.style == "normal" else []}


@app.post("/api/characters/{cid}/voice/upload")
async def voice_upload(cid: str, file: UploadFile = File(...), permission: bool = Form(False),
                       style: str = Query("normal")):
    check_slug(cid, "character id")
    style = store.check_style(style)
    if not permission:
        raise HTTPException(400, "Please confirm you have permission to use this voice.")
    if store.voice_meta(cid).get("locked"):
        raise HTTPException(409, "This voice is locked. Unlock it first to replace it.")
    voice_busy(cid)
    upload_ext(file.filename, config.AUDIO_EXTS)
    work = tmpdir("vup_")
    try:
        src = await save_upload(file, work / ("in" + Path(file.filename).suffix.lower()), config.MAX_AUDIO_UPLOAD)
        norm = work / "voice.wav"
        await run_in_threadpool(normalise_audio, src, norm)
        q = audio_quality(norm)
        if "silent" in q["warnings"]:
            raise HTTPException(400, "That file is silent.")
        check = _voice_change_check(cid, norm) if style == "normal" else {"warnings": [], "affected": []}
        extra = {} if style == "normal" else {"made_for": cast.voice_info(cid)["key"]}
        store.backup_voice(cid, style)
        dest = store.voice_wav(cid, style)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(norm), dest)
        store.save_voice_meta(cid, style=style, source="upload", speaker=None, text=None, seed=None,
                              permission_confirmed=True, original_name=Path(file.filename).name[:120], **extra)
        remade = tasks.refresh_derived_styles(cid) if style == "normal" else []
        kick_character(cid)
        return {**store.voice_meta(cid), "quality": q, "style": style, "remade": remade, **check}
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/characters/{cid}/voice/whisperize")
def voice_whisperize(cid: str):
    """Make voices/<cid>__whisper.wav from the normal voice (LPC whisper)."""
    check_slug(cid, "character id")
    if not store.voice_wav(cid).exists():
        raise HTTPException(400, "Make the normal voice first.")
    if store.voice_meta(cid).get("locked"):
        raise HTTPException(409, "This voice is locked. Unlock it first.")
    voice_busy(cid)
    return submit_or_409("whisperize", tasks.whisperize_job(cid), queue_name="audio",
                         title=f"Whisper voice for {cid}", params=_voice_job_params(cid, "whisper"))


@app.delete("/api/characters/{cid}/voice")
def voice_delete_style(cid: str, style: str = Query(...)):
    """Remove a whisper / loud reference (lines of that style then use the normal voice)."""
    check_slug(cid, "character id")
    style = store.check_style(style)
    if style == "normal":
        raise HTTPException(400, "The normal voice cannot be removed, only replaced.")
    if store.voice_meta(cid).get("locked"):
        raise HTTPException(409, "This voice is locked. Unlock it first.")
    voice_busy(cid)
    p = store.voice_wav(cid, style)
    if p.exists():
        store.backup_voice(cid, style)
        p.unlink()
    kick_character(cid)
    return store.voice_meta(cid)


class EngineReq(BaseModel):
    engine: str
    opts: dict[str, Any] = {}


@app.put("/api/characters/{cid}/voice/engine")
def voice_engine(cid: str, req: EngineReq):
    check_slug(cid, "character id")
    if req.engine not in vc_engines.ENGINES:
        raise HTTPException(400, f"Unknown engine '{req.engine}'. Use: {', '.join(vc_engines.names())}")
    if store.voice_meta(cid).get("locked"):
        raise HTTPException(409, "This voice is locked. Unlock it first to change the engine.")
    if not vc_engines.installed(req.engine):
        raise HTTPException(400, f"{vc_engines.ENGINES[req.engine]['label']} is not installed.")
    try:
        opts = vc_engines.clean_opts(req.opts)
    except (TypeError, ValueError):
        raise HTTPException(400, "opts: steps must be a whole number, cfg a number")
    meta = store.save_voice_meta(cid, engine=req.engine, engine_opts=opts)
    kick_character(cid)
    return meta


@app.post("/api/characters/{cid}/voice/lock")
def voice_lock(cid: str, locked: bool = Body(..., embed=True)):
    """Lock for all reels (one global voice per character). Locking is refused while the voice is another cast
    member's voice in a reel they share; unlocking turns Autopilot off in every reel that uses the character."""
    check_slug(cid, "character id")
    if locked and not store.voice_wav(cid).exists():
        raise HTTPException(400, "There is no voice to lock yet")
    if locked:
        lib = cast.Lib()
        vidx = cast.voice_index(lib)
        vi = vidx.get(cid) or cast.voice_info(cid, lib)
        st = cast.voice_status(cid, vi["key"], vi["persona"], vidx)
        if st["blocked_by"]:
            b = st["blocked_by"][0]
            raise HTTPException(409, detail={"message": f"Same voice as {b['name']} in {b['reel_title']}. "
                                                        "Pick another first.", "conflict": _conflict(st)})
    meta = store.save_voice_meta(cid, locked=bool(locked))
    if not locked:
        meta["autopilot_off"] = director.autopilot_off_for_character(cid)
    kick_character(cid)
    return meta


# ------------------------------------------------------------------ voice tweak FX + voice library
class FxSpec(BaseModel):
    preset: str | None = None
    params: dict[str, Any] | None = None


class FxReq(FxSpec):
    style: Literal["normal", "whisper", "loud"] = "normal"


class FxApplyReq(FxReq):
    to: str | None = None                                   # another character id (a new voice); default: this one
    to_style: Literal["normal", "whisper", "loud"] | None = None
    new: bool = False   # "Save as new": refuse (409) when the target already has this voice, never replace it


def _fx_spec(req: FxSpec, for_reference: bool = False) -> dict:
    spec = voicefx.normalise({"preset": req.preset, "params": req.params})
    if spec is None:
        raise HTTPException(400, "Choose a preset or change a setting first.")
    if for_reference and voicefx.line_only(spec):
        raise HTTPException(400, "Reverb and phone / radio / ghost colours are line effects: use Apply as effect.")
    return spec


def _check_voice_free(cid: str, what: str = "change it") -> None:
    if store.voice_meta(cid).get("locked"):
        raise HTTPException(409, f"This voice is locked. Unlock it first to {what}.")
    voice_busy(cid)


def _install_voice(cid: str, style: str, src: Path, follow: bool = False, **meta) -> dict:
    """Put a ready wav in place as a character's reference (backup of the old one), update the meta.
    A whisper / loud reference records the normal voice it was made for. follow=True (a library voice, a new
    speaker): style references not made for the new voice are removed too (backups kept)."""
    if style != "normal":
        meta.setdefault("made_for", cast.voice_info(cid)["key"])
    store.backup_voice(cid, style)
    dest = store.voice_wav(cid, style)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.stem + ".part.wav")
    shutil.copyfile(src, part)
    part.replace(dest)
    store.save_voice_meta(cid, style=style, **meta)
    remade = []
    if style == "normal":
        remade = tasks.refresh_derived_styles(cid, new_key=cast.voice_info(cid)["key"] if follow else None)
    kick_character(cid)
    return {**store.voice_meta(cid), "style": style, "remade": remade}


def _conflict(st: dict) -> dict:
    b = st["blocked_by"][0]
    return {"with": b["id"], "with_name": b["name"], "reel": b["reel"], "reel_title": b["reel_title"]}


def _voice_change_check(cid: str, new_wav: Path | None = None, key: str | None = None, persona: str | None = None,
                        episode: str | None = None) -> dict:
    """Before a character's normal voice is replaced: 409 when the new voice is another cast member's voice in a
    reel they share (one voice per character in a reel). Returns {warnings, affected} (same speaker, also used
    outside these reels; the reels whose lines re-convert)."""
    lib = cast.Lib()
    vidx = cast.voice_index(lib)
    if new_wav is not None and key is None:
        key = cast.voice_key_for(records.sha1_cached(new_wav), {}, lib)
        persona = cast.persona_for(key, {}, lib)
    st = cast.voice_status(cid, key, persona, vidx)
    if st["blocked_by"]:
        raise HTTPException(409, detail={"message": cast.conflict_message(st), "conflict": _conflict(st)})
    return {"warnings": cast.status_warnings(st), "affected": reels.affected(cid, episode)}


@app.get("/api/voice-fx/presets")
def voice_fx_presets():
    return voicefx.presets()


@app.post("/api/characters/{cid}/voice/fx-preview")
async def voice_fx_preview(cid: str, req: FxReq):
    """The character's reference (this style) through the effect: audio/wav, first 20 s. Nothing is saved."""
    check_slug(cid, "character id")
    spec = _fx_spec(req)
    src = store.voice_wav(cid, req.style)
    if not src.exists():
        raise HTTPException(404, f"No {req.style} voice yet")
    work = tmpdir("fxp_")
    try:
        out = work / "preview.wav"
        await run_in_threadpool(voicefx.apply, src, out, spec, 20.0)
        return Response(out.read_bytes(), media_type="audio/wav", headers={"Cache-Control": "no-store"})
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/characters/{cid}/voice/fx-apply")
async def voice_fx_apply(cid: str, req: FxApplyReq):
    """'Save as voice': the effect applied to the reference becomes a reference (this character's, or `to`'s).
    Refused while the target voice is locked or busy; the old file is backed up."""
    check_slug(cid, "character id")
    spec = _fx_spec(req, for_reference=True)
    src = store.voice_wav(cid, req.style)
    if not src.exists():
        raise HTTPException(404, f"No {req.style} voice yet")
    to = check_slug(req.to, "character id") if req.to else cid
    to_style = req.to_style or req.style
    if req.new and store.voice_wav(to, to_style).exists():
        raise HTTPException(409, f"'{to}' already has a {to_style} voice. Pick another id, or open that "
                                 "character to change its voice.")
    _check_voice_free(to, "replace it")
    if to != cid:
        voice_busy(cid)
    work = tmpdir("fxa_")
    try:
        out = work / "voice.wav"
        info = await run_in_threadpool(voicefx.apply, src, out, spec)
        if store.voice_meta(to).get("locked"):
            raise HTTPException(409, "Voice was locked while working; not replaced.")
        base = store.voice_meta(cid)
        made_from = {"cid": cid, "style": req.style, "source": (base.get("styles") or {}).get(req.style, {}).get(
            "source") if req.style != "normal" else base.get("source")}
        persona_of = base.get("library_id") or base.get("persona_of")
        check = {"warnings": [], "affected": []}
        if to_style == "normal":
            lib = cast.Lib()
            key = cast.voice_key_for(records.sha1_cached(out), {}, lib)
            check = _voice_change_check(to, key=key, persona=lib.persona(persona_of) if persona_of else None)
        res = await run_in_threadpool(
            _install_voice, to, to_style, out, source="fx", speaker=None, text=None, seed=None,
            permission_confirmed=bool(base.get("permission_confirmed")), made_from=made_from,
            fx_applied={**spec, "fx_hash": info.get("fx_hash")}, persona_of=persona_of)
        return {**res, **check}
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.put("/api/characters/{cid}/fx")
def put_character_fx(cid: str, fx: FxSpec | None = Body(None)):
    """The character's line effect (applied to every converted line), or null for none. Lines of this character
    go stale; when their Seed-VC output is kept, only the effect is redone."""
    check_slug(cid, "character id")
    spec = voicefx.normalise({"preset": fx.preset, "params": fx.params}) if fx else None
    _check_voice_free(cid, "change its effect")
    meta = store.save_voice_meta(cid, fx=spec)
    kick_character(cid)
    return meta


@app.get("/api/voice-library")
def voice_library(for_: str | None = Query(None, alias="for")):
    """The library with persona, starred, used_by (character ids) and used_by_names (their names); My voices (starred, in order) and starred ids whose voice is
    gone (missing). for=cid[,cid...]: per character and voice {blocked_by, same_persona_as, also_voice_of,
    current}: the same function the API uses to refuse a pick (409), so labels and checks agree."""
    lib = cast.Lib()
    state = cast.my_voices_state(lib.entries)
    starred = set(state["my_voices"])
    vidx = cast.voice_index(lib)
    used: dict[str, list[str]] = {}
    for c, v in vidx.items():
        if v.get("key") and v["key"].startswith("lib:"):
            used.setdefault(v["key"][4:], []).append(c)
    names = {c: cast.char_name(c) for ids in used.values() for c in ids}
    out = {"voices": [{**e, "starred": e["id"] in starred, "used_by": used.get(e["id"], []),
                       "used_by_names": [names[c] for c in used.get(e["id"], [])]} for e in lib.entries],
           **state}
    if for_:
        cids = [check_slug(c.strip(), "character id") for c in for_.split(",") if c.strip()][:30]
        out["status"] = cast.library_status(cids, lib, vidx)
    return out


class StarReq(BaseModel):
    starred: bool


@app.put("/api/voice-library/{lid}/star")
def voice_library_star(lid: str, req: StarReq):
    """Star / unstar a library voice (My voices). Never touches any character's voice."""
    return cast.set_star(lid, req.starred)


@app.get("/api/voice-library/{lid}.wav")
def voice_library_audio(lid: str):
    e = voicefx.library_entry(lid)
    return FileResponse(voicefx.library_wav(e["id"]), media_type="audio/wav")


class FromLibraryReq(BaseModel):
    library_id: str
    style: Literal["normal", "whisper", "loud"] = "normal"
    episode: str | None = None   # the reel the pick is made from: left out of `affected` unless it has converted lines
    dry_run: bool = False


@app.post("/api/characters/{cid}/voice/from-library")
def voice_from_library(cid: str, req: FromLibraryReq):
    """Give a character a library voice (global: every reel). normal style: 409 when locked, busy, or the voice is
    another cast member's voice in a shared reel; re-picking the current voice changes nothing. dry_run: nothing
    changes; returns {ok, locked, conflict, message, warnings, affected} for the confirm step."""
    check_slug(cid, "character id")
    if req.episode:
        check_slug(req.episode, "episode id")
    e = voicefx.library_entry(req.library_id)
    meta = store.voice_meta(cid)
    install = dict(source="library", speaker=None, text=None, seed=None, permission_confirmed=True,
                   library_id=e["id"], library_name=e["name"], licence=e.get("licence"))
    if req.style != "normal":  # whisper / loud picks: no uniqueness (the normal voice decides identity)
        if req.dry_run:
            return {"ok": not meta.get("locked"), "locked": bool(meta.get("locked")), "conflict": None,
                    "message": None, "warnings": [], "affected": []}
        _check_voice_free(cid, "replace it")
        return _install_voice(cid, req.style, voicefx.library_wav(e["id"]), **install)
    if meta.get("locked") and not req.dry_run:
        raise HTTPException(409, "Locked for all reels. Unlock first.")
    lib = cast.Lib()
    vidx = cast.voice_index(lib)
    key = f"lib:{e['id']}"
    if (vidx.get(cid) or {}).get("key") == key:  # re-picking the current voice: nothing changes
        return {**meta, "ok": True, "unchanged": True, "conflict": None, "message": None, "warnings": [],
                "affected": []}
    st = cast.voice_status(cid, key, e["persona"], vidx)
    conflict = _conflict(st) if st["blocked_by"] else None
    message = cast.conflict_message(st) if conflict else None
    warnings, aff = cast.status_warnings(st), reels.affected(cid, req.episode)
    if req.dry_run:
        return {"ok": not conflict and not meta.get("locked"), "locked": bool(meta.get("locked")),
                "conflict": conflict, "message": message or ("Locked for all reels. Unlock first."
                                                             if meta.get("locked") else None),
                "warnings": warnings, "affected": aff}
    voice_busy(cid)
    if conflict:
        raise HTTPException(409, detail={"message": message, "conflict": conflict})
    out = _install_voice(cid, "normal", voicefx.library_wav(e["id"]), follow=True, **install)
    return {**out, "warnings": warnings, "affected": aff}


@app.get("/api/characters/{cid}/usage")
def character_usage(cid: str):
    """Reels that use the character (speaks / in shots / added) and how many of its lines are converted."""
    check_slug(cid, "character id")
    st = records.load_state()
    rows = [{**r, "autopilot": records.autopilot(r["id"], st)["on"]} for r in reels.usage(cid)]
    return {"locked": bool(store.voice_meta(cid).get("locked")), "reels": rows}


# ------------------------------------------------------------------ roster
@app.get("/api/roster")
def get_roster():
    return cast.roster()


@app.put("/api/roster/{cid}")
def put_roster(cid: str, data: dict = Body(...)):
    """{tags?: [slug], role?: str | null}: roster/roster.yaml only (characters/*.yaml are never written)."""
    check_slug(cid, "character id")
    if "tags" not in data and "role" not in data:
        raise HTTPException(400, "Send tags or role")
    return cast.update_roster(cid, tags=data.get("tags") if "tags" in data else None, role=data.get("role"),
                              set_role="role" in data)


# ------------------------------------------------------------------ domain briefs (directions/*.md, read-only here)
@app.get("/api/directions")
def list_directions():
    return reels.list_briefs()


@app.get("/api/directions/{domain}")
def get_direction_brief(domain: str):
    return reels.load_brief(check_slug(domain, "domain"))


# ------------------------------------------------------------------ presets
@app.get("/api/presets")
def list_presets():
    return eng.rooted("presets", "list_presets")()


@app.get("/api/presets/{name}")
def get_preset(name: str):
    check_slug(name, "preset name")
    try:
        return eng.rooted("presets", "load_preset")(name)
    except FileNotFoundError:
        raise HTTPException(404, f"Preset '{name}' not found")


@app.put("/api/presets/{name}")
def put_preset(name: str, data: dict = Body(...)):
    check_slug(name, "preset name")
    try:
        eng.rooted("presets", "save_preset")(name, data)
    except ValueError as e:      # presets.PresetError: bad name or bad craft numbers
        raise HTTPException(400, str(e))
    for eid in store.list_episode_ids():
        director.kick(eid)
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


def _craft_version() -> int:
    """The craft version a NEW reel gets (engine presets.CRAFT_VERSION): turns every improvement on for it."""
    from . import pack_vocab
    return pack_vocab.craft_version()


@app.post("/api/episodes")
def create_episode(req: NewEpisode):
    eid = check_slug(req.id or packs.slugify(req.title, "episode"), "episode id")
    if store.episode_file(eid):
        raise HTTPException(409, f"Episode '{eid}' already exists")
    # craft_version (IMPROVEMENTS.md S1): a new episode gets every improvement; old episodes never get the key
    data = {"format": 1, "engine_rev": 2, "craft_version": _craft_version(), "id": eid, "title": req.title,
            "series": req.series or "", "part": req.part,
            "genre": req.genre, "language": req.language, "target_seconds": req.target_seconds,
            "captions": req.captions, "characters": [check_slug(c, "character id") for c in req.characters],
            "shots": []}
    warnings = [w for w in store.save_episode(data, eid) if not _empty_shots_warning(w)]
    return {"id": eid, "warnings": warnings}


def _empty_shots_warning(w: str) -> bool:
    lw = w.lower()
    return "shot" in lw and any(k in lw for k in ("empty", "no shots", "at least one", "no lines", "no spoken"))


@app.get("/api/episodes/{ep}")
def get_episode(ep: str):
    data = store.load_episode(ep)
    try:
        errors = store.validate(data, allow_empty=True)
    except Exception as e:  # noqa: BLE001
        errors = [f"Could not validate: {e}"]
    return {"episode": data, "errors": errors, "line_ids": store.line_ids(data)}


@app.put("/api/episodes/{ep}")
def put_episode(ep: str, data: dict = Body(...), renumber: bool = False):
    """Save the episode. renumber=true: also renumber the line ids (speaker changed, lines added or moved)
    in the same step; refused (409, nothing written) while lines are being cleaned or converted."""
    if not store.episode_file(ep):
        raise HTTPException(404, f"Episode '{ep}' not found")
    if not isinstance(data.get("shots", []), list):
        raise HTTPException(400, "shots must be a list")
    ids = [s.get("id") for s in data.get("shots", []) if isinstance(s, dict)]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        raise HTTPException(400, f"Duplicate shot ids: {', '.join(sorted(map(str, dup)))}")
    mapping = {}
    if renumber:
        process_busy(ep)
        mapping = _renumber(ep, data)
    warnings = store.save_episode(data, ep)
    director.kick(ep)
    return {"id": ep, "warnings": warnings, "episode": store.load_episode(ep), "renamed": mapping}


@app.delete("/api/episodes/{ep}")
def delete_episode(ep: str):
    store.delete_episode(ep)
    director.cancel_requests(ep)

    def fn(st):
        st.get("autopilot", {}).pop(ep, None)
        if st.get("last_episode") == ep:
            st["last_episode"] = None
    records.update_state(fn)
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
    for src, dst in ((reels.sidecar_path(ep), reels.sidecar_path(new_id)),
                     (reels.direction_path(ep), reels.direction_path(new_id))):
        if src.exists():
            shutil.copyfile(src, dst)
    if copy_audio:
        for base in (settings.raw, settings.converted):
            src = base / ep
            if src.is_dir():
                shutil.copytree(src, base / new_id, dirs_exist_ok=True)
    return {"id": new_id, "warnings": warnings}


@app.get("/api/episodes/{ep}/export")
def export_episode(ep: str, fmt: str = "yaml"):
    if fmt == "zip":  # pack for a Claude chat: episode + BRIEF.md + notes + the format doc and the skill
        check_slug(ep, "episode id")
        return Response(reels.export_zip(ep), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{ep}_pack.zip"',
                                 "X-Content-Type-Options": "nosniff"})
    data = store.load_episode(ep)
    if fmt == "json":
        return Response(json.dumps(data, indent=2, ensure_ascii=False), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{ep}.json"'})
    if fmt != "yaml":
        raise HTTPException(400, "fmt must be yaml, json or zip")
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
    """A pack .zip. With new_id (an existing reel): a v3 pack is checked to fill THAT reel (like Paste AI pack on
    the Story card), so both importers on one card send the pack to the same place."""
    upload_ext(file.filename, {".zip"})
    if new_id:
        check_slug(new_id, "episode id")
    work = tmpdir("pkz_")
    try:
        src = await save_upload(file, work / "pack.zip", config.MAX_ZIP_UPLOAD)
        if await run_in_threadpool(is_v3_zip, src):  # a reel pack v3: checked, nothing written until Apply
            rep = await run_in_threadpool(pack_v3.submit_zip, src, None)
            if new_id and store.episode_file(new_id):
                rep = await run_in_threadpool(lambda: pack_v3.check_pending(rep["pending_id"], into=new_id))
            return {**rep, "v3": True}
        rep = await run_in_threadpool(lambda: packs.import_pack(
            src, ep_id=new_id or None, overwrite=overwrite, overwrite_characters=overwrite_characters,
            dry_run=dry_run))
        if not dry_run and rep.get("id"):
            director.kick(rep["id"])
        return rep
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ------------------------------------------------------------------ reel pack v3 (docs/PACK_V3_SPEC.md 11-13)
PACK_KIT_FILES = {"paste": "PASTE_INTO_AI.md", "short": "PASTE_SHORT.md", "prompt": "PROMPT.md",
                  "catalog": "CATALOG.md", "fix_loop": "FIX_LOOP.md", "image_guide": "IMAGE_GUIDE.md"}


@app.get("/api/pack-kit/{name}")
def pack_kit_file(name: str):
    """The text the user copies into an AI chat (paste = PROMPT + catalog + skill rules in one file)."""
    fn = PACK_KIT_FILES.get(name)
    if fn is None:
        raise store.NotFound(f"No pack kit file '{name}'")
    p = config.PROJECT_DIR / "pack_kit" / fn
    if not p.exists():
        raise store.NotFound(f"pack_kit/{fn} is missing (run tools/export_catalog.py)")
    return {"name": name, "file": f"pack_kit/{fn}", "text": p.read_text(encoding="utf-8")}


class PackText(BaseModel):
    text: str = Field(max_length=4 * 1024 * 1024)
    pending_id: str | None = None
    into: str | None = None


@app.post("/api/packs/check")
def packs_check(req: PackText):
    """A pasted chat answer -> report (status ok | fixable | blocked, counts, items, fix_request). With
    pending_id: a patch / continuation of that pending pack. Nothing outside packs/_pending/ is written."""
    if req.into:
        check_slug(req.into, "episode id")
        if not store.episode_file(req.into):
            raise store.NotFound(f"Episode '{req.into}' not found")
    rep = pack_v3.submit_text(req.text, req.pending_id)
    if req.into:
        rep = pack_v3.check_pending(rep["pending_id"], into=req.into)
    return rep


@app.post("/api/packs/check-zip")
async def packs_check_zip(file: UploadFile = File(...), pending_id: str = Form(""), into: str = Form("")):
    upload_ext(file.filename, {".zip"})
    if into:
        check_slug(into, "episode id")
        if not store.episode_file(into):
            raise store.NotFound(f"Episode '{into}' not found")
    work = tmpdir("pk3_")
    try:
        src = await save_upload(file, work / "pack.zip", config.MAX_ZIP_UPLOAD)
        rep = await run_in_threadpool(pack_v3.submit_zip, src, pending_id or None)
        if into:
            rep = await run_in_threadpool(lambda: pack_v3.check_pending(rep["pending_id"], into=into))
        return rep
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.get("/api/packs/pending/{pending_id}")
def packs_pending(pending_id: str):
    return pack_v3.check_pending(pending_id)


class PackApply(BaseModel):
    pending_id: str
    mode: Literal["new", "update"] = "new"
    reels: list[str] | None = Field(None, max_length=24)
    voices: dict[str, str | None] | None = None


@app.post("/api/packs/apply")
def packs_apply(req: PackApply):
    out = pack_apply.apply(req.pending_id, mode=req.mode, reels_only=req.reels, voices=req.voices)
    for eid in out.get("episodes") or []:
        try:
            director.kick(eid)
        except Exception:  # noqa: BLE001
            pass
    return out


@app.post("/api/packs/{pack_id}/undo")
def packs_undo(pack_id: str):
    return pack_apply.undo(pack_id)


@app.get("/api/packs/{pack_id}")
def packs_info(pack_id: str):
    check_slug(pack_id, "pack id")
    rec = pack_v3.load_import(pack_id)
    if not rec:
        raise store.NotFound(f"Pack '{pack_id}' was not imported")
    return rec


@app.get("/api/reels/{ep}/pack")
def reel_pack_meta(ep: str):
    """The reel's pack data: origin, upgrades (ready / waiting), temporary looks, image slots."""
    check_slug(ep, "episode id")
    meta = pack_v3.load_reel_pack_meta(ep)
    if not meta:
        return {"episode": ep, "pack": None, "slots": [], "upgrades": None}
    return {"episode": ep, "pack": meta.get("pack"), "slots": pack_apply.reel_slots(ep),
            "upgrades": pack_apply.upgrades_status(ep)}


@app.get("/api/reels/{ep}/slots")
def reel_slots(ep: str):
    check_slug(ep, "episode id")
    return {"episode": ep, "slots": pack_apply.reel_slots(ep)}


@app.post("/api/reels/{ep}/slots/drop")
async def reel_slots_drop(ep: str, files: list[UploadFile] = File(...), slot: str = Form("")):
    """One image for a named slot, or several images dropped at once (filled in order, R29). The format is read
    from the bytes (PNG / JPEG / WEBP), not from the name; images are decoded and re-encoded in a separate
    process."""
    check_slug(ep, "episode id")
    if len(files) > 12:
        raise UnsafeError("At most 12 images at once")
    work = tmpdir("slot_")
    try:
        saved = []
        for k, f in enumerate(files):
            dest = await save_upload(f, work / f"{k:02d}.img", 20 * config.MB)
            saved.append((f"{k + 1}: {Path(f.filename or 'image').name[:60]}", dest))
        if slot:
            if len(saved) != 1:
                raise UnsafeError("One image per slot")
            out = await run_in_threadpool(pack_apply.fill_slot, ep, slot, saved[0][1])
            res = {"filled": [{"file": saved[0][0], **out}], "refused": []}
        else:
            res = await run_in_threadpool(pack_apply.drop_images, ep, saved)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    # a place / object of the pack whose last picture just came in: its shots switch to it now (they used a
    # stand-in), so "the next video uses it" is true
    owner = {s["slot"]: s["id"] for s in pack_apply.reel_slots(ep)}
    ids = {owner[f["slot"]] for f in res.get("filled") or [] if f.get("slot") in owner}
    try:
        sw = await run_in_threadpool(pack_apply.settle_upgrades, ep, ids)
    except Exception:  # noqa: BLE001
        sw = {"applied": 0, "changes": []}
    if sw.get("applied"):
        director.kick(ep)
    res["switched"] = sw.get("changes") or []
    return res


class UpgradesApply(BaseModel):
    # the pack's places / objects to switch on now, even though their pictures are not all added (drawn from
    # simple shapes until then). Left out: every ready pack change, except places / objects waiting for pictures
    # (those switch on by themselves with their last picture).
    only: list[str] | None = Field(None, max_length=50)


@app.post("/api/reels/{ep}/upgrades/apply")
def reel_upgrades_apply(ep: str, body: UpgradesApply | None = None):
    check_slug(ep, "episode id")
    only = set((body.only if body else None) or [])
    if only:
        for x in only:
            check_slug(x, "place id")
        out = pack_apply.apply_upgrades(ep, lambda up: pack_apply._wanted_id(up) in only)
    else:
        out = pack_apply.settle_upgrades(ep)
    if out["applied"]:
        director.kick(ep)
    return out


# ------------------------------------------------------------------ reels (sidecars, cast, direction notes)
class NewReel(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    domain: str | None = None
    genre: str | None = None
    language: str | None = None
    languages: list[str] | None = Field(None, max_length=4)   # a twin: one reel per language (<id>_hi, <id>_en)
    characters: list[str] = Field(default_factory=list, max_length=reels.MAX_EXTRAS)
    notes: str = ""
    id: str | None = None


def _presets() -> list[str]:
    try:
        return list(eng.rooted("presets", "list_presets")())
    except Exception:  # noqa: BLE001
        return []


def _languages() -> list[str]:
    return list((eng.options() or {}).get("languages") or ["hindi", "hinglish", "english"])


def _check_domain(domain) -> dict | None:
    if domain is None:
        return None
    check_slug(domain, "domain")
    d = next((d for d in reels.domains() if d["id"] == domain), None)
    if d is None:
        raise HTTPException(400, f"Unknown domain '{domain}'")
    return d


@app.post("/api/reels")
def create_reel(req: NewReel):
    """A new, empty reel: writes only episodes/<id>.yaml (no shots, characters: []), <id>.reel.yaml (domain +
    the picked characters as extras) and <id>.direction.md (when there are notes). Never touches voices or
    other reels. languages with two or more entries makes a twin (one reel per language, same sidecars)."""
    dom = _check_domain(req.domain)
    presets = _presets()
    genre = req.genre or ((dom or {}).get("genre") if (dom or {}).get("genre") in presets else None) or \
        ("comedy" if "comedy" in presets or not presets else presets[0])
    if presets and genre not in presets:
        raise HTTPException(400, f"Unknown genre '{genre}'")
    known_langs = _languages()
    langs = [l for l in dict.fromkeys(req.languages or [])]
    if not langs:
        brief_langs = (dom or {}).get("languages") or []
        langs = [req.language or (brief_langs[0] if brief_langs else "hinglish")]
    for lang in langs:
        if lang not in known_langs:
            raise HTTPException(400, f"Unknown language '{lang}'")
    known = set(store.list_characters())
    picks = list(dict.fromkeys(check_slug(c, "character id") for c in req.characters))
    unknown = [c for c in picks if c not in known]
    if unknown:
        raise HTTPException(400, f"Unknown character(s): {', '.join(unknown)}")
    reels.check_text(req.notes, reels.MAX_NOTES, "Direction notes")
    taken = set(store.list_episode_ids())
    ids = reels.new_ids(req.title, req.id, langs, taken)
    clash = [i for i in ids if i in taken or store.episode_file(i)]
    if clash:
        raise HTTPException(409, f"Reel '{clash[0]}' already exists")
    warnings: list[str] = []
    for eid, lang in zip(ids, langs):
        title = req.title.strip() + (f" · {lang.title()}" if len(langs) > 1 else "")
        data = {"format": 1, "engine_rev": 2, "craft_version": _craft_version(), "id": eid, "title": title,
                "genre": genre, "language": lang, "characters": [], "shots": []}
        warnings += [w for w in store.save_episode(data, eid) if not _empty_shots_warning(w)]
        reels.save_sidecar(eid, domain=req.domain, extras=picks)
        if req.notes.strip():
            reels.save_notes(eid, req.notes)
    records.update_state(lambda st: st.__setitem__("last_episode", ids[0]))
    return {"id": ids[0], "ids": ids, "warnings": list(dict.fromkeys(warnings))}


def _reel(ep: str) -> dict:
    data = reels.episode_data(ep)
    side = reels.load_sidecar(ep)
    dom, guessed = reels.reel_domain(ep, data, side)
    brief = reels.brief_for(dom)
    rows = reels.reel_cast(data, side)
    return {"id": ep, "title": data.get("title") or ep, "genre": data.get("genre"), "language": data.get("language"),
            "domain": dom, "domain_label": reels.domain_info(dom)["label"], "domain_guessed": guessed,
            "extras": side["extras"], "notes": reels.load_notes(ep)["notes"], "brief": brief,
            "precedence": reels.PRECEDENCE,
            "cast": [{**r, "name": cast.char_name(r["id"])} for r in rows]}


@app.get("/api/reels/{ep}")
def get_reel(ep: str):
    check_slug(ep, "episode id")
    if not store.episode_file(ep):
        raise HTTPException(404, f"Reel '{ep}' not found")
    return _reel(ep)


@app.put("/api/reels/{ep}/meta")
def put_reel_meta(ep: str, data: dict = Body(...)):
    """{domain?: slug | null, genre?: preset, language?}. Genre and language edit the raw episode file (never the
    normalised episode: that would bake the old preset's shot defaults into every shot)."""
    check_slug(ep, "episode id")
    p = store.episode_file(ep)
    if not p:
        raise HTTPException(404, f"Reel '{ep}' not found")
    if "domain" in data:
        _check_domain(data["domain"])
    raw_changes = {}
    if "genre" in data:
        if data["genre"] not in _presets():
            raise HTTPException(400, f"Unknown genre '{data['genre']}'")
        raw_changes["genre"] = data["genre"]
    if "language" in data:
        if data["language"] not in _languages():
            raise HTTPException(400, f"Unknown language '{data['language']}'")
        raw_changes["language"] = data["language"]
    if "domain" in data:
        reels.save_sidecar(ep, domain=data["domain"])
    if raw_changes:
        raw = store.read_raw_file(p)
        raw.update(raw_changes)
        store.save_episode(raw, ep)
        director.kick(ep)
    return _reel(ep)


class ExtrasReq(BaseModel):
    add: list[str] = Field(default_factory=list, max_length=reels.MAX_EXTRAS)
    remove: list[str] = Field(default_factory=list, max_length=reels.MAX_EXTRAS)


@app.put("/api/reels/{ep}/extras")
def put_reel_extras(ep: str, req: ExtrasReq):
    """Characters added to the reel by hand (background / extras). The shot list decides where they appear.
    Removing a character the script uses is a no-op with a warning."""
    check_slug(ep, "episode id")
    if not store.episode_file(ep):
        raise HTTPException(404, f"Reel '{ep}' not found")
    known = set(store.list_characters())
    for c in [*req.add, *req.remove]:
        check_slug(c, "character id")
        if c not in known and c not in req.remove:
            raise HTTPException(404, f"Character '{c}' not found")
    data = reels.episode_data(ep)
    side = reels.load_sidecar(ep)
    in_script = {r["id"] for r in reels.reel_cast(data, {"extras": []})}
    warnings = [f"{cast.char_name(c)} is in the script" for c in req.remove if c in in_script]
    extras = [c for c in side["extras"] if c not in set(req.remove)]
    extras += [c for c in req.add if c not in extras]
    if len(extras) > reels.MAX_EXTRAS:
        raise HTTPException(400, f"At most {reels.MAX_EXTRAS} added characters")
    side = reels.save_sidecar(ep, extras=extras)
    if req.add:
        lib = cast.Lib()
        vidx = cast.voice_index(lib)
        rows = reels.reel_cast(data, side)
        for c in req.add:
            v = vidx.get(c) or {}
            for r in rows:
                d = r["id"]
                if d != c and v.get("key") and (vidx.get(d) or {}).get("key") == v["key"]:
                    warnings.append(f"{cast.char_name(c)} has the same voice as {cast.char_name(d)}")
    director.kick(ep)
    return {"extras": side["extras"], "cast": _reel(ep)["cast"], "warnings": warnings}


class DirectionReq(BaseModel):
    notes: str = ""


@app.get("/api/reels/{ep}/direction")
def get_reel_direction(ep: str):
    check_slug(ep, "episode id")
    if not store.episode_file(ep):
        raise HTTPException(404, f"Reel '{ep}' not found")
    r = _reel(ep)
    return {**reels.load_notes(ep), "domain": r["domain"], "brief": r["brief"], "precedence": reels.PRECEDENCE}


@app.put("/api/reels/{ep}/direction")
def put_reel_direction(ep: str, req: DirectionReq):
    check_slug(ep, "episode id")
    if not store.episode_file(ep):
        raise HTTPException(404, f"Reel '{ep}' not found")
    return reels.save_notes(ep, req.notes)


@app.post("/api/episodes/{ep}/script")
async def script_into_reel(ep: str, file: UploadFile = File(...), replace: bool = Form(False)):
    """Paste / upload a script into this reel. Only the shots change (plus any key a yaml/json upload sets);
    title, genre, language, series, part and the sidecars stay. 409 when the reel already has lines (unless
    replace) or while its lines are being cleaned or converted."""
    check_slug(ep, "episode id")
    p = store.episode_file(ep)
    if not p:
        raise HTTPException(404, f"Reel '{ep}' not found")
    ext = upload_ext(file.filename, {".yaml", ".yml", ".json", ".txt"})
    raw = store.read_raw_file(p)
    if store.line_ids(raw) and not replace:
        raise HTTPException(409, "This reel already has lines. Tick Replace lines to replace them.")
    process_busy(ep)
    work = tmpdir("scr_")
    try:
        src = await save_upload(file, work / ("script" + ext), config.MAX_TEXT_UPLOAD)
        new = await run_in_threadpool(packs.parse_script, src, Path(file.filename).name, ep)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if ext == ".txt":
        merged = {**raw, "shots": new.get("shots") or []}
        spk = [s.get("speaker") for s in merged["shots"] if isinstance(s, dict) and s.get("speaker")]
        merged["characters"] = list(dict.fromkeys([*(raw.get("characters") or []), *spk]))
    else:
        merged = {**raw, **{k: v for k, v in new.items() if k != "id"}}
    merged["id"] = ep
    errors = store.validate(merged, with_root=False)
    if errors:
        raise packs.PackError(errors)
    warnings = store.save_episode(merged, ep)
    director.kick(ep)
    return {"id": ep, "warnings": warnings, "lines": len(store.line_ids(merged))}


@app.post("/api/episodes/{ep}/validate")
def validate_episode(ep: str, data: dict | None = Body(None)):
    return {"errors": store.validate(data if data else store.load_episode(ep), allow_empty=True)}


def _renumber(ep: str, data: dict) -> dict:
    """Pin records on unrecorded converted files first (old id -> the speaker they were made for)."""
    for s in data.get("shots") or []:
        lid = s.get("id") if isinstance(s, dict) else None
        if isinstance(lid, str) and re.match(r"^\d{2,3}_[a-z0-9_]+$", lid):
            pipeline.ensure_legacy_record(ep, lid, lid.split("_", 1)[1])
    mapping = store.renumber(data, ep)
    if mapping:
        def fn(st):
            acc = (st.get("accepted") or {}).get(ep) or {}
            st.setdefault("accepted", {})[ep] = {mapping.get(k, k): v for k, v in acc.items()}
        records.update_state(fn)
    return mapping


@app.post("/api/episodes/{ep}/renumber")
def renumber(ep: str):
    data = store.load_episode(ep)
    process_busy(ep)
    mapping = _renumber(ep, data)
    warnings = store.save_episode(data, ep)
    director.kick(ep)
    return {"renamed": mapping, "warnings": warnings}


@app.post("/api/episodes/{ep}/reorder")
def reorder(ep: str, order: list[str] = Body(..., embed=True), renumber_ids: bool = Body(False, embed=True)):
    data = store.load_episode(ep)
    shots = data.get("shots") or []
    by_id = {s.get("id"): s for s in shots}
    if sorted(order) != sorted(by_id):
        raise HTTPException(400, "order must list every shot id exactly once")
    process_busy(ep)
    data["shots"] = [by_id[i] for i in order]
    mapping = _renumber(ep, data) if renumber_ids else {}
    warnings = store.save_episode(data, ep)
    director.kick(ep)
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
def _line_status(ep: str, shot: dict, ctx=None) -> dict:
    ls = pipeline.line_state(ep, shot, ctx)
    lid = shot["id"]
    raw = store.raw_path(ep, lid)
    d = {"id": lid, "speaker": shot.get("speaker"), "dialogue": shot.get("dialogue", ""),
         "direction": shot.get("direction", ""), "style": ls["style"], "raw": ls["raw"] != "missing",
         "converted": store.conv_path(ep, lid).exists(), "cleaned": store.clean_path(ep, lid).exists(),
         "voice": ls["has_voice"], "quality": ls["quality"], "converted_up_to_date": ls["voice"] == "fresh",
         "state": {k: ls[k] for k in ("raw", "clean", "voice", "error")}}
    if ls["raw_mtime"]:
        d["raw_mtime"] = ls["raw_mtime"]
    if raw.exists() and ls.get("raw_sha1"):
        d["raw_sha1"] = ls["raw_sha1"]
    return d


@app.get("/api/episodes/{ep}/recordings")
def recordings(ep: str):
    data = store.load_episode(ep)
    ctx = pipeline.Ctx(ep)
    lines = [_line_status(ep, s, ctx) for s in store.spoken_shots(data)]
    return {"lines": lines, "missing": [l["id"] for l in lines if not l["raw"]],
            "warnings": {l["id"]: l["quality"]["warnings"] for l in lines
                         if l["quality"] and l["quality"]["warnings"] and l["state"]["raw"] == "warn"},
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
        rep["messages"] = [WARNING_TEXT.get(w, w) for w in rep["warnings"]]
        director.kick(ep)
        return rep
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.delete("/api/episodes/{ep}/recordings/{line_id}")
def delete_recording(ep: str, line_id: str):
    check_line_id(line_id)
    removed = store.delete_line_audio(ep, line_id, raw=True)
    director.kick(ep)
    return {"removed": removed}


@app.post("/api/episodes/{ep}/recordings/{line_id}/keep")
def keep_recording(ep: str, line_id: str):
    """Accept a take that has a warning (too loud, too quiet, ...). Applies to this exact take only."""
    data = store.load_episode(ep)
    store.require_line(data, line_id)
    sha = records.sha1_cached(store.raw_path(ep, line_id))
    if not sha:
        raise HTTPException(404, "No take for this line yet")
    records.update_state(lambda st: st.setdefault("accepted", {}).setdefault(ep, {}).__setitem__(line_id, sha))
    director.kick(ep)
    return {"line_id": line_id, "accepted": True}


@app.post("/api/episodes/{ep}/recordings/{line_id}/undo")
def undo_recording(ep: str, line_id: str):
    """Bring back the previous take (the current one becomes the previous, so undo twice = redo)."""
    data = store.load_episode(ep)
    store.require_line(data, line_id)
    prev, cur = store.prev_raw_path(ep, line_id), store.raw_path(ep, line_id)
    if not prev.exists():
        raise HTTPException(404, "There is no previous take")
    swap = prev.with_name(prev.stem + ".swap.wav")
    if cur.exists():
        cur.replace(swap)
    prev.replace(cur)
    if swap.exists():
        swap.replace(prev)
    director.kick(ep)
    q = records.quality_cached(cur) or {"warnings": []}
    return {"line_id": line_id, "restored": True, "has_previous": prev.exists(), **q}


@app.post("/api/episodes/{ep}/recordings-zip")
async def upload_recordings_zip(ep: str, file: UploadFile = File(...)):
    store.load_episode(ep)
    upload_ext(file.filename, {".zip"})
    work = tmpdir("rz_")
    try:
        src = await save_upload(file, work / "rec.zip", config.MAX_ZIP_UPLOAD)
        rep = await run_in_threadpool(packs.import_recordings_zip, ep, src)
        director.kick(ep)
        return rep
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.get("/api/episodes/{ep}/audio/{kind}/{line_id}")
def get_audio(ep: str, kind: str, line_id: str):
    paths = {"raw": store.raw_path, "clean": store.clean_path, "converted": store.conv_path}
    if kind not in paths:
        raise HTTPException(400, "kind must be raw, clean or converted")
    p = paths[kind](ep, line_id)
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
    steps = None if req.diffusion_steps == vc_engines.DEFAULT_OPTS["steps"] else req.diffusion_steps
    todo = plan["todo"]
    job = submit_or_409("convert", tasks.convert_job(ep, todo, steps), queue_name="gpu",
                        title=f"Convert {len(todo)} line(s) of {ep}", episode=ep,
                        params={"lines": [i["id"] for i in todo], "force": req.force,
                                "fp": {i["id"]: i["fp_hash"] for i in todo},
                                "speakers": sorted({i["speaker"] for i in todo}),
                                "engines": sorted({i["engine"] for i in todo})})
    return {"job": job, "plan": {**plan, "todo": [i["id"] for i in todo]}}


# ------------------------------------------------------------------ render
class RenderReq(BaseModel):
    variants: list[str] = ["uncensored"]
    audio: str = "converted"
    force: bool = False


@app.post("/api/episodes/{ep}/render")
def render_episode(ep: str, req: RenderReq):
    store.load_episode(ep)
    variants = [v for v in dict.fromkeys(req.variants)]
    if not variants or any(v not in ("clean", "uncensored") for v in variants):
        raise HTTPException(400, "variants must be a non-empty list of clean / uncensored")
    if req.audio not in ("converted", "raw"):
        raise HTTPException(400, "audio must be converted or raw")
    busy(episode=ep, kind="render")
    job = submit_or_409("render", tasks.render_job(ep, variants, req.audio, req.force), queue_name="render",
                        title=f"Render {ep} ({', '.join(variants)})", episode=ep,
                        params={"variants": variants, "audio": req.audio})
    return {"job": job}


@app.get("/api/episodes/{ep}/videos")
def list_videos(ep: str):
    store.check_slug(ep, "episode id")
    rec = pipeline.read_render_record(ep)
    out = {}
    for v in store.VARIANTS:
        p = store.video_path(ep, v)
        if p.exists():
            r = rec.get(v) or {}
            out[v] = {"file": p.name, "size": p.stat().st_size, "mtime": p.stat().st_mtime,
                      "audio": r.get("audio_kind"), "finished": r.get("finished")}
    return out


@app.get("/api/episodes/{ep}/video/{variant}")
def get_video(ep: str, variant: str, download: bool = False):
    p = store.video_path(ep, variant)
    if not p.exists():
        raise HTTPException(404, "Not rendered yet")
    name = f"{ep}_{variant}.mp4"
    return FileResponse(p, media_type="video/mp4", filename=name if download else None,
                        headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------ direction checklist + shot list (S17)
@app.get("/api/episodes/{ep}/checklist")
def get_checklist(ep: str, variant: str = "uncensored"):
    """The stored checklist of the video (state: fresh | stale | missing)."""
    if not store.episode_file(ep):
        raise HTTPException(404, f"Episode '{ep}' not found")
    return checklist.state(ep, variant)


class ChecklistReq(BaseModel):
    variant: str | None = "uncensored"
    wait: bool = False


@app.post("/api/episodes/{ep}/checklist")
def run_checklist(ep: str, req: ChecklistReq | None = None):
    """Run the direction checklist on the video (or on the episode alone when it has no video yet).
    wait=true runs it in the request and returns the report; else it is a job on the audio queue."""
    req = req or ChecklistReq()
    if not store.episode_file(ep):
        raise HTTPException(404, f"Episode '{ep}' not found")
    if req.variant not in (None, *store.VARIANTS):
        raise HTTPException(400, "variant must be clean, uncensored or null")
    if req.wait:
        checklist.run(ep, req.variant)
        return checklist.state(ep, req.variant)
    job = submit_or_409("checklist", tasks.checklist_job(ep, req.variant), queue_name="audio",
                        title=f"Checklist {ep}", episode=ep, params={"variant": req.variant})
    return {"job": job}


@app.put("/api/episodes/{ep}/checklist/watched")
def put_watched(ep: str, variant: str = Body("uncensored", embed=True), watched: bool = Body(True, embed=True)):
    if variant not in store.VARIANTS:
        raise HTTPException(400, "variant must be clean or uncensored")
    return checklist.set_watched(ep, variant, watched)


@app.get("/api/episodes/{ep}/shotlist")
def get_shotlist(ep: str):
    """The episode as shot-list text (video-direction skill §14)."""
    return {"text": checklist.export_text(ep)}


class ShotlistReq(BaseModel):
    text: str = Field(..., max_length=400_000)
    save: bool = False


@app.post("/api/episodes/{ep}/shotlist")
def post_shotlist(ep: str, req: ShotlistReq):
    """Shot-list text -> episode. save=false: parse and check only. Nothing is written while it has errors."""
    try:
        out = checklist.import_text(ep, req.text, save=req.save)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if out["saved"]:
        director.kick(ep)
    return out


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
    director.kick(ep)
    return {"beep": clean, "warnings": warnings}


# ------------------------------------------------------------------ studio: pipeline + autopilot
@app.get("/api/pipeline")
def pipeline_no_episode(lite: bool = False):
    """The page with no episode chosen yet (next step: create one)."""
    return pipeline.compute(None, lite=lite)


@app.get("/api/episodes/{ep}/pipeline")
def get_pipeline(ep: str, lite: bool = False):
    check_slug(ep, "episode id")
    if not store.episode_file(ep):
        raise HTTPException(404, f"Episode '{ep}' not found")
    return pipeline.compute(ep, lite=lite)


class AutopilotReq(BaseModel):
    on: bool | None = None
    process: bool | None = None
    render: bool | None = None


@app.put("/api/episodes/{ep}/autopilot")
def put_autopilot(ep: str, req: AutopilotReq):
    store.load_episode(ep)
    if req.on:
        A = pipeline.analyse(ep)
        if A["blockers"]:
            return JSONResponse({"detail": A["blockers"][0], "blockers": A["blockers"]}, status_code=409)

    def fn(st):
        a = st.setdefault("autopilot", {}).setdefault(ep, {"on": False, "process": True, "render": True})
        for k in ("on", "process", "render"):
            v = getattr(req, k)
            if v is not None:
                a[k] = bool(v)
        if req.on:  # switching on resumes paused stages
            for stg in ("process", "render"):
                st.setdefault("paused", {}).pop(f"{ep}:{stg}", None)
    st = records.update_state(fn)
    director.kick(ep)
    return records.autopilot(ep, st)


@app.post("/api/episodes/{ep}/voices/lock")
def lock_episode_voices(ep: str, autopilot: bool = Body(True, embed=True)):
    """'Lock all voices': lock every speaker voice that exists, then (optionally) turn Autopilot on."""
    data = store.load_episode(ep)
    speakers = list(dict.fromkeys(s["speaker"] for s in store.spoken_shots(data)))
    vidx = cast.voice_index()
    keys = {c: (vidx.get(c) or {}).get("key") for c in speakers}
    for i, a in enumerate(speakers):
        for b in speakers[i + 1:]:
            if keys[a] and keys[a] == keys[b]:
                raise HTTPException(409, f"{cast.char_name(a)} and {cast.char_name(b)} share a voice. "
                                         "Pick another voice for one of them first.")
    locked, missing = [], []
    for cid in speakers:
        if store.voice_wav(cid).exists():
            if not store.voice_meta(cid).get("locked"):
                store.save_voice_meta(cid, locked=True)
            locked.append(cid)
        else:
            missing.append(cid)
    out = {"locked": locked, "missing": missing, "autopilot": records.autopilot(ep)}
    if autopilot:
        A = pipeline.analyse(ep)
        if not A["blockers"]:
            out["autopilot"] = put_autopilot(ep, AutopilotReq(on=True))
        else:
            out["blockers"] = A["blockers"]
    director.kick(ep)
    return out


def blocked(ep: str) -> None:
    """409 when a blocker (unlocked voice, script errors, setup) stops every stage, manual starts included."""
    A = pipeline.analyse(ep)
    if A["blockers"]:
        raise HTTPException(409, A["blockers"][0])


class RunReq(BaseModel):
    stage: Literal["process", "render"]
    lines: list[str] | None = None
    force: bool = False


@app.post("/api/episodes/{ep}/pipeline/run")
def pipeline_run(ep: str, req: RunReq):
    """Manual start (also 'Start now', 'Redo this line', 'Redo all', 'Make video'). Coalesced, never 409."""
    data = store.load_episode(ep)
    for lid in req.lines or []:
        store.require_line(data, lid)
    blocked(ep)
    lines = req.lines
    if req.stage == "process":
        if req.force:
            for lid in (lines or store.line_ids(data)):
                pipeline.invalidate(store.conv_path(ep, lid))
                pipeline.invalidate(store.conv_dry_path(ep, lid))  # redo means a new Seed-VC take too
        director.resume(ep, ("process",), lines)
    else:
        if req.force:
            p = store.render_record_path(ep)
            if p.exists():
                p.unlink()
        director.resume(ep, ("render",))
    director.request(ep, req.stage, lines)
    submitted = director.tick_episode(ep)
    director.kick(ep)
    return {"started": [j["id"] for j in submitted], "requested": req.stage,
            "pipeline": pipeline.compute(ep, lite=True)}


class StageReq(BaseModel):
    stage: Literal["process", "render"] | None = None
    lines: list[str] | None = None


@app.post("/api/episodes/{ep}/pipeline/stop")
def pipeline_stop(ep: str, req: StageReq | None = None):
    store.load_episode(ep)
    stages = (req.stage,) if req and req.stage else ("process", "render")
    out = director.stop(ep, stages)
    return {**out, "pipeline": pipeline.compute(ep, lite=True)}


@app.post("/api/episodes/{ep}/pipeline/retry")
@app.post("/api/episodes/{ep}/pipeline/resume")
def pipeline_retry(ep: str, req: StageReq | None = None):
    """Clear the failure memo and the pause (Try again / Resume). In manual mode it also starts the stage."""
    data = store.load_episode(ep)
    stages = (req.stage,) if req and req.stage else ("process", "render")
    lines = req.lines if req else None
    for lid in lines or []:
        store.require_line(data, lid)
    blocked(ep)
    director.resume(ep, stages, lines)
    ap = records.autopilot(ep)
    submitted = []
    for stg in stages:
        if not (ap["on"] and ap[stg]):
            director.request(ep, stg, lines if stg == "process" else None)
    submitted = director.tick_episode(ep)
    return {"started": [j["id"] for j in submitted], "pipeline": pipeline.compute(ep, lite=True)}


@app.get("/api/studio/state")
def get_studio_state():
    st = records.load_state()
    last = st.get("last_episode")
    if last and last not in store.list_episode_ids():
        last = None
    return {"last_episode": last, "autopilot": st.get("autopilot") or {}}


@app.put("/api/studio/state")
def put_studio_state(data: dict = Body(...)):
    if "last_episode" in data:
        ep = data["last_episode"]
        if ep is not None:
            check_slug(ep, "episode id")
            if not store.episode_file(ep):
                raise HTTPException(404, f"Episode '{ep}' not found")
        records.update_state(lambda st: st.__setitem__("last_episode", ep))
    return get_studio_state()


@app.get("/api/director")
def director_status():
    """Debug: Director thread state, pending manual starts and recent errors."""
    with pipeline.REQ_LOCK:
        req = json.loads(json.dumps(pipeline.RUN_REQUESTS))
    return {"enabled": director.enabled(), "running": bool(director._thread and director._thread.is_alive()),
            "requests": req, "errors": director.log[-5:]}
