import json
import re
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import streamlit as st  # noqa: E402

from common import call, delete, get, options, page, post, put  # noqa: E402

ep = page("3. Episodes", "Create, edit, duplicate, import and export episodes. Each line is one shot: who speaks, "
          "what they say, how to act it, and how the shot looks.", ":material/movie_edit:")
opts = options()
LANGS = opts.get("languages") or ["hindi", "hinglish", "english"]
LINE_RE = re.compile(r"^\d{2,3}_[a-z0-9_]+$")


def genres():
    return get("/api/presets", quiet=True) or opts.get("genres") or ["comedy"]


def all_characters():
    return [c["id"] for c in (get("/api/characters", quiet=True) or [])]


tab_list, tab_new, tab_edit, tab_import = st.tabs(["My episodes", "New episode", "Edit lines", "Import"])

# ------------------------------------------------------------------ list
with tab_list:
    eps = get("/api/episodes") or []
    if eps:
        st.dataframe([{k: e.get(k) for k in ("id", "title", "genre", "language", "shots", "lines", "recorded",
                                             "converted")} | ({"problem": e.get("error")} if not e.get("ok") else {})
                      for e in eps], hide_index=True, width="stretch")
    if ep:
        st.markdown(f"#### Current episode: `{ep}`")
        c1, c2, c3 = st.columns(3)
        with c1.popover("Duplicate", icon=":material/content_copy:"):
            nid = st.text_input("New id", value=f"{ep}_copy", key="dup_id")
            cp = st.checkbox("Also copy recordings", key="dup_audio")
            if st.button("Duplicate", key="dup_go"):
                r = post(f"/api/episodes/{ep}/duplicate", json={"new_id": nid, "copy_audio": cp})
                if r:
                    st.session_state["episode"] = r["id"]
                    st.rerun()
        with c2.popover("Export", icon=":material/download:"):
            for fmt in ("yaml", "json"):
                data = get(f"/api/episodes/{ep}/export?fmt={fmt}", quiet=True)
                if data is not None:
                    payload = data if isinstance(data, bytes) else json.dumps(data, indent=2, ensure_ascii=False)
                    st.download_button(f"Download {fmt.upper()}", payload, file_name=f"{ep}.{fmt}", key=f"ex_{fmt}")
        with c3.popover("Delete", icon=":material/delete:"):
            st.warning("Deletes the episode file. Your recordings stay on disk.")
            if st.checkbox("Yes, delete it", key="del_confirm") and st.button("Delete episode", key="del_go"):
                if delete(f"/api/episodes/{ep}"):
                    st.session_state.pop("episode", None)
                    st.session_state.get("drafts", {}).pop(ep, None)
                    st.rerun()

# ------------------------------------------------------------------ new
with tab_new:
    gl = genres()
    with st.form("new_ep"):
        title = st.text_input("Title", placeholder="Class Group Disaster")
        c1, c2 = st.columns(2)
        genre = c1.selectbox("Genre preset", gl)
        language = c2.radio("Language", LANGS, index=LANGS.index("hinglish") if "hinglish" in LANGS else 0,
                            horizontal=True)
        target = st.slider("Target length (seconds)", 15, 120, 35, 5)
        c3, c4, c5 = st.columns(3)
        series = c3.text_input("Series (optional)")
        part = c4.number_input("Part", min_value=1, value=1)
        new_id = c5.text_input("Id (optional, lowercase)", help="Used for folder names. Made from the title if empty.")
        chars = st.multiselect("Characters", all_characters())
        captions = st.toggle("On-screen captions", value=False)
        if st.form_submit_button("Create episode", type="primary"):
            r = post("/api/episodes", json={"id": new_id.strip().lower() or None, "title": title, "genre": genre,
                                            "language": language, "target_seconds": target, "series": series,
                                            "part": int(part), "captions": captions, "characters": chars})
            if r:
                st.session_state["episode"] = r["id"]
                st.success(f"Created {r['id']}. Add lines in the Edit lines tab.")
                st.rerun()

# ------------------------------------------------------------------ edit
def load_draft(eid: str, force: bool = False):
    drafts = st.session_state.setdefault("drafts", {})
    vers = st.session_state.setdefault("draft_ver", {})
    if force or eid not in drafts:
        r = get(f"/api/episodes/{eid}")
        if not r:
            return None, []
        data = r["episode"]
        for s in data.get("shots") or []:
            s["_uid"] = uuid.uuid4().hex[:8]
        drafts[eid] = data
        vers[eid] = vers.get(eid, 0) + 1
        st.session_state.setdefault("draft_errors", {})[eid] = r.get("errors", [])
    return drafts[eid], st.session_state.get("draft_errors", {}).get(eid, [])


def pick(col, label, values, current, key, blank=None):
    values = list(values or [])
    if not values:
        return col.text_input(label, value=current or "", key=key) or None
    if blank is not None:
        values = [blank] + values
    if current and current not in values:
        values.append(current)
    idx = values.index(current) if current in values else 0
    v = col.selectbox(label, values, index=idx, key=key)
    return None if v == blank else v


def needs_renumber(data):
    for s in data.get("shots") or []:
        sid, sp = s.get("id") or "", s.get("speaker")
        if sp and (not LINE_RE.match(sid) or sid.split("_", 1)[1] != sp):
            return True
        if not sid:
            return True
    return False


def next_id(data, speaker):
    nums = [int(m.group(1)) for s in data.get("shots") or [] if (m := re.match(r"^(\d+)_", s.get("id") or ""))]
    n = max(nums, default=0) + 1
    return f"{n:02d}_{speaker or 'silent'}"


with tab_edit:
    if not ep:
        st.info("Create or pick an episode first.")
    else:
        data, errors = load_draft(ep)
        if data is None:
            st.stop()
        ver = st.session_state["draft_ver"][ep]
        shots = data.setdefault("shots", [])
        ep_chars = list(data.get("characters") or [])

        with st.expander("Episode settings", expanded=not shots):
            c1, c2, c3 = st.columns(3)
            data["title"] = c1.text_input("Title", data.get("title", ""), key=f"t_{ep}_{ver}")
            data["series"] = c2.text_input("Series", data.get("series") or "", key=f"s_{ep}_{ver}")
            data["part"] = int(c3.number_input("Part", min_value=1, value=int(data.get("part") or 1),
                                               key=f"p_{ep}_{ver}"))
            c4, c5, c6 = st.columns(3)
            data["genre"] = pick(c4, "Genre preset", genres(), data.get("genre"), f"g_{ep}_{ver}")
            data["language"] = pick(c5, "Language", LANGS, data.get("language"), f"l_{ep}_{ver}")
            data["target_seconds"] = int(c6.number_input("Target seconds", 5, 600,
                                                         int(data.get("target_seconds") or 35),
                                                         key=f"ts_{ep}_{ver}"))
            data["captions"] = st.toggle("On-screen captions", bool(data.get("captions")), key=f"cap_{ep}_{ver}")
            known = sorted(set(all_characters()) | set(ep_chars))
            data["characters"] = st.multiselect("Characters in this episode", known, default=ep_chars,
                                                key=f"chars_{ep}_{ver}")
            ep_chars = data["characters"]

        flash = st.session_state.pop("_flash", None)
        if flash:
            getattr(st, flash[0])(flash[1])
        elif errors:
            with st.expander(f"{len(errors)} problem(s) found when last saved", expanded=True):
                st.markdown("\n".join(f"- {e}" for e in errors))

        st.caption(f"{len(shots)} shots. Changes are kept here until you press **Save**.")
        action = None
        for i, s in enumerate(shots):
            uid = s.setdefault("_uid", uuid.uuid4().hex[:8])
            k = f"{ep}_{ver}_{uid}"
            with st.container(border=True):
                top = st.columns([2, 2, 2, 2, 1, 1, 1, 1])
                top[0].markdown(f"**{i + 1}.** `{s.get('id', '?')}`")
                sp = pick(top[1], "Character", ep_chars, s.get("speaker"), f"sp_{k}", blank="(silent shot)")
                s["speaker"] = sp
                s["type"] = pick(top[2], "Shot type", opts.get("shot_types"), s.get("type"), f"ty_{k}")
                s["camera"] = pick(top[3], "Camera", opts.get("cameras"), s.get("camera"), f"cam_{k}")
                if top[4].button("", icon=":material/arrow_upward:", key=f"up_{k}", disabled=i == 0, help="Move up"):
                    action = ("move", i, -1)
                if top[5].button("", icon=":material/arrow_downward:", key=f"dn_{k}", disabled=i == len(shots) - 1,
                                 help="Move down"):
                    action = ("move", i, 1)
                if top[6].button("", icon=":material/image:", key=f"pv_{k}", help="Preview frame"):
                    action = ("preview", i, 0)
                if top[7].button("", icon=":material/delete:", key=f"rm_{k}", help="Delete shot"):
                    action = ("delete", i, 0)
                if sp:
                    c1, c2 = st.columns([3, 2])
                    s["dialogue"] = c1.text_input("Dialogue", s.get("dialogue", ""), key=f"dl_{k}")
                    s["direction"] = c2.text_input("Acting direction", s.get("direction", ""), key=f"dr_{k}")
                else:
                    s.pop("dialogue", None)
                c1, c2, c3, c4, c5 = st.columns(5)
                s["background"] = pick(c1, "Background", opts.get("backgrounds"), s.get("background"), f"bg_{k}")
                cast = s.get("cast") or ([{"who": sp}] if sp else [])
                who_default = [c.get("who") for c in cast if c.get("who") in ep_chars]
                on_screen = c2.multiselect("On screen", ep_chars, default=who_default, key=f"os_{k}")
                lead = (sp if sp in on_screen else on_screen[0]) if on_screen else None
                lead_entry = next((c for c in cast if c.get("who") == lead), {"who": lead})
                mood = pick(c3, f"Mood ({lead or '-'})", opts.get("moods"), lead_entry.get("mood"), f"md_{k}",
                            blank="(default)")
                gesture = pick(c4, f"Gesture ({lead or '-'})", opts.get("gestures"), lead_entry.get("gesture"),
                               f"gs_{k}", blank="(default)")
                trans = pick(c5, "Transition", opts.get("transitions"), s.get("transition"), f"tr_{k}",
                             blank="(preset)")
                new_cast = []
                for w in on_screen:
                    e = dict(next((c for c in cast if c.get("who") == w), {"who": w}))
                    if w == lead:
                        e["mood"], e["gesture"] = mood, gesture
                    new_cast.append({kk: vv for kk, vv in e.items() if vv is not None})
                s["cast"] = new_cast
                if trans:
                    s["transition"] = trans
                else:
                    s.pop("transition", None)
                ms = st.number_input("Minimum seconds", 0.0, 30.0, float(s.get("min_seconds") or 0.0), 0.1,
                                     key=f"ms_{k}")
                if ms:
                    s["min_seconds"] = ms
                else:
                    s.pop("min_seconds", None)
                if st.session_state.get("preview_uid") == uid:
                    clean = {**data, "shots": [{kk: vv for kk, vv in x.items() if kk != "_uid"} for x in shots]}
                    png = call("POST", f"/api/episodes/{ep}/preview-shot", json={"shot_index": i, "episode": clean})
                    if isinstance(png, bytes):
                        st.image(png, width=270, caption="Single-frame preview")

        b1, b2, b3, b4 = st.columns(4)
        if b1.button("Add spoken line", icon=":material/add:"):
            spk = ep_chars[0] if ep_chars else None
            shots.append({"_uid": uuid.uuid4().hex[:8], "id": next_id(data, spk), "speaker": spk, "dialogue": "",
                          "direction": "", "type": (opts.get("shot_types") or ["close-up"])[0]})
            st.rerun()
        if b2.button("Add silent shot", icon=":material/add:"):
            shots.append({"_uid": uuid.uuid4().hex[:8], "id": next_id(data, None), "speaker": None,
                          "type": "reaction" if "reaction" in (opts.get("shot_types") or ["reaction"]) else None,
                          "min_seconds": 2.0})
            st.rerun()
        if b3.button("Save", type="primary", icon=":material/save:"):
            payload = {**data, "shots": [{kk: vv for kk, vv in x.items() if kk != "_uid"} for x in shots]}
            r = put(f"/api/episodes/{ep}", json=payload)
            if r:
                if needs_renumber(payload):
                    rn = post(f"/api/episodes/{ep}/renumber")
                    if rn and rn.get("renamed"):
                        st.toast("Line ids updated to match order and speaker (recordings renamed too): "
                                + ", ".join(f"{a} -> {b}" for a, b in rn["renamed"].items()))
                load_draft(ep, force=True)
                st.session_state["_flash"] = ("warning", "Saved, but please fix:\n" + "\n".join(
                    f"- {w}" for w in r["warnings"])) if r.get("warnings") else ("success", "Saved")
                st.rerun()
        if b4.button("Discard changes", icon=":material/undo:"):
            load_draft(ep, force=True)
            st.rerun()
        with st.popover("Renumber line ids"):
            st.caption("Gives every shot an id NN_<speaker> in the current order. Recordings are renamed to match. "
                       "Save first.")
            if st.button("Renumber now"):
                rn = post(f"/api/episodes/{ep}/renumber")
                if rn is not None:
                    load_draft(ep, force=True)
                    st.rerun()

        if action:
            kind, i, d = action
            if kind == "move":
                shots[i], shots[i + d] = shots[i + d], shots[i]
            elif kind == "delete":
                shots.pop(i)
            elif kind == "preview":
                st.session_state["preview_uid"] = shots[i]["_uid"]
            st.rerun()

# ------------------------------------------------------------------ import
with tab_import:
    st.markdown("#### Import a script file")
    st.caption("YAML or JSON episode (see EPISODE_FORMAT.md), or an old `id|dialogue|direction` .txt file.")
    with st.form("imp_script", clear_on_submit=True):
        f = st.file_uploader("Script file", type=["yaml", "yml", "json", "txt"])
        c1, c2 = st.columns(2)
        nid = c1.text_input("Episode id (optional)")
        ow = c2.checkbox("Overwrite if it exists")
        if st.form_submit_button("Import script") and f:
            r = post("/api/episodes/import", files={"file": (f.name, f.getvalue())},
                     data={"new_id": nid.strip().lower(), "overwrite": str(ow).lower()})
            if r:
                st.session_state["episode"] = r["id"]
                st.success(f"Imported {r['id']}")
                for w in r.get("warnings") or []:
                    st.warning(w)

    st.markdown("#### Import an episode pack (zip)")
    st.caption("A zip with one episode .yaml/.json, and optionally characters/*.yaml, audio/<line_id>.wav|m4a|mp3, "
               "music/, sfx/, images/. Packs are data only; nothing inside is ever run.")
    with st.form("imp_pack"):
        f = st.file_uploader("Episode pack", type=["zip"])
        c1, c2, c3 = st.columns(3)
        nid = c1.text_input("Episode id (optional)", key="pk_id")
        ow = c2.checkbox("Overwrite episode", key="pk_ow")
        owc = c3.checkbox("Overwrite characters", key="pk_owc")
        check = st.form_submit_button("Check pack")
        go = st.form_submit_button("Import pack", type="primary")
        if (check or go) and f:
            r = post("/api/episodes/import-pack", files={"file": (f.name, f.getvalue())}, timeout=600,
                     data={"new_id": nid.strip().lower(), "overwrite": str(ow).lower(),
                           "overwrite_characters": str(owc).lower(), "dry_run": str(bool(check)).lower()})
            if r:
                if r.get("dry_run"):
                    st.success(f"Pack looks good: episode {r['id']}, {len(r['characters'])} character(s), "
                               f"{len(r['audio'])} recording(s), {len(r['media'])} media file(s).")
                else:
                    st.session_state["episode"] = r["id"]
                    st.success(f"Imported {r['id']}: characters {r['characters'] or 'none'}, "
                               f"recordings {len(r['audio'])}, media {len(r['media'])}")
                    if r.get("skipped_characters"):
                        st.info("Kept your existing characters: " + ", ".join(r["skipped_characters"]))
                for w in r.get("warnings") or []:
                    st.warning(w)
