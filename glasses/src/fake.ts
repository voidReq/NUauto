// Glasses drawn in the page, for tests and the browser preview (?fake=1). They behave as the firmware does, as far as
// the simulator shows (docs/GLASSES.md, WHAT THE SIMULATOR SHOWED): the firmware moves a list's highlight itself (no
// event), a text scrolls a line a swipe (wrapped as the glasses do: layout.wrap) and reports its top and end (SCROLL_TOP / SCROLL_BOTTOM) only when
// you push past them, a tap on a list says only its line's index (left out for the first, as protobuf does; names:
// also its text, as the docs say it may), a tap on a text is a bare sysEvent, CLICK has no eventType, a double tap and
// a long press come as sysEvents, the OS's menu and exit dialog send FOREGROUND_ENTER / EXIT; the microphone sends
// sound only while on. window.__glasses drives them: press('tap' | 'double' | 'up' | 'down' | 'hold' | 'release'),
// menu(id), layer(open), status({...}), speak(seconds) / sound(pcm), state().
import type { Glasses, Status } from './glasses'
import { toGesture, type Gesture } from './input'
import {
  bytes, clip, LIST, listItems, oneLine, sameLayout, SCREEN_LINES, TEXT, TEXT_BUILD_MAX, TEXT_UPDATE_MAX, wrap, type Page,
} from './layout'

export type Press = 'tap' | 'double' | 'up' | 'down' | 'hold' | 'release'

export class FakeGlasses implements Glasses {
  page: Page | null = null
  selected = 0
  offset = 0 // first text line shown
  exitDialog = false
  calls: string[] = [] // what reached the "firmware": create, rebuild, head, body, foot
  dupes = false // also send each touch a second time, the other way, as the glasses may
  names = false // list taps also carry the line's text (currentSelectItemName)
  micOpen = false
  micWorks = true // false: the microphone refuses to turn on
  micCalls: boolean[] = []
  private started = false
  private gestureCbs: ((g: Gesture, raw: unknown) => void)[] = []
  private statusCbs: ((s: Status) => void)[] = []
  private audioCbs: ((pcm: Uint8Array) => void)[] = []

  constructor(private el: HTMLElement | null = null) {}

  async show(page: Page, fresh: boolean): Promise<void> {
    const prev = this.page
    if (!this.started) {
      this.started = true
      this.calls.push('create')
      this.reset()
    } else if (prev && !fresh && sameLayout(prev, page)) {
      if (oneLine(prev.head) !== oneLine(page.head)) this.calls.push('head')
      if (oneLine(prev.foot) !== oneLine(page.foot)) this.calls.push('foot')
      if (prev.body.kind === 'text' && page.body.kind === 'text' && prev.body.text !== page.body.text) this.calls.push('body')
    } else {
      this.calls.push('rebuild')
      this.reset()
    }
    this.page = page
    this.exitDialog = false
    this.draw()
  }

  async head(text: string): Promise<void> {
    if (!this.page || oneLine(text) === oneLine(this.page.head)) return
    this.calls.push('head')
    this.page = { ...this.page, head: text }
    this.draw()
  }

  async foot(text: string): Promise<void> {
    if (!this.page || oneLine(text) === oneLine(this.page.foot)) return
    this.calls.push('foot')
    this.page = { ...this.page, foot: text }
    this.draw()
  }

  async redraw(): Promise<void> {
    this.calls.push('rebuild')
    this.reset()
    this.draw()
  }

  async exit(): Promise<void> {
    this.exitDialog = true
    this.draw()
  }

  onGesture(cb: (g: Gesture, raw: unknown) => void): void {
    this.gestureCbs.push(cb)
  }

  onStatus(cb: (s: Status) => void): void {
    this.statusCbs.push(cb)
  }

  async mic(open: boolean): Promise<boolean> {
    this.micCalls.push(open)
    if (open && !this.micWorks) return false
    this.micOpen = open
    this.draw()
    return true
  }

  onAudio(cb: (pcm: Uint8Array) => void): void {
    this.audioCbs.push(cb)
  }

  // ---------------------------------------------------------------- the microphone

  /** A frame of sound (heard only while the microphone is on, as on the glasses). */
  sound(pcm: Uint8Array): void {
    if (this.micOpen) this.audioCbs.forEach((cb) => cb(pcm))
  }

  /** seconds of talking (a loud tone; loud = false: silence), at once, in 100 ms frames of 16 kHz 16-bit PCM. */
  speak(seconds: number, loud = true): void {
    const n = 1600
    for (let f = 0; f < Math.round(seconds * 10); f++) {
      const b = new Uint8Array(n * 2)
      const v = new DataView(b.buffer)
      for (let i = 0; i < n; i++) v.setInt16(i * 2, loud ? Math.round(12000 * Math.sin((f * n + i) / 8)) : 0, true)
      this.sound(b)
    }
  }

  // ---------------------------------------------------------------- the ring

  press(kind: Press): void {
    const body = this.page?.body
    if (kind === 'up' || kind === 'down') {
      const d = kind === 'down' ? 1 : -1
      const type = kind === 'down' ? 2 : 1
      if (body?.kind === 'list') {
        const next = this.selected + d
        if (next < 0 || next >= listItems(body.items).length) {
          this.emit({ listEvent: { containerID: LIST.id, containerName: LIST.name, eventType: type } })
          return
        }
        this.selected = next // (the firmware moves the highlight: no event)
        this.draw()
        return
      }
      const last = Math.max(0, this.lines().length - SCREEN_LINES)
      const next = Math.min(last, Math.max(0, this.offset + d))
      if (next === this.offset) {
        this.emit({ textEvent: { containerID: TEXT.id, containerName: TEXT.name, eventType: type } })
        return
      }
      this.offset = next
      this.draw()
      return
    }
    if (kind === 'tap') {
      if (body?.kind === 'list') {
        const ev: Record<string, unknown> = { containerID: LIST.id, containerName: LIST.name }
        if (this.names) ev.currentSelectItemName = listItems(body.items)[this.selected]
        if (this.selected) ev.currentSelectItemIndex = this.selected
        this.emit({ listEvent: ev })
        if (this.dupes) this.emit({ sysEvent: { eventSource: 2 } })
      } else {
        this.emit({ sysEvent: { eventSource: 2 } })
        if (this.dupes) this.emit({ textEvent: { containerID: TEXT.id, containerName: TEXT.name } })
      }
      return
    }
    const type = { double: 3, hold: 9, release: 10 }[kind]
    this.emit({ sysEvent: { eventType: type, eventSource: 2 } })
    if (this.dupes && kind !== 'release') this.emit({ textEvent: { containerID: TEXT.id, containerName: TEXT.name, eventType: type } })
  }

  /** The OS's menu: it opens over the app (FOREGROUND_ENTER), you pick (the item, then FOREGROUND_EXIT). */
  menu(item: number): void {
    this.layer(true)
    this.emit({ menuItemClickEvent: { itemID: item } })
    this.layer(false)
  }

  layer(open: boolean): void {
    this.emit({ sysEvent: { eventType: open ? 4 : 5 } })
  }

  status(s: Partial<Status>): void {
    const full: Status = { connected: true, wearing: true, battery: 80, ...s }
    this.statusCbs.forEach((cb) => cb(full))
  }

  state() {
    const body = this.page?.body
    return {
      head: oneLine(this.page?.head ?? ''),
      foot: oneLine(this.page?.foot ?? ''),
      kind: body?.kind ?? null,
      items: body?.kind === 'list' ? listItems(body.items) : [],
      selected: this.selected,
      text: body?.kind === 'text' ? this.fullText() : '',
      shown: body?.kind === 'text' ? this.lines().slice(this.offset, this.offset + SCREEN_LINES).join('\n') : '',
      atEnd: body?.kind === 'text' ? this.offset >= Math.max(0, this.lines().length - SCREEN_LINES) : true,
      exitDialog: this.exitDialog,
      micOpen: this.micOpen,
      calls: [...this.calls],
    }
  }

  // ---------------------------------------------------------------- drawing

  private emit(raw: Record<string, unknown>): void {
    const g = toGesture(raw)
    if (g) this.gestureCbs.forEach((cb) => cb(g, raw))
  }

  private reset(): void {
    this.selected = 0
    this.offset = 0
  }

  private fullText(): string {
    const b = this.page?.body
    if (b?.kind !== 'text') return ''
    // (a build takes TEXT_BUILD_MAX; the app's update right after brings the rest, to TEXT_UPDATE_MAX)
    return clip(b.text || ' ', bytes(b.text) > TEXT_BUILD_MAX ? TEXT_UPDATE_MAX : TEXT_BUILD_MAX)
  }

  private lines(): string[] {
    return wrap(this.fullText())
  }

  private draw(): void {
    const el = this.el
    if (!el || !this.page) return
    el.replaceChildren()
    const head = document.createElement('div')
    head.className = 'g-head'
    head.textContent = oneLine(this.page.head)
    el.append(head)
    const b = this.page.body
    if (b.kind === 'list') {
      const ol = document.createElement('ol')
      ol.className = 'g-list'
      listItems(b.items).forEach((label, i) => {
        const li = document.createElement('li')
        li.textContent = label
        if (i === this.selected) li.className = 'sel'
        ol.append(li)
      })
      el.append(ol)
    } else {
      const pre = document.createElement('div')
      pre.className = 'g-text'
      pre.textContent = this.lines().slice(this.offset, this.offset + SCREEN_LINES).join('\n')
      el.append(pre)
    }
    const foot = document.createElement('div')
    foot.className = 'g-foot'
    foot.textContent = oneLine(this.page.foot)
    el.append(foot)
    if (this.micOpen) {
      const m = document.createElement('div')
      m.className = 'g-mic'
      m.textContent = '(microphone on)'
      el.append(m)
    }
    if (this.exitDialog) {
      const d = document.createElement('div')
      d.className = 'g-exit'
      d.textContent = 'Exit NUauto? (the OS asks)'
      el.append(d)
    }
  }
}
