// @vitest-environment jsdom
import { cleanup, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Query } from '@vet/ui'
import * as api from '../../lib/hr-api'
import type { EmployeeRow, HrOverviewData, HrRequestRow, PayrollMonths } from '../../types/hr'
import { HrEmployees } from './employees'
import { HrOverview } from './overview'
import { HrPayroll } from './payroll'
import { HrRequests } from './requests'

vi.mock('../../lib/hr-api', async (original) => ({
  ...(await original<typeof import('../../lib/hr-api')>()),
  useHrOverview: vi.fn(),
  useHrRequests: vi.fn(),
  usePayrollMonths: vi.fn(),
  useHrEmployees: vi.fn(),
}))

afterEach(cleanup)

const answer = <T,>(data: T): Query<T> => ({ data, loading: false, error: null, offline: false, reload: () => {} })

const page = (element: React.ReactNode, path = '/') => render(<MemoryRouter initialEntries={[path]}>{element}</MemoryRouter>)

describe('the overview', () => {
  const data: HrOverviewData = {
    requests_pending: 7,
    advances_pending: 2,
    employees_active: 120,
    latest_payroll_month: { name: '2026-11', month: '2026-11', status: 'Published' },
  }

  it('counts what waits and links each card to its list', () => {
    vi.mocked(api.useHrOverview).mockReturnValue(answer(data))
    page(<HrOverview />)
    const hrefs = Object.fromEntries(screen.getAllByRole('link').map((link) => [link.textContent?.trim(), link.getAttribute('href')]))
    expect(hrefs['Đơn từ chờ duyệt 7']).toBe('/hr/requests?status=Pending')
    expect(hrefs['Ứng lương chờ duyệt 2']).toBe('/desk/vet-salary-advance?status=Pending')
    expect(hrefs['Tháng lương mới nhất 2026-11 Đã công bố']).toBe('/hr/payroll')
    expect(hrefs['Nhân viên đang làm 120']).toBe('/hr/employees')
  })

  it('shows a dash where the person may not read what is counted', () => {
    vi.mocked(api.useHrOverview).mockReturnValue(answer({ ...data, advances_pending: null, latest_payroll_month: null }))
    page(<HrOverview />)
    expect(screen.getByRole('link', { name: 'Ứng lương chờ duyệt —' })).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Tháng lương mới nhất —' })).toBeTruthy()
  })
})

describe('the requests', () => {
  const rows: HrRequestRow[] = [
    { name: 'VHR-00001', employee_name: 'Nguyen Van Thu', request_type: 'Nghỉ phép', start_at: '2026-12-21 08:00:00', end_at: '2026-12-21 17:00:00', status: 'Pending' },
  ]

  it('lists a request with a link to its Desk form and reads the status of the address', () => {
    vi.mocked(api.useHrRequests).mockReturnValue(answer(rows))
    page(<HrRequests />, '/hr/requests?status=Pending')
    expect(api.useHrRequests).toHaveBeenLastCalledWith('Pending')
    const table = screen.getByRole('table', { name: 'Đơn từ' })
    expect(within(table).getByRole('link', { name: 'Nguyen Van Thu' }).getAttribute('href')).toBe('/desk/vet-hr-request/VHR-00001')
    expect(within(table).getByText('Chờ duyệt')).toBeTruthy()
  })

  it('hides the type of a health request it is not allowed to see', () => {
    vi.mocked(api.useHrRequests).mockReturnValue(answer<HrRequestRow[]>([{ name: 'VHR-00002', employee_name: 'Nguyen Van Thu', request_type: null, start_at: null, end_at: null, status: 'Pending' }]))
    page(<HrRequests />)
    expect(within(screen.getByRole('table', { name: 'Đơn từ' })).getByText('Đơn riêng tư')).toBeTruthy()
  })

  it('says so when there is no request', () => {
    vi.mocked(api.useHrRequests).mockReturnValue(answer([]))
    page(<HrRequests />)
    expect(screen.getByText('Không có đơn nào.')).toBeTruthy()
  })
})

describe('the payroll months', () => {
  it('lists the month and status and the count of each status, nothing else', () => {
    const months: PayrollMonths = { rows: [{ name: '2026-11', month: '2026-11', status: 'Paid' }], by_status: { Paid: 3, Draft: 1 } }
    vi.mocked(api.usePayrollMonths).mockReturnValue(answer(months))
    page(<HrPayroll />)
    const table = screen.getByRole('table', { name: 'Tháng lương' })
    expect(within(table).getByRole('link', { name: '2026-11' }).getAttribute('href')).toBe('/desk/vet-payroll-month/2026-11')
    expect(within(table).getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual(['Tháng', 'Trạng thái'])
    expect(screen.getByText('Đã trả: 3')).toBeTruthy()
    expect(screen.getByText('Nháp: 1')).toBeTruthy()
  })
})

describe('the employees', () => {
  it('lists an employee with a link to the Desk form, starting with the working ones', () => {
    const rows: EmployeeRow[] = [
      { name: 'HR-EMP-00001', employee_name: 'Tran Thi Mau', department: 'Phòng Mẫu', designation: null, status: 'Active', date_of_joining: '2024-03-01' },
    ]
    vi.mocked(api.useHrEmployees).mockReturnValue(answer(rows))
    page(<HrEmployees />)
    expect(api.useHrEmployees).toHaveBeenLastCalledWith('Active', '')
    const table = screen.getByRole('table', { name: 'Nhân viên' })
    expect(within(table).getByRole('link', { name: 'Tran Thi Mau' }).getAttribute('href')).toBe('/desk/employee/HR-EMP-00001')
    expect(within(table).getByText('01/03/2024')).toBeTruthy()
    expect(within(table).getByText('Đang làm')).toBeTruthy()
  })
})
