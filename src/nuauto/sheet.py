"""Sheet module: read Approved rows, update Status/Notes/Date, enforce limits.

Run `nuauto sheet status` to see the Approved rows and the weekly count.
`nuauto sheet add|move|remove ...`: add, move or remove a job by hand (manage.py).
"""
import hashlib
import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import urlparse

import gspread
from google.auth.exceptions import RefreshError

from nuauto import config

HEADERS = ["URL", "Company", "Title", "Status", "Notes", "Date"]
STATUSES = ["Proposed", "Approved", "Applied", "Failed", "Needs Human", "Interview", "Interview 2", "Accepted", "Rejected"]
# An application went out: Applied, and what you heard back (my request, 2026-10-16; Interview 2026-10-28; Interview 2, a
# second-round interview, 2026-11-16). All count toward the limits.
SENT = ("Applied", "Interview", "Interview 2", "Accepted", "Rejected")
OUTCOMES = ("Interview", "Interview 2", "Accepted", "Rejected")
MAX_PER_WEEK = 11  # the default weekly cap (raised from 8 on 2026-10-03); local_config "max_per_week" changes it
MAX_PER_WEEK_CEILING = 30  # the most a setting may ask for
MAX_TOTAL = 99     # CLAUDE.md says "under 100"
DATE_FMT = "%Y-%m-%d"

COL = {name: i + 1 for i, name in enumerate(HEADERS)}  # 1-based sheet columns


class SheetError(Exception):
    """Something about the sheet is unexpected. Stop and ask the human."""


class LimitReached(SheetError):
    pass


@dataclass
class Row:
    number: int  # 1-based sheet row
    url: str
    company: str
    title: str
    status: str
    notes: str
    date: str


def parse_rows(values):
    """Turn raw sheet values (header row first) into Row objects."""
    if not values or [c.strip() for c in values[0][: len(HEADERS)]] != HEADERS:
        raise SheetError(f"Row 1 must be exactly {HEADERS}. Did the sheet change?")
    rows = []
    for i, raw in enumerate(values[1:], start=2):
        cells = [c.strip() for c in raw] + [""] * (len(HEADERS) - len(raw))
        if not any(cells):
            continue
        row = Row(i, *cells[: len(HEADERS)])
        if row.status and row.status not in STATUSES:
            raise SheetError(f"Row {i}: unknown Status {row.status!r}.")
        rows.append(row)
    return rows


REAPPLY_MARK = "Re-apply with the new resume"  # in the Notes of a sent row you withdrew on NUworks to send it again


def reapplying(r):
    """A sent row on its way to being sent again with the new resume (mark_reapply): Approved (or stopped on the way,
    Needs Human), its Date still the day it first went out. It is the same application, so it still counts toward both
    limits as it did, and sending it again never adds to them (decided 2026-10-28)."""
    return r.status in ("Approved", "Needs Human") and REAPPLY_MARK in r.notes


def counted(r):
    return r.status in SENT or reapplying(r)


def applied_dates(rows):
    """Dates of all sent rows (Applied, Interview, Interview 2, Accepted, Rejected; and those being re-applied: reapplying). A missing or odd
    date is an error, not a guess."""
    dates = []
    for r in rows:
        if not counted(r):
            continue
        try:
            dates.append(datetime.strptime(r.date, DATE_FMT).date())
        except ValueError:
            raise SheetError(f"Row {r.number} is {r.status} but its Date is {repr(r.date) if r.date else 'empty'}: "
                             "put the day you applied there, as YYYY-MM-DD.")
    return dates


def max_per_week():
    """The weekly cap: local_config "max_per_week" (a whole number from 1 to MAX_PER_WEEK_CEILING), else the
    default. Anything else in the file (text, 0, 500) is ignored: the default applies."""
    v = config.LOCAL.get("max_per_week")
    if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= MAX_PER_WEEK_CEILING:
        return v
    return MAX_PER_WEEK


def week_window(today=None):
    """(first day that counts for this week's cap, a label). With local_config week_start: fixed 7-day weeks
    from that day (week_start, +7, +14...). Before that day, or without it: the last 7 days."""
    today = today or date.today()
    start = config.WEEK_START
    if start and today >= start:
        first = start + timedelta(days=7 * ((today - start).days // 7))
        return first, f"this week (since {first:%a %b} {first.day})"
    return today - timedelta(days=6), "in the last 7 days"


def week_count(dates, today=None):
    today = today or date.today()
    first, _ = week_window(today)
    return sum(1 for d in dates if first <= d <= today)


INTERVIEWED = ("Interview", "Interview 2", "Accepted")  # had an interview (an accepted one too; insights.INTERVIEWED)


def tab_summary(rows, today=None):
    """A sheet tab at a glance (the Other jobs tab's internships: Today's card, the morning message; no cap there): sent
    rows (SENT), sent in the last 7 days (by their Date), interviews (INTERVIEWED), Approved rows waiting."""
    today = today or date.today()

    def recent(r):
        try:
            return 0 <= (today - datetime.strptime(r.date, DATE_FMT).date()).days <= 6
        except ValueError:
            return False
    sent = [r for r in rows or [] if r.status in SENT]
    return {"sent": len(sent), "week": sum(1 for r in sent if recent(r)),
            "interviews": sum(1 for r in sent if r.status in INTERVIEWED),
            "approved": sum(1 for r in rows or [] if r.status == "Approved")}


APPLICATIONS = "applications.json"  # data/: what NUworks said about each sent row (jobs.check_applications)


def fingerprint(row):
    """A sent row as it is now (its link, notes, date): NUworks' answer about it holds only while these are the same."""
    return hashlib.sha256(f"{row.url}\n{row.notes}\n{row.date}".encode()).hexdigest()[:16]


def nuworks_seen():
    """{job id: {"applied", "status", "expired", "interviewing", "hiring", "interviewing_since", "interviewing_ended",
    "filled_since", "checked", "row", "fingerprint"}} (jobs.application_answer): NUworks' answers from the last check
    (the twice-daily update); {} when there is none (or it can't be read)."""
    try:
        with open(os.path.join(config.DATA_DIR, APPLICATIONS)) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def not_on_nuworks(rows, seen=None):
    """Row numbers of the sent rows NUworks says it has no application for (a company-site application whose NUworks
    side never went out, one marked by hand). Only an answer given about the row as it is now counts (fingerprint:
    a row sent, changed or re-dated since is still counted until the next check). Every other sent row counts."""
    from nuauto import jobs
    seen = nuworks_seen() if seen is None else seen
    out = set()
    for r in rows:
        s = seen.get(jobs.job_id(r.url)) if r.status in SENT and r.url else None
        if s and s.get("applied") is False and s.get("fingerprint") == fingerprint(r):
            out.add(r.number)
    return out


def rejected_not_withdrawn(rows, seen=None):
    """The Rejected rows of the NUworks tab whose application NUworks still has (the last check, about the row as it is
    now): you haven't withdrawn it there, so it still counts toward the total. Never asked = not listed."""
    from nuauto import jobs
    seen = nuworks_seen() if seen is None else seen
    out = []
    for r in rows:
        s = seen.get(jobs.job_id(r.url)) if r.status == "Rejected" and r.url else None
        if s and s.get("applied") and s.get("fingerprint") == fingerprint(r):
            out.append(r)
    return out


def maybe_filled(rows, seen=None):
    """[(row, "filled" | "stopped interviewing")]: the Applied rows of the NUworks tab whose job looks done hiring
    at the last check (jobs.application_answer: its Hiring Status is Filled, or it was interviewing and isn't any
    more) while NUworks still has your application (about the row as it is now). If you haven't heard back,
    withdrawing there frees its place in the total. Never asked = not listed."""
    from nuauto import jobs
    seen = nuworks_seen() if seen is None else seen
    out = []
    for r in rows:
        s = seen.get(jobs.job_id(r.url)) if r.status == "Applied" and r.url else None
        if s and s.get("applied") and s.get("fingerprint") == fingerprint(r):
            if s.get("filled_since"):
                out.append((r, "filled"))
            elif s.get("interviewing_ended"):
                out.append((r, "stopped interviewing"))
    return out


def total_count(rows, seen=None):
    """What counts toward the total limit: the sent rows NUworks has (or hasn't been asked about yet). The NUworks tab's
    rows only (the Other jobs tab has no limits). Until 2026-10-16 every Applied row counted, also those never sent
    on NUworks. A row being re-applied (reapplying) counts as it did when it was sent."""
    return sum(1 for r in rows if counted(r)) - len(not_on_nuworks(rows, seen))


def check_limits(rows, today=None, seen=None):
    today = today or date.today()
    dates = applied_dates(rows)
    week = week_count(dates, today)
    cap = max_per_week()
    total = total_count(rows, seen)
    if week >= cap:
        raise LimitReached(f"Weekly limit reached: {week} applied {week_window(today)[1]} (max {cap}).")
    if total >= MAX_TOTAL:
        raise LimitReached(f"Total limit reached: {total} applications on NUworks (max {MAX_TOTAL}).")
    return week, total


def approved(rows):
    return [r for r in rows if r.status == "Approved"]


class NotLoggedIn(SheetError):
    """No Google login, or it expired, and we may not open Google's login page here."""


def client(interactive=True):
    """A gspread client. interactive=False (health checks, the GUI, the homelab): never opens Google's login page;
    raises NotLoggedIn instead. Demo mode: a fake sheet in the demo folder (demo.py)."""
    if config.DEMO:
        from nuauto import demo
        return demo.FakeClient(interactive)
    if not os.path.exists(config.TOKEN_PATH):
        if config.IS_SERVER:
            # no browser on the homelab: never start Google's login flow there (it would wait forever)
            raise NotLoggedIn("No Google token on the homelab. Log in on the laptop; the next nuauto command syncs it.")
        if not interactive:
            raise NotLoggedIn("Not logged in to Google yet.")
    # Google allows about 60 sheet reads a minute: a burst (approving several jobs, two assistants starting) waits and
    # tries again (2, 4, 8... s, up to about 2 minutes) instead of failing.
    if not interactive:
        from google.oauth2.credentials import Credentials
        config.lock_token()
        return gspread.Client(auth=Credentials.from_authorized_user_file(config.TOKEN_PATH), http_client=HTTPClient)
    fresh = not os.path.exists(config.TOKEN_PATH)  # gspread will open the browser for a Google login
    if fresh:
        from nuauto import window
        window.quiet_webbrowser()
    gc = gspread.oauth(
        scopes=config.WRITE_SCOPES,
        credentials_filename=config.find_client_json(),
        authorized_user_filename=config.TOKEN_PATH,
        http_client=HTTPClient,
    )
    config.lock_token()
    if fresh:
        with open(config.GOOGLE_LOGIN_PATH, "w") as f:
            f.write(date.today().isoformat() + "\n")
    return gc


class HTTPClient(gspread.BackOffHTTPClient):
    """gspread's waiting client; a request Google refuses as unknown (a tab renamed or deleted, the sheet gone) or a login
    that can't be renewed also forgets the opened sheet (OPEN), so the next call opens it again."""

    def request(self, *args, **kwargs):
        try:
            return super().request(*args, **kwargs)
        except gspread.exceptions.APIError as e:
            if e.code in (400, 404):
                forget()
            raise
        except RefreshError:
            forget()
            raise


# The opened spreadsheet and its tabs, kept for OPEN_FOR seconds: opening costs two trips to Google before the rows
# (about 0.5 s), every screen of the GUI reads the sheet, and one client keeps its connection open. Rows are always read
# fresh. Opened again when the sheet ID or the Google login (its files) changes, when the login's access token is
# about to expire (renewing it happens only in spreadsheet(), where an expired login is NotLoggedIn), or after a refused
# request (HTTPClient). A tab keeps the one it was opened as: dragging tabs around never makes it another tab.
OPEN_FOR = 300
OPEN = {}
_open_lock = threading.Lock()


def forget():
    """Open the sheet again on the next call (NUauto renamed, added or removed a tab; a request was refused)."""
    with _open_lock:
        OPEN.clear()


def _login_key():
    out = [config.SHEET_ID]
    for p in (config.TOKEN_PATH, config.GOOGLE_LOGIN_PATH):
        try:
            st = os.stat(p)
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def _opened(name):
    """The kept spreadsheet (name "book") or tab ("main", "other"), or None."""
    with _open_lock:
        if not OPEN or OPEN["key"] != _login_key() or time.monotonic() - OPEN["at"] > OPEN_FOR:
            OPEN.clear()
            return None
        creds = getattr(getattr(OPEN["book"], "client", None), "auth", None)  # (demo mode's fake sheet has none)
        if creds is not None and not creds.valid:
            OPEN.clear()
            return None
        return OPEN.get(name)


def _keep(name, value):
    with _open_lock:
        if name == "book":
            OPEN.clear()
            OPEN.update(key=_login_key(), at=time.monotonic(), book=value)
        elif OPEN.get("book") is not None:
            OPEN[name] = value
    return value


def spreadsheet(interactive=True):
    sh = _opened("book")
    if sh is not None:
        return sh
    try:
        sh = client(interactive and not config.IS_SERVER).open_by_key(config.SHEET_ID)
    except RefreshError:
        if config.IS_SERVER:
            raise NotLoggedIn("Google login expired. On the laptop run: nuauto login google")
        if not interactive:
            raise NotLoggedIn(f"Google login expired (it lasts {config.GOOGLE_LOGIN_DAYS} days).")
        print(f"Google login expired (it lasts {config.GOOGLE_LOGIN_DAYS} days). Opening the browser to log in again...")
        os.remove(config.TOKEN_PATH)
        return spreadsheet()
    return _keep("book", sh)


def open_worksheet(interactive=True):
    """The main tab (the first one): NUworks jobs only."""
    ws = _opened("main")
    if ws is not None:
        return ws
    ws = spreadsheet(interactive).sheet1
    if ws.title == OTHER_TAB:
        raise SheetError(f"The first tab is {OTHER_TAB!r}. Drag your NUworks tab back to the first place.")
    return _keep("main", ws)


OTHER_TAB = "Other jobs"  # jobs that are not on NUworks (nuauto assist other): same columns, no weekly or total cap


class NoOtherTab(SheetError):
    """The sheet has no Other jobs tab yet."""


def open_other(interactive=True, create=False):
    """The Other jobs tab. create=True makes it (headers, Status dropdown, styling) if the sheet has none yet;
    else a missing tab is a SheetError."""
    ws = _opened("other")
    if ws is not None:
        return ws
    sh = spreadsheet(interactive)
    try:
        return _keep("other", sh.worksheet(OTHER_TAB))
    except gspread.exceptions.WorksheetNotFound:
        if not create:
            raise NoOtherTab(f"No {OTHER_TAB!r} tab yet: add a job to it (NUauto's Sheet screen, or "
                             "nuauto assist other add <url> <company> <title>).")
    from nuauto import setup_sheet
    ws = sh.add_worksheet(title=OTHER_TAB, rows=setup_sheet.LAST_ROW, cols=len(HEADERS))
    setup_sheet.setup(sh, ws, title=OTHER_TAB)
    return _keep("other", ws)


SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets"


def create_sheet(title="NUauto jobs"):
    """A new, empty spreadsheet in your Google Drive; returns its ID. Uses the Sheets API itself (gspread's create()
    needs the Drive API, which this project never enables)."""
    gc = client(interactive=False)
    r = gc.http_client.request("post", SHEETS_API, json={"properties": {"title": title}})
    return r.json()["spreadsheetId"]


def google_login_age():
    """Days since the last Google login, or None if unknown."""
    try:
        with open(config.GOOGLE_LOGIN_PATH) as f:
            return (date.today() - date.fromisoformat(f.read().strip())).days
    except (OSError, ValueError):
        return None


def google_login():
    """Fresh Google login now (resets the 7-day clock). Before a sheet is chosen (first setup) it only logs in."""
    if os.path.exists(config.TOKEN_PATH):
        os.remove(config.TOKEN_PATH)
    if config.SHEET_ID in ("", "YOUR_GOOGLE_SHEET_ID"):
        client()
    else:
        open_worksheet()
    print("Google login done.")


def read_rows(ws):
    try:
        return parse_rows(ws.get_all_values())
    except gspread.exceptions.APIError as e:
        # a kept tab renamed or deleted since it was opened: open it again, once
        if e.code != 400:
            raise
        forget()
        return parse_rows((open_other if ws.title == OTHER_TAB else open_worksheet)(interactive=False).get_all_values())


def set_status(ws, row_number, status, notes=None, applied_date=None):
    """Move an Approved row to Applied / Failed / Needs Human.

    Re-reads the row first so we only ever change a row that is still Approved.
    Setting Applied re-checks the limits and always stamps today's date. A row being re-applied (reapplying) keeps its
    first date and needs no limit check; new notes keep its re-apply mark (reapply_tail).
    """
    if status not in ("Applied", "Failed", "Needs Human"):
        raise SheetError(f"set_status only moves rows to Applied, Failed or Needs Human, not {status!r}.")
    rows = read_rows(ws)
    current = next((r for r in rows if r.number == row_number), None)
    if current is None or current.status != "Approved":
        raise SheetError(f"Row {row_number} is not Approved. Refusing to change it.")
    if reapplying(current):
        applied_date = None  # the Date cell keeps the day it first went out
        if notes is not None and status != "Applied":
            notes = reapply_tail(current, notes)
    elif status == "Applied":
        check_limits(rows)
        applied_date = applied_date or date.today()
    ws.update(
        range_name=f"D{row_number}:F{row_number}",
        values=[[
            status,
            notes if notes is not None else current.notes,
            applied_date.strftime(DATE_FMT) if applied_date else current.date,
        ]],
        value_input_option="RAW",
    )


SUBMIT_MARK = "SUBMIT CLICKED - confirm the outcome on NUworks"


def mark_submit_started(ws, row_number):
    """Call right BEFORE clicking Submit. If anything dies afterwards, the row
    reads Needs Human instead of Approved, so it can never be sent twice."""
    set_status(ws, row_number, "Needs Human", notes=f"{SUBMIT_MARK} ({datetime.now():%Y-%m-%d %H:%M})")


def resolve_submit(ws, row_number, status, notes=""):
    """After a Submit click: move a marked row to Applied / Failed / Needs Human.
    No limit check here: the application has already gone out."""
    if status not in ("Applied", "Failed", "Needs Human"):
        raise SheetError(f"Cannot resolve a submit to {status!r}.")
    current = next((r for r in read_rows(ws) if r.number == row_number), None)
    if current is None or current.status != "Needs Human" or not current.notes.startswith(SUBMIT_MARK):
        raise SheetError(f"Row {row_number} is not waiting on a submit result. Refusing to change it.")
    day = date.today().strftime(DATE_FMT) if status == "Applied" else ""
    if reapplying(current):  # sent again: the same application, dated the day it first went out
        day = current.date
        notes = f"{reapplied(current)} {notes}".strip() if status == "Applied" else reapply_tail(current, notes)
    ws.update(
        range_name=f"D{row_number}:F{row_number}",
        values=[[status, notes, day]],
        value_input_option="RAW",
    )


def reapply_tail(current, notes):
    """New notes for a row being re-applied (reapplying) that stopped on the way: they keep its mark, so it still counts
    as the application it was and its first date stays."""
    return f"{notes} | {REAPPLY_MARK} (first sent {current.date})."


def reapplied(current):
    return f"Re-applied {date.today():%Y-%m-%d} with the new resume (first sent {current.date})."


def mark_reapply(ws, row_number, url):
    """Send this application again with your new resume (Apply withdraws it on NUworks first: apply.withdraw_first): the
    Applied row goes back to Approved with REAPPLY_MARK in front of its Notes. Its Date stays the day it first went out, so it keeps
    counting toward both limits as before, and Apply sends it even past the weekly limit (reapplying). Only an Applied
    row of the NUworks tab (a NUworks job link) still holding this job. Undo: undo_reapply."""
    current = _row_for(ws, row_number, url)
    if getattr(ws, "title", None) == OTHER_TAB or urlparse(url).hostname not in config.ALLOWED_HOSTS:
        raise SheetError("Only a NUworks application can be re-applied.")
    if current.status != "Applied":
        raise SheetError(f"Row {row_number} is {current.status or 'empty'}: only an Applied row can be re-applied.")
    applied_dates([current])  # a sent row without a proper date would stop counting: refuse it
    why = reapply_refused(current)
    if why:
        raise SheetError(f"Row {row_number}: not re-applied, {why} (NUworks, the last check): your first application stays.")
    ws.update(range_name=f"D{row_number}:F{row_number}",
              values=[["Approved", f"{REAPPLY_MARK} (first sent {current.date}). {current.notes}".strip(), current.date]],
              value_input_option="RAW")


def reapply_refused(row, seen=None):
    """Why the last NUworks check (data/applications.json, the twice-daily update) says not to re-apply this row's job, or
    None: re-apply only where nothing has started (your call, 2026-10-28). Apply reads the job again right before it
    withdraws (apply.keep_first); this catches what is known already, when you mark it."""
    from nuauto import jobs
    s = (nuworks_seen() if seen is None else seen).get(jobs.job_id(row.url))
    if not s:
        return None
    if s.get("expired"):
        return "its posting has closed"
    if s.get("interviewing") or s.get("hiring") == "Interviewing":
        return "the employer is interviewing"
    if s.get("hiring") not in (None, "Available"):
        return f"its Hiring Status is {s['hiring']}"
    return None


def undo_reapply(ws, row_number, url):
    """Undo mark_reapply before it was sent again: back to Applied, its notes and date as they were."""
    current = _row_for(ws, row_number, url)
    if current.status != "Approved" or not current.notes.startswith(REAPPLY_MARK):
        raise SheetError(f"Row {row_number} is not waiting to be re-applied.")
    rest = current.notes.split("). ", 1)[1] if "). " in current.notes else ""
    ws.update(range_name=f"D{row_number}:F{row_number}", values=[["Applied", rest, current.date]],
              value_input_option="RAW")


SITE_MARK = "ALSO APPLY ON COMPANY SITE"   # Notes prefix on Applied rows whose company site still needs an application


def _row_for(ws, row_number, url):
    """The row, but only if it still holds this job (rows can shift if someone edits the sheet)."""
    current = next((r for r in read_rows(ws) if r.number == row_number), None)
    if current is None or current.url != url:
        raise SheetError(f"Row {row_number} no longer holds that job. Refusing to change it.")
    return current


def append_note(ws, row_number, url, text):
    """Add text to a sent row's Notes (e.g. the NUworks-side outcome after nuauto assist)."""
    current = _row_for(ws, row_number, url)
    if current.status not in SENT:
        raise SheetError(f"Row {row_number} is not Applied. Refusing to change its notes.")
    ws.update(range_name=f"E{row_number}", values=[[f"{current.notes} {text}".strip()]], value_input_option="RAW")


def mark_on_laptop(ws, row_number, url, why=""):
    """An Approved / Needs Human row the homelab's assistant can't do (the site refused its browser; a job site it leaves
    to the laptop, assist.LAPTOP_SITES), or an Applied one still owing its company site: a mark at the end of its Notes
    (assist.LAPTOP_MARK), so the homelab never starts it again and you see it is yours, on the laptop. Nothing else
    changes; once there, the mark is kept."""
    from nuauto import assist
    _mark_end(ws, row_number, url, assist.LAPTOP_MARK, why, site_owed=True)


def mark_free_response(ws, row_number, url):
    """A row whose application asks for answers in your own words (you ended its assistant with "End: requires
    free-response", 2026-11-06, your request): a mark at the end of its Notes (assist.FREE_MARK); the app shows it as a
    "free-response" tag, so you know which jobs need more effort and can start the assistant on them again later.
    Nothing else changes (the row stays where it was); once there, the mark is kept."""
    from nuauto import assist
    _mark_end(ws, row_number, url, assist.FREE_MARK, "", site_owed=True)


def _mark_end(ws, row_number, url, mark, why, site_owed=False):
    """mark (with why) at the end of an Approved / Needs Human row's Notes (site_owed: also an Applied row still owing
    its company site, whose Notes keep starting with SITE_MARK). Once there, never twice."""
    current = _row_for(ws, row_number, url)
    owed = site_owed and current.status == "Applied" and current.notes.startswith(SITE_MARK)
    if current.status not in ("Approved", "Needs Human") and not owed:
        raise SheetError(f"Row {row_number} is {current.status or 'empty'}: nothing to mark.")
    if mark in current.notes:
        return
    text = f"{current.notes} | {mark}" + (f" ({why})" if why else "")
    ws.update(range_name=f"E{row_number}", values=[[text.strip(" |")]], value_input_option="RAW")


def mark_site_done(ws, row_number, url):
    """Applied row whose company-site application is now done: replace the SITE_MARK note."""
    current = _row_for(ws, row_number, url)
    if current.status != "Applied" or not current.notes.startswith(SITE_MARK):
        raise SheetError(f"Row {row_number} is not waiting on a company-site application.")
    rest = current.notes.split("). ", 1)[1] if "). " in current.notes else ""
    ws.update(range_name=f"E{row_number}", values=[[f"Company site: done {date.today():%Y-%m-%d}. {rest}".strip()]],
              value_input_option="RAW")


def mark_applied_by_hand(ws, row_number, url, how="by hand"):
    """You applied yourself (e.g. an external job that went to Needs Human): Applied, dated today (a row being
    re-applied: the day it first went out). No limit check: the application has already gone out."""
    current = _row_for(ws, row_number, url)
    if current.status in SENT:
        raise SheetError(f"Row {row_number} is already {current.status}.")
    again = reapplying(current)
    notes = f"{reapplied(current)} Applied {how}." if again else f"Applied {how}. {current.notes}".strip()
    ws.update(range_name=f"D{row_number}:F{row_number}",
              values=[["Applied", notes, current.date if again else date.today().strftime(DATE_FMT)]],
              value_input_option="RAW")


def set_outcome(ws, row_number, url, outcome):
    """What you heard back on a sent row: Interview, Interview 2, Accepted or Rejected (or back to Applied, a mark undone). Its date stays (the
    day it went out: it still counts that week); a note says when you marked it. Only a sent row still holding this job."""
    if outcome not in SENT:
        raise SheetError(f"Unknown outcome {outcome!r}.")
    current = _row_for(ws, row_number, url)
    if current.status not in SENT:
        raise SheetError(f"Row {row_number} is {current.status or 'empty'}: only a sent application gets an outcome.")
    if current.status == outcome:
        return
    notes = current.notes if outcome == "Applied" else f"{outcome} (marked {date.today():%Y-%m-%d}). {current.notes}".strip()
    ws.update(range_name=f"D{row_number}:F{row_number}", values=[[outcome, notes, current.date]], value_input_option="RAW")


DROP_MARK = "Dropped"   # Notes prefix of a row you chose not to apply to (drop)
DROP_REASONS = {"closed": "the posting has closed", "duplicate": "a duplicate of another row",
                "location": "the location doesn't work", "other": "not applying",
                "withdrawn": "you withdrew the application"}  # (only this one on a sent row: drop)
WITHDRAWN_FROM = ("Applied", "Interview", "Interview 2")  # sent rows a withdrawn application is dropped from


def drop(ws, row_number, url, why="other", said=""):
    """You won't apply to this one (closed, a duplicate, a bad location...): Failed, Notes "Dropped <date>: <reason>."
    in front. It leaves every queue (they take Approved and Needs Human rows only) and stays as your record, so Review
    never offers the job again. Only an Approved or Needs Human row still holding this job, never one whose Submit
    click is unresolved. why: a DROP_REASONS key. said: the site's own words for it (the assistant's `closed`), kept too.
    why "withdrawn" (my call, 2026-11-04: "i applied ... then withdrew"): only an Applied or Interview (2) row, the
    application you withdrew. It becomes Failed like any drop, so it stops counting toward the weekly cap and the total
    (they count sent rows only); its date stays as the record of when it went out."""
    current = _row_for(ws, row_number, url)
    if why == "withdrawn":
        if current.status not in WITHDRAWN_FROM:
            raise SheetError(f"Row {row_number} is {current.status or 'empty'}: only a sent application (Applied or "
                             "Interview, Interview 2) is dropped as withdrawn.")
    elif current.status not in ("Approved", "Needs Human"):
        raise SheetError(f"Row {row_number} is {current.status or 'empty'}: only Approved or Needs Human rows are dropped"
                         + (" (one you withdrew: Drop > I withdrew it)." if current.status in WITHDRAWN_FROM else "."))
    if current.notes.startswith(SUBMIT_MARK):
        raise SheetError(f"Row {row_number}'s Submit click is still unresolved: check the site first.")
    text = f"{DROP_MARK} {date.today():%Y-%m-%d}: {DROP_REASONS.get(why, DROP_REASONS['other'])}" + \
        (f' (the site: "{said[:150]}")' if said else "") + f". {current.notes}"
    ws.update(range_name=f"D{row_number}:F{row_number}", values=[["Failed", text.strip(), current.date]],
              value_input_option="RAW")


def approve_proposed(ws, row_number, url):
    """Approve a Proposed row (the approve viewer, the GUI's Review). Only while it is still Proposed and still holds
    this job. The only way a Proposed row becomes Approved; nothing else in the row changes."""
    current = _row_for(ws, row_number, url)
    if current.status != "Proposed":
        raise SheetError(f"Row {row_number} is not Proposed (it is {current.status or 'empty'}). Refusing to change it.")
    ws.update(range_name=f"D{row_number}", values=[["Approved"]], value_input_option="RAW")


def unapprove(ws, row_number, url):
    """Undo an approval (the GUI's Undo): the row goes back to Proposed. Only while it is still Approved and still
    holds this job; nothing is deleted."""
    current = _row_for(ws, row_number, url)
    if current.status != "Approved":
        raise SheetError(f"Row {row_number} is not Approved (it is {current.status or 'empty'}). Refusing to change it.")
    ws.update(range_name=f"D{row_number}", values=[["Proposed"]], value_input_option="RAW")


def add_proposed(ws, items, status="Proposed"):
    """Add suggested jobs as Proposed (or, with status, Approved) rows below the last used row. Never overwrites,
    skips URLs already in the sheet. items: dicts with url, company, title, notes."""
    values = ws.get_all_values()
    existing = {r.url for r in parse_rows(values)}
    new = [i for i in items if i["url"] not in existing]
    if not new:
        return 0
    start, end = len(values) + 1, len(values) + len(new)
    if any(c.strip() for row in ws.get(f"A{start}:F{end}") for c in row):
        raise SheetError(f"Rows {start}-{end} are not empty. Refusing to write.")
    ws.update(
        range_name=f"A{start}:F{end}",
        values=[[i["url"], i["company"], i["title"], status, i["notes"], ""] for i in new],
        value_input_option="RAW",
    )
    return len(new)


def main():
    if sys.argv[1:2] in (["add"], ["move"], ["remove"], ["reapply"]):
        from nuauto import manage
        return manage.main(sys.argv[1:])
    if sys.argv[1:] != ["status"]:
        sys.exit("Usage: nuauto sheet status | add | move | remove | reapply (nuauto sheet add for details)")
    rows = read_rows(open_worksheet())
    week, total = check_limits_safe(rows)
    print(f"Applied {week_window()[1]}: {week}/{max_per_week()}. Total applied: {total}/{MAX_TOTAL}.")
    for r in approved(rows):
        print(f"  row {r.number}: {r.company} | {r.title} | {r.url}")
    if not approved(rows):
        print("No Approved rows.")


def check_limits_safe(rows):
    """Counts for display only; does not raise when a limit is hit."""
    return week_count(applied_dates(rows)), total_count(rows)


if __name__ == "__main__":
    main()
