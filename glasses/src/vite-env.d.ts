/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** The homelab page's address, http://<tailscale ip>:8766 (set by `nuauto glasses build` / `dev`). */
  readonly VITE_NUAUTO_BASE?: string
  readonly VITE_NUAUTO_ALIAS?: string // (a build for HTTPS) the http address it was paired with before: its key carries over
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
