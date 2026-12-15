"""Sound-library nits fixed in the UI polish build (engine untouched):
(a) a steady sound is labelled "Steady sound", not "Very short"; (b) Start at past the end says so in plain words;
(c) uploads never share a draft name; (e) unknown sound ids get a "did you mean"; (f) the R03 hint never offers a
copied (cue-only) sound as a stand-in."""
import os
import sys

import numpy as np
import pytest
import yaml

sys.path.insert(0, os.path.dirname(__file__))
from pack_fixtures import real_client, real_root  # noqa: E402,F401
from sound_fixtures import tone_wav  # noqa: E402

EP = {"id": "snd_ep", "title": "Sound test", "genre": "comedy", "language": "hinglish", "characters": ["bunty"],
      "shots": [{"id": "01_bunty", "speaker": "bunty", "dialogue": "Arre yaar", "background": "classroom"}]}


def hum_wav(path, seconds=3.0, sr=48000, freq=120.0, amp=0.3):
    """A steady hum: the same level from the first sample to the last (nothing to trim)."""
    import soundfile as sf
    t = np.arange(int(seconds * sr)) / sr
    a = (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), a, sr, subtype="PCM_16")
    return path


def post(c, *paths, offset=None, names=None):
    files = [("files", ((names or {}).get(p, p.name), p.read_bytes())) for p in paths]
    data = {"how": "upload"}
    if offset is not None:
        data["offset"] = str(offset)
    return c.post("/api/sounds/drafts", files=files, data=data)


# ------------------------------------------------------------------ (a) steady sound
def test_steady_hum_is_not_called_very_short(real_client, tmp_path):
    r = post(real_client, hum_wav(tmp_path / "fan_hum.wav"))
    assert r.status_code == 200, r.text
    d = r.json()["drafts"][0]
    assert "too_short" not in d["warnings"] and "steady" in d["warnings"]
    assert any(m.startswith("Steady sound") for m in d["messages"])
    assert not any("Very short" in m for m in d["messages"])


def test_a_real_click_is_still_very_short(real_client, tmp_path):
    import soundfile as sf
    a = np.zeros(48000, np.float32)
    a[24000:24000 + 480] = 0.8          # a 10 ms click in silence
    p = tmp_path / "click.wav"
    sf.write(str(p), a, 48000, subtype="PCM_16")
    d = post(real_client, p).json()["drafts"][0]
    assert "too_short" in d["warnings"] and "steady" not in d["warnings"]
    assert any("Very short sound" in m for m in d["messages"])


def test_relabel_helper_keeps_other_warnings():
    from app.api import sounds
    hum = (0.3 * np.sin(2 * np.pi * 120 * np.arange(96000) / 48000)).astype(np.float32)
    assert sounds.relabel_trim(["clipped", "too_short"], hum) == ["clipped", "steady"]
    assert sounds.relabel_trim(["too_short"], hum[:4800]) == ["too_short"]   # 0.1 s: really short
    assert sounds.relabel_trim(["quiet"], hum) == ["quiet"]


# ------------------------------------------------------------------ (b) Start at past the end
def test_start_at_after_the_end_says_so(real_client, tmp_path):
    p = tone_wav(tmp_path / "chappal.wav", seconds=0.6)
    r = post(real_client, p, offset=12)
    assert r.status_code == 400
    assert r.json()["detail"].startswith("Start at 12.0 s is after the end of this sound (0.6 s)")
    assert "decod" not in r.json()["detail"]


def test_start_at_in_minutes_reads_like_the_box(real_client, tmp_path):
    p = hum_wav(tmp_path / "long.wav", seconds=2.0)
    r = post(real_client, p, offset=75.5)
    assert r.status_code == 400 and "Start at 1:15.5 is after the end of this sound (2.0 s)" in r.json()["detail"]


def test_fmt_time():
    from app.api.sound_import import fmt_time
    assert fmt_time(8.4) == "8.4 s" and fmt_time(72.5) == "1:12.5" and fmt_time(600) == "10:00.0"


# ------------------------------------------------------------------ (c) unique draft names
def test_batch_of_generic_uploads_gets_unique_names(real_client, tmp_path):
    a = hum_wav(tmp_path / "a" / "recording.wav", freq=110)
    b = hum_wav(tmp_path / "b" / "recording.wav", freq=220)
    c = hum_wav(tmp_path / "c" / "IMG_0042.wav", freq=330)
    r = post(real_client, a, b, c)
    names = [d["suggest"]["name"] for d in r.json()["drafts"]]
    assert len(names) == 3 and len(set(names)) == 3, names
    assert all(n.startswith("Sound ") for n in names)
    # a later upload, while those drafts still wait, gets a fresh number too
    d = post(real_client, hum_wav(tmp_path / "d" / "audio.wav", freq=440)).json()["drafts"][0]
    assert d["suggest"]["name"] not in names


def test_same_word_names_get_a_number(real_client, tmp_path):
    a = hum_wav(tmp_path / "a" / "fahh.wav", freq=150)
    b = hum_wav(tmp_path / "b" / "fahh.wav", freq=250)
    names = [d["suggest"]["name"] for d in post(real_client, a, b).json()["drafts"]]
    assert names == ["Fahh", "Fahh 2"]


# ------------------------------------------------------------------ (e) did you mean
@pytest.fixture
def lib(real_client, tmp_path):
    (real_client.root / "episodes" / "snd_ep.yaml").write_text(yaml.safe_dump(EP, sort_keys=False))
    d = post(real_client, tone_wav(tmp_path / "chappal_slap.wav", noise=0.002)).json()["drafts"][0]
    r = real_client.post(f"/api/sounds/drafts/{d['draft_id']}/save", json={
        "name": "Chappal hit", "category": "hit", "tags": ["chappal"], "origin": {"kind": "own"},
        "edit": {"start": 0.1, "end": 0.55}})
    assert r.status_code == 201, r.text
    return real_client


def test_unknown_sound_id_suggests_the_nearest(lib):
    r = lib.post("/api/episodes/snd_ep/shots/01_bunty/sfx", json={"sound": "chappal-hitt", "at": 0.2})
    assert r.status_code == 404
    assert "Did you mean 'chappal-hit' (Chappal hit)?" in r.json()["detail"]
    assert r.json()["did_you_mean"]["id"] == "chappal-hit"
    r = lib.get("/api/sounds/chapal-hit")
    assert r.status_code == 404 and "Did you mean 'chappal-hit'" in r.json()["detail"]


def test_a_name_typed_as_an_id_still_gets_a_hint(lib):
    r = lib.post("/api/episodes/snd_ep/shots/01_bunty/sfx", json={"sound": "Chappal Hit", "at": 0.2})
    assert r.status_code == 400 and "Did you mean 'chappal-hit'" in r.json()["detail"]


def test_unknown_builtin_name_suggests_a_builtin(lib):
    r = lib.post("/api/episodes/snd_ep/shots/01_bunty/sfx", json={"name": "boingg", "at": 0.2})
    assert r.status_code == 404 and "Did you mean 'boing'" in r.json()["detail"]


def test_nothing_close_gives_the_plain_message(lib):
    r = lib.post("/api/episodes/snd_ep/shots/01_bunty/sfx", json={"sound": "zzqx-unrelated", "at": 0.2})
    assert r.status_code == 404 and "Did you mean" not in r.json()["detail"]


# ------------------------------------------------------------------ (f) R03 never suggests a copied sound
class _Voc:
    def __init__(self, mine):
        self.my_sounds = mine
        self.builtin_sounds = []
        self.v = {"sfx_types": ["tone"]}

    def sfx(self, genre):
        return {"boing": {}, "pop": {}}

    def sfx_any(self):
        return {}


def test_r03_hint_skips_cue_only_sounds():
    from app.api import pack_reel
    from app.api.pack_model import Ctx
    mine = {"fahh-shout": {"name": "Fahh shout", "tags": ["fahh", "shout", "meme"], "bake": "never"},
            "door-slam": {"name": "Door slam", "tags": ["door", "slam"], "bake": "yes"}}
    ctx = Ctx(voc=_Voc(mine))
    out = pack_reel.norm_sfx([{"name": "loud meme shout sting", "at": "1s"}], ctx, "shot 1", "comedy")
    assert out == []
    msg = next(i["msg"] for i in ctx.items if i["code"] == "R03")
    assert "is not available for comedy (dropped)" in msg
    assert "fahh-shout" not in msg and "door-slam" in msg


def test_fmt_time_never_rounds_two_different_times_to_one():
    from app.api.sound_import import fmt_time
    assert fmt_time(8.38) == "8.38 s" and fmt_time(8.4) == "8.4 s" and fmt_time(8.4031) == "8.4 s"
    assert fmt_time(72.55) == "1:12.55" and fmt_time(600) == "10:00.0"


# ------------------------------------------------------------------ both Story-card importers fill THIS reel
def _v3_zip(tmp_path):
    import zipfile
    sys.path.insert(0, os.path.dirname(__file__))
    from test_pack_v3 import LINES, mini
    p = tmp_path / "pack.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("bundle.txt", mini(LINES))
    return p


def test_import_pack_file_checks_a_v3_zip_into_this_reel(real_client, tmp_path):
    from app.api import pack_v3
    (real_client.root / "episodes" / "snd_ep.yaml").write_text(yaml.safe_dump(EP, sort_keys=False))
    z = _v3_zip(tmp_path)
    r = real_client.post("/api/episodes/import-pack", files={"file": ("pack.zip", z.read_bytes())},
                         data={"dry_run": "true", "overwrite": "true", "new_id": "snd_ep"})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["v3"] and pack_v3.load_pending(rep["pending_id"]).get("into") == "snd_ep"
    plan = pack_v3.plan_of(rep["pending_id"])[0]
    assert [ep["id"] for rr in plan.reels for ep in rr.episodes.values()] == ["snd_ep"]


def test_check_zip_with_into_fills_this_reel_and_refuses_an_unknown_reel(real_client, tmp_path):
    from app.api import pack_v3
    (real_client.root / "episodes" / "snd_ep.yaml").write_text(yaml.safe_dump(EP, sort_keys=False))
    z = _v3_zip(tmp_path)
    r = real_client.post("/api/packs/check-zip", files={"file": ("pack.zip", z.read_bytes())},
                         data={"into": "snd_ep"})
    assert r.status_code == 200, r.text
    assert pack_v3.load_pending(r.json()["pending_id"]).get("into") == "snd_ep"
    r = real_client.post("/api/packs/check-zip", files={"file": ("pack.zip", z.read_bytes())},
                         data={"into": "no_such_reel"})
    assert r.status_code == 404
    r = real_client.post("/api/packs/check-zip", files={"file": ("pack.zip", z.read_bytes())})
    assert r.status_code == 200 and not pack_v3.load_pending(r.json()["pending_id"]).get("into")


def test_a_pack_imported_before_still_fills_another_reel(real_client):
    """'Already imported' means the same pack into the same reels; into THIS (other) reel it is a new import, so
    the Story card's Paste AI pack never offers 'Open the reel it made' instead of filling the reel."""
    from test_pack_v3 import LINES, mini
    (real_client.root / "episodes" / "snd_ep.yaml").write_text(yaml.safe_dump(EP, sort_keys=False))
    rep = real_client.post("/api/packs/check", json={"text": mini(LINES)}).json()
    out = real_client.post("/api/packs/apply", json={"pending_id": rep["pending_id"], "mode": "new"}).json()
    assert out.get("episodes") and "snd_ep" not in out["episodes"]
    again = real_client.post("/api/packs/check", json={"text": mini(LINES)}).json()
    assert again["already_imported"] is True
    into = real_client.post("/api/packs/check", json={"text": mini(LINES), "into": "snd_ep"}).json()
    assert into["already_imported"] is False
