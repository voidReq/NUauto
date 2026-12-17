// The ring's and the temples' raw events, as gestures. The SDK's quirks (docs/GLASSES.md, EVENTS):
// - CLICK_EVENT is 0 and protobuf leaves zeros out, so a tap often arrives with no eventType at all: missing = CLICK,
//   but only inside an envelope that is there (else every audio frame would be a tap);
// - a list's first item (index 0) may come with no index either; its name is the better guide;
// - one touch can be reported twice: as a listEvent / textEvent and as a sysEvent (which says which side: ring or
//   temple), 50-100 ms apart, in either order. GestureFilter makes it one gesture, and on a list it waits a moment for
//   the report that says which line was chosen.
import { OsEventTypeList, type EvenHubEvent } from '@evenrealities/even_hub_sdk'

export type GestureKind =
  | 'tap' | 'double' | 'up' | 'down' | 'hold' | 'release' // you
  | 'menu' // an item of the OS menu (tap, then hold)
  | 'covered' | 'uncovered' | 'exit' // the OS: a layer of its own over the app (its menu, the exit dialog) / gone / closing

export type Gesture = { kind: GestureKind; index?: number; name?: string; item?: number; source?: number; from?: string }

export const DEDUPE_MS = 300 // the same gesture again within this = the same touch
export const TAP_WAIT_MS = 180 // on a list: how long a tap that doesn't name its line waits for one that does

type Envelope = { eventType?: number; currentSelectItemIndex?: number; currentSelectItemName?: string; eventSource?: number }

function kindOf(type: number): GestureKind | null {
  switch (type) {
    case OsEventTypeList.CLICK_EVENT: return 'tap'
    case OsEventTypeList.DOUBLE_CLICK_EVENT: return 'double'
    case OsEventTypeList.SCROLL_TOP_EVENT: return 'up'
    case OsEventTypeList.SCROLL_BOTTOM_EVENT: return 'down'
    case OsEventTypeList.LONG_PRESS_EVENT: return 'hold'
    case OsEventTypeList.LONG_PRESS_RELEASE_EVENT: return 'release'
    // ("foreground" is the OS's layer, not this app: ENTER when its menu or exit dialog opens over the app, EXIT when
    // it closes; the simulator shows it so)
    case OsEventTypeList.FOREGROUND_ENTER_EVENT: return 'covered'
    case OsEventTypeList.FOREGROUND_EXIT_EVENT: return 'uncovered'
    case OsEventTypeList.SYSTEM_EXIT_EVENT:
    case OsEventTypeList.ABNORMAL_EXIT_EVENT: return 'exit'
    default: return null // IMU samples and anything newer
  }
}

function typeOf(raw: unknown): number | null {
  if (raw === undefined || raw === null) return OsEventTypeList.CLICK_EVENT
  const n = typeof raw === 'number' ? raw : OsEventTypeList.fromJson(raw)
  return typeof n === 'number' && Number.isFinite(n) ? n : null
}

/** One event from bridge.onEvenHubEvent, as a gesture (or null: nothing for this app). */
export function toGesture(event: EvenHubEvent | Record<string, unknown>): Gesture | null {
  const e = event as { menuItemClickEvent?: { itemID?: number }; listEvent?: Envelope; textEvent?: Envelope; sysEvent?: Envelope }
  if (e.menuItemClickEvent) return { kind: 'menu', item: Number(e.menuItemClickEvent.itemID ?? 0), from: 'menu' }
  const named: [string, Envelope | undefined][] = [['list', e.listEvent], ['text', e.textEvent], ['sys', e.sysEvent]]
  for (const [from, env] of named) {
    if (!env || typeof env !== 'object') continue
    const type = typeOf(env.eventType)
    const kind = type === null ? null : kindOf(type)
    if (!kind) return null
    const g: Gesture = { kind, from }
    if (from === 'list' && kind === 'tap') {
      g.index = Math.max(0, Math.trunc(Number(env.currentSelectItemIndex ?? 0)) || 0)
      if (typeof env.currentSelectItemName === 'string' && env.currentSelectItemName) g.name = env.currentSelectItemName
    }
    if (env.eventSource) g.source = Number(env.eventSource)
    return g
  }
  return null
}

/** Makes each touch one gesture (the module's doc). listShown: whether a list is on screen now. */
export class GestureFilter {
  private last = new Map<string, number>()
  private lastTap = { at: -Infinity, named: false }
  private pending: ReturnType<typeof setTimeout> | null = null

  constructor(private emit: (g: Gesture) => void, private ms = DEDUPE_MS, private wait = TAP_WAIT_MS) {}

  push(g: Gesture, listShown: boolean): void {
    const t = Date.now()
    if (g.kind === 'release' || g.kind === 'exit' || g.kind === 'covered' || g.kind === 'uncovered') {
      this.emit(g) // never lose the end of a hold, or what the OS says
      return
    }
    if (g.kind === 'tap') return this.tap(g, listShown, t)
    if (g.kind === 'double') this.cancelPending() // (a tap still waiting was the double's first half)
    const key = g.kind === 'menu' ? `menu:${g.item}` : g.kind
    const prev = this.last.get(key)
    if (prev !== undefined && t - prev < this.ms) return
    this.last.set(key, t)
    this.emit(g)
  }

  private tap(g: Gesture, listShown: boolean, t: number): void {
    const recent = t - this.lastTap.at < this.ms
    if (!listShown) {
      if (recent || this.pending) return
      this.lastTap = { at: t, named: false }
      this.emit(g)
      return
    }
    if (g.index !== undefined) { // the list's own report: it says which line
      if (recent && this.lastTap.named) return
      this.cancelPending()
      this.lastTap = { at: t, named: true }
      this.emit(g)
      return
    }
    if ((recent && this.lastTap.named) || this.pending) return // the other report of a touch already taken
    this.pending = setTimeout(() => {
      this.pending = null
      this.lastTap = { at: Date.now(), named: false }
      this.emit(g) // (no line named: the app says to try again rather than guess one)
    }, this.wait)
  }

  private cancelPending(): void {
    if (this.pending) clearTimeout(this.pending)
    this.pending = null
  }
}
