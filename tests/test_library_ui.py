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


@pytest.mark.parametrize("surface", ["no-such-piece", "kitchen_counter"])
def test_a_surface_not_in_the_shots_place_is_refused(lib, surface):
    """The renderer draws a placed item only on a piece of the shot's own location: anything else would be saved
    and then draw nothing."""
    before = (lib.root / "episodes" / "lib_ep.yaml").read_text()
    r = _add(lib, kind="item", id="matka", surface=surface)
    assert r.status_code == 400, r.text
    assert surface in r.json()["detail"] and "desk" in r.json()["detail"]      # it says what this place has
    assert (lib.root / "episodes" / "lib_ep.yaml").read_text() == before


def test_add_keeps_the_files_comments_and_other_shots(lib):
    p = lib.root / "episodes" / "lib_ep.yaml"
    head = "# Library test reel\n# written by hand: keep these lines\n"
    body = ("format: 2\nid: lib_ep\ntitle: Library test\ngenre: comedy\nlanguage: hinglish\n"
            "characters: [bunty, pappu]   # the two boys\nshots:\n"
            "  # the hook\n"
            "  - {id: 01_bunty, speaker: bunty, dialogue: Arre yaar, location: office, size: wide,\n"
            "     cast: [{who: bunty}, {who: pappu}]}\n"
            "  # the reply\n"
            "  - id: 02_pappu\n    speaker: pappu\n    dialogue: Kya hua?   # short\n    location: office\n"
            "    cast:\n      - who: pappu\n")
    p.write_text(head + body)
    assert _add(lib, kind="item", id="cup", who="bunty", hand="right").status_code == 200
    r = _add(lib, shot="02_pappu", kind="screen", id="incoming-call", who="pappu", where="hand",
             fields={"caller": "mummy"})
    assert r.status_code == 200, r.text
    t = p.read_text()
    for keep in ("# Library test reel", "# written by hand", "# the two boys", "# the hook", "# the reply"):
        assert keep in t, (keep, t)
    d = yaml.safe_load(t)
    assert d["shots"][0]["cast"][0]["held"] == {"right": "cup"}
    assert d["shots"][1]["cast"][0]["held"]["screen"]["screen"] == "incoming-call"
    assert d["characters"] == ["bunty", "pappu", "mummy"]
    assert t.index("- {id: 01_bunty") < t.index("# the reply")          # the first shot stays one flow line


def test_card_lines_read_as_plain_english():
    from engine import library_view as lv
    by = {(r["kind"], r["id"]): r for r in lv.entries()}
    assert by[("screen", "lock-screen")]["say"] == "His phone shows the lock screen"
    assert by[("screen", "on-call")]["say"] == "His phone shows the on call screen"
    assert by[("clip", "slap")]["say"] == "Mummy gives Pappu a slap"
    assert by[("clip", "handshake")]["say"] == "Mummy gives Pappu a handshake"
    assert by[("item", "ball")]["write"].startswith("physics: {bodies: [{item: ball,")
    for r in lv.entries():
        assert "screen screen" not in r["say"] and " on Pappu" not in r["say"], r


def test_every_card_line_goes_through_the_pack_importer(real_root):
    """The exact line a card shows, written in a one-shot AI pack, arrives in the episode (and a one-letter typo of
    the name is read back to it): nothing on a card is a line the importer throws away."""
    import json
    from app.api import pack_v3
    from engine import library_view as lv

    def pack(line, at_cast):
        shot = ("shots:\n  - {id: 01_bunty, speaker: bunty, dialogue: \"Arre bhai yeh dekh zara jaldi.\", "
                "location: office, cast: [{who: bunty" + (", " + line if at_cast else "") + "}, {who: pappu}]"
                + ("" if at_cast else ", " + line) + "}\n")
        return ("%% REELPACK BEGIN v3 %%\n%% FILE: pack.yaml %%\nreelpack: 3\npack_id: mini_pack\ntitle: \"Mini\"\n"
                "genre: comedy\nlanguage: hinglish\nreels: [main]\n%% FILE: reels/main.yaml %%\nkey: main\n" + shot
                + "\n%% REELPACK END %%\n")

    bad = []
    for e in lv.entries():
        w = e["write"].replace("[mummy, pappu]", "[bunty, pappu]")
        at_cast = e["kind"] == "screen" or w.split(":")[0] in ("held", "wear", "do")
        typo = e["id"][:-2] + e["id"][-1] if len(e["id"]) > 4 else e["id"] + "x"
        for name in (e["id"], typo):
            rep = pack_v3.submit_text(pack(w.replace(e["id"], name), at_cast))
            eps = json.dumps([ep for r in pack_v3.plan_of(rep["pending_id"])[0].reels for ep in r.episodes.values()])
            lost = [i["msg"] for i in rep["items"] if i["level"] == "E" or "dropped" in i["msg"]]
            if rep["status"] != "ok" or f'"{e["id"]}"' not in eps or lost:
                bad.append((e["kind"], e["id"], name, rep["status"], lost[:2]))
    assert not bad, bad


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


def test_patch_keeps_text_and_falls_back_safely():
    import copy as _copy
    from app.api import store
    src = (Path(__file__).resolve().parent.parent / "samples" / "v2" / "comedy_test_scene.yaml").read_text()
    old = yaml.safe_load(src)
    new = _copy.deepcopy(old)
    new["id"] = "my_copy"                                   # the copy's file name is its id
    new["shots"][1].setdefault("props", []).append({"name": "matka", "surface": "desk"})
    out = store.patch_yaml_text(src, old, new)
    assert out is not None and yaml.safe_load(out) == new
    head = [ln for ln in src.splitlines() if ln.startswith("#")]
    assert len(head) >= 7 and all(ln in out for ln in head)
    def shot_texts(t):
        root = yaml.compose(t)
        seq = next(v for k, v in root.value if k.value == "shots")
        return [t[n.start_mark.index:store._leaf_end(n)] for n in seq.value]
    a, b = shot_texts(src), shot_texts(out)
    assert [x for j, x in enumerate(a) if j != 1] == [x for j, x in enumerate(b) if j != 1]   # only shot 2 changed
    assert b[1] == a[1] + "\n    props:\n    - name: matka\n      surface: desk", b[1]   # its lines kept, props added
    assert out[:out.index("shots:")] == src[:src.index("shots:")].replace(f"id: {old['id']}", "id: my_copy")
    # what cannot be patched in place is None (the caller writes the whole file)
    more = store.patch_yaml_text(src, old, dict(new, extra_key=1))          # a key added at the end
    assert more is not None and yaml.safe_load(more)["extra_key"] == 1 and more.startswith(head[0])
    assert store.patch_yaml_text(src, old, {k: v for k, v in new.items() if k != "title"}) is None   # removed
    assert store.patch_yaml_text("a: [1\n", {"a": 1}, {"a": 2}) is None
