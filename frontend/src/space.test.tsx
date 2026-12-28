// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { parseAppSpace } from '@vet/ui'
import { HR_FEATURE, HR_KPI_FEATURE, HR_OPS_FEATURE, HR_PAY_FEATURE, HR_SELF_FEATURE } from './lib/hr-api'
import HrSpace from './space'
import { SPACE } from './space-data'

vi.mock('./routes/hr/overview', () => ({ HrOverview: () => <h1>screen overview</h1> }))
vi.mock('./routes/hr/requests', () => ({ HrRequests: () => <h1>screen requests</h1> }))
vi.mock('./routes/hr/payroll', () => ({ HrPayroll: () => <h1>screen payroll</h1> }))
vi.mock('./routes/hr/kpi', () => ({ HrKpi: () => <h1>screen kpi</h1> }))
vi.mock('./routes/hr/payroll-sheet', () => ({ HrPayrollSheet: () => <h1>screen pay-sheet</h1> }))
vi.mock('./routes/hr/payroll-rules', () => ({ HrPayrollRules: () => <h1>screen pay-rules</h1> }))
vi.mock('./routes/hr/attendance-board', () => ({ HrAttendanceBoard: () => <h1>screen attendance</h1> }))
vi.mock('./routes/hr/employees', () => ({ HrEmployees: () => <h1>screen employees</h1> }))
vi.mock('./routes/hr/report', () => ({ HrReport: () => <h1>screen report</h1> }))
vi.mock('./routes/hr/my-requests', () => ({ HrMyRequests: () => <h1>screen my-requests</h1> }))
vi.mock('./routes/hr/portal-home', () => ({ HrPortalHome: () => <h1>screen my-home</h1> }))
vi.mock('./routes/hr/my-days', () => ({ HrMyDays: () => <h1>screen my-days</h1> }))
vi.mock('./routes/hr/my-income', () => ({ HrMyIncome: () => <h1>screen my-income</h1> }))
vi.mock('./routes/hr/my-leave', () => ({ HrMyLeave: () => <h1>screen my-leave</h1> }))
vi.mock('./routes/hr/settings', () => ({ HrSettings: () => <h1>screen settings</h1> }))
vi.mock('./routes/hr/request-form', () => ({ HrRequestForm: ({ onBehalf }: { onBehalf?: boolean }) => <h1>{onBehalf ? 'screen file on behalf' : 'screen new request'}</h1> }))
vi.mock('./routes/hr/request-detail', () => ({ HrRequestDetail: () => <h1>screen request</h1> }))
vi.mock('./routes/hr/team-calendar', () => ({ HrTeamCalendar: () => <h1>screen team-calendar</h1> }))
vi.mock('./routes/hr/requests-to-decide', () => ({ HrRequestsToDecide: () => <h1>screen requests to decide</h1> }))
vi.mock('./routes/hr/leave-to-submit', () => ({ HrLeaveToSubmit: () => <h1>screen leave-to-submit</h1> }))

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn() // jsdom has no layout; the tab strip of the portal scrolls its active tab into view
})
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
    // `parseAppSpace` of this `@vet/ui` keeps only the screen keys it knows, so `phoneTab` (read by the shell from the raw JSON) is left out.
    const known = { ...SPACE, sub: SPACE.sub.map(({ id, label, path, features }) => ({ id, label, path, features })) }
    expect(parseAppSpace({ app: 'vet_hrm', ...SPACE })).toEqual({ app: 'vet_hrm', ...known })
  })

  it('puts the check-in on the phone bottom bar and nothing else', () => {
    expect(SPACE.sub.filter((screen) => 'phoneTab' in screen).map((screen) => [screen.id, screen.phoneTab])).toEqual([['hr-my-home', { icon: 'clock' }]])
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

  it('has distinct screens, none under the path of another but its own tabs', () => {
    const paths = SPACE.sub.map((screen) => screen.path)
    expect(new Set(paths).size).toBe(paths.length)
    for (const { id, path } of SPACE.sub) expect(SPACE.sub.filter((other) => other.path.startsWith(`${path}/`) && !('under' in other && other.under === id))).toEqual([])
    // The shell folds one level: a tab stands under a screen the menu itself lists.
    const heads = SPACE.sub.filter((screen) => !('under' in screen)).map((screen) => screen.id)
    for (const screen of SPACE.sub) if ('under' in screen) expect(heads).toContain(screen.under)
  })

  it('shows a person their own entries first and keeps the HR entries to the HR keys', () => {
    const own = SPACE.sub.slice(0, 5)
    expect(own.map((screen) => screen.path)).toEqual(['/hr/my/home', '/hr/my/cong', '/hr/my/requests', '/hr/my/leave', '/hr/my/thu-nhap'])
    for (const screen of own) expect(screen.features).toEqual([HR_SELF_FEATURE])
    for (const screen of SPACE.sub.slice(5)) expect([[HR_FEATURE], [HR_OPS_FEATURE], [HR_PAY_FEATURE, HR_FEATURE], [HR_KPI_FEATURE]]).toContainEqual(screen.features)
  })

  it('opens the KPI pay screen by its own key: the payer sees it alone, HR User and the board do not see it', () => {
    const staff = (...keys: string[]) => SPACE.sub.slice(5).filter((screen) => screen.features.some((key) => keys.includes(key))).map((screen) => screen.id)
    expect(staff(HR_SELF_FEATURE, HR_KPI_FEATURE)).toEqual(['hr-kpi'])
    expect(staff(HR_FEATURE, HR_OPS_FEATURE, HR_PAY_FEATURE)).not.toContain('hr-kpi')
    expect(staff(HR_PAY_FEATURE, HR_KPI_FEATURE)).toEqual(['hr-payroll', 'hr-pay-sheet', 'hr-kpi', 'hr-pay-rules'])
  })
})

describe('the routes of the space', () => {
  it.each(SPACE.sub.map((entry) => [entry.path, entry.id.replace('hr-', '')] as const))('open %s', async (path, name) => {
    open(path)
    expect(await screen.findByRole('heading', { name: `screen ${name}` })).toBeTruthy()
  })

  it.each([
    ['/hr/my/requests/new', 'screen new request'],
    ['/hr/my/requests/VHR-00001', 'screen request'],
    ['/hr/requests/VHR-00001', 'screen request'],
    ['/hr/requests/new', 'screen file on behalf'],
    ['/hr/my/team', 'screen team-calendar'],
    ['/hr/my/duyet', 'screen requests to decide'],
  ])('open %s', async (path, heading) => {
    open(path)
    expect(await screen.findByRole('heading', { name: heading })).toBeTruthy()
  })

  it('has the portal at /hr/my, which opens its first tab, with the tabs over each of its screens', () => {
    open('/hr/my')
    expect(screen.getByRole('heading', { name: 'screen my-home' })).toBeTruthy()
    expect(screen.getByRole('navigation', { name: 'Cổng nhân viên' })).toBeTruthy()
    cleanup()
    open('/hr/my/requests/new')
    expect(screen.getByRole('navigation', { name: 'Cổng nhân viên' })).toBeTruthy()
  })

  it('have no page at /hr itself, nor under an unknown name', () => {
    open('/hr')
    expect(screen.getByRole('heading', { name: 'Không tìm thấy màn này' })).toBeTruthy()
    cleanup()
    open('/hr/unknown')
    expect(screen.getByRole('heading', { name: 'Không tìm thấy màn này' })).toBeTruthy()
  })
})

describe('an old link to the page of 2026', () => {
  function Address() {
    const { pathname, search } = useLocation()
    return <output>{pathname + search}</output>
  }

  it.each([
    ['?tab=cong', '/hr/my/cong?year=2026'],
    ['?tab=don', '/hr/my/requests?year=2026'],
    ['?tab=luong', '/hr/my/thu-nhap?year=2026'],
    ['', '/hr/my/thu-nhap?year=2026'],
  ])('opens the screen that holds the data now: %s', async (search, target) => {
    render(
      <MemoryRouter initialEntries={[`/hr/my/2026${search}`]}>
        <Address />
        <Routes>
          <Route path="/hr/*" element={<HrSpace />} />
        </Routes>
      </MemoryRouter>,
    )
    expect(await screen.findByText(target)).toBeTruthy()
  })
})
