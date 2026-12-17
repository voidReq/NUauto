"""NUauto's glasses routes (glasses.py, gui.Handler /api/glasses/*), end to end in demo mode. Run: python tests/test_glasses.py

Starts the demo homelab page (`nuauto gui --demo --remote --no-open`: the same server as the homelab's, on demo data with
made-up assistant sessions) and checks: the glasses' own key (a Bearer header, kind "glasses") is the only way in, and
works nowhere else; CORS on these routes only; the one-time codes and their try limit; every screen within the glasses'
limits (20 items of 60 characters, cards to 990 characters and texts to 4000, plain ASCII); approve and undo from a review card; the assistant
sessions (approving a Submit takes the plugin's hold and the approval's id); voice answers (a clip in, the reply screen
out, Send only by its id; the demo's fake Whisper); a demo Apply run's question answered from the glasses, then Stop. No network: everything runs on demo.py's fakes. (The plugin itself: glasses/tests, and
test_glasses_ui.py.)
"""
import http.client
import json
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from nuauto import glasses  # noqa: E402

STATE = tempfile.mkdtemp(prefix="nuauto-test-glasses-")
ENV = {**os.environ, "NUAUTO_DEMO_HEADLESS": "1", "NUAUTO_DEMO_PACE": "0.02", "PYTHONUNBUFFERED": "1", "TMPDIR": STATE}
srv = subprocess.Popen([sys.executable, "-m", "nuauto", "gui", "--demo", "--remote", "--no-open"], env=ENV, cwd=ROOT,
                       stdout=subprocess.PIPE, stderr=open(os.path.join(STATE, "stderr.log"), "w"), text=True)
ready = json.loads(srv.stdout.readline())
PORT, LINK, DEMO_DIR, CODE = ready["port"], ready["url"], ready["state_dir"], ready["glasses_code"]
HOST = f"127.0.0.1:{PORT}"
ORIGIN = f"http://{HOST}"
APP_ORIGIN = "https://plugin.example"  # (where the Even app serves the plugin: another site)
assert re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}", CODE), CODE


def request(method, path, body=None, headers=None, raw=None):
    h = {"Host": HOST, **(headers or {})}
    data = raw
    if body is not None:
        data = json.dumps(body)
        h.setdefault("Content-Type", "application/json")
        h.setdefault("X-NUauto", "1")
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    out = r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
    c.close()
    return out


def bearer(key):
    return {"Authorization": f"Bearer {key}", "Origin": APP_ORIGIN}


def screen(sid, key=None, expect=200, after=None, v=None):
    q = urllib.parse.urlencode({"id": sid, **({"after": after} if after else {}), **({"v": v} if v else {})})
    status, headers, data = request("GET", f"/api/glasses/screen?{q}", headers=bearer(key or KEY))
    assert status == expect, (sid, status, data[:300])
    out = json.loads(data)
    if status == 200:
        assert headers.get("access-control-allow-origin") == APP_ORIGIN and "access-control-allow-credentials" not in headers
        fits(out)
    return out


def act(body, key=None, expect=200):
    status, _, data = request("POST", "/api/glasses/act", body, headers=bearer(key or KEY))
    assert status == expect, (body, status, data[:300])
    return json.loads(data)


def plain(s):
    return all(c == "\n" or " " <= c <= "~" for c in s)


def fits(s):
    """Within what the glasses take, in what their font draws."""
    assert s["protocol"] == glasses.PROTOCOL and len(s["version"]) == 16 and s["kind"] in ("menu", "deck", "text"), s
    assert len(s["title"]) <= glasses.TITLE_MAX and plain(s["title"]), s["title"]
    lists = [s.get("items") or [], s.get("actions") or []] + [c["actions"] for c in s.get("cards") or []]
    for items in lists:
        labels = [i["label"] for i in items]
        assert len(labels) <= glasses.LIST_MAX and len(set(labels)) == len(labels), labels   # (a choice comes back by label)
        assert all(0 < len(x) <= glasses.ITEM_MAX and plain(x) for x in labels), labels
        assert all(sum(k in i for k in ("go", "act", "local", "voice")) == 1 for i in items), items
    assert not (s.get("talk") and s.get("hold")), s                             # (a hold either talks or approves)
    assert len(s.get("text") or "") <= glasses.TEXT_LONG and plain(s.get("text") or ""), s.get("text")
    for c in s.get("cards") or []:
        assert len(c["text"]) <= glasses.TEXT_MAX and plain(c["text"]) and len(c["title"]) <= glasses.TITLE_MAX, c
    a = s.get("attention")
    assert a is None or (a["count"] > 0 and plain(a["text"])), a
    assert isinstance(s["poll"], int) and s["poll"] >= 0


def eventually(check, what, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        got = check()
        if got:
            return got
        time.sleep(0.3)
    raise AssertionError(f"timed out waiting for: {what}")


def browser_key(name):
    """A browser device (the page's cookie), paired from the demo's first link."""
    code = urllib.parse.parse_qs(urllib.parse.urlparse(LINK).query)["c"][0]
    status, headers, _ = request("POST", "/pair", raw=urllib.parse.urlencode({"c": code, "name": name}),
                                 headers={"Content-Type": "application/x-www-form-urlencoded", "Origin": ORIGIN})
    assert status == 200, status
    return headers["set-cookie"].split(";")[0].split("=", 1)[1]


KEY = None
try:
    # ---- the way in: nothing without the glasses' key; the code works once, in any case, with or without its dash
    status, headers, data = request("GET", "/api/glasses/screen?id=home", headers={"Origin": APP_ORIGIN})
    assert status == 403 and json.loads(data)["pair"] is True and "nuauto glasses pair" in json.loads(data)["error"]
    assert headers.get("access-control-allow-origin") == APP_ORIGIN          # (the app can read why)
    status, _, data = request("POST", "/api/glasses/pair", {"code": "ZZZZ-ZZZZ", "name": "x"})
    assert status == 409 and "wrong, used or expired" in json.loads(data)["error"]
    status, _, data = request("POST", "/api/glasses/pair", {"code": CODE.lower().replace("-", " "), "name": "test glasses"})
    assert status == 200, data
    paired = json.loads(data)
    KEY = paired["key"]
    assert paired["name"] == "test glasses" and paired["protocol"] == glasses.PROTOCOL and len(KEY) >= 32
    assert request("POST", "/api/glasses/pair", {"code": CODE, "name": "again"})[0] == 409        # once
    # a browser's cookie is no key here, and the glasses' key opens nothing else (as a cookie or a header)
    cookie = browser_key("phone")
    assert request("GET", "/api/glasses/screen?id=home", headers={"Cookie": f"nuauto_review={cookie}"})[0] == 403
    assert request("GET", "/api/glasses/screen?id=home", headers=bearer(cookie))[0] == 403
    assert request("GET", "/api/state", headers={"Cookie": f"nuauto_review={KEY}"})[0] == 403
    assert request("GET", "/api/state", headers=bearer(KEY))[0] == 403
    assert request("POST", "/api/mark", {"action": "applied", "row": 2, "url": "x"}, headers=bearer(KEY))[0] == 403
    # a cookie-pairing code is no glasses code (the demo's first link was used above: make another)
    status, _, data = request("POST", "/api/action", {"kind": "pair_device", "args": {"name": "tablet"}},
                              headers={"Cookie": f"nuauto_review={cookie}", "Origin": ORIGIN})
    link_code = urllib.parse.parse_qs(urllib.parse.urlparse(json.loads(data)["link"]).query)["c"][0]
    assert request("POST", "/api/glasses/pair", {"code": link_code, "name": "x"})[0] == 409
    assert request("GET", "/api/glasses/screen?id=nope", headers=bearer(KEY))[0] == 404
    assert request("GET", "/api/glasses/screen?id=home", headers={**bearer(KEY), "Host": f"localhost:{PORT}"})[0] == 403
    assert request("POST", "/api/glasses/act", {"do": "refresh"}, headers={**bearer(KEY), "Host": f"evil:{PORT}"})[0] == 403
    assert request("POST", "/api/glasses/act", {"do": "refresh"}, headers={**bearer(KEY), "X-NUauto": "0"})[0] == 403
    assert request("POST", "/api/glasses/act", raw="do=refresh", headers={**bearer(KEY), "X-NUauto": "1",
                                                                          "Content-Type": "text/plain"})[0] == 403
    assert request("POST", "/api/glasses/act", raw="[1]", headers={**bearer(KEY), "X-NUauto": "1",
                                                                   "Content-Type": "application/json"})[0] == 400
    assert request("POST", "/api/glasses/act", raw="x" * 70_000, headers={**bearer(KEY), "X-NUauto": "1",
                                                                         "Content-Type": "application/json"})[0] == 403
    assert act({"do": "nope"}, expect=409)["error"] == "Unknown action."
    # CORS: a preflight for these routes only, never with credentials; the page's own routes stay same-origin
    status, headers, _ = request("OPTIONS", "/api/glasses/act", headers={
        "Origin": APP_ORIGIN, "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization, content-type, x-nuauto",
        "Access-Control-Request-Private-Network": "true"})
    assert status == 204 and headers["access-control-allow-origin"] == APP_ORIGIN, (status, headers)
    assert "Authorization" in headers["access-control-allow-headers"] and "X-NUauto" in headers["access-control-allow-headers"]
    assert headers["access-control-allow-private-network"] == "true" and "access-control-allow-credentials" not in headers
    assert request("OPTIONS", "/api/state", headers={"Origin": APP_ORIGIN})[0] == 404
    status, headers, _ = request("GET", "/api/state", headers={"Cookie": f"nuauto_review={cookie}", "Origin": APP_ORIGIN})
    assert status == 200 and "access-control-allow-origin" not in headers
    # the glasses are a paired device like any other (Settings > Paired devices), shown as glasses
    devs = json.loads(request("GET", "/api/devices", headers={"Cookie": f"nuauto_review={cookie}"})[2])["devices"]
    assert [(d["name"], d.get("kind")) for d in devs] == [("test glasses", "glasses"), ("phone", "browser")], devs
    assert KEY not in json.dumps(devs)

    # ---- home: the week, what waits on you first, the review lists, Today
    home = screen("home")
    assert home["title"].startswith("NUauto | ") and "wk" in home["title"] and home["poll"] > 0
    labels = [i["label"] for i in home["items"]]
    assert labels[0].startswith("Waiting on you (") and home["items"][0]["go"] == "waiting", labels
    assert any(x.startswith("Review co-ops (") for x in labels) and labels[-2:] == ["Today", "Refresh"], labels
    assert home["attention"]["count"] >= 1 and "Acme Robotics" in home["attention"]["text"], home["attention"]
    assert screen("home")["version"] == home["version"]                       # (unchanged: the plugin draws nothing)
    assert screen("ping")["attention"] == home["attention"]
    today = screen("today")
    assert today["kind"] == "text" and "This week:" in today["text"] and today["actions"] == [{"label": "Back", "local": "back"}]

    # ---- review: cards in batches, approve, undo
    deck = screen("review/nuworks")
    assert deck["kind"] == "deck" and deck["cards"] and deck["total"] >= len(deck["cards"]), deck["total"]
    first = deck["cards"][0]
    assert [a["label"] for a in first["actions"]] == ["Approve", "Not for me", "Skip for now", "Details", "Back to the list"]
    assert "% match" in first["text"] or "Closes" in first["text"] or "deadline" in first["text"], first["text"]
    if deck["more"]:
        nxt = screen("review/nuworks", after=deck["cards"][-1]["id"])
        assert nxt["cards"] and nxt["cards"][0]["id"] not in {c["id"] for c in deck["cards"]}
    details = screen(f"job/{first['id']}")
    assert details["kind"] == "text" and len(details["text"]) >= len(first["text"]) - 3
    screen("job/nope", expect=404)
    r = act({"do": "decide", "id": first["id"], "source": "nuworks", "decision": "approve"})
    assert r["toast"].startswith("Approved: ") and "(row " in r["toast"] and r["done"] == first["id"], r
    assert first["id"] not in {c["id"] for c in screen("review/nuworks")["cards"]}
    u = act(r["undo"]["act"])
    assert u["toast"] == "Undone." and r["undo"]["label"].startswith("Undo: approved ")
    # (Review's list is made again behind the one served at once: the undone job is back in it a moment later; the
    # plugin puts its card back itself meanwhile)
    eventually(lambda: first["id"] in {c["id"] for c in screen("review/nuworks")["cards"]}, "the undone job back", 30)
    assert act({"do": "decide", "id": first["id"], "decision": "maybe"}, expect=409)["error"] == "Unknown decision."
    interns = screen("review/intern")
    if interns["cards"]:
        c = interns["cards"][0]
        r = act({"do": "decide", "id": c["id"], "source": "intern", "decision": "approve"})
        assert "Other jobs" in r["toast"], r
        assert act(r["undo"]["act"])["toast"] == "Undone."

    # ---- the assistant's sessions: what waits first; approving a Submit needs the hold and that approval's id
    waiting = screen("waiting")
    labels = [i["label"] for i in waiting["items"]]
    assert labels[0] == "Acme Robotics: approve submit?" and waiting["poll"] > 0, labels
    sid = waiting["items"][0]["go"]
    s = screen(sid)
    assert s["kind"] == "text" and "Acme Robotics" in s["text"]
    assert [a["label"] for a in s["actions"]][:2] == ["Review and approve submit", "Decline submit"], s["actions"]
    assert all(a.get("confirm") for a in s["actions"] if a.get("act")), s["actions"]   # every act asks Yes / No first
    sub = screen(s["actions"][0]["go"])
    assert sub["hold"]["label"] == "approve the submit" and "IT WILL:" in sub["text"] and "Earliest start date" in sub["text"]
    assert sub["read_to_end"] is (len(sub["text"]) > glasses.SHORT_TEXT)
    hold = sub["hold"]["act"]
    assert "held" not in hold                                                   # (the plugin adds it, after the hold)
    assert "takes a hold" in act(hold, expect=409)["error"]
    assert act({**hold, "held": True, "id": "stale"}) == {           # (another question than the one read: not approved)
        "toast": "That question is gone (answered, or a newer one replaced it).", "back": False}
    gone_key = {**hold, "held": True, "key": "0" * 16}
    assert "ended" in act(gone_key, expect=409)["error"]
    r = act({**hold, "held": True})
    assert r == {"toast": "Approved.", "back": True}, r
    decision = json.load(open(os.path.join(DEMO_DIR, "logs", "demo_assist_1", "decision.json")))
    assert decision["decision"] == "approve" and decision["by"] == "test glasses" and decision["id"] == hold["id"]
    assert "Answered: approve (by test glasses)" in screen(s["actions"][0]["go"])["text"]
    # the session that finished: its end question, each answer with a Yes / No
    fin = next(i["go"] for i in screen("waiting")["items"] if i["label"].endswith("went through?"))
    f = screen(fin)
    assert [a["label"] for a in f["actions"]][:4] == ["It went through", "Not submitted", "No: it wants free-response",
                                                     "No: do it on the laptop"], f["actions"]
    assert "Unknown answer" in act({**f["actions"][0]["act"], "answer": "maybe"}, expect=409)["error"]
    # End: drop it: the reasons; an unknown one counts as "other"
    other = next(i["go"] for i in screen("waiting")["items"] if not i["label"].endswith(("went through?", "closing")))
    o = screen(other)
    drop = next(a["go"] for a in o["actions"] if a["label"] == "End: drop it")
    d = screen(drop)
    assert [i["label"] for i in d["items"]] == ["It has closed", "A duplicate", "Bad location", "Another reason", "Back"]
    assert screen("session/1/" + "0" * 16)["title"] == "Ended"                  # an old key: that session has ended

    # ---- voice answers (voice.py; the demo writes nothing down, it says what it heard): an app from protocol 2 gets
    # "talk" on a session that waits for your answer; a clip comes back as a reply screen; only its Send (the clip's id,
    # never text from the glasses) types it in, as the page's Reply
    beacon = next(i["go"] for i in screen("waiting")["items"] if i["label"] == "Beacon Systems: answer it")
    o1 = screen(beacon)
    assert "talk" not in o1 and not any(a.get("voice") for a in o1["actions"])     # (an older app: no voice)
    assert "It needs a typed answer" in o1["text"]
    slot, skey = beacon.split("/")[1:]
    o2 = screen(beacon, v=2)
    assert o2["talk"] == {"slot": int(slot), "key": skey}, o2
    assert o2["actions"][0] == {"label": "Answer by voice", "voice": o2["talk"]} and "hold the ring and talk" in o2["text"]
    assert "talk" not in screen(sid, v=2)                                       # (a Submit waits there: not now)
    pcm_headers = {**bearer(KEY), "Content-Type": "application/octet-stream", "X-NUauto": "1"}

    def clip(pcm, q=None, headers=None, expect=200, to=(slot, skey)):
        path = "/api/glasses/voice?" + urllib.parse.urlencode({"slot": to[0], "key": to[1], **(q or {})})
        status, _, data = request("POST", path, raw=pcm, headers={**pcm_headers, **(headers or {})})
        assert status == expect, (status, data[:300])
        return json.loads(data)
    tone = struct.pack("<32000h", *[int(12000 * math.sin(i / 8)) for i in range(32000)])   # 2 s, loud
    assert request("POST", f"/api/glasses/voice?slot={slot}&key={skey}", raw=tone,
                   headers={"Content-Type": "application/octet-stream", "X-NUauto": "1"})[0] == 403  # no key
    clip(tone, headers={"Content-Type": "application/json"}, expect=403)
    clip(tone, headers={"X-NUauto": "0"}, expect=403)
    status, _, data = request("POST", f"/api/glasses/voice?slot={slot}&key={skey}", raw=b"xx",
                              headers={**pcm_headers, "Content-Length": str(glasses.VOICE_MAX_BODY + 1)})
    assert status == 413, (status, data)
    assert "Too short" in clip(tone[:6000], expect=409)["error"]
    assert "Heard nothing" in clip(b"\0\0" * 16000, expect=409)["error"]
    assert "ended" in clip(tone, to=(slot, "0" * 16), expect=409)["error"]
    r = clip(tone)
    assert re.fullmatch(rf"reply/{slot}/{skey}/[0-9a-f]{{12}}", r["go"]), r
    cid = r["go"].rsplit("/", 1)[1]
    rep = screen(r["go"], v=2)
    assert rep["text"].startswith("YOU SAID:\n(The demo writes nothing down.) You talked for 2.0 s"), rep["text"]
    assert [a["label"] for a in rep["actions"]] == ["Send it", "Say it again", "Add more", "Cancel: send nothing"]
    assert rep["talk"] == {"slot": int(slot), "key": skey, "clip": cid} and rep["actions"][2]["voice"] == rep["talk"]
    assert clip(tone, q={"rate": "16100"})["go"] != r["go"]                     # (timed near 16 kHz: taken as it)
    more = clip(tone, q={"clip": cid})                                          # Add more: both, one after the other
    assert screen(more["go"], v=2)["text"].count("You talked for 2.0 s") == 2
    assert "gone" in clip(tone, q={"clip": "f" * 12}, expect=409)["error"]
    assert screen(f"reply/{slot}/{skey}/{'f' * 12}", v=2)["title"].endswith("answer gone")
    send = rep["actions"][0]["act"]
    assert send == {"do": "session", "op": "reply", "slot": int(slot), "key": skey, "clip": cid}, send
    sent = act(send)                    # (the demo has no terminal to type into: the page's own Reply says so too)
    assert sent == {"toast": "The demo has no assistant to type into: on your homelab, Send types it in.",
                    "back": False}, sent
    assert "gone" in act({**send, "clip": "f" * 12}, expect=409)["error"]
    # a session waiting for its Submit answer: what you said shows, Send waits for that answer
    aslot, akey = sid.split("/")[1:]
    ra = clip(tone, to=(aslot, akey))
    assert "It waits for your Submit answer now" in screen(ra["go"], v=2)["text"]
    send_a = screen(ra["go"], v=2)["actions"][0]["act"]
    assert "approve or decline it first" in act(send_a, expect=409)["error"]
    assert "gone" in act({**send_a, "slot": int(slot), "key": skey}, expect=409)["error"]  # (a clip is its session's only)

    # ---- an Apply run here (started from the phone: never from the glasses), its question answered from them, Stop
    status, _, data = request("POST", "/api/action", {"kind": "apply"}, headers={"Cookie": f"nuauto_review={cookie}",
                                                                               "Origin": ORIGIN})
    assert status == 200, data
    run = eventually(lambda: (lambda r: r if any(a["label"].startswith("1. ") for a in r.get("actions", [])) else None)(
        screen("run")), "the run's question on the glasses", 120)
    assert "NO SAVED ANSWER: Are you at least 18 years old?" in run["text"] and run["poll"] == 2, run["text"]
    assert [a["label"] for a in run["actions"]] == ["1. Yes", "2. No", "Skip this job", "Stop the run", "Back"]  # (no "Select")
    yes = run["actions"][0]
    assert yes["confirm"] == "Answer: Yes?" and yes["act"]["do"] == "run_answer"
    assert act({**yes["act"], "answer": "Select"}, expect=409)["error"] == "That is not one of its answers."
    assert act({**yes["act"], "answer": "Maybe"}, expect=409)["error"] == "That is not one of its answers."
    assert act({**yes["act"], "id": 999}, expect=409)["error"] == "That question is no longer open."
    assert any(i["label"].startswith("Apply run") for i in screen("home")["items"])
    assert screen("ping")["attention"]["count"] >= 1
    assert act(yes["act"])["toast"] == "Answered: Yes"
    assert act(yes["act"], expect=409)["error"] == "That question is no longer open."   # (answered once)
    stop = eventually(lambda: next((a for a in screen("run").get("actions", []) if a["label"] == "Stop the run"), None),
                      "Stop on the run screen", 30)
    assert act(stop["act"])["toast"].startswith("Stopping the run")
    try:  # (a run that takes its time to stop: Force stop, as on the page, once Stop was sent)
        eventually(lambda: screen("run")["poll"] == 10, "the run to stop", 20)
    except AssertionError:
        r = screen("run")
        assert r["text"].startswith("Applying: stopping (as Ctrl+C)..."), r["text"]
        force = next(a for a in r["actions"] if a["label"] == "Force stop (if Stop did nothing)")
        assert force["act"]["force"] is True and "Kills it at once" in force["confirm"]
        assert act(force["act"])["toast"] == "Force-stopped."
        eventually(lambda: screen("run")["poll"] == 10, "the run to end", 60)
    assert screen("run")["title"] == "Apply run: stopped"
    assert act({"do": "run_stop", "task": "nope"}, expect=409)

    # ---- the try limit: 10 wrong codes cancel every open glasses code (a right one then fails too)
    for _ in range(glasses.CODE_TRIES):
        request("POST", "/api/glasses/pair", {"code": "YYYY-YYYY", "name": "x"})
    status, _, data = request("POST", "/api/glasses/pair", {"code": "YYYY-YYYY", "name": "x"})
    assert status == 409 and "Too many wrong codes" in json.loads(data)["error"], data
    assert screen("home")["kind"] == "menu"                                     # (a paired device is not affected)
finally:
    srv.terminate()
    srv.wait(timeout=30)

print("All glasses checks passed.")
