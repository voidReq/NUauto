"""Start for the assistant (2026-12-18, my request: "a start button, like with co-ops, where it just applies to n jobs
automatically, queueing the next after I approve"): the internships tab's Start runs the assistant on the next N rows of
its Ready to apply list, in the order the list shows, by itself.

One Start at a time per machine (local/assist_batch.json, so it outlives a restart of the app or nuauto-web). It keeps
the assistant slots full (assist.slots(): up to 3 sessions at once, my call: "Fill my slots"); each time a session ends
(you answered it, dropped it, left it for the laptop), the next row starts, until N have started or none is left. Each
session is the same as one started by its row's Apply: nothing is submitted without your review.

Which rows: the queue's own rules (remote.plan, as if it started them by itself, so the start-once rule applies: a row
that had a session already, a Submit approved with no outcome given, a free-response tag: left out), one session per
job site, never a row or site the other machine holds. On the homelab: its queue's inputs, and never the laptop's rows
(marked "do it on the laptop", SmartRecruiters). On the laptop: those are its own to do; the homelab's sessions keep it
off their rows and sites. Where the sessions start: the homelab's tmux (remote.start), or this computer's terminal
windows (gui.open_terminal). The app's server drives it (gui.batch_tick, every few seconds); this module decides.
Pure apart from load / save / stop (tests/test_batch.py).
"""
import json
import os
import time

from nuauto import config

PATH = os.path.join(config.LOCAL_DIR, "assist_batch.json")
TABS = ("other",)      # the tabs Start runs on (the NUworks tab's Start is `nuauto apply`)
STARTING_FOR = 90      # seconds a row it started counts as running before its session shows (it takes a few s to take a slot)
KEEP_HOURS = 12        # a Start nothing happened in for this long ends by itself (an app opened the next day starts nothing)


def begin(tab, rows, n, by, now=None):
    """A new Start: rows [(row number, its sheet link)] in the order to go (the list as you see it), n how many to start
    (None: all of them)."""
    now = now or time.time()
    rows = [[int(r), str(u)] for r, u in rows]
    n = len(rows) if n is None else max(0, min(int(n), len(rows)))
    return {"tab": tab, "rows": rows, "total": n, "left": n, "started": [], "out": [], "by": by, "since": now, "touched": now}


def load():
    """The Start going on this machine, or None."""
    try:
        with open(PATH) as f:
            b = json.load(f)
    except (OSError, ValueError):
        return None
    return b if isinstance(b, dict) and b.get("tab") in TABS and isinstance(b.get("rows"), list) else None


def save(b):
    from nuauto import assist
    os.makedirs(config.LOCAL_DIR, mode=0o700, exist_ok=True)
    assist.write_private(PATH, b)


def stop():
    """End the Start: nothing more starts by itself (the sessions running go on)."""
    try:
        os.remove(PATH)
    except FileNotFoundError:
        pass


def expired(b, now=None):
    return (now or time.time()) - (b.get("touched") or b.get("since") or 0) > KEEP_HOURS * 3600


def started_keys(b):
    return {(x["row"], x["url"]) for x in b.get("started") or []}


def seen(b, running):
    """Marks the rows it started whose session shows now (each check): one that has shown and ended is no longer
    pending. True when one was marked (save it)."""
    held = {(s.get("tab"), s.get("row")) for s in running}
    new = [x for x in b.get("started") or [] if not x.get("seen") and (b["tab"], x["row"]) in held]
    for x in new:
        x["seen"] = True
    return bool(new)


def pending(b, running, now=None):
    """Rows it started whose session doesn't show yet (a few seconds after the start): each counts as a slot in use,
    until it shows (seen) or STARTING_FOR s pass (it never did: it stopped at once)."""
    now = now or time.time()
    held = {(s.get("tab"), s.get("row")) for s in running}
    return [x for x in b.get("started") or [] if not x.get("seen") and now - x.get("at", 0) < STARTING_FOR
            and (b["tab"], x["row"]) not in held]


# remote.plan's reasons a row waits (it may start later in this Start): a free slot, its job site. Any other reason
# takes it out of this Start, "a session is on it" too (started by hand, or by the other machine: once it ends, the row is
# Applied, or was left as it is on purpose)
def waits(why):
    return why == "waiting for a free slot" or why.startswith("another session is on ")


def pick(b, cands, running, claims, records, free, laptop=False):
    """(go, out): which of this Start's rows to start now (candidates from remote.candidates, in the Start's order, at
    most free and what is left of N), and [(row, why)] the rows it leaves out for good (gone from the list: no longer
    Approved, its posting closed; or one the queue's rules keep off). running: the sessions that hold rows and job
    sites (both machines'); claims: the laptop's, on the homelab; records: the homelab queue's records ({} on the
    laptop). laptop: this is the laptop (the rows marked "do it on the laptop" are its own to do)."""
    from nuauto import remote
    order = {(r, u): n for n, (r, u) in enumerate(b["rows"])}
    done = started_keys(b) | {(x["row"], x["url"]) for x in b.get("out") or []}
    by_key = {(c["row"], c["row_url"]): c for c in cands if c["tab"] == b["tab"]}
    out = [(r, "no longer ready to apply (not Approved, moved, or its posting closed)")
           for (r, u) in order if (r, u) not in done and (r, u) not in by_key]
    mine = []
    for k in sorted((k for k in by_key if k in order and k not in done), key=order.get):
        c = by_key[k]
        if c.get("free"):
            out.append((c["row"], "tagged free-response: it wants answers in your own words"))
            continue
        mine.append({**c, "laptop": False, "laptop_site": None} if laptop else c)
    room = max(0, min(free, b["left"]))
    go, rest = remote.plan(mine, running, claims, records, room, tabs={b["tab"]})
    out += [(c["row"], why) for c, why in rest if not waits(why)]
    return [c for c, _ in go], out


def note_started(b, c, now=None):
    now = now or time.time()
    b["started"].append({"row": c["row"], "url": c["row_url"], "company": c.get("company") or "", "at": now})
    b["left"] = max(0, b["left"] - 1)
    b["touched"] = now


def note_out(b, row, why):
    url = next((u for r, u in b["rows"] if r == row), "")
    if not any(x["row"] == row and x["url"] == url for x in b["out"]):
        b["out"].append({"row": row, "url": url, "why": why})


def finished(b):
    """Nothing more to start: N have started, or every row in it has started or is out."""
    done = started_keys(b) | {(x["row"], x["url"]) for x in b.get("out") or []}
    return b["left"] <= 0 or all((r, u) in done for r, u in b["rows"])


def view(b, running, now=None):
    """What the app shows of it: how many started of N, how many of its sessions run now, the last row left out and why."""
    if not b:
        return None
    held = {(s.get("tab"), s.get("row")) for s in running}
    mine = [x for x in b["started"] if (b["tab"], x["row"]) in held]
    last = b["out"][-1] if b.get("out") else None
    return {"tab": b["tab"], "total": b["total"], "started": len(b["started"]), "left": b["left"], "running": len(mine),
            "starting": len(pending(b, running, now)), "out": len(b.get("out") or []),
            "last_out": {"row": last["row"], "why": last["why"]} if last else None, "by": b.get("by") or "",
            "since": b.get("since")}
