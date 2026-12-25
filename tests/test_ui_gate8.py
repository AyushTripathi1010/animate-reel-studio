"""UI polish gate 8: a reel fresh from a pack has no pack changes to review (a place waiting for its pictures is
its own kind, `for_pictures`), picture notes follow Autopilot, Edit sound keeps the saved range, This reel uses the
Library's names for built-in sounds, the cue sheet never ends after the video, and the Post card has one primary."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import yaml

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import client, data_root, fake_workers  # noqa: E402,F401
from pack_fixtures import real_client, real_root  # noqa: E402,F401
from sound_fixtures import tone_wav  # noqa: E402
from test_ui_studio import button, html, keys, no_errors, studio  # noqa: E402,F401
from test_ui_gate5 import SLOTS, READY  # noqa: E402

from studio_ui import dialogs_pack, dialogs_sound, flow  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def example(prefix: str) -> str:
    return next((ROOT / "pack_kit" / "examples").glob(prefix + "_*.txt")).read_text()


# ------------------------------------------------------------------ 1. fresh pack reel: nothing to review
def test_fresh_s6_reel_has_no_pack_changes_only_pictures_to_add(real_client):
    c = real_client
    rep = c.post("/api/packs/check", json={"text": example("s6")}).json()
    ep = c.post("/api/packs/apply", json={"pending_id": rep["pending_id"]}).json()["episodes"][0]
    ups = c.get(f"/api/reels/{ep}/pack").json()["upgrades"]
    assert ups["ready"] == []                                   # no 'Review pack changes' on a new reel
    assert [u["shot_no"] for u in ups["for_pictures"]] == [1, 2, 3, 4, 5]
    # a plain Apply never switches a place that waits for its pictures
    assert c.post(f"/api/reels/{ep}/upgrades/apply").json()["applied"] == 0
    data = c.get(f"/api/episodes/{ep}").json()["episode"]
    assert "railway_waiting_room" not in yaml.safe_dump(data["shots"][:5])


INFO_PICS = {"pack": {"id": "station_wali"}, "slots": SLOTS,
             "upgrades": {"ready": [], "for_pictures": READY, "waiting": [], "temporary_look": []}}


def test_story_card_of_a_fresh_pack_reel_shows_pictures_not_changes(studio, monkeypatch):
    monkeypatch.setattr(dialogs_pack, "reel_pack", lambda ep: INFO_PICS)
    at, _ = studio("done")
    button(at, "edit_episode").click().run()
    no_errors(at)
    assert not [p for p in at.get("popover") if "Review pack changes" in p.proto.popover.label]
    assert "ep_upgrades" not in keys(at.main)
    assert [b.label for b in at.button if b.key == "ep_images"] == ["Add pack pictures · 2 missing"]


def test_pack_pictures_offers_the_no_image_ai_way_with_advice(studio, monkeypatch):
    monkeypatch.setattr(dialogs_pack, "reel_pack", lambda ep: INFO_PICS)
    calls = []

    def act(method, path, ok=None, **kw):
        calls.append((method, path, kw.get("json")))
        return {"applied": 5}
    monkeypatch.setattr(flow, "act", act)
    at, _ = studio("done")
    button(at, "edit_episode").click().run()
    button(at, "ep_images").click().run()
    no_errors(at)
    h = html(at)
    assert "Shots 1-5 use a stand-in place (Abandoned house) for now" in h
    pop = next(p for p in at.get("popover") if p.proto.popover.label == "No image AI? Use this place now")
    assert "Better: add the pictures below" in h and "simple shapes" in h
    next(b for b in pop.button if b.label == "Switch the shots now").click().run()
    assert len(calls) == 1 and calls[0][0] == "POST" and calls[0][1].endswith("/upgrades/apply")
    assert calls[0][2] == {"only": ["railway_waiting_room"]}


def test_review_pack_changes_counts_what_it_lists():
    lines = dialogs_pack.upgrade_lines(READY, [], {})
    assert len(lines) == 1                                      # 5 shots, one change: 'Review pack changes · 1'
    src = (ROOT / "app" / "ui" / "studio_ui" / "dialogs_pack.py").read_text()
    assert "When you made this reel, the app could not draw" not in src
    assert 'f"Review pack changes · {n}"' in src and "n = len(lines)" in src


# ------------------------------------------------------------------ 2. picture notes follow Autopilot
def test_place_notes_follow_autopilot():
    s = SLOTS[0]
    wait = {"shots": [1, 2, 3, 4, 5], "used": "abandoned-house", "ready": False, "for_pictures": True}
    auto = dialogs_pack.place_note(s, 2, wait, "auto")
    assert "made again by itself (Autopilot is on)" in auto and "Update video" not in auto
    assert "press Update video in step 6" in dialogs_pack.place_note(s, 0, None, "update")
    assert "Update video" not in dialogs_pack.place_note(s, 1, None, "make")
    filled = [dict(x, status="filled") for x in SLOTS]
    msgs = dialogs_pack.upload_messages({"slots": filled, "upgrades": {}},
                                        {"filled": [{"slot": "railway_waiting_room/bg"}]}, "auto")
    assert msgs == ["Added the Abandoned railway waiting room, night · Back picture. The video is made again by "
                    "itself (Autopilot is on)."]


# ------------------------------------------------------------------ 3. Edit sound keeps the saved range
def test_reedit_of_a_whole_sound_opens_untrimmed(real_client, tmp_path):
    c = real_client
    r = c.post("/api/sounds/drafts", files=[("files", ("chappal_slap.wav",
                                                       tone_wav(tmp_path / "chappal_slap.wav").read_bytes()))])
    d = r.json()["drafts"][0]
    body = {"name": "Chappal hit", "category": "hit", "tags": ["chappal"], "origin": {"kind": "own"},
            "edit": {"start": 0.0, "end": None, "auto_trim": False}}
    r = c.post(f"/api/sounds/drafts/{d['draft_id']}/save", json=body)
    assert r.status_code == 201, r.text
    sid = r.json()["sound"]["id"]
    dr = c.post(f"/api/sounds/{sid}/reedit").json()["draft"]
    assert dr["suggest"]["trim"] == [0.0, float(dr["duration"])]
    src = (ROOT / "app" / "ui" / "studio_ui" / "dialogs_sound.py").read_text()
    assert "(dur if replace and edit0 else tr[1])" in src


# ------------------------------------------------------------------ 4. one name for a built-in sound
def test_this_reel_names_built_in_sounds_like_the_library(real_client):
    from app.api import sounds
    row = sounds._sfx_row(0, {"name": "heartbeat", "at": 0}, "horror")
    assert row["label"] == "Heartbeat (horror)" and row["name"] == "heartbeat"
    row = sounds._sfx_row(0, {"sound": "builtin.horror.heartbeat", "at": 0}, "horror")
    assert row["label"] == "Heartbeat (horror)"


# ------------------------------------------------------------------ 5. the cue sheet ends with the video
def test_cue_sheet_never_ends_after_the_video(monkeypatch):
    raw = ('Sounds to add in the app: station_wali (uncensored, 13.7 s)\n\n'
           '00:00.0 - 00:02.0  shot s01 (after Jahnavi: "x")  "Fahh shout"\n'
           '00:12.8 - 00:14.0  shot s05 (after Jahnavi: "x")  "Chappal hit"\n')
    monkeypatch.setattr(dialogs_sound, "reel_sfx", lambda ep: {"shots": [{"id": "s01", "n": 1}, {"id": "s05", "n": 5}]})
    monkeypatch.setattr(flow.st, "session_state", {"_P_run": {}})
    out = dialogs_sound.human_cues("station_wali", raw, "uncensored")
    assert "00:12.8 - 00:13.7  Shot 5" in out and "00:14.0" not in out
    assert "00:00.0 - 00:02.0  Shot 1" in out


# ------------------------------------------------------------------ 6. Post: one primary action
def test_copy_caption_is_not_a_second_pink_button():
    css = (ROOT / "app" / "ui" / "studio_ui" / "theme.css").read_text()
    rule = re.search(r"\.st-key-rs_copy button,\.rs-copy\{([^}]*)\}", css).group(1)
    assert "--rs-next-h" not in rule and "box-shadow" not in rule


def test_docs_name_the_new_pack_labels():
    for p in ("docs/UI_GUIDE.md", "README.md"):
        t = (ROOT / p).read_text()
        assert "Apply N pack changes" not in t and "Apply these changes" in t
        assert "No image AI? Use this place now" in t


# ------------------------------------------------------------------ 7. delete + restore keeps the original
def test_delete_then_restore_keeps_both_files_so_edit_sound_still_works(real_client, tmp_path):
    c = real_client
    r = c.post("/api/sounds/drafts", files=[("files", ("chappal_slap.wav",
                                                       tone_wav(tmp_path / "chappal_slap.wav").read_bytes()))])
    d = r.json()["drafts"][0]
    body = {"name": "Chappal hit", "category": "hit", "tags": ["chappal"], "origin": {"kind": "own"},
            "edit": {"start": 0.1, "end": 0.5}}
    sid = c.post(f"/api/sounds/drafts/{d['draft_id']}/save", json=body).json()["sound"]["id"]
    lib = c.root / "sounds"
    files0 = (lib / "files" / f"{sid}.wav").read_bytes()
    src0 = (lib / "source" / f"{sid}.wav").read_bytes()
    assert files0 != src0                                       # the same name in two folders, different audio
    assert c.delete(f"/api/sounds/{sid}").status_code == 200
    assert c.post(f"/api/sounds/{sid}/restore").status_code == 200
    assert (lib / "files" / f"{sid}.wav").read_bytes() == files0
    assert (lib / "source" / f"{sid}.wav").read_bytes() == src0
    assert c.post(f"/api/sounds/{sid}/reedit").status_code == 200
