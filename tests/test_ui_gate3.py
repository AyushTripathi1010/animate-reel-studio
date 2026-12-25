"""Gate round 3 of the UI polish: the step that really blocks a card, unlocking a voice keeps a finished reel,
one meaning for "Clean", no internal ids (shots, speakers, reel ids) in front of the owner, the editor named
instead of "the app", the copied-sounds warning on the Post card, a clear From AI result, and button names that
match the Next strip and the dialog titles."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import client, data_root, fake_workers, write_wav  # noqa: E402,F401
from test_ui_sounds import snd  # noqa: E402,F401
from test_ui_studio import button, html, keys, studio  # noqa: E402,F401

from studio_ui import dialogs, dialogs_sound, flow, recorder  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "app" / "ui" / "studio_ui"


# ------------------------------------------------------------------ unlocking a voice keeps a finished reel
def test_unlocking_a_voice_keeps_the_finished_video_reachable(client, fake_workers):
    from test_app_pipeline import P, all_fresh_and_rendered
    all_fresh_and_rendered(client)
    _, s = P(client)
    assert s["process"] == "done" and s["render"] == "done" and s["publish"] == "ready"
    client.post("/api/characters/bunty/voice/lock", json={"locked": False})
    p, s = P(client)
    # nothing changed yet: the voiced lines, the video and its downloads stay
    assert s["cast"] == "ready" and s["process"] == "done" and s["render"] == "done" and s["publish"] == "ready"
    assert p["next"]["section"] == "cast" and p["next"]["text"] == "Lock all voices"
    # the voice really changes: the work waits for the lock (locked), the old video stays watchable (stale)
    write_wav(client.root / "voices" / "bunty.wav", freq=999)
    p, s = P(client)
    assert s["process"] == "locked" and s["render"] in ("locked", "stale")
    client.post("/api/characters/bunty/voice/lock", json={"locked": True})
    _, s = P(client)
    assert s["cast"] == "done" and s["process"] in ("ready", "stale", "waiting")


def test_unlock_confirm_says_what_really_happens(studio):
    src = (UI / "dialogs_cast.py").read_text()
    assert "Nothing changes until you do" not in src
    assert "the video stay as they are" in src and "Lock all" in src


# ------------------------------------------------------------------ one meaning for "Clean"
def test_video_versions_are_uncensored_and_beeped(studio):
    at, _ = studio("done")
    sc = [w for w in at.get("button_group") if (w.key or "").startswith("vid_variant_")]
    assert sc and list(sc[0].proto.options and [o.content for o in sc[0].proto.options]) == ["Uncensored", "Beeped"]
    labels_ = [b.proto.label for b in at.get("link_button")]
    assert "Download uncensored video (MP4)" in labels_ and "Download beeped video (MP4)" in labels_
    assert not any("Clean" in x for x in labels_)


def test_job_messages_say_beeped_and_name_the_editor():
    m = flow.humanize({}, "Video ready (uncensored, clean) · 2 sounds to add in the app")
    assert m == "Video ready (uncensored, beeped) · 2 sounds to add in the Instagram or YouTube editor"
    assert flow.humanize({}, "clean: direction checklist") == "beeped version: quality check"
    assert flow.humanize({}, "Rendering clean version") == "Making the beeped version"
    src = (ROOT / "app" / "api" / "tasks.py").read_text()
    assert "to add in the app\"" not in src and "Instagram or YouTube" in src


# ------------------------------------------------------------------ no internal ids
def test_cue_sheet_uses_title_shot_numbers_and_character_names(monkeypatch):
    raw = ('Sounds to add in the app: phone_jama_karo (clean, 11.0 s)\n'
           'These sounds are NOT in the video (copied or not cleared). Add them in Instagram.\n\n'
           '00:00.0 - 00:06.0  shot 01_bunty (after Bunty: "Bhenchod, Sir aa gaye!")  "Fahh shout"  from: a reel\n'
           '00:07.7 - 00:08.9  shot 04_sir (after Sir: "Bunty... haath mein kya hai?")  "Chappal"  from: x\n')
    monkeypatch.setattr(dialogs_sound, "reel_sfx", lambda ep: {"shots": [
        {"id": "01_bunty", "n": 1, "speaker": "bunty", "speaker_name": "Bunty"},
        {"id": "04_sir", "n": 4, "speaker": "sir", "speaker_name": "Sharma Sir"}]})
    monkeypatch.setattr(flow.st, "session_state", {"_P_run": {"sections": {"episode": {
        "id": "phone_jama_karo", "title": "Phone Jama Karo"}}}})
    out = dialogs_sound.human_cues("phone_jama_karo", raw, "clean")
    first = out.splitlines()[0]
    assert first == "Sounds to add in the Instagram or YouTube editor: Phone Jama Karo (beeped video, 11.0 s)"
    # each sound starts inside its own speaker's shot: it plays DURING that line, not after it
    assert "Shot 1 (during Bunty's line:" in out and "Shot 4 (during Sharma Sir's line:" in out
    assert "01_bunty" not in out and "04_sir" not in out and "phone_jama_karo" not in out
    assert "in the app" not in out and out.endswith("\n")


def test_shot_labels_use_the_character_name(monkeypatch):
    sh = {"id": "04_sir", "n": 4, "speaker": "sir", "speaker_name": "Sharma Sir", "dialogue": "Bunty..."}
    assert dialogs_sound.shot_label(sh) == 'Shot 4 · Sharma Sir: "Bunty..."'
    monkeypatch.setattr("studio_ui.dialogs_cast.roster", lambda: {"characters": [{"id": "chudail", "name": "Saaya"}]})
    assert dialogs_sound.shot_label({"n": 2, "speaker": "chudail", "dialogue": "Hmm"}) == 'Shot 2 · Saaya: "Hmm"'


def test_sound_api_gives_speaker_names_and_shot_numbers():
    src = (ROOT / "app" / "api" / "sounds.py").read_text()
    assert '"speaker_name"' in src and '"shot_n"' in src


def test_edit_lines_speaker_column_shows_names_and_saves_ids():
    chars = [{"id": "sir", "name": "Sharma Sir"}, {"id": "bunty", "name": "Bunty"}, {"id": "x1", "name": "Bunty"}]
    lab = dialogs.speaker_labels(["sir", "bunty", "x1", "pappu"], chars)
    assert lab["sir"] == "Sharma Sir" and lab["pappu"] == "Pappu"
    assert lab["bunty"] == "Bunty (bunty)" and lab["x1"] == "Bunty (x1)"          # same name: never ambiguous
    back = dialogs.rows_to_ids([{"id": "04_sir", "speaker": "Sharma Sir"}, {"speaker": dialogs.SILENT}],
                               {v: k for k, v in lab.items()})
    assert back[0]["speaker"] == "sir" and back[1]["speaker"] == dialogs.SILENT


def test_edit_lines_table_lists_names_not_ids(studio):
    at, _ = studio("done")
    button(at, "edit_episode").click().run()
    button(at, "ep_edit").click().run()
    assert not at.exception, [e.value for e in at.exception]
    df = next(e for e in at.get("dataframe") if e.key and e.key.startswith("dl_editor_"))
    cfg = json.loads(df.proto.columns)
    opts = cfg["speaker"]["type_config"]["options"]
    vals = [o["value"] if isinstance(o, dict) else o for o in opts]
    assert "Sharma Sir" in vals and "sir" not in vals
    assert "Sharma Sir" in df.value["speaker"].tolist()           # the rows show names too


def test_delete_sound_names_shot_numbers_not_ids():
    src = (UI / "dialogs_sound.py").read_text()
    assert '(shots {sh})' not in src and 'shot_n' in src


# ------------------------------------------------------------------ copied sounds before posting
def test_post_card_warns_about_copied_sounds_and_opens_the_cue_sheet(snd):
    at, _, _ = snd("done")
    assert not at.exception, [e.value for e in at.exception]
    assert "rs_pub_cues" in keys(at.main)
    assert "Before you post: add 2 copied sounds in the Instagram or YouTube editor" in html(at)
    button(at, "pub_cues").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.session_state["dialog"]["name"] == "cues"


def test_add_to_shot_warning_names_the_editor():
    src = (UI / "dialogs_sound.py").read_text()
    assert "add it in the app" not in src and "to add in the app " not in src


# ------------------------------------------------------------------ From AI: a clean check says it is enough
def test_from_ai_clean_check_says_nothing_else_is_needed(monkeypatch):
    from test_pack_kit import REPORT, _pack_app
    rep = {**REPORT, "status": "ok", "summary": "1 reel · 0 fixes · 0 warnings · 0 errors",
           "reels": [{"key": "a", "ids": ["a"], "status": "ok"}], "items": [], "fix_request": None,
           "counts": {"E": 0, "F": 0, "W": 0, "I": 0}}
    at, _ = _pack_app(monkeypatch, rep)
    at.session_state["dialog"] = {"name": "new_reel"}
    at.run()
    at.text_area(key="nrai_text").set_value("%% REELPACK BEGIN v3 %%\n...")
    next(b for b in at.button if b.key == "nrai_go").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    h = html(at)
    assert "Step 2 · Done" in h and "Nothing else is needed: press Create the reel" in h
    assert "fix or the rest of its answer" not in h and "merged into the pack above" not in h
    assert any("only if it was cut off" in e.proto.label for e in at.expander)
    assert next(b for b in at.button if b.key == "nrai_apply").label == "Create the reel"


def test_from_ai_with_errors_keeps_the_paste_box_open(monkeypatch):
    from test_pack_kit import _pack_app
    at, _ = _pack_app(monkeypatch)
    at.session_state["dialog"] = {"name": "new_reel"}
    at.run()
    at.text_area(key="nrai_text").set_value("%% REELPACK BEGIN v3 %%\n...")
    next(b for b in at.button if b.key == "nrai_go").click()
    at.run()
    h = html(at)
    assert "Step 2 · Paste the AI&#x27;s fixed answer" in h or "Step 2 · Paste the AI's fixed answer" in h
    assert "Read the errors in Details: press Create 1 of 2 reels now, or fix them first" in h


# ------------------------------------------------------------------ the same names everywhere
def test_next_strip_uses_the_button_names():
    from app.api import pipeline
    assert pipeline._next_text("cast", {"cast": {"state": "ready", "chars": []}}) == "Lock all voices"
    assert pipeline._next_text("render", {"render": {"state": "ready"}}) == "Make video"
    assert pipeline._next_text("render", {"render": {"state": "stale", "changed": ["a"]}}) == \
        "Update video (1 line changed)"
    assert pipeline._next_text("episode", {"episode": {"state": "ready", "id": "x"}}) == "Paste a script"


def test_dialog_titles_match_their_buttons():
    src = "".join(p.read_text() for p in UI.glob("*.py"))
    titles = set(re.findall(r'@st\.dialog\("([^"]+)"', src))
    assert "Paste a script" in titles and "Paste script" not in titles
    assert "Voice options" in titles and "Pack pictures" in titles


def test_sound_recorder_buttons_pair_a_verb_with_an_object():
    for lab in ("Start recording", "Stop recording", "Record again", "Use this take"):
        assert lab in recorder.HTML
    for old in (">Retake<", "&#9679; Record<", "&#9632; Stop<"):
        assert old not in recorder.HTML


def test_guide_matches_the_screens():
    g = (ROOT / "docs" / "UI_GUIDE.md").read_text()
    assert "stays grey" not in g and "are below" not in g
    assert "*Beeped*" in g and "*Uncensored* / *Clean*" not in g and "the app's own editor" not in g
    assert "Open cue sheet" in g and "Start over with another answer" in g
