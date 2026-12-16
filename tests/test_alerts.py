"""Offline checks for the job alert emails (alerts.py) and how their jobs join the internship pool (intern.py).
Run: python tests/test_alerts.py

A temp state folder; Gmail and the companies' job sites are stand-ins (made-up emails, JSON fixtures, a local HTTP
server). No network, no sheet, no Claude.
"""
import base64
import http.server
import json
import os
import tempfile
import threading
from datetime import date, datetime, time, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = tempfile.mkdtemp(prefix="nuauto-test-alerts-")
os.environ["NUAUTO_STATE_DIR"] = STATE
os.makedirs(os.path.join(STATE, "local"), mode=0o700)
with open(os.path.join(ROOT, "local_config.example.json")) as f:
    cfg = json.load(f)
cfg["internships"] = {}
cfg["accounts_email"] = "me@example.com"
with open(os.path.join(STATE, "local", "local_config.json"), "w") as f:
    json.dump(cfg, f)

from nuauto import alerts  # noqa: E402
from nuauto import intern  # noqa: E402
from nuauto import mail  # noqa: E402
from nuauto import postings  # noqa: E402

TODAY = date(2026, 12, 16)
assert intern.ENABLED and intern.DIR == os.path.join(STATE, "data", "intern")
assert not alerts.enabled()  # no Gmail login and no alert jobs kept: the internship update doesn't try

# ---------------------------------------------------------------- made-up alert emails
LINKEDIN_PLAIN = """Your job alert for security intern in United States
4 new jobs match your preferences.

Security Engineering Intern
Acme Robotics
Boston, MA (Hybrid)
Actively recruiting
View job: https://www.linkedin.com/comm/jobs/view/4100000001/?trackingId=abc%3D%3D&refId=x1&trk=eml-email_job_alert_digest_01-job_card-0-view_job

---------------------------------------------------------

Summer 2027 Cybersecurity Intern
Example Bank
New York City Metropolitan Area
Easy Apply
$30/hr - $40/hr
View job: https://www.linkedin.com/comm/jobs/view/4100000002/?trackingId=def

---------------------------------------------------------

Fall 2026 Security Co-op
Acme Robotics
Boston, MA
View job: https://www.linkedin.com/comm/jobs/view/4100000003/?trackingId=ghi

---------------------------------------------------------

Security Analyst
Example Bank
United States (Remote)
View job: https://www.linkedin.com/comm/jobs/view/4100000004/

---------------------------------------------------------

See all jobs on LinkedIn: https://www.linkedin.com/comm/jobs/search?savedSearchId=123&origin=JOB_ALERT_EMAIL
Unsubscribe: https://www.linkedin.com/comm/psettings/email-unsubscribe?lipi=x
"""

LINKEDIN_HTML = """<html><head><style>.x{color:red}</style><title>Job alert</title></head><body><table>
<tr><td><a href="https://www.linkedin.com/comm/jobs/search?savedSearchId=123">Your job alert for <b>security intern</b></a></td></tr>
<tr><td>2 new jobs in United States match your preferences.</td></tr>
<tr><td><table>
 <tr><td><a href="https://www.linkedin.com/comm/jobs/view/4100000001/?trackingId=a&amp;refId=b"><img alt="Acme Robotics" src="x.png"></a></td>
     <td><a href="https://www.linkedin.com/comm/jobs/view/4100000001/?trackingId=a&amp;refId=c">Security Engineering Intern</a>
         <p>Acme Robotics &middot; Boston, MA (Hybrid)</p><p>Actively recruiting</p></td></tr>
 <tr><td><a href="https://www.linkedin.com/comm/jobs/view/4100000002/?trackingId=d"><img alt="Example Bank"></a></td>
     <td><a href="https://www.linkedin.com/comm/jobs/view/4100000002/?trackingId=e">Summer 2027 Cybersecurity Intern</a>
         <p><a href="https://www.linkedin.com/comm/company/example-bank/">Example Bank</a> · New York City Metropolitan Area</p>
         <p>Easy Apply</p></td></tr>
</table></td></tr>
<tr><td><a href="https://www.linkedin.com/comm/jobs/search?savedSearchId=123">See all jobs</a></td></tr>
<tr><td>You are receiving Job Alert emails. <a href="https://www.linkedin.com/comm/psettings/email-unsubscribe">Unsubscribe</a></td></tr>
</table></body></html>"""

# the plain text a mail program makes of such an HTML email: "text <link>"
LINKEDIN_LINKED_TEXT = """Your job alert for security intern <https://www.linkedin.com/comm/jobs/search?savedSearchId=123>
2 new jobs in United States match your preferences.
[image: Acme Robotics] <https://www.linkedin.com/comm/jobs/view/4100000001/?trackingId=a>
Security Engineering Intern <https://www.linkedin.com/comm/jobs/view/4100000001/?trackingId=b>
Acme Robotics · Boston, MA (Hybrid)
[image: Example Bank] <https://www.linkedin.com/comm/jobs/view/4100000002/?trackingId=c>
Summer 2027 Cybersecurity Intern <https://www.linkedin.com/comm/jobs/view/4100000002/?trackingId=d>
Example Bank · New York City Metropolitan Area
See all jobs <https://www.linkedin.com/comm/jobs/search?savedSearchId=123>
"""

HANDSHAKE_HTML = """<html><body><h1>New jobs that match your saved search</h1><table>
<tr><td><a href="https://app.joinhandshake.com/stu/jobs/9876543?utm_source=email&amp;utm_medium=saved_search">Cybersecurity Intern - Summer 2027</a></td></tr>
<tr><td><a href="https://app.joinhandshake.com/stu/employers/55555">Example Grid Co</a></td></tr>
<tr><td>Internship · Hartford, CT · $28/hr</td></tr>
<tr><td><a href="https://app.joinhandshake.com/stu/jobs/9876544?utm_source=email">Security Operations Intern</a></td></tr>
<tr><td>Acme Health</td></tr>
<tr><td>Internship • Remote</td></tr>
<tr><td><a href="https://app.joinhandshake.com/stu/postings?saved_search=1">See all jobs</a></td></tr>
</table></body></html>"""


def safelink(url):
    from urllib.parse import quote
    return f"https://nam12.safelinks.protection.outlook.com/?url={quote(url, safe='')}&amp;data=05%7C02%7Cx&amp;reserved=0"


# forwarded from a school address by Outlook (its Safe Links wrap every link)
HANDSHAKE_FORWARD = (
    "<div>From: Handshake &lt;handshake@m.joinhandshake.com&gt;<br>Subject: 2 new jobs for you</div>"
    + HANDSHAKE_HTML.replace('href="https://app.joinhandshake.com/stu/jobs/9876543?utm_source=email&amp;utm_medium=saved_search"',
                             f'href="{safelink("https://app.joinhandshake.com/stu/jobs/9876543?utm_source=email")}"')
    .replace('href="https://app.joinhandshake.com/stu/jobs/9876544?utm_source=email"',
             f'href="{safelink("https://app.joinhandshake.com/stu/jobs/9876544?utm_source=email")}"'))

# ---------------------------------------------------------------- which mail is an alert
K = alerts.kind
assert alerts.address("LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>") == "jobalerts-noreply@linkedin.com"
assert K({"from": "LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>", "subject": "security intern: Acme"}) == "linkedin"
assert K({"from": "LinkedIn <notifications-noreply@linkedin.com>", "subject": "your posts got views"}) is None
assert K({"from": "Handshake <handshake@m.joinhandshake.com>", "subject": "New jobs for you"}) == "handshake"
assert K({"from": "Handshake <handshake@m.joinhandshake.com>", "subject": "Confirm Your Email"}) is None
assert K({"from": "Me <student@school.example>", "subject": "FW: 2 new jobs for you", "html": HANDSHAKE_FORWARD}) == "handshake"
assert K({"from": "Me <student@school.example>", "subject": "FW: Your application was submitted",
          "html": HANDSHAKE_FORWARD}) is None  # (Handshake's other mail, forwarded too)
assert K({"from": "Me <student@school.example>", "subject": "Fwd: alert", "plain": "jobalerts-noreply@linkedin.com"}) == "linkedin"
assert K({"from": "A friend <friend@example.com>", "subject": "saw this on handshake", "plain": "joinhandshake.com"}) is None
assert K({"from": "Recruiter <hr@joinhandshake.com.example.com>", "subject": "jobs"}) is None  # (not Handshake's address)

# links a mail program wrapped
assert alerts.unwrap(safelink("https://app.joinhandshake.com/stu/jobs/1?a=b").replace("&amp;", "&")) == \
    "https://app.joinhandshake.com/stu/jobs/1?a=b"
assert alerts.unwrap("https://www.google.com/url?q=https://example.com/x&sa=D") == "https://example.com/x"
assert alerts.unwrap("https://example.com/y") == "https://example.com/y"

# ---------------------------------------------------------------- reading an alert's jobs
LI_JOBS = [
    {"id": "4100000001", "title": "Security Engineering Intern", "company": "Acme Robotics", "place": "Boston, MA (Hybrid)",
     "link": "https://www.linkedin.com/jobs/view/4100000001/"},
    {"id": "4100000002", "title": "Summer 2027 Cybersecurity Intern", "company": "Example Bank",
     "place": "New York City Metropolitan Area", "link": "https://www.linkedin.com/jobs/view/4100000002/"},
]
got = alerts.jobs_in({"plain": LINKEDIN_PLAIN, "html": LINKEDIN_HTML}, "linkedin")  # the plain text's "View job:" lines
assert got[:2] == LI_JOBS, got
assert [(j["id"], j["company"], j["place"]) for j in got[2:]] == [
    ("4100000003", "Acme Robotics", "Boston, MA"), ("4100000004", "Example Bank", "United States (Remote)")], got
assert alerts.jobs_in({"plain": "", "html": LINKEDIN_HTML}, "linkedin") == LI_JOBS  # the HTML's job cards
assert alerts.jobs_in({"plain": LINKEDIN_LINKED_TEXT, "html": ""}, "linkedin") == LI_JOBS  # "text <link>" lines
assert alerts.jobs_in({"plain": "Nothing here", "html": "<p>hi</p>"}, "linkedin") == []
HS_JOBS = [
    {"id": "9876543", "title": "Cybersecurity Intern - Summer 2027", "company": "Example Grid Co", "place": "Hartford, CT",
     "link": "https://app.joinhandshake.com/jobs/9876543"},
    {"id": "9876544", "title": "Security Operations Intern", "company": "Acme Health", "place": "Remote",
     "link": "https://app.joinhandshake.com/jobs/9876544"},
]
assert alerts.jobs_in({"plain": "", "html": HANDSHAKE_HTML}, "handshake") == HS_JOBS
assert alerts.jobs_in({"plain": "", "html": HANDSHAKE_FORWARD}, "handshake") == HS_JOBS  # Safe Links unwrapped
assert alerts.JOB_LINKS["linkedin"].search("https://www.linkedin.com/jobs/view/security-intern-at-acme-4100000009").group(1) == \
    "4100000009"  # (the public page's form)

# what NUauto keeps of a title: internships for TERM (or no season named)
assert intern.TERM == "Summer 2027"
assert [alerts.season(t) for t in ("Security Intern", "Summer 2027 Security Intern", "Security Intern (2027)",
                                   "Fall 2026 Security Intern", "Summer 2026 Intern", "Spring/Summer Intern")] == \
    ["", "stated", "stated", "other", "other", "stated"]
assert [alerts.what(t) for t in ("Security Intern", "Security Analyst", "Security Co-op", "Spring 2027 Security Intern",
                                 "Co-op/Intern, Security", "Summer Analyst")] == \
    ["intern", "not an internship", "not an internship", "another season", "intern", "intern"]
assert alerts.place_of("Boston, MA (Hybrid)") == ["Boston, MA"] and alerts.place_of("Greater Boston") == ["Boston, MA"]
assert alerts.place_of("New York City Metropolitan Area") == ["New York, NY"] and alerts.place_of("") == []
assert alerts.place_of("United States (Remote)") == ["United States"]

# ---------------------------------------------------------------- the companies' job sites
GH = {"jobs": [
    {"id": 7001, "title": "Security Engineering Intern (Summer 2027)", "absolute_url": "https://job-boards.greenhouse.io/acmerobotics/jobs/7001",
     "location": {"name": "Boston, MA"}, "first_published": "2026-12-01T10:00:00-05:00"},
    {"id": 7002, "title": "Mechanical Engineering Intern", "absolute_url": "https://job-boards.greenhouse.io/acmerobotics/jobs/7002",
     "location": {"name": "Boston, MA"}},
    {"id": 7003, "title": "Security Engineering Intern", "absolute_url": "https://job-boards.greenhouse.io/acmerobotics/jobs/7003",
     "location": {"name": "Seattle, WA"}}]}
LEVER = [{"text": "Cybersecurity Intern", "hostedUrl": "https://jobs.lever.co/examplegridco/0f6a1b2c-1111-2222-3333-444455556666",
          "categories": {"location": "Hartford, CT"}, "createdAt": 1764600000000}]
ASHBY = {"jobs": [{"title": "Security Intern", "jobUrl": "https://jobs.ashbyhq.com/acme/9a8b", "location": "Remote",
                   "publishedAt": "2026-12-02T00:00:00Z", "isListed": True},
                  {"title": "Hidden Intern", "jobUrl": "https://jobs.ashbyhq.com/acme/1111", "isListed": False}]}
SR = {"content": [{"id": "744000001", "name": "Security Intern", "location": {"city": "Austin", "region": "TX"},
                   "releasedDate": "2026-12-03T00:00:00.000Z"}]}
WORKABLE = {"results": [{"shortcode": "AB12CD", "title": "Security Intern", "location": {"city": "Denver", "region": "Colorado"},
                         "published": "2026-12-04"}]}
WORKDAY = {"total": 1, "jobPostings": [{"title": "Cybersecurity Intern", "externalPath": "/job/Boston-MA/Cybersecurity-Intern_R12345",
                                        "locationsText": "2 Locations", "postedOn": "Posted 3 Days Ago"}]}
ORACLE = {"items": [{"requisitionList": [{"Id": "300001", "Title": "Cyber Security Intern",
                                          "PrimaryLocation": "Chicago, IL, United States", "PostedDate": "2026-12-05"}]}]}
RIPPLING = [{"name": "Security Intern", "url": "https://ats.rippling.com/acme/jobs/u-1", "workLocation": {"label": "Remote (US)"}}]

E = {"greenhouse": {"name": "Acme Robotics", "slug": "acmerobotics", "ats": "greenhouse"},
     "lever": {"name": "Example Grid Co", "slug": "examplegridco", "ats": "lever"},
     "ashby": {"name": "Acme", "slug": "acme", "ats": "ashby"},
     "smartrecruiters": {"name": "Acme", "slug": "Acme1", "ats": "smartrecruiters"},
     "workable": {"name": "Acme", "slug": "acme", "ats": "workable"},
     "workday": {"name": "Example Bank", "slug": "examplebank", "ats": "workday", "wd": "wd5", "site": "External"},
     "oracle": {"name": "Acme", "slug": "x.fa.us2.oraclecloud.com", "ats": "oracle", "host": "x.fa.us2.oraclecloud.com", "site": "CX_1"},
     "rippling": {"name": "Acme", "slug": "acme", "ats": "rippling"}}
R = alerts.board_request
assert R(E["greenhouse"], "x") == ("GET", "https://boards-api.greenhouse.io/v1/boards/acmerobotics/jobs", None)
assert R(E["lever"], "x") == ("GET", "https://api.lever.co/v0/postings/examplegridco?mode=json", None)
assert R(E["ashby"], "x")[1] == "https://api.ashbyhq.com/posting-api/job-board/acme"
assert R(E["smartrecruiters"], "security intern")[1] == \
    "https://api.smartrecruiters.com/v1/companies/Acme1/postings?limit=100&q=security+intern"
assert R(E["workable"], "security intern") == ("POST", "https://apply.workable.com/api/v3/accounts/acme/jobs", {
    "query": "security intern", "location": [], "department": [], "worktype": [], "remote": []})
assert R(E["workday"], "cybersecurity intern") == ("POST", "https://examplebank.wd5.myworkdayjobs.com/wday/cxs/examplebank/External/jobs",
                                                   {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "cybersecurity intern"})
assert R({**E["workday"], "host": "wd3.myworkdaysite.com"}, "x")[1] == "https://wd3.myworkdaysite.com/wday/cxs/examplebank/External/jobs"
assert R(E["oracle"], "x")[1].startswith("https://x.fa.us2.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions?")
assert "siteNumber%3DCX_1" in R(E["oracle"], "x")[1]
assert R({"name": "Acme", "slug": "acme", "ats": "breezy"}, "x") is None and R({"ats": "workday", "slug": "a"}, "x") is None
B = alerts.board_jobs
assert B(E["greenhouse"], GH)[0] == {"title": "Security Engineering Intern (Summer 2027)", "location": "Boston, MA",
                                     "url": "https://job-boards.greenhouse.io/acmerobotics/jobs/7001", "posted": "2026-12-01"}
assert B(E["lever"], LEVER) == [{"title": "Cybersecurity Intern", "location": "Hartford, CT", "posted": "2025-12-01",
                                 "url": "https://jobs.lever.co/examplegridco/0f6a1b2c-1111-2222-3333-444455556666"}] or \
    B(E["lever"], LEVER)[0]["posted"] == date.fromtimestamp(1764600000).isoformat()
assert [j["title"] for j in B(E["ashby"], ASHBY)] == ["Security Intern"]  # (not one the board hides)
assert B(E["smartrecruiters"], SR) == [{"title": "Security Intern", "url": "https://jobs.smartrecruiters.com/Acme1/744000001",
                                        "location": "Austin, TX", "posted": "2026-12-03"}]
assert B(E["workable"], WORKABLE)[0]["url"] == "https://apply.workable.com/acme/j/AB12CD/"
assert B(E["workday"], WORKDAY) == [{"title": "Cybersecurity Intern", "location": "2 Locations", "posted": None,
                                     "url": "https://examplebank.wd5.myworkdayjobs.com/External/job/Boston-MA/Cybersecurity-Intern_R12345"}]
assert B({**E["workday"], "host": "wd3.myworkdaysite.com"}, WORKDAY)[0]["url"] == \
    "https://wd3.myworkdaysite.com/recruiting/examplebank/External/job/Boston-MA/Cybersecurity-Intern_R12345"
assert B(E["oracle"], ORACLE)[0]["url"] == "https://x.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/300001"
assert B(E["rippling"], RIPPLING)[0]["location"] == "Remote (US)"
assert B(E["greenhouse"], {"jobs": "nope"}) == [] and B(E["lever"], {"x": 1}) == [] and B(E["workday"], None) == []
# every posting link it gives is one postings.py reads from the job site's own data
for e, data in ((E["greenhouse"], GH), (E["lever"], LEVER), (E["ashby"], ASHBY), (E["smartrecruiters"], SR),
                (E["workable"], WORKABLE), (E["workday"], WORKDAY), (E["oracle"], ORACLE)):
    assert postings.api_request(B(e, data)[0]["url"]), (e["ats"], B(e, data)[0]["url"])

# which posting is the alert's job
M = alerts.best_match
found = B(E["greenhouse"], GH)
assert M(found, "Security Engineering Intern", "Boston, MA (Hybrid)")["url"].endswith("/7001")  # the same title and state
assert M(found, "Security Engineering Intern", "Seattle, WA")["url"].endswith("/7003")
assert M(found, "Security Engineering Intern", "Austin, TX") is None  # not in that place
assert M(found, "Security Engineering Intern", "")["url"].endswith("/7001")  # (no place: the first)
assert M(found, "Mechanical Intern", "Boston, MA")["url"].endswith("/7002")  # a word apart, the only such title there
longer = [{"title": "Software Engineer Intern, Machine Learning", "url": "https://a.example.com/3", "location": "", "posted": None}]
assert M(longer, "Software Engineer Intern", "") is None  # two words more: maybe another job (never scored as this one)
two = [{"title": "Security Analyst Intern", "url": "https://a.example.com/1", "location": "", "posted": None},
       {"title": "Security Engineer Intern", "url": "https://a.example.com/2", "location": "", "posted": None}]
assert M(two, "Security Intern", "") is None  # both fit "security intern": which one is unknown
assert M(two[:1], "Security Intern", "")["url"] == "https://a.example.com/1"  # (only one fits)
assert M(two, "Intern", "") is None  # (one word: never by words alone)
assert M(B(E["workday"], WORKDAY), "Summer 2027 Cybersecurity Intern", "New York City Metropolitan Area")  # "2 Locations"

# the registry: the company's boards, the same name first
REG = [{"name": "Acme", "slug": "acme", "ats": "ashby"}, {"name": "Acme Robotics", "slug": "acmerobotics", "ats": "greenhouse"},
       {"name": "Acme Health", "slug": "acmehealth", "ats": "lever"}, E["workday"], {"name": "Broken"}]
assert [e["slug"] for e in alerts.boards_for("Acme Robotics, Inc.", REG)] == ["acmerobotics", "acme"]
assert [e["slug"] for e in alerts.boards_for("Example Bank", REG)] == ["examplebank"] and alerts.boards_for("Nobody", REG) == []
assert [(e["ats"], e["slug"]) for e in alerts.guesses("Example Grid Co")] == \
    [("greenhouse", "examplegrid"), ("lever", "examplegrid"), ("ashby", "examplegrid")]  # ("Co": like "Inc", left out)
assert alerts.guesses("Abc") == []  # (too short a name to guess a board by)


class FakeClient:
    """The job sites: answers by link; anything else is a 404."""

    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def json(self, url):
        self.asked.append(url)
        if url not in self.answers:
            raise postings.Unreadable("HTTP 404")
        return self.answers[url]

    def post_json(self, url, body):
        self.asked.append((url, body["searchText"] if "searchText" in body else body.get("query")))
        if url not in self.answers:
            raise postings.Unreadable("HTTP 404")
        return self.answers[url]


GH_URL, WD_URL = R(E["greenhouse"], "")[1], R(E["workday"], "")[1]
LEVER_GUESS = "https://api.lever.co/v0/postings/examplegrid?mode=json"
client = FakeClient({GH_URL: GH, WD_URL: WORKDAY, LEVER_GUESS: LEVER})
cache = {}
job = {"title": "Security Engineering Intern", "company": "Acme Robotics", "place": "Boston, MA (Hybrid)"}
assert alerts.find(job, REG, client, cache) == {"url": "https://job-boards.greenhouse.io/acmerobotics/jobs/7001",
                                                "how": "greenhouse", "posted": "2026-12-01"}
assert alerts.find({**job, "title": "Security Engineering Intern", "place": "Seattle, WA"}, REG, client, cache)["url"].endswith("/7003")
assert client.asked.count(GH_URL) == 1  # (the board's list asked once this run)
assert alerts.find({"title": "Summer 2027 Cybersecurity Intern", "company": "Example Bank", "place": "New York, NY"}, REG, client,
                   cache)["how"] == "workday"
assert (WD_URL, "cybersecurity intern") in client.asked  # (Workday searched for the title, not "summer 2027")
hit = alerts.find({"title": "Cybersecurity Intern - Summer 2027", "company": "Example Grid Co", "place": "Hartford, CT"}, REG,
                  client, cache)
assert hit["how"] == "lever" and hit["url"].startswith("https://jobs.lever.co/examplegridco/")  # a guessed board (not in the registry)
assert "https://boards-api.greenhouse.io/v1/boards/examplegrid/jobs" in client.asked  # (guessed there first: a 404)
assert alerts.find({"title": "Security Operations Intern", "company": "Acme Health", "place": "Remote"}, REG, client, cache) is None

# ---------------------------------------------------------------- Gmail (a stand-in) -> the kept jobs -> listings


def b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def message(i, sender, subject, plain="", rich="", day=TODAY):
    when = int(datetime.combine(day, time(9, 0)).timestamp() * 1000)
    return {"id": i, "internalDate": str(when), "payload": {
        "mimeType": "multipart/alternative", "headers": [{"name": "From", "value": sender}, {"name": "Subject", "value": subject}],
        "parts": [p for p in ({"mimeType": "text/plain", "body": {"data": b64(plain)}} if plain else None,
                              {"mimeType": "text/html", "body": {"data": b64(rich)}} if rich else None) if p]}}


class Resp:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data

    def raise_for_status(self):
        pass


class FakeGmail:
    def __init__(self, messages, account="me@example.com"):
        self.messages, self.account, self.queries, self.read = messages, account, [], []

    def get(self, url, params=None, timeout=None):
        if url.endswith("/profile"):
            return Resp({"emailAddress": self.account})
        if url.endswith("/messages"):
            self.queries.append(params["q"])
            return Resp({"messages": [{"id": m["id"]} for m in self.messages]})
        i = url.rsplit("/", 1)[1]
        self.read.append(i)
        return Resp(next(m for m in self.messages if m["id"] == i))


MAIL = [message("m1", "LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>", "security intern: Acme Robotics and more",
                LINKEDIN_PLAIN, LINKEDIN_HTML, TODAY - timedelta(days=1)),
        message("m2", "LinkedIn <notifications-noreply@linkedin.com>", "your posts got 99 impressions", "hi"),
        message("m3", "Me <student@school.example>", "FW: 2 new jobs for you", rich=HANDSHAKE_FORWARD)]
gmail = FakeGmail(MAIL)
intern.save("companies.json", REG)
intern.save("alerts.json", {"registry": {"checked": date.today().isoformat()}})  # (no download: the copy above)
client = FakeClient({GH_URL: GH, LEVER_GUESS: LEVER})  # (Example Bank's Workday: not reachable this time)
logs = []
data, changed = alerts.update(logs.append, today=TODAY, session=gmail, client=client)
assert changed and set(data) == {"linkedin", "handshake"}, logs
assert gmail.queries[0].startswith("newer_than:14d -in:trash -in:sent (from:jobalerts-noreply@linkedin.com OR from:joinhandshake.com")
li = {x["id"]: x for x in data["linkedin"]}
assert set(li) == {"4100000001", "4100000002"}  # (not the co-op in another season, not the analyst job)
assert li["4100000001"]["url"] == "https://job-boards.greenhouse.io/acmerobotics/jobs/7001" and li["4100000001"]["active"]
assert li["4100000001"]["date_posted"] == "2026-12-01" and li["4100000001"]["locations"] == ["Boston, MA"]
assert li["4100000001"]["via"] == {"link": "https://www.linkedin.com/jobs/view/4100000001/", "season": False, "found": "greenhouse"}
assert li["4100000002"]["url"] == "https://www.linkedin.com/jobs/view/4100000002/"  # not found: the alert's own link
assert li["4100000002"]["via"]["season"] is True and li["4100000002"]["date_posted"] == (TODAY - timedelta(days=1)).isoformat()
hs = {x["id"]: x for x in data["handshake"]}
assert hs["9876543"]["url"].startswith("https://jobs.lever.co/") and hs["9876544"]["url"] == "https://app.joinhandshake.com/jobs/9876544"
assert any(ln.startswith("your LinkedIn alerts: 1 new email, 4 new jobs (2 internships)") for ln in logs), logs
assert any(ln.startswith("your Handshake alerts: 1 new email, 2 new jobs (2 internships)") for ln in logs), logs
assert any("looked up 4 on the companies' job sites, found 2" in ln for ln in logs), logs
st = intern.load("alerts.json", {})
assert st["messages"]["m2"]["source"] is None and st["messages"]["m1"]["jobs"] == 4  # (read once: never again)
assert st["jobs"]["linkedin:4100000002"]["tries"] == 1 and st["jobs"]["linkedin:4100000003"]["what"] == "not an internship"
# the next run: no new mail, nothing looked up again today
gmail.read.clear()
logs.clear()
data2, changed2 = alerts.update(logs.append, today=TODAY, session=gmail, client=client)
assert not changed2 and not gmail.read and data2 == data, logs
# the next day: the one not found is looked up again (found this time); the alert job stays open 30 days
client.answers[WD_URL] = WORKDAY
data3, changed3 = alerts.update(logs.append, today=TODAY + timedelta(days=1), session=gmail, client=client)
assert changed3 and {x["id"]: x for x in data3["linkedin"]}["4100000002"]["url"].startswith("https://examplebank.wd5.")
data4, _ = alerts.update(logs.append, today=TODAY + timedelta(days=40), session=gmail, client=client)
assert not any(x["active"] for x in data4["linkedin"])  # no alert has listed them for 40 days
assert alerts.enabled()  # (alert jobs kept now)
# no Gmail login (or it expired): the kept jobs still count
real_session, real_ready = mail.session, mail.ready
mail.ready = lambda: True


def no_login():
    raise mail.NoAccess("the Gmail login expired (it lasts 7 days): nuauto login gmail")


mail.session = no_login
logs.clear()
data5, _ = alerts.update(logs.append, today=TODAY, client=client)
assert len(data5["linkedin"]) == 2 and any("job alerts: not read (the Gmail login expired" in ln for ln in logs), logs
# the Gmail login for another inbox than the job sites' account: not read
logs.clear()
alerts.update(logs.append, today=TODAY, session=FakeGmail(MAIL, account="other@example.com"), client=client)
assert any("job alerts: not read (the Gmail login is for other@example.com" in ln for ln in logs), logs
# `nuauto intern alerts`: what the emails list, read now (nothing saved)
mail.session = lambda: FakeGmail(MAIL)
out = []
before = open(os.path.join(intern.DIR, "alerts.json")).read()
alerts.check(14, out.append)
assert out[0].endswith("your LinkedIn alerts: 4 jobs") and "[found on its greenhouse site]" in out[1], out
assert "Fall 2026 Security Co-op" in out[3] and out[3].endswith("[not an internship]") and out[4].endswith("[not an internship]"), out
assert any(ln.endswith("your Handshake alerts: 2 jobs") for ln in out) and open(os.path.join(intern.DIR, "alerts.json")).read() == before
mail.ready = lambda: False  # the Gmail login removed: no word about it each run, the kept jobs still count
logs.clear()
assert len(alerts.update(logs.append, today=TODAY, client=client)[0]["linkedin"]) == 2 and not any("not read" in ln for ln in logs)
mail.ready = real_ready
mail.session = lambda: FakeGmail([MAIL[1]])
out.clear()
alerts.check(14, out.append)
assert out[0].startswith("No job alert emails in the last 14 days"), out
mail.session = real_session

# ---------------------------------------------------------------- the alerts' jobs in the internship pipeline
listings, new, closed = intern.merge({}, data["linkedin"], today=TODAY, key="linkedin")
assert sorted(new) == ["sl4100000001", "sl4100000002"] and not closed
x1, x2 = listings["sl4100000001"], listings["sl4100000002"]
assert x1["list"] == "linkedin" and x1["via"]["found"] == "greenhouse" and x1["posted"] == "2026-12-01" and x1["first_seen"] == "2026-12-16"
assert intern.list_name("sl4100000001") == "your LinkedIn alerts" and intern.list_of("sh9876543") == "handshake"
assert intern.list_of("sa1b2c3") == "simplify"  # (Simplify's hex ids never start with l or h)
assert "linkedin" not in intern.NAMES and intern.SOURCE_NAMES["handshake"] == "your Handshake alerts"
# the same job on a list (seen before the alert): the list's is kept, the alert's is a duplicate
simplify = intern.slim({"id": "aa11", "company_name": "Acme Robotics", "title": "Security Engineering Intern",
                        "locations": ["Boston, MA"], "url": "https://job-boards.greenhouse.io/acmerobotics/jobs/7001",
                        "active": True, "terms": ["Summer 2027"], "date_posted": "2026-12-01"})
both, _ = intern.mark_dupes({**listings, "saa11": {**simplify, "first_seen": "2026-12-10"}})
assert both["sl4100000001"].get("dup_of") == "saa11" and not both["saa11"].get("dup_of")
# a job only in the alert (its link is LinkedIn's): never read, shown unread at once (once triage keeps it)
assert intern.alert_only(x2) and not intern.alert_only(x1)
todo = intern.fetch_todo(listings, {"sl4100000001": {"keep": True}, "sl4100000002": {"keep": True}}, set(), {}, TODAY)
assert [x["id"] for x in todo] == ["sl4100000001"]
intern.save("listings.json", listings)
intern.save("triage.json", {"sl4100000001": {"keep": True, "fit": "high"}, "sl4100000002": {"keep": True, "fit": "high"}})
intern.save("failed.json", {})
unread = intern.unread_entries(TODAY)
assert [e["id"] for e in unread] == ["sl4100000002"] and unread[0]["alert_only"], unread
assert unread[0]["flags"][0] == "only in your LinkedIn alerts (not found on the company's own site): open it to judge"
assert unread[0]["unread_why"] == "NUauto never opens LinkedIn or Handshake pages"
assert intern.sheet_item(unread[0])["notes"] == \
    "Summer 2027 internship (your LinkedIn alerts); not scored (only in the alert: not found on the company's own site)"
view = intern.job_view(unread[0], intern.details_for(unread[0]), TODAY)
assert view["score"] == "not scored: not found on the company's own site" and "(your LinkedIn alerts)" in view["posted_text"]
# the season, when the title names none (the lists' are all for TERM)
assert intern.season_flag({"description": "Join us for Summer 2027 in Boston."}) is None
assert intern.season_flag({"description": "A 12-week internship, summer of 2027."}) is None
assert intern.season_flag({"description": "Our Fall 2026 internship runs Sept-Dec."}) == "the posting says Fall 2026: check the term"
assert intern.season_flag({"description": "An internship."}) == "the season isn't stated: check it's Summer 2027"
d = {"title": "Security Engineering Intern", "description": "An internship.", "qualifications": "", "closed": False}
score = {"match": 80, "year_req": "ok", "met": ["a", "b", "c", "d"]}
keep, _, flags = intern.entry_rules(x1, d, score, "security", TODAY)
assert keep and "the season isn't stated: check it's Summer 2027" in flags, flags
keep, _, flags = intern.entry_rules({**x1, "via": {**x1["via"], "season": True}}, d, score, "security", TODAY)
assert keep and not any("season" in f for f in flags), flags
keep, _, flags = intern.entry_rules({k: v for k, v in x1.items() if k != "via"}, d, score, "security", TODAY)
assert not any("season" in f for f in flags), flags  # (a list's job: never this flag)

# refresh(): the alerts merged like a list, every run; the lists' own steps as before
saved_urls, saved_update = dict(intern.LIST_URLS), alerts.update
intern.LIST_URLS.clear()  # (no list read here: no network)
intern.save("listings.json", {})
alerts.update = lambda log: (data, True)
logs.clear()
new_ids, _ = intern.refresh(logs.append)
assert sorted(new_ids) == ["sh9876543", "sh9876544", "sl4100000001", "sl4100000002"], new_ids
assert set(intern.load("listings.json", {})) == set(new_ids)
assert any(ln.startswith("your LinkedIn alerts: 2 open for Summer 2027") for ln in logs), logs


def broken(log):
    raise RuntimeError("Gmail exploded")


alerts.update = broken
logs.clear()
assert intern.refresh(logs.append) is None and any("job alerts: skipped (RuntimeError: Gmail exploded)" in ln for ln in logs)
called = []
alerts.update = lambda log: called.append(1) or (data, True)
intern.SETTINGS["alerts"] = False  # turned off in Settings
intern.refresh(logs.append)
assert not called and not alerts.enabled()
intern.SETTINGS["alerts"] = True
intern.LIST_URLS.update(saved_urls)
alerts.update = saved_update

# ---------------------------------------------------------------- postings.py: never LinkedIn or Handshake; JSON POSTs
for h in ("linkedin.com", "www.linkedin.com", "LinkedIn.com.", "lnkd.in", "app.joinhandshake.com", "northeastern.joinhandshake.com"):
    assert postings.never_read(h), h
for h in ("linkedin.com.example.com", "notlinkedin.com", "job-boards.greenhouse.io", "", None):
    assert not postings.never_read(h), h
try:
    postings.check_url("https://www.linkedin.com/jobs/view/4100000002/")
    raise AssertionError("LinkedIn read")
except postings.Unreadable as e:
    assert "never opens LinkedIn or Handshake" in str(e)
try:
    postings.read_plain("https://app.joinhandshake.com/jobs/9876544", postings.Client())
    raise AssertionError("Handshake read")
except postings.Unreadable as e:
    assert "never opens LinkedIn or Handshake" in str(e)


class Route:
    def __init__(self, url, kind="document"):
        self.request = type("Req", (), {"url": url, "resource_type": kind})()
        self.done = None

    def abort(self):
        self.done = "abort"

    def continue_(self):
        self.done = "continue"


r = Route("https://www.linkedin.com/jobs/view/1/")
postings.Browser._route(r)
assert r.done == "abort"  # (the hidden browser never loads LinkedIn, even as a page's part)
got_posts = []


class Board(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        got_posts.append((self.path, self.headers["Content-Type"], body))
        out = json.dumps({"jobPostings": [{"title": "Security Intern", "externalPath": "/job/x/Security-Intern_R1"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


srv = http.server.HTTPServer(("127.0.0.1", 0), Board)
threading.Thread(target=srv.serve_forever, daemon=True).start()
postings.ALLOW_PRIVATE = True  # (the local stand-in only)
c = postings.Client(spacing=0)
url = f"http://127.0.0.1:{srv.server_port}/wday/cxs/acme/External/jobs"
assert c.post_json(url, {"searchText": "security intern"})["jobPostings"][0]["title"] == "Security Intern"
assert c.post_json(url, {"searchText": "security intern"}) and len(got_posts) == 1  # (asked once per body)
c.post_json(url, {"searchText": "firmware intern"})
assert got_posts[0] == ("/wday/cxs/acme/External/jobs", "application/json", {"searchText": "security intern"}) and len(got_posts) == 2
postings.ALLOW_PRIVATE = False
srv.shutdown()

print("All job alert checks passed.")
