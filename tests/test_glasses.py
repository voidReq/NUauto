"""NUauto's glasses routes (glasses.py, gui.Handler /api/glasses/*), end to end in demo mode. Run: python tests/test_glasses.py

Starts the demo homelab page (`nuauto gui --demo --remote --no-open`: the same server as the homelab's, on demo data with
made-up assistant sessions) and checks: the glasses' own key (a Bearer header, kind "glasses") is the only way in, and
works nowhere else; CORS on these routes only; the one-time codes and their try limit; every screen within the glasses'
limits (20 items of 58 bytes, cards to 990 bytes and texts to 4000; plain ASCII for an app before protocol 3, what the
glasses' font draws for a newer one: its symbols, a rule on cards, icons); approve and undo from a review card; the assistant
sessions (approving a Submit takes the plugin's hold and the approval's id); voice answers (a clip in, the reply screen
out, Send only by its id; the demo's fake Whisper); starting an assistant (the queue, Start now's refusals; its taps in process); the Dashboard widget (its
own token, read-only) and notifications (Even's recipient id, linked by the widget; one at a time, taken ones not
again); the Host through Tailscale HTTPS; a demo Apply run's question answered from the glasses, then Stop. No network: everything runs on demo.py's fakes. (The plugin itself: glasses/tests, and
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
TS_NAME = "glasses-test.tail0000.ts.net"  # (this machine's Tailscale name, as the demo takes it: glasses.https_host)
ENV = {**os.environ, "NUAUTO_DEMO_HEADLESS": "1", "NUAUTO_DEMO_PACE": "0.02", "PYTHONUNBUFFERED": "1", "TMPDIR": STATE,
       "NUAUTO_DEMO_TS_NAME": TS_NAME}
srv = subprocess.Popen([sys.executable, "-m", "nuauto", "gui", "--demo", "--remote", "--no-open"], env=ENV, cwd=ROOT,
                       stdout=subprocess.PIPE, stderr=open(os.path.join(STATE, "stderr.log"), "w"), text=True)
ready = json.loads(srv.stdout.readline())
PORT, LINK, DEMO_DIR, CODE = ready["port"], ready["url"], ready["state_dir"], ready["glasses_code"]
TS_PORT = ready["tailscale_port"]  # (127.0.0.1, where `tailscale serve` would send what it takes)
HOST = f"127.0.0.1:{PORT}"
ORIGIN = f"http://{HOST}"
APP_ORIGIN = "https://plugin.example"  # (where the Even app serves the plugin: another site)
assert re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}", CODE), CODE


def request(method, path, body=None, headers=None, raw=None, port=None):
    h = {"Host": HOST, **(headers or {})}
    data = raw
    if body is not None:
        data = json.dumps(body)
        h.setdefault("Content-Type", "application/json")
        h.setdefault("X-NUauto", "1")
    c = http.client.HTTPConnection("127.0.0.1", port or PORT, timeout=60)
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
        fits(out, uni=(v or 1) >= glasses.UNICODE_PROTOCOL)
    return out


def act(body, key=None, expect=200):
    status, _, data = request("POST", "/api/glasses/act", body, headers=bearer(key or KEY))
    assert status == expect, (body, status, data[:300])
    return json.loads(data)


def plain(s):
    return all(c == "\n" or " " <= c <= "~" for c in s)


def drawn(s):
    """In what the glasses' font draws (glasses.GLYPHS: measured in Even's simulator), past ASCII."""
    return all(c == "\n" or " " <= c <= "~" or c in glasses.GLYPHS or "\u00c0" <= c <= "\u017f" for c in s)


def size(s):
    return len(s.encode())


def fits(s, uni=False):
    """Within what the glasses take (UTF-8 bytes), in what their font draws (an app before protocol 3: plain ASCII)."""
    ok = drawn if uni else plain
    assert s["protocol"] == glasses.PROTOCOL and len(s["version"]) == 16 and s["kind"] in ("menu", "deck", "text"), s
    assert size(s["title"]) <= glasses.TITLE_MAX and ok(s["title"]), s["title"]
    lists = [s.get("items") or [], s.get("actions") or []] + [c["actions"] for c in s.get("cards") or []]
    for items in lists:
        labels = [i["label"] for i in items]
        assert len(labels) <= glasses.LIST_MAX and len(set(labels)) == len(labels), labels   # (a choice comes back by label)
        assert all(0 < size(x) <= glasses.ITEM_MAX and ok(x) for x in labels), labels
        assert all(sum(k in i for k in ("go", "act", "local", "voice")) == 1 for i in items), items
        assert all(i["icon"] in glasses.GLYPHS for i in items if "icon" in i), items      # (one symbol the font draws)
    assert not (s.get("talk") and s.get("hold")), s                             # (a hold either talks or approves)
    assert size(s.get("text") or "") <= glasses.TEXT_LONG and ok(s.get("text") or ""), s.get("text")
    for c in s.get("cards") or []:
        assert size(c["text"]) <= glasses.TEXT_MAX and ok(c["text"]) and size(c["title"]) <= glasses.TITLE_MAX, c
    a = s.get("attention")
    assert a is None or (a["count"] > 0 and ok(a["text"])), a
    assert isinstance(s["poll"], int) and s["poll"] >= 0


# ---- text the glasses draw: an app from protocol 3 gets the font's symbols and accented letters (bytes counted); an
# older one plain ASCII
assert glasses.glyphs("Caf\u00e9 \u2014 5 \u2022 ok \u2713 \U0001F600") == "Cafe - 5 - ok v"
token = glasses._UNICODE.set(True)
try:
    assert glasses.glyphs("Caf\u00e9 \u2014 5 \u2022 ok \u2713 \U0001F600 \u201cq\u201d") == \
        "Caf\u00e9 \u2014 5 \u2022 ok v \"q\""                     # (no check mark in the font: v; emoji go)
    assert glasses.glyphs("Cafe\u0301") == "Caf\u00e9"                          # (an accent apart: one letter)
    c = glasses.clip("\u25cf " * 40, 20)
    assert size(c) <= 20 and c.endswith("\u2026"), c
    assert glasses.line("x" * 80) == "x" * 55 + "\u2026" and size(glasses.line("x" * 80)) == glasses.ITEM_MAX
finally:
    glasses._UNICODE.reset(token)
assert glasses.clip("x" * 80, 20) == "x" * 17 + "..."                          # (ASCII again: the mode is per read)

# ---- the glasses' font: glasses.py's widths (the widget's lines are cut by them) are the app's (glasses/src/layout.ts)
_ts = open(os.path.join(ROOT, "glasses", "src", "layout.ts"), encoding="utf-8").read()
_ts = _ts[_ts.index("for (const [w, chars] of ["):_ts.index("] as [number, string][])")]
_ts_widths = {c: int(w) for w, a, b in re.findall(r"\[(\d+), (?:'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\")\]", _ts)
              for c in (a or b).replace("\\\\", "\\")}
assert len(_ts_widths) > 150 and _ts_widths == glasses.WIDTHS, set(_ts_widths.items()) ^ set(glasses.WIDTHS.items())
assert glasses.px("Mi") == 21 and glasses.px("\u00e9") == glasses.px("e") == 10 and glasses.px("\u2603") == glasses.WIDE
assert glasses.fit("m" * 30, 100) == "m" * 5 + "\u2026" and glasses.fit("ok", 100) == "ok"


def eventually(check, what, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        got = check()
        if got:
            return got
        time.sleep(0.3)
    raise AssertionError(f"timed out waiting for: {what}")


def widget_post(path, body=None, headers=None, raw=None):
    """The Even app's own requests (its widget, its notification poll), with the headers Even's docs give: JSON, no
    key, no X-NUauto."""
    ctype = "application/json; charset=utf-8" if path.endswith("/notify") else "application/json"
    h = {"Content-Type": ctype, "Accept": "application/json", "X-EvenHub-Plugin-Version": "0.3.0", **(headers or {})}
    status, hdrs, data = request("POST", path, raw=raw if raw is not None else json.dumps(body or {}), headers=h)
    return status, hdrs, (json.loads(data) if data[:1] in (b"{", b"[") else data)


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

    # ---- home: the week, what waits on you first, the review lists, Today (the assistant's queue is read behind the
    # first one: its count shows once it is in)
    home = eventually(lambda: (lambda h: h if any(i["label"].startswith("Start an assistant (") for i in h["items"])
                               else None)(screen("home")), "the home screen with the queue's count")
    assert home["title"].startswith("NUauto | ") and "wk" in home["title"] and home["poll"] > 0
    labels = [i["label"] for i in home["items"]]
    assert labels[0].startswith("Waiting on you (") and home["items"][0]["go"] == "waiting", labels
    assert any(x.startswith("Review co-ops (") for x in labels) and labels[-2:] == ["Today", "Refresh"], labels
    assert home["attention"]["count"] >= 1 and "Acme Robotics" in home["attention"]["text"], home["attention"]
    assert screen("home")["version"] == home["version"]                       # (unchanged: the plugin draws nothing)
    assert screen("ping")["attention"] == home["attention"]
    today = screen("today")
    assert today["kind"] == "text" and "This week:" in today["text"] and today["actions"] == [{"label": "Back", "local": "back"}]
    # the newer app (protocol 3): the same screens, in the glasses' font: dots between facts, icons, a rule on cards
    home3 = screen("home", v=3)
    assert home3["title"].startswith("NUauto \u00b7 ") and " \u00b7 " in home3["title"][8:], home3["title"]
    assert home3["items"][0]["icon"] == "\u25c6" and home["items"][0]["icon"] == "\u25c6"   # (an old app ignores it)
    assert home3["version"] != home["version"]
    card3 = screen("review/nuworks", v=3)["cards"][0]
    assert glasses.RULE in card3["text"] and glasses.RULE not in screen("review/nuworks")["cards"][0]["text"]
    assert [a.get("icon") for a in card3["actions"]] == ["\u2605", "\u25cb", None, "\u24d8", None], card3["actions"]
    assert glasses.RULE in screen(f"job/{card3['id']}", v=3)["text"]
    for sid3 in ("today", "waiting", "run", "start"):
        screen(sid3, v=3)                                                        # (fits: in the font, within the bytes)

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

    # ---- Review's filters (an app from protocol 4): a Filter action on every card and at the end; its screen lists the
    # page's Insights chips with how many each shows; a tap sets one, back to the cards read again (reload); an older
    # app keeps every card
    d4 = screen("review/nuworks", v=4)
    pick = {"label": "Filter: all", "go": "filter/nuworks", "icon": "\u25bd"}
    assert d4["cards"][0]["actions"][-2:] == [pick, {"label": "Back to the list", "local": "close"}], d4["cards"][0]
    assert d4["actions"] == [pick, {"label": "Refresh", "act": {"do": "refresh"}}, {"label": "Back", "local": "back"}]
    assert "actions" not in screen("review/nuworks", v=3) and pick not in screen("review/nuworks", v=3)["cards"][0]["actions"]
    every = d4["total"]
    f = screen("filter/nuworks", v=4)
    assert f["title"] == f"Filter co-ops: all {every}" and f["kind"] == "menu" and f["items"], f
    assert all(i["icon"] == "\u25a1" and i["act"]["do"] == "filter" for i in f["items"]), f["items"]
    kind = f["items"][0]                                                        # (the kinds of work first, most first)
    name, n = re.fullmatch(r"(.+) \((\d+)\)", kind["label"]).groups()
    n = int(n)
    assert kind["act"] == {"do": "filter", "source": "nuworks", "only": [kind["act"]["only"][0]]}
    assert kind["act"]["only"][0].startswith("cat:") and 0 < n <= every
    r = act(kind["act"])
    assert r == {"toast": f"{n} of {every} co-ops: {name}", "back": True, "reload": True}, r
    d = screen("review/nuworks", v=4)
    assert d["title"] == f"Co-ops \u00b7 {name}: {n}" and d["total"] == n == len(d["cards"]), (d["title"], n)
    assert d["cards"][0]["actions"][-2]["label"] == f"Filter: {name}" and screen("review/nuworks")["total"] == every
    assert f"Review co-ops ({n} of {every})" in [i["label"] for i in screen("home", v=4)["items"]]
    f = screen("filter/nuworks", v=4)
    assert f["title"] == f"Filter co-ops: {n} of {every}"
    assert f["items"][:2] == [{"label": f"Show all {every}: no filters", "act": {"do": "filter", "source": "nuworks", "only": []}},
                              {"label": f"{name} ({n})", "icon": "\u25a3", "act": {"do": "filter", "source": "nuworks", "only": []}}]
    for i in f["items"][2:]:                       # (another kind of work takes its place; a place or a tag adds to it)
        keys = i["act"]["only"]
        assert i["icon"] == "\u25a1" and sum(k.startswith("cat:") for k in keys) == 1 and keys != kind["act"]["only"], i
        assert all(k.startswith("cat:") for k in keys) or kind["act"]["only"][0] in keys, i
    assert act({"do": "filter", "source": "nuworks", "only": ["cat:nope"]}, expect=409)["error"].startswith(
        "That filter is no longer offered")
    two = [i["act"]["only"][0] for i in screen("filter/nuworks", v=4)["items"][2:] if i["act"]["only"][0].startswith("cat:")]
    if two:
        assert act({"do": "filter", "source": "nuworks", "only": kind["act"]["only"] + two[:1]}, expect=409)
    assert act({"do": "filter", "source": "nope", "only": []}, expect=409)["error"] == "Unknown filter."
    assert act({"do": "filter", "source": "nuworks", "only": "cat:x"}, expect=409)["error"] == "Unknown filter."
    assert act({"do": "filter", "source": "nuworks", "only": []})["toast"] == f"All {every} co-ops: no filters"
    assert screen("review/nuworks", v=4)["total"] == every and screen("filter/nuworks", v=4)["title"].endswith(f"all {every}")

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
    assert "It needs a typed answer" in o1["text"] and "All fine? All OK, submit: read its list, then hold." in o1["text"]
    slot, skey = beacon.split("/")[1:]
    # All OK, submit: first on a session waiting for your answer; the words are the homelab's own (review.ALL_OK), never
    # text from the glasses. Since 2026-12-18 it is the go-ahead for its Submit too: its own screen (the list, whole),
    # then a hold, as Approve submit; a tap never sends it
    ok = o1["actions"][0]
    assert ok == {"label": "All OK, submit", "go": f"allok/{slot}/{skey}", "icon": "\u221a"}, ok
    ao = screen(ok["go"])
    assert ao["title"].startswith("All OK, submit?") and "submits without asking you again" in ao["text"], ao
    # what it typed with no answer behind it is on that screen too, so the hold covers it (2026-12-27)
    assert "Also typed, not from your answers or its guesses:" in ao["text"] and "- Year = 2029" in ao["text"], ao["text"]
    fp_ = ao["hold"]["act"].get("typed")
    assert fp_ and ao["hold"] == {"label": "all OK, submit", "act": {"do": "session", "op": "all_ok", "slot": int(slot),
                                                                     "key": skey, "typed": fp_}}
    assert ao["text"].rstrip().endswith("hold the ring 1 s, then let go.") and ao["actions"] == [{"label": "Back", "local": "back"}]
    assert "hold" in act(ao["hold"]["act"], expect=409)["error"]          # a tap's act (no hold): refused
    assert act({**ao["hold"]["act"], "held": True}) == {"toast": "The demo has no assistant to type into: on your homelab, "
                                                        "this types it in.", "back": False}   # (the demo's sessions have no terminal)
    assert "ended" in act({**ao["hold"]["act"], "held": True, "key": "0" * 16}, expect=409)["error"]
    assert screen(f"allok/{slot}/" + "0" * 16)["title"] == "Ended"
    o2 = screen(beacon, v=2)
    assert o2["talk"] == {"slot": int(slot), "key": skey}, o2
    assert o2["actions"][1] == {"label": "Answer by voice", "voice": o2["talk"]} and "hold the ring and talk" in o2["text"]
    assert o2["actions"][0]["label"] == "All OK, submit" and "All fine? All OK, submit: read its list, then hold." in o2["text"]
    assert "talk" not in screen(sid, v=2)                                       # (a Submit waits there: not now)
    assert not any(a["label"] == "All OK, submit" for a in screen(sid, v=3)["actions"])   # (nor All OK: it would withdraw
    sslot, skey2 = sid.split("/")[1:]                                                       # the Submit's question)
    assert "approve or decline it first" in act({"do": "session", "op": "all_ok", "slot": int(sslot), "key": skey2,
                                                 "held": True}, expect=409)["error"]
    assert "isn't waiting for your answer" in screen(f"allok/{sslot}/{skey2}")["text"]   # (its screen says so too)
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

    # ---- starting an assistant: the queue (its first read behind the home screen); every demo slot is busy
    assert any(i["label"].startswith("Start an assistant") and i["go"] == "start" for i in screen("home")["items"])
    start = screen("start")
    assert start["title"] == "Start an assistant | 0 of 3 free" and start["poll"] == glasses.START_POLL, start["title"]
    assert start["items"][0] == {"label": "All 3 assistants are working", "go": "waiting"}, start["items"]
    assert start["items"][-1]["label"].startswith("Not now: ") and start["items"][-1]["go"] == "start/why"
    why = screen("start/why")
    assert "WAITING" in why["text"] and why["actions"] == [{"label": "Back", "local": "back"}], why["text"]
    eventually(lambda: any(i["label"] == "Start an assistant (0 ready)" for i in screen("home")["items"]),
               "the home screen's count")
    queued = json.loads(request("GET", "/api/company", headers={"Cookie": f"nuauto_review={cookie}"})[2]).get("queue") or {}
    waiting_row = next(k for k, r in (queued.get("rows") or {}).items() if r.get("group") == "wait")
    row_screen = screen(f"start/{waiting_row}")
    assert "Now: " in row_screen["text"] and [a["label"] for a in row_screen["actions"]] == ["Back"], row_screen
    tab, row = waiting_row.split("-")
    assert act({"do": "start", "tab": tab, "row": int(row)}, expect=409)["error"].startswith("Not started: ")
    running_row = next(k for k, r in queued["rows"].items() if r.get("group") == "running")
    assert [a["label"] for a in screen(f"start/{running_row}")["actions"]] == ["Waiting on you", "Back"]
    laptop_row = next(k for k, r in queued["rows"].items() if r.get("group") == "laptop")   # (the demo has one)
    assert "DO IT ON THE LAPTOP" not in why["text"] and "Helix Semiconductor" not in why["text"], why["text"]
    assert screen(f"start/{laptop_row}")["title"] == "Ended"                    # (the laptop's: never on the glasses)
    assert act({"do": "start", "tab": "nope", "row": 3}, expect=409)["error"] == "Unknown row."
    assert screen("start/other-99999")["title"] == "Ended"                      # (not in the queue)
    assert request("GET", "/api/glasses/screen?id=start/x-1", headers=bearer(KEY))[0] == 404

    # ---- the Dashboard widget: the Even app asks with the widget's own token (never the key): read-only text
    status, headers, w = widget_post("/api/glasses/widget", {})
    assert status == 200 and w["main"] == "Not linked" and "Open NUauto" in w["list"], w
    assert widget_post("/api/glasses/widget", {"token": KEY})[2]["main"] == "Not linked"       # (the key is no token)
    token = act({"do": "widget"})["token"]
    assert token == act({"do": "widget"})["token"] and token != KEY and len(token) >= 40      # (the same each time)
    assert request("POST", "/api/glasses/act", {"do": "widget"}, headers={"Cookie": f"nuauto_review={cookie}"})[0] == 403
    status, headers, w = widget_post("/api/glasses/widget", {"token": token})
    assert status == 200 and headers["cache-control"] == "no-store", (status, headers)
    manifest = json.load(open(os.path.join(ROOT, "glasses", "widget", "manifest.json")))
    assert sorted(w) == sorted(manifest["data"]["responseMap"]) == sorted(manifest["bindings"]), w  # (every box filled)
    # (in the glasses' font, as the app's screens: a line under the top line, symbols, dots; each line within its box)
    assert w["head"].startswith("NUauto \u00b7 ") and w["head"].split("\n")[1] == glasses.WIDGET_RULE, w
    assert w["main"] == "\u25c6 3 wait on you" and w["list"].split("\n")[0] == "\u2022 Acme Robotics: approve submit?", w
    assert w["foot"].startswith("Week ") and " \u00b7 Total " in w["foot"] and w["side"].startswith("To review:"), w
    for k, v in w.items():
        assert drawn(v) and size(v) <= glasses.WIDGET_MAX, (k, v)
        assert all(glasses.px(x) <= (glasses.SIDE_PX if k == "side" else glasses.WIDGET_PX) for x in v.split("\n")), (k, v)
    layout = json.load(open(os.path.join(ROOT, "glasses", "widget", "layout.json")))
    for view, (width, height) in (("card", (352, 288)), ("expanded", (576, 288))):
        boxes = layout[view]["textObject"]
        names = {t["containerName"] for t in boxes}
        assert names <= set(manifest["bindings"]) and len(names) == layout[view]["containerTotalNum"] <= 8, names
        for b in boxes:  # (Even's own margins: no text in the card's corners; whole lines of 28 px; Even's 32 bytes)
            x, y, bw, bh = b["xPosition"], b["yPosition"], b["width"], b["height"]
            assert 16 <= x and x + bw <= width - 16 and 16 <= y and y + bh <= height - 16 and bh % 28 == 0, (view, b)
            assert bw >= (glasses.SIDE_PX if b["containerName"] == "side" else glasses.WIDGET_PX) and \
                size(b["content"]) <= 32, (view, b)
            assert not any(o is not b and x < o["xPosition"] + o["width"] and o["xPosition"] < x + bw and
                           y < o["yPosition"] + o["height"] and o["yPosition"] < y + bh for o in boxes), (view, b)
    sample = json.load(open(os.path.join(ROOT, "glasses", "widget", "fixture.json")))["response"]
    assert sorted(sample) == sorted(w) and all(drawn(v) and size(v) <= glasses.WIDGET_MAX for v in sample.values())
    assert widget_post("/api/glasses/widget", raw="token=x", headers={"Content-Type": "text/plain"})[0] == 403
    assert widget_post("/api/glasses/widget", raw="[1]")[0] == 400
    assert widget_post("/api/glasses/widget", raw="x" * 40_000)[0] == 403
    assert widget_post("/api/glasses/widget", {"token": token}, headers={"Host": f"evil:{PORT}"})[0] == 403
    assert widget_post("/api/glasses/widget", {"token": token}, headers={"Host": "glasses.example.ts.net"})[0] == 403

    # ---- through Tailscale HTTPS: `tailscale serve` proxies only to 127.0.0.1 and keeps the Host it took (this
    # machine's Tailscale name). There, the glasses' routes only; on the page's own address, that name opens them only
    ts = {"Host": TS_NAME}
    assert request("GET", "/api/glasses/screen?id=home", headers={**bearer(KEY), **ts}, port=TS_PORT)[0] == 200
    assert request("POST", "/api/glasses/widget", raw=json.dumps({"token": token}), port=TS_PORT,
                   headers={**ts, "Content-Type": "application/json"})[0] == 200
    assert request("GET", "/api/glasses/screen?id=home", headers={**bearer(KEY), "Host": f"{TS_NAME}:443"},
                   port=TS_PORT)[0] == 200
    for method, path in (("GET", "/"), ("GET", "/api/state"), ("GET", "/static/app.js"), ("POST", "/api/action"),
                         ("POST", "/pair"), ("OPTIONS", "/api/state")):
        assert request(method, path, headers={**ts, "Cookie": f"nuauto_review={cookie}", "Origin": f"https://{TS_NAME}"},
                       raw="{}", port=TS_PORT)[0] == 404, (method, path)
    assert request("GET", "/api/glasses/screen?id=home", headers={**bearer(KEY), "Host": "evil.example"},
                   port=TS_PORT)[0] == 403
    assert request("GET", "/api/glasses/screen?id=home", headers={**bearer(KEY), "Host": f"127.0.0.1:{TS_PORT}"},
                   port=TS_PORT)[0] == 403
    assert request("GET", "/api/glasses/screen?id=home", headers={**bearer(KEY), **ts})[0] == 200
    assert request("GET", "/api/state", headers={"Cookie": f"nuauto_review={cookie}", **ts})[0] == 403
    assert request("GET", "/api/glasses/screen?id=home", headers={**bearer(KEY), "Host": f"{TS_NAME}:8443"})[0] == 403

    # ---- notifications: Even's poll asks with its recipient id alone, so only one a widget request brought counts
    RID = "rid-0123456789-test"
    assert widget_post("/api/glasses/notify", {"receivedIds": []})[2] == {"notification": None}
    assert widget_post("/api/glasses/notify", {"receivedIds": []},
                       headers={"X-EvenHub-Recipient-Id": RID})[2] == {"notification": None}           # (not linked)
    widget_post("/api/glasses/widget", {"token": "x" * 43}, headers={"X-EvenHub-Recipient-Id": RID})  # (no device's)
    assert widget_post("/api/glasses/notify", {"receivedIds": []},
                       headers={"X-EvenHub-Recipient-Id": RID})[2] == {"notification": None}
    widget_post("/api/glasses/widget", {"token": token}, headers={"X-EvenHub-Recipient-Id": RID})   # links it

    def notified(got):
        status, headers, n = widget_post("/api/glasses/notify", {"receivedIds": got}, headers={"X-EvenHub-Recipient-Id": RID})
        assert status == 200 and headers["cache-control"] == "no-store", (status, headers)
        return n["notification"]
    first = notified([])
    assert first["available"] is True and first["title"] == "Acme Robotics" and "Ready to submit" in first["description"]
    assert plain(first["description"]) and len(first["id"]) <= 256 and notified([])["id"] == first["id"]  # (the head stays)
    second = notified([first["id"]])
    assert second["id"] != first["id"] and second["title"] in ("Beacon Systems", "Cobalt Labs"), second
    third = notified([second["id"]])                                              # (taken ones are kept: not again)
    assert third["id"] not in (first["id"], second["id"]) and {second["title"], third["title"]} == {"Beacon Systems",
                                                                                                    "Cobalt Labs"}
    assert notified([third["id"]]) is None and notified([]) is None
    assert widget_post("/api/glasses/notify", {"receivedIds": "x"},
                       headers={"X-EvenHub-Recipient-Id": RID})[2] == {"notification": None}  # (odd bodies: no harm)
    assert widget_post("/api/glasses/notify", raw="x", headers={"X-EvenHub-Recipient-Id": RID,
                                                                "Content-Type": "text/plain"})[0] == 403
    RID2 = "rid-earlier-test-build"  # (Even's earlier test builds sent X-EvenHub-Device-SN)
    widget_post("/api/glasses/widget", {"token": token}, headers={"X-EvenHub-Device-SN": RID2})
    assert widget_post("/api/glasses/notify", {"receivedIds": []},
                       headers={"X-EvenHub-Device-SN": RID2})[2]["notification"]["title"] == "Acme Robotics"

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

    # ---- unpaired (the page's Settings > Paired devices): its widget token and recipient id are good for nothing
    gid = next(d["id"] for d in devs if d.get("kind") == "glasses")
    assert request("POST", "/api/action", {"kind": "unpair", "args": {"id": gid}},
                   headers={"Cookie": f"nuauto_review={cookie}", "Origin": ORIGIN})[0] == 200
    assert widget_post("/api/glasses/widget", {"token": token})[2]["main"] == "Not linked"
    assert widget_post("/api/glasses/notify", {"receivedIds": []},
                       headers={"X-EvenHub-Recipient-Id": RID})[2] == {"notification": None}
    assert request("GET", "/api/glasses/screen?id=home", headers=bearer(KEY))[0] == 403
finally:
    srv.terminate()
    srv.wait(timeout=30)

# ---- in process: Start's taps when a slot is free (the demo's three sessions fill every slot), through the page's own
# Start now (gui.remote_assist_start: its refusals come back as they are)
import types  # noqa: E402


class Refused(Exception):
    pass


calls = []
QUEUE = {"free": 1, "groups": [{"key": "ready", "title": "Ready: start it yourself", "what": ""},
                               {"key": "wait", "title": "Waiting", "what": "a slot, its job site or the weekly cap"}],
         "rows": {"other-4": {"group": "ready", "text": "ready to start", "start": True, "order": 0,
                              "company": "Acme Robotics", "title": "Embedded Software Intern"},
                  "jobs-7": {"group": "wait", "text": "its job site has a session", "start": False, "order": 1,
                             "company": "Willow Devices", "title": "Firmware Co-op"}}}
fake = types.SimpleNamespace(REMOTE=True, Refused=Refused, NotFound=LookupError, queue_info=lambda **_: QUEUE,
                             _queue={"data": QUEUE, "at": time.time(), "busy": False}, now=time.time,
                             assistants=lambda: {"slots": 3, "sessions": []},
                             remote_assist_start=lambda args: calls.append(args) or {"started": True})
real_gui, real_assist, real_coops = glasses._gui, glasses.config.REMOTE_ASSIST, glasses.config.coop_updates
glasses._gui, glasses.config.REMOTE_ASSIST = (lambda: fake), True
try:
    lst = glasses.start_list()
    assert lst["title"] == "Start an assistant | 1 of 3 free", lst["title"]
    assert lst["items"] == [{"label": "Acme Robotics: Embedded Software Intern", "go": "start/other-4"},
                            {"label": "Not now: 1 (why)", "go": "start/why"}], lst["items"]
    row = glasses.start_row("other-4")
    go = row["actions"][0]
    assert go == {"label": "Start it now", "act": {"do": "start", "tab": "other", "row": 4},
                  "confirm": "Start an assistant on Acme Robotics now?"}, go
    assert "Nothing is submitted without your OK" in row["text"] and "Other jobs tab, row 4" in row["text"]
    assert glasses.start_act(go["act"]) == {"toast": "Started Acme Robotics: it shows up in a few seconds", "back": True}
    assert calls == [{"tab": "other", "row": 4}], calls

    def refuse(args):
        raise Refused("Not started: its job site has a session (one per site at a time).")
    fake.remote_assist_start = refuse
    try:
        glasses.start_act(go["act"])
        raise AssertionError("a refused start went through")
    except Refused as e:
        assert str(e).startswith("Not started: its job site"), e
    assert glasses.start_row("jobs-7")["actions"] == [{"label": "Back", "local": "back"}]
    assert "its job site has a session" in glasses.start_why()["text"]
    assert glasses.queue_soon() is QUEUE and glasses.queue_soon(read=False) is QUEUE      # (fresh: nothing read)
    fake._queue["at"] = time.time() - glasses.WIDGET_QUEUE_S - 1
    assert glasses.queue_soon(glasses.WIDGET_QUEUE_S, read=False) is None                    # (the widget: too old)

    # what the glasses show (glasses.offered): never the laptop's rows; no NUworks (co-op) rows while co-op updates are off
    QUEUE["rows"].update({
        "jobs-3": {"group": "ready", "text": "company site still owed: start it yourself", "start": True, "order": 2,
                   "company": "Ridge Analytics", "title": "Data Co-op"},
        "other-9": {"group": "laptop", "text": "a SmartRecruiters job (captchas)", "start": False, "order": 3,
                    "company": "Helix Semiconductor", "title": "Chip Design Intern"}})
    QUEUE["groups"].append({"key": "laptop", "title": "Do it on the laptop", "what": "the homelab's browser was refused"})
    fake._queue["at"] = time.time()
    glasses.config.coop_updates = lambda: True
    assert [i["go"] for i in glasses.start_list()["items"]] == ["start/other-4", "start/jobs-3", "start/why"]
    assert "Helix" not in glasses.start_why()["text"] and glasses.start_row("other-9")["title"] == "Ended"
    assert glasses.ready_count(QUEUE) == 2 and glasses.ready_count(None) is None
    glasses.config.coop_updates = lambda: False
    assert glasses.start_list()["items"] == [{"label": "Acme Robotics: Embedded Software Intern", "go": "start/other-4"}]
    assert glasses.ready_count(QUEUE) == 1 and glasses.start_row("jobs-3")["title"] == "Ended"
    assert glasses.start_why()["text"] == "Every row can start now.", glasses.start_why()["text"]
    QUEUE["rows"] = {k: r for k, r in QUEUE["rows"].items() if k != "other-4"}
    empty = glasses.start_list()
    assert empty["kind"] == "text" and empty["text"].endswith("(Co-op updates are off: NUworks rows aren't listed.)")
    glasses.config.REMOTE_ASSIST = False
    assert "is off" in glasses.start_list()["text"]
finally:
    glasses._gui, glasses.config.REMOTE_ASSIST, glasses.config.coop_updates = real_gui, real_assist, real_coops

# ---- Review's filters, in process: their counts, a kind of work in place of another, the ones that would show none
# left out (as on the page's Insights), the order; each pair of glasses its own; refusals
from nuauto import jobs as njobs  # noqa: E402

TODO = [{"id": "j1", "category": "software", "tag": None}, {"id": "j2", "category": "software", "tag": "AR/XR"},
        {"id": "j3", "category": "data_ml", "tag": None}, {"id": "j4", "category": "embedded", "tag": None},
        {"id": "j5", "category": "software"}]  # (j5: no tag worked out: looked for in its posting)
DETAILS = {"j1": {"location": "Boston, MA"}, "j2": {"location": "Remote"}, "j3": {"location": "Cambridge, MA, USA"},
           "j4": {"location": "Austin, TX"},
           "j5": {"location": "Seattle, WA", "title": "XR Intern", "description": "Apps for smart glasses",
                  "qualifications": "", "skills": []}}
device = types.SimpleNamespace(device={"id": "g1"})
fake = types.SimpleNamespace(REMOTE=True, Refused=Refused, NotFound=LookupError, REQUEST=device, job=lambda i: {},
                             review=lambda mode, source, quick: {"jobs": [dict(j) for j in TODO], "total": len(TODO)},
                             review_lists=lambda mode, source, quick: ((TODO, [], DETAILS, 1.0), False),
                             waiting_sessions=lambda: [], APP=types.SimpleNamespace(task=None))
saved = njobs.CATEGORIES, njobs.PREFS["categories"], njobs.PREFS["tags"], njobs.TAGS
glasses._gui = lambda: fake
try:
    njobs.CATEGORIES = ["software", "data_ml", "embedded"]
    njobs.PREFS["categories"] = [{"key": "software", "label": "Software"}, {"key": "data_ml", "label": "Data / ML"},
                                 {"key": "embedded", "label": "Embedded"}]
    njobs.PREFS["tags"] = [{"name": "AR/XR", "bonus": 5, "phrases": ["smart glasses"]}]
    njobs.TAGS = [("AR/XR", re.compile(r"\bsmart glasses\b", re.I))]
    glasses._facets.clear()
    assert glasses.facet_keys("nuworks") == ["ma", "remote", "cat:software", "cat:data_ml", "cat:embedded", "cat:other",
                                             "tag:AR/XR", "featured"] and "featured" not in glasses.facet_keys("intern")
    fx = glasses.job_facets("intern")
    assert fx["j1"] == {"ma", "cat:software"} and fx["j2"] == {"remote", "cat:software", "tag:AR/XR"}, fx
    assert fx["j5"] == {"cat:software", "tag:AR/XR"} and fx["j4"] == {"cat:embedded"}, fx

    def menu(sid):
        s = glasses.screen(sid, {"v": "4"})
        return s["title"], [(i["label"], i.get("icon"), i["act"]["only"]) for i in s["items"]]
    assert menu("filter/intern") == ("Filter internships: all 5", [
        ("Software (3)", "\u25a1", ["cat:software"]), ("Data / ML (1)", "\u25a1", ["cat:data_ml"]),
        ("Embedded (1)", "\u25a1", ["cat:embedded"]), ("Massachusetts (2)", "\u25a1", ["ma"]),
        ("Remote (1)", "\u25a1", ["remote"]), ("AR/XR (2)", "\u25a1", ["tag:AR/XR"])])   # (no Other: it shows none)
    assert glasses.filter_act({"do": "filter", "source": "intern", "only": ["cat:software"]}) == {
        "toast": "3 of 5 internships: Software", "back": True, "reload": True}
    d = glasses.screen("review/intern", {"v": "4"})
    assert [c["id"] for c in d["cards"]] == ["j1", "j2", "j5"] and d["title"] == "Internships \u00b7 Software: 3", d
    assert d["cards"][0]["actions"][-2] == {"label": "Filter: Software", "go": "filter/intern", "icon": "\u25bd"}
    assert len(glasses.screen("review/intern", {"v": "3"})["cards"]) == 5                   # (an older app: every card)
    assert glasses.review_line("intern", 5) == "Review internships (3 of 5)"
    assert menu("filter/intern") == ("Filter internships: 3 of 5", [
        ("Show all 5: no filters", None, []), ("Software (3)", "\u25a3", []),
        ("Data / ML (1)", "\u25a1", ["cat:data_ml"]), ("Embedded (1)", "\u25a1", ["cat:embedded"]),
        ("Massachusetts (1)", "\u25a1", ["ma", "cat:software"]), ("Remote (1)", "\u25a1", ["remote", "cat:software"]),
        ("AR/XR (2)", "\u25a1", ["cat:software", "tag:AR/XR"])])
    device.device = {"id": "g2"}                                                # (other glasses: their own filters)
    assert glasses.filters("intern") == [] and glasses.review_line("intern", 5) == "Review internships (5)"
    device.device = {"id": "g1"}
    glasses.filter_act({"do": "filter", "source": "intern", "only": ["ma", "cat:software"]})
    assert [c["id"] for c in glasses.screen("review/intern", {"v": "4"})["cards"]] == ["j1"]
    assert menu("filter/intern")[1][3:] == [("Data / ML (1)", "\u25a1", ["ma", "cat:data_ml"])]  # (the rest show none)
    glasses.filter_act({"do": "filter", "source": "intern", "only": ["ma", "cat:embedded"]})
    empty = glasses.screen("review/intern", {"v": "4"})
    assert empty["cards"] == [] and empty["empty"] == \
        "No internships to review match Massachusetts, Embedded (5 without filters).", empty
    assert empty["actions"][0]["label"] == "Filter: Massachusetts, Embedded"
    for bad in ({"source": "intern", "only": ["cat:software", "cat:data_ml"]}, {"source": "intern", "only": ["featured"]},
                {"source": "intern", "only": "ma"}, {"source": "x", "only": []}, {"source": "intern", "only": [3]}):
        try:
            glasses.filter_act({"do": "filter", **bad})
            raise AssertionError(f"taken: {bad}")
        except Refused:
            pass
    assert glasses.filter_act({"do": "filter", "source": "intern", "only": []})["toast"] == "All 5 internships: no filters"
    assert glasses.filters("intern") == [] and menu("filter/intern")[0] == "Filter internships: all 5"

    # the top line and the widget's numbers: no co-op limits while co-op updates are off (the internships' instead)
    st = {"coop_updates": True, "week": {"applied": 4, "max": 20, "total": 30, "max_total": 99},
          "internships": {"on": True, "rows": True, "sent": 14, "week": 2, "approved": 3}}
    assert glasses.week_title(st) == "NUauto | 4/20 wk | 30/99"
    assert glasses.widget_numbers(st) == (["Week 4/20 | Total 30/99"], ["Week 4/20", "Total 30/99"])
    st["coop_updates"] = False
    assert glasses.week_title(st) == "NUauto | 2 this wk | 14 sent"
    assert glasses.widget_numbers(st) == (["Sent: 2 this week | 14 in all", "Approved, to apply: 3"],
                                          ["2 sent this week", "14 sent in all", "Approved: 3"])
    st["internships"]["rows"] = False                               # (the Other jobs tab not read yet: no zeros)
    assert glasses.week_title(st) == "NUauto" and glasses.widget_numbers(st) == ([], [])

    # the whole widget, co-op updates off, nothing waiting: what is left to review, the assistants, the internships
    st["internships"]["rows"] = True
    fake.APP = types.SimpleNamespace(task=None, refresh_soon=lambda s: None)
    fake.state = lambda: {**st, "counts": {"review": 7}, "internships": {**st["internships"], "review": 1012}}
    fake.assistants = lambda: {"slots": 3, "sessions": [{}]}
    real_review = glasses._review
    glasses._review = lambda: types.SimpleNamespace(widget_device=lambda t: {"hash": "h", "recipients": []},
                                                    note_recipient=lambda *a: None)
    try:
        w = glasses.widget({"token": "t"})
    finally:
        glasses._review = real_review
    assert w["main"] == "\u221a Nothing waits on you" and w["list"].split("\n") == [
        "\u2022 1012 internships to review", "\u2022 1 assistant working"], w
    assert w["foot"] == "Sent: 2 this week \u00b7 14 in all\nApproved, to apply: 3", w["foot"]
    assert w["side"].split("\n") == ["1012 to review", glasses.SIDE_RULE, "Assistants: 1 of 3", glasses.SIDE_RULE,
                                     "2 sent this week", "14 sent in all", "Approved: 3"], w["side"]
    assert not re.search(r"Week|Total|/20|/99|co-ops", json.dumps(w)), w
finally:
    glasses._gui = real_gui
    njobs.CATEGORIES, njobs.PREFS["categories"], njobs.PREFS["tags"], njobs.TAGS = saved
    glasses._facets.clear()

# ---- the Host through Tailscale HTTPS (`tailscale serve`): this machine's own Tailscale name, port 443 or none
assert glasses.host_ok("nuauto.tail1234.ts.net", "nuauto.tail1234.ts.net")
assert glasses.host_ok("NUAUTO.tail1234.ts.net:443", "nuauto.tail1234.ts.net")
assert not glasses.host_ok("nuauto.tail1234.ts.net:8443", "nuauto.tail1234.ts.net")
assert not glasses.host_ok("evil.example", "nuauto.tail1234.ts.net") and not glasses.host_ok("x.ts.net", None)

# ---- `glasses build`: the homelab through HTTPS only when it answers there as NUauto's page (else no widget, and why)
real_local = dict(glasses.config.LOCAL)
try:
    glasses.config.LOCAL["glasses_https"] = "https://127.0.0.1:9"  # (nothing listens there)
    base, why = glasses.homelab_https("http://100.64.0.1:8766")
    assert base is None and "does not answer as NUauto's page" in why, why
    glasses.config.LOCAL["glasses_https"] = "http://homelab.example"
    try:
        glasses.homelab_https("http://100.64.0.1:8766")
        raise AssertionError("an http address taken for HTTPS")
    except SystemExit as e:
        assert "glasses_https" in str(e), e
finally:
    glasses.config.LOCAL.clear()
    glasses.config.LOCAL.update(real_local)

print("All glasses checks passed.")
