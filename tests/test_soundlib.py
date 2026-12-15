"""My sounds (engine/soundlib.py): the edit / normalise pipeline, trim suggestion, noise reduction, bake rule, ids,
the index file (atomic writes, .bak, unknown keys kept, cache)."""
import json
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(__file__))
from sound_fixtures import add_sound, lib_root  # noqa: E402

from engine import soundlib as S  # noqa: E402

SR = S.LIB_SR


def burst(seconds=1.0, on=(0.3, 0.6), amp=0.3, noise=0.0, seed=1, freq=660):
    n = int(seconds * SR)
    t = np.arange(n) / SR
    a = np.zeros(n, np.float32)
    m = (t >= on[0]) & (t < on[1])
    a[m] = amp * np.sin(2 * np.pi * freq * t[m])
    if noise:
        a += (np.random.default_rng(seed).standard_normal(n) * noise).astype(np.float32)
    return a.astype(np.float32)


def rms_db(a):
    return 20 * np.log10(np.sqrt(np.mean(np.square(a, dtype=np.float64))) + 1e-12)


# ------------------------------------------------------------------ trim suggestion
def test_suggest_trim_brackets_the_burst():
    a = burst()
    s, e = S.suggest_trim(a, SR, "hit")
    assert 0.29 <= s <= 0.3 and 0.6 <= e <= 0.69
    s2, e2 = S.suggest_trim(a, SR, "ambience")
    assert s2 <= s and e2 >= 0.88          # beds keep 300 ms of tail


def test_suggest_trim_too_short_is_not_trimmed():
    a = np.zeros(SR // 2, np.float32)
    a[1000:1200] = 0.5                      # 4 ms click
    w = []
    s, e = S.suggest_trim(a, SR, "hit", w)
    assert (s, e) == (0.0, 0.5) and "too_short" in w


# ------------------------------------------------------------------ process
def test_process_trim_fades_and_normalise_per_category():
    a = burst(amp=0.05)
    for cat in ("hit", "whoosh", "phone-ui", "horror"):
        out, rep = S.process(a, {"start": 0.25, "end": 0.7}, cat)
        assert abs(rep["duration"] - 0.45) < 0.002
        assert abs(rep["lufs_m_max"] - S.CATEGORIES[cat]["target"]) <= 0.5, (cat, rep)
        assert rep["peak_dbfs"] <= -0.99
        assert abs(out[0]) < 1e-3 and abs(out[-1]) < 1e-3      # faded in and out


def test_process_bed_is_measured_integrated():
    a = (np.random.default_rng(2).standard_normal(12 * SR) * 0.05).astype(np.float32)
    out, rep = S.process(a, {}, "ambience")
    assert abs(rep["lufs_i"] - S.CATEGORIES["ambience"]["target"]) <= 0.5
    out, rep = S.process(a, {}, "nature")              # nature over 8 s: a bed
    assert abs(rep["lufs_i"] - S.CATEGORIES["nature"]["bed_target"]) <= 0.5


def test_process_peak_cap_and_owner_gain_cap():
    a = burst(amp=0.9)
    out, rep = S.process(a, {"normalise": True}, "hit")
    assert rep["peak_dbfs"] <= -0.99
    out, rep = S.process(a, {"gain_db": 12}, "hit")
    assert rep["peak_dbfs"] <= -0.29 and "gain_capped" in rep["warnings"]
    out2, rep2 = S.process(a, {"gain_db": -6}, "hit")
    out3, rep3 = S.process(a, {"gain_db": 0}, "hit")
    assert abs((rep3["lufs_m_max"] - rep2["lufs_m_max"]) - 6.0) < 0.05


def test_process_is_deterministic():
    a = burst(noise=0.01)
    o1, _ = S.process(a, {"denoise": "light"}, "other")
    o2, _ = S.process(a, {"denoise": "light"}, "other")
    assert np.array_equal(o1, o2)


def test_denoise_lowers_noise_and_keeps_the_burst():
    a = burst(seconds=3.0, on=(1.0, 1.6), amp=0.3, noise=0.01)
    for level, need in (("light", 8.0), ("strong", 12.0)):
        y, w = S.denoise(a, SR, level)
        assert not w
        quiet = slice(int(0.1 * SR), int(0.8 * SR))
        assert rms_db(a[quiet]) - rms_db(y[quiet]) >= need, level
        on = slice(int(1.1 * SR), int(1.5 * SR))
        assert abs(np.abs(y[on]).max() / np.abs(a[on]).max() - 1) < 10 ** (2 / 20) - 1


def test_denoise_without_a_quiet_part_is_skipped():
    a = (np.random.default_rng(3).standard_normal(2 * SR) * 0.1).astype(np.float32)
    y, w = S.denoise(a, SR, "light")
    assert w == ["denoise_no_profile"] and np.array_equal(y, a)
    out, rep = S.process(a, {"denoise": "strong"}, "other")
    assert "denoise_no_profile" in rep["warnings"]


def test_measure_and_peaks():
    a = burst()
    m = S.measure(a)
    assert m["duration"] == 1.0 and abs(m["onset_ms"] - 300) <= 5
    p = S.peaks(a, 100)
    assert len(p) == 100 and all(lo <= hi for lo, hi in p)


# ------------------------------------------------------------------ bake rule, credits
@pytest.mark.parametrize("origin,want", [
    ({"kind": "own"}, "yes"),
    ({"kind": "free-library", "licence": "cc0"}, "yes"),
    ({"kind": "free-library", "licence": "cc-by"}, "yes"),
    ({"kind": "free-library", "licence": "zapsplat"}, "yes"),
    ({"kind": "free-library", "licence": "cc-by-nc"}, "never"),
    ({"kind": "free-library", "licence": "unknown"}, "never"),
    ({"kind": "free-library", "licence": "youtube-audio-library", "rights": {"override": True, "note": "paid"}}, "never"),
    ({"kind": "free-library", "licence": "bbc", "rights": {"override": True, "note": "bought a licence"}}, "yes"),
    ({"kind": "copied", "copied_from": "a reel"}, "never"),
    ({"kind": "copied", "copied_from": "a reel", "rights": {"override": True, "note": ""}}, "never"),
    ({"kind": "copied", "copied_from": "a reel", "rights": {"override": True, "note": "the creator said yes"}}, "yes"),
])
def test_bake_of(origin, want):
    assert S.bake_of({"origin": origin}) == want


def test_credit_lines():
    e = {"name": "Door", "origin": {"kind": "free-library", "licence": "cc-by", "author": "ann",
                                    "url": "https://freesound.org/s/1/"}}
    assert S.credit_required(e) and S.credit_of(e) == '"Door" by ann (https://freesound.org/s/1/), CC BY 4.0, edited'
    assert S.credit_of({"origin": {"kind": "free-library", "licence": "cc0"}}) is None
    assert S.url_warning("Freesound", "https://www.instagram.com/reel/x") .startswith("This looks copied")
    assert S.url_warning("Freesound", "https://freesound.org/s/1/") is None


# ------------------------------------------------------------------ ids
def test_ids_and_reserved_names(tmp_path):
    root = lib_root(tmp_path)
    assert S.make_id("Chappal Hit!", root) == "chappal-hit"
    assert S.make_id("boom", root) == "my-boom"                      # a preset sfx name
    assert S.make_id("thud", root) == "my-thud"
    assert S.make_id("builtin thing", root).startswith("my-builtin")
    assert S.make_id("x", root) == "sound-x"
    add_sound(root, "chappal-hit")
    assert S.make_id("Chappal hit", root) == "chappal-hit-2"
    assert S.id_problem("boing", root) and S.id_problem("Bad Id", root) and not S.id_problem("chappal-hit", root)


# ------------------------------------------------------------------ the index file
def test_index_atomic_write_bak_unknown_keys_and_cache(tmp_path):
    root = lib_root(tmp_path)
    add_sound(root, "one", triggers=["hit"], future_key={"a": 1})
    p = S.index_path(root)
    assert S.get("one", root)["future_key"] == {"a": 1} and S.get("one", root)["triggers"] == ["hit"]
    doc = S.load_index(root)
    doc["sounds"]["one"]["name"] = "Renamed"
    doc["top_level_extra"] = 5
    S.write_index(root, doc)
    assert S.get("one", root)["name"] == "Renamed"                  # the cache saw the rewrite
    assert json.loads(p.read_text())["top_level_extra"] == 5
    assert json.loads((p.parent / "index.json.bak").read_text())["sounds"]["one"]["name"] == "One"
    p.write_text("{broken")                                         # a torn file: the .bak is used
    assert S.get("one", root)["name"] == "One"


def test_index_skips_bad_entries_and_derives_bake(tmp_path):
    root = lib_root(tmp_path)
    add_sound(root, "copied-one", origin={"kind": "copied", "copied_from": "film"}, bake="yes", ai_catalog=True)
    e = S.get("copied-one", root)
    assert e["bake"] == "never" and e["ai_catalog"] is False         # derived on write, never taken from input
    doc = S.load_index(root)
    doc["sounds"]["BAD ID"] = {"name": "x"}
    doc["sounds"]["no-cat"] = {"name": "x", "file": "files/x.wav", "category": "nope"}
    S.index_path(root).write_text(json.dumps(doc))
    assert set(S.index(root)) == {"copied-one"}


def test_builtins_cover_presets_synth_and_ambience(tmp_path):
    b = {x["id"]: x for x in S.builtins()}
    assert "builtin.comedy.boing" in b and "builtin.synth.thud" in b and "builtin.ambience.rain" in b
    assert b["builtin.ambience.rain"]["audition_only"] and b["builtin.comedy.boom"]["category"] == "hit"
    assert S.builtin_recipe("builtin.synth.whoosh") == {"type": "whoosh"}
    assert S.builtin_recipe("builtin.nope.x") is None and not S.builtin_exists("builtin.comedy.nope")
    a = S.builtin_audio("builtin.horror.sting")
    assert len(a) > 1000 and np.isfinite(a).all()


def test_sounds_sha(tmp_path):
    root = lib_root(tmp_path)
    add_sound(root, "one")
    ep = {"shots": [{"id": "s1", "sfx": [{"name": "boom"}]}]}
    assert S.sounds_sha(ep, root) is None
    ep["shots"][0]["sfx"].append({"sound": "builtin.comedy.boing"})
    assert S.sounds_sha(ep, root) is None                           # built-ins never change a fingerprint
    ep["shots"][0]["sfx"].append({"sound": "one"})
    h1 = S.sounds_sha(ep, root)
    doc = S.load_index(root)
    doc["sounds"]["one"]["sha256"] = "x" * 64
    S.write_index(root, doc)
    assert S.sounds_sha(ep, root) not in (None, h1)


def test_cue_text_format():
    t = S.cues_text([{"t0": 5.24, "t1": 6.7, "shot_id": "05_pappu", "near": 'Pappu: "arre yaar..."',
                      "name": "Fahh shout", "copied_from": "Instagram reel @x", "gain_db": -3}],
                    "pappu_ep07", "uncensored", 31.4)
    assert t.startswith("Sounds to add in the app: pappu_ep07 (uncensored, 31.4 s)")
    assert '00:05.2 - 00:06.7  shot 05_pappu (after Pappu: "arre yaar...")  "Fahh shout"  from: Instagram reel @x  ' \
           'volume -3 dB' in t
    assert S.fmt_t(65.0) == "01:05.0"
