"""Reel pack v3 regressions from the field tests (two stand-in AIs that read only PROMPT.md + CATALOG.md).

Fixtures in tests/fixtures/packs/: the AIs' answers as they wrote them, and "degraded" copies the way a chat UI or a
word processor delivers them (prose around the block, a ```yaml fence, every quote turned curly). The degraded copy
must import exactly like the clean one. Real engine on a temporary data root; the user's data is never touched."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from pack_fixtures import real_root  # noqa: E402,F401

from app.api import pack_apply, pack_v3, pack_yaml  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "packs"
CURLY = "“”‘’„‟″"


def text(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def codes(rep, level=None):
    return [i["code"] for i in rep["items"] if level is None or i["level"] == level]


def plan_of(rep):
    return pack_v3.plan_of(rep["pending_id"])[0]


def plain(x):
    """Typographic apostrophes in free text are content (the degraded copy really has them), not a parse error."""
    if isinstance(x, str):
        return x.replace("’", "'")
    if isinstance(x, dict):
        return {plain(k): plain(v) for k, v in x.items()}
    if isinstance(x, list):
        return [plain(v) for v in x]
    return x


def snapshot(rep):
    """Everything an import would write, without ids that depend on the pending folder."""
    p = plan_of(rep)
    return plain({"manifest": p.manifest, "chars": {k: v["engine"] for k, v in p.chars.items()},
            "designs": p.designs, "locs": {k: v["doc"] for k, v in p.locs.items()},
            "episodes": {lg: ep for r in p.reels for lg, ep in r.episodes.items()},
            "notes": [r.notes for r in p.reels], "publish": [r.publish for r in p.reels],
            "slots": {k: v.get("prompt") for k, v in p.images.items()}})


def items_key(rep):
    return sorted(plain((i["level"], i["code"], i["where"], i["msg"])) for i in rep["items"] if i["code"] not in
                  ("P07", "P07q"))


def no_curly(x) -> bool:
    if isinstance(x, str):
        return not any(c in x for c in "“”") or len(x) > 60    # long texts may quote speech typographically
    if isinstance(x, dict):
        return all(no_curly(k) and no_curly(v) for k, v in x.items())
    if isinstance(x, list):
        return all(no_curly(v) for v in x)
    return True


# ------------------------------------------------------------------ curly quotes (field tests A and B)
@pytest.mark.parametrize("name", ["field_a_s3_s4", "field_b_s5_s6"])
def test_degraded_answer_imports_exactly_like_the_clean_one(real_root, name):
    clean = pack_v3.submit_text(text(f"{name}.txt"))
    assert clean["status"] == "ok" and clean["counts"]["E"] == 0, clean["items"]
    snap_clean = snapshot(clean)
    deg = pack_v3.submit_text(text(f"{name}_degraded.txt"))
    assert deg["status"] == "ok" and deg["counts"]["E"] == 0, deg["items"]
    assert "P07q" in codes(deg, "F")
    assert [i for i in deg["items"] if i["code"] == "P07q"].__len__() == 1          # one item, not one per file
    assert items_key(deg) == items_key(clean)                                      # no extra S08 / S07 / S04 / S02
    assert snapshot(deg) == snap_clean
    assert no_curly(snap_clean)
    assert plain(deg["fix_request"]) == plain(clean["fix_request"])


def test_field_a_details(real_root):
    rep = pack_v3.submit_text(text("field_a_s3_s4_degraded.txt"))
    p = plan_of(rep)
    assert p.manifest["title"] == "Metro Gossip" and len(p.manifest["assumptions"]) == 4
    assert p.chars["neha"]["engine"]["v2"]["hair"]["color"].lower().lstrip("#") == "2a1a14"
    assert [r.ids for r in p.reels] == [{"hinglish": "metro_gossip_p1"}, {"hinglish": "metro_gossip_p2"}]
    beeps = [s.get("beep") for r in p.reels for s in r.episodes["hinglish"]["shots"] if s.get("beep")]
    assert [{"word": "Saala"}] in beeps and [{"word": "kamina"}] in beeps
    # background_people kind: nearest catalog kind, not a silent "generic"
    fx = [i for i in rep["items"] if i["code"] == "S04" and "office_crowd" in i["msg"]]
    assert fx and fx[0]["level"] == "F" and fx[0]["to"] == "office"
    # length: both reels are far under target_seconds 35 -> W D05 with a word count, and the fix request asks for it
    d05 = [i for i in rep["items"] if i["code"] == "D05"]
    assert len(d05) == 2 and all(i["level"] == "W" and "add about" in i["msg"] for i in d05)
    fr = rep["fix_request"]
    assert "WARNINGS" in fr and "add about" in fr and "%% FILE: reels/s3.yaml %%" in fr
    assert "reels/main.yaml" not in fr


def test_field_b_details(real_root):
    rep = pack_v3.submit_text(text("field_b_s5_s6_degraded.txt"))
    p = plan_of(rep)
    assert len(p.manifest["assumptions"]) == 5
    look = p.chars["platform_wali"]["engine"]["v2"]
    assert "colors" in look and "hair" not in look              # a creature is the ghost shape: parts not used ...
    w = [i for i in rep["items"] if i["code"] == "S03" and "look.hair" in i["msg"]]
    assert w and w[0]["level"] == "W" and "kind: human" in rep["fix_request"]      # ... and the AI is told so
    assert {r.ids["hindi"] for r in p.reels} == {"never_reveal_your_plans_hi", "the_last_train_hi"}
    assert len(p.images) == 3 and all(s["prompt"].startswith("Flat 2D") for s in p.images.values())


# ------------------------------------------------------------------ the PROMPT.md clarifications are real
def test_mixed_pack_reels_override_genre_domain_and_language(real_root):
    """Field test B, unclear point 1-2: a Chanakya twin and a Hinglish horror reel in one pack."""
    t = text("field_b_s5_s6.txt")
    t = t.replace("genre: motivational\n", "domain: chanakya_motivation\ngenre: motivational\n")
    hindi_en = re.compile(r'text: \{hindi: "[^"]*", english: "([^"]*)"\}')
    head, horror = t.split("%% FILE: reels/last_train.yaml %%")
    horror = hindi_en.sub(lambda m: 'text: "' + m.group(1) + '"', horror)
    horror = horror.replace("key: last_train\n", "key: last_train\ndomain: horror\ngenre: horror\n"
                                                 "language: hinglish\ntarget_seconds: 12\n")
    rep = pack_v3.submit_text(head + "%% FILE: reels/last_train.yaml %%" + horror)
    assert rep["status"] == "ok", rep["items"]
    assert not [i for i in rep["items"] if i["code"] == "R03"]          # creak / sting are horror sfx now
    rows = {r["key"]: r for r in rep["reels"]}
    assert rows["last_train"]["ids"] == ["the_last_train"] and rows["last_train"]["domain"] == "horror"
    assert rows["never_reveal_plans"]["ids"] == ["never_reveal_your_plans_hi", "never_reveal_your_plans_en"]
    assert rows["never_reveal_plans"]["domain"] == "chanakya_motivation"
    ep = next(r for r in plan_of(rep).reels if r.key == "last_train").episodes["hinglish"]
    assert ep["genre"] == "horror" and ep["language"] == "hinglish"


def test_series_parts_come_from_the_reel_order(real_root):
    """Field test A, unclear point 2: `part:` is optional in a series."""
    t = text("field_a_s3_s4.txt").replace("part: 1\n", "").replace("part: 2\n", "")
    rep = pack_v3.submit_text(t)
    assert rep["status"] == "ok"
    eps = {e["id"]: e for r in plan_of(rep).reels for e in r.episodes.values()}
    assert set(eps) == {"metro_gossip_p1", "metro_gossip_p2"}
    assert eps["metro_gossip_p1"]["next"] == "metro_gossip_p2" and eps["metro_gossip_p2"]["part"] == 2


def _mini(lines: str, extra_head: str = "", target: str = "") -> str:
    return ("%% REELPACK BEGIN v3 %%\n%% FILE: pack.yaml %%\nreelpack: 3\npack_id: field_mini\ntitle: \"Mini\"\n"
            "genre: comedy\nlanguage: hinglish\n" + target + "reels: [main]\n" + extra_head
            + "%% FILE: reels/main.yaml %%\nkey: main\nlines:\n" + lines + "%% REELPACK END %%\n")


def test_held_item_with_a_two_hand_gesture_is_flagged(real_root):
    """Field test A, unclear point 10: a held phone with a two-hand gesture would vanish."""
    lines = ("  - {speaker: bunty, text: \"Bhai yeh dekh, kya scene hai!\", emotion: shocked, held: phone, "
             "gesture: clap, with: [pappu]}\n"
             "  - {speaker: pappu, text: \"Arre wah, mast hai yaar!\", emotion: happy, held: phone, "
             "gesture: facepalm}\n")
    rep = pack_v3.submit_text(_mini(lines))
    w = [i for i in rep["items"] if i["code"] == "R03" and "both hands" in i["msg"]]
    assert len(w) == 1 and "bunty" in w[0]["msg"] and "clap" in w[0]["msg"]      # facepalm is one hand: fine
    assert "both hands" in rep["fix_request"]


def test_hand_map_items_with_gestures_are_flagged(real_root):
    """Stage 0a: the same rule for `held: {right: .., left: ..}` (engine rig.held_hidden): a two-hand gesture hides
    both items, a one-hand gesture with both hands full hides one; one item + a one-hand gesture is fine."""
    lines = ("  - {speaker: bunty, text: \"Bhai yeh dekh!\", emotion: shocked, held: {right: botle, left: phone}, "
             "gesture: namaste, with: [pappu]}\n"
             "  - {speaker: pappu, text: \"Arre wah!\", emotion: happy, held: {right: bottle, left: phone}, "
             "gesture: facepalm}\n"
             "  - {speaker: pappu, text: \"Theek hai!\", emotion: happy, held: {left: phone}, gesture: facepalm}\n")
    rep = pack_v3.submit_text(_mini(lines))
    w = [i["msg"] for i in rep["items"] if i["code"] == "R03" and "drawn" in i["msg"]]
    assert len(w) == 2, w
    assert "namaste" in w[0] and "'bottle' and 'phone'" in w[0] and "needs a free hand" in w[1]


def test_target_length_warning_and_tolerance(real_root):
    """Field test B, unclear point 4: the estimate is checked against target_seconds (+- 25 %)."""
    lines = ("  - {speaker: bunty, text: \"Bhai paper leak ho gaya, sach mein, maine khud dekha!\", "
             "emotion: scared, with: [pappu]}\n"
             "  - {speaker: pappu, text: \"Kya bakwas hai yeh, dikha mujhe abhi ke abhi!\", emotion: shocked}\n"
             "  - {speaker: bunty, text: \"Sir aa rahe hain, chhupa jaldi se!\", emotion: scared, punch: true}\n")
    est = pack_v3.submit_text(_mini(lines))["reels"][0]["seconds_est"]
    for target, warn in ((round(est), False), (int(est * 2) + 2, True), (int(est * 1.2), False)):
        rep = pack_v3.submit_text(_mini(lines, target=f"target_seconds: {target}\n"))
        has = any(i["code"] == "D05" for i in rep["items"])
        assert has == warn, (target, est, rep["items"])


def test_fix_request_lists_every_actionable_warning(real_root):
    """Field tests A and B: colours that could not be read were warnings the fix request left out."""
    head = ("%% FILE: characters/rohan.yaml %%\nid: rohan\nname: Rohan\nrole: Clerk\ngender: male\nage: young\n"
            "personality: \"Quiet.\"\nlook: {hair: {style: short, color: \"zz12\"}, top: {style: shirt, "
            "color: \"4a6fa5\"}}\n")
    lines = ("  - {speaker: rohan, text: \"Main bhi khelunga yaar, mujhe bhi cards do!\", emotion: happy, "
             "with: [bunty]}\n"
             "  - {speaker: bunty, text: \"Pehle rules padh le, phir baat karna!\", emotion: smug}\n")
    rep = pack_v3.submit_text(_mini(lines, extra_head=head))
    assert rep["status"] == "ok" and "S08" in codes(rep, "W"), rep["items"]
    fr = rep["fix_request"]
    assert "zz12" in fr and "%% FILE: characters/rohan.yaml %%" in fr


@pytest.mark.parametrize("src,want", [
    ('title: “Metro”\n', {"title": "Metro"}),
    ('a: [“x, y”, “z”]\n', {"a": ["x, y", "z"]}),
    ('h: {style: long, color: “1b1b1f”}\n', {"h": {"style": "long", "color": "1b1b1f"}}),
    ('{“reelpack”: 3, “reels”: [“main”]}', {"reelpack": 3, "reels": ["main"]}),
    ('t: “He said “hi” loudly”\n', {"t": "He said “hi” loudly"}),
    ('t: “It’s the teachers’”\n', {"t": "It’s the teachers’"}),
    ('t: Pappu’s “dost”\n', {"t": "Pappu’s “dost”"}),
    ('t: "Options: [“a”, “b”]"\n', {"t": "Options: [“a”, “b”]"}),
    ('d: |\n  “Hook” first, then “cut”\nn: “x”\n', {"d": "“Hook” first, then “cut”\n", "n": "x"}),
    ('t: ‘single’ # “comment”\n', {"t": "single"}),
    ('- “a”\n- “b, c”\n', ["a", "b, c"]),
])
def test_curly_quote_delimiters(src, want):
    d, _dups, _fixes = pack_yaml.load_lenient(src)
    assert d == want


def test_degraded_answer_applies_and_validates(real_root):
    rep = pack_v3.submit_text(text("field_b_s5_s6_degraded.txt"))
    out = pack_apply.apply(rep["pending_id"])
    from app.api import store
    assert len(out["episodes"]) == 4
    for ep in out["episodes"]:
        assert store.validate(store.load_episode(ep)) == []
    for f in (real_root / "characters").glob("platform_wali.yaml"):
        assert not any(c in f.read_text(encoding="utf-8") for c in "“”")


def test_curly_quote_repair_is_linear_on_hostile_lines():
    import time
    for bad in ("a: [" + "“x," * 150000 + "]", "a: " + "“" * 400000, "k: " + ": “" * 150000):
        t = time.monotonic()
        try:
            pack_yaml.load_lenient(bad[:pack_yaml.MAX_FILE - 16])
        except pack_yaml.PackYamlError:
            pass
        assert time.monotonic() - t < 10


def test_a_pack_written_by_the_new_prompt_rules_imports_without_warnings(real_root):
    """Every rule PROMPT.md 3.1 states at once: per-reel genre / domain / language / target, a twin with scroll text,
    a person-shaped ghost (kind human, pale skin hex), seat piece + chair seat, background_people kind, beep."""
    rep = pack_v3.submit_text(text("prompt_rules_mixed.txt"))
    assert rep["status"] == "ok" and rep["counts"]["E"] == 0 and rep["counts"]["W"] == 0, rep["items"]
    assert rep["fix_request"] == ""
    p = plan_of(rep)
    ids = {r.key: list(r.ids.values()) for r in p.reels}
    assert ids == {"niti": ["chup_raho_kaam_karo_hi", "chup_raho_kaam_karo_en"], "metro": ["metro_mein_seat"],
                   "ghost": ["aakhri_seat"]}
    ghost = p.chars["safed_saree"]["engine"]
    assert ghost["kind"] == "human" and ghost["v2"]["skin"].lstrip("#") == "e6ecf2"
    assert ghost["v2"]["top"]["style"] == "saree"
    metro = next(r for r in p.reels if r.key == "metro")
    assert metro.background_people and metro.background_people[0]["kind"] == "commuters"
    assert "chairs" not in {u["section"] for u in metro.upgrades["hinglish"]}  # chair: seat is drawn since G9
    out = pack_apply.apply(rep["pending_id"])
    from app.api import store
    for ep in out["episodes"]:
        assert store.validate(store.load_episode(ep)) == []


def test_a_location_of_another_pack_is_never_overwritten(real_root):
    """Seen in the HTTP check: field A, the S3 example and the PROMPT-rules pack all define `metro_coach`. 12.2: an
    equal definition is a reference, a different one is written as metro_coach_2 and the pack follows it."""
    from pack_fixtures import example
    first = pack_v3.submit_text(example("s3"))
    pack_apply.apply(first["pending_id"])
    path = real_root / "locations" / "_user" / "metro_coach.yaml"
    before = path.read_text(encoding="utf-8")
    other = pack_v3.submit_text(text("prompt_rules_mixed.txt"))
    assert other["status"] == "ok", other["items"]
    r06 = [i for i in other["items"] if i["code"] == "R06"]
    assert r06 and r06[0]["to"] == "metro_coach_2"
    p = plan_of(other)
    assert "metro_coach_2" in p.locs and "metro_coach" not in p.locs
    metro = next(r for r in p.reels if r.key == "metro")
    assert any(u["section"] == "location" and u["wanted"] == "metro_coach_2" for u in metro.upgrades["hinglish"])
    pack_apply.apply(other["pending_id"])
    assert path.read_text(encoding="utf-8") == before
    assert (real_root / "locations" / "_user" / "metro_coach_2.yaml").exists()
    again = pack_v3.submit_text(example("s3").replace("pack_id: metro_mein_mulaqat", "pack_id: metro_copy").replace(
        'title: "Metro Mein Mulaqat"', 'title: "Metro Copy"'))
    assert any(i["code"] == "R27" and "same definition" in i["msg"] for i in again["items"]), again["items"]
    assert "metro_coach" not in plan_of(again).locs
