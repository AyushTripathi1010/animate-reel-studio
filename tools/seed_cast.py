"""Seed the cast from the blind voice audition (docs/CAST_SPEC.md 3). Idempotent; writes only voices/**.

    app-env/bin/python tools/seed_cast.py --dry-run                      # show what would change
    app-env/bin/python tools/seed_cast.py --api http://127.0.0.1:8765    # refuse while a voice / convert job runs

Steps (each skipped when already done):
  1 library    the two Svara voices the user liked ("current" Pappu and Sir) become library entries
               svara_pappu_original / svara_sir_original (copied from --backup-dir), seeded_by: seed_cast.
               An entry with that id from someone else stops the tool (exit 2), nothing is overwritten.
  2 my voices  voices/_my_voices.json with the 13 approved voices, only when the file does not exist
               (--force-shortlist rewrites it).
  3 cast       bunty=abhay_young, pappu=shaunak_young, sir=siddhant_anchor_polished,
               principal=vasant_sage_calm (four different speakers). Old normal / whisper / loud references are
               backed up (voices/.backup/), the lock is kept, the engine is seedvc_v1 (30 steps, cfg 0.7: the
               audition settings). Bunty gets the audited whisper reference (lab/my_voice_audition/refs/
               abhay_young__whisper.wav). A character seeded before (voices/_cast_seed.json) or already on its
               target voice is skipped, so a later change made in the Studio is never undone.
  4 report     which reels have converted lines that will re-convert.

Never writes characters/, episodes/ or roster/ (roster/roster.yaml with the domain tags is a tracked file).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SEEDED_BY = "seed_cast"
SVARA_LICENCE = ("Svara-TTS v1 is fine-tuned from Llama 3.2 (Llama-3.2-derived). Use under the Llama 3.2 Community "
                 "License and Acceptable Use Policy; keep the attribution 'Built with Llama' with the licence "
                 "notice. Synthetic speaker, no real person cloned.")
SVARA_CREDIT = "Voice made with Svara-TTS v1 (Built with Llama)"
LIBRARY = [
    {"id": "svara_pappu_original", "cid": "pappu", "speaker": "Bhojpuri (Male)", "persona": "svara_bhojpuri_m",
     "name": "Svara · Bhojpuri male (Pappu's first voice)", "gender": "male", "age": "young", "style": "casual",
     "tags": ["young_male", "svara", "original"],
     "description": "Pappu's original Svara voice: relaxed, a little rustic Hinglish"},
    {"id": "svara_sir_original", "cid": "sir", "speaker": "Maithili (Male)", "persona": "svara_maithili_m",
     "name": "Svara · Maithili male (Sharma Sir's first voice)", "gender": "male", "age": "adult",
     "style": "professional", "tags": ["mature_male", "svara", "original"],
     "description": "Sharma Sir's original Svara voice: slow, teacherly Hinglish"},
]
SHORTLIST = ["abhay_young", "abhay_young_polished", "shaunak_young", "akshat_young", "svara_pappu_original",
             "vasant_sage_calm", "anirban_sage", "siddhant_anchor_polished", "siddhant_professional_deeper",
             "vasant_sage", "siddhant_anchor", "anirban_sage_calm", "svara_sir_original"]
ASSIGN = {"bunty": "abhay_young", "pappu": "shaunak_young", "sir": "siddhant_anchor_polished",
          "principal": "vasant_sage_calm"}
WHISPER_REFS = {"bunty": "abhay_young__whisper.wav"}   # audited: line 07 comes out a full whisper (REPORT.md)
ENGINE = "seedvc_v1"
ENGINE_OPTS = {"steps": 30, "cfg": 0.7}
BUSY_KINDS = ("convert", "voice", "whisperize")


def sha1(p: Path) -> str | None:
    if not p.is_file():
        return None
    h = hashlib.sha1()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def write_json(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False))
    tmp.replace(p)


def copy_atomic(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.stem + ".part.wav")
    shutil.copyfile(src, part)
    part.replace(dest)


class Fail(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


# ------------------------------------------------------------------ steps
def step_library(voices: Path, backup_dir: Path, dry: bool, say) -> list[str]:
    lib_dir = voices / "library"
    lj = lib_dir / "library.json"
    try:
        data = json.loads(lj.read_text()) if lj.exists() else {"version": 1, "voices": []}
    except ValueError as e:
        raise Fail(2, f"{lj} is not valid JSON: {e}")
    rows = data.get("voices") if isinstance(data, dict) else data
    rows = list(rows or [])
    for spec in LIBRARY:   # check everything first: a refusal leaves voices/ exactly as it was
        old = next((r for r in rows if isinstance(r, dict) and r.get("id") == spec["id"]), None)
        if old is not None and old.get("seeded_by") != SEEDED_BY:
            raise Fail(2, f"library voice '{spec['id']}' already exists and was not made by this tool: "
                          "not overwritten")
        if old is None and not (backup_dir / f"{spec['cid']}.wav").is_file():
            raise Fail(2, f"backup voice not found: {backup_dir / (spec['cid'] + '.wav')}")
    changed = []
    for spec in LIBRARY:
        lid = spec["id"]
        wav = lib_dir / f"{lid}.wav"
        src = backup_dir / f"{spec['cid']}.wav"
        old = next((r for r in rows if isinstance(r, dict) and r.get("id") == lid), None)
        if not src.is_file():
            if old is not None and wav.is_file():
                say(f"library: {lid} present (backup {src} not found, kept as is)")
                continue
            raise Fail(2, f"backup voice not found: {src}")
        text = None
        try:
            text = json.loads((voices / f"{spec['cid']}.json").read_text()).get("text")
        except (OSError, ValueError):
            pass
        entry = {"id": lid, "name": spec["name"], "description": spec["description"], "gender": spec["gender"],
                 "age": spec["age"], "style": spec["style"], "language": "hinglish", "persona": spec["persona"],
                 "licence": SVARA_LICENCE,
                 "source": f"Svara-TTS v1 speaker '{spec['speaker']}'" + (f", text: {text!r}" if text else "")
                           + f"; the {spec['cid']} voice before the cast change (backup {src.name})",
                 "credit": SVARA_CREDIT, "tags": spec["tags"], "seeded_by": SEEDED_BY, "file": f"{lid}.wav"}
        same_file = sha1(wav) == sha1(src)
        if same_file and old is not None:   # made by this tool from this very file before
            say(f"library: {lid} up to date")
            continue
        say(f"library: {'update' if old else 'add'} {lid}")
        changed.append(lid)
        if dry:
            continue
        if not same_file:
            copy_atomic(src, wav)
        rows = [r for r in rows if not (isinstance(r, dict) and r.get("id") == lid)] + [entry]
    if changed and not dry:
        out = dict(data) if isinstance(data, dict) else {"version": 1}
        out["voices"] = rows
        write_json(lj, out)
    return changed


def step_shortlist(voices: Path, force: bool, dry: bool, say) -> bool:
    p = voices / "_my_voices.json"
    if p.exists() and not force:
        say("my voices: kept (voices/_my_voices.json exists)")
        return False
    say(f"my voices: write {len(SHORTLIST)} voices")
    if not dry:
        write_json(p, {"version": 1, "starred": SHORTLIST, "updated": time.time()})
    return True


def step_cast(voices: Path, whisper_dir: Path, dry: bool, say) -> list[str]:
    from app.api import cast, store, voicefx
    state_p = voices / "_cast_seed.json"
    try:
        state = json.loads(state_p.read_text()) if state_p.exists() else {}
    except ValueError:
        state = {}
    done = dict(state.get("assignments") or {})
    known = set(store.list_characters())
    changed = []
    for cid, lid in ASSIGN.items():
        if cid in done:
            say(f"cast: {cid} seeded before ({done[cid]}), not touched")
            continue
        if cid not in known:
            say(f"cast: {cid} has no character file, skipped")
            continue
        try:
            e = voicefx.library_entry(lid)
        except Exception:  # noqa: BLE001
            say(f"cast: library voice {lid} not found, {cid} skipped")
            continue
        if cast.voice_info(cid)["key"] == f"lib:{lid}":
            say(f"cast: {cid} already on {lid}")
            done[cid] = lid
            if not dry:
                write_json(state_p, {"assignments": done, "done": time.time()})
            continue
        say(f"cast: {cid} -> {lid} ({e['name']})")
        changed.append(cid)
        if dry:
            continue
        for st in store.VOICE_STYLES:
            store.backup_voice(cid, st)
        copy_atomic(voicefx.library_wav(lid), store.voice_wav(cid))
        store.save_voice_meta(cid, source="library", speaker=None, text=None, seed=None, permission_confirmed=True,
                              library_id=lid, library_name=e["name"], licence=e.get("licence"), engine=ENGINE,
                              engine_opts=dict(ENGINE_OPTS))       # the lock is kept as it was
        for st in ("whisper", "loud"):  # references of the old speaker (backed up above)
            store.voice_wav(cid, st).unlink(missing_ok=True)
            store.clear_style_meta(cid, st)
        ref = WHISPER_REFS.get(cid)
        if ref and (whisper_dir / ref).is_file():
            copy_atomic(whisper_dir / ref, store.voice_wav(cid, "whisper"))
            store.save_voice_meta(cid, style="whisper", source="whisperize", speaker=None, text=None, seed=None,
                                  permission_confirmed=True, made_for=f"lib:{lid}",
                                  original_name=f"audition reference {ref}")
            say(f"cast: {cid} whisper <- {ref}")
        elif ref:
            say(f"cast: {cid} whisper reference {whisper_dir / ref} not found; lines use the normal voice")
        done[cid] = lid
        write_json(state_p, {"assignments": done, "done": time.time()})
    return changed


def report(cids: list[str], say) -> None:
    from app.api import reels
    for cid in cids:
        for u in reels.usage(cid):
            if u["converted"]:
                say(f"stale: {u['title']} ({u['id']}): {u['converted']} line(s) of {cid} re-convert")


def check_api(url: str) -> None:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/jobs?active=true&limit=200", timeout=10) as r:
            jobs = json.loads(r.read().decode())
    except Exception as e:  # noqa: BLE001
        raise Fail(3, f"cannot ask the API for running jobs: {e}")
    for j in jobs if isinstance(jobs, list) else []:
        p = j.get("params") or {}
        who = {p.get("cid"), *(p.get("speakers") or [])}
        if j.get("kind") in BUSY_KINDS and who & set(ASSIGN):
            raise Fail(3, f"a {j.get('kind')} job is running for {', '.join(sorted(who & set(ASSIGN)))} "
                          f"({j.get('id')}); stop it (or wait) and run again")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=None, help="data root (default: REEL_STUDIO_ROOT or the project folder)")
    ap.add_argument("--backup-dir", default=None, help="folder with the old pappu.wav / sir.wav")
    ap.add_argument("--whisper-dir", default=None, help="folder with the audited whisper references")
    ap.add_argument("--api", default=None, help="refuse while the Studio API runs a voice / convert job")
    ap.add_argument("--force-shortlist", action="store_true", help="rewrite voices/_my_voices.json")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    from app.api import runtime
    from app.api.config import settings
    if a.root and Path(a.root).resolve() != settings.root:
        runtime.reset(Path(a.root))
    root = settings.root
    voices = settings.voices
    backup_dir = Path(a.backup_dir) if a.backup_dir else root / "lab" / "voice_backup_2026-12-15"
    whisper_dir = Path(a.whisper_dir) if a.whisper_dir else root / "lab" / "my_voice_audition" / "refs"
    out = []

    def say(msg):
        out.append(msg)
        print(("[dry run] " if a.dry_run else "") + msg, flush=True)
    try:
        if a.api:
            check_api(a.api)
        step_library(voices, backup_dir, a.dry_run, say)
        step_shortlist(voices, a.force_shortlist, a.dry_run, say)
        changed = step_cast(voices, whisper_dir, a.dry_run, say)
        if not a.dry_run:
            report(changed, say)
    except Fail as e:
        print(f"ERROR {e}", file=sys.stderr, flush=True)
        return e.code
    return 0


if __name__ == "__main__":
    sys.exit(main())
