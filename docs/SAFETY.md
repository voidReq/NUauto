SAFETY: every guardrail, where the code enforces it, which test covers it
(Keep this current when you change a rule. Rules in prose: CLAUDE.md, docs/ASSIST.md (the company-site agent). Tests: `nuauto test`, tests/.)
Format: rule | enforced in (src/nuauto/) | test. "no test" = nothing in tests/ exercises it.
Paths below are in src/nuauto/ unless a folder is given.

BATCH CLAUDE (daily.run_claude: triage, score, category for NUworks and internships)
- Runs in work/, reads and edits only there (Read(./**), Edit(./**); never a bare Write, which allows every path);
  no shell, web or MCP tools; -p refuses anything else. The batches hold web text (postings, the internship lists) | daily.run_claude |
  test_daily (the command); by hand: writes in work/ work, /tmp and /etc are refused
- Internship imports keep the good rows (a mis-copied id or a failed batch is retried next run; nothing usable stops
  the step) | jobs.read_outputs(lenient), intern.take | test_intern

APPLYING (apply.py, sheet.py)
- Only Approved rows are acted on (the exceptions are listed under THE COMPANY-SITE AGENT and SHEET WRITES) | apply.pick_row, sheet.approved; set_status refuses a row that is not Approved | test_sheet (approved filter, refusals)
- Weekly cap (fixed weeks from local_config week_start, else the last 7 days) | sheet.max_per_week() (default MAX_PER_WEEK = 11; local_config "max_per_week" 1-30, anything else = 11; Settings in the GUI), sheet.week_window, sheet.check_limits; apply.run_rows checks before every row, gui.apply_list turns Start off, assist.run checks once at start (NUworks rows), remote.plan holds the queue's NUworks rows back | test_sheet (7-day edge, limit refuses, the setting's bounds), test_gui (settings refuse bad values), test_demo (a run refuses up front), test_remote (plan)
- Total cap | sheet.MAX_TOTAL = 99, same check_limits: the sent rows (Applied, Interview, Interview 2, Accepted, Rejected) NUworks has
  (2026-10-16: a row NUworks says it has no application for doesn't count, only while the row is as it was when asked:
  sheet.not_on_nuworks, fingerprint; never asked = counts; jobs.check_applications asks NUworks about every sent row at each
  update, daily.applications lists Rejected rows NUworks still has: sheet.rejected_not_withdrawn) | test_sheet (the counts, the
  refusal, the NUworks answers)
- Weekly count: every sent row dated this week, Interview / Interview 2 / Accepted / Rejected too (they went out) | sheet.applied_dates, SENT | test_sheet
- Applied row with no/odd date is an error, never guessed | sheet.applied_dates | test_sheet
- Re-apply with the new resume (2026-10-28, my call: re-applies don't count): an Applied NUworks row I mark (More >
  Re-apply, `nuauto sheet reapply`) goes back to Approved with REAPPLY_MARK in Notes and its first Date kept; while being re-applied (Approved, or Needs Human
  on the way) it counts toward both limits exactly as before (sheet.reapplying, counted), Apply sends it even past a limit
  (only those rows: apply.run_rows, gui.apply_list "limited", gui.action refuses a per-row Apply of any other; assist.run
  skips its check for one). Withdraw (my request): in a real run only (never a dry run), Apply finds the row's job on My Job
  Applications (exactly one item, one Withdraw id, else skipped), clicks its Withdraw, accepts only NUworks' own question
  (apply.WITHDRAW_CONFIRM), screenshots before / after, then sends it only once NUworks no longer has the application
  (apply.still_applied; else skipped, row unchanged; a run stopped in between finds it withdrawn and goes on). Only where
  nothing has started (my call, 2026-10-28): NUworks' job record, read live right before the withdraw, must say open (not
  expired, deadline / posting end not passed), Hiring Status Available and the interviewing flag off (apply.keep_first;
  NUworks shows students nothing about their own application, e.g. viewed / downloaded), else the row goes back to Applied
  with a note (keep_first_application); for these rows the live record, not the saved deadline, decides (postings get
  extended); marking refuses a job the last check saw closed / interviewing / not Available (sheet.reapply_refused); it ends Applied with the first date (resolve_submit, mark_applied_by_hand); the twice-daily update
  never marks it Applied while NUworks still has it (daily.record_hand_applications); never moved or removed
  (manage.movable) | test_sheet (counts, dates, refusals), test_apply (past the limit; withdraw: this job only, another
  question, listed twice; keep_first: every stop, before any withdraw, back to Applied, a dry run changes nothing),
  test_gui (mark, undo)
- One application at a time, 10-20 s apart; rows queued from the GUI go through the same loop and limit checks; one NUworks browser per machine, and no Apply run beside an assistant working a NUworks row | apply.run_rows loop, time.sleep(random.uniform(*apply.BETWEEN)), browser.lock_profile, assist.nuworks_session, assist.run | test_apply (the queue, BETWEEN), test_browser (profile lock)
- One machine submits on NUworks at a time (with NUauto's page on the homelab, both can run Apply; each counts the
  weekly cap before each submit): the homelab's runs take the turn there (it lasts while that process lives), the
  laptop's ask for it over ssh (it lasts until given back, at most 3 h); refused = not started ("Not now: ..."). The
  homelab unreachable: the laptop goes ahead and says so | remote.nuworks_turn, take_turn, give_turn; apply.main;
  assist.main (nuworks), assist.run_locked | test_remote
- apply submits only with you there: a real terminal, or the GUI (`--ui json` only as a child of the running GUI, its
  pid in local/gui.lock; on the homelab the nuauto-web process, started by a paired device's tap, its browser on a screen
  you watch: gui.run_screen); never from a Claude Code shell (CLAUDECODE), except as the GUI's child (2026-10-16: an agent
  may open the GUI's window for you; you click Start); the same for `assist nuworks <row>`; assist.run needs a terminal |
  apply.refuse_unattended (isatty / answers.json_ui_allowed / CLAUDECODE), apply.main, assist.main |
  test_demo (CLAUDECODE and --ui json refusals), test_answers (json_ui_allowed)
- Row can never be sent twice | sheet.mark_submit_started (row becomes Needs Human BEFORE the Submit click); sheet.resolve_submit only accepts a marked row | test_sheet (submit-safety checks)
- Screenshot before Submit, and after | browser.RunLog.screenshot ("filled_popup", "after_submit") in apply.fill_popup / submit_flow | test_demo (the files exist)
- Every action logged per application under logs/ | browser.RunLog | no test
- After-submit confirmation checked | apply.submit_flow waits for "Your application has been submitted"; no text = asks you (y/n/u; anything else = u, the row stays Needs Human) | test_demo / test_gui (the confirmed path on the fake pages); the unconfirmed path: no test
- Popup links off-site, "How to Apply", missing Cover Letter/Transcript = stop as Needs Human | apply.check_popup | test_apply
- Unexpected error never carries on to the next job | apply.apply_one (outcome "stop") | no test
- Ctrl+C (or the GUI's Stop: SIGINT to the run) stops cleanly; row stays Approved, or Needs Human if Submit was already clicked. The GUI going away (the run's stdin closes) stops it the same way | apply.apply_one (KeyboardInterrupt branch), answers.JsonIO, gui.Task.stop | test_demo (stop mid-question, GUI gone), test_answers (exactly one interrupt)
- Deadline passed = Needs Human, not attempted | apply.run_rows | no test
- Dry run (fill, screenshot, stop) exists only as hidden --dry-run; it never reaches submit_flow | apply.main, apply_one | no test

FORM FILLING (apply.py, answers.py)
- Exact match only: lowercase + trim, no fuzzy | answers.norm, answers.find | test_answers
- No match: stop and ask, save the answer, reuse it; alias option | answers.resolve_answer | test_answers
- always_ask entries never auto-filled, never saved | answers.resolve_answer | test_answers
- Dropdowns: only an option whose text exactly equals the saved answer, else ask | answers.resolve_answer, apply.fill_extra_fields (select_option by label) | test_answers
- Value read back after filling must equal what was typed | apply.fill_extra_fields | test_answers (real local form)
- Free text (textarea), unlabeled fields, unseen field types (radios, tick boxes, files: only text-like inputs and dropdowns are filled, apply.TEXT_TYPES) stop; a field NUworks pre-filled is left alone | apply.fill_extra_fields (NeedsHuman) | test_answers
- No terminal = no asking: unknown field stops the run | answers.NoTerminalIO | test_answers (unknown question, nobody to ask)
- GUI answers get the same checks as typed ones: an option must be one of the form's choices, an alias index must exist, blank = stop, always-ask never saved | answers.JsonIO, resolve_answer | test_answers (JsonIO section)
- Resume: only the exact resume_label from profile.json; missing label stops | apply.check_popup, apply.load_resume_label, shown_resume re-checked right before Submit | test_apply (missing option, no dropdown)
- Never uploads in apply.py (no file-input call exists in it) | absence in apply.py | no test

BROWSER (browser.py, config.py)
- Domain lock: only config.ALLOWED_HOSTS (northeastern-csm.symplicity.com), https only; navigations elsewhere aborted. On in every NUworks browser run (apply, the NUworks side, the update, the checks, the wizard's reads, inspect); `nuauto login` has none: you log in by hand | browser.host_allowed, browser.install_domain_lock | test_browser
- Backslash URL tricks refused | browser.host_allowed | test_browser
- Embedded frames from other hosts are blocked without leaving the page | browser.install_domain_lock | test_browser
- SSO hosts (config.SSO_HOSTS) allowed only inside the one-click re-login, then cleared (also on error / Ctrl+C) | browser.sso_hosts_allowed, browser.relogin | test_browser
- Never types credentials: re-login is one click; a password field means stop and ask for `nuauto login` | browser.relogin | test_demo (a password page fails the NUworks check; the one click renews)
- Page-load timeout gets one retry, then gives up | browser.goto | test_browser
- Cookie file mode 600, profile dir mode 700 | browser.save_cookies, browser.launch; health.files / fix_permissions check local/ and the secret files | test_health (the check)
- Refuses to open a URL off the allowed host | browser.cmd_open, inspect_form.main | no test
- Only one process on browser_profile/ (apply, the update, login, the GUI's NUworks check) | browser.lock_profile (flock on local/browser_profile.lock, from launch to close; a failed launch releases it); the GUI's background check gives way to your runs | test_browser (profile lock)

COMPANY-SITE AGENT (assist.py, prompts/ASSIST_PROMPT.md)
- Needs you: Claude Code's Stop / Notification / UserPromptSubmit hooks only write the run's attention.json and show a notification (on the homelab a Discord message with the tmux command and the view's link, never its password); they never answer, block or change a turn (no output, always exit 0), and the agent can't run them | assist.attention_main | test_assist
- Side by side: at most assist.slots() (3) sessions; one per row and one per job site at a time (locks held by the
  launcher for the whole run, freed if it dies); each slot its own browser profile | assist.take_slot, take_site,
  run (row lock), slot_profile | test_assist (slots, sites, a slot held by another process), test_gui (the rows say so)
- No answer lost between sessions: every answer-bank command and the Answers screen's save hold local/answers.lock
  (the screen's version check and save are one step) | assist.bank, gui.answers_put | test_assist (8 writers at once;
  without the lock they lose answers)
- Submit-type click asks the user in the terminal first | assist.decide (SUBMIT_RE on the element name) -> hook "ask" | test_assist
- Except a sign-in or create-account page's own "Submit" / "Confirm": the latest snapshot has a password box and only
  account boxes (email, user name, password; tick boxes and bot traps aside): no application can go out there. Any
  other box on the page (a question), or another name ("Apply", "Submit Application"), still asks | assist.sign_in_page |
  test_assist (Workday's real sign-in markup)
- Never types into a bot trap ("for robots only", "leave blank": filling it marks you as a bot) | assist.decide | test_assist
- Never touches a captcha: any click, typing, hover, option or key on a captcha element, or on anything inside a captcha's
  frame or box, is refused; the user solves it (on the homelab, in the browser view) | assist.CAPTCHA, parse_refs,
  captcha_target, decide | test_assist
- (homelab, 2026-12-16) SmartRecruiters jobs are the laptop's (captchas on every application): a row whose link is there
  never starts on the homelab, not even with Start now; a session whose browser reaches such a page is stopped by the
  guard (continue: false) and ended (/exit, as the End menu types it), the row marked "do it on the laptop", nothing
  submitted; never after a Submit approved in that run; the agent can't run the ending command | assist.LAPTOP_SITES,
  laptop_site, leave_for_laptop, end_later / end_main, check_bash; remote.plan (laptop_site_why) | test_assist,
  test_remote, test_review
- Your own login on another address (a company's sign-in elsewhere) only after you confirm the link for that page's
  site; only one of your own logins that shares a company word with it; before that neither a sign-in nor a new account
  there | accounts.candidates_for, link, find, password_for; assist.decide (link-login -> ask), link_login_cmd |
  test_accounts
- Enter key and type(submit=true) ask first | assist.decide (ENTER_KEYS, browser_type) | test_assist
- Except on a sign-in page (assist.sign_in_page) or the job's own posting before anything is filled in (assist.posting_page:
  the row's link, a language part like /en-US/ aside, no form boxes but a job search box): there Enter, and the posting's own
  "Apply" / "Apply now", don't ask (they open the application). The catch, accepted 2026-10-10: a site with one-click apply
  from a saved profile could submit there | assist.posting_page, same_posting | test_assist (Workday's real posting markup)
- On a Workday site, Enter in a box doesn't ask: the box has the focus in the latest snapshot ([active]), or it is the
  box typed into with submit=true. Workday's pages aren't HTML forms (no submit on Enter) and its final Submit is a
  button on a review page with no boxes; Enter with the focus on a button, or on any other site, asks | assist.workday,
  decide (browser_press_key, browser_type) | test_assist
- A button or link with no name but its text (`button [ref=e9]: Submit`, as Workday writes some) is checked by that text | assist.parse_refs | test_assist
- Element names come only from the latest full snapshot; page-changing actions clear refs; unknown ref = deny | assist.update_after, assist.parse_refs, decide (browser_click) | test_assist
- Unnamed fields take the label text above them, from the page | assist.parse_refs | test_assist
- An element whose name has ": " in it (Playwright single-quotes its line: - 'option "A: B" [ref=e9]') is read like any other; it was skipped, so it could never be clicked (2026-12-21) | assist.unquote, parse_refs | test_assist
- Password fields: only {{NEW_PASSWORD}} / {{PASSWORD}}, alone, into a field the latest snapshot names a password (never
  the agent's description), not with submit=true, never on an identity provider or Northeastern (accounts.never); the
  guard types the site's own password (updatedInput, "allow") and the agent never sees it | assist.password_check,
  decide, fill, hook | test_assist
- One random password per site (Workday tenant, iCIMS site...), made by NUauto, kept in local/accounts.json (600, under a
  lock; with remote_assist merged with the homelab's copy as JSON over ssh, never printed); {{PASSWORD}} where NUauto has no login = deny | accounts.password_for, make_password | test_assist
- The browser tool's reply ("Ran Playwright code" echoes typed text) is cleaned of those passwords before the agent sees
  it (updatedToolOutput), and in logs/<run>/last_response.json; actions.log records the placeholder | assist.redact, hook
  (post) | test_assist (the hook's output and the files); a real session: see GAPS
- Bitwarden export: mode 600, logins matched on their own host only; your own logins imported only where their address has the text you gave, never exported back | accounts.export, bitwarden, bitwarden_logins | test_accounts, test_assist
- No page scripts; only tools in assist.TOOLS | assist.decide | test_assist
- Navigation only to http(s) | assist.decide | test_assist
- Uploads: only the run's copy of the resume and the transcript (logs/<run>/browser/upload/, resolved path), and this
  application's cover letter once the user approved it (confirm "cover letter" makes it there; the session's end removes
  it and its text; never in the answer bank) | assist.decide (browser_file_upload), draft_letter, make_letter,
  after_session | test_assist
- By-hand NUworks rows (2026-10-16): only a Needs Human row stopped on NUworks, its own job page, no unresolved Submit,
  not past its deadline; one application at a time on NUworks: NUworks' site lock, the NUworks turn, not beside an
  Apply run (and Apply / the NUworks side refuse while one runs); never started by the homelab's queue by itself; its browser
  starts signed in with NUauto's NUworks cookies only (those two hosts, expired ones left out). The agent's browser is not
  domain-locked: "its own job page only" is the prompt's rule (GAPS) |
  assist.by_hand_target, run, nuworks_session, nuworks_cookies; apply.main; remote.plan (HAND_WHY) | test_assist, test_remote, test_gui
- Bash: only the answer-bank command (answer|guess|guesses|save|once|confirm|alias|blank|letter|email|wait|link-login), no shell operators | assist.check_bash | test_assist
- Read/Glob/Grep only inside the resume and local_config.json assist_read_paths / assist_writeups; symlinks resolved | assist.check_read, assist.under | test_assist
- Never read inside them: NUauto's local/ folders (this one and any checkout's, found at start), .ssh/.gnupg/.git/...,
  key / token / cookie / password / .env files; Grep may not search a folder holding a local/ | assist.secret_path,
  protected_dirs, check_read | test_assist
- WebSearch / WebFetch allowed (read-only lookups), logged | assist.decide (WEB_TOOLS) | test_assist
- A guard that crashes, fails or times out blocks the action: hook_main exits 2, the hooks' "onFailure": "block" (Claude Code
  2.1.295+); 60 s, on the homelab the Submit guard waits up to assist.WAIT + 60 for your answer | assist.hook_main,
  assist.session | test_assist (the settings it writes); the crash itself: no test
- The session's tools are Bash (answer-bank command only), Read, Glob, Grep, WebSearch, WebFetch and the browser: no Write or Edit,
  Claude Code's regular permission mode, never your auto mode | assist.session (--tools, --permission-mode) | test_assist
- Saved/once answers: one line, max 300 chars, must equal an option; already-saved answers are not overwritten; always_ask ones and a date within a week of today (a signature date) are never saved | assist.valid_answer, assist.todays_date, assist.bank | test_assist
- Long answers (2026-11-06): a 50+ word value the agent typed is kept in full at the session's end (local/long_answers.json, 600), never a cover letter or a saved answer; never filled in by code: the agent's `past` shows the closest ones as material, its draft still an essay guess I approve | assist.record_typed, assist.keep_long_answers, answers.keep_long / past | test_assist, test_answers
- Other jobs tab runs use answers_other.json first, then answers.json minus its NUworks-only entries; everything they save goes to answers_other.json | assist.Bank, answers.nuworks_only | test_assist (Bank), test_gui (the flag)
- Unknown label: the agent gets the saved answers to infer from (not always_ask, not leave-blank), then aliases the label; anything else it guesses (below) | assist.lookup, assist.saved_answers | test_assist (what is handed out); the inference itself is prompt-only
- Email codes and links (2026-10-11): Gmail's read-only login of its own; only mail of the last 15 minutes, not sent by you,
  that names the site the browser is on (company name, or a link to that host); hands the agent one code or one link to that
  same site, never a message; refused for identity providers and Northeastern (accounts.never); an email once per run; the
  log names the sender, never the code; the login must be accounts_email's inbox (checked at login and before each lookup) |
  mail.pick, find_code, find_link, about_site, lookup, check_account; assist.email_cmd | test_mail
- Guesses (2026-10-11): recorded with a reason, one line, an option when there are options; never over a saved answer (but with --instructed over one that goes against my standing instructions, 2026-12-27), one given this run, or a leave-blank one; settled only by the user's answer at the end (save / once / confirm / blank / alias); an essay is confirmed, never saved | assist.record_guess, settle, guess_list | test_assist
- Every Submit-type question (click, Enter, type submit) lists the open guesses, the answers the user changed, how many were confirmed, and values typed with no saved answer or guess behind them (the guard's own record of type / fill_form / select_option) | assist.submit_ask, review_lines, unexplained, record_typed | test_assist; that the agent records every guess is prompt-only: the typed-values list is the check
- Rows the agent may take: Needs Human + "External application" (never NUworks, even with --url: check_link), Approved Other jobs rows, the by-hand rows above, and Applied rows still owing their company site (the posting's own link, never a guess; y only clears the mark, nothing sent on NUworks again; never started by the queue) | assist.assist_target, other_target, by_hand_target, site_target, check_link; jobs.site_link; remote.plan (SITE_WHY) | test_assist, test_jobs, test_remote
- Sheet touched only by the launcher, after you answer y; agent has no sheet access | assist.run (mark_applied_by_hand), tools limited to the list above | test_assist (target rules only; the y/n flow is not tested)
- NUworks side after a company-site submit reuses apply code, outcome appended to Notes | apply.submit_nuworks_side, sheet.append_note | no test (the
  NUworks browser busy with another run: "NOT submitted" in Notes, nothing opened, retry allowed: test_apply)
- NUworks side never sent twice: apply.NUWORKS_CLICK_MARK goes in Notes before the click; a retry refuses once it (or "submitted") is there | assist.nuworks_side_blocked | test_assist
- Every guard decision logged | assist.hook -> actions.log | no test
- Playwright MCP pinned to one version (guard tested against its tool inputs) | assist.MCP_PACKAGE | no test

THE HOMELAB (remote.py, review.py, link.py, screen.py, deploy.py, sync.py; gui.py in REMOTE mode)
- Assistant on the homelab (remote_assist only): the browser view listens on web_listen_host (the Tailscale IP; never every
  address), the shared screen itself on 127.0.0.1 only, behind a password made per run and shown only in the session's
  terminal; the agent reads only the writeups copy and the resume | screen.listen_host, commands; config (IS_SERVER
  read paths); assist.run, assist.main | test_screen, test_assist
- (2026-11-12, my call: "so we don't have jobs going to still owed") The NUworks side of a company-site application done
  there goes by itself after my Yes (the row was Approved and I approved its company-site Submit): the tested NUworks
  code (apply.submit_nuworks_side: Apply's checks, screenshot before Submit, confirmation after, the click mark first),
  no window, nobody to ask (a question stops it before Submit: Still owed); one NUworks run at a time (not beside a
  by-hand session, the NUworks browser in use, or the laptop's NUworks turn: it stays queued, the timer retries, one
  per run); only a row still Applied, same link, whose latest NUworks-side note is "queued"; never from an agent's
  shell (CLAUDECODE); a row queued over an hour shows in Still owed again | assist.nuworks_side_now, nuworks_side_due,
  nuworks_side_state, queued_stuck; remote.auto | test_remote, test_assist
- The End menu's answer (End: it went through / not submitted) is written before /exit and removed if /exit can't be
  typed; the launcher reads only "y" / "n" from it, given within assist.END_FRESH of the session's end (a stale one, an
  /exit that didn't take, is ignored), else it asks as before | review.end_with, assist.end_answer |
  test_review, test_remote, test_assist
- A Submit-type action there is approved only on NUauto's page (Assistants screen), by a paired device: the guard writes the
  question (what, page, review_lines, a screenshot) and waits up to assist.WAIT for an answer with that question's id; no
  answer or an error = blocked. A later Approve is a pass for exactly that action on that page with the same typed values
  (typed_print), once, for assist.GRANT_TTL, only for a question the guard asked this run; typing or another page withdraws
  it; an Approve after something was typed meanwhile is refused; a question whose hook died becomes a pass, never a lost
  answer. The browser tool writes only in the run's browser/ folder | assist.pre_hook, open_approval, remote_decision,
  take_grant, withdraw, session; review.answer_approval, hook_alive | test_assist, test_review
- All OK, submit as the go-ahead for the Submit (2026-12-18, my request: "make it automatically make those one thing"):
  your tap (the page, or a hold on the glasses) writes a pass (all_ok.json, mode 600) with the page it is on and what is
  typed in it (typed_print); the guard lets one Submit button click through with it, for assist.ALL_OK_TTL (15 min),
  only on that page, nothing typed since, every guess answered, and values typed with no answer behind them only when the
  screen you tapped on listed them (2026-12-27: all_ok_shows; the tap sends that list's fingerprint back); a key or Enter,
  anything else, or a second click: used up, and the guard asks as before (the question says why). Typing or another
  page withdraws it. The agent can't write it (no Write tool; Bash only the answer bank) | assist.all_ok_shows, arm_all_ok,
  take_all_ok, pre_hook, withdraw; review.act (all_ok) | test_assist, test_review
- The end after a Submit (2026-12-18, my request: "have agents end sessions automatically if it goes through"): only
  the agent's `submitted "<words>"`, and only when a Submit you approved has run in this run (its PostToolUse after the
  guard let it, or after your yes in the laptop's terminal), a snapshot was taken after it, the words are on that page,
  were not on the page before the Submit, and say it went through (not an error); then it is End: it went through
  (END_FILE, auto, by the assistant): the agent is stopped (continue: false) and the session ended (homelab: /exit in
  tmux; laptop: SIGTERM to the launcher's own Claude Code, only while that pid is still Claude Code). Anything less: the
  session stays, you end it as before. On the laptop the launcher reads only such an auto answer | assist.submit_may_run,
  submit_ran, keep_page, report_submitted, end_after_report, auto_end, end_main, stop_claude, start_claude, run_locked |
  test_assist, test_remote
- The end when the posting has closed (2026-12-27, my request): only the agent's `closed "<words>"`, and only when the words
  are on its latest page and say this job is closed (a missing page: only on the row's own link), the page has no working
  Apply button, no Submit you approved ran in this run, and it is not a Still owed row. The launcher then marks the row
  Failed (Approved / Needs Human rows only, as any drop), the site's words in its Notes; nothing is sent anywhere. Anything
  less: the session stays | assist.report_closed, says_closed, apply_button, auto_drop, drop_closed, sheet.drop |
  test_assist, test_remote, test_sheet
- NUauto's page on the homelab (gui.serve_remote inside nuauto-web; "remote_app" or "remote_assist"): web_listen_host only
  (the Tailscale IP, port 8766, not the tunnel's; refused when unset or every address), paired devices only (one-time
  pairing link, 10 min; a random key in an HttpOnly SameSite=Strict cookie, only its hash kept), its own Host, every POST
  X-NUauto: 1 + JSON + a matching Origin; the page's code is public (a Discord tap arrives without the cookie), every /api
  needs a device; run folders under logs/ only; site passwords taken out of the terminal it shows; what needs the laptop is
  refused with the reason (logins, terminal windows, its files, Bitwarden, setup's file steps, Quit); a device can't unpair
  itself; the agent never opens the user's own network there | gui.Handler (REMOTE), serve_remote, LAPTOP_ONLY,
  REMOTE_SETUP, REMOTE_SETTINGS_OFF, REMOTE_POSTS_OFF; review.pair, device, session, terminal; assist.own_network |
  test_review, test_homelab_app, test_assist
- The laptop app's link to that page (link.py): one of the page's paired devices, so the page's rules apply to everything it
  asks. Paired only when you press Link (a one-time code fetched over ssh, used at once); the key in local/homelab_link.json
  (600), never sent to the laptop's page, synced or logged; only the laptop's server talks to the homelab's page (the
  laptop's page only through /api/homelab/..., behind its own cookie and checks); answers pass through as images or plain
  text only; unpaired there = forgotten here; never on the homelab itself, in view mode or plain demo mode | link.pair, call,
  forget; gui.homelab, Handler._homelab_get, link_state | test_link
- A restart of nuauto-web never cuts off a NUworks run its page started: the deploy waits while one runs (or an update)
  | deploy.Deploy.update_running | test_deploy (the waiting; not the process pattern)
- A broken commit never reaches the homelab's live files: unpacked aside, its modules imported first; a web restart that fails puts every file and unit back | deploy.Deploy.run, check_imports | test_deploy
- The homelab's queue starts only approved rows (Other jobs Approved, Needs Human stopped at a company site), only with
  remote_assist and remote_auto (per tab: remote.auto_tabs), in remote_hours, into free slots, one per job site, NUworks rows
  under the weekly cap, each row once by itself (a session that ended without Applied waits for you: no repeat, so no second
  submit); never a row or site the laptop claimed; the laptop's sessions ask the homelab first | remote.plan, candidates,
  auto, claim, claimed, claim_on_homelab; assist.run | test_remote
- The answer banks, settings, the NUworks resume label and ratings (and, with remote_assist, the job-site logins) are shared
  with the homelab: merged under each file's lock (per question, setting, job), a login never dropped, nothing deleted by a
  missing copy, the laptop's tool paths always the laptop's, sent as JSON over ssh and never printed; the writeups copy
  holds only files the agent may read | sync.share, merge_bank, merge_dict, merge_into_file, merge_accounts, notes_files;
  config.settings_lock, jobs.ratings_locked | test_share

THE GLASSES (glasses.py, glasses/ (the Even Hub app); gui.py's /api/glasses/* in REMOTE mode; docs/GLASSES.md)
- A glasses device is a paired device of its own kind: an 8-character one-time code (10 minutes, once) from `nuauto
  glasses pair`; CODE_TRIES wrong codes within CODE_WINDOW cancel every open glasses code; a glasses code is never taken
  by /pair, a page's code never by /api/glasses/pair; only the key's hash is kept | review.make_code, drop_codes,
  pair(kind), device(kind); glasses.pair | test_glasses
- Its key (Authorization: Bearer) works only on /api/glasses/* and only for a glasses device; a cookie counts for nothing
  there, and a glasses key is refused on every other /api | gui.Handler._glasses_authed, _glasses_get, _glasses_post |
  test_glasses
- Those routes exist only on the homelab's page (and the demo homelab); its Host check holds; a POST needs X-NUauto: 1
  and JSON, and its body is capped (4000 bytes to pair, GLASSES_MAX_BODY otherwise); the Origin check is skipped there
  only (the app's page lives at Even's origin), and CORS answers for those routes only, echoing the Origin, never with
  credentials; each device's first Origin is logged once | gui.Handler.do_OPTIONS, _send, _glasses_post;
  glasses.note_origin | test_glasses
- A glasses key does only what its screens offer, through the page's own functions (gui.review, decide, undo,
  assistant_post, answer, stop): never Start a run (SAFETY RULES 7), never settings, answers, pairing or typed text
  (Review's filters only narrow what those glasses' cards show: kept in memory, never in a setting) | glasses.act,
  session_act, filter_act | test_glasses
- Approving a Submit from the glasses: the guard's own question shown whole (longer than TEXT_LONG: not offered, and the
  homelab refuses the approve), read to its last screen when it has more than one, then a hold of HOLD_MS that approves
  only on the let-go after it armed (an early let-go, another touch, or no let-go within HOLD_GIVE_UP_MS approves
  nothing); sent with held: true and the question's id, then through the page's own checks (a stale id or an ended
  session is refused) and the guard's own rules | glasses.submit, submit_text, session_act; glasses/src/app.ts startHold,
  holdGesture, turn, isRead | test_glasses, glasses/tests/app.test.ts, test_glasses_ui
- An Apply run's question answered from the glasses: only one of the question's own choices (placeholders like
  "Select" dropped), only while that question is still open; Skip = the run's own skip (Needs Human); Stop = Ctrl+C;
  Force stop as the page's | glasses.run_choices, run_reply, act (run_answer, run_stop) | test_glasses
- A tap acts on the line the glasses name (by its place, the only thing they send); a tap within LIST_SETTLE_MS of a read
  that redrew the list is refused; every action with a consequence asks Yes / No first, "No, go back" first |
  glasses/src/app.ts pick, choose | glasses/tests/app.test.ts
- An action is sent once and never retried by the app: after a timeout it reads the screen again to show what happened
  | glasses/src/app.ts send, actFailed | glasses/tests/app.test.ts
- Start an assistant from the glasses: only a queue row Start now would take, after a Yes, through the page's own Start
  now (a free slot, its job site free, the caps, its records, the laptop mark); never an Apply run | glasses.start_row,
  start_act; gui.remote_assist_start; review.start_now | test_glasses
- The Dashboard widget's token reads the widget's text and nothing else: one per glasses device, made from its key's
  hash with the homelab's secret (never the key; the key is no token), void once the device is unpaired; only
  /api/glasses/widget takes it; a bad token gets "Not linked" and nothing more | review.widget_token, widget_device;
  glasses.widget; gui.Handler._glasses_post | test_glasses
- Notifications: only for Even's recipient id that a widget request brought with a good token (kept with the device,
  dropped with it); only what waits on you (the company and what it wants), nothing to act on | review.note_recipient,
  recipient_device; glasses.notify, events | test_glasses
- Tailscale HTTPS: the glasses' routes (only) also take the homelab's own Tailscale name as Host (port 443 or none);
  `tailscale serve` reaches nuauto-web on 127.0.0.1, where nothing but the glasses' routes answers | glasses.host_ok,
  https_host; gui.Handler._host_ok, TailscaleHandler, serve_tailscale_https | test_glasses
- Voice answers (docs/GLASSES.md, VOICE) go only into an assistant session waiting for your answer or working, as the
  page's Reply (review.act "reply"): never into an Apply run's questions or the answer bank, never while a Submit or its
  terminal asks | glasses.TALK_STATES, session, session_act (op reply) | test_glasses
- All OK, submit (the page's button, the glasses' action) types only the homelab's own words, "all ok, submit", and only
  while the session waits for your answer: never while it asks to Submit (typing would withdraw that question), while
  Claude Code's terminal asks, or while it works. Since 2026-12-18 it is also the go-ahead for its next Submit click
  (THE HOMELAB, All OK as the go-ahead), so on the glasses it is its own screen (its whole list) and a hold, never a tap,
  as Approve submit | review.ALL_OK, act (all_ok); glasses.session, all_ok, session_act (held) | test_review, test_glasses
- What is sent is only what you read first: the glasses send a clip id; the text is the homelab's own, kept in memory for
  that device and that session only, for CLIP_KEEP_S; a clip used on another session or device, or gone, sends nothing;
  only a tap on Send sends, never the hold or the let-go | glasses.keep_clip, _clip, reply, session_act | test_glasses,
  glasses/tests/app.test.ts
- /api/glasses/voice: the same key, Host and X-NUauto checks, raw PCM only (application/octet-stream), its body capped at
  VOICE_MAX_BODY (60 s); 0.4 to 60 s a clip | gui.Handler._glasses_post, glasses.voice_clip, voice.transcribe |
  test_glasses, test_voice
- The sound is never saved: transcribed in memory by a worker process of its own (nuauto-web never loads the model; a
  stuck or crashed worker is killed, the next clip starts a new one); logs/voice.log has sizes and times, never words |
  voice.Worker, voice.worker, voice.log | test_voice
- The glasses' microphone is on only while you talk: off at the let-go (or the tap), a cancel, Even's menu, the glasses
  away, the app hidden, 60 s, or no sound by 2x MIC_WAIT_MS; sound at any other time turns it off | glasses/src/app.ts
  startTalk, stopTalk, endTalk, dropTalk, audio | glasses/tests/app.test.ts
- Setup installs one pinned package (voice.PACKAGE, also pyproject's "voice" extra) from releases at least a week old, and
  the model only from its own command; the worker never downloads (local_files_only) | voice.installer, setup, fetch,
  worker | test_voice

MARK-DONE PAGE (web.py)
- Every link HMAC-SHA256 signed for one action + row + job | web._sig, web.link, web.Handler._params (hmac.compare_digest) | test_web
- Tampered row/job/action/signature, odd characters, unknown action: 404 | web.Handler._params | test_web
- GET shows a confirm page only; only POST changes the sheet | web.Handler.do_GET / do_POST | test_web
- Row must still hold the same job URL, else 409 and nothing changes | web.Handler._row | test_web
- Secret file created mode 600 | web._secret | test_web
- No access log (query strings hold signatures) | web.Handler.log_message | no test
- Listens only on web_listen_host (homelab Tailscale IP) | web.LISTEN | no test

THE WINDOW (gui.py, gui_static/)
- Only this machine, only you: 127.0.0.1, random port; a secret per start, swapped for an HttpOnly SameSite=Strict cookie; Host must name this server (DNS rebinding); every POST needs X-NUauto: 1, a JSON body and a matching Origin | gui.Handler (_host_ok, _authed, do_POST) | test_gui (security section)
- Only the page's own files run (CSP), no framing; static files by name only; /api/file serves only .png/.log/.txt under logs/ (real paths) | gui.Handler._send/_static, gui.log_file | test_gui (path tricks)
- Secrets never reach the page (token, cookies, webhook, client secret: "set / not set" only) | gui.settings_get, health checks | test_gui (token not in settings)
- From a Claude Code shell (CLAUDECODE) the real window opens its own window only: --no-open is refused and the ready line prints no secret; agents use --demo (fake) or --view (real data, read-only), and never click Start | gui.main, gui.printed_url | test_gui, test_view
- `--view` can't change or start anything: every POST but Quit refused, no Task, no lock, no sync, answers / logs hidden | gui.VIEW (Handler.do_POST, App.start, run_group) | test_view
- One window server at a time (a second start opens a window on the first, with a secret that can do nothing else) | gui.running_instance, /api/window | test_gui (second start)
- Runs you watch get a visible browser (AUTO_HEADLESS cleared for apply, logins, the NUworks side you start) | gui.VISIBLE | no test
  (the homelab's own NUworks side after an assistant's Yes runs with no window: nobody watches it; assist.nuworks_side_now)
- Answer-bank edits: refused while a run uses the NUworks bank, refused if a run saved an answer since you opened it, duplicate questions/aliases refused; a deleted question is recorded so the homelab's copy drops it too | gui.answers_put, answers.forget | test_gui, test_share
- Checks never open a login page or show a secret | sheet.open_worksheet(interactive=False), health.* | test_health (interactive False; webhook not shown)
- Demo mode never touches real files or the network: it needs its own NUAUTO_STATE_DIR, its browser has a proxy that does not exist and aborts every non-NUworks request, the sheet and claude are fakes | config.py (DEMO check), browser.launch, demo.serve_nuworks | test_demo (refuses without its own folder)

SHEET WRITES (sheet.py, manage.py)
- Every change to an existing row re-reads it first and refuses unless the row still holds the same job (and the status that change expects) | sheet._row_for, set_status, resolve_submit, approve_proposed, unapprove, drop, set_outcome, mark_*, append_note | test_sheet, test_jobs, test_demo
- Only approve_proposed turns a Proposed row into Approved (nothing else in the row changes); the GUI's Undo moves only a still-Approved row with the same job back to Proposed | sheet.approve_proposed, unapprove | test_jobs, test_demo, test_gui
- add_proposed never overwrites and skips links already there; by hand a NUworks-tab row takes a NUworks job link only, an Other jobs row an https link that is not NUworks, and only as Approved or Proposed | sheet.add_proposed, manage.check_url, manage.add | test_jobs, test_gui
- Rows are never deleted: remove clears the cells, so no row number shifts. Sent rows (Applied, Interview, Interview 2, Accepted, Rejected) are never removed and never leave the NUworks tab (they count toward the limits); a sent Other job may move there; a row whose Submit click is unresolved is never moved or removed | manage.movable, clear | test_gui (add, move, remove)
- Interview / Interview 2 / Accepted / Rejected only on a sent row, its date kept (it still counts that week); drop (Failed, "Dropped <date>: ...") only on an Approved or Needs Human row, never an unresolved Submit | sheet.set_outcome, drop | test_sheet
- The GUI refuses to move or remove rows during a run, and to drop a row an assistant works | gui.sheet_change, gui.mark | test_homelab_app, test_review (the assistant case)
- Sent rows are also written without being Approved, with no cap check (the application has already gone out): you marking one (GUI, Mark-done page), the assistant after your y, and the homelab's morning run for applications NUworks shows you made by hand (it can also add the row) | sheet.mark_applied_by_hand, daily.record_hand_applications, web.Handler.do_POST, gui.mark | test_sheet (refuses a sent row), test_web; the daily one: no test

WORKDAY STATUSES (workday.py, `nuauto workday`; 2026-10-28, my request: many companies only mark you Not Selected there)
- Read-only: fills only the sign-in form, clicks only Sign In and the Inactive tab, never Withdraw | workday.sign_in, check_site | no test (no browser in tests)
- A login's password is typed only on a Workday https page for which it is the login NUauto would pick (accounts.find: the same host, and company on myworkdaysite.com), never on accounts.NEVER; the main page can't leave Workday; one sign-in try per site; a fresh private browser per site, nothing kept | workday.may_sign_in, check_site (route lock) | test_workday (may_sign_in); the lock and one try: no test
- Passwords never printed or logged (only the site, what it read, screenshots of Candidate Home) | workday.main, check_site | no test
- No guessing: a status is tied to a sheet row only by the posting's requisition id or title words, or a login's only job and a site's only application, then to exactly one sent row (its link in Notes, else company + title); anything else is listed, not offered | workday.which_job, which_row, offers | test_workday
- The sheet changes only after your y per row (Rejected, via sheet.set_outcome); without a terminal it only lists | workday.main | test_workday (what is offered); the y/n: no test
- The daily run (`nuauto workday auto`, nuauto-workday.timer; my call 2026-10-28) marks by itself only a clear rejection ("Not Selected", "No longer under consideration"...: kind "rejected") tied to exactly one sent row; closed / unclear statuses and untied rejections are only told on Discord, each once (data/workday.json) | workday.main, unclear, tell | test_workday (unclear, tell); the filter in main: no test
- A sign-in's own terms box (the terms you accepted when you applied) is ticked, on that login's own site only, logged and screenshotted (my call 2026-10-28); nothing else is ticked | workday.sign_in | no test

POSTINGS (postings.py, intern.py)
- Posting reader (the internship pool, `nuauto intern fetch`): plain GETs without cookies or login, public addresses only (every address a name resolves to), also across redirects and in its hidden browser; one request a second per site; pages over 8 MB refused | postings.allowed_host, check_url, _SafeRedirect, Client, Browser | test_intern (a local server stands in; a private address is refused)
- The internship lists are read-only downloads of fixed addresses (only when changed); nothing in this pool applies to anything | intern.download, refresh | test_intern
- Never LinkedIn or Handshake (2026-12-16): the job alert emails' links are only shown to you; the posting reader refuses those hosts (and lnkd.in) in plain requests, redirects and the hidden browser, and the internship update never tries them (shown unread at once) | postings.NEVER_READ, never_read, check_url, Browser._route; intern.alert_only, fetch_todo | test_alerts
- Job alert emails (2026-12-16, my call): read with the read-only Gmail login, only the alert senders' mail (LinkedIn's jobalerts-noreply@ and jobs-listings@linkedin.com, Handshake's, or a forward of one: Gmail's own search), Handshake's other mail (sign-ins, messages) dropped; each job's title, company, place and link is kept, nothing else (Handshake's click-tracking links too: kept, shown, never opened); only the inbox the job-site accounts use (check_account); without a Gmail login nothing is read. The companies' job lists are read-only public data (a JSON POST only for the searches Workday and Workable take), through the posting reader's guards | alerts.QUERY, kind, jobs_in, update, find; mail.check_account; postings.Client.post_json | test_alerts

THE PACKAGED APP (packaging/, config.FROZEN)
- The same rules and code as a source install; your files never go in the bundle (app-data folder, mode 700 local/) | config.py (FROZEN paths) | packaging/smoke.py (demo end to end in the built app)
- Always local mode: no homelab sync from a packaged app | config.SERVER_HOSTNAME = "" when frozen | no test
- The assistant's hook / answer-bank command stays exactly two words (`<app> _assist`) and check_bash still refuses anything else | assist.answer_prefix, check_bash | test_window
- Programs it starts that are not its own children (system python3, browsers, a terminal) get none of its PyInstaller / AppImage / Python variables | window.system_env | test_window
- Closing NUauto's own window quits it; a run in progress stops the way Ctrl+C stops it | window.open_gtk / run_mac -> App.quit | packaging/smoke.py (process group gone after SIGTERM); the window close itself: no test
- The update check sends nothing about you (GET of the latest public release) | health.app_update | test_health (source install: no call)
- A hidden browser only in demo mode (NUAUTO_DEMO_HEADLESS or no screen); a real apply always opens a visible one | browser.launch (config.DEMO check), gui.VISIBLE | test_selftest / test_demo (no screen); the real side: no test

SETUP WIZARD (onboard.py)
- Only a Desktop-app Google client file is accepted; saved mode 600 | onboard.check_client, save_client | test_setup
- A sheet with other data is never written to (an empty one is set up; NUauto's own columns = fine) | onboard.open_and_prepare, setup_sheet.setup (HasData) | test_setup
- Discord webhook checked with a GET (posts nothing until you press Test), saved mode 600, never shown again | onboard.save_webhook | test_setup
- The NUworks reads (resume labels, terms) are read-only: hidden browser, domain lock on, nothing filled, never Submit (the resume read presses Cancel) | onboard.read_resume_labels, read_terms | test_setup (on the fake pages)
- Preferences are validated before they shape the pool or Claude's prompt (no "{{" in text, known categories, ranges) | onboard.check_prefs | test_setup
- Your resume and transcript: a PDF under 10 MB, the resume with text Claude can read, kept as local/ copies (600), pushed to the homelab at once | onboard.save_document, gui.files_post | test_gui (bad files refused)
- The homelab setup's ssh name and folder are checked before they reach ssh (no spaces or leading dash, a folder under the homelab's home, no ".."), and its probe only reads | onboard.homelab_probe, SSH_NAME | test_setup

GAPS (policy or prompt only, or weaker than the rules read)
- Assist: typed text is not checked against the answer bank. assist.issue records what the bank handed out (state issued / issued_values) but decide never compares it with browser_type / browser_fill_form text. "Only infer from saved answers, else ask" and "essays only after I approve" are prompt-only.
- Assist: Submit detection is by exact button name (SUBMIT_RE): an icon-only or differently worded final button ("Place order", "Done") is not caught, and Space on a focused button is not asked about (only Enter is).
- Assist: no domain lock. The agent may visit any http(s) site and tick any box; only the Submit review stands between it and a submission. A by-hand NUworks row's "its own job page only" is prompt-only too.
- Assist: the cap is checked once at start (sheet.check_limits); marking a row Applied by hand (GUI, Mark-done page, the assistant, the morning run's record_hand_applications) has no cap check (the application has already gone out).
- local/ being mode 700 is kept up, not guaranteed: the wizard, the health check's fix (health.fix_permissions) and the homelab sync chmod it, and most writers create it 700; the secret files and profile dir are 600 / 700 when written.
- "Check NUworks' terms of use before running against the real site" is a human to-do (docs/STATUS.md OPEN), not enforced.
- Reading answers.json / profile.json / token files is protected only by file permissions and by the assist read-limits; nothing scrubs logs/ (screenshots can show personal data; logs/ is gitignored).
- Assist: Grep's own file choice is ripgrep's: a secret in an ordinary file inside the notes folders could reach the agent
  through Grep (Read refuses secret-looking names; Grep only refuses folders that hold a local/). The agent can reach any
  web page, so what it reads can leave: keep notes folders free of secrets.
- Assist passwords: Claude Code's own session log (~/.claude/projects/) and telemetry may keep the browser tool's original
  reply; the guard cleans what the agent sees and NUauto's logs. A site that shows the password in a visible box after
  typing would show it to the agent.
