import { readFileSync } from 'node:fs'
import { defineConfig } from 'vitest/config'

const pkg = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8')) as { version: string }

// base './': the packed app (.ehpk) is served from wherever the Even app unpacks it, so its files are linked relatively.
// publicDir: what `nuauto glasses build` / `dev` put beside the code (the Dashboard widget's files, made for one homelab
// address under work/glasses/: never committed); none otherwise.
export default defineConfig({
  base: './',
  publicDir: process.env.NUAUTO_PUBLIC_DIR || false,
  define: { __APP_VERSION__: JSON.stringify(pkg.version) },
  server: { host: true, port: 5173, strictPort: true },
  build: { target: 'es2022' },
  test: { environment: 'node', include: ['tests/**/*.test.ts'] },
})
