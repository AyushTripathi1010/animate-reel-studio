"""Browser smoke test of the Studio page (local only, not collected by pytest).

Needs the fake API on :8865 and the UI on :8601 talking to it:
    app-env/bin/python -m uvicorn tests.e2e.fake_api:app --host 127.0.0.1 --port 8865
    REEL_API=http://127.0.0.1:8865 app-env/bin/python -m streamlit run app/ui/Home.py --server.port 8601 \
        --server.address 127.0.0.1 --server.headless true
Run with a Python that has Playwright:
    pwenv/bin/python tests/e2e/smoke_studio.py [OUT_DIR]

Checks (docs/STUDIO_SPEC.md section 9):
 1. record 3 lines with Chrome's fake microphone; the page moves to the next missing line each time
 2. the page scrolls to the next card
 3. no stException at 1440 and 390 px
 4. a background fragment update during a take in progress does not drop the take
 5. Copy writes caption + hashtags to the clipboard
 6. reload keeps ?ep=
"""
from __future__ import annotations

import json
import math
import struct
import sys
import tempfile
import time
import urllib.request
import wave
from pathlib import Path

from playwright.sync_api import sync_playwright

API, UI = "http://127.0.0.1:8865", "http://127.0.0.1:8601"
MIC = '.st-key-rs_mic [data-testid="stAudioInputActionButton"]'


def call(method: str, path: str) -> dict:
    req = urllib.request.Request(API + path, method=method)
    return json.loads(urllib.request.urlopen(req).read() or b"null")


def tone_wav(path: Path, seconds: float = 6.0) -> Path:
    sr = 48000
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(2 * math.pi * 210 * i / sr)))
                               for i in range(int(sr * seconds))))
    return path


def wait_ready(pg, extra: float = 1.5):
    pg.wait_for_selector('[data-testid="stAppViewContainer"]')
    pg.wait_for_function("() => !document.querySelector('[data-testid=stStatusWidget] [data-testid=stSpinner]')")
    time.sleep(extra)


def current_line(pg) -> str:
    return pg.evaluate("""() => { const k = [...document.querySelectorAll('[class*="st-key-mic_"]')]
        .map(e => [...e.classList].find(c => c.startsWith('st-key-mic_'))); return k[0] || ''; }""")


def exceptions(pg) -> int:
    return pg.locator('[data-testid="stException"]').count()


def record_one(pg, seconds: float = 1.6) -> None:
    pg.locator(MIC).click()
    time.sleep(seconds)
    pg.locator(MIC).click()


def main(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    fails: list[str] = []

    def check(ok: bool, what: str):
        print(("PASS " if ok else "FAIL ") + what, flush=True)
        if not ok:
            fails.append(what)

    wav = tone_wav(Path(tempfile.mkdtemp()) / "mic.wav")
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True, args=[
            "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
            f"--use-file-for-fake-audio-capture={wav}"])
        ctx = b.new_context(viewport={"width": 1440, "height": 1000}, permissions=["microphone"])
        ctx.grant_permissions(["clipboard-read", "clipboard-write", "microphone"], origin=UI)
        pg = ctx.new_page()

        # 1 + 4: record three lines while Clean & voice polls in the background
        call("POST", "/fake/scenario/record")
        pg.goto(UI + "/")
        wait_ready(pg, 3)
        check(exceptions(pg) == 0, "record: no exception on load")
        seen = []
        for i in range(3):
            before = current_line(pg)
            seen.append(before)
            record_one(pg, 3.4 if i == 0 else 1.6)  # the first take spans two 1.5 s fragment polls
            pg.wait_for_function(f"() => !document.querySelector('.st-key-{before}')", timeout=15000)
            time.sleep(1.0)
        lines = call("GET", "/api/episodes/demo/pipeline")["sections"]["process"]["lines"]
        saved = [k.removeprefix("st-key-mic_demo_").rsplit("_", 1)[0] for k in seen]
        check(all(lines[lid]["raw"] in ("ok", "warn") for lid in saved), f"3 takes saved: {saved}")
        check(len(set(saved)) == 3, "auto-advanced to a new line after each take")
        check(exceptions(pg) == 0, "record: no exception after takes")
        pg.screenshot(path=str(out / "smoke_after_takes.png"))

        # 2: the page scrolls to the next card (Post when everything is done)
        call("POST", "/fake/scenario/done")
        pg.goto(UI + "/?ep=demo")
        wait_ready(pg, 2.5)
        top = pg.evaluate("""() => { const e = document.querySelector('[class*="st-key-card__publish__"]');
            return e ? e.getBoundingClientRect().top : 99999; }""")
        check(0 <= top < 1000, f"scrolled to the Post card (top={top:.0f})")

        # 5: copy caption + hashtags
        pg.locator(".rs-copy").click()
        time.sleep(0.5)
        clip = pg.evaluate("navigator.clipboard.readText()")
        check(clip.startswith("College Comedy") and "#comedy" in clip, "Copy wrote caption + hashtags")

        # 6: reload keeps ?ep=
        pg.reload()
        wait_ready(pg, 1.5)
        check("ep=demo" in pg.url, f"reload keeps ?ep= ({pg.url})")

        # 3: no exceptions in any scenario, both sizes
        for w, h, tag in ((1440, 1000, "desk"), (390, 844, "mob")):
            pg.set_viewport_size({"width": w, "height": h})
            for s in ("empty", "setup", "voices", "record", "waiting", "error", "render", "stale", "done"):
                call("POST", f"/fake/scenario/{s}")
                pg.goto(UI + "/")
                wait_ready(pg, 2.5)
                n = exceptions(pg)
                check(n == 0, f"{tag} {s}: no exception")
        b.close()
    print("FAILED: " + "; ".join(fails) if fails else "ALL PASSED")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp())))
