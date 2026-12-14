"""End-to-end run of the Studio against the REAL API and real workers (local only, not collected by pytest).

Clean (iso / afftdn), Seed-VC conversion and the render all run for real on a 2-line episode, so this
takes a few minutes and uses the GPU (set REEL_GPU_LOCK_CMD on the API to share it politely).

Setup (a temporary COPY of the data, never the real folders):
    R=$(mktemp -d); cp -R episodes characters presets voices $R/      # + an episode with 2 lines, e.g. e2e_demo
    REEL_STUDIO_ROOT=$R REEL_GPU_LOCK_CMD="python3 $PWD/lab/tools/gpu_lock.py" \\
        app-env/bin/python -m uvicorn app.api.main:app --host 127.0.0.1 --port 8865
    REEL_API=http://127.0.0.1:8865 app-env/bin/python -m streamlit run app/ui/Home.py \\
        --server.port 8601 --server.address 127.0.0.1 --server.headless true
Run with a Python that has Playwright:
    pwenv/bin/python tests/e2e/real_studio.py --ep e2e_demo --mic mic.wav --shots docs/screenshots

Flow checked: one "next" card at every step · Lock all voices turns Autopilot on · two takes with Chrome's
fake microphone, auto-advancing · Clean runs (real engine) · Seed-VC converts both lines · the video is made
by itself · the Video card's player loads and plays · Copy puts caption + hashtags on the clipboard.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

API, UI = "http://127.0.0.1:8865", "http://127.0.0.1:8601"
MIC = '.st-key-rs_mic [data-testid="stAudioInputActionButton"]'


def call(method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, method=method, data=data,
                                 headers={"content-type": "application/json"} if data else {})
    return json.loads(urllib.request.urlopen(req, timeout=60).read() or b"null")


def pipe(ep: str) -> dict:
    return call("GET", f"/api/episodes/{ep}/pipeline")


def states(P: dict) -> dict:
    return {k: v.get("state") for k, v in P["sections"].items()}


def wait_ready(pg, extra: float = 1.5):
    pg.wait_for_selector('[data-testid="stAppViewContainer"]')
    pg.wait_for_function("() => !document.querySelector('[data-testid=stStatusWidget] [data-testid=stSpinner]')")
    time.sleep(extra)


def next_cards(pg) -> list[str]:
    return pg.evaluate("""() => [...document.querySelectorAll('[class*="st-key-card__"]')]
        .map(e => [...e.classList].find(c => c.startsWith('st-key-card__')))
        .filter(c => c && c.includes('__next'))""")


def exceptions(pg) -> int:
    return pg.locator('[data-testid="stException"]').count()


def current_mic(pg) -> str:
    return pg.evaluate("""() => { const k = [...document.querySelectorAll('[class*="st-key-mic_"]')]
        .map(e => [...e.classList].find(c => c.startsWith('st-key-mic_'))); return k[0] || ''; }""")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ep", default="e2e_demo")
    ap.add_argument("--mic", required=True, help="WAV file Chrome plays as the microphone")
    ap.add_argument("--shots", default="docs/screenshots")
    ap.add_argument("--timeout", type=float, default=900, help="max seconds for clean + convert + render")
    a = ap.parse_args()
    ep, out = a.ep, Path(a.shots)
    out.mkdir(parents=True, exist_ok=True)
    fails: list[str] = []
    t0 = time.time()

    def check(ok: bool, what: str):
        print(f"[{time.time() - t0:6.1f}s] " + ("PASS " if ok else "FAIL ") + what, flush=True)
        if not ok:
            fails.append(what)

    def shot(pg, name: str, full: bool = True):
        pg.screenshot(path=str(out / f"studio_{name}.png"), full_page=full)
        print(f"         screenshot studio_{name}.png", flush=True)

    def one_next(pg, where: str):
        n = next_cards(pg)
        check(len(n) == 1, f"{where}: exactly one next card {n}")
        check(exceptions(pg) == 0, f"{where}: no exception")

    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True, args=[
            "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
            f"--use-file-for-fake-audio-capture={a.mic}", "--autoplay-policy=no-user-gesture-required"])
        ctx = b.new_context(viewport={"width": 1440, "height": 1000}, permissions=["microphone"])
        ctx.grant_permissions(["clipboard-read", "clipboard-write", "microphone"], origin=UI)
        pg = ctx.new_page()

        # ---- 1. Voices: lock all (turns Autopilot on)
        pg.goto(f"{UI}/?ep={ep}")
        wait_ready(pg, 3)
        one_next(pg, "voices")
        check(any(c.startswith("st-key-card__cast__") for c in next_cards(pg)), "Voices card is next")
        shot(pg, "voices")
        pg.locator(".st-key-lock_all button").click()
        pg.wait_for_selector('[class*="st-key-card__record__"][class*="__next"]', timeout=20000)
        wait_ready(pg, 2)
        P = pipe(ep)
        check(P["autopilot"]["on"] is True, "Lock all voices turned Autopilot on")
        check(P["sections"]["cast"]["state"] == "done", "voices locked")
        one_next(pg, "record")
        shot(pg, "record")

        # ---- 2. Record both lines with the fake mic; the page moves to the next line by itself
        lines = [l["id"] for l in P["sections"]["record"]["lines"]]
        for i, lid in enumerate(lines):
            before = current_mic(pg)
            check(f"mic_{ep}_{lid}_" in before, f"teleprompter on line {i + 1} ({lid})")
            pg.locator(MIC).click()
            time.sleep(2.8)
            pg.locator(MIC).click()
            pg.wait_for_function(f"() => !document.querySelector('.{before}')", timeout=20000)
            time.sleep(1.0)
            if i + 1 < len(lines):
                check(f"mic_{ep}_{lines[i + 1]}_" in current_mic(pg), f"auto-advanced to {lines[i + 1]}")
        P = pipe(ep)
        raw = {k: v["raw"] for k, v in P["sections"]["process"]["lines"].items()}
        check(all(v in ("ok", "accepted") for v in raw.values()), f"takes saved {raw}")

        # ---- 3. Clean & voice runs by itself (real clean engine + real Seed-VC)
        wait_ready(pg, 2)
        seen_states, clean_seen, conv_shot = set(), False, False
        deadline = time.time() + a.timeout
        while time.time() < deadline:
            P = pipe(ep)
            S = states(P)
            seen_states.add(S["process"])
            L = P["sections"]["process"]["lines"]
            if any(l["clean"] == "fresh" for l in L.values()):
                clean_seen = True
            if S["process"] in ("running", "waiting") and not conv_shot and any(
                    l["voice"] == "running" for l in L.values()):
                time.sleep(2)
                one_next(pg, "converting")
                shot(pg, "waiting")
                conv_shot = True
            if S["process"] == "error":
                check(False, f"process error: {P['sections']['process'].get('error')}")
                break
            if S["process"] == "done":
                break
            time.sleep(2)
        check(clean_seen, "Clean step produced cleaned takes")
        check(S["process"] == "done", f"Clean & voice done (states seen {sorted(seen_states)})")
        L = P["sections"]["process"]["lines"]
        check(all(l["voice"] == "fresh" for l in L.values()), f"every line in character voice {L}")

        # ---- 4. Video: made by itself
        render_shot = False
        while time.time() < deadline:
            P = pipe(ep)
            S = states(P)
            if S["render"] == "running" and not render_shot:
                time.sleep(2)
                shot(pg, "render")
                render_shot = True
            if S["render"] in ("done", "error"):
                break
            time.sleep(2)
        check(S["render"] == "done", f"video made ({P['sections']['render'].get('summary') or S['render']})")
        vids = P["sections"]["render"]["videos"]
        check(vids["uncensored"]["exists"] and vids["uncensored"]["fresh"], "uncensored.mp4 fresh")
        check(vids["clean"]["exists"] and vids["clean"]["fresh"], "clean.mp4 (beeped) fresh")

        # ---- 5. The page shows the video and the Post card
        pg.goto(f"{UI}/?ep={ep}")
        wait_ready(pg, 4)
        one_next(pg, "done")
        check(any(c.startswith("st-key-card__publish__") for c in next_cards(pg)), "Post card is next")
        pg.wait_for_selector(".st-key-rs_phone video", timeout=15000)
        played = pg.evaluate("""async () => { const v = document.querySelector('.st-key-rs_phone video');
            v.muted = true; if (v.readyState < 1) await new Promise(r => v.addEventListener('loadedmetadata', r, {once: true}));
            await v.play(); await new Promise(r => setTimeout(r, 1500));
            const out = {duration: v.duration, t: v.currentTime, w: v.videoWidth, h: v.videoHeight}; v.pause(); v.currentTime = 0.8;
            return out; }""")
        check(played["duration"] > 1 and played["t"] > 0.3 and played["h"] > played["w"] > 0,
              f"Video card plays the MP4 {played}")
        time.sleep(1)
        top = pg.evaluate("""() => { const e = document.querySelector('[class*="st-key-card__publish__"]');
            return e ? e.getBoundingClientRect().top : 99999; }""")
        check(0 <= top < 1000, f"scrolled to the Post card (top={top:.0f})")
        shot(pg, "done")
        pg.locator(".rs-copy").click()
        time.sleep(0.6)
        clip = pg.evaluate("navigator.clipboard.readText()")
        cap = call("GET", f"/api/episodes/{ep}/publish")
        check(bool(clip) and cap["caption"].strip()[:30] in clip and "#" in clip, f"Copy -> clipboard ({clip[:60]!r}...)")
        pg.reload()
        wait_ready(pg, 2)
        check(f"ep={ep}" in pg.url, "reload keeps ?ep=")

        # ---- 6. Phone width
        pg.set_viewport_size({"width": 390, "height": 844})
        pg.goto(f"{UI}/?ep={ep}")
        wait_ready(pg, 3)
        check(exceptions(pg) == 0, "phone: no exception")
        shot(pg, "mobile_done")
        b.close()
    print("FAILED: " + "; ".join(fails) if fails else "ALL PASSED", flush=True)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
