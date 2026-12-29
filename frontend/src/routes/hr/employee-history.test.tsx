// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { RouterProvider, createMemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Query } from '@vet/ui'
import * as api from '../../lib/hr-api'
import type { EmployeeHistory, EmployeeRow, PayRow } from '../../types/hr'
import { payChange } from './employee-history'
import { HrEmployees } from './employees'

vi.mock('../../lib/hr-api', async (original) => ({
  ...(await original<typeof import('../../lib/hr-api')>()),
  useHrEmployees: vi.fn(),
  useEmployeeHistory: vi.fn(),
  useHrOps: vi.fn(),
}))

vi.mock('./direct-manager', () => ({ DirectManager: () => null }))

const screenWidth = (narrow: boolean) => vi.stubGlobal('matchMedia', () => ({ matches: narrow, addEventListener: () => {}, removeEventListener: () => {} }))
const answer = <T,>(data: T): Query<T> => ({ data, loading: false, error: null, offline: false, reload: () => {} })

const person = (name: string, employee_name: string): EmployeeRow => ({ name, employee_name, department: 'Phòng Mẫu', designation: null, status: 'Active', date_of_joining: '2025-01-01', manager_name: null })
const pay = (name: string, from_date: string, amounts: Partial<PayRow> = {}): PayRow => ({
  name,
  from_date,
  to_date: null,
  upcoming: false,
  base: 1000,
  custom_vn_si_base: 800,
  custom_vn_lunch: 300,
  custom_vn_childcare: 0,
  custom_vn_housing: null,
  custom_vn_other_allowance: 0,
  custom_vn_responsibility: 0,
  ...amounts,
})
const history = (extra: Partial<EmployeeHistory> = {}): EmployeeHistory => ({
  employee: 'HR-EMP-1',
  employee_name: 'Người A',
  positions: [
    { from_date: '2026-01-01', to_date: null, department: 'Phòng Hai', designation: 'Trưởng nhóm', branch: null, upcoming: false },
    { from_date: '2025-01-01', to_date: '2025-12-31', department: 'Phòng Một', designation: 'Nhân viên', branch: 'Chi nhánh Mẫu', upcoming: false },
  ],
  pay: [pay('SSA-2', '2026-01-01', { base: 1500, custom_vn_lunch: 200 }), pay('SSA-1', '2025-01-01', { to_date: '2025-12-31' })],
  positions_lark_until: '2026-12-31',
  pay_lark_until: '2026-12-30',
  ...extra,
})

const page = (path = '/hr/employees') => {
  const router = createMemoryRouter([{ path: '*', element: <HrEmployees /> }], { initialEntries: ['/before', path], initialIndex: 1 })
  render(<RouterProvider router={router} />)
  return router
}
const panel = () => screen.queryByRole('complementary', { name: 'Người A' })
const texts = (region: string) => within(screen.getByRole('region', { name: region })).getAllByRole('listitem').map((item) => item.textContent)

beforeEach(() => {
  screenWidth(false)
  vi.mocked(api.useHrEmployees).mockReturnValue(answer({ rows: [person('HR-EMP-1', 'Người A'), person('HR-EMP-2', 'Người B')], total: 2 }))
  vi.mocked(api.useEmployeeHistory).mockReturnValue(answer(history()))
  vi.mocked(api.useHrOps).mockReturnValue(true)
})
afterEach(cleanup)

describe('the address of the open person', () => {
  it('opens from the name or anywhere on the row, takes the keyboard in, and gives it back on close', async () => {
    const router = page('/hr/employees?status=Left')
    expect(panel()).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Người A' }))
    await waitFor(() => expect(router.state.location.search).toBe('?status=Left&open=HR-EMP-1'))
    expect(api.useEmployeeHistory).toHaveBeenLastCalledWith('HR-EMP-1')
    expect(panel()!.contains(document.activeElement)).toBe(true)
    fireEvent.click(within(panel()!).getByRole('button', { name: 'Đóng' }))
    await waitFor(() => expect(panel()).toBeNull())
    expect(router.state.location.search).toBe('?status=Left')
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Người A' }))
    fireEvent.click(within(screen.getByRole('row', { name: /Người B/ })).getByText('Phòng Mẫu'))
    await waitFor(() => expect(router.state.location.search).toBe('?status=Left&open=HR-EMP-2'))
  })

  it('closes with the Back button, one step for several people', async () => {
    const router = page()
    fireEvent.click(screen.getByRole('button', { name: 'Người A' }))
    await waitFor(() => expect(router.state.location.search).toBe('?open=HR-EMP-1'))
    fireEvent.click(screen.getByRole('button', { name: 'Người B' }))
    await waitFor(() => expect(router.state.location.search).toBe('?open=HR-EMP-2'))
    await act(() => router.navigate(-1))
    expect([router.state.location.pathname, router.state.location.search]).toEqual(['/hr/employees', ''])
  })

  it('opened by a link, closes without leaving the screen', async () => {
    const router = page('/hr/employees?open=HR-EMP-1')
    fireEvent.click(within(panel()!).getByRole('button', { name: 'Đóng' }))
    await waitFor(() => expect(panel()).toBeNull())
    expect([router.state.location.pathname, router.state.location.search]).toEqual(['/hr/employees', ''])
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Người A' }))
  })

  it.each(['Đóng', 'Back'])('closed with %s after a filter took the person off the list, leaves the keyboard in the search box', async (way) => {
    vi.mocked(api.useHrEmployees).mockImplementation((status) => answer({ rows: status === 'Left' ? [person('HR-EMP-2', 'Người B')] : [person('HR-EMP-1', 'Người A')], total: 1 }))
    const router = page('/hr/employees?status=Left')
    fireEvent.click(screen.getByRole('button', { name: 'Người B' }))
    await waitFor(() => expect(router.state.location.search).toBe('?status=Left&open=HR-EMP-2'))
    fireEvent.change(screen.getByLabelText('Trạng thái'), { target: { value: 'Active' } })
    await waitFor(() => expect(router.state.location.search).toBe('?open=HR-EMP-2'))
    if (way === 'Đóng') {
      fireEvent.click(within(screen.getByRole('complementary', { name: 'Người A' })).getByRole('button', { name: 'Đóng' }))
      // The new filter stays, and the person is not on its list.
      await waitFor(() => expect(router.state.location.search).toBe(''))
      expect(document.activeElement).toBe(screen.getByLabelText('Tìm theo tên'))
    }
    // Back is the list as it was before the panel, with the person on it.
    await act(() => router.navigate(-1))
    expect([router.state.location.pathname, router.state.location.search]).toEqual(['/hr/employees', '?status=Left'])
    expect(screen.queryByRole('complementary')).toBeNull()
    if (way === 'Back') expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Người B' }))
  })

  it('opens from the card of a phone, as a dialog that Escape closes', async () => {
    screenWidth(true)
    page()
    const card = within(screen.getByRole('list', { name: 'Nhân viên' })).getByRole('button', { name: /Người A/ })
    card.focus()
    fireEvent.click(card)
    const dialog = await screen.findByRole('dialog', { name: 'Người A' })
    expect(within(dialog).getByRole('region', { name: 'Lịch sử lương' })).toBeTruthy()
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    await waitFor(() => expect(document.activeElement).toBe(card))
  })
})

describe('the history', () => {
  it('shows the positions and the pay, each pay row with what it changed, and where to add', () => {
    page('/hr/employees?open=HR-EMP-1')
    expect(texts('Quá trình công tác')).toEqual(['Từ 01/01/2026Phòng Hai · Trưởng nhóm', 'Từ 01/01/2025 đến 31/12/2025Phòng Một · Nhân viên · Chi nhánh Mẫu'])
    const [latest, first] = texts('Lịch sử lương')
    expect(latest).toMatch(/^Từ 01\/01\/2026Lương gross/)
    expect(latest).toContain('So với dòng trước: Lương gross +500 ₫; Phụ cấp ăn trưa -100 ₫.')
    expect(first).toContain('Từ 01/01/2025 đến 31/12/2025')
    expect(first).toContain('Dòng đầu tiên có trên ERP.')
    // An allowance nobody gets has no line.
    expect(first).not.toContain('Phụ cấp nhà ở')
    expect(screen.getByRole('link', { name: 'Mở hồ sơ trong Desk' }).getAttribute('href')).toBe('/desk/employee/HR-EMP-1')
    // The newest row is the one to copy: a new form would start with every allowance blank.
    expect(screen.getByRole('link', { name: 'Mở dòng lương mới nhất' }).getAttribute('href')).toBe(`/desk/salary-structure-assignment/${history().pay![0]!.name}`)
    expect(screen.getByRole('region', { name: 'Lịch sử lương' }).textContent).toContain('Dòng chỉ có hiệu lực sau khi bấm Ghi sổ (Submit).')
    expect(panel()!.textContent).not.toContain('Sắp áp dụng')
  })

  it('says at each block until when its change is made in the Lark Base', () => {
    const lark = () => ['Quá trình công tác', 'Lịch sử lương'].map((name) => /Đến chiều [^,]+, .+? trong Lark Base/.exec(screen.getByRole('region', { name }).textContent!)?.[0])
    page('/hr/employees?open=HR-EMP-1')
    expect(lark()).toEqual(['Đến chiều 31/12/2026, đổi vị trí trong Lark Base', 'Đến chiều 30/12/2026, thêm dòng lương trong Lark Base'])
    expect(screen.getByRole('region', { name: 'Lịch sử lương' }).textContent).toContain('sau đó thêm ở ERP.')
    cleanup()
    vi.mocked(api.useEmployeeHistory).mockReturnValue(answer(history({ pay_lark_until: null })))
    page('/hr/employees?open=HR-EMP-1')
    expect(lark()).toEqual(['Đến chiều 31/12/2026, đổi vị trí trong Lark Base', undefined])
    // A change made in ERP before the cutover is written over every night: no way to one.
    expect(screen.queryByRole('link', { name: 'Đổi vị trí trong Desk' })).toBeNull()
  })

  it('marks a position and a pay row that are still to start', () => {
    const { positions, pay: rows } = history()
    vi.mocked(api.useEmployeeHistory).mockReturnValue(answer(history({ positions: [{ ...positions[0]!, upcoming: true }, positions[1]!], pay: [{ ...rows![0]!, upcoming: true }, rows![1]!] })))
    page('/hr/employees?open=HR-EMP-1')
    for (const region of ['Quá trình công tác', 'Lịch sử lương']) expect(texts(region).map((text) => text!.includes('Sắp áp dụng'))).toEqual([true, false])
  })

  it('has no word of pay for who may not read it', () => {
    vi.mocked(api.useEmployeeHistory).mockReturnValue(answer(history({ pay: null, pay_lark_until: null })))
    page('/hr/employees?open=HR-EMP-1')
    expect(texts('Quá trình công tác')).toHaveLength(2)
    expect(panel()!.textContent).not.toMatch(/lương|₫/i)
    expect(within(panel()!).getAllByRole('link')).toHaveLength(1)
  })

  it('tells who only reads nothing about making changes', () => {
    vi.mocked(api.useHrOps).mockReturnValue(false)
    vi.mocked(api.useEmployeeHistory).mockReturnValue(answer(history({ positions_lark_until: null, pay_lark_until: null })))
    page('/hr/employees?open=HR-EMP-1')
    expect(texts('Lịch sử lương')).toHaveLength(2)
    expect(within(panel()!).getAllByRole('link').map((link) => link.textContent)).toEqual(['Mở hồ sơ trong Desk'])
    expect(panel()!.textContent).not.toContain('Lark Base')
  })

  it('says when there is no row, and stops naming the Lark Base from the cutover on', () => {
    vi.mocked(api.useEmployeeHistory).mockReturnValue(answer(history({ positions: [], pay: [], positions_lark_until: null, pay_lark_until: null })))
    page('/hr/employees?open=HR-EMP-1')
    expect(screen.getByText('Chưa có dòng nào.')).toBeTruthy()
    expect(screen.getByText('Không có dòng lương nào bạn được xem.')).toBeTruthy()
    expect(panel()!.textContent).not.toContain('Lark Base')
    expect(screen.getByRole('link', { name: 'Thêm dòng lương trong Desk' }).getAttribute('href')).toBe('/desk/salary-structure-assignment/new?employee=HR-EMP-1')
    expect(screen.getByRole('link', { name: 'Đổi vị trí trong Desk' }).getAttribute('href')).toBe('/desk/employee-transfer/new?employee=HR-EMP-1')
  })

  it('keeps the way to the Desk when the history cannot be read', () => {
    vi.mocked(api.useEmployeeHistory).mockReturnValue({
      data: undefined,
      loading: false,
      error: { kind: 'server', status: 500, title: 'Không tải được', message: 'Thử lại sau.' },
      offline: false,
      reload: () => {},
    } as unknown as Query<EmployeeHistory>)
    page('/hr/employees?open=HR-EMP-1')
    const shown = screen.getByRole('complementary', { name: 'HR-EMP-1' })
    expect(shown.textContent).toContain('Không tải được')
    expect(within(shown).getByRole('link', { name: 'Mở hồ sơ trong Desk' })).toBeTruthy()
  })
})

describe('the difference of a pay row', () => {
  it('names each amount that moved, a blank counting as 0', () => {
    expect(payChange(pay('b', '2026-01-01', { custom_vn_housing: 50, custom_vn_lunch: null }), pay('a', '2025-01-01'))).toBe('So với dòng trước: Phụ cấp ăn trưa -300 ₫; Phụ cấp nhà ở +50 ₫.')
  })
  it('says when no amount moved, and which row is the first', () => {
    expect(payChange(pay('b', '2026-01-01', { custom_vn_housing: 0 }), pay('a', '2025-01-01'))).toBe('Số tiền không đổi so với dòng trước.')
    expect(payChange(pay('a', '2025-01-01'), undefined)).toBe('Dòng đầu tiên có trên ERP.')
  })
})
