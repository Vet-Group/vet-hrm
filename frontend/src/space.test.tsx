// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { parseAppSpace } from '@vet/ui'
import { HR_FEATURE } from './lib/hr-api'
import HrSpace from './space'
import { SPACE } from './space-data'

vi.mock('./routes/hr/overview', () => ({ HrOverview: () => <h1>screen overview</h1> }))
vi.mock('./routes/hr/requests', () => ({ HrRequests: () => <h1>screen requests</h1> }))
vi.mock('./routes/hr/payroll', () => ({ HrPayroll: () => <h1>screen payroll</h1> }))
vi.mock('./routes/hr/employees', () => ({ HrEmployees: () => <h1>screen employees</h1> }))

afterEach(cleanup)

/** The space as the shell mounts it: at `/hr/*`, inside the Workspace's own routes. */
function open(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="hr/*" element={<HrSpace />} />
        <Route path="*" element={<h1>shell not found</h1>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('the data of the space', () => {
  it('is a space the shell reads', () => {
    expect(parseAppSpace({ app: 'vet_hrm', ...SPACE })).toEqual({ app: 'vet_hrm', ...SPACE })
  })

  // The rules of vet_erp.vet_workspace.app_spaces, which leaves out a space that breaks one of them.
  it('keeps the rules of the server that lists it', () => {
    expect(SPACE.id).toMatch(/^[a-z][a-z0-9-]*$/)
    expect(Number.isFinite(SPACE.order)).toBe(true)
    expect(SPACE.label.trim()).not.toBe('')
    expect(SPACE.icon.trim()).not.toBe('')
    expect(new Set(SPACE.sub.map((screen) => screen.id)).size).toBe(SPACE.sub.length)
    for (const screen of SPACE.sub) {
      expect(screen.path).toMatch(new RegExp(`^/${SPACE.id}(/[A-Za-z0-9_-]+)*$`))
      expect(screen.label.trim()).not.toBe('')
      expect(screen.features.length).toBeGreaterThan(0)
    }
  })

  it('has distinct screens, none under the path of another', () => {
    const paths = SPACE.sub.map((screen) => screen.path)
    expect(new Set(paths).size).toBe(paths.length)
    for (const path of paths) expect(paths.filter((other) => other.startsWith(`${path}/`))).toEqual([])
  })

  it('shows every screen to the one feature of the space', () => {
    for (const screen of SPACE.sub) expect(screen.features).toEqual([HR_FEATURE])
  })
})

describe('the routes of the space', () => {
  it.each(SPACE.sub.map((entry) => [entry.path, entry.id.replace('hr-', '')] as const))('open %s', (path, name) => {
    open(path)
    expect(screen.getByRole('heading', { name: `screen ${name}` })).toBeTruthy()
  })

  it('have no page at /hr itself, nor under an unknown name', () => {
    open('/hr')
    expect(screen.getByRole('heading', { name: 'Không tìm thấy màn này' })).toBeTruthy()
    cleanup()
    open('/hr/unknown')
    expect(screen.getByRole('heading', { name: 'Không tìm thấy màn này' })).toBeTruthy()
  })
})
