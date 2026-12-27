ARCHITECTURE: a map of the code (src/nuauto/)
(Keep this current when you add, rename or re-wire a module. Setup and machines: docs/DEPLOY.md.
Pool rules and ranking: docs/PIPELINE.md. Safety rules: docs/SAFETY.md.)

MODULES (src/nuauto/: 40 .py files, gui_static/ for the window's page; glasses/ is the glasses app, docs/GLASSES.md)
Command line and plumbing
  cli.py          the `nuauto` command. TOOLS (jobs, answers, sheet, setup-sheet, inspect, daily, web, health, demo,
                  onboard, selftest, insights, intern, accounts, review, link, workday) run a module's own __main__ via run_tool();
                  COMMANDS: approve, rate, apply, status, update, login [google|gmail], test, doctor, assist, gui, deploy.
                  A laptop with a homelab pulls data/ first and pushes after approve / rate / status. `nuauto test` runs
                  tests/test_*.py 4 at a time. Internal (packaged app): _assist, _playwright, _window.
  __main__.py     python -m nuauto -> cli.main.   __init__.py  the version.
  config.py       every path and host; reads local/local_config.json. ALLOWED_HOSTS, SSO_HOSTS, HAS_SERVER / IS_SERVER,
                  DEPLOY_FROM_GIT, REMOTE_ASSIST / REMOTE_APP, DEMO / DEMO_LINK / DEMO_PACE, STATE_DIR (NUAUTO_STATE_DIR),
                  FROZEN (packaged app: bundle paths, app-data STATE_DIR, never a homelab), set_files(), settings_lock,
                  find_client_json(), lock_token(), tool_path() / tools_path(), self_cmd() / self_exe().
  sync.py         laptop<->homelab (ssh + rsync). pull(), push(), push_session(), push_documents(), deploy_now(),
                  watch_unit(); with the homelab's page on, share() (merge_bank, merge_dict, merge_accounts: both
                  machines' banks, settings, ratings, logins merged, nothing deleted by a missing copy), push_notes().
                  PACKAGE / CODE: the files that reach the homelab (not sent when deploy_from_git is on).
  deploy.py       homelab: Deploy.run() deploys GitHub's main (unpack aside, import check, copy changed files, reinstall,
                  units, restart web only if needed, undo on failure); nuauto-deploy.timer.
  doctor.py       health check. main() -> laptop() (health.py), server() (piped to the homelab), check_*; --json.
  health.py       the checks behind doctor and the GUI's status strip: Check, QUICK / LIGHT / HEAVY groups (nuworks runs
                  in a hidden browser), fix_permissions(), app_update(), desktop_notify().
  selftest.py     `nuauto selftest`: demo mode end to end in a hidden browser.
Sheet and NUworks
  sheet.py        the Google Sheet. open_worksheet() / open_other() (kept OPEN_FOR s: OPEN, forget(), HTTPClient retries),
                  read_rows(); limits: max_per_week(), week_window(), applied_dates(), total_count() (not_on_nuworks,
                  rejected_not_withdrawn, maybe_filled; reapplying() rows count as sent), check_limits(); writers: set_status,
                  mark_submit_started / resolve_submit, mark_applied_by_hand, mark_site_done, set_outcome, drop,
                  mark_reapply (reapply_refused) / undo_reapply, approve_proposed, unapprove,
                  mark_on_laptop, append_note, add_proposed; create_sheet(), google_login().
  manage.py       rows by hand: add(), move(), remove() (cells cleared, never deleted), lookup(), check_url(), movable(),
                  reapply() (`nuauto sheet reapply <row>... [--undo]`).
  setup_sheet.py  one-time setup (refuses a sheet with data: HasData); format_sheet(); ensure_dropdown().
  browser.py      Playwright Firefox. launch() (lock_profile(): one process on the profile), install_domain_lock(),
                  goto_logged_in() / relogin() (one click, never credentials), RunLog (logs/ dir + screenshots),
                  cmd_login(), cmd_open().
  apply.py        the NUworks runner. main() (refuse_unattended, nuworks_turn), run_rows() (limits before each row,
                  queue), apply_one(), fill_popup(), check_popup(), fill_extra_fields(), submit_flow(),
                  submit_nuworks_side(), apply_order() (ORDERS / STEPS, order_steps: a named order or steps with commas).
  answers.py      answer bank. load() / save(), find() (exact match after norm()), resolve_answer(), forget() (deleted
                  questions, for the homelab's copy), TerminalIO / NoTerminalIO / JsonIO (the GUI's channel),
                  json_ui_allowed(), Stop.
  inspect_form.py read-only lister of an Apply form; FIELDS_JS is reused by apply.py.
Job pool
  jobs.py         the NUworks pool. PREFS / set_prefs(), cmd_list, cmd_triage_*, cmd_details (hard_rules), cmd_score_*,
                  cmd_cat_*, build_pool(), ranked_pool() (taste model), review_queue(), job_view(), rate_viewer(),
                  cmd_rate / cmd_approve / cmd_suggest / cmd_stats, set_rating(), check_applied(), check_applications()
                  (what NUworks says about sent rows -> data/applications.json; application_answer(): applied, and the
                  job's hiring stage tracked across checks).
  fields.py       per-field starting preferences (the wizard's "What do you study?").
  intern.py       Summer internships (Simplify's, vanshb03's and zshah101's lists, and your job alert emails via
                  alerts.py; one job on several kept once): the
                  second pool, built like jobs.py (refresh, triage, fetch, redate, score, category, build_pool); approve() ->
                  manage.add("other"); update(), review_queue(), closing_dates(), stats(). Short links -> the posting's
                  own (real_links, real_url; used by assist.other_target). Data in data/intern/.
  postings.py     reads one posting from a company's own job site, no login; public addresses only (allowed_host),
                  never LinkedIn or Handshake (never_read); Client.post_json for job lists searched by POST.
  alerts.py       your LinkedIn / Handshake job alert emails (read-only Gmail, mail.session): kind(), jobs_in() (cards,
                  view_cards + tail_fields, fields, handshake_cards), what() / season(); each internship looked up on
                  the lists (by_company) and the company's job site (find: boards_for in zshah101's registry, guesses,
                  board_request / board_jobs, best_match: level, near); update() -> the listings intern.refresh merges
                  ("linkedin" / "handshake"); check() = `nuauto intern alerts`.
  daily.py        what the homelab timers run. main() -> scan() (via step()), applications(), reminders() (the morning
                  message: morning(), its lines; record_hand_applications()), internships(); run_claude(); messages:
                  notify() / discord(), alert() (a problem, once a day each), later() (a line for the next morning).
  insights.py     summarize(): pay, places, kinds of work, sheet statuses, for one set (SETS) narrowed by facets;
                  sent_over_time(): applications sent per day, week, month; text(), sent_text() for `nuauto insights`.
  web.py          Mark-done page (homelab, port 8765). link() signs URLs, Handler.do_GET (confirm) / do_POST; main() also
                  starts gui.serve_remote() when the homelab's page is on.
Company-site agent
  assist.py       the agent. run() / run_locked() start `claude`; hook_main() -> hook() -> pre_hook() / decide() /
                  update_after() is the guard; bank() the answer-bank command; assist_target(), by_hand_target(),
                  other_target(), nuworks_side(), nuworks_side_now() / nuworks_side_due() / nuworks_side_state() (the
                  homelab's NUworks side by itself); slot / site / row locks; Bank (which answer file a run uses);
                  LAPTOP_SITES / laptop_site() / leave_for_laptop() / end_main() (the homelab leaves SmartRecruiters jobs
                  to the laptop: its post hook stops the agent, a helper types /exit).
  accounts.py     the job-site logins the agent makes: site(), password_for() (placeholders), never(), candidates_for(),
                  export() / to_bitwarden(), import_own().
  mail.py         read-only Gmail: lookup() (pick, find_code, find_link), login(), ready() / days_left(); session()
                  also serves alerts.py (the job alert senders' mail only).
  workday.py      `nuauto workday`: your statuses on each company's Workday Candidate Home (read-only), with the saved
                  logins: logins() (home_url, may_sign_in), check_site() (sign_in, read_table, entry, kind), offers()
                  (which_job, which_row): rejections tied to one sent row, marked Rejected after your y.
  letter.py       a cover letter as a PDF, for the one application it was written for.
Homelab
  remote.py       the assistant's queue (candidates, plan, auto, start), claims (claim, claimed, claim_on_homelab), the
                  NUworks turn (nuworks_turn, take_turn, give_turn), record_outcome().
  batch.py        (both machines) the internships tab's Start: the next N rows into the free slots, the next as each ends
                  (begin, pick on remote.plan, pending, finished, view; local/assist_batch.json). gui.batch_tick drives it.
  review.py       pairing devices (make_pairing, pair, device, unpair; the glasses' widget_token, note_recipient) and the
                  assistant sessions' screens (session, act, end_session, answer_approval, queue_view, start_now).
  screen.py       a virtual screen per assistant slot (Xvfb, x11vnc, websockify + noVNC), a view of it, screenshot().
  link.py         the laptop app's link to the homelab's page, as a paired device: pair(), call(), forget().
  glasses.py      the glasses app's side on the homelab's page: screen() builds every screen (home, review, filter, job,
                  waiting, session, submit, drop, reply, start, run), act() / session_act() / start_act() / filter_act()
                  through the page's own functions (Review's filters: each glasses device's own, in memory; the facets
                  of insights.facets), pair(), voice_clip() (keeps what Whisper heard, by id), widget() and notify()
                  (the Even app's Dashboard widget and notification poll; px() / fit(): the font's widths, as
                  glasses/src/layout.ts), host_ok() (Tailscale HTTPS); the CLI (`nuauto glasses pair | build | dev |
                  sim | voice`; build writes the widget for the homelab's HTTPS address).
  voice.py        voice answers from the glasses: Worker (a `nuauto glasses voice worker` process running faster-whisper,
                  warmed, idle-stopped, restarted when stuck), transcribe(), rate_of(), setup() / fetch() (install, model).
Window and setup
  gui.py          `nuauto gui`: Handler (the local server and its checks), App (tasks, health monitor, cached rows), Task
                  (one child process + its JSON-lines questions), act() (the buttons), the screens' data, open_terminal(),
                  screenshots(); serve_remote() = the same app on the homelab (REMOTE). Page: gui_static/ (index.html,
                  app.js, setup.js, app.css, icon.svg).
  onboard.py      the setup wizard: steps(), check_client, open_and_prepare, check_prefs, save_webhook, scheduler_*,
                  launcher_create, homelab_probe / homelab_setup, save_document / remove_document (resume, transcript),
                  read_resume_labels, read_terms (read-only NUworks reads).
  demo.py         demo mode: FakeClient / FakeWorksheet, serve_nuworks (fake NUworks pages), the fake claude, sample data,
                  forced states; setup() / update().
  window.py       which window (kind(): mac / gtk / app / tab), run_mac(), open_gtk(), open_browser(), system_env().
  window_gtk.py   the Linux window: run by the system's python3 (GTK + WebKitGTK), imports nothing from nuauto.

WHO CALLS WHAT (module-level imports; "lazy" = inside functions; imports are absolute, test_sync enforces it)
  config      imported by almost everything; imports nothing from nuauto (as do fields, letter, postings, window_gtk).
  sheet       -> config; lazy: jobs, manage, setup_sheet, assist (LAPTOP_MARK), demo.
  browser     -> config; lazy: demo.        answers -> config.        screen -> config.
  apply       -> answers, browser, config, jobs, sheet, inspect_form; lazy: assist, remote, insights.
  assist      -> accounts, answers, config; lazy: apply, browser, sheet, remote, review, screen, mail, letter, manage,
                 daily, health, sync.
  accounts    -> config; lazy: answers, sync.        mail -> accounts, config.
  remote      -> config; lazy: assist, apply, sheet, jobs, review, daily, sync.
  review      -> config; lazy: assist, accounts, remote, screen, sheet, daily, gui, sync.
  link        -> config; lazy: review, assist, gui.        glasses -> config, voice; lazy: gui, review, sync, insights, jobs.
  voice       -> config; lazy: faster_whisper, numpy, scipy (the worker and setup only).
  jobs        -> config, fields, sheet; lazy: browser.        manage -> config, jobs, sheet; lazy: assist (check_link).
  intern      -> config, jobs; lazy: postings, manage, sheet, daily, insights, sync.
  daily       -> config, jobs; lazy: sheet, setup_sheet, health, intern, web.
  web         -> config; lazy: jobs, sheet, gui.        insights -> jobs; lazy: intern, sheet.
  inspect_form-> browser, config.        setup_sheet -> config; lazy: sheet.
  sync        -> config; lazy: accounts, answers, assist, jobs, mail.        deploy -> config; lazy: daily.
  doctor      -> config, sync; lazy: health, web.        health -> config; lazy: accounts, browser, doctor, jobs, sheet, sync.
  selftest    -> config, health.        window -> config (pywebview inside functions, macOS only).
  gui         -> answers, config, health, jobs, sheet, window; lazy: apply, assist, accounts, browser, insights, intern,
                 link, mail, manage, onboard, remote, review, screen, setup_sheet, sync.
  onboard     -> config, fields, health, jobs; lazy: apply, assist, accounts, browser, demo, inspect_form, intern, remote,
                 review, setup_sheet, sheet, sync.
  demo        -> config; lazy: answers, assist, intern, jobs, sheet.
  cli         -> config; every other module lazily, per command.

MAIN FLOWS
  nuauto update / daily (homelab; laptop-only in local mode)
    cli.main: laptop pushes (sync.push), starts nuauto-daily.service over ssh, pulls data/. daily.main: scan():
    jobs.cmd_list -> cmd_triage_export -> run_claude(TRIAGE_PROMPT.md) per batch -> cmd_triage_import -> cmd_details
    (hard_rules) -> cmd_score_export -> run_claude(SCORE_) -> cmd_score_import -> cmd_cat_export -> run_claude(CATEGORY_)
    -> cmd_cat_import -> build_pool() -> pool.json -> notify() (Discord). Morning: reminders() (record_hand_applications
    first). Every run ends with applications() (jobs.check_applications) and internships() (intern.update, when on).
  nuauto approve / the GUI's Review (gui.decide)
    jobs.review_queue minus rows in the sheet and rated-no -> y -> sheet.approve_proposed (a Proposed row) or
    sheet.add_proposed(status="Approved"); an internship -> intern.approve (Other jobs tab).
  nuauto apply
    apply.main: refuse_unattended (terminal / --ui json from the GUI / never CLAUDECODE), assist.nuworks_session, resume
    label, remote.nuworks_turn -> run_rows: sheet.check_limits -> row (queued rows first, then apply_order) -> deadline ->
    apply_one: browser.launch + install_domain_lock -> fill_popup (check_popup, resume dropdown, fill_extra_fields via
    answers.resolve_answer) -> submit_flow: sheet.mark_submit_started, click, confirm text -> sheet.resolve_submit.
    Any stop -> sheet.set_status("Needs Human"). 10-20 s between rows.
  nuauto gui
    gui.main: single instance (local/gui.lock), ThreadingHTTPServer on 127.0.0.1, App.monitor runs the health groups. A
    button -> /api/action -> act() -> App.start -> Task runs `nuauto <cmd> --ui json`; its plain lines = log, "::nuauto:: "
    lines = JsonIO questions/events; /api/answer writes to its stdin, /api/stop sends SIGINT. The page (app.js) polls
    /api/state, /api/health, /api/task. --view: read-only. --demo: demo.py's fakes (--remote: the homelab's page).
  nuauto assist <row> / assist other <row>
    assist.run: find_row, check_limits (NUworks rows), row + slot + job-site locks, the homelab's claim; run_locked: a
    logs/<stamp>_assist_row<N>/ dir with mcp.json + settings.json (hooks), `claude` with the Playwright MCP browser. Every
    tool call -> `assist.py hook pre|post` -> decide() / update_after() (on the homelab, a SmartRecruiters page ->
    leave_for_laptop: continue false, `assist.py end-laptop` types /exit); answer-bank Bash -> bank() (`submitted` after a
    confirmed Submit: END_FILE auto, continue false, end-laptop ends it: /exit in tmux, or on the laptop SIGTERM to
    claude.pid; `closed`, the posting has closed: DROP_FILE auto, the same end, then drop_closed -> sheet.drop). After the session, "did you submit?" (the End menu's or `submitted`'s answer, END_FILE, instead);
    y -> sheet.mark_applied_by_hand -> (company-site
    NUworks rows) nuworks_side -> apply.submit_nuworks_side; on the homelab the QUEUED note, then nuworks_side_now (no
    window), and the timer's nuworks_side_due (remote.auto) for one NUworks was busy for.
    `assist nuworks <row>` retries only that last step.
  The homelab's page and queue
    nuauto-web -> web.main -> gui.serve_remote (paired devices, port 8766; review.py serves the Assistants screens).
    nuauto-assist.timer -> `assist auto` -> remote.auto starts tmux sessions. Both machines take remote.nuworks_turn
    around a NUworks submit; the laptop's sessions claim rows there first (remote.claim_on_homelab).
  Mark-done page: daily builds web.link(action, row, job_id) (HMAC-signed). GET /m shows a confirm page only; the button
    POSTs -> sheet.mark_site_done / mark_applied_by_hand. Bad signature = 404; row/job mismatch = 409.
  nuauto deploy (homelab timer, every 5 min): deploy.Deploy.run. Laptop: sync.deploy_now starts it there.

STATE ON DISK (STATE_DIR = repo root; app-data folder when packaged; a temp folder in demo mode and tests)
  data/   the pool, owned by the homelab (the laptop pulls a copy): list.json (each job's posting day and Featured tag,
          read again every update), triage.json, scores.json, categories.json,
          category_sets.json, pool.json, details/<id>.json (jobs.py); scans.json, last_run.json, later.json, told.json
          (daily.py);
          applications.json (jobs.check_applications); ratings.json (jobs.set_rating, merged between machines);
          intern/ (intern.py: listings, source, failed, unread, triage, scores, categories, pool, details/, update.lock;
          alerts.py: alerts.json = the alert emails read and their jobs, companies.json = zshah101's job board registry).
  work/   Claude's batches: <kind>_in_NNN.json / <kind>_out_NNN.json, resume.txt (jobs.py writes the inputs, the claude
          subprocess the outputs); apply_queue_<id>.json (gui); deploy/ (deploy.py).
  logs/   browser.RunLog: <stamp>_<label>/ per run (actions.log + screenshots; labels row<N>, row<N>_nuworks_side, login,
          open, check_applied, check_applications, assist_row<N>, assist_other_row<N>, <kind>_screen; an assistant run adds
          state.json, mcp.json, settings.json, browser/, approval / decision / grant / attention files). Also
          daily-<stamp>.txt, web.log, review.log, deploy.log.
  local/  personal and secret, mode 700, never committed; both machines unless noted.
          Settings: local_config.json, profile.json, onboard.json, settings.lock. Answers: answers.json,
          answers_other.json, answers_gone.json, answers.lock, long_answers.json (answers.keep_long), accounts.json, accounts.lock, share_base.json (laptop).
          Google: token.json, google_login.txt, client_secret.json, gmail_token.json, gmail_login.txt, discord_webhook.txt.
          NUworks: session_cookies.json, browser_profile/, browser_profile.lock. Assistant: assist_profile/ (+ _2, _3),
          assist_slot<N>.lock, assist_sites/, assist_rows/, assist_batch.json (each machine's own Start: batch.py, never
          synced), resume.pdf, transcript.pdf (the homelab's copies).
          Homelab only: web_secret.txt, review_devices.json, review_pair.json, screen<N>.json, assist_auto.json,
          assist_claims/, nuworks_turn.json, deployed.json; ~/nuauto-notes (copy of your writeups). Laptop only:
          homelab_link.json. gui.lock: whichever machine serves the page. (Glasses devices and codes live in
          review_devices.json / review_pair.json with "kind": "glasses".) Demo: demo_state.json, demo_sheet_<id>.json.
          Which of these sync: docs/DEPLOY.md, sync.py.

SHEET (columns in sheet.HEADERS, made by setup_sheet.py)
  Columns: URL, Company, Title, Status, Notes, Date. First tab NUworks only; second tab "Other jobs" (sheet.OTHER_TAB).
  Status values (sheet.STATUSES): Proposed, Approved, Applied, Failed, Needs Human, Interview, Interview 2, Accepted, Rejected.
  Who sets what:
    Proposed      jobs.cmd_suggest, manage.add (--proposed), Undo (sheet.unapprove).
    Approved      sheet.approve_proposed / add_proposed(status="Approved") from Review; intern.approve; manage.add; or you.
    Applied       sheet.resolve_submit (apply.py after a confirmed submit); mark_applied_by_hand (assist.run,
                  daily.record_hand_applications, web do_POST, gui.mark); set_outcome back to Applied.
    Interview (2) / Accepted / Rejected   sheet.set_outcome (gui.mark); the Status dropdown.
    Failed        sheet.resolve_submit (you said the submit failed); sheet.drop (Notes "Dropped <date>: ...").
    Needs Human   sheet.set_status (apply.py stops, deadline passed); mark_submit_started (the row reads Needs Human
                  between the Submit click and the result, so it can't be sent twice).
  set_status only changes rows still Approved. Notes starting sheet.SITE_MARK are written by apply.submit_flow and cleared
  by sheet.mark_site_done (Mark the company site done, or a y after the assistant's session on that row). The weekly cap counts sent rows (sheet.SENT) dated in the current week (sheet.week_window); the
  total counts those NUworks has (sheet.total_count). The Other jobs tab has neither.

REPO LAYOUT (what is not a module)
  pyproject.toml (package, dependencies, the `nuauto` command)   install.sh   README.md   CONTRIBUTING.md   LICENSE
  local_config.example.json (template; its placeholders run the offline tests)
  prompts/ (TRIAGE_, SCORE_, CATEGORY_PROMPT.md; INTERN_TRIAGE_, INTERN_SCORE_PROMPT.md; ASSIST_PROMPT.md)
  docs/ (DEPLOY, PIPELINE, GUI, REMOTE, GLASSES, ASSIST, ARCHITECTURE, SAFETY; STATUS is gitignored)
  glasses/ (the Even Hub app for the G2 glasses: package.json + lock, app.template.json, index.html (its phone page),
  src/ (main, app, layout, input, glasses, fake, api, store, phone, protocol), tests/ (vitest), widget/ (the Dashboard
  widget: layout, manifest with example addresses, fixture); docs/GLASSES.md)
  deploy/systemd/ (homelab units: daily, weekly, intern, deploy, assist timers + services; web service)
  packaging/ (the packaged app: nuauto.spec, build.sh, distros.sh, entry.py, AppRun, desktop file, icons, smoke.py)
  .github/workflows/ (tests.yml: `nuauto test` on Ubuntu + macOS, on PRs and main; release.yml: AppImages + DMGs, built on
  PRs (Intel Mac: tags only), released on v* tags. Firefox's system libraries are installed on Linux only when Firefox
  won't start without them: GitHub's runners already have them, and apt can take 20+ minutes on a slow Ubuntu mirror)

TESTS (`nuauto test` runs every tests/test_*.py, 4 at a time: offline, no sheet, no real NUworks, no network; browser tests
use headless Firefox on local pages or demo mode. Run it before pushing; CI runs it on Ubuntu and macOS.)
  test_sync      sync.CODE is complete (a new module or prompt must be in it), absolute imports, rsync options, units
  test_sheet     sheet.py: parsing, week and total limits, max_per_week, not_on_nuworks, maybe_filled, submit safety,
                 drop, set_outcome (Interview, Interview 2 too), the Status dropdown, mark_on_laptop, retries, the kept sheet (OPEN)
  test_jobs      hard rules, pool, model; sheet.add_proposed / approve_proposed; application_answer (the hiring stage);
                 list_entry, posted_view, the new / Featured bonuses
  test_apply     apply.check_popup, run_rows and its queue, BETWEEN; apply_order's named orders and steps
  test_answers   answers.py, apply.fill_extra_fields (a local form), JsonIO, json_ui_allowed
  test_browser   domain lock, goto retry, profile lock
  test_demo      the real apply.py on demo mode's fake pages (stops, cap, Ctrl+C, GUI gone, CLAUDECODE refusals)
  test_daily     daily.py's morning message, alerts once a day, Claude errors, the applications check, co-op updates off (NUworks
                 never opened)
  test_web       Mark-done links (signatures; GET never changes the sheet)
  test_deploy    deploy.py on a throwaway git repo
  test_doctor_remote   doctor.check_remote_assist          test_health   health.py's checks
  test_insights  Insights numbers, sets, facets, sent per period         test_selftest  `nuauto selftest`          test_setup  the wizard (onboard.py)
  test_intern    internship pool, postings.py (links, parsing, close dates, the network guard, fetch tries, redate),
                 short links, zshah101's format (as_listings, places, 30 days seen), the same job on several lists
                 (Workday requisitions, reworded titles, repeat openings on every list and their count, US citizens
                 only from any list), Review queue (a hidden copy's row or rating counts)
  test_assist    the agent's guard, answer bank, slots, passwords, uploads, by-hand rows, SmartRecruiters pages on the
                 homelab (leave_for_laptop, end_main)
  test_accounts  accounts.py: sites, Bitwarden export / import of your own logins
  test_mail      mail.py: Gmail's format, which mail counts, the `email` command
  test_alerts    alerts.py: which mail is an alert, reading LinkedIn's (its real layout) and Handshake's (job cards,
                 tracked links; forwarded, Safe Links, classes dropped) jobs, the companies' job lists and the matching
                 posting (titles and places as job sites write them), the lists first, Gmail -> listings (no login,
                 another inbox), the alerts in intern.py (merge, dedupe: an unreadable alert job never hides a list's,
                 unread at once, the season flag, refresh), postings' LinkedIn / Handshake block
  test_workday   workday.py: Candidate Home's address, statuses, where a password may go, row matching (no browser)
  test_remote    remote.py: queue (SmartRecruiters rows: laptop_site), claims, nuworks_turn, assist.run's claim step, run_locked's
                 ends (laptop.json); gui.row_view's laptop chip; Today's internship items (gui.intern_todo, gui.focus); the
                 homelab read, /api/assistants, sessions_ended, closing_hide
  test_batch     batch.py and gui.batch_tick / batch_begin / batch_end (starts stood in for), gui.queue_info read again
                 when a session takes or lets go of a slot
  test_review    review.py and the homelab app's handler rules, sessions' backend
  test_screen    screen.py commands, address rules; one real start / stop where Xvfb etc. are installed
  test_share     answer banks, settings, logins both machines share (sync.share)
  test_link      the laptop's link to the homelab's page (pairing, /api/homelab/ routes, an Apply run there)
  test_glasses   the glasses routes on the demo homelab: auth (Bearer only, kinds, Host, CORS, limits), every screen within
                 the glasses' limits (bytes) in both text modes (plain ASCII before protocol 3; the font's symbols, icons
                 and rules from 3), Review approve / undo, sessions (the hold, stale ids, End, drop), an Apply run's
                 question, Stop / Force stop, the try limit; voice: who is offered it, the clip route's checks, the
                 answer screen, Send only on its own session; Start an assistant (the queue, refusals, what it lists:
                 no laptop rows, no co-ops while they are off; its taps in process); Review's filters (the screen, a
                 tap, the cards and Home's count after it; in process: the counts, a kind in place of another, each
                 glasses its own, refusals); the font's widths are layout.ts's; the widget (its token, its text in the
                 font, each line within its box, the layout's boxes inside Even's margins; no co-op limits while co-op
                 updates are off) and notifications (the recipient id, one at a time); Tailscale HTTPS (the 127.0.0.1
                 listener, the Host)
  test_voice     voice.py: the pinned package, clip checks, rate_of, the worker process (kept, restarted when it errs,
                 crashes or hangs, idle stop, no words in its log; faster-whisper itself is not needed)
  test_glasses_js    the glasses app's typecheck and vitest (glasses/tests: gestures, layout and pages (bytes, widths, the
                 boxes), the app's state machine (icons, the bottom line, a filter's reload), the widget's token); the widget in a build (and Even's packer, where installed); skipped without
                 glasses/node_modules (CI installs them)
  test_glasses_ui    the built glasses app in headless Firefox (fake glasses) against the demo homelab: pair, approve and
                 undo a card, a filter set and cleared, a Submit read and held, the icons and bottom line, the phone's
                 buttons, a voice answer held and sent (the demo's)
  test_homelab_app   the page as the homelab serves it (demo --remote)       test_homelab_settings   its Settings keys
  test_gui       the GUI server's security and flows (demo); tests/screens.py (not a test) opens every screen for test_gui,
                 test_homelab_app and test_link
  test_view      `--view`: read-only            test_window   packaged-app plumbing (self_cmd, window choice, clean env)
  Packaged app: packaging/smoke.py (release.yml).
