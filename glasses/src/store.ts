// What the app keeps between runs: the glasses' key and the homelab's address. Inside the Even app: its storage for
// this plugin (bridge.setLocalStorage); elsewhere (the preview, tests): the browser's localStorage.
export interface Store {
  get(key: string): Promise<string | null>
  set(key: string, value: string): Promise<void>
}

export const KEY = 'nuauto.key' // + '@' + the homelab's address: a key per page it was paired with (keyName)
export const BASE = 'nuauto.base'
// The Dashboard widget's token (read-only), where the Even app's widget reads it: widget/manifest.json's config.token
// (source localStorage). One for the build's homelab (a widget is built for one address).
export const WIDGET = 'nuauto.widget'

/** Where the key for this homelab address is kept (so the demo page's pairing and the homelab's never mix). */
export function keyName(base: string): string {
  return `${KEY}@${base}`
}

export class BrowserStore implements Store {
  constructor(private prefix = '') {}
  async get(key: string): Promise<string | null> {
    try {
      return localStorage.getItem(this.prefix + key)
    } catch {
      return null
    }
  }
  async set(key: string, value: string): Promise<void> {
    try {
      if (value) localStorage.setItem(this.prefix + key, value)
      else localStorage.removeItem(this.prefix + key)
    } catch {
      /* private mode: nothing kept */
    }
  }
}

type BridgeStorage = { getLocalStorage(k: string): Promise<string>; setLocalStorage(k: string, v: string): Promise<boolean> }

/** The Even app's storage, with the browser's as a copy (so a failed bridge call loses nothing). */
export class BridgeStore implements Store {
  private local = new BrowserStore()
  constructor(private bridge: BridgeStorage) {}
  async get(key: string): Promise<string | null> {
    try {
      const v = await this.bridge.getLocalStorage(key)
      if (typeof v === 'string' && v) return v
    } catch {
      /* fall back to the copy */
    }
    return this.local.get(key)
  }
  async set(key: string, value: string): Promise<void> {
    await this.local.set(key, value)
    try {
      await this.bridge.setLocalStorage(key, value)
    } catch {
      /* the copy has it */
    }
  }
}

/** A homelab address as the app uses it: http(s)://host[:port], nothing after. null: not one. */
export function normBase(s: string): string | null {
  const t = (s || '').trim()
  if (!t) return null
  try {
    const u = new URL(/^https?:\/\//i.test(t) ? t : `http://${t}`)
    if (u.username || u.password) return null
    return `${u.protocol}//${u.host}`
  } catch {
    return null
  }
}
