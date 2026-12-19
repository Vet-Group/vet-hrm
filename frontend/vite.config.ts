import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import react from '@vitejs/plugin-react'
import type { Plugin } from 'vite'
import { defineConfig } from 'vitest/config'
import { erpFrontend } from './scripts/erp-dir.js'

// This app has no bundle of its own: the Workspace shell compiles the screens into its build (ADR-14). Vite only runs
// the tests, on the install of the erp checkout (VET_ERP_DIR), so there is one React. `@vet/ui` is this app's own
// install (its release tarball), so the app can lead the shell by a patch (ADR-14).
const erp = erpFrontend().replaceAll('\\', '/')
const ui = fileURLToPath(new URL('./node_modules/@vet/ui', import.meta.url))

// The libraries the shell shares with its spaces. `dedupe` alone leaves a second copy for the test files, and the
// testing libraries `require` react-dom from their own folder ("Invalid hook call"), so every import of these, and of
// their subpaths (`nuqs/adapters/react-router/v7`, `react/jsx-runtime`), resolves to the erp install.
const SHARED = [
  'react',
  'react-dom',
  'react-router',
  'react-router-dom',
  'nuqs',
  'swr',
  'frappe-react-sdk',
  '@testing-library/react',
  '@testing-library/dom',
  '@testing-library/user-event',
]
// Every import `@vet/ui` makes resolves from the erp install too: its required peers (the optional ones are test-only).
const uiPackage = JSON.parse(readFileSync(`${ui}/package.json`, 'utf8'))
for (const name of Object.keys(uiPackage.peerDependencies ?? {})) {
  if (!uiPackage.peerDependenciesMeta?.[name]?.optional && !SHARED.includes(name)) SHARED.push(name)
}
const SHARED_IMPORT = new RegExp(`^(${SHARED.join('|')})(/|$)`)

/** Resolves a shared library as an import from the erp checkout's own frontend does: to an absolute path in its `node_modules`. */
function sharedFromErp(): Plugin {
  return {
    name: 'vet-shared-from-erp',
    enforce: 'pre',
    async resolveId(source, _importer, options) {
      if (!SHARED_IMPORT.test(source)) return null
      const found = await this.resolve(source, `${erp}/package.json`, { ...options, skipSelf: true })
      // Falling back to this app's own copy would load a second React without a word.
      if (!found) throw new Error(`${source} is a shared library but the erp checkout does not install it`)
      return found
    },
  }
}

export default defineConfig({
  plugins: [sharedFromErp(), react()],
  resolve: {
    alias: [
      // For `vi.mock` only: the file of @vet/ui that a test replaces (`lib/frappe-core`), by the path the package's own
      // modules import it with, which is the one the mock must name.
      { find: /^@vet\/ui-src\//, replacement: `${ui}/src/` },
    ],
    // The ES build of a library that imports React, so that the import goes through the resolution above.
    mainFields: ['module', 'main'],
  },
  test: {
    environment: 'node',
    include: ['src/**/*.test.{ts,tsx}'],
    // The shared runner runs several jobs at once: a test that renders a long table with user events takes 5-9 s there.
    testTimeout: 15_000,
    setupFiles: ['src/test-support/vitest-setup.ts'],
    // @vet/ui ships TypeScript source, which Vite compiles with the tests.
    server: { deps: { inline: [/@vet\/ui/] } },
  },
})
