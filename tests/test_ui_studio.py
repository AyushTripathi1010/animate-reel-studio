"""Studio page (app/ui/Home.py) under Streamlit's AppTest.

The UI talks to the API only through `studio_ui.api.transport`; here that is routed to the in-memory fake API
(tests/e2e/fake_api.py: pipeline JSON per scenario) or, for two smoke tests, to the real FastAPI app over a
temporary data root (app_fixtures.client).
"""
from __future__ import annotations

import io
import os
import sys
import time
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = str(ROOT / "app" / "ui" / "Home.py")
for p in (str(ROOT / "app" / "ui"), str(ROOT), os.path.dirname(__file__)):
    if p not in sys.path:
        sys.path.insert(0, p)

from streamlit.testing.v1 import AppTest  # noqa: E402

from app_fixtures import client, data_root, write_wav  # noqa: E402,F401
from studio_ui import api, dialogs, flow, sec_record  # noqa: E402
from tests.e2e import fake_api  # noqa: E402


# ---------------------------------------------------------------- harness
def _route(app_or_client, deny: tuple[str, ...] = (), down: bool = False):
    """Point the UI's HTTP transport at a FastAPI app (or an existing TestClient)."""
    from fastapi.testclient import TestClient
    c = app_or_client if isinstance(app_or_client, TestClient) else TestClient(app_or_client)

    def transport(method, path, *, timeout=60, **kw):
        if down:
            raise api.ApiDown("Engine room not running · restart run.sh")
        if any(path.split("?")[0].endswith(d) or d in path for d in deny):
            return 404, "application/json", b'{"detail":"Not Found"}'
        r = c.request(method, path, **kw)
        return r.status_code, r.headers.get("content-type", ""), r.content
    return transport


@pytest.fixture
def studio(monkeypatch):
    """studio("scenario") -> (AppTest after the first run, Fake)."""
    def make(scenario="record", deny=(), down=False, run=True):
        fake = fake_api.Fake(scenario)
        monkeypatch.setattr(api, "transport", _route(fake_api.make_app(fake), deny, down))
        api.CALLS.clear()
        at = AppTest.from_file(HOME, default_timeout=30)
        if run:
            at.run()
        return at, fake
    return make


def keys(node, out=None) -> list[str]:
    """All widget / container keys in the tree (the user key part of the element id)."""
    out = [] if out is None else out
    for c in getattr(node, "children", {}).values():
        pid = getattr(getattr(c, "proto", None), "id", "") or ""
        if pid:
            out.append(pid.rsplit("-", 1)[-1])
        keys(c, out)
    return out


def cards(at) -> list[str]:
    return [k for k in keys(at.main) if k.startswith("card__")]


def html(at) -> str:
    return "\n".join(h.proto.body for h in at.get("html"))


def button(at, key):
    return next(b for b in at.button if b.key == key)


def wav_blob(seconds=0.6, loud=False) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x10\x00" * int(16000 * seconds))
    b = buf.getvalue()
    return b + (b"LOUD" if loud else b"")


def no_errors(at):
    assert not at.exception, [e.value for e in at.exception]
    assert "rs-err" not in html(at), html(at)[:2000]


# ---------------------------------------------------------------- page shell
def test_single_page_no_sidebar_no_pages(studio):
    at, _ = studio("record")
    no_errors(at)
    assert not (ROOT / "app" / "ui" / "pages").exists()
    assert len(at.sidebar.children) == 0
    assert "Reel Studio" in html(at)


@pytest.mark.parametrize("scenario,expect", [
    ("empty", "episode"), ("setup", "setup"), ("voices", "cast"), ("record", "record"), ("waiting", "record"),
    ("render", "render"), ("done", "publish"), ("stale", "render"), ("error", "process")])
def test_exactly_one_next_card(studio, scenario, expect):
    at, fake = studio(scenario)
    no_errors(at) if scenario != "error" else None
    nxt = [k for k in cards(at) if k.endswith("__next")]
    assert len(nxt) == 1, cards(at)
    assert nxt[0].startswith(f"card__{expect}__"), nxt
    # the next strip says what to do
    P = fake.pipeline(fake.ep) if fake.ep else fake.no_episode()
    assert flow.esc(P["next"]["text"]) in html(at)


def test_setup_card_only_when_broken(studio):
    at, _ = studio("done")
    assert not any(k.startswith("card__setup") for k in cards(at))
    at, _ = studio("setup")
    assert any(k.startswith("card__setup__error") for k in cards(at))
    assert any(b.key == "setup_fix" for b in at.button)


def test_setup_fix_runs_failing_step(studio):
    at, fake = studio("setup")
    button(at, "setup_fix").click().run()
    assert fake.setup_jobs and fake.setup_jobs[0]["params"]["key"] == "seedvc-models"


def test_card_order_and_locked_cards(studio):
    at, _ = studio("voices")
    order = [k.split("__")[1] for k in cards(at)]
    assert order == ["episode", "cast", "record", "process", "sounds", "render", "publish"]
    states = dict(k.split("__")[1:3] for k in cards(at))
    assert states["record"] == states["process"] == states["render"] == states["publish"] == "locked"
    assert states["sounds"] in ("optional", "done")      # optional: it never blocks the flow


def test_done_cards_fold_and_edit_opens(studio):
    at, _ = studio("done")
    folded = [k for k in cards(at) if k.endswith("__fold")]
    assert {k.split("__")[1] for k in folded} >= {"episode", "cast", "record", "process"}
    button(at, "edit_record").click().run()
    rec = next(k for k in cards(at) if k.startswith("card__record"))
    assert not rec.endswith("__fold")
    assert any(b.key and b.key.startswith("dot__") for b in at.button)
    # the next pointer did not move
    assert next(k for k in cards(at) if k.endswith("__next")).startswith("card__publish")


def test_one_pipeline_call_per_run_and_fast(studio):
    at, fake = studio("record")
    for _ in range(2):
        at.session_state["_api_cache"] = {}  # drop the 1 s pipeline cache: every run fetches once
        api.CALLS.clear()
        t = time.perf_counter()
        at.run()
        dt = time.perf_counter() - t
        pipe = [p for _m, p in api.CALLS if "/pipeline" in p]
        assert len(pipe) == 1, api.CALLS
        assert dt < 0.6, dt  # spec target 300 ms; headroom for a busy machine


# ---------------------------------------------------------------- autopilot
def test_autopilot_toggle_disabled_until_voices_locked(studio):
    at, _ = studio("voices")
    t = next(t for t in at.toggle if t.key == "rs_autopilot")
    assert t.disabled


def test_autopilot_toggle_calls_api(studio):
    at, fake = studio("stale")
    t = next(t for t in at.toggle if t.key == "rs_autopilot")
    assert not t.disabled and not t.value
    t.set_value(True).run()
    assert fake.autopilot["on"] is True
    assert ("PUT", "/api/episodes/demo/autopilot") in fake.calls


def test_lock_all_voices_locks_and_turns_autopilot_on(studio):
    at, fake = studio("voices")
    button(at, "lock_all").click().run()
    assert all(fake.chars[c]["locked"] for c in dict.fromkeys(x["speaker"] for x in fake.spoken()))
    assert fake.autopilot["on"] is True
    no_errors(at)
    assert any(k.startswith("card__record__ready__next") for k in cards(at))


# ---------------------------------------------------------------- record
def first_missing(fake) -> str:
    return next(i for i in fake.line_ids() if fake.raw.get(i, "missing") == "missing")


def mic_key(at) -> str:
    return at.get("audio_input")[0].proto.id.rsplit("-", 1)[-1]


def test_dot_click_changes_line(studio):
    at, fake = studio("record")
    cur = first_missing(fake)
    assert mic_key(at) == f"mic_demo_{cur}_0"
    assert at.get("audio_input")[0].sample_rate == 48000
    ids = fake.line_ids()
    last = len(ids) - 1
    button(at, f"dot__{last}__todo").click().run()
    assert mic_key(at) == f"mic_demo_{ids[last]}_0"
    assert flow.esc(fake.spoken()[last]["dialogue"]) in html(at)


def test_save_take_advances_to_next_missing(studio):
    at, fake = studio("record")
    cur = first_missing(fake)
    at.get("audio_input")[0].set_value(("take.wav", wav_blob(), "audio/wav")).run()
    assert fake.raw[cur] == "ok"
    no_errors(at)
    assert mic_key(at) == f"mic_demo_{first_missing(fake)}_1"
    assert any(b.key == "rec_undo" for b in at.button)  # "Last: 08 ✓ Undo" row


def test_warned_take_shows_keep_redo(studio):
    at, fake = studio("record")
    cur = first_missing(fake)
    at.get("audio_input")[0].set_value(("take.wav", wav_blob(loud=True), "audio/wav")).run()
    assert fake.raw[cur] == "warn"
    assert {"rec_keep", "rec_redo"} <= {b.key for b in at.button}
    assert "Too loud" in html(at)
    button(at, "rec_keep").click().run()
    assert fake.raw[cur] == "accepted"
    assert mic_key(at).startswith(f"mic_demo_{first_missing(fake)}_")


def test_redo_gives_a_fresh_mic(studio):
    at, fake = studio("record")
    cur = first_missing(fake)
    at.get("audio_input")[0].set_value(("take.wav", wav_blob(loud=True), "audio/wav")).run()
    button(at, "rec_redo").click().run()
    assert mic_key(at) == f"mic_demo_{cur}_2"


def test_undo_restores_previous_take(studio):
    at, fake = studio("record")
    cur = first_missing(fake)
    at.get("audio_input")[0].set_value(("take.wav", wav_blob(), "audio/wav")).run()
    button(at, "rec_undo").click().run()
    assert ("POST", f"/api/episodes/demo/recordings/{cur}/undo") in fake.calls
    assert mic_key(at).startswith(f"mic_demo_{cur}_")


def test_next_missing_wraps_and_skips_recorded():
    ids = ["a", "b", "c", "d"]
    st_ = {"a": "ok", "b": "missing", "c": "warn", "d": "missing"}
    assert sec_record.next_missing(ids, st_, "b", done="b") == "d"
    assert sec_record.next_missing(ids, st_, "d", done="d") == "b"  # wraps to the start
    assert sec_record.next_missing(ids, {k: "ok" for k in ids}, "d") is None
    assert sec_record.next_missing(ids, {"a": "accepted"}, None) == "b"


def test_set_style_keeps_inferred_styles_inferred():
    """The UI never infers styles: it keeps the API's `_style_auto` mark unless the user changes the style."""
    auto = {"style": "normal", "_style_auto": "normal", "direction": "calm"}
    s = dict(auto)
    dialogs.set_style(s, "normal")  # unchanged: still inferred (the engine drops it on save)
    assert s == auto
    dialogs.set_style(s, "whisper")  # changed: explicit
    assert s["style"] == "whisper" and "_style_auto" not in s
    s = dict(auto)
    dialogs.set_style(s, None)  # cleared: inferred again
    assert "style" not in s and "_style_auto" not in s


def test_build_shots_style_round_trip_through_engine():
    """Rows edited in the Edit lines dialog -> engine dump/load: only a changed style is written."""
    from engine import schema
    shots = schema.normalize_shots({"shots": [
        {"id": "01_bunty", "speaker": "bunty", "dialogue": "a", "direction": "calm"},
        {"id": "02_pappu", "speaker": "pappu", "dialogue": "b", "direction": "whispering"}]})
    rows = [{"id": "01_bunty", "speaker": "bunty", "dialogue": "a", "direction": "whispering", "style": "normal"},
            {"id": "02_pappu", "speaker": "pappu", "dialogue": "b", "direction": "whispering", "style": "loud"}]
    out = [schema._clean_shot(s) for s in dialogs.build_shots(shots, rows)]
    assert "style" not in out[0]  # still inferred: follows the new direction
    assert out[1]["style"] == "loud"
    assert schema.line_styles({"shots": out}) == {"01_bunty": "whisper", "02_pappu": "loud"}


def test_style_badge_on_teleprompter(studio):
    at, fake = studio("waiting")
    i = fake.line_ids().index("11_sir")  # "Whisper, smug"
    next(b for b in at.button if (b.key or "").startswith(f"dot__{i}__")).click().run()
    assert 'tp-sty whisper' in html(at)


# ---------------------------------------------------------------- clean & voice, video, post
def test_process_card_chips_listen_and_stop(studio):
    at, fake = studio("record")
    h = html(at)
    assert "rs-chips" in h and "7 of 11" not in h  # progress counts recorded lines only
    assert "5 of 7" in h
    assert {s.key for s in at.get("segmented_control")} >= {"ab_kind"}
    button(at, "proc_stop").click().run()
    assert fake.process_mode == "paused"
    assert any(k.startswith("card__process__paused") for k in cards(at))
    assert any(b.key == "proc_resume" for b in at.button)
    button(at, "proc_resume").click().run()
    assert ("POST", "/api/episodes/demo/pipeline/resume") in fake.calls


def test_start_now_while_waiting(studio):
    at, fake = studio("waiting")
    assert "Starts in 12 s" in html(at)
    button(at, "proc_now").click().run()
    assert fake.process_mode == "running"


def test_error_card_shows_plain_message_and_try_again(studio):
    at, fake = studio("error")
    assert "ran out of graphics memory" in html(at)
    button(at, "proc_retry").click().run()
    assert fake.process_mode == "running"


def test_video_card_stale_manual_make(studio):
    at, fake = studio("stale")
    assert "2 lines changed" in html(at)
    b = button(at, "vid_make")
    assert b.proto.type == "primary" and b.label == "Update video"
    b.click().run()
    assert fake.render_mode == "running"


def test_video_card_done_has_player_download_and_variants(studio):
    at, fake = studio("done")
    assert any(k == "rs_phone" for k in keys(at.main))
    assert any(s.key == "vid_variant_demo" for s in at.get("segmented_control"))
    links = [l for l in at.get("link_button") if "Download" in l.proto.label]
    assert links and links[0].proto.url.endswith("/video/uncensored?download=true&v=1765700000.0")


def test_caption_autosaves(studio):
    at, fake = studio("done")
    ta = next(t for t in at.text_area if t.key == "cap_demo_0")
    ta.set_value("New caption").run()
    assert fake.publish["caption"] == "New caption"
    assert 'class="rs-copy"' in html(at)


# ---------------------------------------------------------------- voices dialog / episode dialogs (pure parts)
def test_voice_change_opens_dialog(studio):
    at, fake = studio("voices")
    button(at, "vchange_sir").click().run()
    assert at.session_state["dialog"] == {"name": "voice", "ep": "demo", "cid": "sir"}
    no_errors(at)
    assert any(b.key == "vg_go_sir" for b in at.button)       # the dialog itself rendered
    assert not any(t.key == "vd_lock_sir" for t in at.toggle)  # no unlock without a confirm (cast rows lock)


def test_build_shots_applies_rows_and_style():
    shots = [{"id": "01_bunty", "speaker": "bunty", "dialogue": "a", "direction": "", "type": "two-shot",
              "cast": [{"who": "bunty"}]},
             {"id": "02_silent", "type": "reaction", "min_seconds": 2.0}]
    rows = [{"id": "01_bunty", "speaker": "pappu", "dialogue": "b", "direction": "whispering", "style": "whisper"},
            {"id": "02_silent", "speaker": "", "dialogue": "", "direction": "", "style": None},
            {"id": None, "speaker": "bunty", "dialogue": "new", "direction": "", "style": "loud"},
            {"id": None, "speaker": "", "dialogue": "", "direction": "", "style": None}]
    out = dialogs.build_shots(shots, rows)
    assert [s["id"] for s in out] == ["01_bunty", "02_silent", "03_bunty"]
    assert out[0]["speaker"] == "pappu" and out[0]["type"] == "two-shot" and out[0]["cast"][0]["who"] == "pappu"
    assert out[0]["style"] == "whisper"  # picked in the dialog: explicit
    assert out[2]["style"] == "loud"
    assert dialogs.needs_renumber(out)  # 01_bunty is now spoken by pappu


def test_parse_script_to_txt_rows():
    chars = [{"id": "sir", "name": "Sharma Sir"}]
    txt, errs = dialogs.parse_script("Sharma Sir: Sab sunenge. (evil calm)\nPappu: [whispering] Arre!\nbad line", chars)
    assert txt.splitlines() == ["01_sir|Sab sunenge.|evil calm", "02_pappu|Arre!|whispering"]
    assert errs == ["Line 3: use  Name: what they say (how)"]


def test_paste_script_fills_the_current_reel(studio):
    at, fake = studio("empty")
    assert not any(b.key == "ep_paste" for b in at.button)    # no reel yet: only New reel
    button(at, "ep_new").click().run()
    at.text_input(key="nr_title").set_value("Big Test").run()
    button(at, "nr_go").click().run()
    assert "big_test" in fake.episodes and at.session_state["ep_pick"] == "big_test"
    assert any(k.startswith("card__episode__ready__next") for k in cards(at))
    button(at, "ep_paste").click().run()
    at.text_area(key="ps_text").set_value("Bunty: Hello! (loud)\nPappu: Hi.").run()
    button(at, "ps_go").click().run()
    assert fake.last_import.splitlines()[0] == "01_bunty|Hello!|loud"
    assert fake.episodes["big_test"]["title"] == "Big Test"   # only the lines changed
    assert ("POST", "/api/episodes/big_test/script") in fake.calls


# ---------------------------------------------------------------- graceful degradation
def test_deleted_episode_shows_the_no_episode_page(studio):
    at, _ = studio("done", deny=("/episodes/demo/pipeline",))  # 404: deleted elsewhere
    assert not at.exception
    assert len([k for k in cards(at) if k.endswith("__next")]) == 1


def test_missing_endpoints_show_inline_errors_not_crashes(studio):
    at, _ = studio("done", deny=("/publish", "/beep/", "/api/studio/state", "/api/characters"))
    assert not at.exception
    at, _ = studio("voices", deny=("/voice", "/preview.png", "/api/jobs"))
    assert not at.exception
    button(at, "vchange_sir").click().run()
    assert not at.exception


def test_api_down_banner(studio):
    at, _ = studio("record", down=True)
    assert not at.exception
    assert "Engine room not running" in html(at)


# ---------------------------------------------------------------- against the real backend (temp data root)
def _real(client, monkeypatch):
    monkeypatch.setattr(api, "transport", _route(client))
    at = AppTest.from_file(HOME, default_timeout=30)
    at.run()
    return at


def test_real_api_fresh_episode(client, monkeypatch):
    at = _real(client, monkeypatch)
    assert not at.exception, [e.value for e in at.exception]
    assert len([k for k in cards(at) if k.endswith("__next")]) == 1


def test_real_api_locked_voices_record_card(client, monkeypatch):
    root = client.root
    for cid, freq in (("bunty", 300), ("pappu", 330)):
        write_wav(root / "voices" / f"{cid}.wav", freq=freq)
        assert client.post(f"/api/characters/{cid}/voice/lock", json={"locked": True}).status_code == 200
    at = _real(client, monkeypatch)
    assert not at.exception, [e.value for e in at.exception]
    states = dict(k.split("__")[1:3] for k in cards(at))
    assert states["cast"] == "done"
    assert states["record"] == "ready"
    assert at.get("audio_input")[0].sample_rate == 48000


@pytest.mark.parametrize("pr,state,label", [
    ({"todo": 2, "todo_voice": 2}, "ready", "Clean & voice 2 lines"),
    ({"todo": 11, "todo_voice": 0}, "ready", "Clean 11 takes"),      # voices already fresh: only cleaning left
    ({"todo": 11, "todo_voice": 1}, "stale", "Redo 1 line"),
    ({}, "ready", "Clean & voice")])
def test_process_button_label(pr, state, label):
    from studio_ui import sec_process
    assert sec_process.go_label(pr, state) == label


# ---------------------------------------------------------------- review regressions
def test_fix_line_keeps_changes_saved_while_the_dialog_was_open(studio):
    """The dialog used to PUT back a copy of the episode cached for an hour, wiping beeps saved meanwhile."""
    at, fake = studio("record")
    cur = first_missing(fake)
    button(at, "rec_fix").click().run()
    assert at.session_state["dialog"]["name"] == "line"
    shot = next(s for s in fake.episodes["demo"]["shots"] if s.get("id") == cur)
    shot["beep"] = [{"word": "bhenchod"}]                    # saved elsewhere while the dialog is open
    next(t for t in at.text_area if t.key == f"fl_text_{cur}").set_value("Naya text").run()
    button(at, "fl_save").click().run()
    shot = next(s for s in fake.episodes["demo"]["shots"] if s.get("id") == cur)
    assert shot["dialogue"] == "Naya text" and shot["beep"] == [{"word": "bhenchod"}]
    assert "dialog" not in at.session_state


def test_reopened_dialog_shows_the_latest_episode(studio):
    at, fake = studio("record")
    cur = first_missing(fake)
    button(at, "rec_fix").click().run()
    at.session_state["dialog"] = None                         # closed with X
    at.run()
    next(s for s in fake.episodes["demo"]["shots"] if s.get("id") == cur)["dialogue"] = "Badla hua"
    button(at, "rec_fix").click().run()
    assert next(t for t in at.text_area if t.key == f"fl_text_{cur}").value == "Badla hua"


def test_no_raw_quick_check_that_overwrites_the_video(studio):
    at, _ = studio("done")
    assert not any(b.key == "vid_raw" for b in at.button)


def test_failed_take_upload_is_kept_and_not_resent(studio):
    at, fake = studio("record", deny=("/recordings/",))
    cur = first_missing(fake)
    at.get("audio_input")[0].set_value(("take.wav", wav_blob(), "audio/wav")).run()
    posts = [c for c in api.CALLS if c[0] == "POST" and "/recordings/" in c[1]]
    assert len(posts) == 1
    assert mic_key(at) == f"mic_demo_{cur}_0"                 # same recorder: the take is not thrown away
    assert "Not saved" in html(at) and any(b.key == "rec_resave" for b in at.button)
    at.run()
    at.run()
    assert len([c for c in api.CALLS if c[0] == "POST" and "/recordings/" in c[1]]) == 1  # not re-sent
    button(at, "rec_resave").click().run()
    assert len([c for c in api.CALLS if c[0] == "POST" and "/recordings/" in c[1]]) == 2  # "Save again"


def test_lock_error_shows_on_the_card(studio):
    at, fake = studio("voices", deny=("/voice/lock",))
    button(at, "cast_lock_sir").click().run()
    assert "Not Found" in html(at)
    assert fake.chars["sir"]["locked"] is False


def test_voice_job_notice_only_while_the_job_runs(studio):
    at, fake = studio("voices")
    at.session_state["_vjob"] = {"cid": "sir", "what": "Making normal voice · about a minute"}
    button(at, "vchange_sir").click().run()
    assert "Making normal voice" not in html(at)              # no voice job is running
    assert "_vjob" not in at.session_state


def test_setup_card_ignores_optional_items(monkeypatch):
    from studio_ui import sec_setup
    items = [{"key": "seedvc", "ok": False, "group": "tools", "fix": "seedvc"},
             {"key": "iso", "ok": False, "group": "optional", "fix": "iso"},
             {"key": "voices", "ok": False, "group": "voices"}]
    monkeypatch.setattr(api, "cached", lambda key, ttl, fn: {"items": items})
    assert [i["key"] for i in sec_setup._failing({})] == ["seedvc"]


# ---------------------------------------------------------------- voice library + tweak tabs (real API)
def _voice_dialog(client, monkeypatch, cid="bunty"):
    at = _real(client, monkeypatch)
    button(at, f"vchange_{cid}").click().run()
    assert at.session_state["dialog"]["name"] == "voice"
    no_errors(at)
    return at


def test_voice_dialog_library_tab_filters_and_uses_a_voice(client, monkeypatch):
    import json as _json
    root = client.root
    lib = root / "voices" / "library"
    write_wav(lib / "urban_guy.wav", freq=210)
    write_wav(lib / "calm_sage.wav", freq=110)
    (lib / "library.json").write_text(_json.dumps({"voices": [
        {"id": "urban_guy", "name": "Urban guy", "gender": "male", "age": "young", "style": "casual",
         "language": "hinglish"},
        {"id": "calm_sage", "name": "Calm sage", "gender": "male", "age": "mature", "style": "sage",
         "language": "hindi"}]}))
    write_wav(root / "voices" / "bunty.wav", freq=300)
    at = _voice_dialog(client, monkeypatch)
    ks = keys(at._tree)   # dialogs are not under at.main
    assert {"vl_row_urban_guy", "vl_row_calm_sage"} <= set(ks)
    assert "Urban guy" in html(at) and "/api/voice-library/urban_guy.wav" in html(at)
    pill = next(w for w in at.get("button_group") if w.key == "vl_f_age_bunty")
    pill.set_value("mature").run()
    no_errors(at)
    assert "vl_row_urban_guy" not in keys(at._tree) and "vl_row_calm_sage" in keys(at._tree)
    button(at, "vl_use_bunty_calm_sage").click().run()
    no_errors(at)
    assert (root / "voices" / "bunty.wav").read_bytes() == (lib / "calm_sage.wav").read_bytes()
    assert "dialog" not in at.session_state


def test_tweak_spec_keeps_only_moved_sliders():
    presets = [{"id": "deeper", "values": {"pitch": -2.5, "size": 7.0, "warmth": 0.0, "reverb": 0.0}}]
    vals = {"pitch": -2.5, "size": 7, "warmth": 0.0, "reverb": 0}
    assert dialogs.tweak_spec("deeper", vals, presets) == {"preset": "deeper", "params": {}}
    assert dialogs.tweak_spec("deeper", {**vals, "reverb": 20}, presets)["params"] == {"reverb": 0.2}
    assert dialogs.tweak_spec(None, {"pitch": 1.5, "size": 0, "warmth": 0, "reverb": 0}) == \
        {"preset": None, "params": {"pitch": 1.5}}
    assert dialogs.line_only({"preset": None, "params": {"reverb": 0.2}}, presets)
    assert not dialogs.line_only({"preset": "deeper", "params": {}}, presets)


def test_voice_dialog_tweak_tab_applies_an_effect(client, monkeypatch):
    root = client.root
    write_wav(root / "voices" / "bunty.wav", freq=300)
    at = _voice_dialog(client, monkeypatch)
    assert {s.key for s in at.slider} >= {"vt_pitch_bunty", "vt_size_bunty", "vt_warmth_bunty", "vt_reverb_bunty"}
    assert button(at, "vt_fx_bunty").disabled                       # nothing chosen yet
    pill = next(w for w in at.get("button_group") if w.key == "vt_preset_bunty")
    pill.set_value("hall").run()
    no_errors(at)
    assert next(s for s in at.slider if s.key == "vt_reverb_bunty").value == 25   # the preset moved the slider
    assert button(at, "vt_save_bunty").disabled                     # reverb: a line effect, not a reference
    button(at, "vt_fx_bunty").click().run()
    no_errors(at)
    meta = client.get("/api/characters/bunty/voice").json()
    assert meta["fx"] == {"preset": "hall", "params": {}} and meta["fx_hash"]     # untouched preset: just its name
    at = _voice_dialog(client, monkeypatch)
    assert "Effect · Hall<" in html(at)
    next(s for s in at.slider if s.key == "vt_reverb_bunty").set_value(40).run()
    button(at, "vt_fx_bunty").click().run()
    assert client.get("/api/characters/bunty/voice").json()["fx"] == {"preset": "hall", "params": {"reverb": 0.4}}
    at = _voice_dialog(client, monkeypatch)
    assert "Effect · Hall · custom" in html(at)
    assert next(w for w in at.get("button_group") if w.key == "vt_preset_bunty").value == "hall"   # preloaded
    assert next(s for s in at.slider if s.key == "vt_reverb_bunty").value == 40
    button(at, "vt_fxoff_bunty").click().run()
    assert client.get("/api/characters/bunty/voice").json()["fx"] is None


def test_voice_dialog_tweak_preview_and_save_as_voice(client, monkeypatch):
    pytest.importorskip("parselmouth")
    root = client.root
    write_wav(root / "voices" / "bunty.wav", freq=180, seconds=1.0)
    old = (root / "voices" / "bunty.wav").read_bytes()
    at = _voice_dialog(client, monkeypatch)
    next(w for w in at.get("button_group") if w.key == "vt_preset_bunty").set_value("deeper").run()
    assert next(s for s in at.slider if s.key == "vt_pitch_bunty").value == -2.5
    n_audio = len(at.get("audio"))
    button(at, "vt_go_bunty").click().run()
    no_errors(at)
    assert len(at.get("audio")) == n_audio + 1                       # B player next to A
    assert (root / "voices" / "bunty.wav").read_bytes() == old         # preview saves nothing
    assert not button(at, "vt_save_bunty").disabled
    button(at, "vt_save_bunty").click().run()
    no_errors(at)
    assert (root / "voices" / "bunty.wav").read_bytes() != old
    assert client.get("/api/characters/bunty/voice").json()["source"] == "fx"


# ---------------------------------------------------------------- reels, cast rows, roster (docs/CAST_SPEC.md 8)
def widget(at, key, kind="button_group"):
    return next(w for w in at.get(kind) if getattr(w, "key", None) == key)


def test_api_version_banner(studio, monkeypatch):
    at, fake = studio("record", run=False)
    fake.api_version = 1
    at.run()
    assert "Engine room updated · restart run.sh" in html(at)
    at, fake = studio("record")
    assert "Engine room updated" not in html(at)


def test_reel_switcher_shows_the_domain_and_new_reel_is_secondary(studio):
    at, _ = studio("done")
    sb = at.selectbox(key="ep_pick")
    assert sb.options == ["Class Group Disaster · School comedy"]
    assert button(at, "rs_new").proto.type == "secondary"
    assert "School comedy" in html(at)                       # the header line


def test_reel_switcher_labels_are_unique():
    """Regression: two reels with the same title had the same switcher label, and the selectbox maps a label back
    to the first option with it, so opening any dialog on the older reel switched the page to the newer one."""
    from studio_ui import page
    eps = [{"id": "homework", "title": "Homework", "domain_label": "School comedy"},
           {"id": "homework_2", "title": "Homework", "domain_label": "School comedy"},
           {"id": "part1", "title": "Class Group Disaster", "domain_label": "School comedy"},
           {"id": "x", "title": None}]
    labels = page.reel_labels(eps)
    assert labels == {"homework": "Homework · homework · School comedy",
                      "homework_2": "Homework · homework_2 · School comedy",
                      "part1": "Class Group Disaster · School comedy", "x": "x"}
    tricky = [{"id": "a", "title": "T · b"}, {"id": "b", "title": "T"}, {"id": "c", "title": "T"}]
    assert len(set(page.reel_labels(tricky).values())) == 3
    from studio_ui import dialogs as dlg
    assert dlg.unique_titles([{"id": "homework", "title": "Homework"}, {"id": "homework_2", "title": "Homework"},
                              {"id": "part1", "title": "Class"}]) == [
        "Homework · homework", "Homework · homework_2", "Class"]


def test_reel_switcher_keeps_a_reel_whose_title_is_shared(studio):
    at, fake = studio("done", run=False)
    ep = next(iter(fake.episodes))
    fake.episodes["twin_copy"] = {**fake.episodes[ep], "id": "twin_copy"}
    fake.reels["twin_copy"] = {**fake.reels[ep], "mtime": time.time() + 100}   # newest: first in the switcher
    at.query_params["ep"] = ep
    at.run()
    sb = at.selectbox(key="ep_pick")
    assert len(set(sb.options)) == len(sb.options) == 2 and sb.value == ep
    at.run()
    at.run()
    assert at.session_state["ep_pick"] == ep


def test_new_reel_dialog_creates_and_selects(studio):
    at, fake = studio("done")
    button(at, "rs_new").click().run()
    assert at.session_state["dialog"]["name"] == "new_reel"
    at.text_input(key="nr_title").set_value("Uno Night").run()
    widget(at, "nr_domain").set_value("office_friends").run()
    pills = widget(at, "nr_chars")
    assert set(pills.options) == {"Bunty", "Pappu", "Riya"}    # the domain's characters
    pills.set_value(["bunty", "riya"]).run()
    at.text_area(key="nr_notes").set_value("Bunty loses every round.").run()
    button(at, "nr_go").click().run()
    no_errors(at)
    kind, body = fake.posted[-1]
    assert kind == "reels" and body["domain"] == "office_friends" and body["characters"] == ["bunty", "riya"]
    assert body["genre"] == "comedy" and body["language"] == "hinglish" and body["notes"].startswith("Bunty")
    assert at.session_state["ep_pick"] == "uno_night" and "dialog" not in at.session_state
    assert any(k.startswith("card__episode__ready__next") for k in cards(at))
    assert "Paste the script" in html(at)
    assert {k for k in keys(at.main) if k.startswith("tile__")} == {"tile__bunty__locked", "tile__riya__none"}


def test_new_reel_twin_for_a_two_language_domain(studio):
    at, fake = studio("done")
    button(at, "rs_new").click().run()
    at.text_input(key="nr_title").set_value("Patience").run()
    widget(at, "nr_domain").set_value("chanakya_motivation").run()
    lang = widget(at, "nr_lang")
    # offered, never picked by itself (it makes two reels): the owner picks it on purpose
    assert "Hindi + English (2 reels)" in lang.options and lang.value != "Hindi + English"
    assert button(at, "nr_go").label == "Create reel"
    lang.set_value("Hindi + English").run()
    assert button(at, "nr_go").label == "Create 2 reels"
    assert "makes two reels" in html(at)
    button(at, "nr_go").click().run()
    body = fake.posted[-1][1]
    assert body["languages"] == ["hindi", "english"] and "language" not in body
    assert {"patience_hi", "patience_en"} <= set(fake.episodes)


def test_cast_rows_sources_and_taken_voice_labels(studio):
    at, fake = studio("cast")
    no_errors(at)
    tiles = [k for k in keys(at.main) if k.startswith("tile__")]
    assert [t.split("__")[1] for t in tiles] == ["bunty", "pappu", "sir", "principal", "riya"]
    assert "speaks 5" in html(at) and ">added<" in html(at) and "Student" in html(at)
    assert any(b.key == "cast_unlock_bunty" for b in at.button)          # locked row: Unlock
    assert any(b.key == "cast_lock_sir" for b in at.button)              # unlocked row: Lock for all reels
    assert any(b.key == "cast_rm_riya" for b in at.button)               # added row: remove
    sb = at.selectbox(key="cast_v_sir")
    assert sb.options[0] == "Siddhant · anchor"
    assert "Abhay · young · used by Bunty" in sb.options
    assert sb.options[-1] == "Browse library"


def test_picking_a_taken_voice_makes_no_api_call(studio):
    at, fake = studio("cast")
    at.selectbox(key="cast_v_sir").set_value("abhay_young").run()
    assert not [p for p in fake.posted if p[0] == "from-library"]
    assert "Already Bunty&#x27;s voice" in html(at) or "Already Bunty's voice" in html(at)
    assert at.selectbox(key="cast_v_sir").value == "siddhant_anchor_polished"
    assert fake.voice_of["sir"] == "siddhant_anchor_polished"


def test_pick_that_reconverts_lines_asks_first(studio):
    at, fake = studio("cast")                     # 2 of Sir's lines are converted
    at.selectbox(key="cast_v_sir").set_value("nivedita_young").run()
    assert at.session_state["dialog"]["name"] == "voice_confirm"
    assert fake.voice_of["sir"] == "siddhant_anchor_polished"
    assert "2 lines voiced again" in html(at)
    button(at, "vc_go").click().run()
    assert fake.voice_of["sir"] == "nivedita_young"
    assert fake.posted[-1][1].get("episode") == "demo" and not fake.posted[-1][1].get("dry_run")


def test_pick_without_affected_reels_applies_at_once(studio):
    at, fake = studio("cast")
    at.selectbox(key="cast_v_principal").set_value("nivedita_young").run()
    assert fake.voice_of["principal"] == "nivedita_young"
    assert "dialog" not in at.session_state


def test_unlock_asks_for_confirmation(studio):
    at, fake = studio("cast")
    button(at, "cast_unlock_bunty").click().run()
    assert at.session_state["dialog"]["name"] == "unlock_confirm" and fake.chars["bunty"]["locked"]
    h = html(at)
    assert "Unlocking lets you change" in h and "Nothing changes until you do" in h
    # Autopilot is off in every reel here, so the confirm does not claim it turns off
    assert "Autopilot turns off" not in h
    assert button(at, "uc_cancel").label == "Keep it locked"
    button(at, "uc_go").click().run()
    assert fake.chars["bunty"]["locked"] is False


def test_unlock_confirm_names_only_reels_with_autopilot_on(studio):
    at, fake = studio("cast")
    fake.ap_other = {"demo": True}
    button(at, "cast_unlock_bunty").click().run()
    assert "Autopilot turns off in: Class Group Disaster" in html(at)


def test_lock_for_all_reels_posts_the_lock(studio):
    at, fake = studio("cast")
    button(at, "cast_lock_principal").click().run()
    assert fake.chars["principal"]["locked"] is True
    assert ("POST", "/api/characters/principal/voice/lock") in fake.calls


def test_library_tab_my_voices_first_and_star(studio):
    at, fake = studio("cast")
    button(at, "vchange_sir").click().run()
    no_errors(at)
    ks = keys(at._tree)
    assert ks.index("vl_my_sir") < ks.index("vl_list_sir")
    my_rows = ks[ks.index("vl_my_sir"):ks.index("vl_list_sir")]
    assert "vl_row_abhay_young" in my_rows and "vl_row_abhay_young_polished" not in my_rows
    assert button(at, "vl_use_sir_abhay_young").disabled                       # Bunty's
    assert button(at, "vl_use_sir_abhay_young").label == "Bunty's"
    assert any(k == "vl_starred_abhay_young" for k in ks)                      # starred: filled star (CSS key)
    assert not any(k == "vl_star_abhay_young" for k in ks)
    button(at, "vl_star_abhay_young_polished").click().run()
    assert "abhay_young_polished" in fake.starred
    assert any(k == "vl_starred_abhay_young_polished" for k in keys(at._tree))
    css = (ROOT / "app" / "ui" / "studio_ui" / "theme.css").read_text()
    assert '[class*="st-key-vl_starred_"]' in css and "FILL" in css


def test_roster_dialog_filters_adds_and_saves_tags(studio):
    at, fake = studio("voices")
    button(at, "cast_add").click().run()
    d = at.session_state["dialog"]
    assert d["name"] == "roster" and d["tag"] == "school_comedy"
    widget(at, "ro_tag").set_value("office_friends").run()
    rows = {k for k in keys(at._tree) if k.startswith("ro_row_")}
    assert rows == {"ro_row_bunty", "ro_row_pappu", "ro_row_riya"}
    assert button(at, "ro_add_bunty").disabled                                  # In reel
    button(at, "ro_add_riya").click().run()
    assert fake.reels["demo"]["extras"] == ["riya"]
    at.multiselect(key="ro_tags_riya").set_value(["office_friends", "horror"]).run()
    button(at, "ro_save_riya").click().run()
    assert fake.roster["riya"]["tags"] == ["office_friends", "horror"]


def test_direction_expander_saves_notes(studio):
    at, fake = studio("done")
    button(at, "edit_episode").click().run()
    at.text_area(key="ep_notes_demo").set_value("Sir turns slowly.").run()
    button(at, "ep_notes_save").click().run()
    assert fake.reels["demo"]["notes"] == "Sir turns slowly."
    assert any(b.key == "ep_zip" for b in at.get("download_button"))


def test_real_api_cast_picker_blocks_and_applies(client, monkeypatch):
    import json as _json
    root = client.root
    lib = root / "voices" / "library"
    write_wav(lib / "abhay_young.wav", freq=210)
    write_wav(lib / "shaunak_young.wav", freq=150)
    (lib / "library.json").write_text(_json.dumps({"voices": [
        {"id": "abhay_young", "name": "Abhay · young", "gender": "male"},
        {"id": "shaunak_young", "name": "Shaunak · young", "gender": "male"}]}))
    for lid in ("abhay_young", "shaunak_young"):
        assert client.put(f"/api/voice-library/{lid}/star", json={"starred": True}).status_code == 200
    assert client.post("/api/characters/pappu/voice/from-library", json={"library_id": "shaunak_young"}).status_code == 200
    at = _real(client, monkeypatch)
    no_errors(at)
    sb = at.selectbox(key="cast_v_bunty")
    assert sb.options == ["No voice", "Abhay · young", "Shaunak · young · used by Pappu", "Browse library"]
    sb.set_value("shaunak_young").run()
    assert not (root / "voices" / "bunty.wav").exists()                     # blocked without a call
    at.selectbox(key="cast_v_bunty").set_value("abhay_young").run()
    no_errors(at)
    assert (root / "voices" / "bunty.wav").read_bytes() == (lib / "abhay_young.wav").read_bytes()
    assert at.selectbox(key="cast_v_bunty").value == "abhay_young"


def test_real_api_direction_shows_the_domain_brief(client, monkeypatch):
    """Regression: GET /api/reels/{ep} returns the brief itself, the UI used it as an id and asked for
    /api/directions/<the whole dict> (400 "Invalid domain") instead of showing the brief."""
    import shutil as _sh
    _sh.copytree(ROOT / "directions", client.root / "directions")
    assert client.put("/api/reels/ep1/meta", json={"domain": "chanakya_motivation"}).status_code == 200
    seen = []
    route = _route(client)

    def transport(method, path, **kw):
        seen.append(path)
        return route(method, path, **kw)
    monkeypatch.setattr(api, "transport", transport)
    at = AppTest.from_file(HOME, default_timeout=30)
    at.run()
    if any(b.key == "edit_episode" for b in at.get("button")):
        button(at, "edit_episode").click().run()
    no_errors(at)
    md = "\n".join(m.value for m in at.markdown)
    assert "Chanakya holds a scroll" in md and "label: Chanakya" not in md and "genre: motivational" not in md
    assert not any(p.startswith("/api/directions/{") or "%7B" in p for p in seen)
