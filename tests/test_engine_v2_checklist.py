"""Engine v2 G13 (S17): the direction checklist (skill §17) complete and served by the API / shown in the Video card,
the shot-list text (skill §14) both ways, EPISODE_FORMAT.md for format 2 and the engine catalog."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT / "app" / "ui"), str(ROOT), os.path.dirname(__file__), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

from engine import direction_check as dc  # noqa: E402
from engine import schema, shotlist, textlog  # noqa: E402
from pack_fixtures import real_client, real_root  # noqa: E402,F401

EXAMPLE = ROOT / "samples" / "v2_college_comedy.yaml"
DOC = ROOT / "EPISODE_FORMAT.md"
EPISODES = sorted(ROOT.glob("samples/*.yaml")) + [ROOT / "episodes" / "part1.yaml"]

HAND = '''REEL ep_test | "Phone Kiska?" | comedy | hinglish | format 2
Cast: Bunty, Pappu, Sharma Sir

SHOT 01 | 0.0-1.2s | Classroom | ECU on Bunty's hand | hook
Frame: FG desk edge | MG Bunty | BG board, 3 blurred students
Action: Bunty holds phone
Camera: static
Audio: silence + whoosh at 0.1s

SHOT 02 | 1.2-2.4s | Classroom | CLOSE-UP on Bunty, low angle
Acting: Bunty shocked
Camera: punch in 20% at 0.3s
Audio: Bunty: "Kisko gaya?!" [loud] (Shouting)

SHOT 03 | 3.7-5.6s | Classroom | TWO-SHOT, eye level | punchline
Frame: FG desk edge | MG Pappu left, Bunty right | BG board, 3 blurred students
Action: Pappu points; Bunty shrinks; one student turns to look
Acting: Pappu smug; Bunty scared, sweating
Camera: slow push 8% | Cut: on the pointing hand
Audio: "line" + bench creak

SHOT 04 | Classroom | WIDE | reaction
Frame: MG Sharma Sir, Pappu, Bunty
Action: Everyone react shocked at 0.2s led by Sharma Sir; Pappu gives phone to Sharma Sir at 0.5s for 0.8s
Camera: snap zoom out | Cut: fade to black
'''


def _raw(p: Path) -> dict:
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def _has_memory(ep: dict) -> bool:
    return "shotlist" in ep or any(isinstance(s, dict) and "shotlist" in s for s in ep.get("shots") or [])


# ------------------------------------------------------------------ shot list text (skill §14)
@pytest.mark.parametrize("path", EPISODES, ids=lambda p: p.stem)
def test_shotlist_roundtrip_every_sample(path):
    raw = _raw(path)
    text = shotlist.to_text(raw)
    ep, warns = shotlist.from_text(text)
    assert shotlist.to_text(ep) == text, "yaml -> text -> yaml -> text changed the text"
    assert shotlist.semantic(ep) == shotlist.semantic(raw), "yaml -> text -> yaml lost data"
    assert not _has_memory(ep), "canonical text needs no memory"


def test_hand_written_text_to_yaml_to_text_is_identical():
    ep, warns = shotlist.from_text(HAND)
    assert shotlist.to_text(ep) == HAND
    errs, vwarns = schema.check_episode(dict(ep))
    assert errs == [] and vwarns == []
    s1, s2, s3, s4 = ep["shots"]
    assert s1["size"] == "ecu" and s1["beat"] == "hook" and s1["time"] == "0.0-1.2s"
    assert s2["angle"] == "low" and s2["style"] == "loud" and s2["camera"]["move"] == "punch-in"
    assert s3["beat"] == "punchline" and s3["cut"] == "on the pointing hand"
    assert any(c.get("who") == "pappu" and c.get("gesture") == "point" for c in s3["cast"])
    assert s4["react"]["who"] == "all" and s4["react"]["leader"] == "sir"
    assert s4["action"][0]["give"] == {"from": "pappu", "to": "sir", "item": "phone"}
    joined = " ".join(warns)
    assert "one student turns to look" in joined and "bench creak" in joined
    assert _has_memory(ep), "free phrases are kept in the shot's shotlist memory"


def test_shotlist_edit_in_yaml_wins_over_memory():
    ep, _ = shotlist.from_text(HAND)
    ep["shots"][1]["cast"][0]["mood"] = "sad"
    t = shotlist.to_text(ep)
    assert "Acting: Bunty sad" in t


def test_shotlist_example_text_is_clean():
    t = shotlist.to_text(_raw(EXAMPLE))
    assert "SHOT 05 | Classroom | TWO-SHOT | punchline" in t
    assert "Action: Riya, Pappu react laugh at 0.1s led by Riya" in t
    assert "Bunty gives tiffin to Pappu at 0.4s for 1.1s" in t


# ------------------------------------------------------------------ checks (unit)
def _ex_tel():
    return dc.dry_telemetry(str(EXAMPLE))


def test_example_punchline_and_ending_pass_on_dry_run():
    rep = dc.check(str(EXAMPLE))
    by = {c["id"]: c for c in rep["checks"]}
    assert by["punchline"]["status"] == "pass", by["punchline"]["detail"]
    assert by["ending"]["status"] == "pass", by["ending"]["detail"]
    groups = {g["id"]: g["status"] for g in rep["checklist"]}
    assert list(groups) == [c[0] for c in dc.CHECKLIST]
    assert groups["ending"] == "pass" and groups["watched"] == "manual"
    assert groups["punchline"] == "not-checked", "climax silence needs the rendered sound plan"
    assert not dc.PENDING, "every §17 item is automated or manual"


def test_punchline_without_pause_or_reaction_fails():
    raw = _raw(EXAMPLE)
    sh = raw["shots"]
    sh[4]["lead_in"] = 0.0
    sh[4].pop("sound", None)
    del sh[5]                                                   # no reaction shot after the punchline
    for s in sh:
        s.pop("react", None)
    rep = dc.check(raw)
    c = next(c for c in rep["checks"] if c["id"] == "punchline")
    assert c["status"] == "fail" and c["items"] and c["items"][0]["shot"] == "05_sir"


def test_punchline_beat_gets_a_pause_by_default():
    ep = schema.normalize_episode(_raw(EXAMPLE))
    assert ep["shots"][4]["lead_in"] >= 0.4
    assert ep["shots"][2]["lead_in"] < 0.4


def test_ending_fails_on_a_long_tail_and_a_flat_last_beat():
    raw = _raw(EXAMPLE)
    raw["shots"].append({"id": "s08_door", "beat": "cliffhanger", "location": "classroom", "size": "wide",
                         "cast": [{"who": "principal", "mood": "angry"}], "min_seconds": 2.5})
    by = {c["id"]: c for c in dc.check(raw)["checks"]}
    assert by["ending"]["status"] == "fail" and by["ending"]["value"]["tail_s"] > 1.0
    raw = _raw(EXAMPLE)
    raw["shots"][-1]["beat"] = "setup"
    by = {c["id"]: c for c in dc.check(raw)["checks"]}
    assert by["ending"]["status"] == "fail" and "not a peak" in by["ending"]["detail"]


def _text_tel(px, box):
    return {"width": 1080, "height": 1920, "fps": 30, "shots": [{"id": "01"}],
            "frames": [{"f": i, "s": 0, "texts": [{"src": "insert", "text": "Sach 42", "box": box, "px": px}]}
                       for i in range(10)]}


def test_text_size_and_safe_box_checks():
    ds = dc.direction_settings({})
    ok = _text_tel(60.0, [200, 400, 800, 500])
    assert dc.check_text_size(ok, ds)["status"] == "pass"
    assert dc.check_text_safe_box(ok, ds)["status"] == "pass"
    small = _text_tel(50.0, [200, 400, 800, 500])
    c = dc.check_text_size(small, ds)
    assert c["status"] == "fail" and c["items"][0]["px"] == 50.0
    out = _text_tel(60.0, [20, 1500, 600, 1700])
    assert dc.check_text_safe_box(out, ds)["status"] == "fail"
    none = {"width": 1080, "height": 1920, "fps": 30, "shots": [], "frames": [{"f": 0, "s": 0}]}
    assert dc.check_text_size(none, ds)["status"] == "not-checked"


def test_preset_can_raise_the_text_minimum():
    ds = dc.direction_settings({"direction": {"text_min_px": 64}})
    assert dc.check_text_size(_text_tel(60.0, [200, 400, 800, 500]), ds)["status"] == "fail"


def test_v2_caption_is_inside_the_safe_box_and_recorded():
    import cairo
    from engine import shots
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1080, 1920)
    c = cairo.Context(s)
    c.scale(1.5, 1.5)
    textlog.start()
    try:
        shots.draw_caption(c, "Yeh ek bahut lamba caption hai jo safe box ke andar hi rehna chahiye bhai log",
                           {"position": "bottom"}, safe=True)
    finally:
        recs = textlog.stop()
    assert recs, "the caption is recorded"
    for r in recs:
        x0, y0, x1, y1 = r["box"]
        assert x0 >= 65 - 1 and x1 <= 950 + 1 and y0 >= 269 - 1 and y1 <= 1248 + 1, r


def test_checklist_groups_take_the_worst_status():
    checks = [{"id": "frame1_motion", "status": "pass"}, {"id": "frame1_subject", "status": "warn"},
              {"id": "punchline", "status": "fail"}, {"id": "watched", "status": "manual"}]
    g = {x["id"]: x["status"] for x in dc.checklist(checks)}
    assert g["frame1"] == "warn" and g["punchline"] == "fail" and g["watched"] == "manual"
    assert g["sound"] == "not-checked"


# ------------------------------------------------------------------ API (real engine)
def _put_example(root: Path, ep="college"):
    raw = _raw(EXAMPLE)
    raw["id"] = ep
    (root / "episodes" / f"{ep}.yaml").write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True))
    for sub in ("locations",):
        if not (root / sub).exists():
            shutil.copytree(ROOT / sub, root / sub, ignore=shutil.ignore_patterns("_user"))
    return ep


def test_checker_runs_through_the_api(real_client):
    ep = _put_example(real_client.root)
    r = real_client.get(f"/api/episodes/{ep}/checklist")
    assert r.status_code == 200 and r.json()["state"] == "missing"
    r = real_client.post(f"/api/episodes/{ep}/checklist", json={"variant": "uncensored", "wait": True})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["state"] == "fresh" and d["variant"] is None      # no video yet: a dry run of the episode
    rep = d["report"]
    assert [g["id"] for g in rep["checklist"]] == [c[0] for c in dc.CHECKLIST]
    st = {g["id"]: g["status"] for g in rep["checklist"]}
    assert st["ending"] == "pass" and st["watched"] == "manual"
    assert {c["id"]: c["status"] for c in rep["checks"]}["punchline"] == "pass"
    assert rep["telemetry"] == "dry-run" and rep["summary"].get("pass", 0) > 10
    # the job route: queued on the audio queue, then the stored report is fresh
    r = real_client.post(f"/api/episodes/{ep}/checklist", json={"variant": None})
    jid = r.json()["job"]["id"]
    for _ in range(300):
        j = real_client.get(f"/api/jobs/{jid}").json()
        if j.get("status") in ("done", "error", "cancelled"):
            break
        time.sleep(0.1)
    assert j["status"] == "done", j
    assert real_client.get(f"/api/episodes/{ep}/checklist").json()["state"] == "fresh"
    # an edit to the episode makes it stale
    p = real_client.root / "episodes" / f"{ep}.yaml"
    p.write_text(p.read_text() + "\n# edited\n")
    assert real_client.get(f"/api/episodes/{ep}/checklist").json()["state"] == "stale"
    assert real_client.get("/api/episodes/nope/checklist").status_code == 404


def test_checklist_video_state_and_watched(real_client, monkeypatch):
    from app.api import checklist, store
    ep = _put_example(real_client.root, "college2")
    vid = store.video_path(ep, "uncensored")
    vid.parent.mkdir(parents=True, exist_ok=True)
    vid.write_bytes(b"not really a video")
    seen = {}
    real = dc.check

    def fake_check(episode, video=None, telemetry=None, root=None, audio_dir=None):
        seen["video"] = video
        return real(episode, root=root)
    monkeypatch.setattr(dc, "check", fake_check)
    assert real_client.put(f"/api/episodes/{ep}/checklist/watched",
                           json={"variant": "uncensored", "watched": True}).status_code == 404
    d = real_client.post(f"/api/episodes/{ep}/checklist", json={"variant": "uncensored", "wait": True}).json()
    assert Path(seen["video"]) == vid and d["variant"] == "uncensored" and d["state"] == "fresh"
    assert checklist.report_path(ep, "uncensored").name == "uncensored.checklist.json"
    d = real_client.put(f"/api/episodes/{ep}/checklist/watched", json={"variant": "uncensored", "watched": True}).json()
    w = next(g for g in d["report"]["checklist"] if g["id"] == "watched")
    assert w["status"] == "pass" and d["report"]["watched"] is True
    d = real_client.post(f"/api/episodes/{ep}/checklist", json={"variant": "uncensored", "wait": True}).json()
    assert d["report"]["watched"] is True, "a re-run of the same video keeps the tick"
    os.utime(vid, (time.time() + 5, time.time() + 5))             # a new render
    assert real_client.get(f"/api/episodes/{ep}/checklist").json()["state"] == "stale"
    d = real_client.post(f"/api/episodes/{ep}/checklist", json={"variant": "uncensored", "wait": True}).json()
    assert not d["report"].get("watched"), "a new video needs a new watch"
    assert real_client.post(f"/api/episodes/{ep}/checklist", json={"variant": "bad"}).status_code == 400


def test_shotlist_through_the_api(real_client):
    ep = _put_example(real_client.root, "college3")
    t = real_client.get(f"/api/episodes/{ep}/shotlist").json()["text"]
    assert t.startswith("REEL college3 |") and "SHOT 07 | Classroom | MEDIUM, low angle | cliffhanger" in t
    t2 = t.replace('"Bhai, pakka. Bas samosa mera."', '"Bhai, pakka. Bas do samose mere."')
    d = real_client.post(f"/api/episodes/{ep}/shotlist", json={"text": t2, "save": False}).json()
    assert d["errors"] == [] and d["saved"] is False and d["text"] == t2
    assert "do samose" not in (real_client.root / "episodes" / f"{ep}.yaml").read_text()
    d = real_client.post(f"/api/episodes/{ep}/shotlist", json={"text": t2, "save": True}).json()
    assert d["saved"] is True
    saved = _raw(real_client.root / "episodes" / f"{ep}.yaml")
    assert saved["shots"][1]["dialogue"] == "Bhai, pakka. Bas do samose mere."
    assert saved["series"] == "College Ke Kaand" and saved["shots"][4]["sound"] == {"climax": True}
    assert real_client.get(f"/api/episodes/{ep}/shotlist").json()["text"] == t2
    bad = t2.replace("Sharma Sir: \"Attendance", "Nobody: \"Attendance")
    d = real_client.post(f"/api/episodes/{ep}/shotlist", json={"text": bad, "save": True}).json()
    assert d["saved"] is False or d["warnings"], d


# ------------------------------------------------------------------ EPISODE_FORMAT.md
def test_format_doc_is_generated_and_up_to_date():
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "gen_format_doc.py"), "--check"])
    assert r.returncode == 0, "run: app-env/bin/python tools/gen_format_doc.py"


def test_format_doc_is_format_2_with_schema_rules_safe_box_and_example():
    doc = DOC.read_text(encoding="utf-8")
    assert doc.startswith("# Reel Studio episode format (format: 2)")
    for name in ("EPISODE_KEYS", "SHOT_KEYS", "CAST_KEYS", "REACT_KEYS", "WALK_KEYS", "PHASE_KEYS", "PANE_KEYS",
                 "SFX_KEYS", "BEEP_KEYS"):
        for k in getattr(schema, name):
            assert f"`{k}`" in doc, f"{name}: {k}"
    for b in schema.BEATS:
        assert f"`{b}`" in doc
    assert "x 65-950, y 269-1248" in doc and "at least 56 px" in doc
    for _cid, label, q, _ids in dc.CHECKLIST:
        assert f"| {label} | {q} |" in doc
    assert EXAMPLE.read_text(encoding="utf-8").strip() in doc
    assert shotlist.to_text(_raw(EXAMPLE)).rstrip() in doc
    assert "every 2–3 s" not in doc and "every 2-3 s" not in doc and "new shot every 2" not in doc
    assert "0.4-1 s of stillness" in doc and "stop within 1 s" in doc
    assert "1080x1920, 30 fps" in doc


def test_format_doc_agrees_with_the_pack_spec_and_catalog():
    doc = DOC.read_text(encoding="utf-8")
    spec = (ROOT / "docs" / "PACK_V3_SPEC.md").read_text(encoding="utf-8")
    cat = json.loads((ROOT / "pack_kit" / "catalog.json").read_text(encoding="utf-8"))
    planned = {p["value"] for p in cat["planned"]}
    for k in ("emotions", "gestures", "sizes", "angles", "cameras", "transitions", "held", "chairs", "actions",
              "ambience", "positions", "effects", "styles", "languages"):
        for v in cat["values"][k]:
            if v not in planned:
                assert f"`{v}`" in doc, f"{k}: {v} is in the catalog but not in EPISODE_FORMAT.md"
    for loc in cat["locations"]:
        if not loc.get("reserved"):
            assert f"`{loc['id']}`" in doc, loc["id"]
    # the spec's rules: format 2, `location` (alias background), times as strings with a unit
    assert "`format: 2`" in doc and "`location`" in doc and "`background` is the same key" in doc
    assert '"0.8s"' in doc and '"40%"' in doc and '"0.8s"' in spec and "W `S07`" in doc
    assert "x 43-633, y 179-832" in spec and "x 43-633, y 179-832" in doc
    assert "1 du = 1.5 output px" in spec and "1080x1920" in doc


# ------------------------------------------------------------------ catalog: every engine capability
def test_catalog_lists_every_engine_capability():
    from engine import camera, contact, framing, fx, inserts, physics, presets, rig, sound
    from engine import locations as L
    cat = json.loads((ROOT / "pack_kit" / "catalog.json").read_text(encoding="utf-8"))
    e = cat["engine"]
    need = {
        "beats": (schema.BEATS, e["beats"]),
        "sizes": (framing.SIZES, e["shot"]["sizes"]), "angles": (framing.ANGLES, e["shot"]["angles"]),
        "focus": (framing.PARTS, e["shot"]["focus_parts"]), "pov": (framing.POV_MASKS, e["shot"]["pov_masks"]),
        "split": (framing.SPLIT_LAYOUTS, e["shot"]["split_layouts"]), "light": (L.LIGHT_DIRS, e["shot"]["light"]),
        "camera": (camera.MAIN_MOVES, e["camera"]["moves"]),
        "transitions": (schema.OPTIONS["transitions"], e["transitions"]["names"]),
        "emotions": (list(rig.EXPR) + list(rig.MOOD_ALIAS), e["cast"]["emotions"] + list(e["cast"]["emotion_alias"])),
        "gestures": (rig.GESTURES, e["cast"]["gestures"]), "held": (contact.ITEM_NAMES, e["cast"]["held"]),
        "chairs": (contact.CHAIRS, e["cast"]["chairs"]), "actions": (contact.KINDS, e["actions"]["verbs"]),
        "fx": (list(fx.LIFE), e["fx_accents"]["ids"]), "inserts": (inserts.KINDS, e["inserts"]["kinds"]),
        "physics": (physics.ITEMS, e["physics"]["items"]), "ambience": (sound.AMBIENCE, e["sound"]["ambience"]),
        "surfaces": (sound.SURFACES, e["sound"]["surfaces"]),
        "synth": (schema.OPTIONS["sfx_types"], e["sound"]["synth"]),
        "presets": (presets.list_presets(ROOT), list(e["presets"])),
        "checklist": ([c[0] for c in dc.CHECKLIST], [c["id"] for c in e["direction"]["checklist"]]),
        "shot keys": (schema.SHOT_KEYS, e["keys"]["shot"]), "cast keys": (schema.CAST_KEYS, e["keys"]["cast"]),
        "episode keys": (schema.EPISODE_KEYS, e["keys"]["episode"]),
        "characters": ([c for c in __import__("engine.characters", fromlist=["x"]).list_characters(ROOT)
                        if (ROOT / "characters" / f"{c}.yaml").exists()],
                       [c["id"] for c in cat["characters"]]),
        "locations": ([x for x in L.list_locations(ROOT) if not x.startswith("_")], [x["id"] for x in cat["locations"]]),
        "pieces": (list(__import__("engine.pieces", fromlist=["x"]).PIECES), list(cat["pieces"])),
        "props": (schema.OPTIONS["props"], cat["props"]),
        "hair": (rig.HAIR_STYLES, cat["values"]["hair"]), "tops": (rig.TOPS, cat["values"]["tops"]),
        "bottoms": (rig.BOTTOMS, cat["values"]["bottoms"]), "shoes": (rig.SHOES, cat["values"]["shoes"]),
    }
    missing = {k: sorted(set(a) - set(b)) for k, (a, b) in need.items() if set(a) - set(b)}
    assert not missing, f"pack_kit/catalog.json misses engine values {missing} (run python tools/export_catalog.py)"
    md = (ROOT / "pack_kit" / "CATALOG.md").read_text(encoding="utf-8")
    assert "## Engine (format 2: what an episode can name)" in md and "- beats: `hook`" in md
    assert len((ROOT / "pack_kit" / "PASTE_SHORT.md").read_bytes()) <= 30 * 1024
    for d in e["presets"].values():
        assert isinstance(d["direction"], dict)


def test_catalog_check_fails_when_out_of_date(tmp_path, monkeypatch):
    import export_catalog
    kit = tmp_path / "kit"
    shutil.copytree(ROOT / "pack_kit", kit)
    cat = json.loads((kit / "catalog.json").read_text(encoding="utf-8"))
    cat["engine"]["beats"] = cat["engine"]["beats"][:-1]
    (kit / "catalog.json").write_text(json.dumps(cat, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    monkeypatch.setattr(export_catalog, "KIT", kit)
    try:
        rc = export_catalog.main(["--check", "--design-dir", str(tmp_path / "none")])
    finally:
        from app.api import pack_vocab
        pack_vocab.clear()
    assert rc == 1


# ------------------------------------------------------------------ UI: the Video card shows the checklist
def test_video_card_shows_the_checklist():
    from streamlit.testing.v1 import AppTest
    from studio_ui import api
    from tests.e2e import fake_api
    from test_ui_studio import _route, html
    fake = fake_api.Fake("done")
    old = api.transport
    api.transport = _route(fake_api.make_app(fake))
    try:
        api.CALLS.clear()
        at = AppTest.from_file(str(ROOT / "app" / "ui" / "Home.py"), default_timeout=30)
        at.run()
        assert not at.exception, [x.value for x in at.exception]
        h = html(at)
        assert 'class="vchk"' in h
        from studio_ui.flow import esc
        from studio_ui.sec_render import CHK_PLAIN
        for cid in ("frame1", "shots_differ", "ending", "safe_box", "text_size"):    # passed: plain names
            assert f"{esc(CHK_PLAIN[cid][0])}</div>" in h, cid
        for cid in ("punchline", "world"):                                            # fail / warn: a tip each
            assert f"<b>{esc(CHK_PLAIN[cid][0])}</b><span>{esc(CHK_PLAIN[cid][1])}</span>" in h, cid
        assert 'class="vchk-t"' in h and 'vchk-i s-pass' in h and "ready to post either way" in h
        assert not re.search(r"vchk-i [a-z-]+\" title=\"[^\"]*\"><i>[^<]*</i>Watched", h), "watched is the checkbox"
        cb = next(c for c in at.checkbox if c.key == "chk_watched_demo_uncensored")
        assert cb.value is False
        cb.check().run()
        assert fake.watched is True
        btn = next(b for b in at.button if b.key == "chk_run_demo_uncensored")
        btn.click().run()
        assert fake.checklist_runs == 1
        assert not at.exception, [x.value for x in at.exception]
    finally:
        api.transport = old
