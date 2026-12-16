"""Offline checks for the internship pool (intern.py) and the posting reader (postings.py). Run: python tests/test_intern.py

A temp state folder; job sites are stand-ins (JSON fixtures, a local HTTP server, a fake hidden browser); Claude's
batch outputs are written here. No network, no sheet, no Claude.
"""
import http.server
import json
import os
import shutil
import tempfile
import threading
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = tempfile.mkdtemp(prefix="nuauto-test-intern-")
os.environ["NUAUTO_STATE_DIR"] = STATE
os.makedirs(os.path.join(STATE, "local"), mode=0o700)
with open(os.path.join(ROOT, "local_config.example.json")) as f:
    cfg = json.load(f)
cfg["internships"] = {"fetch_per_run": 50, "browser_per_run": 1}
with open(os.path.join(STATE, "local", "local_config.json"), "w") as f:
    json.dump(cfg, f)

from nuauto import config  # noqa: E402
from nuauto import intern  # noqa: E402
from nuauto import jobs  # noqa: E402
from nuauto import postings  # noqa: E402
from nuauto import sheet  # noqa: E402

TODAY = date(2026, 10, 10)
assert intern.ENABLED and intern.SETTINGS["fetch_per_run"] == 50 and intern.SETTINGS["score_per_run"] == 120
assert intern.DIR == os.path.join(STATE, "data", "intern")

# ---------------------------------------------------------------- postings: text, pay, closed
t = postings.text_of("<p>About</p><ul><li>Build <b>firmware</b></li><li>Test it</li></ul><script>x=1</script>Pay&nbsp;$40")
assert t == "About\n- Build firmware\n- Test it\nPay $40", repr(t)
assert postings.text_of("&lt;p&gt;Escaped &amp;amp; fine&lt;/p&gt;") == "Escaped & fine"
assert postings.pay_from_text("Pay: $38 - $46 per hour, plus housing") == "$38-$46 per hour"
assert postings.pay_from_text("$45/hr") == "$45 per hour"
assert postings.pay_from_text("The range is $100k to $120k a year") == "$100k-$120k per year"
assert postings.pay_from_text("Team of 40 people, $5 million budget") == ""
assert postings.looks_closed("Sorry, this job is no longer accepting applications.")
assert not postings.looks_closed("x" * 3000 + " no longer accepting applications")
from nuauto import insights  # noqa: E402  (the Insights screen reads these pay texts)
assert insights.hourly("$38-$46 per hour") == (38, 46) and insights.hourly("$100k-$120k per year")[0] > 40

# ---------------------------------------------------------------- postings: the job sites' own data (links -> API)
A = postings.api_request
assert A("https://acme.wd5.myworkdayjobs.com/en-US/External/job/Boston-MA/Firmware-Intern_R123") == \
    ("workday", "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/External/job/Boston-MA/Firmware-Intern_R123")
assert A("https://acme.wd1.myworkdayjobs.com/Careers/job/Austin/Intern_JR9/apply") == \
    ("workday", "https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/Careers/job/Austin/Intern_JR9")
assert A("https://wd3.myworkdaysite.com/recruiting/acme/Careers/job/New-York/Intern_JR1")[1] == \
    "https://wd3.myworkdaysite.com/wday/cxs/acme/Careers/job/New-York/Intern_JR1"
assert A("https://job-boards.greenhouse.io/acme/jobs/7101234")[1] == "https://boards-api.greenhouse.io/v1/boards/acme/jobs/7101234"
assert A("https://boards.greenhouse.io/embed/job_app?for=acme&token=7101234")[1] == \
    "https://boards-api.greenhouse.io/v1/boards/acme/jobs/7101234"
assert A("https://job-boards.eu.greenhouse.io/acme/jobs/55")[1].startswith("https://boards-api.eu.greenhouse.io/")
assert A("https://jobs.lever.co/acme/0f6a1b2c-1111-2222-3333-444455556666/apply")[1] == \
    "https://api.lever.co/v0/postings/acme/0f6a1b2c-1111-2222-3333-444455556666"
assert A("https://jobs.eu.lever.co/acme/abc")[1] == "https://api.eu.lever.co/v0/postings/acme/abc"
assert A("https://jobs.ashbyhq.com/acme/0f6a/application?embed=js")[1] == \
    "https://api.ashbyhq.com/posting-api/job-board/acme?includeCompensation=true"
assert A("https://jobs.smartrecruiters.com/Acme1/744000012345678-software-intern")[1] == \
    "https://api.smartrecruiters.com/v1/companies/Acme1/postings/744000012345678"
assert "finder=ById;Id=%2212345%22,siteNumber=CX_1" in A("https://e.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/12345")[1]
assert A("https://acme.eightfold.ai/careers/job/563000012345")[1] == "https://acme.eightfold.ai/api/apply/v2/jobs/563000012345"
assert A("https://acme.eightfold.ai/careers?pid=563000012345&domain=acme.com")[1].endswith("/jobs/563000012345")
assert A("https://apply.workable.com/acme/j/AB12CD34EF/apply")[1] == "https://apply.workable.com/api/v2/accounts/acme/jobs/AB12CD34EF"
assert A("https://careers-acme.icims.com/jobs/12345/job?mobile=true")[1] == "https://careers-acme.icims.com/jobs/12345/job?in_iframe=1"
for odd in ("https://careers.acme.com/jobs/123", "https://acme.wd5.myworkdayjobs.com/External/details/x_R1",
            "https://jobs.smartrecruiters.com/Acme1", "https://e.fa.us2.oraclecloud.com/hcmUI/x", "https://evilgreenhouse.io/a/jobs/1"):
    assert A(odd) is None, odd
assert postings.kind("https://notmyworkdayjobs.com/x") == "other" and postings.kind("https://acme.wd5.myworkdayjobs.com/") == "workday"

LONG = "<p>Responsibilities: build and test firmware for our sensors.</p>" * 12
P = postings.parse_api
w = P("workday", {"jobPostingInfo": {"title": "Intern", "jobDescription": LONG + "<p>$40 - $50 per hour</p>",
                                     "location": "Boston, MA", "additionalLocations": ["NYC"], "canApply": True}}, "u")
assert w["pay"] == "$40-$50 per hour" and w["location"] == "Boston, MA; NYC" and not w["closed"] and len(w["description"]) > 300
assert P("workday", {"jobPostingInfo": {"jobDescription": LONG, "canApply": False}}, "u")["closed"]
assert P("greenhouse", {"title": "T", "content": LONG.replace("<", "&lt;").replace(">", "&gt;"), "location": {"name": "SF"}},
         "u")["description"].startswith("Responsibilities")
lv = P("lever", {"text": "T", "description": "<p>Intro</p>", "lists": [{"text": "What you'll do", "content": "<li>Build</li>"}],
                 "additional": "<p>More</p>", "salaryRange": {"min": 40, "max": 50, "interval": "per-hour-wage"}}, "u")
assert lv["description"] == "Intro\nWhat you'll do\n- Build\nMore" and lv["pay"] == "$40-$50 per hour", lv
ash = {"jobs": [{"id": "j1", "title": "A", "descriptionHtml": LONG, "compensation": {"compensationTierSummary": "$30 – $35 per hour"}},
                {"id": "j2", "title": "B", "descriptionHtml": "<p>other</p>"}]}
assert P("ashby", ash, "https://jobs.ashbyhq.com/acme/j1")["pay"] == "$30-$35 per hour"
assert P("ashby", ash, "https://jobs.ashbyhq.com/acme/j9") is None
sr = P("smartrecruiters", {"name": "T", "active": True, "jobAd": {"sections": {"jobDescription": {"title": "Role", "text": LONG}}},
                           "location": {"city": "Austin", "region": "TX"}}, "u")
assert sr["location"] == "Austin, TX" and sr["description"].startswith("Role")
assert P("oracle", {"items": []}, "u") is None
assert "Qualifications" in P("oracle", {"items": [{"Title": "T", "ExternalDescriptionStr": LONG, "ExternalQualificationsStr": "<p>C</p>"}]}, "u")["description"]
# close dates in a job site's own data (Oracle's posting end, Greenhouse's deadline); a far-off placeholder is none
assert P("oracle", {"items": [{"ExternalDescriptionStr": LONG, "ExternalPostedEndDate": "2026-12-05T05:00:00+00:00"}]}, "u")["deadline"] == "2026-12-05"
assert P("oracle", {"items": [{"ExternalDescriptionStr": LONG, "ExternalPostedEndDate": "4712-12-31T00:00:00+00:00"}]}, "u")["deadline"] is None
assert P("greenhouse", {"content": LONG, "application_deadline": "2026-11-20T23:59:00-05:00"}, "u")["deadline"] == "2026-11-20"
assert P("greenhouse", {"content": LONG, "application_deadline": None}, "u")["deadline"] is None
assert P("eightfold", {"name": "T", "job_description": LONG}, "u")["description"]
assert P("workable", {"title": "T", "description": LONG, "requirements": "<p>C</p>", "location": {"city": "Boston", "region": "MA"}},
         "u")["location"] == "Boston, MA"
assert P("workday", ["not", "a", "dict"], "u") is None

# schema.org JobPosting (most careers sites)
LD = {"@context": "https://schema.org", "@type": "JobPosting", "title": "Firmware Intern", "description": LONG,
      "validThrough": "2026-11-30T23:59:59Z", "jobLocation": {"address": {"addressLocality": "Boston", "addressRegion": "MA"}},
      "baseSalary": {"currency": "USD", "value": {"minValue": 40, "maxValue": 48.5, "unitText": "HOUR"}}}
PAGE = f'<html><head><script type="application/ld+json">{json.dumps({"@graph": [{"@type": "Organization"}, LD]})}</script></head>' \
       "<body><nav>Menu</nav></body></html>"
got = postings.from_page(PAGE, "u")
assert got["deadline"] == "2026-11-30" and got["pay"] == "$40-$48.5 per hour" and got["location"] == "Boston, MA", got
assert postings.from_page("<html><body><div id=app></div><script>render()</script></body></html>", "u") is None
assert postings.from_page("<p>" + "We are hiring. Responsibilities include things. Qualifications: C. " * 30 + "</p>", "u")
assert postings.greenhouse_hosted("https://acme.com/careers?gh_jid=123",
                                  '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acme"></script>') == ("acme", "123")
assert postings.greenhouse_hosted("https://acme.com/careers", "greenhouse.io/embed/job_board/js?for=acme") is None

# never an address inside your network (a listing can link anywhere), never a non-web link
for h in ("127.0.0.1", "10.1.2.3", "192.168.1.5", "100.100.1.1", "169.254.169.254", "::1"):
    assert not postings.allowed_host(h), h
assert postings.allowed_host("8.8.8.8") and not postings.allowed_host("")
for bad in ("file:///etc/passwd", "ftp://x.com/a", "http://127.0.0.1:8765/mark", "http://192.168.1.1/"):
    try:
        postings.check_url(bad)
        raise AssertionError(bad)
    except postings.Unreadable:
        pass

# ---------------------------------------------------------------- postings: reading over HTTP (a local server)
SERVED = {"/ld": PAGE, "/text": "<p>" + "Responsibilities: test boards. Qualifications: C and Python. " * 40 + "</p>",
          "/js": "<html><body><div id=root></div></body></html>", "/closed": "<h1>This job is no longer available</h1>",
          "/hop": None}


class Site(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/hop":  # a redirect into "your network" (another loopback address)
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.2:9/secret")
            self.end_headers()
            return
        body = SERVED.get(self.path)
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write((body or "nope").encode())


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"
client = postings.Client(spacing=0)
try:
    postings.read_plain(base + "/ld", client)
    raise AssertionError("a private address was read")
except postings.Unreadable as e:
    assert "not a public address" in str(e), e
postings.ALLOW_PRIVATE = True
assert postings.read_plain(base + "/ld", client)["how"] == "page data"
assert postings.read_plain(base + "/text", client)["how"] == "page text"
assert postings.read_plain(base + "/closed", client)["closed"]
for p in ("/js", "/missing"):
    try:
        postings.read_plain(base + p, client)
        raise AssertionError(p)
    except postings.Unreadable as e:
        assert str(e).startswith("page: "), e


class FakeBrowser:
    def __init__(self, text=None):
        self.text, self.calls = text, []

    def read(self, url):
        self.calls.append(url)
        if self.text is None:
            return None
        return {"title": "", "description": self.text, "location": "", "pay": "", "deadline": None}


b = FakeBrowser("Rendered: " + "Responsibilities and qualifications. " * 20)
assert postings.read(base + "/js", client, b)["how"] == "browser" and b.calls == [base + "/js"]
assert postings.read(base + "/ld", client, b)["how"] == "page data" and len(b.calls) == 1  # plain first
try:
    postings.read(base + "/js", client, FakeBrowser(None))
    raise AssertionError
except postings.Unreadable as e:
    assert "page: " in str(e) and "browser: no posting text" in str(e), e
try:  # a redirect is checked again: pretend the first host is public; the redirect target (127.0.0.2) is not
    postings.ALLOW_PRIVATE = False
    postings._PUBLIC["127.0.0.1"] = True
    client.text(base + "/hop")
    raise AssertionError("followed a redirect into the network")
except postings.Unreadable as e:
    assert "127.0.0.2 is not a public address" in str(e), e
finally:
    postings._PUBLIC.pop("127.0.0.1", None)
    postings.ALLOW_PRIVATE = True

# ---------------------------------------------------------------- Simplify's list: ids, links, merge, rules
assert intern.listing_id("F41E35B6-44a6-49c2-abfe-054b4a3bbdf0") == "sf41e35b644a649c2abfe054b4a3bbdf0"
assert intern.clean_url("https://x.com/a?utm_source=Simplify&ref=Simplify&gh_jid=55") == "https://x.com/a?gh_jid=55"
assert intern.clean_url("https://x.com/a?ref=friend") == "https://x.com/a?ref=friend"
assert intern.states_of(["Boston, MA", "NYC", "Toronto, ON, Canada", "Austin, TX, USA", "Remote in USA", "SF"]) == \
    ["US-MA", "US-NY", "US-TX", "US-CA"]


def sim(n, title="Firmware Intern", term="Summer 2027", active=True, degrees=("Bachelor's",), visible=True, url=None,
        places=("Boston, MA",), days=2, sponsorship="Other"):
    ts = int((date.today() - timedelta(days=days)).strftime("%s"))
    return {"id": f"00000000-0000-4000-8000-{n:012d}", "company_name": f"Co{n}", "title": title, "terms": [term],
            "active": active, "is_visible": visible, "url": url or f"https://jobs.example.com/{n}", "locations": list(places),
            "category": "Hardware", "degrees": list(degrees), "sponsorship": sponsorship, "date_posted": ts,
            "date_updated": ts}


ID = lambda n: intern.listing_id(f"00000000-0000-4000-8000-{n:012d}")  # noqa: E731
raw = [sim(1), sim(2, term="Fall 2027"), sim(3, visible=False), sim(4, url="javascript:alert(1)"), sim(5, degrees=["PhD"]),
       sim(6, title="Security Intern", places=("Cambridge, MA", "NYC")), sim(7, active=False), sim(8, days=90),
       sim(9, degrees=[]), sim(10, title="Embedded Intern", sponsorship="U.S. Citizenship is Required")]
listings, new, closed = intern.merge({}, raw, TODAY)
assert set(listings) == {ID(n) for n in (1, 5, 6, 7, 8, 9, 10)} and closed == [], (listings.keys(), closed)
assert sorted(new) == sorted(ID(n) for n in (1, 5, 6, 8, 9, 10)), new  # 7 is already closed: kept, not "new"
assert listings[ID(1)]["first_seen"] == TODAY.isoformat() and listings[ID(1)]["company"] == "Co1"
assert intern.rules(listings[ID(5)]) == (False, "degree PhD") and intern.rules(listings[ID(7)])[0] is False
assert intern.rules(listings[ID(9)])[0] and intern.rules(listings[ID(1)])[0]
again, new2, closed2 = intern.merge(listings, [sim(1, active=False)] + raw[1:], TODAY + timedelta(days=1))
assert new2 == [] and closed2 == [ID(1)] and again[ID(1)]["first_seen"] == TODAY.isoformat()
gone, _, closed3 = intern.merge(listings, raw[5:], TODAY)  # 1 dropped from the file entirely
assert ID(1) in closed3 and gone[ID(1)]["active"] is False and gone[ID(1)]["gone"]
assert "rising junior" in intern.standing() and "2029" in intern.standing()

# ---------------------------------------------------------------- vanshb03's list: a season, not terms; the same job on two lists
assert set(intern.LIST_URLS) == {"simplify", "vansh", "zshah"} and all(intern.LIST_URLS.values())


def van(n, title="Firmware Intern", season="Summer", active=True, url=None, places=("Boston, MA",), company=None):
    ts = int((date.today() - timedelta(days=2)).strftime("%s"))
    return {"id": f"10000000-0000-4000-8000-{n:012d}", "company_name": company or f"Co{n}", "title": title,
            "season": season, "active": active, "is_visible": True, "url": url or f"https://jobs.example.org/v{n}",
            "locations": list(places), "sponsorship": "Other", "date_posted": ts, "date_updated": ts, "source": "vanshb03",
            "company_url": ""}


VID = lambda n: intern.listing_id(f"10000000-0000-4000-8000-{n:012d}", "sv")  # noqa: E731
assert VID(1).startswith("sv") and intern.list_of(VID(1)) == "vansh" and intern.list_of(ID(1)) == "simplify"
assert intern.list_name(VID(1)) == "vanshb03's list"
assert intern.in_term(van(1), "2027") and intern.in_term(van(1, season="Spring/Summer"), "2027")
assert not intern.in_term(van(1), "2026") and not intern.in_term(van(1), None) and not intern.in_term(van(1, season="Fall"), "2027")
assert intern.in_term(sim(1), None) and not intern.in_term(sim(1, term="Fall 2027"), "2027")  # a list with terms: its terms
K = intern.url_key
assert K("https://www.Example.com/en-US/jobs/123/apply?utm_source=x&source=Indeed&gh_jid=9") == K("https://example.com/jobs/123?gh_jid=9")
assert K("https://x.com/jobs?token=1") != K("https://x.com/jobs?token=2")
assert intern.job_number("https://careers.amd.com/careers-home/jobs/91180") == intern.job_number("https://careers.amd.com/jobs/91180?icims=1") == "91180"
assert intern.job_number("https://job-boards.greenhouse.io/embed/job_app?for=acme&token=8489233002") == "8489233002"
assert intern.job_number("https://x.com/careers/firmware-intern-summer-2027") == ""
assert intern.job_number("https://x.com/jobs/Austin/Intern_R123456") == ""  # a letter before: not one
# Workday's: the requisition its link ends with, on each board and host (a repost's -1 left off), never the place's ZIP
assert intern.job_number("https://acme.wd1.myworkdayjobs.com/Careers/job/Austin/Intern_R123456") == "r123456"
assert intern.job_number("https://acme.wd5.myworkdayjobs.com/en-US/External/job/Denver-CO-80205/Data-Intern--CO_JR115433-1") \
    == intern.job_number("https://wd5.myworkdaysite.com/recruiting/acme/Campus/job/Denver-CO/Data-Intern_JR115433") == "jr115433"
assert intern.job_number("https://acme.wd1.myworkdayjobs.com/Careers/job/Boston-MA/Intern_REQ-020160") == "req-020160"
U = "https://recruiting.ultipro.com/ABC1000/JobBoard/0f6a1b2c-1111-2222-3333-444455556666/OpportunityDetail?opportunityId="
assert K(U + "aaaa0000-1111-2222-3333-444455556666") != K(U + "bbbb0000-1111-2222-3333-444455556666")  # one board, two jobs
assert intern.job_number(U + "aaaa0000-1111-2222-3333-444455556666") == "aaaa0000-1111-2222-3333-444455556666"
T = intern.title_key
assert T("Software Engineering Internship - Summer 2027 (C++)") == T("Software Engineer Intern, C++") != T("Software Engineer Intern, C#")
assert intern.same_company("Akuna Capital", "Akuna Capital University") and intern.same_company("Acme, Inc.", "acme")
assert not intern.same_company("Capital One", "Capital Group") and not intern.same_company("", "Acme")
P = lambda *places: {"locations": list(places)}  # noqa: E731
assert not intern.same_place(P("Chicago, IL"), P("London, UK")) and not intern.same_place(P("Austin, TX"), P("Boston, MA"))
assert intern.same_place(P("Bala Cynwyd, PA"), P("United States")) and intern.same_place(P("Cary, United States"), P("Cary, NC"))
assert intern.same_place(P(), P("London, UK")) and intern.same_place(P("London, UK"), P("london, uk"))
assert intern.same_place(P("NYC", "SF"), P("San Francisco, CA"))

D0, D1 = TODAY, TODAY + timedelta(days=1)
s_raw = [sim(21, title="Embedded Software Intern", url="https://boards.greenhouse.io/co21/jobs/5550001"),
         sim(22, title="Hardware Intern", url="https://careers.example.com/jobs/77777?icims=1"),
         sim(23, title="Test Intern", places=("Austin, TX",)), sim(24, title="Old Intern", active=False),
         sim(25, title="Firmware Intern", url="https://careers.example.net/open-roles"),
         sim(26, title="Data Intern", url="https://careers.example.net/open-roles")]
for x in s_raw[5:]:
    x["company_name"] = "Co25"
v_raw = [van(1, title="Embedded SW Intern", company="Co21 Inc", url="https://www.boards.greenhouse.io/co21/jobs/5550001/apply?utm_source=v"),
         van(2, title="Hardware Engineering Intern", company="Co22", url="https://careers.example.com/careers-home/jobs/77777"),
         van(3, title="Test Internship", company="Co23", places=("Austin, TX",)),
         van(4, title="Test Intern", company="Co23", places=("London, UK",)),
         van(5, title="Old Intern", company="Co24"),
         van(6, title="Product Intern", company="Co25", url="https://careers.example.net/open-roles"),
         van(7, title="Embedded Software Intern", company="Other Co"),
         van(8, title="Firmware Intern", season="Fall"),
         van(9, title="Robotics Intern", company="Co30", url="https://jobs.example.org/robotics-30")]
two, s_new, _ = intern.merge({}, s_raw, D0)
two, v_new, _ = intern.merge(two, v_raw, D0, key="vansh", year="2027")
assert VID(8) not in two and len(v_new) == 8 and two[VID(1)]["list"] == "vansh" and two[VID(1)]["list_id"].startswith("10000000")
assert all(two[ID(n)]["active"] == (n != 24) for n in range(21, 27))  # vanshb03's file doesn't close Simplify's listings
two, n_dups = intern.mark_dupes(two)
dup = {i: x.get("dup_of") for i, x in two.items() if x.get("dup_of")}
assert dup == {VID(1): ID(21), VID(2): ID(22), VID(3): ID(23)} and n_dups == 3, dup  # link, number on another host, title
# kept: the same title in London, a closed one's title (maybe an old posting), a careers page several titles share, another company
assert intern.rules(two[VID(1)]) == (False, f"the same job as {ID(21)} (Simplify's list)")
assert intern.rules(two[VID(4)])[0] and intern.rules(two[VID(5)])[0] and intern.rules(two[VID(6)])[0] and intern.rules(two[VID(7)])[0]
assert intern.rules({**two[VID(9)], "active": False}) == (False, "closed on vanshb03's list")
# seen first on vanshb03's list: Simplify's copy (a day later) is the duplicate
later, _, _ = intern.merge(two, s_raw + [sim(31, title="Robotics Intern", url="https://jobs.example.org/robotics-30/")], D1)
later[ID(31)]["company"] = "Co30"
later, _ = intern.mark_dupes(later)
assert later[ID(31)]["dup_of"] == VID(9) and not later[VID(9)].get("dup_of")
# once a duplicate, always: Simplify closes 23, vanshb03's copy stays out; merging the list again keeps the mark
later, _, _ = intern.merge(later, s_raw[:2] + [sim(23, title="Test Intern", places=("Austin, TX",), active=False)] + s_raw[3:], D1)
later, _, _ = intern.merge(later, v_raw[1:], D1, key="vansh", year="2027")  # v1 dropped from its file
later, _ = intern.mark_dupes(later)
assert later[VID(3)]["dup_of"] == ID(23) and later[VID(1)]["dup_of"] == ID(21) and later[VID(1)]["active"] is False
assert later[ID(21)]["active"] and later[ID(23)]["active"] is False


def lst(i, key, title, url, active=True, seen="2026-12-01", company="Acme", places=("Austin, TX",)):
    return {"id": i, "list": key, "title": title, "url": url, "company": company, "locations": list(places),
            "active": active, "first_seen": seen}


# one list's job reworded (its first wording closed) keeps its link; a Workday job on another host, by its requisition;
# a link with a number that different jobs on one list share (a job board) is no job's
A = "https://www.jobs.example.com/en/jobs/10567914/software-development-engineer-intern-embedded-systems"
W = "https://acme.wd5.myworkdayjobs.com/External/job/Denver-CO-80205/"
B = "https://recruiting.ultipro.com/ABC1000/JobBoard/0f6a1b2c-1111-2222-3333-444455556666"
same, _ = intern.mark_dupes({x["id"]: x for x in [
    lst("s1", "simplify", "Software Engineer Intern - Embedded Systems", A.replace("www.", "")),
    lst("v1", "vansh", "Software Engineer Intern, Embedded Systems", A, active=False),
    lst("v2", "vansh", "Software Development Engineer Intern, Embedded Systems", A, seen="2026-12-02"),
    lst("z1", "zshah", "Software Development Engineer Intern (Embedded Systems) - Summer 2027 (USA)", A, seen="2026-12-03"),
    lst("s2", "simplify", "Data Intern", W + "Data-Intern_JR115433"),
    lst("s3", "simplify", "Grid Data Intern", W + "Grid-Data-Intern_JR115742-1"),  # the same ZIP code: another job
    lst("z2", "zshah", "Data Analytics Intern",
        "https://wd5.myworkdaysite.com/recruiting/acme/Campus/job/Denver-CO/Data-Intern_JR115433", seen="2026-12-03"),
    lst("v3", "vansh", "Analyst Intern", B), lst("v4", "vansh", "Security Intern", B),
    lst("s4", "simplify", "Developer Intern", B, seen="2026-12-02")]})
assert {i: x["dup_of"] for i, x in same.items() if x.get("dup_of")} == {"v1": "s1", "v2": "s1", "z1": "s1", "z2": "s2"}
# a list's own row with the same company, title and places again (the first open) is one more opening: shown once
C = "https://jobs.example.net/jobs/R2026822"
reps, n_reps = intern.mark_dupes({x["id"]: x for x in [
    lst("z3", "zshah", "Cybersecurity Intern", C + "88"), lst("z4", "zshah", "Cybersecurity Intern - Summer 2027", C + "65"),
    lst("z5", "zshah", "Cybersecurity Intern", C + "72", places=("Remote",)),  # another place: another job
    lst("v5", "vansh", "Data Intern", "https://x.example.com/jobs/77701"), lst("v6", "vansh", "Data Intern", "https://x.example.com/jobs/77702"),
    lst("s5", "simplify", "Data Intern", "https://y.example.com/a/77701"), lst("s6", "simplify", "Data Intern", "https://y.example.com/b/77702"),
    lst("s7", "simplify", "Data Intern", "https://y.example.com/c/77703", active=False)]})
assert {i: x["dup_of"] for i, x in reps.items() if x.get("dup_of")} == {"z4": "z3", "v5": "s5", "v6": "s5", "s6": "s5", "s7": "s5"}
assert n_reps == 5 and intern.shown_as(reps, "v6") == "s5" and intern.shown_as(reps, "z5") == "z5"
assert {k: sorted(x["id"] for x in v) for k, v in intern.copies(reps).items()} == {"z3": ["z4"], "s5": ["s6", "s7", "v5", "v6"]}
assert intern.more_openings(reps) == {"z3": 1, "s5": 1}  # its own list's open ones (not vanshb03's copies, not closed s7)
reps, _ = intern.mark_dupes({x["id"]: x for x in [lst("z3", "zshah", "Cybersecurity Intern", C + "88", active=False),
                                                   lst("z4", "zshah", "Cybersecurity Intern", C + "65")]})
assert not reps["z4"].get("dup_of")  # the first one closed: this one is shown

# ---------------------------------------------------------------- zshah101's list: its own format, turned into listings


def zs(n, title="Security Engineer Intern", season="Summer 2027", seasons=None, is_open=True, url=None,
       location="Boston, Massachusetts, USA", company=None, sponsorship="unknown", category="Security",
       seen="2026-12-13T19:00:00Z"):
    return {"id": f"greenhouse:co{n}:{9000000 + n}", "board_key": f"greenhouse:co{n}", "company": company or f"Co{n}",
            "title": title, "season": season, "seasons": seasons, "is_open": is_open, "location": location,
            "url": url or f"https://job-boards.greenhouse.io/co{n}/jobs/{9000000 + n}", "category": category,
            "sponsorship": sponsorship, "posted_at": "2026-12-01T00:00:00Z", "last_seen_at": seen,
            "source": "greenhouse", "skills": ["Python"]}


z_list = [zs(1), zs(2, season="Not stated"), zs(3, season="Fall 2026", seasons=["Fall 2026", "Summer 2027"]),
          zs(4, is_open=False), zs(5, location="USA, CA, Santa Clara; New York (Hybrid)", sponsorship="citizens-only",
                                   category="Data & ML/AI"),
          zs(6, title="Embedded Software Intern", company="Co21", url="https://boards.greenhouse.io/co21/jobs/5550001")]
z_file = {x["id"]: x for x in z_list}  # its data/jobs.json: an object, its job id -> job
ZID = lambda n: intern.listing_id(intern.from_zshah(zs(n))["id"], "sz")  # noqa: E731
assert ZID(1).startswith("sz") and len(ZID(1)) == 22 and ZID(1) != ZID(2) and ZID(1) == ZID(1)  # a hash of its long id
assert intern.list_of(ZID(1)) == "zshah" and intern.list_name(ZID(1)) == "zshah101's list" and intern.list_of(VID(1)) == "vansh"
assert intern.as_listings(s_raw) is s_raw and intern.as_listings({}) == []  # Simplify's and vanshb03's are listings already
for bad in ({"a": 1}, {"a": {"title": "no is_open"}}, "text", None):
    try:
        intern.as_listings(bad)
        raise AssertionError(bad)
    except ValueError:
        pass
z_raw = intern.as_listings(z_file)
assert [intern.in_term(x) for x in z_raw] == [True, False, True, True, True, True]  # "Not stated": no term, never guessed
# open: only if its list saw it on the job site within 30 days of its newest sighting (it keeps jobs it can't check open)
fresh = intern.as_listings({"a": zs(7, seen="2026-11-13T23:00:00Z"), "b": zs(8, seen="2026-11-12T08:00:00Z"), "c": zs(9),
                            "d": {**zs(10), "last_seen_at": None}})
assert [x["active"] for x in fresh] == [True, False, True, False], fresh
assert intern.from_zshah(zs(8, seen="2026-11-12T08:00:00Z"))["active"]  # (alone: nothing to compare with)
assert [x["active"] for x in intern.as_listings({"a": {**zs(1), "last_seen_at": None}})] == [True]  # (a file without them)
z5 = intern.slim(z_raw[4], "zshah")
assert z5["locations"] == ["Santa Clara, CA", "New York, NY"] and z5["sponsorship"] == "U.S. Citizenship is Required", z5
assert z5["category"] == "AI/ML/Data" and z5["posted"] == "2026-12-01" and z5["updated"] == "2026-12-13" and z5["degrees"] == []
assert intern.slim(z_raw[0], "zshah")["category"] == "Security" and intern.slim(z_raw[0], "zshah")["sponsorship"] == "Other"
assert z5["list"] == "zshah" and z5["list_id"] == intern.from_zshah(zs(5))["id"] and z5["terms"] == ["Summer 2027"]
for text, want in (("Seattle, Washington, USA", "Seattle, WA"), ("Washington, District of Columbia", "Washington, DC"),
                  ("United States, Wisconsin, Milwaukee", "Milwaukee, WI"), ("USA LA Bossier City", "Bossier City, LA"),
                  ("US-IA-CEDAR RAPIDS-131 ~ 5450 C Ave NE ~ BLDG 131", "Cedar Rapids, IA"), ("Atlanta GA", "Atlanta, GA"),
                  ("Franklin, Tennessee - United States of America", "Franklin, TN"), ("New York City", "New York, NY"),
                  ("San Mateo, CA United States", "San Mateo, CA"), ("Vancouver, Canada", "Vancouver, Canada"),
                  ("United States", "United States"), ("Remote", "Remote"), ("London, UK", "London, UK")):
    assert intern.place(text) == want, (text, intern.place(text))
assert intern.places("Boston, MA; Boston, Massachusetts, USA;; ") == ["Boston, MA"]
assert intern.states_of(z5["locations"]) == ["US-CA", "US-NY"]
three, z_new, _ = intern.merge(two, z_raw, D1, key="zshah", year="2027")
assert z_new == [ZID(1), ZID(3), ZID(5), ZID(6)] and ZID(2) not in three and three[ZID(4)]["active"] is False, z_new
assert all(three[ID(n)]["active"] == (n != 24) for n in range(21, 27))  # its file closes only its own listings
three, _ = intern.mark_dupes(three)
assert three[ZID(6)]["dup_of"] == ID(21) and not three[ZID(1)].get("dup_of")  # Simplify's had it a day earlier
assert intern.rules(three[ZID(6)]) == (False, f"the same job as {ID(21)} (Simplify's list)")
assert intern.rules(three[ZID(4)]) == (False, "closed on zshah101's list") and intern.rules(three[ZID(1)])[0]
gone, _, z_closed = intern.merge(three, intern.as_listings({x["id"]: x for x in z_list[1:]}), D1, key="zshah")
assert z_closed == [ZID(1)] and gone[ZID(1)]["gone"] and gone[ID(21)]["active"]  # dropped from its file: closed

# refresh: both lists from a local server (ETag), duplicates left out of "new", a list that fails doesn't stop the other
FILES, ASKED, REDIRECTS = {}, [], {}


class Lists(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        ASKED.append((self.path, self.headers.get("If-None-Match")))
        if self.path in REDIRECTS:  # a short link: where it leads
            self.send_response(302)
            self.send_header("Location", REDIRECTS[self.path])
            self.end_headers()
            return
        if self.path not in FILES:
            self.send_response(404)
            self.end_headers()
            return
        tag = f'"{self.path}-{len(FILES[self.path])}"'
        if self.headers.get("If-None-Match") == tag:
            self.send_response(304)
            self.end_headers()
            return
        body = json.dumps(FILES[self.path]).encode()
        self.send_response(200)
        self.send_header("ETag", tag)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


lsrv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Lists)
threading.Thread(target=lsrv.serve_forever, daemon=True).start()
lbase = f"http://127.0.0.1:{lsrv.server_port}"
real_urls = intern.LIST_URLS
intern.LIST_URLS = {"simplify": lbase + "/simplify.json", "vansh": lbase + "/Summer2027/vansh.json"}
FILES.update({"/simplify.json": s_raw, "/Summer2027/vansh.json": v_raw})
intern.save("source.json", {"etag": '"old"', "changed": "2026-10-10T08:00", "checked": "2026-10-10T08:00"})  # Simplify's only
logged = []
got_new, got_closed = intern.refresh(logged.append)
assert ASKED[0] == ("/simplify.json", '"old"') and ASKED[1] == ("/Summer2027/vansh.json", None), ASKED  # the old ETag is Simplify's
assert set(got_new) == {ID(n) for n in (21, 22, 23, 25, 26)} | {VID(n) for n in (4, 5, 6, 7, 9)} and got_closed == [], got_new
src = intern.load("source.json", {})
assert set(src) == {"simplify", "vansh"} and src["vansh"]["etag"] and src["vansh"]["url"] == intern.LIST_URLS["vansh"], src
assert any(m.startswith("vanshb03's list: 5 open for Summer 2027 (and 3 another list had first), 5 new") for m in logged), logged
assert intern.refresh(logged.append) is None and logged[-1] == "vanshb03's list: unchanged"  # both unchanged
del FILES["/Summer2027/vansh.json"]
FILES["/simplify.json"] = s_raw + [sim(27, title="Security Intern")]
got_new, _ = intern.refresh(logged.append)
assert got_new == [ID(27)] and any(m.startswith("vanshb03's list: could not check it (HTTPError") for m in logged), logged
assert intern.load("listings.json", {})[VID(4)]["active"]  # a list that can't be read closes nothing
intern.LIST_URLS["vansh"] = lbase + "/Summer2026/vansh.json"  # another year's list: no season counts
FILES["/Summer2026/vansh.json"] = [van(40)]
intern.refresh(logged.append)
assert VID(40) not in intern.load("listings.json", {})
# short links (vanshb03's go.vansh.nyc/...; here the list server): a listing saved with one (before NUauto read them)
# gets where it leads on the next update even when no list changed; its read posting too, and it is read again
intern.LIST_URLS["vansh"] = lbase + "/Summer2027/vansh2.json"
FILES["/Summer2027/vansh2.json"] = [van(41, title="Sensors Intern", url=lbase + "/go/a"), van(42, url=lbase + "/go/dead")]
intern.refresh(logged.append)
assert intern.load("listings.json", {})[VID(41)]["url"] == lbase + "/go/a"  # not a short host yet: kept as it is
intern.save(f"details/{VID(41)}.json", {"id": VID(41), "url": lbase + "/go/a", "description": "x"})
intern.save("failed.json", {VID(41): {"tries": 3, "last": "2026-10-01", "why": "page: no posting text"}})
real_short, intern.SHORT_HOSTS, intern.SHORT_SPACING = intern.SHORT_HOSTS, ("127.0.0.1",), 0
REDIRECTS.update({"/go/a": "/go/b", "/go/b": "https://jobs.example.org/sensors?utm_source=vansh"})  # one hop to another short link
ASKED.clear()
assert intern.refresh(logged.append) is None  # no list changed
got = intern.load("listings.json", {})
assert got[VID(41)]["url"] == "https://jobs.example.org/sensors" and got[VID(41)]["list_url"] == lbase + "/go/a", got[VID(41)]
assert got[VID(42)]["url"] == lbase + "/go/dead" and "list_url" not in got[VID(42)]  # 404: asked again next run
assert intern.load(f"details/{VID(41)}.json", {})["url"] == "https://jobs.example.org/sensors"
assert VID(41) not in intern.load("failed.json", {})  # read again, now from the job site's own link
assert intern.load("links.json", {}) == {lbase + "/go/a": "https://jobs.example.org/sensors"}
assert [p for p, _ in ASKED if p.startswith("/go/")] == ["/go/a", "/go/b", "/go/dead"], ASKED
assert "short links: 1 found, 1 not yet" in logged, logged
ASKED.clear()
FILES["/Summer2027/vansh2.json"].append(van(43))  # the list changes: the known link stays, the failed one is asked again
intern.refresh(logged.append)
assert intern.load("listings.json", {})[VID(41)]["url"] == "https://jobs.example.org/sensors"
assert [p for p, _ in ASKED if p.startswith("/go/")] == ["/go/dead"], ASKED
# a row added with the short link is the same job (Review leaves it out); the assistant opens and holds the real site
assert intern.real_url(lbase + "/go/a?utm_source=x") == "https://jobs.example.org/sensors"
assert intern.real_url(lbase + "/go/new") == lbase + "/go/new" and intern.real_url("https://x.com/a?utm_source=v") == "https://x.com/a"
assert intern.sheet_urls([sheet.Row(3, lbase + "/go/a", "Co", "T", "Approved", "", "")]) == {"https://jobs.example.org/sensors"}
from nuauto import assist  # noqa: E402
assert assist.other_target(sheet.Row(3, lbase + "/go/a", "Co", "T", "Approved", "", "")) == ("https://jobs.example.org/sensors", None)
assert assist.site_key(assist.other_target(sheet.Row(3, lbase + "/go/a", "Co", "T", "Approved", "", ""))[0]) == "jobs.example.org"
assert "https" in assist.other_target(sheet.Row(3, lbase + "/go/new", "Co", "T", "Approved", "", ""))[1]  # not known: as it is
# the shortener down: 5 failures in a row and the rest wait for the next run
ASKED.clear()
dead = {f"d{k}": {"id": f"d{k}", "url": f"{lbase}/go/dead{k}"} for k in range(8)}
assert intern.real_links(dead, logged.append) == 0 and len(ASKED) == 5 and "5 in a row failed" in logged[-2], (ASKED, logged[-2:])
intern.SHORT_HOSTS = real_short
for name in ("links.json", "failed.json", f"details/{VID(41)}.json"):
    os.remove(intern.path(name))
# zshah101's list from the server: its format read like the others'; the job Simplify's list has is left out of "new"
FILES["/zshah.json"] = z_file
intern.LIST_URLS["zshah"] = lbase + "/zshah.json"
got_new, _ = intern.refresh(logged.append)
assert set(got_new) == {ZID(1), ZID(3), ZID(5)}, got_new
assert intern.load("listings.json", {})[ZID(6)]["dup_of"] == ID(21) and intern.load("source.json", {})["zshah"]["etag"]
assert "zshah101's list: 3 open for Summer 2027 (and 1 another list had first), 3 new, 0 closed" in logged, logged[-3:]
FILES["/zshah.json"] = {**z_file, "x": {**zs(11, company="Co1"), "posted_at": "2026-12-05"}}  # job 1 opened again: not new
assert intern.refresh(logged.append)[0] == []
assert "zshah101's list: 3 open for Summer 2027 (and 1 another list had first, 1 more opening of a job it lists), 0 new, " \
    "0 closed" in logged, logged[-3:]
lsrv.shutdown()
intern.LIST_URLS = real_urls
for name in ("listings.json", "source.json"):
    os.remove(intern.path(name))
for name in ("INTERN_TRIAGE_PROMPT.md", "INTERN_SCORE_PROMPT.md"):
    with open(jobs.render_prompt(name, intern.prompt_fields())) as f:
        text = f.read()
    assert "{{" not in text and "Summer 2027" in text, name
assert "rising junior" in open(os.path.join(config.WORK_DIR, "INTERN_SCORE_PROMPT.md")).read()

# ---------------------------------------------------------------- the pipeline (Claude's outputs written here)
intern.save("listings.json", listings)
work = config.WORK_DIR
config.RESUME_PATH = os.path.join(STATE, "resume.pdf")
from nuauto import demo  # noqa: E402
with open(config.RESUME_PATH, "wb") as f:
    f.write(demo.tiny_pdf(["Test Student", "C, Python, Linux"]))


def answer(kind, fn):
    """Claude's part: an output file per batch file, from fn(job) -> the job's result."""
    for name in sorted(os.listdir(work)):
        if name.startswith(f"{kind}_in_"):
            with open(os.path.join(work, name)) as f:
                items = json.load(f)
            with open(os.path.join(work, name.replace("_in_", "_out_")), "w") as f:
                json.dump([{"id": j["id"], **fn(j)} for j in items], f)


files = intern.triage_export()
assert len(files) == 1
with open(files[0]) as f:
    batch = json.load(f)
assert {j["id"] for j in batch} == {ID(n) for n in (1, 6, 8, 9, 10)}  # PhD-only and closed are never sent
assert set(batch[0]) == {"id", "title", "company", "locations", "category"}
answer("itriage", lambda j: {"keep": "Marketing" not in j["title"], "fit": "medium", "why": "t"})
with open(os.path.join(work, "itriage_out_001.json")) as f:
    rows_ = json.load(f)
next(r for r in rows_ if r["id"] == ID(6))["fit"] = "excellent"  # not one of FITS
next(r for r in rows_ if r["id"] == ID(8))["id"] = ID(8)[:-1] + "x"  # a mis-copied id (Claude does that now and then)
rows_.append("not a row")
with open(os.path.join(work, "itriage_out_001.json"), "w") as f:
    json.dump(rows_, f)
intern.triage_import()  # the good rows go in; the two bad ones are only reported, and tried again next run
triage = intern.load("triage.json", {})
assert sorted(triage) == sorted(ID(n) for n in (1, 9, 10)), sorted(triage)
files = intern.triage_export()
with open(files[0]) as f:
    assert sorted(j["id"] for j in json.load(f)) == sorted([ID(6), ID(8)])  # only the two left
with open(os.path.join(work, "itriage_out_001.json"), "w") as f:
    json.dump([{"id": "nope", "keep": True}], f)
try:  # nothing usable at all: the step stops and says why
    intern.triage_import()
    raise AssertionError("imported nothing without saying so")
except SystemExit as e:
    assert "Not imported" in str(e) and "ids missing" in str(e), e
answer("itriage", lambda j: {"keep": True, "fit": "high" if j["id"] == ID(6) else "medium", "why": "t"})
intern.triage_import()
triage = intern.load("triage.json", {})
assert triage[ID(6)]["fit"] == "high" and intern.triage_export() == []  # nothing left to triage

# read the postings: a fake job site (plain) and a fake hidden browser
config.DEMO = False
TEXT = "Responsibilities: firmware in C. Qualifications: Python, Linux. Rising juniors and seniors welcome. " * 6
plain_ok = {f"https://jobs.example.com/{n}" for n in (6, 9, 10)}
real_plain, real_browser = postings.read_plain, postings.Browser
browser_reads = []


class StubBrowser:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def read(self, url):
        browser_reads.append(url)
        return None  # renders nothing usable


def fake_plain(url, client):
    if url in plain_ok:
        return postings.result({"title": "", "description": TEXT, "location": "", "pay": "$40 per hour", "deadline": None},
                               "page data")
    raise postings.Unreadable("page: no posting text (built by JavaScript?)")


postings.read_plain, postings.Browser = fake_plain, StubBrowser
# order: fit high (6) first, then the newest; 1 and 8 can't be read by plain requests. The hidden browser may read
# one per run (browser_per_run 1): 1 gets it (a try counted), 8 waits for the next run (no try counted).
ok, bad = intern.fetch(lambda m: None)
assert (ok, bad) == (3, 2), (ok, bad)
assert browser_reads == ["https://jobs.example.com/1"], browser_reads
failed = intern.load("failed.json", {})
assert list(failed) == [ID(1)] and failed[ID(1)]["tries"] == 1 and failed[ID(1)]["last"] == date.today().isoformat(), failed
assert sorted(intern.load_details()) == sorted(ID(n) for n in (6, 9, 10))
d6 = intern.load(f"details/{ID(6)}.json", None)
assert d6["url"] == "https://jobs.example.com/6" and d6["states"] == ["US-MA", "US-NY"] and d6["pay"] == "$40 per hour"
assert d6["position_types"] == ["Internship"] and d6["source"] == "simplify" and jobs.in_home_state(d6)
assert intern.fetch(lambda m: None) == (0, 1)  # same day: 1 is not tried again; 8 gets the browser now
assert browser_reads[-1] == "https://jobs.example.com/8" and sorted(intern.load("failed.json", {})) == sorted([ID(1), ID(8)])
assert intern.fetch(lambda m: None) == (0, 0)  # both tried today
first = ID(1)
for k in range(intern.TRIES - 1):  # later runs: tried every way each time, then given up on
    failed = intern.load("failed.json", {})
    failed[first]["last"] = "2000-01-01"
    intern.save("failed.json", failed)
    assert intern.fetch(lambda m: None) == (0, 1)
failed = intern.load("failed.json", {})
assert intern.unreadable(failed, first) and not intern.unreadable(failed, ID(8)), failed
failed[first]["last"] = "2000-01-01"
intern.save("failed.json", failed)
assert intern.fetch(lambda m: None) == (0, 0)  # given up on: never tried again
postings.read_plain, postings.Browser = real_plain, real_browser


class NoBrowser:  # Playwright's Firefox missing: plain requests only for the rest of the run, no try counted
    def __enter__(self):
        raise RuntimeError("Executable doesn't exist")


said = []
postings.read_plain, postings.Browser = fake_plain, NoBrowser
failed = intern.load("failed.json", {})
failed[ID(8)]["last"] = "2000-01-01"
intern.save("failed.json", failed)
assert intern.fetch(said.append) == (0, 1) and any("could not start" in m for m in said), said
assert intern.load("failed.json", {})[ID(8)]["tries"] == 1  # not counted: the browser never ran
postings.read_plain, postings.Browser = real_plain, real_browser

# score: who may apply decides the bar; bad output is refused
files = intern.score_export()
with open(files[0]) as f:
    items = json.load(f)
assert {j["id"] for j in items} == {ID(n) for n in (6, 9, 10)} and items[0]["id"] == ID(6)  # high fit first
assert TEXT[:50] in items[0]["description"]
answer("iscore", lambda j: {"match": 70, "year_req": "maybe", "met": [], "partial": [], "missing": []})
try:
    intern.score_import()
    raise AssertionError("bad year_req imported")
except SystemExit as e:
    assert "year_req" in str(e)
REQ = {ID(6): ("ok", 62), ID(9): ("one_year_up", 85), ID(10): ("grad", 99)}
answer("iscore", lambda j: {"match": REQ[j["id"]][1], "year_req": REQ[j["id"]][0], "year_text": "Rising seniors" * 30,
                            "met": ["C", "Python"], "partial": ["Linux"], "missing": ["FPGA"], "why": "fits"})
intern.score_import()
scores = intern.load("scores.json", {})
assert len(scores[ID(9)]["year_text"]) == 300 and scores[ID(6)]["scored"] == date.today().isoformat()
files = intern.cat_export()
answer("icat", lambda j: {"category": "security" if j["id"] == ID(6) else "embedded"})
intern.cat_import()

pool = intern.build_pool()
by = {r["id"]: r for r in pool}
# 6: security's lower bar (60) lets 62% in; 9: a year up -> threshold_above (90): 85% stays out; 10: graduate only: out
assert set(by) == {ID(6)}, by.keys()
assert by[ID(6)]["threshold"] == 60 and by[ID(6)]["url"] == "https://jobs.example.com/6" and by[ID(6)]["source"] == "simplify"
assert by[ID(6)]["rank"] == 62 + 10 + 20  # match + Boston + security
assert "apply on company site too?" not in by[ID(6)]["flags"] and "US citizens only" not in by[ID(6)]["flags"]
# another list's copy of the same job says US citizens only: the one shown says so too
real = intern.load("listings.json", {})
intern.save("listings.json", {**real, "szcopy": {**real[ID(6)], "id": "szcopy", "list": "zshah", "dup_of": ID(6),
                                                  "sponsorship": "U.S. Citizenship is Required"}})
assert "US citizens only" in {r["id"]: r for r in intern.build_pool()}[ID(6)]["flags"]
intern.save("listings.json", {**real, "s6more": {**real[ID(6)], "id": "s6more", "dup_of": ID(6), "url": "https://jobs.example.com/6b"}})
assert "1 more opening like this (same title and place)" in {r["id"]: r for r in intern.build_pool()}[ID(6)]["flags"]
intern.save("listings.json", real)
assert intern.citizens_only({"a": {"sponsorship": "Other"}, "b": {"sponsorship": "U.S. Citizenship is Required", "dup_of": "c"},
                             "c": {"dup_of": "a"}, "d": {"sponsorship": "U.S. Citizenship is Required"}}) == {"a", "d"}
jobs.save("ratings.json", {ID(9): {"label": 1, "date": "2026-10-01"}})  # rated yes: kept below the bar
pool = intern.build_pool()
assert {r["id"] for r in pool} == {ID(6), ID(9)} and "kept: rated yes" in {r["id"]: r for r in pool}[ID(9)]["flags"]
# (2026-12-16) the GUI keeps the pool while data/ and the settings stay the same (pool_for's key): Review's list is made
# again on every sheet change, the pool (2-3 s) only when its key changes; each caller gets its own copies
real_build, built = intern.build_pool, []
intern.build_pool = lambda details=None, today=None: built.append(1) or real_build(details=details, today=today)
try:
    _, p1 = intern.pool_for(("k", 1))
    p1[0]["flags"].append("changed by a caller")
    p1[0]["taste"] = 0.5
    _, p2 = intern.pool_for(("k", 1))
    assert len(built) == 1 and "changed by a caller" not in p2[0]["flags"] and "taste" not in p2[0]   # kept, untouched
    assert [r["id"] for r in p2] == [r["id"] for r in pool]
    intern.pool_for(("k", 2))
    intern.pool_for()
    assert len(built) == 3                                                    # a new key, or none: built again
finally:
    intern.build_pool = real_build
    intern._POOL.clear()
assert "for students a year further along (in text)" in {r["id"]: r for r in pool}[ID(9)]["flags"]
jobs.save("ratings.json", {})
ok_, thr, flags = intern.entry_rules(listings[ID(8)], {"description": "x", "qualifications": ""}, {"year_req": "ok"}, "other")
assert ok_ and thr == 65 and "posted 90 days ago" in flags and "vague posting, low confidence" in flags, flags
# the internships' own bar ("threshold" in "internships"): only theirs; a kind's lower bar still wins; a year up stays higher
intern.SETTINGS["threshold"] = 55
for cat, req, want in (("other", "ok", 55), ("security", "ok", 55), ("other", "one_year_up", 90)):
    assert intern.entry_rules(listings[ID(8)], {"description": "x", "qualifications": ""}, {"year_req": req}, cat)[1] == want
intern.SETTINGS["threshold"] = 62
assert intern.entry_rules(listings[ID(8)], {"description": "x", "qualifications": ""}, {"year_req": "ok"}, "security")[1] == 60
intern.SETTINGS["threshold"] = None
assert jobs.PREFS["threshold"] == 65  # the co-ops keep theirs
ok_, thr, flags = intern.entry_rules(listings[ID(10)], {"description": "graduating in 2027", "qualifications": ""},
                                     {"year_req": "ok", "met": ["a"] * 4}, "embedded", TODAY)
assert ok_ and "US citizens only" in flags and "mentions graduation 2027" in flags, flags
assert intern.entry_rules(listings[ID(10)], {"description": "", "qualifications": ""}, {"year_req": "two_years_up"},
                          "embedded")[0] is False

# Review: the Other jobs tab's rows decide what is new; a Proposed row comes first and keeps its row
assert [r["id"] for r in intern.save_pool()] == [ID(6)]
assert intern.load("unread.json", None) == [{"id": ID(1), "url": "https://jobs.example.com/1"}]  # for the GUI's count
R = lambda n, url, status: sheet.Row(n, url, "Co", "T", status, "", "")  # noqa: E731
todo, urgent = intern.review_queue("approve", {}, [])
ids = [r["id"] for r in todo]
assert ids[0] == ID(6) and ids[-1] == first and todo[-1]["unread"] and todo[-1]["match"] is None, ids
todo, _ = intern.review_queue("approve", {}, [R(2, "https://jobs.example.com/6?utm_source=x", "Approved")])
assert ID(6) not in [r["id"] for r in todo]  # already in the tab (tracking parameters don't matter)
todo, _ = intern.review_queue("approve", {}, [R(7, "https://jobs.example.com/6", "Proposed")])
assert todo[0]["id"] == ID(6) and todo[0]["row"] == 7 and "already Proposed (Other jobs row 7)" in todo[0]["flags"]
todo, _ = intern.review_queue("approve", {ID(6): {"label": 0, "date": "x"}}, [])
assert ID(6) not in [r["id"] for r in todo]
# a copy's row or rating (the same job on another list, or another opening) counts for the one shown: never offered twice
real = intern.load("listings.json", {})
intern.save("listings.json", {**real, "svcopy6": {**real[ID(6)], "id": "svcopy6", "list": "vansh", "dup_of": ID(6),
                                                   "url": "https://other.example.com/6"}})
assert ID(6) not in [r["id"] for r in intern.review_queue("approve", {}, [R(3, "https://other.example.com/6", "Approved")])[0]]
assert ID(6) not in [r["id"] for r in intern.review_queue("approve", {"svcopy6": {"label": 0, "date": "x"}}, [])[0]]
assert ID(6) not in [r["id"] for r in intern.review_queue("rate", {"svcopy6": {"label": 1, "date": "x"}}, [])[0]]
todo, _ = intern.review_queue("approve", {}, [R(8, "https://other.example.com/6", "Proposed")])
assert todo[0]["id"] == ID(6) and todo[0]["row"] == 8 and "already Proposed (Other jobs row 8)" in todo[0]["flags"]
intern.save("listings.json", real)
todo, _ = intern.review_queue("rate", {}, [])
assert [r["id"] for r in todo] == [ID(6)]  # rate: scored ones only
view = intern.job_view(todo[0], intern.details_for(todo[0]))
assert view["url"] == "https://jobs.example.com/6" and view["source"] == "simplify" and view["external"] is None
assert view["posted_text"] == "posted 2 days ago (Simplify's list)" and view["match"] == 62
unread = [r for r in intern.review_queue("approve", {}, [])[0] if r.get("unread")][0]
uv = intern.job_view(unread, intern.details_for(unread))
assert uv["match"] is None and uv["unread"] and uv["description"] == [] and "could not be read" in uv["score"]
item = intern.sheet_item(todo[0])
assert item["url"] == "https://jobs.example.com/6" and item["notes"].startswith("Summer 2027 internship (Simplify's list); match 62%")
assert "not scored" in intern.sheet_item(unread)["notes"]

# the taste model learns from both: enough ratings -> taste ordering, cached between Review loads
ratings = {f"x{k}": {"label": k % 2, "date": "x"} for k in range(12)}
nuworks = {f"x{k}": {"id": f"x{k}", "title": "Firmware" if k % 2 else "Sales", "skills": [], "function": [],
                     "description": ("firmware C embedded " if k % 2 else "sales marketing ") * 20} for k in range(12)}
real_load, real_train, trains = jobs.load_details, jobs.train, []
jobs.load_details = lambda: nuworks
jobs.train = lambda *a: (trains.append(1), real_train(*a))[1]
pool, trained = intern.ranked_pool(ratings, [])
assert trained and all("taste" in r for r in pool) and trains == [1]
pool2, _ = intern.ranked_pool(ratings, [])
assert [r["taste"] for r in pool2] == [r["taste"] for r in pool] and trains == [1]  # not trained again
nuworks["x1"] = {**nuworks["x1"], "description": "firmware sales " * 20}  # a job's text changed: trained again
intern.ranked_pool(ratings, [])
assert trains == [1, 1]
ratings["x1"] = {"label": 0, "date": "x"}  # a new rating: trained again
intern.ranked_pool(ratings, [])
assert trains == [1, 1, 1]
jobs.load_details, jobs.train = real_load, real_train

# a posting from a job site whose close date NUauto reads only now (REDATE): read once more, for the date alone
listings_now = intern.load("listings.json", {})
lid = next(iter(listings_now))
kept_details = intern.load(f"details/{lid}.json", None)
intern.save(f"details/{lid}.json", {"id": lid, "url": listings_now[lid]["url"], "how": "oracle", "deadline": None,
                                    "posting_end": None, "description": "scored text"})
reads = []
real_read = postings.read_plain
postings.read_plain = lambda url, client: reads.append(url) or {"deadline": "2026-12-05", "description": "new text"}
try:
    assert intern.redate(lambda m: None) == 1 and len(reads) == 1
    again = intern.load(f"details/{lid}.json", None)
    assert again["deadline"] == "2026-12-05" and again["redated"] and again["description"] == "scored text", again
    assert intern.redate(lambda m: None) == 0 and len(reads) == 1      # once only
    assert intern.closing_dates()[intern.clean_url(listings_now[lid]["url"])] == date(2026, 12, 5)
finally:
    postings.read_plain = real_read
    if kept_details is None:
        os.remove(intern.path(f"details/{lid}.json"))
    else:
        intern.save(f"details/{lid}.json", kept_details)
# stats run
intern.stats()

# the whole update, Claude's calls stood in for, the list read from the demo file
from nuauto import daily  # noqa: E402
sent = []
daily.notify = lambda title, body="": sent.append((title, body))
daily.claude_ready = lambda: True
daily.LOG_PATH = os.path.join(STATE, "logs", "test.txt")


def fake_claude(prompt_file, batch, extra=None):
    kind = os.path.basename(batch).split("_in_")[0]
    with open(batch) as f:
        items = json.load(f)
    out = {"itriage": {"keep": True, "fit": "high"},
           "iscore": {"match": 91, "year_req": "ok", "met": ["C", "Python", "Linux"], "partial": ["x"], "missing": [], "why": "w"},
           "icat": {"category": "embedded"}}[kind]
    assert extra == (intern.prompt_fields() if kind != "icat" else None), (kind, extra)
    with open(batch.replace("_in_", "_out_"), "w") as f:
        json.dump([{"id": j["id"], **out} for j in items], f)


daily.run_claude = fake_claude
config.DEMO = True
intern.save("demo_listings.json", raw + [sim(11, title="Robotics Intern", places=("Waltham, MA",))])
intern.save("demo_postings.json", {"https://jobs.example.com/11": TEXT})
assert intern.update() == 0
pool = intern.load("pool.json", [])
assert ID(11) in {r["id"] for r in pool} and sent == [], sent  # no message: the morning one counts it
best = intern.load("scans.json", [])[-1]["best"]
assert best["score"] == 91 and best["text"].startswith("Robotics Intern") and "(91% match)" in best["text"], best
# an approved internship that Simplify closes: a line in the next morning message (the sheet is only read)
real_rows = intern.other_rows
intern.other_rows = lambda interactive=True: [R(4, "https://jobs.example.com/11", "Approved"), R(5, "https://jobs.example.com/6", "Applied")]
intern.closed_notice([ID(11), ID(6)], daily)
kept = daily.jobs.load(daily.LATER, {})["closed"]
assert sent == [] and len(kept) == 1 and kept[0].endswith("(row 4)"), (sent, kept)
intern.other_rows = lambda interactive=True: (_ for _ in ()).throw(sheet.NotLoggedIn("expired"))
intern.closed_notice([ID(11)], daily)  # the sheet can't be read: nothing kept, no crash
assert sent == [] and daily.jobs.load(daily.LATER, {})["closed"] == kept
intern.other_rows = real_rows
# a crash in the 2-hourly run: Discord says so, the unit fails
real_update = intern.update
intern.update = lambda: 1 / 0
try:
    intern.main(["update"])
    raise AssertionError("no crash")
except ZeroDivisionError:
    pass
assert sent and sent[-1][0] == "NUauto: internship update failed" and "ZeroDivisionError" in sent[-1][1], sent
intern.update = lambda: 0
for argv, code in ((["update", "--here"], 0), (["update", "--now"], None), (["stats", "x"], None)):
    try:
        intern.main(argv)
        raise AssertionError(argv)
    except SystemExit as e:  # --here: this machine even with a homelab; anything else extra: the usage text
        assert (e.code == 0) if code == 0 else "nuauto intern update" in str(e.code), (argv, e.code)
intern.update = real_update
lock = intern.run_lock()  # one update at a time
assert lock is not None and intern.run_lock() is None
assert intern.update() == 0  # busy: says so, does nothing
lock.close()
config.DEMO = False

shutil.rmtree(STATE, ignore_errors=True)
srv.shutdown()
print("All internship checks passed.")
