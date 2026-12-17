/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** The homelab page's address, http://<tailscale ip>:8766 (set by `nuauto glasses build` / `dev`). */
  readonly VITE_NUAUTO_BASE?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
