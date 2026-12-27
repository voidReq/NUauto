"""NUauto on Even Realities G2 smart glasses and the R1 ring (docs/GLASSES.md).

The glasses app (glasses/: an Even Hub plugin, run by the Even Realities phone app) is a thin renderer. Everything it
shows is built here on the homelab from the functions NUauto's page uses (gui.py), and every action it sends goes
through them too: the glasses follow NUauto's rules from one place, and most changes need no new upload of the plugin.
gui.py serves it in REMOTE mode (nuauto-web on the homelab, and the demo homelab page):

  GET  /api/glasses/screen?id=<screen>[&after=<job id>]   one screen (below; "ping": only the attention line)
  POST /api/glasses/act {"do": ...}                        one action -> {"toast", "undo", "done", "go", "back"}
  POST /api/glasses/pair {"code", "name"}                  a pairing code (make_code) -> {"key"}; the only route
                                                           without a key
  POST /api/glasses/voice?slot=&key=[&clip=][&rate=]       a clip from the glasses' microphone (raw 16-bit PCM) ->
                                                           {"go": "reply/..."}: what Whisper heard, to read and Send
                                                           (voice.py; docs/GLASSES.md, VOICE)
  POST /api/glasses/widget {"token"}                       the Dashboard widget's text (the Even app asks every
                                                           minute: its token, never the key; docs/GLASSES.md, WIDGET)
  POST /api/glasses/notify {"receivedIds"}                 Even's notification poll: what waits on you, one at a time
                                                           (X-EvenHub-Recipient-Id, linked by the widget's requests)

The glasses are another site (the Even app's page), so no cookie: they send their key as "Authorization: Bearer <key>",
a device of kind "glasses" (review.pair), good only on /api/glasses/* (a browser's cookie is not taken there). CORS is
answered for these routes only (gui.Handler.do_OPTIONS). The widget and notification requests come from the Even app
itself (not its page): a widget token (review.widget_token, read-only) and Even's recipient id instead of the key.
Through Tailscale HTTPS (`tailscale serve`), these routes also take this machine's Tailscale name as Host (host_ok).

A screen: {"id", "title", "kind": "menu" | "deck" | "text", "items" (menu), "cards" (deck: {"id", "title", "text",
"actions"}), "text" and "actions" (text), "hold" (text: an action taken by holding the ring for 1 s, never by a tap),
"read_to_end" (the text must be scrolled to its end before the hold works), "poll" (seconds between reads while shown;
0 = never), "attention" (what waits on you, for every screen's top line), "protocol", "version" (a hash: unchanged =
nothing to redraw). An item or action: {"label", "go": <screen id>} | {"label", "act": {...}, "confirm": "<question>"}
| {"label", "local": "next" | "back"} | {"label", "voice": <talk>} (start talking; a tap stops). "talk" (text: hold the
ring and talk, let go to stop): {"slot", "key"[, "clip": the answer it adds to]}; only to an app that reads screens with
v=VOICE_PROTOCOL or later (an older one shows "update app"). "icon" (an item): what its line starts with (else the app
picks one for what it does). Text is what the glasses' one font draws (GLYPHS: docs/GLASSES.md, THE FONT; anything else
it leaves blank) for an app that reads with v=UNICODE_PROTOCOL or later, plain ASCII for an older one (it counts
characters, not bytes), clipped to what the glasses take, in UTF-8 bytes (LIST_MAX items of ITEM_MAX, TEXT_LONG of
text, which the app shows a screen at a time: glasses/src/layout.ts pages).

  nuauto glasses pair [<name>]     a pairing code for the glasses app (the laptop asks the homelab for it over ssh)
  nuauto glasses build [--demo]    build and pack the glasses app (laptop): work/glasses/nuauto-<version>.ehpk
  nuauto glasses dev [--demo]      serve it for the Even app's Scan QR, over Tailscale (laptop); prints the QR
  nuauto glasses sim [--demo]      open it in Even's simulator (laptop)
  nuauto glasses voice setup|test  voice answers: Whisper on the homelab (voice.py)
--demo: against the demo homelab page on this computer (made-up data, nothing real), started for you. --voice (with
--demo): the demo writes what you say down for real (faster-whisper on this computer: voice setup --here).
"""
import contextvars
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from urllib.parse import urlencode, urlparse

from nuauto import config
from nuauto import voice

PROTOCOL = 4         # 2: voice answers (talk, voice items, reply screens); 3: text in the glasses' font, items' icons;
#                      4: Review's filters (an action's "reload", a deck's own actions)
UNICODE_PROTOCOL = 3  # the app's protocol from which it is sent more than ASCII (it counts bytes, and draws boxes)
VOICE_PROTOCOL = 2   # the app's own protocol (v= on its reads) from which it can talk
FILTER_PROTOCOL = 4  # ... from which Review offers filters (it reads the cards again after one)
LIST_MAX = 20        # items in a glasses list (the firmware's limit)
ITEM_MAX = 58        # bytes per list item (the firmware takes 63: the app puts an icon and a space before it)
TEXT_MAX = 990       # bytes of a review card's text: about three screens (the whole posting is its Details)
TEXT_LONG = 4000     # bytes of any other text: the app shows it a screen at a time (a text box takes 999 bytes)
TITLE_MAX = 52       # the top line (bytes; the app also cuts it to its box's width)
RULE = "\u2500" * 27  # a line across a card (540 px of the 554 a line takes: glasses/src/layout.ts WRAP_PX)
TOAST_MAX = 80
SHORT_TEXT = 300     # a text this short fits on one screen: nothing to scroll before a hold
DECK_BATCH = 25      # review cards per read (the plugin reads the next batch before the last ones)
CODE_TRIES = 10      # wrong pairing codes within CODE_WINDOW before every open glasses code is cancelled
CODE_WINDOW = 600
DEMO_PORT = 8767     # `glasses dev --demo`: the demo homelab page on this computer's Tailscale address
DEV_PORT = 5173      # `glasses dev`: the plugin's dev server (Vite), for the Even app's Scan QR
SIM_PORT = 9898      # `glasses sim`: the simulator's automation API (screenshots, input, console)
GLASSES_DIR = os.path.join(config.PROJECT_DIR, "glasses")  # the plugin's source (a source checkout only)
WIDGET_DIR = os.path.join(GLASSES_DIR, "widget")  # its Dashboard widget: layout, manifest (example addresses), fixture
HTTPS_TIMEOUT = 8    # `glasses build`: how long the homelab's page through Tailscale HTTPS may take to answer
CLIP_KEEP_S = 1800   # a written-down answer waits this long for its Send
VOICE_MAX_BODY = voice.MAX_SECONDS * 48000 * 2 + 4096  # a clip's bytes: 60 s, even at a rate 3x the glasses' 16 kHz
CLIPS_MAX = 20
TALK_STATES = ("waiting", "working")  # a session you can say something to (not while a Submit or its terminal asks)
START_POLL = 20      # the Start screens: the queue is read again after 20 s (gui.QUEUE_FOR)
HOME_QUEUE_S = 180   # the home screen's "n ready": the queue (two sheet reads) read again behind it at most every 3 min
WIDGET_QUEUE_S = 300  # the widget's "Start: n ready" only from a queue read in the last 5 minutes (it reads none)
WIDGET_MAX = 500     # bytes in one widget box: Even takes 512 on a refresh
WIDGET_PX = 312      # a line in the widget's left column (its boxes are 320 px wide, inside the card's 16 px margins:
#                      glasses/widget/layout.json); longer ones would wrap and push the lines under them out of the box
SIDE_PX = 184        # in the expanded view's right column (192 px)
WIDGET_RULE = "\u2500" * 15  # a line across the widget under its top line (300 px)
SIDE_RULE = "\u2500" * 9     # (180 px)
WIDGET_SHEET_S = 300  # the widget asks every minute: the sheet is read again for it at most every 5 minutes
NOTIFY_KEEP = 512    # acknowledged notification ids kept per recipient (Even's phone also drops its last 256 repeats)
RECIPIENT = re.compile(r"[A-Za-z0-9._:-]{8,200}")  # Even's recipient id, as it may look (an opaque routing key)
REASONS = (("closed", "It has closed"), ("duplicate", "A duplicate"), ("location", "Bad location"),
           ("other", "Another reason"))


def _gui():
    from nuauto import gui
    return gui


def _review():
    from nuauto import review
    return review


# ---------------------------------------------------------------- text the glasses can draw

_MAP = {"\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'", "\u201c": '"', "\u201d": '"',
        "\u201e": '"', "\u2033": '"', "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-",
        "\u2015": "-", "\u2212": "-", "\u2022": "-", "\u25cf": "-", "\u25aa": "-", "\u00b7": "-", "\u2026": "...",
        "\u00a0": " ", "\u2002": " ", "\u2003": " ", "\u2009": " ", "\u200a": " ", "\u202f": " ", "\u2192": "->",
        "\u2190": "<-", "\u21d2": "=>", "\u00d7": "x", "\u2122": "(TM)", "\u00ae": "(R)", "\u00a9": "(C)",
        "\u20ac": "EUR", "\u00a3": "GBP", "\u00a5": "JPY", "\u00b0": " deg", "\u2713": "v", "\u2714": "v",
        "\u2717": "x", "\u2718": "x", "\u00bd": "1/2", "\u00bc": "1/4", "\u00be": "3/4", "\u2264": "<=",
        "\u2265": ">=", "\u2260": "!=", "\u00df": "ss", "\u00e6": "ae", "\u00c6": "AE", "\u0153": "oe",
        "\u0152": "OE", "\u00f8": "o", "\u00d8": "O", "\u0142": "l", "\u0141": "L", "\u0111": "d", "\u0110": "D"}


# What the glasses' font draws beyond ASCII, measured in Even's simulator (docs/GLASSES.md, THE FONT; each one's width:
# glasses/src/layout.ts WIDTHS): Latin letters with their accents (U+00C0-U+017F), and these. Curly quotes are drawn,
# but small: they stay ASCII's.
GLYPHS = frozenset("\u2500\u2501\u2502\u2503\u250c\u2510\u2514\u2518\u251c\u2524\u252c\u2534\u253c\u250f\u2513"
                   "\u2517\u251b\u256d\u256e\u256f\u2570\u2550"  # box lines
                   "\u25b6\u25c0\u25b2\u25bc\u25b7\u25c1\u25b3\u25bd\u25cf\u25cb\u25ce\u25c6\u25c7\u25a0\u25a1\u25a3"
                   "\u2605\u2606\u2665\u266a\u24d8\u221a\u2192\u2190\u2191\u2193\u21d2"  # shapes, arrows
                   "\u2014\u2013\u2026\u2022\u00b7\u203a\u2039\u00ab\u00bb\u00d7\u00f7\u00b1\u00b0\u20ac\u2122"
                   "\u00a3\u00a5\u00a2\u00a7\u00b6\u00a9\u00ae\u00bc\u00bd\u00be\u00bf\u00a1\u00b2\u00b3\u00b9\u00ba")
_UNICODE = contextvars.ContextVar("glasses_unicode", default=False)  # this read's app takes GLYPHS (screen())


def drawable(c):
    """Whether the glasses' font draws c (beyond ASCII) and this read's app takes it."""
    return _UNICODE.get() and (c in GLYPHS or ("\u00c0" <= c <= "\u017f" and c not in "\u00d7\u00f7"))


def glyphs(s):
    """Text the glasses can draw. For an app from UNICODE_PROTOCOL: ASCII, GLYPHS and accented letters; for an older
    one plain ASCII (accents come off: e => e). Then quotes and dashes become their look-alikes, other letters "?",
    emoji go (the font leaves them blank)."""
    out = []
    s = "".join(c if drawable(c) else _MAP.get(c, c) for c in str(s or ""))
    for c in unicodedata.normalize("NFC" if _UNICODE.get() else "NFKD", s):
        if c == "\n" or " " <= c <= "~" or drawable(c):
            out.append(c)
        elif c in "\t\r\u2028\u2029":
            out.append("\n" if c in "\u2028\u2029" else " ")
        elif unicodedata.combining(c) or unicodedata.category(c).startswith(("C", "S", "Z")):
            out.append(" " if unicodedata.category(c).startswith("Z") else "")
        else:
            out.append("?")
    text = "\n".join(" ".join(line.split()) for line in "".join(out).split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# Each character's width in px in the glasses' font (measured in Even's simulator: docs/GLASSES.md, THE FONT), the
# table of glasses/src/layout.ts WIDTHS (test_glasses checks they are the same); an accented letter: its base
# letter's; anything else 20 px (never narrower than drawn).
WIDTHS = {c: w for w, chars in (
    (17, "@"), (16, "MWm"), (15, "w&"), (14, "%#"), (13, "AVXY"), (12, "BDGHKNOPQRUZ03456789$?"),
    (11, "CSabdghnpquvxy2"), (10, 'EFTceos-+=<>^~*"'), (9, "Lkz_"), (8, "J"), (7, "fr1/\\"), (6, "t(){}"),
    (5, "ijI.,; []"), (4, "l:'|!`"),
    (20, "─━│┃┌┐└┘├┤┬┴┼┏┓┗┛╭╮╯╰═▶◀▲▼▷◁△▽●○◎◆◇■□▣★☆♥♪ⓘ⇒"), (18, "Æ©"), (17, "→←Œ"), (16, "¾"),
    (15, "—–æœ¶¼½€"), (14, "↑↓™"), (13, "£®Ø"), (12, "«»¢¥¿ðÐÞĐ"), (11, "§ßþøđ"), (10, "…×±÷"), (9, "•√Ł"),
    (8, "›‹²³º“”"), (7, "°"), (6, "ł¹"), (5, "·‘’¡ı")) for c in chars}
WIDE = 20


def px(s):
    """s's width in px in the glasses' font (one line)."""
    out = 0
    for c in s:
        w = WIDTHS.get(c)
        if w is None:
            base = unicodedata.normalize("NFD", c)[0]
            w = WIDTHS.get(base, WIDE) if base != c else WIDE
        out += w
    return out


def fit(s, width):
    """One line in at most width px (the glasses' font), cut where it runs out and marked with the font's "…"."""
    if px(s) <= width:
        return s
    room, used, out = width - px("\u2026"), 0, ""
    for c in s:
        used += px(c)
        if used > room:
            break
        out += c
    return out.rstrip() + "\u2026"


def size(s):
    """s's size in UTF-8 bytes: what the glasses' limits count (for plain ASCII, its length)."""
    return len(s.encode())


def clip(s, n):
    """s in at most n bytes: cut at a word near the end, marked "..." ("\u2026" for an app that draws it)."""
    s = glyphs(s)
    if size(s) <= n:
        return s
    dots = "\u2026" if _UNICODE.get() else "..."
    cut = s.encode()[:n - size(dots)].decode(errors="ignore")
    space = max(cut.rfind(" "), cut.rfind("\n"))
    if space > 0 and space > len(cut) - 21:
        cut = cut[:space]
    return cut.rstrip() + dots


def line(s, n=ITEM_MAX):
    """One line of at most n characters."""
    return clip(" ".join(glyphs(s).split()), n)


def unique(items):
    """List items with distinct labels (the glasses report a choice by its label): repeats get (2), (3)..."""
    seen = {}
    for it in items:
        base = it["label"]
        n = seen.get(base, 0) + 1
        seen[base] = n
        if n > 1:
            it["label"] = line(f"{clip(base, ITEM_MAX - 5)} ({n})")
    return items[:LIST_MAX]


# ---------------------------------------------------------------- screens

def screen(sid, q=None):
    """One screen for the glasses (the module's doc)."""
    gui, q = _gui(), q or {}
    sid = str(sid or "home")
    client = int(q["v"]) if str(q.get("v") or "").isdigit() else 1
    mode = _UNICODE.set(client >= UNICODE_PROTOCOL)
    try:
        return _screen(gui, sid, q, client)
    finally:
        _UNICODE.reset(mode)


def sep():
    """Between facts on one line: a middle dot where the app draws it."""
    return " \u00b7 " if _UNICODE.get() else " | "


def bullet():
    return "\u2022 " if _UNICODE.get() else "- "


def _screen(gui, sid, q, client):
    name, _, rest = sid.partition("/")
    if sid == "home":
        out = home()
    elif sid == "today":
        out = today()
    elif name == "review" and rest in ("nuworks", "intern"):
        out = deck(rest, str(q.get("after") or ""), filtering=client >= FILTER_PROTOCOL)
    elif name == "filter" and rest in ("nuworks", "intern"):
        out = filter_screen(rest)
    elif name == "job" and re.fullmatch(r"[A-Za-z0-9]{1,64}", rest):
        out = job(rest)
    elif sid == "waiting":
        out = waiting()
    elif name == "session" and re.fullmatch(r"[1-9]/[0-9a-f]{16}", rest):
        out = session(*rest.split("/"), talk_ok=client >= VOICE_PROTOCOL)
    elif name in ("submit", "drop", "allok") and re.fullmatch(r"[1-9]/[0-9a-f]{16}", rest):
        out = {"submit": submit, "drop": drop, "allok": all_ok}[name](*rest.split("/"))
    elif name == "reply" and re.fullmatch(r"[1-9]/[0-9a-f]{16}/[0-9a-f]{12}", rest):
        out = reply(*rest.split("/"))
    elif sid == "start":
        out = start_list()
    elif sid == "start/why":
        out = start_why()
    elif name == "start" and re.fullmatch(r"(jobs|other)-[1-9][0-9]{0,5}", rest):
        out = start_row(rest)
    elif sid == "run":
        out = run()
    elif sid == "ping":  # (only the attention line: what screens that don't poll themselves read now and then)
        out = {"title": "NUauto", "kind": "text", "text": ""}
    else:
        raise gui.NotFound()
    out = {"id": sid, "poll": 0, **out, "protocol": PROTOCOL}
    out["title"] = line(out.get("title") or "NUauto", TITLE_MAX)
    # (the attention line is apart: it changes the top line only, never the screen under your finger)
    out["version"] = hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()[:16]
    out["attention"] = attention()
    return out


def week_title(st):
    """The top line of Home and Today: this week's applications and the total, of their limits. With co-op updates off
    there are none to count (2026-12-17, my request): the internships' instead (sent in the last 7 days, sent in all;
    no limit there), as the page's Today card shows them, or nothing."""
    if st.get("coop_updates", True):
        w = st.get("week") or {}
        return f"NUauto{sep()}{w.get('applied', 0)}/{w.get('max', 0)} wk{sep()}{w.get('total', 0)}/{w.get('max_total', 0)}"
    ii = st.get("internships") or {}
    if not (ii.get("on") and ii.get("rows")):  # (the Other jobs tab not read yet: no numbers rather than zeros)
        return "NUauto"
    return f"NUauto{sep()}{ii.get('week', 0)} this wk{sep()}{ii.get('sent', 0)} sent"


def review_line(source, count):
    """Home's line for a review list: how many it has, and how many these glasses' filters show of them."""
    word = "co-ops" if source == "nuworks" else "internships"
    if filters(source):
        try:
            shown, total, _ = filtered(source)
            return f"Review {word} ({len(shown)} of {total})"
        except Exception:  # (Review's list can't be had now: its plain count, as the page's)
            pass
    return f"Review {word} ({count})"


def home():
    """Today, and the way into everything else."""
    gui = _gui()
    gui.APP.refresh_soon(30)  # (as the page's /api/state: keeps the sheet's rows fresh, one read in 30 s at most)
    st = gui.state()
    items = []
    waits = gui.waiting_sessions() if gui.REMOTE else []
    task = gui.APP.task
    asks = bool(task and task.state == "running" and task.question)
    n = len(waits) + asks
    running = len(gui.assistants()["sessions"]) if gui.REMOTE else 0
    if n:
        items.append({"label": f"Waiting on you ({n})", "go": "waiting", "icon": "\u25c6"})
    elif running:
        items.append({"label": f"Assistants: {running} working", "go": "waiting"})
    ii = st.get("internships") or {}
    coops = {"label": review_line("nuworks", st["counts"]["review"]), "go": "review/nuworks"} \
        if st.get("coop_updates", True) else None
    interns = {"label": review_line("intern", ii.get("review", 0)), "go": "review/intern"} if ii.get("on") else None
    pair = [interns, coops] if st.get("focus") == "intern" else [coops, interns]
    items += [x for x in pair if x]
    if gui.REMOTE and config.REMOTE_ASSIST:
        ready = ready_count(queue_soon())
        items.append({"label": "Start an assistant" + (f" ({ready} ready)" if ready is not None else ""), "go": "start"})
    if task:
        items.append({"label": task_line(task), "go": "run"})
    items += [{"label": "Today", "go": "today"}, {"label": "Refresh", "act": {"do": "refresh"}}]
    return {"title": week_title(st), "kind": "menu", "items": unique([{**x, "label": line(x["label"])} for x in items]),
            "poll": 20}


def task_line(task):
    """The home screen's line for the run going on (or just ended) here."""
    what = "Apply run" if task.kind == "apply" else (task.label or task.kind)
    if task.state == "running":
        if task.question:
            return f"{what}: asks you"
        done = len(task.done_rows)
        return f"{what}: running" + (f", {done} done" if done else "")
    return f"{what}: {task.state}"


def today():
    """The Today card, as text."""
    gui = _gui()
    st = gui.state()
    w, c, ii = st["week"], st["counts"], st.get("internships") or {}
    lines = []
    if st.get("coop_updates", True):
        room = f"{w['room']} left" if w["room"] else "limit reached: approved jobs wait"
        lines += [f"This week: {w['applied']} of {w['max']} sent ({room})" + (f", new week {w['next']}" if w.get("next")
                                                                              else ""),
                  f"Total: {w['total']} of {w['max_total']}",
                  f"Approved, waiting to send: {c['approved']}",
                  f"To review: {c['review']} co-ops"]
    if c.get("site"):
        lines.append(f"Company sites still owed: {c['site']}")
    if c.get("company"):
        lines.append(f"For the assistant (company sites): {c['company']}")
    if ii.get("on"):
        lines.append(f"Internships ({ii.get('term', '')}): {ii.get('review', 0)} to review, {ii.get('sent', 0)} sent "
                     f"({ii.get('week', 0)} this week), {ii.get('approved', 0)} approved")
    lu = st.get("last_update") or {}
    if lu.get("time"):
        lines.append(f"Last NUworks check: {str(lu['time']).replace('T', ' ')}")
    if st.get("rows_error"):
        lines.append(f"Sheet: {st['rows_error']}")
    todo = [t for t in st.get("todo") or [] if t.get("kind") != "assistant"]
    if todo:
        lines += ["", "NEXT, SOONEST DEADLINE FIRST:"]
    for t in todo[:8]:
        what = TODO_WORDS.get(t.get("kind"), str(t.get("kind") or "").replace("_", " "))
        when = f", closes {t['closes_text']}" if t.get("closes_text") and not str(t["closes_text"]).startswith("no ") \
            else ""
        lines.append(f"{bullet()}{t.get('company') or ''}: {what}{when}")
    return {"title": week_title(st), "kind": "text", "text": clip("\n".join(lines), TEXT_LONG),
            "actions": [{"label": "Back", "local": "back"}], "poll": 60}


TODO_WORDS = {"site": "its company site still owed", "company": "for the assistant (company site)",
              "urgent": "to review, closing soon", "intern_approved": "internship approved, to apply"}


def deck(source, after="", filtering=False):
    """Review cards: one per job, in Review's own order, DECK_BATCH at a time (after: the last card the glasses have).
    filtering (an app that reads the cards again after a filter): only the jobs these glasses' filters keep, and a
    Filter action on every card and at the end."""
    if filtering:
        found, total, on = filtered(source)
    else:
        r = _gui().review("approve", source=source, quick=True)
        found, total, on = r["jobs"], r["total"], []
    start = next((i + 1 for i, j in enumerate(found) if j["id"] == after), 0) if after else 0
    batch = found[start:start + DECK_BATCH]
    word = "co-ops" if source == "nuworks" else "internships"
    what = filter_words(on)
    pick = {"label": line(f"Filter: {what or 'all'}"), "go": f"filter/{source}", "icon": "\u25bd"} if filtering else None
    out = {"title": f"{word.capitalize()}{sep()}{what}: {len(found)}" if on else f"Review {word}: {total}",
           "kind": "deck", "source": source, "total": len(found), "more": start + len(batch) < len(found),
           "after": after or None, "cards": [card(j, source, pick) for j in batch],
           "empty": f"No {word} to review match {what} ({total} without filters)." if on else
           f"Nothing to review in {word}. New ones come with the next update."}
    if pick:  # (what the end of the cards offers: the app's own Refresh and Back before)
        out["actions"] = [pick, {"label": "Refresh", "act": {"do": "refresh"}}, {"label": "Back", "local": "back"}]
    return out


# ---------------------------------------------------------------- Review's filters (each pair of glasses its own)

_filters = {}  # (glasses device id, source) -> [facet keys]: what their Review shows (in memory: a restart forgets them)
_filters_lock = threading.Lock()
_facets = {}  # source -> ((when Review's list was made, its size), {job id: the filter keys it carries})


def facet_keys(source):
    """Every filter Review offers on the glasses: the page's Insights chips (insights.facet_order: Massachusetts,
    Remote, the kinds of work, your tags) and, for co-ops, NUworks' Featured (the search's "featured")."""
    from nuauto import insights
    return insights.facet_order() + (["featured"] if source == "nuworks" else [])


def filter_label(key):
    from nuauto import insights
    return "Featured" if key == "featured" else insights.facet_label(key)


def filter_words(keys):
    return ", ".join(filter_label(k) for k in keys)


def filters(source):
    """These glasses' filters on a review list (filter_act), as facet keys still offered."""
    with _filters_lock:
        on = list(_filters.get((_device_id(), source)) or [])
    every = facet_keys(source) if on else []
    return [k for k in on if k in every]


def job_facets(source):
    """{job id: the filter keys it carries} for Review's list as last made (gui.review_lists), worked out once a list:
    insights.facets (its places, kind of work, your tag: the pool's own, not looked for again), and featured."""
    from nuauto import insights
    from nuauto import jobs
    (todo, _, details, started), _ = _gui().review_lists("approve", source, quick=True)
    mark = (started, len(todo))
    kept = _facets.get(source)
    if kept and kept[0] == mark:
        return kept[1]
    listed = jobs.load("list.json", {}) if source == "nuworks" else {}  # (as the search's "featured": gui.review)
    out = {}
    for r in todo:
        keys = insights.facets(details.get(r["id"]) or {}, r.get("category"), **({"tag": r["tag"]} if "tag" in r else {}))
        if (listed.get(r["id"]) or {}).get("featured"):
            keys.add("featured")
        out[r["id"]] = frozenset(keys)
    _facets[source] = (mark, out)
    return out


def filtered(source):
    """(the review jobs these glasses' filters keep, in Review's order; how many there are without them; the filters)."""
    r = _gui().review("approve", source=source, quick=True)
    on = filters(source)
    if not on:
        return r["jobs"], r["total"], []
    fx, want = job_facets(source), set(on)
    return [j for j in r["jobs"] if want <= fx.get(j["id"], frozenset())], r["total"], on


def filter_screen(source):
    """Review's filters (facet_keys), each with how many jobs it would show next to the ones on (one that would show
    none is left out, as on the page's Insights); on ones first. A tap puts one on (a kind of work in place of another)
    or takes it off, and goes back to the cards (filter_act)."""
    gui = _gui()
    r = gui.review("approve", source=source, quick=True)
    every, fx, on = facet_keys(source), job_facets(source), filters(source)
    word = "co-ops" if source == "nuworks" else "internships"

    def count(keys):
        want = set(keys)
        return sum(1 for j in r["jobs"] if want <= fx.get(j["id"], frozenset()))

    def tapped(k):  # the filters after a tap on k
        if k in on:
            return [x for x in on if x != k]
        return [x for x in every if x == k or (x in on and not (k.startswith("cat:") and x.startswith("cat:")))]
    now = count(on)
    rows = [(k, tapped(k), now if k in on else count(tapped(k))) for k in every]
    rows = [x for x in rows if x[0] in on or x[2]]
    group = lambda k: 0 if k in on else 1 if k.startswith("cat:") else 2  # noqa: E731
    rows.sort(key=lambda x: (group(x[0]), -x[2] if group(x[0]) == 1 else 0, every.index(x[0])))  # (kinds: most first)
    items = [{"label": f"Show all {len(r['jobs'])}: no filters", "act": {"do": "filter", "source": source, "only": []}}] \
        if on else []
    items += [{"label": f"{filter_label(k)} ({n})", "icon": "\u25a3" if k in on else "\u25a1",
               "act": {"do": "filter", "source": source, "only": keys}} for k, keys, n in rows]
    if not items:
        return {"title": f"Filter {word}", "kind": "text", "text": f"No {word} to review: nothing to filter.",
                "actions": [BACK]}
    return {"title": f"Filter {word}: {now} of {len(r['jobs'])}" if on else f"Filter {word}: all {len(r['jobs'])}",
            "kind": "menu", "items": unique([{**x, "label": line(x["label"])} for x in items])}


def filter_act(body):
    """A filter tapped on the glasses (filter_screen): their Review shows only the jobs carrying every one of "only" (at
    most one kind of work; [] = every job). Back to the cards, read again from their start ("reload")."""
    gui = _gui()
    source, only = body.get("source"), body.get("only")
    if source not in ("nuworks", "intern") or not isinstance(only, list) or not all(isinstance(k, str) for k in only):
        raise gui.Refused("Unknown filter.")
    every = facet_keys(source)
    if any(k not in every for k in only) or sum(1 for k in set(only) if k.startswith("cat:")) > 1:
        raise gui.Refused("That filter is no longer offered: open Filter again.")
    keys = [k for k in every if k in set(only)]
    with _filters_lock:
        if keys:
            _filters[(_device_id(), source)] = keys
        else:
            _filters.pop((_device_id(), source), None)
    word = "co-ops" if source == "nuworks" else "internships"
    try:
        shown, total, _ = filtered(source)
        toast = f"{len(shown)} of {total} {word}: {filter_words(keys)}" if keys else f"All {total} {word}: no filters"
    except Exception:  # (the list can't be had now: the cards' read says why)
        toast = f"Filter: {filter_words(keys) or 'none'}"
    return {"toast": line(toast, TOAST_MAX), "back": True, "reload": True}


def job_facts(j, d):
    """The lines every card starts with."""
    closes = j.get("closes_text") or d.get("closes_text") or ""
    when = (("SOON: " if j.get("soon") else "") + f"Closes {closes}") if closes and not closes.startswith("no ") else \
        "No deadline listed"
    extra = [d.get("category_label") or j.get("category_label"), d.get("posted_text"),
             "featured" if d.get("featured") else None, *(d.get("flags") or [])]
    return [j.get("company") or d.get("company") or "", j.get("title") or d.get("title") or "",
            RULE if _UNICODE.get() else "",
            sep().join(x for x in (d.get("pay"), d.get("location")) if x),
            sep().join(x for x in (f"{j['match']}% match" if j.get("match") is not None else "", when) if x),
            sep().join(x for x in extra if x)]


def blocks_text(blocks):
    out = []
    for b in blocks or []:
        t = str(b.get("text") or "").strip()
        if not t:
            continue
        out.append(t.upper() if b.get("kind") == "header" else f"{bullet()}{t}" if b.get("kind") == "bullet" else t)
    return "\n".join(out)


def card(j, source, pick=None):
    """One review card: what the job is, and what you can do about it (pick: the Filter action, for an app that can)."""
    gui = _gui()
    try:
        d = gui.job(j["id"])
    except Exception:  # (a posting whose details can't be read: the card says what the list knows)
        d = {}
    lines = [x for x in job_facts(j, d) if x]
    if d.get("why"):
        lines.append(f"Why: {d['why']}")
    body = blocks_text(d.get("description"))
    text = "\n".join(lines) + ("\n\n" + body if body else "")
    decide = {"do": "decide", "id": j["id"], "source": source}
    return {"id": j["id"], "title": line(f"{j.get('company', '')}: {j.get('title', '')}", TITLE_MAX),
            "text": clip(text, TEXT_MAX),
            "actions": [{"label": "Approve", "act": {**decide, "decision": "approve"}, "icon": "\u2605"},
                        {"label": "Not for me", "act": {**decide, "decision": "no"}, "icon": "\u25cb"},
                        {"label": "Skip for now", "local": "next"},
                        {"label": "Details", "go": f"job/{j['id']}", "icon": "\u24d8"},
                        *([pick] if pick else []),
                        {"label": "Back to the list", "local": "close"}]}


def job(job_id):
    """A job's whole posting (as much as the glasses take)."""
    gui = _gui()
    d = gui.job(job_id)  # (NotFound: the review list must have listed it)
    j = {"id": job_id, "company": d.get("company"), "title": d.get("title"), "match": d.get("match"),
         "closes_text": d.get("closes_text"), "soon": d.get("soon")}
    lines = [x for x in job_facts(j, d) if x]
    for label, v in (("Why", d.get("why")), ("Score", d.get("score")), ("Skills", ", ".join(d.get("skills") or []))):
        if v:
            lines.append(f"{label}: {v}")
    text = "\n".join(lines)
    for part in (blocks_text(d.get("description")), blocks_text(d.get("qualifications"))):
        if part:
            text += "\n\n" + part
    source = "intern" if d.get("source") == "simplify" else "nuworks"
    decide = {"do": "decide", "id": job_id, "source": source}
    return {"title": f"{d.get('company', '')}: {d.get('title', '')}", "kind": "text", "text": clip(text, TEXT_LONG),
            "actions": [{"label": "Approve", "act": {**decide, "decision": "approve"}, "icon": "\u2605"},
                        {"label": "Not for me", "act": {**decide, "decision": "no"}, "icon": "\u25cb"},
                        {"label": "Back", "local": "back"}]}


SHORT = {"approve": "approve submit?", "waiting": "answer it", "prompt": "its terminal asks", "finish": "went through?",
         "answered": "closing", "working": "working"}
ORDER = {"approve": 0, "finish": 1, "waiting": 2, "prompt": 3, "working": 4, "answered": 5}


def waiting():
    """The assistant sessions running here, what waits on you first; and a question from the run going on."""
    gui, review = _gui(), _review()
    items = []
    task = gui.APP.task
    if task and task.state == "running" and task.question:
        items.append({"label": f"{task_line(task)}: {question_label(task.question)}", "go": "run"})
    found = []
    for s in (review.sessions() if gui.REMOTE else []):
        word, _ = review.status(s)
        st, info = s["state"], s["info"]
        company = st.get("company") or info.get("company") or f"slot {s['slot']}"
        since = (s.get("attention") or {}).get("since")
        # (no "3m ago" here: a label that ticks would redraw the list, and its highlight, at every read)
        found.append((ORDER.get(word, 9), -(float(since) if since else 0), {
            "label": line(f"{company}: {SHORT.get(word, word)}"), "go": f"session/{s['slot']}/{review.key(s)}"}))
    items += [x for _, _, x in sorted(found, key=lambda t: t[:2])]
    if not items:
        items = [{"label": "Nothing waits on you", "act": {"do": "refresh"}}]
    n = sum(1 for o, _, _ in found if o <= 3) + (1 if task and task.state == "running" and task.question else 0)
    return {"title": f"Waiting on you: {n}" if n else "Assistants", "kind": "menu", "items": unique(items), "poll": 5}


def _session(slot, key):
    """The session in this slot, if it is still the one the glasses opened (its key), else None."""
    review = _review()
    s = review.session(int(slot)) if _gui().REMOTE else None
    return s if s and review.key(s) == key else None


def gone(what="That session has ended."):
    return {"title": "Ended", "kind": "text", "text": f"{what}\nIt is no longer in the list.",
            "actions": [{"label": "Back", "local": "back"}]}


def talk(slot, key, clip_id=None):
    """Where a spoken answer goes (a screen's "talk", an item's "voice"): the session, and the answer it adds to."""
    return {"slot": int(slot), "key": key, **({"clip": clip_id} if clip_id else {})}


def session(slot, key, talk_ok=False):
    """One assistant session: what it says, and the End menu. talk_ok (an app that can): your answer by voice, when
    voice answers are set up (voice.py) and the session can take one (TALK_STATES)."""
    review = _review()
    s = _session(slot, key)
    if not s:
        return gone()
    v = review.view(s)
    word = v["status"]
    base = {"slot": int(slot), "key": key}
    can_talk = talk_ok and word in TALK_STATES and voice.unavailable() is None
    since = (s.get("attention") or {}).get("since")
    lines = [": ".join(x for x in (v.get("company"), v.get("title")) if x), RULE if _UNICODE.get() else None,
             v.get("where") or "",
             (v.get("text") or "") + (f" (since {time.strftime('%H:%M', time.localtime(float(since)))})"
                                      if since and word not in ("working", "answered") else "")]
    if word == "prompt":
        lines.append("Answer it in its terminal: on your phone (NUauto's page) or laptop.")
    elif word == "waiting":
        lines.append(("It needs your answer: hold the ring and talk, let go when done (or reply on your phone)."
                      if can_talk else "It needs a typed answer: reply on your phone (NUauto's page).") +
                     " All fine? All OK, submit: read its list, then hold.")
        if talk_ok and not can_talk:
            lines.append(voice.unavailable() or "")
    if v.get("message"):
        lines += ["", v["message"]]
    actions = []
    if word == "waiting":  # the end list's answer, the same every time: the homelab's own words (review.ALL_OK); since
        # 2026-12-18 also the go-ahead for its Submit, so a hold on its own screen, as Approve submit (all_ok)
        actions.append({"label": "All OK, submit", "go": f"allok/{slot}/{key}", "icon": "\u221a"})
    if can_talk:
        actions.append({"label": "Answer by voice" if word == "waiting" else "Tell it something by voice",
                        "voice": talk(slot, key)})
        if not voice.fake():
            voice.WORKER.warm()  # (Whisper loads while you talk)
    a = v.get("approval")
    if a and a.get("answered"): # (until the agent moves on, its state still says it asks)
        lines += ["", f"Submit answered: {a['answered']} (by {a.get('by') or 'you'}). The agent picks it up in a moment."]
    if a and not a.get("answered"):
        actions += [{"label": "Review and approve submit", "go": f"submit/{slot}/{key}", "icon": "\u2605"},
                    {"label": "Decline submit", "act": {"do": "session", "op": "decline", "id": a["id"], **base},
                     "confirm": "Decline: tell it not to submit?", "icon": "\u25cb"}]
    company = v.get("company") or "this job"
    if word == "finish":
        for op, label in (("y", "It went through"), ("n", "Not submitted"), ("free", "No: it wants free-response"),
                          ("laptop", "No: do it on the laptop")):
            actions.append({"label": label, "act": {"do": "session", "op": "finish", "answer": op, **base},
                            "confirm": f"{label}: {company}?"})
    elif word != "answered":
        actions += [{"label": "End: it went through", "act": {"do": "session", "op": "end_yes", **base},
                     "confirm": f"End it: {company} went through (Applied)?"},
                    {"label": "End: not submitted", "act": {"do": "session", "op": "end_no", **base},
                     "confirm": f"End it: {company} not submitted?"},
                    {"label": "End: drop it", "go": f"drop/{slot}/{key}"},
                    {"label": "End: requires free-response", "act": {"do": "session", "op": "free", **base},
                     "confirm": "End it: it wants answers in your own words?"},
                    {"label": "End: do it on the laptop", "act": {"do": "session", "op": "laptop", **base},
                     "confirm": "End it: do this one on the laptop?"}]
    actions.append({"label": "Back", "local": "back"})
    status = "Submit answered" if a and a.get("answered") else SHORT.get(word, word)
    return {"title": f"{v.get('company') or ''}: {status}", "kind": "text",
            "text": clip("\n".join(x for x in lines if x is not None), TEXT_LONG), "actions": unique(actions), "poll": 4,
            **({"talk": talk(slot, key)} if can_talk else {})}


# ---------------------------------------------------------------- voice answers (voice.py writes them down)

_clips = {}  # id -> {"device", "slot", "key", "text", "at"}: answers written down, waiting for their Send
_clips_lock = threading.Lock()


def _device_id():
    return (getattr(_gui().REQUEST, "device", None) or {}).get("id")


def keep_clip(slot, key, text):
    """An answer written down, for its reply screen and its Send: kept CLIP_KEEP_S, for these glasses and this session
    only, in memory only (a restart forgets it)."""
    cid, now = os.urandom(6).hex(), time.time()
    with _clips_lock:
        for k in [k for k, c in _clips.items() if now - c["at"] > CLIP_KEEP_S]:
            del _clips[k]
        while len(_clips) >= CLIPS_MAX:
            del _clips[min(_clips, key=lambda k: _clips[k]["at"])]
        _clips[cid] = {"device": _device_id(), "slot": int(slot), "key": key, "text": text, "at": now}
    return cid


def _clip(cid, slot, key):
    """The answer cid, if it is these glasses' and this session's and still kept; else None."""
    with _clips_lock:
        c = _clips.get(str(cid or ""))
    if not c or time.time() - c["at"] > CLIP_KEEP_S or c["device"] != _device_id() or \
            str(c["slot"]) != str(slot) or c["key"] != key:
        return None
    return c


def voice_clip(q, pcm):
    """A clip from the glasses' microphone (gui: POST /api/glasses/voice?slot=&key=[&clip=][&rate=]) -> {"go": the
    reply screen showing what Whisper heard}. clip: an answer of this session it adds to (Add more)."""
    gui, review = _gui(), _review()
    why = voice.unavailable()
    if why:
        raise gui.Refused(why)
    slot, key = str(q.get("slot") or ""), str(q.get("key") or "")
    ok = re.fullmatch(r"[1-9]", slot) and re.fullmatch(r"[0-9a-f]{16}", key)
    if not ok or not _session(slot, key):
        raise gui.Refused("That session has ended.")
    old = None
    if q.get("clip"):
        old = _clip(q["clip"], slot, key)
        if not old:
            raise gui.Refused("That answer is gone: talk again.")
    try:
        text = voice.transcribe(pcm, q.get("rate"))
    except voice.Problem as e:
        raise gui.Refused(str(e))
    if not text:
        raise gui.Refused("Heard nothing: hold the ring and talk again.")
    full = f"{old['text']} {text}" if old else text
    if len(full) > review.MAX_REPLY:
        raise gui.Refused("That is too long for one answer: send what you have, or say it again.")
    return {"go": f"reply/{slot}/{key}/{keep_clip(slot, key, full)}"}


NOT_NOW = {"prompt": "Not sent: its terminal asks something (answer it there first).",
           "approve": "Not sent: it waits for your Submit answer (approve or decline it first).",
           "finish": "Not sent: the session ended.", "answered": "Not sent: the session is closing."}
WAITS = {"prompt": "Its terminal asks something now: answer it there, then Send.",
         "approve": "It waits for your Submit answer now: approve or decline that first, then Send.",
         "finish": "The session ended: this can't be sent to it.", "answered": "The session is closing: this can't be "
         "sent to it."}


def reply(slot, key, clip_id):
    """What Whisper heard: read it, then Send it to the session (typed into its terminal as the page's Reply), say it
    again, add more, or send nothing."""
    review = _review()
    s = _session(slot, key)
    if not s:
        return gone()
    word, _ = review.status(s)
    company = s["state"].get("company") or s["info"].get("company") or "the job"
    c = _clip(clip_id, slot, key)
    if not c:
        return {"title": f"{company}: answer gone", "kind": "text", "text": "That answer is gone (one waits 30 minutes "
                "for its Send). Go back and talk again.", "actions": [{"label": "Back", "local": "back"}], "poll": 0}
    text = (f"YOU SAID:\n{c['text']}\n\nTap: Send it to the assistant, say it again or add more. Or hold the ring and "
            "talk to add more.")
    if word not in TALK_STATES:
        text += "\n\n" + WAITS.get(word, "The session moved on: Send may not work now.")
    if not voice.fake():
        voice.WORKER.warm()
    return {"title": f"{company}: your answer", "kind": "text", "text": clip(glyphs(text), TEXT_LONG), "poll": 10,
            "talk": talk(slot, key, clip_id),
            "actions": [{"label": "Send it", "act": {"do": "session", "op": "reply", "slot": int(slot), "key": key,
                                                     "clip": clip_id}},
                        {"label": "Say it again", "voice": talk(slot, key)},
                        {"label": "Add more", "voice": talk(slot, key, clip_id)},
                        {"label": "Cancel: send nothing", "local": "back"}]}


def submit_text(a):
    """What the glasses show before you approve a Submit: the guard's own question (what, where, every guess you
    haven't confirmed and every answer you changed), whole, or None when the glasses can't show all of it."""
    url = re.sub(r"^https?://", "", a.get("url") or "")
    gap = f"\n{RULE}\n" if _UNICODE.get() else "\n\n"
    why = re.sub(r"(?m)^- ", bullet(), str(a.get("why") or ""))  # (its own list's dashes: the font's bullets)
    text = glyphs(f"IT WILL: {a.get('what') or ''}\nON: {url}{gap}{why}\n\n"
                  "The page's screenshot is on your phone (NUauto's page).")
    return text if size(text) <= TEXT_LONG - 120 else None


def submit(slot, key):
    """Approve a Submit: the whole review, then a hold (read to the end first when it is long)."""
    review = _review()
    s = _session(slot, key)
    if not s:
        return gone()
    v = review.view(s)
    a = v.get("approval")
    title = f"Approve submit? {v.get('company') or ''}"
    back = {"label": "Back", "local": "back"}
    if not a:
        return {"title": title, "kind": "text", "text": "No Submit waits in this session now (answered, or it moved "
                "on).", "actions": [back], "poll": 4}
    if a.get("answered"):
        return {"title": title, "kind": "text", "text": f"Answered: {a['answered']} (by {a.get('by') or 'you'}). The "
                "agent picks it up in a moment.", "actions": [back], "poll": 4}
    text = submit_text(a)
    base = {"slot": int(slot), "key": key, "id": a["id"]}
    decline = {"label": "Decline submit", "act": {"do": "session", "op": "decline", **base},
               "confirm": "Decline: tell it not to submit?", "icon": "\u25cb"}
    if text is None:
        return {"title": title, "kind": "text", "text": "This review is too long for the glasses to show whole. "
                "Approve or decline it on your phone (NUauto's page).", "actions": [decline, back], "poll": 4}
    if not a.get("waiting"):
        text += "\n\nIt stopped waiting for you: Approve gives it a pass for exactly this action, for 10 minutes."
    long_ = len(text) > SHORT_TEXT
    text += ("\n\nRead to here? To approve: hold the ring 1 s, then let go." if long_ else
             "\n\nTo approve: hold the ring 1 s, then let go.")
    return {"title": title, "kind": "text", "text": text, "read_to_end": long_,
            "hold": {"label": "approve the submit", "act": {"do": "session", "op": "approve", **base}},
            "actions": [decline, back], "poll": 4}


def all_ok(slot, key):
    """All OK, submit (2026-12-18, your request: "make those one thing"): its end list, whole, then a hold, as Approve
    submit: it is the go-ahead for its Submit too (assist.take_all_ok), and the session then ends by itself."""
    review = _review()
    s = _session(slot, key)
    if not s:
        return gone()
    v = review.view(s)
    title = f"All OK, submit? {v.get('company') or ''}"
    back = {"label": "Back", "local": "back"}
    if v["status"] != "waiting":
        return {"title": title, "kind": "text", "text": "It isn't waiting for your answer now (it moved on).",
                "actions": [back], "poll": 4}
    gap = f"\n{RULE}\n" if _UNICODE.get() else "\n\n"
    typed = v.get("typed") or {}
    listed = "\n".join(f"- {name} = {value}" for name, value in typed.get("items") or [])  # (so the hold covers them too)
    listed = f"{gap}Also typed, not from your answers or its guesses:\n{listed}" if listed else ""
    text = glyphs(f"{v.get('message') or '(its message is not readable here: see your phone)'}{listed}{gap}All OK: every "
                  f"{'value here' if listed else 'guess'} as it is. It then submits without asking you again (only if something changed first), ends the session "
                  "and marks the row.")
    if size(text) > TEXT_LONG - 120:
        return {"title": title, "kind": "text", "text": "Its list is too long for the glasses to show whole. All OK, "
                "submit on your phone (NUauto's page).", "actions": [back], "poll": 4}
    long_ = len(text) > SHORT_TEXT
    text += ("\n\nRead to here? To submit: hold the ring 1 s, then let go." if long_ else
             "\n\nTo submit: hold the ring 1 s, then let go.")
    return {"title": title, "kind": "text", "text": text, "read_to_end": long_,
            "hold": {"label": "all OK, submit", "act": {"do": "session", "op": "all_ok", "slot": int(slot), "key": key,
                                                         "typed": typed.get("fp")}},
            "actions": [back], "poll": 4}


def drop(slot, key):
    """End: drop it: why."""
    s = _session(slot, key)
    if not s:
        return gone()
    base = {"do": "session", "op": "drop", "slot": int(slot), "key": key}
    return {"title": "Drop it: why?", "kind": "menu", "items": unique(
        [{"label": label, "act": {**base, "why": why}, "confirm": f"Drop it ({label.lower()})? The row becomes Failed."}
         for why, label in REASONS] + [{"label": "Back", "local": "back"}])}


def question_label(q):
    return line(q.get("label") or re.sub(r"\s*\[.*$", "", q.get("prompt") or "") or "a question", 40)


PLACEHOLDER = re.compile(r"^(select|select one|choose|choose one|please select|--.*|-)$", re.I)  # (as the page's)


def run_choices(q):
    """[(value, label)]: the answers a run's question takes from the glasses (as the page offers them: a dropdown's
    options without its "Select..."; a menu's keys); [] when it needs typing."""
    kind = q.get("kind")
    if kind == "menu":
        return [(o.get("key"), o.get("label") or o.get("key")) for o in q.get("options") or [] if o.get("key")]
    if kind == "option" or (kind == "unknown" and q.get("field_type") == "select"):
        every = [c for c in q.get("choices") or [] if isinstance(c, str) and c.strip()]
        return [(c, c) for c in [c for c in every if not PLACEHOLDER.match(c.strip())] or every]
    return []


def run_reply(q, body):
    """The reply the run takes for a choice made on the glasses (the page's own: answers.py), or None: only one of this
    question's own choices, or Skip this job (none on a menu: Not sure is one of its options)."""
    kind = q.get("kind")
    if body.get("skip"):
        return None if kind == "menu" else {"how": "stop"} if kind == "unknown" else {"answer": ""}
    value = body.get("answer")
    if not isinstance(value, str) or value not in [v for v, _ in run_choices(q)]:
        return None
    return {"how": "new", "answer": value} if kind == "unknown" else {"answer": value}


def run():
    """The run going on here (Apply, the NUworks side...): where it is, its last lines, its question, Stop."""
    gui = _gui()
    t = gui.APP.task
    back = {"label": "Back", "local": "back"}
    if not t:
        return {"title": "No run", "kind": "text", "text": "Nothing runs here now. Start Apply from your phone or "
                "laptop: its browser is watched there.", "actions": [back], "poll": 10}
    v = t.view(max(0, t.total() - 8))
    stopping = v["state"] == "running" and t.stopping
    lines = [f"{t.label or t.kind}: {'stopping (as Ctrl+C)...' if stopping else v['state']}"]
    row = v.get("row") or {}
    if row.get("row") and v["state"] == "running":
        lines.append(f"Now: row {row['row']} {row.get('company') or ''}{sep()}{row.get('title') or ''}")
    if v.get("done_rows"):
        lines.append(f"Done: {len(v['done_rows'])} (" + ", ".join(
            f"{d.get('row')} {d.get('outcome', '')}".strip() for d in v["done_rows"][-4:]) + ")")
    if v.get("wait_until") and v["wait_until"] > time.time():
        lines.append(f"Next in {int(v['wait_until'] - time.time())} s")
    if v.get("queue"):
        lines.append(f"Queued: {len(v['queue'])} more")
    actions, q = [], v.get("question")
    if q and v["state"] == "running":
        kind, choices = q.get("kind"), run_choices(q)
        base = {"do": "run_answer", "task": t.id, "id": q.get("id")}
        what = q.get("label") or re.sub(r"\s*\[.*$", "", q.get("prompt") or "")
        lines += ["", f"{'NO SAVED ANSWER' if kind == 'unknown' else 'IT ASKS'}: {what}"]
        if kind == "unknown":
            lines.append("Your answer is saved to the answer bank, for whenever this question comes up.")
        if choices and len(choices) <= LIST_MAX - 4:
            lines.append("Tap for the choices.")
            actions += [{"label": f"{n}. {label}", "act": {**base, "answer": value}, "confirm": f"Answer: {label}?"}
                        for n, (value, label) in enumerate(choices, 1)]
        else:
            lines.append("Answer it on your phone or laptop (it needs typing" +
                         (", or has too many choices)." if choices else ")."))
        if kind != "menu":
            actions.append({"label": "Skip this job", "act": {**base, "skip": True},
                            "confirm": "Skip this job? Its row becomes Needs Human."})
    if v.get("log"):
        lines += ["", "LOG:"] + [str(x) for x in v["log"][-8:]]
    if stopping:  # (as the page's Force stop: only if Stop does nothing)
        actions.append({"label": "Force stop (if Stop did nothing)", "act": {"do": "run_stop", "task": t.id, "force": True},
                        "confirm": "Force stop? Kills it at once; a row whose Submit was clicked stays Needs Human.",
                        "icon": "\u25a0"})
    elif v["state"] == "running":
        actions.append({"label": "Stop the run", "act": {"do": "run_stop", "task": t.id},
                        "confirm": "Stop the run (as Ctrl+C)?", "icon": "\u25a0"})
    actions.append(back)
    return {"title": f"{'Apply run' if t.kind == 'apply' else t.label or t.kind}: {v['state']}", "kind": "text",
            "text": clip("\n".join(lines), TEXT_LONG), "actions": unique(actions),
            "poll": 2 if v["state"] == "running" else 10}


def attention():
    """What waits on you now, for every screen's top line: {"count", "text"} or None."""
    gui = _gui()
    waits = gui.waiting_sessions() if gui.REMOTE else []
    t = gui.APP.task
    asks = bool(t and t.state == "running" and t.question)
    n = len(waits) + asks
    if not n:
        return None
    first = waits[0] if waits else None
    text = f"{first.get('company') or 'an assistant'}: {SHORT.get(first.get('status'), 'waits')}" if first else \
        "the run asks you"
    return {"count": n, "text": line(text, 36)}


# ---------------------------------------------------------------- actions

def act(body):
    """One action from the glasses (an item's "act"), through the page's own functions."""
    gui = _gui()
    do = body.get("do")
    if do == "refresh":
        return {}
    if do == "decide":
        decision, job_id = body.get("decision"), str(body.get("id") or "")
        if decision not in ("approve", "no"):
            raise gui.Refused("Unknown decision.")
        r = gui.APP.queue.get(job_id) or {}
        out = gui.decide({"id": job_id, "mode": "approve", "decision": decision})
        company = line(r.get("company") or "the job", 30)
        undo = {"do": "undo", "id": job_id, "row": out.get("row"), "previous": out.get("previous"),
                **({"tab": out["tab"]} if out.get("tab") else {})}
        if decision == "approve":
            row = out.get("row")
            where = f" (row {row}{', Other jobs' if out.get('tab') == 'other' else ''})" if row else ""
            return {"toast": f"Approved: {company}{where}", "done": job_id,
                    "undo": {"label": line(f"Undo: approved {company}"), "act": undo}}
        return {"toast": f"Not for me: {company}", "done": job_id,
                "undo": {"label": line(f"Undo: not for me {company}"), "act": undo}}
    if do == "undo":
        gui.undo({k: body.get(k) for k in ("id", "row", "previous", "tab") if k in body})
        return {"toast": "Undone."}
    if do == "session":
        return session_act(body)
    if do == "start":
        return start_act(body)
    if do == "filter":
        return filter_act(body)
    if do == "widget":  # the app keeps it where the Even app's widget reads it (store.ts WIDGET)
        return {"token": _review().widget_token(gui.REQUEST.device["hash"])}
    if do == "run_answer":
        t = gui.APP.task
        q = t.question if t and t.id == body.get("task") and t.state == "running" else None
        if not q or q.get("id") != body.get("id"):
            raise gui.Refused("That question is no longer open.")
        reply = run_reply(q, body)
        if reply is None:
            raise gui.Refused("That is not one of its answers.")
        gui.answer({"task": t.id, "id": q.get("id"), "reply": reply})
        label = dict(run_choices(q)).get(body.get("answer"), body.get("answer"))
        return {"toast": "Skipped: the row becomes Needs Human." if body.get("skip") else line(f"Answered: {label}", TOAST_MAX)}
    if do == "run_stop":
        force = body.get("force") is True
        gui.stop({"task": body.get("task"), "force": force})
        return {"toast": "Force-stopped." if force else "Stopping the run (as Ctrl+C)."}
    raise gui.Refused("Unknown action.")


SESSION_OPS = ("approve", "decline", "end_yes", "end_no", "drop", "free", "laptop", "finish", "reply", "all_ok")


def session_act(body):
    """A tap on an assistant session (gui.assistant_post: the session's key, the approval's id). Approve only with the
    plugin's hold (held) on the whole review (submit_text: never one the glasses had to cut)."""
    gui, review = _gui(), _review()
    op = body.get("op")
    if op not in SESSION_OPS:
        raise gui.Refused("Unknown action.")
    slot, key = body.get("slot"), str(body.get("key") or "")
    post = {"slot": slot, "key": key, "do": op}
    if op in ("approve", "decline"):
        post["id"] = str(body.get("id") or "")
    if op == "approve":
        s = _session(slot, key) if str(slot).isdigit() and re.fullmatch(r"[0-9a-f]{16}", key) else None
        a = review.view(s).get("approval") if s else None
        if not body.get("held"):
            raise gui.Refused("Approving a Submit takes a hold on the glasses (or your phone).")
        if a and a.get("id") == post["id"] and submit_text(a) is None:
            raise gui.Refused("This review is too long for the glasses: approve it on your phone.")
    if op == "drop":
        post["why"] = body.get("why") if body.get("why") in dict(REASONS) else "other"
    if op == "finish":
        post["answer"] = body.get("answer") if body.get("answer") in ("y", "n", "free", "laptop") else None
        if post["answer"] is None:
            raise gui.Refused("Unknown answer.")
    if op == "reply":  # (a voice answer: the text written down here, never text from the glasses)
        c = _clip(body.get("clip"), slot, key)
        if not c:
            raise gui.Refused("That answer is gone: talk again.")
        s = _session(slot, key) if str(slot).isdigit() else None
        word = review.status(s)[0] if s else None
        if s and word not in TALK_STATES:
            raise gui.Refused(NOT_NOW.get(word, "Not sent: the session moved on."))
        post["text"] = c["text"]
    if op == "all_ok":  # (review.ALL_OK, typed by the homelab: only while it waits for your answer)
        if not body.get("held"):  # (it approves the Submit too: a hold, as Approve)
            raise gui.Refused("All OK, submit takes a hold on the glasses (or your phone).")
        s = _session(slot, key) if str(slot).isdigit() else None
        word = review.status(s)[0] if s else None
        if s and word != "waiting":
            raise gui.Refused(NOT_NOW.get(word, "Not sent: it isn't waiting for your answer now."))
        post["typed"] = body.get("typed")  # (which list the hold's screen showed: assist.arm_all_ok)
    r = gui.assistant_post(post)
    message = str(r.get("message") or "")
    if op == "all_ok":  # (back on the session's screen: its next read shows it at work, then the session ending)
        if config.DEMO and message.startswith("Could not do that"):
            message = "The demo has no assistant to type into: on your homelab, this types it in."
        return {"toast": line(message, TOAST_MAX) or "Not sent.", "back": message.startswith("Sent")}
    if op == "reply":
        if message == "Sent.":
            with _clips_lock:
                _clips.pop(str(body.get("clip")), None)
            return {"toast": "Sent to the assistant.", "back": True}
        if config.DEMO and message.startswith("Could not do that"):  # (the demo's sessions have no terminal)
            message = "The demo has no assistant to type into: on your homelab, Send types it in."
        return {"toast": line(message, TOAST_MAX) or "Not sent.", "back": False}
    done = bool(r.get("closing")) or message in ("Approved.", "Declined.")
    return {"toast": line(message, TOAST_MAX) or "Done.", "back": done}


# ---------------------------------------------------------------- pairing

_tries = []
_tries_lock = threading.Lock()
_origins = set()


def pair(body):
    """A glasses pairing code (review.make_code) -> the glasses' key. CODE_TRIES wrong codes in CODE_WINDOW cancel
    every open glasses code (8 characters can't be guessed in 10 tries, but nobody gets more)."""
    gui, review = _gui(), _review()
    now = time.time()
    with _tries_lock:
        _tries[:] = [t for t in _tries if now - t < CODE_WINDOW]
        if len(_tries) >= CODE_TRIES:
            raise gui.Refused("Too many wrong codes: wait a few minutes, then make a new one (nuauto glasses pair).")
    name = " ".join(str(body.get("name") or "").split())[:40] or "glasses"
    key = review.pair(str(body.get("code") or ""), name, kind=review.GLASSES)
    if not key:
        with _tries_lock:
            _tries.append(now)
            if len(_tries) >= CODE_TRIES:
                review.drop_codes(review.GLASSES)
        raise gui.Refused("That code is wrong, used or expired (each works once, for 10 minutes). Make a new one: "
                          "nuauto glasses pair")
    return {"key": key, "name": name, "protocol": PROTOCOL}


def note_origin(device, origin):
    """The first Origin each glasses device sends, once in logs/review.log: where the installed app's page lives (the
    Even docs don't say), for docs/GLASSES.md."""
    mark = (device or {}).get("id"), origin
    if mark not in _origins:
        _origins.add(mark)
        _review()._log(f"glasses {(device or {}).get('name', '?')}: requests come from origin {origin or '(none)'}")


# ---------------------------------------------------------------- starting an assistant (the homelab's queue)

BACK = {"label": "Back", "local": "back"}
_queue_reading = threading.Lock()


def queue_soon(max_age=HOME_QUEUE_S, read=True):
    """The homelab's queue as last read (gui._queue: review.queue_view, two sheet reads), without waiting: read again
    behind it when older than max_age (read=False: never, and None once it is older). None before its first read."""
    gui = _gui()
    data, age = gui._queue["data"], gui.now() - gui._queue["at"]
    if read and (not data or age > max_age) and _queue_reading.acquire(blocking=False):
        def again():
            try:
                gui.queue_info(fresh=True)
            finally:
                _queue_reading.release()
        threading.Thread(target=again, daemon=True).start()
    if not data or "rows" not in data or (not read and age > max_age):
        return None
    return data


def offered(rows):
    """The queue rows the glasses show ([(key "tab-row", row)]: Start an assistant, its count on Home, the widget's).
    Never the laptop's (they don't start on the homelab), and no NUworks (co-op) rows while co-op updates are off
    (Settings > Jobs: you have your co-op; the Other jobs tab's internships stay). 2026-12-17, my request."""
    coops = config.coop_updates()
    return [(k, r) for k, r in rows if r.get("group") != "laptop" and (coops or not k.startswith("jobs-"))]


def ready_count(q):
    """How many of the rows the glasses show can start now (None before the queue's first read)."""
    return sum(1 for _, r in offered(q["rows"].items()) if r.get("start")) if q else None


def _queue_rows():
    """(the queue, the rows the glasses show in its order: [(key "tab-row", row)]: offered), or (a text screen, None)
    when it can't be had."""
    gui = _gui()
    if not gui.REMOTE:
        raise gui.NotFound()
    if not config.REMOTE_ASSIST:
        return {"title": "Start an assistant", "kind": "text", "actions": [BACK],
                "text": "The assistant on the homelab is off: the laptop's Settings > Homelab > NUauto on your "
                        "homelab."}, None
    q = gui.queue_info()
    if not q or q.get("error") or "rows" not in q:
        return {"title": "Start an assistant", "kind": "text", "actions": [BACK], "poll": START_POLL,
                "text": (q or {}).get("error") or "The queue can't be read now: it tries again in a moment."}, None
    return q, offered(sorted(q["rows"].items(), key=lambda kv: kv[1].get("order", 0)))


def start_list():
    """The rows an assistant can start on now (the page's Start now, under Company sites), and why the others wait; only
    the rows the glasses show (offered: not the laptop's, no co-ops while co-op updates are off)."""
    q, rows = _queue_rows()
    if rows is None:
        return q
    gui = _gui()
    slots, free = gui.assistants()["slots"], int(q.get("free") or 0)
    can = [(k, r) for k, r in rows if r.get("start")]
    later = [(k, r) for k, r in rows if not r.get("start") and r.get("group") != "running"]
    items = [] if free else [{"label": f"All {slots} assistants are working", "go": "waiting"}]
    items += [{"label": line(f"{r.get('company') or k}: {r.get('title') or ''}".rstrip(": ")), "go": f"start/{k}"}
              for k, r in can[:LIST_MAX - 2]]
    if later:
        items.append({"label": f"Not now: {len(later)} (why)", "go": "start/why"})
    if not items:
        return {"title": "Start an assistant", "kind": "text", "actions": [BACK], "poll": START_POLL,
                "text": "Nothing to start: no Approved company-site row waits for an assistant."
                        + ("" if config.coop_updates() else " (Co-op updates are off: NUworks rows aren't listed.)")}
    return {"title": f"Start an assistant | {free} of {slots} free", "kind": "menu", "items": unique(items),
            "poll": START_POLL}


def start_why():
    """Why the queue's other rows can't start now, by group (review.GROUPS)."""
    q, rows = _queue_rows()
    if rows is None:
        return q
    titles = {g["key"]: (g["title"], g.get("what") or "") for g in q.get("groups") or []}
    lines = []
    for key, (title, what) in titles.items():
        mine = [r for _, r in rows if r.get("group") == key and not r.get("start")]
        if key == "running" or not mine:
            continue
        lines += [("" if not lines else "\n") + f"{title.upper()}" + (f" ({what})" if what else "") + ":"]
        lines += [f"- {r.get('company') or '?'}: {r.get('text') or ''}" for r in mine]
    return {"title": "Not now", "kind": "text", "text": clip("\n".join(lines) or "Every row can start now.", TEXT_LONG),
            "actions": [BACK], "poll": START_POLL}


def start_row(k):
    """One queue row: what it is, where it stands; Start it now (after a Yes) when it can."""
    q, rows = _queue_rows()
    if rows is None:
        return q
    r = dict(rows).get(k)
    if not r:
        return gone("That row is no longer in the queue (not Approved now, or done).")
    tab, row = k.split("-")
    company = r.get("company") or "this job"
    lines = [company, r.get("title") or "", f"{'Other jobs' if tab == 'other' else 'NUworks'} tab, row {row}", "",
             f"Now: {r.get('text') or ''}"]
    actions = [BACK]
    if r.get("start"):
        lines += ["", "The assistant fills the application in on its site, in a browser on the homelab. Nothing is "
                      "submitted without your OK: it asks you first (Waiting on you)."]
        actions = [{"label": "Start it now", "act": {"do": "start", "tab": tab, "row": int(row)},
                    "confirm": line(f"Start an assistant on {company} now?")}, BACK]
    elif r.get("group") == "running":
        actions = [{"label": "Waiting on you", "go": "waiting"}, BACK]
    return {"title": line(f"Start: {company}", TITLE_MAX), "kind": "text", "text": clip("\n".join(lines), TEXT_LONG),
            "actions": actions, "poll": START_POLL}


def start_act(body):
    """Start it now: the page's own Start now (gui.remote_assist_start: a free slot, its job site free, the caps, its
    records), logged with the glasses' name."""
    gui = _gui()
    tab, row = body.get("tab"), body.get("row")
    if tab not in ("jobs", "other") or not str(row).isdigit():
        raise gui.Refused("Unknown row.")
    q = gui._queue["data"] or {}  # (its name, as last read: Start now reads the sheet itself)
    company = ((q.get("rows") or {}).get(f"{tab}-{row}") or {}).get("company") or "it"
    gui.remote_assist_start({"tab": tab, "row": row})
    return {"toast": line(f"Started {company}: it shows up in a few seconds", TOAST_MAX), "back": True}


# ---------------------------------------------------------------- the Dashboard widget and notifications

def clock():
    """Now, as "4:05 PM", New York time (remote.TZ: whatever clock nuauto-web runs on)."""
    from datetime import datetime
    try:
        from zoneinfo import ZoneInfo
        from nuauto import remote
        t = datetime.now(ZoneInfo(remote.TZ))
    except Exception:  # (no time zone data here: this machine's clock)
        t = datetime.now()
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def widget_out(head, main, items=(), foot=(), side=()):
    """The widget's boxes (glasses/widget/layout.json; the card: head, main, list and foot; expanded: head, main and
    list on the left, side on the right), in the glasses' font: a line under the top line, each line cut to its box's
    width (px), so none wraps and pushes the lines under it out of the box. list: 6 lines (the card shows 4)."""
    def box(lines, width, n):
        return clip("\n".join(fit(glyphs(x), width) for x in [x for x in lines if x][:n]), WIDGET_MAX) or " "
    return {"head": box([head, WIDGET_RULE], WIDGET_PX, 2), "main": box([main], WIDGET_PX, 1),
            "list": box(items, WIDGET_PX, 6), "foot": box(foot, WIDGET_PX, 2), "side": box(side, SIDE_PX, 9)}


def widget(body, rid=None):
    """The Dashboard widget's text (POST /api/glasses/widget {"token"}; docs/GLASSES.md, WIDGET), every minute while
    the Even app runs. A token that is no glasses device's (review.widget_device) gets how to link it, nothing else.
    Even's recipient id (rid, its X-EvenHub-Recipient-Id) is noted for those glasses: their notifications ask with it.
    Drawn by the glasses in their font, as an app from protocol 3 (its symbols)."""
    mode = _UNICODE.set(True)
    try:
        return _widget(body, rid)
    finally:
        _UNICODE.reset(mode)


def _widget(body, rid):
    gui, review = _gui(), _review()
    dev = review.widget_device(body.get("token"))
    if not dev:
        return widget_out("NUauto", "Not linked", ["Open NUauto in the Even app", "once: it links this widget."])
    if rid and RECIPIENT.fullmatch(rid) and (dev.get("recipients") or [])[:1] != [rid]:
        review.note_recipient(dev["hash"], rid)
    gui.APP.refresh_soon(WIDGET_SHEET_S)
    st = gui.state()
    waits = sorted(gui.waiting_sessions(), key=lambda x: ORDER.get(x.get("status"), 9))
    task = gui.APP.task
    asks = bool(task and task.state == "running" and task.question)
    n = len(waits) + asks
    c, ii = st.get("counts") or {}, st.get("internships") or {}
    a = gui.assistants()
    working = len(a["sessions"])
    ready = ready_count(queue_soon(WIDGET_QUEUE_S, read=False)) if config.REMOTE_ASSIST else None
    reviews = ([(c.get("review", 0), "co-ops")] if st.get("coop_updates", True) else []) + \
        ([(ii.get("review", 0), "internships")] if ii.get("on") else [])
    if n:
        main = f"\u25c6 {n} wait{'s' if n == 1 else ''} on you"
        items = (["Apply run: asks you"] if asks else []) + \
            [f"{x.get('company') or 'An assistant'}: {SHORT.get(x.get('status'), 'waits')}" for x in waits]
    else:
        main = "\u221a Nothing waits on you"
        items = [f"{k} {word} to review" for k, word in reviews] + \
            ([f"{working} assistant{'s' * (working != 1)} working"] if working else []) + \
            ([f"Start an assistant: {ready} ready"] if ready else [])
    numbers, short = widget_numbers(st)
    foot = numbers[:1] + ([task_line(task)] if task else numbers[1:2])
    # the expanded view's right column: what is left to review, the assistants, the run, then the numbers
    groups = [[f"{k} to review" for k, _ in reviews] if len(reviews) < 2 else
              ["To review:"] + [f"{bullet()}{k} {word}" for k, word in reviews],
              [f"Assistants: {working} of {a['slots']}"] + ([f"Start: {ready} ready"] if ready else []) +
              ([task_line(task)] if task else []),
              short]
    side = []
    for g in groups:
        side += ([SIDE_RULE] if side and g else []) + g
    return widget_out(f"NUauto{sep()}{clock()}", main, [bullet() + x for x in items], foot, side)


def widget_numbers(st):
    """The widget's numbers, (for the card, for the expanded view's narrow column): this week's applications and the
    total, of their limits; with co-op updates off there are none to count (2026-12-17, my request: "don't include the
    20 weekly 99 total limit"): the internships' (sent in the last 7 days, sent in all, approved: no limit there), as
    the page's Today card, or nothing (the Other jobs tab not read yet)."""
    if st.get("coop_updates", True):
        w = st.get("week") or {}
        week, total = f"Week {w.get('applied', 0)}/{w.get('max', 0)}", f"Total {w.get('total', 0)}/{w.get('max_total', 0)}"
        return [f"{week}{sep()}{total}"], [week, total]
    ii = st.get("internships") or {}
    if not (ii.get("on") and ii.get("rows")):
        return [], []
    week, sent, ok = ii.get("week", 0), ii.get("sent", 0), ii.get("approved", 0)
    return ([f"Sent: {week} this week{sep()}{sent} in all"] + ([f"Approved, to apply: {ok}"] if ok else []),
            [f"{week} sent this week", f"{sent} sent in all"] + ([f"Approved: {ok}"] if ok else []))


NOTIFY = {"approve": "Ready to submit: it waits for your OK (NUauto > Waiting on you).",
          "waiting": "It needs your answer (NUauto > Waiting on you).",
          "finish": "The session ended: did it go through? (NUauto > Waiting on you)",
          "prompt": "Claude Code asks something in its terminal: answer it on NUauto's page on your phone."}
_acked = {}
_acked_lock = threading.Lock()


def events():
    """What waits on you now, oldest first: [{"id", "title", "description"}]. An id stays the same while one thing
    waits (a session's Submit question, its question, its end question) and is new the next time."""
    gui, review = _gui(), _review()
    out = []
    t = gui.APP.task
    if t and t.state == "running" and t.question:
        q = t.question
        out.append((0.0, {"id": f"run-{t.id}-{q.get('id')}"[:200], "title": "Apply run",
                          "description": clip(f"It asks you: {question_label(q)} (NUauto > Waiting on you)", 900)}))
    for s in (review.sessions() if gui.REMOTE else []):
        word, _ = review.status(s)
        if word not in NOTIFY:
            continue
        a, att = s.get("approval") or {}, s.get("attention") or {}
        since = att.get("since") or a.get("since") or 0
        mark = f"{review.key(s)}|{word}|{a.get('id') if word == 'approve' else since}"
        company = s["state"].get("company") or s["info"].get("company") or "An assistant"
        out.append((float(since or 0), {"id": "s-" + hashlib.sha256(mark.encode()).hexdigest()[:24],
                                        "title": clip(glyphs(company), 100), "description": NOTIFY[word]}))
    return [e for _, e in sorted(out, key=lambda x: x[0])]


def notify(body, rid):
    """Even's notification poll (POST /api/glasses/notify {"receivedIds"}, X-EvenHub-Recipient-Id): the oldest thing
    waiting on you these glasses haven't taken yet, one at a time; nothing ({"notification": None}) for a recipient id
    no widget request brought (review.recipient_device), or when nothing new waits. What Even took (its receivedIds) is
    kept here: the same thing is not offered again while it waits."""
    if not rid or not RECIPIENT.fullmatch(rid) or not _review().recipient_device(rid):
        return {"notification": None}
    got = [x[:256] for x in (body.get("receivedIds") or [])[:64] if isinstance(x, str)] \
        if isinstance(body.get("receivedIds"), list) else []
    with _acked_lock:
        seen = _acked.setdefault(rid, [])
        seen += [x for x in got if x not in seen]
        del seen[:-NOTIFY_KEEP]
        done = set(seen)
    for e in events():
        if e["id"] not in done:
            return {"notification": {"available": True, **e}}
    return {"notification": None}


_https = {"at": 0.0, "host": None}


def https_host():
    """(homelab) This machine's Tailscale name (name.tailnet.ts.net), as `tailscale serve` answers HTTPS for it; None
    without Tailscale. Asked once an hour (after a failure: 10 minutes)."""
    if config.DEMO:  # (the demo never asks Tailscale: test_glasses names one)
        return os.environ.get("NUAUTO_DEMO_TS_NAME") or None
    if time.time() - _https["at"] < (3600 if _https["host"] else 600):
        return _https["host"]
    _https["at"] = time.time()
    try:
        r = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=5)
        name = str((json.loads(r.stdout or "{}").get("Self") or {}).get("DNSName") or "").rstrip(".").lower()
    except (OSError, ValueError, subprocess.TimeoutExpired, AttributeError):
        name = ""
    _https["host"] = name if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.ts\.net", name) else None
    return _https["host"]


def host_ok(host, https):
    """A glasses route's Host through Tailscale HTTPS: this machine's own Tailscale name (https), port 443 or none.
    (Only Tailscale gives out those names, and only this tailnet resolves it: no rebinding name can match.)"""
    h = str(host or "").lower()
    return bool(https) and h in (https, f"{https}:443")


# ---------------------------------------------------------------- command line (the laptop builds and serves the plugin)

def need(tool, why):
    path = shutil.which(tool)
    if not path:
        sys.exit(f"{tool} is not installed: {why} (docs/GLASSES.md, SETUP).")
    return path


def laptop_only(what):
    if config.FROZEN or not os.path.isdir(GLASSES_DIR):
        sys.exit(f"{what} needs NUauto's source checkout (its glasses/ folder): docs/GLASSES.md.")
    if config.IS_SERVER:
        sys.exit(f"{what} runs on your laptop; the homelab only serves the glasses' screens.")
    need("npm", "Node.js 22.13 or later builds the glasses app")


def tailscale_ip():
    """This computer's Tailscale address (the phone reaches it there)."""
    try:
        r = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        r = None
    ip = (r.stdout.split() or [""])[0] if r and r.returncode == 0 else ""
    if not re.fullmatch(r"100\.\d+\.\d+\.\d+", ip):
        sys.exit("Can't find this computer's Tailscale address (`tailscale ip -4`): is Tailscale up?")
    return ip


def homelab_base():
    """The homelab's NUauto page, as the glasses reach it: its Tailscale address (web_listen_host) and port."""
    try:
        host = _review().listen_host() if config.HAS_SERVER else ""
    except Exception:
        host = ""
    if not host:
        sys.exit("No homelab page to point the glasses at: set up NUauto on your homelab first (docs/REMOTE.md).")
    return f"http://{host}:{_review().PORT}"


def tailscale_name(ip):
    """The Tailscale name (name.tailnet.ts.net) of the machine at this Tailscale address, or None."""
    try:
        r = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=10)
        st = json.loads(r.stdout or "{}")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    for peer in [st.get("Self") or {}, *(st.get("Peer") or {}).values()]:
        if ip and ip in (peer.get("TailscaleIPs") or []):
            name = str(peer.get("DNSName") or "").rstrip(".").lower()
            return name if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.ts\.net", name) else None
    return None


def homelab_https(http_base):
    """The homelab's page through Tailscale HTTPS (`tailscale serve` there: docs/GLASSES.md, WIDGET), if it answers as
    NUauto's: (https://<its Tailscale name>, "") or (None, why not). An installed build's widget and notifications need
    HTTPS. local_config.json "glasses_https" names another address (another port, another proxy)."""
    import urllib.request
    own = str(config.LOCAL.get("glasses_https") or "").strip().rstrip("/")
    if own and not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d{1,5})?", own):
        sys.exit('local_config.json "glasses_https" must look like https://name.tailnet.ts.net (nothing after it).')
    name = None if own else tailscale_name(urlparse(http_base).hostname)
    if not own and not name:
        return None, "the homelab's Tailscale name wasn't found (tailscale status)"
    base = own or f"https://{name}"
    try:
        req = urllib.request.Request(base + "/api/glasses/widget", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=HTTPS_TIMEOUT) as r:
            ok = "main" in json.loads(r.read() or b"{}")
    except Exception as e:  # (no HTTPS there: refused, a certificate it doesn't have yet, the homelab's code older)
        return None, f"{base} does not answer as NUauto's page ({type(e).__name__})"
    return (base, "") if ok else (None, f"{base} answers, but not as NUauto's page")


def public_dir(name):
    """A fresh work/glasses/<name>: Vite's public files for one build or dev run (the widget's, made for one homelab
    address: never in glasses/, which is committed)."""
    path = os.path.join(config.WORK_DIR, "glasses", name)
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path)
    return path


def write_widget(public, base):
    """The Dashboard widget's files for this homelab address, in public/widget/ (Even reads them from the app's
    widget/ folder): glasses/widget/, its manifest's two endpoints pointed at base."""
    out = os.path.join(public, "widget")
    os.makedirs(out, exist_ok=True)
    for name in ("layout.json", "fixture.json", "manifest.json"):
        with open(os.path.join(WIDGET_DIR, name)) as f:
            data = json.load(f)
        if name == "manifest.json":
            data["data"]["endpoint"] = data["data"]["request"]["url"] = f"{base}/api/glasses/widget"
            data["notify"]["endpoint"] = f"{base}/api/glasses/notify"
        with open(os.path.join(out, name), "w") as f:
            json.dump(data, f, indent=2)


def package_id(manifest):
    """The app's id on Even Hub: ids are global and this repo is public, so a fork sets its own (local_config.json
    "glasses_package_id", reverse-DNS, lowercase)."""
    own = str(config.LOCAL.get("glasses_package_id") or "").strip()
    if own and not re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){2,}", own):
        sys.exit('local_config.json "glasses_package_id" must look like com.yourname.nuauto (lowercase).')
    return own or manifest["package_id"]


def npm_deps():
    """glasses/node_modules, installed (or brought in line with package-lock.json)."""
    lock, mods = os.path.join(GLASSES_DIR, "package-lock.json"), os.path.join(GLASSES_DIR, "node_modules")
    stamp = os.path.join(mods, ".package-lock.json")
    if not os.path.isdir(mods) or not os.path.exists(stamp) or os.path.getmtime(stamp) < os.path.getmtime(lock):
        subprocess.run(["npm", "ci", "--no-audit", "--no-fund"], cwd=GLASSES_DIR, check=True)


def start_demo(host, port, real_voice=False):
    """The demo homelab page (made-up data) on this computer, for the glasses to test against: (process, ready).
    real_voice: it writes what you say down with Whisper (voice.fake: else it only says what it heard)."""
    env = {**os.environ, "NUAUTO_DEMO_PACE": os.environ.get("NUAUTO_DEMO_PACE", "0.3")}
    if real_voice:
        env["NUAUTO_DEMO_VOICE"] = "1"
    p = subprocess.Popen(config.self_cmd("gui", "--demo", "--remote", "--no-open", "--listen", host, "--port",
                                         str(port)), stdout=subprocess.PIPE, text=True, env=env)
    ready = json.loads(p.stdout.readline() or "{}")
    if not ready.get("port"):
        p.terminate()
        sys.exit("The demo homelab page did not start (is that port free?).")
    return p, ready


def stop_all(procs):
    for p in procs:
        if p.poll() is None:
            p.terminate()
    for p in procs:
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()


def build(demo=False):
    """glasses/ built for the homelab's page (or, demo, this computer's demo page) and packed for Even Hub:
    work/glasses/nuauto-<version>[-demo].ehpk, with its app.json (the page's address in the network whitelist: written
    here, never committed)."""
    laptop_only("Building the glasses app")
    need("evenhub", "npm i -g @evenrealities/evenhub-cli packs the app")
    http = f"http://{tailscale_ip()}:{DEMO_PORT}" if demo else homelab_base()
    https, why = (None, "a demo build has none (the demo page has no HTTPS)") if demo else homelab_https(http)
    base, public = https or http, public_dir("public")
    if https:
        write_widget(public, https)
    npm_deps()
    env = {**os.environ, "VITE_NUAUTO_BASE": base, "NUAUTO_PUBLIC_DIR": public}
    if https:
        env["VITE_NUAUTO_ALIAS"] = http  # (the key from pairing with the http address carries over: app.ts start)
    subprocess.run(["npm", "run", "build"], cwd=GLASSES_DIR, check=True, env=env)
    with open(os.path.join(GLASSES_DIR, "package.json")) as f:
        pkg = json.load(f)
    version, sdk = pkg["version"], pkg["dependencies"]["@evenrealities/even_hub_sdk"]
    with open(os.path.join(GLASSES_DIR, "app.template.json")) as f:
        manifest = json.load(f)
    manifest["version"], manifest["package_id"] = version, package_id(manifest)
    for p in manifest.get("permissions") or []:
        if p.get("name") == "network":
            p["whitelist"] = [base]
    out = os.path.join(config.WORK_DIR, "glasses")
    os.makedirs(out, exist_ok=True)
    app_json = os.path.join(out, "app.json")
    with open(app_json, "w") as f:
        json.dump(manifest, f, indent=2)
    ehpk = os.path.join(out, f"nuauto-{version}{'-demo' if demo else ''}.ehpk")
    subprocess.run(["evenhub", "pack", app_json, os.path.join(GLASSES_DIR, "dist"), "-o", ehpk, "--sdk-ver", sdk],
                   check=True)
    pid, q = manifest["package_id"], shlex.quote(ehpk)
    print(f"\nBuilt {ehpk}\n  for {base}" + (" (the demo page: `nuauto glasses dev --demo` serves it)" if demo else "")
          + ("\n  with its Dashboard widget and notifications" if https else
             f"\n  without its Dashboard widget and notifications: {why}. An installed widget needs HTTPS: "
             "docs/GLASSES.md, WIDGET.")
          + "\nUpload it to your Even Hub account (only you can install it; docs/GLASSES.md, INSTALL):\n"
          "  evenhub login     (once)\n"
          f"  evenhub create {q} --package-id {pid} --name NUauto --tagline \"NUauto on your glasses\"   (the first time)\n"
          f"  evenhub upload {q} --package-id {pid} -m \"what changed\"                                 (after that)\n"
          "Then in the Even app: Me > Apps > Private builds > Install. To keep it running with the phone locked, make it\n"
          f"a beta with yourself as its tester: evenhub promote {version} --package-id {pid} --to beta, then\n"
          f"evenhub testers add <your Even account email> --package-id {pid}, and accept the invite.")


def dev(demo=False, sim=False, real_voice=False):
    """The plugin's dev server (Vite) for the Even app's Scan QR over Tailscale (sim: on this computer, in Even's
    simulator), against the homelab's page or (demo) a demo page started here. Ctrl+C stops everything."""
    laptop_only("Serving the glasses app")
    host = "127.0.0.1" if sim else tailscale_ip()
    procs = []
    try:
        code = None
        if demo:
            p, ready = start_demo(host, DEMO_PORT, real_voice)
            procs.append(p)
            base, code = f"http://{host}:{ready['port']}", ready.get("glasses_code")
        else:
            base = homelab_base()
        npm_deps()
        public = public_dir("public-dev")
        write_widget(public, base)  # (the preview's widget may use http: Even Hub > Developer hub > Widget preview)
        procs.append(subprocess.Popen(["npm", "run", "dev", "--", "--host", host, "--port", str(DEV_PORT),
                                       "--strictPort"], cwd=GLASSES_DIR,
                                      env={**os.environ, "VITE_NUAUTO_BASE": base, "NUAUTO_PUBLIC_DIR": public}))
        time.sleep(3)
        url = f"http://{host}:{DEV_PORT}/"
        if code:  # (demo: the app pairs itself with the demo page's one-time code)
            url += "?" + urlencode({"base": base, "pair": code})
        if sim:
            need("evenhub-simulator", "npm i -g @evenrealities/evenhub-simulator shows the glasses on this computer")
            procs.append(subprocess.Popen(["evenhub-simulator", url, "--automation-port", str(SIM_PORT)]))
        else:
            need("evenhub", "npm i -g @evenrealities/evenhub-cli prints the QR")
            subprocess.run(["evenhub", "qr", "--url", url])
            print("In the Even app: Even Hub > (developer) Scan QR. The phone must be on Tailscale.\n"
                  "Its Dashboard widget: Even Hub > your profile > Developer hub > Widget preview > Add to Dashboard "
                  "(notifications reach only an installed build).")
        print(f"\nThe glasses app: {url}\nIts NUauto page: {base}" + (" (demo: made-up data)" if demo else ""))
        print("It pairs itself with the demo page." if code else
              "Pairing: `nuauto glasses pair` makes a code; type it on the phone, in NUauto's page there.")
        if sim:
            print(f"The simulator's automation API: http://127.0.0.1:{SIM_PORT} (its README)")
        print("Ctrl+C stops it.")
        while all(p.poll() is None for p in procs):
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        stop_all(procs)


def pair_cli(argv):
    name = " ".join(a for a in argv if not a.startswith("-")) or "glasses"
    if not config.IS_SERVER:  # the laptop: the code is made where the devices live
        if not config.HAS_SERVER:
            sys.exit("The glasses talk to NUauto's page on your homelab: set that up first (docs/REMOTE.md).")
        from nuauto import sync
        sys.exit(sync.ssh(f"cd {shlex.quote(config.SERVER_DIR)} && .venv/bin/nuauto glasses pair " + shlex.quote(name)))
    if not config.REMOTE_APP:
        sys.exit("Turn on NUauto on your homelab first: the laptop's Settings > Homelab > NUauto on your homelab.")
    code = _review().make_code(name)
    print(f"Glasses pairing code: {code}\n  (once, within {_review().PAIR_TTL // 60} minutes) In the Even app, open "
          "NUauto: its page on the phone asks for it.")


def main(argv):
    cmd, rest = (argv[0] if argv else ""), argv[1:]
    if cmd == "pair":
        return pair_cli(rest)
    if cmd == "build":
        return build(demo="--demo" in rest)
    if cmd in ("dev", "sim"):
        return dev(demo="--demo" in rest, sim=cmd == "sim", real_voice="--voice" in rest)
    if cmd == "voice":
        return voice.main(rest)
    sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
