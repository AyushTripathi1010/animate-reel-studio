"""Screenshot the Studio against the fake API (local only).

pwenv/bin/python tests/e2e/shoot.py OUT_DIR [scenario ...]
Needs: fake API on :8865 (tests/e2e/fake_api.py) and the UI on :8601 with REEL_API=http://127.0.0.1:8865.
"""
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

API, UI = "http://127.0.0.1:8865", "http://127.0.0.1:8601"
out = sys.argv[1]
scenarios = sys.argv[2:] or ["record", "voices", "waiting", "render", "done", "stale", "setup", "error", "empty"]
sizes = [(1440, 1000, "desk")] + ([(390, 844, "mob")] if "--mobile" in sys.argv else [])
dialogs = "--dialogs" in sys.argv
scenarios = [s for s in scenarios if not s.startswith("--")]
DIALOGS = [("voices", "vchange_sir", "dlg_voice"), ("done", "edit_episode", None), ("empty", "ep_paste", "dlg_paste")]

with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", headless=True)
    for w, h, tag in sizes:
        ctx = b.new_context(viewport={"width": w, "height": h}, device_scale_factor=2 if tag == "mob" else 1)
        pg = ctx.new_page()
        for s in scenarios:
            urllib.request.urlopen(urllib.request.Request(f"{API}/fake/scenario/{s}", method="POST")).read()
            pg.goto(UI + "/")
            pg.wait_for_selector('[data-testid="stAppViewContainer"]')
            time.sleep(4)
            errs = pg.locator('[data-testid="stException"]').count()
            pg.screenshot(path=f"{out}/{tag}_{s}_view.png")
            hh = pg.evaluate("document.querySelector('[data-testid=stMainBlockContainer]').scrollHeight")
            pg.set_viewport_size({"width": w, "height": max(h, int(hh) + 80)})
            time.sleep(1.2)
            pg.screenshot(path=f"{out}/{tag}_{s}_full.png")
            pg.set_viewport_size({"width": w, "height": h})
            print(tag, s, "exceptions:", errs, flush=True)
        if dialogs and tag == "desk":
            for scen, key, name in DIALOGS:
                urllib.request.urlopen(urllib.request.Request(f"{API}/fake/scenario/{scen}", method="POST")).read()
                pg.goto(UI + "/")
                pg.wait_for_selector('[data-testid="stAppViewContainer"]')
                time.sleep(3)
                pg.locator(f".st-key-{key} button").first.click()
                time.sleep(2.5)
                if name is None:  # the Episode card opened: now its Edit lines dialog
                    pg.locator(".st-key-ep_edit button").first.click()
                    time.sleep(2.5)
                    name = "dlg_lines"
                pg.screenshot(path=f"{out}/{tag}_{name}.png")
                print(tag, name, "exceptions:", pg.locator('[data-testid="stException"]').count(), flush=True)
        ctx.close()
    b.close()
