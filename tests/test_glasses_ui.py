"""The glasses app, built, in headless Firefox on its fake glasses (?fake=1), against the demo homelab page on another
port (another site: its requests are cross-origin, as from the Even app). Run: python tests/test_glasses_ui.py

Pairs with a code from the page's form, then: home, a review card approved and undone, Waiting on you, a session, the
Submit review (read to its end, a hold let go early, a hold that approves), the phone's own buttons, and a voice answer
(hold, talk, let go: the demo's fake Whisper; Send). Each gesture
goes through the same path as the glasses' (raw events, the filter, the app); one touch is sent twice, as the glasses
may. Pictures of the screens go to $NUAUTO_GLASSES_SHOTS when set. Skipped when the app's packages are not installed.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "glasses")
if not os.path.isdir(os.path.join(APP, "node_modules")) or not shutil.which("npx"):
    print("Glasses app (browser) checks skipped: its packages are not installed (cd glasses && npm ci).")
    sys.exit(0)

from playwright.sync_api import sync_playwright  # noqa: E402

STATE = tempfile.mkdtemp(prefix="nuauto-test-glasses-ui-")
SHOTS = os.environ.get("NUAUTO_GLASSES_SHOTS")
DIST = os.path.join(STATE, "dist")
subprocess.run(["npx", "vite", "build", "--outDir", DIST, "--emptyOutDir", "--logLevel", "error",
                "--bypass-lock"], cwd=APP, check=True,  # (test_glasses_js builds too, into its own folder)
               timeout=300)


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


static = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=DIST))
threading.Thread(target=static.serve_forever, daemon=True).start()
APP_URL = f"http://127.0.0.1:{static.server_address[1]}/index.html"

ENV = {**os.environ, "NUAUTO_DEMO_HEADLESS": "1", "NUAUTO_DEMO_PACE": "0.02", "PYTHONUNBUFFERED": "1", "TMPDIR": STATE}
srv = subprocess.Popen([sys.executable, "-m", "nuauto", "gui", "--demo", "--remote", "--no-open"], env=ENV, cwd=ROOT,
                       stdout=subprocess.PIPE, stderr=open(os.path.join(STATE, "stderr.log"), "w"), text=True)
ready = json.loads(srv.stdout.readline())
BASE, CODE, DEMO_DIR = f"http://127.0.0.1:{ready['port']}", ready["glasses_code"], ready["state_dir"]


def shot(page, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        page.locator("#glasses").screenshot(path=os.path.join(SHOTS, f"{name}.png"))


errors = []
try:
    with sync_playwright() as p:
        b = p.firefox.launch(headless=True)
        page = b.new_context(viewport={"width": 700, "height": 1100}).new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        def state():
            """The fake glasses' state; items: a list's lines without their icons (app.ts itemIcon), lines: as drawn."""
            st = page.evaluate("window.__glasses.state()")
            return {**st, "lines": st["items"], "items": [re.sub(r"^\S+ ", "", x) for x in st["items"]]}

        def wait_head(text, seconds=15):
            page.wait_for_function("(t) => window.__glasses && window.__glasses.state().head.includes(t)", arg=text,
                                   timeout=seconds * 1000)

        def press(*kinds):
            for k in kinds:
                page.evaluate("(k) => window.__glasses.press(k)", k)
                page.wait_for_timeout(450)  # (past the filter's wait and its dedupe)

        def choose(label):
            for _ in range(3):
                page.wait_for_function("(l) => window.__glasses.state().items.some((x) => x.endsWith(' ' + l))", arg=label,
                                       timeout=15000)
                items = state()["items"]
                target = items.index(label)
                while state()["selected"] < target:
                    press("down")
                while state()["selected"] > target:
                    press("up")
                press("tap")
                if state()["head"] != "The list changed: tap again.":  # (a read redrew the list just before)
                    return
                page.wait_for_timeout(1600)
            raise AssertionError(f"could not choose {label!r}")

        # ---- not paired: the glasses say so, the phone's form pairs (a wrong code first)
        page.goto(f"{APP_URL}?fake=1&dupes=1&base={BASE}")
        wait_head("NUauto: not paired")
        assert "nuauto glasses pair" in state()["text"]
        assert page.locator("#pair").is_visible() and page.input_value("#p-base") == BASE
        shot(page, "01-not-paired")
        page.fill("#p-code", "ZZZZ-ZZZZ")
        page.click("#p-go")
        page.wait_for_selector("#p-msg:has-text('wrong, used or expired')")
        page.fill("#p-code", CODE.lower())
        page.fill("#p-name", "Firefox glasses")
        page.click("#p-go")
        page.wait_for_selector("#status:has-text('Paired as \"Firefox glasses\"')")
        wait_head("NUauto \u00b7 ")  # (protocol 3: the font's own dot between the facts)
        assert state()["items"][0].startswith("Waiting on you ("), state()["items"]
        assert state()["lines"][0].startswith("\u25c6 Waiting on you ("), state()["lines"]  # (the homelab's icon)
        assert state()["foot"] == "\u25b2\u25bc move   \u25cf tap: choose   \u25cf\u25cf exit", state()["foot"]
        assert page.inner_text("#m-foot") == state()["foot"]  # (the phone's copy shows the bottom line too)
        assert page.locator("#pair").is_hidden()
        shot(page, "02-home")

        # ---- a review card: approve (one touch, sent twice by the "glasses": one approval), then undo
        choose(next(x for x in state()["items"] if x.startswith("Review co-ops")))
        page.wait_for_function("() => window.__glasses.state().head.includes('Review co-ops 1/')")
        card = state()["text"]
        assert card and "match" in card or "Closes" in card or "deadline" in card, card
        shot(page, "03-card")
        press("tap")
        assert state()["lines"][:2] == ["\u2605 Approve", "\u25cb Not for me"], state()["lines"]
        shot(page, "04-card-actions")
        press("tap")
        wait_head("Approved: ")
        company = state()["head"][len("Approved: "):].split(" (row")[0]
        rows = json.load(open(os.path.join(DEMO_DIR, "local", "demo_sheet_DEMO-SHEET.json")))["rows"]
        assert sum(r[1] == company and r[3] == "Approved" for r in rows) == 1, (company, rows)
        assert state()["text"] != card
        press("tap")
        undo = next(x for x in state()["items"] if x.startswith("Undo: approved "))
        choose(undo)
        wait_head("Undone.")
        assert state()["text"] == card
        rows = json.load(open(os.path.join(DEMO_DIR, "local", "demo_sheet_DEMO-SHEET.json")))["rows"]
        assert not any(r[1] == company and r[3] == "Approved" for r in rows), rows

        # ---- Review's filters: a kind of work, the cards read again with only that kind; then every card again
        press("tap")
        choose("Filter: all")
        wait_head("Filter co-ops: all ")
        assert state()["lines"] and all(x.startswith("\u25a1 ") for x in state()["lines"]), state()["lines"]
        kind, n = re.fullmatch(r"(.+) \((\d+)\)", state()["items"][0]).groups()
        shot(page, "05-filters")
        choose(state()["items"][0])
        wait_head(f"Co-ops \u00b7 {kind} 1/{n}", 20)
        shot(page, "05-filtered")
        press("tap")
        choose(f"Filter: {kind}")
        wait_head(f"Filter co-ops: {n} of ")
        assert state()["lines"][1] == f"\u25a3 {kind} ({n})", state()["lines"]
        choose(next(x for x in state()["items"] if x.startswith("Show all ")))
        wait_head("Review co-ops 1/", 20)
        press("double")  # (back: home)
        page.wait_for_function("() => window.__glasses.state().head.startsWith('NUauto \u00b7') || "
                               "window.__glasses.state().head.includes('waiting \u00b7 NUauto \u00b7')")

        # ---- Waiting on you > a session > its Submit review: read it to the end, hold, let go
        choose(next(x for x in state()["items"] if x.startswith("Waiting on you")))
        choose("Acme Robotics: approve submit?")
        wait_head("Acme Robotics: approve submit?")
        shot(page, "05-session")
        press("tap")
        choose("Review and approve submit")
        wait_head("Approve submit? Acme Robotics")
        assert "IT WILL:" in state()["text"] and state()["foot"].startswith("\u25bc read on 1/"), state()["foot"]
        shot(page, "06-submit")
        press("hold")
        wait_head("Read it all first")
        press("release")
        for _ in range(40):  # (a screen at a time, to its last: "n/n" in the foot)
            if state()["atEnd"] and re.search(r"\b(\d+)/\1\b", state()["foot"]):
                break
            press("down")
        wait_head("Now hold the ring")
        assert "Earliest start date" in state()["text"], state()["text"]  # (the guess, on its last screen)
        assert "\u25a0 hold 1 s: approve the submit" in state()["foot"], state()["foot"]
        # the phone shows a Hold button too; here the ring: an early let-go approves nothing
        page.evaluate("window.__glasses.press('hold')")
        page.wait_for_timeout(400)
        page.evaluate("window.__glasses.press('release')")
        wait_head("Let go early")
        decision = os.path.join(DEMO_DIR, "logs", "demo_assist_1", "decision.json")
        assert not os.path.exists(decision)
        page.evaluate("window.__glasses.press('hold')")
        wait_head("Keep holding")
        wait_head("Let go now to approve", 5)
        shot(page, "07-hold")
        page.evaluate("window.__glasses.press('release')")
        wait_head("Approved.")
        got = json.load(open(decision))
        assert got["decision"] == "approve" and got["by"] == "Firefox glasses" and got["id"] == "demo1", got
        shot(page, "08-approved")

        # ---- the phone's buttons drive the same app (Back from here: the waiting list)
        page.click("#b-back")
        page.wait_for_function("() => window.__glasses.state().kind === 'list'")
        assert page.locator("#m-body button.item").count() == len(state()["items"])
        page.click("#m-body button.item >> nth=0")
        page.wait_for_function("() => window.__glasses.state().kind === 'text'")
        assert page.locator("#b-hold").is_hidden()  # (only where a hold does something)

        # ---- a voice answer (the demo's fake Whisper: it says what it heard): a session that waits for your answer,
        # hold the ring, talk, let go; what it heard shows; Send (the demo has no terminal to type into)
        page.click("#b-back")
        page.wait_for_function("() => window.__glasses.state().kind === 'list'")
        choose("Beacon Systems: answer it")
        wait_head("Beacon Systems: answer it")
        assert "hold the ring and talk" in state()["text"], state()["text"]
        assert page.locator("#b-hold").is_visible() and "Hold and talk" in page.inner_text("#b-hold")
        page.evaluate("window.__glasses.press('hold')")
        page.wait_for_function("() => window.__glasses.state().micOpen")
        page.evaluate("window.__glasses.speak(2)")
        wait_head("Listening 0:0")
        assert "Let go of the ring" in state()["text"]
        shot(page, "09-listening")
        page.evaluate("window.__glasses.press('release')")
        wait_head("Beacon Systems: your answer")
        assert "(The demo writes nothing down.) You talked for 2.0 s" in state()["text"], state()["text"]
        assert not state()["micOpen"]
        shot(page, "10-your-answer")
        press("tap")
        choose("Send it")
        page.wait_for_function("() => window.__glasses.state().text.includes('The demo has no assistant to type into')")
        b.close()
    assert not [e for e in errors if "favicon" not in e], errors
finally:
    srv.terminate()
    srv.wait(timeout=30)
    static.shutdown()

print("All glasses app (browser) checks passed.")
