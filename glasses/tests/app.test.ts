// The app against a stub homelab, on FakeGlasses (no page: their state() says what the firmware would show).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Api } from '../src/api'
import { App, HOLD_GIVE_UP_MS, HOLD_MS, joinPcm, MIC_WAIT_MS, peakDb, PING_S, QUIET_MS, TALK_MAX_MS, UNDO_MS } from '../src/app'
import { FakeGlasses } from '../src/fake'
import { GestureFilter } from '../src/input'
import { MENU_HOME, MENU_WAITING } from '../src/layout'
import type { Act, Screen } from '../src/protocol'
import { WIDGET, type Store } from '../src/store'
import manifest from '../widget/manifest.json'

class MemStore implements Store {
  data = new Map<string, string>()
  async get(k: string) { return this.data.get(k) ?? null }
  async set(k: string, v: string) { if (v) this.data.set(k, v); else this.data.delete(k) }
}

type Reply = { status?: number; body: unknown } | 'offline' | 'hang'

const K2 = 'bbbbbbbbbbbbbbbb' // a session that waits for your answer (voice)
const S2 = `session/2/${K2}`
const replyScreen = (clip: string, said: string) => scr(`reply/2/${K2}/${clip}`, {
  title: 'Beta: your answer', poll: 10, text: `YOU SAID:\n${said}\n\nTap: Send it to the assistant.`,
  talk: { slot: 2, key: K2, clip }, actions: [
    { label: 'Send it', act: { do: 'session', op: 'reply', slot: 2, key: K2, clip } },
    { label: 'Say it again', voice: { slot: 2, key: K2 } },
    { label: 'Add more', voice: { slot: 2, key: K2, clip } },
    { label: 'Cancel: send nothing', local: 'back' }] })

const LONG = Array.from({ length: 40 }, (_, i) => `Guess ${i + 1}: answered "maybe" to a question about the job.`).join('\n')

function scr(id: string, s: Partial<Screen>): Screen {
  const base = { id, title: id, kind: 'text' as const, poll: 0, protocol: 1, ...s }
  return { ...base, version: JSON.stringify(base).length + ':' + JSON.stringify(base).slice(0, 40), attention: null } as Screen
}

class Homelab {
  posts: Act[] = []
  postCalls = 0 // every POST that reached the "network", answered or not
  clips: { query: Record<string, string>; bytes: number; type: string }[] = [] // voice clips, answered or not
  clipGo = [`reply/2/${K2}/cccccccccccc`, `reply/2/${K2}/dddddddddddd`] // what the next clips go to
  gets: string[] = []
  widgetAsks = 0 // the app's {do: 'widget'} (its Dashboard widget's token): apart from the actions and their counts
  widgetReply: Reply = { body: { token: 'wtok-0123456789abcdef0123' } }
  next: Reply[] = [] // the next replies, before anything else (not the widget's)
  filterDecks: Record<string, Screen> = {} // do: 'filter': review/nuworks becomes the deck kept for its "only"
  attention: Screen['attention'] = null
  screens: Record<string, Screen> = {
    home: scr('home', { title: 'NUauto · 5/11 wk · 7/99', kind: 'menu', poll: 20, items: [
      { label: 'Waiting on you (1)', go: 'waiting' }, { label: 'Review co-ops (3)', go: 'review/nuworks' },
      { label: 'Today', go: 'today' }, { label: 'Refresh', act: { do: 'refresh' } }] }),
    today: scr('today', { title: 'Today', text: 'This week: 5 of 11 sent', actions: [{ label: 'Back', local: 'back' }], poll: 60 }),
    'review/nuworks': scr('review/nuworks', { title: 'Review co-ops: 3', kind: 'deck', total: 3, more: false, cards:
      ['c1', 'c2', 'c3'].map((id) => ({ id, title: `Co ${id}`, text: `Company ${id}\nA job`, actions: [
        { label: 'Approve', act: { do: 'decide', id, source: 'nuworks', decision: 'approve' } },
        { label: 'Not for me', act: { do: 'decide', id, source: 'nuworks', decision: 'no' } },
        { label: 'Skip for now', local: 'next' }, { label: 'Details', go: `job/${id}` },
        { label: 'Back to the list', local: 'close' }] })) }),
    waiting: scr('waiting', { title: 'Waiting on you: 1', kind: 'menu', poll: 5, items: [
      { label: 'Acme: approve submit?', go: 'session/1/abcdef0123456789' }] }),
    'session/1/abcdef0123456789': scr('session/1/abcdef0123456789', { title: 'Acme: approve submit?', poll: 4,
      text: 'Acme Robotics\nIt wants to submit.', actions: [
        { label: 'Review and approve submit', go: 'submit/1/abcdef0123456789' },
        { label: 'End: not submitted', act: { do: 'session', op: 'end_no', slot: 1, key: 'abcdef0123456789' },
          confirm: 'End it: Acme not submitted?' },
        { label: 'Back', local: 'back' }] }),
    'submit/1/abcdef0123456789': scr('submit/1/abcdef0123456789', { title: 'Approve submit? Acme', poll: 4,
      text: `IT WILL: click Submit\nON: acme.example/apply\n\n${LONG}\n\nRead to here? Now hold the ring.`,
      read_to_end: true, hold: { label: 'approve the submit', act: { do: 'session', op: 'approve', slot: 1,
        key: 'abcdef0123456789', id: 'q1' } }, actions: [{ label: 'Back', local: 'back' }] }),
    [S2]: scr(S2, { title: 'Beta: answer it', poll: 4, talk: { slot: 2, key: K2 },
      text: 'Beta Corp\nIt needs your answer: hold the ring and talk, let go when done.\n\nYour earliest start date?',
      actions: [{ label: 'Answer by voice', voice: { slot: 2, key: K2 } },
        { label: 'End: not submitted', act: { do: 'session', op: 'end_no', slot: 2, key: K2 }, confirm: 'End it?' },
        { label: 'Back', local: 'back' }] }),
    [`reply/2/${K2}/cccccccccccc`]: replyScreen('cccccccccccc', 'January sixth.'),
    [`reply/2/${K2}/dddddddddddd`]: replyScreen('dddddddddddd', 'January sixth, and no sponsorship.'),
  }

  fetch = async (url: string, init: RequestInit): Promise<Response> => {
    const u = new URL(url)
    const headers = (init.headers ?? {}) as Record<string, string>
    const raw = init.body instanceof ArrayBuffer
    const body = init.body && !raw ? JSON.parse(String(init.body)) : undefined
    const widget = (body as Act | undefined)?.do === 'widget'
    if (init.method === 'POST' && !widget) this.postCalls++
    if (raw) {
      this.clips.push({ query: Object.fromEntries(u.searchParams), bytes: (init.body as ArrayBuffer).byteLength,
        type: headers['Content-Type'] })
    }
    const r = this.next.length && !widget ? this.next.shift()!
      : raw ? { body: { go: this.clipGo.shift() } } : this.reply(init.method ?? 'GET', u, body, headers)
    if (r === 'offline') throw new TypeError('Failed to fetch')
    if (r === 'hang') {
      return new Promise((_, reject) => init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))))
    }
    return new Response(JSON.stringify(r.body), { status: r.status ?? 200 })
  }

  private reply(method: string, u: URL, body: Record<string, unknown> | undefined, headers: Record<string, string>): Reply {
    if (u.pathname === '/api/glasses/pair') {
      return String(body?.code).replace(/[^A-Za-z0-9]/g, '').toUpperCase() === 'ABCDEFGH'
        ? { body: { key: 'k1', name: body?.name, protocol: 1 } } : { status: 409, body: { error: 'That code is wrong.' } }
    }
    if (headers.Authorization !== 'Bearer k1') return { status: 403, body: { error: 'Not paired.', pair: true } }
    if (method === 'GET') {
      const id = u.searchParams.get('id') ?? ''
      this.gets.push(id)
      if (id === 'ping') return { body: { ...scr('ping', {}), attention: this.attention } }
      const s = this.screens[id]
      return s ? { body: { ...s, attention: this.attention } } : { status: 404, body: { error: 'Not found.' } }
    }
    if (headers['X-NUauto'] !== '1') return { status: 403, body: { error: 'no header' } }
    if ((body as Act).do === 'widget') {
      this.widgetAsks++
      return this.widgetReply
    }
    this.posts.push(body as Act)
    const b = body as Act
    if (b.do === 'decide') {
      return { body: { toast: `${b.decision === 'approve' ? 'Approved' : 'Not for me'}: Co ${b.id}`, done: b.id,
        undo: { label: `Undo: Co ${b.id}`, act: { do: 'undo', id: b.id, row: 17 } } } }
    }
    if (b.do === 'undo') return { body: { toast: 'Undone.' } }
    if (b.do === 'filter') {
      const deck = this.filterDecks[JSON.stringify(b.only)]
      if (deck) this.screens['review/nuworks'] = deck
      return { body: { toast: `Showing: ${(b.only as string[]).join(', ') || 'all'}`, back: true, reload: true } }
    }
    if (b.do === 'session' && b.op === 'approve') {
      return b.held ? { body: { toast: 'Approved.', back: true } } : { status: 409, body: { error: 'Approving takes a hold.' } }
    }
    if (b.do === 'session' && b.op === 'reply') return { body: { toast: 'Sent to the assistant.', back: true } }
    if (b.do === 'session') return { body: { toast: 'Ended.', back: true } }
    return { status: 409, body: { error: 'Unknown action.' } }
  }
}

let lab: Homelab
let glasses: FakeGlasses
let store: MemStore
let app: App

const settle = () => vi.advanceTimersByTimeAsync(0)
// (items: a list's lines without their icons, app.itemIcon, as the tests name them; lines: as drawn)
const state = () => {
  const s = glasses.state()
  return { ...s, lines: s.items, items: s.items.map((x) => x.replace(/^\S+ /, '')) }
}
async function press(...keys: ('tap' | 'double' | 'up' | 'down' | 'hold' | 'release')[]) {
  for (const k of keys) {
    glasses.press(k)
    await vi.advanceTimersByTimeAsync(400) // (past the filter's wait and dedupe)
  }
}
async function choose(label: string) {
  const items = state().items
  const i = items.indexOf(label)
  expect(items, `"${label}" on the list`).toContain(label)
  while (glasses.selected < i) await press('down')
  while (glasses.selected > i) await press('up')
  await press('tap')
}

async function boot(paired = true) {
  lab = new Homelab()
  glasses = new FakeGlasses(null)
  store = new MemStore()
  if (paired) await store.set('nuauto.key@http://lab:8766', 'k1')
  app = new App(glasses, new Api('http://lab:8766', null, lab.fetch), store)
  const filter = new GestureFilter((g) => app.gesture(g))
  glasses.onGesture((g) => filter.push(g, glasses.page?.body.kind === 'list'))
  glasses.onStatus((s) => app.status(s))
  glasses.onAudio((pcm) => app.audio(pcm))
  await app.start()
  await settle()
}

beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  app?.stop()
  vi.useRealTimers()
})

describe('pairing', () => {
  it('unpaired: says how to pair; a double tap opens the exit dialog', async () => {
    await boot(false)
    expect(state().head).toBe('NUauto: not paired')
    expect(state().text).toContain('nuauto glasses pair')
    await press('double')
    expect(state().exitDialog).toBe(true)
  })

  it('a wrong code says so; the right one (any case, dashes) pairs and shows home', async () => {
    await boot(false)
    await expect(app.pair('zzzz-zzzz', 'G2')).rejects.toThrow('That code is wrong.')
    await app.pair('abcd-efgh', 'G2')
    await settle()
    expect(store.data.get('nuauto.key@http://lab:8766')).toBe('k1')
    expect(state().kind).toBe('list')
    expect(state().items[0]).toBe('Waiting on you (1)')
  })

  it('a key belongs to the address it was paired with (the demo page and the homelab never mix)', async () => {
    await boot()
    app.stop()
    const other = new App(new FakeGlasses(null), new Api('http://demo:8767', null, lab.fetch), store)
    await other.start()
    expect(other.problem?.kind).toBe('unpaired')
    expect(other.api.key).toBe(null)
    other.stop()
  })

  it('a key the homelab no longer knows: back to "not paired", and no more reads', async () => {
    await boot()
    lab.next.push({ status: 403, body: { error: 'Not paired.', pair: true } })
    await choose('Today')
    expect(state().head).toBe('NUauto: not paired')
    const n = lab.gets.length
    await vi.advanceTimersByTimeAsync(120_000)
    expect(lab.gets.length).toBe(n)
  })
})

describe('review cards', () => {
  beforeEach(async () => {
    await boot()
    await choose('Review co-ops (3)')
  })

  it('shows the first card; swipes move between cards, and say where the list starts and ends', async () => {
    expect(state().head).toBe('Review co-ops 1/3')
    expect(state().text).toContain('Company c1')
    const calls = state().calls.length
    await press('down')
    expect(state().text).toContain('Company c2')
    expect(state().calls.slice(calls)).not.toContain('rebuild') // (the next card replaced in place: no flicker)
    await press('up', 'up')
    expect(state().text).toContain('Company c1')
    expect(state().head).toBe('This is the first one.')
    await press('down', 'down', 'down')
    expect(state().head).toBe('Review co-ops: end')
    await press('tap')
    expect(state().items).toEqual(['Refresh', 'Back'])
  })

  it('a long card: a screen at a time, then the next card; up from its first screen goes to the card before', async () => {
    const deck = lab.screens['review/nuworks']
    lab.screens['review/nuworks'] = { ...deck, version: 'v2', cards: deck.cards!.map((c) => c.id === 'c2' ? { ...c, text: LONG } : c) }
    await press('double')
    await choose('Review co-ops (3)')
    await press('down')
    expect(state().head).toBe('Review co-ops 2/3')
    expect(state().text).toMatch(/^Guess 1: /)
    expect(state().foot).toMatch(/^▼ more 1\/\d+   ● tap: actions   ●● back$/)
    const n = Number(/1\/(\d+)/.exec(state().foot)![1])
    for (let i = 2; i <= n; i++) await press('down')
    expect(state().text).toMatch(/Guess 40: /)
    expect(state().foot).toBe(`▼ next job (${n}/${n})   ● tap: actions   ●● back`)
    await press('down')
    expect(state().text).toContain('Company c3')
    await press('up')
    expect(state().text).toMatch(/^Guess 1: /) // (the card before, from its start)
    await press('up')
    expect(state().text).toContain('Company c1')
  })

  it('approve: one action, the toast, the next card; Undo for a minute brings it back', async () => {
    await press('tap')
    expect(state().items).toEqual(['Approve', 'Not for me', 'Skip for now', 'Details', 'Back to the list'])
    await choose('Approve')
    expect(lab.posts).toEqual([{ do: 'decide', id: 'c1', source: 'nuworks', decision: 'approve' }])
    expect(state().head).toBe('Approved: Co c1')
    expect(state().text).toContain('Company c2')
    expect(state().calls.filter((c) => c === 'rebuild').length).toBeGreaterThan(0)
    await press('tap')
    expect(state().items[3]).toBe('Undo: Co c1')
    await choose('Undo: Co c1')
    expect(lab.posts[1]).toEqual({ do: 'undo', id: 'c1', row: 17 })
    expect(state().text).toContain('Company c1')
    await vi.advanceTimersByTimeAsync(UNDO_MS)
    await press('tap')
    expect(state().items).not.toContain('Undo: Co c1')
  })

  it('one touch reported twice approves once', async () => {
    glasses.dupes = true
    await press('tap')
    await press('tap')
    expect(lab.posts.length).toBe(1)
  })

  it('Skip for now and Back to the list', async () => {
    await press('tap')
    await choose('Skip for now')
    expect(state().text).toContain('Company c2')
    await press('tap')
    await choose('Back to the list')
    expect(state().items[1]).toBe('Review co-ops (3)')
  })

  it('a refused action shows the homelab words and sends nothing again', async () => {
    lab.next.push({ status: 409, body: { error: 'That job is gone.' } })
    await press('tap', 'tap')
    expect(state().head).toBe('Not done: That job is gone.')
    expect(lab.posts.length).toBe(0)
  })

  it('an action with no answer in time: read again, never sent again', async () => {
    lab.next.push('hang')
    await press('tap', 'tap')
    await vi.advanceTimersByTimeAsync(9000)
    expect(state().head).toBe('No answer in time: checking what happened.')
    await vi.advanceTimersByTimeAsync(60_000)
    expect(lab.postCalls).toBe(1) // (sent once; never again by itself)
    expect(lab.gets.filter((id) => id === 'review/nuworks').length).toBe(2) // (read again instead)
  })
})

describe('review filters', () => {
  const pick = { label: 'Filter: all', go: 'filter/nuworks', icon: '▽' }
  const deckOf = (ids: string[], title: string) => scr('review/nuworks', {
    title, kind: 'deck', total: ids.length, more: false,
    empty: 'No co-ops to review match Data / ML (3 without filters).',
    actions: [pick, { label: 'Refresh', act: { do: 'refresh' } }, { label: 'Back', local: 'back' }],
    cards: ids.map((id) => ({ id, title: `Co ${id}`, text: `Company ${id}\nA job`, actions: [
      { label: 'Approve', act: { do: 'decide', id, source: 'nuworks', decision: 'approve' } },
      { label: 'Skip for now', local: 'next' }, pick, { label: 'Back to the list', local: 'close' }] })),
  })
  const only = (keys: string[]) => ({ do: 'filter', source: 'nuworks', only: keys })

  beforeEach(async () => {
    await boot()
    lab.screens['review/nuworks'] = deckOf(['c1', 'c2', 'c3'], 'Review co-ops: 3')
    lab.screens['filter/nuworks'] = scr('filter/nuworks', { title: 'Filter co-ops: all 3', kind: 'menu', items: [
      { label: 'Software (1)', icon: '□', act: only(['cat:software']) },
      { label: 'Data / ML (1)', icon: '□', act: only(['cat:data_ml']) }] })
    lab.filterDecks = { '["cat:software"]': deckOf(['c3'], 'Co-ops · Software: 1'),
      '["cat:data_ml"]': deckOf([], 'Co-ops · Data / ML: 0') }
    await choose('Review co-ops (3)')
  })

  it('a filter: sent once, then the cards are read again from the first, in the place of the old ones', async () => {
    await press('down')
    expect(state().head).toBe('Review co-ops 2/3')
    await press('tap')
    expect(state().items).toEqual(['Approve', 'Skip for now', 'Filter: all', 'Back to the list'])
    expect(state().lines[2]).toBe('▽ Filter: all')
    await choose('Filter: all')
    expect(state().head).toBe('Filter co-ops: all 3')
    expect(state().lines).toEqual(['□ Software (1)', '□ Data / ML (1)'])
    const reads = lab.gets.filter((id) => id === 'review/nuworks').length
    await choose('Software (1)')
    expect(lab.posts).toEqual([only(['cat:software'])])
    expect(lab.gets.filter((id) => id === 'review/nuworks').length).toBe(reads + 1)
    expect(state().head).toBe('Showing: cat:software')
    expect(state().text).toContain('Company c3')
    await vi.advanceTimersByTimeAsync(5000)
    expect(state().head).toBe('Co-ops · Software 1/1')
    await press('double') // (the filtered cards took the old ones' place: back goes home)
    expect(state().items).toContain('Review co-ops (3)')
  })

  it('nothing left after a filter: says so, and its actions offer the filter again', async () => {
    await press('tap')
    await choose('Filter: all')
    await choose('Data / ML (1)')
    expect(state().text).toBe('No co-ops to review match Data / ML (3 without filters).\n\nTap for the actions.')
    await press('tap')
    expect(state().items).toEqual(['Filter: all', 'Refresh', 'Back'])
    await choose('Filter: all')
    expect(state().head).toBe('Filter co-ops: all 3')
  })
})

describe('icons and the bottom line', () => {
  it("a list's lines start with an icon for what they do; the foot says what each gesture does", async () => {
    await boot()
    expect(state().lines).toEqual(['▶ Waiting on you (1)', '▶ Review co-ops (3)', '▶ Today', '○ Refresh'])
    expect(state().foot).toBe('▲▼ move   ● tap: choose   ●● exit') // (the first screen: a double tap exits)
    await choose('Review co-ops (3)')
    expect(state().foot).toBe('▼ next job   ● tap: actions   ●● back')
    await press('tap')
    expect(state().lines).toEqual(['● Approve', '● Not for me', '▼ Skip for now', '▶ Details', '◀ Back to the list'])
    expect(state().foot).toBe('▲▼ move   ● tap: choose   ●● close')
    await press('double')
    await press('double')
    const home = lab.screens.home
    lab.screens.home = { ...home, version: 'v2', items: [{ label: 'Approve it', act: { do: 'x' }, icon: '★' }, ...home.items!] }
    await app.refresh()
    await settle()
    expect(state().lines[0]).toBe('★ Approve it') // (the homelab's own icon)
    await vi.advanceTimersByTimeAsync(2000) // (a list a read redrew takes no tap for a moment)
    await choose('Waiting on you (1)')
    await choose('Acme: approve submit?')
    await press('tap')
    await choose('End: not submitted')
    expect(state().lines).toEqual(['◀ No, go back', '√ Yes: End: not submitted'])
    expect(state().foot).toBe('▲▼ move   ● tap: choose   ●● go back')
  })

  it('the hold says so in the foot while you hold', async () => {
    await boot()
    const s = lab.screens['submit/1/abcdef0123456789']
    lab.screens['submit/1/abcdef0123456789'] = { ...s, text: 'IT WILL: click Submit', version: 'v2' }
    await choose('Waiting on you (1)')
    await choose('Acme: approve submit?')
    await press('tap')
    await choose('Review and approve submit')
    expect(state().foot).toBe('■ hold 1 s: approve the submit   ● tap: actions   ●● back')
    glasses.press('hold')
    await vi.advanceTimersByTimeAsync(100)
    expect(state().foot).toBe('Keep holding...   any other touch: not approved')
    await vi.advanceTimersByTimeAsync(HOLD_MS)
    expect(state().foot).toBe('Let go now: approve')
  })
})

describe('approving a Submit', () => {
  beforeEach(async () => {
    await boot()
    await choose('Waiting on you (1)')
    await choose('Acme: approve submit?')
    await press('tap')
    await choose('Review and approve submit')
  })

  const toEnd = async () => { // (a screen at a time, to the last: "n/n" in the foot)
    for (let i = 0; i < 40 && !(state().atEnd && /\b(\d+)\/\1\b/.test(state().foot)); i++) await press('down')
  }

  it('the hold waits until the text was read to its end', async () => {
    await press('hold')
    expect(state().head).toBe('Read it all first: swipe down to the end.')
    await press('release')
    await toEnd()
    expect(state().head).toBe('Now hold the ring 1 s, then let go.')
  })

  it('hold a second, then let go: approved once, with held; back to the session', async () => {
    await toEnd()
    glasses.press('hold')
    await vi.advanceTimersByTimeAsync(100)
    expect(state().head).toBe('Keep holding...')
    await vi.advanceTimersByTimeAsync(HOLD_MS)
    expect(state().head).toBe('Let go now to approve')
    expect(lab.posts.length).toBe(0)
    glasses.press('release')
    await settle()
    expect(lab.posts).toEqual([{ do: 'session', op: 'approve', slot: 1, key: 'abcdef0123456789', id: 'q1', held: true }])
    expect(state().head).toBe('Approved.')
    expect(state().text).toContain('It wants to submit.')
  })

  it('letting go early approves nothing', async () => {
    await toEnd()
    glasses.press('hold')
    await vi.advanceTimersByTimeAsync(HOLD_MS / 2)
    glasses.press('release')
    await settle()
    expect(lab.posts.length).toBe(0)
    expect(state().head).toContain('Let go early')
  })

  it('a "let go" that never comes approves nothing', async () => {
    await toEnd()
    glasses.press('hold')
    await vi.advanceTimersByTimeAsync(HOLD_GIVE_UP_MS + 100)
    expect(lab.posts.length).toBe(0)
    expect(state().head).toBe('Not approved: the glasses never said you let go.')
  })

  it('a long text shows a screen at a time: down the next, up the one before; the last one says so', async () => {
    expect(state().text).toMatch(/^IT WILL: click Submit/)
    expect(state().foot).toMatch(/^▼ read on 1\/\d+   ● tap: actions   ●● back$/) // (no hold until it is read)
    const n = Number(/1\/(\d+)/.exec(state().foot)![1])
    const calls = state().calls.length
    await press('down')
    expect(state().foot).toMatch(new RegExp(`^▼ read on 2/${n} `))
    expect(state().calls.slice(calls)).not.toContain('rebuild') // (replaced in place: no flicker)
    expect(state().calls.slice(calls)).toContain('foot')
    await press('up')
    expect(state().foot).toMatch(/^▼ read on 1\//)
    await press('up') // (the first already: nothing)
    expect(state().foot).toMatch(/^▼ read on 1\//)
    await toEnd()
    expect(state().text).toMatch(/Read to here\? Now hold the ring.$/)
    expect(state().foot).toBe(`▲ ${n}/${n}   ■ hold 1 s: approve the submit   ● actions   ●● back`) // (no room for "tap:")
  })

  it('a short Submit list (one screen) needs no reading first', async () => {
    const s = lab.screens['submit/1/abcdef0123456789']
    lab.screens['submit/1/abcdef0123456789'] = { ...s, text: 'IT WILL: click Submit\nTo approve: hold the ring.', version: 'v2' }
    await vi.advanceTimersByTimeAsync(5000)
    expect(state().text).toBe('IT WILL: click Submit\nTo approve: hold the ring.')
    glasses.press('hold')
    await vi.advanceTimersByTimeAsync(HOLD_MS + 100)
    expect(state().head).toBe('Let go now to approve')
    glasses.press('release')
    await settle()
    expect(lab.posts.length).toBe(1)
  })

  it('a changed text must be read again', async () => {
    await toEnd()
    const s = lab.screens['submit/1/abcdef0123456789']
    lab.screens['submit/1/abcdef0123456789'] = { ...s, text: `${s.text}\nOne more guess.`, version: 'v2' }
    await vi.advanceTimersByTimeAsync(5000)
    await press('hold')
    expect(state().head).toBe('Read it all first: swipe down to the end.')
  })
})

describe('sessions', () => {
  it('an End with a Yes / No: No goes back to the actions, Yes sends it once', async () => {
    await boot()
    await choose('Waiting on you (1)')
    await choose('Acme: approve submit?')
    await press('tap')
    await choose('End: not submitted')
    expect(state().head).toBe('End it: Acme not submitted?')
    expect(state().items).toEqual(['No, go back', 'Yes: End: not submitted'])
    await choose('No, go back')
    expect(state().items[0]).toBe('Review and approve submit')
    await choose('End: not submitted')
    await choose('Yes: End: not submitted')
    expect(lab.posts).toEqual([{ do: 'session', op: 'end_no', slot: 1, key: 'abcdef0123456789' }])
    expect(state().items[0]).toBe('Acme: approve submit?') // (back to the list)
  })
})

describe('reading and drawing', () => {
  it('an unchanged screen is not drawn again; a changed one is; never under an open list', async () => {
    await boot()
    const calls = () => state().calls.length
    const n = calls()
    await vi.advanceTimersByTimeAsync(21_000)
    expect(calls()).toBe(n)
    lab.screens.home = { ...lab.screens.home, items: [{ label: 'Today', go: 'today' }], version: 'v2' }
    await vi.advanceTimersByTimeAsync(21_000)
    expect(state().items).toEqual(['Today'])
    await press('double') // (the root: the exit dialog)
    expect(state().exitDialog).toBe(true)
  })

  it('no redraw within QUIET_MS of a touch', async () => {
    await boot()
    lab.screens.home = { ...lab.screens.home, items: [{ label: 'Today', go: 'today' }], version: 'v2' }
    await vi.advanceTimersByTimeAsync(19_500)
    glasses.press('down') // (moves the highlight: no event; then a touch the app hears)
    glasses.press('down')
    glasses.press('down')
    glasses.press('down')
    await vi.advanceTimersByTimeAsync(600)
    expect(state().items.length).toBe(4)
    await vi.advanceTimersByTimeAsync(QUIET_MS + 100)
    expect(state().items).toEqual(['Today'])
  })

  it('what waits on you shows on every top line', async () => {
    await boot()
    await choose('Review co-ops (3)')
    lab.attention = { count: 2, text: 'Acme: approve submit?' }
    await vi.advanceTimersByTimeAsync(PING_S * 1000 + 100)
    expect(state().head).toBe('● 2 waiting · Review co-ops 1/3')
  })

  it('offline when opening a screen: says so, tries again by itself, recovers', async () => {
    await boot()
    lab.next.push('offline', 'offline')
    await choose('Today')
    expect(state().head).toBe('NUauto: offline')
    expect(state().text).toContain("Can't reach the homelab")
    await vi.advanceTimersByTimeAsync(2100) // (2 s: the second failure)
    await vi.advanceTimersByTimeAsync(4100)
    expect(state().text).toContain('This week: 5 of 11 sent')
  })

  it('a background read that fails keeps the screen, says "offline" up top', async () => {
    await boot()
    lab.next.push('offline')
    await vi.advanceTimersByTimeAsync(20_100)
    expect(state().head).toBe('offline · NUauto · 5/11 wk · 7/99')
    expect(state().items[0]).toBe('Waiting on you (1)')
    await vi.advanceTimersByTimeAsync(2100)
    expect(state().head).toBe('NUauto · 5/11 wk · 7/99')
  })

  it('a tap that names its line takes that line, wherever it is now', async () => {
    await boot()
    glasses.names = true
    await choose('Today')
    expect(app.top.id).toBe('today')
  })

  it('a tap on a line that is no longer there does nothing', async () => {
    await boot()
    app.gesture({ kind: 'tap', index: 1, name: 'Review internships (4)' })
    await settle()
    expect(state().head).toBe('The list changed: tap again.')
    expect(app.top.id).toBe('home')
  })

  it('nothing is drawn under the OS menu; its choice shows when it closes', async () => {
    await boot()
    await choose('Today')
    glasses.layer(true)
    const n = state().calls.length
    app.gesture({ kind: 'menu', item: MENU_WAITING })
    await settle()
    expect(state().calls.length).toBe(n)
    expect(state().text).toContain('This week')
    glasses.layer(false)
    await settle()
    expect(state().items).toEqual(['Acme: approve submit?'])
  })

  it('a tap just after a read redrew the list is not taken (its highlight went back to the top)', async () => {
    await boot()
    lab.screens.home = { ...lab.screens.home, items: [{ label: 'Today', go: 'today' }, ...(lab.screens.home.items ?? [])], version: 'v2' }
    await vi.advanceTimersByTimeAsync(20_100)
    expect(state().items[0]).toBe('Today')
    glasses.press('tap')
    await settle()
    expect(state().head).toBe('The list changed: tap again.')
    expect(app.top.id).toBe('home')
    await vi.advanceTimersByTimeAsync(1600)
    glasses.press('tap')
    await vi.advanceTimersByTimeAsync(400)
    expect(app.top.id).toBe('today')
  })

  it('the OS menu: Waiting on you, then Home', async () => {
    await boot()
    await choose('Today')
    glasses.menu(MENU_WAITING)
    await settle()
    expect(state().items).toEqual(['Acme: approve submit?'])
    glasses.menu(MENU_HOME)
    await settle()
    expect(app.stack.length).toBe(1)
    expect(state().items[0]).toBe('Waiting on you (1)')
  })

  it('glasses away: no reads; back: drawn again and read', async () => {
    await boot()
    glasses.status({ connected: false })
    const n = lab.gets.length
    await vi.advanceTimersByTimeAsync(60_000)
    expect(lab.gets.length).toBe(n)
    glasses.status({ connected: true })
    await settle()
    expect(lab.gets.length).toBe(n + 1)
    expect(state().calls.at(-1)).toBe('rebuild')
  })
})

describe('voice answers', () => {
  beforeEach(async () => {
    await boot()
    app.open(S2)
    await settle()
  })
  const talk = async (seconds: number) => {
    glasses.speak(seconds)
    await settle()
  }

  it('hold and talk, let go: the clip goes, what it heard shows, and only Send sends it', async () => {
    expect(state().text).toContain('hold the ring and talk')
    expect(app.view().talk).toBe(true)
    await press('hold')
    expect(glasses.micOpen).toBe(true)
    expect(state().text).toContain('microphone on')
    await talk(2)
    expect(state().text).toContain('Listening: talk now')
    expect(state().text).toContain('Let go of the ring')
    expect(state().head).toMatch(/^Listening 0:0\d \|+$/)
    expect(app.view().talking).toBe(true)
    await press('release')
    await settle()
    expect(glasses.micOpen).toBe(false)
    expect(lab.clips).toHaveLength(1)
    expect(lab.clips[0]).toMatchObject({ bytes: 2 * 16000 * 2, type: 'application/octet-stream', query: { slot: '2', key: K2 } })
    expect(lab.clips[0].query.rate).toBeUndefined() // (all at once here: too quick to time)
    expect(app.top.id).toBe(`reply/2/${K2}/cccccccccccc`)
    expect(state().text).toContain('January sixth.')
    expect(lab.posts.filter((p) => p.op === 'reply')).toHaveLength(0) // (nothing sent yet)
    await press('tap')
    await choose('Send it')
    expect(lab.posts.at(-1)).toMatchObject({ do: 'session', op: 'reply', slot: 2, key: K2, clip: 'cccccccccccc' })
    expect(state().head).toBe('Sent to the assistant.')
    expect(app.top.id).toBe(S2)
  })

  it('"Answer by voice" talks until a tap; the clip is timed when the sound comes over time', async () => {
    await press('tap')
    await choose('Answer by voice')
    expect(glasses.micOpen).toBe(true)
    for (let i = 0; i < 20; i++) { // 2 s of 100 ms frames, as they come from the glasses
      glasses.sound(joinPcm([new Uint8Array(3200).fill(40)], 3200))
      await vi.advanceTimersByTimeAsync(100)
    }
    expect(state().text).toContain('Tap when you are done')
    await press('tap')
    await settle()
    expect(lab.clips).toHaveLength(1)
    expect(Number(lab.clips[0].query.rate)).toBeGreaterThan(15000)
    expect(Number(lab.clips[0].query.rate)).toBeLessThan(17500)
    expect(app.top.id).toBe(`reply/2/${K2}/cccccccccccc`)
  })

  it('a tap right after "Answer by voice" (its own touch, reported twice) does not stop it', async () => {
    await press('tap')
    await choose('Answer by voice')
    glasses.press('tap') // (within the guard: choose() already waited 400 ms)
    await vi.advanceTimersByTimeAsync(100)
    expect(app.view().talking).toBe(true)
  })

  it('a double tap cancels: the microphone off, nothing sent', async () => {
    await press('hold')
    await talk(1)
    await press('double')
    expect(glasses.micOpen).toBe(false)
    expect(state().head).toBe('Cancelled: nothing sent.')
    await press('release') // (the hold's own end, after the cancel: nothing)
    expect(lab.clips).toHaveLength(0)
    expect(app.top.id).toBe(S2)
  })

  it('too short, or no sound: nothing sent', async () => {
    await press('hold')
    await talk(0.2)
    await press('release')
    expect(state().head).toBe('Too short: hold the ring, then talk.')
    await press('hold', 'release')
    expect(state().head).toBe('Nothing heard: hold the ring, then talk.')
    expect(lab.clips).toHaveLength(0)
    expect(glasses.micOpen).toBe(false)
  })

  it('the microphone refuses to turn on: it says so', async () => {
    glasses.micWorks = false
    await press('hold')
    expect(state().text).toContain('microphone permission')
    expect(app.view().talking).toBe(false)
  })

  it('no sound from the microphone: it says so, then gives up and turns it off', async () => {
    await press('hold')
    await vi.advanceTimersByTimeAsync(MIC_WAIT_MS)
    expect(state().text).toContain('No sound from the glasses')
    await vi.advanceTimersByTimeAsync(MIC_WAIT_MS)
    expect(state().head).toBe("The glasses' microphone sent no sound: nothing sent.")
    expect(glasses.micOpen).toBe(false)
  })

  it('a lost "let go": it stops by itself at the longest answer, and sends', async () => {
    await press('hold')
    await talk(3)
    await vi.advanceTimersByTimeAsync(TALK_MAX_MS)
    await settle()
    expect(lab.clips).toHaveLength(1)
    expect(glasses.micOpen).toBe(false)
    expect(app.top.id).toBe(`reply/2/${K2}/cccccccccccc`)
  })

  it('no reads while you talk (nothing redraws under you)', async () => {
    await press('hold')
    await talk(1)
    const n = lab.gets.length
    await vi.advanceTimersByTimeAsync(20_000)
    expect(lab.gets.length).toBe(n)
    expect(app.view().talking).toBe(true)
  })

  it("the homelab out of reach: the recording is kept, and sent again on a tap", async () => {
    lab.next.push('offline')
    await press('hold')
    await talk(1)
    await press('release')
    await settle()
    expect(state().items).toEqual(['Send the recording again', 'Throw it away'])
    await choose('Send the recording again')
    await settle()
    expect(lab.clips).toHaveLength(2)
    expect(lab.clips[1].bytes).toBe(lab.clips[0].bytes)
    expect(app.top.id).toBe(`reply/2/${K2}/cccccccccccc`)
  })

  it('while the homelab writes it down, the glasses say so; no answer in time: kept to send again', async () => {
    lab.next.push('hang')
    await press('hold')
    await talk(2)
    await press('release')
    expect(state().text).toContain('Got it (2 s).')
    expect(state().text).toContain('Writing down what you said')
    expect(state().head).toBe('Writing it down...')
    await press('tap', 'double') // (nothing while it is sent)
    expect(state().text).toContain('Writing down what you said')
    await vi.advanceTimersByTimeAsync(60_000)
    expect(state().items).toEqual(['Send the recording again', 'Throw it away'])
    await choose('Throw it away')
    expect(app.top.id).toBe(S2)
    expect(lab.clips).toHaveLength(1)
  })

  it("the homelab's refusal shows (e.g. it heard nothing)", async () => {
    lab.next.push({ status: 409, body: { error: 'Heard nothing: hold the ring and talk again.' } })
    await press('hold')
    await talk(1)
    await press('release')
    await settle()
    expect(state().head).toBe('Heard nothing: hold the ring and talk again.')
    expect(app.top.id).toBe(S2)
  })

  it('Say it again replaces the answer shown (Send then goes back to the session); Add more sends the one it adds to',
    async () => {
      await press('hold')
      await talk(1)
      await press('release')
      await settle()
      await press('tap')
      await choose('Add more')
      await vi.advanceTimersByTimeAsync(1000)
      await talk(1)
      await press('tap')
      await settle()
      expect(lab.clips[1].query.clip).toBe('cccccccccccc')
      expect(app.top.id).toBe(`reply/2/${K2}/dddddddddddd`)
      expect(app.stack.map((f) => f.id)).toEqual(['home', S2, `reply/2/${K2}/dddddddddddd`])
      await press('tap')
      await choose('Send it')
      expect(app.top.id).toBe(S2)
    })

  it("a hold on the answer shown adds to it", async () => {
    lab.clipGo = [`reply/2/${K2}/cccccccccccc`, `reply/2/${K2}/dddddddddddd`]
    await press('hold')
    await talk(1)
    await press('release')
    await settle()
    await press('hold')
    await talk(1)
    await press('release')
    await settle()
    expect(lab.clips[1].query.clip).toBe('cccccccccccc')
  })

  it("Even's menu, the glasses going away or the phone hiding the app: talking stops, nothing sent", async () => {
    await press('hold')
    await talk(1)
    glasses.layer(true)
    await settle()
    expect(glasses.micOpen).toBe(false)
    glasses.layer(false)
    await press('hold')
    await talk(1)
    glasses.status({ wearing: false })
    await settle()
    expect(glasses.micOpen).toBe(false)
    glasses.status({ wearing: true })
    await settle()
    await press('hold')
    await talk(1)
    app.hidden()
    expect(glasses.micOpen).toBe(false)
    expect(state().head).toBe('NUauto went to the background: nothing sent.')
    expect(lab.clips).toHaveLength(0)
  })

  it('sound while nobody talks turns the microphone off', async () => {
    glasses.micOpen = true // (left on somehow)
    glasses.sound(new Uint8Array(320))
    await settle()
    expect(glasses.micCalls.at(-1)).toBe(false)
    expect(glasses.micOpen).toBe(false)
  })

  it('the level meter: a frame\'s peak in dB', () => {
    const b = new Uint8Array(4)
    new DataView(b.buffer).setInt16(2, -16384, true)
    expect(Math.round(peakDb(b))).toBe(-6)
    expect(peakDb(new Uint8Array(4))).toBe(-100)
    expect(joinPcm([new Uint8Array([1, 2, 3]), new Uint8Array([4, 5])], 5)).toEqual(new Uint8Array([1, 2, 3, 4]))
  })
})

describe('the Dashboard widget', () => {
  it('its token is asked for once a run and kept where the widget reads it (its manifest names that key)', async () => {
    await boot()
    expect(lab.widgetAsks).toBe(1)
    expect(store.data.get(WIDGET)).toBe('wtok-0123456789abcdef0123')
    await app.refresh()
    await settle()
    expect(lab.widgetAsks).toBe(1)
    expect(manifest.config.token.source.localStorage).toBe(WIDGET)
    expect(manifest.data.request.body.token.from).toBe('config.token')
  })

  it('not paired: no token asked for; paired: asked for then', async () => {
    await boot(false)
    expect(lab.widgetAsks).toBe(0)
    await app.pair('ABCD-EFGH', 'G2')
    await settle()
    expect(lab.widgetAsks).toBe(1)
    expect(store.data.get(WIDGET)).toBe('wtok-0123456789abcdef0123')
  })

  it('an older homelab refuses: nothing kept, the screen unharmed, asked again at the next start', async () => {
    lab = new Homelab()
    const refusing = lab
    refusing.widgetReply = { status: 409, body: { error: 'Unknown action.' } }
    glasses = new FakeGlasses(null)
    store = new MemStore()
    await store.set('nuauto.key@http://lab:8766', 'k1')
    app = new App(glasses, new Api('http://lab:8766', null, refusing.fetch), store)
    await app.start()
    await settle()
    expect(store.data.has(WIDGET)).toBe(false)
    expect(state().head).toContain('NUauto ·')
    refusing.widgetReply = { body: { token: 'wtok-later-0123456789abcdef' } }
    await app.start()
    await settle()
    expect(store.data.get(WIDGET)).toBe('wtok-later-0123456789abcdef')
  })

  it('a start with no network: asked for after the first read that works, once', async () => {
    lab = new Homelab()
    lab.next = ['offline']
    glasses = new FakeGlasses(null)
    store = new MemStore()
    await store.set('nuauto.key@http://lab:8766', 'k1')
    app = new App(glasses, new Api('http://lab:8766', null, lab.fetch), store)
    await app.start()
    await settle()
    expect(lab.widgetAsks).toBe(0)
    await app.refresh()
    await settle()
    expect(lab.widgetAsks).toBe(1)
    expect(store.data.get(WIDGET)).toBe('wtok-0123456789abcdef0123')
    await app.refresh()
    await settle()
    expect(lab.widgetAsks).toBe(1)
  })

  it('Forget pairing forgets its token too', async () => {
    await boot()
    await app.forget()
    expect(store.data.has(WIDGET)).toBe(false)
    expect(state().head).toBe('NUauto: not paired')
  })

  it('a build for HTTPS: the key kept for its old http address carries over, no pairing again', async () => {
    lab = new Homelab()
    glasses = new FakeGlasses(null)
    store = new MemStore()
    await store.set('nuauto.key@http://lab:8766', 'k1')
    app = new App(glasses, new Api('https://lab.example.ts.net', null, lab.fetch), store)
    app.alias = 'http://lab:8766'
    await app.start()
    await settle()
    expect(store.data.get('nuauto.key@https://lab.example.ts.net')).toBe('k1')
    expect(state().head).toContain('NUauto ·')
    expect(lab.widgetAsks).toBe(1)
  })
})
