// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Query } from '@vet/ui'
import * as api from '../../lib/hr-api'
import type { MyDirectLeaves, MyPayslips, MyWorkdays } from '../../types/hr'
import { HrMy2026 } from './my-2026'

vi.mock('../../lib/hr-api', async (original) => ({
  ...(await original<typeof import('../../lib/hr-api')>()),
  useMyWorkdays: vi.fn(),
  useMyDirectLeaves: vi.fn(),
  useMyPayslips: vi.fn(),
}))

afterEach(cleanup)

const answer = <T,>(data: T): Query<T> => ({ data, loading: false, error: null, offline: false, reload: () => {} })

const page = (tab?: string) =>
  render(
    <MemoryRouter initialEntries={[tab ? `/hr/my/2026?tab=${tab}` : '/hr/my/2026']}>
      <HrMy2026 />
    </MemoryRouter>,
  )

// Made-up amounts: no figure of a real person.
const slips: MyPayslips = {
  employee: true,
  year: 2026,
  erp_ready: true,
  months: [
    {
      month: '2026-03',
      lark: {
        paid: 1234567,
        sections: [
          {
            title: 'Thu nhập, khấu trừ và thực nhận',
            lines: [
              { label: 'Thực nhận', unit: 'vnd', value: 1234567 },
              { label: 'Công tính lương', unit: 'day', value: 22.5 },
              { label: 'HR đã chốt', unit: 'flag', value: 1 },
            ],
          },
        ],
      },
      erp: [
        {
          month: '2026-03',
          from: '2026-03-01',
          to: '2026-03-31',
          payment_days: 22,
          gross: 2000000,
          deduction: 765433,
          net: 1234500,
          earnings: [{ label: 'Lương cơ bản', amount: 2000000 }],
          deductions: [{ label: 'Bảo hiểm', amount: 765433 }],
          memo: [{ label: 'Phần công ty đóng', amount: 300000 }],
        },
      ],
    },
    { month: '2026-02', lark: null, erp: [] },
  ],
}

describe('the pay tab', () => {
  it('labels the Lark payslip as the amount paid and the ERP slip as a trial that may differ', () => {
    vi.mocked(api.useMyPayslips).mockReturnValue(answer(slips))
    page()
    expect(screen.getByText(/và không phải số đã trả\./)).toBeTruthy()
    const march = within(screen.getByRole('region', { name: 'Tháng 03/2026' }))
    const lark = march.getByRole('article', { name: 'Phiếu lương Lark, số đã trả' })
    expect(within(lark).getByText('Số đã trả')).toBeTruthy()
    // The headline and the line of the payslip.
    expect(within(lark).getAllByText('1.234.567 đ').length).toBe(2)
    expect(within(lark).getByText('22,5 công')).toBeTruthy()
    expect(within(lark).getByText('Có')).toBeTruthy()
    const erp = march.getByRole('article', { name: 'Phiếu ERP tính thử, không phải số đã trả' })
    expect(within(erp).getByText('Không phải số đã trả')).toBeTruthy()
    expect(within(erp).getByText('Thực nhận (ERP tính thử)')).toBeTruthy()
    expect(within(erp).getByText('1.234.500 đ')).toBeTruthy()
    expect(within(erp).getByRole('region', { name: 'Chỉ để xem, không trừ vào lương' })).toBeTruthy()
  })

  it('shows a chevron on each payslip disclosure and opens it to the lines', () => {
    vi.mocked(api.useMyPayslips).mockReturnValue(answer(slips))
    page()
    const march = within(screen.getByRole('region', { name: 'Tháng 03/2026' }))
    for (const name of ['Xem từng dòng của phiếu Lark', 'Xem từng khoản của phiếu ERP']) {
      const summary = march.getByText(name).closest('summary')!
      expect(summary.querySelector('svg[aria-hidden="true"]')).toBeTruthy()
      const details = summary.closest('details')!
      expect(details.className).toContain('group')
      expect(details.open).toBe(false)
      fireEvent.click(summary)
      expect(details.open).toBe(true)
    }
  })

  it('says what is missing for a month with no payslip, and where the ERP side is not ready', () => {
    vi.mocked(api.useMyPayslips).mockReturnValue(answer({ ...slips, erp_ready: false }))
    page()
    expect(screen.getByText(/ERP chưa có phiếu Lark của tháng này/)).toBeTruthy()
    expect(screen.getByText(/ERP chưa có bản tính thử nào cho 2026/)).toBeTruthy()
  })

  it('names the next step when there is no payslip at all or no Employee', () => {
    vi.mocked(api.useMyPayslips).mockReturnValue(answer({ ...slips, months: [] }))
    page()
    expect(screen.getByText(/ERP chưa có phiếu lương 2026 nào của bạn/)).toBeTruthy()
    cleanup()
    vi.mocked(api.useMyPayslips).mockReturnValue(answer({ employee: false, year: 2026, erp_ready: false, months: [] }))
    page()
    expect(screen.getByText(/chưa gắn với hồ sơ nhân viên/)).toBeTruthy()
  })
})

describe('the workday tab', () => {
  const data: MyWorkdays = {
    employee: true,
    year: 2026,
    rows: [
      { month: '2026-03', month_total: 22.5, day_total: 22, punch_total: 21, holiday_credit: 1, locked: true, blocked: false, unverified_checkins: 0 },
      { month: '2026-02', month_total: 20, day_total: 20, punch_total: 20, holiday_credit: 0, locked: false, blocked: true, unverified_checkins: 2 },
    ],
  }
  it('lists the months, each with a link to its days on the workday screen', () => {
    vi.mocked(api.useMyWorkdays).mockReturnValue(answer(data))
    page('cong')
    expect(screen.getByText('22,5 công')).toBeTruthy()
    expect(screen.getByText(/còn 2 lần chấm công chưa xác thực/)).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
    expect(screen.getAllByRole('link', { name: 'Xem từng ngày' }).map((link) => link.getAttribute('href'))).toEqual([
      '/hr/my/cong?month=2026-03',
      '/hr/my/cong?month=2026-02',
    ])
  })

  it('tells a person with no month what to do', () => {
    vi.mocked(api.useMyWorkdays).mockReturnValue(answer({ employee: true, year: 2026, rows: [] }))
    page('cong')
    expect(screen.getByText(/ERP chưa có dữ liệu công 2026 của bạn/)).toBeTruthy()
  })
})

describe('the requests tab', () => {
  it('lists the leave no request shows, and links to the requests of the year and to the leave balance', () => {
    const data: MyDirectLeaves = {
      employee: true,
      year: 2026,
      leaves: [{ leave_type: 'Phép năm', from_date: '2026-05-04', to_date: '2026-05-05', days: 2, half_day: false, status: 'Approved' }],
    }
    vi.mocked(api.useMyDirectLeaves).mockReturnValue(answer(data))
    page('don')
    expect(within(screen.getByRole('list', { name: 'Nghỉ phép ghi thẳng sổ' })).getAllByRole('listitem')).toHaveLength(1)
    expect(screen.getByRole('link', { name: 'Xem đơn từ năm 2026' }).getAttribute('href')).toBe('/hr/my/requests?year=2026')
    expect(screen.getByRole('link', { name: 'Xem phép còn lại' }).getAttribute('href')).toBe('/hr/my/leave')
  })
})
