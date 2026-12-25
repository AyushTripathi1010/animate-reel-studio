"""Reel pack v3: parser robustness, validation codes, security, idempotency, scenarios S1-S10, API routes.
Real engine on a temporary data root (tests/pack_fixtures.py); the user's data is never touched."""
from __future__ import annotations

import io
import json
import os
import sys
import zipfile

import pytest
import yaml

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import have_ffmpeg, write_wav  # noqa: E402
from pack_fixtures import example, real_client, real_root  # noqa: E402,F401

from app.api import pack_apply, pack_parse, pack_v3, pack_yaml  # noqa: E402
from app.api.safety import UnsafeError  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg missing")


def codes(rep, level=None):
    return [i["code"] for i in rep["items"] if level is None or i["level"] == level]


def plan_of(rep):
    return pack_v3.plan_of(rep["pending_id"])[0]


def episodes(rep):
    return {lang: ep for r in plan_of(rep).reels for lang, ep in r.episodes.items()}


def mini(reel: str, head: str = "", man: str = "") -> str:
    return ("%% REELPACK BEGIN v3 %%\n%% FILE: pack.yaml %%\nreelpack: 3\npack_id: mini_pack\ntitle: \"Mini\"\n"
            "genre: comedy\nlanguage: hinglish\nreels: [main]\n" + man + head +
            "%% FILE: reels/main.yaml %%\nkey: main\n" + reel + "\n%% REELPACK END %%\n")


LINES = ("lines:\n  - {speaker: bunty, text: \"Bhai paper leak ho gaya!\", emotion: scared, with: [pappu]}\n"
         "  - {speaker: pappu, text: \"Kya bakwas hai yeh, dikha mujhe abhi!\", emotion: shocked}\n"
         "  - {speaker: bunty, text: \"Sir aa rahe hain, chhupa jaldi se!\", emotion: scared, punch: true}\n")


# ------------------------------------------------------------------ YAML loader
def test_yaml_core_schema_and_caps():
    d, dups = pack_yaml.load("a: no\nb: on\nc: 08\nd: 1:30\ne: 2026-12-15\nf: true\na2: 1\na2: 2\n")
    assert d["a"] == "no" and d["b"] == "on" and d["c"] == "08" and d["d"] == "1:30" and d["e"] == "2026-12-15"
    assert d["f"] is True and d["a2"] == 2 and [k for k, _ in dups] == ["a2"]
    for bad in ("a: &x 1\nb: *x\n", "a: !!python/object:os.system x\n", "a: !!set {x}\n",
                "a: " + "[" * 30 + "]" * 30 + "\n"):
        with pytest.raises(pack_yaml.PackYamlError):
            pack_yaml.load(bad)
    with pytest.raises(pack_yaml.PackYamlError):
        pack_yaml.load("x: 1\n" * 10 + "y: '" + "a" * (pack_yaml.MAX_FILE + 10) + "'\n")
    d, _ = pack_yaml.load('{"a": [1, 2]}')
    assert d == {"a": [1, 2]}


def test_yaml_quote_repair():
    d, _d, fixes = pack_yaml.load_lenient('text: "Bunty: "chal" na"\nname: “Riya”\n')
    assert d["text"].startswith("Bunty") and fixes


# ------------------------------------------------------------------ parser
def test_whole_chat_answer_with_prose_fences_bold_markers_crlf(real_root):
    body = mini(LINES).replace("%% FILE: pack.yaml %%", "**%% FILE: pack.yaml %%**")
    text = ("Sure! Here is your pack.\r\n\r\n```yaml\r\n" + body.replace("\n", "\r\n").replace(" ", " ", 3)
            + "```\r\nImage prompts:\r\n1. Flat 2D...\r\n")
    rep = pack_v3.submit_text(text)
    assert rep["status"] == "ok", rep["items"]
    assert rep["reels"][0]["ids"] == ["mini"]


def test_relaxed_markers_and_paths(real_root):
    text = mini(LINES).replace("%% REELPACK BEGIN v3 %%", "%% reel-pack start v3 %%").replace(
        "%% FILE: reels/main.yaml %%", "%%FILE Reels\\Main.YAML%%")
    rep = pack_v3.submit_text(text)
    assert rep["status"] == "ok", rep["items"]


def test_labelled_blocks_without_markers(real_root):
    text = ("Here you go\n\n**pack.yaml**\n```yaml\nreelpack: 3\npack_id: labelled\ntitle: L\ngenre: comedy\n"
            "language: hinglish\n```\n\nreels/main.yaml\n```yaml\nkey: main\n" + LINES + "```\n")
    rep = pack_v3.submit_text(text)
    assert "P01e" in codes(rep) and rep["status"] == "ok"


def test_inline_yaml_and_engine_native_episode(real_root):
    rep = pack_v3.submit_text("title: Inline\ngenre: comedy\nlanguage: hinglish\n" + LINES)
    assert rep["status"] == "ok" and "S01" in codes(rep, "F")
    native = {"format": 2, "id": "native_ep", "title": "Native", "genre": "comedy", "language": "hinglish",
              "shots": [{"id": "01_bunty", "speaker": "bunty", "dialogue": "Haan bhai.", "background": "classroom",
                         "camera": "shake", "cast": [{"who": "bunty"}]}]}
    rep = pack_v3.submit_text(json.dumps(native))
    assert "P01d" in codes(rep) and rep["status"] == "ok"


def test_split_bundles_merge_and_patch(real_root):
    full = mini(LINES)
    head, tail = full.split("%% FILE: reels/main.yaml %%")
    part1 = head + "%% REELPACK END %%\n"
    part2 = "%% REELPACK BEGIN v3 %%\n%% FILE: reels/main.yaml %%" + tail
    rep = pack_v3.submit_text(part1 + "\nand part 2:\n" + part2)
    assert "P06m" in codes(rep) and rep["status"] == "ok"
    # a patch fixes a bad file of the pending pack
    bad = mini("lines:\n  - {speaker: bunty, emotion: happy}\n")
    rep = pack_v3.submit_text(bad)
    assert rep["status"] == "blocked" and "S01" in codes(rep, "E")
    assert "REEL STUDIO FIX REQUEST" in rep["fix_request"] and "E1 " in rep["fix_request"]
    patch = "%% REELPACK BEGIN v3 patch %%\n%% FILE: reels/main.yaml %%\nkey: main\n" + LINES + "%% REELPACK END %%"
    rep2 = pack_v3.submit_text(patch, rep["pending_id"])
    assert rep2["pending_id"] == rep["pending_id"] and rep2["status"] == "ok" and rep2["attempt"] == 2


def test_cut_off_answer_and_continuation(real_root):
    full = mini(LINES)
    cut = full[: full.index("Sir aa rahe")]
    rep = pack_v3.submit_text(cut)
    assert "P02" in codes(rep, "E") and rep["status"] == "blocked"
    assert "%% FILE: reels/main.yaml %%" in rep["fix_request"]
    rep2 = pack_v3.submit_text("```\n" + full[full.index("Sir aa rahe"):] + "```", rep["pending_id"])
    assert "P02c" in codes(rep2) and rep2["status"] == "ok", rep2["items"]


def test_limits_on_paste():
    big = "%% FILE: a.yaml %%\nx: 1\n" * 201
    p = pack_parse.parse_bundle(big)
    assert any(i["code"] == "X02" for i in p.items) and not p.files
    assert any(i["code"] == "X04" for i in pack_parse.parse_bundle("a\x00b").items)


# ------------------------------------------------------------------ validation codes
def test_synonyms_guests_people_and_unknowns(real_root):
    reel = ("locations: [mars_base]\nlines:\n"
            "  - {speaker: Bunty, text: \"Dekh main backflip maarta hoon!\", emotion: excited, with: [students]}\n"
            "  - {speaker: Golu, text: \"Main bhi, main bhi! Ruk ja!\", emotion: joyful}\n"
            "  - {speaker: pappu, text: \"Tum dono pagal ho.\", emotion: smirking, sfx: [boing, sparkle, kaboom, xylophone]}\n")
    rep = pack_v3.submit_text(mini(reel))
    c = codes(rep)
    assert "R02" in c and "R01g" in c and "R03" in c
    assert rep["status"] == "ok"
    eps = episodes(rep)
    ep = eps["hinglish"]
    assert all(s["background"] == "classroom" for s in ep["shots"])          # R8 + R02 default
    assert "golu" in ep["characters"]                                         # O9 auto guest
    assert any(c["id"] == "golu" for c in rep["characters_new"])
    assert "students" not in ep["characters"]                                 # R24
    moods = [c.get("mood") for s in ep["shots"] for c in s.get("cast") or []]
    assert "happy" in moods                                                    # excited -> happy
    sfx = [x for s in ep["shots"] for x in (s.get("sfx") or [])]
    names = [x.get("name") for x in sfx]
    assert names.count("boing") == 1 and names.count("boom") == 1             # kaboom -> boom (F)
    assert [x["freq"] for x in sfx if x.get("type") == "tone"] == [2093, 2637]  # R9: kids' sparkle copied in
    assert "xylophone" not in json.dumps(sfx)
    assert any(i["code"] == "R03" and i["level"] == "W" for i in rep["items"])  # unknown sfx dropped


def test_bare_numbers_are_seconds(real_root):
    reel = ("shots:\n  - {id: 01_bunty, speaker: bunty, dialogue: \"Haan bhai, sun na zara.\", camera: shake, "
            "min_seconds: 2, lead_in: 1, cast: [{who: bunty}, {who: pappu}], "
            "action: [{give: {from: bunty, to: pappu, item: phone}, at: 1}]}\n")
    rep = pack_v3.submit_text(mini(reel))
    assert "S07" in codes(rep, "W")
    s = episodes(rep)["hinglish"]["shots"][0]
    assert s["action"][0]["at"] == "1s" and s["min_seconds"] == 2


def test_on_screen_limits(real_root):
    people = ["bunty", "pappu", "riya", "sir", "principal", "chintu", "dadi"]
    reel = ("shots:\n  - {id: s01, size: wide, camera: shake, cast: [" + ", ".join(f"{{who: {p}}}" for p in people[:5])
            + "]}\n  - {id: s02, size: wide, cast: [" + ", ".join(f"{{who: {p}}}" for p in people) + "]}\n")
    rep = pack_v3.submit_text(mini(reel))
    assert "S11" in codes(rep, "W") and "S10" in codes(rep, "E")
    plan = plan_of(rep)
    s1 = plan.reels[0].episodes["hinglish"]["shots"][0]
    assert [c["position"] for c in s1["cast"]] == ["left", "center", "right", "back-left", "back"]


def test_twins_missing_language_is_an_error_with_a_fix_line(real_root):
    reel = ("languages: [hindi, english]\nlines:\n"
            "  - speaker: arjun\n    text: {hindi: \"मैं थक गया हूँ।\"}\n    emotion: sad\n")
    rep = pack_v3.submit_text(mini(reel, man="domain: chanakya_motivation\n"))
    assert "S06" in codes(rep, "E")
    assert "english" in rep["fix_request"] and "E1" in rep["fix_request"]


def _without_chanakya(root):
    """G15 ships characters/chanakya.yaml: these tests keep a root where the pack's Chanakya is still new (the
    stand-in path), so the copied file is removed."""
    (root / "characters" / "chanakya.yaml").unlink(missing_ok=True)
    from app.api import pack_vocab
    pack_vocab.clear()


def test_prop_text_per_language_and_chanakya_stand_in(real_root):
    _without_chanakya(real_root)
    rep = pack_v3.submit_text(example("s5"))
    assert rep["status"] == "ok" and rep["counts"]["W"] == 0, rep["items"]
    eps = episodes(rep)
    hi, en = eps["hindi"], eps["english"]
    assert hi["id"].endswith("_hi") and en["id"].endswith("_en")
    assert "chanakya" in hi["character_defs"] and hi["character_defs"]["chanakya"]["v2"]["top"]["style"] == "kurta"
    cap_hi = next(s["caption"] for s in hi["shots"] if s.get("caption"))
    cap_en = next(s["caption"] for s in en["shots"] if s.get("caption"))
    assert "मनसा" in cap_hi and "manasa" in cap_en and "मनसा" not in cap_en
    held = [c.get("held") for s in hi["shots"] for c in s.get("cast") or [] if c.get("held")]
    assert held == ["scroll"]           # G15 draws the scroll: the importer keeps it (it swapped in paper before)
    ups = plan_of(rep).reels[0].upgrades["hindi"]
    secs = {u["section"] for u in ups}
    assert {"character", "emotions", "poses", "held", "location", "prop_text"} <= secs
    assert any(u["section"] == "character" and u["ops"][0]["unset"] == {"chanakya": "*"} for u in ups)
    assert not (real_root / "characters" / "chanakya.yaml").exists()


def test_existing_character_definition_is_a_reference(real_root):
    head = "%% FILE: characters/bunty.yaml %%\nid: bunty\nname: Bunty Two\nrole: Student\n"
    rep = pack_v3.submit_text(mini(LINES, head=head))
    assert "R27" in codes(rep, "W") and not rep["characters_new"]


def test_new_character_normalisation(real_root):
    head = ("%% FILE: characters/Golu Bhai.yaml %%\nid: \"Golu Bhai\"\nname: Golu\nrole: Kid\ngender: boy\nage: 9\n"
            "personality: Always hungry.\nlook: {top: {style: sherwani, color: saffron}, detail: \"gold buttons\"}\n"
            "voice: \"kid voice, cheerful\"\n"
            "%% FILE: characters/kalu.yaml %%\nid: kalu\nname: Kalu\nrole: Pet\nkind: animal\nspecies: cat\n"
            "personality: Lazy cat.\n"
            "%% FILE: characters/bhootni.yaml %%\nid: bhootni\nname: Bhootni\nrole: Ghost\nkind: creature\n"
            "species: bhoot\ngender: female\nage: old\npersonality: Sad.\n")
    reel = LINES.replace("with: [pappu]", "with: [pappu, golu_bhai, kalu, bhootni]")
    rep = pack_v3.submit_text(mini(reel, head=head))
    c = codes(rep)
    assert {"S09", "S02", "V05", "S04p", "V01"} <= set(c), rep["items"]
    plan = plan_of(rep)
    g = plan.chars["golu_bhai"]
    assert g["age"] == "kid" and g["gender"] == "male" and "detail" not in g["engine"]["v2"]
    assert plan.chars["kalu"]["engine"]["v2"]["species"] == "cat"          # kept; drawn as a dog (W S04p)
    assert plan.chars["bhootni"]["engine"]["v2"]["species"] == "ghost"


def test_manifest_rules(real_root):
    rep = pack_v3.submit_text(mini(LINES).replace("reelpack: 3", "reelpack: 4"))
    assert "P08" in codes(rep, "E")
    rep = pack_v3.submit_text(mini(LINES).replace("pack_id: mini_pack", "pack_id: \"Mini Pack!!\""))
    assert "S09" in codes(rep, "F") and rep["pack_id"] == "mini_pack"
    rep = pack_v3.submit_text(mini(LINES + "publish: {title: T, caption: C, hashtags: [a, \"#b\"], cover: 3}\n"))
    assert "S03" in codes(rep, "I")
    assert plan_of(rep).reels[0].publish["hinglish"] == {"caption": "T\n\nC", "hashtags": "#a #b"}


def test_engine_check_injects_new_characters(real_root):
    head = ("%% FILE: characters/neha.yaml %%\nid: neha\nname: Neha\nrole: Student\ngender: female\nage: young\n"
            "personality: Topper.\n")
    reel = LINES.replace("speaker: pappu", "speaker: neha")
    rep = pack_v3.submit_text(mini(reel, head=head))
    assert rep["status"] == "ok" and "S99" not in codes(rep), rep["items"]


# ------------------------------------------------------------------ apply, idempotency, undo, upgrades
def test_apply_idempotent_update_keeps_takes_and_undo(real_root):
    rep = pack_v3.submit_text(mini(LINES))
    out = pack_apply.apply(rep["pending_id"])
    ep = out["episodes"][0]
    root = real_root
    assert (root / "episodes" / f"{ep}.yaml").exists() and (root / "episodes" / f"{ep}.pack.yaml").exists()
    meta = yaml.safe_load((root / "episodes" / f"{ep}.pack.yaml").read_text())
    assert meta["pack"]["id"] == "mini_pack" and meta["pack"]["key"] == "main"
    side = yaml.safe_load((root / "episodes" / f"{ep}.reel.yaml").read_text())
    assert set(side) == {"version", "domain", "extras", "created"}                      # R2: schema unchanged
    imp = json.loads((root / "packs" / "mini_pack" / "import.json").read_text())
    assert imp["episodes"] == [ep] and all(len(n) == 7 for n in json.loads(
        (root / imp["received"] / "index.json").read_text()))                          # R32 generated names
    # same pack again: nothing changes
    again = pack_v3.submit_text(mini(LINES))
    assert again["already_imported"]
    assert pack_apply.apply(again["pending_id"])["unchanged"]
    # a take for line 01_bunty; the update inserts a line before it -> the take follows its line
    write_wav(root / "raw" / ep / "01_bunty.wav", seconds=0.2)
    new_lines = LINES.replace("lines:\n", "lines:\n  - {speaker: riya, text: \"Kya hua tum dono ko?\", "
                                          "with: [bunty, pappu]}\n")
    upd = pack_v3.submit_text(mini(new_lines))
    assert upd["pack_id_clash"] is None and not upd["already_imported"]
    out2 = pack_apply.apply(upd["pending_id"], mode="update")
    assert out2["episodes"] == [ep] and out2["takes_kept"] == 1
    data = yaml.safe_load((root / "episodes" / f"{ep}.yaml").read_text())
    new_id = next(s["id"] for s in data["shots"] if s.get("dialogue") == "Bhai paper leak ho gaya!")
    assert new_id != "01_bunty" and (root / "raw" / ep / f"{new_id}.wav").exists()
    # undo the update, then the first import
    pack_apply.undo("mini_pack")
    data = yaml.safe_load((root / "episodes" / f"{ep}.yaml").read_text())
    assert data["shots"][0]["id"] == "01_bunty"
    pack_apply.undo("mini_pack")
    assert not (root / "episodes" / f"{ep}.yaml").exists()


def test_pack_id_clash_defaults_to_new(real_root):
    rep = pack_v3.submit_text(mini(LINES))
    pack_apply.apply(rep["pending_id"])
    other = pack_v3.submit_text(mini(LINES).replace('title: "Mini"', 'title: "Another"'))
    assert other["pack_id_clash"]["suggest"] == "mini_pack_2"
    out = pack_apply.apply(other["pending_id"])
    assert out["pack_id"] == "mini_pack_2" and out["episodes"] == ["another"]


def test_upgrades_wait_for_the_engine_and_apply_when_ready(real_root):
    _without_chanakya(real_root)
    rep = pack_v3.submit_text(example("s5"))
    out = pack_apply.apply(rep["pending_id"])
    ep = out["episodes"][0]
    st = pack_apply.upgrades_status(ep)
    assert st["waiting"] and st["temporary_look"] == ["chanakya"]
    # G15 shipped the locations, poses and the scroll: those upgrades are ready, the character still waits
    assert "character" not in {u["section"] for u in st["ready"]}
    assert "character" in {u["section"] for u in st["waiting"]}
    # the user (or G15) adds characters/chanakya.yaml: the stand-in upgrade becomes ready
    bunty = yaml.safe_load((real_root / "characters" / "bunty.yaml").read_text())
    bunty.update(id="chanakya", name="Chanakya")
    bunty.pop("voice", None)
    (real_root / "characters" / "chanakya.yaml").write_text(yaml.safe_dump(bunty))
    from app.api import pack_vocab
    pack_vocab.clear()
    st = pack_apply.upgrades_status(ep)
    assert "character" in [u["section"] for u in st["ready"]] and st["temporary_look"] == []
    assert pack_apply.apply_upgrades(ep)["applied"] == len(st["ready"])
    data = yaml.safe_load((real_root / "episodes" / f"{ep}.yaml").read_text())
    assert "character_defs" not in data


def test_new_characters_voices_roster_guests_design(real_root):
    rep = pack_v3.submit_text(example("s4"))
    assert rep["status"] == "ok" and rep["counts"]["E"] == 0
    assert set(codes(rep, "W")) == {"S11"}
    voices = {c["id"]: c["voice"] for c in rep["characters_new"]}
    assert len(set(voices.values())) == 4 and None not in voices.values()
    out = pack_apply.apply(rep["pending_id"])
    root = real_root
    assert sorted(out["characters"]) == ["kavya", "meera", "rohan", "vikram_boss"]
    for cid in out["characters"]:
        assert (root / "characters" / f"{cid}.yaml").exists()
        assert (root / "voices" / f"{cid}.wav").exists()
        meta = json.loads((root / "voices" / f"{cid}.json").read_text())
        assert meta["source"] == "library" and not meta.get("locked")
    roster = yaml.safe_load((root / "roster" / "roster.yaml").read_text())["characters"]
    assert roster["rohan"] == {"role": "Rule-lawyer", "tags": ["office_friends"]}
    guests = yaml.safe_load((root / "roster" / "guests.yaml").read_text())["guests"]
    assert guests["rohan"]["pack"] == "uno_night"
    design = (root / "characters" / "design" / "rohan.md").read_text()
    assert design.startswith("<!-- Design notes from reel pack uno_night") and "glasses" in design
    assert (root / "props" / "_user" / "color_cards.yaml").exists()


# ------------------------------------------------------------------ images and zips
def _img(fmt="PNG", size=(1152, 2048), color=(28, 36, 51), mode="RGB", **kw) -> bytes:
    from PIL import Image
    b = io.BytesIO()
    Image.new(mode, size, color).save(b, fmt, **kw)
    return b.getvalue()


def _png_header(w: int, h: int) -> bytes:
    """A PNG whose header claims a huge image (decompression bomb): refused before any pixel is decoded."""
    import struct
    import zlib

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00" * 1000)) + chunk(b"IEND", b""))


def _green_fg() -> bytes:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (1152, 2048), (0, 255, 0))
    ImageDraw.Draw(im).rectangle([0, 0, 140, 2047], fill=(58, 74, 94))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def _zip(tmp_path, entries: dict, name="p.zip"):
    p = tmp_path / name
    with zipfile.ZipFile(p, "w") as z:
        for n, d in entries.items():
            z.writestr(n, d)
    return p


def test_s6_zip_with_images_fills_slots(real_root, tmp_path):
    z = _zip(tmp_path, {"bundle.txt": example("s6"),
                        "images/railway_waiting_room/bg.jpg": _img("JPEG", quality=80),
                        "images/railway_waiting_room/fg.png": _green_fg(),
                        "images/railway_waiting_room/notes.exe": b"MZ"})
    assert pack_parse.is_v3_zip(z)
    rep = pack_v3.submit_zip(z)
    assert rep["status"] == "ok", rep["items"]
    slots = {s["slot"]: s["status"] for s in rep["slots"]}
    assert slots == {"railway_waiting_room/bg": "filled", "railway_waiting_room/fg": "filled"}
    assert "X03" in codes(rep, "W")
    out = pack_apply.apply(rep["pending_id"])
    from PIL import Image
    fg = Image.open(real_root / "assets" / "locations" / "railway_waiting_room" / "fg.png")
    assert fg.mode == "RGBA" and fg.getpixel((800, 1000))[3] == 0 and fg.getpixel((20, 20))[3] == 255
    assert not fg.info.get("exif") and fg.size == (1152, 2048)
    loc = yaml.safe_load((real_root / "locations" / "_user" / "railway_waiting_room.yaml").read_text())
    assert loc["layers"]["bg"]["image"]["file"] == "assets/locations/railway_waiting_room/bg.png"
    assert loc["origin"] == "pack:station_wali"
    assert (real_root / "characters" / "station_wali.yaml").exists()
    ep = out["episodes"][0]
    assert [s["status"] for s in pack_apply.reel_slots(ep)] == ["filled", "filled"]


def test_s8_text_only_empty_slots_then_upload(real_root, tmp_path):
    rep = pack_v3.submit_text(example("s6"))
    assert {s["status"] for s in rep["slots"]} == {"empty"} and "A01" in codes(rep, "I")
    ep = pack_apply.apply(rep["pending_id"])["episodes"][0]
    bg = tmp_path / "up.bin"
    bg.write_bytes(_img("WEBP"))                                     # R29: format from the bytes
    fg = tmp_path / "fg.bin"
    fg.write_bytes(_green_fg())
    out = pack_apply.drop_images(ep, [("fg", fg), ("bg", bg)])
    assert sorted(f["slot"] for f in out["filled"]) == ["railway_waiting_room/bg", "railway_waiting_room/fg"]
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>")
    with pytest.raises(UnsafeError):
        pack_apply.fill_slot(ep, "railway_waiting_room/bg", bad)


@pytest.mark.parametrize("data,why", [
    (lambda: _png_header(30000, 30000), "pixels"),
    (lambda: _img("GIF", size=(800, 1400), save_all=True, append_images=[
        __import__("PIL.Image", fromlist=["Image"]).new("RGB", (800, 1400), (9, 9, 9))]), "animated"),
    (lambda: b"\x89PNG\r\n\x1a\n" + b"\x00" * 100, "corrupt"),
    (lambda: b"%PDF-1.4 polyglot" + _img(), "magic"),
])
def test_hostile_images_are_refused(tmp_path, data, why):
    from app.api import pack_images
    src = tmp_path / "x.png"
    src.write_bytes(data())
    out = pack_images.process(src, tmp_path / "out.png", "bg")
    assert not out["ok"], why
    assert not (tmp_path / "out.png").exists()


def test_zip_security(real_root, tmp_path):
    slip = _zip(tmp_path, {"pack.yaml": "reelpack: 3\n", "../../evil.yaml": "x: 1"}, "slip.zip")
    with pytest.raises(UnsafeError):
        pack_v3.submit_zip(slip)
    case = _zip(tmp_path, {"pack.yaml": "reelpack: 3\n", "reels/A.yaml": "key: a", "reels/a.yaml": "key: a"},
                "case.zip")
    with pytest.raises(UnsafeError):
        pack_v3.submit_zip(case)
    bomb = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("pack.yaml", "reelpack: 3\n")
        z.writestr("reels/main.yaml", "#" * (300 * 1024 * 1024))
    with pytest.raises(UnsafeError):
        pack_v3.submit_zip(bomb)
    assert not (real_root.parent / "evil.yaml").exists()


def test_path_ids_and_pending_ids_are_safe(real_root):
    head = "%% FILE: characters/../../x.yaml %%\nid: \"../../etc\"\nname: X\nrole: R\npersonality: P.\n"
    rep = pack_v3.submit_text(mini(LINES, head=head))
    assert rep["status"] in ("ok", "fixable")
    for c in rep["characters_new"]:
        assert "/" not in c["id"] and "." not in c["id"]
    with pytest.raises(UnsafeError):
        pack_v3.load_pending("../../etc")


@needs_ffmpeg
def test_pack_audio_strict_demuxer(tmp_path):
    from app.api.safety import normalise_audio, sniff_audio
    w = write_wav(tmp_path / "a.wav", seconds=0.3)
    assert sniff_audio(w) == "wav"
    normalise_audio(w, tmp_path / "o.wav", strict=True)
    fake = tmp_path / "list.wav"
    fake.write_text("ffconcat version 1.0\nfile /etc/passwd\n")
    with pytest.raises(UnsafeError):
        normalise_audio(fake, tmp_path / "o2.wav", strict=True)


# ------------------------------------------------------------------ scenarios S1-S10
ALLOWED_W = {"s4": {"S11"}}      # S4 puts 5-6 people on screen on purpose (R10: a warning, explicit rows)
EXPECT = {"s1": (1, 0, 0), "s2": (1, 0, 0), "s3": (1, 0, 1), "s4": (1, 4, 0), "s5": (2, 0, 0), "s6": (1, 1, 1),
          "s9": (6, 0, 0)}


@pytest.mark.parametrize("name", sorted(EXPECT))
def test_examples_import_cleanly(real_root, name):
    rep = pack_v3.submit_text(example(name))
    assert rep["status"] == "ok" and rep["counts"]["E"] == 0, rep["items"]
    assert set(codes(rep, "W")) <= ALLOWED_W.get(name, set()), rep["items"]
    n_eps, n_chars, n_locs = EXPECT[name]
    assert sum(len(r["ids"]) for r in rep["reels"]) == n_eps
    assert len(rep["characters_new"]) == n_chars and len(rep["locations_new"]) == n_locs
    out = pack_apply.apply(rep["pending_id"])
    assert len(out["episodes"]) == n_eps
    from app.api import store
    for ep in out["episodes"]:
        assert store.validate(store.load_episode(ep)) == []


def test_s1_shot_plan(real_root):
    ep = episodes(pack_v3.submit_text(example("s1")))["hinglish"]
    got = [(s["id"], s["size"]) for s in ep["shots"]]
    assert got == [("01_bunty", "close-up"), ("s02", "wide"), ("03_pappu", "ots"), ("04_sir", "wide"),
                   ("s05", "wide")]
    s = {x["id"]: x for x in ep["shots"]}
    assert s["01_bunty"]["camera"] == {"move": "push-in", "amount": 0.08}
    assert s["03_pappu"]["over"] == "bunty" and "give" in s["03_pappu"]["action"][0]
    sir = next(c for c in s["04_sir"]["cast"] if c["who"] == "sir")
    assert sir["walk"]["from"].startswith("off-") and s["04_sir"]["lead_in"] == 0.7
    moods = {c["who"]: c.get("mood") for c in s["s05"]["cast"]}
    assert moods["bunty"] == "scared" and moods["pappu"] == "shocked"
    assert s["01_bunty"]["beep"] == [{"word": "Bhenchod"}]


def test_s3_planned_location_and_values(real_root):
    rep = pack_v3.submit_text(example("s3"))
    ep = episodes(rep)["hinglish"]
    assert {s["background"] for s in ep["shots"]} == {"street"}
    assert rep["locations_new"][0]["fallback"] == "street"
    ups = plan_of(rep).reels[0].upgrades["hinglish"]
    secs = {u["section"] for u in ups}
    assert "location" in secs and not {"gestures", "chairs"} & secs      # hold-rail and chair: seat are drawn (G9)
    cast = [c for s in ep["shots"] for c in s.get("cast") or []]
    assert any(c.get("gesture") == "hold-rail" for c in cast) and any(c.get("chair") == "seat" for c in cast)


def test_s7_unknowns_fall_back_and_ask(real_root):
    head = ("%% FILE: characters/dulha.yaml %%\nid: dulha\nname: Dulha\nrole: Groom\ngender: male\nage: young\n"
            "personality: Nervous.\nlook: {top: {style: sherwani, color: \"f2e6c8\"}}\n")
    reel = ("shots:\n  - id: 01_bunty\n    speaker: bunty\n    dialogue: \"Dekh, main backflip maarta hoon!\"\n"
            "    location: mars_base\n    camera: shake\n    cast: [{who: bunty, emotion: excited}, {who: dulha}]\n"
            "    action: [{backflip: bunty}]\n    props: [{name: uno_cards}]\n")
    rep = pack_v3.submit_text(mini(reel, head=head))
    assert rep["status"] == "ok"
    c = codes(rep)
    assert {"R02", "R03", "S04"} <= set(c)
    assert "NOT AVAILABLE" in rep["fix_request"]
    plan = plan_of(rep)
    assert plan.chars["dulha"]["engine"]["v2"]["top"]["style"] == "blazer"


def test_s10_and_s9_series_links(real_root):
    text = "Sure! Here's your series.\n\n```text\n" + example("s9") + "```\nEnjoy!"
    rep = pack_v3.submit_text(text)
    assert rep["status"] == "ok"
    eps = [e for r in plan_of(rep).reels for e in r.episodes.values()]
    nxt = {e["id"]: e.get("next") for e in eps}
    assert nxt["chanakya_niti_p1_hi"] == "chanakya_niti_p2_hi" and nxt["chanakya_niti_p2_en"] == "chanakya_niti_p3_en"
    assert nxt["chanakya_niti_p3_hi"] is None


# ------------------------------------------------------------------ API routes
def test_api_check_apply_slots_undo(real_client, tmp_path):
    c = real_client
    r = c.post("/api/packs/check", json={"text": example("s6")})
    assert r.status_code == 200
    rep = r.json()
    assert rep["status"] == "ok" and rep["summary"]
    assert c.get(f"/api/packs/pending/{rep['pending_id']}").json()["pack_id"] == "station_wali"
    out = c.post("/api/packs/apply", json={"pending_id": rep["pending_id"]}).json()
    ep = out["episodes"][0]
    info = c.get(f"/api/reels/{ep}/pack").json()
    assert info["pack"]["id"] == "station_wali" and len(info["slots"]) == 2
    r = c.post(f"/api/reels/{ep}/slots/drop", files=[("files", ("bg.jpg", _img("JPEG")))],
               data={"slot": "railway_waiting_room/bg"})
    assert r.status_code == 200 and r.json()["filled"][0]["status"] == "filled"
    # the pack's own location lives in <root>/locations/_user: once imported, the engine (searching the data root,
    # as in a render) can draw it, but its front picture is still missing: the shots wait for it (for_pictures),
    # nothing is offered for review and a plain Apply leaves them; {only: [place]} switches them now
    ups = c.get(f"/api/reels/{ep}/pack").json()["upgrades"]
    pics = ups["for_pictures"]
    assert ups["ready"] == []
    assert [u["shot_no"] for u in pics] == [1, 2, 3, 4, 5] and {u["wanted"] for u in pics} == {"railway_waiting_room"}
    assert c.post(f"/api/reels/{ep}/upgrades/apply").json()["applied"] == 0
    assert c.post(f"/api/reels/{ep}/upgrades/apply", json={"only": ["railway_waiting_room"]}).json()["applied"] == 5
    ups = c.get(f"/api/reels/{ep}/pack").json()["upgrades"]
    assert ups["ready"] == [] and ups["for_pictures"] == []
    assert c.post(f"/api/reels/{ep}/upgrades/apply", json={"only": ["Bad Id!"]}).status_code in (400, 422)
    assert c.get("/api/packs/station_wali").json()["episodes"] == [ep]
    assert c.post("/api/packs/station_wali/undo").json()["ok"]
    assert c.get(f"/api/episodes/{ep}").status_code == 404
    assert c.post("/api/packs/apply", json={"pending_id": "zzz"}).status_code in (400, 422)


def test_api_import_pack_forwards_v3_zip_and_kit_files(real_client, tmp_path):
    c = real_client
    z = _zip(tmp_path, {"pack/pack.yaml": "reelpack: 3\npack_id: zipped\ntitle: Z\ngenre: comedy\n"
                                          "language: hinglish\nreels: [main]\n",
                        "pack/reels/main.yaml": "key: main\n" + LINES})
    r = c.post("/api/episodes/import-pack", files={"file": ("p.zip", z.read_bytes())}, data={"dry_run": "true"})
    assert r.status_code == 200 and r.json()["v3"] and r.json()["status"] == "ok"
    assert not list((c.root / "episodes").glob("z*.yaml"))
    k = c.get("/api/pack-kit/paste")
    assert k.status_code == 200 and "REELPACK BEGIN v3" in k.json()["text"]
    assert c.get("/api/pack-kit/nope").status_code == 404
    assert c.get("/api/health").json()["api_version"] >= 3


# ------------------------------------------------------------------ physics (things that fly, fall and bounce)
def _phys_shot(phys: str, cast: str = "[{who: bunty}, {who: pappu}]") -> str:
    return ("shots:\n  - {id: 01_a, speaker: bunty, dialogue: \"Arre bhai yeh dekh zara jaldi.\", location: office, "
            f"cast: {cast}, physics: {phys}}}\n")


def test_physics_block_is_kept_and_read_the_engine_way(real_root):
    rep = pack_v3.submit_text(mini(_phys_shot(
        "{heads: [pappu], bodies: [{item: ball, x: 200, y: 300, v: [500, -600], at: 0.4s}, "
        "{item: brik, from: bunty, release: true}, {item: debris, count: 6, speed: 300, x: 360, y: 200}]}")))
    assert rep["status"] == "ok", rep["items"]
    ph = list(episodes(rep).values())[0]["shots"][0]["physics"]
    assert ph["heads"] == ["pappu"]
    assert ph["bodies"][0] == {"item": "ball", "x": 200, "y": 300, "v": [500, -600], "at": "0.4s"}
    assert ph["bodies"][1] == {"item": "brick", "from": "bunty", "release": True}
    assert ph["bodies"][2]["item"] == "debris" and ph["bodies"][2]["count"] == 6
    fixes = [i for i in rep["items"] if i["code"] == "R03" and i["level"] == "F"]
    assert any("'brik' -> 'brick'" in i["msg"] for i in fixes)
    assert not any("physics" in i["msg"] and "not used" in i["msg"] for i in rep["items"])


@pytest.mark.parametrize("phys,want", [
    ("{bodies: [{item: spaceship}]}", "not in the catalog"),
    ("{bodies: [{item: ball, from: riya}]}", "not in the shot's cast"),
    ("{bodies: [{item: ball, v: fast}]}", "v must be"),
    ("{bodies: [{item: ball, wobble: 3}]}", "not used"),
    ("{bodies: [{item: ball, release: true}]}", "release needs from"),
    ("{gravity: lots, bodies: [ball]}", "gravity must be a number"),
    ("{bodies: []}", "without a body"),
])
def test_physics_bad_values_are_dropped_with_a_reason(real_root, phys, want):
    rep = pack_v3.submit_text(mini(_phys_shot(phys)))
    assert rep["status"] == "ok", rep["items"]
    assert any(want in i["msg"] for i in rep["items"] if i["level"] == "W"), (want, rep["items"])


def test_physics_on_a_line_in_lines_mode(real_root):
    reel = ("lines:\n  - {speaker: mummy, text: \"Ruk ja tu, abhi batati hoon!\", with: [pappu], "
            "physics: {bodies: [{item: slipper, x: 120, y: 500, v: [700, -500]}]}}\n"
            "  - {speaker: pappu, text: \"Mummy galti ho gayi maaf karo!\", emotion: scared}\n")
    rep = pack_v3.submit_text(mini(reel))
    assert rep["status"] == "ok", rep["items"]
    shots = list(episodes(rep).values())[0]["shots"]
    assert [s["physics"]["bodies"][0]["item"] for s in shots if s.get("physics")] == ["slipper"]
