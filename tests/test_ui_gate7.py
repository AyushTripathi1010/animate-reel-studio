"""Gate round 7 of the UI polish: one plain video is never called "uncensored", the cue sheet knows speakers whose
id has a '_', pack pictures switch their place on by themselves (and a fresh reel has no pack changes to review),
'Line 1 · Pappu' in Edit this line, a reel that uses a deleted sound keeps its title and offers only working fixes,
the step 4 hint names the step 6 button that is really there, duplicate titles, and the Sounds view switch."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import yaml

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import client, data_root, fake_workers  # noqa: E402,F401
from pack_fixtures import real_client, real_root  # noqa: E402,F401
from test_ui_sounds import snd  # noqa: E402,F401
from test_ui_studio import button, html, no_errors, studio  # noqa: E402,F401

from studio_ui import dialogs, dialogs_pack, dialogs_sound, flow, page, sec_render  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "pack_kit" / "examples"


def example(prefix: str) -> str:
    return next(EXAMPLES.glob(f"{prefix}_*.txt")).read_text(encoding="utf-8")


# ------------------------------------------------------------------ 1. "uncensored" only next to "beeped"
def test_api_summary_names_versions_only_when_there_are_two():
    from app.api import pipeline
    assert pipeline.render_summary(["uncensored"]) == "Up to date"
    assert pipeline.render_summary(["uncensored", "clean"]) == "Up to date · uncensored + beeped"


def test_video_card_summary_ignores_the_api_wording_without_a_duration():
    # the live API sends no duration: the card used to echo its 'Up to date · uncensored'
    rd = {"state": "done", "summary": "Up to date · uncensored", "videos": {"uncensored": {"exists": True}}}
    assert sec_render.summary(rd) == "Up to date"
    rd["videos"]["clean"] = {"exists": True}
    assert sec_render.summary(rd) == "Up to date · uncensored + beeped"


# ------------------------------------------------------------------ 2. cue sheet: ids with '_'
def test_cue_sheet_matches_speaker_ids_with_underscore(monkeypatch):
    raw = ("Sounds to add in the app: uno_night_2 (uncensored, 20.0 s)\n"
           "00:17.2 - 00:18.0  shot 08_vikram_boss (after Vikram_Boss: \"Meeting room mein... Uno?\")  \"Fahh\"\n"
           "00:19.0 - 00:19.5  shot 09 (after Vikram_Boss: \"Meeting room mein... Uno?\")  \"Boom\"\n")
    monkeypatch.setattr(dialogs_sound, "reel_sfx", lambda ep: {"shots": [
        {"id": "08_vikram_boss", "n": 8, "speaker": "vikram_boss", "speaker_name": "Vikram Sir"},
        {"id": "09", "n": 9, "speaker": None}]})
    monkeypatch.setattr(flow.st, "session_state", {"_P_run": {"sections": {
        "episode": {"id": "uno_night_2", "title": "Uno Night"},
        "render": {"videos": {"uncensored": {"exists": True}}}}}})
    out = dialogs_sound.human_cues("uno_night_2", raw, "uncensored")
    assert "Shot 8 (during Vikram Sir's line: " in out
    assert "Shot 9 (after Vikram Sir's line: " in out
    assert "Vikram_Boss" not in out and "uncensored" not in out


# ------------------------------------------------------------------ 3. pack pictures and pack changes
def test_fresh_reel_from_pack_has_no_pack_changes_to_review(real_root):
    """s4 defines its own prop (color_cards): it exists once the pack is imported, so the reel uses it at once
    instead of opening with 'Review pack changes · 1'."""
    from app.api import pack_apply, pack_v3
    rep = pack_v3.submit_text(example("s4"))
    ep = pack_apply.apply(rep["pending_id"])["episodes"][0]
    st = pack_apply.upgrades_status(ep)
    assert st["ready"] == [], st["ready"]
    data = yaml.safe_load((real_root / "episodes" / f"{ep}.yaml").read_text())
    assert "color_cards" in yaml.safe_dump(data)


def _cutout() -> bytes:
    """A see-through PNG with one opaque pillar (a front picture)."""
    import io
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (1152, 2048), (0, 0, 0, 0))
    ImageDraw.Draw(im).rectangle((100, 300, 300, 2000), fill=(90, 80, 70, 255))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def test_pack_place_switches_on_when_its_last_picture_is_added(real_client):
    from test_pack_v3 import _img
    c = real_client
    rep = c.post("/api/packs/check", json={"text": example("s6")}).json()
    assert "1 warnings" not in rep["summary"] and "1 errors" not in rep["summary"]
    ep = c.post("/api/packs/apply", json={"pending_id": rep["pending_id"]}).json()["episodes"][0]
    info = c.get(f"/api/reels/{ep}/pack").json()
    # the place waits for its pictures: the shots keep the stand-in until then (not a change to review)
    assert info["upgrades"]["ready"] == []
    assert [u["shot_no"] for u in info["upgrades"]["for_pictures"]] == [1, 2, 3, 4, 5]
    before = c.get(f"/api/episodes/{ep}/pipeline").json()["sections"]["render"]
    r = c.post(f"/api/reels/{ep}/slots/drop", files=[("files", ("bg.jpg", _img("JPEG")))],
               data={"slot": "railway_waiting_room/bg"}).json()
    assert r["switched"] == []                                   # one picture of two: nothing switches yet
    msgs = dialogs_pack.upload_messages(info, r)
    assert msgs == ["Added the Abandoned railway waiting room, night · Back picture. Add the front picture too: "
                    "then the shots switch to this place."]
    info2 = c.get(f"/api/reels/{ep}/pack").json()
    r = c.post(f"/api/reels/{ep}/slots/drop", files=[("files", ("fg.png", _cutout()))],
               data={"slot": "railway_waiting_room/fg"}).json()
    assert [x["shot_no"] for x in r["switched"]] == [1, 2, 3, 4, 5]
    assert dialogs_pack.upload_messages(info2, r)[0].endswith(
        "Shots 1-5 now use Abandoned railway waiting room, night: the video you make in step 6 shows it.")
    assert dialogs_pack.upload_messages(info2, r, "auto")[0].endswith(
        "the video is made again by itself (Autopilot is on).")
    assert c.get(f"/api/reels/{ep}/pack").json()["upgrades"]["ready"] == []
    data = c.get(f"/api/episodes/{ep}").json()["episode"]
    assert "railway_waiting_room" in yaml.safe_dump(data["shots"][:5])
    assert before is not None


def test_pictures_count_in_the_render_fingerprint(real_root):
    from app.api import pipeline
    loc = real_root / "locations" / "_user"
    loc.mkdir(parents=True, exist_ok=True)
    (loc / "my_place.yaml").write_text("name: My place\n")
    data = {"shots": [{"id": "01", "background": "my_place"}]}
    h1 = pipeline.render_expect(data, {})["uncensored"]["pictures_sha"]
    assert h1
    a = real_root / "assets" / "locations" / "my_place"
    a.mkdir(parents=True)
    (a / "bg.png").write_bytes(b"x")
    assert pipeline.render_expect(data, {})["uncensored"]["pictures_sha"] != h1     # a new picture: Update video
    plain = {"shots": [{"id": "01", "background": "office"}]}
    assert pipeline.render_expect(plain, {})["uncensored"]["pictures_sha"] is None  # old records still match


def test_pack_check_panel_has_no_upgrade_jargon():
    src = (ROOT / "app" / "ui" / "studio_ui" / "dialogs_pack.py").read_text()
    assert 'f"Upgrades · ' not in src and "Images · " not in src and "-> {loc" not in src


def test_check_summary_uses_singulars():
    from app.api import pack_v3
    rep = {"reels": [{"ids": ["a"]}], "characters_new": [], "locations_new": [],
           "counts": {"F": 1, "W": 1, "E": 0}}
    assert pack_v3.summary_line(rep).endswith("1 fix · 1 warning · 0 errors")


# ------------------------------------------------------------------ 4. Edit this line: no ids
def test_edit_this_line_heading_names_the_line(studio):
    at, fake = studio("record")
    button(at, "rec_fix").click().run()
    no_errors(at)
    h = html(at)
    ids = [s["id"] for s in fake.episodes["demo"]["shots"] if s.get("speaker")]
    import re
    assert re.search(r'<div class="rs-label">Line \d+ · \w+</div>', h)
    assert not any(f'<div class="rs-label">{i}</div>' in h for i in ids)


# ------------------------------------------------------------------ 5. a reel that uses a deleted sound
GONE = [{"id": "chappal-hit", "name": "Chappal hit", "shots": [3], "in_trash": True, "can_restore": True,
         "days_left": 30}]
ERR = ["Episode file demo.yaml is invalid: shot 3 (03_sir): sfx sound 'chappal-hit' is not in My sounds or the "
       "built-in sounds. (deleted? restore it in the Sounds window)"]


def test_deleted_sound_story_card_offers_only_working_fixes(snd):
    at, fake, stub = snd(run=False)
    fake.ep_errors, fake.missing_sounds = ERR, GONE
    at.run()
    assert not at.exception
    h = html(at)
    assert "This reel uses a sound you deleted" in h and "Chappal hit (shot 3)" in h
    assert "is invalid" not in h                                         # not the raw error
    assert "Your lines, takes and voices are all kept" in h
    assert "Write the lines here" not in h
    rs = button(at, f"ep_miss_rs_{dialogs_sound._k('chappal-hit')}")
    rm = button(at, f"ep_miss_rm_{dialogs_sound._k('chappal-hit')}")
    assert rs.proto.type == "primary" and rm.label == "Remove it from this reel"
    assert button(at, "ep_edit").proto.type == "secondary"             # Edit lines does not fix it
    rm.click().run()
    assert ("POST", "/api/episodes/demo/sounds/chappal-hit/remove") in fake.calls


def test_deleted_sound_past_30_days_offers_remove_as_main(snd):
    at, fake, stub = snd(run=False)
    fake.ep_errors = ERR
    fake.missing_sounds = [{"id": "chappal-hit", "name": "chappal-hit", "shots": [], "in_trash": False,
                            "can_restore": False}]
    at.run()
    assert not at.exception
    assert "more than 30 days ago" in html(at)
    assert button(at, f"ep_miss_rm_{dialogs_sound._k('chappal-hit')}").proto.type == "primary"
    assert not [b for b in at.button if b.label == "Restore sound"]


def _deleted_sound_reel(c, tmp: Path) -> str:
    from test_sound_api import save, upload
    from sound_fixtures import tone_wav
    d = upload(c, tone_wav(tmp / "chappal_slap.wav", noise=0.002))
    assert save(c, d["draft_id"]).status_code == 201
    ep = c.post("/api/packs/apply", json={"pending_id": c.post("/api/packs/check", json={
        "text": example("s1")}).json()["pending_id"]}).json()["episodes"][0]
    shot = c.get(f"/api/episodes/{ep}/sfx").json()["shots"][0]["id"]
    r = c.post(f"/api/episodes/{ep}/shots/{shot}/sfx", json={"sound": "chappal-hit", "at": 0})
    assert r.status_code == 200, r.text
    assert c.delete("/api/sounds/chappal-hit?force=true").status_code == 200
    return ep


def test_pipeline_keeps_title_and_says_restore(real_client, tmp_path):
    c = real_client
    ep = _deleted_sound_reel(c, tmp_path)
    P = c.get(f"/api/episodes/{ep}/pipeline").json()
    e = P["sections"]["episode"]
    assert e["state"] == "error" and e["title"] != ep and e["lines"] > 0
    assert [g["id"] for g in e["missing_sounds"]] == ["chappal-hit"] and e["missing_sounds"][0]["can_restore"]
    assert P["next"]["text"] == "Restore the deleted sound Chappal hit"
    assert P["sections"]["cast"]["state"] == "locked"
    row = next(r for r in c.get("/api/episodes").json() if r["id"] == ep)
    assert row["title"] == e["title"]                      # the reel list shows its title, not its id
    # the other way back: remove it from the reel
    r = c.post(f"/api/episodes/{ep}/sounds/chappal-hit/remove")
    assert r.status_code == 200 and r.json()["removed"] == 1
    assert c.get(f"/api/episodes/{ep}/pipeline").json()["sections"]["episode"]["state"] == "done"
    assert c.post(f"/api/episodes/{ep}/sounds/chappal-hit/remove").status_code == 404


# ------------------------------------------------------------------ 6. step 4 hint names the real button
def test_manual_process_hint_says_update_video_when_a_video_exists():
    off = flow.step_hint("process", "running", False, False)
    assert "press Make video in step 6" in off
    upd = flow.step_hint("process", "running", False, False, has_video=True)
    assert "press Update video in step 6" in upd and "Make video" not in upd


def test_ui_guide_mentions_update_video_in_step_6():
    g = (ROOT / "docs" / "UI_GUIDE.md").read_text()
    row = next(ln for ln in g.splitlines() if ln.startswith("| **6 Video**"))
    assert "Update video" in row and "Make video" in row
    row4 = next(ln for ln in g.splitlines() if ln.startswith("| **4 Clean & voice**"))
    assert "Update video" in row4


# ------------------------------------------------------------------ 7. same titles, subtitle, sounds view
def test_duplicate_titles_get_a_number_not_an_id():
    eps = [{"id": "uno_night_2", "title": "Uno Night", "domain_label": "Office friends"},
           {"id": "uno_night", "title": "Uno Night", "domain_label": "Office friends"}]
    assert page.reel_labels(eps) == {"uno_night": "Uno Night · Office friends",
                                     "uno_night_2": "Uno Night (2) · Office friends"}


def test_same_title_note():
    rows = [{"id": "uno_night", "title": "Uno Night"}]
    t = flow.same_title_note("uno  night", rows)
    assert t and '"Uno Night (2)"' in t.replace("uno night", "Uno Night") and "Edit lines" in t
    assert flow.same_title_note("Station Wali", rows) is None


def test_new_reel_warns_about_a_title_in_use(studio):
    at, fake = studio("done")
    button(at, "rs_new").click().run()
    title = fake.episodes["demo"]["title"]
    at.text_input(key="nr_title").set_value(title).run()
    no_errors(at)
    assert f'You already have a reel called "{title}"' in html(at).replace("&quot;", '"')


def test_header_does_not_repeat_the_genre(studio):
    at, fake = studio("done")
    sub = [h for h in html(at).split("\n") if 'class="rs-sub"' in h]
    assert sub
    words = [w.strip().lower() for w in sub[0].split('class="rs-sub">', 1)[1].split("<")[0].split("·")]
    assert len(words) == len(set(words)), words


def test_sounds_view_switch_cannot_be_unselected():
    src = (ROOT / "app" / "ui" / "studio_ui" / "dialogs_sound.py").read_text()
    seg = src.split('st.segmented_control("View"', 1)[1][:200]
    assert "required=True" in seg


def test_unique_titles_in_dialogs_match_the_reel_list():
    assert dialogs.unique_titles([{"id": "a", "title": "T"}, {"id": "a_2", "title": "T"}]) == ["T", "T (2)"]
