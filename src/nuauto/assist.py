"""Agent helper for company application sites (Workday, Oracle, iCIMS, SuccessFactors...).

  nuauto assist                       list Needs Human rows stopped at a company site
  nuauto assist <row> [--url U]       start a Claude session (Sonnet) that fills that row's application in a
                                      visible browser
  nuauto assist nuworks <row>         submit an Applied row's job on NUworks too (retry; you at a terminal,
                                      or `--ui json` from nuauto gui)
  nuauto assist other                 list the Approved rows of the sheet's Other jobs tab (jobs not on NUworks)
  nuauto assist other <row>           the same agent for that tab's row; afterwards nothing is sent to NUworks
  nuauto assist other add <url> <company> <title>
                                      add a job to the Other jobs tab as Approved (the tab is made if missing)

The agent may browse any site the application needs, fill fields, tick boxes, upload the resume (and the transcript, if
saved: local_config "transcript_path"), look things up on
the web (WebSearch / WebFetch: the company, the role) and read your notes (local_config.json "assist_read_paths"). It
makes the accounts sites ask for, with your account email and a password NUauto makes (accounts.py): it types a
placeholder and the guard types the real password, for that site only; the agent never sees it. It NEVER submits
without you: every Submit-type click (SUBMIT_RE, incl. "Apply") and the Enter key make Claude Code ask you in the
terminal first (hook "ask"); you review the application, then approve.
It doesn't stop to ask while it fills (your call, 2026-10-11): a question the answer bank can't answer gets its best
guess, recorded with `guess`; at the last page it asks you everything at once (`guesses`), and your answers are saved
for next time. The Submit question lists every guess you haven't confirmed, every answer you changed, and anything
typed that came from neither the bank nor a guess (review_lines).
When you /exit, the terminal asks whether you submitted; y marks the row Applied (dated today), then the
same job is submitted on NUworks too (apply.submit_nuworks_side, the tested NUworks code; on the homelab by itself,
with no window: nuworks_side_now, and its timer retries one NUworks was too busy for). For an Other jobs tab
row, y only marks it Applied (those rows have no weekly or total cap), and its answers come from Bank.

Code checks every call (Claude Code hooks -> `assist.py hook pre|post`, logic in decide / update_after):
- ask first: Submit-type clicks, Enter, type(submit=true). Element names come from the latest snapshot,
  never from the agent's description (refs are cleared by anything that changes the page).
- passwords: only {{NEW_PASSWORD}} / {{PASSWORD}}, alone, into a field the latest snapshot names a password, never
  on an identity provider or Northeastern (accounts.never); the guard swaps in the site's password (updatedInput) and
  takes it out of what the browser tool replies (updatedToolOutput) and of the run's logs.
- never: page scripts (they could submit behind the review), uploads other than the resume / transcript, non-web links; Bash
  other than the answer-bank command; files outside the resume and notes, or secret ones inside them (secret_path).
- If the guard itself fails or times out, the action is blocked (the hooks' onFailure "block").
"""
import fcntl
import ipaddress
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from contextlib import contextmanager
from urllib.parse import urlparse

from nuauto import accounts
from nuauto import answers
from nuauto import config

STATE_ENV = "NUAUTO_ASSIST_DIR"
SERVER = "browser"  # MCP server name -> tools are mcp__browser__browser_*
MCP_PACKAGE = "@playwright/mcp@0.0.82"  # pinned: the guard is tested against this version's tool inputs
TOOLS = {"browser_snapshot", "browser_click", "browser_type", "browser_fill_form", "browser_select_option",
         "browser_hover", "browser_press_key", "browser_navigate", "browser_navigate_back", "browser_wait_for",
         "browser_take_screenshot", "browser_tabs", "browser_handle_dialog", "browser_find",
         "browser_console_messages", "browser_resize", "browser_close", "browser_file_upload"}
INTERACT = {"browser_click", "browser_type", "browser_fill_form", "browser_select_option", "browser_hover",
            "browser_press_key", "browser_handle_dialog"}
# Buttons/links that may submit an application: the user is asked first. "Apply" too: some sites
# (SuccessFactors) name their final button that; on a posting it only opens the form.
SUBMIT_RE = re.compile(r"^\s*(submit|submit (my |your |the )?application|send( my)? application|apply|apply now|"
                       r"finish|complete( my)? application|confirm( and submit)?)\s*$", re.I)
ENTER_KEYS = {"enter", "numpadenter", "return"}
BASH_COMMANDS = {"answer", "guess", "guesses", "save", "once", "confirm", "alias", "blank", "email", "wait", "link-login",
                 "letter", "past", "submitted", "closed"}
MAX_ANSWER = 300  # one line; enough for a "30 word limit" answer, not an essay (an essay is typed into its field)
MAX_WHY = 200     # a guess's reason: a few words
REF_LINE = re.compile(r'^(?P<indent>\s*)-\s+(?P<role>[a-z]+)(?:\s+"(?P<name>(?:[^"\\]|\\.)*)")?(?P<attrs>[^\n]*?)\[ref=(?P<ref>[^\]\s]+)\](?P<tail>[^\n]*)$')
TEXT_LINE = re.compile(r'^(?P<indent>\s*)-\s+text:\s*(?P<text>.+)$')
# Playwright writes an element whose name has ": " in it as a single-quoted YAML key, any ' inside doubled:
# - 'option "Networking: Professional Group" [ref=e9]'  (2026-12-21: such options could not be clicked)
QUOTED_LINE = re.compile(r"^(?P<lead>\s*-\s+)'(?P<key>(?:[^']|'')*)'(?P<rest>.*)$")
LABEL_ROLES = {"paragraph", "generic", "text", "heading", "label", "strong", "emphasis", "legend"}
FIELD_ROLES = {"textbox", "combobox", "searchbox", "spinbutton"}
CLICK_ROLES = {"button", "link", "menuitem", "tab", "option"}  # with no name, their visible text is what they say
WEB_TOOLS = {"WebSearch", "WebFetch"}  # looking things up (the company, the role): read-only
# A box meant for bots only (Workday: "Enter website. This input is for robots only, do not enter if you're human"):
# filling it marks you as a bot. Never typed into; and it doesn't count as a question on the page.
# A captcha, or anything inside one (its box, its pictures, its "Verify" button): the user solves those themselves.
# The agent never clicks, types or hovers in one (decide refuses); it tells the user and waits.
CAPTCHA = re.compile(r"captcha|not a robot|verify (that )?you(?:'re| are) (a )?human|are you (a )?(human|robot)|"
                     r"human verification|security (check|challenge)|press (and|&) hold|turnstile|challenge-platform|"
                     r"arkose|funcaptcha|geetest|select all (the )?(images|squares)|verify once there are none left|"
                     r"i am human|prove you(?:'re| are) (a )?human|human challenge|slide to (verify|complete)", re.I)
HONEYPOT = re.compile(r"robots? only|for robots|do not (fill|enter|type)|leave (this )?(field |box )?(blank|empty)|honey ?pot", re.I)
ACCOUNT_FIELD = re.compile(r"e-?mail|user ?name|user ?id|login|password|passcode", re.I)
SIGN_IN_SUBMIT = {"submit", "confirm"}  # the SUBMIT_RE names a sign-in page's own button may have
POSTING_APPLY = {"apply", "apply now"}  # the SUBMIT_RE names a posting's own button may have (it opens the application)
SEARCH_BOX = re.compile(r"search|keyword", re.I)  # a job-search box on a posting page is not a form
LOCALE = re.compile(r"^[a-z]{2}([-_][A-Za-z]{2})?$")  # "en-US" in /en-US/Careers/job/...: the same posting
INPUT_TOOLS = {"browser_type", "browser_fill_form", "browser_select_option", "browser_file_upload"}  # filling something in
HIDDEN = "<password hidden by NUauto>"  # what the agent sees where a password NUauto typed would show (replies, snapshots)
PASSWORD_WORDS = ("password", "passcode", "passwd", "pass word")
EFFORT = "low"  # the agent's reasoning effort (local_config.json "assist_effort"): the guard, not the model, keeps it safe
# Never read, even inside the notes folders: folders and file names that hold keys, tokens and logins.
SECRET_DIRS = {".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".password-store", ".git", "browser_profile",
               "assist_profile", ".mozilla"}
SECRET_NAME = re.compile(r"^\.env(\..+)?$|\.(pem|key|p12|pfx|kdbx|keystore|jks|ovpn)$|^id_(rsa|dsa|ecdsa|ed25519)|"
                         r"secret|token|cookie|credential|password|passwd|^\.netrc$|^\.npmrc$|^\.pypirc$|"
                         r"^\.git-credentials$|^accounts\.json$|^answers(_other)?\.json$|^local_config\.json$", re.I)


# ---------- pure helpers (offline-tested) ----------

def host(url):
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


# Job boards many companies share, with the company in the path and no applicant account on that host
# (job-boards.greenhouse.io/<company>/jobs/..., jobs.lever.co/<company>/..., jobs.ashbyhq.com/<company>/...,
# apply.workable.com/<company>/...): each company there is its own job site for the one-session-per-site rule.
BOARDS = ("greenhouse.io", "lever.co", "ashbyhq.com", "workable.com")


def site_key(url):
    """The job site a session holds (take_site, the claims, the queue): the host; host/<company> on a host companies
    share by path (accounts.site: Workday's myworkdaysite.com; BOARDS). Greenhouse's embedded form names the company
    in ?for=."""
    from urllib.parse import parse_qs
    key = accounts.site(url)
    h = host(url)
    if "/" in key or not any(h == d or h.endswith("." + d) for d in BOARDS):
        return key
    try:
        u = urlparse(url)
    except ValueError:
        return key
    seg = [x for x in u.path.split("/") if x]
    company = (parse_qs(u.query).get("for") or [""])[0] if seg[:1] == ["embed"] else (seg[0] if seg else "")
    company = re.sub(r"[^a-z0-9_-]", "", company.lower())
    return f"{h}/{company}" if company else h


def label_key(label):
    """Answer-bank key: label without a trailing required "*", lowercased (answers.norm)."""
    return answers.norm(label.rstrip().rstrip("*"))


def link_from_notes(notes):
    """The company-site link in a Needs Human row's Notes ("External application: host -> url"), or None."""
    from nuauto import apply  # unwrap (Outlook safelinks)
    m = re.search(r"External application: \S+ -> (https://\S+)", notes or "")
    return apply.unwrap(m.group(1)) if m else None


def assist_target(notes, url_override=None):
    """(url, None) if this Needs Human row is a company-site application the agent may work on, else
    (None, reason). NUworks itself is never this target (apply.py does NUworks); rows stopped for something on NUworks
    (cover letter, transcript...) are by_hand_target's."""
    external = (notes or "").startswith("External application")
    if not external:
        return None, f"not a company-site application ({(notes or 'no notes')[:70]}): yours on NUworks"
    url = url_override or link_from_notes(notes)
    if not url:
        return None, "the notes name the site but not the link: add --url <posting link>"
    return check_link(url)


def by_hand_target(row):
    """(url, None) if the agent may work this Needs Human row on NUworks itself (my call, 2026-10-16): it stopped there
    for something only you can give (a cover letter, a transcript, a free-text question...), and its link is the
    NUworks job page; else (None, reason). Never a company-site row (assist_target's), never one whose Submit click is
    unresolved (check NUworks first), never one past its deadline."""
    from nuauto import sheet
    notes = row.notes or ""
    if row.status != "Needs Human":
        return None, f"it is {row.status or 'not marked'}, not Needs Human"
    if notes.startswith("External application"):
        return None, "a company-site application (the assistant works it on that site)"
    if notes.startswith(sheet.SUBMIT_MARK):
        return None, "its Submit click is still unresolved: check NUworks first"
    if notes.startswith("deadline passed"):
        return None, "its deadline has passed"
    u = urlparse(row.url or "")
    if u.scheme != "https" or host(row.url) not in config.ALLOWED_HOSTS or not re.search(r"/jobs/detail/\w+", u.path):
        return None, "its link is not a NUworks job page"
    return row.url, None


def site_target(row, url_override=None):
    """(url, None) if this Applied NUworks-tab row still owes its company-site application (Notes start
    sheet.SITE_MARK: the posting asked for both) and the posting's own link to that site is known (jobs.site_link;
    --url: yours instead), else (None, reason). The NUworks side has gone out already: the agent works only that
    site, and a y at the end clears the mark (sheet.mark_site_done); nothing is sent on NUworks again."""
    from nuauto import jobs
    from nuauto import sheet
    if row.status != "Applied" or not (row.notes or "").startswith(sheet.SITE_MARK):
        return None, "not an Applied row whose company site is still owed"
    if url_override:
        return check_link(url_override)
    try:
        with open(jobs.path("details", f"{jobs.job_id(row.url)}.json")) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None, "NUauto has no saved copy of this posting: open it on NUworks and follow its link"
    url, why = jobs.site_link(d)
    return check_link(url) if url else (None, why)


def site_note(row):
    """THIS RUN's lines for a Still owed row (site_target): the NUworks side went out; what the posting said."""
    from nuauto import sheet
    said = (row.notes or "")[len(sheet.SITE_MARK):].split("). ", 1)[0].strip(" (")
    return ("This job was already submitted on NUworks. Its posting also asks for an application on the company's own "
            f"site, which is this run: {said[:200]}\nApply there only; never open NUworks.\n")


NUWORKS_BUSY = "Not now: an assistant is applying on NUworks (a by-hand row): one application at a time there. Finish it first."


def nuworks_session():
    """Does an assistant on this machine work a by-hand row on NUworks right now (it holds NUworks' site lock)? Then
    `nuauto apply` waits: one application at a time on NUworks."""
    path = os.path.join(config.LOCAL_DIR, "assist_sites", re.sub(r"[^a-z0-9.-]", "_", sorted(config.ALLOWED_HOSTS)[0]) + ".lock")
    if not os.path.exists(path):
        return False
    with open(path, "a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
    return False


def check_link(url):
    """(url, None) for an https link the agent may open first, else (None, reason). Never NUworks itself."""
    h = host(url)
    if urlparse(url).scheme != "https" or not h:
        return None, f"not an https link: {url!r}"
    if h in config.ALLOWED_HOSTS or h in config.SSO_HOSTS or h.endswith("symplicity.com"):
        return None, "that is NUworks itself: the agent never drives NUworks (NUworks jobs go in the main tab)"
    return url, None


def other_target(row, url_override=None):
    """(url, None) if the agent may work on this Other jobs tab row (Approved, an https link that is not NUworks),
    else (None, reason). A short link (an internship list's go.vansh.nyc/...) is the posting's own link once the
    internship update knows it (intern.real_url), so the session holds that job site, not the shortener."""
    from nuauto import intern
    if row.status != "Approved":
        return None, f"it is {row.status or 'not marked'}, not Approved"
    url = url_override or row.url
    return check_link(intern.real_url(url) if intern.short(url) else url)


def unquote(line):
    """A snapshot line as it reads without YAML's quotes (QUOTED_LINE); any other line as it is."""
    m = QUOTED_LINE.match(line)
    return m.group("lead") + m.group("key").replace("''", "'") + m.group("rest") if m else line


def parse_refs(text):
    """{ref: {"role", "name"}} from a Playwright MCP snapshot. A field with no accessible name gets the text
    of the label-like line right above it at the same depth (e.g. a question paragraph, then its textbox):
    read from the page, never from the agent."""
    text = "\n".join(unquote(line) for line in text.splitlines())
    out, above = {}, {}  # above: indent -> text of the latest label-like sibling line
    captcha_at = None  # indent of the captcha frame (or box) we are inside, if any: everything deeper is the captcha's
    for line in text.splitlines():
        m = REF_LINE.match(line)
        t = None if m else TEXT_LINE.match(line)
        if not m and not t:
            continue
        indent = len((m or t).group("indent"))
        for k in [k for k in above if k > indent]:
            del above[k]
        if captcha_at is not None and indent <= captcha_at:
            captcha_at = None
        if t:
            above[indent] = t.group("text").strip()
            continue
        role, name = m.group("role"), (m.group("name") or "").replace('\\"', '"')
        tail = re.sub(r"^(?:\s*\[[^\]]*\])+", "", m.group("tail")).strip()  # past " [cursor=pointer]" and the like
        inline = tail[1:].strip().strip('"') if tail.startswith(":") else ""
        if not name and role in FIELD_ROLES and indent in above:
            name = above.pop(indent)
        if not name and role in CLICK_ROLES and inline:  # `button [ref=e9]: Submit` (no name, only its text): the text
            name = inline
        out[m.group("ref")] = {"role": role, "name": name}
        if captcha_at is not None or CAPTCHA.search(name):
            out[m.group("ref")]["captcha"] = True
            if captcha_at is None and (role == "iframe" or m.group("tail").rstrip().endswith(":")):
                captcha_at = indent  # a captcha's frame or box: its children are the captcha too
        if "[active]" in m.group("attrs") + m.group("tail"):  # the element that has the keyboard focus
            out[m.group("ref")]["active"] = True
        if role in LABEL_ROLES and inline:
            above[indent] = inline
        elif role not in LABEL_ROLES:
            above.pop(indent, None)
    captcha_frames(text, out)
    return out


def captcha_frames(text, refs):
    """A frame with a captcha anywhere in it (its words, a picture challenge's text, a captcha link): every element in
    that frame is the captcha's, named or not (a picture challenge's tiles and its Verify button often have no name)."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = REF_LINE.match(line)
        if not m or m.group("role") != "iframe":
            continue
        base, block = len(m.group("indent")), []
        for nxt in lines[i + 1:]:
            if not nxt.strip():
                continue
            if len(nxt) - len(nxt.lstrip()) <= base:
                break
            block.append(nxt)
        if CAPTCHA.search(line) or any(CAPTCHA.search(x) for x in block):
            for x in (line, *block):
                r = REF_LINE.match(x)
                if r and r.group("ref") in refs:
                    refs[r.group("ref")]["captcha"] = True


def page_url(text):
    m = re.findall(r"Page URL: (\S+)", text)
    return m[-1] if m else None


def strings(obj):
    """All strings inside a tool response (MCP content blocks, dicts, lists)."""
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in strings(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in strings(v)]
    return []


def update_after(state, tool, text):
    """PostToolUse logic (pure). Element refs are only trusted from the latest full snapshot: any action that
    can change the page clears them unless its reply carries a new snapshot (so a click's target name, which
    the submit check reads, is always current)."""
    name = tool.split("__")[-1]
    url = page_url(text)
    if url:
        state["current_url"] = url
    if "### Snapshot" in text or "Page Snapshot" in text:
        state["refs"] = parse_refs(text)
    elif name in INTERACT or name in ("browser_navigate", "browser_navigate_back", "browser_tabs", "browser_close",
                                      "browser_file_upload"):
        state["refs"] = {}


def upload_copy(resume, run_dir):
    """Copy the resume (same file name) into the run's log folder; return the copy's real path.
    The browser tool only uploads from its working and output folders, and the resume usually lives
    elsewhere. The copy is the one file the guard lets the agent upload."""
    folder = os.path.join(run_dir, "upload")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    copy = os.path.join(folder, os.path.basename(resume))
    shutil.copyfile(resume, copy)
    os.chmod(copy, 0o600)
    return os.path.realpath(copy)


def under(path, roots):
    """True if path (symlinks resolved) is one of the file roots or inside one of the folder roots."""
    if not path:
        return False
    real = os.path.realpath(os.path.expanduser(path))
    return any(real == r or (os.path.isdir(r) and real.startswith(r.rstrip(os.sep) + os.sep)) for r in roots)


def protected_dirs(roots):
    """NUauto's local/ folders under the notes roots (this one, and any other checkout's: local/ with a
    local_config.json in it), found once when the run starts: Grep may not search a folder that holds one."""
    import glob
    found = {os.path.realpath(config.LOCAL_DIR)}
    for r in roots:
        if os.path.isdir(r):
            for depth in ("", "*/", "*/*/", "*/*/*/", "*/.claude/worktrees/*/"):
                found.update(os.path.dirname(os.path.realpath(p)) for p in glob.glob(os.path.join(r, depth + "local/local_config.json")))
    return sorted(found)


def secret_path(path, protected=()):
    """Why this path is never read, even inside the notes folders (NUauto's local/ folder, keys, tokens, logins,
    .env files...), or None."""
    real = os.path.realpath(os.path.expanduser(path or ""))
    for p in [os.path.realpath(config.LOCAL_DIR), *protected]:
        if real == p or real.startswith(p.rstrip(os.sep) + os.sep):
            return "NUauto's local/ folder (your logins, answers and settings)"
    logs = os.path.realpath(config.LOGS_DIR)
    if real == logs or real.startswith(logs + os.sep):
        return "NUauto's run logs (what earlier runs typed and saw)"
    parts = real.split(os.sep)
    hit = next((x for x in parts[:-1] if x in SECRET_DIRS), None)
    if hit:
        return f"inside a {hit} folder"
    if SECRET_NAME.search(parts[-1]):
        return "a file that may hold a secret (keys, tokens, passwords, cookies, .env)"
    return None


def check_read(state, tool, inp):
    roots = state.get("read_roots", [])
    protected = state.get("protected", [])
    if tool == "Read":
        p = inp.get("file_path", "")
        if os.path.realpath(os.path.expanduser(p)) in {f for f in (state.get("resume_src"), state.get("transcript_src")) if f}:
            return None
        if not under(p, roots):
            return f"Reading {p!r} is blocked: only the resume and notes ({roots})."
        why = secret_path(p, protected)
        return f"Reading {p!r} is blocked: {why}." if why else None
    p = inp.get("path", "")
    if not under(p, roots):
        return f"{tool} needs a path inside the resume / notes ({roots}), not {p or 'the project folder'!r}."
    why = secret_path(p, protected)
    if why:
        return f"{tool} on {p!r} is blocked: {why}."
    real = os.path.realpath(os.path.expanduser(p))
    if tool == "Grep":
        inside = [d for d in [*protected, os.path.realpath(config.LOGS_DIR)] if d.startswith(real.rstrip(os.sep) + os.sep)]
        if inside:
            return (f"Grep {p!r} would search {inside[0]} (NUauto's own logins or logs). Search a folder inside "
                    "it instead (one project, or the notes folder).")
    pattern = inp.get("pattern", "") if tool == "Glob" else inp.get("glob", "") or ""
    if pattern.startswith(("/", "~")) or ".." in pattern:
        return f"{tool} pattern must stay inside the notes folder."
    return None


ALLOW = ("allow", None)


def deny(reason):
    return ("deny", reason)


def ask(reason):
    return ("ask", "NUAUTO: " + reason)


def unexplained(state):
    """[(field, value)] typed this run that came from neither the answer bank nor a recorded guess (nor the account
    email): what the agent filled in on its own without saying so. From the guard's own record (state["typed"])."""
    explained = set(state.get("issued_values") or []) | {state.get("account_email") or ""}
    guessed = set(state.get("guesses") or {})
    return [(name, value) for name, value in (state.get("typed") or {}).items()
            if value and value not in explained and label_key(name) not in guessed]


def review_lines(state):
    """What the Submit question shows besides the button: the guesses the user hasn't confirmed, the answers they
    changed (the page must show the new one), how many they confirmed, and what was typed with no answer behind it."""
    g = list((state.get("guesses") or {}).values())
    cut = lambda v: v if len(v) <= 90 else v[:87] + "..."  # noqa: E731
    lines = []
    open_ = [x for x in g if not x.get("resolved")]
    if open_:
        lines.append("NOT CONFIRMED BY YOU (the agent's guesses: say No and ask it for its list):")
        lines += [f"  - {x['label']} = {cut(x['value'])!r} ({x['why']})" for x in open_[:12]]
        lines += [f"  ... and {len(open_) - 12} more"] if len(open_) > 12 else []
    changed = [x for x in g if x.get("resolved") and x.get("final") != x["value"]]
    if changed:
        lines.append("You changed these (check the page shows your answer):")
        lines += [f"  - {x['label']}: {cut(x['value'])!r} -> {cut(x.get('final') or 'blank')!r}" for x in changed[:12]]
    confirmed = len(g) - len(open_) - len(changed)
    if confirmed:
        lines.append(f"Guesses you confirmed as they were: {confirmed}.")
    extra = unexplained(state)
    if extra:
        lines.append("Typed with no saved answer or guess behind it (check these):")
        lines += [f"  - {name} = {cut(value)!r}" for name, value in extra[:8]]
    letter_ = state.get("letter") or {}
    if letter_.get("pdf"):
        lines.append(f"Cover letter for this application: the text you approved ({letter_['words']} words, starts "
                     f"{cut(letter_['paragraphs'][0])!r}), uploaded as {os.path.basename(letter_['pdf'])}.")
    if state.get("hand"):
        lines.append("This is a NUworks application: it counts toward your weekly limit.")
    if state.get("site"):
        lines.append("This job is already Applied on NUworks: this is its company-site application (it counts toward no limit).")
    return lines


def submit_ask(state, reason):
    """ask(), with review_lines under it: the user sees every open guess at the moment they approve a submit."""
    lines = review_lines(state)
    return ask(reason + ("\n" + "\n".join(lines) if lines else ""))


def is_password(target):
    """Whether the latest snapshot names this field a password (never the agent's own description of it)."""
    return bool(target) and any(w in (target.get("name") or "").lower() for w in PASSWORD_WORDS)


def sign_in_page(refs):
    """Whether the latest snapshot is a sign-in or create-account page: a password box, and every other box on it is
    for the account (email, user name, the password again) or a bot trap; tick boxes may be there (terms, remember
    me). Its "Submit" signs in or makes the account: no application goes out."""
    boxes = [r for r in refs.values() if r["role"] in FIELD_ROLES | {"radio"} and not HONEYPOT.search(r.get("name") or "")]
    return any(is_password(r) for r in boxes) and all(ACCOUNT_FIELD.search(r.get("name") or "") for r in boxes)


def same_posting(current, job):
    """Whether the browser is on the job's own posting (the row's link): the same site and path, a language part like
    /en-US/ aside (sites add one when they redirect); the query and anchor don't matter."""
    a, b = urlparse(current or ""), urlparse(job or "")
    if not a.hostname or a.hostname.lower() != (b.hostname or "").lower():
        return False
    parts = lambda u: [s for s in u.path.split("/") if s and not LOCALE.match(s)]  # noqa: E731
    return parts(a) == parts(b)


def posting_page(state):
    """The job's own posting, before anything is filled in: its page (the row's link), and no form boxes on it (a job
    search box or a bot trap aside). Its "Apply" opens the application; nothing can go out from there (except on a
    site with one-click apply from a saved profile: the user's call, 2026-10-10)."""
    if state.get("filled") or not same_posting(state.get("current_url"), state.get("job_url")):
        return False
    return not [r for r in state["refs"].values() if r["role"] in FIELD_ROLES | {"checkbox", "radio"}
                and not SEARCH_BOX.search(r.get("name") or "") and not HONEYPOT.search(r.get("name") or "")]


WORKDAY = ("myworkdayjobs.com", "myworkdaysite.com")


def workday(state):
    """Whether the page is a Workday job site. Its application pages don't submit on Enter (they are not HTML forms;
    each step has its own button, and the final Submit is a button on a review page with no boxes), and its
    search-a-list boxes need Enter."""
    h = host(state.get("current_url", ""))
    return any(h == d or h.endswith("." + d) for d in WORKDAY)


CAPTCHA_DENY = ("That is a captcha (or part of one): captchas are the user's to solve, never yours. Don't click, type or "
                "hover in it, and don't look for another way to get past it. Tell the user there is a captcha on this "
                "page and wait until they say it is done; then take a new snapshot.")


def captcha_target(state, name, inp):
    """The captcha element (per the latest snapshot) this action would touch, or None."""
    refs = state["refs"]
    if name in ("browser_click", "browser_type", "browser_hover", "browser_select_option"):
        targets = [refs.get(ref_of(inp) or "")]
    elif name == "browser_fill_form":
        targets = [refs.get(ref_of(f) or "") for f in inp.get("fields", [])]
    elif name == "browser_press_key":  # a key goes to the element that has the focus
        targets = [r for r in refs.values() if r.get("active")]
    else:
        return None
    return next((t for t in targets if t and t.get("captcha")), None)


OWN_NETWORK = ("That address is on the user's own machines or network (the homelab, its review page and browser view, "
               "the LAN): never yours to open. Job sites only.")
TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


def _own_ip(ip):
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_reserved or \
        ip.is_multicast or (ip.version == 4 and ip in TAILSCALE) or \
        (ip.version == 6 and ip.ipv4_mapped is not None and _own_ip(ip.ipv4_mapped))


def own_network(url, resolve=True):
    """True for an address on your own machines or network: localhost, the LAN, Tailscale (the homelab's review page
    and browser view live there), a one-word host name (a LAN or Tailscale short name), an IPv4 address in any of the
    shorthands browsers accept (127.1, 2130706433, 0x7f.0.0.1), and, with resolve, a name that resolves to one of
    those. The agent on the homelab never opens one (decide)."""
    import socket
    # as browsers read it: tabs and newlines dropped, "\\" is "/" (so http://127.0.0.1\\@example.com is 127.0.0.1)
    url = re.sub(r"[\t\n\r]", "", str(url or "")).strip().replace("\\", "/")
    try:
        h = (urlparse(url).hostname or "").lower().strip("[]").rstrip(".")
    except ValueError:
        return True  # an address even Python can't read: never yours to open
    if not h:
        return True
    if "." not in h and ":" not in h and not h.isdigit() and not h.startswith("0x"):
        return True  # "homelab", "printer": a name only your own network knows
    if h == "localhost" or h.endswith((".localhost", ".local", ".lan", ".home", ".internal", ".ts.net", ".home.arpa")):
        return True
    try:
        return _own_ip(ipaddress.ip_address(h))
    except ValueError:
        pass
    try:
        return _own_ip(ipaddress.ip_address(socket.inet_aton(h)))  # the shorthands (inet_aton reads them as browsers do)
    except OSError:
        pass
    if not resolve:
        return False
    try:
        infos = socket.getaddrinfo(h, None)
    except (OSError, UnicodeError):
        return False  # does not resolve: the browser can't open it either
    return any(_own_ip(ipaddress.ip_address(i[4][0].split("%")[0])) for i in infos)


def placeholder_of(value):
    """The password placeholder this value is ("" for none); None when it mixes one with other text."""
    v = str(value or "")
    if not any(p in v for p in accounts.PLACEHOLDERS):
        return ""
    return v if v in accounts.PLACEHOLDERS else None


def password_check(state, target, value, submit=False):
    """None (nothing to do with passwords), ("deny", why), or ("fill", placeholder): the guard types the site's
    password in place of the placeholder (hook "pre")."""
    ph = placeholder_of(value)
    if ph is None:
        return deny(f"Type {accounts.NEW} or {accounts.SIGN_IN} alone, with nothing else in the same field.")
    if not ph:
        if is_password(target):
            return deny(f"Password fields take {accounts.NEW} (making an account on this site) or {accounts.SIGN_IN} "
                        "(signing in to the one NUauto made here), never a password itself.")
        return None
    if not is_password(target):
        return deny(f"{ph} goes only into a field your latest snapshot names a password (take a new snapshot).")
    if submit:
        return deny("Type the password without submit, then click the sign-in or create-account button.")
    why = accounts.never(host(state.get("current_url", "")))
    if why:
        return deny(f"Not here: {why}. Tell the user.")
    return ("fill", ph)


def decide(state, tool, inp):
    """("allow" | "deny" | "ask", reason), or ("fill", plan). Pure: the PreToolUse hook's whole logic. "ask" = Claude
    Code asks the user in the terminal before the action runs (that is the review before anything is submitted).
    "fill": a password placeholder, typed by the guard; plan = [(where in the input, placeholder)], where is "text"
    (browser_type) or a fields index (browser_fill_form)."""
    if tool == "Bash":
        why = check_bash(state, inp.get("command", ""))
        if why:
            return deny(why)
        argv = shlex.split(inp.get("command", ""))
        if argv[2] == "link-login":  # your own login on another address: only with your OK (terminal / review page)
            if len(argv) != 4:
                return deny("link-login takes one thing: the site of the user's own login (as the guard named it).")
            page = state.get("current_url") or ""
            if argv[3] not in [c["site"] for c in accounts.candidates_for(page)]:
                return deny(f"{argv[3]} is not one of the user's own logins for this page ({accounts.site(page)}).")
            return ask(f"use the user's own login for {argv[3]} on this sign-in page too ({accounts.site(page)}; its "
                       f"address: {page}). Approve only if this page is really that company's sign-in.")
        return ALLOW
    if tool in ("Read", "Glob", "Grep"):
        why = check_read(state, tool, inp)
        return deny(why) if why else ALLOW
    if tool in WEB_TOOLS:
        if config.IS_SERVER and tool == "WebFetch" and own_network(inp.get("url", "")):
            return deny(OWN_NETWORK)
        return ALLOW
    prefix = f"mcp__{SERVER}__"
    if not tool.startswith(prefix):
        return deny(f"{tool} is not allowed in this session.")
    name = tool[len(prefix):]
    if name not in TOOLS:
        return deny(f"{name} is not allowed (no page scripts: they could submit behind the review).")
    if captcha_target(state, name, inp):
        return deny(CAPTCHA_DENY)
    if config.IS_SERVER and (name in INTERACT or name in INPUT_TOOLS) and \
            own_network(state.get("current_url") or "", resolve=False):  # a link or redirect led there
        return deny(OWN_NETWORK + " Go back (browser_navigate_back) or open the job's page again.")
    if name in ("browser_navigate", "browser_tabs") and inp.get("url"):
        scheme = urlparse(inp["url"]).scheme
        if scheme not in ("http", "https"):
            return deny(f"Only web pages, not {scheme}: links.")
        return deny(OWN_NETWORK) if config.IS_SERVER and own_network(inp["url"]) else ALLOW
    if name == "browser_file_upload":
        paths = inp.get("paths") or []
        resume, transcript, letter_ = state.get("resume"), state.get("transcript"), (state.get("letter") or {}).get("pdf")
        allowed = {f for f in (resume, transcript, letter_) if f}
        if all(os.path.realpath(os.path.expanduser(p)) in allowed for p in paths):  # (none: the file chooser cancelled)
            return ALLOW
        return deny(f"Only the resume can be uploaded: {resume}" + (f" (or the transcript: {transcript})" if transcript else "")
                    + (f" (or this application's cover letter: {letter_})" if letter_ else
                       " (a cover letter: ANSWER letter, then the user approves it)"))
    if name == "browser_press_key":
        if inp.get("key", "").lower() in ENTER_KEYS:
            if sign_in_page(state["refs"]):
                return ("allow", "Enter on a sign-in page (only account boxes on it): it signs in")
            if posting_page(state):
                return ("allow", "Enter on the posting (no form on it): a job search at most")
            if workday(state) and any(r.get("active") and r["role"] in FIELD_ROLES for r in state["refs"].values()):
                return ("allow", "Enter in a box on Workday (its pages don't submit on Enter; Submit is its own button)")
            return submit_ask(state, "pressing Enter can submit a form (on a one-page application, the whole "
                              "application). Approve only if the user has reviewed everything; to pick from a list, "
                              "click the option instead.")
        return ALLOW
    if name == "browser_type":
        target = state["refs"].get(ref_of(inp) or "")
        if target and HONEYPOT.search(target.get("name") or ""):
            return deny("That box is a trap for bots (filling it marks you as one): leave it empty.")
        check = password_check(state, target, inp.get("text"), bool(inp.get("submit")))
        if check:
            return check if check[0] == "deny" else ("fill", [("text", check[1])])
        if inp.get("submit"):
            if workday(state) and target and target["role"] in FIELD_ROLES:
                return ("allow", "Enter in a box on Workday (its pages don't submit on Enter; Submit is its own button)")
            return submit_ask(state, "typing with submit=true presses Enter, which can submit the form.")
        return ALLOW
    if name == "browser_fill_form":
        plan = []
        for k, f in enumerate(inp.get("fields", [])):
            target = state["refs"].get(ref_of(f) or "")
            if target and HONEYPOT.search(target.get("name") or "") and str(f.get("value") or "").strip():
                return deny("One of those boxes is a trap for bots (filling it marks you as one): leave it empty.")
            if not target and "password" in str(f.get("name", "")).lower() and not placeholder_of(f.get("value")):
                return deny(f"Password fields take {accounts.NEW} or {accounts.SIGN_IN}, never a password itself.")
            check = password_check(state, target, f.get("value"))
            if check and check[0] == "deny":
                return check
            if check:
                plan.append((k, check[1]))
        return ("fill", plan) if plan else ALLOW
    if name == "browser_click":
        target = state["refs"].get(ref_of(inp) or "")
        if not target:
            return deny(f"Unknown element {ref_of(inp)!r}: use the element's ref (like e52) from your latest "
                        "browser_snapshot; after any click or typing, take a new snapshot first.")
        if SUBMIT_RE.match(target["name"]):
            if target["name"].strip().lower() in SIGN_IN_SUBMIT and sign_in_page(state["refs"]):
                return ("allow", "a sign-in page's own Submit (only account boxes on it): no application goes out")
            if target["name"].strip().lower() in POSTING_APPLY and posting_page(state):
                return ("allow", "the posting's own Apply (its page, nothing filled in, no form on it): opens the application")
            return submit_ask(state, f"clicking {target['name']!r} may SUBMIT the application. Approve only after "
                              "the user has reviewed every page (it is fine if this only opens the form).")
        return ALLOW
    return ALLOW


def ref_of(inp):
    """The element an action targets: "ref" or (newer Playwright MCP) "target"."""
    return inp.get("ref") or inp.get("target")


def check_bash(state, command):
    if re.search(r"[;&|`$<>\n\\]", command):
        return ("Only the answer-bank command is allowed, one per call: no shell operators, loops or backslashes. A "
                "label with double quotes in it goes in single quotes: save 'If you answered \"Yes\", why?' 'answer'.")
    try:
        argv = shlex.split(command)
    except ValueError:
        return "Could not parse the command."
    if argv[:2] != state["answer_cmd"] or len(argv) < 3 or argv[2] not in BASH_COMMANDS:
        return f"The only command allowed is: {' '.join(state['answer_cmd'])} <{'|'.join(sorted(BASH_COMMANDS))}> ..."
    return None


def lookup(entries, label, options, page):
    """The answer bank's reply for `answer`: dict with status (and value). Voluntary / self-identify pages (gender,
    race, veteran, disability...) work like any other: a saved answer is used (until 2026-10-09 they were asked every
    time). page: the step's name, for the log only."""
    entry = answers.find(entries, label_key(label))
    if entry is None:
        return {"status": "unknown", **saved_answers(entries, label, options)}
    if entry.get("always_ask"):
        return {"status": "ask_every_time", "why": "always_ask question"}
    if entry.get("leave_blank"):
        return {"status": "leave_blank"}
    if not entry["answer"]:
        return {"status": "unknown", **saved_answers(entries, label, options)}
    if options and entry["answer"] not in options:
        return {"status": "not_an_option", "saved": entry["answer"], "options": options}
    return {"status": "answer", "value": entry["answer"]}


class Bank:
    """The answers one run sees, and where what it saves goes. A NUworks job (main tab): answers.json. An Other jobs
    tab job: answers_other.json first, then answers.json minus its NUworks-only entries (co-op dates, term); new
    answers go to answers_other.json, so NUworks runs never see them. An alias goes on the entry it names."""

    def __init__(self, other=False):
        self.main = answers.load()
        self.path = config.OTHER_ANSWERS_PATH if other else config.ANSWERS_PATH
        self.own = answers.load(self.path) if other else self.main
        self.entries = self.own + [e for e in self.main if not answers.nuworks_only(e)] if other else self.main

    def save(self, entry=None):
        """Write the file that holds entry (no entry: the one new answers go to)."""
        if entry is None or any(entry is e for e in self.own):
            answers.save(self.own, self.path)
        else:
            answers.save(self.main)

    def put(self, key, value, field_type):
        """Save an answer in this run's own bank: fill its entry for the question if it has one (a starter with no
        answer yet, or one marked leave blank), else add one."""
        e = answers.find(self.own, key)
        if e:
            e["answer"], e["field_type"], e["leave_blank"] = value, field_type, False
        else:
            self.own.append(answers.new_entry(key, value, field_type))
        self.save()

    def add(self, entry):
        self.own.append(entry)
        self.save()


SAVED_SHOWN = 25   # saved answers an "unknown" reply lists at most (the best fits first)
SAVED_CHARS = 140  # each question and answer cut to this (a reply over ~30,000 characters never reaches the agent)


def saved_answers(entries, label="", options=()):
    """What the agent may work an unknown field out from: the saved answers (never the always-ask and leave-blank
    ones: those are never reused under another wording) that fit this field best, at most SAVED_SHOWN: first those
    whose answer is exactly one of the field's options, then by the words they share with the label and the options
    (the question and its aliases); ties keep the bank's order. {"saved": [...], "more": how many were left out}."""
    words = lambda text: {w for w in re.findall(r"[a-z0-9]+", str(text).lower()) if len(w) > 2}  # noqa: E731
    want = words(label) | {w for o in options for w in words(o)}
    usable = [e for e in entries if e["answer"] and not e.get("always_ask") and not e.get("leave_blank")]

    def fit(e):
        mine = words(e["question"]) | {w for a in e.get("aliases") or [] for w in words(a)}
        return (e["answer"] in options, len(want & mine))
    ranked = sorted(enumerate(usable), key=lambda x: (*(-v for v in fit(x[1])), x[0]))
    cut = lambda s: s if len(s) <= SAVED_CHARS else s[:SAVED_CHARS - 1] + "…"  # noqa: E731
    shown = [{"question": cut(e["question"]), "answer": cut(e["answer"])} for _, e in ranked[:SAVED_SHOWN]]
    return {"saved": shown, "more": max(0, len(usable) - len(shown))}


def todays_date(value, today=None):
    """Is this answer a date within a week of today (a signature date, "today's date")? Those change every time: they
    are filled in once, never saved. A graduation, start or birth date is further away and is saved as usual."""
    from datetime import date as date_, datetime
    v = str(value).strip()
    for fmt in ("%m/%d/%Y", "%m-%d-%Y", "%Y-%m-%d", "%Y/%m/%d", "%m/%d/%y", "%d.%m.%Y", "%B %d, %Y", "%b %d, %Y"):
        try:
            day = datetime.strptime(v, fmt).date()
        except ValueError:
            continue
        return abs((day - (today or date_.today())).days) <= 7
    return False


def valid_answer(value, options):
    if not value.strip() or "\n" in value or len(value) > MAX_ANSWER:
        return (f"Answers are one short line (max {MAX_ANSWER} characters). An essay is typed into its field and "
                "recorded with guess --essay.")
    if options and value not in options:
        return f"{value!r} is not exactly one of the options."
    return None


def settle(state, label, how, value):
    """A guess for this label is answered (save / once / confirm / blank / alias): the user's answer is `value`."""
    g = (state.get("guesses") or {}).get(label_key(label))
    if g and not g.get("resolved"):
        g["resolved"], g["final"] = how, value


def guess_list(state):
    """The run's guesses for the end list: open ones (numbered, in the order they were made) and settled ones."""
    g = list((state.get("guesses") or {}).values())
    show = lambda x, n: {"n": n, **{k: x[k] for k in ("label", "value", "why", "options", "page", "essay", "always_ask")}}  # noqa: E731
    open_ = [x for x in g if not x.get("resolved")]
    return {"open": [show(x, n) for n, x in enumerate(open_, 1)],
            "settled": [{"label": x["label"], "guess": x["value"], "answer": x.get("final"), "how": x["resolved"]}
                        for x in g if x.get("resolved")],
            "next": "Show the user every open one in ONE message and record each answer (save / once / confirm / "
                    "blank)." if open_ else "Nothing open: tell the user it is ready for their final review."}


# ---------- run state (one folder per run, under logs/) ----------

@contextmanager
def state_file(path):
    with open(path, "r+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        state = json.load(f)
        yield state
        f.seek(0)
        f.truncate()
        json.dump(state, f)


def run_dir():
    d = os.environ.get(STATE_ENV)
    if not d or not os.path.exists(os.path.join(d, "state.json")):
        sys.exit("Not inside an `nuauto assist` session.")
    return d


def issue(state, label, value):
    state["issued"][label_key(label)] = value
    if value not in state["issued_values"]:
        state["issued_values"].append(value)


def log(d, msg):
    from datetime import datetime
    with open(os.path.join(d, "actions.log"), "a") as f:
        f.write(f"{datetime.now().isoformat(timespec='seconds')}  {msg}\n")


# ---------- side by side: up to SLOTS sessions, each its own browser profile; one per job site ----------

SLOTS = 3  # local_config.json "assist_slots" (1-3): how many assistant sessions may run at once


def slots():
    n = config.LOCAL.get("assist_slots", SLOTS)
    return n if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= SLOTS else SLOTS


def slot_profile(n):
    """Slot 1 keeps the profile the assistant always had (your company-site logins); the others get their own."""
    return config.ASSIST_PROFILE_DIR if n == 1 else f"{config.ASSIST_PROFILE_DIR}_{n}"


def _lock(path, info=None):
    """An exclusive lock on path for as long as the returned file stays open (None if another process holds it). With
    info, what holds it is written in (sessions() reads it)."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    f = open(path, "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    if info is not None:
        f.seek(0)
        f.truncate()
        f.write(json.dumps(info))
        f.flush()
    return f


def _relabel(f, info):
    """Rewrite what a held lock file says (sessions() reads it)."""
    f.seek(0)
    f.truncate()
    f.write(json.dumps(info))
    f.flush()


def take_slot(info):
    """(slot number, its lock) for a new session, or (None, None) when every slot is in use."""
    for n in range(1, slots() + 1):
        f = _lock(os.path.join(config.LOCAL_DIR, f"assist_slot{n}.lock"), {**info, "slot": n, "pid": os.getpid()})
        if f:
            return n, f
    return None, None


def take_site(url):
    """One session per job site at a time (two could make the same account at once). The lock, or None if busy."""
    return _lock(os.path.join(config.LOCAL_DIR, "assist_sites", re.sub(r"[^a-z0-9.-]", "_", site_key(url) or "none") + ".lock"))


def sessions():
    """The assistant sessions running now: [{"slot", "row", "tab", "company", "host", "since", "pid", "run", and
    "attention": {"kind": "waiting" | "approve", "since"} while it waits for you}] (lock files
    held by a live session; a crashed one's lock is free again)."""
    out = []
    for n in range(1, SLOTS + 1):
        path = os.path.join(config.LOCAL_DIR, f"assist_slot{n}.lock")
        if not os.path.exists(path):
            continue
        with open(path) as f:
            try:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)  # free = nobody runs in this slot
                fcntl.flock(f, fcntl.LOCK_UN)
                continue
            except BlockingIOError:
                pass
            try:
                info = json.loads(f.read() or "{}")
            except ValueError:
                info = {"slot": n}
            try:
                with open(os.path.join(info.get("run") or "", ATTENTION)) as a:
                    info["attention"] = {k: v for k, v in json.load(a).items() if k in ("kind", "since", "said")}
            except (OSError, ValueError):
                pass
            out.append(info)
    return out


# ---------- answer-bank commands (run by the agent through Bash) ----------

def bank(argv):
    """One answer-bank command. Sessions run side by side: each command holds the bank's lock while it reads and
    saves, so two sessions' answers never overwrite each other."""
    if argv[:1] == ["wait"]:
        return _bank(argv)
    if argv[:1] == ["email"]:  # may wait a minute for the mail: never while holding the bank's lock
        return email_cmd(argv[1:])
    if argv[:1] == ["link-login"]:  # the guard asked you first (decide): your own login, linked to this page's site
        return link_login_cmd(argv[1:])
    os.makedirs(config.LOCAL_DIR, mode=0o700, exist_ok=True)
    with open(os.path.join(config.LOCAL_DIR, "answers.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _bank(argv)


def _bank(argv):
    if argv[:1] == ["wait"]:  # the browser tools may still be connecting when the session starts
        import time
        time.sleep(5)
        return print(json.dumps({"status": "waited 5s: check whether the browser tools are there now"}))
    import argparse
    ap = argparse.ArgumentParser(prog="assist.py")
    ap.add_argument("cmd", choices=sorted(BASH_COMMANDS))
    ap.add_argument("label", nargs="?")
    ap.add_argument("value", nargs="?")
    ap.add_argument("--option", action="append", default=[])
    ap.add_argument("--page", default="")
    ap.add_argument("--why", default="")
    ap.add_argument("--essay", action="store_true")
    ap.add_argument("--instructed", action="store_true")
    ap.add_argument("--para", action="append", default=[])
    a = ap.parse_args(argv)
    d = run_dir()
    out = {}
    with state_file(os.path.join(d, "state.json")) as state:
        b = Bank(other=state.get("tab") == "other")
        entries = b.entries
        if a.cmd == "submitted" and not (a.label or "").strip():
            out = {"error": "submitted needs the page's confirmation words, in quotes."}
        elif a.cmd == "closed" and not (a.label or "").strip():
            out = {"error": "closed needs the page's words that say the job has closed, in quotes."}
        elif a.cmd not in ("guesses", "letter") and not (a.label or "").strip():
            out = {"error": f"{a.cmd} needs the field's label."}
        elif a.cmd == "past":
            out = past_answers(a.label)
        elif a.cmd == "submitted":
            out = report_submitted(state, d, a.label)
        elif a.cmd == "closed":
            out = report_closed(state, d, a.label)
        elif a.cmd == "letter":
            out = draft_letter(state, a.para)
        elif a.cmd == "guesses":
            out = {"status": "guesses", **guess_list(state)}
        elif a.cmd == "answer":
            out = lookup(entries, a.label, a.option, a.page or state.get("page", ""))
            if out["status"] == "answer":
                issue(state, a.label, out["value"])
        elif a.cmd == "guess":
            out = record_guess(state, entries, a)
        elif a.cmd in ("save", "once"):
            if a.value is None:
                out = {"error": f"{a.cmd} needs a value"}
            elif why := valid_answer(a.value, a.option):
                out = {"error": why}
            elif a.cmd == "save" and (answers.find(entries, label_key(a.label)) or {}).get("always_ask"):
                out = {"error": "This question is asked every time: use once, not save."}
            elif a.cmd == "save" and todays_date(a.value):
                out = {"error": "That is today's date: it changes every time, so it is never saved. Use once."}
            else:
                if a.cmd == "save":
                    e = answers.find(entries, label_key(a.label))
                    if e and e["answer"] and not e.get("leave_blank"):
                        out = {"error": f"Already saved as {e['answer']!r}; the user changes it in the answer bank."}
                    else:
                        b.put(label_key(a.label), a.value, "select" if a.option else "text")
                if not out:
                    issue(state, a.label, a.value)
                    settle(state, a.label, "saved" if a.cmd == "save" else "once", a.value)
                    out = {"status": "answer", "value": a.value, "saved": a.cmd == "save"}
        elif a.cmd == "confirm":
            g = (state.get("guesses") or {}).get(label_key(a.label))
            if not g:
                out = {"error": f"No guess for {a.label!r} (guesses lists them)."}
            elif g.get("resolved"):
                out = {"error": f"Already answered ({g['resolved']}: {g.get('final')!r})."}
            else:
                settle(state, a.label, "confirmed", g["value"])
                issue(state, a.label, g["value"])
                out = {"status": "confirmed", "value": g["value"], "saved": False}
                if label_key(a.label) == LETTER and (state.get("letter") or {}).get("paragraphs"):
                    out.update(make_letter(state, d))
        elif a.cmd == "alias":
            target = answers.find(entries, a.value or "")
            if not target:
                out = {"error": f"No saved question {a.value!r}."}
            else:
                answers.add_alias(target, label_key(a.label))
                b.save(target)
                out = lookup(entries, a.label, a.option, a.page)
                if out["status"] == "answer":
                    issue(state, a.label, out["value"])
                    settle(state, a.label, "alias", out["value"])
        elif a.cmd == "blank":
            if answers.find(entries, label_key(a.label)):
                out = {"error": "That question already has an entry; edit answers.json by hand."}
            else:
                e = answers.new_entry(label_key(a.label), "", "text")
                e["leave_blank"] = True
                b.add(e)
                settle(state, a.label, "blank", "")
                out = {"status": "leave_blank", "saved": True}
    log(d, f"bank {a.cmd} {a.label!r} -> {out.get('status') or out.get('error')}")
    print(json.dumps(out))


def past_answers(label):
    """`past "<label>"`: the user's earlier long answers (answers.past: their question shares the most words with this
    one), in full: material for this application's draft, never pasted in by themselves. `past "cover letter"`: the
    letters the user wrote themselves (2026-11-12, their request), for their voice."""
    found = [{k: e.get(k) for k in ("question", "text", "company", "date")} for e in answers.past(label)]
    if not found:
        next_ = "No earlier long answer like this one: draft it from the writeups and notes."
    elif label_key(label) == LETTER:
        next_ = ("The user's own earlier letters: write THIS application's letter in their voice from them (their "
                 "wording, their sentence style, what they chose to mention; keep their sentences where they fit this "
                 "role, rewrite what was about the other company or role), record it with letter --para, and show it "
                 "in the end list. Say which letter you drew on.")
    else:
        next_ = ("Material for your draft only: write this application's own answer from them (its company, its "
                 "question, its length limit), type it, record it with guess --essay, and show it in the end list. "
                 "Say which earlier answer you drew on.")
    return {"status": "past", "answers": found, "next": next_}


def keep_long_answers(d, log_):
    """At the session's end: the long answers it typed (record_typed) go to the user's long answers (answers.keep_long:
    not saved answers, not a cover letter)."""
    with open(os.path.join(d, "state.json")) as f:
        st = json.load(f)
    if not st.get("long"):
        return
    n = answers.keep_long(st["long"], {"company": st.get("company"), "title": st.get("job_title"),
                                       "site": host(st.get("job_url") or ""), "tab": st.get("tab")})
    if n:
        log_.write(f"Kept {n} long answer{'s' if n > 1 else ''} for reference (Answers > Long answers).")


LETTER = "cover letter"  # the letter's entry in the run's guesses (the end list shows it in full)
MAX_LETTER = 600         # words: a cover letter, not a statement


def draft_letter(state, paragraphs):
    """`letter --para "<paragraph>" --para ...`: the cover letter the agent drafted for THIS application (never saved
    or reused: a new one per application). It goes in the end list as an essay guess; the user approves or edits it
    there; `confirm "cover letter"` then makes the PDF to upload. A new draft replaces the old one (and its PDF)."""
    paras = [" ".join(p.split()) for p in paragraphs if p.strip()]
    words = sum(len(p.split()) for p in paras)
    if not paras:
        return {"error": 'letter takes the letter, one --para "<paragraph>" per paragraph (greeting and sign-off too).'}
    if words > MAX_LETTER:
        return {"error": f"That is {words} words: a cover letter is at most {MAX_LETTER}."}
    old = (state.get("letter") or {}).get("pdf")
    if old and os.path.exists(old):
        os.remove(old)
    state["letter"] = {"paragraphs": paras, "words": words, "pdf": None}
    state.setdefault("guesses", {})[LETTER] = {
        "label": LETTER, "value": f"letter draft: {paras[0][:60]}...", "why": "written for this application", "options": [],
        "page": state.get("page", ""), "essay": True, "always_ask": False, "resolved": None}
    return {"status": "letter_draft", "words": words,
            "next": "Show the whole letter in the end list. When the user approves it (or after a new letter with their "
                    'changes), run confirm "cover letter": that makes the PDF to upload.'}


def make_letter(state, d):
    """The approved letter as a PDF in the run's upload folder (the browser tool uploads only from there), for this
    application only: the guard lets it be uploaded, the Submit question names it, the session's end removes it."""
    from nuauto import letter
    folder = os.path.join(d, BROWSER_DIR, "upload")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    pdf = letter.write(state["letter"]["paragraphs"], os.path.join(folder, "cover_letter.pdf"))
    state["letter"]["pdf"] = os.path.realpath(pdf)
    return {"file": state["letter"]["pdf"], "next": "Upload this file where the page asks for a cover letter."}


def link_login_cmd(argv):
    """`link-login <site>`: the user's own login for <site> works on the current page's site from now on (they approved
    it: the guard asks before this runs). Only one of theirs that shares a company word with the page."""
    d = run_dir()
    with open(os.path.join(d, "state.json")) as f:
        page = json.load(f).get("current_url") or ""
    if len(argv) != 1 or argv[0] not in [c["site"] for c in accounts.candidates_for(page)]:
        return print(json.dumps({"error": "not one of the user's own logins for this page"}))
    key = accounts.link(argv[0], page)
    log(d, f"LINKED the user's own login {argv[0]} to {key} (they approved)")
    if config.REMOTE_ASSIST and not config.IS_SERVER:
        from nuauto import sync
        sync.share()
    print(json.dumps({"status": "linked", "login": argv[0], "site": key,
                      "next": f"type {accounts.SIGN_IN} into the password box again"}))


def record_guess(state, entries, a):
    """guess "<label>" "<value>" --why "<what it is based on>" [--option ...] [--essay]: the agent filled its best guess
    and goes on; the user answers every guess at the end. Never over a saved answer, one the user gave this run, or a
    leave-blank one; an answer handed out this run that is not among the field's options doesn't count. An
    ask-every-time question may be guessed (marked: the user confirms it every time, with once). --instructed: over a
    saved answer that goes against the user's standing instructions (only when there are some); never over one they
    gave this run, and the saved answer itself stays."""
    if a.value is None:
        return {"error": 'guess needs your guess: guess "<label>" "<value>" --why "<what it is based on>"'}
    if not a.why.strip() or "\n" in a.why or len(a.why) > MAX_WHY:
        return {"error": f"--why says in a few words what the guess is based on (one line, max {MAX_WHY} characters)."}
    if why := valid_answer(a.value, a.option):
        return {"error": why}
    key = label_key(a.label)
    given = state.get("issued", {}).get(key)
    # an answer handed out this run without this field's options (`answer` asked without --option) that is not one of
    # them can't be used here: the field gets a guess like any not_an_option one (2026-12-21)
    stale = key in state.get("issued", {}) and a.option and given not in a.option
    found = lookup(entries, a.label, a.option, a.page)
    if a.instructed and not instructions():
        return {"error": "The user has no standing instructions: --instructed is only for those."}
    settled = (state.get("guesses", {}).get(key) or {}).get("resolved")
    saved = (answers.find(entries, key) or {}).get("answer")
    # (what was handed out is the saved answer itself, not one the user gave this run)
    instructed = a.instructed and not settled and (key not in state.get("issued", {}) or given == saved)
    if key in state.get("issued", {}) and not stale and not instructed:
        return {"error": f"Answered already in this run: use {given!r}."}
    if found["status"] == "answer" and not instructed:
        return {"error": f"It has a saved answer: use {found['value']!r}."}
    if found["status"] == "leave_blank":
        return {"error": "The user said to always leave this one blank."}
    if stale or instructed:
        state.get("issued", {}).pop(key, None)
    state.setdefault("guesses", {})[key] = {
        "label": a.label, "value": a.value, "why": a.why.strip(), "options": a.option, "page": a.page or state.get("page", ""),
        "essay": a.essay, "always_ask": found["status"] == "ask_every_time", "resolved": None}
    if a.value not in state["issued_values"]:
        state["issued_values"].append(a.value)
    n = sum(1 for x in state["guesses"].values() if not x.get("resolved"))
    return {"status": "guess", "value": a.value, "open": n,
            "next": "Fill it in and keep going: the user answers every guess at the end (guesses)."}

def email_cmd(argv):
    """email [--want code|link]: the code or link the site the browser is on just emailed the user (mail.lookup:
    read-only Gmail, the last 15 minutes, messages about this site only). The agent gets that one value, never a
    message; the run's log says from whom, never the code."""
    import argparse
    from nuauto import mail
    ap = argparse.ArgumentParser(prog="assist.py email")
    ap.add_argument("--want", choices=["code", "link"], default="")
    a = ap.parse_args(argv)
    d = run_dir()
    with state_file(os.path.join(d, "state.json")) as state:
        site, job = host(state.get("current_url", "")), host(state.get("job_url", ""))
        company, used = state.get("company", ""), list(state.get("email_used") or [])
    try:
        found = mail.lookup(site, company, job, a.want, used)
    except mail.NoAccess as e:
        found = {"status": "no_email_access", "why": str(e)}
    except Exception as e:  # Gmail down, no network: the user reads the email
        found = {"status": "no_email_access", "why": f"Gmail could not be read ({type(e).__name__})"}
    out = {k: v for k, v in found.items() if k != "id"}
    if found.get("id"):
        with state_file(os.path.join(d, "state.json")) as state:
            state.setdefault("email_used", []).append(found["id"])
            value = found.get("code") or found.get("link")
            if value and value not in state["issued_values"]:
                state["issued_values"].append(value)  # typing the code is not a value "with nothing behind it"
    out["next"] = {
        "code": "Type the code where the page asks for it.",
        "link": "Open the link (browser_navigate), then take a snapshot.",
        "ambiguous": "The site's email is there, but not one clear code or link: ask the user to read it.",
        "none": "No email from this site in the last 15 minutes: ask the user (or try again if the page says it sent one just now).",
        "refused": "Never for this sign-in: ask the user.",
        "no_email_access": "Ask the user to open the email."}.get(found["status"], "Ask the user.")
    log(d, f"email {a.want or 'any'} -> {found['status']}" + (f" from {found['from']} ({found['received']})" if found.get("from") else ""))
    print(json.dumps(out))


# ---------- hooks (Claude Code runs these for every browser / Bash call) ----------

def fill(state, inp, plan):
    """The tool input with the site's real password in place of each placeholder (accounts.password_for: NEW makes
    one when the site has none). Remembers the site, so the replies can be cleaned of it. NoAccount if SIGN_IN has
    no saved login there."""
    h = accounts.site(state.get("current_url", ""))  # the page's site: its host, with the company on Workday's shared hosts
    job = {"title": state.get("job_title", ""), "url": state.get("job_url", "")}
    new = json.loads(json.dumps(inp))
    for where, ph in plan:
        pw = accounts.password_for(h, ph, company=state.get("company", ""), job=job)
        if where == "text":
            new["text"] = pw
        else:
            new["fields"][where]["value"] = pw
    if h not in state.setdefault("password_sites", []):
        state["password_sites"].append(h)
    return new


def redact(obj, secrets_):
    """obj (a tool's reply: the code it ran, the page's snapshot, which shows what a password box holds) with every
    one of these passwords replaced by HIDDEN; and whether anything was."""
    if isinstance(obj, str):
        out = obj
        for s in secrets_:
            out = out.replace(s, HIDDEN)
        return out, out != obj
    if isinstance(obj, list):
        pairs = [redact(v, secrets_) for v in obj]
        return [p[0] for p in pairs], any(p[1] for p in pairs)
    if isinstance(obj, dict):
        pairs = {k: redact(v, secrets_) for k, v in obj.items()}
        return {k: p[0] for k, p in pairs.items()}, any(p[1] for p in pairs.values())
    return obj, False


def record_typed(state, tool, inp):
    """What the agent typed or picked, by field (the latest snapshot's name for it, else the agent's own, marked so):
    review_lines lists the values with no saved answer or guess behind them. A search (type with submit, a search box),
    a password placeholder, a tick box or an upload is not an answer."""
    name = tool.split("__")[-1]
    items = []
    if name == "browser_type" and not inp.get("submit"):
        items = [(ref_of(inp), inp.get("element"), inp.get("text"))]
    elif name == "browser_fill_form":
        items = [(ref_of(f), f.get("name"), f.get("value")) for f in inp.get("fields") or []
                 if f.get("type") not in ("checkbox", "radio")]
    elif name == "browser_select_option":
        items = [(ref_of(inp), inp.get("element"), ", ".join(str(v) for v in inp.get("values") or []))]
    typed = state.setdefault("typed", {})
    for ref, described, value in items:
        value = str(value if value is not None else "").strip()
        target = state["refs"].get(ref or "") or {}
        field = target.get("name") or (f"{described} (as the agent called it)" if described else "a field")
        if not value or placeholder_of(value) != "" or SEARCH_BOX.search(field) or target.get("role") == "searchbox":
            continue
        typed[field] = value[:MAX_ANSWER]
        # a long answer (an essay, "2 accomplishments"): kept in full, for answers.keep_long at the session's end (never
        # a cover letter: a new one per application, your call)
        if len(value.split()) >= answers.LONG_WORDS and LETTER not in field.lower() and name != "browser_select_option":
            state.setdefault("long", {})[field] = value[:answers.MAX_LONG]


def hook(kind):
    d = run_dir()
    data = json.load(sys.stdin)
    tool, inp = data.get("tool_name", ""), data.get("tool_input") or {}
    if kind == "pre":
        pending = pre_hook(d, tool, inp)
        if pending is not None:  # outside the state lock: the other hooks go on while this one waits for you
            remote_decision(d, pending)
        return
    with state_file(os.path.join(d, "state.json")) as state:
        response, changed = data.get("tool_response"), False
        if state.get("password_sites"):  # the browser tool echoes what it typed ("Ran Playwright code"): never the password
            response, changed = redact(response, accounts.passwords(state["password_sites"]))
        with open(os.path.join(d, "last_response.json"), "w") as f:  # for debugging the guard (local log folder)
            json.dump(response, f)
        text = "\n".join(strings(response))
        if tool != "Bash":  # (a bank command's output is never the page)
            submit_ran(d, state, tool, inp)  # (before this reply's page is kept: the page after the Submit is a newer one)
            update_after(state, tool, text)
            keep_page(d, state, text)
        clear_attention(d)
        out = {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": response,
                                      "updatedMCPToolOutput": response}} if changed else {}
        # (homelab) a SmartRecruiters page: the agent stops, the session ends; or it reported the site's confirmation, or
        # that the posting has closed
        stop = leave_for_laptop(d, state) or end_after_report(d, state)
        if stop:
            out.update({"continue": False, "stopReason": stop})
        if out:
            print(json.dumps(out))


def pre_hook(d, tool, inp):
    """The PreToolUse guard: prints its answer (or exits 2 to block). On the homelab a Submit-type action has no
    terminal to ask in: returns the approval it opened on the review page, for hook() to wait on; else None."""
    with state_file(os.path.join(d, "state.json")) as state:
        verdict, why = decide(state, tool, inp)
        pending = None
        submit_type = verdict == "ask" and tool != "Bash"  # (a Bash ask is link-login: no application goes out)
        if verdict == "ask" and config.IS_SERVER:
            target = approval_target(state, tool, inp)
            grant = take_grant(d, target, state)
            if grant:
                verdict, why = "allow", f"approved on the review page by {grant.get('by') or 'you'}"
            elif submit_type and (ok := take_all_ok(d, state, tool, target))[0]:
                verdict, why = "allow", f"approved on the review page by {ok[0].get('by') or 'you'}: All OK, submit"
            else:
                if submit_type and ok[1]:
                    why += f"\n(Your All OK, submit did not cover this: {ok[1]}.)"
                pending = open_approval(d, state, target, why)
        if submit_type:  # it may run now (allowed, or once you say yes): its page as it was, for `submitted` later
            submit_may_run(d, state, tool, inp)
        if config.IS_SERVER and verdict != "deny" and pending is None and changes_page(tool, inp):
            withdraw(d)  # what you were asked about is not what is on the page any more
        if verdict != "deny" and tool.split("__")[-1] in INPUT_TOOLS:
            state["filled"] = True  # something is filled in now: from here on a posting's "Apply" asks again
            record_typed(state, tool, inp)
        if verdict == "fill":  # a password placeholder: the guard types the real one (the agent never sees it)
            try:
                new = fill(state, inp, why)
            except accounts.NoAccount as e:
                verdict, why = deny(f"{e}.")
            else:
                log(d, f"FILL  {tool} {json.dumps(inp)[:300]}  (the site's password typed by NUauto)")
                print(json.dumps({"hookSpecificOutput": {
                    "hookEventName": "PreToolUse", "permissionDecision": "allow", "updatedInput": new,
                    "permissionDecisionReason": "NUAUTO: NUauto typed this site's password (the agent never sees it)"}}))
                return None
        log(d, f"{verdict.upper():5} {tool} {json.dumps(inp)[:300]}" + (f"  ({why})" if why else "")
            + ("  -> the review page" if pending else ""))
        if verdict == "deny":
            print(why, file=sys.stderr)
            sys.exit(2)
        if verdict == "ask" and pending is None:  # Claude Code shows the user a yes/no confirmation in the terminal
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                                     "permissionDecisionReason": why}}))
        return pending


# ---------- Submit approvals on the homelab: the review page (review.py) asks you, the guard waits for your answer ----------

APPROVAL = "approval.json"   # in the run folder: the Submit-type action waiting for you (what, page, why, since)
DECISION = "decision.json"   # your answer to it, written by the review page
GRANT = "grant.json"         # your Approve after the guard stopped waiting: that one action, on that page, for a while
SHOT = "approval.png"        # the screen when it asked (the review page shows it)
WAIT = 540                   # seconds the guard waits for your answer (Claude Code's own hook limit is 600 by default)
GRANT_TTL = 600              # seconds a late Approve stays good for
# (2026-12-18, your request: "make it automatically make those one thing") Your All OK, submit on the end list (the review
# page, the glasses): the go-ahead for its next Submit click too, so it isn't asked again (take_all_ok).
ALL_OK_FILE = "all_ok.json"
ALL_OK_TTL = 900             # seconds All OK, submit stays good for (the agent records every answer first)


@contextmanager
def approval_lock(d):
    """The guard and the review page change approval / decision / grant only under this lock."""
    with open(os.path.join(d, "approval.lock"), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_private(path, data):
    """A file only you can read (mode 600), replaced in one step: JSON for a dict or list, else bytes."""
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data if isinstance(data, bytes) else json.dumps(data).encode())
    os.replace(tmp, path)


def remove(d, *names):
    for n in names:
        try:
            os.remove(os.path.join(d, n))
        except OSError:
            pass


def typed_print(state):
    """A fingerprint of everything typed into the page this run (the guard's own record): an answer you gave about a
    Submit counts only while it is the same."""
    import hashlib
    return hashlib.sha256(json.dumps(state.get("typed") or {}, sort_keys=True).encode()).hexdigest()[:16]


def approval_target(state, tool, inp):
    """What you approve, as the guard sees it: the button (or key, and the box it goes to), the page it is on, and
    what is typed in the page at that moment (typed_print)."""
    name = tool.split("__")[-1]
    if tool == "Bash":  # link-login (decide): your own login on this sign-in page
        login = (shlex.split(inp.get("command", "")) + ["?"])[3]
        return {"what": f"use your login for {login} on this sign-in page", "url": state.get("current_url") or "",
                "fp": typed_print(state)}
    if name == "browser_click":
        what = f"click {(state['refs'].get(ref_of(inp) or '') or {}).get('name', '?')!r}"
    elif name == "browser_press_key":
        box = next((r for r in state["refs"].values() if r.get("active")), {})
        what = f"press {inp.get('key', '?')}" + (f" in {box.get('name')!r}" if box.get("name") else "")
    else:
        box = state["refs"].get(ref_of(inp) or "") or {}
        what = f"type into {box.get('name') or 'a box'!r} and press Enter"
    return {"what": what, "url": state.get("current_url") or "", "fp": typed_print(state)}


def changes_page(tool, inp):
    """True for an action that may change what a pending Submit question showed you (typing, choosing, uploading,
    going to another page or tab)."""
    name = tool.split("__")[-1]
    return name in INPUT_TOOLS or name in ("browser_navigate", "browser_navigate_back") or \
        (name == "browser_tabs" and inp.get("action") in ("new", "select", "close"))


def withdraw(d):
    """The page changes: a question the guard stopped waiting on, and any pass from it, no longer count."""
    with approval_lock(d):
        a = read_json(os.path.join(d, APPROVAL))
        gone = [n for n in (GRANT, ALL_OK_FILE) if os.path.exists(os.path.join(d, n))]
        if a and not a.get("waiting"):
            remove(d, APPROVAL, SHOT)
            gone.append(APPROVAL)
        remove(d, GRANT, ALL_OK_FILE)
    if gone:
        log(d, "the open Submit question / pass was withdrawn: the page changed after it was asked")


def take_grant(d, target, state):
    """Your late Approve for exactly this action on this page with these values (one of the guard's own questions this
    run), used up now; None if there is none, it expired, or anything differs."""
    import time
    with approval_lock(d):
        g = read_json(os.path.join(d, GRANT))
        if not g:
            return None
        if time.time() > g.get("until", 0) or g.get("id") not in (state.get("approvals") or []):
            remove(d, GRANT)
            return None
        if g.get("what") != target["what"] or g.get("url") != target["url"] or g.get("fp") != target["fp"]:
            return None
        remove(d, GRANT)
        return g


def locked_state(d):
    """A run's state.json, read under the hooks' own lock (never a half-written one); {} if there is none."""
    try:
        with open(os.path.join(d, "state.json")) as f:
            fcntl.flock(f, fcntl.LOCK_SH)
            return json.load(f)
    except (OSError, ValueError):
        return {}


def all_ok_shows(d):
    """What the review page and the glasses show with All OK, submit: every value typed with no saved answer or guess
    behind it ([field, value], whole), and the fingerprint your tap sends back as proof of what it showed (arm_all_ok)."""
    st = locked_state(d)
    return {"items": [[name, value] for name, value in unexplained(st)], "fp": typed_print(st)}


def arm_all_ok(d, by, shown=None):
    """(the review page: All OK, submit) The go-ahead for this session's next Submit click: on the page it is on now,
    with what is typed in it now (typed_print), for ALL_OK_TTL. take_all_ok uses it, once. shown: the fingerprint of
    the list you had on screen (all_ok_shows); only when it is still that does the tap cover the values listed there."""
    import time
    st = locked_state(d)
    now, fp = time.time(), typed_print(st)
    with approval_lock(d):
        write_private(os.path.join(d, ALL_OK_FILE), {"by": by, "at": now, "until": now + ALL_OK_TTL,
                                                     "url": st.get("current_url") or "", "fp": fp, "shown": shown == fp})


def take_all_ok(d, state, tool, target):
    """Your All OK, submit as the go-ahead for this Submit-type action: (pass, None), or (None, why it doesn't cover it;
    None when you didn't tap it). Used up either way: one click, on the page you saw when you tapped, nothing typed since,
    every guess answered, and every value typed with no answer behind it listed beside the button you tapped (else the
    guard asks you as before)."""
    import time
    with approval_lock(d):
        p = read_json(os.path.join(d, ALL_OK_FILE))
        remove(d, ALL_OK_FILE)
    if not p:
        return None, None
    if time.time() > p.get("until", 0):
        why = f"it is over {ALL_OK_TTL // 60} minutes old"
    elif tool.split("__")[-1] != "browser_click":
        why = "it covers a Submit button's click, not a key or Enter"
    elif target["url"] != p.get("url"):
        why = "this is not the page it was on when you tapped it"
    elif target["fp"] != p.get("fp"):
        why = "something was typed into the page after you tapped it"
    elif any(not g.get("resolved") for g in (state.get("guesses") or {}).values()):
        why = "some of its guesses are still not answered"
    elif unexplained(state) and not p.get("shown"):  # (listed beside the button: your tap was the check of them)
        why = "something is typed with no saved answer or guess behind it, and your screen didn't list it"
    else:
        return p, None
    log(d, f"All OK, submit not used: {why}")
    return None, why


def open_approval(d, state, target, why):
    """Put this Submit-type action on the review page (with a screenshot) and tell you on Discord. Returns it."""
    import secrets
    import time
    from nuauto import daily
    from nuauto import review
    from nuauto import screen
    a = {**target, "id": secrets.token_urlsafe(12), "why": why, "since": time.time(), "waiting": True,
         "pid": os.getpid()}  # this hook process: the review page sees when it is gone (then Approve gives a pass)
    state["approvals"] = [*(state.get("approvals") or [])[-19:], a["id"]]  # the guard's own questions this run
    with approval_lock(d):
        remove(d, DECISION, GRANT)  # a new question: an old answer or pass never counts for it
        shot = screen.screenshot(d)
        if shot:
            write_private(os.path.join(d, SHOT), shot)
        else:
            remove(d, SHOT)
        write_private(os.path.join(d, APPROVAL), a)
    write_private(os.path.join(d, ATTENTION), {"kind": "approve", "since": a["since"], "time": a["since"], "said": target["what"]})
    log(d, f"needs you: approve {target['what']} on {target['url']} (review page)")
    daily.discord_assistant(f"**NUauto: {state.get('company') or 'assistant'}**\nReady to submit ({state.get('where', '')}): "
                  f"{target['what']}. Approve or decline: {review.page_url(state.get('slot') or 1)}")
    return a


def remote_decision(d, a):
    """Wait (up to WAIT) for your answer on the review page, then allow or block the action. Stopped waiting: block;
    the question stays on the page, and a late Approve becomes a pass for that one action (take_grant)."""
    import time
    end = a["since"] + WAIT
    while True:
        with approval_lock(d):
            dec = read_json(os.path.join(d, DECISION))
            if dec and dec.get("id") == a["id"]:
                remove(d, DECISION, APPROVAL, SHOT)
                break
            if time.time() >= end:
                current = read_json(os.path.join(d, APPROVAL))
                if current and current.get("id") == a["id"]:
                    write_private(os.path.join(d, APPROVAL), {**current, "waiting": False})
                dec = None
                break
        time.sleep(1)
    if dec:
        clear_attention(d)
    by = (dec or {}).get("by") or "you"
    if dec and dec.get("decision") == "approve":
        with open(os.path.join(d, "state.json")) as f:
            now_print = typed_print(json.load(f))
        if now_print != a.get("fp"):  # typed into meanwhile (another of its calls): not what you were shown
            log(d, f"APPROVED by {by}, but the page changed after the question: blocked ({a['what']})")
            print("The page changed after the user was asked (something was typed meanwhile), so their approval does not "
                  "count. Take a snapshot and click it again: they will be asked again.", file=sys.stderr)
            sys.exit(2)
        log(d, f"APPROVED on the review page by {by}: {a['what']}")
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                                 "permissionDecisionReason": f"NUAUTO: approved on the review page by {by}"}}))
        return
    if dec:
        note = (dec.get("note") or "").strip()
        log(d, f"DECLINED on the review page by {by}: {a['what']}" + (f" ({note})" if note else ""))
        print("The user declined this on the review page" + (f": {note}" if note else "") +
              ". Don't submit. Ask them what to change.", file=sys.stderr)
    else:
        log(d, f"NOT ANSWERED within {WAIT // 60} min: {a['what']} (still on the review page)")
        print("The user hasn't approved this yet (it is waiting on their phone, on the review page). End your turn now "
              "with one line saying it is ready for their review. Don't click or type anything else; when they approve, "
              "a message tells you to do it.", file=sys.stderr)
    sys.exit(2)


# ---------- after a Submit (2026-12-18, your request: "have agents end sessions automatically if it goes through") ----------

PAGE_FILE = "page.txt"                 # in the run folder: the latest page the browser tool showed (its snapshot)
PAGE_BEFORE = "page_before_submit.txt"  # the page as it was when a Submit-type action was about to run
# The site's own words that say it went through ("Thank you for applying", "Your application has been submitted"), and
# words that say it did not ("could not be submitted", "required"): `submitted` takes only the first.
CONFIRMED_RE = re.compile(r"thank|congratulation|received|submitted|success|complete|confirm|applied|\bsent\b|on its way|"
                          r"in touch|under review", re.I)
NOT_CONFIRMED_RE = re.compile(r"\bnot\b|n't|\bunable|error|fail|problem|required|invalid|missing|try again|incomplete|"
                              r"before (you )?submit|please (fix|correct|review|complete)|\bwill be (sent|submitted)", re.I)


def _action_key(tool, inp):
    import hashlib
    return hashlib.sha256(json.dumps([tool, inp], sort_keys=True).encode()).hexdigest()[:16]


def submit_may_run(d, state, tool, inp):
    """(PreToolUse) A Submit-type action may run now (allowed, or once you say yes in its terminal): which one, and a
    copy of the page as it was before it, so `submitted` never takes words that were there before the Submit."""
    state["submit_pending"] = {"key": _action_key(tool, inp), "tool": tool.split("__")[-1]}
    try:
        shutil.copyfile(os.path.join(d, PAGE_FILE), os.path.join(d, PAGE_BEFORE))
    except OSError:
        remove(d, PAGE_BEFORE)


def submit_ran(d, state, tool, inp):
    """(PostToolUse) That Submit-type action ran: you approved it (on the review page, by All OK, or in its terminal:
    an action you say no to never runs). Recorded in actions.log (approved_submit) and the state (`submitted`)."""
    pend = state.get("submit_pending")
    if not pend or pend.get("key") != _action_key(tool, inp):
        return
    state.pop("submit_pending", None)
    state["submit_page_seq"] = state.get("page_seq", 0)  # a page kept after this one is the page after the Submit
    log(d, f"SUBMIT DONE: {pend.get('tool')} ran (you approved it)")


def keep_page(d, state, text):
    """(PostToolUse) A reply with the page's snapshot: kept as the latest page (PAGE_FILE) for `submitted`."""
    if "### Snapshot" in text or "Page Snapshot" in text:
        write_private(os.path.join(d, PAGE_FILE), text.encode())
        state["page_seq"] = state.get("page_seq", 0) + 1


def _plain(text):
    return " ".join(str(text or "").replace("\u2019", "'").split()).lower()


def _page(d, name):
    """A page kept in the run folder (PAGE_FILE, PAGE_BEFORE) as _plain text; "" when there is none."""
    try:
        with open(os.path.join(d, name)) as f:
            return _plain(f.read())
    except OSError:
        return ""


def report_submitted(state, d, words):
    """`submitted "<the site's words>"`: the agent saw the site confirm the application after a Submit you approved.
    Checked here: such a Submit ran in this run, a snapshot was taken after it, these words are on that page and were not
    on the page before the Submit, and they say it went through. Then it is your End: it went through (END_FILE, by the
    assistant) and the session ends by itself (end_after_report). Returns the reply for the agent."""
    import time
    words = " ".join((words or "").split())
    if state.get("submit_page_seq") is None:
        return {"error": "No Submit the user approved has run in this session: nothing to report. Tell the user what the "
                         "page shows and wait."}
    if state.get("ending"):
        return {"status": "submitted", "message": "Already recorded: the session is ending. Do nothing more."}
    if state.get("page_seq", 0) <= state["submit_page_seq"]:
        return {"error": "Take a snapshot of the page after the Submit first, then run this again with its words."}
    if not 8 <= len(words) <= 300:
        return {"error": "Quote the page's confirmation, a short sentence exactly as it shows it (8 to 300 characters)."}
    if not CONFIRMED_RE.search(words) or NOT_CONFIRMED_RE.search(words):
        return {"error": "Those words don't say the application went through. If the page shows an error or no clear "
                         "confirmation, don't run this: tell the user what it shows and wait."}
    if _plain(words) not in _page(d, PAGE_FILE):
        return {"error": "Those words are not on the page in your latest snapshot: quote one piece of its text exactly."}
    if _plain(words) in _page(d, PAGE_BEFORE):
        return {"error": "Those words were on the page before the Submit too: they are not its confirmation. Tell the user "
                         "what the page shows and wait."}
    write_private(os.path.join(d, END_FILE), {"answer": "y", "by": "the assistant", "said": words, "auto": True,
                                              "at": time.time()})
    state["ending"] = "submitted"
    log(d, f"SUBMITTED: the site says {words[:200]!r}; the session ends by itself")
    return {"status": "submitted", "message": "Recorded as submitted. NUauto ends this session now and updates the "
                                              "sheet: do nothing more, not even a message."}


# ---------- the posting has closed (2026-12-27, your request: "end a session and drop a job once a position has closed") ----------

# The site's own words that say the job is closed ("no longer accepting applications", "This position has been filled").
# `closed` takes them when they name the job (JOB_RE) or the browser is on the row's own link.
CLOSED_RE = re.compile(
    r"no longer (accepting|taking|considering|available|open|active|posted|listed|being|hiring|recruiting|exists?)"
    r"|(\bnot|n't) (currently |now )?((accepting|taking) appl|(open|available|active)\b(?! (to|in|as)\b| for (?!appl)))"
    r"|\b(is|are|was|were|has|have|been|now|job|position|role|posting|requisition|internship|applications?) "
    r"((been|now|already|since|currently) )*(closed|filled|expired|removed|cancell?ed|unposted|unpublished|deactivated|taken down)\b"
    r"|\bdeadline\b.{0,40}\bpassed\b", re.I)
JOB_RE = re.compile(r"\b(jobs?|positions?|roles?|posting|requisition|openings?|opportunity|vacancy|applications?|internship|"
                    r"co-?op|program|listing|deadline)\b", re.I)
# A missing page says it only on the row's own link (Workday's "The page you are looking for doesn't exist"): anywhere else
# it may be a wrong turn of the agent's.
GONE_RE = re.compile(r"\b(page|job|position|role|posting|requisition|opening|listing|opportunity)\b.{0,60}"
                     r"(not found|not be found|n't be found|not exist|n't exist|been moved)|could(n't| not) find|\b404\b", re.I)
# Not closed (yet), or not about the job: a condition, a date to come, your own application, a site that is down.
NOT_CLOSED_RE = re.compile(r"\b(if|once|when|until|unless|before|soon|will|would)\b|\byour application\b|temporar|"
                           r"maintenance|try again|in your (country|region|location)", re.I)
MAYBE_CLOSED_RE = re.compile(r"\b(may|might|could) (have|be)\b", re.I)  # (Lever's missing page says it so: own link only)
APPLY_RE = re.compile(r"^\s*((easy|quick) )?apply\b(?!.*filter)|^\s*submit (my |your |the )?application", re.I)


def says_closed(words, own):
    """Whether these words of the site's say the job is closed. own: the browser is on the row's own link."""
    words = _plain(words)
    if NOT_CLOSED_RE.search(words) or (MAYBE_CLOSED_RE.search(words) and not own):
        return False
    return bool((CLOSED_RE.search(words) and (own or JOB_RE.search(words))) or (own and GONE_RE.search(words)))


def apply_button(page):
    """The page's Apply button or link that works (its name), or None: a posting that shows one is still open."""
    lines = [x for x in page.splitlines() if "[disabled]" not in x]
    return next((r["name"] for r in parse_refs("\n".join(lines)).values()
                 if r["role"] in ("button", "link") and APPLY_RE.search(r["name"])), None)


def report_closed(state, d, words):
    """`closed "<the site's words>"`: the agent found the posting closed. Checked here: no Submit you approved in this run
    (that one needs its answer), not a Still owed row (its NUworks application stands), these words are on the latest page
    and say so, and the page has no Apply button. Then the run is dropped (DROP_FILE, auto): the session ends by itself
    (end_after_report) and the launcher marks the row Failed (drop_closed). Returns the reply for the agent."""
    import time
    words = " ".join((words or "").split())
    if state.get("ending"):
        return {"status": "closed", "message": "Already recorded: the session is ending. Do nothing more."}
    if approved_submit(d) or state.get("submit_page_seq") is not None:
        return {"error": "The user approved a Submit in this session: it is not dropped by itself. Tell the user what the "
                         "page shows and wait."}
    if state.get("site"):
        return {"error": "This job was already submitted on NUworks: it is not dropped by itself. Tell the user its "
                         "company site has closed and wait."}
    if not 8 <= len(words) <= 300:
        return {"error": "Quote the page's sentence that says it has closed, exactly as it shows it (8 to 300 characters)."}
    if not says_closed(words, same_posting(state.get("current_url"), state.get("job_url"))):
        return {"error": "Those words don't clearly say this job has closed (a missing page counts only on the job's own "
                         "link). If the page has a clearer sentence, quote only that one; else tell the user what it "
                         "shows and wait."}
    if _plain(words) not in _page(d, PAGE_FILE):
        return {"error": "Those words are not on the page in your latest snapshot: take a snapshot, then quote one piece "
                         "of its text exactly."}
    with open(os.path.join(d, PAGE_FILE)) as f:
        button = apply_button(f.read())
    if button:
        return {"error": f"The page still has {button!r}: the job may be open. Tell the user what the page shows and wait."}
    write_private(os.path.join(d, DROP_FILE), {"by": "the assistant", "why": "closed", "said": words, "auto": True,
                                               "at": time.time()})
    state["ending"] = "closed"
    log(d, f"CLOSED: the site says {words[:200]!r}; the session ends by itself")
    return {"status": "closed", "message": "Recorded as closed. NUauto ends this session now and drops the job in the "
                                           "sheet: do nothing more, not even a message."}


def auto_drop(d, ended=None):
    """The DROP_FILE the agent wrote with `closed`, or None (none, or your End: drop it, whose row is Failed already).
    ended (when the session ended): None too when it was written over END_FRESH before that (its end did not take then and
    you went on), or when you approved a Submit in the run: the end question asks."""
    data = read_json(os.path.join(d, DROP_FILE))
    if not isinstance(data, dict) or not data.get("auto"):
        return None
    if ended is not None and (float(data.get("at") or 0) < ended - END_FRESH or approved_submit(d)):
        return None
    return data


def drop_closed(other, row, log_, said):
    """The agent found the posting closed (report_closed): the row becomes Failed (sheet.drop, the site's words in its
    Notes). Returns whether it did."""
    from nuauto import sheet
    try:
        ws = sheet.open_other() if other else sheet.open_worksheet()
        sheet.drop(ws, row.number, row.url, "closed", said)
    except Exception as e:  # (no details: they may hold the sheet's own text)
        log_.write(f"Could not drop it in the sheet ({type(e).__name__}): drop it yourself in Apply.")
        return False
    log_.write("Dropped in the sheet (Failed: the posting has closed).")
    return True


def end_after_report(d, state):
    """(PostToolUse) After `submitted` or `closed`: the agent stops at once (Claude Code's continue: false, this reason)
    and a helper ends the session (end_later). None before that."""
    if not state.get("ending"):
        return None
    end_later(d)
    if state["ending"] == "closed":
        return "The posting has closed: NUauto drops the job and ends this session now. Do nothing more."
    return "The application is submitted and recorded: NUauto ends this session now. Do nothing more."


def auto_end(d):
    """The END_FILE the agent wrote with `submitted` (the site confirmed it), or None (none, or your End menu's)."""
    data = read_json(os.path.join(d, END_FILE))
    return data if isinstance(data, dict) and data.get("auto") and data.get("answer") == "y" else None


def hook_main(kind):
    try:
        hook(kind)
    except SystemExit:
        raise
    except Exception as e:  # a crashing guard must block, never allow
        print(f"Guard error ({type(e).__name__}); blocked.", file=sys.stderr)
        sys.exit(2)


# ---------- "needs you": when a session waits for you (Claude Code's own Stop / Notification / UserPromptSubmit hooks) ----------

ATTENTION = "attention.json"  # in the run folder while the session waits for you; sessions() and the GUI read it
MESSAGE = "message.txt"       # (homelab) the agent's whole last message, for the review page
REMIND = 60  # seconds: the same news is not shown twice within this


def clear_attention(d):
    try:
        os.remove(os.path.join(d, ATTENTION))
    except OSError:
        pass


def attention_text(kind, where, company, message="", homelab=None):
    """(title, body) of the notification. homelab: {"tmux", "review_url"} for a session on the homelab (Discord)."""
    title = f"NUauto: {company or 'assistant'}"
    if homelab:
        body = f"The assistant on the homelab is waiting for you ({where})" + (f": {message}" if message else ".")
        if homelab.get("review_url"):
            body += f"\nAnswer it: {homelab['review_url']}"
        if homelab.get("tmux"):
            body += f"\nIts terminal: ssh homelab -t tmux attach -t {homelab['tmux']}"
        return title, body
    if kind == "approve":
        return title, f"Approve or decline in its terminal window ({where}): it wants to submit or press Enter."
    return title, f"The assistant is waiting for you in its terminal window ({where})" + (f": {message}" if message else ".")


def tmux_session():
    """The tmux session this runs in (how you reach a homelab assistant's terminal), or None."""
    if not os.environ.get("TMUX"):
        return None
    try:
        r = subprocess.run(["tmux", "display-message", "-p", "#S"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() or None


def attention_main(kind):
    """Claude Code's hooks call this: stop (its turn ended: it waits for your reply), notification (a permission question,
    e.g. a Submit to approve; idle reminders are left out), clear (you answered). Writes the run folder's attention.json
    and shows a desktop notification. Never fails and prints nothing (a Stop hook's output could change the turn)."""
    import time
    try:
        d = os.environ.get(STATE_ENV)
        if not d or not os.path.isdir(d):
            return
        try:
            data = json.load(sys.stdin)
        except ValueError:
            data = {}
        if kind == "clear":
            return clear_attention(d)
        if os.path.exists(os.path.join(d, LAPTOP_FILE)) or auto_end(d) or auto_drop(d):
            return  # left for the laptop, submitted, or closed: the session is ending, it waits for nobody (end_later)
        if kind == "notification":
            text = f"{data.get('notification_type', '')} {data.get('message', '')}".lower()
            if "permission" not in text:
                return  # "waiting for your input" reminders: the stop notification already said so
            kind = "approve"
        else:
            kind = "waiting"
        said = (data.get("last_assistant_message") or "").strip().splitlines()
        said = said[0][:100] if said and kind == "waiting" else ""  # its first line: a question, or the end list
        with open(os.path.join(d, "state.json")) as f:
            st = json.load(f)
        path = os.path.join(d, ATTENTION)
        try:
            with open(path) as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = {}
        now = time.time()
        with open(path, "w") as f:
            json.dump({"kind": kind, "since": old.get("since") if old.get("kind") == kind else now, "time": now,
                       "said": said}, f)
        log(d, f"needs you: {kind}")
        if old.get("kind") == kind and now - old.get("time", 0) < REMIND:
            return
        if config.IS_SERVER:  # no desktop there: the review page shows its whole message; your Discord links to it
            from nuauto import daily
            from nuauto import review
            if kind == "waiting":
                write_private(os.path.join(d, MESSAGE), (data.get("last_assistant_message") or "").encode())
            title, body = attention_text(kind, st.get("where", ""), st.get("company", ""), said,
                                         {"tmux": st.get("tmux"), "review_url": review.page_url(st.get("slot") or 1)})
            daily.discord_assistant(f"**{title}**\n{body}")
            return
        from nuauto import health
        health.desktop_notify(*attention_text(kind, st.get("where", ""), st.get("company", ""), said))
    except Exception:  # a notification is never worth breaking the session for
        return


# ---------- launcher (nuauto assist) ----------

def find_row(number, url_override):
    """The NUworks tab's row: a company-site application (assist_target), one that stopped on NUworks for something
    only you can give (by_hand_target: the agent works it on NUworks itself), or an Applied one whose company site is
    still owed (site_target). (rows, row, url, kind): kind "site", "hand" or "" (a company-site application)."""
    from nuauto import sheet
    ws = sheet.open_worksheet()
    rows = sheet.read_rows(ws)
    row = next((r for r in rows if r.number == number), None)
    if row is not None and row.status == "Applied" and (row.notes or "").startswith(sheet.SITE_MARK):
        url, why = site_target(row, url_override)
        if why:
            sys.exit(f"Row {number} ({row.company}): {why}.")
        return rows, row, url, "site"
    if row is None or row.status != "Needs Human":
        sys.exit(f"Row {number} is not a Needs Human row (or an Applied one whose company site is still owed).")
    if (row.notes or "").startswith("External application"):
        url, why = assist_target(row.notes, url_override)
        hand = False
    else:
        if url_override:
            sys.exit(f"Row {number} is worked on its own NUworks page: no --url.")
        url, why = by_hand_target(row)
        hand = True
    if why:
        sys.exit(f"Row {number} ({row.company}): {why}.")
    return rows, row, url, "hand" if hand else ""


def find_other_row(number, url_override):
    from nuauto import sheet
    rows = sheet.read_rows(sheet.open_other())
    row = next((r for r in rows if r.number == number), None)
    if row is None:
        sys.exit(f"The {sheet.OTHER_TAB} tab has no row {number}.")
    url, why = other_target(row, url_override)
    if why:
        sys.exit(f"{sheet.OTHER_TAB} row {number} ({row.company}): {why}.")
    return rows, row, url


def hand_note(row):
    """THIS RUN's lines for a by-hand row: it is NUworks itself (NUWORKS ROWS in the rules), why it stopped, the resume to
    pick."""
    from nuauto import health
    label = health.resume_label()
    return ("This is a NUworks job (NUWORKS ROWS in your rules): NUauto's own run stopped on its Apply popup because: "
            f"{(row.notes or 'no reason noted')[:200]}\n"
            f"Resume to pick in the popup's Resume list (exactly this text): {label or 'not set: ask the user'}\n")


# ---------- a NUworks row's browser starts signed in (my call, 2026-10-23: "i don't wanna sign in each time") ----------

SEED_HOURS = 12  # a session cookie copied in lasts this long in the slot's profile (a browser drops session cookies on close)
# Adds the cookies (JSON on stdin) to the slot's profile with the browser tool's own package (the same browser build, so
# the profile is never opened by another version), then closes it. Run through npx, like the browser tool.
SEED_JS = """import { createRequire } from "module";
import fs from "fs";
import path from "path";
const [profile, name] = process.argv.slice(2);
const bin = process.env.PATH.split(path.delimiter).find((p) => fs.existsSync(path.join(p, "playwright-mcp")));
if (!bin) { console.error("the browser tool's package was not found"); process.exit(2); }
const pw = createRequire(fs.realpathSync(path.join(bin, "playwright-mcp")))("playwright-core");
const cookies = JSON.parse(fs.readFileSync(0, "utf8"));
const firefox = name === "firefox";
const ctx = await (firefox ? pw.firefox : pw.chromium).launchPersistentContext(profile,
  { headless: true, ...(firefox || name === "chromium" ? {} : { channel: name || "chrome" }) });
try { await ctx.addCookies(cookies); } finally { await ctx.close(); }
"""
COOKIE_KEYS = ("name", "value", "domain", "path", "expires", "httpOnly", "secure", "sameSite")


def nuworks_cookies(saved, now):
    """Of NUauto's own browser's saved cookies (local/session_cookies.json), the ones a browser sends to NUworks and its
    two sign-in hosts (config.ALLOWED_HOSTS, SSO_HOSTS), nothing else; expired ones left out, session ones given
    SEED_HOURS (so they outlive the profile's next close)."""
    hosts = config.ALLOWED_HOSTS | config.SSO_HOSTS
    out = []
    for c in saved if isinstance(saved, list) else []:
        d = str(c.get("domain") or "").lstrip(".").lower() if isinstance(c, dict) else ""
        if not d or not any(h == d or h.endswith("." + d) for h in hosts):
            continue
        c = {k: c[k] for k in COOKIE_KEYS if k in c}
        exp = c.get("expires")
        if not isinstance(exp, (int, float)) or exp <= 0:
            c["expires"] = int(now + SEED_HOURS * 3600)
        elif exp < now:
            continue
        if c.get("sameSite") == "None" and not c.get("secure"):  # (Chrome refuses that pair)
            c["sameSite"] = "Lax"
        out.append(c)
    return out


def seed_nuworks(profile, d, log_):
    """(a NUworks row's session) This slot's browser gets NUauto's NUworks sign-in before it starts. Never fails the
    session: without it, the one click on "Current Students And Alumni", else it asks you (as before)."""
    import time
    try:
        with open(config.COOKIES_PATH) as f:
            cookies = nuworks_cookies(json.load(f), time.time())
    except (OSError, ValueError):
        cookies = []
    if not cookies:
        return log_.write("No saved NUworks sign-in to give this browser: it signs in with the one click, or asks you.")
    js = os.path.join(d, "seed_cookies.mjs")
    with open(js, "w") as f:
        f.write(SEED_JS)
    name = config.ASSIST_BROWSER or "chrome"  # (the browser tool's default)
    cmd = ["npx", "-y", "-p", MCP_PACKAGE, "-c", " ".join(shlex.quote(a) for a in ("node", js, profile, name))]
    try:
        r = subprocess.run(cmd, input=json.dumps(cookies), capture_output=True, text=True, timeout=120)
        ok = r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    log_.write("This browser starts signed in to NUworks (NUauto's own sign-in)." if ok else
               "Could not give this browser NUauto's NUworks sign-in: it signs in with the one click, or asks you.")


OTHER_NOTE = ("This job is not on NUworks (the sheet's Other jobs tab): nothing is submitted on NUworks afterwards. "
              "Its answer bank leaves out the NUworks co-op answers (start / end dates, co-op term): when the form "
              "asks one, guess it from the posting (record the guess) like any other.\n")


def answer_prefix():
    """How the agent and Claude Code's hooks run this file: [python, assist.py] from a source install, [the app,
    "_assist"] when packaged. Always two words (check_bash compares exactly these)."""
    if config.FROZEN:
        return [sys.executable, "_assist"]
    return [sys.executable, os.path.abspath(__file__)]


def claude_bin():
    return config.tool_path("claude") or "claude"


def session_log_dir(cwd):
    """Where Claude Code keeps the session logs of sessions started in cwd."""
    home = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    return os.path.join(home, "projects", re.sub(r"[^A-Za-z0-9-]", "-", os.path.realpath(cwd)))


def scrub(folder, since, secrets_):
    """Replace these passwords with HIDDEN in every file under folder written since `since`. Claude Code keeps every
    hook's output in its session log (the guard's answer holds the password it typed), and Playwright MCP may save
    page snapshots (which show what a password box holds) in the run's folder. Returns how many files were cleaned."""
    if not secrets_:
        return 0
    cleaned = 0
    for root, _, files in os.walk(folder):
        for name in files:
            p = os.path.join(root, name)
            try:
                if os.path.getmtime(p) < since or os.path.getsize(p) > 200_000_000:
                    continue
                with open(p, encoding="utf-8", errors="surrogateescape") as f:
                    text = f.read()
                new = text
                for s in secrets_:
                    new = new.replace(s, HIDDEN)
                if new != text:
                    tmp = p + ".nuauto-tmp"
                    with open(tmp, "w", encoding="utf-8", errors="surrogateescape") as f:
                        f.write(new)
                    os.chmod(tmp, os.stat(p).st_mode & 0o777)
                    os.replace(tmp, p)
                    cleaned += 1
            except OSError:
                continue
    return cleaned


def after_session(d, started, log_):
    """When the agent's session ends: the site passwords it used go out of Claude Code's session log and the run's
    folder (Playwright MCP's saved snapshots); this application's cover letter (its PDF and its text) is removed."""
    try:
        with state_file(os.path.join(d, "state.json")) as state:
            made = state.pop("letter", None)
        if made:
            if made.get("pdf") and os.path.exists(made["pdf"]):
                os.remove(made["pdf"])
            log_.write(f"This application's cover letter ({made.get('words')} words) was removed: it is never kept.")
    except Exception as e:  # never in the way of the y/n question that follows
        log_.write(f"Could not remove the cover letter ({type(e).__name__}).")
    try:
        keep_long_answers(d, log_)
    except Exception as e:  # never in the way of the y/n question that follows
        log_.write(f"Could not keep its long answers ({type(e).__name__}).")
    try:
        with open(os.path.join(d, "state.json")) as f:
            sites = json.load(f).get("password_sites") or []
        secrets_ = accounts.passwords(sites)
        n = scrub(session_log_dir(config.STATE_DIR), started - 60, secrets_) + scrub(d, started - 60, secrets_)
        if n:
            log_.write(f"Took this run's site passwords out of the session logs ({n} file{'s' if n > 1 else ''}).")
    except Exception as e:  # never in the way of the y/n question that follows
        log_.write(f"Could not clean the session logs ({type(e).__name__}).")


def effort():
    """The agent's reasoning effort (local_config.json "assist_effort"; Claude Code's --effort levels)."""
    e = str(config.LOCAL.get("assist_effort") or EFFORT)
    return e if e in ("low", "medium", "high", "xhigh", "max") else EFFORT


MAX_INSTRUCTIONS = 3000  # characters


def instructions():
    """Your standing instructions for every assistant session (local_config.json "assist_instructions"; Settings >
    Assistant > Your instructions), or ""."""
    v = config.LOCAL.get("assist_instructions")
    return v.strip()[:MAX_INSTRUCTIONS] if isinstance(v, str) else ""


def rules_text(answer_cmd):
    with open(os.path.join(config.PROJECT_DIR, "prompts", "ASSIST_PROMPT.md")) as f:
        return f.read().replace("ANSWER ", " ".join(shlex.quote(a) for a in answer_cmd) + " ")


def context_text(where, row, url, other, resume, read_roots, answer_cmd, writeups=(), view_url=None, transcript=None,
                 hand=False, site=False):
    email = accounts.account_email()
    own = accounts.own_login(url)  # one of your own logins (imported from Bitwarden) for this site
    return (f"\n\nTHIS RUN\n{where.capitalize()}: {row.company} | {row.title}\nPosting: {url}\n"
            + (OTHER_NOTE if other else "")
            + (hand_note(row) if hand else "")
            + (site_note(row) if site else "")
            + ("This browser runs on the user's homelab, not in front of them. They read your messages and answer on "
               "their phone (a review page), and they see and use this browser there too (for a captcha: say there is "
               "one and wait for them). A Submit-type action waits for their approval on that page: if it comes back "
               "not approved yet, end your turn with one line saying it is ready for review; when a message says they "
               "approved, take a new snapshot and do exactly that action again.\n"
               if view_url else "") +
            (f"The user's standing instructions (THE USER'S INSTRUCTIONS in the rules):\n<<<\n{instructions()}\n>>>\n"
             if instructions() else "") +
            f"Resume file (upload it where a page asks for a resume): {resume or 'not found'}\n"
            + (f"Transcript file (the user's unofficial transcript: upload it only where a page asks for a transcript; "
               f"you may also Read it for GPA or course questions): {transcript}\n" if transcript else
               "Transcript: none saved (a page that needs one: ask the user).\n") +
            f"Account email (for any account a site needs): {email or 'not set: ask the user'}\n"
            + (f"The user has their own account on this job site ({own['site']}): sign in as {own['email']} with "
               f"{accounts.SIGN_IN}; never make a new account here.\n" if own else "") +
            "If you have no browser tools yet, they are still connecting: run the answer-bank command with "
            "just `wait` (it pauses 5 s), then look again (up to 6 times) before telling the user.\n"
            f"Resume and notes you may read (Read / Glob / Grep): {', '.join(read_roots) or 'none'}\n"
            + (f"The user's writeups (look here first for essays and project questions): {', '.join(writeups)}\n"
               if writeups else "") +
            "Answer bank command: "
            f"{' '.join(shlex.quote(a) for a in answer_cmd)} <answer|guess|guesses|save|once|confirm|alias|blank> ...\n"
            f"Email codes and links: {' '.join(shlex.quote(a) for a in answer_cmd)} email --want code|link")


def session(d, answer_cmd, read_roots, profile, prompt, where, display=None):
    """The `claude` command for one agent session in run folder d (and its mcp.json / settings.json there): Sonnet at
    effort(), the browser (its profile), the answer bank, web lookups, the notes; every browser, Bash, file and web call
    goes through the guard (hook pre), every browser reply through hook post; a guard that fails or times out blocks.
    display: the homelab's virtual screen the browser opens on (screen.py), else this computer's own."""
    browser = ["--browser", config.ASSIST_BROWSER] if config.ASSIST_BROWSER else []
    # The browser tool saves what pages hand it (downloads, its snapshots) in a folder of its own, never next to the
    # guard's files (state.json, the Submit question and its answer): a page can't plant those.
    out = os.path.join(d, BROWSER_DIR)
    os.makedirs(out, mode=0o700, exist_ok=True)
    mcp = {"mcpServers": {SERVER: {"command": "npx", "args": [MCP_PACKAGE, *browser, "--user-data-dir", profile,
                                                              "--output-dir", out]}}}
    if display:
        mcp["mcpServers"][SERVER]["env"] = {"DISPLAY": display}
    hook_cmd = " ".join(shlex.quote(a) for a in answer_cmd) + " hook"
    # On the homelab a Submit-type action waits for your answer on the review page (remote_decision: up to WAIT).
    wait = WAIT + 60 if config.IS_SERVER else 60
    guard = lambda kind: [{"type": "command", "command": f"{hook_cmd} {kind}", "timeout": wait if kind == "pre" else 60,  # noqa: E731
                           "onFailure": "block"}]
    # "needs you": Claude Code's own events (never the agent): its turn ended (it waits for your reply), or it shows a
    # permission question (a Submit to approve); and you answered. Never blocking, never failing a turn.
    note = lambda kind: [{"type": "command", "command": f"{' '.join(shlex.quote(a) for a in answer_cmd)} attention {kind}",  # noqa: E731
                          "timeout": 10}]
    settings = {"hooks": {
        "PreToolUse": [{"matcher": f"mcp__{SERVER}__.*|Bash|Read|Glob|Grep|WebSearch|WebFetch", "hooks": guard("pre")}],
        # (Bash too: the bank commands `submitted` and `closed` end the session from their own PostToolUse, end_after_report)
        "PostToolUse": [{"matcher": f"mcp__{SERVER}__.*|Bash", "hooks": guard("post")}],
        "Stop": [{"hooks": note("stop")}], "Notification": [{"hooks": note("notification")}],
        "UserPromptSubmit": [{"hooks": note("clear")}]}}
    for name, obj in (("mcp.json", mcp), ("settings.json", settings)):
        with open(os.path.join(d, name), "w") as f:
            json.dump(obj, f, indent=1)
    # Claude Code's regular (manual) mode, whatever your own default is: the tools below are approved up front and the
    # guard decides the rest (it asks before anything that may submit). Auto mode's own check asked about every click.
    return [claude_bin(), "--model", "sonnet", "--effort", effort(), "--permission-mode", "default", "--strict-mcp-config",
            "--mcp-config", os.path.join(d, "mcp.json"), "--settings", os.path.join(d, "settings.json"),
            "--tools", "Bash", "Read", "Glob", "Grep", "WebSearch", "WebFetch",
            *[a for r in read_roots for a in ("--add-dir", r if os.path.isdir(r) else os.path.dirname(r))],
            "--allowedTools", f"mcp__{SERVER}", f"Bash({answer_cmd[0]} {answer_cmd[1]}:*)", "Read", "Glob", "Grep",
            "WebSearch", "WebFetch",
            "--append-system-prompt", prompt,
            f"Go: open the posting and fill the application for {where}, following the rules."]


def run(number, url_override, other=False):
    """other: a row of the Other jobs tab (no weekly / total cap, nothing sent to NUworks afterwards)."""
    from nuauto import sheet
    if not sys.stdin.isatty():
        sys.exit("nuauto assist needs a real terminal (you talk to the agent and confirm Submit).")
    if other:
        rows, row, url = find_other_row(number, url_override)
        where = f"{sheet.OTHER_TAB} row {number}"
        kind = ""
    else:
        rows, row, url, kind = find_row(number, url_override)
        # (one being re-applied is the same application: it adds nothing; a Still owed row's went out already)
        if not sheet.reapplying(row) and kind != "site":
            sheet.check_limits(rows)
        where = f"row {number}"
    hand = not other and kind == "hand"
    site = not other and kind == "site"
    if hand:  # one application at a time on NUworks: not while an Apply run submits there
        from nuauto import browser
        holder = browser.profile_holder() or {}
        if str(holder.get("what", "")).split(" ")[-1] in ("apply", "assist"):
            sys.exit("Not now: an Apply run is submitting on NUworks. Start this when it is done.")
    tab = "other" if other else "jobs"
    # side by side (up to slots() at once): this row in one session only, a free slot (its own browser profile), and
    # this job site in one session only. The locks are held until this run ends (after the y/n question), and let go
    # then however it ends (never left to the garbage collector: one process may run several, e.g. the tests).
    held = []
    try:
        row_lock = _lock(os.path.join(config.LOCAL_DIR, "assist_rows", f"{tab}-{number}.lock"))
        if row_lock is None:
            sys.exit(f"An assistant is already working on {where}: finish it in its own window first.")
        held.append(row_lock)
        slot, slot_lock = take_slot({"row": number, "tab": tab, "company": row.company, "host": site_key(url),
                                     "since": __import__("datetime").datetime.now().isoformat(timespec="minutes")})
        if slot_lock is None:
            sys.exit(f"{slots()} assistants are running already (the most at once). Finish one (/exit in its window), "
                     "then start this one.")
        held.append(slot_lock)
        site_lock = take_site(url)
        if site_lock is None:
            sys.exit(f"Another assistant is working on {site_key(url)} right now (two could make the same account there "
                     "at once). Start this one when it is done.")
        held.append(site_lock)
        # the other machine (remote.py): the homelab never starts a row or site the laptop holds; the laptop asks first
        claim_held = False
        if config.IS_SERVER:
            from nuauto import remote
            why = remote.claimed(tab, number, site_key(url))
            if why:
                sys.exit(f"Not started: {why}. Finish it there first.")
        elif config.REMOTE_ASSIST:
            from nuauto import remote
            ok, note = remote.claim_on_homelab(tab, number, site_key(url))
            if not ok:
                sys.exit(f"Not started: {note}. Finish it there first (the review page, or its tmux session).")
            claim_held = True
            if note:
                print(f"(Note: {note}.)")
        try:
            if not hand:
                return run_locked(number, other, row, url, where, tab, slot, slot_lock, site=site)
            from nuauto import remote
            try:  # one machine submits on NUworks at a time (with NUauto on the homelab, both can apply there)
                with remote.nuworks_turn():
                    return run_locked(number, other, row, url, where, tab, slot, slot_lock, hand=True)
            except remote.NuworksBusy as e:
                sys.exit(f"Not now: {e}")
        finally:
            if claim_held:
                remote.unclaim_on_homelab(tab, number)
    finally:
        for lock in held:
            lock.close()


def start_claude(cmd, env, cwd):
    """The session's Claude Code, started (its own function: the tests put a fake here, so no test starts an agent)."""
    return subprocess.Popen(cmd, env=env, cwd=cwd)


def run_locked(number, other, row, url, where, tab, slot, slot_lock, hand=False, site=False):
    """The session itself, once run() holds this row, a slot and the job site (and, from the laptop, the homelab's
    claim): the agent in this terminal, then "Did you press Submit?". hand: a by-hand row, worked on NUworks itself;
    site: an Applied row whose company site is still owed (site_target)."""
    from nuauto import browser
    from nuauto import sheet
    log_ = browser.RunLog(f"assist_{'other_' if other else ''}row{number}")
    d = log_.dir
    _relabel(slot_lock, {"row": number, "tab": tab, "company": row.company, "host": site_key(url), "slot": slot,
                         "pid": os.getpid(), "run": d, "since": __import__("datetime").datetime.now().isoformat(timespec="minutes")})
    answer_cmd = answer_prefix()
    # The resume: yours on the laptop; on the homelab the copy the laptop pushes (local/resume.pdf).
    resume_src = config.RESUME_PATH
    read_roots = [os.path.realpath(r) for r in [*config.ASSIST_READ_PATHS, *config.ASSIST_WRITEUPS, resume_src]
                  if os.path.exists(r)]
    writeups = [os.path.realpath(r) for r in config.ASSIST_WRITEUPS if os.path.exists(r)]
    resume = upload_copy(resume_src, os.path.join(d, BROWSER_DIR)) if os.path.exists(resume_src) else None
    # The transcript (optional): yours at local_config transcript_path; on the homelab the copy the laptop pushes.
    transcript_src = config.TRANSCRIPT_PATH
    transcript = upload_copy(transcript_src, os.path.join(d, BROWSER_DIR)) if os.path.exists(transcript_src) else None
    view = None
    if config.IS_SERVER:  # no monitor: the browser draws on a virtual screen you can open on your phone (screen.py)
        from nuauto import screen
        try:
            view = screen.Screen(slot, d).start()
        except screen.ScreenError as e:
            sys.exit(str(e))
    state = {"current_url": url, "refs": {}, "issued": {}, "issued_values": [], "answer_cmd": answer_cmd,
             "read_roots": read_roots, "protected": protected_dirs(read_roots),
             "resume_src": os.path.realpath(resume_src), "resume": resume, "tab": "other" if other else "jobs",
             "transcript_src": os.path.realpath(transcript_src) if transcript else None, "transcript": transcript,
             "company": row.company, "job_title": row.title, "job_url": url, "row_url": row.url, "password_sites": [],
             "guesses": {}, "typed": {}, "account_email": accounts.account_email() or "", "where": where,
             "slot": slot, "view_url": view.url if view else None, "tmux": tmux_session() if view else None, "hand": hand, "site": site,
             # the pane this runs in: the review page types only there (never another window of that tmux session)
             "tmux_pane": os.environ.get("TMUX_PANE") if view and re.fullmatch(r"%\d+", os.environ.get("TMUX_PANE", "")) else None}
    with open(os.path.join(d, "state.json"), "w") as f:
        json.dump(state, f)
    profile = slot_profile(slot)
    os.makedirs(profile, mode=0o700, exist_ok=True)
    if hand and not config.DEMO:
        seed_nuworks(profile, d, log_)
    cmd = session(d, answer_cmd, read_roots, profile, rules_text(answer_cmd) + context_text(
        where, row, url, other, resume, read_roots, answer_cmd, writeups, view.url if view else None, transcript, hand,
        site), where,
        view.display if view else None)
    log_.write(f"{where.capitalize()}: {row.company} | {row.title} -> {host(url)} (assistant slot {slot} of {slots()})")
    if view:  # the password only here, on your screen: never in a log or a Discord message
        log_.write(f"The browser, on your phone or laptop (Tailscale on): {view.url}")
        print(f"  Its password (this run only): {view.password}")
    log_.write("Starting the agent. Captchas, email codes and Submit are yours. After a Submit you approve and the site "
               "confirms, it ends by itself; otherwise type /exit in the session when done.")
    import time
    started = ended = time.time()
    try:
        claude_ = start_claude(cmd, {**os.environ, STATE_ENV: d, **({"DISPLAY": view.display} if view else {})},
                               config.STATE_DIR)
        write_private(os.path.join(d, CLAUDE_PID), str(claude_.pid).encode())  # (stop_claude: the laptop's end after a submit)
        try:
            claude_.wait()
        except KeyboardInterrupt:  # (as subprocess.run did)
            claude_.kill()
            claude_.wait()
    except KeyboardInterrupt:
        pass
    finally:
        ended = time.time()
        after_session(d, started, log_)
        if view:
            view.stop()
    laptop = view and os.path.exists(os.path.join(d, LAPTOP_FILE))
    closed = None if laptop else auto_drop(d, ended)  # the agent's `closed` (either machine): the row is dropped here
    dropped = closed or (view and not laptop and os.path.exists(os.path.join(d, DROP_FILE)) and not auto_drop(d))
    free = view and not laptop and not dropped and os.path.exists(os.path.join(d, FREE_FILE))
    left_by = laptop and (read_json(os.path.join(d, LAPTOP_FILE), {}) or {}).get("site")  # (not `site`: that is a Still owed row)
    if left_by:  # the guard: its browser reached a LAPTOP_SITES page (leave_for_laptop); the row is marked here
        log_.write(f"{where.capitalize()}: left for the laptop by itself ({left_by}: {LAPTOP_SITE_WHY}); not submitted here.")
        mark_laptop(other, row, log_, f"{left_by}: {LAPTOP_SITE_WHY}")
        from nuauto import daily
        daily.discord_assistant(f"**NUauto: {row.company}**\nA {left_by} application ({LAPTOP_SITE_WHY}): the homelab ended "
                                "its session by itself and left it for the laptop. Nothing was submitted.")
    elif laptop:  # you chose "do it on the laptop" on the review page: nothing went out here, the row is marked
        log_.write(f"{where.capitalize()}: left for the laptop (marked in the sheet); not submitted here.")
    if closed:
        if not config.IS_SERVER and sys.stdin.isatty():  # (its Claude Code was stopped: the terminal as it was)
            subprocess.run(["stty", "sane"], check=False)
        words = str(closed.get("said") or "")[:200]
        write_private(os.path.join(d, ATTENTION), {"kind": "answered", "answer": "n", "since": time.time(), "said": "",
                                                   "auto": True, "closed": True})
        log_.write(f"{ENDED_BY_ITSELF}: the posting has closed ({words!r}); not submitted.")
        done = drop_closed(other, row, log_, words)
        if view:
            from nuauto import daily
            daily.discord_assistant(f"**NUauto: {row.company}**\nThe posting has closed ({where}): the site says \"{words}\". "
                                    "The session ended by itself; " + (
                                        "dropped (Failed in the sheet). Still open after all? Set its Status back there."
                                        if done else "the sheet could not be changed: drop it yourself in Apply."))
    elif dropped:  # you chose "End: drop it" on the review page: the row is Failed already (review.drop_and_end)
        log_.write(f"{where.capitalize()}: dropped on the review page (marked Failed in the sheet); not submitted.")
    if free:  # you chose "End: requires free-response" on the review page: the row is marked, nothing went out
        log_.write(f"{where.capitalize()}: wants answers in your own words (tagged free-response in the sheet); not submitted.")
        dropped = True  # (from here on like a drop: no "Did it go through?", the row is left as it is)
    # End: it went through / not submitted (the homelab's End menu), or the agent's `submitted` (either machine)
    said = end_answer(d, ended) if (view or auto_end(d)) and not laptop and not dropped else None
    auto = auto_end(d) if said == "y" else None  # (the site confirmed it after your approved Submit: report_submitted)
    if auto and not config.IS_SERVER and sys.stdin.isatty():  # (its Claude Code was stopped: the terminal as it was)
        subprocess.run(["stty", "sane"], check=False)
    if said:  # the page says so (not the question) until the run closes; the lists leave it out (gui.assistants)
        write_private(os.path.join(d, ATTENTION), {"kind": "answered", "answer": said, "since": time.time(), "said": "",
                                                   **({"auto": True} if auto else {})})
        if auto:
            log_.write(f"{ENDED_BY_ITSELF}: the site confirmed it ({auto.get('said', '')[:200]!r}).")
        else:
            log_.write(f"{ENDED_ON_PAGE}: {'it went through' if said == 'y' else 'not submitted'}.")
    if auto and view:
        from nuauto import daily
        after = (" (its company site; it stays Applied)" if site else ", and its NUworks side is submitted by itself"
                 if not (other or hand) else "")
        daily.discord_assistant(f"**NUauto: {row.company}**\nSubmitted ({where}): the site says \"{auto.get('said', '')[:200]}\". "
                                f"The session ended by itself; marked Applied{after}.")
    if view and not laptop and not dropped and not said:  # the review page asks too: its Yes / No types your answer here (review.py)
        import time as t_
        write_private(os.path.join(d, ATTENTION), {"kind": "finish", "since": t_.time(), "time": t_.time(), "said": ""})
        from nuauto import daily
        from nuauto import review
        daily.discord_assistant(f"**NUauto: {row.company}**\nSession ended ({where}). Did it go through? Answer on the review page: "
                      f"{review.page_url(slot)}")
    reply = "laptop" if laptop else "n" if dropped else said
    try:
        while not laptop and not dropped and not said:
            reply = ask_line(f"\nDid you press Submit for {where} ({row.company}) and see the confirmation? "
                             "[y = yes / n = no / f = no: it wants answers in my own words (tag it free-response)]: ",
                             FINISH_WAIT if view else None)
            if reply is None:
                log_.write(f"No answer within {FINISH_WAIT // 3600} h: {where} left as it was (check it yourself).")
                break
            if reply == "f":
                mark_free(other, row, log_)
                reply = "n"
                break
            if reply in ("y", "n"):
                break
    except (KeyboardInterrupt, EOFError):
        reply = None if config.IS_SERVER else "n"  # the laptop as before; the homelab: nobody said (see record_outcome)
    if config.IS_SERVER:  # the queue reads this: an approved Submit nobody said the outcome of is never restarted
        from nuauto import remote
        remote.record_outcome(tab, number, url, approved=approved_submit(d), answer=reply)
    if reply != "y":
        if reply == "n" and not dropped:
            log_.write(f"Not submitted; {where} stays {row.status}.")
        return
    ws = sheet.open_other() if other else sheet.open_worksheet()
    if site:  # the NUworks side went out before: the company site was the part still owed
        sheet.mark_site_done(ws, row.number, row.url)
        log_.write(f"{where.capitalize()}: company site marked done (it stays Applied; nothing sent on NUworks again).")
        return
    sheet.mark_applied_by_hand(ws, row.number, row.url, how="on NUworks (nuauto assist; you pressed Submit)" if hand else
                               "on the company site (nuauto assist; you pressed Submit)")
    log_.write(f"{where.capitalize()} marked Applied (dated today).")
    if other or hand:  # an Other jobs tab job is not on NUworks; a by-hand row was the NUworks application itself
        return
    if config.IS_SERVER:  # (2026-11-12, your request) its NUworks side goes by itself: now, else the timer's next run
        sheet.append_note(ws, row.number, row.url, queued_note())
        log_.write("NUworks side: submitting the same job on NUworks now, by itself (no window; Ctrl+C stops)...")
        status, text = nuworks_side_now(ws, row.number, row.url)
        log_.write(f"NUworks side: {text}")
        return
    from nuauto import remote
    try:
        with remote.nuworks_turn():
            nuworks_side(ws, row.number)
    except remote.NuworksBusy as e:
        if config.REMOTE_ASSIST:  # the homelab's timer submits it once NUworks is free (nuworks_side_due)
            sheet.append_note(ws, row.number, row.url, queued_note())
            print(f"The NUworks side is not submitted now: {e} The homelab submits it by itself once NUworks is free.")
        else:  # Apply's Still owed offers it
            sheet.append_note(ws, row.number, row.url, f"NUworks side NOT submitted: {str(e).rstrip('.')}.")
            print(f"The NUworks side is not submitted now: {e} Retry it from Apply > Still owed (or `nuauto assist "
                  f"nuworks {row.number}`).")


def mark_free(other, row, log_):
    """You answered f at "Did you press Submit?": the row gets the free-response mark (sheet.mark_free_response)."""
    from nuauto import sheet
    try:
        ws = sheet.open_other() if other else sheet.open_worksheet()
        sheet.mark_free_response(ws, row.number, row.url)
        log_.write("Tagged free-response in the sheet (it stays as it was, for the assistant later).")
    except Exception as e:  # (no details: they may hold the sheet's own text)
        log_.write(f"Could not tag it free-response in the sheet ({type(e).__name__}): add it yourself.")


def mark_laptop(other, row, log_, why):
    """The guard left this run for the laptop (leave_for_laptop): the row gets LAPTOP_MARK (sheet.mark_on_laptop)."""
    from nuauto import sheet
    try:
        ws = sheet.open_other() if other else sheet.open_worksheet()
        sheet.mark_on_laptop(ws, row.number, row.url, why)
        log_.write("Marked in the sheet: do it on the laptop (the homelab won't start it again).")
    except Exception as e:  # (no details: they may hold the sheet's own text)
        log_.write(f"Could not mark it in the sheet ({type(e).__name__}); the homelab won't start it again all the same.")


# At the end of a row's Notes when the homelab's browser can't do it (a site that refuses an automated browser shows it
# a sign-in page with no way in): the homelab never starts it again; you do it on the laptop (sheet.mark_on_laptop).
LAPTOP_MARK = "DO ON THE LAPTOP: the homelab's browser was refused"
LAPTOP_FILE = "laptop.json"  # in a homelab run folder: you chose "do it on the laptop" (no "Did it go through?" then)
# Job sites the homelab leaves to the laptop (2026-12-16, your request: "they all have captchas"): a row whose link is on
# one never starts there (remote.plan), and a homelab session whose browser reaches one ends by itself, its row marked
# LAPTOP_MARK as "End: do it on the laptop" does (leave_for_laptop). The laptop's assistant works them as any other.
LAPTOP_SITES = {"smartrecruiters.com": "SmartRecruiters"}
LAPTOP_SITE_WHY = "captchas on every application"  # (after the site's name: the mark's reason, the queue's)
END_DELAY = 2  # seconds the end-laptop helper waits before /exit: Claude Code stops the agent first (continue: false)
# In a run folder: you chose "End: drop it" on the homelab's page (the row is Failed already), or the agent found the posting
# closed (either machine; "auto": the launcher drops the row, report_closed). No "Did it go through?" then.
DROP_FILE = "dropped.json"
# At the end of a row's Notes when its application wants answers in your own words (2026-11-06, your request): you ended
# the session with "End: requires free-response" (the review page) or answered f (the terminal). The app shows the row
# with a "free-response" tag; it stays where it was, for the assistant again later (sheet.mark_free_response).
FREE_MARK = "FREE RESPONSE: the application wants answers in your own words"
FREE_FILE = "free_response.json"  # in a homelab run folder: you chose "End: requires free-response" (no "Did it go through?")
# In a homelab run folder: you ended the session with "End: it went through" (y) or "End: not submitted" (n) on its screen
# (2026-11-12, your request: one End menu, no second question after): the launcher takes that answer instead of asking.
END_FILE = "end_answer.json"
ENDED_ON_PAGE = "Ended on the review page"  # the launcher's line then (review.ENDED waits for it in its terminal)
ENDED_BY_ITSELF = "Ended by itself"  # its line after the agent's `submitted` or `closed` (review.ENDED too)


END_FRESH = 120  # seconds: an End-menu answer counts only if given this close to the session's end (end_answer)


def end_answer(d, ended):
    """Your answer from the End menu (END_FILE in the run folder d): "y", "n", or None (not given there; or given over
    END_FRESH before the session ended at `ended`: its /exit did not take then, so the end question asks again)."""
    try:
        with open(os.path.join(d, END_FILE)) as f:
            data = json.load(f)
        a, at = data.get("answer"), float(data.get("at"))
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    return a if a in ("y", "n") and at >= ended - END_FRESH else None


def laptop_site(url):
    """The name of the LAPTOP_SITES job site this link is on ("SmartRecruiters"), or None."""
    h = host(url or "")
    return next((name for d, name in LAPTOP_SITES.items() if h == d or h.endswith("." + d)), None)


def leave_for_laptop(d, state):
    """(homelab, the PostToolUse hook) The browser is on a LAPTOP_SITES page now: the run is left for the laptop
    (LAPTOP_FILE, with the site: no "Did it go through?", and run_locked marks the row) and ends: the agent stops at once
    (the reason returned: Claude Code's continue: false) and a helper types /exit (end_later). None when not: the laptop,
    a by-hand NUworks row, or a run where you approved a Submit (that one needs its answer)."""
    import time
    site = laptop_site(state.get("current_url"))
    if not site or not config.IS_SERVER or state.get("hand") or approved_submit(d):
        return None
    path = os.path.join(d, LAPTOP_FILE)
    if not os.path.exists(path):
        write_private(path, {"by": "NUauto", "site": site, "at": time.time()})
        log(d, f"LEFT FOR THE LAPTOP: a {site} page ({LAPTOP_SITE_WHY}); the session ends by itself")
    end_later(d)
    return (f"A {site} application: NUauto leaves it for the laptop ({LAPTOP_SITE_WHY}) and ends this session now. "
            "Do nothing more.")


def end_later(d):
    """(homelab) /exit in this session's terminal in a moment, as the End menu types it, by a process of its own
    (end_main): the hook returns first, so Claude Code has stopped the agent by then."""
    subprocess.Popen([*answer_prefix(), "end-laptop"], env={**os.environ, STATE_ENV: d}, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def end_main():
    """end-laptop (end_later's process; nobody reads its output), for a run left for the laptop (LAPTOP_FILE) or one the
    agent reported submitted (auto_end) or closed (auto_drop): /exit in the run's terminal (review.end_session), up to 3 tries until the
    launcher says it ended; one such process per run at a time. The laptop has no tmux: there Claude Code itself is
    stopped (stop_claude). What happened goes in actions.log."""
    import time
    d = os.environ.get(STATE_ENV) or ""
    laptop = os.path.exists(os.path.join(d, LAPTOP_FILE))
    closed = not laptop and auto_drop(d)
    if not laptop and not closed and not auto_end(d):
        return
    tag = "LEFT FOR THE LAPTOP" if laptop else "CLOSED" if closed else "SUBMITTED"
    try:
        with open(os.path.join(d, "end_laptop.lock"), "a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return  # another one is typing it
            if not config.IS_SERVER:  # the laptop's session runs in a window of its own, not in tmux
                time.sleep(END_DELAY)
                return stop_claude(d, tag)
            from nuauto import review
            with open(os.path.join(d, "state.json")) as g:
                s = {"state": json.load(g), "run": d}
            for _ in range(3):
                time.sleep(END_DELAY)
                try:
                    review.end_session(s)
                except ValueError as e:  # not in tmux, or its terminal shows no assistant now (it has ended)
                    return log(d, f"{tag}: /exit not typed: {e}")
                screen_ = review.terminal(s)  # (read once)
                if any(m in screen_ for m in review.ENDED):
                    return log(d, f"{tag}: /exit typed, the session ended")
            log(d, f"{tag}: the session did not end: end it from its screen")
            write_private(os.path.join(d, ATTENTION), {"kind": "waiting", "since": time.time(), "time": time.time(),
                                                       "said": "Left for the laptop, but it did not end: End it here."
                                                       if laptop else "The posting has closed, but it did not end: End: "
                                                       "drop it." if closed else "Submitted, but it did not end: End: it went through."})
    except Exception as e:  # (never loud: nobody reads this process)
        log(d, f"{tag}: /exit not typed ({type(e).__name__}): end it from its screen")


CLAUDE_PID = "claude.pid"  # in the run folder: the launcher's Claude Code (the laptop's end after `submitted` / `closed`: stop_claude)


def stop_claude(d, tag):
    """(the laptop) End this run's Claude Code as closing its window would (SIGTERM: it exits cleanly; tested
    2026-12-18); the launcher then goes on as after /exit. Only the process the launcher started (CLAUDE_PID), and only
    while it is still Claude Code."""
    import signal
    try:
        with open(os.path.join(d, CLAUDE_PID)) as f:
            pid = int(f.read().strip())
    except (OSError, ValueError):
        return log(d, f"{tag}: Claude Code not stopped (the launcher's pid is missing): type /exit")
    if os.path.isdir("/proc/self"):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv = f.read()
        except OSError:
            return log(d, f"{tag}: Claude Code had ended")
        if b"claude" not in argv:
            return log(d, f"{tag}: Claude Code had ended (its pid is another program's now)")
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return log(d, f"{tag}: Claude Code had ended")
    log(d, f"{tag}: Claude Code stopped, the session ended")


BROWSER_DIR = "browser"  # in the run folder: the browser tool's own output (downloads, snapshots) and the resume copy


def approved_submit(d):
    """True if you approved a Submit-type action in this run (actions.log: an approval, a pass that was used, or a Submit
    that ran: submit_ran)."""
    try:
        with open(os.path.join(d, "actions.log")) as f:
            text = f.read()
    except OSError:
        return False
    return "APPROVED on the review page by" in text or "(approved on the review page by" in text or "SUBMIT DONE:" in text


FINISH_WAIT = 24 * 3600  # (homelab) how long "Did you press Submit?" waits for your answer before leaving the row as it was


def ask_line(prompt, timeout=None):
    """input(), lowercased; with a timeout (seconds): None when nothing came in time."""
    if timeout is None:
        return input(prompt).strip().lower()
    import select
    print(prompt, end="", flush=True)
    ready, _, _ = select.select([sys.stdin], [], [], timeout)
    if not ready:
        print()
        return None
    line = sys.stdin.readline()
    if not line:
        raise EOFError
    return line.strip().lower()


# The NUworks side of a company-site application (2026-11-12, your request: "so we don't have jobs going to still owed"):
# after a homelab session's Yes the row's Notes get QUEUED and the homelab submits it by itself (nuworks_side_now: at once,
# else its timer every 10 minutes, nuworks_side_due); the laptop queues it there too when NUworks was busy. Its outcome
# note follows. Notes with a NOT_SENT text after the last QUEUED: it did not go out; Apply's Still owed offers it to you.
QUEUED = "NUworks side queued"
NOT_SENT = ("NUworks side NOT submitted", "before Submit; not submitted")
QUEUED_STUCK = 3600  # seconds: a row queued this long without going out shows in Still owed again (queued_stuck)


def queued_note(now=None):
    from datetime import datetime
    return f"{QUEUED} {(now or datetime.now()):%Y-%m-%d %H:%M}: NUauto on the homelab submits it by itself."


def nuworks_side_state(notes):
    """Where a NUworks-tab row's NUworks side stands, from its Notes (the latest NUworks-side note counts): "done" (it
    went out, or Submit was clicked there: nuworks_side_blocked), "queued" (the homelab submits it by itself), "retry"
    (it did not go out: yours, in Apply's Still owed), or None (nothing about it)."""
    if nuworks_side_blocked(notes):
        return "done"
    queued, not_sent = notes.rfind(QUEUED), max(notes.rfind(m) for m in NOT_SENT)
    if queued >= 0 and queued > not_sent:
        return "queued"
    return "retry" if not_sent >= 0 else None


def queued_stuck(notes, now=None):
    """A queued NUworks side that did not go out by itself (queued over QUEUED_STUCK ago, or no homelab assistant to
    send it): Apply's Still owed shows it again, with Submit on NUworks too."""
    from datetime import datetime
    if not config.REMOTE_ASSIST:
        return True
    stamps = re.findall(re.escape(QUEUED) + r" (\d{4}-\d\d-\d\d \d\d:\d\d)", notes)
    if not stamps:
        return True
    since = datetime.strptime(stamps[-1], "%Y-%m-%d %H:%M")
    return ((now or datetime.now()) - since).total_seconds() > QUEUED_STUCK


NUWORKS_LATER = ("NUworks is busy now (an Apply run, the update, a by-hand session or the laptop's turn): it stays queued "
                 "and the homelab tries again every 10 minutes.")


def nuworks_side_now(ws, number, url):
    """(homelab; 2026-11-12, your request) Submit a queued row's NUworks side now, by itself: the tested NUworks code
    (apply.submit_nuworks_side: Apply's checks, a screenshot before Submit, the confirmation checked after), with no
    window (nobody watches it) and nobody to ask (a question the answer bank can't answer stops it before Submit: the
    row goes to Still owed with why). One NUworks run at a time: not beside a by-hand session, a run holding the NUworks
    browser (Apply, the update), or the laptop's NUworks turn. Never from an agent's shell (CLAUDECODE).
    Returns (status, what to say): "sent" (its outcome is in Notes), "busy" (stays queued: the timer tries again),
    "skip" (the row is not queued any more)."""
    from nuauto import apply
    from nuauto import browser
    from nuauto import remote
    from nuauto import sheet
    if os.environ.get("CLAUDECODE"):
        return "busy", "not from a Claude Code session (it submits a real application): it stays queued."
    if nuworks_session():
        return "busy", NUWORKS_LATER
    try:
        browser.lock_profile("nuauto assist (NUworks side, by itself)")  # submit_nuworks_side's launch() reuses it
    except browser.ProfileBusy:
        return "busy", NUWORKS_LATER
    headless = os.environ.get("AUTO_HEADLESS")
    try:
        if nuworks_session():  # (one could have started meanwhile; with the browser held, no other can now)
            return "busy", NUWORKS_LATER
        with remote.nuworks_turn():
            row = next((r for r in sheet.read_rows(ws) if r.number == number), None)
            if row is None or row.url != url or row.status != "Applied" or nuworks_side_state(row.notes) != "queued":
                return "skip", "the row is not queued for it any more: nothing sent."
            os.environ["AUTO_HEADLESS"] = "1"
            return "sent", apply.submit_nuworks_side(row, ws, answers.NoTerminalIO())
    except remote.NuworksBusy:
        return "busy", NUWORKS_LATER
    finally:
        browser.unlock_profile()
        if headless is None:
            os.environ.pop("AUTO_HEADLESS", None)
        else:
            os.environ["AUTO_HEADLESS"] = headless


def nuworks_side_due():
    """(homelab, its timer every 10 minutes: `nuauto assist auto`) The oldest queued NUworks side, submitted now
    (nuworks_side_now). One per run: a submit takes a minute or two, the timer's run has 5. Any hour: it pings nobody."""
    from nuauto import sheet
    if not (config.IS_SERVER and config.REMOTE_ASSIST):
        return
    try:
        ws = sheet.open_worksheet(interactive=False)
        due = [r for r in sheet.read_rows(ws) if r.status == "Applied" and nuworks_side_state(r.notes) == "queued"]
    except Exception:  # quiet, like the rest of the timer's run (the Google login has its own warnings); a row that
        return          # stays queued shows in Still owed again after QUEUED_STUCK (queued_stuck)
    if not due:
        return
    r = min(due, key=lambda r: (re.findall(re.escape(QUEUED) + r" ([\d: -]{16})", r.notes) or [""])[-1])
    status, text = nuworks_side_now(ws, r.number, r.url)
    print(f"NUworks side of row {r.number} ({r.company}): {text}")


def nuworks_side_blocked(notes):
    """Why the NUworks side must not be (re)submitted, from the row's Notes; None = go ahead. Once Submit was
    clicked there, only the user can tell whether it went through (the older notes are matched too)."""
    if "NUworks side submitted" in notes:
        return "the NUworks side is already submitted."
    if any(m in notes for m in ("NUworks side: Submit clicked", "after Submit was clicked")):
        return ("Submit was already clicked on NUworks once; check NUworks by hand. If it did not go through, "
                "delete that note in the sheet and run this again.")
    return None


def nuworks_side(ws, number, io=None):
    """Company site done -> submit the same job on NUworks too (apply.submit_nuworks_side: tested NUworks
    code, not the agent). io: answers.JsonIO when the GUI runs it."""
    from nuauto import apply
    from nuauto import sheet
    row = next((r for r in sheet.read_rows(ws) if r.number == number), None)
    if row is None or row.status != "Applied":
        sys.exit(f"Row {number} is not Applied; the NUworks side runs only after the company site is done.")
    blocked = nuworks_side_blocked(row.notes)
    if blocked:
        sys.exit(f"Row {number}: {blocked}")
    print(f"\nNow submitting row {number} on NUworks too (Ctrl+C stops)...")
    print(apply.submit_nuworks_side(row, ws, io))


def list_rows():
    from nuauto import sheet
    rows = [r for r in sheet.read_rows(sheet.open_worksheet()) if r.status == "Needs Human"]
    targets = [(r, *assist_target(r.notes)) for r in rows]
    agent = [(r, u) for r, u, why in targets if u]
    other = [(r, why) for r, u, why in targets if not u]
    print("Company-site applications (nuauto assist <row>):" if agent else "No company-site applications waiting.")
    for r, u in agent:
        print(f"  row {r.number:<3} {r.company[:25]:25} {r.title[:38]:38} {host(u)}")
    if other:
        print("Not for the agent:")
        for r, why in other:
            print(f"  row {r.number:<3} {r.company[:25]:25} {why}")


def list_other():
    from nuauto import sheet
    ready = [(r, *other_target(r)) for r in sheet.read_rows(sheet.open_other()) if r.status == "Approved"]
    print(f"{sheet.OTHER_TAB} tab, Approved (nuauto assist other <row>):" if ready else
          f"No Approved rows in the {sheet.OTHER_TAB} tab.")
    for r, u, why in ready:
        print(f"  row {r.number:<3} {r.company[:25]:25} {r.title[:38]:38} {host(u) if u else why}")


def add_other(url, company, title, interactive=True):
    """A job that is not on NUworks -> the Other jobs tab as Approved (you adding it is the go-ahead); the tab is made
    if the sheet has none. Returns its row number. SheetError if the link is not one the agent may open, or is there.
    interactive=False (the GUI): never opens Google's login page. (manage.add: the same for either tab.)"""
    from nuauto import manage
    return manage.add("other", url, company, title, interactive=interactive)


def main_other(args, url):
    """nuauto assist other [<row> | add <url> <company> <title>]"""
    from nuauto import sheet
    try:
        if not args:
            return list_other()
        if len(args) == 1 and args[0].isdigit():
            return run(int(args[0]), url, other=True)
        if len(args) == 4 and args[0] == "add":
            n = add_other(*args[1:])
            return print(f"Added as {sheet.OTHER_TAB} row {n} (Approved). Start the agent: nuauto assist other {n}")
    except sheet.SheetError as e:
        sys.exit(str(e))
    sys.exit(__doc__)


def main(argv):
    args, url, ui = list(argv), None, None
    for flag in ("--url", "--ui"):
        if flag in args:
            i = args.index(flag)
            if i + 1 >= len(args):
                sys.exit(__doc__)
            if flag == "--url":
                url = args[i + 1]
            else:
                ui = args[i + 1]
            del args[i:i + 2]
    if ui not in (None, "json"):
        sys.exit(__doc__)
    if not args:
        return list_rows()
    if args[0] in ("auto", "queue", "start", "sessions", "claim", "unclaim", "nuworks-turn", "nuworks-done"):
        from nuauto import remote  # the homelab's queue, claims and NUworks turn
        return remote.main(args)
    if args[0] == "other":
        return main_other(args[1:], url)
    if len(args) == 2 and args[0] == "nuworks" and args[1].isdigit():  # retry / catch up the NUworks side
        from nuauto import apply
        from nuauto import remote
        from nuauto import sheet
        if config.IS_SERVER and not config.REMOTE_APP:
            sys.exit("The NUworks side runs on the laptop (you at a terminal or the GUI); on the homelab only from "
                     "NUauto's page there (Settings > Homelab > NUauto on your homelab, on the laptop).")
        apply.refuse_unattended(ui)  # a real NUworks submit: you at a terminal or the GUI, never an agent
        if nuworks_session():
            sys.exit(NUWORKS_BUSY)
        try:
            with remote.nuworks_turn():
                return nuworks_side(sheet.open_worksheet(), int(args[1]), answers.JsonIO() if ui == "json" else None)
        except remote.NuworksBusy as e:
            sys.exit(f"Not now: {e}")
    if len(args) == 1 and args[0].isdigit():
        from nuauto import sheet
        try:
            return run(int(args[0]), url)
        except sheet.LimitReached as e:
            sys.exit(str(e))
    sys.exit(__doc__)


def cli(argv):
    """This file's command line: `hook pre|post` (Claude Code's hooks), the answer-bank commands, else main()."""
    if argv[:1] == ["hook"] and argv[1:2] in (["pre"], ["post"]):
        hook_main(argv[1])
    elif argv[:1] == ["attention"] and argv[1:2] in (["stop"], ["notification"], ["clear"]):
        attention_main(argv[1])
    elif argv == ["end-laptop"]:  # (leave_for_laptop's helper; the agent's Bash runs only BASH_COMMANDS)
        end_main()
    elif argv[:1] and argv[0] in BASH_COMMANDS:
        bank(argv)
    else:
        main(argv)


if __name__ == "__main__":
    cli(sys.argv[1:])
