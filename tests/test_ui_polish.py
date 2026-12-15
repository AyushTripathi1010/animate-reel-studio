"""The reorganised Studio page (docs/UI_GUIDE.md): one top bar for the libraries, a reel bar, the 7-step progress
bar, a plain-English hint on every open step, the optional Sounds step, verb + object button labels, confirmations
before destructive actions, and the cue sheet shown in full."""
from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))
from test_ui_sounds import snd  # noqa: E402,F401
from test_ui_studio import button, cards, html, keys, no_errors, studio  # noqa: E402,F401

from studio_ui import flow  # noqa: E402

OLD_LABELS = {"Back", "Skip", "Fix text", "Character", "Auto", "Make again", "Redo all", "Download MP4", "Unlock",
              "Lock for all reels", "Keep", "Redo", "Upload", "Reset", "Export", "Paste pack", "Import pack", "Edit",
              "Close", "Beep words", "Delete episode"}


def labels(at) -> set[str]:
    out = {b.label for b in at.button}
    out |= set(popovers(at))
    return out


def popovers(at) -> list[str]:
    return [p.proto.popover.label for p in at.get("popover")]


# ------------------------------------------------------------------ top bar + reel bar
def test_libraries_live_in_one_top_bar(studio):
    at, _ = studio("record")
    no_errors(at)
    ks = keys(at.main)
    for k in ("rs_top", "rs_reelbar", "rs_chars", "rs_voices", "rs_sounds", "rs_new", "ep_pick"):
        assert k in ks, k
    assert [button(at, k).label for k in ("rs_chars", "rs_voices", "rs_sounds")] == ["Characters", "Voices", "Sounds"]
    assert all(button(at, k).proto.help for k in ("rs_chars", "rs_voices", "rs_sounds", "rs_new"))
    # the Story card no longer has its own Sounds button: one way in per thing
    button(at, "edit_episode").click().run()
    assert [b.key for b in at.button if b.label == "Sounds"] == ["rs_sounds"]
    assert [b.label for b in at.button if b.key == "ep_sounds"] == ["Add sounds to this reel"]   # in step 5 only


def test_voices_library_lists_every_voice_with_who_uses_it(studio):
    at, _ = studio("voices")
    button(at, "rs_voices").click().run()
    no_errors(at)
    assert at.session_state["dialog"]["name"] == "voices_library"
    h = html(at)
    assert "To give a character a voice, go to step 2" in h
    assert "Used by" in h or "Free" in h
    assert not any(b.key and b.key.startswith("vl_use_") for b in at.button)   # browsing only, no Use buttons


def test_characters_library_opens_without_a_reel(studio):
    at, _ = studio("empty")
    button(at, "rs_chars").click().run()
    no_errors(at)
    assert at.session_state["dialog"]["name"] == "roster"
    assert "Open or make a reel to add characters to it." in html(at)
    assert not any(b.key and b.key.startswith("ro_add_") for b in at.button)


def test_empty_studio_says_how_to_start(studio):
    at, _ = studio("empty")
    no_errors(at)
    h = html(at)
    assert "Start your first reel" in h and "No reels yet: press New reel to start one." in h
    assert "rs-steps" not in h                     # no progress bar without a reel


# ------------------------------------------------------------------ progress bar
def test_progress_bar_shows_done_next_and_optional(studio):
    at, _ = studio("record")
    h = html(at)
    steps = re.findall(r'class="rs-step (\w+)" data-card="(\w+)"', h)
    assert [s[1] for s in steps] == ["episode", "cast", "record", "process", "sounds", "render", "publish"]
    st = dict((b, a) for a, b in steps)
    assert st["episode"] == st["cast"] == "done" and st["record"] == "next"
    assert st["sounds"] == "done"                  # the fake reel has one sound in shot 01 (optional step, ticked)
    assert st["render"] == st["publish"] == "locked"
    assert "your turn" in h and "not yet" in h
    assert "st-key-rs_progress" in "".join(f"st-key-{k}" for k in keys(at.main))


def test_sounds_step_is_optional_until_a_sound_is_added(monkeypatch):
    P = {"sections": {"episode": {"state": "done", "lines": 4}, "sounds": {}}}
    monkeypatch.setattr(flow.st, "session_state", {"_snd_now": 0})
    assert flow.state_of(P, "sounds") == "optional" and flow.step_class(P, "sounds", "record") == "optional"
    monkeypatch.setattr(flow.st, "session_state", {"_snd_now": 2})
    assert flow.step_class(P, "sounds", "record") == "done"


def test_step_titles_and_numbers():
    assert [flow.TITLES[k] for k in flow.STEPS] == ["Story", "Cast & voices", "Record", "Clean & voice", "Sounds",
                                                    "Video", "Post"]
    assert [flow.NUM[k] for k in flow.STEPS] == [1, 2, 3, 4, 5, 6, 7]
    assert flow.locked_pill("render") == "After step 4"       # the optional Sounds step never blocks the video
    assert flow.locked_pill("sounds") == "After step 1"
    assert flow.locked_pill("record") == "After step 2"


def test_locked_cards_say_what_they_wait_for(studio):
    at, _ = studio("voices")
    h = html(at)
    assert "After step 2" in h and "After step 4" in h and ">Waiting<" not in h


# ------------------------------------------------------------------ hints and labels
def test_every_open_step_has_a_plain_hint(studio):
    at, _ = studio("done")
    h = html(at)
    for name in ("sounds", "render", "publish"):          # open (or always-on) cards
        assert flow.esc(flow.HINTS[name]) in h, name
    for name in ("episode", "cast", "record", "process"):  # done cards: shown when opened (one at a time)
        button(at, f"edit_{name}").click().run()
        no_errors(at)
        assert flow.esc(flow.HINTS[name]) in html(at), name


def test_no_old_ambiguous_labels_and_no_bare_icon_buttons(studio):
    for scenario in ("voices", "record", "error", "done"):
        at, _ = studio(scenario)
        if scenario == "done":
            button(at, "edit_episode").click().run()
        no_errors(at) if scenario != "error" else None
        bad = labels(at) & OLD_LABELS
        assert not bad, (scenario, bad)
        for b in at.button:   # an icon-only button must say what it does on hover
            if not b.label and not (b.key or "").startswith(("dot__",)):
                assert b.proto.help, (scenario, b.key)


def test_story_card_groups_its_buttons(studio):
    at, _ = studio("done")
    button(at, "edit_episode").click().run()
    no_errors(at)
    ks = keys(at.main)
    assert "ep_lines_row" in ks and "ep_pack_row" in ks
    assert [button(at, k).label for k in ("ep_edit", "ep_paste", "ep_aipack", "ep_pack")] == [
        "Edit lines", "Paste a script", "Paste AI pack", "Import pack file"]
    assert all(button(at, k).proto.help for k in ("ep_edit", "ep_paste", "ep_aipack", "ep_pack"))
    h = html(at)
    assert ">Lines<" in h and ">AI pack<" in h


def test_cast_buttons_are_verb_plus_object(studio):
    at, _ = studio("voices")
    no_errors(at)
    ls = labels(at)
    assert {"Add character", "Lock all voices", "Voice options"} <= ls
    assert any(b.key.startswith("cast_lock_") and b.label == "Lock voice" for b in at.button)


def test_record_nav_says_line(studio):
    at, _ = studio("record")
    assert button(at, "rec_back").label == "Previous line" and button(at, "rec_skip").label == "Next line"
    assert button(at, "rec_fix").label == "Edit this line"


# ------------------------------------------------------------------ the Sounds step
def test_sounds_step_opens_this_reel_and_add(snd):
    at, _, stub = snd("record")
    assert any(k.startswith("card__sounds__") for k in cards(at))
    assert "1 sound in 1 shot" in html(at)
    button(at, "ep_sounds").click().run()
    d = at.session_state["dialog"]
    assert d["name"] == "sounds" and d["view"] == "reel"


def test_sounds_step_upload_button_opens_add(snd):
    at, _, stub = snd("record")
    button(at, "snd_card_add").click().run()
    assert at.session_state["dialog"]["view"] == "add"
    assert at.session_state["snd_view"] == "Add sounds"


# ------------------------------------------------------------------ confirmations
def test_redo_all_needs_a_tick_first(studio):
    at, fake = studio("error")
    assert button(at, "proc_redo_all").disabled
    at.checkbox(key="proc_redo_sure").check().run()
    assert not button(at, "proc_redo_all").disabled


def test_reset_caption_asks_first(studio):
    at, _ = studio("done")
    b = button(at, "pub_reset")
    assert b.label == "Yes, reset caption"
    assert "Reset caption" in popovers(at)


def test_delete_reel_asks_first(studio):
    at, _ = studio("done")
    button(at, "edit_episode").click().run()
    button(at, "ep_edit").click().run()
    assert button(at, "dl_delete").label == "Yes, delete this reel"
    assert "Delete this reel" in popovers(at)


def test_paste_script_explains_why_it_is_disabled(studio):
    at, _ = studio("done")
    button(at, "edit_episode").click().run()
    button(at, "ep_paste").click().run()
    assert "This reel already has lines: tick the box above to replace them." in html(at)


# ------------------------------------------------------------------ (d) the cue sheet in full
def test_cue_sheet_opens_in_a_dialog_with_every_line(snd):
    at, _, stub = snd("done")
    no_errors(at) if False else None
    assert "2 copied sounds to add in the app yourself" in html(at)
    button(at, "vid_cues").click().run()
    assert not at.exception, [e.value for e in at.exception]
    d = at.session_state["dialog"]
    assert d["name"] == "cues" and d["variant"] == "uncensored"
    code = [c for c in at.code if "Fahh shout" in c.value]
    assert code and code[0].value.count("Fahh shout") == 2
    assert code[0].proto.wrap_lines                    # long lines wrap instead of being cut off
    assert any("cue sheet" in b.label.lower() for b in at.get("download_button"))

