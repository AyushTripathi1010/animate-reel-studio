"""UI polish gate 10: Record shows character names (never ids), Edit sound reuses the open re-edit draft, a Done
Story card has no primary button, the From AI check says which voice a new character gets, and picture notes do
not say 'shots 1-5' on a reel of 4 lines without explaining it. (Noise beds as steady sounds: test_ui_polish_api.)"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from pack_fixtures import real_client, real_root  # noqa: E402,F401
from sound_fixtures import tone_wav  # noqa: E402
from test_ui_studio import button, html, no_errors, studio  # noqa: E402,F401
from test_ui_gate5 import SLOTS  # noqa: E402

from studio_ui import dialogs_pack, flow  # noqa: E402


# ------------------------------------------------------------------ 1. names, not ids, on the teleprompter
def test_speaker_name_prefers_the_reels_cast_then_the_library():
    P = {"sections": {"cast": {"chars": [{"id": "station_wali", "name": "Station Wali"},
                                         {"id": "sir", "name": "Sharma Sir"}]}}}
    assert flow.speaker_name(P, "sir") == "Sharma Sir"
    assert flow.speaker_name(P, "station_wali") == "Station Wali"
    assert flow.speaker_name({}, "") == ""
    assert "_" not in flow.speaker_name({}, "station_wali")


def test_teleprompter_shows_the_characters_name(studio):
    at, fake = studio("waiting")
    i = fake.line_ids().index("11_sir")
    next(b for b in at.button if (b.key or "").startswith(f"dot__{i}__")).click().run()
    no_errors(at)
    h = html(at)
    assert '<span class="tp-spk">Sharma Sir</span>' in h
    assert '<span class="tp-spk">sir</span>' not in h


def test_record_card_has_no_raw_speaker_print():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app" / "ui" / "studio_ui" / "sec_record.py").read_text()
    assert 'flow.esc(line["speaker"])' not in src and "flow.speaker_name(P, line[\"speaker\"])" in src


# ------------------------------------------------------------------ 2. Edit sound reuses the open edit
def _saved_sound(c, tmp_path) -> str:
    r = c.post("/api/sounds/drafts", files=[("files", ("chappal_slap.wav",
                                                       tone_wav(tmp_path / "chappal_slap.wav").read_bytes()))])
    d = r.json()["drafts"][0]
    body = {"name": "Chappal hit", "category": "hit", "tags": ["chappal"], "origin": {"kind": "own"},
            "edit": {"start": 0.0, "end": None, "auto_trim": False}}
    r = c.post(f"/api/sounds/drafts/{d['draft_id']}/save", json=body)
    assert r.status_code == 201, r.text
    return r.json()["sound"]["id"]


def _reedits(c, sid) -> list[dict]:
    return [d for d in c.get("/api/sounds/drafts").json()["drafts"]
            if d.get("how") == "reedit" and d.get("replace") == sid]


def test_edit_sound_pressed_again_reuses_the_open_draft(real_client, tmp_path):
    c = real_client
    sid = _saved_sound(c, tmp_path)
    ids = {c.post(f"/api/sounds/{sid}/reedit").json()["draft"]["draft_id"] for _ in range(4)}
    assert len(ids) == 1
    assert len(_reedits(c, sid)) == 1
    did = ids.pop()
    # an edit in progress (the editor's preview stores it) is what the next press opens
    edit = {"start": 0.05, "end": 0.4, "gain_db": -3, "auto_trim": False}
    r = c.post(f"/api/sounds/drafts/{did}/preview", json={"category": "hit", "edit": edit})
    assert r.status_code == 200, r.text
    again = c.post(f"/api/sounds/{sid}/reedit").json()["draft"]
    assert again["draft_id"] == did and again["edit"]["end"] == 0.4 and again["sound"]["name"] == "Chappal hit"
    assert len(_reedits(c, sid)) == 1
    # once the sound is saved again, Edit sound starts from the new version
    r = c.post(f"/api/sounds/drafts/{did}/save", json={"name": "Chappal hit", "category": "hit", "tags": ["chappal"],
                                                        "origin": {"kind": "own"}, "replace": sid, "edit": edit})
    assert r.status_code == 201, r.text
    new = c.post(f"/api/sounds/{sid}/reedit").json()["draft"]
    assert new["draft_id"] != did


def test_stacked_untouched_copies_are_collapsed(real_client, tmp_path):
    """Drafts left by earlier builds (no 'based_on'): identical untouched copies become one."""
    import json
    from app.api import sounds
    c = real_client
    sid = _saved_sound(c, tmp_path)
    first = c.post(f"/api/sounds/{sid}/reedit").json()["draft"]["draft_id"]
    # fake two older copies made before reuse existed
    for _ in range(2):
        e = sounds.get_entry(sid)
        v = sounds.new_draft({"audio": sounds.sl().read_wav(sounds.sl().lib_dir(sounds.root()) / e["source"])[0],
                              "content_sha": e.get("content_sha"), "original_name": "x.wav", "duration": 1.0,
                              "warnings": []}, "reedit", replace=sid, edit=e.get("edit"))
        m = json.loads((sounds._draft_path(v["draft_id"]) / "meta.json").read_text())
        assert "based_on" not in m
    assert len(_reedits(c, sid)) == 3
    got = c.post(f"/api/sounds/{sid}/reedit").json()["draft"]["draft_id"]
    assert len(_reedits(c, sid)) == 1 and got in {d["draft_id"] for d in _reedits(c, sid)}
    assert first  # the kept one is one of them


# ------------------------------------------------------------------ 3. a Done Story card has no primary
def test_done_story_card_has_no_primary_button(studio):
    at, _ = studio("done")
    button(at, "edit_episode").click().run()
    no_errors(at)
    assert button(at, "ep_edit").proto.type == "secondary"
    assert button(at, "ep_paste").proto.type == "secondary"


def test_story_with_errors_keeps_edit_lines_primary():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app" / "ui" / "studio_ui" / "sec_episode.py").read_text()
    assert 'type="primary" if not gone and (errors or (not empty and state != "done")) else "secondary"' in src


# ------------------------------------------------------------------ 4. wording
def test_new_character_chip_names_the_voice(monkeypatch):
    shown = []
    monkeypatch.setattr(dialogs_pack.st, "html", lambda s, *a, **k: shown.append(s))
    monkeypatch.setattr(flow, "muted", lambda s, *a, **k: shown.append(s))
    monkeypatch.setattr(flow, "warn_line", lambda s, *a, **k: shown.append(s))
    monkeypatch.setattr(flow, "same_title_note", lambda *a, **k: "")
    rep = {"status": "ok", "title": "Station Wali", "summary": "1 reel", "reels": [], "counts": {},
           "characters_new": [{"id": "station_wali", "name": "Station Wali", "voice_name": "Jahnavi · professional"}],
           "locations_new": [], "slots": [], "items": []}
    try:
        dialogs_pack.result_panel("np", rep)
    except Exception:  # noqa: BLE001 - the buttons after the chips need a running app; the chips came first
        pass
    t = "\n".join(shown)
    assert "New character: Station Wali (voice: Jahnavi · professional)" in t
    assert "picked by the app" in t and "step 2 Cast & voices" in t


def test_picture_notes_say_every_shot_and_explain_silent_shots():
    s = SLOTS[0]
    wait = {"shots": [1, 2, 3, 4, 5], "used": "abandoned-house", "ready": False, "for_pictures": True}
    note = dialogs_pack.place_note(s, 2, wait, "make", n_shots=5)
    assert note.startswith("All shots of this reel use a stand-in place") and "1-5" not in note
    assert dialogs_pack.place_note(s, 2, dict(wait, shots=[1, 2, 3]), "make", n_shots=5).startswith("Shots 1-3")
    shots = [{"speaker": "a"}, {"speaker": "b"}, {"speaker": "a"}, {"speaker": "b"}, {}]
    assert dialogs_pack.shot_count_note(shots) == ("Shots are counted with the pictures that have no line too: this "
                                                   "reel has 5 shots, 4 with a line and 1 without.")
    assert dialogs_pack.shot_count_note(shots[:4]) == ""
