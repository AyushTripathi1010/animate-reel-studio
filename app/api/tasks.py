"""Job functions (run on the job worker threads)."""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

from . import engine_bridge as eng
from . import config, pipeline, records, store, vc_engines, voicefx
from .config import settings
from .jobs import Cancelled, Job, JobError
from .safety import tmpdir


# ------------------------------------------------------------------ voices (svara-env)
def make_voice_job(cid: str, speaker: str, text: str, seed: int | None, style: str = "normal"):
    style = store.check_style(style)

    def run(job: Job):
        py = settings.svara_python
        if not py.exists():
            raise JobError("svara-env is not installed. Open Setup and fix 'Svara voice environment'.")
        work = tmpdir("voice_")
        try:
            out_tmp = work / f"{cid}.wav"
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
            store.backup_voice(cid, style)
            dest = store.voice_wav(cid, style)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(out_tmp), dest)
            store.save_voice_meta(cid, style=style, source="svara", speaker=speaker, text=text, seed=seed,
                                  permission_confirmed=False)
            redo = refresh_derived_styles(cid) if style == "normal" else []
            return {"message": f"Voice for {cid} ready", "voice": str(dest.relative_to(settings.root)),
                    "remade": redo}
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return run


def whisperize_job(cid: str):
    """voices/<cid>.wav -> voices/<cid>__whisper.wav (LPC whisper, workers/whisperize.py in seed-vc/.venv)."""
    def run(job: Job):
        src = store.voice_wav(cid)
        if not src.exists():
            raise JobError("Make the normal voice first.")
        py = settings.seedvc_python
        if not py.exists():
            raise JobError("Seed-VC is not installed. Open Setup and fix 'Seed-VC'.")
        work = tmpdir("whsp_")
        try:
            out = work / "whisper.wav"
            job.progress(0.1, "Making a whisper voice")
            code = job.run([py, settings.workers / "whisperize.py", src, out], cwd=settings.code, timeout=600)
            if code != 0 or not out.exists():
                raise JobError(f"Could not make the whisper voice (exit {code}). See the log.")
            if store.voice_meta(cid).get("locked"):
                raise JobError("Voice was locked while working; not replaced.")
            store.backup_voice(cid, "whisper")
            dest = store.voice_wav(cid, "whisper")
            shutil.move(str(out), dest)
            from . import cast
            store.save_voice_meta(cid, style="whisper", source="whisperize", speaker=None, text=None, seed=None,
                                  permission_confirmed=bool(store.voice_meta(cid).get("permission_confirmed")),
                                  made_for=cast.voice_info(cid)["key"])
            return {"message": f"Whisper voice for {cid} ready"}
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return run


def refresh_derived_styles(cid: str, new_key: str | None = None) -> list[str]:
    """The normal voice was replaced: a style reference made from the old one ("Make whisper from normal")
    no longer sounds like the character. Remove it (a backup is kept; lines of that style fall back to the
    normal voice) and make it again from the new voice. With new_key (a library voice: a new speaker), a style
    reference not recorded as made for that voice (made_for) is removed as well. Returns the styles removed."""
    from .runtime import jobs
    meta = store.voice_meta(cid)
    gone = []
    for style, info in (meta.get("styles") or {}).items():
        if style == "normal" or not isinstance(info, dict):
            continue
        derived = info.get("source") == "whisperize"
        foreign = bool(new_key) and info.get("exists") and info.get("made_for") != new_key
        if derived or foreign:
            if info.get("exists"):
                store.backup_voice(cid, style)
                store.voice_wav(cid, style).unlink(missing_ok=True)
            store.clear_style_meta(cid, style)
            gone.append(style)
    if "whisper" in gone and settings.seedvc_python.exists():
        jobs().submit("whisperize", whisperize_job(cid), queue_name="audio", title=f"Whisper voice for {cid}",
                      params={"key": cid, "cid": cid, "style": "whisper"}, unique=True)
    return gone


def snapshot(work: Path, src: str | Path, name: str, want_sha: str | None) -> Path | None:
    """Copy an input file into the job's folder and check it is still the file the plan was made for.
    The worker reads the copy, so a take re-recorded or re-cleaned meanwhile cannot end up under this plan's
    record. None = missing or changed since planning (the item is dropped; the next pass plans it again)."""
    dst = work / name
    try:
        shutil.copyfile(src, dst)
    except OSError:
        return None
    if want_sha is not None and records.sha1_cached(dst) != want_sha:
        return None
    return dst


# ------------------------------------------------------------------ clean (app-env worker)
def clean_command(items_file: Path) -> list:
    """Command line of the clean worker (tests replace this with a fake)."""
    cmd = [settings.app_python, settings.workers / "clean_audio.py", items_file]
    if settings.iso_bin.exists():
        cmd += ["--iso", settings.iso_bin]
    if settings.svara_python.exists():
        cmd += ["--svara-python", settings.svara_python]
    return cmd


def plan_clean(ep_id: str, data: dict, lines: list[str] | None = None) -> list[dict]:
    """Items for the clean worker, each with its plan-time fingerprint."""
    ctx = pipeline.Ctx(ep_id)
    wanted = set(lines) if lines is not None else None
    items = []
    for shot in store.spoken_shots(data):
        if wanted is not None and shot["id"] not in wanted:
            continue
        ls = pipeline.line_state(ep_id, shot, ctx)
        if not ls["raw_sha1"]:
            continue
        cfg = ls["clean_cfg"]
        items.append({"id": shot["id"], "src": str(store.raw_path(ep_id, shot["id"])),
                      "dest": str(store.clean_path(ep_id, shot["id"])), "cfg": cfg, "style": ls["style"],
                      "fp": {"src_sha1": ls["raw_sha1"], "cfg_hash": pipeline.clean_cfg_hash(cfg),
                             "style": ls["style"], "engine": cfg["engine"], "v": pipeline.CLEAN_VERSION}})
    return items


def clean_queue(items: list[dict]) -> str:
    """DeepFilterNet and MossFormer2 use the GPU (MLX): they share the gpu queue (and its lock) with Seed-VC and
    Svara. So while a reel converts, new takes elsewhere wait to be cleaned."""
    return "gpu" if any(i["cfg"].get("engine") in ("dfn", "mossformer2") for i in items) else "audio"


def clean_job(ep_id: str, items: list[dict]):
    def run(job: Job):
        if not items:
            return {"message": "Nothing to clean", "cleaned": []}
        work = tmpdir("clean_")
        state = {"ok": [], "failed": {}}
        try:
            todo, changed = [], []
            for i in items:
                snap = snapshot(work, i["src"], f"src_{i['id']}.wav", i["fp"]["src_sha1"])
                if snap is None:
                    changed.append(i["id"])
                else:
                    todo.append({**i, "src": str(snap)})
            if changed:
                job.log("changed since planned (next pass):", ", ".join(changed))
                job.set_result(changed=changed)
            if not todo:
                return {"message": "Takes changed: cleaning again", "cleaned": [], "changed": changed}
            n = len(todo)
            by_id = {i["id"]: i for i in todo}
            items_file = work / "items.json"
            items_file.write_text(json.dumps([{k: i[k] for k in ("id", "src", "dest", "cfg")} for i in todo]))

            def on_line(line: str):
                if m := re.match(r"PROGRESS (\d+)/(\d+) (\S+)", line):
                    i = int(m.group(1))
                    if (it := by_id.get(m.group(3))) is not None:
                        pipeline.invalidate(Path(it["dest"]))  # the worker may replace it from now on
                    if i < n:
                        job.progress(i / n, f"Cleaning {m.group(3)} ({i + 1}/{n})")
                elif m := re.match(r"OK (\S+)", line):
                    lid = m.group(1)
                    it = by_id.get(lid)
                    if it and Path(it["dest"]).exists() and not job.cancel_event.is_set():
                        records.write_record(Path(it["dest"]), {**it["fp"], "time": time.time()})
                        state["ok"].append(lid)
                        job.set_result(cleaned=state["ok"])
                elif m := re.match(r"ITEM_ERROR (\S+) (.*)", line):
                    state["failed"][m.group(1)] = m.group(2)

            job.progress(0.01, "Cleaning takes")
            code = job.run(clean_command(items_file), cwd=settings.code, on_line=on_line, timeout=30 * 60)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        job.set_result(cleaned=state["ok"], failed=state["failed"])
        missing = [i["id"] for i in todo if i["id"] not in state["ok"]]
        if missing:
            detail = "; ".join(f"{k}: {v}" for k, v in state["failed"].items())
            raise JobError(f"Could not clean {', '.join(missing)}" + (f" ({detail})" if detail else
                                                                       f" (cleaner exit {code})"))
        return {"message": f"Cleaned {len(state['ok'])} take(s)", "cleaned": state["ok"], "changed": changed}
    return run


# ------------------------------------------------------------------ convert (seed-vc)
def plan_convert(ep_id: str, data: dict, lines: list[str] | None, force: bool,
                 only_usable: bool = False) -> dict:
    """Decide what to convert. A line is skipped when its converted audio is fresh (fingerprint record).
    The source is the cleaned take when that is fresh, else the raw take. Each item carries the plan-time
    fingerprint that is written as its record when the worker reports OK."""
    todo, skipped, missing_raw, missing_voice, waiting = [], [], [], [], []
    wanted = set(lines) if lines else None
    ctx = pipeline.Ctx(ep_id)
    for shot in store.spoken_shots(data):
        lid = shot["id"]
        if wanted is not None and lid not in wanted:
            continue
        ls = pipeline.line_state(ep_id, shot, ctx)
        if ls["raw"] == "missing":
            missing_raw.append(lid)
            continue
        if not ls["has_voice"]:
            missing_voice.append(f"{lid} (voice '{shot['speaker']}')")
            continue
        if only_usable and (ls["raw"] not in pipeline.USABLE or ls["clean"] != "fresh"):
            waiting.append(lid)
            continue
        if not force and ls["voice"] == "fresh":
            skipped.append(lid)
            continue
        exp = ls["conv_exp"]
        src = store.clean_path(ep_id, lid) if exp["src_kind"] == "clean" else store.raw_path(ep_id, lid)
        vm = ctx.voice(shot["speaker"])
        item = {"id": lid, "source": str(src), "target": ls["voice_path"], "dest": str(store.conv_path(ep_id, lid)),
                "engine": exp["engine"], "opts": vm.get("engine_opts") or {}, "speaker": shot["speaker"],
                "fp": exp, "fp_hash": ls["conv_fp"], "fx": vm.get("fx") if exp.get("fx_hash") else None}
        if not force:  # only the line effect changed: re-apply it to the Seed-VC output, no Seed-VC run
            dry = dry_source(ep_id, lid, exp)
            if dry:
                item["dry_src"], item["dry_sha"] = str(dry), records.sha1_cached(dry)
        todo.append(item)
    return {"todo": todo, "skipped": skipped, "missing_raw": missing_raw, "missing_voice": missing_voice,
            "waiting": waiting}


def dry_source(ep_id: str, lid: str, exp: dict) -> Path | None:
    """Seed-VC output (no effect) that matches the line's fingerprint now: the converted file itself when it was
    made without an effect (it is always the newest Seed-VC take, e.g. after a forced redo with no effect), else
    the kept .dry copy."""
    for p in (store.conv_path(ep_id, lid), store.conv_dry_path(ep_id, lid)):
        if p.exists() and pipeline.dry_matches(records.read_record(p), exp):
            return p
    return None


def base_fp(fp: dict) -> dict:
    return {k: v for k, v in fp.items() if k != "fx_hash"}


def finish_line(ep_id: str, it: dict, dry: Path, keep_dry: bool = True) -> None:
    """Seed-VC output `dry` -> the converted line: keep a .dry copy (so an effect change skips Seed-VC), apply the
    character's effect (or copy), then write the line's record."""
    dest = Path(it["dest"])
    if keep_dry and it.get("fx"):
        dp = store.conv_dry_path(ep_id, it["id"])
        dp.parent.mkdir(parents=True, exist_ok=True)
        tmp = dp.with_name(dp.stem + ".part.wav")
        shutil.copyfile(dry, tmp)
        os.replace(tmp, dp)
        records.write_record(dp, {**base_fp(it["fp"]), "time": time.time()})
    pipeline.invalidate(dest)
    part = dest.with_name(dest.stem + ".part.wav")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        if it.get("fx"):
            voicefx.apply(dry, part, it["fx"])
        else:
            shutil.copyfile(dry, part)
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)
    records.write_record(dest, {**it["fp"], "time": time.time()})


def convert_job(ep_id: str, items: list[dict], steps: int | None = None, per_call: bool = False):
    """One job for the episode; items are grouped by engine + options (models loaded once per group).
    Items with `dry_src` only need their line effect re-applied (no Seed-VC); items with `fx` get Seed-VC output
    in the job folder, then finish_line()."""
    def run(job: Job):
        if not items:
            return {"message": "Nothing to convert: every line is up to date", "converted": []}
        fx_only = [it for it in items if it.get("dry_src")]
        vc_items = [it for it in items if not it.get("dry_src")]
        groups: dict[tuple, list[dict]] = {}
        for it in vc_items:
            opts = dict(it.get("opts") or {})
            if steps is not None:
                opts["steps"] = steps
            groups.setdefault((it.get("engine") or vc_engines.DEFAULT, json.dumps(opts, sort_keys=True)), []).append(it)
        for (engine, _o) in groups:
            if not vc_engines.installed(engine):
                label = vc_engines.ENGINES.get(engine, {}).get("label", engine)
                if engine == vc_engines.DEFAULT:
                    raise JobError("Seed-VC is not installed. Open Setup and fix 'Seed-VC'.")
                raise JobError(f"{label} is not installed. Choose another engine for this voice.")
        state = {"ok": [], "failed": {}, "done": 0}
        work = tmpdir("conv_")
        codes = []
        changed: list[str] = []
        try:
            # snapshot every source + reference: the worker converts exactly what the record will name
            refs: dict[str, Path | None] = {}
            snapped: dict[str, dict] = {}
            for i, it in enumerate(fx_only):  # effect only: fast, on the CPU
                job.check_cancel()
                job.progress(i / len(items), f"Voice effect {it['id']} ({i + 1}/{len(fx_only)})")
                dry = snapshot(work, it["dry_src"], f"dry_{it['id']}.wav", it.get("dry_sha"))
                if dry is None:
                    changed.append(it["id"])
                    continue
                try:
                    finish_line(ep_id, it, dry, keep_dry=Path(it["dry_src"]) != store.conv_dry_path(ep_id, it["id"]))
                    state["ok"].append(it["id"])
                    job.set_result(converted=state["ok"])
                except Exception as e:  # noqa: BLE001
                    state["failed"][it["id"]] = f"voice effect: {e}"
            state["done"] = sum(1 for it in fx_only if it["id"] not in changed)
            for it in vc_items:
                src = snapshot(work, it["source"], f"src_{it['id']}.wav", it["fp"].get("src_sha1"))
                tkey = str(it["target"])
                if tkey not in refs:
                    refs[tkey] = snapshot(work, it["target"], f"ref{len(refs)}_{Path(tkey).name}", None)
                ref = refs[tkey]
                if src is None or ref is None or records.sha1_cached(ref) != it["fp"].get("voice_sha1"):
                    changed.append(it["id"])
                else:
                    snapped[it["id"]] = {**it, "source": str(src), "target": str(ref),
                                         # with an effect, Seed-VC writes into the job folder first
                                         "out": str(work / f"vc_{it['id']}.wav") if it.get("fx") else it["dest"]}
            if changed:
                job.log("changed since planned (next pass):", ", ".join(changed))
                job.set_result(changed=changed)
            groups = {k: [snapped[i["id"]] for i in g if i["id"] in snapped] for k, g in groups.items()}
            groups = {k: g for k, g in groups.items() if g}
            n = sum(len(g) for g in groups.values()) + state["done"]
            by_id = snapped
            for gi, ((engine, okey), group) in enumerate(groups.items()):
                opts = json.loads(okey)
                items_file = work / f"items_{gi}.json"
                items_file.write_text(json.dumps([{"id": i["id"], "source": i["source"], "target": i["target"],
                                                   "dest": i["out"]} for i in group]))
                base = state["done"]
                gn = len(group)

                def on_line(line: str, base=base, gn=gn, engine=engine, opts=opts):
                    if line == "LOADING":
                        job.progress((base + 0.1) / n, "Loading the voice models (about 20 s)")
                    elif line.startswith("LOADED"):
                        job.progress((base + 0.3) / n, "Models loaded")
                    elif m := re.match(r"PROGRESS (\d+)/(\d+) (\S+)", line):
                        i = int(m.group(1))
                        if (it := by_id.get(m.group(3))) is not None:
                            pipeline.invalidate(Path(it["dest"]))  # the worker may replace it from now on
                            # a new Seed-VC take replaces the kept dry one (finish_line writes it again)
                            pipeline.invalidate(store.conv_dry_path(ep_id, it["id"]))
                        if i < gn:
                            job.progress((base + i + 0.3) / n, f"Converting {m.group(3)} ({base + i + 1}/{n})")
                    elif m := re.match(r"OK (\S+)", line):
                        lid = m.group(1)
                        it = by_id.get(lid)
                        if it and Path(it["out"]).exists() and not job.cancel_event.is_set():
                            fp = dict(it["fp"])
                            if steps is not None:
                                fp["opts_hash"] = vc_engines.opts_hash(engine, opts)
                            try:
                                if it["out"] != it["dest"]:
                                    finish_line(ep_id, {**it, "fp": fp}, Path(it["out"]))
                                else:
                                    records.write_record(Path(it["dest"]), {**fp, "time": time.time()})
                            except Exception as e:  # noqa: BLE001
                                state["failed"][lid] = f"voice effect: {e}"
                                return
                            state["ok"].append(lid)
                            job.set_result(converted=state["ok"])
                    elif m := re.match(r"ITEM_ERROR (\S+) (.*)", line):
                        state["failed"][m.group(1)] = m.group(2)

                cmd, cwd, env = vc_engines.command(engine, items_file, opts)
                if per_call:
                    cmd = [*cmd, "--per-call"]
                codes.append(job.run(cmd, cwd=cwd, env=env, on_line=on_line, timeout=60 * 60))
                state["done"] += gn
        finally:
            shutil.rmtree(work, ignore_errors=True)
            job.set_result(converted=state["ok"], failed=state["failed"])
        if not n:
            return {"message": "Takes or voices changed: converting again", "converted": [], "changed": changed}
        if codes and all(c == 2 for c in codes) and not state["ok"]:
            raise JobError("Seed-VC could not start. See the log below.")
        if state["failed"]:
            raise JobError(f"{len(state['failed'])} of {n} lines failed: "
                           + "; ".join(f"{k}: {v}" for k, v in state["failed"].items())[:400])
        missing = [i for i in snapped if i not in state["ok"] and i not in state["failed"]]
        if missing:  # the worker died part way (crash, out of memory, killed)
            code = next((c for c in codes if c != 0), codes[-1] if codes else None)
            raise JobError(f"The converter stopped (exit {code}) before converting: {', '.join(missing)}")
        return {"message": f"Converted {len(state['ok'])} line(s)", "converted": state["ok"], "changed": changed}
    return run


# ------------------------------------------------------------------ render (in-process engine)
def render_job(ep_id: str, variants: list[str], audio: str = "converted", force: bool = False):
    def run(job: Job):
        render = eng.get("render")
        data = store.load_episode(ep_id)
        errors = store.validate(data)
        if errors:
            raise JobError("Episode has errors: " + "; ".join(errors[:8]))
        ids = store.line_ids(data)
        src_dir = (settings.converted if audio == "converted" else settings.raw) / ep_id
        missing = [i for i in ids if not (src_dir / f"{i}.wav").exists()]
        if missing:
            raise JobError(f"Missing {audio} audio for: {', '.join(missing)}")
        if audio == "converted":
            ctx = pipeline.Ctx(ep_id)
            stale = [s["id"] for s in store.spoken_shots(data) if pipeline.line_state(ep_id, s, ctx)["voice"] != "fresh"]
            if stale:
                raise JobError(f"Out of date converted audio for: {', '.join(stale)}. Convert them first.")
        work = tmpdir("render_")
        outputs = {}
        try:
            snap = work / "audio"  # snapshot: a convert finishing mid-render cannot change what we hash
            snap.mkdir()
            shas = {}
            for i in ids:
                shutil.copy2(src_dir / f"{i}.wav", snap / f"{i}.wav")
                shas[i] = records.sha1_cached(snap / f"{i}.wav")
            exp = pipeline.render_expect(data, shas, audio)
            rec_path = store.render_record_path(ep_id)
            rec = records.read_json(rec_path) or {}
            for vi, variant in enumerate(variants):
                out = store.video_path(ep_id, variant)
                if not force and out.exists() and pipeline.render_matches(rec.get(variant), exp[variant]):
                    job.log(f"{variant}: unchanged, skipped")
                    outputs[variant] = {"file": out.name, "skipped": True}
                    continue
                out.parent.mkdir(parents=True, exist_ok=True)
                part = out.with_name(out.stem + ".part.mp4")
                base, span = vi / len(variants), 1 / len(variants)

                def progress(p, msg="", _v=variant, _b=base, _s=span):
                    job.progress(_b + _s * float(p or 0) * 0.99, f"{_v}: {msg}" if msg else _v)

                job.progress(base, f"Rendering {variant} version")
                job.log(f"render {variant} -> {out.relative_to(settings.root)} (audio from {src_dir})")
                t0 = time.time()
                try:
                    info = render.render_episode(data, snap, part, censor=(variant == "clean"),
                                                 progress=progress, root=settings.root)
                except Cancelled:
                    part.unlink(missing_ok=True)
                    raise
                except Exception:
                    part.unlink(missing_ok=True)
                    raise
                if not part.exists():
                    raise JobError("Renderer finished but wrote no video")
                os.replace(part, out)
                rec = records.read_json(rec_path) or {}
                rec[variant] = {**exp[variant], "finished": time.time()}
                records.write_json(rec_path, rec)
                job.log(f"{variant} done in {time.time() - t0:.1f}s: {info}")
                outputs[variant] = {"file": out.name, "seconds": round(time.time() - t0, 1),
                                    "info": info if isinstance(info, dict) else {}}
        finally:
            shutil.rmtree(work, ignore_errors=True)
        made = [v for v, o in outputs.items() if not o.get("skipped")]
        for v in made:  # S17: the direction checklist of the new video (never fails the render)
            try:
                job.progress(0.995, f"{v}: direction checklist")
                from . import checklist
                rep = checklist.run(ep_id, v)
                outputs[v]["checklist"] = rep.get("summary")
            except Exception as e:  # noqa: BLE001
                job.log(f"{v}: checklist not run: {type(e).__name__}: {e}")
        # the owner's words: the "clean" file is the beeped version (step 4 "Clean & voice" is noise removal)
        word = {"clean": "beeped"}
        msg = f"Video ready ({', '.join(word.get(v, v) for v in made)})" if made else "Video already up to date"
        ncues = max([int((o.get("info") or {}).get("cue_count") or 0) for o in outputs.values()] or [0])
        if ncues:
            msg += (f" · {ncues} copied sound{'s' if ncues != 1 else ''} to add in the Instagram or YouTube "
                    "editor (Cue sheet)")
        return {"message": msg, "outputs": outputs}
    return run


# ------------------------------------------------------------------ direction checklist (S17)
def checklist_job(ep_id: str, variant: str | None):
    def run(job: Job):
        from . import checklist
        job.progress(0.05, "Checking the video against the direction checklist")
        rep = checklist.run(ep_id, variant)
        s = rep.get("summary") or {}
        return {"message": f"Checklist: {s.get('fail', 0)} fail, {s.get('warn', 0)} warn, {s.get('pass', 0)} pass",
                "summary": s, "variant": rep.get("variant")}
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
    "iso": "Build the Apple voice cleaner",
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
        pipeline.clear_setup_cache()
        return {"message": f"{SETUP_STEPS[step]}: done"}
    return run


# ------------------------------------------------------------------ My sounds: speech cleanup of a draft (gpu queue)
def sound_cleanup_job(did: str):
    """DeepFilterNet on a sound draft (spoken meme lines only: it removes non-speech sounds). Runs the clean worker
    on the gpu queue, so config.GPU_LOCK_CMD (REEL_GPU_LOCK_CMD / lab/tools/gpu_lock.py) wraps it like every gpu
    job. Writes jobs/sound_drafts/<did>/cleaned.wav (48 kHz mono, not trimmed)."""
    def run(job: Job):
        from . import sounds
        d = sounds._draft_path(did)
        src = d / "source.wav"
        if not src.exists():
            raise JobError("The draft is gone (it expired or was saved)")
        work = tmpdir("sndclean_")
        try:
            cfg = pipeline.clean_cfg("normal")
            cfg.update(engine="dfn", model=config.DFN_MODEL, sample_rate=48000, peak_dbfs=-1.0, max_gain_db=0.0,
                       trim={"above_noise_db": 999.0})
            dest = work / "cleaned.wav"
            items_file = work / "items.json"
            items_file.write_text(json.dumps([{"id": "sound", "src": str(src), "dest": str(dest), "cfg": cfg}]))
            job.progress(0.05, "Speech cleanup")
            code = job.run(clean_command(items_file), cwd=settings.code, timeout=15 * 60)
            if code != 0 or not dest.exists():
                raise JobError(f"Speech cleanup failed (cleaner exit {code})")
            shutil.copyfile(dest, d / ".cleaned.tmp.wav")
            os.replace(d / ".cleaned.tmp.wav", d / "cleaned.wav")
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return {"message": "Speech cleaned", "draft": did}
    return run
