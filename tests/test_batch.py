"""Offline checks for batch.py (the internships tab's Start: the assistant on the next N rows, into the free slots, the
next as each ends) and its driver in gui.py (batch_tick, batch_begin, batch_end), and the queue's view read again when a
session takes or lets go of a slot (gui.queue_info). Run: python tests/test_batch.py

No sheet, no tmux, no terminal window: the starts, the rows and the sessions are stand-ins. State is a temp folder.
"""
import os
import sys
import tempfile
import time

STATE = tempfile.mkdtemp(prefix="nuauto-test-batch-")
os.environ["NUAUTO_STATE_DIR"] = STATE

from nuauto import config  # noqa: E402

assert config.LOCAL_DIR == os.path.join(STATE, "local") and not config.DEMO
os.makedirs(config.LOCAL_DIR, mode=0o700, exist_ok=True)

from nuauto import assist, batch, gui, remote, sheet  # noqa: E402


def row(n, url, status="Approved", notes="", company=None):
    return sheet.Row(n, url, company or f"Co{n}", "Intern", status, notes, "")


def cands(rows):
    return remote.candidates([], rows)


URLS = {n: f"https://job-boards.greenhouse.io/co{n}/jobs/{n}" for n in range(1, 10)}
ROWS = [row(n, URLS[n]) for n in range(1, 7)]

# ---- begin: the order given, N (None: all; more than there are: all)
b = batch.begin("other", [(n, URLS[n]) for n in (3, 1, 2)], 2, "phone", now=100)
assert b["rows"] == [[3, URLS[3]], [1, URLS[1]], [2, URLS[2]]] and b["total"] == b["left"] == 2 and b["started"] == []
assert batch.begin("other", [(1, URLS[1])], None, "x")["total"] == 1
assert batch.begin("other", [(1, URLS[1]), (2, URLS[2])], 9, "x")["total"] == 2

# ---- pick: the Start's order, at most the free slots and what is left
go, out = batch.pick(b, cands(ROWS), [], [], {}, 3)
assert [c["row"] for c in go] == [3, 1] and out == [], (go, out)  # 2 left: not 3
go, out = batch.pick(b, cands(ROWS), [], [], {}, 1)
assert [c["row"] for c in go] == [3]

# a row gone from the list (no longer Approved, its posting closed, moved: another link) is out for good
b2 = batch.begin("other", [(n, URLS[n]) for n in (1, 2, 3)], None, "x")
rows = [row(1, URLS[1], status="Applied"), row(2, "https://elsewhere.example/job"), row(3, URLS[3])]
go, out = batch.pick(b2, cands(rows), [], [], {}, 3)
assert [c["row"] for c in go] == [3] and sorted(r for r, _ in out) == [1, 2], (go, out)

# free-response tagged: out (it wants answers in your own words)
b3 = batch.begin("other", [(1, URLS[1]), (2, URLS[2])], None, "x")
rows = [row(1, URLS[1], notes="x; " + assist.FREE_MARK), row(2, URLS[2])]
go, out = batch.pick(b3, cands(rows), [], [], {}, 3)
assert [c["row"] for c in go] == [2] and [r for r, _ in out] == [1] and "free-response" in out[0][1]

# the queue's start-once rule: a row that had a session (the homelab's records) is out; a busy job site waits
b4 = batch.begin("other", [(n, URLS[n]) for n in (1, 2, 3)], None, "x")
records = {"other-1": {"url": URLS[1], "auto": False, "approved": False, "answer": "n"}}
running = [{"tab": "other", "row": 9, "host": assist.site_key(URLS[2])}]
go, out = batch.pick(b4, cands(ROWS[:3]), running, [], records, 3)
assert [c["row"] for c in go] == [3] and [r for r, _ in out] == [1], (go, out)  # 2 waits for its site
assert batch.waits(remote.plan([cands(ROWS)[1]], running, [], {}, 3, tabs={"other"})[1][0][1])

# a row a session is on already (started by hand, or on the other machine): out, never started again after it
b5 = batch.begin("other", [(1, URLS[1]), (2, URLS[2])], None, "x")
go, out = batch.pick(b5, cands(ROWS[:2]), [{"tab": "other", "row": 1, "host": "elsewhere"}], [], {}, 3)
assert [c["row"] for c in go] == [2] and [r for r, _ in out] == [1]

# "do it on the laptop": out on the homelab, the laptop's own on the laptop
lap = [row(1, URLS[1], notes=assist.LAPTOP_MARK)]
b6 = batch.begin("other", [(1, URLS[1])], None, "x")
assert batch.pick(b6, cands(lap), [], [], {}, 3)[0] == []
assert [c["row"] for c in batch.pick(b6, cands(lap), [], [], {}, 3, laptop=True)[0]] == [1]
sr = "https://jobs.smartrecruiters.com/Acme/123"
b7 = batch.begin("other", [(1, sr)], None, "x")
assert batch.pick(b7, cands([row(1, sr)]), [], [], {}, 3)[0] == []
assert len(batch.pick(b7, cands([row(1, sr)]), [], [], {}, 3, laptop=True)[0]) == 1

# rows it started (or took out) are never picked again; finished once N started or nothing is left
b8 = batch.begin("other", [(n, URLS[n]) for n in (1, 2, 3)], 2, "x")
c1 = cands(ROWS)[0]
batch.note_started(b8, c1, now=1000)
assert b8["left"] == 1 and not batch.finished(b8)
go, _ = batch.pick(b8, cands(ROWS), [], [], {}, 3)
assert [c["row"] for c in go] == [2]
batch.note_out(b8, 2, "x")
batch.note_out(b8, 2, "x")
assert len(b8["out"]) == 1
assert [c["row"] for c in batch.pick(b8, cands(ROWS), [], [], {}, 3)[0]] == [3]
batch.note_started(b8, cands(ROWS)[2], now=1001)
assert batch.finished(b8)  # N = 2 started
b9 = batch.begin("other", [(1, URLS[1])], 5, "x")
batch.note_out(b9, 1, "gone")
assert batch.finished(b9)  # every row started or out

# pending: started rows whose session doesn't show yet count as slots in use, for STARTING_FOR s
b10 = batch.begin("other", [(1, URLS[1]), (2, URLS[2])], None, "x")
batch.note_started(b10, cands(ROWS)[0], now=1000)
assert len(batch.pending(b10, [], now=1010)) == 1
assert batch.pending(b10, [{"tab": "other", "row": 1}], now=1010) == []  # it shows: a session, no longer pending
assert batch.seen(b10, [{"tab": "other", "row": 1}]) and not batch.seen(b10, [{"tab": "other", "row": 1}])
assert batch.pending(b10, [], now=1011) == []  # it showed, then ended: not pending again
assert batch.pending(b10, [], now=1000 + batch.STARTING_FOR + 1) == []   # it never showed: the slot is free again
b10["started"][0].pop("seen")
v = batch.view(b10, [{"tab": "other", "row": 1}], now=1010)
assert v["started"] == 1 and v["total"] == 2 and v["running"] == 1 and v["left"] == 1 and v["starting"] == 0
assert batch.view(None, []) is None
assert batch.expired({"touched": 0}) and not batch.expired({"touched": time.time()})

# load / save / stop
assert batch.load() is None
batch.save(b10)
assert batch.load()["rows"] == b10["rows"] and oct(os.stat(batch.PATH).st_mode & 0o777) == "0o600"
batch.stop()
assert batch.load() is None
batch.stop()  # (twice: fine)
with open(batch.PATH, "w") as f:
    f.write("not json")
assert batch.load() is None
batch.stop()

# ---- the driver (gui.batch_tick): the next rows into the free slots, the next as one ends, then done
SESSIONS = []
STARTED = []
assist.sessions = lambda: list(SESSIONS)
config.LOCAL = {**config.LOCAL, "assist_slots": 2}
SHEET = list(ROWS)
gui.batch_inputs = lambda local: (cands(SHEET), list(local), [], {}, False)
FAIL = {}


def start_one(c):
    if c["row"] in FAIL:
        return FAIL[c["row"]]
    STARTED.append(c["row"])
    return None


gui.batch_start_one = start_one
gui.REQUEST.device = {"name": "test phone"}
r = gui.batch_begin({"tab": "other", "rows": [[n, URLS[n]] for n in (4, 1, 2, 3)], "n": 3})
assert STARTED == [4, 1] and r["started"] == 2 and "1 more start" in r["message"], (STARTED, r)
assert batch.load()["by"] == "test phone"
try:
    gui.batch_begin({"tab": "other", "rows": [[5, URLS[5]]], "n": ""})
    raise AssertionError("a second Start while one goes")
except gui.Refused as e:
    assert "going already" in str(e)
# both slots in use (pending): nothing more, and no rows read
gui.batch_inputs, inputs = (lambda local: (_ for _ in ()).throw(AssertionError("read rows with no free slot"))), gui.batch_inputs
gui.batch_tick(force=True)
gui.batch_inputs = inputs
SESSIONS[:] = [{"tab": "other", "row": 4, "slot": 1}, {"tab": "other", "row": 1, "slot": 2}]  # they show
assert gui.batch_tick() and STARTED == [4, 1]
assert gui.batch_view()["running"] == 2
# one ends (Applied): the next starts at the next check
SESSIONS[:] = [{"tab": "other", "row": 1, "slot": 2}]
SHEET[3] = row(4, URLS[4], status="Applied")
gui.batch_tick()
assert STARTED == [4, 1, 2] and batch.load() is None, STARTED  # N = 3 started: the Start is over
assert gui.batch_view() is None

# a row that can't start (tmux refused) is out, and the next one is tried; Stop ends it
SESSIONS[:] = []
STARTED.clear()
SHEET[:] = [row(n, URLS[n]) for n in range(1, 7)]
FAIL[1] = "tmux: refused"
r = gui.batch_begin({"tab": "other", "rows": [[n, URLS[n]] for n in (1, 2, 3, 5)], "n": None})
assert STARTED == [2, 3] and batch.load()["out"][0]["why"] == "not started: tmux: refused"
r = gui.batch_end({})
assert batch.load() is None and "nothing more starts" in r["message"]
FAIL.clear()

# every slot in use: Start stays on, and the first starts when one ends
SESSIONS[:] = [{"tab": "other", "row": 8, "slot": 1}, {"tab": "other", "row": 9, "slot": 2}]
STARTED.clear()
r = gui.batch_begin({"tab": "other", "rows": [[n, URLS[n]] for n in (1, 2)], "n": None})
assert r["started"] == 0 and "Start is waiting" in r["message"] and batch.load() and STARTED == [], r
SESSIONS.pop()
gui.batch_tick()
assert STARTED == [1] and batch.load()["left"] == 1
gui.batch_end({})
SESSIONS.clear()

# nothing can start: it says why, and no Start is left going
STARTED.clear()
SHEET[:] = [row(1, URLS[1], status="Applied")]
r = gui.batch_begin({"tab": "other", "rows": [[1, URLS[1]]], "n": 1})
assert r["started"] == 0 and "no longer ready" in r["message"] and batch.load() is None and STARTED == []

# what it refuses
for bad in ({"tab": "nuworks", "rows": [[1, URLS[1]]]}, {"tab": "other", "rows": []}, {"tab": "other", "rows": [[1]]},
            {"tab": "other", "rows": [["x", URLS[1]]]}, {"tab": "other", "rows": [[1, URLS[1]]], "n": 0},
            {"tab": "other", "rows": [[1, URLS[1]]], "n": "two"}):
    try:
        gui.batch_begin(bad)
        raise AssertionError(bad)
    except gui.Refused:
        pass
assert batch.load() is None

# an old Start (nothing happened for KEEP_HOURS) ends by itself, starting nothing
old = batch.begin("other", [(1, URLS[1])], None, "x", now=time.time() - batch.KEEP_HOURS * 3600 - 5)
batch.save(old)
SHEET[:] = [row(1, URLS[1])]
assert gui.batch_tick(force=True) is None and batch.load() is None and STARTED == []

# ---- the queue's view is read again when a session takes or lets go of a slot (not 20 s later)
config.REMOTE_ASSIST = True
from nuauto import review  # noqa: E402

READS = []
review.queue_view = lambda: (READS.append(1), {"rows": {}, "n": len(READS)})[1]
gui._queue.update(at=0.0, data=None, held=None)
SESSIONS[:] = [{"tab": "other", "row": 4}]
assert gui.queue_info(wait=False)["n"] == 1   # the first is waited for
assert gui.queue_info(wait=False)["n"] == 1   # nothing changed: the same
SESSIONS[:] = []                               # it ended: read again now, and waited for
assert gui.queue_info(wait=False)["n"] == 2 and len(READS) == 2
gui._queue["at"] = time.time() - gui.QUEUE_FOR - 1  # only old: the last view at once, a new one read behind it
fast = review.queue_view
review.queue_view = lambda: (time.sleep(0.3), fast())[1]
assert gui.queue_info(wait=False)["n"] == 2
for _ in range(50):
    if len(READS) == 3 and not gui._queue["busy"]:
        break
    time.sleep(0.05)
assert gui.queue_info(wait=False)["n"] == 3
# the sheet can't be read when a session ended: the last view meanwhile (not an error), tried again in a few s
review.queue_view = lambda: (_ for _ in ()).throw(OSError("quota"))
SESSIONS[:] = [{"tab": "other", "row": 5}]
assert gui.queue_info(wait=False)["n"] == 3 and gui._queue["held"] == ("other-5",)
assert "error" in gui.queue_info(fresh=True)

print("test_batch: OK")
sys.exit(0)
