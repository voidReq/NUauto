// Start: find the Even app's bridge (else draw fake glasses in the page: the browser preview and the tests), read the
// homelab's address and the key, and show the first screen.
import { waitForEvenAppBridge, type EvenAppBridge } from '@evenrealities/even_hub_sdk'
import { Api } from './api'
import { App } from './app'
import { FakeGlasses, type Press } from './fake'
import { EvenGlasses, type Glasses } from './glasses'
import { GestureFilter } from './input'
import { Phone } from './phone'
import { BASE, BridgeStore, BrowserStore, normBase, type Store } from './store'

declare const __APP_VERSION__: string

const params = new URLSearchParams(location.search)
const DEV_CODE = 'nuauto.devcode' // the last pairing code taken from the address

function sleep(ms: number): Promise<void> {
  return new Promise((r) => setTimeout(r, ms))
}

/** Whether this page runs inside the Even app (its WebView puts flutter_inappwebview on the page). */
async function inEvenApp(ms: number): Promise<boolean> {
  const has = () => typeof (window as unknown as { flutter_inappwebview?: { callHandler?: unknown } })
    .flutter_inappwebview?.callHandler === 'function'
  for (let waited = 0; waited < ms && !has(); waited += 100) await sleep(100)
  return has()
}

async function bridgeWithin(ms: number): Promise<EvenAppBridge> {
  return Promise.race([
    waitForEvenAppBridge(),
    sleep(ms).then(() => {
      throw new Error('The Even app did not answer.')
    }),
  ])
}

async function main(): Promise<void> {
  const version = typeof __APP_VERSION__ === 'string' ? __APP_VERSION__ : 'dev'
  const fake = params.get('fake') === '1' || !(await inEvenApp(3000))
  const phone = new Phone(fake ? 'fake' : 'even', version)
  const report = (m: string) => { // (the phone's Details > Problems, and the console: the simulator shows it)
    console.warn(`[nuauto] ${m}`)
    phone.error(m)
  }
  phone.say('Starting...')
  let glasses: Glasses
  let store: Store
  if (fake) {
    const el = document.getElementById('glasses')
    document.getElementById('glasses-wrap')!.hidden = false
    const g = new FakeGlasses(el)
    g.dupes = params.get('dupes') === '1'
    ;(window as unknown as { __glasses: FakeGlasses }).__glasses = g
    const keys: Record<string, Press> = { ArrowUp: 'up', ArrowDown: 'down', Enter: 'tap', Backspace: 'double', Escape: 'double' }
    el?.addEventListener('keydown', (e) => {
      if (e.repeat) return
      if (e.key === 's') g.speak(1.5) // (talking, while the microphone is on: h held, or after "Answer by voice")
      else if (e.key === 'h') g.press('hold')
      else if (keys[e.key]) g.press(keys[e.key])
      else return
      e.preventDefault()
    })
    el?.addEventListener('keyup', (e) => {
      if (e.key === 'h') g.press('release')
    })
    glasses = g
    store = new BrowserStore()
  } else {
    let bridge: EvenAppBridge
    try {
      bridge = await bridgeWithin(8000)
    } catch (e) {
      phone.say(`${(e as Error).message} Close NUauto and open it again.`)
      return
    }
    const g = new EvenGlasses(bridge)
    g.log = report
    glasses = g
    store = new BridgeStore(bridge)
  }
  // the homelab's address: the one in the address (dev, demo, simulator), else the build's (`nuauto glasses build`),
  // else the last one typed on the phone (a build without one: the browser preview)
  const base = normBase(params.get('base') || '') || normBase(import.meta.env.VITE_NUAUTO_BASE || '') ||
    normBase((await store.get(BASE)) || '') || ''
  const app = new App(glasses, new Api(base, null), store)
  if (base === normBase(import.meta.env.VITE_NUAUTO_BASE || '')) {
    app.alias = normBase(import.meta.env.VITE_NUAUTO_ALIAS || '') || ''
  }
  app.onChange = (v) => phone.view(v)
  app.log = report
  phone.bind(app, store)
  const filter = new GestureFilter((g) => app.gesture(g))
  glasses.onGesture((g, raw) => {
    phone.event(g, raw)
    filter.push(g, glasses.page?.body.kind === 'list')
  })
  glasses.onStatus((s) => {
    app.status(s)
    phone.glassesStatus(s)
  })
  glasses.onAudio((pcm) => app.audio(pcm))
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) app.hidden()
    else void app.refresh()
  })
  window.addEventListener('online', () => void app.refresh())
  ;(window as unknown as { __app: App }).__app = app
  // (`nuauto glasses dev --demo` / sim: a one-time code in the address pairs by itself, once: a new code (a new demo
  // run) replaces a key kept from an older one, and reloading the page never sends a used code again)
  const code = params.get('pair')
  if (code && base && (await store.get(DEV_CODE)) !== code) {
    await store.set(DEV_CODE, code)
    try {
      await app.pair(code, 'G2 glasses (dev)')
      return
    } catch (e) {
      phone.error(`pairing from the address: ${(e as Error).message}`)
    }
  }
  await app.start()
}

main().catch((e) => {
  const el = document.getElementById('status')
  if (el) el.textContent = `NUauto could not start: ${(e as Error)?.message || e}`
})
