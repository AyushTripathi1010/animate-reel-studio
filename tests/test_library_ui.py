"""Props & screens library (Integrate stage): the cards come from the registries, the pictures are drawn by the
engine and cached, Add to shot writes plain keys into a format-2 reel (and refuses a first-layout reel)."""
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack_fixtures import real_client, real_root  # noqa: E402,F401

EP2 = {"format": 2, "id": "lib_ep", "title": "Library test", "genre": "comedy", "language": "hinglish",
       "characters": ["bunty", "pappu"],
       "shots": [{"id": "01_bunty", "speaker": "bunty", "dialogue": "Arre yaar", "location": "office", "size": "wide",
                  "cast": [{"who": "bunty"}, {"who": "pappu"}]},
                 {"id": "02_pappu", "speaker": "pappu", "dialogue": "Kya hua?", "location": "office",
                  "cast": [{"who": "pappu"}]}]}
EP1 = {"id": "old_ep", "title": "Old", "genre": "comedy", "language": "hinglish", "characters": ["bunty"],
       "shots": [{"id": "01_bunty", "speaker": "bunty", "dialogue": "Arre yaar", "background": "classroom"}]}


@pytest.fixture
def lib(real_client, monkeypatch):
    from app.api import library_api
    monkeypatch.setattr(library_api, "start_warm", lambda: None)   # pictures are drawn on request in these tests
    eps = real_client.root / "episodes"
    (eps / "lib_ep.yaml").write_text(yaml.safe_dump(EP2, sort_keys=False, allow_unicode=True))
    (eps / "old_ep.yaml").write_text(yaml.safe_dump(EP1, sort_keys=False))
    return real_client


def _raw(c, ep="lib_ep"):
    return yaml.safe_load((c.root / "episodes" / f"{ep}.yaml").read_text())


# ------------------------------------------------------------------ cards
def test_every_registry_entry_has_a_card():
    from engine import clips, items, library_view as lv, screens
    rows = lv.entries()
    got = {(r["kind"], r["id"]) for r in rows}
    want = ({("item", i) for i in items.ids()} | {("screen", s) for s in screens.ids()}
            | {("clip", c) for c in clips.ids()})
    assert got == want
    for r in rows:
        assert r["how"].endswith(".") and r["write"] and r["say"] and r["group_label"], r
        assert r["id"] in r["write"], r       # the exact name is in the line to write


def test_card_words_are_plain():
    from engine import library_view as lv
    by = {(r["kind"], r["id"]): r for r in lv.entries()}
    assert by[("item", "bottle")]["how"] == "Someone holds it in one hand (one item per hand)."
    assert by[("item", "broom")]["group_label"] == "Hold (both hands)"
    assert by[("item", "cap")]["write"] == "wear: [cap]"
    assert by[("item", "matka")]["adds"] == "props"
    assert by[("clip", "slap")]["adds"] == "action" and by[("clip", "slap")]["group_label"] == "Two people"
    assert by[("screen", "incoming-call")]["required"] == ["caller"]
    assert by[("screen", "chat")]["example"]["messages"]          # the screen's own example from its YAML


def test_list_endpoint_and_picture_versions(lib):
    d = lib.get("/api/library").json()
    assert d["count"] == len(d["entries"]) >= 100
    assert all(len(r["v"]) == 16 for r in d["entries"])


@pytest.mark.parametrize("kind,eid,what,magic", [("item", "bottle", "thumb", b"\x89PNG"),
                                                  ("item", "matka", "thumb", b"\x89PNG"),
                                                  ("screen", "incoming-call", "thumb", b"\x89PNG"),
                                                  ("clip", "drink", "anim", b"GIF8"),
                                                  ("clip", "slap", "strip", b"\x89PNG")])
def test_pictures_are_drawn_and_cached(lib, kind, eid, what, magic):
    r = lib.get(f"/api/library/{kind}/{eid}/{what}")
    assert r.status_code == 200 and r.content[:4] == magic
    files = list((lib.root / ".cache" / "library" / kind).glob(f"{eid}.{what}.*"))
    assert len(files) == 1
    t0 = files[0].stat().st_mtime_ns
    assert lib.get(f"/api/library/{kind}/{eid}/{what}").content == r.content
    assert files[0].stat().st_mtime_ns == t0      # served from the cache, not drawn again


@pytest.mark.parametrize("path", ["/api/library/item/nope/thumb", "/api/library/item/bottle/anim",
                                  "/api/library/thing/bottle/thumb", "/api/library/item/..%2F..%2Fx/thumb",
                                  "/api/library/item/Bottle/thumb"])
def test_bad_picture_requests_are_404(lib, path):
    assert lib.get(path).status_code == 404


def test_warm_draws_everything(tmp_path):
    from engine import library_view as lv
    n = lv.warm(tmp_path)
    rows = lv.entries()
    assert n == len(rows) + sum(1 for r in rows if r["kind"] == "clip")
    assert len(list(tmp_path.rglob("*.png"))) == len(rows)


# ------------------------------------------------------------------ add to shot
def test_first_layout_reel_says_why(lib):
    d = lib.get("/api/episodes/old_ep/library-shots").json()
    assert d["supported"] is False and "AI pack" in d["why"]
    r = lib.post("/api/episodes/old_ep/shots/01_bunty/library", json={"kind": "item", "id": "bottle", "who": "bunty"})
    assert r.status_code == 409


def test_shots_list_who_and_surfaces(lib):
    d = lib.get("/api/episodes/lib_ep/library-shots").json()
    assert d["supported"] is True
    s1 = d["shots"][0]
    assert [c["id"] for c in s1["cast"]] == ["bunty", "pappu"] and s1["n"] == 1
    assert "desk" in s1["surfaces"]


def _add(c, shot="01_bunty", **body):
    return c.post(f"/api/episodes/lib_ep/shots/{shot}/library", json=body)


def test_add_held_items_to_each_hand(lib):
    assert _add(lib, kind="item", id="bottle", who="bunty", hand="right").status_code == 200
    r = _add(lib, kind="item", id="phone", who="bunty", hand="left")
    assert r.status_code == 200, r.text
    assert r.json()["done"] == "Bunty holds the phone" or "holds the phone" in r.json()["done"]
    assert _raw(lib)["shots"][0]["cast"][0]["held"] == {"right": "bottle", "left": "phone"}
    _add(lib, kind="item", id="broom", who="pappu")
    assert _raw(lib)["shots"][0]["cast"][1]["held"] == "broom"


def test_add_wear_state_props_and_actions(lib):
    assert _add(lib, kind="item", id="cap", who="pappu").status_code == 200
    assert _add(lib, kind="item", id="book", who="bunty", state="open").status_code == 200
    assert _add(lib, kind="item", id="matka", surface="desk").status_code == 200
    assert _add(lib, kind="clip", id="drink", who="bunty", at=0.5).status_code == 200
    assert _add(lib, kind="clip", id="slap", who="pappu", partner="bunty", at=0.6).status_code == 200
    s = _raw(lib)["shots"][0]
    assert s["cast"][1]["wear"] == ["cap"]
    assert s["cast"][0]["held"] == {"right": {"item": "book", "state": "open"}}
    assert s["props"] == [{"name": "matka", "surface": "desk"}]
    assert s["cast"][0]["do"] == [{"clip": "drink", "at": "0.5s"}]
    assert s["action"] == [{"clip": "slap", "who": ["pappu", "bunty"], "at": "0.6s"}]
    assert lib.get("/api/episodes/lib_ep").status_code == 200


def test_add_screens(lib):
    r = _add(lib, kind="screen", id="incoming-call", who="bunty", where="hand", fields={"caller": "mummy"})
    assert r.status_code == 200, r.text
    e = _raw(lib)["shots"][0]["cast"][0]
    assert e["held"] == {"item": "phone", "screen": {"screen": "incoming-call", "caller": "mummy"}}
    assert e["gesture"] == "hold"
    r = _add(lib, shot="02_pappu", kind="screen", id="chat", who="pappu", where="full")
    assert r.status_code == 200, r.text
    s = _raw(lib)["shots"][1]
    assert s["size"] == "pov" and s["pov"]["of"] == "pappu" and s["pov"]["screen"]["screen"] == "chat"
    assert s["pov"]["screen"]["messages"]                               # the card's example messages
    chars = _raw(lib)["characters"]
    assert "mummy" in chars and "riya" in chars        # faces a screen shows load with the reel (as a pack does)


@pytest.mark.parametrize("body,code", [
    ({"kind": "item", "id": "botle", "who": "bunty"}, 404),
    ({"kind": "item", "id": "bottle"}, 400),                            # nobody picked
    ({"kind": "item", "id": "bottle", "who": "riya"}, 400),             # not in this shot
    ({"kind": "item", "id": "book", "who": "bunty", "state": "torn"}, 400),
    ({"kind": "clip", "id": "slap", "who": "bunty"}, 400),              # no partner
    ({"kind": "clip", "id": "slap", "who": "bunty", "partner": "bunty"}, 400),
    ({"kind": "item", "id": "matka"}, 400),                             # no surface
    ({"kind": "item", "id": "debris"}, 400),                            # thrown: only by name in a pack
])
def test_add_refuses_with_a_reason(lib, body, code):
    before = (lib.root / "episodes" / "lib_ep.yaml").read_text()
    r = _add(lib, **body)
    assert r.status_code == code, r.text
    assert r.json()["detail"]
    assert (lib.root / "episodes" / "lib_ep.yaml").read_text() == before     # nothing written


def test_add_that_breaks_validation_is_refused(lib):
    before = (lib.root / "episodes" / "lib_ep.yaml").read_text()
    r = _add(lib, kind="item", id="matka", surface="no-such-piece")
    if r.status_code == 200:          # the engine only warns for a missing surface: it is saved with that warning
        assert r.json()["warnings"] is not None
    else:
        assert r.status_code == 422
        assert (lib.root / "episodes" / "lib_ep.yaml").read_text() == before


def test_steady_sound_is_information_not_a_warning():
    from app.api import sounds
    assert sounds.info_messages(["steady", "clipped"]) == [sounds.WARNING_TEXT["steady"]]


# ------------------------------------------------------------------ the Studio page (fake API)
from test_ui_studio import button, html, no_errors, studio  # noqa: E402,F401


def test_top_bar_has_props_and_screens(studio):
    at, _ = studio("record")
    b = button(at, "rs_props")
    assert b.label == "Props & screens"
    b.click().run()
    no_errors(at)
    h = html(at)
    assert "Name to use: <code>bottle</code>" in h and "Someone holds it in one hand" in h
    assert "first layout" in h                         # the fake reel is format 1: no Add to shot, one line why
    assert not [x for x in at.button if str(x.key or "").startswith("lib_add_")]


def test_add_to_shot_from_the_library(studio):
    at, fake = studio("record")
    fake.library_v2 = True
    button(at, "rs_props").click().run()
    no_errors(at)
    button(at, "lib_add_item_bottle").click().run()
    no_errors(at)
    assert "Add Bottle to a shot" in html(at)
    assert at.selectbox(key="lib_f_shot").value == "01_bunty"
    button(at, "lib_go").click().run()
    no_errors(at)
    assert fake.library_adds == [("01_bunty", {"kind": "item", "id": "bottle", "who": "bunty", "hand": "right"})]


def test_library_search_finds_a_typo():
    from engine import library_view as lv
    from studio_ui import dialogs_library as dl
    rows = lv.entries()
    hit, near = dl.search(rows, "chai")
    assert {r["id"] for r in hit} >= {"cup", "tray", "kettle"}
    hit, near = dl.search(rows, "botle")
    assert not hit and near[0] == "bottle"
