// @vitest-environment jsdom
import type { ReactNode } from 'react'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Query } from '@vet/ui'
import * as api from '../../lib/hr-api'
import type { IncomePayslip, MyDirectLeaves, MyIncome, MyLeave, MyPayslips, MyRequestRow, MyRequests, MyWorkdayMonth, MyWorkdays } from '../../types/hr'
import { periodOf } from './period-filter'
import { HrMyDays } from './my-days'
import { HrMyIncome } from './my-income'
import { HrMyLeave } from './my-leave'
import { HrMyRequests } from './my-requests'

vi.mock('../../lib/hr-api', async (original) => ({
  ...(await original<typeof import('../../lib/hr-api')>()),
  useMyCalendar: vi.fn(() => ({ data: { employee: true, holidays: [], half_saturdays: [], mine: [] }, loading: false, error: null, offline: false, reload: () => {} })),
  useMyWorkdays: vi.fn(),
  useMyDirectLeaves: vi.fn(),
  useMyPayslips: vi.fn(),
  useMyIncome: vi.fn(),
  useMyDays: vi.fn(),
  useMyLeave: vi.fn(),
  useMyRequests: vi.fn(),
}))

vi.mock('@vet/ui', async (original) => ({
  ...(await original<typeof import('@vet/ui')>()),
  useMutation: vi.fn(() => ({ run: vi.fn(), busy: false, error: null })),
}))

afterEach(cleanup)

const answer = <T,>(data: T): Query<T> => ({ data, loading: false, error: null, offline: false, reload: () => {} })

const at = (screenNode: ReactNode, search = '') => render(<MemoryRouter initialEntries={[`/${search}`]}>{screenNode}</MemoryRouter>)

/** "Thu nhập" of someone with no payslip of the ERP payroll yet: it opens on 2026. */
const page = (search = '', income: MyIncome = { employee: true, slips: [] }) => {
  vi.mocked(api.useMyIncome).mockReturnValue(answer(income))
  at(<HrMyIncome />, search)
}

const choose = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })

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

describe('the income screen in 2026', () => {
  it('labels the Lark payslip as the amount paid and the ERP slip as a trial that may differ', () => {
    vi.mocked(api.useMyPayslips).mockReturnValue(answer(slips))
    page()
    expect(screen.getByText(/và không phải số đã trả\./)).toBeTruthy()
    const march = within(screen.getByRole('region', { name: 'Tháng 03/2026' }))
    const lark = march.getByRole('article', { name: 'Phiếu lương Lark, số đã trả' })
    expect(within(lark).getByText('Số đã trả')).toBeTruthy()
    // The headline and the line of the payslip.
    expect(within(lark).getAllByText('1.234.567 ₫').length).toBe(2)
    expect(within(lark).getByText('22,5 công')).toBeTruthy()
    expect(within(lark).getByText('Có')).toBeTruthy()
    const erp = march.getByRole('article', { name: 'Phiếu ERP tính thử, không phải số đã trả' })
    expect(within(erp).getByText('Không phải số đã trả')).toBeTruthy()
    expect(within(erp).getByText('Thực nhận (ERP tính thử)')).toBeTruthy()
    expect(within(erp).getByText('1.234.500 ₫')).toBeTruthy()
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
    page('', { employee: false, slips: [] })
    expect(screen.getByText(/chưa gắn với hồ sơ nhân viên/)).toBeTruthy()
  })

  it('shows the one month chosen, and the published slips of a later year', () => {
    vi.mocked(api.useMyPayslips).mockReturnValue(answer(slips))
    const slip = { month: '2027-01', from: '2027-01-01', to: '2027-01-31', payment_days: 20, gross: 3, deduction: 1, net: 2, earnings: [], deductions: [], memo: [], confirmed_on: null, can_confirm: false, can_complain: false } satisfies IncomePayslip
    page('?month=2026-02', { employee: true, slips: [slip] })
    expect(screen.getByRole('region', { name: 'Tháng 02/2026' })).toBeTruthy()
    expect(screen.queryByRole('region', { name: 'Tháng 03/2026' })).toBeNull()
    choose('Năm', '2027')
    // The month stays February, which 2027 has no published slip of.
    expect(screen.getByText(/Chưa có phiếu lương nào được công bố cho tháng 02\/2027/)).toBeTruthy()
    choose('Tháng', '')
    expect(screen.getByRole('region', { name: 'Tháng 01/2027' })).toBeTruthy()
  })

  it('adds the KPI paid later to the salary of its month, and to no other month', () => {
    const slip = { month: '2027-01', from: '2027-01-01', to: '2027-01-31', payment_days: 20, gross: 3, deduction: 1, net: 2, earnings: [], deductions: [], memo: [], confirmed_on: null, can_confirm: true, can_complain: true } satisfies IncomePayslip
    const kpi = { month: '2027-01', paid_on: '2027-02-10', kpi: 50, tax: 10, net: 40 }
    page('?year=2027', { employee: true, slips: [slip, { ...slip, month: '2027-02', from: '2027-02-01', to: '2027-02-28' }], kpi: [kpi] })
    choose('Năm', '2027')
    choose('Tháng', '')
    const january = screen.getByRole('region', { name: 'Tháng 01/2027' })
    expect(january.textContent).toContain('Lương KPI, trả 10/02/2027')
    expect(january.textContent).toMatch(/Tổng lương và KPI thực nhận\s*42/)
    // the confirmation is about the payslip, so it stands before the KPI
    expect(january.textContent).toMatch(/Xác nhận phiếu lương.*Lương KPI/)
    expect(screen.getByRole('region', { name: 'Tháng 02/2027' }).textContent).not.toContain('KPI')
  })
})

describe('the year of the income screen', () => {
  const slip = (month: string, net: number | null, waits = false) =>
    ({
      month,
      from: `${month}-01`,
      to: `${month}-28`,
      payment_days: 20,
      gross: 9,
      deduction: 1,
      net: net as number,
      earnings: [],
      deductions: [],
      memo: [],
      confirmed_on: waits ? null : `${month}-28 08:00:00`,
      can_confirm: waits,
      can_complain: waits,
    }) satisfies IncomePayslip
  const kpi = { month: '2027-02', paid_on: '2027-03-10', kpi: 5000, tax: 1000, net: 4000 }
  const opened = () => screen.getAllByRole('region', { name: /^Tháng/ }).filter((month) => month.querySelector('details')!.open).map((month) => month.getAttribute('aria-label'))
  const year = () => screen.getByRole('region', { name: 'Thu nhập năm 2027' })

  it('adds the months up, keeps the KPI paid apart from the salary, and tells a month when its column is chosen', () => {
    page('', { employee: true, slips: [slip('2027-03', 30000), slip('2027-02', 20000), slip('2027-01', 10000)], kpi: [kpi] })
    expect(year().textContent).toMatch(/năm 2027 \(3 tháng\)64\.000\s₫Lương60\.000\s₫KPI trả riêng4\.000\s₫/)
    // a column only for a month with a payslip
    expect(within(year()).getAllByRole('radio').length).toBe(3)
    const february = within(year()).getByRole('radio', { name: /^Tháng 02\/2027: lương 20\.000\s₫ \+ KPI 4\.000\s₫ = 24\.000\s₫$/ })
    fireEvent.click(february)
    expect((february as HTMLInputElement).checked).toBe(true)
    expect(within(year()).getByText(/^Tháng 02\/2027: lương 20\.000/)).toBeTruthy()
    // a mouse only passes over
    fireEvent.pointerEnter(within(year()).getByRole('radio', { name: /^Tháng 03/ }).closest('label')!, { pointerType: 'mouse' })
    expect(within(year()).getByText(/^Tháng 03\/2027: 30\.000\s₫$/)).toBeTruthy()
    // a key pressed while the mouse rests there wins
    fireEvent.click(within(year()).getByRole('radio', { name: /^Tháng 01/ }))
    expect(within(year()).getByText(/^Tháng 01\/2027: 10\.000\s₫$/)).toBeTruthy()
    // the closed row has the salary and the KPI as two figures
    expect(screen.getByRole('region', { name: 'Tháng 02/2027' }).querySelector('summary')!.textContent).toMatch(/20\.000\s₫KPI 4\.000\s₫$/)
  })

  it('never counts a payslip without a net figure as 0', () => {
    page('', { employee: true, slips: [slip('2027-03', 30000), slip('2027-02', null), slip('2027-01', 10000)], kpi: [kpi] })
    expect(within(year()).getByText(/^Chưa gồm lương tháng 02\/2027/)).toBeTruthy()
    expect(within(year()).getByRole('radio', { name: /^Tháng 02\/2027: lương chưa có số/ })).toBeTruthy()
    const february = screen.getByRole('region', { name: 'Tháng 02/2027' })
    expect(february.querySelector('summary')!.textContent).toMatch(/—KPI/)
    expect(february.textContent).toMatch(/Tổng lương và KPI thực nhận—$/)
  })

  it('opens the newest month, or the newest that waits for the confirmation, which stays open once confirmed', () => {
    page('', { employee: true, slips: [slip('2027-03', 3), slip('2027-02', 2), slip('2027-01', 1)] })
    expect(opened()).toEqual(['Tháng 03/2027'])
    cleanup()
    const income = (waits: boolean): MyIncome => ({ employee: true, slips: [slip('2027-03', 3), slip('2027-02', 2, waits), slip('2027-01', 1)] })
    vi.mocked(api.useMyIncome).mockReturnValue(answer(income(true)))
    const tree = () => <MemoryRouter><HrMyIncome /></MemoryRouter>
    const { rerender } = render(tree())
    expect(opened()).toEqual(['Tháng 02/2027'])
    vi.mocked(api.useMyIncome).mockReturnValue(answer(income(false)))
    rerender(tree())
    expect(opened()).toEqual(['Tháng 02/2027'])
  })

  it('shows one month alone, open, without a year over it', () => {
    page('?month=2027-01', { employee: true, slips: [slip('2027-02', 2, true), slip('2027-01', 1)] })
    expect(opened()).toEqual(['Tháng 01/2027'])
    expect(screen.queryByRole('radio')).toBeNull()
  })

  it.each([
    ['2027', '01'],
    ['2026', '02'],
  ])('opens a folded month of %s once it is the one chosen', (chosen, month) => {
    vi.mocked(api.useMyPayslips).mockReturnValue(answer(slips))
    page(`?year=${chosen}`, { employee: true, slips: [slip('2027-02', 2), slip('2027-01', 1)] })
    expect(opened()).not.toContain(`Tháng ${month}/${chosen}`)
    choose('Tháng', month)
    expect(opened()).toEqual([`Tháng ${month}/${chosen}`])
  })

  it('adds the slips of a month up, a negative one too, and keeps the sum in sight while the month is open', () => {
    const second = { ...slip('2027-02', -3000), from: '2027-02-16' }
    page('', { employee: true, slips: [slip('2027-03', 30000), second, slip('2027-02', 20000)] })
    expect(year().textContent).toMatch(/\(2 tháng\)47\.000\s₫/)
    expect(within(year()).getByRole('radio', { name: /^Tháng 02\/2027: 17\.000\s₫$/ })).toBeTruthy()
    const net = (month: string) => screen.getByRole('region', { name: month }).querySelector('summary strong')!
    const hides = (month: string) => net(month).parentElement!.className.includes('group-open/month:hidden')
    expect(net('Tháng 02/2027').textContent).toMatch(/^17\.000\s₫$/)
    fireEvent.click(net('Tháng 02/2027'))
    expect(opened()).toEqual(['Tháng 03/2027', 'Tháng 02/2027'])
    // jsdom has no styles: the class is what hides the figure of an open month
    expect([hides('Tháng 03/2027'), hides('Tháng 02/2027')]).toEqual([true, false])
    // both slips stand under it with their own figure
    const february = screen.getByRole('region', { name: 'Tháng 02/2027' }).textContent
    expect(february).toMatch(/Thực nhận-3\.000\s₫/)
    expect(february).toMatch(/Thực nhận20\.000\s₫/)
  })

  it('has no total and no chart of 2026, whose payslips do not carry the KPI paid apart', () => {
    vi.mocked(api.useMyPayslips).mockReturnValue(answer(slips))
    page()
    expect(opened()).toEqual(['Tháng 03/2026'])
    expect(screen.queryByRole('radio')).toBeNull()
    expect(screen.queryByText(/Tổng thực nhận/)).toBeNull()
    expect(screen.getByRole('region', { name: 'Tháng 02/2026' }).querySelector('summary')!.textContent).toBe('Tháng 02/2026Chưa có phiếu Lark—')
  })
})

describe('the workday screen over a year', () => {
  const month: MyWorkdayMonth = { employee: true, month: '2026-12', found: false, totals: null, days: [], months: ['2026-03', '2026-02', '2025-12'], lark_total: null, confirm: null }
  const data: MyWorkdays = {
    employee: true,
    year: 2026,
    rows: [
      { month: '2026-03', month_total: 22.5, day_total: 22, punch_total: 21, holiday_credit: 1, locked: true, blocked: false, unverified_checkins: 0 },
      { month: '2026-02', month_total: 20, day_total: 20, punch_total: 20, holiday_credit: 0, locked: false, blocked: true, unverified_checkins: 2 },
    ],
  }
  it('lists the months of the year chosen, each opening its days', () => {
    vi.mocked(api.useMyDays).mockReturnValue(answer(month))
    vi.mocked(api.useMyWorkdays).mockReturnValue(answer(data))
    at(<HrMyDays />)
    expect((screen.getByLabelText('Tháng') as HTMLSelectElement).value).toBe('12')
    choose('Tháng', '')
    expect(vi.mocked(api.useMyWorkdays).mock.lastCall?.[0]).toBe('2026')
    expect(screen.getByText('22,5 công')).toBeTruthy()
    expect(screen.getByText(/còn 2 lần chấm công chưa xác thực/)).toBeTruthy()
    const links = within(screen.getByRole('list', { name: 'Công từng tháng năm 2026' })).getAllByRole('link')
    expect(links.map((link) => link.getAttribute('href'))).toEqual(['/hr/my/cong?month=2026-03', '/hr/my/cong?month=2026-02'])
  })

  it('tells a person with no month of the year what to do', () => {
    vi.mocked(api.useMyDays).mockReturnValue(answer(month))
    vi.mocked(api.useMyWorkdays).mockReturnValue(answer({ employee: true, year: 2025, rows: [] }))
    at(<HrMyDays />, '?year=2025')
    expect(screen.getByText(/ERP chưa có công năm 2025 của bạn/)).toBeTruthy()
  })
})

describe('the request screen', () => {
  const request = (name: string, start: string): MyRequestRow => ({
    doctype: 'VET HR Request', name, label: `Đơn ${name}`, session: null, start, end: start, status: 'Approved', waiting_on: null, approver_name: null, creation: `${start} 08:00:00`,
  })
  const direct: MyDirectLeaves = {
    employee: true,
    year: 2026,
    leaves: [{ leave_type: 'Phép năm', from_date: '2026-05-04', to_date: '2026-05-05', days: 2, half_day: false, status: 'Approved' }],
  }
  const rows: MyRequests = { employee: true, rows: [request('C', '2027-01-04'), request('B', '2026-05-20'), request('A', '2026-03-02')] }
  const listed = () => within(screen.getByRole('list', { name: 'Đơn từ của tôi' })).getAllByRole('listitem').map((row) => row.textContent ?? '')

  it('puts the leave posted without a request among the requests by date, and filters both by year and month', () => {
    vi.mocked(api.useMyRequests).mockReturnValue(answer(rows))
    vi.mocked(api.useMyDirectLeaves).mockReturnValue(answer(direct))
    at(<HrMyRequests />)
    expect(listed().map((text) => text.slice(0, 5))).toEqual(['Đơn C', 'Đơn B', 'Phép ', 'Đơn A'])
    expect(listed()[2]).toContain('ghi thẳng sổ phép, không có đơn')
    choose('Năm', '2026')
    expect(listed()).toHaveLength(3)
    choose('Tháng', '05')
    expect(listed()).toHaveLength(2)
    choose('Tháng', '07')
    expect(screen.getByText('Không có đơn nào trong tháng 07/2026.')).toBeTruthy()
  })

  it('does not say there is nothing while the direct leave is still loading', () => {
    vi.mocked(api.useMyRequests).mockReturnValue(answer({ employee: true, rows: [] }))
    vi.mocked(api.useMyDirectLeaves).mockReturnValue({ ...answer(null), loading: true })
    at(<HrMyRequests />)
    expect(screen.getByText('Đang tải…')).toBeTruthy()
    expect(screen.queryByText('Chưa có đơn nào.')).toBeNull()
  })

  it('keeps the filter and the button in place while the list loads', () => {
    vi.mocked(api.useMyRequests).mockReturnValue({ data: null, loading: true, error: null, offline: false, reload: () => {} })
    at(<HrMyRequests />)
    expect(screen.getByLabelText('Năm')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Tạo đơn' })).toBeTruthy()
  })

  it('leaves the direct leave out of a list of one status', () => {
    vi.mocked(api.useMyRequests).mockReturnValue(answer({ ...rows, rows: rows.rows.slice(0, 1) }))
    vi.mocked(api.useMyDirectLeaves).mockReturnValue(answer(direct))
    at(<HrMyRequests />, '?status=Approved')
    expect(listed()).toHaveLength(1)
  })
})

describe('the leave screen', () => {
  it('asks the server for the year chosen', () => {
    const leave: MyLeave = { employee: true, year: 2027, years: [2027, 2026], balance: null, ledger: [], others: [] }
    vi.mocked(api.useMyLeave).mockReturnValue(answer(leave))
    at(<HrMyLeave />)
    expect(vi.mocked(api.useMyLeave).mock.lastCall?.[0]).toBeNull()
    choose('Năm', '2026')
    expect(vi.mocked(api.useMyLeave).mock.lastCall?.[0]).toBe('2026')
  })
})

describe('the period in the address', () => {
  it('takes a month or a year of this century and nothing else', () => {
    const of = (search: string) => periodOf(new URLSearchParams(search))
    expect(of('month=2026-03&year=2025')).toEqual({ year: '2026', month: '2026-03' })
    expect(of('year=2025')).toEqual({ year: '2025', month: null })
    for (const wrong of ['year=1999', 'year=2101', 'year=abc', 'month=2026-13', 'month=1999-01', '']) {
      expect(of(wrong)).toEqual({ year: null, month: null })
    }
  })
})
