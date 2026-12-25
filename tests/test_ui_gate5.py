"""Gate round 5 of the UI polish: names (never ids) in the Voices library, a Pack pictures window and pack changes a
non-developer can follow, one primary button on the Story card, "during" vs "after" in the cue sheet, a step 4 hint
that follows Autopilot, deleted sounds that can be restored from the UI, and the small wording mismatches."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import client, data_root, fake_workers  # noqa: E402,F401
from pack_fixtures import real_client, real_root  # noqa: E402,F401
from sound_fixtures import tone_wav  # noqa: E402
from test_ui_sounds import snd  # noqa: E402,F401
from test_ui_studio import button, html, keys, no_errors, studio  # noqa: E402,F401

from studio_ui import dialogs, dialogs_pack, dialogs_sound, flow  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "app" / "ui" / "studio_ui"


# ------------------------------------------------------------------ 1. Voices library: names, not ids
def test_used_by_label_uses_names_and_says_not_used():
    assert dialogs.used_by_label({"used_by": ["sir"], "used_by_names": ["Sharma Sir"]}) == "Used by Sharma Sir"
    assert dialogs.used_by_label({"used_by": [], "used_by_names": []}) == "Not used by any character yet"
    many = dialogs.used_by_label({"used_by_names": ["A", "B", "C", "D", "E"]})
    assert many == "Used by A, B, C and 2 more"


def test_voices_library_shows_character_names(studio):
    at, fake = studio("voices")
    button(at, "rs_voices").click().run()
    no_errors(at)
    h = html(at)
    assert "Used by Sharma Sir" in h and "Used by Sir<" not in h
    assert "Not used by any character yet" in h
    assert ">Free<" not in h


def test_voice_library_api_returns_names(client):
    from test_app_cast import library, use
    library(client.root)
    (client.root / "characters").mkdir(exist_ok=True)
    (client.root / "characters" / "bunty.yaml").write_text("name: Bunty Bhai\n")
    assert use(client, "bunty", "abhay_young").status_code == 200
    v = client.get("/api/voice-library").json()["voices"][0]
    assert v["used_by"] == ["bunty"] and v["used_by_names"] == ["Bunty Bhai"]


# ------------------------------------------------------------------ 2 + 3. pack pictures and pack changes
SLOTS = [{"slot": "railway_waiting_room/bg", "kind": "location", "id": "railway_waiting_room", "layer": "bg",
          "name": "Abandoned railway waiting room, night", "status": "empty", "size": [1152, 2048],
          "prompt": "Flat 2D background ...", "chroma": None},
         {"slot": "railway_waiting_room/fg", "kind": "location", "id": "railway_waiting_room", "layer": "fg",
          "name": "Abandoned railway waiting room, night", "status": "empty", "size": [1152, 2048],
          "prompt": "a pillar; everything else pure flat #00FF00 green.", "chroma": "ff00ff"}]
READY = [{"index": i + 1, "stage": "G9", "section": "location", "wanted": "railway_waiting_room",
          "used": "abandoned-house", "shot": f"0{i + 1}_x", "shot_no": i + 1} for i in range(5)]
INFO = {"pack": {"id": "station_wali"}, "slots": SLOTS,
        "upgrades": {"ready": READY, "waiting": [], "temporary_look": ["chanakya"]}}


def test_upgrade_lines_say_what_changes_in_plain_words():
    lines = dialogs_pack.upgrade_lines(READY, SLOTS, {})
    assert len(lines) == 1
    t = lines[0]
    assert t.startswith("Shots 1-5: the place changes from Abandoned house to Abandoned railway waiting room, night.")
    assert "2 pictures are not added yet" in t and "simple shapes" in t and "by themselves" in t
    assert "railway_waiting_room" not in t and "abandoned-house" not in t
    assert dialogs_pack.shots_text([1, 2, 3, 5]) == "shots 1-3 and 5"
    assert dialogs_pack.shots_text([4]) == "shot 4"


def test_slot_titles_and_help_have_no_ids_or_jargon():
    t = [dialogs_pack.slot_title(s) for s in SLOTS]
    assert t == ["Abandoned railway waiting room, night · Back picture",
                 "Abandoned railway waiting room, night · Front picture"]
    fg = dialogs_pack.slot_help(SLOTS[1])
    assert "pure green (#00FF00)" in fg and "key" not in fg.lower() and "ff00ff" not in fg.lower()
    assert "chroma" not in dialogs_pack.plain_image_error(
        "Image refused: no transparency and no flat chroma background to key out (use pure #00ff00 or a PNG)")


def _story_open(studio, monkeypatch):
    monkeypatch.setattr(dialogs_pack, "reel_pack", lambda ep: INFO)
    at, fake = studio("done")
    button(at, "edit_episode").click().run()
    no_errors(at)
    return at, fake


def test_story_card_keeps_one_primary_and_explains_pack_changes(studio, monkeypatch):
    at, _ = _story_open(studio, monkeypatch)
    ks = keys(at.main)
    assert "ep_packx_row" in ks
    pop = next(p for p in at.get("popover") if p.proto.popover.label == "Review pack changes · 1")
    assert pop.proto.popover.type in ("", "secondary")               # the popover button itself is not pink
    inside = {b.key for b in pop.button}
    assert inside == {"ep_upgrades"}                                  # Apply lives inside, after the explanation
    prim = [b.label for b in at.button if b.proto.type == "primary" and b.key and b.key.startswith("ep_")
            and b.key not in inside and b.key != "ep_notes_save"]     # Save notes: inside Direction, greyed
    assert prim == [], prim             # a Done Story card has no main button (gate 10): the Next strip names it
    assert button(at, "ep_images").proto.type == "secondary"
    h = html(at)
    assert "Shots 1-5: the place changes from Abandoned house to Abandoned railway waiting room, night." in h
    assert "Lines, recordings and voices stay as they are" in h
    assert "Chanakya has a temporary look" in h and "chanakya: temporary look" not in h
    assert [b.label for b in at.button if b.key == "ep_images"] == ["Add pack pictures · 2 missing"]
    assert [b.label for b in at.button if b.key == "ep_upgrades"] == ["Apply this change"]   # one listed change


def test_pack_pictures_dialog_explains_itself(studio, monkeypatch):
    at, _ = _story_open(studio, monkeypatch)
    button(at, "ep_images").click().run()
    no_errors(at)
    h = html(at)
    assert "Your pack asked for its own pictures" in h
    # the pictures are for a place the shots do not use yet: the dialog says when they switch to it
    assert "Shots 1-5 use a stand-in place (Abandoned house) for now" in h
    assert "switch to this place by themselves when its last picture is added" in h
    assert "2 of 2 pictures still missing" in h
    # one box per place: its name once, then each of its pictures by layer
    assert "<b>Abandoned railway waiting room, night</b>" in h and ">Front picture &nbsp;" in h
    assert "railway_waiting_room/fg" not in h and "key #" not in h
    drop = next(u for u in at.get("file_uploader") if u.proto.id.endswith("im_drop"))
    assert drop.proto.label.startswith("Several pictures at once?")
    assert drop.proto.label_visibility.value != 2         # COLLAPSED is 2: the top uploader has a visible label


def test_green_key_prompt_keeps_green_chroma():
    from app.api import pack_model, pack_vocab
    ctx = pack_model.Ctx(pack_vocab.live()) if hasattr(pack_model, "Ctx") else None
    if ctx is None:
        return
    out = pack_model.norm_image({"prompt": "a pillar on the left; everything else pure flat #00FF00 green."},
                                "fg", "x", ctx, "where")
    assert out["chroma"] == "00ff00"
    out = pack_model.norm_image({"prompt": "a tree and leaves; everything else pure #00FF00 green."},
                                "fg", "x", ctx, "where")
    assert out["chroma"] == "ff00ff"                     # real green things: magenta key


def test_reel_pack_api_gives_slot_names_and_shot_numbers():
    src = (ROOT / "app" / "api" / "pack_apply.py").read_text()
    assert '"name": str(doc.get("name")' in src and '"shot_no": _shot_no(up)' in src
    from app.api import pack_apply
    assert pack_apply._shot_no({"ops": [{"path": ["shots", 4], "set": {}}]}) == 5
    assert pack_apply._shot_no({"ops": []}) is None


# ------------------------------------------------------------------ 4. cue sheet: during vs after
def test_cue_sheet_says_during_for_the_same_shot_and_after_for_a_silent_one(monkeypatch):
    raw = ('Sounds to add in the app: r (uncensored, 9.0 s)\n\n'
           '00:00.0 - 00:06.0  shot 01_bunty (after Bunty: "Sir, kal exam hai")  "Fahh shout"\n'
           '00:07.0 - 00:08.0  shot s03 (after Bunty: "Sir, kal exam hai")  "Chappal hit"\n')
    monkeypatch.setattr(dialogs_sound, "reel_sfx", lambda ep: {"shots": [
        {"id": "01_bunty", "n": 1, "speaker": "bunty", "speaker_name": "Bunty"},
        {"id": "s03", "n": 3, "speaker": None}]})
    monkeypatch.setattr(flow.st, "session_state", {"_P_run": {"sections": {
        "episode": {"id": "r", "title": "Uno Night"},
        "render": {"videos": {"uncensored": {"exists": True, "mtime": 1}}}}}})
    out = dialogs_sound.human_cues("r", raw, "uncensored")
    assert out.splitlines()[0] == "Sounds to add in the Instagram or YouTube editor: Uno Night (video, 9.0 s)"
    assert "Shot 1 (during Bunty's line: " in out
    assert "Shot 3 (after Bunty's line: " in out
    assert "uncensored" not in out


def test_video_summary_does_not_say_uncensored_with_one_version():
    from studio_ui import sec_render
    rd = {"state": "done", "duration": 9.0, "videos": {"uncensored": {"exists": True}}}
    assert "uncensored" not in sec_render.summary(rd)
    rd["videos"]["clean"] = {"exists": True}
    assert "uncensored + beeped" in sec_render.summary(rd)


# ------------------------------------------------------------------ 5. step 4 hint follows Autopilot
def test_process_running_hint_follows_autopilot():
    on = flow.step_hint("process", "running", True, True)
    off = flow.step_hint("process", "running", False, False)
    assert "made by itself" in on
    assert "press Make video in step 6" in off and "the video is made after this" not in off
    assert flow.step_hint("process", "running", True, False) == off       # Video part of Autopilot off


def test_process_card_passes_the_video_autopilot():
    src = (UI / "sec_process.py").read_text()
    assert 'ap.get("render", True)' in src.split("flow.step_hint(\"process\"", 1)[1][:200]


# ------------------------------------------------------------------ 6. deleted sounds: a way back
def test_deleted_sounds_listed_with_restore(snd):
    at, _, stub = snd()
    stub.trash = [{"id": "fahh-old", "name": "Old fahh", "deleted_at": 1, "days_left": 29,
                   "used_in": [{"ep": "demo", "title": "Class Group Disaster"}], "can_restore": True}]
    button(at, "rs_sounds").click().run()
    assert not at.exception
    h = html(at)
    exp = [e.label for e in at.expander]
    assert any(x.startswith("Deleted sounds · 1") for x in exp), exp
    assert "Old fahh" in h and "29 days left" in h and "still in Class Group Disaster" in h
    b = button(at, f"snd_tr_rs_{dialogs_sound._k('fahh-old')}")
    assert b.label == "Restore sound"
    b.click().run()
    assert stub.find("POST", "/api/sounds/fahh-old/restore")


def test_missing_sound_in_this_reel_has_restore(snd):
    at, _, stub = snd(run=False)
    stub.missing = ["fahh-old"]
    stub.trash = [{"id": "fahh-old", "name": "Old fahh", "deleted_at": 1, "days_left": 29, "used_in": [],
                   "can_restore": True}]
    at.session_state["dialog"] = {"name": "sounds", "ep": "demo", "view": "reel"}
    at.session_state["snd_view"] = "This reel"
    at.run()
    assert not at.exception
    h = html(at)
    assert "Old fahh was deleted from My sounds. Restore it, or remove it from its shots below." in h
    assert any(b.label == "Restore sound" for b in at.button)


def test_delete_confirm_names_the_way_back():
    src = (UI / "dialogs_sound.py").read_text()
    assert "Deleting breaks those reels" not in src and "remove it or restore it\")" not in src
    assert "Deleted sounds (at the bottom of Sounds > Library)" in src


def test_trash_api_lists_and_restores(real_client, tmp_path):
    from test_sound_api import save, upload
    c = real_client
    assert c.get("/api/sounds/trash").json() == {"trash": [], "days": 30}
    d = upload(c, tone_wav(tmp_path / "chappal_slap.wav", noise=0.002))
    assert save(c, d["draft_id"]).status_code == 201
    assert c.delete("/api/sounds/chappal-hit").status_code == 200
    t = c.get("/api/sounds/trash").json()["trash"]
    assert [(r["id"], r["name"], r["days_left"], r["can_restore"]) for r in t] == [
        ("chappal-hit", "Chappal hit", 30, True)]
    assert c.post("/api/sounds/chappal-hit/restore").status_code == 200
    assert c.get("/api/sounds/trash").json()["trash"] == []


# ------------------------------------------------------------------ 7. wording mismatches
def test_silent_take_wording_matches_and_fits_uploads():
    from app.api import pipeline, safety
    assert pipeline.SHORT_WARN["silent"] == "almost silent"
    t = safety.WARNING_TEXT["silent"]
    assert t.startswith("Almost silent") and "upload another file" in t


def test_cast_wording_matches_the_next_strip():
    src = (ROOT / "app" / "api" / "pipeline.py").read_text()
    assert 'f"Pick a voice for {c[\'name\']}"' in src and "Make a voice for" not in src


def test_lock_all_says_who_still_needs_a_voice(studio):
    at, fake = studio("voices", run=False)
    fake.chars["principal"]["locked"] = True
    fake.chars["sir"].update(has_voice=False, locked=False)
    fake.voice_of["sir"] = None
    at.run()
    no_errors(at)
    if not any(b.key == "lock_all" for b in at.button) and any(b.key == "edit_cast" for b in at.button):
        button(at, "edit_cast").click().run()
    b = button(at, "lock_all")
    assert b.disabled
    assert "Sharma Sir still needs a voice" in html(at)


def test_language_help_only_promises_two_reels_when_offered():
    src = (UI / "dialogs_cast.py").read_text()
    assert "if TWIN in langs else" in src and "offer Hindi + English: two reels" in src


# ------------------------------------------------------------------ 8. unfinished edit of a saved sound
def test_unfinished_edit_draft_is_marked(snd):
    at, _, stub = snd()
    stub.draft["replace"] = "chappal-hit"
    stub.draft["suggest"]["name"] = "Chappal hit"
    at.session_state["dialog"] = {"name": "sounds", "view": "add"}
    at.session_state["snd_view"] = "Add sounds"
    at.run()
    assert not at.exception
    h = html(at)
    assert "Unfinished edit of Chappal hit (already in My sounds)" in h
    labels = {b.label for b in at.button}
    assert "Finish editing" in labels and "Discard changes" in labels


def test_story_card_offers_restore_for_a_deleted_sound(snd):
    at, fake, stub = snd(run=False)
    fake.ep_errors = ["Episode file demo.yaml is invalid: shot 3 (03_sir): sfx sound 'chappal-hit' is not in My "
                      "sounds or the built-in sounds. (deleted? restore it in the Sounds window)"]
    stub.trash = [{"id": "chappal-hit", "name": "Chappal hit", "deleted_at": 1, "days_left": 30,
                   "used_in": [{"ep": "demo", "title": "Demo", "shots": ["03_sir"], "shot_n": [3]}],
                   "can_restore": True}]
    at.run()
    assert not at.exception
    h = html(at)
    assert "This reel uses a sound you deleted" in h and "Chappal hit (shot 3)" in h
    b = button(at, f"ep_miss_rs_{dialogs_sound._k('chappal-hit')}")
    assert b.label == "Restore sound"
    b.click().run()
    assert stub.find("POST", "/api/sounds/chappal-hit/restore")


def test_a_doubtful_take_still_asks_after_a_reload(studio):
    at, fake = studio("record")                     # line 3 has a saved take with a warning (no session memory)
    ids = [s["id"] for s in fake.episodes["demo"]["shots"] if s.get("speaker")]
    warn_lid = ids[2]
    at.session_state["cur_line"] = {"demo": warn_lid}
    at.run()
    assert any(b.key == "rec_keep" for b in at.button) and any(b.key == "rec_redo" for b in at.button)
    button(at, "rec_redo").click().run()            # Record again: the mic comes back, the question does not
    assert not any(b.key == "rec_keep" for b in at.button)


def test_step4_waits_for_step3_instead_of_starting_soon_with_autopilot_off(client, fake_workers):
    from app_fixtures import lock_voices, make_fresh, record
    from test_app_pipeline import P
    record(client.root, "01_bunty")
    lock_voices(client, "bunty", "pappu")
    make_fresh("ep1", ["01_bunty"])
    record(client.root, "02_pappu", amp=0.0)          # an almost silent take: waits for Keep / Record again
    client.put("/api/episodes/ep1/autopilot", json={"on": False})
    p, s = P(client)
    assert p["autopilot"]["on"] is False
    assert s["process"] == "locked" and s["record"] == "ready"
    assert p["next"]["text"] == "Check line 2: almost silent"
