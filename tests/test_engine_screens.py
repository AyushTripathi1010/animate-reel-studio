"""Stage 0d: screens and portraits (engine/screens.py, engine/library/screens/*.yaml)."""
from __future__ import annotations

import os
import re
import sys

import cairo
import numpy as np
import pytest
import yaml

sys.path.insert(0, os.path.dirname(__file__))
from pack_fixtures import real_root  # noqa: E402,F401

from engine import ROOT, library, schema, screens, sound, stage2  # noqa: E402

CHARS = ["pappu", "mummy", "dadi", "bunty"]
CONTACTS = {"mummy": {"hinglish": "Maa", "english": "Mom", "hindi": "माँ"}, "_by": {"mummy": {"pappu": "Beta"}}}


def _ep(shots, language="hinglish", contacts=None):
    return {"format": 2, "id": "t", "title": "t", "genre": "comedy", "language": language, "characters": CHARS,
            "contacts": CONTACTS if contacts is None else contacts, "shots": shots}


def _shot(sid="01_pappu", **kw):
    s = {"id": sid, "speaker": sid.split("_", 1)[1], "dialogue": "Haan.", "location": "home",
         "cast": [{"who": sid.split("_", 1)[1]}]}
    s.update(kw)
    return s


def _pov(screen, sid="01_pappu", **kw):
    return _shot(sid, size="pov", pov={"mask": "phone", "of": sid.split("_", 1)[1], "screen": screen}, **kw)


def _prepare(tmp_path, ep):
    from engine import render
    p = tmp_path / "e.yaml"
    p.write_text(yaml.safe_dump(ep, allow_unicode=True), encoding="utf-8")
    R = render.prepare(p)
    return R, render.preview_lengths(R)


def _frame(R, ds, si=0, t=None, w=1080, h=1920, log=False):
    from engine import render
    d = ds[si]
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    tel = {}
    render.draw_full_frame(s, R, si, d * .6 if t is None else t, d, .3, 0, tel)
    recs = tel.get("texts") if log else None
    s.flush()
    a = np.ndarray((h, s.get_stride() // 4, 4), np.uint8, s.get_data())[:, :w, :3].copy()
    return a, recs


# ------------------------------------------------------------------ the registry
def test_screens_are_data_with_hosts_and_params():
    want = {"incoming-call", "on-call", "call-ended", "missed-calls", "notification", "lock-screen", "chat",
            "payment-done", "portrait"}
    assert want <= set(screens.ids())
    assert set(library.load("screens")) == set(screens.ids())
    for i in screens.ids():
        e = screens.get(i)
        assert e["summary"] and e["hosts"] and e["draw"], i
        for el in e["draw"]:
            kind = next(k for k in screens.KIND_ORDER if k in el)
            assert kind in screens.ELEMENTS, (i, el)
    assert screens.get("incoming-call")["params"]["caller"]["required"]


def test_screen_names_alias_and_nearest_match():
    assert screens.resolve_id("incoming-call") == ("incoming-call", "exact")
    assert screens.resolve_id("ringing")[0] == "incoming-call"
    assert screens.resolve_id("family-photo")[0] == "portrait"
    assert screens.resolve_id("incomming-cal")[0] == "incoming-call"
    assert screens.resolve_id("paymnt-done")[0] == "payment-done"
    assert screens.resolve_id("zzzz-qqqq")[0] is None


def test_no_brand_words_in_screens():
    brands = re.compile(r"whats ?app|iphone|apple|samsung|gpay|google|phonepe|paytm|android|ios\b|telegram|"
                        r"instagram|youtube|facebook|truecaller", re.I)
    for f in sorted((ROOT / "engine" / "library" / "screens").glob("*.yaml")):
        assert not brands.search(f.read_text(encoding="utf-8")), f.name


# ------------------------------------------------------------------ names from the reel
def test_contact_names_per_reel_language_and_owner():
    R = {"ep": _ep([]), "chars": {"mummy": {"name": "Mummy"}, "pappu": {"name": "Pappu"},
                                   "dadi": {"name": "Dadi"}}}
    assert screens.contact_name("mummy", R) == "Maa"
    assert screens.contact_name("mummy", R, language="hindi") == "माँ"
    assert screens.contact_name("mummy", R, language="english") == "Mom"
    assert screens.contact_name("dadi", R) == "Dadi"                      # default: the character's yaml name
    assert screens.contact_name("pappu", R, owner="mummy") == "Beta"      # how Mummy saved Pappu
    assert screens.contact_name("pappu", R, owner="dadi") == "Pappu"
    assert screens.contact_name("Boss", R) == "Boss"                      # a name with no character
    # a Hinglish reel reads hinglish, then english (Latin), then hindi
    assert screens.pick_lang({"hindi": "पापा", "english": "Papa"}, "hinglish") == "Papa"
    assert screens.pick_lang({"hindi": "पापा", "english": "Papa"}, "hindi") == "पापा"


# ------------------------------------------------------------------ schema
def test_schema_checks_screens_contacts_and_photos():
    ep = _ep([_pov({"screen": "incomming-call", "caller": "mummy", "answr": "1.2s"}),
              _shot("02_pappu", size="medium", cast=[{"who": "pappu", "gesture": "texting",
                                                      "held": {"item": "phone", "screen": {"screen": "chat",
                                                                                           "with": "mummy",
                                                                                           "messages": []}}}]),
              _shot("03_pappu", bg={"photo": ["dadi", "pappu", "mummy", "bunty", "riya"]}),
              _shot("04_pappu", size="pov", pov={"mask": "binoculars", "screen": {"screen": "chat"}})])
    e, w = schema.check_episode(ep, ROOT)
    assert not e, e
    assert any("screen 'incomming-call' read as 'incoming-call'" in x for x in w), w
    assert any("no param 'answr'" in x and "answer" in x for x in w), w
    assert any("reads as bars at size medium" in x for x in w), w
    assert any("at most 4 characters" in x for x in w), w
    assert any("a pov screen needs mask: phone" in x for x in w), w
    e, _ = schema.check_episode(_ep([_pov({"screen": "nothing-like-this"})]), ROOT)
    assert any("unknown screen" in x for x in e), e
    e, _ = schema.check_episode(_ep([_pov({"screen": "incoming-call", "caller": "mummy", "answer": "soon"})]), ROOT)
    assert any("is not a time" in x for x in e), e
    e, _ = schema.check_episode(_ep([_shot()], contacts=["Maa"]), ROOT)
    assert any("contacts must be a mapping" in x for x in e), e


# ------------------------------------------------------------------ drawing
def _safe_px(w=1080, h=1920):
    x0, y0, x1, y1 = stage2.SAFE
    k = w / 720.0
    return x0 * k, y0 * k, x1 * k, y1 * k


@pytest.mark.parametrize("language,name", [("hinglish", "Maa"), ("hindi", "माँ"), ("english", "Mom")])
def test_incoming_call_name_is_readable_in_the_safe_box(tmp_path, language, name):
    R, ds = _prepare(tmp_path, _ep([_pov({"screen": "incoming-call", "caller": "mummy"})], language))
    _, recs = _frame(R, ds, log=True)
    sx0, sy0, sx1, sy1 = _safe_px()
    hit = [r for r in recs if r["src"] == "screen" and r["text"] == name]
    assert hit, recs
    for r in recs:
        assert r["px"] >= 56 - .5, r
        x0, y0, x1, y1 = r["box"]
        assert sx0 - 1 <= x0 and x1 <= sx1 + 1 and sy0 - 1 <= y0 and y1 <= sy1 + 1, r


def test_caller_face_is_drawn_from_the_rig(tmp_path):
    a, _ = _frame(*_prepare(tmp_path, _ep([_pov({"screen": "incoming-call", "caller": "mummy"})])))
    b, _ = _frame(*_prepare(tmp_path, _ep([_pov({"screen": "incoming-call", "caller": "Boss"})])))
    assert not np.array_equal(a, b)
    # the avatar circle (canvas 180, 190, r 72) holds many colours for a face, few for initials
    R, _ = _prepare(tmp_path, _ep([_pov({"screen": "incoming-call", "caller": "mummy"})]))
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 200)
    c = cairo.Context(s)
    screens.frame(R, 0, .5, 2.0)
    assert screens.portrait(c, "mummy", (0, 0, 200, 200), "happy", "circle")
    s.flush()
    px = np.ndarray((200, s.get_stride() // 4, 4), np.uint8, s.get_data())[:, :200, :3]
    assert len(np.unique(px.reshape(-1, 3), axis=0)) > 40


def test_answer_switches_to_on_call_with_a_timer(tmp_path):
    R, ds = _prepare(tmp_path, _ep([_pov({"screen": "incoming-call", "caller": "mummy", "answer": "1.0s"},
                                        min_seconds=3.0)]))
    d = ds[0]
    res = screens.resolve(R["shots"][0]["pov"]["screen"], R, "pappu")
    assert screens.state_at(res, .5, d, R)[0]["id"] == "incoming-call"
    on, sw = screens.state_at(res, 2.5, d, R)
    assert on["id"] == "on-call" and abs(sw - 1.0) < 1e-6
    _, recs = _frame(R, ds, t=2.5, log=True)
    texts = [r["text"] for r in recs]
    assert "00:01" in texts and "Maa" in texts, texts
    _, recs = _frame(R, ds, t=.5, log=True)
    assert "Incoming call" in [r["text"] for r in recs]


def test_every_screen_draws_in_the_pov_phone(tmp_path):
    specs = [{"screen": "on-call", "caller": "mummy", "elapsed": 63},
             {"screen": "call-ended", "caller": "mummy", "declined": True},
             {"screen": "missed-calls", "calls": [{"from": "mummy", "count": 27}, {"from": "Boss", "count": 2}]},
             {"screen": "notification", "title": "mummy", "text": "Ghar kab aaoge?"},
             {"screen": "lock-screen", "notes": [{"title": "dadi", "text": "Jaldi aao"}], "photo": ["pappu"]},
             {"screen": "chat", "with": "Family", "group": True,
              "messages": [{"from": "mummy", "text": "Khana kha liya?"}, {"from": "dadi", "text": "Jaldi aao"},
                           {"from": "me", "text": "Haan!!"}]},
             {"screen": "payment-done", "amount": 1500, "to": "bunty"},
             {"screen": "portrait", "of": ["mummy", "dadi"]}]
    want = [["Maa", "01:04"], ["Maa", "Call declined"], ["Maa (27)", "Boss (2)"], ["Maa", "Ghar kab aaoge?"],
            ["Dadi", "Jaldi aao"], ["Family", "Maa", "Dadi", "Haan!!"], ["₹1,500", "Paid to Bunty"], []]
    shots = [_pov(sp, f"{j + 1:02d}_pappu") for j, sp in enumerate(specs)]
    R, ds = _prepare(tmp_path, _ep(shots))
    blank = None
    for j, w in enumerate(want):
        a, recs = _frame(R, ds, j, t=ds[j] - .05, w=360, h=640, log=True)
        texts = [r["text"] for r in recs]
        for x in w:
            assert x in texts, (specs[j]["screen"], x, texts)
        if blank is None:
            blank = a
        else:
            assert not np.array_equal(a, blank)


def test_held_phone_shows_symbols_in_a_medium_and_text_in_an_insert(tmp_path):
    held = {"item": "phone", "screen": {"screen": "incoming-call", "caller": "mummy"}}
    R, ds = _prepare(tmp_path, _ep([
        _shot(size="medium", cast=[{"who": "pappu", "gesture": "texting", "held": held}]),
        _shot("02_pappu", size="insert", focus={"who": "pappu", "part": "item"},
              cast=[{"who": "pappu", "gesture": "hold", "held": held}]),
        _shot("03_pappu", size="medium", cast=[{"who": "pappu", "gesture": "texting", "held": "phone"}]),
        _shot("04_pappu", size="medium", cast=[{"who": "pappu", "gesture": "phone", "held": held}])]))
    a, recs = _frame(R, ds, 0, log=True)
    assert not [r for r in recs if r["src"] == "screen"], recs            # bars, not text
    b, _ = _frame(R, ds, 2)
    assert not np.array_equal(a, b)                                      # the live screen differs from the plain one
    _, recs = _frame(R, ds, 1, log=True)
    hit = [r for r in recs if r["src"] == "screen" and r["text"] == "Maa"]
    assert hit and min(r["px"] for r in hit) >= 56, recs
    _frame(R, ds, 3)                                                     # at the ear: draws (a lit screen edge)


def test_family_photo_and_tv_portrait(tmp_path):
    R, ds = _prepare(tmp_path, _ep([
        _shot(size="wide"),
        _shot("02_pappu", size="wide", bg={"photo": ["dadi", "pappu", "mummy", "bunty"]}),
        _shot("03_pappu", size="wide", bg={"shift": -1100}),
        _shot("04_pappu", size="wide", bg={"shift": -1100, "tv": ["mummy"]})]))
    a, _ = _frame(R, ds, 0, w=360, h=640)
    b, _ = _frame(R, ds, 1, w=360, h=640)
    assert not np.array_equal(a, b)
    c, _ = _frame(R, ds, 2, w=360, h=640)
    d, _ = _frame(R, ds, 3, w=360, h=640)
    assert not np.array_equal(c, d)
    from engine import locations
    pc = {"piece": "frame", "name": "photo", "base": "photo", "prm": {"kind": "photo"}}
    assert locations.screen_override(pc, {"photo": ["dadi", "mummy"]}) == {"photo": ["dadi", "mummy"]}
    assert locations.screen_override(pc, {"photo": {"of": ["dadi"], "mood": "sad"}}) == {"photo": ["dadi"],
                                                                                           "mood": "sad"}
    tv = {"piece": "tv", "name": "tv", "base": "tv", "prm": {}}
    assert locations.screen_override(tv, {"tv": "mummy"})["screen"] == {"screen": "portrait", "of": ["mummy"]}


def test_frame_piece_param_photo_draws_named_faces():
    from engine import pieces
    assert pieces.PIECES["frame"]["params"]["photo"] == "cast"
    assert pieces._photo_cast({"prm": {"photo": "dadi"}}) == ["dadi"]
    assert pieces._photo_cast({"prm": {"photo": ["a", "b", "c", "d", "e"]}}) == ["a", "b", "c", "d"]


# ------------------------------------------------------------------ sounds
def test_phone_ui_sounds(tmp_path):
    R, ds = _prepare(tmp_path, _ep([
        _pov({"screen": "incoming-call", "caller": "mummy", "answer": "1.2s"}, min_seconds=2.5),
        _pov({"screen": "chat", "with": "mummy", "messages": [{"from": "mummy", "text": "Hi", "at": "0.3s"},
                                                               {"from": "me", "text": "Haan", "at": "0.9s"}]},
             "02_pappu"),
        _pov({"screen": "payment-done", "amount": 500, "to": "bunty", "at": "0.2s"}, "03_pappu"),
        _pov({"screen": "incoming-call", "caller": "mummy", "ring": "vibrate", "decline": "1.0s"}, "04_pappu"),
        _pov({"screen": "notification", "title": "mummy", "text": "Hi", "at": "0.4s"}, "05_pappu")]))
    ev = [[(round(t, 2), k, i) for t, k, _f, i in sound.screen_events(R, s, ds[j])] for j, s in
          enumerate(R["shots"])]
    assert ev[0][0] == (0.0, "ringtone", {"until": 1.2}) and (1.2, "connect", {}) in ev[0]
    assert [k for _t, k, _i in ev[1]] == ["msg-in", "msg-out"]
    assert ev[2] == [(0.2, "pay-ok", {})]
    assert ev[3][0][1] == "phone-buzz" and ev[3][0][2]["until"] == 1.0 and (1.0, "call-end", {}) in ev[3]
    assert ev[4] == [(0.4, "ping", {})]
    rng = np.random.default_rng(0)
    for _t, k, f, _i in [e for s, d in zip(R["shots"], ds) for e in sound.screen_events(R, s, d)]:
        a = f(rng)
        assert a.dtype == np.float32 and len(a) and np.isfinite(a).all() and np.abs(a).max() < 1.0, k


# ------------------------------------------------------------------ the pack importer
def test_pack_import_reads_screens_contacts_and_photos(real_root):
    from test_pack_v3 import episodes, mini
    from app.api import pack_v3
    reel = ("locations: [home]\ncontacts: {Mummy: {hinglish: Maa, hindi: \"माँ\"}, pappu: \"Beta\"}\n"
            "shots:\n"
            "  - {speaker: pappu, text: \"Maa ka phone!\", size: pov,"
            " pov: {mask: phone, of: pappu, screen: {screen: incomming-call, caller: Mummy, answr: \"1.2s\"}}}\n"
            "  - {speaker: pappu, text: \"Haan Maa.\", cast: [{who: pappu, gesture: texting,"
            " held: {item: phone, screen: {screen: chatt, with: Boss, messages: [{from: them, text: \"Kal aana\"}]}}}]}\n"
            "  - {speaker: pappu, text: \"Sab yahin hain.\", photo: [dadi, pappu], tv: [mummy]}\n"
            "  - {speaker: pappu, text: \"Kya?\", size: pov, pov: {mask: phone, screen: {screen: hologram-call}}}\n")
    rep = pack_v3.submit_text(mini(reel))
    assert rep["status"] == "ok", rep["items"]
    msgs = [i["msg"] for i in rep["items"]]
    ep = episodes(rep)["hinglish"]
    s0, s1, s2, s3 = ep["shots"]
    assert s0["pov"]["screen"] == {"screen": "incoming-call", "caller": "mummy", "answer": "1.2s"}, s0["pov"]
    sc = s1["cast"][0]["held"]["screen"]
    assert sc["screen"] == "chat" and sc["with"] == "Boss"
    assert s2["bg"]["photo"] == ["dadi", "pappu"] and s2["bg"]["tv"] == {"screen": "portrait", "of": ["mummy"]}
    assert "screen" not in s3["pov"]
    assert ep["contacts"]["mummy"] == {"hinglish": "Maa", "hindi": "माँ"} and ep["contacts"]["pappu"] == "Beta"
    assert {"mummy", "dadi"} <= set(ep["characters"])                       # faces on screens load their rigs
    assert any("screen 'incomming-call' -> 'incoming-call'" in m for m in msgs), msgs
    assert any("param 'answr' -> 'answer'" in m for m in msgs), msgs
    assert any("hologram-call" in m and "not in the catalog" in m for m in msgs), msgs
    e, _ = schema.check_episode(ep, real_root)
    assert not e, e


def test_pack_import_snaps_people_on_screens(real_root):
    """Gate: a character id misspelt inside a screen snaps to the nearest character (photo / portrait `of` always;
    caller / from / with / title when written like an id or a name 1-2 edits away), with an import report item;
    contact words and the reel's own contacts stay as written."""
    from test_pack_v3 import episodes, mini
    from app.api import pack_v3
    reel = ("locations: [home]\ncontacts: {principal: {hinglish: Boss, hindi: \"बॉस\"}, papa_boss: Papa}\n"
            "shots:\n"
            "  - {speaker: pappuu, text: \"Boss ka phone!\", size: pov,"
            " pov: {mask: phone, of: pappu, screen: {screen: incoming-cal, callr: principl}}}\n"
            "  - {speaker: pappu, text: \"Itne call?\", size: pov, pov: {mask: phone, of: pappu, screen:"
            " {screen: missed-calls, calls: [{from: mumy, count: 3}, {from: Papa}, {from: papa_boss}]}}}\n"
            "  - {speaker: pappu, text: \"Sab yahin hain.\", photo: [principl, riya], tv: [mumy]}\n"
            "  - {speaker: pappu, text: \"Kaun?\", size: pov, pov: {mask: phone, of: pappu, screen: {screen: chat,"
            " with: Riyaa, messages: [{from: them, text: \"Hi\"}, {from: me, text: \"Haan\"}]}}}\n"
            "  - {speaker: pappu, text: \"Kaun?\", photo: [zzqx]}\n")
    rep = pack_v3.submit_text(mini(reel))
    assert rep["status"] == "ok", rep["items"]
    msgs = [i["msg"] for i in rep["items"]]
    ep = episodes(rep)["hinglish"]
    s0, s1, s2, s3, s4 = ep["shots"]
    assert s0["pov"]["screen"] == {"screen": "incoming-call", "caller": "principal"}, s0["pov"]
    assert [r["from"] for r in s1["pov"]["screen"]["calls"]] == ["mummy", "Papa", "papa_boss"]
    assert s2["bg"]["photo"] == ["principal", "riya"]
    assert s2["bg"]["tv"] == {"screen": "portrait", "of": ["mummy"]}
    assert s3["pov"]["screen"]["with"] == "riya"
    assert [m["from"] for m in s3["pov"]["screen"]["messages"]] == ["them", "me"]
    assert s4["bg"]["photo"] == ["zzqx"]
    assert {"principal", "mummy", "riya"} <= set(ep["characters"])
    for want in ("caller 'principl' -> character 'principal'", "from 'mumy' -> character 'mummy'",
                 "photo 'principl' -> character 'principal'", "with 'Riyaa' -> character 'riya'",
                 "photo 'zzqx' is not a character"):
        assert any(want in m for m in msgs), (want, msgs)
    e, w = schema.check_episode(ep, real_root)
    assert not e, e
    assert not any("principl" in x or "mumy" in x for x in w), w


def test_tv_picture_is_framed_clear_of_the_cast(tmp_path):
    """Gate: a shot that shows the TV gets it in frame and clear of every figure (the camera pans the set: the home
    TV is off frame at rest; at shift -1100 the speaker's head covered it). The lace cover folds back over the top
    bezel so it never cuts a head on the screen."""
    from engine import framing, locations
    R, ds = _prepare(tmp_path, _ep([
        _shot(size="wide", bg={"tv": {"screen": "portrait", "of": ["mummy", "dadi"]}}),
        _shot("02_pappu", size="wide", bg={"shift": -1100, "tv": ["mummy", "dadi"]},
              cast=[{"who": "pappu", "position": "left"}]),
        _shot("03_pappu", size="wide", bg={"shift": -1100})]))
    for si in range(3):
        _frame(R, ds, si, w=180, h=320)
    cams = {k[0]: v for k, v in R["_framing"].items()}
    assert cams[0].pic_why == "panned" and cams[0].pic_shift is not None      # brought into the frame
    assert cams[1].pic_why in ("clear", "panned") and abs((cams[1].pic_shift or -1100) + 1100) <= framing.PIC_PAN
    assert cams[2].pic_why is None and cams[2].pic_shift is None               # no picture asked: the set is as before
    pics = locations.picture_pieces("home", {"tv": ["mummy"]})
    assert [p["id"] for p in pics] == ["tv"] and pics[0]["box"][1] > 420      # the screen, below the bezel
    # the folded cover: the screen's top rows are the portrait, not lace
    import cairo as _c
    from engine import pieces as P
    s = _c.ImageSurface(_c.FORMAT_RGB24, 220, 200)
    c = _c.Context(s)
    c.set_source_rgb(1, 1, 1); c.paint()
    K = type("K", (), {"lw": 3.0, "pal": {"wall": "e8d5b0"}, "t": 0.0})()
    p = {"piece": "tv", "x": 110, "y": 180, "w": 170, "h": 140, "c1": "2c2c34", "c2": "6fb3d8",
         "prm": {"on": True, "cover": True, "screen": {"screen": "portrait", "of": ["mummy"], "bg": "00ff00"}}}
    P._tv(c, p, K)
    s.flush()
    a = np.ndarray((200, s.get_stride() // 4, 4), np.uint8, s.get_data())[:, :220, :3]
    row = a[40 + 12 + 3, 25 + 12 + 4: 195 - 12 - 4]                            # 3 px under the screen's top edge
    assert (row[:, 1] > 200).mean() > .5 and (row[:, 0] < 60).mean() > .5, row[:6]   # green portrait bg, no lace


def test_hinglish_reel_never_shows_a_hindi_only_contact():
    R = {"ep": {"language": "hinglish", "contacts": {"riya": {"hindi": "रिया दीदी"}, "boss": {"hindi": "बॉस"},
                                                      "mummy": {"hinglish": "Maa", "hindi": "माँ"}}},
         "chars": {"riya": {"name": "Riya"}, "mummy": {"name": "Mummy"}}}
    assert screens.contact_name("riya", R) == "Riya"                 # the yaml name, not Devanagari
    assert screens.contact_name("mummy", R) == "Maa"
    assert screens.contact_name("boss", R) == "बॉस"                  # no character to fall back on: as written
    R["ep"]["language"] = "hindi"
    assert screens.contact_name("riya", R) == "रिया दीदी"


def test_insert_on_a_held_phone_reads_the_screen(tmp_path):
    """Gate: `size: insert` + focus on the held phone frames the phone big (about half the frame width, the whole
    phone in the safe box) and no thumb crosses its screen."""
    R, ds = _prepare(tmp_path, _ep([
        _shot(size="insert", focus={"who": "pappu", "part": "item"},
              cast=[{"who": "pappu", "gesture": "texting",
                     "held": {"item": "phone", "screen": {"screen": "incoming-call", "caller": "mummy"}}}])]))
    from engine import render
    d = ds[0]
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, 1080, 1920)
    tel = {}
    render.draw_full_frame(s, R, 0, d * .6, d, .3, 0, tel)
    key = tel["chars"][0]["key"]
    assert (key[2] - key[0]) / 1080 >= .45, key
    assert key[0] >= 65 - 2 and key[2] <= 950 + 2 and key[1] >= 269 - 2 and key[3] <= 1248 + 2, key
    name = [r for r in tel["texts"] if r["text"] == "Maa"]
    assert name and name[0]["px"] >= 56
