// The glasses' calls to NUauto's homelab page (src/nuauto/glasses.py). Their key goes in a header, never a cookie.
// A read that fails is retried by the app (offline mode); an action is never resent by itself: after a timeout
// the app reads the screen again to show what really happened.
import type { Act, ActResult, Screen } from './protocol'

export const TIMEOUT_MS = 8000

export type ErrorKind = 'offline' | 'timeout' | 'unpaired' | 'refused' | 'server'

export class ApiError extends Error {
  constructor(public kind: ErrorKind, message: string, public status = 0) {
    super(message)
  }
}

type Fetch = (url: string, init: RequestInit) => Promise<Response>

export class Api {
  constructor(public base: string, public key: string | null, private fetcher: Fetch = (u, i) => fetch(u, i)) {}

  screen(id: string, after?: string): Promise<Screen> {
    const q = new URLSearchParams({ id })
    if (after) q.set('after', after)
    return this.call<Screen>('GET', `/api/glasses/screen?${q}`)
  }

  act(body: Act): Promise<ActResult> {
    return this.call<ActResult>('POST', '/api/glasses/act', body)
  }

  pair(code: string, name: string): Promise<{ key: string; name: string; protocol: number }> {
    return this.call('POST', '/api/glasses/pair', { code, name }, false)
  }

  private async call<T>(method: 'GET' | 'POST', path: string, body?: unknown, auth = true): Promise<T> {
    if (!this.base) throw new ApiError('offline', "No homelab address yet: type it on the phone, in NUauto's page.")
    const ctl = new AbortController()
    const timer = setTimeout(() => ctl.abort(), TIMEOUT_MS)
    const headers: Record<string, string> = {}
    if (auth && this.key) headers.Authorization = `Bearer ${this.key}`
    if (method === 'POST') {
      headers['Content-Type'] = 'application/json'
      headers['X-NUauto'] = '1'
    }
    let r: Response
    let data: { error?: unknown; pair?: unknown } | null = null
    try {
      r = await this.fetcher(this.base.replace(/\/+$/, '') + path, {
        method, headers, body: body === undefined ? undefined : JSON.stringify(body),
        signal: ctl.signal, cache: 'no-store', credentials: 'omit',
      })
      try {
        data = await r.json()
      } catch {
        data = null
      }
    } catch {
      throw ctl.signal.aborted
        ? new ApiError('timeout', 'The homelab took too long to answer.')
        : new ApiError('offline', "Can't reach the homelab (is Tailscale on?).")
    } finally {
      clearTimeout(timer)
    }
    if (r.ok) return data as T
    const msg = data && typeof data.error === 'string' ? data.error : `The homelab answered ${r.status}.`
    if (r.status === 403 && data?.pair) throw new ApiError('unpaired', msg, 403)
    if ([400, 403, 404, 409].includes(r.status)) throw new ApiError('refused', msg, r.status)
    throw new ApiError('server', msg, r.status)
  }
}
