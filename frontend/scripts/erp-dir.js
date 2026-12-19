import { existsSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * The `frontend` folder of the erp checkout this app is checked with (`VET_ERP_DIR`, the root of the checkout, after
 * `npm ci` in its `frontend`): it holds the one install of React and its companions that every test and the
 * Workspace build use (ADR-14). `@vet/ui` is not read from it: this app installs the package itself.
 */
export function erpFrontend() {
  const root = process.env.VET_ERP_DIR
  if (!root) throw new Error('VET_ERP_DIR is not set: it is the root of an erp checkout (see README.md)')
  const frontend = resolve(root, 'frontend')
  for (const needed of ['node_modules/react/package.json']) {
    if (!existsSync(resolve(frontend, needed))) throw new Error(`VET_ERP_DIR=${root} has no frontend/${needed}: is it an erp checkout with \`npm ci\` run in frontend?`)
  }
  return frontend
}
