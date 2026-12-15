"""My sounds in the engine: `sfx: [{sound: <id>, at, gain_db}]` on the sfx stem at the right sample, gain_db, cues
for copied sounds (not mixed in, beds ducked, <video>.cues.txt), credits, built-in ids, schema checks, the `file:`
guard, format 1, and the render fingerprint."""
import copy
import os
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, str(ROOT / "tools"))
from sound_fixtures import add_sound, lib_root  # noqa: E402

from engine import SR, audio, render, schema, sound, sound_gate, soundlib  # noqa: E402


def _ep(sfx, fmt=2, genre="comedy"):
    e = {"format": fmt, "id": "snd_lib", "genre": genre, "characters": ["bunty"],
         "shots": [{"id": "01_bunty", "speaker": "bunty", "dialogue": "Haan bhai kya haal hai sab theek",
                    "background": "street", "min_seconds": 1.5},
                   {"id": "s02", "background": "street", "min_seconds": 2.0, "sfx": sfx}]}
    if fmt == 2:
        e["fps"] = 30
        for s in e["shots"]:
            s["cast"] = [{"who": "bunty"}]
    return e


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    import camera_gate as tool
    import soundfile as sf
    tmp = tmp_path_factory.mktemp("sndlib")
    root = lib_root(tmp)
    n = int(.3 * 48000)
    t = np.arange(n) / 48000
    a = (0.5 * np.sin(2 * np.pi * 660 * t) * np.exp(-t * 8)).astype(np.float32)
    add_sound(root, "test-boom", a)
    add_sound(root, "fahh-shout", a, category="meme", name="Fahh shout",
              origin={"kind": "copied", "copied_from": "Instagram reel @x"})
    add_sound(root, "door-cc", a, category="horror", name="Door",
              origin={"kind": "free-library", "licence": "cc-by", "source_name": "Freesound", "author": "ann",
                      "url": "https://freesound.org/s/1/", "credit": '"Door" by ann, CC BY 4.0'})
    add_sound(root, "rights-ok", a, category="meme",
              origin={"kind": "copied", "copied_from": "friend's reel",
                      "rights": {"override": True, "note": "my friend gave written permission"}})
    ad = tmp / "a"
    ad.mkdir()
    sf.write(str(ad / "01_bunty.wav"), tool.proof_voice("Haan bhai kya haal hai sab theek", "bunty", "01_bunty"), SR)
    return root, ad, tmp


def build(env, ep, levels=True):
    root, ad, tmp = env
    R = render.prepare(copy.deepcopy(ep), root)
    return R, render.build_audio(R, ad, True, str(tmp), levels=levels)


def first_on(a, thr=1e-4):
    return int(np.argmax(np.abs(a) > thr))


def test_library_sound_lands_on_the_sfx_stem_at_the_right_sample(env):
    R, A = build(env, _ep([{"sound": "test-boom", "at": 0.2, "gain_db": -3}]))
    t = A["starts"][1] + 0.2
    i = first_on(A["stems"]["sfx"])
    assert abs(i / SR - t) <= 0.001
    ev = [e for e in A["events"] if e["kind"] == "sfx"]
    assert ev == [{"kind": "sfx", "shot": 1, "name": "test-boom", "at": round(t, 4), "onset": round(t, 4),
                   "sound": "test-boom", "gain_db": -3}]
    assert A["sound"]["sounds"][0]["id"] == "test-boom" and not A["sound"]["cues"]
    mix = sum(A["stems"][k].astype(np.float64) for k in sound.STEMS)
    assert np.allclose(mix, A["mix"], atol=1e-5)


def test_gain_db_is_6db_lower(env):
    _, A0 = build(env, _ep([{"sound": "test-boom", "at": 0.2}]), levels=False)
    _, A6 = build(env, _ep([{"sound": "test-boom", "at": 0.2, "gain_db": -6}]), levels=False)
    p0, p6 = np.abs(A0["stems"]["sfx"]).max(), np.abs(A6["stems"]["sfx"]).max()
    assert abs(20 * np.log10(p0 / p6) - 6.0) < 0.05


def test_copied_sound_is_a_cue_with_room_made_in_the_beds(env):
    R, A = build(env, _ep([{"sound": "fahh-shout", "at": 0.5}]), levels=False)
    assert np.abs(A["stems"]["sfx"]).max() < 1e-6                   # nothing mixed in
    cues = A["sound"]["cues"]
    assert len(cues) == 1 and cues[0]["sound"] == "fahh-shout" and cues[0]["near"].startswith('Bunty: "Haan')
    t0 = A["starts"][1] + 0.5
    assert cues[0]["t0"] == round(t0, 3) and cues[0]["t1"] == round(t0 + 0.3, 3)
    assert any(e["kind"] == "cue" for e in A["events"])
    _, B = build(env, _ep([]), levels=False)                       # the same reel without the cue
    w = slice(int((t0 + .05) * SR), int((t0 + .25) * SR))
    amb_a = np.sqrt(np.mean(A["stems"]["ambience"][w] ** 2))
    amb_b = np.sqrt(np.mean(B["stems"]["ambience"][w] ** 2))
    assert 20 * np.log10(amb_b / amb_a) >= 6.0                      # the ambience is ducked over the cue


def test_rights_override_is_baked_and_cc_by_is_credited(env):
    _, A = build(env, _ep([{"sound": "rights-ok", "at": 0.2}, {"sound": "door-cc", "at": 1.0}]), levels=False)
    assert np.abs(A["stems"]["sfx"]).max() > 0.1 and not A["sound"]["cues"]
    assert A["sound"]["credits"] == ['"Door" by ann, CC BY 4.0']


def test_builtin_ids_of_another_genre_resolve(env):
    _, A = build(env, _ep([{"sound": "builtin.comedy.boing", "at": 0.2}, {"sound": "builtin.synth.thud", "at": 1}],
                          genre="horror"), levels=False)
    ons = [e for e in A["events"] if e["kind"] == "sfx"]
    assert [e["sound"] for e in ons] == ["builtin.comedy.boing", "builtin.synth.thud"]
    assert np.abs(A["stems"]["sfx"]).max() > 0.05


def test_existing_forms_are_unchanged(env):
    ep = _ep([{"name": "boing", "at": 0.3}, "pop", {"type": "thud", "at": 1.0, "gain": 0.5}])
    _, A = build(env, ep, levels=False)
    assert "cues" not in A["sound"] and "sounds" not in A["sound"]          # the plan gains keys only when used
    ev = [e for e in A["events"] if e["kind"] == "sfx"]
    assert [e["name"] for e in ev] == ["boing", "pop", None] and all("sound" not in e for e in ev)


def test_schema_checks(env):
    root = env[0]
    errs, _ = schema.check_episode(_ep([{"sound": "test-bom", "at": 0}]), root)
    assert any("'test-bom' is not in My sounds" in e and "Nearest: test-boom" in e for e in errs)
    errs, _ = schema.check_episode(_ep([{"sound": "test-boom", "name": "boing"}]), root)
    assert any("not both" in e for e in errs)
    errs, warns = schema.check_episode(_ep([{"sound": "fahh-shout"}]), root)
    assert not errs and any("not be in the video" in w for w in warns)
    errs, warns = schema.check_episode(_ep([{"name": "test-boom", "at": .2}]), root)
    assert not errs and any("write it as `sound: test-boom`" in w for w in warns)
    errs, _ = schema.check_episode(_ep([{"sound": "test-boom", "gain_db": 50}]), root)
    assert any("gain_db" in e for e in errs)
    _, warns = schema.check_episode(_ep([{"sound": "test-boom", "gain_db": -30}]), root)
    assert any("outside the usual" in w for w in warns)
    errs, _ = schema.check_episode(_ep([{"sound": "builtin.ambience.rain"}]), root)
    assert any("ambience bed" in e for e in errs)
    errs, _ = schema.check_episode(_ep([{"sound": "builtin.comedy.nope"}]), root)
    assert errs
    errs, _ = schema.check_episode(_ep([{"sound": "builtin.horror.sting"}]), root)
    assert not errs


def test_name_with_a_library_id_plays(env):
    _, A = build(env, _ep([{"name": "test-boom", "at": 0.2}]), levels=False)
    assert abs(first_on(A["stems"]["sfx"]) / SR - (A["starts"][1] + .2)) <= .001


def test_file_cannot_reach_the_library(env):
    root = env[0]
    with pytest.raises(audio.AudioError, match="not `file:`"):
        audio.resolve_asset("sounds/files/test-boom.wav", [], root=root)
    with pytest.raises(audio.AudioError, match="not `file:`"):
        audio.resolve_asset("jobs/tmp/x.wav", [], root=root)


def test_format1_mixes_library_sounds_and_lists_cues(env):
    ep = _ep([{"sound": "test-boom", "at": 0.2}, {"sound": "fahh-shout", "at": 1.0}], fmt=1)
    R, A = build(env, ep, levels=False)
    assert "stems" not in A and A["cues"][0]["sound"] == "fahh-shout"
    t = A["starts"][1] + .2
    seg = A["mix"][int((t - .05) * SR):int((t + .05) * SR)]
    assert np.abs(seg[int(.06 * SR):]).max() > 5 * np.abs(seg[:int(.04 * SR)]).max()


def test_render_writes_cue_and_credit_files(env, tmp_path):
    root, ad, _ = env
    ep = _ep([{"sound": "test-boom", "at": 0.2}, {"sound": "fahh-shout", "at": 1.0}, {"sound": "door-cc", "at": 1.5}])
    ep["resolution"] = "720x1280"
    out = tmp_path / "uncensored.part.mp4"
    r = render.render_episode(copy.deepcopy(ep), ad, out, root=root, censor=False, workers=1)
    cues = tmp_path / "uncensored.cues.txt"
    assert r["cue_count"] == 1 and Path(r["cues"]) == cues and cues.exists()
    txt = cues.read_text()
    assert txt.startswith("Sounds to add in the app: snd_lib (uncensored") and '"Fahh shout"' in txt
    assert "from: Instagram reel @x" in txt and "shot s02" in txt
    assert (tmp_path / "uncensored.credits.txt").read_text().count("CC BY") == 1
    plan = sound.load_plan(out)
    assert plan["cues"][0]["sound"] == "fahh-shout" and plan["credits"]
    rep = sound_gate.measure(out)
    assert rep["loudness"]["ok"] and rep["stems_sum"]["ok"]
    # measured in the final video: the library sound starts at its time
    import soundfile as sf
    sfx, sr = sf.read(str(sound.sound_path(out)[1] / "sfx.wav"))
    t = r["starts"][1] + 0.2
    assert abs(first_on(sfx, 1e-3) / sr - t) <= 0.002
    # a re-render without cues removes the stale files
    ep2 = _ep([{"sound": "test-boom", "at": 0.2}])
    ep2["resolution"] = "720x1280"
    r2 = render.render_episode(copy.deepcopy(ep2), ad, out, root=root, censor=False, workers=1)
    assert r2["cues"] is None and not cues.exists() and not (tmp_path / "uncensored.credits.txt").exists()


def test_render_fingerprint_changes_only_for_reels_with_library_sounds(env, monkeypatch):
    from app.api import pipeline
    from app.api.config import settings
    root = env[0]
    monkeypatch.setattr(settings, "root", root)
    plain = _ep([{"name": "boing"}])
    assert pipeline.render_expect(plain, {})["uncensored"]["sounds_sha"] is None
    used = _ep([{"sound": "test-boom"}])
    h1 = pipeline.render_expect(used, {})["uncensored"]["sounds_sha"]
    assert h1
    doc = soundlib.load_index(root)
    old = doc["sounds"]["test-boom"]["sha256"]
    doc["sounds"]["test-boom"]["sha256"] = "0" * 64
    soundlib.write_index(root, doc)
    try:
        assert pipeline.render_expect(used, {})["uncensored"]["sounds_sha"] != h1
    finally:
        doc["sounds"]["test-boom"]["sha256"] = old
        soundlib.write_index(root, doc)
    rec = {k: v for k, v in pipeline.render_expect(plain, {})["uncensored"].items() if k != "sounds_sha"}
    assert pipeline.render_matches(rec, pipeline.render_expect(plain, {})["uncensored"])   # old records still match
