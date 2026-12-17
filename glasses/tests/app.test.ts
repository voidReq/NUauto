// The app against a stub homelab, on FakeGlasses (no page: their state() says what the firmware would show).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Api } from '../src/api'
import { App, HOLD_GIVE_UP_MS, HOLD_MS, PING_S, QUIET_MS, UNDO_MS } from '../src/app'
import { FakeGlasses } from '../src/fake'
import { GestureFilter } from '../src/input'
import { MENU_HOME, MENU_WAITING } from '../src/layout'
import type { Act, Screen } from '../src/protocol'
import type { Store } from '../src/store'

class MemStore implements Store {
  data = new Map<string, string>()
  async get(k: string) { return this.data.get(k) ?? null }
  async set(k: string, v: string) { if (v) this.data.set(k, v); else this.data.delete(k) }
}

type Reply = { status?: number; body: unknown } | 'offline' | 'hang'

const LONG = Array.from({ length: 40 }, (_, i) => `Guess ${i + 1}: answered "maybe" to a question about the job.`).join('\n')

function scr(id: string, s: Partial<Screen>): Screen {
  const base = { id, title: id, kind: 'text' as const, poll: 0, protocol: 1, ...s }
  return { ...base, version: JSON.stringify(base).length + ':' + JSON.stringify(base).slice(0, 40), attention: null } as Screen
}

class Homelab {
  posts: Act[] = []
  postCalls = 0 // every POST that reached the "network", answered or not
  gets: string[] = []
  next: Reply[] = [] // the next replies, before anything else
  attention: Screen['attention'] = null
  screens: Record<string, Screen> = {
    home: scr('home', { title: 'NUauto | 5/11 wk | 7/99', kind: 'menu', poll: 20, items: [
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
  }

  fetch = async (url: string, init: RequestInit): Promise<Response> => {
    const u = new URL(url)
    const headers = (init.headers ?? {}) as Record<string, string>
    const body = init.body ? JSON.parse(String(init.body)) : undefined
    if (init.method === 'POST') this.postCalls++
    const r = this.next.length ? this.next.shift()! : this.reply(init.method ?? 'GET', u, body, headers)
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
    this.posts.push(body as Act)
    const b = body as Act
    if (b.do === 'decide') {
      return { body: { toast: `${b.decision === 'approve' ? 'Approved' : 'Not for me'}: Co ${b.id}`, done: b.id,
        undo: { label: `Undo: Co ${b.id}`, act: { do: 'undo', id: b.id, row: 17 } } } }
    }
    if (b.do === 'undo') return { body: { toast: 'Undone.' } }
    if (b.do === 'session' && b.op === 'approve') {
      return b.held ? { body: { toast: 'Approved.', back: true } } : { status: 409, body: { error: 'Approving takes a hold.' } }
    }
    if (b.do === 'session') return { body: { toast: 'Ended.', back: true } }
    return { status: 409, body: { error: 'Unknown action.' } }
  }
}

let lab: Homelab
let glasses: FakeGlasses
let store: MemStore
let app: App

const settle = () => vi.advanceTimersByTimeAsync(0)
const state = () => glasses.state()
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
    expect(state().text).toMatch(/^Guess 1: .*\npage 1\/\d+: swipe down for more$/s)
    const n = Number(/page 1\/(\d+)/.exec(state().text)![1])
    for (let i = 2; i <= n; i++) await press('down')
    expect(state().text).toMatch(new RegExp(`Guess 40: .*\npage ${n}/${n}: swipe down for the next job$`, 's'))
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

describe('approving a Submit', () => {
  beforeEach(async () => {
    await boot()
    await choose('Waiting on you (1)')
    await choose('Acme: approve submit?')
    await press('tap')
    await choose('Review and approve submit')
  })

  const toEnd = async () => { // (a screen at a time, to the last: "page n/n")
    for (let i = 0; i < 40 && !(state().atEnd && /page (\d+)\/\1:/.test(state().text)); i++) await press('down')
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
    expect(state().text).toMatch(/page 1\/\d+: swipe down for more$/)
    const n = Number(/page 1\/(\d+)/.exec(state().text)![1])
    const calls = state().calls.length
    await press('down')
    expect(state().text).toMatch(new RegExp(`page 2/${n}: swipe down for more$`))
    expect(state().calls.slice(calls)).not.toContain('rebuild') // (replaced in place: no flicker)
    await press('up')
    expect(state().text).toMatch(/page 1\//)
    await press('up') // (the first already: nothing)
    expect(state().text).toMatch(/page 1\//)
    await toEnd()
    expect(state().text).toMatch(new RegExp(`Read to here\\? Now hold the ring.\npage ${n}/${n}: end$`))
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
    expect(state().head).toBe('! 2 waiting | Review co-ops 1/3')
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
    expect(state().head).toBe('offline | NUauto | 5/11 wk | 7/99')
    expect(state().items[0]).toBe('Waiting on you (1)')
    await vi.advanceTimersByTimeAsync(2100)
    expect(state().head).toBe('NUauto | 5/11 wk | 7/99')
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
