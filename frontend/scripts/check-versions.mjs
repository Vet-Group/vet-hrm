// The libraries this app shares with the Workspace shell (React, the router, the tools) must be the exact versions of
// the erp checkout's frontend/package.json: the screens are compiled into the shell's build with erp's install
// (ADR-14), while this app's own tests resolve some of them from its own install. A drift fails here, and the fix is to
// change this app's package.json.
// VET_ALLOW_LEAD=1 (set only by this app's own CI, which checks against an older erp tag) lets a library lead the shell
// inside the same major (a later minor or patch; 0.x: a later patch), so it can move here first. erp's `child-apps` job
// runs this script without it, so the erp pull request that pins a tag of this app must take the same versions: a
// build never ships versions other than the ones tested.
// `@vet/ui` is a release URL of the vet-ui repository; it may always lead by a patch (same 0.minor, patch at least the
// shell's), so a fix released as a patch needs no change in erp first.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { erpFrontend } from './erp-dir.js'

const read = (path) => JSON.parse(readFileSync(path, 'utf8'))
const mine = read(fileURLToPath(new URL('../package.json', import.meta.url)))
const erp = read(resolve(erpFrontend(), 'package.json'))
const theirs = { ...erp.devDependencies, ...erp.dependencies }
const EXACT = /^\d+\.\d+\.\d+$/
const UI_URL = /^https:\/\/github\.com\/Vet-Group\/vet-ui\/releases\/download\/v(\d+)\.(\d+)\.(\d+)\/vet-ui-\1\.\2\.\3\.tgz$/
const uiVersion = (spec) => UI_URL.exec(spec)?.slice(1).map(Number)
const parts = (version) => version.split('.').map(Number)
const allowLead = process.env.VET_ALLOW_LEAD === '1'
// `mine` is a later minor or patch of `shell`'s major (0.x: a later patch of its minor, where a minor may break).
const leads = (mine, shell) => {
  const [a, b] = [parts(mine), parts(shell)]
  if (a[0] !== b[0] || (a[0] === 0 && a[1] !== b[1])) return false
  return a[1] > b[1] || (a[1] === b[1] && a[2] >= b[2])
}

const problems = []
const leading = []
for (const section of ['dependencies', 'devDependencies']) {
  for (const [name, version] of Object.entries(mine[section] ?? {})) {
    if (name === '@vet/ui') {
      const have = uiVersion(version)
      const shell = uiVersion(theirs[name])
      if (!have) problems.push(`${name} ${version}: not a release URL of vet-ui`)
      else if (!shell) problems.push(`${name}: erp declares ${theirs[name]}, not a release URL of vet-ui`)
      else if (have[0] !== shell[0] || have[1] !== shell[1] || have[2] < shell[2]) {
        problems.push(`${name}: ${have.join('.')} here, ${shell.join('.')} in erp (same 0.minor, patch not older)`)
      }
    } else if (!EXACT.test(version)) problems.push(`${name} ${version}: not an exact version`)
    else if (!(name in theirs)) problems.push(`${name}: not in erp's package.json, so the shell's build cannot resolve it`)
    else if (!EXACT.test(theirs[name])) problems.push(`${name}: erp declares ${theirs[name]}, not an exact version`)
    else if (theirs[name] === version) continue
    else if (!allowLead) problems.push(`${name}: ${version} here, ${theirs[name]} in erp`)
    else if (!leads(version, theirs[name])) problems.push(`${name}: ${version} here, ${theirs[name]} in erp (same major, not older)`)
    else leading.push(`${name} ${version} (erp: ${theirs[name]})`)
  }
}
// What the shell's build resolves for the screens, which they must therefore declare for their own tests and types.
for (const name of ['react', 'react-dom', 'react-router-dom', 'nuqs', 'swr', 'frappe-react-sdk']) {
  if (!mine.devDependencies?.[name]) problems.push(`${name}: a shared library missing from devDependencies`)
}
if (problems.length) {
  console.error(`The versions differ from the erp checkout:\n${problems.map((line) => `  ${line}`).join('\n')}`)
  process.exit(1)
}
if (leading.length) console.log(`ahead of the erp checkout, the erp pin must take these: ${leading.join(', ')}`)
console.log(leading.length ? 'versions match the erp checkout or lead it' : 'versions match the erp checkout')
