"""Sounds dialog (app/ui/studio_ui/dialogs_sound.py) under AppTest: /api/sounds*, /sfx, /shots and /cues go to a
small stub (recording every call); everything else goes to the fake API of test_ui_studio."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = str(ROOT / "app" / "ui" / "Home.py")
for p in (str(ROOT / "app" / "ui"), str(ROOT), os.path.dirname(__file__)):
    if p not in sys.path:
        sys.path.insert(0, p)

from streamlit.testing.v1 import AppTest  # noqa: E402

from studio_ui import api, dialogs_sound, recorder  # noqa: E402
from tests.e2e import fake_api  # noqa: E402
from test_ui_studio import _route, button, html, keys  # noqa: E402

META = {"categories": [{"id": c, "label": c.title(), "kind": "one-shot", "target": -18, "has_voice": c == "meme"}
                       for c in ("hit", "whoosh", "comedy", "meme", "other")],
        "licences": [{"id": "cc0", "label": "CC0", "bake": "yes", "credit": False},
                     {"id": "cc-by", "label": "CC BY", "bake": "yes", "credit": True},
                     {"id": "cc-by-nc", "label": "CC BY-NC", "bake": "never", "credit": False}],
        "sources": ["Freesound", "Other"], "origins": [], "limits": {"max_files": 50, "max_upload_mb": 500,
                                                                     "max_recording_s": 120},
        "speech_cleanup": {"available": False}, "denoise": ["off", "light", "strong"]}


def _row(sid, name, **kw):
    r = {"id": sid, "name": name, "category": "hit", "tags": ["slap"], "genres": [], "description": "",
         "duration": 0.4, "origin_kind": "own", "licence": None, "source_name": None, "copied_from": None,
         "rights_override": False, "bake": "yes", "credit_required": False, "has_voice": False,
         "ai_catalog": True, "gain_db": -3.0, "created": "2026-12-01T10:00:00.000", "used": 0, "builtin": False,
         "audition_only": False, "hint": None, "audio": f"/api/sounds/{sid}/audio"}
    r.update(kw)
    return r


class Stub:
    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.rows = [_row("chappal-hit", "Chappal hit", used=1),
                     _row("fahh-shout", "Fahh shout", origin_kind="copied", bake="never", copied_from="a reel",
                          category="meme"),
                     _row("builtin.comedy.boom", "boom", builtin=True, origin_kind="builtin", gain_db=0.0)]
        self.draft = {"draft_id": "d" * 16, "how": "upload", "original_name": "slap.mp3", "original_format": "mp3",
                      "duration": 1.5, "suggest": {"name": "Slap", "category": "hit", "tags": ["slap"],
                                                   "has_voice": False, "trim": [0.1, 0.9]},
                      "warnings": [], "messages": [], "duplicate_of": None, "replace": None, "edit": None,
                      "has_cleaned": False, "audio": f"/api/sounds/drafts/{'d' * 16}/audio?variant=source",
                      "peaks_url": f"/api/sounds/drafts/{'d' * 16}/peaks", "sound": None}
        self.drafts = [self.draft]
        self.save_status = 201
        self.trash: list[dict] = []
        self.missing: list[str] = []

    def __call__(self, method, path, kw):
        u = urlsplit(path)
        q = parse_qs(u.query)
        body = kw.get("json")
        self.calls.append((method, path, body if body is not None else {"data": kw.get("data"),
                                                                       "files": kw.get("files")}))
        p = u.path
        ok = lambda d, s=200: (s, "application/json", json.dumps(d).encode())  # noqa: E731
        if p == "/api/sounds/meta":
            return ok(META)
        if p == "/api/sounds" and method == "GET":
            rows = self.rows
            if q.get("q"):
                rows = [r for r in rows if q["q"][0] in r["id"]]
            if q.get("category"):
                rows = [r for r in rows if r["category"] in q["category"]]
            if q.get("origin"):
                rows = [r for r in rows if r["origin_kind"] in q["origin"][0].split(",")]
            return ok({"total": len(rows), "sounds": rows, "facets": {"tags": {"slap": 2}}})
        if p == "/api/sounds/drafts" and method == "GET":
            return ok({"drafts": self.drafts})
        if p == "/api/sounds/drafts" and method == "POST":
            return ok({"drafts": [self.draft], "errors": []})
        if p.startswith("/api/sounds/drafts/") and p.endswith("/peaks"):
            return ok({"duration": 1.5, "peaks": [[-0.5, 0.5]] * 50})
        if p.startswith("/api/sounds/drafts/") and p.endswith("/save"):
            if self.save_status == 409:
                return ok({"detail": "Already in My sounds as 'Chappal hit'",
                           "duplicate_of": {"id": "chappal-hit", "name": "Chappal hit"}}, 409)
            return ok({"sound": {"id": "slap", "name": body.get("name")}, "warnings": [], "messages": []}, 201)
        if p.startswith("/api/sounds/drafts/") and method == "GET":
            return ok(self.draft)
        if p == "/api/sounds/trash":
            return ok({"trash": self.trash, "days": 30})
        if p.endswith("/restore") and method == "POST":
            sid = p.split("/")[3]
            self.trash = [t for t in self.trash if t["id"] != sid]
            self.missing = [m for m in self.missing if m != sid]
            return ok({"id": sid})
        if p == "/api/sounds/chappal-hit" and method == "GET":
            return ok({**self.rows[0], "used_in": [{"ep": "demo", "title": "Class Group Disaster",
                                                    "shots": ["03"]}]})
        if p.startswith("/api/sounds/") and method == "DELETE":
            return ok({"deleted": p.rsplit("/", 1)[-1], "used_in": []})
        if p.startswith("/api/sounds/") and method == "PATCH":
            return ok({"sound": self.rows[0]})
        if p.endswith("/sfx") and method == "GET":
            return ok({"genre": "comedy", "sounds_missing": list(self.missing), "shots": [
                {"id": "01", "n": 1, "speaker": "Pappu", "dialogue": "Arre yaar", "sfx": [
                    {"i": 0, "kind": "sound", "sound": "chappal-hit", "name": None, "file": None,
                     "label": "Chappal hit", "at": 0.2, "gain_db": -3.0, "bake": "yes",
                     "playable_url": "/api/sounds/chappal-hit/audio"}]},
                {"id": "02", "n": 2, "speaker": "Bunty", "dialogue": "Kya hua", "sfx": []}]})
        if "/shots/" in p:
            return ok({"shot": "02", "sfx": [], "warnings": []})
        if p.endswith("/cues"):
            return ok({"cues": [{"t": 3.0}, {"t": 7.5}], "credits": [],
                       "cues_text": "01  00:03.0  Fahh shout\n02  00:07.5  Fahh shout\n", "credits_text": ""})
        return ok({"detail": "Not Found"}, 404)

    def find(self, method, prefix):
        return [c for c in self.calls if c[0] == method and c[1].startswith(prefix)]


@pytest.fixture
def snd(monkeypatch):
    def make(scenario="done", run=True, basic=True):
        if basic:
            monkeypatch.setenv("REEL_SOUND_RECORDER", "basic")
        fake = fake_api.Fake(scenario)
        stub = Stub()
        rest = _route(fake_api.make_app(fake))

        def transport(method, path, *, timeout=60, **kw):
            p = path.split("?")[0]
            if p.startswith("/api/sounds") or p.endswith(("/sfx", "/cues")) or "/shots/" in p:
                return stub(method, path, kw)
            return rest(method, path, timeout=timeout, **kw)
        monkeypatch.setattr(api, "transport", transport)
        at = AppTest.from_file(HOME, default_timeout=30)
        if run:
            at.run()
        return at, fake, stub
    return make


def ok(at):
    assert not at.exception, [e.value for e in at.exception]


def test_topbar_button_opens_library(snd):
    at, _, stub = snd()
    ok(at)
    b = button(at, "rs_sounds")
    assert b.label == "Sounds" and b.proto.type == "secondary"
    b.click().run()
    ok(at)
    d = at.session_state["dialog"]
    assert d["name"] == "sounds" and d["view"] == "library"
    assert at.session_state["snd_view"] == "Library"
    ks = keys(at._tree)
    assert "snd_row_chappal_hit" in ks and "snd_row_builtin_comedy_boom" in ks
    h = html(at)
    assert "Cue only" in h and "Built-in" in h and "Mine" in h and "used in 1 reel" in h
    assert stub.find("GET", "/api/sounds?")


def test_filters_send_the_right_query(snd):
    at, _, stub = snd()
    button(at, "rs_sounds").click().run()
    at.text_input(key="snd_q").set_value("chappal").run()
    ok(at)
    assert any("q=chappal" in c[1] for c in stub.find("GET", "/api/sounds?"))
    at.selectbox(key="snd_origin").set_value("copied").run()
    assert any("origin=copied" in c[1] and "q=chappal" in c[1] for c in stub.find("GET", "/api/sounds?"))
    at.selectbox(key="snd_sort").set_value("used").run()
    assert any("sort=used" in c[1] for c in stub.find("GET", "/api/sounds?"))


def test_episode_card_button_opens_this_reel(snd):
    at, _, stub = snd("record")
    ok(at)
    button(at, "edit_episode").click().run()
    button(at, "ep_sounds").click().run()
    ok(at)
    d = at.session_state["dialog"]
    assert d["name"] == "sounds" and d["view"] == "reel" and d["ep"] == "demo"
    assert at.session_state["snd_view"] == "This reel"
    assert "snd_shot_01" in keys(at._tree)
    h = html(at)
    assert 'Shot 1 · Pappu: &quot;Arre yaar&quot;' in h or 'Shot 1 · Pappu: "Arre yaar"' in h
    assert "snd-shot\">01 " not in h          # never the internal shot id
    # + Add sound -> Library with the shot preset
    button(at, "snd_addto_02").click().run()
    ok(at)
    assert at.session_state["snd_view"] == "Library" and at.session_state["snd"]["shot"] == "02"
    assert at.selectbox(key="snd_add_shot_chappal_hit").value == "02"


def test_add_to_reel_posts_the_right_body(snd):
    at, _, stub = snd("record")
    button(at, "rs_sounds").click().run()
    at.selectbox(key="snd_add_shot_chappal_hit").set_value("02")
    at.number_input(key="snd_add_at_chappal_hit").set_value(1.2)
    at.slider(key="snd_add_vol_chappal_hit").set_value(-6.0)
    button(at, "snd_add_go_chappal_hit").click().run()
    ok(at)
    posts = stub.find("POST", "/api/episodes/demo/shots/02/sfx")
    assert posts and posts[-1][2] == {"sound": "chappal-hit", "at": 1.2, "gain_db": -6.0}


def test_this_reel_edit_and_remove_send_expect(snd):
    at, _, stub = snd("record")
    button(at, "edit_episode").click().run()
    button(at, "ep_sounds").click().run()
    at.number_input(key="snd_at_01_0").set_value(0.5).run()
    button(at, "snd_save_01_0").click().run()
    ok(at)
    p = stub.find("PATCH", "/api/episodes/demo/shots/01/sfx/0")
    assert p and p[-1][2] == {"expect": {"sound": "chappal-hit"}, "at": 0.5, "gain_db": -3.0}
    button(at, "snd_rm_01_0").click().run()
    d = stub.find("DELETE", "/api/episodes/demo/shots/01/sfx/0")
    assert d and "expect_sound=chappal-hit" in d[-1][1]


def test_delete_shows_used_in_and_forces(snd):
    at, _, stub = snd()
    button(at, "rs_sounds").click().run()
    button(at, "snd_del_chappal_hit").click().run()
    ok(at)
    assert at.session_state["dialog"]["name"] == "sound_delete"
    h = html(at)
    assert "Used in: Class Group Disaster (shot 3)" in h and "03" not in h.split("Used in:")[1][:80]
    b = button(at, "snd_del_go")
    assert b.label == "Delete anyway"
    b.click().run()
    ok(at)
    dels = stub.find("DELETE", "/api/sounds/chappal-hit")
    assert dels and dels[-1][1].endswith("?force=true")
    assert at.session_state["dialog"]["name"] == "sounds"


def test_edit_view_saves_origin_and_needs_a_rights_note(snd):
    at, _, stub = snd()
    button(at, "rs_sounds").click().run()
    at.segmented_control(key="snd_view").set_value("Add sounds").run()
    ok(at)
    assert "snd_draft_" + "d" * 16 in keys(at._tree)
    button(at, "snd_edit_" + "d" * 16).click().run()
    ok(at)
    k = "d" * 10
    assert at.slider(key=f"snd_trim_{k}").value == (0.1, 0.9)
    assert "snd-wave" in html(at) and 'class="in"' in html(at)
    at.radio(key=f"snd_o_{k}").set_value("copied").run()
    at.text_input(key=f"snd_ocf_{k}").set_value("Fahhh meme reel").run()
    assert not button(at, f"snd_save_{k}").disabled            # copied without override: fine (cue only)
    at.checkbox(key=f"snd_or_{k}").check().run()
    assert button(at, f"snd_save_{k}").disabled                # override needs a note
    at.text_input(key=f"snd_orn_{k}").set_value("Bought on 2026-12-01 from the creator").run()
    assert not button(at, f"snd_save_{k}").disabled
    button(at, f"snd_save_{k}").click().run()
    ok(at)
    body = stub.find("POST", "/api/sounds/drafts/" + "d" * 16 + "/save")[-1][2]
    assert body["origin"] == {"kind": "copied", "copied_from": "Fahhh meme reel",
                              "rights": {"override": True, "note": "Bought on 2026-12-01 from the creator"}}
    assert body["edit"]["start"] == 0.1 and body["edit"]["end"] == 0.9 and body["category"] == "hit"
    assert body["name"] == "Slap" and body["allow_duplicate"] is False
    assert "draft" not in at.session_state["snd"]


def test_duplicate_save_offers_keep_both(snd):
    at, _, stub = snd()
    stub.save_status = 409
    button(at, "rs_sounds").click().run()
    at.session_state["snd"]["draft"] = "d" * 16
    at.run()
    k = "d" * 10
    button(at, f"snd_save_{k}").click().run()
    ok(at)
    assert "Already in My sounds as" in html(at)
    stub.save_status = 201
    button(at, f"snd_keep2_{k}").click().run()
    ok(at)
    assert stub.find("POST", "/api/sounds/drafts/" + "d" * 16 + "/save")[-1][2]["allow_duplicate"] is True


def test_basic_recorder_fallback(snd):
    at, _, _ = snd(basic=True)
    button(at, "rs_sounds").click().run()
    at.segmented_control(key="snd_view").set_value("Add sounds").run()
    ok(at)
    assert "Basic recorder" in "\n".join(c.value for c in at.caption)
    assert any(getattr(w, "key", None) == "snd_rec_basic" for w in at.get("audio_input"))


def test_recorder_component_keeps_processing_off():
    js = recorder.JS
    for c in ("echoCancellation: false", "noiseSuppression: false", "autoGainControl: false", "sampleRate: 48000",
              "channelCount: 1"):
        assert c in js
    assert "audioWorklet" in js and "setTriggerValue('take'" in js and "getSettings()" in js
    assert "Allow the microphone for 127.0.0.1" in js


def test_video_card_shows_the_cue_count(snd):
    at, _, stub = snd("done")
    ok(at)
    assert "2 copied sounds to add in the Instagram or YouTube editor" in html(at)
    assert stub.find("GET", "/api/episodes/demo/cues")


def test_parse_start_and_waveform():
    assert dialogs_sound.parse_start("1:30") == 90.0
    assert dialogs_sound.parse_start("") == 0.0
    assert dialogs_sound.parse_start("x") is None
    w = dialogs_sound.waveform_html([[-0.5, 0.5]] * 10, 1.0, 0.2, 0.6)
    assert w.count('class="in"') == 4 and w.count("<i ") == 10 and "<svg" not in w


def test_component_recorder_renders_without_errors(snd, monkeypatch):
    monkeypatch.delenv("REEL_SOUND_RECORDER", raising=False)
    at, _, _ = snd(basic=False)
    button(at, "rs_sounds").click().run()
    at.segmented_control(key="snd_view").set_value("Add sounds").run()
    ok(at)
    assert "rs-err" not in html(at)
