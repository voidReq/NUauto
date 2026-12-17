// The phone's side of the app (the Even app shows this page while the app runs): pairing, what the glasses show (with
// buttons for the ring's gestures: a way to answer when the ring isn't at hand), the state of things, and the last
// events and errors (what to look at when a gesture does nothing).
import { ApiError } from './api'
import type { App, View } from './app'
import type { Status } from './glasses'
import type { Gesture } from './input'
import { listItems, oneLine } from './layout'
import { PROTOCOL } from './protocol'
import { BASE, normBase, type Store } from './store'

const $ = <T extends HTMLElement = HTMLElement>(id: string): T => document.getElementById(id) as T

function stamp(): string {
  return new Date().toTimeString().slice(0, 8)
}

export class Phone {
  private app: App | null = null
  private events: string[] = []
  private errors: string[] = []
  private glasses: Status | null = null
  private holding = false
  private lastText = ''
  private lastView: View | null = null
  private flash: { text: string; until: number } | null = null // (a word that outlasts the next redraw: "Paired")

  constructor(private mode: 'even' | 'fake', private version: string) {}

  say(text: string): void {
    $('status').textContent = text
  }

  bind(app: App, store: Store): void {
    this.app = app
    app.log = (m) => this.error(m)
    $('pair-form').addEventListener('submit', (e) => {
      e.preventDefault()
      void this.pair(store)
    })
    $('b-pair-again').addEventListener('click', () => this.showPair(true))
    $('b-forget').addEventListener('click', () => {
      if (confirm('Forget this pairing? The glasses then need a new code (nuauto glasses pair).')) void app.forget()
    })
    const press = (g: Gesture) => () => app.gesture(g)
    $('b-up').addEventListener('click', press({ kind: 'up' }))
    $('b-down').addEventListener('click', press({ kind: 'down' }))
    $('b-tap').addEventListener('click', press({ kind: 'tap' }))
    $('b-back').addEventListener('click', press({ kind: 'double' }))
    const hold = $('b-hold')
    hold.addEventListener('pointerdown', (e) => {
      if ((hold as HTMLButtonElement).disabled) return
      e.preventDefault()
      hold.setPointerCapture(e.pointerId)
      this.holding = true
      app.gesture({ kind: 'hold' })
    })
    const letGo = () => {
      if (!this.holding) return
      this.holding = false
      app.gesture({ kind: 'release' })
    }
    for (const ev of ['pointerup', 'pointercancel', 'lostpointercapture']) hold.addEventListener(ev, letGo)
    hold.addEventListener('contextmenu', (e) => e.preventDefault())
    $('m-body').addEventListener('scroll', () => this.scrolled())
    $<HTMLInputElement>('p-base').value = app.api.base
    this.facts()
  }

  /** The app changed: draw its page and state. */
  view(v: View): void {
    this.lastView = v
    $('m-head').textContent = oneLine(v.page.head)
    $('m-foot').textContent = oneLine(v.page.foot)
    const body = $('m-body')
    const b = v.page.body
    if (b.kind === 'list') {
      this.lastText = ''
      const items = listItems(b.items)
      const now = [...body.querySelectorAll('button')].map((x) => x.textContent)
      if (now.length !== items.length || now.some((t, i) => t !== items[i])) {
        body.replaceChildren(...items.map((label, i) => {
          const btn = document.createElement('button')
          btn.className = 'item'
          btn.textContent = label
          btn.addEventListener('click', () => this.app?.gesture({ kind: 'tap', index: i, name: label }))
          return btn
        }))
        body.scrollTop = 0
      }
    } else if (b.text !== this.lastText) {
      const keep = body.firstElementChild?.classList.contains('text') && this.lastText && b.text.startsWith(this.lastText.slice(0, 40))
      const top = body.scrollTop
      const div = document.createElement('div')
      div.className = 'text'
      div.textContent = b.text
      body.replaceChildren(div)
      body.scrollTop = keep ? top : 0
      this.lastText = b.text
    }
    ;($('b-tap') as HTMLButtonElement).disabled = b.kind === 'list' || v.busy
    const hold = $<HTMLButtonElement>('b-hold')
    hold.hidden = !v.hold && !v.holding && !v.talk && !v.talking
    hold.disabled = v.needsRead || v.busy
    hold.textContent = v.talking ? 'Talking: let go when done'
      : v.holding ? (v.page.head.startsWith('Let go') ? 'Let go now to approve' : 'Keep holding...')
        : v.talk ? 'Hold and talk (let go when done)'
          : v.needsRead ? 'Read it to the end first (Down)' : `Hold 1 s, then let go: ${v.hold ?? ''}`
    $('pair').hidden = v.problem?.kind !== 'unpaired' && $('pair').dataset.open !== '1'
    const where = this.app?.api.base || 'no homelab address yet'
    const g = this.glasses
    const glasses = !g ? '' : !g.connected ? ' | glasses not connected' : g.wearing === false ? ' | glasses not worn' : ''
    const flash = this.flash && this.flash.until > Date.now() ? this.flash.text : ''
    this.say(flash || (v.problem ? v.problem.text.split('\n')[0] : `${v.stale ? 'Offline for now' : 'Connected'}: ${where}${glasses}`))
    this.scrolled()
    this.facts()
  }

  glassesStatus(s: Status): void {
    this.glasses = s
    if (this.lastView) this.view(this.lastView)
  }

  event(g: Gesture, raw: unknown): void {
    let r = ''
    try {
      r = JSON.stringify(raw)
    } catch {
      r = String(raw)
    }
    this.events.unshift(`${stamp()} ${g.kind}${g.index !== undefined ? ` #${g.index}` : ''}${g.from ? ` (${g.from})` : ''}: ${r.slice(0, 160)}`)
    this.events.length = Math.min(this.events.length, 25)
    this.list('events', this.events)
  }

  error(m: string): void {
    this.errors.unshift(`${stamp()} ${m}`)
    this.errors.length = Math.min(this.errors.length, 15)
    this.list('errors', this.errors)
  }

  private list(id: string, lines: string[]): void {
    $(id).replaceChildren(...lines.map((t) => {
      const li = document.createElement('li')
      li.textContent = t
      return li
    }))
  }

  private scrolled(): void {
    const body = $('m-body')
    const v = this.lastView
    if (!v?.needsRead) return
    if (body.scrollTop + body.clientHeight >= body.scrollHeight - 4 && body.scrollHeight > body.clientHeight) {
      this.app?.gesture({ kind: 'down' }) // (read to the end here: as on the glasses)
    }
  }

  private showPair(open: boolean): void {
    $('pair').dataset.open = open ? '1' : ''
    $('pair').hidden = !open && this.lastView?.problem?.kind !== 'unpaired'
    if (open) $('p-code').focus()
  }

  private async pair(store: Store): Promise<void> {
    const app = this.app
    if (!app) return
    const msg = $('p-msg')
    const base = normBase($<HTMLInputElement>('p-base').value)
    if (!base) {
      msg.textContent = 'Type the homelab address first, like http://100.64.0.1:8766 (the one `nuauto glasses pair` prints).'
      return
    }
    const code = $<HTMLInputElement>('p-code').value
    if (code.replace(/[^A-Za-z0-9]/g, '').length !== 8) {
      msg.textContent = 'The code has 8 letters and digits, like ABCD-EFGH.'
      return
    }
    msg.textContent = 'Pairing...'
    ;($('p-go') as HTMLButtonElement).disabled = true
    app.api.base = base
    await store.set(BASE, base)
    try {
      msg.textContent = 'Paired.'
      this.flash = { text: 'Pairing...', until: Date.now() + 10_000 }
      const name = await app.pair(code, $<HTMLInputElement>('p-name').value)
      this.flash = { text: `Paired as "${name}": the glasses show NUauto now.`, until: Date.now() + 10_000 }
      $<HTMLInputElement>('p-code').value = ''
      this.showPair(false)
      this.say(this.flash.text)
    } catch (e) {
      msg.textContent = e instanceof ApiError ? e.message : `Pairing failed: ${e}`
    } finally {
      ;($('p-go') as HTMLButtonElement).disabled = false
    }
  }

  private facts(): void {
    const g = this.glasses
    const rows: [string, string][] = [
      ['Runs in', this.mode === 'even' ? 'the Even app' : 'a browser (preview: no glasses)'],
      ['Page origin', location.origin],
      ['Homelab', this.app?.api.base || '(none)'],
      ['Paired', this.app?.api.key ? 'yes' : 'no'],
      ['App', `${this.version} (protocol ${PROTOCOL})`],
      ['Glasses', g ? `${g.connected ? 'connected' : 'not connected'}${g.wearing === null ? '' : g.wearing ? ', worn' : ', not worn'}` +
        `${g.battery === null ? '' : `, battery ${g.battery}%`}` : '(no word yet)'],
      ['Screen', this.lastView?.frame ?? ''],
    ]
    $('facts').replaceChildren(...rows.flatMap(([k, v]) => {
      const dt = document.createElement('dt')
      dt.textContent = k
      const dd = document.createElement('dd')
      dd.textContent = v
      return [dt, dd]
    }))
  }
}
