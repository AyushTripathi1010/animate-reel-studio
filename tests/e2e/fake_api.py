"""A fake Reel Studio API for UI tests and screenshots. No models, no files written.

It answers the endpoints the Studio UI calls, including GET /api/episodes/{ep}/pipeline in the
shape of docs/STUDIO_SPEC.md 4.2 (+ docs/PIPELINE_API.md when present). The state is in memory and
scenarios can be switched with POST /fake/scenario/{name}.

Run for screenshots:
    app-env/bin/python -m uvicorn tests.e2e.fake_api:app --host 127.0.0.1 --port 8865
    (env FAKE_SCENARIO=record, FAKE_EPISODE=episodes/part1.yaml, FAKE_VIDEO=/path/to.mp4, FAKE_AVATARS=1)
"""
from __future__ import annotations

import copy
import io
import math
import os
import re
import struct
import wave
import zlib
from pathlib import Path

import yaml
from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

ROOT = Path(__file__).resolve().parents[2]
ORDER = ["setup", "episode", "cast", "record", "process", "render", "publish"]

SAMPLE_EPISODE = {
    "format": 1, "id": "demo", "title": "Class Group Disaster", "series": "College Comedy", "part": 1,
    "genre": "comedy", "language": "hinglish", "characters": ["bunty", "pappu", "sir", "principal"],
    "shots": [
        {"id": "01_bunty", "speaker": "bunty", "dialogue": "Delete kar usko, abhi!", "direction": "Panicked, very fast",
         "beep": [{"word": "Delete"}]},
        {"id": "02_pappu", "speaker": "pappu", "dialogue": "Arre yaar, chill.", "direction": "Lazy, smiling"},
        {"id": "03_pappu", "speaker": "pappu", "dialogue": "Iski hamesha phati rehti hai.", "direction": "Mocking"},
        {"id": "04_pappu", "speaker": "pappu", "dialogue": "Sharma taklu, teri attendance...", "direction": "Full swag"},
        {"id": "05_bunty", "speaker": "bunty", "dialogue": "Kisko gaya?!", "direction": "Whispering, terrified"},
        {"id": "06_pappu", "speaker": "pappu", "dialogue": "...Class group.", "direction": "Realising"},
        {"id": "07_silent", "type": "reaction", "min_seconds": 2.0},
        {"id": "08_sir", "speaker": "sir", "dialogue": "Sab sunenge.", "direction": "Slow, evil calm"},
        {"id": "09_pappu", "speaker": "pappu", "dialogue": "Sharma taklu!", "direction": "Loud and cheerful"},
        {"id": "10_principal", "speaker": "principal", "dialogue": "PAPPU! Office mein aao!", "direction": "Shouting"},
        {"id": "11_sir", "speaker": "sir", "dialogue": "Attendance... zero.", "direction": "Whisper, smug"},
    ]}
NAMES = {"bunty": "Bunty", "pappu": "Pappu", "sir": "Sharma Sir", "principal": "Principal"}


def infer_style(direction: str) -> str:
    """The engine's rule (engine.schema.infer_style), the same one the real API uses."""
    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from engine.schema import infer_style as f
    return f({"direction": direction})


def sine_wav(seconds: float = 1.2, freq: float = 220.0) -> bytes:
    sr = 22050
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        frames = b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / sr)))
                          for i in range(int(sr * seconds)))
        w.writeframes(frames)
    return buf.getvalue()


def tiny_png(rgb=(255, 140, 90)) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * 8 for _ in range(8))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class Fake:
    def __init__(self, scenario: str = "record", episode: dict | None = None):
        self.base_episode = copy.deepcopy(episode or SAMPLE_EPISODE)
        self.calls: list[tuple[str, str]] = []
        self.set_scenario(scenario)

    # ------------------------------------------------------------------ scenarios
    def set_scenario(self, name: str):
        ep = copy.deepcopy(self.base_episode)
        self.scenario = name
        self.episodes = {} if name == "empty" else {ep["id"]: ep}
        self.ep = None if name == "empty" else ep["id"]
        self.ep_errors: list[str] = []
        self.setup_ok = name != "setup"
        self.setup_jobs: list[dict] = []
        self.chars = {c: {"name": NAMES.get(c, c.title()), "has_voice": True, "locked": True,
                          "styles": {"whisper": False, "loud": False}, "engine": "seedvc_v1", "mtime": 1}
                      for c in ep.get("characters", [])}
        self.chars.get("bunty", {}).get("styles", {})["whisper"] = True
        self.autopilot = {"on": True, "process": True, "render": True}
        self.raw: dict[str, str] = {}
        self.proc: dict[str, dict] = {}
        self.process_mode: str | None = None
        self.process_msg = ""
        self.render_mode: str | None = None
        self.videos: set[str] = set()
        self.video_stale = False
        self.changed: list[str] = []
        self.publish = {"caption": "College Comedy - Part 1: Class Group Disaster\n\nFollow for the next part!",
                        "hashtags": "#comedy #hindicomedy #collegelife #animation #reels #funny #desi"}
        self.voice_jobs: list[dict] = []
        self.last_state = {"last_episode": self.ep}
        ids = self.line_ids()
        if name in ("setup", "voices"):
            self.autopilot["on"] = False
            if name == "voices":
                for c in ("sir", "principal"):
                    if c in self.chars:
                        self.chars[c]["locked"] = False
                if "principal" in self.chars:
                    self.chars["principal"]["styles"]["loud"] = True
        elif name == "record":
            for i, lid in enumerate(ids[:7]):
                self.raw[lid] = "warn" if i == 2 else "ok"
            for i, lid in enumerate(ids[:7]):
                self.proc[lid] = {"clean": "fresh", "voice": "fresh" if i < 5 else "running" if i == 5 else "missing"}
            self.process_mode = "running"
            self.process_msg = f"Converting {ids[5]} · 1 waiting"
        elif name == "waiting":
            for lid in ids[:9]:
                self.raw[lid] = "ok"
                self.proc[lid] = {"clean": "fresh", "voice": "fresh" if lid in ids[:4] else "missing"}
            self.process_mode = "waiting"
        elif name in ("render", "done", "stale", "manual"):
            for lid in ids:
                self.raw[lid] = "ok"
                self.proc[lid] = {"clean": "fresh", "voice": "fresh"}
            if name == "render":
                self.render_mode = "running"
            if name in ("done", "stale"):
                self.videos = {"uncensored", "clean"}
            if name == "stale":
                self.video_stale = True
                self.changed = ids[1:3]
                self.autopilot = {"on": False, "process": True, "render": True}
            if name == "manual":
                self.autopilot = {"on": False, "process": True, "render": True}
        elif name == "error":
            for lid in ids:
                self.raw[lid] = "ok"
                self.proc[lid] = {"clean": "fresh", "voice": "fresh"}
            self.proc[ids[3]] = {"clean": "fresh", "voice": "failed",
                                 "error": "Your Mac ran out of graphics memory. Close other apps and press Try again."}
            self.process_mode = "error"
            self.process_msg = self.proc[ids[3]]["error"]

    # ------------------------------------------------------------------ helpers
    def episode(self, ep: str) -> dict:
        if ep not in self.episodes:
            raise HTTPException(404, f"Episode '{ep}' not found")
        return self.episodes[ep]

    def spoken(self, ep: str | None = None) -> list[dict]:
        ep = ep or self.ep
        return [s for s in (self.episodes.get(ep) or {}).get("shots", []) if s.get("speaker")]

    def line_ids(self, ep: str | None = None) -> list[str]:
        return [s["id"] for s in self.spoken(ep)]

    # ------------------------------------------------------------------ pipeline
    def pipeline(self, ep: str) -> dict:
        data = self.episode(ep)
        lines = self.spoken(ep)
        ids = [s["id"] for s in lines]
        S: dict[str, dict] = {}
        S["setup"] = {"state": "done", "missing": []} if self.setup_ok else {
            "state": "running" if self.setup_jobs else "error",
            "missing": [{"key": "seed-vc-models", "label": "Seed-VC models", "fix": "seedvc-models"}]}
        ep_state = "error" if self.ep_errors else ("ready" if not ids else "done")
        S["episode"] = {"state": ep_state, "title": data.get("title"), "lines": len(ids), "genre": data.get("genre"),
                        "errors": self.ep_errors}
        speakers = list(dict.fromkeys(s["speaker"] for s in lines))
        chars = []
        for cid in speakers:
            c = self.chars.setdefault(cid, {"name": NAMES.get(cid, cid.title()), "has_voice": False, "locked": False,
                                            "styles": {}, "engine": "seedvc_v1", "mtime": None})
            needs = sorted({s.get("style") or infer_style(s.get("direction", "")) for s in lines if s["speaker"] == cid},
                           key=["normal", "whisper", "loud"].index)
            job = next((j["id"] for j in self.voice_jobs if (j.get("params") or {}).get("cid") == cid), None)
            chars.append({"id": cid, "name": c["name"], "has_voice": c["has_voice"], "locked": c["locked"],
                          "engine": c["engine"], "engine_label": {"seedvc_v1": "Seed-VC v1", "seedvc_v2": "Seed-VC v2"}
                          .get(c["engine"], c["engine"]), "engine_installed": True, "job": job,
                          "mtime": c.get("mtime"), "needs": needs,
                          "styles": {k: {"exists": bool(v), "mtime": (c.get("mtime") or 2) if v else None}
                                     for k, v in {"normal": c["has_voice"], "whisper": False, "loud": False,
                                                  **c.get("styles", {})}.items()}})
        cast_ok = bool(chars) and all(c["has_voice"] and c["locked"] for c in chars)
        if ep_state != "done":
            cast_state = "locked"
        else:
            cast_state = "done" if cast_ok else "ready"
        recorded = sum(1 for i in ids if self.raw.get(i) in ("ok", "warn", "accepted"))
        warnings = {i: ["Too loud (clipping)"] for i in ids if self.raw.get(i) == "warn"}
        if cast_state != "done":
            rec_state = "locked"
        else:
            rec_state = "done" if recorded == len(ids) else "ready"
        missing = [i for i in ids if self.raw.get(i, "missing") == "missing"]
        plines = {}
        for i in ids:
            p = self.proc.get(i, {})
            plines[i] = {"raw": self.raw.get(i, "missing"), "clean": p.get("clean", "missing"),
                         "voice": p.get("voice", "missing"), "error": p.get("error"),
                         "style": next((s.get("style") or infer_style(s.get("direction", ""))
                                        for s in lines if s["id"] == i), "normal")}
        have = [i for i in ids if plines[i]["raw"] != "missing"]
        fresh = sum(1 for i in have if plines[i]["voice"] == "fresh")
        if self.process_mode:
            proc_state = self.process_mode
        elif not have or rec_state == "locked":
            proc_state = "locked"
        elif fresh == len(have) and not missing:
            proc_state = "done"
        elif fresh == len(have):
            proc_state = "done" if fresh else "locked"
        else:
            proc_state = "waiting" if self.autopilot["on"] else "ready"
        process = {"state": proc_state, "progress": fresh / max(len(have), 1), "message": self.process_msg,
                   "job": "job_conv1" if proc_state == "running" else None,
                   "eta_s": 40 if proc_state == "running" else None,
                   "starts_in_s": 12 if proc_state == "waiting" else None, "lines": plines,
                   "todo": len(have) - fresh, "todo_voice": len(have) - fresh}
        all_fresh = bool(ids) and fresh == len(ids)
        if self.render_mode:
            r_state = self.render_mode
        elif not all_fresh:
            r_state = "locked" if not self.videos else "stale"
        elif self.videos and self.video_stale:
            r_state = "stale"
        elif self.videos:
            r_state = "done"
        else:
            r_state = "ready"
        render = {"state": r_state, "job": "job_r1" if r_state == "running" else None,
                  "progress": 0.45 if r_state == "running" else None,
                  "message": "Drawing frames" if r_state == "running" else "",
                  "videos": {v: {"fresh": not self.video_stale, "mtime": 1765700000.0, "size": 4482303,
                                 "duration": 31.2} for v in sorted(self.videos)},
                  "changed": self.changed, "has_beeps": any(s.get("beep") for s in data.get("shots", [])),
                  "duration": 31.2 if self.videos else None}
        pub_state = "ready" if self.videos else "locked"
        rec_lines = [{"id": s["id"], "speaker": s["speaker"], "dialogue": s.get("dialogue", ""),
                      "direction": s.get("direction", ""), "style": plines[s["id"]]["style"],
                      "raw": plines[s["id"]]["raw"], "messages": warnings.get(s["id"], [])} for s in lines]
        S.update(cast={"state": cast_state, "chars": chars},
                 record={"state": rec_state, "recorded": recorded, "total": len(ids),
                         "next_line": missing[0] if missing else None,
                         "next_index": ids.index(missing[0]) + 1 if missing else None, "warnings": warnings,
                         "lines": rec_lines},
                 process=process, render=render,
                 publish={"state": pub_state, **self.publish})
        blockers = []
        if not self.setup_ok:
            blockers.append("Fix setup first")
        if not cast_ok:
            blockers.append("Lock voices first")
        ap = {**self.autopilot, "allowed": not blockers, "blockers": blockers}
        nxt = self.next_step(S, ap, ids, missing)
        act = None
        if proc_state == "running":
            act = self.process_msg or "Converting"
        elif r_state == "running":
            act = "Rendering · drawing frames"
        elif any(c.get("job") for c in chars):
            act = "Making a voice"
        return {"rev": f"{self.scenario}-{len(self.calls)}", "episode": ep, "order": ORDER, "next": nxt,
                "autopilot": ap, "sections": S, "activity": act}

    def no_episode(self) -> dict:
        S = {k: {"state": "locked"} for k in ORDER}
        S["setup"] = {"state": "done" if self.setup_ok else "error", "missing": [] if self.setup_ok else
                      [{"key": "seed-vc-models", "label": "Seed-VC models", "fix": "seedvc-models"}]}
        S["episode"] = {"state": "ready", "id": None, "title": None, "lines": 0, "errors": []}
        nxt = {"section": "setup", "text": "Fix setup: Seed-VC models"} if not self.setup_ok else \
            {"section": "episode", "text": "Create an episode"}
        return {"rev": "none", "episode": None, "order": ORDER, "next": nxt, "sections": S, "activity": None,
                "autopilot": {"on": False, "process": True, "render": True, "allowed": False,
                              "blockers": ["No episode"]}}

    def next_step(self, S: dict, ap: dict, ids: list[str], missing: list[str]) -> dict:
        def st_(k):
            s = S[k]["state"]
            return None if k == "setup" and s == "ok" else s
        target = next((k for k in ORDER if st_(k) in ("ready", "error") or (st_(k) == "stale" and not ap["on"])), None)
        running = next((k for k in ORDER if st_(k) in ("running", "waiting")), None)
        k = target or running or "publish"
        text = {
            "setup": "Fix setup: Seed-VC models missing", "episode": "Add an episode" if not ids else "Fix the episode",
            "cast": "Lock the voices" if all(c["has_voice"] for c in S["cast"]["chars"]) else "Give every speaker a voice",
            "record": f"Record line {ids.index(missing[0]) + 1 if missing else len(ids)} of {len(ids)}",
            "process": "Clean & voice your takes", "render": "Make the video", "publish": "Copy caption and post"}[k]
        if not target and running == "render":
            text = "Video is rendering (~10 s)"
        elif not target and running == "process":
            text = "Voices are being made"
        return {"section": k, "text": text}


# ====================================================================== the FastAPI app
def make_app(fake: Fake) -> FastAPI:
    app = FastAPI(title="Fake Reel Studio API")
    video_path = os.environ.get("FAKE_VIDEO")
    real_avatars = os.environ.get("FAKE_AVATARS") == "1"
    avatar_cache: dict[str, bytes] = {}

    @app.middleware("http")
    async def log_calls(request: Request, call_next):
        fake.calls.append((request.method, request.url.path + (f"?{request.url.query}" if request.url.query else "")))
        return await call_next(request)

    @app.post("/fake/scenario/{name}")
    def scenario(name: str):
        fake.set_scenario(name)
        return {"scenario": name}

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/setup/status")
    def setup_status():
        items = [{"key": "ffmpeg", "label": "ffmpeg", "ok": True, "detail": "/opt/homebrew/bin/ffmpeg", "fix": "brew",
                  "group": "tools"},
                 {"key": "seed-vc-models", "label": "Seed-VC models", "ok": fake.setup_ok,
                  "detail": "seed-vc/checkpoints", "fix": "seedvc-models", "group": "models"}]
        return {"ready": fake.setup_ok, "items": items, "voices": []}

    @app.post("/api/setup/fix/{step}")
    def setup_fix(step: str):
        j = {"id": f"job_setup_{step}", "kind": "setup", "status": "running", "progress": 0.3,
             "title": "Download Seed-VC models", "message": "Downloading 1.2 GB", "params": {"key": step}}
        fake.setup_jobs.append(j)
        return j

    @app.get("/api/jobs")
    def jobs(kind: str | None = None, active: bool = False, limit: int = 30, episode: str | None = None):
        out = []
        if kind in (None, "setup"):
            out += fake.setup_jobs
        if kind in (None, "voice"):
            out += fake.voice_jobs
        return out[:limit]

    @app.get("/api/jobs/{jid}")
    def job(jid: str, tail: int = 40):
        return {"id": jid, "status": "running", "log_tail": "downloading...\n"}

    @app.get("/api/speakers")
    def speakers():
        return {"speakers": ["Hindi (Male)", "Hindi (Female)", "English (Male)", "English (Female)"],
                "default_text": {"hindi": "Arre yaar, ab kya hoga?", "english": "Hello there."}}

    @app.get("/api/presets")
    def presets():
        return ["comedy", "horror", "motivational"]

    @app.get("/api/options")
    def options():
        return {"genres": ["comedy", "horror"]}

    @app.get("/api/vc/engines")
    def engines():
        return [{"id": "seedvc_v1", "label": "Seed-VC v1", "installed": True},
                {"id": "seedvc_v1_indic", "label": "Seed-VC v1 · Indic", "installed": False},
                {"id": "seedvc_v2", "label": "Seed-VC v2", "installed": True}]

    # ---------------------------------------------------------------- studio state
    @app.get("/api/studio/state")
    def get_state():
        return fake.last_state

    @app.put("/api/studio/state")
    def put_state(body: dict = Body(...)):
        fake.last_state.update(body)
        return fake.last_state

    # ---------------------------------------------------------------- episodes
    @app.get("/api/episodes")
    def episodes():
        out = []
        for eid, d in fake.episodes.items():
            ids = fake.line_ids(eid)
            out.append({"id": eid, "title": d.get("title"), "genre": d.get("genre"), "series": d.get("series"),
                        "part": d.get("part"), "lines": len(ids), "ok": True})
        return out

    @app.get("/api/episodes/{ep}")
    def get_episode(ep: str):
        d = fake.episode(ep)
        return {"episode": d, "errors": fake.ep_errors, "line_ids": fake.line_ids(ep)}

    @app.put("/api/episodes/{ep}")
    def put_episode(ep: str, data: dict = Body(...), renumber: bool = False):
        fake.episode(ep)
        fake.episodes[ep] = {**data, "id": ep}
        mapping = _renumber(ep) if renumber else {}
        return {"id": ep, "warnings": [], "episode": fake.episodes[ep], "renamed": mapping}

    @app.delete("/api/episodes/{ep}")
    def delete_episode(ep: str):
        fake.episode(ep)
        fake.episodes.pop(ep)
        return {"deleted": ep}

    def _renumber(ep: str) -> dict:
        d = fake.episode(ep)
        mapping = {}
        for i, s in enumerate(d.get("shots", []), 1):
            new = f"{i:02d}_{s['speaker']}" if s.get("speaker") else f"{i:02d}_" + re.sub(r"^\d+_", "", s["id"])
            if new != s["id"]:
                mapping[s["id"]] = new
                s["id"] = new
        return mapping

    @app.post("/api/episodes/{ep}/renumber")
    def renumber(ep: str):
        return {"renamed": _renumber(ep), "warnings": []}

    @app.post("/api/episodes/import")
    async def import_script(file: UploadFile = File(...), new_id: str = Form(""), overwrite: bool = Form(False)):
        text = (await file.read()).decode()
        eid = new_id or Path(file.filename).stem
        if eid in fake.episodes and not overwrite:
            return JSONResponse({"detail": f"Episode '{eid}' already exists", "errors": []}, status_code=422)
        shots = []
        for row in text.splitlines():
            if not row.strip():
                continue
            parts = row.split("|")
            sid = parts[0].strip()
            shots.append({"id": sid, "speaker": sid.split("_", 1)[1], "dialogue": parts[1] if len(parts) > 1 else "",
                          "direction": parts[2] if len(parts) > 2 else "", "type": "close-up"})
        chars = list(dict.fromkeys(s["speaker"] for s in shots))
        fake.episodes[eid] = {"format": 1, "id": eid, "title": eid, "genre": "comedy", "characters": chars,
                              "shots": shots}
        fake.last_import = text  # type: ignore[attr-defined]
        return {"id": eid, "warnings": []}

    @app.post("/api/episodes/import-pack")
    async def import_pack(file: UploadFile = File(...), dry_run: bool = Form(False), overwrite: bool = Form(False),
                          overwrite_characters: bool = Form(False), new_id: str = Form("")):
        await file.read()
        rep = {"id": "pack_ep", "characters": ["bunty"], "audio": ["01_bunty"], "media": [], "warnings": [],
               "dry_run": dry_run}
        if not dry_run:
            d = copy.deepcopy(fake.base_episode)
            d["id"] = "pack_ep"
            fake.episodes["pack_ep"] = d
        return rep

    # ---------------------------------------------------------------- pipeline + autopilot
    @app.get("/api/pipeline")
    def pipeline_none(lite: int = 0):
        return fake.no_episode()

    @app.post("/api/episodes/{ep}/voices/lock")
    def lock_episode(ep: str, body: dict | None = Body(None)):
        locked = []
        for cid in dict.fromkeys(s["speaker"] for s in fake.spoken(ep)):
            if fake.chars.get(cid, {}).get("has_voice"):
                fake.chars[cid]["locked"] = True
                locked.append(cid)
        if (body or {}).get("autopilot", True) and fake.pipeline(ep)["autopilot"]["allowed"]:
            fake.autopilot["on"] = True
        return {"locked": locked, "missing": [], "autopilot": fake.autopilot}

    @app.get("/api/episodes/{ep}/pipeline")
    def pipeline(ep: str, lite: int = 0):
        P = fake.pipeline(ep)
        if lite:
            for k in ("process",):
                P["sections"][k] = {kk: vv for kk, vv in P["sections"][k].items()}
        return P

    @app.put("/api/episodes/{ep}/autopilot")
    def autopilot(ep: str, body: dict = Body(...)):
        P = fake.pipeline(ep)
        if body.get("on") and not P["autopilot"]["allowed"]:
            return JSONResponse({"detail": P["autopilot"]["blockers"][0], "blockers": P["autopilot"]["blockers"]},
                                status_code=409)
        for k in ("on", "process", "render"):
            if k in body:
                fake.autopilot[k] = bool(body[k])
        return fake.autopilot

    @app.post("/api/episodes/{ep}/pipeline/run")
    def run(ep: str, body: dict = Body(...)):
        if body.get("stage") == "process":
            fake.process_mode = "running"
            fake.process_msg = "Cleaning"
        elif body.get("stage") == "render":
            fake.render_mode = "running"
        return {"ok": True, "stage": body.get("stage")}

    @app.post("/api/episodes/{ep}/pipeline/stop")
    def stop(ep: str, body: dict | None = Body(None)):
        stage = (body or {}).get("stage")
        if stage in (None, "process") and fake.process_mode in ("running", "waiting"):
            fake.process_mode = "paused"
        if stage in (None, "render") and fake.render_mode in ("running", "waiting"):
            fake.render_mode = "paused"
        return {"ok": True}

    @app.post("/api/episodes/{ep}/pipeline/retry")
    @app.post("/api/episodes/{ep}/pipeline/resume")
    def retry(ep: str, body: dict | None = Body(None)):
        if fake.render_mode == "paused" and (body or {}).get("stage") in (None, "render"):
            fake.render_mode = "running"
        if fake.process_mode in ("paused", "error"):
            fake.process_mode = "running"
        return {"ok": True}

    # ---------------------------------------------------------------- recordings
    @app.post("/api/episodes/{ep}/recordings/{lid}")
    async def upload_recording(ep: str, lid: str, file: UploadFile = File(...)):
        blob = await file.read()
        if lid not in fake.line_ids(ep):
            raise HTTPException(404, f"No line {lid}")
        loud = b"LOUD" in blob
        fake.raw[lid] = "warn" if loud else "ok"
        warnings = ["clipping"] if loud else []
        return {"line_id": lid, "warnings": warnings, "messages": ["Too loud (clipping)"] if loud else [],
                "duration": 1.2, "peak": 0.5}

    @app.post("/api/episodes/{ep}/recordings/{lid}/keep")
    def keep(ep: str, lid: str):
        fake.raw[lid] = "accepted"
        return {"ok": True}

    @app.post("/api/episodes/{ep}/recordings/{lid}/undo")
    def undo(ep: str, lid: str):
        fake.raw[lid] = "missing"
        return {"ok": True}

    @app.post("/api/episodes/{ep}/recordings-zip")
    async def rec_zip(ep: str, file: UploadFile = File(...)):
        await file.read()
        return {"saved": [], "unmatched": [], "errors": {}, "missing": []}

    @app.get("/api/episodes/{ep}/audio/{kind}/{lid}")
    def audio(ep: str, kind: str, lid: str):
        return Response(sine_wav(freq={"raw": 220, "clean": 330, "converted": 440}.get(kind, 220)),
                        media_type="audio/wav")

    @app.get("/api/episodes/{ep}/video/{variant}")
    def video(ep: str, variant: str, download: bool = False):
        if variant not in fake.videos or not video_path or not Path(video_path).exists():
            raise HTTPException(404, "Not rendered yet")
        return FileResponse(video_path, media_type="video/mp4", filename=f"{ep}_{variant}.mp4" if download else None)

    # ---------------------------------------------------------------- beep + publish
    @app.get("/api/episodes/{ep}/beep/{lid}")
    def get_beep(ep: str, lid: str):
        shot = next(s for s in fake.episode(ep)["shots"] if s["id"] == lid)
        words = [{"index": i, "word": w, "clean": re.sub(r"[^\w']", "", w), "start": i * 0.3, "end": i * 0.3 + 0.3}
                 for i, w in enumerate(shot.get("dialogue", "").split())]
        return {"line_id": lid, "dialogue": shot.get("dialogue"), "beep": shot.get("beep") or [], "words": words,
                "audio": "converted", "estimated_from_audio": True}

    @app.put("/api/episodes/{ep}/beep/{lid}")
    def put_beep(ep: str, lid: str, beep: list[dict] = Body(..., embed=True)):
        shot = next(s for s in fake.episode(ep)["shots"] if s["id"] == lid)
        shot["beep"] = beep
        return {"beep": beep, "warnings": []}

    @app.get("/api/episodes/{ep}/publish")
    def get_publish(ep: str):
        return {**fake.publish, "saved": True}

    @app.put("/api/episodes/{ep}/publish")
    def put_publish(ep: str, body: dict = Body(...)):
        fake.publish = {"caption": body.get("caption", ""), "hashtags": body.get("hashtags", "")}
        return fake.publish

    @app.delete("/api/episodes/{ep}/publish")
    def reset_publish(ep: str):
        fake.publish = {"caption": "Suggested caption", "hashtags": "#comedy"}
        return fake.publish

    # ---------------------------------------------------------------- characters + voices
    @app.get("/api/characters")
    def characters():
        return [{"id": cid, "name": c["name"], "voice": {"exists": c["has_voice"], "locked": c["locked"]}}
                for cid, c in fake.chars.items()]

    @app.get("/api/characters/{cid}/preview.png")
    def preview(cid: str, mood: str = "idle"):
        if real_avatars:
            if cid not in avatar_cache:
                avatar_cache[cid] = _real_avatar(cid)
            if avatar_cache[cid]:
                return Response(avatar_cache[cid], media_type="image/png")
        return Response(tiny_png(), media_type="image/png")

    @app.get("/api/characters/{cid}/voice")
    def voice_meta(cid: str):
        c = fake.chars.get(cid) or {"has_voice": False, "locked": False, "styles": {}, "engine": "seedvc_v1"}
        return {"exists": c["has_voice"], "locked": c["locked"], "engine": c["engine"],
                "engine_opts": {"steps": 30, "cfg": 0.7}, "speaker": "Hindi (Male)", "mtime": c.get("mtime"),
                "styles": {"normal": {"exists": c["has_voice"], "mtime": c.get("mtime")},
                           **{k: {"exists": bool(v), "mtime": 2 if v else None} for k, v in c["styles"].items()}}}

    @app.get("/api/characters/{cid}/voice.wav")
    def voice_wav(cid: str, style: str = "normal"):
        return Response(sine_wav(freq=180), media_type="audio/wav")

    @app.post("/api/characters/{cid}/voice/lock")
    def lock(cid: str, locked: bool = Body(..., embed=True)):
        fake.chars[cid]["locked"] = bool(locked)
        if not locked:
            fake.autopilot["on"] = False
        return {"locked": locked}

    @app.post("/api/characters/{cid}/voice/generate")
    def generate(cid: str, body: dict = Body(...)):
        if fake.chars[cid]["locked"]:
            raise HTTPException(409, "This voice is locked")
        j = {"id": f"job_v_{cid}", "kind": "voice", "status": "running", "progress": 0.2,
             "params": {"key": cid, "cid": cid, "style": body.get("style", "normal")}}
        fake.voice_jobs.append(j)
        fake.last_generate = body  # type: ignore[attr-defined]
        return j

    @app.post("/api/characters/{cid}/voice/upload")
    async def upload(cid: str, style: str = "normal", file: UploadFile = File(...), permission: bool = Form(False)):
        await file.read()
        if style == "normal":
            fake.chars[cid]["has_voice"] = True
        else:
            fake.chars[cid]["styles"][style] = True
        return {"ok": True, "style": style}

    @app.post("/api/characters/{cid}/voice/whisperize")
    def whisperize(cid: str):
        fake.chars[cid]["styles"]["whisper"] = True
        return {"ok": True, "style": "whisper"}

    @app.put("/api/characters/{cid}/voice/engine")
    def engine(cid: str, body: dict = Body(...)):
        if fake.chars[cid]["locked"]:
            raise HTTPException(409, "Unlock the voice first")
        fake.chars[cid]["engine"] = body.get("engine")
        return {"engine": body.get("engine"), "opts": body.get("opts")}

    return app


def _real_avatar(cid: str) -> bytes:
    """Draw the character with the real engine (read-only use of characters/<cid>.yaml)."""
    try:
        import sys
        import tempfile
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from engine import characters as ch
        data = yaml.safe_load((ROOT / "characters" / f"{cid}.yaml").read_text())
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "a.png"
            ch.render_character_png(data, out, mood="idle")
            return out.read_bytes()
    except Exception:  # noqa: BLE001
        return b""


def _load_episode_env() -> dict | None:
    p = os.environ.get("FAKE_EPISODE")
    if not p:
        return None
    path = Path(p) if Path(p).is_absolute() else ROOT / p
    try:
        d = yaml.safe_load(path.read_text())
        if not isinstance(d, dict) or not d.get("shots"):
            return None
        for s in d["shots"]:
            if not s.get("speaker") and s.get("dialogue") and re.match(r"^\d{2,3}_[a-z0-9_]+$", s.get("id", "")):
                s["speaker"] = s["id"].split("_", 1)[1]
        return d
    except Exception:  # noqa: BLE001
        return None


FAKE = Fake(os.environ.get("FAKE_SCENARIO", "record"), _load_episode_env())
app = make_app(FAKE)
