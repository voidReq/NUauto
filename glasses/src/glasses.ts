// The glasses as the app sees them: show a page, change its top line, open the OS's exit dialog, and hear gestures and
// the glasses' state. EvenGlasses is the real thing (the Even app's bridge); FakeGlasses (fake.ts) draws in the page,
// for tests and the browser preview.
import {
  DeviceConnectType, StartUpPageCreateResult, TextContainerUpgrade, type DeviceStatus, type EvenAppBridge, type EvenHubEvent,
} from '@evenrealities/even_hub_sdk'
import { toGesture, type Gesture } from './input'
import { clip, HEAD, HEAD_MAX, rebuildPage, sameLayout, startPage, TEXT, TEXT_BUILD_MAX, TEXT_UPDATE_MAX, type Page } from './layout'

export type Status = { connected: boolean; wearing: boolean | null; battery: number | null }

export interface Glasses {
  /** The page now on the glasses (as last drawn). */
  readonly page: Page | null
  /** Draw a page. fresh: something new is shown (a list's highlight and a text's scroll start over); else the same
   *  thing updated (in place when only text changed: no flicker). */
  show(page: Page, fresh: boolean): Promise<void>
  /** Change only the top line. */
  head(text: string): Promise<void>
  /** Draw the page again from nothing (after the glasses reconnect). */
  redraw(): Promise<void>
  /** The OS's "exit the app?" dialog (what a double tap on the first screen must open). */
  exit(): Promise<void>
  onGesture(cb: (g: Gesture, raw: unknown) => void): void
  onStatus(cb: (s: Status) => void): void
}

/** Calls to the bridge, one after another (a page build and a text update must not cross). */
class Queue {
  private chain: Promise<unknown> = Promise.resolve()
  run<T>(f: () => Promise<T>): Promise<T> {
    const p = this.chain.then(f, f)
    this.chain = p.catch(() => undefined)
    return p
  }
}

export class EvenGlasses implements Glasses {
  page: Page | null = null
  private started = false
  private queue = new Queue()
  log: (msg: string) => void = () => {}

  constructor(private bridge: EvenAppBridge) {}

  show(page: Page, fresh: boolean): Promise<void> {
    return this.queue.run(() => this.draw(page, fresh))
  }

  head(text: string): Promise<void> {
    return this.queue.run(async () => {
      if (!this.page || !this.started) return
      const t = clip(text, HEAD_MAX)
      if (t === clip(this.page.head, HEAD_MAX)) return
      await this.update(HEAD, t)
      this.page = { ...this.page, head: text }
    })
  }

  redraw(): Promise<void> {
    return this.queue.run(async () => {
      if (this.page) await this.draw(this.page, true)
    })
  }

  exit(): Promise<void> {
    return this.queue.run(async () => {
      await this.bridge.shutDownPageContainer(1)
    })
  }

  onGesture(cb: (g: Gesture, raw: unknown) => void): void {
    this.bridge.onEvenHubEvent((e: EvenHubEvent) => {
      const g = toGesture(e)
      if (g) cb(g, e.jsonData ?? e)
    })
  }

  onStatus(cb: (s: Status) => void): void {
    this.bridge.onDeviceStatusChanged((s: DeviceStatus) =>
      cb({ connected: s.connectType === DeviceConnectType.Connected, wearing: s.isWearing ?? null, battery: s.batteryLevel ?? null }))
  }

  private async draw(page: Page, fresh: boolean): Promise<void> {
    const prev = this.page
    if (!this.started) {
      // createStartUpPageContainer: once in the app's life; every later page is a rebuild
      const r = await this.bridge.createStartUpPageContainer(startPage(page))
      if (r !== StartUpPageCreateResult.success) {
        // (the page reloaded while the glasses kept our first page: the simulator then refuses a second one, and
        // a rebuild draws over it)
        this.log(`page create refused (${r}): drawing over the page already there`)
        if (!(await this.bridge.rebuildPageContainer(rebuildPage(page)))) {
          throw new Error(`The glasses refused the first page (${r}).`)
        }
      }
      this.started = true
      await this.rest(page)
    } else if (prev && !fresh && sameLayout(prev, page)) {
      if (clip(prev.head, HEAD_MAX) !== clip(page.head, HEAD_MAX)) await this.update(HEAD, clip(page.head, HEAD_MAX))
      if (page.body.kind === 'text' && prev.body.kind === 'text' && prev.body.text !== page.body.text) {
        await this.update(TEXT, clip(page.body.text || ' ', TEXT_UPDATE_MAX))
      }
    } else {
      if (!(await this.bridge.rebuildPageContainer(rebuildPage(page)))) {
        this.log('page rebuild refused')
        throw new Error('The glasses refused the page.')
      }
      await this.rest(page)
    }
    this.page = page
  }

  /** A text longer than a page build takes: the whole of it (to TEXT_UPDATE_MAX) in an update right after. */
  private async rest(page: Page): Promise<void> {
    if (page.body.kind === 'text' && page.body.text.length > TEXT_BUILD_MAX) {
      await this.update(TEXT, clip(page.body.text, TEXT_UPDATE_MAX))
    }
  }

  private async update(c: { id: number; name: string }, content: string): Promise<void> {
    // (no contentOffset / contentLength: the whole text is replaced, as the SDK's own example does)
    const ok = await this.bridge.textContainerUpgrade(new TextContainerUpgrade({ containerID: c.id, containerName: c.name, content }))
    if (!ok) this.log(`text update refused (${c.name})`)
  }
}
