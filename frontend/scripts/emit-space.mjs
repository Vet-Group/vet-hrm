// Writes the data of the HR space to vet_hrm/public/workspace/space.json (ADR-14). The Workspace
// reads that file for the sidebar and Ctrl+K; the screens themselves are compiled into the shell by the image build
// (src/space.tsx). Node strips the types of space-data.ts, which has no import but types.
import { mkdirSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { SPACE } from '../src/space-data.ts'

const out = fileURLToPath(new URL('../../vet_hrm/public/workspace/', import.meta.url))
mkdirSync(out, { recursive: true })
writeFileSync(`${out}space.json`, `${JSON.stringify(SPACE, null, 2)}\n`)
console.log(`wrote ${out}space.json`)
