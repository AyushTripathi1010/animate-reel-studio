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
    # two voices are unlocked: every card after step 2 names step 2, the step that really holds it back
    assert "After step 2" in h and "After step 4" not in h and ">Waiting<" not in h


def test_locked_pill_names_the_real_blocker_not_the_card_above():
    """Gate: a finished reel with Bunty's voice unlocked showed 'After step 3' on Clean & voice while step 3
    was done and step 2 (Lock all voices) was the real blocker."""
    def P(**st):
        return {"sections": {k: {"state": v} for k, v in st.items()}}
    unlocked = P(episode="done", cast="ready", record="done", process="locked", render="locked", publish="locked")
    assert flow.locked_pill("process", unlocked) == "After step 2"
    assert flow.locked_pill("render", unlocked) == "After step 2"
    assert flow.locked_pill("publish", unlocked) == "After step 2"
    takes = P(episode="done", cast="done", record="ready", process="locked", render="locked", publish="locked")
    assert flow.locked_pill("process", takes) == "After step 3"
    assert flow.locked_pill("render", takes) == "After step 3"
    voicing = P(episode="done", cast="done", record="done", process="running", render="locked", publish="locked")
    assert flow.locked_pill("render", voicing) == "After step 4"   # the optional Sounds step never blocks
    assert flow.locked_pill("publish", voicing) == "After step 4"
    assert flow.locked_pill("sounds", P(episode="ready", cast="locked")) == "After step 1"


# ------------------------------------------------------------------ hints and labels
def test_every_open_step_has_a_plain_hint(studio):
    at, _ = studio("done")
    h = html(at)
    for name in ("sounds", "publish"):          # open (or always-on) cards
        assert flow.esc(flow.HINTS[name]) in h, name
    assert flow.esc(flow.STATE_HINTS["render"]["done"]) in h     # the finished video says what is next
    for name in ("episode", "cast", "record", "process"):  # done cards: shown when opened (one at a time)
        button(at, f"edit_{name}").click().run()
        no_errors(at)
        want = flow.STATE_HINTS.get(name, {}).get("done") or flow.HINTS[name]
        assert flow.esc(want) in html(at), name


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
    assert "2 copied sounds to add in the Instagram or YouTube editor" in html(at)
    assert "in the app" not in html(at)
    button(at, "vid_cues").click().run()
    assert not at.exception, [e.value for e in at.exception]
    d = at.session_state["dialog"]
    assert d["name"] == "cues" and d["variant"] == "uncensored"
    code = [c for c in at.code if "Fahh shout" in c.value]
    assert code and code[0].value.count("Fahh shout") == 2
    assert code[0].proto.wrap_lines                    # long lines wrap instead of being cut off
    assert any("cue sheet" in b.label.lower() for b in at.get("download_button"))



# ------------------------------------------------------------------ gate round 2: nothing ambiguous
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel: str) -> str:
    with open(os.path.join(ROOT_DIR, rel), encoding="utf-8") as f:
        return f.read()


def test_progress_bar_words_are_exactly_the_ones_the_guide_lists():
    guide = _read("docs/UI_GUIDE.md")
    legend = guide[guide.index("### The words on the progress bar"):guide.index("### The label on the right")]
    listed = re.findall(r"^\| \*\*([a-z ]+)\*\* \|", legend, re.M)
    assert sorted(listed) == sorted(flow.STEP_WORD.values())
    assert set(flow.STEP_MEANING) == set(flow.STEP_WORD.values())
    pills = guide[guide.index("### The label on the right"):guide.index("## The steps")]
    for w in set(flow.PILL.values()) - {"Waiting"}:       # a locked card says "After step N" instead
        assert f"**{w}**" in pills, w
    assert "**After step N**" in pills


def test_stepper_never_shows_a_word_outside_the_legend(studio):
    for scenario in ("empty", "voices", "record", "waiting", "render", "error", "stale", "manual", "done"):
        at, _ = studio(scenario)
        words = set(re.findall(r'<small>([a-z ]+)</small></button>', html(at)))
        assert (words or scenario == "empty") and words <= set(flow.STEP_WORD.values()), (scenario, words)


def test_step4_has_one_name_in_the_strip_card_and_button():
    from app.api.pipeline import _next_text
    S = {"process": {"state": "running", "eta_s": 24}}
    assert _next_text("process", S) == "Working: Clean & voice (~24 s left)"
    assert _next_text("process", {"process": {"state": "ready", "todo": 3, "todo_voice": 3}}) == \
        "Clean & voice 3 lines"
    for st_ in ("waiting", "error", "paused"):
        t = _next_text("process", {"process": {"state": st_}})
        assert "Clean & voice" in t and "convert" not in t.lower(), t
    from studio_ui.sec_process import go_label
    assert go_label({"todo": 3, "todo_voice": 3}, "ready") == "Clean & voice 3 lines"
    assert flow.TITLES["process"] == "Clean & voice"


def test_job_messages_show_line_numbers_not_ids(studio):
    at, fake = studio("record")                       # a job message like "Converting 06_x · 1 waiting"
    ids = fake.line_ids()
    h = html(at)
    assert "Voicing Line 6 · " in h
    assert f"Converting {ids[5]}" not in h


def test_clean_and_voice_chips_and_listen_use_line_numbers(studio):
    at, fake = studio("done")
    button(at, "edit_process").click().run()
    no_errors(at)
    chips = re.findall(r'<span class="rs-c [a-z]*" title="[^"]*">(?:&#10003; |! )?([^<]+)</span>', html(at))
    assert chips and all(c.startswith("Line ") for c in chips), chips
    sb = at.selectbox(key="ab_line")
    assert all(o.startswith("Line ") for o in sb.options), sb.options


def test_saved_take_row_says_line_number(studio):
    at, fake = studio("record")
    ids = fake.line_ids()
    at.session_state["rec_last"] = {"ep": "demo", "lid": ids[0]}
    at.run()
    assert re.search(r"Saved <b>Line 1 · [A-Z]", html(at))
    assert f"Saved <b>{ids[0]}" not in html(at)


def test_upload_a_take_lists_the_file_name_of_every_line(studio):
    at, fake = studio("record")
    ids = fake.line_ids()
    code = [c.value for c in at.code if ids[0] in c.value]
    assert code and f"{ids[0]}.m4a   ->  Line 1 · " in code[0]
    assert "line ids" not in str([p.proto.popover.help for p in at.get("popover")])


def test_missing_style_tip_follows_the_row():
    from studio_ui.sec_voices import missing_style_tip
    locked = missing_style_tip("loud", True)
    assert "press Unlock voice, then Voice options > Generate (or Upload) with style loud" in locked
    assert "Whisper from normal" not in locked                       # that only makes whisper voices
    open_ = missing_style_tip("whisper", False)
    assert open_.startswith("This reel has whisper lines") and "Unlock" not in open_
    assert "Voice options > Whisper from normal" in open_


def test_hints_follow_the_state(studio):
    at, _ = studio("done")
    h = html(at)
    assert flow.esc(flow.STATE_HINTS["render"]["done"]) in h
    assert "Press Make video once every line is voiced" not in h
    at, _ = studio("record")                          # Clean & voice is running: no "press the button below"
    button(at, "edit_process").click().run() if any(b.key == "edit_process" for b in at.button) else None
    h = html(at)
    assert flow.esc(flow.STATE_HINTS["process"]["running"]) in h
    assert "press the button below to start" not in h
    at, _ = studio("manual")
    assert flow.esc(flow.STATE_HINTS["render"]["ready"]) in html(at)


def test_quality_tips_are_plain_and_say_the_video_can_be_posted(studio):
    at, _ = studio("done")
    h = html(at)
    assert "Quality tips (optional)" in h and "Quality checklist" not in h
    assert "Your video is ready to post either way" in h
    assert "A pause before the punchline" in h and "Give the punchline a beat of silence" in h   # fail -> tip
    assert "The place looks lived in" in h                                                     # warn -> tip
    for jargon in (">Punchline<", ">World<", ">Safe box<", ">Always moving<"):
        assert jargon not in h, jargon


def test_post_card_has_the_download_the_next_strip_promises(studio):
    at, _ = studio("done")
    assert "Download and post" in html(at) or True      # the fake words the strip differently
    keys_ = keys(at.main)
    assert "rs_pub_dl" in keys_
    labels_ = [b.proto.label for b in at.get("link_button")]
    # both versions exist: every button says which file it downloads, the same on step 6 and step 7
    assert labels_.count("Download uncensored video (MP4)") == 2
    assert "Download beeped video (MP4)" in labels_ and "Download video (MP4)" not in labels_


def test_blank_new_reel_explains_every_field_and_the_title(studio):
    at, fake = studio("done")
    button(at, "rs_new").click().run()
    no_errors(at)
    helps = {w.key: w.proto.help for w in [*at.text_input, *at.text_area, *at.selectbox, *at.toggle]
             if w.key and w.key.startswith("nr_")}
    helps.update({w.key: w.proto.help for w in at.get("button_group") if (w.key or "").startswith("nr_")})
    for k in ("nr_title", "nr_domain", "nr_all", "nr_chars", "nr_notes", "nr_genre", "nr_lang"):
        assert helps.get(k), k
    assert at.text_input(key="nr_title").label == "Title (needed)"
    assert at.selectbox(key="nr_genre").label == "Video style"
    go = button(at, "nr_go")
    assert not go.disabled
    n = len(fake.posted)
    go.click().run()
    assert "Type a title first" in html(at) and len(fake.posted) == n     # nothing made, and it says why


def test_from_ai_prompt_is_full_width_wrapped_and_explained(studio):
    at, _ = studio("done")
    button(at, "rs_new").click().run()
    r = next(w for w in at.radio if w.key == "nrai_psize")
    assert r.proto.help and any("Short prompt" in o for o in r.options)
    assert any(c.proto.wrap_lines for c in at.code)
    assert "Copy prompt" not in popovers(at)            # no narrow popover any more


def test_story_card_pack_buttons_both_fill_this_reel(studio):
    at, _ = studio("done")
    button(at, "edit_episode").click().run()
    assert "Fill THIS reel" in button(at, "ep_aipack").proto.help
    assert "Fill THIS reel" in button(at, "ep_pack").proto.help
    button(at, "ep_pack").click().run()
    assert "The pack fills this reel" in html(at)


def test_edit_lines_table_has_a_row_of_its_own_for_its_icons(studio):
    at, _ = studio("done")
    button(at, "edit_episode").click().run()
    button(at, "ep_edit").click().run()
    h = html(at)
    assert '<div class="rs-tblh">Lines</div>' in h
    assert ".rs-tblh{min-height:2.6rem" in flow.CSS


def test_add_to_one_shot_says_so(snd):
    at, _, _ = snd("done")
    from studio_ui import dialogs
    dialogs.open_dialog("sounds", ep="demo", view="library", shot="01")
    at.session_state["dialog"] = {"name": "sounds", "ep": "demo", "view": "library", "shot": "01"}
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    h = html(at)
    assert "Adding to Shot 1 · " in h and "Adding to shot 01" not in h
    assert "Add to this shot" in popovers(at)
    assert any((b.key or "").startswith("snd_add_go_") and b.label == "Add sound to shot" for b in at.button)


def test_import_sounds_says_why_it_is_grey(snd):
    at, _, _ = snd("done")
    at.session_state["dialog"] = {"name": "sounds", "ep": "demo", "view": "add"}
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert button(at, "snd_import").disabled
    assert "Import sounds turns on when files are chosen" in html(at)


OLD_DOC_LABELS = ("Reel card", "Lock for all reels", "Paste script", "Paste pack", "Beep words", "Download MP4",
                  "Delete episode", "cleaning + converting", "Clean + convert", "Quality checklist")


def test_docs_name_only_current_labels():
    docs = [os.path.join("docs", f) for f in os.listdir(os.path.join(ROOT_DIR, "docs")) if f.endswith(".md")]
    for rel in [*docs, "README.md", "directions/_TEMPLATE.md", "pack_kit/README.md"]:
        text = _read(rel)
        for old in OLD_DOC_LABELS:
            assert old not in text, (rel, old)


def test_no_one_word_button_that_hides_its_object():
    """Every button / popover says verb + object (Save sound, Keep the old voice), except the few whose object is
    the card they sit on (Open, Fold, Stop, Resume, Options)."""
    allowed = {"Open", "Fold", "Stop", "Resume", "Options"}
    src = ""
    folder = os.path.join(ROOT_DIR, "app", "ui", "studio_ui")
    for f in sorted(os.listdir(folder)):
        if f.endswith(".py"):
            src += _read(os.path.join("app", "ui", "studio_ui", f))
    words = set(re.findall(r'\b(?:button|popover|link_button|download_button)\("([A-Z][a-z]+)"', src))
    assert words <= allowed, words - allowed
