"""Page primitives: cards, headers, arrows, the next strip, scrolling, keys."""
from __future__ import annotations

import html
import json
import traceback
from contextlib import contextmanager
from pathlib import Path

import streamlit as st

from . import api

# order on the page; setup only shows when broken. "sounds" is optional: it never blocks and is never "next".
SECTIONS = [("setup", "Fix setup"), ("episode", "Story"), ("cast", "Cast & voices"), ("record", "Record"),
            ("process", "Clean & voice"), ("sounds", "Sounds"), ("render", "Video"), ("publish", "Post")]
TITLES = dict(SECTIONS)
NUM = {"episode": 1, "cast": 2, "record": 3, "process": 4, "sounds": 5, "render": 6, "publish": 7}
STEPS = [k for k, _t in SECTIONS if k in NUM]
PILL = {"ready": "Ready", "next": "Your turn", "done": "Done", "running": "Working", "waiting": "Starting",
        "stale": "Out of date", "error": "Needs you", "locked": "Waiting", "paused": "Paused", "optional": "Optional"}
NEXT_STATES = ("ready", "error", "stale", "paused")
# one plain line under each open card: what the step does and what happens after it
HINTS = {
    "episode": "Write the lines here, paste a script, or bring a pack made by an AI chat. "
               "Next: give every character a voice.",
    "cast": "Pick a voice for each speaking character and press Lock all voices. Locked voices stay the same in "
            "every reel. Next: record the lines.",
    "record": "Read the line out loud: press the mic (or the Space key), speak, press it again. "
              "It moves to the next line by itself.",
    "process": "Runs by itself: removes room noise from your takes and turns them into each character's voice. "
               "Listen to any line below.",
    "sounds": "Optional. Add hits, whooshes and ambience to any shot. They go into the next video you make.",
    "render": "Made by itself once every line is voiced. Watch it with sound, then download it.",
    "publish": "Edit the caption and hashtags (they save by themselves), copy them, then post the video.",
}
HIDDEN_SETUP = (None, "", "ok", "done", "hidden", "ready_ok")

CSS = (Path(__file__).with_name("theme.css")).read_text()


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""))


def inject_css() -> None:
    st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)


# ------------------------------------------------------------------ state helpers
def sec(P: dict, name: str) -> dict:
    s = (P.get("sections") or {}).get(name)
    return s if isinstance(s, dict) else {}


def state_of(P: dict, name: str) -> str:
    s = sec(P, name).get("state")
    if name == "setup":
        return "hidden" if s in HIDDEN_SETUP else str(s)
    if name == "sounds" and not s:   # UI-only step: open once the story has lines
        e = sec(P, "episode")
        return "optional" if e.get("lines") and state_of(P, "episode") == "done" else "locked"
    return str(s or "locked")


def prev_step(name: str) -> str | None:
    i = STEPS.index(name) if name in STEPS else 0
    return STEPS[i - 1] if i > 0 else None


def locked_pill(name: str) -> str:
    """'After step 2' instead of a bare 'Waiting' (waiting for what?)."""
    p = "episode" if name == "sounds" else prev_step(name)   # sounds only needs the story
    while p == "sounds":                                        # nothing waits for the optional step
        p = prev_step(p)
    return f"After step {NUM[p]}" if p else "Waiting"


def next_section(P: dict) -> str | None:
    """The one card that carries the 'next' marker."""
    n = P.get("next") or {}
    name = n.get("section") if isinstance(n, dict) else None
    if name in TITLES and state_of(P, name) not in ("hidden",):
        return name
    for k, _t in SECTIONS:
        if state_of(P, k) in NEXT_STATES:
            return k
    for k, _t in SECTIONS:
        if state_of(P, k) in ("running", "waiting"):
            return k
    return None


def is_open(name: str, state: str, nxt: str | None) -> bool:
    """Done cards fold to one row unless the user pressed Edit."""
    if state == "locked":
        return False
    if state == "done":
        return name == "render" or st.session_state.get("open") == name
    return True


# ------------------------------------------------------------------ building blocks
def card(name: str, state: str, nxt: str | None, folded: bool = False):
    key = f"card__{name}__{state}" + ("__next" if name == nxt else "") + ("__fold" if folded else "")
    return st.container(key=key)


def head_html(name: str, state: str, summary: str = "", nxt: str | None = None, pill: str | None = None) -> str:
    cls = "next" if name == nxt and state not in ("running", "waiting", "error") else state
    badge = "&#10003;" if state == "done" else "!" if state in ("error",) or name == "setup" else str(NUM.get(name, ""))
    if pill is None and state == "locked":
        pill = locked_pill(name)
    pill_txt = pill if pill is not None else PILL.get("next" if cls == "next" else state, state)
    pill_html = f'<span class="pill">{esc(pill_txt)}</span>' if pill_txt else ""
    return (f'<div class="ch {cls}"><span class="n">{badge}</span><span class="tt"><span class="t">{esc(TITLES[name])}'
            f'</span><span class="s" title="{esc(summary)}">{esc(summary)}</span></span>{pill_html}</div>')


def head(name: str, state: str, summary: str = "", nxt: str | None = None, pill: str | None = None):
    """Card header row. Returns the horizontal container so callers can add small buttons."""
    row = st.container(key=f"hd__{name}", horizontal=True, vertical_alignment="center", gap="small")
    with row:
        st.html(head_html(name, state, summary, nxt, pill))
    return row


def hint(name: str, text: str | None = None):
    """The plain-English line under an open card's header."""
    t = text if text is not None else HINTS.get(name, "")
    if t:
        st.html(f'<div class="rs-hint">{esc(t)}</div>')


def close_button(name: str):
    if st.session_state.get("open") == name:
        if st.button("Fold", key=f"close_{name}", type="tertiary", icon=":material/expand_less:",
                     help="Fold this finished step back to one line"):
            st.session_state["open"] = None
            st.rerun()


def done_row(name: str, summary: str, nxt: str | None):
    with card(name, "done", nxt, folded=True):
        row = head(name, "done", summary, nxt, pill="")
        with row:
            if st.button("Open", key=f"edit_{name}", type="tertiary", icon=":material/expand_more:",
                         help="This step is done. Open it to see or change it."):
                st.session_state["open"] = name
                st.rerun()


def locked_row(name: str, summary: str = ""):
    with card(name, "locked", None):
        head(name, "locked", summary)


def arrow(above: str | None, below: str, below_is_next: bool = False):
    cls = ("running" if below in ("running", "waiting") or above in ("running",) else
           "next" if below_is_next else
           "done" if above == "done" and below in ("done", "stale", "optional") else "")
    st.html(f'<div class="rs-arrow {cls}"><i></i><b></b></div>')


def play_button(url: str, title: str = "Play") -> str:
    """Small round play/stop button (plain HTML audio, no player bar). st.html strips inline handlers and
    SVG, so the icon is CSS and the click is handled by the listener in `install_keys()`."""
    return f'<button class="vplay" title="{esc(title)}" data-src="{esc(url)}" aria-label="{esc(title)}"></button>'


def err(msg: str, details: list[str] | None = None):
    lines = [msg] + [d for d in (details or [])[:12]]
    st.html("".join(f'<div class="rs-err">{esc(m)}</div>' for m in lines if m))


def warn_line(msg: str):
    st.html(f'<div class="rs-warnl">&#9888;&nbsp;{esc(msg)}</div>')


def muted(msg: str):
    st.html(f'<div class="rs-muted">{esc(msg)}</div>')


@contextmanager
def guard(what: str = ""):
    """Inline red line instead of a crash when an endpoint is missing or answers with an error."""
    try:
        yield
    except api.ApiDown:
        raise
    except api.ApiError as e:
        err(f"{what + ': ' if what else ''}{e}", e.errors)
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ in ("RerunException", "StopException", "StreamlitAPIException"):
            raise
        err(f"{what + ': ' if what else ''}{type(e).__name__}: {e}")
        print(traceback.format_exc())


def act(method: str, path: str, ok: str | None = None, **kw):
    """Run an API action from a button; show an inline error on failure. Returns data or None."""
    try:
        out = api.call(method, path, **kw)
    except api.ApiDown:
        raise
    except api.ApiError as e:
        st.session_state.setdefault("_flash_err", []).append(str(e))
        return None
    api.invalidate("pipe:")
    if ok:
        st.toast(ok)
    return out


def flash_errors():
    for m in st.session_state.pop("_flash_err", []) or []:
        err(m)


# ------------------------------------------------------------------ next strip
def activity(P: dict) -> tuple[str, bool]:
    """Right side of the next strip: what autopilot is doing."""
    pr, rd, su = sec(P, "process"), sec(P, "render"), sec(P, "setup")
    busy = any(state_of(P, k) in ("running", "waiting") for k in ("setup", "cast", "process", "render"))
    if P.get("activity"):
        return str(P["activity"]), True
    if su.get("state") == "running":
        return su.get("message") or "Installing", True
    if pr.get("state") == "running":
        return pr.get("message") or "Cleaning + converting", True
    if pr.get("state") == "waiting":
        s = pr.get("starts_in_s")
        return (f"Voices start in {int(s)} s" if s is not None else "Voices start soon"), True
    if rd.get("state") == "running":
        p = rd.get("progress")
        return (rd.get("message") or "Rendering") + (f" · {int(p * 100)}%" if isinstance(p, (int, float)) else ""), True
    if busy:
        return "Working", True
    ap = P.get("autopilot") or {}
    if ap.get("on"):
        return "Autopilot on", False
    return "", False


def next_html(P: dict) -> str:
    n = P.get("next") or {}
    name = next_section(P)
    text = (n.get("text") if isinstance(n, dict) else None) or (f"{TITLES[name]}" if name else "All done")
    st_ = state_of(P, name) if name else "done"
    cls = "wait" if st_ in ("running", "waiting") else "err" if st_ == "error" else \
        "ok" if name == "publish" and st_ in ("ready", "done") and state_of(P, "render") == "done" else ""
    act_txt, busy = activity(P)
    right = (f'<small>{"<span class=rs-pulse></span>" if busy else ""}{esc(act_txt)}</small>' if act_txt else "")
    prefix = "Working" if cls == "wait" else "Next"
    if text.split(":", 1)[0] in ("Working", "Next", "Done"):  # the API already says it
        label = text
    else:
        label = f"{prefix}: {text}"
    return (f'<div class="rs-next {cls}"><span class="ar">&#10140;</span>'
            f'<span>{esc(label)}</span>{right}</div>')


STEP_WORD = {"done": "done", "next": "your turn", "running": "working", "waiting": "starting", "error": "needs you",
             "stale": "out of date", "paused": "paused", "ready": "ready", "locked": "not yet", "optional": "optional"}


def step_class(P: dict, name: str, nxt: str | None) -> str:
    s = state_of(P, name)
    if name == nxt and s not in ("running", "waiting", "error"):
        return "next"
    if name == "sounds" and s == "optional" and (sec(P, "sounds").get("count") or st.session_state.get("_snd_now")):
        return "done"
    return s if s in STEP_WORD else "ready"


def stepper_html(P: dict) -> str:
    """The progress bar of the 7 steps: done (green tick), your turn (pink), working (blue), not yet (grey).
    A click scrolls to that step's card (listener in install_keys)."""
    nxt = next_section(P)
    done = sum(1 for k in STEPS if k != "sounds" and state_of(P, k) == "done")
    total = len([k for k in STEPS if k != "sounds"])
    items = []
    for k in STEPS:
        c = step_class(P, k, nxt)
        mark = "&#10003;" if c == "done" else "!" if c == "error" else str(NUM[k])
        items.append(f'<button type="button" class="rs-step {c}" data-card="{k}" title="Step {NUM[k]}: {esc(TITLES[k])}'
                     f' ({STEP_WORD.get(c, c)}). Click to go there."><i>{mark}</i><span>{esc(TITLES[k])}</span>'
                     f'<small>{STEP_WORD.get(c, c)}</small></button>')
    return (f'<div class="rs-steps" aria-label="Progress: {done} of {total} steps done">{"".join(items)}</div>')


# ------------------------------------------------------------------ scrolling + keys
def scroll_to(name: str | None, token: str = ""):
    """Scroll the 'next' card into view, only when it changes."""
    if not name:
        return
    mark = f"{name}:{token}"
    if st.session_state.get("_scrolled") == mark:
        return
    first = st.session_state.get("_scrolled") is None
    st.session_state["_scrolled"] = mark
    sel = json.dumps(f'[class*="st-key-card__{name}__"]')
    st.html(f"""<script>
setTimeout(() => {{
  const el = document.querySelector({sel});
  if (!el) return;
  const r = el.getBoundingClientRect();
  if ({'true' if first else 'false'} && r.top >= 0 && r.top < window.innerHeight * 0.6) return;
  el.scrollIntoView({{behavior: 'smooth', block: 'start'}});
}}, 350);
</script>""", unsafe_allow_javascript=True)


def install_keys():
    """Space starts/stops the mic (ignored while typing); one delegated click listener for the small
    play buttons and the Copy button (st.html drops inline onclick)."""
    st.html("""<script>
if (!window.__rsKeys) {
  window.__rsKeys = true;
  document.addEventListener('keydown', (e) => {
    if (e.code !== 'Space' || e.repeat) return;
    const t = e.target, tag = (t && t.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select' || (t && t.isContentEditable)) return;
    if (tag === 'button') return;
    const b = document.querySelector('.st-key-rs_mic [data-testid="stAudioInputActionButton"]');
    if (b) { e.preventDefault(); b.click(); }
  });
  document.addEventListener('click', (e) => {
    const p = e.target.closest && e.target.closest('.vplay');
    if (p) {
      e.preventDefault();
      const a = p._a || (p._a = new Audio(p.dataset.src));
      if (a.paused) {
        document.querySelectorAll('.vplay.on').forEach((x) => { if (x._a) x._a.pause(); x.classList.remove('on'); });
        a.currentTime = 0; a.play(); p.classList.add('on');
        a.onended = () => p.classList.remove('on');
      } else { a.pause(); p.classList.remove('on'); }
      return;
    }
    const sp = e.target.closest && e.target.closest('.rs-step');
    if (sp) {
      e.preventDefault();
      const el = document.querySelector('[class*="st-key-card__' + sp.dataset.card + '__"]');
      if (el) el.scrollIntoView({behavior: 'smooth', block: 'start'});
      return;
    }
    const c = e.target.closest && e.target.closest('.rs-copy');
    if (c) {
      e.preventDefault();
      const v = (s) => (document.querySelector(s) || {}).value || '';
      const t = (v('.st-key-rs_cap textarea').trim() + '\\n\\n' + v('.st-key-rs_tags textarea').trim()).trim();
      const done = () => { c.classList.add('ok'); c.textContent = 'Copied \\u2713';
        setTimeout(() => { c.classList.remove('ok'); c.textContent = 'Copy caption + hashtags'; }, 1800); };
      const fb = () => { const a = document.createElement('textarea'); a.value = t; document.body.appendChild(a);
        a.select(); try { document.execCommand('copy'); done(); } catch (err) {} a.remove(); };
      if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(t).then(done, fb); else fb();
    }
  });
}
</script>""", unsafe_allow_javascript=True)


# ------------------------------------------------------------------ polling fragments
def live(P: dict, ep: str | None, key: str) -> tuple[dict, bool]:
    """Inside a fragment: the full-run pipeline on the first pass, a fresh (lite) one on timer reruns."""
    rid = st.session_state.get("_run_id")
    if st.session_state.get(f"_seen_{key}") != rid:
        st.session_state[f"_seen_{key}"] = rid
        return P, False
    if not ep:
        return P, True
    try:
        return api.pipeline(ep, lite=True), True
    except api.ApiDown:
        raise
    except api.ApiError:
        return P, True


def record_active() -> bool:
    P0 = st.session_state.get("_P_run") or {}
    return next_section(P0) == "record" or st.session_state.get("open") == "record"


def maybe_full_rerun(P: dict):
    """From a polling fragment: rerun the whole page when the flow moved on, unless the user is
    recording (a rerun would drop a take in progress) or a dialog is open."""
    P0 = st.session_state.get("_P_run") or {}
    if record_active() or st.session_state.get("dialog"):
        return
    states0 = {k: state_of(P0, k) for k, _ in SECTIONS}
    states1 = {k: state_of(P, k) for k, _ in SECTIONS}
    if next_section(P) != next_section(P0) or states0 != states1:
        st.rerun(scope="app")


def polls(P: dict, name: str) -> bool:
    s = state_of(P, name)
    ap = P.get("autopilot") or {}
    return s in ("running", "waiting") or (bool(ap.get("on")) and s in ("ready", "stale"))


def bar(frac: float, left: str, right: str = "", done: bool = False):
    pct = max(2, min(100, int(round((frac or 0) * 100))))
    st.html(f'<div class="rs-prog"><span>{esc(left)}</span><small>{esc(right)}</small></div>'
            f'<div class="rs-bar{" done" if done else ""}"><span style="width:{pct}%"></span></div>')


def action_button(label: str, key: str, method: str, path: str, *, ok: str | None = None, type: str = "secondary",
                  icon: str | None = None, help: str | None = None, width: str = "content", **kw) -> None:
    """Button that calls the API and then reruns the whole page (so polling restarts)."""
    if st.button(label, key=key, type=type, icon=icon, help=help, width=width):
        act(method, path, ok=ok, **kw)
        st.rerun(scope="app")
