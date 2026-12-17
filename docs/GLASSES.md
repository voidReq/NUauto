GLASSES: NUauto on Even Realities G2 glasses, with the R1 ring
(Keep this current when you change it. Code: glasses.py (every screen and action; the CLI), gui.py's /api/glasses/*
routes (REMOTE only), review.py (glasses devices and codes), glasses/ (the app: TypeScript, Vite, Even's SDK). Tests:
test_glasses, test_glasses_js, test_glasses_ui. Rules with their code and tests: docs/SAFETY.md, THE GLASSES.)

WHAT IT IS (2026-12-17, my request: "handle job applications from my glasses")
- An Even Hub app: a web page the Even Realities app runs on the phone (Android here), drawing on the G2 through Even's
  SDK (@evenrealities/even_hub_sdk 0.0.16; Even app 2.2.10 or later). Input: the R1 ring and the temples.
- It talks to NUauto's page on the homelab (nuauto-web, gui.py REMOTE, the Tailscale address, port 8766) as one more
  paired device: the phone must be on the tailnet.
- The homelab builds every screen (glasses.py); the app only draws them and sends back what you chose. NUauto's rules
  stay in Python, and most changes deploy with main: no new upload of the app.
- What it does: Review new jobs (co-ops and internships: Approve, Not for me, Skip, Details, Undo for a minute); Waiting
  on you (assistant sessions: approve or decline a Submit, End it as on the page); an Apply run (its multiple-choice
  questions, Skip this job, Stop, Force stop); Today (this week's numbers).
- What it never does: start an Apply run (SAFETY RULES 7: Start stays on the laptop or the phone's page), type anything
  (a question that needs words says "answer on your phone"), change settings, answers or pairing.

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
- A new upload is needed only when glasses/ changes; screens and rules come from the homelab.

GESTURES (the R1 ring or the temples)
  swipe down / up    a list: moves the highlight. A text: the next screen / the one before (a long text shows a screen
                     at a time, "page 2/5" on its last line). A review card: past its last screen, the next job; up from
                     its first, the job before.
  tap                a list: chooses the line. A text or a card: its actions (a list over it).
  double tap         back (a list over the screen closes first). On the first screen: Even's "exit?" dialog.
  hold, then let go  approves a Submit, on its review screen only (SCREENS).
  Even's menu        its own gesture: Home, Refresh, Waiting on you.
- A list's line is chosen by its place (the glasses say only which line). A read that redraws a list puts the highlight
  back on the first line, so a tap within 1.5 s of such a redraw is refused ("The list changed: tap again"). Reads never
  redraw while a list of actions, a Yes / No or a hold is open, nor within 2 s of a touch.
- Every action with a consequence asks Yes / No first (End, Drop, Decline, Stop, a run's answers): "No, go back" is the
  first line, so a stray tap does nothing.

SCREENS
- Home: the top line "NUauto | 7/11 wk | 52/99" (this week's count, the total); Waiting on you (n) first, Review co-ops,
  Review internships, Apply run (while one runs), Today, Refresh.
- The top line of any screen starts with "! 2 waiting" when something waits on you (not on the waiting screens), with
  "offline" when the last read failed (the screen may be old), with "update app" when the homelab is newer.
- Review: a card a job (company, title, pay, place, match, closes, why; then the posting, about three screens), read 25
  at a time, the next ones before the end. Approve / Not for me act at once (the top line says so; Undo for a minute in
  the actions). Skip; Details (the whole posting, up to 4000 characters).
- Waiting on you: the sessions, what waits on you first (approve submit?, went through?, answer it, its terminal asks),
  and a run's question. A session: what it says, and its actions: Review and approve submit, Decline submit, the End
  menu (it went through, not submitted, drop it (why), requires free-response, do it on the laptop) or the finish
  question. After your answer, until the agent picks it up, it says "Submit answered".
- Approve submit: the guard's own question, whole (what it will click, the page, every guess you haven't confirmed and
  every answer you changed); the screenshot stays on the phone's page. Read it to its last screen (when it has more than
  one), hold the ring 1 s (the top line: "Let go now to approve"), let go. An early let-go, another touch, or a let-go
  that never comes (15 s) approves nothing. Over 4000 characters: approve it on the phone.
- Apply run: the row, the last log lines, the countdown. A question with choices (a dropdown or a menu) lists them, each
  with a Yes / No; a "no saved answer" one saves your choice to the answer bank, as on the page. Skip this job (the row
  becomes Needs Human), Stop the run (as Ctrl+C), then Force stop if Stop did nothing. A question that needs typing:
  answer on your phone.
- Today: this week's numbers.

THE PHONE'S PAGE (in the Even app, under NUauto)
- Pairing (the homelab's address, the code, a name); then Connected / Offline, a copy of the glasses' screen with Up /
  Tap / Down / Back (and Hold, where a hold does something), Details (address, versions, the last events and problems),
  Pair again, Forget this pairing.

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

DISPLAY (Even's simulator; the glasses' own may differ: WHAT IS PROVEN)
- 576 x 288, 16 greens, one font; the homelab sends plain ASCII only. The top line: one text box (56 characters); the
  body: a text box or a list.
- A text box takes 999 bytes when a page is built; the simulator also kept an update to 999 (Even's docs say 2000).
- A list: 20 lines of 63 bytes, centered in its box (the app makes the box as tall as its lines, 40 px each).
- A text scrolls one line a swipe, with no event until you push past its end (SCROLL_BOTTOM) or top. So the app shows a
  long text a screen at a time (layout.pages: 7 lines and "page n/m"; the body shows 9, one is spare), wrapped as the
  glasses wrap (THE FONT), each screen replaced in place (no flicker).

THE FONT (measured in the simulator; glasses/src/layout.ts WIDTHS)
- Proportional, 27 px lines. Widths in px: M W m 16, w & 15, % # 14, A V X Y 13, other capitals 10-12, digits 12 (1: 7,
  2: 11), most lowercase 10-11 (r f 7, t 6, i j 5, l 4), space 5, punctuation 4-6.
- Lines wrap at words near 555 px; the app wraps at 554 (the widest line seen fitting). Its widths matched the
  simulator's within a pixel on every line checked.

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

PROTOCOL (homelab <-> app; glasses.py's docstring has every field)
- GET /api/glasses/screen?id= home | today | review/<nuworks|intern> (&after=<id>: the next cards) | job/<id> | waiting |
  session/<slot>/<key> | submit/<slot>/<key> | drop/<slot>/<key> | run | ping -> {title, kind: menu | deck | text, items |
  cards | text, actions, hold, read_to_end, poll, attention, version, protocol}.
- POST /api/glasses/act {do, ...} -> {toast, undo, go, back, done}. POST /api/glasses/pair {code, name} -> {key, name}.
- Every screen fits the glasses (20 items of 60 characters; cards 990 characters, other texts 4000); version is a hash:
  unchanged = nothing drawn again. PROTOCOL = 1 on both sides; a newer homelab says "update app".

COMMANDS
  nuauto glasses pair [<name>]     a pairing code (the laptop asks the homelab over ssh)
  nuauto glasses build [--demo]    build and pack it (laptop): work/glasses/nuauto-<version>.ehpk; prints Even's commands
  nuauto glasses dev [--demo]      serve it for Scan QR over Tailscale (laptop); --demo: the demo page, paired by itself
  nuauto glasses sim [--demo]      open it in Even's simulator (laptop); its automation API on 127.0.0.1:9898
  cd glasses && npm ci             the app's packages (Node 24); then npm test, npm run typecheck, npm run build

FOR AGENTS
- Test only against the demo: `nuauto glasses sim --demo` (the simulator: POST /api/input {"action": "up" | "down" |
  "click" | "double_click" | "long_press" | "long_press_release" | "context_menu"}, GET /api/screenshot/glasses (its
  alpha channel is the picture), GET / DELETE /api/console), or the browser preview (`npm run dev` in glasses/, then
  ?fake=1&base=<demo page>&pair=<its glasses_code>: fake glasses drawn in the page, window.__glasses.press(...)). Never
  the real homelab page.
- A double tap on the first screen asks Even to exit: the simulator then stays blank (touch glasses/src/main.ts to
  reload the page).
- The user's ~/.npmrc has min-release-age=7: pin package versions more than a week old.

WHAT IS PROVEN FOR REAL, and what is not yet: docs/STATUS.md (my local log). Not yet on the glasses: plain http to the
homelab's Tailscale address from an installed build (if refused: Tailscale HTTPS for the homelab, and the page accepting
that Host), the exit dialog, which gesture opens Even's menu (it must not be a hold), the ring's scroll steps, the
999-byte limits, a beta build with the phone locked.
