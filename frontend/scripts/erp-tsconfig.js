// Writes tsconfig.erp.json, the config `npm run typecheck` uses: tsconfig.json plus the paths of the erp checkout
// (VET_ERP_DIR) that TypeScript cannot read from the environment: React's types are the ones of its install, since
// the types of `@vet/ui` and of these screens must be one copy, or `className`, `ref` and `style` of one are not
// those of the other.
import { writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { erpFrontend } from './erp-dir.js'

const erp = erpFrontend().replaceAll('\\', '/')
const types = (name) => [`${erp}/node_modules/@types/${name}`]
const paths = {
  react: types('react'),
  'react/jsx-runtime': [`${erp}/node_modules/@types/react/jsx-runtime`],
  'react/jsx-dev-runtime': [`${erp}/node_modules/@types/react/jsx-dev-runtime`],
  'react-dom': types('react-dom'),
  'react-dom/client': [`${erp}/node_modules/@types/react-dom/client`],
}
const config = { extends: './tsconfig.json', compilerOptions: { paths } }
writeFileSync(resolve(fileURLToPath(new URL('..', import.meta.url)), 'tsconfig.erp.json'), `${JSON.stringify(config, null, 2)}\n`)
