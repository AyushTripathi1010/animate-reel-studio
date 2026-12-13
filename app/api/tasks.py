"""Job functions (run on the job worker threads)."""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

from . import engine_bridge as eng
from . import store
from .config import settings
from .jobs import Cancelled, Job, JobError
from .safety import tmpdir


# ------------------------------------------------------------------ voices (svara-env)
def make_voice_job(cid: str, speaker: str, text: str, seed: int | None):
    def run(job: Job):
        py = settings.svara_python
        if not py.exists():
            raise JobError("svara-env is not installed. Open Setup and fix 'Svara voice environment'.")
        out_tmp = tmpdir("voice_") / f"{cid}.wav"
        cmd = [py, settings.workers / "make_voice.py", "--speaker", speaker, "--text", text, "--out", out_tmp]
        if seed is not None:
            cmd += ["--seed", str(seed)]
        errors = []

        def on_line(line: str):
            m = re.match(r"PROGRESS ([\d.]+) (.*)", line)
            if m:
                job.progress(float(m.group(1)) * 0.95, m.group(2))
            elif line.startswith("ERROR "):
                errors.append(line[6:])

        job.progress(0.02, "Starting Svara (about a minute)")
        code = job.run(cmd, cwd=settings.code, on_line=on_line, timeout=900)
        if code != 0 or not out_tmp.exists():
            raise JobError(errors[-1] if errors else f"Voice worker failed (exit {code}). See the log.")
        if store.voice_meta(cid).get("locked"):
            raise JobError("Voice was locked while generating; not replaced.")
        store.backup_voice(cid)
        dest = store.voice_wav(cid)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(out_tmp), dest)
        shutil.rmtree(out_tmp.parent, ignore_errors=True)
        store.save_voice_meta(cid, source="svara", speaker=speaker, text=text, seed=seed,
                              permission_confirmed=False)
        return {"message": f"Voice for {cid} ready", "voice": str(dest.relative_to(settings.root))}
    return run


# ------------------------------------------------------------------ convert (seed-vc)
def plan_convert(ep_id: str, data: dict, lines: list[str] | None, force: bool) -> dict:
    """Decide what to convert. Skips lines whose converted file is newer than raw and voice."""
    todo, skipped, missing_raw, missing_voice = [], [], [], []
    wanted = set(lines) if lines else None
    for shot in store.spoken_shots(data):
        lid = shot["id"]
        if wanted is not None and lid not in wanted:
            continue
        raw = store.raw_path(ep_id, lid)
        voice = store.voice_wav(shot["speaker"])
        dest = store.conv_path(ep_id, lid)
        if not raw.exists():
            missing_raw.append(lid)
            continue
        if not voice.exists():
            missing_voice.append(f"{lid} (voice '{shot['speaker']}')")
            continue
        newest = max(raw.stat().st_mtime, voice.stat().st_mtime)
        if not force and dest.exists() and dest.stat().st_mtime >= newest:
            skipped.append(lid)
            continue
        todo.append({"id": lid, "source": str(raw), "target": str(voice), "dest": str(dest)})
    return {"todo": todo, "skipped": skipped, "missing_raw": missing_raw, "missing_voice": missing_voice}


def convert_job(ep_id: str, items: list[dict], steps: int = 30, per_call: bool = False):
    def run(job: Job):
        py = settings.seedvc_python
        if not py.exists() or not (settings.seedvc_dir / "inference.py").exists():
            raise JobError("Seed-VC is not installed. Open Setup and fix 'Seed-VC'.")
        if not items:
            return {"message": "Nothing to convert: every line is up to date"}
        work = tmpdir("conv_")
        items_file = work / "items.json"
        items_file.write_text(json.dumps(items))
        n = len(items)
        state = {"ok": [], "failed": {}}

        def on_line(line: str):
            if line == "LOADING":
                job.progress(0.02, "Loading Seed-VC models (about 20 s)")
            elif line.startswith("LOADED"):
                job.progress(0.08, "Models loaded")
            elif m := re.match(r"PROGRESS (\d+)/(\d+) (\S+)", line):
                i = int(m.group(1))
                if i < n:
                    job.progress(0.08 + 0.92 * i / n, f"Converting {m.group(3)} ({i + 1}/{n})")
            elif m := re.match(r"OK (\S+)", line):
                state["ok"].append(m.group(1))
            elif m := re.match(r"ITEM_ERROR (\S+) (.*)", line):
                state["failed"][m.group(1)] = m.group(2)

        cmd = [py, settings.workers / "convert_batch.py", items_file, "--diffusion-steps", str(steps)]
        if per_call:
            cmd.append("--per-call")
        code = job.run(cmd, cwd=settings.seedvc_dir, env={"PYTORCH_ENABLE_MPS_FALLBACK": "1"},
                       on_line=on_line, timeout=60 * 60)
        shutil.rmtree(work, ignore_errors=True)
        job.set_result(converted=state["ok"], failed=state["failed"])
        if code == 2 or (not state["ok"] and not state["failed"]):
            raise JobError("Seed-VC could not start. See the log below.")
        if state["failed"]:
            raise JobError(f"{len(state['failed'])} of {n} lines failed: "
                           + "; ".join(f"{k}: {v}" for k, v in state["failed"].items())[:400])
        return {"message": f"Converted {len(state['ok'])} line(s)"}
    return run


# ------------------------------------------------------------------ render (in-process engine)
def render_job(ep_id: str, variants: list[str], audio: str = "converted"):
    def run(job: Job):
        render = eng.get("render")
        data = store.load_episode(ep_id)
        errors = store.validate(data)
        if errors:
            raise JobError("Episode has errors: " + "; ".join(errors[:8]))
        audio_dir = (settings.converted if audio == "converted" else settings.raw) / ep_id
        missing = [i for i in store.line_ids(data) if not (audio_dir / f"{i}.wav").exists()]
        if missing:
            raise JobError(f"Missing {audio} audio for: {', '.join(missing)}")
        settings.videos.mkdir(parents=True, exist_ok=True)
        outputs = {}
        for vi, variant in enumerate(variants):
            out = store.video_path(ep_id, variant)
            part = out.with_name(out.stem + ".part.mp4")
            base, span = vi / len(variants), 1 / len(variants)

            def progress(p, msg="", _v=variant, _b=base, _s=span):
                job.progress(_b + _s * float(p or 0) * 0.99, f"{_v}: {msg}" if msg else _v)

            job.progress(base, f"Rendering {variant} version")
            job.log(f"render {variant} -> {out.name} (audio from {audio_dir})")
            t0 = time.time()
            try:
                info = render.render_episode(data, audio_dir, part, censor=(variant == "clean"),
                                             progress=progress, root=settings.root)
            except Cancelled:
                part.unlink(missing_ok=True)
                raise
            if not part.exists():
                raise JobError("Renderer finished but wrote no video")
            os.replace(part, out)
            job.log(f"{variant} done in {time.time() - t0:.1f}s: {info}")
            outputs[variant] = {"file": out.name, "seconds": round(time.time() - t0, 1),
                                "info": info if isinstance(info, dict) else {}}
        return {"message": f"Video ready ({', '.join(variants)})", "outputs": outputs}
    return run


# ------------------------------------------------------------------ setup fixes
SETUP_STEPS = {
    "brew": "Install Homebrew tools (ffmpeg, git, cairo, ...)",
    "uv": "Install uv",
    "app": "Install app environment",
    "svara": "Install Svara voice environment",
    "svara-model": "Download the Svara model (~6.6 GB)",
    "seedvc": "Install Seed-VC (clone + environment)",
    "seedvc-models": "Download Seed-VC models",
}


def setup_job(step: str):
    def run(job: Job):
        if step not in SETUP_STEPS:
            raise JobError(f"Unknown setup step {step}")
        env = {"PATH": "/opt/homebrew/bin:/usr/local/bin:" + os.path.expanduser("~/.local/bin:")
               + os.environ.get("PATH", ""), "NONINTERACTIVE": "1", "HOMEBREW_NO_AUTO_UPDATE": "1"}
        job.progress(0.05, SETUP_STEPS[step])
        code = job.run(["bash", settings.setup_sh, step], cwd=settings.code, env=env, timeout=3 * 3600)
        if code != 0:
            raise JobError(f"Setup step '{step}' failed (exit {code}). See the log below.")
        return {"message": f"{SETUP_STEPS[step]}: done"}
    return run
