"""Voice tweak FX (workers/voice_fx.py), line-effect fingerprints, voice library and their endpoints.

Fake audio only (a synthetic harmonic "voice"), no GPU, no models. docs/VOICE_FX.md.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import (ROOT, client, data_root, fake_workers, have_ffmpeg, lock_voices, make_fresh,  # noqa: E402,F401
                          record, wait_idle, write_wav)

from app.api import pipeline, records, store, tasks  # noqa: E402

pytestmark = pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg not installed")

_spec = importlib.util.spec_from_file_location("voice_fx_t", ROOT / "workers" / "voice_fx.py")
F = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(F)

try:
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")   # pyworld imports pkg_resources
        import parselmouth  # noqa: F401
        import pyworld  # noqa: F401
        import scipy  # noqa: F401
    HAVE_DSP = True
except ImportError:
    HAVE_DSP = False
needs_dsp = pytest.mark.skipif(not HAVE_DSP, reason="praat-parselmouth / pyworld / scipy not installed")


def voice_wav(path: Path, f0: float = 140.0, seconds: float = 2.0, sr: int = 44100, seed: int = 1) -> Path:
    """A voice-like test signal: 30 harmonics with a slow pitch glide and vibrato, syllable envelope, breath noise."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * sr)) / sr
    f = f0 * (1 + 0.06 * np.sin(2 * np.pi * 0.7 * t) + 0.01 * np.sin(2 * np.pi * 5.5 * t))
    ph = 2 * np.pi * np.cumsum(f) / sr
    y = sum(np.sin(k * ph) / k * (1.0 if k * f0 < 4000 else 0.2) for k in range(1, 31))
    env = 0.25 + 0.75 * np.clip(np.sin(2 * np.pi * 2.2 * t), 0, 1) ** 0.5
    y = y * env + 0.01 * rng.standard_normal(len(t))
    y = 0.5 * y / np.max(np.abs(y))
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), y.astype(np.float32), sr, subtype="PCM_16")
    return path


def median_f0(path: Path) -> float:
    import parselmouth
    from parselmouth.praat import call
    snd = parselmouth.Sound(str(path))
    return call(snd.to_pitch(pitch_floor=60, pitch_ceiling=500), "Get quantile", 0, 0, 0.5, "Hertz")


# ------------------------------------------------------------------ spec: validation, ranges, hash
def test_params_are_clamped_and_validated():
    p = F.clean_params({"pitch": 99, "size": -99, "range": "1.2", "reverb": 2, "space": "hall", "polish": True,
                        "color": "none"})
    assert p == {"pitch": 5.0, "size": -18.0, "range": 1.2, "reverb": 0.7, "space": "hall", "polish": True,
                 "color": None}
    for bad in ({"pitch": "high"}, {"pitch": True}, {"pitch": float("nan")}, {"wobble": 1}, {"space": "kitchen"},
                {"color": "robot"}, {"polish": "yes"}, {"pitch": [1]}):
        with pytest.raises(F.FxError):
            F.clean_params(bad)
    with pytest.raises(F.FxError):
        F.normalise_spec({"preset": "nope"})
    with pytest.raises(F.FxError):
        F.normalise_spec({"preset": "deeper", "extra": 1})
    assert F.normalise_spec(None) is None and F.normalise_spec({"preset": None, "params": {}}) is None


def test_fx_hash_identity_stability_and_change():
    assert F.fx_hash(None) is None
    assert F.fx_hash({"params": {"pitch": 0, "reverb": 0, "space": "hall"}}) is None   # does nothing
    h = F.fx_hash({"preset": "calm_sage"})
    assert h and h == F.fx_hash({"preset": "calm_sage", "params": {}})
    assert h != F.fx_hash({"preset": "calm_sage", "params": {"pitch": -1}})
    # the preset's values and the same values typed by hand are not the same effect (presets carry a tone curve)
    assert F.fx_hash({"preset": "deeper"}) == F.fx_hash({"params": {"pitch": -2.5, "size": 7}})
    assert F.fx_hash({"preset": "warm_narrator"}) != F.fx_hash({"params": {"pitch": -1.5, "size": 4}})
    # the space only counts when there is reverb
    assert F.fx_hash({"params": {"pitch": 1, "space": "cave"}}) == F.fx_hash({"params": {"pitch": 1}})
    assert F.fx_hash({"params": {"reverb": .2, "space": "cave"}}) != F.fx_hash({"params": {"reverb": .2}})
    assert F.has_space(F.resolve({"preset": "phone"})) and F.has_space(F.resolve({"preset": "hall"}))
    assert not F.has_space(F.resolve({"preset": "calm_sage"}))


def test_presets_listing_shape():
    L = F.listing()
    ids = {p["id"] for p in L}
    assert {"deeper", "calm_sage", "polished_urban", "studio", "hall", "phone", "ghost"} <= ids
    assert {p["kind"] for p in L} == {"voice", "effect"}
    for p in L:
        for k, (_d, lo, hi) in F.PARAMS.items():
            assert lo <= p["values"][k] <= hi, (p["id"], k)


# ------------------------------------------------------------------ DSP
@needs_dsp
@pytest.mark.parametrize("preset", list(F.PRESETS))
def test_every_preset_is_deterministic_and_well_formed(tmp_path, preset):
    src = voice_wav(tmp_path / "in.wav")
    a, b = tmp_path / "a.wav", tmp_path / "b.wav"
    ia = F.apply(src, a, {"preset": preset})
    F.apply(src, b, {"preset": preset})
    assert a.read_bytes() == b.read_bytes(), "same input + spec must give identical bytes"
    y, sr = sf.read(str(a), always_2d=True)
    assert sr == 48000 and y.shape[1] == 1
    assert abs(20 * np.log10(np.max(np.abs(y))) - F.PEAK_DBFS) < 0.2
    assert np.isfinite(y).all() and np.sqrt(np.mean(y ** 2)) > 0.01
    r = F.resolve({"preset": preset})
    tail = F.IR_SPECS[r["space"]]["tail"] if r["reverb"] > 0 else 0.0
    assert ia["seconds_out"] == pytest.approx(2.0 + tail, abs=0.01)
    assert not list(tmp_path.glob(".*tmp*")), "no temp files left"


@needs_dsp
@pytest.mark.parametrize("seconds", [0.03, 1 / 48000])
def test_very_short_clips_pass_every_preset(tmp_path, seconds):
    """Review fix: Praat cannot analyse clips under ~50 ms (PraatError -> 500 / failed line); they are passed
    through the reshape step, and resampling colours keep the length."""
    sr = 48000
    t = np.arange(max(1, int(seconds * sr))) / sr
    src = tmp_path / "short.wav"
    sf.write(str(src), (0.3 * np.sin(2 * np.pi * 150 * t)).astype(np.float32), sr, subtype="PCM_16")
    for preset in F.PRESETS:
        info = F.apply(src, tmp_path / "out.wav", {"preset": preset})
        y, _ = sf.read(str(tmp_path / "out.wav"))
        assert len(y) >= len(t) and np.isfinite(y).all(), preset
        assert info["seconds_out"] >= info["seconds_in"]


@needs_dsp
@pytest.mark.parametrize("st", [-3.0, 3.0])
def test_pitch_shift_moves_f0_and_keeps_duration(tmp_path, st):
    src = voice_wav(tmp_path / "in.wav", f0=150)
    out = tmp_path / "out.wav"
    F.apply(src, out, {"params": {"pitch": st}})
    got = 12 * np.log2(median_f0(out) / median_f0(src))
    assert got == pytest.approx(st, abs=0.35)
    assert sf.info(str(out)).duration == pytest.approx(2.0, abs=0.01)


@needs_dsp
def test_breath_uses_world_and_size_changes_the_spectrum(tmp_path):
    src = voice_wav(tmp_path / "in.wav")
    y = F.load(src)
    big = F.process(y, {"params": {"size": 15}})
    small = F.process(y, {"params": {"size": -15}})

    def centroid(x):
        S = np.abs(np.fft.rfft(x))
        f = np.fft.rfftfreq(len(x), 1 / F.SR)
        return float((S * f).sum() / S.sum())
    assert centroid(big) < centroid(y) < centroid(small)
    airy = F.process(y, {"params": {"breath": 0.4}})
    assert len(airy) == len(y) and not np.allclose(airy, y)


@needs_dsp
@pytest.mark.parametrize("space,wet", [("room", 0.2), ("hall", 0.25), ("temple", 0.35)])
def test_reverb_wet_level_is_calibrated(space, wet):
    """`reverb` is the wet/dry RMS ratio on speech-shaped sound (within about 2 dB)."""
    rng = np.random.default_rng(3)
    n = F.SR * 3
    x = rng.standard_normal(n)
    X = np.fft.rfft(x)
    fq = np.fft.rfftfreq(n, 1 / F.SR)
    x = np.fft.irfft(X / (np.maximum(fq, 400.0) / 400.0) * (fq > 80), n).astype(np.float32)
    out = F.reverb(x, space, wet)
    w = out[:n].astype(np.float64) - x
    ratio_db = 20 * np.log10(np.sqrt(np.mean(w[F.SR:] ** 2)) / np.sqrt(np.mean(x[F.SR:] ** 2)))
    assert ratio_db == pytest.approx(20 * np.log10(wet), abs=2.0)


@needs_dsp
def test_cli_list_and_apply(tmp_path):
    w = ROOT / "workers" / "voice_fx.py"
    r = subprocess.run([sys.executable, w, "--list"], capture_output=True, text=True, check=True)
    assert any(p["id"] == "calm_sage" for p in json.loads(r.stdout)["presets"])
    src = voice_wav(tmp_path / "in.wav")
    r = subprocess.run([sys.executable, w, src, tmp_path / "o.wav", "--preset", "hall", "--params",
                        '{"warmth": 2}'], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.startswith("OK") and (tmp_path / "o.wav").exists()
    r = subprocess.run([sys.executable, w, src, tmp_path / "x.wav", "--params", '{"wobble": 1}'],
                       capture_output=True, text=True)
    assert r.returncode == 1 and "unknown setting" in r.stderr


# ------------------------------------------------------------------ endpoints: presets, preview, apply, fx
def test_presets_endpoint(client):
    d = client.get("/api/voice-fx/presets").json()
    assert {p["id"] for p in d["presets"]} == set(F.PRESETS)
    assert d["params"]["pitch"] == {"default": 0.0, "min": -5.0, "max": 5.0}
    assert set(d["spaces"]) == set(F.SPACES)


@needs_dsp
def test_preview_returns_audio_and_saves_nothing(client):
    c = client
    voice_wav(c.root / "voices" / "bunty.wav", seconds=1.5)
    before = sorted(p.name for p in (c.root / "voices").rglob("*"))
    r = c.post("/api/characters/bunty/voice/fx-preview", json={"preset": "calm_sage", "params": {"pitch": -1}})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert r.content[:4] == b"RIFF" and len(r.content) > 1000
    assert sorted(p.name for p in (c.root / "voices").rglob("*")) == before
    assert c.post("/api/characters/pappu/voice/fx-preview", json={"preset": "deeper"}).status_code == 404
    assert c.post("/api/characters/bunty/voice/fx-preview", json={}).status_code == 400
    assert c.post("/api/characters/bunty/voice/fx-preview", json={"params": {"pitch": "x"}}).status_code == 400
    assert c.post("/api/characters/bunty/voice/fx-preview", json={"preset": "../../x"}).status_code == 400
    assert c.post("/api/characters/..%2Fbunty/voice/fx-preview", json={"preset": "deeper"}).status_code in (400, 404)
    assert c.post("/api/characters/Bad!/voice/fx-preview", json={"preset": "deeper"}).status_code == 400


@needs_dsp
def test_fx_apply_makes_a_new_reference_with_backup_and_respects_locks(client):
    c = client
    voice_wav(c.root / "voices" / "bunty.wav", seconds=1.5)
    old = (c.root / "voices" / "bunty.wav").read_bytes()
    r = c.post("/api/characters/bunty/voice/fx-apply", json={"preset": "hall"})
    assert r.status_code == 400 and "line effect" in r.json()["detail"]
    r = c.post("/api/characters/bunty/voice/fx-apply", json={"preset": "deeper", "params": {"size": 9}})
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["source"] == "fx" and m["made_from"]["cid"] == "bunty" and m["fx_applied"]["preset"] == "deeper"
    new = (c.root / "voices" / "bunty.wav").read_bytes()
    assert new != old and sf.info(str(c.root / "voices" / "bunty.wav")).samplerate == 48000
    assert any(p.read_bytes() == old for p in (c.root / "voices" / ".backup").glob("bunty_*.wav"))
    # as another (new) character's voice
    r = c.post("/api/characters/bunty/voice/fx-apply", json={"preset": "calm_sage", "to": "chanakya"})
    assert r.status_code == 200 and (c.root / "voices" / "chanakya.wav").exists()
    assert c.get("/api/characters/chanakya/voice").json()["source"] == "fx"
    assert c.post("/api/characters/bunty/voice/fx-apply", json={"preset": "deeper", "to": "../x"}).status_code == 400
    # review fix: "Save as new" never replaces an existing character's voice
    keep = (c.root / "voices" / "chanakya.wav").read_bytes()
    r = c.post("/api/characters/bunty/voice/fx-apply", json={"preset": "deeper", "to": "chanakya", "new": True})
    assert r.status_code == 409 and "already has" in r.json()["detail"]
    assert (c.root / "voices" / "chanakya.wav").read_bytes() == keep
    r = c.post("/api/characters/bunty/voice/fx-apply", json={"preset": "deeper", "to": "vikram", "new": True})
    assert r.status_code == 200 and (c.root / "voices" / "vikram.wav").exists()
    # locked target: refused, untouched
    lock_voices(c, "chanakya", make=False)
    keep = (c.root / "voices" / "chanakya.wav").read_bytes()
    r = c.post("/api/characters/bunty/voice/fx-apply", json={"preset": "deeper", "to": "chanakya"})
    assert r.status_code == 409 and (c.root / "voices" / "chanakya.wav").read_bytes() == keep
    lock_voices(c, "bunty", make=False)
    assert c.post("/api/characters/bunty/voice/fx-apply", json={"preset": "deeper"}).status_code == 409
    # a later upload forgets the fx provenance
    c.post("/api/characters/bunty/voice/lock", json={"locked": False})
    with open(write_wav(c.root / "up.wav", freq=400), "rb") as f:
        assert c.post("/api/characters/bunty/voice/upload", files={"file": ("up.wav", f.read())},
                      data={"permission": "true"}).status_code == 200
    m = c.get("/api/characters/bunty/voice").json()
    assert m["source"] == "upload" and not m.get("made_from") and not m.get("fx_applied")


def test_put_fx_stores_normalises_and_respects_locks(client):
    c = client
    write_wav(c.root / "voices" / "bunty.wav")
    r = c.put("/api/characters/bunty/fx", json={"preset": "hall", "params": {"reverb": 5}})
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["fx"] == {"preset": "hall", "params": {"reverb": 0.7}} and m["fx_hash"]
    raw = json.loads((c.root / "voices" / "bunty.json").read_text())
    assert raw["fx"] == m["fx"] and "fx_hash" not in raw
    assert c.put("/api/characters/bunty/fx", json={"preset": "nope"}).status_code == 400
    assert c.put("/api/characters/bunty/fx", json={"params": {"wobble": 1}}).status_code == 400
    lock_voices(c, "bunty", make=False)
    assert c.put("/api/characters/bunty/fx", json={"preset": "room"}).status_code == 409
    c.post("/api/characters/bunty/voice/lock", json={"locked": False})
    r = c.put("/api/characters/bunty/fx", json=None)
    assert r.status_code == 200 and r.json()["fx"] is None and r.json()["fx_hash"] is None
    # an effect that does nothing is stored as none
    assert c.put("/api/characters/bunty/fx", json={"params": {"pitch": 0}}).json()["fx"] is None


def test_broken_stored_fx_counts_as_none(client):
    c = client
    write_wav(c.root / "voices" / "bunty.wav")
    (c.root / "voices" / "bunty.json").write_text(json.dumps({"fx": {"preset": "gone"}}))
    m = store.voice_meta("bunty")
    assert m["fx"] is None and m["fx_hash"] is None


# ------------------------------------------------------------------ fingerprints: only that character, effect-only redo
def _line(c, lid):
    p = c.get("/api/episodes/ep1/pipeline").json()
    return p["sections"]["process"]["lines"][lid]


def _convert(c):
    r = c.post("/api/episodes/ep1/convert", json={})
    assert r.status_code == 200, r.text
    wait_idle()
    d = c.get(f"/api/jobs/{r.json()['job']['id']}").json()
    assert d["status"] == "done", d
    return d


@needs_dsp
def test_no_effect_keeps_old_records_fresh(client, fake_workers):
    c = client
    record(c.root, "01_bunty")
    record(c.root, "02_pappu")
    lock_voices(c, "bunty", "pappu")
    make_fresh("ep1")
    exp = pipeline.line_state("ep1", store.shot_by_id(store.load_episode("ep1"), "01_bunty"))["conv_exp"]
    assert "fx_hash" not in exp
    assert _line(c, "01_bunty")["voice"] == "fresh" and _line(c, "02_pappu")["voice"] == "fresh"


@needs_dsp
def test_effect_change_reprocesses_only_that_character_without_seedvc(client, fake_workers):
    c, fw = client, fake_workers
    voice_wav(c.root / "voices" / "bunty.wav")
    voice_wav(c.root / "voices" / "pappu.wav", f0=220)
    voice_wav(c.root / "raw" / "ep1" / "01_bunty.wav", f0=120, seconds=1.2, seed=5)
    voice_wav(c.root / "raw" / "ep1" / "02_pappu.wav", f0=200, seconds=1.2, seed=6)
    lock_voices(c, "bunty", "pappu", make=False)
    make_fresh("ep1")
    conv = c.root / "converted" / "ep1" / "01_bunty.wav"
    dry0 = conv.read_bytes()
    pappu0 = (c.root / "converted" / "ep1" / "02_pappu.wav").read_bytes()

    # 1. add an effect: only bunty goes stale; the converted file (made without an effect) is the dry source
    c.post("/api/characters/bunty/voice/lock", json={"locked": False})
    assert c.put("/api/characters/bunty/fx", json={"preset": "room"}).status_code == 200
    assert _line(c, "01_bunty")["voice"] == "stale" and _line(c, "02_pappu")["voice"] == "fresh"
    plan = tasks.plan_convert("ep1", store.load_episode("ep1"), None, force=False)
    assert [i["id"] for i in plan["todo"]] == ["01_bunty"]
    assert plan["todo"][0]["dry_src"] == str(conv) and plan["todo"][0]["fx"] == {"preset": "room", "params": {}}
    d = _convert(c)
    assert d["result"]["converted"] == ["01_bunty"]
    assert fw.calls("convert") == [], "an effect change must not run Seed-VC"
    rec = records.read_record(conv)
    assert rec["fx_hash"] == store.voice_meta("bunty")["fx_hash"]
    assert conv.read_bytes() != dry0 and sf.info(str(conv)).duration > 1.2      # room tail
    dry = store.conv_dry_path("ep1", "01_bunty")
    assert dry.read_bytes() == dry0 and "fx_hash" not in records.read_record(dry)
    assert _line(c, "01_bunty")["voice"] == "fresh" and _line(c, "02_pappu")["voice"] == "fresh"
    assert (c.root / "converted" / "ep1" / "02_pappu.wav").read_bytes() == pappu0

    # 2. change the effect: redone from the kept dry copy, still no Seed-VC
    with_room = conv.read_bytes()
    assert c.put("/api/characters/bunty/fx", json={"preset": "phone"}).status_code == 200
    assert _line(c, "01_bunty")["voice"] == "stale"
    _convert(c)
    assert fw.calls("convert") == [] and conv.read_bytes() not in (with_room, dry0)
    assert _line(c, "01_bunty")["voice"] == "fresh"

    # 3. remove the effect: the dry Seed-VC output comes back exactly
    assert c.put("/api/characters/bunty/fx", json=None).status_code == 200
    assert _line(c, "01_bunty")["voice"] == "stale"
    _convert(c)
    assert fw.calls("convert") == [] and conv.read_bytes() == dry0
    assert "fx_hash" not in records.read_record(conv) and _line(c, "01_bunty")["voice"] == "fresh"

    # 4. with an effect, a forced redo runs Seed-VC again and applies the effect to its new output
    assert c.put("/api/characters/bunty/fx", json={"preset": "studio"}).status_code == 200
    lock_voices(c, "bunty", make=False)
    r = c.post("/api/episodes/ep1/pipeline/run", json={"stage": "process", "lines": ["01_bunty"], "force": True})
    assert r.status_code == 200, r.text
    wait_idle()
    calls = fw.calls("convert")
    assert len(calls) == 1 and [i["id"] for i in calls[0]["items"]] == ["01_bunty"]
    assert calls[0]["items"][0]["dest"] != str(conv)   # Seed-VC writes into the job folder first
    assert _line(c, "01_bunty")["voice"] == "fresh"
    assert records.read_record(conv)["fx_hash"] == store.voice_meta("bunty")["fx_hash"]
    assert not records.read_record(dry).get("invalid")


@needs_dsp
def test_forced_redo_without_effect_is_the_take_a_later_effect_uses(client, fake_workers):
    """Review fix: a forced redo with no effect writes Seed-VC straight to the line; the older .dry take must not
    come back when an effect is added later (Seed-VC is not deterministic: a redo is a different take)."""
    c, fw = client, fake_workers
    voice_wav(c.root / "voices" / "bunty.wav")
    voice_wav(c.root / "voices" / "pappu.wav", f0=220)
    voice_wav(c.root / "raw" / "ep1" / "01_bunty.wav", f0=120, seconds=1.2, seed=5)
    voice_wav(c.root / "raw" / "ep1" / "02_pappu.wav", f0=200, seconds=1.2, seed=6)
    lock_voices(c, "bunty", "pappu", make=False)
    make_fresh("ep1")
    c.post("/api/characters/bunty/voice/lock", json={"locked": False})
    conv, dry = c.root / "converted" / "ep1" / "01_bunty.wav", store.conv_dry_path("ep1", "01_bunty")
    assert c.put("/api/characters/bunty/fx", json={"preset": "room"}).status_code == 200
    _convert(c)
    assert c.put("/api/characters/bunty/fx", json=None).status_code == 200
    _convert(c)
    assert dry.exists() and not records.read_record(dry).get("invalid")
    voice_wav(dry, f0=300, seconds=1.2, seed=9)          # stands for the older Seed-VC take kept in .dry
    old_take = dry.read_bytes()
    r = c.post("/api/episodes/ep1/convert", json={"lines": ["01_bunty"], "force": True})
    assert r.status_code == 200, r.text
    wait_idle()
    assert len(fw.calls("convert")) == 1
    new_take = conv.read_bytes()
    assert new_take != old_take and _line(c, "01_bunty")["voice"] == "fresh"
    assert records.read_record(dry).get("invalid"), "a new Seed-VC take retires the kept dry one"
    assert c.put("/api/characters/bunty/fx", json={"preset": "studio"}).status_code == 200
    plan = tasks.plan_convert("ep1", store.load_episode("ep1"), None, force=False)
    assert [i.get("dry_src") for i in plan["todo"]] == [str(conv)]
    _convert(c)
    assert len(fw.calls("convert")) == 1, "the effect change must not run Seed-VC"
    assert dry.read_bytes() == new_take, "the effect must be applied to the redo's take, not the older one"
    assert _line(c, "01_bunty")["voice"] == "fresh"


def test_delete_and_renumber_take_the_dry_copy_along(client):
    c = client
    dry = c.root / "converted" / "ep1" / ".dry"
    for lid in ("01_bunty", "02_pappu"):
        write_wav(dry / f"{lid}.wav", freq=300 if lid == "01_bunty" else 500)
        records.write_record(dry / f"{lid}.wav", {"speaker": lid[3:]})
    bunty = (dry / "01_bunty.wav").read_bytes()
    data = store.load_episode("ep1")
    data["shots"] = [data["shots"][1], data["shots"][0], data["shots"][2]]   # pappu first
    mapping = store.renumber(data, "ep1")
    assert mapping["01_bunty"] == "02_bunty" and mapping["02_pappu"] == "01_pappu"
    assert (dry / "02_bunty.wav").read_bytes() == bunty and records.read_record(dry / "02_bunty.wav")["speaker"] == "bunty"
    removed = store.delete_line_audio("ep1", "02_bunty", raw=False)
    assert {"converted/ep1/.dry/02_bunty.wav", "converted/ep1/.dry/02_bunty.json"} <= set(removed)


# ------------------------------------------------------------------ voice library
def _library(root: Path, entries: list[dict], files: list[str]):
    lib = root / "voices" / "library"
    lib.mkdir(parents=True, exist_ok=True)
    for i, f in enumerate(files):
        write_wav(lib / f"{f}.wav", freq=200 + 50 * i)
    (lib / "library.json").write_text(json.dumps({"version": 1, "voices": entries}))
    return lib


def test_library_lists_valid_entries_and_serves_audio(client):
    c = client
    _library(c.root, [
        {"id": "urban_young", "name": "Urban young", "gender": "male", "age": "young", "style": "casual",
         "language": "hinglish", "licence": "Apache-2.0", "source": "test", "tags": ["a"], "seconds": 1.0},
        {"id": "no_file", "name": "Missing"},
        {"id": "../evil", "name": "Bad id"},
        {"id": "urban_young", "name": "Duplicate"},
        "not a dict",
    ], ["urban_young", "evil"])
    v = c.get("/api/voice-library").json()["voices"]
    assert [e["id"] for e in v] == ["urban_young"]
    assert v[0]["gender"] == "male" and v[0]["licence"] == "Apache-2.0" and v[0]["tags"] == ["a"]
    r = c.get("/api/voice-library/urban_young.wav")
    assert r.status_code == 200 and r.content[:4] == b"RIFF"
    assert c.get("/api/voice-library/no_file.wav").status_code == 404
    assert c.get("/api/voice-library/..%2F..%2Fstate.wav").status_code in (400, 404)
    assert c.get("/api/voice-library/Bad.wav").status_code == 400


def test_library_empty_or_broken_json(client):
    assert client.get("/api/voice-library").json() == {"voices": [], "my_voices": [], "missing": []}
    lib = client.root / "voices" / "library"
    lib.mkdir(parents=True)
    (lib / "library.json").write_text("{not json")
    assert client.get("/api/voice-library").json() == {"voices": [], "my_voices": [], "missing": []}


def test_use_library_voice_copies_it_with_backup_and_respects_locks(client):
    c = client
    lib = _library(c.root, [{"id": "sage", "name": "Sage", "licence": "Apache-2.0"}], ["sage"])
    write_wav(c.root / "voices" / "bunty.wav", freq=999)
    old = (c.root / "voices" / "bunty.wav").read_bytes()
    r = c.post("/api/characters/bunty/voice/from-library", json={"library_id": "sage"})
    assert r.status_code == 200, r.text
    assert (c.root / "voices" / "bunty.wav").read_bytes() == (lib / "sage.wav").read_bytes()
    assert any(p.read_bytes() == old for p in (c.root / "voices" / ".backup").glob("bunty_*.wav"))
    m = c.get("/api/characters/bunty/voice").json()
    assert m["source"] == "library" and m["library_id"] == "sage" and m["licence"] == "Apache-2.0"
    r = c.post("/api/characters/bunty/voice/from-library", json={"library_id": "sage", "style": "loud"})
    assert r.status_code == 200 and (c.root / "voices" / "bunty__loud.wav").exists()
    assert c.post("/api/characters/bunty/voice/from-library", json={"library_id": "nope"}).status_code == 404
    assert c.post("/api/characters/bunty/voice/from-library", json={"library_id": "../x"}).status_code == 400
    assert c.post("/api/characters/bunty/voice/from-library",
                  json={"library_id": "sage", "style": "shout"}).status_code == 422
    lock_voices(c, "bunty", make=False)
    assert c.post("/api/characters/bunty/voice/from-library", json={"library_id": "sage"}).status_code == 409
    assert (lib / "sage.wav").exists()                                  # read-only: never moved


def test_seed_tool_builds_the_library_and_keeps_hand_added_voices(tmp_path):
    spec = importlib.util.spec_from_file_location("seed_lib_t", ROOT / "tools" / "seed_voice_library.py")
    S = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(S)
    src = tmp_path / "cast"
    rows = []
    for role, cand, persona in [("young_male", "maya2-shaunak", "Shaunak"),
                                ("chanakya_hi", "maya2-vasant+calm_sage", "Vasant"),
                                ("chanakya_en", "xling-anirban", "Anirban (cross-lingual clone)"),
                                ("unknown_role", "x", "X")]:
        f = write_wav(src / f"{cand}.wav")
        rows.append({"role": role, "cand": cand, "file": str(f), "persona": persona, "source": "maya2",
                     "how": "test", "licence": "Apache-2.0"})
    man = tmp_path / "m.json"
    man.write_text(json.dumps(rows))
    root = tmp_path / "root"
    lib = root / "voices" / "library"
    lib.mkdir(parents=True)
    (lib / "library.json").write_text(json.dumps({"voices": [{"id": "mine", "name": "Mine"}]}))
    rep = S.seed(man, root)
    assert rep["seeded"] == 3 and rep["kept"] == ["mine"] and not rep["missing"]
    d = json.loads((lib / "library.json").read_text())
    by = {v["id"]: v for v in d["voices"]}
    assert set(by) == {"mine", "shaunak_young", "vasant_sage_calm", "anirban_sage_en_xling"}
    assert by["vasant_sage_calm"]["style"] == "sage" and by["vasant_sage_calm"]["age"] == "mature"
    assert by["anirban_sage_en_xling"]["language"] == "english"
    assert all((lib / f"{i}.wav").exists() for i in by if i != "mine")
    assert S.seed(man, root)["copied"] == []                               # re-run: nothing to copy
    assert len(json.loads((lib / "library.json").read_text())["voices"]) == 4


def test_legacy_converted_file_is_not_taken_as_having_the_effect(client):
    c = client
    write_wav(c.root / "voices" / "bunty.wav")
    record(c.root, "01_bunty")
    write_wav(c.root / "converted" / "ep1" / "01_bunty.wav")          # no record: from before records existed
    assert c.put("/api/characters/bunty/fx", json={"preset": "studio"}).status_code == 200
    assert _line(c, "01_bunty")["voice"] == "stale"
    rec = records.read_record(c.root / "converted" / "ep1" / "01_bunty.wav")
    assert rec["legacy"] and "fx_hash" not in rec
    plan = tasks.plan_convert("ep1", store.load_episode("ep1"), ["01_bunty"], force=False)
    assert "dry_src" not in plan["todo"][0]                               # Seed-VC runs again
