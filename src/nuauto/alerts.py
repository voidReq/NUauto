"""Job alert emails as a source of Summer internships (intern.py): LinkedIn's saved-search alerts, and Handshake's
(sent to this Gmail, or forwarded to it from your school address). Each internship they list is looked up on the
company's own job site (the job boards of the companies zshah101's list reads: its data/companies.json); found, it is
read and scored like a list's job; not found, it shows in Review as a link for you to open.

Read with the read-only Gmail login (mail.session; your call 2026-12-16): only the alert senders' mail (QUERY, then
kind() on each message), never the rest of your inbox; what is kept of a message is each job's title, company, place
and link. NUauto never opens LinkedIn or Handshake pages: their links are only shown to you (postings.never_read
refuses those hosts everywhere it reads).

  nuauto intern alerts [days]    what the alert emails of the last days (default 14) list (read-only: nothing saved)
"""
import hashlib
import html
import json
import os
import re
import urllib.error
import urllib.request
from datetime import date, datetime
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote, urlencode, urlparse

from nuauto import config
from nuauto import intern
from nuauto import mail

# LinkedIn's saved-search alerts come from either (not its other mail: notifications, messages, applications)
LINKEDIN_FROM = ("jobalerts-noreply@linkedin.com", "jobs-listings@linkedin.com")
HANDSHAKE_SITE = "joinhandshake.com"
# Gmail search: the alert senders, or a forward of one (kind() checks each message again)
QUERY = ("(" + " OR ".join(f"from:{a}" for a in LINKEDIN_FROM) + f" OR from:{HANDSHAKE_SITE} OR "
         "(subject:(fw OR fwd) (handshake OR " + " OR ".join(f'"{a}"' for a in LINKEDIN_FROM) + ")))")
DAYS = 14          # how far back the mail is read (each message once)
KEEP_DAYS = 90     # message ids remembered this long (read ones are never read again)
ALERT_DAYS = 30    # a job counts as open while an alert listed it this recently (an alert never says it closed)
FIND_PER_RUN = 40  # jobs looked up on the companies' job sites per run
FIND_TRIES = 7     # runs (one a day) a job not found is looked up again: the company may post it on its site later
BOARDS_PER_JOB = 3
WORKDAY_PAGES = 3  # Workday gives 20 jobs a page: up to this many pages of one search
REGISTRY = "https://raw.githubusercontent.com/zshah101/Automated-List-Of-Summer-2027-and-Fall-2026-Tech-Internships/main/data/companies.json"

JOB_LINKS = {  # a job's own link in each source's mail: group 1 = its id there
    "linkedin": re.compile(r"https?://(?:[a-z]+\.)?linkedin\.com/(?:comm/)?jobs/(?:view/(?:[^/?#\s]*?-)?|"
                           r"[^\s\"'<>]*?[?&](?:currentJobId|jobId)=)(\d{6,})", re.I),  # (/jobs/search?currentJobId=)
    "handshake": re.compile(r"https?://(?:[a-z0-9-]+\.)*joinhandshake\.com/(?:stu/|e/\d+/)?(?:jobs|job-search|postings)/"
                            r"(\d{4,})", re.I),
}
LINK_OF = {"linkedin": "https://www.linkedin.com/jobs/view/{}/", "handshake": "https://app.joinhandshake.com/jobs/{}"}
COMPANY_PAGE = re.compile(r"(linkedin\.com/(comm/)?company/|joinhandshake\.com/(stu/)?(employers|companies)/)", re.I)
FORWARD = re.compile(r"^\s*(fw|fwd)\s*:", re.I)
# Handshake's other mail by its subject (an application sent, a message, the account's notices such as "Your primary
# email address was updated"): never read as an alert. Phrases where a job title could hold the word: "Application
# Security Intern", "Applied Scientist Intern" and "Design Verification Intern" are alerts.
NOT_ALERT = re.compile(
    r"\b(confirm|password|welcome|invit|interview|messaged?\b|verify|verification (code|link|email)"
    r"|your application|application (to|for|was|has|is|status|update|submitted|received|viewed|sent)\b"
    r"|you(['’]ve| have)? (just )?applied|applied (to|for)\b|(an|your|job) offer\b"
    r"|email address|primary email|your account|account (settings|security|access)\b|unsubscri|deactivat"
    r"|(new|unusual) (sign[- ]?in|log[- ]?in|device))", re.I)
VIEW = re.compile(r"^\s*view job:\s*(\S+)", re.I)  # LinkedIn's plain text: the job's lines, then "View job: <link>"
SEPARATOR = re.compile(r"^\s*[-=_*]{8,}\s*$")
SPLIT = re.compile(r"\s+[·•|]\s+")  # "Acme · Boston, MA (Hybrid)"
HEADER = re.compile(r"^(your job alert\b|(a |an |\d+\+? )?new jobs? (in .* )?match|\d+\+? new jobs?\b|jobs? match(es)? your|"
                    r"jobs? (for|picked) |jobs you may be interested in|top job picks|jobs similar to|"
                    r"manage (your )?(job )?alerts|see all jobs|unsubscribe|\[image)", re.I)
EXTRA = re.compile(r"^(actively recruiting|actively hiring|this company is actively hiring|easy apply|promoted|"
                   r"be an early applicant|apply with .*|apply now|apply|view job|save|new|viewed|featured|recommended|"
                   r"\d+\+? (school )?alum(n\w*)?( works? here)?|\d+\+? connections?( work here)?|\d+\+? applicants?|"
                   r"posted .*|apply by .*|.*\$\s?\d.*|paid|unpaid|top applicant|in your network|"
                   r"responses managed off linkedin|fast[- ]growing( company)?|.*\bbenefits?|"
                   r"(be among the first|over) \d+ applicants)$", re.I)
JOB_TYPE = re.compile(r"^(internship|intern|full[- ]time|part[- ]time|on[- ]?site|remote|hybrid|co-?op|job|"
                      r"seasonal|temporary|contract)$", re.I)
STATE = re.compile(r",\s*([A-Z]{2})\b")
PLACE_WORDS = re.compile(r"\b(remote|hybrid|on-?site|united states|usa|metropolitan|metro area|bay area|metroplex|"
                         r"greater [a-z]+)\b", re.I)
METROS = {  # LinkedIn's area names as a city the lists' places can be compared with (intern.same_place)
    "new york city metropolitan area": "New York, NY", "greater new york city area": "New York, NY",
    "san francisco bay area": "San Francisco, CA", "greater boston": "Boston, MA", "greater seattle area": "Seattle, WA",
    "washington dc-baltimore area": "Washington, DC", "greater chicago area": "Chicago, IL",
    "los angeles metropolitan area": "Los Angeles, CA", "dallas-fort worth metroplex": "Dallas, TX",
    "atlanta metropolitan area": "Atlanta, GA", "denver metropolitan area": "Denver, CO",
    "greater philadelphia": "Philadelphia, PA", "greater houston": "Houston, TX", "austin, texas metropolitan area": "Austin, TX",
    "greater minneapolis-st. paul area": "Minneapolis, MN", "greater pittsburgh region": "Pittsburgh, PA",
    "raleigh-durham-chapel hill area": "Raleigh, NC", "salt lake city metropolitan area": "Salt Lake City, UT",
    "san diego metropolitan area": "San Diego, CA", "greater phoenix area": "Phoenix, AZ",
}
HS_PARTS = {"job-list-employer": "company", "job-list-title": "title", "job-list-meta": "meta"}
HS_TRACKED = re.compile(r"^https?://(?:[a-z0-9-]+\.)*joinhandshake\.com/(?:c|ls|e)/", re.I)  # its click-tracking links
INTERN = re.compile(r"\bintern(ship)?s?\b|\bsummer\b", re.I)
OTHER_SEASON = re.compile(r"\b(spring|fall|autumn|winter)\b", re.I)
CO_OP = re.compile(r"\bco-?op\b", re.I)


# ---------------------------------------------------------------- one message (pure: offline-tested)

def address(sender):
    """The address of a From header: 'LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>' -> the part in <>."""
    m = re.search(r"<([^>]+)>", sender or "")
    return (m.group(1) if m else sender or "").strip().lower()


def kind(msg):
    """Which alert a message is: "linkedin", "handshake", or None (anything else, even from those sites)."""
    sender, subject = address(msg.get("from")), msg.get("subject") or ""
    body = f"{msg.get('plain') or ''}\n{msg.get('html') or ''}".lower()
    forward = bool(FORWARD.search(subject))
    if sender in LINKEDIN_FROM or (forward and any(a in body for a in LINKEDIN_FROM)):
        return "linkedin"
    if (sender.endswith("@" + HANDSHAKE_SITE) or sender.endswith("." + HANDSHAKE_SITE)
            or (forward and HANDSHAKE_SITE in body)) and not NOT_ALERT.search(subject):
        return "handshake"
    return None


def unwrap(url):
    """A link as it was before a mail program wrapped it (Outlook's Safe Links, Google's redirect)."""
    u = urlparse(html.unescape(str(url or "").strip()))
    h, q = (u.hostname or "").lower(), parse_qs(u.query)
    if h.endswith("safelinks.protection.outlook.com") and q.get("url"):
        return q["url"][0]
    if h in ("google.com", "www.google.com") and u.path == "/url" and q.get("q"):
        return q["q"][0]
    return str(url or "").strip()


class _Lines(HTMLParser):
    """The HTML's text, one line per block (paragraph, cell, line break), each with the links it is inside."""
    BLOCK = {"p", "div", "br", "tr", "td", "th", "li", "ul", "ol", "table", "tbody", "thead", "section", "article",
             "center", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}
    SKIP = {"script", "style", "head", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines, self.text, self.hrefs, self.links, self.skip = [], [], [], [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag in self.BLOCK:
            self.flush()
        if tag == "a":
            self.links.append(dict(attrs).get("href") or "")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        if tag == "a" and self.links:
            self.links.pop()
        if tag in self.BLOCK:
            self.flush()

    def handle_data(self, data):
        t = " ".join(data.split())
        if t and not self.skip:
            self.text.append(t)
            if self.links and self.links[-1] and self.links[-1] not in self.hrefs:
                self.hrefs.append(self.links[-1])

    def flush(self):
        t = " ".join(self.text).strip()
        if t:
            self.lines.append((t, self.hrefs))
        self.text, self.hrefs = [], []


class _HandshakeCards(HTMLParser):
    """Handshake's job cards (its saved-search alerts, 2026): each job is one link (its click-tracking address, no job
    number in it) holding the employer, the title and a line of pay, kind of job and place ("$28/hr • Internship •
    Hartford, CT (Onsite)"), as spans of class job-list-employer / -title / -meta. In a forward that dropped the
    classes: the link's own pieces of text, in that order, the last with its dots."""
    VOID = {"br", "img", "hr", "meta", "input", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.href, self.parts, self.pieces, self.stack, self.buf = [], None, {}, [], [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a":
            self.href, self.parts, self.pieces, self.stack, self.buf = a.get("href") or "", {}, [], [], []
        elif self.href is not None:
            self.piece()
            if tag not in self.VOID:
                self.stack.append((tag, next((HS_PARTS[c] for c in (a.get("class") or "").split() if c in HS_PARTS), None)))

    def handle_endtag(self, tag):
        if self.href is None:
            return
        self.piece()
        if tag == "a":
            self.card()
            self.href = None
            return
        for k in range(len(self.stack) - 1, -1, -1):
            if self.stack[k][0] == tag:
                del self.stack[k:]
                break

    def handle_data(self, data):
        t = " ".join(data.split())
        if self.href is None or not t:
            return
        self.buf.append(t)
        part = next((c for _, c in reversed(self.stack) if c), None)
        if part:
            self.parts[part] = f"{self.parts.get(part, '')} {t}".strip()

    def piece(self):
        if self.buf:
            self.pieces.append(" ".join(self.buf))
        self.buf = []

    def card(self):
        href, p = unwrap(self.href), self.parts
        if not p.get("title") and len(self.pieces) >= 3 and re.search(r"[•·]", self.pieces[-1]) \
                and (JOB_LINKS["handshake"].search(href) or HS_TRACKED.search(href)):
            p = {"company": self.pieces[0], "title": self.pieces[1], "meta": self.pieces[-1]}
        if p.get("title") and p.get("company"):
            self.out.append((href, p["company"], p["title"], p.get("meta", "")))


def handshake_cards(rich):
    """The jobs of Handshake's job cards (_HandshakeCards) as jobs_in gives them: the job number when its link has one,
    else a number made of the employer, title and place (the same job in two emails: the same); the link as the email
    gives it (Handshake's, never opened by NUauto); "internship" when its line says so (Handshake's kind of job)."""
    p = _HandshakeCards()
    p.feed(rich or "")
    p.close()
    out, seen = [], set()
    for href, company, title, meta in p.out:
        parts = [x.strip() for x in re.split(r"\s*[•·]\s*", meta) if x.strip()]
        place = next((x for x in reversed(parts) if looks_place(x) or re.search(r"\((on-?site|remote|hybrid)\)", x, re.I)), "")
        m = JOB_LINKS["handshake"].search(href)
        jid = m.group(1) if m else "c" + hashlib.sha1(f"{company}|{title}|{place}".lower().encode()).hexdigest()[:12]
        if jid in seen:
            continue
        seen.add(jid)
        out.append({"id": jid, "title": title, "company": company, "place": place,
                    "link": LINK_OF["handshake"].format(jid) if m else href,
                    **({"internship": True} if any(re.search(r"\binternship\b", x, re.I) for x in parts) else {})})
    return out


def html_lines(rich):
    p = _Lines()
    p.feed(rich or "")
    p.close()
    p.flush()
    return p.lines


def plain_lines(plain):
    """Plain text as html_lines gives HTML: (the line without its links, its links)."""
    out = []
    for line in (plain or "").splitlines():
        urls = [u.rstrip(".,;>)") for u in mail.URL.findall(line)]
        text = " ".join(mail.URL.sub(" ", line).replace("<>", " ").split()).strip(" <>")
        if text or urls:
            out.append((text, urls))
    return out


def cards(lines, job_re):
    """[(job id, link, [lines])] where each job's link comes first (its title, or its picture), then its lines (company,
    place...) up to the next job's link or any other link (See all jobs, settings). A link to the company's page on
    the site doesn't end a card. Another link to a job seen before adds to that job's card."""
    out, by_id, cur = [], {}, None
    for text, hrefs in lines:
        ids = [(m.group(1), u) for u in map(unwrap, hrefs) for m in [job_re.search(u)] if m]
        if ids:
            jid, link = ids[0]
            if jid not in by_id:
                by_id[jid] = (jid, link, [])
                out.append(by_id[jid])
            cur = by_id[jid]
            if text:
                cur[2].append(text)
        elif hrefs and not any(COMPANY_PAGE.search(unwrap(h)) for h in hrefs):
            cur = None
        elif cur is not None and text:
            cur[2].append(text)
    return out


def view_cards(plain, job_re):
    """LinkedIn's plain text: each job's lines, then "View job: <link>" (a line of dashes between jobs). Lines with a
    link of their own ("Manage alerts: <link>") are never a job's."""
    out, block = [], []
    for line in (plain or "").splitlines():
        m = VIEW.match(line)
        if m:
            u = unwrap(m.group(1).strip("<>"))
            j = job_re.search(u)
            if j and block:
                out.append((j.group(1), u, block))
            block = []
        elif SEPARATOR.match(line):
            block = []
        elif line.strip() and not mail.URL.search(line):
            block.append(" ".join(line.split()))
    return out


def looks_place(p):
    m = STATE.search(p)
    from nuauto import insights
    return bool((m and m.group(1) in insights.STATES) or PLACE_WORDS.search(p) or p.lower() in METROS)


def fields(lines):
    """(title, company, place) from a card's lines: the title first, then "Company · Place" (LinkedIn) or the company
    and the place on lines of their own; badges (Easy Apply, Actively recruiting, pay...) left out. None if no title."""
    lines = [ln for ln in lines if not HEADER.search(ln)]
    if not lines:
        return None
    title, rest = lines[0], lines[1:]
    parts = [p.strip() for ln in rest for p in SPLIT.split(ln) if p.strip()]
    parts = [p for p in parts if not EXTRA.match(p)]
    place = next((p for p in parts if looks_place(p)), "")
    company = next((p for p in parts if p != place and not looks_place(p) and not JOB_TYPE.match(p)), "")
    return title, company, place


def tail_fields(lines):
    """(title, company, place) from a "View job:" block: the job's three lines come last (LinkedIn's plain text: title,
    company, place, then badges such as "Apply with resume & profile"), after the email's own lines for the first job
    ("Your job alert for ...", "3 new jobs match your preferences."). The place is the last line from the third on that
    looks like one (a badge the patterns don't know may follow it), else the last line. None without two lines."""
    rest = [ln for ln in lines if not (HEADER.search(ln) or EXTRA.match(ln) or JOB_TYPE.match(ln) or ln.endswith(":"))]
    i = next((k for k in range(len(rest) - 1, 1, -1) if looks_place(rest[k])), None)
    if i is None and len(rest) >= 3:
        i = len(rest) - 1
    title, company, place = (rest[i - 2], rest[i - 1], rest[i]) if i is not None else \
        (rest[-2], rest[-1], "") if len(rest) == 2 else (None, None, None)
    if title and not place and SPLIT.search(company):  # "Acme · Boston, MA" on one line
        company, place = [p.strip() for p in SPLIT.split(company, maxsplit=1)]
    return (title, company, place) if title else None


def jobs_in(msg, source):
    """The jobs one alert email lists: [{"id", "title", "company", "place", "link"}, "internship" when Handshake says
    so] (link: the job on that site, without tracking where it has a job number). Handshake's job cards first
    (handshake_cards), LinkedIn's plain text first ("View job:" lines, tail_fields); else the HTML's job cards (a job's
    link, then its lines), else the plain text's."""
    job_re = JOB_LINKS[source]
    if source == "handshake":
        cards_ = handshake_cards(msg.get("html"))
        if cards_:
            return cards_
    found, read = (view_cards(msg.get("plain"), job_re) if source == "linkedin" else []), tail_fields
    if not found:
        found, read = cards(html_lines(msg.get("html")), job_re) or cards(plain_lines(msg.get("plain")), job_re), fields
    out = []
    for jid, _, lines in found:
        f = read(lines)
        if f and f[0] and f[1]:
            out.append({"id": jid, "title": f[0], "company": f[1], "place": f[2], "link": LINK_OF[source].format(jid)})
    return out


def season(title):
    """What a title says of the term: "stated" (TERM's season or year), "other" (another season or year), "" (none)."""
    word, year = intern.TERM.split()[0].lower(), intern.TERM.split()[-1]
    t = title.lower()
    years = set(re.findall(r"\b(20\d\d)\b", t))
    if years and year not in years:
        return "other"
    if OTHER_SEASON.search(t) and word not in t:
        return "other"
    return "stated" if word in t or year in years else ""


def what(title, internship=False):
    """"intern" for an internship NUauto keeps, else why not ("not an internship", "another season"). `internship`:
    the email says it is one (Handshake's kind of job), whatever its title."""
    if not (INTERN.search(title) or internship) or (CO_OP.search(title) and not re.search(r"\bintern", title, re.I)):
        return "not an internship"
    return "another season" if season(title) == "other" else "intern"


def place_of(text):
    """An alert's place as the lists write theirs ("Boston, MA"); LinkedIn's area names as their city."""
    t = re.sub(r"\s*\((hybrid|remote|on-?site)\)$", "", str(text or "").strip(), flags=re.I)
    return intern.places(METROS.get(t.lower(), t))


# ---------------------------------------------------------------- the companies' job sites (pure parts tested)

NOISE = frozenset("""summer fall autumn winter spring intern interns internship internships program programme programs
the of for and a an to in at on with by or bs ba ms ma mba phd undergraduate undergrad graduate grad masters bachelors
bachelor doctoral student students campus early career careers month months co op coop remote hybrid onsite us usa
only""".split())  # words that don't say which job a title is ("Summer 2027 Internship Program - BS/MS")
SEARCHED = ("workday", "smartrecruiters", "workable")  # job sites whose job list NUauto searches by words
INTERN_WORD = re.compile(r"\b(internships?|interns?)\b", re.I)
REMOTE = re.compile(r"\b(united states|usa|us|remote|virtual|anywhere|nationwide)\b", re.I)
MULTI = re.compile(r"\b\d+ locations\b|multiple locations", re.I)
STUDENT_JOB = re.compile(r"\bintern(ship)?s?\b|\bsummer\b|\bco-?op\b|\bstudents?\b|\bapprentice", re.I)


def core(title, drop=()):
    """A title's words that name the job: no season, year, number, degree or program word, no "intern", nor a word of
    `drop`; "engineering" = "engineer" (intern.TITLE_WORDS)."""
    out = set()
    for w in intern.words(title):
        m = intern.TITLE_WORDS.get(w, w)
        if not w.isdigit() and w not in drop and m not in drop and m not in NOISE:
            out.add(m)
    return out


def level(a, b, drop=()):
    """How alike two titles are: 3 the same (intern.title_key), 2 the same words that name the job (core: any order,
    with or without season, degree or program words), 1 one's job words all in the other's, which has at most three
    more (one more if it has one word: "Security" / "Security Analyst"). 0: not the same job. A word of `drop` (the company's name, the places) is left out
    unless both titles have it ("2027 Example Summer Internship Program - Engineering (Developer) - Tampa, FL" =
    "Engineering Developer Intern")."""
    if intern.title_key(a) == intern.title_key(b):
        return 3
    wa, wb = set(intern.words(a)), set(intern.words(b))
    ca, cb = core(a, set(drop) - wb), core(b, set(drop) - wa)
    if not ca or not cb:
        return 0
    if ca == cb:
        return 2
    small, big = sorted((ca, cb), key=len)
    return 1 if small <= big and len(big - small) <= (3 if len(small) >= 2 else 1) else 0


def search_words(title, drop=()):
    """What a job site's search is asked: the words of the title that name the job (core, in their order, at most six)
    and its own "intern" word (Workday's search is literal: "intern" doesn't find "internship")."""
    out = []
    for w in intern.words(title):
        if not (w.isdigit() or w in drop or w in out or intern.TITLE_WORDS.get(w, w) in NOISE):
            out.append(w)
    iw = INTERN_WORD.search(title)
    return " ".join(out[:6] + ([iw.group(1).lower()] if iw else []))


def _states(places):
    """US state codes of places ("US-MA"), state names too ("California, United States")."""
    from nuauto import insights
    names = {v.lower(): k for k, v in insights.STATES.items()}
    out = set(intern.states_of(places))
    for p in places:
        out |= {f"US-{names[x.strip().lower()]}" for x in re.split(r"[,;]", p) if x.strip().lower() in names}
    return out


def _city(p):
    return re.split(r",|\s[-–(]", str(p))[0].strip().lower()


def near(a, b):
    """Could places a and b (place_of) be one job's: either unknown, or for all of the US or remote; else a shared
    state; else (a job site may name the city alone: "San Francisco") the same city."""
    if not a or not b or any(REMOTE.search(p) and not intern.STATE_RE.search(p) for p in a + b):
        return True
    sa, sb = _states(a), _states(b)
    if sa and sb:
        return bool(sa & sb)
    ca, cb = {_city(p) for p in a} - {""}, {_city(p) for p in b} - {""}
    return any(x == y or (min(len(x), len(y)) >= 4 and (x in y or y in x)) for x in ca for y in cb)


def names_of(name):
    """A registry name and the short name it gives in brackets: "Example National Laboratory (ENL)"."""
    name = str(name or "")
    return [name] + re.findall(r"\(([^()]{2,40})\)", name)


def boards_for(company, reg):
    """The company's job boards in the registry, the same name first (intern.same_company: "Acme" = "Acme, Inc.";
    or the short name in brackets: names_of)."""
    want = intern.company_words(company)
    hits = [e for e in reg if isinstance(e, dict) and e.get("ats") and e.get("slug")
            and any(intern.same_company(n, company) for n in names_of(e.get("name")))]
    return sorted(hits, key=lambda e: (intern.company_words(e["name"]) != want, len(e["name"])))


def guesses(company):
    """Where the company's board would be on the three job sites that name boards after the company ("Red Canary":
    greenhouse/lever/ashby "redcanary"): tried only when the registry has none; a job matches there or nothing does."""
    slug = "".join(intern.company_words(company))
    return [{"name": company, "slug": slug, "ats": a, "guess": True} for a in ("greenhouse", "lever", "ashby")] \
        if len(slug) >= 4 else []


def board_request(e, search, offset=0):
    """(method, URL, JSON body or None) of a company's job list on its job site, searched for `search` where the site
    searches (Workday, SmartRecruiters, Workable, Oracle: their lists are long; Workday's from `offset`); None for a
    site not read here."""
    a, slug = e.get("ats"), quote(str(e.get("slug") or ""), safe="")
    if a == "greenhouse":
        return "GET", f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", None
    if a == "lever":
        return "GET", f"https://api.lever.co/v0/postings/{slug}?mode=json", None
    if a == "ashby":
        return "GET", f"https://api.ashbyhq.com/posting-api/job-board/{slug}", None
    if a == "rippling":
        return "GET", f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs", None
    if a == "smartrecruiters":
        return "GET", f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?" + urlencode(
            {"limit": 100, "q": search}), None
    if a == "workable":
        return "POST", f"https://apply.workable.com/api/v3/accounts/{slug}/jobs", {
            "query": search, "location": [], "department": [], "worktype": [], "remote": []}
    if a == "workday" and e.get("site") and (e.get("host") or e.get("wd")):
        host = e.get("host") or f"{slug}.{e['wd']}.myworkdayjobs.com"
        return "POST", f"https://{host}/wday/cxs/{slug}/{quote(e['site'], safe='')}/jobs", {
            "appliedFacets": {}, "limit": 20, "offset": offset, "searchText": search}
    if a == "oracle" and e.get("host"):  # (its "intern" finds every job: the title's words, the closest first)
        site = e.get("site") or "CX_1"
        return "GET", f"https://{e['host']}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?" + urlencode({
            "onlyData": "true", "expand": "requisitionList.secondaryLocations",
            "finder": f"findReqs;siteNumber={site},limit=50,keyword={search},sortBy=RELEVANCY"}), None
    return None


def _day(v):
    """A job site's date (ISO text, or Lever's milliseconds) as YYYY-MM-DD, or None."""
    if isinstance(v, (int, float)) and v > 1e11:
        return date.fromtimestamp(v / 1000).isoformat()
    return str(v)[:10] if isinstance(v, str) and re.match(r"20\d\d-\d\d-\d\d", v) else None


def _place(*parts):
    return ", ".join(str(p).strip() for p in parts if p and str(p).strip())


def board_jobs(e, data):
    """[{"title", "url", "location", "posted"}] from a job site's answer to board_request (anything malformed: [])."""
    a = e.get("ats")
    rows = []
    try:
        if a == "greenhouse":
            rows = [(j.get("title"), j.get("absolute_url"), (j.get("location") or {}).get("name"), j.get("first_published"))
                    for j in data.get("jobs") or []]
        elif a == "lever":
            rows = [(j.get("text"), j.get("hostedUrl"), (j.get("categories") or {}).get("location"), j.get("createdAt"))
                    for j in data or []]
        elif a == "ashby":
            rows = [(j.get("title"), j.get("jobUrl"), j.get("location"), j.get("publishedAt"))
                    for j in data.get("jobs") or [] if j.get("isListed") is not False]
        elif a == "rippling":
            rows = [(j.get("name"), j.get("url"), (j.get("workLocation") or {}).get("label"), None) for j in data or []]
        elif a == "smartrecruiters":
            rows = [(j.get("name"), f"https://jobs.smartrecruiters.com/{e['slug']}/{j.get('id')}",
                     _place((j.get("location") or {}).get("city"), (j.get("location") or {}).get("region")),
                     j.get("releasedDate")) for j in data.get("content") or [] if j.get("id")]
        elif a == "workable":
            rows = [(j.get("title"), f"https://apply.workable.com/{e['slug']}/j/{j.get('shortcode')}/",
                     _place((j.get("location") or {}).get("city"), (j.get("location") or {}).get("region")),
                     j.get("published")) for j in data.get("results") or [] if j.get("shortcode")]
        elif a == "workday":
            host = e.get("host")
            base = f"https://{host}/recruiting/{e['slug']}/{e['site']}" if host else \
                f"https://{e['slug']}.{e['wd']}.myworkdayjobs.com/{e['site']}"
            rows = [(j.get("title"), base + j["externalPath"], j.get("locationsText"), None)
                    for j in data.get("jobPostings") or [] if str(j.get("externalPath") or "").startswith("/")]
        elif a == "oracle":
            page = (data.get("items") or [{}])[0]
            base = f"https://{e['host']}/hcmUI/CandidateExperience/en/sites/{e.get('site') or 'CX_1'}/job"
            rows = [(r.get("Title"), f"{base}/{r.get('Id')}", r.get("PrimaryLocation"), r.get("PostedDate"))
                    for r in page.get("requisitionList") or [] if r.get("Id")]
    except (AttributeError, TypeError, KeyError, IndexError):
        return []
    return [{"title": str(t).strip(), "url": u, "location": str(loc or "").strip(), "posted": _day(p)}
            for t, u, loc, p in rows if t and isinstance(u, str) and u.startswith("https://")]


def best_match(found, title, place, company="", internship=False):
    """The posting among `found` that is the alert's job: the most alike title (level), in a place that could be the
    alert's (near); of several such postings, one for TERM (not another season), in the alert's city (a company may
    post a job once per city), the newest (an alert lists new jobs), in the alert's state. A
    title only a little alike (level 1) counts only if one such title is there: "Security Intern" with an analyst and
    an engineer intern there is neither. None when nothing fits: a wrong posting would be scored as the alert's job,
    a missing one only shows as the alert's link. An internship (its title, or `internship`: Handshake's kind of job)
    matches a posting whose title says it is a student's job (STUDENT_JOB) unless the titles are the same: "AI Engineer
    Platform Intern" is never "Sr AI Engineer, Platform"."""
    want, student = place_of(place), internship or bool(INTERN.search(title))
    drop = set(intern.words(place)) | set(intern.company_words(company))
    hits = []
    for j in found:
        jp = [] if MULTI.search(j["location"]) else place_of(j["location"])
        q = level(title, j["title"], drop | set(intern.words(j["location"])))
        if q and near(want, jp) and (q == 3 or not student or STUDENT_JOB.search(j["title"])):
            hits.append((q, j))
    if not hits:
        return None
    top = max(q for q, _ in hits)
    best = [j for q, j in hits if q == top]
    if top == 1 and len({intern.title_key(j["title"]) for j in best}) > 1:
        return None
    states, cities = _states(want), {_city(p) for p in want} - {""}
    return max(best, key=lambda j: (season(j["title"]) != "other", bool(cities & {_city(p) for p in place_of(j["location"])}),
                                     j.get("posted") or "", bool(states & _states(place_of(j["location"])))))


def by_company(listings):
    """The internship lists' open jobs (not the alerts' own), by the first word of the company's name: find's first
    place to look (the job may already be on a list, with its link on the company's site)."""
    out = {}
    for x in (listings or {}).values():
        if x.get("active") is True and not x.get("dup_of") and not x.get("via") and x.get("list", "simplify") in intern.NAMES \
                and intern.company_words(x["company"]):
            out.setdefault(intern.company_words(x["company"])[0], []).append(x)
    return out


def find(job, reg, client, cache, lists=None):
    """The alert's job where NUauto can read it: an internship list's open job (lists: by_company), else the company's
    own job site, up to BOARDS_PER_JOB of its boards (the registry's, else guesses; each board's list asked once per
    run: cache). {"url", "how" (the list or the job site), "posted"} or None."""
    words = intern.company_words(job["company"])
    mine = [x for x in (lists or {}).get(words[0] if words else "", []) if intern.same_company(x["company"], job["company"])]
    hit = best_match([{"title": x["title"], "url": x["url"], "location": "; ".join(x.get("locations") or []),
                       "posted": x.get("posted"), "list": x.get("list", "simplify")} for x in mine],
                     job["title"], job["place"], job["company"], job.get("internship"))
    if hit:
        return {"url": hit["url"], "how": hit["list"], "posted": hit["posted"]}
    boards = boards_for(job["company"], reg)[:BOARDS_PER_JOB] or guesses(job["company"])
    search = search_words(job["title"], set(intern.words(job["place"])) | set(words))
    for e in boards:
        # a site that searches wants every word in the title (Workday's even next to each other): fewer words when
        # the title's found nothing; Workday's results a page of 20 at a time
        tries = [search] + ([" ".join(search.split()[:n]) for n in (3, 2)] if e["ats"] in SEARCHED else [])
        for q in dict.fromkeys(tries):
            got = []
            for page in range(WORKDAY_PAGES if e["ats"] == "workday" else 1):
                req = board_request(e, q, page * 20)
                if not req:
                    break
                k = json.dumps(req, sort_keys=True)
                if k not in cache:
                    try:
                        cache[k] = board_jobs(e, client.json(req[1]) if req[0] == "GET" else client.post_json(req[1], req[2]))
                    except Exception:  # no such board (a guess), the site refused, the network: the next board
                        cache[k] = []
                got += cache[k]
                hit = best_match(cache[k], job["title"], job["place"], job["company"], job.get("internship"))
                if hit:
                    return {"url": hit["url"], "how": e["ats"], "posted": hit["posted"]}
                if len(cache[k]) < 20:
                    break
            if got:  # jobs with all those words, none the alert's: fewer words won't find it
                break
    return None


# ---------------------------------------------------------------- state: data/intern/alerts.json

def is_open(job, today):
    try:
        return (today - date.fromisoformat(job["last"])).days <= ALERT_DAYS
    except (KeyError, ValueError):
        return False


def add(jobs, source, found, day):
    """One email's jobs into the kept ones ("<source>:<id>"); a job listed again stays open longer (last). Returns the
    keys new here."""
    new = []
    for j in found:
        key = f"{source}:{j['id']}"
        old = jobs.get(key)
        if old is None:
            jobs[key] = {**j, "source": source, "first": day, "last": day, "what": what(j["title"], j.get("internship"))}
            new.append(key)
        else:
            if day >= old["last"]:
                old["link"] = j["link"]  # the newest email's (Handshake's tracked links may not last)
            old["last"] = max(old["last"], day)
            old["first"] = min(old["first"], day)
    return new


def as_listings(jobs, source, today):
    """The kept internships of one source in the lists' file format (intern.merge reads it): the company's own posting
    when found, else the alert's link (Review shows it unread: NUauto never opens it). Another season: left out."""
    out = []
    for j in jobs.values():
        if j["source"] != source or j["what"] != "intern":
            continue
        jid = j["id"] if str(j["id"]).isdigit() else hashlib.sha1(str(j["id"]).encode()).hexdigest()[:20]
        out.append({"id": jid, "company_name": j["company"], "title": j["title"], "locations": place_of(j["place"]),
                    "url": j.get("url") or j["link"], "category": "", "degrees": [], "sponsorship": "",
                    "date_posted": j.get("posted") or j["first"], "date_updated": j["last"],
                    "active": is_open(j, today), "terms": [intern.TERM],
                    "via": {"link": j["link"], "season": season(j["title"]) == "stated", "found": j.get("how") or ""}})
    return out


# ---------------------------------------------------------------- Gmail, the registry, the run

def read_mail(s, seen, days=DAYS, limit=300):
    """The alert senders' messages of the last `days` days that are not in `seen`, oldest first, as {"id", "time",
    "from", "subject", "plain", "html"} (Gmail's own search, QUERY; kind() decides on each)."""
    q, ids, token = f"newer_than:{days}d -in:trash -in:sent {QUERY}", [], None
    while len(ids) < limit:
        r = s.get(f"{mail.API}/messages", params={"q": q, "maxResults": 100, **({"pageToken": token} if token else {})},
                  timeout=20)
        r.raise_for_status()
        body = r.json()
        ids += [m["id"] for m in body.get("messages") or [] if m["id"] not in seen]
        token = body.get("nextPageToken")
        if not token:
            break
    out = []
    for i in ids[:limit]:
        r = s.get(f"{mail.API}/messages/{i}", params={"format": "full"}, timeout=20)
        r.raise_for_status()
        msg = r.json()
        payload = msg.get("payload") or {}
        plain, rich = mail.parts(payload)
        out.append({"id": msg.get("id", i), "time": int(msg.get("internalDate", "0")) / 1000,
                    "from": mail.header(payload, "from"), "subject": mail.header(payload, "subject"),
                    "plain": plain, "html": rich})
    return sorted(out, key=lambda m: m["time"])


def registry(st, log):
    """The companies' job boards (zshah101's data/companies.json), downloaded at most once a day when it changed."""
    reg = intern.load("companies.json", [])
    src = st.setdefault("registry", {})
    url = intern.SETTINGS.get("registry") or REGISTRY
    if src.get("checked") == date.today().isoformat() and reg:
        return reg
    req = urllib.request.Request(url, headers={"User-Agent": "NUauto (internship list check)"})
    if src.get("etag") and src.get("url") == url and reg:
        req.add_header("If-None-Match", src["etag"])
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            data, etag = json.loads(r.read()), r.headers.get("ETag")
        if isinstance(data, list) and data:
            intern.save("companies.json", data)
            reg = data
            src.update(etag=etag, url=url)
    except urllib.error.HTTPError as e:
        if e.code != 304:
            log(f"job alerts: the companies' job boards could not be read (HTTP {e.code})")
    except Exception as e:  # the network: last time's copy
        log(f"job alerts: the companies' job boards could not be read ({type(e).__name__})")
    src["checked"] = date.today().isoformat()
    return reg


def find_all(st, log, today, client=None):
    """Look this run's share of the jobs not found yet up on the internship lists, else the companies' job sites
    (newest alert first). Returns how many were found."""
    from nuauto import postings
    jobs = st.setdefault("jobs", {})
    todo = [j for j in jobs.values() if j["what"] == "intern" and not j.get("url") and is_open(j, today)
            and j.get("tries", 0) < FIND_TRIES and j.get("tried") != today.isoformat()]
    todo = sorted(todo, key=lambda j: j["last"], reverse=True)[:FIND_PER_RUN]
    if not todo:
        return 0
    reg, client, cache, found = registry(st, log), client or postings.Client(), {}, 0
    lists = by_company(intern.load("listings.json", {}))
    for j in todo:
        hit = find(j, reg, client, cache, lists)
        j["tries"], j["tried"] = j.get("tries", 0) + 1, today.isoformat()
        if hit:
            j.update(url=hit["url"], how=hit["how"], **({"posted": hit["posted"]} if hit.get("posted") else {}))
            found += 1
    log(f"job alerts: looked up {len(todo)} on the lists and the companies' job sites, found {found}")
    return found


def update(log=print, today=None, session=None, client=None):
    """Read the new alert emails, keep their jobs, look new internships up on the companies' job sites. Returns
    ({source: listings in the lists' file format}, changed) for intern.refresh to merge. Without a Gmail login (or
    with an expired one: 7 days) the jobs kept so far still count, and the lookups go on."""
    today = today or date.today()
    st = intern.load("alerts.json", {})
    msgs, jobs = st.setdefault("messages", {}), st.setdefault("jobs", {})
    try:
        if session is None and not mail.ready():  # no Gmail login (any more): what was kept still counts
            raise LookupError
        s = session or mail.session()
        mail.check_account(s)
        got = read_mail(s, set(msgs))
    except LookupError:
        got = []
    except mail.NoAccess as e:
        log(f"job alerts: not read ({e})")
        got = []
    except Exception as e:  # Gmail down, the network: the next run reads them
        log(f"job alerts: could not read them ({type(e).__name__}: {str(e)[:120]})")
        got = []
    new, unread = {}, {}
    for m in got:
        src = kind(m)
        found = jobs_in(m, src) if src else []
        day = datetime.fromtimestamp(m["time"]).date().isoformat()
        msgs[m["id"]] = {"day": day, "source": src, "jobs": len(found)}
        if src and not found:
            unread[src] = unread.get(src, 0) + 1
        if src:
            new.setdefault(src, []).extend(add(jobs, src, found, day))
    for src, name, _ in intern.ALERT_SOURCES:
        emails = sum(1 for m in got if msgs[m["id"]]["source"] == src)
        if emails:
            keys = new.get(src, [])
            log(f"{name}: {emails} new email{'s' * (emails > 1)}, {len(keys)} new job{'s' * (len(keys) != 1)} "
                f"({sum(jobs[k]['what'] == 'intern' for k in keys)} internships)"
                + (f"; {unread[src]} with no job NUauto could read (a new layout?)" if unread.get(src) else ""))
    changed = any(new.values())
    try:
        changed |= find_all(st, log, today, client) > 0
    finally:
        cutoff = date.fromordinal(today.toordinal() - KEEP_DAYS).isoformat()
        st["messages"] = {i: m for i, m in msgs.items() if m["day"] >= cutoff}
        intern.save("alerts.json", st)
    return {src: as_listings(jobs, src, today) for src, _, _ in intern.ALERT_SOURCES}, changed


def check(days=DAYS, out=print):
    """`nuauto intern alerts [days]`: what the alert emails of the last days list, read now (nothing saved)."""
    s = mail.session()
    mail.check_account(s)
    st = intern.load("alerts.json", {})
    kept = st.get("jobs") or {}
    got = read_mail(s, set(), days)
    shown = 0
    for m in got:
        src = kind(m)
        if not src:
            continue
        shown += 1
        found = jobs_in(m, src)
        day = datetime.fromtimestamp(m["time"]).strftime("%Y-%m-%d")
        out(f"{day}  {intern.SOURCE_NAMES[src]}: {len(found)} job{'s' * (len(found) != 1)}"
            + ("  (none read: its layout may be new)" if not found else ""))
        for j in found:
            k = kept.get(f"{src}:{j['id']}") or {}
            state = what(j["title"], j.get("internship"))
            state = ((f"on {intern.SOURCE_NAMES[k['how']]}" if k.get("how") in intern.SOURCE_NAMES else f"found on its {k.get('how')} site")
                     if k.get("url") else "not found on its site yet" if k else "new") \
                if state == "intern" else state
            out(f"    {j['title'][:50]} | {j['company'][:28]} | {j['place'][:30] or '-'}  [{state}]")
    if not shown:
        out(f"No job alert emails in the last {days} days (LinkedIn's come from {' or '.join(LINKEDIN_FROM)}; Handshake's from "
            f"{HANDSHAKE_SITE}, or forwarded to this Gmail).")


def enabled():
    """On with Summer internships (Settings can turn it off), once there is a Gmail login or kept alert jobs; never in
    demo mode."""
    return (intern.ENABLED and intern.SETTINGS.get("alerts", True) is not False and not config.DEMO
            and (mail.ready() or os.path.exists(intern.path("alerts.json"))))
