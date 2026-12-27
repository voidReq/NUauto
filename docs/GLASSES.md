GLASSES: NUauto on Even Realities G2 glasses, with the R1 ring
(Keep this current when you change it. Code: glasses.py (every screen and action; the CLI), gui.py's /api/glasses/*
routes (REMOTE only), review.py (glasses devices and codes), voice.py (voice answers: Whisper), glasses/ (the app:
TypeScript, Vite, Even's SDK). Tests: test_glasses, test_voice, test_glasses_js, test_glasses_ui. Rules with their code
and tests: docs/SAFETY.md, THE GLASSES.)

WHAT IT IS (2026-12-17, my request: "handle job applications from my glasses")
- An Even Hub app: a web page the Even Realities app runs on the phone (Android here), drawing on the G2 through Even's
  SDK (@evenrealities/even_hub_sdk 0.0.16; Even app 2.2.10 or later). Input: the R1 ring and the temples.
- It talks to NUauto's page on the homelab (nuauto-web, gui.py REMOTE, the Tailscale address, port 8766) as one more
  paired device: the phone must be on the tailnet.
- The homelab builds every screen (glasses.py); the app only draws them and sends back what you chose. NUauto's rules
  stay in Python, and most changes deploy with main: no new upload of the app.
- What it does: Review new jobs (co-ops and internships: Approve, Not for me, Skip, Details, Undo for a minute, Filter);
  Waiting on you (assistant sessions: approve or decline a Submit, End it as on the page); an Apply run (its
  multiple-choice questions, Skip this job, Stop, Force stop); Today (this week's numbers); voice answers to an assistant
  session (VOICE); Start an assistant on a row of the homelab's queue (START AN ASSISTANT); a Dashboard widget and
  notifications when something waits on you (WIDGET AND NOTIFICATIONS).
- What it never does: start an Apply run (SAFETY RULES 7: Start stays on the laptop or the phone's page), type anything
  but what you said and read back (VOICE; an Apply run's question that needs words still says "answer on your phone"),
  change settings, answers or pairing.

SETUP (once; the steps that need you)
1. Sign in at hub.evenrealities.com with your Even account, then reopen the Even app (Even Hub then shows Scan QR).
2. On the laptop: `! evenhub login` (Even's CLI, installed with npm i -g @evenrealities/evenhub-cli@0.3.1; the simulator:
   @evenrealities/evenhub-simulator@0.9.5).
3. Try it on made-up data first: `nuauto glasses dev --demo` starts the demo page on the laptop's Tailscale address
   (port 8767), the app's dev server (Vite, port 5173), and prints a QR: Even app > Even Hub > Scan QR. It pairs itself
   with the demo page. If the phone can't open it, Fedora's firewall may block those ports:
   `sudo firewall-cmd --add-port=5173/tcp --add-port=8767/tcp` (until the next reboot).
4. Install the real one (INSTALL), then pair it: `nuauto glasses pair` (from the laptop it asks the homelab over ssh)
   prints an 8-letter code (ABCD-EFGH; 10 minutes, once). In the Even app open NUauto: its page asks for the homelab's
   address (filled in by the build) and the code. The glasses then show NUauto.
5. It shows in the page's Settings > Homelab > Paired devices with a "glasses" chip; Unpair there (or `nuauto review unpair
   <name>`) cuts it off. Pair again from the app's page (Details > Pair again).
6. Voice answers (VOICE): `nuauto glasses voice setup` (from the laptop it runs on the homelab over ssh) installs Whisper
   there and fetches its model, once. Until then the glasses say "Voice answers aren't set up on the homelab yet".
7. The Dashboard widget and notifications in an installed build: Tailscale HTTPS on the homelab (WIDGET AND
   NOTIFICATIONS, HTTPS), then `nuauto glasses build` again.

INSTALL (after the merge, once the homelab runs it)
- `nuauto glasses build` builds and packs the app for the homelab's address (work/glasses/nuauto-<version>.ehpk; its
  network permission lists only that address) and prints Even's commands:
    evenhub create <file> --package-id <id> --name NUauto --tagline "NUauto on your glasses"   (the first time)
    evenhub upload <file> --package-id <id> -m "what changed"                                 (after that)
  It shows in the Even app under Me > Apps > Private builds.
- A private build stops when the phone stays locked over 5 minutes, so make it a beta with yourself as its tester:
  `evenhub promote <version> --package-id <id> --to beta`, `evenhub testers add <your Even account email> --package-id
  <id>`, then accept the invite in the Even app.
- The package id: com.nuauto.glasses, or local_config.json "glasses_package_id" (Even's ids are unique across accounts).
- A new upload is needed only when glasses/ changes; screens and rules come from the homelab. 0.2.0 (voice answers) is
  one: it adds the microphone permission (the Even app may ask you to allow it) and protocol 2 (an older app on a newer
  homelab says "update app" and is offered no voice). 0.3.0 is one: it keeps the widget's token for the widget, and
  carries the widget when the build found the homelab's HTTPS address (its key carries over: no pairing again). 0.4.0
  is one: boxes, the bottom line, icons and the font's symbols (DISPLAY; protocol 3: an older app keeps plain ASCII and
  says "update app"). 0.5.0 is one: Review's filters (protocol 4: an older app keeps every card, offers no Filter and
  says "update app") and the widget's new layout (its boxes inside Even's margins: WIDGET AND NOTIFICATIONS).

GESTURES (the R1 ring or the temples; every screen's bottom line says what they do there: DISPLAY)
  swipe down / up    a list: moves the highlight. A text: the next screen / the one before (a long text shows a screen
                     at a time, "page 2/5" on its last line). A review card: past its last screen, the next job; up from
                     its first, the job before.
  tap                a list: chooses the line. A text or a card: its actions (a list over it).
  double tap         back (a list over the screen closes first). On the first screen: Even's "exit?" dialog.
  hold, then let go  approves a Submit, on its review screen only (SCREENS). On a session waiting for your answer (and
                     on what it heard): hold, talk, let go (VOICE).
  Even's menu        its own gesture: Home, Refresh, Waiting on you.
- A list's line is chosen by its place (the glasses say only which line). A read that redraws a list puts the highlight
  back on the first line, so a tap within 1.5 s of such a redraw is refused ("The list changed: tap again"). Reads never
  redraw while a list of actions, a Yes / No or a hold is open, nor within 2 s of a touch.
- Every action with a consequence asks Yes / No first (End, Drop, Decline, Stop, a run's answers): "No, go back" is the
  first line, so a stray tap does nothing.

SCREENS
- Home: the top line "NUauto · 7/11 wk · 52/99" (this week's count, the total; with co-op updates off there are no
  co-op limits to show: "NUauto · 2 this wk · 14 sent", the internships sent in the last 7 days and in all, as the page's
  Today card; 2026-12-17, my request); Waiting on you (n) first, Review co-ops, Review internships ("(12 of 1012)" while
  a filter is on), Start an assistant (n ready; with the homelab's assistant on), Apply run (while one runs), Today,
  Refresh.
- The top line of any screen starts with "● 2 waiting" when something waits on you (not on the waiting screens), with
  "offline" when the last read failed (the screen may be old), with "update app" when the homelab is newer.
- A list's lines start with an icon (DISPLAY); a card starts with the company and title over a line across it.
- Review: a card a job (company, title, pay, place, match, closes, why; then the posting, about three screens), read 25
  at a time, the next ones before the end. Approve / Not for me act at once (the top line says so; Undo for a minute in
  the actions). Skip; Details (the whole posting, up to 4000 characters); Filter (FILTERS).
- Waiting on you: the sessions, what waits on you first (approve submit?, went through?, answer it, its terminal asks),
  and a run's question. A session: what it says, and its actions: Review and approve submit, Decline submit, the End
  menu (it went through, not submitted, drop it (why), requires free-response, do it on the laptop) or the finish
  question. After your answer, until the agent picks it up, it says "Submit answered". Waiting for your answer: "All OK,
  submit" first in its actions (2026-12-17, my request: "every session i need to say that": the homelab types "all ok,
  submit" in, as the page's All OK, submit: review.ALL_OK). Since 2026-12-18 it is also the go-ahead for its Submit
  (docs/REMOTE.md), so it opens its own screen (allok/<slot>/<key>): its whole list, and what it typed with no
  answer behind it (2026-12-27), read to the end when long, then hold
  the ring 1 s, as Approve submit; over 4000 characters: on the phone. It then submits and ends by itself. Then
  "Answer by voice" ("Tell it something by voice" while it works), and a hold talks (VOICE).
- Your answer (reply/<slot>/<key>/<clip>): YOU SAID and what Whisper heard; Send it, Say it again, Add more, Cancel:
  send nothing. A hold adds to it.
- Approve submit: the guard's own question, whole (what it will click, the page, every guess you haven't confirmed and
  every answer you changed); the screenshot stays on the phone's page. Read it to its last screen (when it has more than
  one), hold the ring 1 s (the top line: "Let go now to approve"), let go. An early let-go, another touch, or a let-go
  that never comes (15 s) approves nothing. Over 4000 characters: approve it on the phone.
- Apply run: the row, the last log lines, the countdown. A question with choices (a dropdown or a menu) lists them, each
  with a Yes / No; a "no saved answer" one saves your choice to the answer bank, as on the page. Skip this job (the row
  becomes Needs Human), Stop the run (as Ctrl+C), then Force stop if Stop did nothing. A question that needs typing:
  answer on your phone.
- Today: this week's numbers.
- Start an assistant (start, start/<tab>-<row>, start/why): START AN ASSISTANT.

THE PHONE'S PAGE (in the Even app, under NUauto)
- Pairing (the homelab's address, the code, a name); then Connected / Offline, a copy of the glasses' screen with Up /
  Tap / Down / Back (and Hold, where a hold does something), Details (address, versions, the last events and problems),
  Pair again, Forget this pairing.

VOICE (2026-12-17, my request: "for 'needs typed answer', could we offer that?"; voice.py, glasses.py voice_clip / reply)
- Even's SDK gives the app the glasses' microphone (bridge.audioControl; manifest permission "g2-microphone") as 16 kHz,
  16-bit mono PCM frames; Even has no speech-to-text. So the homelab writes it down: Whisper (faster-whisper 1.2.1,
  pyproject's "voice" extra; model small.en, ~480 MB in ~/.cache/huggingface, int8 on the CPU). The sound never leaves
  the homelab and is never saved (logs/voice.log has sizes and times, never words).
- Where: an assistant session waiting for your answer, or working (glasses.TALK_STATES; not while a Submit or its
  terminal asks, nor once it ended). An Apply run's text questions stay on the phone: a misheard answer would go in the
  answer bank and be reused (my call, 2026-12-17).
- How: hold the ring and talk, let go when done (or "Answer by voice": talk, tap when done). The top line: "Listening
  0:07 ||||" (the bars: how loud); double tap cancels. Then "Got it (7 s). Writing down what you said...", then your
  answer's screen. Only its Send types it into the session, as the page's Reply (review.act "reply"); the glasses send
  the answer's id, never text. Say it again replaces it; Add more (or a hold there) adds to it.
- Limits: 0.4 s to 60 s a clip (at 60 s it stops by itself and goes); an answer is kept 30 minutes, in memory, for those
  glasses and that session only; 4000 characters at most (review.MAX_REPLY).
- The microphone is on only while you talk: off at let-go (300 ms later, for the last word), at a cancel, when Even's
  menu opens, the glasses go away, or the phone hides the app; sound at any other time turns it off. No sound within 3 s:
  "No sound from the glasses' microphone yet"; by 6 s it gives up. Refused (permission): it says so.
- The homelab out of reach (or no answer in 60 s): the recording is kept: "Send the recording again" / "Throw it away".
- Whisper runs in its own process (`nuauto glasses voice worker`, started when a screen you can talk on is shown, so it
  is ready when you let go; it quits after 10 minutes unused; one clip at a time; stuck or crashed: a new one for the
  next clip). nuauto-web never loads the model. Measured on the laptop's CPU: ~1 s to start, ~1.3 s for 14 s of
  speech (the homelab's: not yet).
- A clip's rate is checked: the app times the sound (over 1.5 s or more); far from 16 kHz and near another usual rate,
  the homelab takes it as that one (voice.rate_of). Even's docs say 16 kHz; the simulator sent 16 kHz.
- The demo writes nothing down: it says how long and how loud you talked (silence: "Heard nothing"); `nuauto glasses dev
  --demo --voice` writes it down for real (faster-whisper on the laptop: `nuauto glasses voice setup --here`). Its
  Send says the demo has no assistant to type into.

START AN ASSISTANT (2026-12-17, my request: "how do we start agent sessions?"; glasses.py start_list / start_row / start_act)
- Sessions start by themselves (every 10 minutes, 9:00-22:00, for the tabs on in Settings > Homelab: docs/REMOTE.md); this
  is the page's Start now (Apply > Company sites), from the glasses.
- Home > Start an assistant (n ready): the rows an assistant can start on now (company: title), in the queue's order; the
  top line says how many assistants are free. "All 3 assistants are working" (to Waiting on you) when none is; "Not now:
  n (why)": the others by group (waiting for a slot, its job site or the weekly cap; check first), each with why.
- What it lists (glasses.offered; the count on Home and the widget's too): never the laptop's rows (Do it on the
  laptop: they never start on the homelab), and no NUworks (co-op) rows while co-op updates are off (Settings > Jobs),
  so only the Other jobs tab's internships (2026-12-17, my request). The page's Company sites still shows every row.
- A row: company, title, tab and row, where it stands; Start it now, after a Yes. Through the page's own Start now
  (gui.remote_assist_start -> review.start_now: a free slot, its job site free, the caps, its records, the laptop mark):
  a refusal comes back in its words ("Not started: ..."). Started: "Started Acme: it shows up in a few seconds", back to
  the list; the session then shows under Waiting on you / Assistants. review.log names the glasses.
- The queue is the page's (two sheet reads, kept 20 s); the home screen's count is read behind its first read.

REVIEW'S FILTERS (2026-12-17, my request: "in review mode you can set filters"; glasses.py filter_screen / filter_act)
- A card's actions (and the end of the cards) have Filter: all (▽). Its screen lists the page's Insights chips: the kinds
  of work (most first), Massachusetts, Remote, your tags, and NUworks' Featured for co-ops (the search's "featured"),
  each with how many jobs it would show next to the ones on; one that would show none is left out (as Insights). ▣ on,
  □ off; the ones on first, then "Show all n: no filters".
- A tap puts one on (a kind of work takes the place of another: a job has one, as the page's kind-of-work menu) or takes
  it off, then goes back to the cards, read again from the first ("12 of 1012 internships: Software" on the top line).
  The cards' top line names them ("Internships · Software, Massachusetts 3/12"); none left: says so, and its actions
  offer Filter again.
- Each pair of glasses its own, per list (co-ops, internships), kept on the homelab in memory (a restart of nuauto-web, as
  a deploy, forgets them; Home's "(12 of 1012)" shows they are on). Never the page's Review, never a setting.
- A job's facets: insights.facets (its places, kind of work, your tag as the pool worked it out), worked out once for
  each list Review makes (glasses.job_facets).

WIDGET AND NOTIFICATIONS (2026-12-17, my request: "can we make a widget?"; glasses.py widget / notify, glasses/widget/)
- Even's Dashboard (Even app 2.5.0 or later): five slots, a card (352 x 288) that expands (576 x 288); text only, no taps
  (Even's widget docs: font size 20, 28 px lines, text from the top left of its box, wrapped and clipped there; no
  borders in a widget).
- NUauto's (2026-12-17, my request: "make the widget look nicer", "the very corner of the widget gets cut off"): its
  boxes 16 px inside the card's edges (24 px left and right when expanded), as Even's own example (they sat on the
  edges, and the card's corners cut them). In the glasses' font, as the app's screens: the time it was made ("NUauto ·
  4:05 PM": the glasses keep the last one while the Even app is closed) over a line across; "◆ 2 wait on you" and what
  (• Acme Robotics: approve submit?, ...), or "√ Nothing waits on you" and what is left to review, the assistants,
  Start: n ready; at the bottom the week and the total of their limits (with co-op updates off there are none: the
  internships sent this week and in all, and approved, as the page's Today card; my request: "don't include the 20
  weekly 99 total limit"), and the run. Expanded: the same on the left; on the right what is left to review, the
  assistants, the run and those numbers, between lines. Each line is cut to its box's width by the font's widths
  (glasses.py px: the table of layout.ts), so none wraps and pushes the lines under it out of its box.
- The Even app itself asks the homelab (not the app's page), every minute while it runs: POST /api/glasses/widget with
  the widget's token. The token: read-only, one per glasses device (review.widget_token: made from its key's hash with
  the homelab's secret, the same each time), good for nothing once the device is unpaired. The app asks for it once a run
  (act "widget") and keeps it where the widget reads it (store.ts WIDGET = widget/manifest.json's config: "nuauto.widget").
  Not paired yet, or Forget this pairing: the widget says it needs setup (Even's words); a token that is no device's:
  "Not linked".
- Notifications (installed builds only: the QR preview gets none): the Even app asks every minute, POST
  /api/glasses/notify {"receivedIds"} with Even's recipient id (X-EvenHub-Recipient-Id). The homelab answers only for a
  recipient id a widget request brought with a good token (review.note_recipient: the newest 3 per device, kept with it),
  so the widget must reach the Dashboard once (after that it may be taken off). Even's docs: the widget's requests
  carry the same recipient id as its polls, only from an installed build with notifications on and the glasses
  connected; the id changes after a reinstall or a new phone, account or glasses (the next widget request links the
  new one). One at a time, oldest first: an assistant
  session's Submit question, its question, its end question ("did it go through?"), its terminal's prompt, an Apply run's
  question; the title is the company. The same thing is not offered again while it waits (Even's receivedIds; Even's
  phone also drops repeats); it comes back only if it waits again. Turn them on: in the Even app, Settings > General >
  Notifications > Glasses (NUauto under Sources > Plugins), and Display > Notification pop-ups.
- HTTPS: an installed build's widget and notifications must use https:// addresses (Even's packer refuses http; only the
  QR preview takes http). The homelab's page is http on its Tailscale address, so:
  1. On the homelab (you run it; it is prod): `tailscale serve --bg 8766` (with sudo, unless you are Tailscale's
     operator there). It answers https://<homelab's Tailscale
     name>/ for your tailnet only (serve, never funnel) and passes everything to 127.0.0.1:8766, where nuauto-web
     listens for the glasses' routes only (gui.TailscaleHandler; the page itself stays on the Tailscale address). The
     first time it sends you to Tailscale's page to turn on HTTPS certificates for the tailnet: then the homelab's
     Tailscale name (machine and tailnet name) goes into the public certificate logs (Let's Encrypt), like any
     certificate. `tailscale serve status` shows it; `tailscale serve --https=443 off` stops it.
  2. On the laptop: `nuauto glasses build`. It finds the homelab's Tailscale name (tailscale status), asks
     https://<name>/api/glasses/widget, and only when NUauto answers there builds the app for that address with the
     widget and notifications; else it says why and builds as before, without them. Another address (another port, or
     another proxy): local_config.json "glasses_https" (https://host[:port]).
  3. Upload it (INSTALL). The key kept for the old http address carries over (VITE_NUAUTO_ALIAS): no pairing again.
     Then add the widget: the Even app's Add Widget card (Dashboard).
- The preview: `nuauto glasses dev` gives the dev server the widget too (its http address is allowed there): Even Hub >
  your profile > Developer hub > Widget preview > Add to Dashboard. No notifications there.
- Files: glasses/widget/ (layout.json, manifest.json with example addresses, fixture.json: the sample on the Add Widget
  card); `glasses build` / `dev` write them for the homelab's address under work/glasses/ (never committed) and Vite
  carries them into the app's widget/ (NUAUTO_PUBLIC_DIR). Even checks them when packing (test_glasses_js packs one).

WHAT IT DOES WHEN THINGS GO WRONG
- Offline: the screen stays, the top line says "offline", reads are tried again (2, 4, 8, 15, 30 s); after 3 failures a
  page says so (tap: try now). An action is sent once and never sent again by itself: after a timeout the screen is read
  again to show what happened ("No answer in time: checking what happened").
- Unpaired (its key refused): "Not paired yet" and how to pair.
- The glasses off or not worn: no reads; drawn again when they come back. The phone's page coming back, or the network,
  reads at once.
- Even's menu or exit dialog over the app: drawing waits until it closes.
- A page reload while the glasses keep NUauto's page: drawn over it (the glasses refuse a second first page).
- A touch the glasses report twice (some come both ways): the same gesture within 300 ms counts once.

DISPLAY (Even's simulator; the glasses' own may differ: WHAT IS PROVEN. 2026-12-17, my request: "we're not limited to
ascii on this display, and it would be nice to have some boxes/clear formatting, including for button actions")
- 576 x 288, 16 greens, one font. A page is three boxes (glasses/src/layout.ts containers; the containers' own rounded
  borders): the top line (36 px), the body (208 px: a text in a brighter box, 7 lines; a list without one: its highlight
  is its own box) and the bottom line (36 px), 4 px apart.
- The bottom line says what each gesture does on that screen (app.ts footText): ▲▼ swipe, ● tap, ●● double tap, ■ hold.
  A list: "▲▼ move   ● tap: choose   ●● back" (the first screen: "●● exit"; a list of actions: "●● close"). A text:
  where you are when it has more than one screen ("▼ more 2/5", "▲ 5/5"; a review card's last: "▼ next job"; a Submit
  not read to its end yet: "▼ read on 1/3"), then "■ hold 1 s: approve the submit" once a hold works (or "■ hold:
  talk"), "● tap: actions", "●● back". While you hold: "Keep holding..." / "Let go now: approve".
- Icons (app.ts itemIcon; the homelab may send its own: an item's "icon"): ▶ opens a screen, ● does something (asks
  Yes / No first when it has consequences), ◀ back / close / No, ▼ the next card, ♪ talk, ○ Refresh; the homelab's: ★
  Approve and Review and approve submit, ○ Not for me and Decline, ⓘ Details, ◆ Waiting on you, ■ Stop, ▽ Filter (▣ / □:
  a filter on / off). A Yes / No: "◀ No, go back" first, "√ Yes: ...". Undo: ◁.
- Text (glasses.py, for an app from protocol 3): a middle dot between facts ("$32/h · Boston, MA"), • for a list's
  points, a line across a card under its company and title (and under a session's, and between a Submit's what / where
  and its list), accented letters as they are, the font's "…" when a text is cut. An older app still gets plain ASCII.
- Limits are UTF-8 bytes, and a page over any of them is refused whole (seen in the simulator: a 77-byte list line, a
  1180-byte text): a text box takes 999 bytes when a page is built (the simulator also kept an update to 999; Even's
  docs say 2000), a list 20 lines of 63 bytes. A symbol takes 3 bytes, an accented letter 2: both sides count bytes
  (glasses.py clip / size, layout.ts clip / bytes). The homelab keeps a list's label to 58 (the app puts an icon and a
  space before it).
- A list line is cut where it would run past its box (about 553 px in the simulator; the app cuts at 536 px and ends it
  with "…"); the top and bottom lines at 560 px.
- A text scrolls one line a swipe, with no event until you push past its end (SCROLL_BOTTOM) or top. So the app shows a
  long text a screen at a time (layout.pages: 7 lines; the simulator showed an 8th only with a scroll bar), wrapped as
  the glasses wrap (THE FONT), each screen replaced in place (no flicker).

THE FONT (measured in the simulator; glasses/src/layout.ts WIDTHS, glasses.py GLYPHS)
- Proportional, 27 px lines. Widths in px: M W m 16, w & 15, % # 14, A V X Y 13, other capitals 10-12, digits 12 (1: 7,
  2: 11), most lowercase 10-11 (r f 7, t 6, i j 5, l 4), space 5, punctuation 4-6.
- Lines wrap at words near 555 px; the app wraps at 554 (the widest line seen fitting; the box's border took nothing
  from it there). Its widths matched the simulator's within a pixel on every line checked.
- Beyond ASCII it draws: box lines (─ ━ │ ┃ ┌ ┐ └ ┘ ├ ┤ ┬ ┴ ┼ ┏ ┓ ┗ ┛ ╭ ╮ ╯ ╰ ═: 20 px, and ─ ━ join into one line),
  ▶ ◀ ▲ ▼ ▷ ◁ △ ▽ ● ○ ◎ ◆ ◇ ■ □ ▣ ★ ☆ ♥ ♪ ⓘ ⇒ (20 px), → ← (17), ↑ ↓ (14), — – (15), … × (10), • (9), √ (9), › ‹
  (8), « » (12), · (5), ° € £ ™ © ® ½ ¼ ¾ § ¶ ¿ ¡ ² ³, and Latin letters with their accents (À-ſ: an accented letter as
  wide as its own). Not drawn (left blank: Even's placeholder): ✓ ✔ ✗ ✘ ✕, ► ◄ ▸, ▪ ▫ ◦, the other double box lines
  (║ ╔ ╗ ╚ ╝ ╠ ╣), ⚠ ☐ ☑ ⏎ ↩ ↻ ⟨ ⟩, µ and the spacing accents. Curly quotes are drawn, but small: the homelab sends
  ASCII's. A character the app has not measured counts 20 px (never narrower than drawn).

EVENTS (what the simulator sent, with the real SDK; glasses/src/input.ts reads them)
- A list tap: listEvent with only the line's index (none for the first line: protobuf leaves 0 out), no name.
- A tap on a text: a bare sysEvent (eventSource 1, no eventType). Double tap: sysEvent eventType 3. Hold: 9; let go: 10.
- Swiping past a text's end: textEvent eventType 2 (SCROLL_BOTTOM), its top: 1; inside it, nothing.
- Even's menu: eventType 4 when it opens; a choice: menuItemClickEvent {itemID}, then 5; closed with a double tap: 5
  only. So 4 / 5 mean an OS layer over the app / gone (the app calls them covered / uncovered).

WHAT THE SIMULATOR SHOWED (Even's evenhub-simulator 0.9.5; `nuauto glasses sim --demo`)
- A rebuild puts a text's scroll and a list's highlight back at the top; an update of the top line keeps the body's
  scroll; textContainerUpgrade with no offset replaces the whole text.
- A second createStartUpPageContainer (after a page reload) is refused; rebuildPageContainer works.
- shutDownPageContainer(1) left its glasses blank, with no events after (the Even app shows an exit dialog).
- Pairing, Review (approve, the toast, the next card), Details, the Submit review (refused before its last screen,
  approved by a hold), Even's menu, and a page reload all worked there against the demo page.
- Voice, with real Whisper (dev --demo --voice) and a test microphone (FOR AGENTS): hold, talk, let go and Answer by
  voice / tap both wrote synthesized speech down word for word; the meter moved while it spoke. Its sound came as
  audioEvent {audioPcm: [bytes as numbers]}, a sysEvent hold (9) and let-go (10) around it, about real time at 16 kHz;
  its silence read 128 (a small offset, harmless).

PROTOCOL (homelab <-> app; glasses.py's docstring has every field)
- GET /api/glasses/screen?id= home | today | review/<nuworks|intern> (&after=<id>: the next cards) |
  filter/<nuworks|intern> | job/<id> | waiting | session/<slot>/<key> | submit/<slot>/<key> | drop/<slot>/<key> |
  reply/<slot>/<key>/<clip> | run | ping, &v=<the app's protocol> -> {title, kind: menu | deck | text, items | cards |
  text, actions, hold, talk, read_to_end, poll, attention, version, protocol}. An item: go | act (+ confirm) | local |
  voice ({slot, key[, clip]}: talk, tap to stop).
- POST /api/glasses/act {do, ...} -> {toast, undo, go, back, reload, done} ({token} for do "widget"; reload: the screen
  under it is read again from its start, as the cards after do "filter" {source, only: [facet keys]}). POST
  /api/glasses/pair {code, name} -> {key, name}. POST /api/glasses/voice?slot=&key=[&clip=][&rate=] (raw PCM,
  application/octet-stream) -> {go: reply/...}. Also start | start/why | start/<jobs|other>-<row> screens (START AN
  ASSISTANT).
- The Even app's own (no key, no X-NUauto; JSON): POST /api/glasses/widget {token} -> {head, main, list, foot, side}
  (glasses/widget/manifest.json's responseMap); POST /api/glasses/notify {receivedIds} (X-EvenHub-Recipient-Id, or an
  early build's X-EvenHub-Device-SN) -> {notification: {available, id, title, description} | null}.
- Through Tailscale HTTPS the glasses' routes also take the homelab's Tailscale name as Host (glasses.host_ok); the
  127.0.0.1 listener serves nothing else.
- Every screen fits the glasses (20 items of 58 bytes; cards 990 bytes, other texts 4000); version is a hash: unchanged =
  nothing drawn again. An item may carry "icon" (one symbol of GLYPHS). PROTOCOL = 4 on both sides (2: voice; 3: text
  in the glasses' font and icons; 4: Review's filters: a deck's own "actions" for the end of its cards, an act's
  "reload"); a newer homelab says "update app", voice goes only to an app that reads with v=2 or later, more than ASCII
  only to one with v=3 or later (glasses.UNICODE_PROTOCOL: the mode is per read, so notifications and toasts stay ASCII;
  the widget is drawn in the font), and Filter only to one with v=4 or later (glasses.FILTER_PROTOCOL).

COMMANDS
  nuauto glasses pair [<name>]     a pairing code (the laptop asks the homelab over ssh)
  nuauto glasses build [--demo]    build and pack it (laptop): work/glasses/nuauto-<version>.ehpk; prints Even's commands
                                   (with the widget when the homelab answers through Tailscale HTTPS; says why not)
  nuauto glasses dev [--demo]      serve it for Scan QR over Tailscale (laptop); --demo: the demo page, paired by itself
  nuauto glasses sim [--demo]      open it in Even's simulator (laptop); its automation API on 127.0.0.1:9898
                                   (--demo --voice, for either: the demo writes what you say down with Whisper)
  nuauto glasses voice setup [--here]   install Whisper and fetch its model (on the homelab; --here: this computer)
  nuauto glasses voice test <wav>  write a WAV file down as the glasses' clips are (the text, the times)
  cd glasses && npm ci             the app's packages (Node 24); then npm test, npm run typecheck, npm run build

FOR AGENTS
- Test only against the demo: `nuauto glasses sim --demo` (the simulator: POST /api/input {"action": "up" | "down" |
  "click" | "double_click" | "long_press" | "long_press_release" | "context_menu"}, GET /api/screenshot/glasses (its
  alpha channel is the picture), GET / DELETE /api/console), or the browser preview (`npm run dev` in glasses/, then
  ?fake=1&base=<demo page>&pair=<its glasses_code>: fake glasses drawn in the page, window.__glasses.press(...)). Never
  the real homelab page.
- A double tap on the first screen asks Even to exit: the simulator then stays blank (touch glasses/src/main.ts to
  reload the page).
- The user's ~/.npmrc has min-release-age=7: pin package versions more than a week old (voice setup installs with uv's
  --exclude-newer a week back, the same rule).
- The widget: the simulator has none. Even's packer checks a widget as Even Hub does (`evenhub pack`: test_glasses_js);
  the demo page answers /api/glasses/widget and /notify like the homelab, and starts the 127.0.0.1 listener on a port
  of its own (its ready line's tailscale_port); NUAUTO_DEMO_TS_NAME names its Tailscale name (it never asks Tailscale).
  Never run `tailscale serve` on the homelab: the user does (it is prod).
- Voice in the simulator: it hears an ALSA device (--list-audio-input-devices, --aid). A test microphone without touching
  the laptop's own: `pactl load-module module-pipe-source source_name=nuauto_vmic file=<fifo> format=s16le rate=16000
  channels=1` (loading it made it the default microphone: put the default back at once with pactl set-default-source),
  a script writing 16 kHz PCM into the fifo in real time, and the simulator started with PIPEWIRE_NODE=nuauto_vmic
  --aid alsa:pipewire. Unload the module after. NUAUTO_VOICE_PYTHON=<a Python with faster-whisper> runs the worker with
  it when NUauto's own has none (dev only). Speech: espeak-ng -w <wav> "...".

WHAT IS PROVEN FOR REAL, and what is not yet: docs/STATUS.md (my local log). Not yet on the glasses: plain http to the
homelab's Tailscale address from an installed build (if refused: Tailscale HTTPS for the homelab, and the page accepting
that Host), the exit dialog, which gesture opens Even's menu (it must not be a hold), the ring's scroll steps, the
999-byte limits, a beta build with the phone locked, the boxes, symbols and widths
of DISPLAY / THE FONT on the glasses' own font (measured in the simulator only); voice: the glasses' own microphone (its rate, its sound in a noisy
room), the permission prompt, a hold of many seconds on the ring, Whisper's times on the homelab itself; the widget on
the Dashboard (its look: its margins are Even's example's, its symbols and widths the app's font's, not measured there;
Review's filters there), the token from the app's storage reaching it, notifications (Even app 2.5.0+), Tailscale HTTPS
for the homelab, Start an assistant on the homelab.
