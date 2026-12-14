"""tools/seed_cast.py: idempotent seeding of the library, My voices and the four assignments (docs/CAST_SPEC.md 3)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import client, data_root, write_wav  # noqa: E402,F401

from app.api import cast, store  # noqa: E402
from tools import seed_cast  # noqa: E402

LIB_IDS = ["abhay_young", "abhay_young_polished", "shaunak_young", "akshat_young", "vasant_sage_calm",
           "anirban_sage", "siddhant_anchor_polished", "siddhant_professional_deeper", "vasant_sage",
           "siddhant_anchor", "anirban_sage_calm"]


@pytest.fixture
def seeded(client, tmp_path):
    root = client.root
    lib = root / "voices" / "library"
    lib.mkdir(parents=True)
    entries = []
    for i, lid in enumerate(LIB_IDS):
        write_wav(lib / f"{lid}.wav", freq=140 + 23 * i)
        entries.append({"id": lid, "name": lid.replace("_", " ").title(), "seeded_by": "seed_voice_library"})
    (lib / "library.json").write_text(json.dumps({"version": 1, "voices": entries}))
    for cid in ("sir", "principal"):
        client.fakes["engine.characters"].save_character({"id": cid, "name": cid.title(), "kind": "human"})
    # the current (Svara) voices, locked like the real ones
    for i, cid in enumerate(("bunty", "pappu", "sir", "principal")):
        write_wav(root / "voices" / f"{cid}.wav", freq=500 + 41 * i)
        store.save_voice_meta(cid, source="svara", speaker="x", locked=True, permission_confirmed=True)
    write_wav(root / "voices" / "bunty__whisper.wav", freq=900)
    store.save_voice_meta("bunty", style="whisper", source="svara", speaker="x")
    backup = tmp_path / "backup"
    write_wav(backup / "pappu.wav", freq=610)
    write_wav(backup / "sir.wav", freq=620)
    refs = tmp_path / "refs"
    write_wav(refs / "abhay_young__whisper.wav", freq=630, amp=0.1)
    (root / "roster").mkdir()
    (root / "roster" / "roster.yaml").write_text("characters:\n  bunty: {tags: [school_comedy]}\n")
    client.args = ["--backup-dir", str(backup), "--whisper-dir", str(refs)]
    return client


def snapshot(root: Path, sub: str) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted((root / sub).rglob("*")) if p.is_file()}


def stable(root: Path) -> dict:
    """voices/ without the two timestamps the tool writes on its first run."""
    out = snapshot(root, "voices")
    for k in ("voices/_my_voices.json", "voices/_cast_seed.json"):
        if k in out:
            d = json.loads(out[k])
            d.pop("updated", None)
            d.pop("done", None)
            out[k] = d
    return out


def test_seed_assigns_and_is_idempotent(seeded, capsys):
    root = seeded.root
    untouched = {s: snapshot(root, s) for s in ("characters", "episodes", "roster")}
    assert seed_cast.main(seeded.args) == 0
    lib = {e["id"]: e for e in json.loads((root / "voices/library/library.json").read_text())["voices"]}
    for lid in ("svara_pappu_original", "svara_sir_original"):
        assert lib[lid]["seeded_by"] == "seed_cast" and "Llama 3.2" in lib[lid]["licence"]
        assert "Built with Llama" in lib[lid]["credit"] and lib[lid]["persona"].startswith("svara_")
    backup = Path(seeded.args[1])
    assert (root / "voices/library/svara_pappu_original.wav").read_bytes() == (backup / "pappu.wav").read_bytes()
    assert json.loads((root / "voices/_my_voices.json").read_text())["starred"] == seed_cast.SHORTLIST
    assert len(seed_cast.SHORTLIST) == 13
    keys = {cid: cast.voice_info(cid)["key"] for cid in seed_cast.ASSIGN}
    assert keys == {cid: f"lib:{lid}" for cid, lid in seed_cast.ASSIGN.items()}
    assert len(set(keys.values())) == 4                                              # four different speakers
    for cid in seed_cast.ASSIGN:
        m = store.voice_meta(cid)
        assert m["locked"] is True and m["engine"] == "seedvc_v1" and m["engine_opts"] == {"steps": 30, "cfg": 0.7}
    w = store.voice_meta("bunty")["styles"]["whisper"]
    assert w["source"] == "whisperize" and w["made_for"] == "lib:abhay_young"
    assert not store.voice_wav("pappu", "whisper").exists()
    backups = root / "voices" / ".backup"                                            # old voices backed up
    assert list(backups.glob("bunty_2*")) and list(backups.glob("bunty__whisper_*"))
    assert {s: snapshot(root, s) for s in ("characters", "episodes", "roster")} == untouched
    first = stable(root)
    assert seed_cast.main(seeded.args) == 0                                          # second run: no change
    assert stable(root) == first
    out = capsys.readouterr().out
    assert "up to date" in out and "seeded before" in out and "my voices: kept" in out


def test_user_change_after_seeding_is_not_undone(seeded):
    assert seed_cast.main(seeded.args) == 0
    r = seeded.post("/api/characters/sir/voice/from-library", json={"library_id": "vasant_sage"})
    assert r.status_code in (200, 409)
    store.save_voice_meta("sir", locked=False)
    assert seeded.post("/api/characters/sir/voice/from-library", json={"library_id": "vasant_sage"}).status_code == 200
    assert seed_cast.main(seeded.args) == 0
    assert cast.voice_info("sir")["key"] == "lib:vasant_sage"


def test_shortlist_written_only_when_missing(seeded):
    p = seeded.root / "voices" / "_my_voices.json"
    p.write_text(json.dumps({"version": 1, "starred": ["vasant_sage"]}))
    assert seed_cast.main(seeded.args) == 0
    assert json.loads(p.read_text())["starred"] == ["vasant_sage"]
    assert seed_cast.main(seeded.args + ["--force-shortlist"]) == 0
    assert json.loads(p.read_text())["starred"] == seed_cast.SHORTLIST


def test_dry_run_writes_nothing(seeded, capsys):
    before = snapshot(seeded.root, "voices")
    assert seed_cast.main(seeded.args + ["--dry-run"]) == 0
    assert snapshot(seeded.root, "voices") == before
    out = capsys.readouterr().out
    assert "[dry run] cast: bunty -> abhay_young" in out and "[dry run] library: add svara_pappu_original" in out


def test_foreign_library_entry_stops_the_tool(seeded):
    lj = seeded.root / "voices/library/library.json"
    d = json.loads(lj.read_text())
    d["voices"].append({"id": "svara_sir_original", "name": "Someone else's"})
    lj.write_text(json.dumps(d))
    before = snapshot(seeded.root, "voices")
    assert seed_cast.main(seeded.args) == 2
    assert snapshot(seeded.root, "voices") == before


def test_missing_backup_stops_before_writing(seeded, tmp_path):
    args = ["--backup-dir", str(tmp_path / "nothing"), "--whisper-dir", seeded.args[3]]
    before = snapshot(seeded.root, "voices")
    assert seed_cast.main(args) == 2
    assert snapshot(seeded.root, "voices") == before


def test_api_busy_check(monkeypatch):
    class R:
        def __init__(self, body):
            self.body = body

        def read(self):
            return json.dumps(self.body).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    jobs = [{"id": "j1", "kind": "convert", "params": {"speakers": ["pappu"]}}]
    monkeypatch.setattr(seed_cast.urllib.request, "urlopen", lambda *a, **k: R(jobs))
    with pytest.raises(seed_cast.Fail) as e:
        seed_cast.check_api("http://127.0.0.1:1")
    assert e.value.code == 3 and "pappu" in str(e.value)
    jobs[:] = [{"id": "j2", "kind": "render", "params": {}}]
    seed_cast.check_api("http://127.0.0.1:1")


def test_tool_never_names_characters_or_episodes_paths():
    src = (Path(seed_cast.__file__)).read_text()
    assert "save_character" not in src and "save_episode" not in src and "_write_roster" not in src
