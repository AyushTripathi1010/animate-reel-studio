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
NAMES = {"bunty": "Bunty", "pappu": "Pappu", "sir": "Sharma Sir", "principal": "Principal", "riya": "Riya"}
LIBRARY = [
    {"id": "abhay_young", "name": "Abhay · young", "gender": "male", "age": "young", "style": "casual", "persona": "abhay"},
    {"id": "abhay_young_polished", "name": "Abhay · polished", "gender": "male", "age": "young", "style": "casual",
     "persona": "abhay"},
    {"id": "shaunak_young", "name": "Shaunak · young", "gender": "male", "age": "young", "style": "casual",
     "persona": "shaunak"},
    {"id": "siddhant_anchor_polished", "name": "Siddhant · anchor", "gender": "male", "age": "adult",
     "style": "professional", "persona": "siddhant"},
    {"id": "vasant_sage_calm", "name": "Vasant · calm sage", "gender": "male", "age": "mature", "style": "sage",
     "persona": "vasant"},
    {"id": "nivedita_young", "name": "Nivedita · young", "gender": "female", "age": "young", "style": "casual",
     "persona": "nivedita"}]
VOICE_OF = {"bunty": "abhay_young", "pappu": "shaunak_young", "sir": "siddhant_anchor_polished",
            "principal": "vasant_sage_calm"}
ROSTER = {"bunty": {"role": "Student", "tags": ["school_comedy", "office_friends"]},
          "pappu": {"role": "Student", "tags": ["school_comedy", "office_friends"]},
          "sir": {"role": "Teacher", "tags": ["school_comedy"]},
          "principal": {"role": "Principal", "tags": ["school_comedy"]},
          "riya": {"role": "Student", "tags": ["school_comedy", "office_friends"]}}
DOMAINS = [{"id": "chanakya_motivation", "label": "Chanakya", "genre": "motivational", "languages": ["hindi", "english"],
            "brief": True},
           {"id": "horror", "label": "Horror", "genre": "horror", "languages": ["hinglish"], "brief": True},
           {"id": "office_friends", "label": "Office friends", "genre": "comedy", "languages": ["hinglish"],
            "brief": True},
           {"id": "school_comedy", "label": "School comedy", "genre": "comedy", "languages": ["hinglish"],
            "brief": True}]
DOMAIN_LABEL = {d["id"]: d["label"] for d in DOMAINS}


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
        self.missing_sounds: list[dict] = []   # deleted sounds the reel still uses (pipeline sections.episode)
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
        self.watched = False
        self.checklist_runs = 0
        self.changed: list[str] = []
        self.publish = {"caption": "College Comedy - Part 1: Class Group Disaster\n\nFollow for the next part!",
                        "hashtags": "#comedy #hindicomedy #collegelife #animation #reels #funny #desi"}
        self.voice_jobs: list[dict] = []
        self.last_state = {"last_episode": self.ep}
        self.voice_of = {c: VOICE_OF.get(c) for c in self.chars}
        self.voice_of["riya"] = None
        self.chars.setdefault("riya", {"name": "Riya", "has_voice": False, "locked": False, "styles": {},
                                       "engine": "seedvc_v1", "mtime": None})
        self.starred = ["abhay_young", "shaunak_young", "siddhant_anchor_polished", "vasant_sage_calm",
                        "nivedita_young"]
        self.roster = copy.deepcopy(ROSTER)
        self.reels = {eid: {"domain": "school_comedy", "extras": [], "notes": "", "mtime": 1765700000.0}
                      for eid in self.episodes}
        self.converted = {}   # {(ep, cid): n} converted lines (the voice confirm lists them)
        self.posted: list[tuple[str, dict]] = []
        ids = self.line_ids()
        if name in ("setup", "voices", "cast"):
            self.autopilot["on"] = False
            if name == "cast":   # one unlocked speaker on a voice that is taken, plus an extra
                for c in ("sir", "principal"):
                    if c in self.chars:
                        self.chars[c]["locked"] = False
                self.reels[ep["id"]]["extras"] = ["riya"]
                self.converted[(ep["id"], "sir")] = 2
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

    # ------------------------------------------------------------------ cast helpers (CAST_SPEC 2.8, 5)
    def reel_cast(self, ep: str) -> list[dict]:
        lines = self.spoken(ep)
        rows = [{"id": c, "source": "speaks", "speaks": True, "lines": sum(1 for s in lines if s["speaker"] == c)}
                for c in dict.fromkeys(s["speaker"] for s in lines)]
        for c in (self.reels.get(ep) or {}).get("extras") or []:
            if all(r["id"] != c for r in rows):
                rows.append({"id": c, "source": "added", "speaks": False, "lines": 0})
        return rows

    def reels_using(self, cid: str) -> list[str]:
        return [e for e in self.episodes if any(r["id"] == cid for r in self.reel_cast(e))]

    def status(self, cid: str, lid: str) -> dict:
        persona = next((v["persona"] for v in LIBRARY if v["id"] == lid), None)
        blocked, same = [], []
        for e in self.reels_using(cid):
            for r in self.reel_cast(e):
                d = r["id"]
                if d == cid:
                    continue
                hit = {"id": d, "name": NAMES.get(d, d.title()), "reel": e, "reel_title": self.episodes[e].get("title")}
                theirs = self.voice_of.get(d)
                if theirs == lid:
                    blocked.append(hit)
                elif theirs and persona and next((v["persona"] for v in LIBRARY if v["id"] == theirs), None) == persona:
                    same.append(hit)
        return {"blocked_by": blocked, "same_persona_as": same, "also_voice_of": [],
                "current": self.voice_of.get(cid) == lid}

    def usage(self, cid: str) -> list[dict]:
        ap = getattr(self, "ap_other", {})
        return [{"id": e, "title": self.episodes[e].get("title"), "converted": self.converted.get((e, cid), 0),
                 "autopilot": bool(ap.get(e, False))}
                for e in self.reels_using(cid)]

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
        dom = (self.reels.get(ep) or {}).get("domain")
        S["episode"] = {"state": ep_state, "id": ep, "title": data.get("title"), "lines": len(ids),
                        "genre": data.get("genre"), "errors": self.ep_errors, "domain": dom,
                        "missing_sounds": self.missing_sounds,
                        "domain_label": DOMAIN_LABEL.get(dom), "brief": dom, "has_notes": False}
        rows = {r["id"]: r for r in self.reel_cast(ep)}
        chars = []
        for cid in rows:
            c = self.chars.setdefault(cid, {"name": NAMES.get(cid, cid.title()), "has_voice": False, "locked": False,
                                            "styles": {}, "engine": "seedvc_v1", "mtime": None})
            needs = sorted({s.get("style") or infer_style(s.get("direction", "")) for s in lines if s["speaker"] == cid},
                           key=["normal", "whisper", "loud"].index)
            job = next((j["id"] for j in self.voice_jobs if (j.get("params") or {}).get("cid") == cid), None)
            chars.append({"id": cid, "name": c["name"], "has_voice": c["has_voice"], "locked": c["locked"],
                          "engine": c["engine"], "engine_label": {"seedvc_v1": "Seed-VC v1", "seedvc_v2": "Seed-VC v2"}
                          .get(c["engine"], c["engine"]), "engine_installed": True, "job": job,
                          "mtime": c.get("mtime"), "needs": needs, "source": rows[cid]["source"],
                          "speaks": rows[cid]["speaks"], "lines": rows[cid]["lines"],
                          "role": self.roster.get(cid, {}).get("role"), "tags": self.roster.get(cid, {}).get("tags", []),
                          "voice": {"key": f"lib:{self.voice_of[cid]}" if self.voice_of.get(cid) else None,
                                    "library_id": self.voice_of.get(cid),
                                    "name": next((v["name"] for v in LIBRARY if v["id"] == self.voice_of.get(cid)),
                                                 None),
                                    "persona": None, "in_library": bool(self.voice_of.get(cid)),
                                    "starred": self.voice_of.get(cid) in self.starred},
                          "conflict": None,
                          "styles": {k: {"exists": bool(v), "mtime": (c.get("mtime") or 2) if v else None}
                                     for k, v in {"normal": c["has_voice"], "whisper": False, "loud": False,
                                                  **c.get("styles", {})}.items()}})
        sp = [c for c in chars if c["speaks"]]
        cast_ok = bool(sp) and all(c["has_voice"] and c["locked"] for c in sp)
        if ep_state == "ready" and not ids and chars:
            cast_state = "ready"
        elif ep_state != "done":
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
            {"section": "episode", "text": "New reel"}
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
            "setup": "Fix setup: Seed-VC models missing", "episode": "Paste a script" if not ids else "Fix the episode",
            "cast": "Lock all voices" if all(c["has_voice"] for c in S["cast"]["chars"] if c["speaks"])
            else "Give every speaker a voice",
            "record": f"Record line {ids.index(missing[0]) + 1 if missing else len(ids)} of {len(ids)}",
            "process": "Clean & voice your takes", "render": "Make video", "publish": "Copy caption and post"}[k]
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
        return {"ok": True, "api_version": fake.api_version if hasattr(fake, "api_version") else 5}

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
            dom = (fake.reels.get(eid) or {}).get("domain")
            out.append({"id": eid, "title": d.get("title"), "genre": d.get("genre"), "series": d.get("series"),
                        "part": d.get("part"), "lines": len(ids), "ok": True, "domain": dom,
                        "domain_label": DOMAIN_LABEL.get(dom), "mtime": (fake.reels.get(eid) or {}).get("mtime")})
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

    # ---------------------------------------------------------------- direction checklist (S17)
    def _checklist(variant):
        if variant not in fake.videos:
            return {"state": "missing", "variant": None, "report": None}
        st_ = {"frame1": "pass", "shots_differ": "pass", "always_moving": "pass", "eyelines": "pass",
               "world": "warn", "contact": "pass", "emotion": "pass", "punchline": "fail", "ending": "pass",
               "safe_box": "pass", "text_size": "pass", "sound": "pass", "format": "pass",
               "watched": "pass" if fake.watched else "manual"}
        labels = {"frame1": "Frame 1", "shots_differ": "Shots differ", "always_moving": "Always moving",
                  "eyelines": "Eyelines", "world": "World", "contact": "Contact", "emotion": "Emotion",
                  "punchline": "Punchline", "ending": "Ending", "safe_box": "Safe box", "text_size": "Text size",
                  "sound": "Sound", "format": "Format", "watched": "Watched"}
        groups = [{"id": k, "label": labels[k], "title": labels[k] + "?", "status": v, "checks": []}
                  for k, v in st_.items()]
        return {"state": "fresh", "variant": variant,
                "report": {"checklist": groups, "watched": fake.watched, "summary": {"pass": 11, "warn": 1, "fail": 1}}}

    @app.get("/api/episodes/{ep}/checklist")
    def get_checklist(ep: str, variant: str = "uncensored"):
        return _checklist(variant)

    @app.post("/api/episodes/{ep}/checklist")
    def run_checklist(ep: str, body: dict | None = Body(None)):
        fake.checklist_runs += 1
        return _checklist((body or {}).get("variant", "uncensored"))

    @app.put("/api/episodes/{ep}/checklist/watched")
    def put_watched(ep: str, variant: str = Body("uncensored", embed=True), watched: bool = Body(True, embed=True)):
        fake.watched = bool(watched)
        return _checklist(variant)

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

    @app.get("/api/episodes/{ep}/cues")
    def get_cues(ep: str, variant: str = "uncensored"):
        """The cue sheet of a made video (long lines on purpose: the dialog must show them in full)."""
        if fake.scenario not in ("done", "stale"):
            raise HTTPException(404, "Not rendered yet")
        text = ("Sounds to add in the app: demo (uncensored, 0:31). These sounds were copied from other videos, so "
                "they are not inside the video file.\n"
                '01  00:05.2  "Fahh shout (the loud one)"  near Bunty: "Delete kar usko, abhi!"  for 1.4 s  -3 dB\n'
                '02  00:17.8  "Vine boom (copied)"  near Sharma Sir: "Sab sunenge. Pura class group sunega aaj."  '
                'for 0.9 s  0 dB\n')
        return {"cues": [{"t0": 5.2}, {"t0": 17.8}], "credits": [], "cues_text": text, "credits_text": ""}

    @app.get("/api/episodes/{ep}/sfx")
    def get_sfx(ep: str):
        return {"genre": "comedy", "sounds_missing": [], "shots": [
            {"id": "01_bunty", "n": 1, "speaker": "bunty", "dialogue": "Delete kar usko, abhi!", "sfx": [
                {"i": 0, "kind": "name", "sound": None, "name": "boing", "file": None, "label": "Boing",
                 "at": 0.2, "gain_db": 0.0, "bake": "yes", "playable_url": None}]}]}

    # Props & screens library: a few real cards (engine/library_view rows) and the reel's shots
    @app.get("/api/library")
    def library_list():
        import sys as _sys
        if str(ROOT) not in _sys.path:
            _sys.path.insert(0, str(ROOT))
        from engine import library_view
        keep = {("item", "bottle"), ("item", "cap"), ("item", "matka"), ("screen", "incoming-call"),
                ("clip", "drink"), ("clip", "slap")}
        rows = [dict(r, v="fake") for r in library_view.entries() if (r["kind"], r["id"]) in keep]
        return {"entries": rows, "warming": False, "count": len(rows)}

    @app.get("/api/library/{kind}/{eid}/{what}")
    def library_pic(kind: str, eid: str, what: str):
        return Response(tiny_png(), media_type="image/png")

    @app.get("/api/episodes/{ep}/library-shots")
    def library_shots(ep: str):
        if not getattr(fake, "library_v2", False):
            return {"supported": False, "why": "This reel uses the first layout (a blank reel made here): things, "
                    "screens and actions go into reels made from an AI pack. Use the name on the card in your pack.",
                    "shots": []}
        return {"supported": True, "why": "", "shots": [
            {"id": "01_bunty", "n": 1, "speaker": "bunty", "speaker_name": "Bunty",
             "dialogue": "Delete kar usko, abhi!", "cast": [{"id": "bunty", "name": "Bunty"},
                                                         {"id": "pappu", "name": "Pappu"}],
             "location": "office", "surfaces": ["desk"]}]}

    @app.post("/api/episodes/{ep}/shots/{shot_id}/library")
    def library_add(ep: str, shot_id: str, body: dict = Body(...)):
        fake.library_adds = getattr(fake, "library_adds", []) + [(shot_id, body)]
        return {"shot": shot_id, "n": 1, "done": "Bunty holds the bottle", "warnings": []}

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
        lid = fake.voice_of.get(cid)
        if locked and lid and fake.status(cid, lid)["blocked_by"]:
            b = fake.status(cid, lid)["blocked_by"][0]
            raise HTTPException(409, detail={"message": f"Same voice as {b['name']} in {b['reel_title']}. "
                                                        "Pick another first.", "conflict": None})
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

    # ---------------------------------------------------------------- reels, roster, library (CAST_SPEC 4)
    def reel(ep: str) -> dict:
        d = fake.episode(ep)
        r = fake.reels.setdefault(ep, {"domain": None, "extras": [], "notes": "", "mtime": 1.0})
        return {"id": ep, "title": d.get("title"), "genre": d.get("genre"), "language": d.get("language"),
                "domain": r["domain"], "domain_label": DOMAIN_LABEL.get(r["domain"]), "domain_guessed": False,
                "extras": r["extras"], "notes": r["notes"],
                "brief": {"id": r["domain"], "label": DOMAIN_LABEL.get(r["domain"], r["domain"]),
                          "text": f"# {r['domain']} brief"} if r["domain"] else None,   # like the real API
                "precedence": ["reel direction notes", "domain brief", "genre preset", "video-direction skill"],
                "cast": [{**x, "name": NAMES.get(x["id"], x["id"].title())} for x in fake.reel_cast(ep)]}

    @app.post("/api/reels")
    def new_reel(body: dict = Body(...)):
        fake.posted.append(("reels", body))
        base = re.sub(r"[^a-z0-9]+", "_", body["title"].lower()).strip("_") or "reel"
        langs = body.get("languages") or [body.get("language") or "hinglish"]
        ids = [base + ({"hindi": "_hi", "english": "_en"}.get(l, "") if len(langs) > 1 else "") for l in langs]
        for eid, lang in zip(ids, langs):
            if eid in fake.episodes:
                raise HTTPException(409, f"Reel '{eid}' already exists")
            fake.episodes[eid] = {"format": 1, "id": eid, "title": body["title"], "genre": body.get("genre") or "comedy",
                                  "language": lang, "characters": [], "shots": []}
            fake.reels[eid] = {"domain": body.get("domain"), "extras": list(body.get("characters") or []),
                               "notes": body.get("notes") or "", "mtime": 1765800000.0 + len(fake.reels)}
        fake.last_state["last_episode"] = ids[0]
        return {"id": ids[0], "ids": ids, "warnings": []}

    @app.get("/api/reels/{ep}")
    def get_reel(ep: str):
        return reel(ep)

    @app.put("/api/reels/{ep}/meta")
    def put_meta(ep: str, body: dict = Body(...)):
        fake.episode(ep)
        if "domain" in body:
            fake.reels[ep]["domain"] = body["domain"]
        return reel(ep)

    @app.put("/api/reels/{ep}/extras")
    def put_extras(ep: str, body: dict = Body(...)):
        fake.episode(ep)
        r = fake.reels[ep]
        r["extras"] = [c for c in r["extras"] if c not in (body.get("remove") or [])]
        r["extras"] += [c for c in body.get("add") or [] if c not in r["extras"]]
        return {"extras": r["extras"], "cast": reel(ep)["cast"], "warnings": []}

    @app.get("/api/reels/{ep}/direction")
    def get_direction(ep: str):
        return {"notes": reel(ep)["notes"], "domain": fake.reels[ep]["domain"]}

    @app.put("/api/reels/{ep}/direction")
    def put_direction(ep: str, body: dict = Body(...)):
        fake.episode(ep)
        fake.reels[ep]["notes"] = body.get("notes") or ""
        return {"notes": fake.reels[ep]["notes"]}

    @app.get("/api/directions/{domain}")
    def get_brief(domain: str):
        return {"id": domain, "label": DOMAIN_LABEL.get(domain, domain), "text": f"# {domain} brief"}

    @app.post("/api/episodes/{ep}/script")
    async def script(ep: str, file: UploadFile = File(...), replace: bool = Form(False)):
        text = (await file.read()).decode()
        if fake.line_ids(ep) and not replace:
            raise HTTPException(409, "This reel already has lines. Tick Replace lines to replace them.")
        shots = []
        for row in text.splitlines():
            if row.strip():
                parts = row.split("|")
                sid = parts[0].strip()
                shots.append({"id": sid, "speaker": sid.split("_", 1)[1], "dialogue": parts[1] if len(parts) > 1 else "",
                              "direction": parts[2] if len(parts) > 2 else ""})
        fake.episodes[ep]["shots"] = shots
        fake.last_import = text  # type: ignore[attr-defined]
        return {"id": ep, "warnings": [], "lines": len(shots)}

    @app.get("/api/episodes/{ep}/export")
    def export(ep: str, fmt: str = "yaml"):
        return Response(b"PK\x05\x06" + b"\x00" * 18, media_type="application/zip")

    @app.get("/api/roster")
    def get_roster():
        tags = sorted({t for r in fake.roster.values() for t in r.get("tags") or []})
        return {"domains": DOMAINS, "tags": tags, "orphans": [],
                "characters": [{"id": c, "name": NAMES.get(c, c.title()), "kind": "human", "look": "",
                                "role": fake.roster.get(c, {}).get("role"),
                                "tags": fake.roster.get(c, {}).get("tags", []),
                                "voice": {"name": next((v["name"] for v in LIBRARY if v["id"] == fake.voice_of.get(c)),
                                                       None)},
                                "reels": fake.reels_using(c)} for c in fake.chars]}

    @app.put("/api/roster/{cid}")
    def put_roster(cid: str, body: dict = Body(...)):
        e = fake.roster.setdefault(cid, {"role": None, "tags": []})
        if "tags" in body:
            e["tags"] = list(body["tags"] or [])
        if "role" in body:
            e["role"] = body["role"]
        return {"id": cid, **e}

    @app.get("/api/voice-library")
    def voice_library(request: Request):
        q = request.query_params.get("for")
        used = {}
        for c, lid in fake.voice_of.items():
            if lid:
                used.setdefault(lid, []).append(c)
        out = {"voices": [{**v, "starred": v["id"] in fake.starred, "used_by": used.get(v["id"], []),
                           "used_by_names": [NAMES.get(c, c.title()) for c in used.get(v["id"], [])]}
                          for v in LIBRARY],
               "my_voices": list(fake.starred), "missing": []}
        if q:
            out["status"] = {c: {v["id"]: fake.status(c, v["id"]) for v in LIBRARY} for c in q.split(",") if c}
        return out

    @app.put("/api/voice-library/{lid}/star")
    def star(lid: str, body: dict = Body(...)):
        if body.get("starred") and lid not in fake.starred:
            fake.starred.append(lid)
        elif not body.get("starred") and lid in fake.starred:
            fake.starred.remove(lid)
        return {"my_voices": fake.starred, "missing": []}

    @app.get("/api/voice-library/{lid}.wav")
    def lib_wav(lid: str):
        return Response(sine_wav(freq=200), media_type="audio/wav")

    @app.post("/api/characters/{cid}/voice/from-library")
    def from_library(cid: str, body: dict = Body(...)):
        fake.posted.append(("from-library", {"cid": cid, **body}))
        lid = body["library_id"]
        c = fake.chars[cid]
        stt = fake.status(cid, lid)
        aff = [u for u in fake.usage(cid) if u["id"] != body.get("episode") or u["converted"]]
        msg = (f"Already {stt['blocked_by'][0]['name']}'s voice ({stt['blocked_by'][0]['reel_title']})"
               if stt["blocked_by"] else "Locked for all reels. Unlock first." if c["locked"] else None)
        if body.get("dry_run"):
            return {"ok": msg is None, "locked": c["locked"], "conflict": None, "message": msg, "warnings": [],
                    "affected": aff}
        if msg:
            raise HTTPException(409, detail={"message": msg, "conflict": None})
        fake.voice_of[cid] = lid
        c["has_voice"] = True
        return {"ok": True, "affected": aff, "warnings": []}

    @app.get("/api/pack-kit/{name}")
    def pack_kit(name: str):
        text = ("# Reel pack writer\n\nYou turn my script or idea into a reel pack. " + "A long line of the prompt " * 12
                + "\n%% REELPACK BEGIN v3 %%\n...")
        return {"name": name, "file": f"pack_kit/{name}.md", "text": ("SHORT " if name == "short" else "") + text}

    @app.get("/api/characters/{cid}/usage")
    def usage(cid: str):
        return {"locked": fake.chars.get(cid, {}).get("locked", False), "reels": fake.usage(cid)}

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
