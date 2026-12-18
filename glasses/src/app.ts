// The app: a stack of screens (from the homelab), the lists laid over them (actions, Yes / No), and what each gesture
// does (docs/GLASSES.md, GESTURES). Its rules:
// - a read never redraws under your finger: not while a list of actions, a Yes / No or a hold is open, nor within
//   QUIET_MS of your last touch; a screen whose version hasn't changed isn't drawn again;
// - an action is sent once: after a timeout the screen is read again to show what really happened;
// - a long text shows a screen at a time (layout.pages: the glasses scroll a line a swipe): a swipe past a screen's
//   end shows the next; past a review card's last, the next card;
// - approving a Submit takes the whole text read (its last screen shown) and a hold: press for HOLD_MS, then let go.
//   A lost "let go" approves nothing;
// - a voice answer (a screen with "talk", or an item with "voice"): hold the ring and talk, let go (or tap) when done;
//   the homelab writes it down and shows it (a reply screen), and only its Send there sends it. The microphone is on
//   only while you talk (any sound at another time turns it off).
import { ApiError, type Api } from './api'
import type { Glasses, Status } from './glasses'
import type { Gesture } from './input'
import { clip, LINE_PX, listItems, MENU_HOME, MENU_REFRESH, MENU_WAITING, pages, textWidth, type Page } from './layout'
import { PROTOCOL, type Act, type ActResult, type Attention, type Card, type Item, type Screen, type Talk } from './protocol'
import { keyName, WIDGET, type Store } from './store'

export const HOLD_MS = 1000 // press this long, then let go, to approve a Submit
export const HOLD_GIVE_UP_MS = 15_000 // no "let go" by then: nothing approved
export const TOAST_MS = 4000
export const UNDO_MS = 60_000
const WAITING_FLOW = /^(waiting|session\/|submit\/|allok\/|drop\/|reply\/)/ // (screens where you are on it: no "● N waiting")
export const QUIET_MS = 2000 // no redraw within this of your last touch
export const LIST_SETTLE_MS = 1500 // a tap this soon after a list was redrawn by a read is not taken
export const PING_S = 30 // screens that don't poll: the attention line this often
export const PREFETCH = 3 // review: read the next cards this many before the end
export const BACKOFF_S = [2, 4, 8, 15, 30] // offline: tries again after these
export const TALK_MAX_MS = 60_000 // one answer stops by itself at this (the homelab takes 60 s)
export const TALK_MIN_MS = 400 // shorter: nothing sent
export const TALK_TAIL_MS = 300 // after you stop: the last words, still on their way from the glasses
export const MIC_WAIT_MS = 3000 // no sound from the microphone by then: it says so; by twice this, it gives up
export const TALK_GUARD_MS = 600 // a tap this soon after the start doesn't stop it (the start's own touch, twice)
const RATE = 16000 // the glasses' sound: samples a second (16-bit, mono)
const RATE_SPAN_MS = 1500 // a clip's rate is timed (for the homelab's check) only over this long or more

export const UNPAIRED_TEXT = 'Not paired yet.\nOn your phone, open NUauto in the Even app and type the code from:\n' +
  '  nuauto glasses pair\n(on your laptop). Tap to try again.'

export type Frame = {
  id: string
  screen: Screen | null
  cards: Card[] // review: the cards not decided yet
  card: number // review: the one shown (= cards.length: the end)
  page: number // the screen of the text (or card) shown: layout.pages
  more: boolean // review: more after these
  loading: boolean
  read: boolean // the text's last screen was shown (read_to_end)
}

type TalkOverlay = {
  kind: 'talk'
  talk: Talk
  by: 'hold' | 'tap' // let go of the hold / tap: done
  phase: 'opening' | 'listening' | 'ending' // the microphone turning on / sound coming / the last of it
  silent: boolean // no sound yet after MIC_WAIT_MS
  chunks: Uint8Array[]
  bytes: number
  started: number
  first: number // when the first and last sound came, and the last one's size (its rate, as timed here)
  last: number
  lastLen: number
  level: number // dB, for the top line's meter
  timers: ReturnType<typeof setTimeout>[]
  ticker: ReturnType<typeof setInterval> | null
}

type Overlay =
  | { kind: 'actions'; title: string; items: Item[] }
  | { kind: 'confirm'; title: string; items: Item[]; prev: Overlay | null }
  | { kind: 'notice'; title: string; text: string }
  | { kind: 'hold'; act: Act; armed: boolean; timers: ReturnType<typeof setTimeout>[] }
  | TalkOverlay

export type Problem = { kind: 'offline' | 'unpaired' | 'error'; text: string }

/** What the phone's page shows: the glasses' page, and what it needs to say about the app. */
export type View = {
  page: Page
  frame: string
  problem: Problem | null
  busy: boolean
  holding: boolean
  hold: string | null // what a hold would do on this screen (null: nothing)
  needsRead: boolean // the hold waits for the text to be read to its end
  talk: boolean // a hold on this screen talks (a voice answer)
  talking: boolean
  attention: Attention
  stale: boolean // the last read failed (the screen may be old)
}

const newFrame = (id: string): Frame =>
  ({ id, screen: null, cards: [], card: 0, page: 0, more: false, loading: false, read: false })

export class App {
  stack: Frame[] = [newFrame('home')]
  overlay: Overlay | null = null
  problem: Problem | null = null
  attention: Attention = null
  undo: { label: string; act: Act; until: number } | null = null
  busy = false
  stale = false // a background read failed: the top line says "offline"
  away = false // the glasses are off, or not worn: no reads
  covered = false // the OS's menu or exit dialog is over the app: drawing waits for it to close
  private deferred: { fresh: boolean } | 'head' | null = null
  stopped = false
  lastInput = 0
  listChangedAt = -Infinity // a list redrawn by a read (its highlight back on the first line), not by you
  newerServer = false
  private toastText = ''
  private toastTimer: ReturnType<typeof setTimeout> | null = null
  private pollTimer: ReturnType<typeof setTimeout> | null = null
  private failures = 0
  private decided = new Map<string, Card>()
  private paged = { text: '', pages: [' '] }
  private busyText = '' // what the top line says while busy (else "Sending...")
  private unsent: { talk: Talk; pcm: Uint8Array; rate: number | null } | null = null // a clip the homelab didn't get
  private strayAt = 0 // sound while nobody talks: the microphone was turned off then
  onChange: (v: View) => void = () => {}
  log: (msg: string) => void = () => {}
  alias = '' // the build's earlier address for the same homelab (http, before HTTPS): a key kept for it is used here
  private widgetTried = false // asked for the widget's token this run (after the first read that worked)

  constructor(private glasses: Glasses, public api: Api, private store: Store) {}

  get top(): Frame {
    return this.stack[this.stack.length - 1]
  }

  // ------------------------------------------------------------ starting, pairing

  async start(): Promise<void> {
    this.widgetTried = false
    this.api.key = (await this.store.get(keyName(this.api.base))) || null
    if (!this.api.key && this.alias && this.alias !== this.api.base) { // (the same homelab, now through HTTPS)
      this.api.key = (await this.store.get(keyName(this.alias))) || null
      if (this.api.key) await this.store.set(keyName(this.api.base), this.api.key)
    }
    this.stack = [newFrame('home')]
    this.overlay = null
    if (!this.api.key) return this.setProblem({ kind: 'unpaired', text: UNPAIRED_TEXT })
    this.render(true)
    await this.load(this.top, false)
  }

  /** The Dashboard widget's token (read-only; docs/GLASSES.md, WIDGET), kept in this app's storage, where the Even
   * app's widget reads it (widget/manifest.json). Asked once a run, after the first read that worked; refused (an
   * older homelab) or lost: the next run asks again. */
  private async linkWidget(): Promise<void> {
    try {
      const r = await this.api.act({ do: 'widget' })
      if (typeof r.token === 'string' && r.token && (await this.store.get(WIDGET)) !== r.token) {
        await this.store.set(WIDGET, r.token)
      }
    } catch (e) {
      this.log(`widget not linked: ${(e as Error)?.message || e}`)
    }
  }

  /** Pair with a code from `nuauto glasses pair` (the phone's page). Throws ApiError with the homelab's words. */
  async pair(code: string, name: string): Promise<string> {
    const r = await this.api.pair(code, name)
    await this.store.set(keyName(this.api.base), r.key)
    this.api.key = r.key
    this.problem = null
    await this.start()
    return r.name
  }

  async forget(): Promise<void> {
    await this.store.set(keyName(this.api.base), '')
    await this.store.set(WIDGET, '') // (its widget says it needs setup: Even's own words)
    this.api.key = null
    this.stack = [newFrame('home')]
    this.overlay = null
    this.setProblem({ kind: 'unpaired', text: UNPAIRED_TEXT })
  }

  stop(): void {
    this.stopped = true
    this.clearPoll()
    this.dropTalk()
  }

  /** The glasses' state: no reads while they are off or not worn; drawn again when they come back. */
  status(s: Status): void {
    const was = this.away
    this.away = !s.connected || s.wearing === false
    if (was && !this.away) {
      void this.glasses.redraw()
      void this.refresh()
    } else if (!was && this.away) {
      this.clearPoll()
      if (this.overlay?.kind === 'talk') this.endTalk(this.overlay, 'The glasses went away: nothing sent.')
    }
    this.emit()
  }

  /** The phone put the app away (its page hidden): talking stops, nothing sent (the WebView may be paused now). */
  hidden(): void {
    if (this.overlay?.kind === 'talk') this.endTalk(this.overlay, 'NUauto went to the background: nothing sent.')
  }

  /** Read the screen now (the phone's page came back, or the network did). */
  async refresh(): Promise<void> {
    if (this.stopped || !this.api.key) return
    if (this.problem) return this.load(this.top, false)
    if (this.overlay || this.busy) return
    await this.load(this.top, true)
  }

  // ------------------------------------------------------------ reading screens

  async load(f: Frame, quiet: boolean): Promise<void> {
    if (this.stopped) return
    f.loading = true
    let s: Screen
    try {
      s = await this.api.screen(f.id)
    } catch (e) {
      f.loading = false
      return this.failed(e, quiet)
    }
    f.loading = false
    this.failures = 0
    if (!this.widgetTried && this.api.key) {
      this.widgetTried = true
      void this.linkWidget()
    }
    const hadProblem = !!this.problem
    const wasStale = this.stale
    this.problem = null
    this.stale = false
    this.newerServer = (s.protocol || 0) > PROTOCOL
    this.attention = s.attention ?? null
    if (!this.stack.includes(f)) return this.schedule() // (you went elsewhere meanwhile)
    const changed = f.screen?.version !== s.version
    if (changed) this.apply(f, s)
    if (f === this.top && changed && quiet && s.kind === 'menu' && !this.overlay) this.listChangedAt = Date.now()
    if (f === this.top) {
      if (changed || hadProblem) this.render(!quiet || hadProblem)
      else if (wasStale || quiet) this.drawHead()
    }
    this.schedule()
  }

  private apply(f: Frame, s: Screen): void {
    const old = f.screen
    f.screen = s
    if (s.kind === 'deck') {
      const keep = f.cards[f.card]?.id
      f.cards = (s.cards || []).filter((c) => !this.decided.has(c.id))
      f.more = !!s.more
      const i = keep ? f.cards.findIndex((c) => c.id === keep) : -1
      f.card = i >= 0 ? i : 0
      if (i < 0) f.page = 0
    }
    if (!old || old.text !== s.text) {
      f.read = false // (a changed text must be read again: a Submit's list from its start)
      if (s.hold) f.page = 0
    }
    f.page = Math.min(f.page, this.pagesOf(f).length - 1)
  }

  /** The screens the frame's text (or card) is shown in, cut as layout.pages does. */
  pagesOf(f: Frame): string[] {
    const s = f.screen
    const c = s?.kind === 'deck' ? f.cards[f.card] : null
    const text = s?.kind === 'deck' ? (c ? c.text : this.deckEnd(f)) : s?.text || ' '
    if (this.paged.text !== text) this.paged = { text, pages: pages(text) }
    return this.paged.pages
  }

  private async loadMore(f: Frame): Promise<void> {
    if (f.loading || !f.more) return
    const atEnd = f.card >= f.cards.length
    f.loading = true
    if (atEnd && f === this.top) this.render(false)
    let s: Screen
    try {
      s = await this.api.screen(f.id, f.cards[f.cards.length - 1]?.id)
    } catch (e) {
      f.loading = false
      if (f === this.top && f.card >= f.cards.length) this.render(false)
      this.toast(e instanceof ApiError ? `More cards: ${e.message}` : 'Could not read more cards.')
      return
    }
    f.loading = false
    const have = new Set(f.cards.map((c) => c.id))
    const added = (s.cards || []).filter((c) => !have.has(c.id) && !this.decided.has(c.id))
    f.cards.push(...added)
    f.more = !!s.more && added.length > 0 // (nothing new: the list moved under us; Refresh starts over)
    if (f.screen) f.screen = { ...f.screen, title: s.title, total: s.total }
    if (f === this.top && !this.overlay && atEnd) this.render(true)
    else this.emit()
  }

  private failed(e: unknown, quiet: boolean): void {
    const err = e instanceof ApiError ? e : new ApiError('server', String((e as Error)?.message || e))
    this.log(`read failed: ${err.kind}: ${err.message}`)
    if (err.kind === 'unpaired') {
      this.clearPoll()
      return this.setProblem({ kind: 'unpaired', text: UNPAIRED_TEXT })
    }
    this.failures++
    if (quiet && !this.problem && this.top.screen && this.failures < 3) {
      this.stale = true // (a background read: the screen stays, the top line says so)
      this.drawHead()
      this.schedule()
      return
    }
    const offline = err.kind === 'offline' || err.kind === 'timeout'
    this.setProblem({
      kind: offline ? 'offline' : 'error',
      text: offline ? `${err.message}\nTrying again by itself. Tap: try now. Double tap: back.`
        : `${err.message}\nTap: try again. Double tap: back.`,
    })
  }

  private setProblem(p: Problem): void {
    this.problem = p
    if (this.overlay?.kind === 'hold') this.overlay.timers.forEach(clearTimeout)
    this.dropTalk()
    this.overlay = null
    this.busy = false
    this.render(true)
    this.schedule()
  }

  // ------------------------------------------------------------ polling

  private clearPoll(): void {
    if (this.pollTimer) clearTimeout(this.pollTimer)
    this.pollTimer = null
  }

  private schedule(seconds?: number): void {
    this.clearPoll()
    if (this.stopped || this.away || !this.api.key || this.problem?.kind === 'unpaired') return
    const s = seconds ?? (this.problem || this.stale
      ? BACKOFF_S[Math.min(Math.max(this.failures - 1, 0), BACKOFF_S.length - 1)]
      : this.top.screen?.poll || PING_S)
    this.pollTimer = setTimeout(() => void this.tick(), s * 1000)
  }

  private async tick(): Promise<void> {
    this.pollTimer = null
    if (this.stopped || this.away) return
    if (this.busy || this.overlay || Date.now() - this.lastInput < QUIET_MS) return this.schedule(QUIET_MS / 1000)
    const f = this.top
    if (this.problem) return this.load(f, false)
    if (f.screen?.poll || this.stale) return this.load(f, true)
    try {
      const s = await this.api.screen('ping')
      this.failures = 0
      this.stale = false
      this.setAttention(s.attention ?? null)
    } catch (e) {
      return this.failed(e, true)
    }
    this.schedule()
  }

  private setAttention(a: Attention): void {
    const before = JSON.stringify(this.attention)
    this.attention = a
    if (JSON.stringify(a) !== before) this.drawHead()
  }

  // ------------------------------------------------------------ drawing

  page(): Page {
    return { head: this.headText(), body: this.body(), foot: this.footText() }
  }

  private body(): Page['body'] {
    if (this.problem) return { kind: 'text', text: this.problem.text }
    const o = this.overlay
    if (o?.kind === 'notice') return { kind: 'text', text: o.text }
    if (o?.kind === 'talk') return { kind: 'text', text: talkText(o) }
    if (o && o.kind !== 'hold') return { kind: 'list', items: o.items.map(itemLine) }
    const f = this.top
    const s = f.screen
    if (!s) return { kind: 'text', text: 'Loading...' }
    if (s.kind === 'menu') return { kind: 'list', items: (s.items || []).map(itemLine) }
    const ps = this.pagesOf(f)
    return { kind: 'text', text: ps[Math.min(f.page, ps.length - 1)] }
  }

  /** The bottom line: what each gesture does on this screen (▲▼ swipe, ● tap, ●● double tap, ■ hold), and where you
   *  are in a long text. */
  footText(): string {
    const back = `●● ${this.stack.length > 1 ? 'back' : 'exit'}`
    const o = this.overlay
    if (o?.kind === 'hold') return o.armed ? 'Let go now: approve' : 'Keep holding...   any other touch: not approved'
    if (o?.kind === 'talk') {
      if (o.phase === 'ending') return ' '
      return `${o.by === 'hold' ? 'let go: done' : '● tap: done'}   ●● cancel`
    }
    if (this.problem) return `● tap: try again   ${back}`
    if (o?.kind === 'notice') return '● tap: go on'
    if (o?.kind === 'confirm') return '▲▼ move   ● tap: choose   ●● go back'
    if (o) return '▲▼ move   ● tap: choose   ●● close'
    const f = this.top
    const s = f.screen
    if (!s) return back
    if (s.kind === 'menu') return `▲▼ move   ● tap: choose   ${back}`
    const n = this.pagesOf(f).length
    const at = `${Math.min(f.page, n - 1) + 1}/${n}`
    const last = f.page >= n - 1
    const parts: string[] = []
    if (s.kind === 'deck') {
      if (f.card >= f.cards.length) parts.push(f.cards.length ? '▲ the cards' : '')
      else if (!last) parts.push(`▼ more ${at}`)
      else parts.push(n > 1 ? `▼ next job (${at})` : '▼ next job')
    } else if (n > 1) {
      parts.push(last ? `▲ ${at}` : `▼ ${s.hold && s.read_to_end && !this.isRead(f) ? 'read on' : 'more'} ${at}`)
    }
    if (s.kind === 'text' && s.hold && (!s.read_to_end || this.isRead(f))) parts.push(`■ hold 1 s: ${s.hold.label}`)
    else if (s.kind === 'text' && s.talk && !s.hold) parts.push('■ hold: talk')
    parts.push('● tap: actions', back)
    const line = parts.filter(Boolean).join('   ')
    return textWidth(line) <= LINE_PX ? line : line.replace('● tap: actions', '● actions') // (a hold's words need room)
  }

  private deckEnd(f: Frame): string {
    if (f.loading) return 'Loading more...'
    const tap = f.screen?.actions?.length ? 'the actions' : 'Refresh or Back'
    if (!f.cards.length) return `${f.screen?.empty || 'Nothing to review.'}\n\nTap for ${tap}.`
    return `That's the end of the list (${f.cards.length} left undecided).\nSwipe up to go back to them; tap for ${tap}.`
  }

  headText(): string {
    if (this.busy) return this.busyText || 'Sending...'
    const o = this.overlay
    if (o?.kind === 'hold') return o.armed ? 'Let go now to approve' : 'Keep holding...'
    if (o?.kind === 'talk') return talkHead(o)
    if (this.toastText) return this.toastText
    let title: string
    if (this.problem) {
      title = { unpaired: 'NUauto: not paired', offline: 'NUauto: offline', error: 'NUauto: not done' }[this.problem.kind]
    } else if (o) {
      title = o.title
    } else {
      title = this.frameTitle()
    }
    const a = this.attention
    const parts = []
    if (this.stale) parts.push('offline')
    if (a && a.count > 0 && !WAITING_FLOW.test(this.top.id) && !this.problem) parts.push(`● ${a.count} waiting`)
    if (this.newerServer && !this.problem) parts.push('update app')
    parts.push(title)
    return parts.join(' · ')
  }

  private frameTitle(): string {
    const f = this.top
    const s = f.screen
    if (!s) return 'NUauto'
    if (s.kind !== 'deck') return s.title
    const base = s.title.replace(/:\s*\d+$/, '')
    if (f.card >= f.cards.length) return `${base}: end`
    return `${base} ${f.card + 1}/${f.cards.length}${f.more ? '+' : ''}`
  }

  /** The top and bottom lines only (never the body: no redraw under your finger). */
  private drawHead(): void {
    if (this.covered) this.deferred = this.deferred ?? 'head'
    else {
      void this.glasses.head(this.headText()).catch((e) => this.log(`head: ${e}`))
      void this.glasses.foot(this.footText()).catch((e) => this.log(`foot: ${e}`))
    }
    this.emit()
  }

  render(fresh: boolean): void {
    if (this.covered) {
      this.deferred = { fresh: fresh || (typeof this.deferred === 'object' && !!this.deferred?.fresh) }
      this.emit()
      return
    }
    void this.glasses.show(this.page(), fresh).catch((e) => this.log(`draw: ${e}`))
    this.emit()
  }

  /** A word on the top line for TOAST_MS (or, too long for it, a notice you tap away), drawn now. */
  toast(text: string): void {
    const before = this.overlay
    this.say(text)
    if (this.overlay !== before) this.render(true)
    else this.drawHead()
  }

  /** toast without drawing (the caller draws the page once). */
  private say(text: string): void {
    const t = clip(text.replace(/\s+/g, ' ').trim(), 240)
    if (textWidth(t) > LINE_PX) {
      this.overlay = { kind: 'notice', title: 'NUauto', text: `${t}\n\nTap to go on.` }
      return
    }
    this.toastText = t
    if (this.toastTimer) clearTimeout(this.toastTimer)
    this.toastTimer = setTimeout(() => {
      this.toastText = ''
      this.toastTimer = null
      this.drawHead()
    }, TOAST_MS)
  }

  view(): View {
    const f = this.top
    const s = f.screen
    const textShown = !this.problem && !this.overlay && s?.kind === 'text'
    return {
      page: this.page(), frame: f.id, problem: this.problem, busy: this.busy, holding: this.overlay?.kind === 'hold',
      hold: textShown && s?.hold ? s.hold.label : null, needsRead: !!(textShown && s?.hold && s.read_to_end && !this.isRead(f)),
      talk: !!(textShown && s?.talk && !s.hold), talking: this.overlay?.kind === 'talk',
      attention: this.attention, stale: this.stale,
    }
  }

  private emit(): void {
    try {
      this.onChange(this.view())
    } catch (e) {
      this.log(`view: ${e}`)
    }
  }

  // ------------------------------------------------------------ gestures

  gesture(g: Gesture): void {
    if (this.stopped) return
    this.lastInput = Date.now()
    const touch = g.kind === 'tap' || g.kind === 'double' || g.kind === 'up' || g.kind === 'down' || g.kind === 'hold'
    if (touch && this.toastText) { // (you moved on: the top line says where you are again)
      this.toastText = ''
      if (this.toastTimer) clearTimeout(this.toastTimer)
      this.toastTimer = null
    }
    this.handle(g)
    if (touch) this.drawHead()
  }

  private handle(g: Gesture): void {
    if (g.kind === 'exit') return this.stop()
    if (g.kind === 'covered') {
      this.covered = true
      if (this.overlay?.kind === 'talk') this.endTalk(this.overlay, "Even's menu opened: nothing sent.")
      return
    }
    if (g.kind === 'uncovered') { // (the page was kept under the OS's layer: only what changed meanwhile is drawn)
      this.covered = false
      const d = this.deferred
      this.deferred = null
      if (d === 'head') this.drawHead()
      else if (d) this.render(d.fresh)
      return
    }
    if (g.kind === 'menu') return this.osMenu(g.item ?? 0)
    const o = this.overlay
    if (o?.kind === 'hold') return this.holdGesture(o, g)
    if (o?.kind === 'talk') return this.talkGesture(o, g)
    if (g.kind === 'release') return
    if (this.busy) return
    if (this.problem) {
      if (g.kind === 'tap') void this.load(this.top, false)
      else if (g.kind === 'double') this.back()
      return
    }
    if (o?.kind === 'notice') {
      if (g.kind === 'tap' || g.kind === 'double') this.closeOverlay()
      return
    }
    if (o) {
      if (g.kind === 'tap') {
        const it = this.pick(o.items, g)
        if (it) this.choose(it)
      } else if (g.kind === 'double') {
        this.closeOverlay()
      } else if (g.kind === 'hold') {
        this.toast('Close this list first (double tap).')
      }
      return
    }
    const f = this.top
    const s = f.screen
    if (g.kind === 'double') return this.back()
    if (!s) return
    if (s.kind === 'menu') {
      if (g.kind === 'tap') {
        const it = this.pick(s.items || [], g)
        if (it) this.choose(it)
      }
      return
    }
    if (s.kind === 'deck') {
      if (g.kind === 'tap') this.openActions(this.deckActions(f), this.frameTitle())
      else if (g.kind === 'down' || g.kind === 'up') this.turn(f, g.kind === 'down' ? 1 : -1)
      else if (g.kind === 'hold') this.toast('Tap for the actions.')
      return
    }
    if (g.kind === 'tap') this.openActions(s.actions?.length ? s.actions : [{ label: 'Back', local: 'back' }], s.title)
    else if (g.kind === 'down' || g.kind === 'up') this.turn(f, g.kind === 'down' ? 1 : -1)
    else if (g.kind === 'hold') this.startHold(f)
  }

  /** The item a list tap chose: by the line's name (the list may have changed under the tap), else its place. */
  private pick(items: Item[], g: Gesture): Item | null {
    if (Date.now() - this.listChangedAt < LIST_SETTLE_MS) { // (a highlight moves without a word: this tap may be meant
      this.toast('The list changed: tap again.') //          for the list before)
      return null
    }
    const shown = listItems(items.map(itemLine))
    let i = -1
    if (g.name !== undefined) {
      i = shown.indexOf(g.name)
      if (i < 0 && g.index !== undefined && g.index < shown.length &&
        (shown[g.index].startsWith(g.name) || g.name.startsWith(shown[g.index]))) i = g.index // (a name cut short)
      if (i < 0) {
        this.toast('The list changed: tap again.')
        return null
      }
    } else if (g.index !== undefined && g.index < shown.length) {
      i = g.index
    }
    if (i < 0 || !items[i]) {
      this.toast("Tap again (the glasses didn't say which line).")
      return null
    }
    return items[i]
  }

  choose(it: Item): void {
    if (it.local === 'cancel') {
      this.unsent = null
      return this.closeOverlay()
    }
    if (it.local === 'resend') { // (a clip the homelab didn't get, sent again)
      const u = this.unsent
      this.overlay = null
      this.unsent = null
      if (u) void this.sendClip(u.talk, u.pcm, u.rate)
      else this.render(true)
      return
    }
    if (it.local === 'back' || it.local === 'close') {
      this.overlay = null
      return this.back()
    }
    if (it.local === 'next') {
      this.overlay = null
      return this.moveCard(this.top, 1)
    }
    if (it.go) {
      this.overlay = null
      return this.open(it.go)
    }
    if (it.voice) {
      this.overlay = null
      return this.startTalk(it.voice, 'tap')
    }
    if (!it.act) return
    if (it.act.do === 'refresh') { // (nothing to send: read the screen again)
      this.overlay = null
      this.render(true)
      void this.load(this.top, false)
      return
    }
    if (it.confirm && this.overlay?.kind !== 'confirm') {
      const prev = this.overlay
      this.overlay = {
        kind: 'confirm', title: it.confirm, prev,
        items: [{ label: 'No, go back', local: 'cancel' }, { label: `Yes: ${it.label}`, act: it.act, icon: '√' }],
      }
      this.render(true)
      return
    }
    void this.send(it.act)
  }

  private openActions(items: Item[], title: string): void {
    this.overlay = { kind: 'actions', title, items }
    this.render(true)
  }

  private closeOverlay(): void {
    const o = this.overlay
    this.overlay = o?.kind === 'confirm' ? o.prev : null
    this.render(true)
  }

  open(id: string): void {
    const f = newFrame(id)
    this.stack.push(f)
    this.render(true)
    void this.load(f, false)
  }

  back(): void {
    if (this.overlay) return this.closeOverlay()
    if (this.stack.length > 1) {
      this.stack.pop()
      this.problem = null
      this.render(true)
      const f = this.top
      if (!f.screen || f.screen.poll) void this.load(f, true)
      else this.schedule()
      return
    }
    void this.glasses.exit().catch((e) => this.log(`exit: ${e}`)) // (the first screen: the OS asks "exit?")
  }

  private osMenu(item: number): void {
    if (this.overlay?.kind === 'hold') this.overlay.timers.forEach(clearTimeout)
    this.dropTalk()
    this.overlay = null
    if (item === MENU_HOME || item === MENU_WAITING) {
      this.stack = [this.stack[0]]
      this.problem = null
      if (item === MENU_WAITING) return this.open('waiting')
      this.render(true)
      void this.load(this.top, false)
    } else if (item === MENU_REFRESH) {
      this.render(true)
      void this.load(this.top, false)
    }
  }

  // ------------------------------------------------------------ review cards

  private deckActions(f: Frame): Item[] {
    const c = f.cards[f.card]
    const end: Item[] = f.screen?.actions?.length ? f.screen.actions // (the end of the cards: the homelab's: its Filter)
      : [{ label: 'Refresh', act: { do: 'refresh' } }, { label: 'Back', local: 'back' }]
    const items: Item[] = c ? [...c.actions] : [...end]
    if (this.undo && this.undo.until > Date.now()) {
      items.splice(c ? 3 : 1, 0, { label: this.undo.label, act: this.undo.act, icon: '◁' })
    }
    return items
  }

  private moveCard(f: Frame, d: number): void {
    if (f.screen?.kind !== 'deck') return
    const next = f.card + d
    if (next < 0) return this.toast('This is the first one.')
    if (next > f.cards.length) return // (already at the end)
    f.card = next
    f.page = 0
    this.render(false) // (a card's screens fit the glasses: replaced in place, no flicker)
    if (f.more && f.cards.length - f.card <= PREFETCH) void this.loadMore(f)
  }

  /** A job was decided: its card leaves every review list (and its Details screen closes). */
  private dropCard(id: string): void {
    for (const f of this.stack) {
      const i = f.screen?.kind === 'deck' ? f.cards.findIndex((c) => c.id === id) : -1
      if (i < 0) continue
      this.decided.set(id, f.cards[i])
      f.cards.splice(i, 1)
      if (f.card > i) f.card--
      else if (f.card === i) f.page = 0 // (the next card shows in its place)
    }
    if (this.top.id === `job/${id}` && this.stack.length > 1) this.stack.pop()
    const f = this.top
    if (f.screen?.kind === 'deck' && f.more && f.cards.length - f.card <= PREFETCH) void this.loadMore(f)
  }

  private undone(id: string): void {
    const c = this.decided.get(id)
    this.decided.delete(id)
    this.undo = null
    const f = this.top
    if (c && f.screen?.kind === 'deck' && !f.cards.some((x) => x.id === id)) {
      f.cards.splice(f.card, 0, c)
      f.page = 0
    }
  }

  // ------------------------------------------------------------ actions

  async send(act: Act): Promise<void> {
    if (this.busy) return
    this.busy = true
    this.drawHead()
    let r: ActResult
    try {
      r = await this.api.act(act)
    } catch (e) {
      this.busy = false
      return this.actFailed(e)
    }
    this.busy = false
    this.overlay = null
    if (r.undo) this.undo = { ...r.undo, until: Date.now() + UNDO_MS }
    if (r.done) this.dropCard(r.done)
    if (act.do === 'undo') this.undone(String(act.id || ''))
    if (r.back && this.stack.length > 1) this.stack.pop()
    if (r.reload) this.stack[this.stack.length - 1] = newFrame(this.top.id) // (Review's filters: its cards from the start)
    if (r.go) this.stack.push(newFrame(r.go))
    if (r.toast) this.say(r.toast)
    this.render(true)
    const f = this.top
    if (f.screen?.kind !== 'deck') void this.load(f, !!f.screen)
  }

  private actFailed(e: unknown): void {
    const err = e instanceof ApiError ? e : new ApiError('server', String((e as Error)?.message || e))
    this.log(`action failed: ${err.kind}: ${err.message}`)
    this.overlay = null
    if (err.kind === 'unpaired') return this.setProblem({ kind: 'unpaired', text: UNPAIRED_TEXT })
    const words = {
      refused: `Not done: ${err.message}`,
      timeout: 'No answer in time: checking what happened.',
      offline: 'Not confirmed: the homelab is out of reach.',
      server: `The homelab failed: ${err.message}`,
    }[err.kind as 'refused' | 'timeout' | 'offline' | 'server']
    this.say(words)
    this.render(true)
    if (err.kind !== 'offline') void this.load(this.top, true)
  }

  // ------------------------------------------------------------ approving a Submit: read it, then hold

  /** A swipe past a screen's end (or top): the text's next screen (or the one before); past a card's last, the next
   *  card (its first screen). The text's last screen shown: it was read. */
  private turn(f: Frame, d: number): void {
    const n = this.pagesOf(f).length
    const next = f.page + d
    if (next >= 0 && next < n) {
      f.page = next
      this.render(false) // (the text replaced in place: no flicker)
      if (next === n - 1) this.readToEnd(f)
      return
    }
    if (f.screen?.kind === 'deck') return this.moveCard(f, d)
    if (d > 0) this.readToEnd(f)
  }

  /** Whether the whole text was shown: its last screen was (or it has only one). */
  private isRead(f: Frame): boolean {
    return f.read || this.pagesOf(f).length <= 1
  }

  private readToEnd(f: Frame): void {
    const s = f.screen
    if (!s?.hold || !s.read_to_end || this.isRead(f)) return
    f.read = true
    this.toast('Now hold the ring 1 s, then let go.')
  }

  private startHold(f: Frame): void {
    const s = f.screen
    if (s?.talk && !s.hold) return this.startTalk(s.talk, 'hold')
    if (!s?.hold) return this.toast('Tap for the actions.')
    if (s.read_to_end && !this.isRead(f)) return this.toast('Read it all first: swipe down to the end.')
    const o: Overlay = { kind: 'hold', act: { ...s.hold.act, held: true }, armed: false, timers: [] }
    o.timers.push(setTimeout(() => {
      if (this.overlay !== o) return
      o.armed = true
      this.drawHead()
    }, HOLD_MS))
    o.timers.push(setTimeout(() => {
      if (this.overlay !== o) return
      this.overlay = null
      this.toast('Not approved: the glasses never said you let go.')
    }, HOLD_GIVE_UP_MS))
    this.overlay = o
    this.drawHead()
  }

  private holdGesture(o: Extract<Overlay, { kind: 'hold' }>, g: Gesture): void {
    if (g.kind === 'hold') return // (the same press, reported twice)
    o.timers.forEach(clearTimeout)
    this.overlay = null
    if (g.kind === 'release' && o.armed) {
      void this.send(o.act)
      return
    }
    this.toast(g.kind === 'release' ? 'Let go early: not approved. Hold a full second.' : 'Not approved.')
  }

  // ------------------------------------------------------------ voice answers: talk, let go, read it, Send

  /** Sound from the glasses' microphone (main.ts). Kept only while you talk: sound at any other time means it was left
   *  on, and it is turned off. */
  audio(pcm: Uint8Array): void {
    const o = this.overlay
    const now = Date.now()
    if (o?.kind !== 'talk') {
      if (now - this.strayAt > 2000) {
        this.strayAt = now
        this.log('sound with nobody talking: the microphone turned off')
        void this.glasses.mic(false)
      }
      return
    }
    if (!o.chunks.length) o.first = now
    o.chunks.push(pcm)
    o.bytes += pcm.length
    o.last = now
    o.lastLen = pcm.length
    o.level = Math.max(o.level - 6, peakDb(pcm))
    if (o.phase === 'opening') {
      o.phase = 'listening'
      this.render(false)
    }
  }

  private startTalk(t: Talk, by: 'hold' | 'tap'): void {
    if (this.busy) return
    const o: TalkOverlay = {
      kind: 'talk', talk: t, by, phase: 'opening', silent: false, chunks: [], bytes: 0, started: Date.now(), first: 0,
      last: 0, lastLen: 0, level: -100, timers: [], ticker: null,
    }
    this.overlay = o
    this.unsent = null
    o.timers.push(setTimeout(() => {
      if (this.overlay !== o) return
      this.say(`${TALK_MAX_MS / 1000} s: the most for one answer.`)
      this.stopTalk(o)
    }, TALK_MAX_MS))
    o.timers.push(setTimeout(() => {
      if (this.overlay !== o || o.bytes) return
      o.silent = true
      this.render(false)
    }, MIC_WAIT_MS))
    o.timers.push(setTimeout(() => {
      if (this.overlay === o && !o.bytes) this.endTalk(o, "The glasses' microphone sent no sound: nothing sent.")
    }, MIC_WAIT_MS * 2))
    o.ticker = setInterval(() => {
      if (this.overlay === o) this.drawHead()
    }, 500)
    this.render(false)
    void this.glasses.mic(true).then((ok) => {
      if (this.overlay !== o) { // (stopped meanwhile: off again)
        if (ok) void this.glasses.mic(false)
        return
      }
      if (!ok) this.endTalk(o, "The glasses' microphone didn't turn on (does NUauto have the microphone permission in "
        + 'the Even app?).', false)
    })
  }

  private talkGesture(o: TalkOverlay, g: Gesture): void {
    if (g.kind === 'double') return this.endTalk(o, 'Cancelled: nothing sent.')
    if (o.phase === 'ending') return
    if (g.kind === 'release' && o.by === 'hold') return this.stopTalk(o)
    if (g.kind === 'tap' && Date.now() - o.started >= TALK_GUARD_MS) return this.stopTalk(o)
    // (a swipe, or the same hold reported again: you are still talking)
  }

  private clearTalk(o: TalkOverlay): void {
    o.timers.forEach(clearTimeout)
    o.timers = []
    if (o.ticker) clearInterval(o.ticker)
    o.ticker = null
  }

  /** You are done: the last words come in for TALK_TAIL_MS, then the microphone turns off and the clip goes. */
  private stopTalk(o: TalkOverlay): void {
    if (o.phase === 'ending') return
    o.phase = 'ending'
    this.clearTalk(o)
    this.render(false)
    setTimeout(() => {
      if (this.overlay !== o) return
      void this.glasses.mic(false)
      this.overlay = null
      if (o.bytes / 2 / RATE * 1000 < TALK_MIN_MS) {
        this.say(o.bytes ? 'Too short: hold the ring, then talk.' : 'Nothing heard: hold the ring, then talk.')
        this.render(false)
        return
      }
      const span = o.last - o.first
      const rate = span >= RATE_SPAN_MS && o.chunks.length >= 3 ? (o.bytes - o.lastLen) / 2 / (span / 1000) : null
      void this.sendClip(o.talk, joinPcm(o.chunks, o.bytes), rate)
    }, TALK_TAIL_MS)
  }

  /** Talking ends with nothing sent (a cancel, a problem): why, on the top line. */
  private endTalk(o: TalkOverlay, why: string, micOff = true): void {
    if (this.overlay !== o) return
    this.clearTalk(o)
    this.overlay = null
    if (micOff) void this.glasses.mic(false)
    this.say(why)
    this.render(false)
  }

  /** Talking ends without a word (the app stops, another screen is forced). */
  private dropTalk(): void {
    const o = this.overlay
    if (o?.kind !== 'talk') return
    this.clearTalk(o)
    this.overlay = null
    void this.glasses.mic(false)
  }

  /** The clip to the homelab: it writes it down and answers with the screen that shows it (a new one replaces the
   *  one you were adding to). Out of reach: kept, to send again. */
  private async sendClip(t: Talk, pcm: Uint8Array, rate: number | null): Promise<void> {
    if (this.busy) return
    this.busy = true
    this.busyText = 'Writing it down...'
    const wait: Overlay = { kind: 'notice', title: 'NUauto', text: `Got it (${Math.round(pcm.length / 2 / RATE)} s).\n` +
      'Writing down what you said...' }
    this.overlay = wait
    this.render(false)
    let r: ActResult
    try {
      r = await this.api.voice(t, pcm, rate)
    } catch (e) {
      this.busy = false
      this.busyText = ''
      if (this.overlay === wait) this.overlay = null
      const err = e instanceof ApiError ? e : new ApiError('server', String((e as Error)?.message || e))
      this.log(`voice: ${err.kind}: ${err.message}`)
      if (err.kind === 'unpaired') return this.setProblem({ kind: 'unpaired', text: UNPAIRED_TEXT })
      if (err.kind === 'offline' || err.kind === 'timeout') {
        this.unsent = { talk: t, pcm, rate }
        this.overlay = {
          kind: 'actions', title: err.kind === 'offline' ? 'Not sent: no homelab' : 'No answer in time',
          items: [{ label: 'Send the recording again', local: 'resend' }, { label: 'Throw it away', local: 'cancel' }],
        }
        this.render(true)
        return
      }
      this.say(err.kind === 'refused' ? err.message : `The homelab failed: ${err.message}`)
      this.render(false)
      return
    }
    this.busy = false
    this.busyText = ''
    if (this.overlay === wait) this.overlay = null
    if (!r.go) {
      this.say(r.toast || 'Nothing came back: talk again.')
      this.render(false)
      return
    }
    if (this.top.id.startsWith('reply/') && this.stack.length > 1) this.stack.pop()
    this.open(r.go)
  }
}

/** What a list line starts with: the item's own icon, else one for what choosing it does. */
export function itemIcon(it: Item): string {
  if (it.icon) return it.icon
  if (it.local === 'back' || it.local === 'close' || it.local === 'cancel') return '◀'
  if (it.local === 'next') return '▼'
  if (it.voice) return '♪'
  if (it.go) return '▶'
  if (it.act?.do === 'refresh') return '○'
  return '●'
}

/** A list line as the glasses show it: its icon, then its label. */
export function itemLine(it: Item): string {
  return `${itemIcon(it)} ${it.label}`
}

function talkText(o: TalkOverlay): string {
  if (o.phase === 'ending') return 'Got it.'
  if (o.phase === 'opening') {
    return o.silent ? "No sound from the glasses' microphone yet...\n\nDouble tap: cancel." : "Turning the glasses' microphone on..."
  }
  const done = o.by === 'hold' ? 'Let go of the ring when you are done.' : 'Tap when you are done.'
  return `Listening: talk now.\n${done}\n\nDouble tap: cancel (nothing is sent).`
}

function talkHead(o: TalkOverlay): string {
  if (o.phase === 'ending') return 'Got it'
  if (o.phase === 'opening') return 'Microphone...'
  const s = Math.max(0, Math.floor((Date.now() - o.first) / 1000))
  const bars = Math.min(8, Math.max(0, Math.round((o.level + 50) / 6)))
  return `Listening ${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')} ${'|'.repeat(bars)}`
}

/** A frame's loudest sample, in dB below full scale. */
export function peakDb(pcm: Uint8Array): number {
  const v = new DataView(pcm.buffer, pcm.byteOffset, pcm.byteLength)
  let m = 0
  for (let i = 0; i + 1 < pcm.byteLength; i += 2) m = Math.max(m, Math.abs(v.getInt16(i, true)))
  return m ? 20 * Math.log10(m / 32768) : -100
}

/** The frames as one clip (whole 16-bit samples). */
export function joinPcm(chunks: Uint8Array[], n: number): Uint8Array {
  const out = new Uint8Array(n - (n % 2))
  let at = 0
  for (const c of chunks) {
    const take = Math.min(c.length, out.length - at)
    out.set(c.subarray(0, take), at)
    at += take
  }
  return out
}
