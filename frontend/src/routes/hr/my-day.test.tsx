// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as ui from '@vet/ui'
import type { Query } from '@vet/ui'
import * as api from '../../lib/hr-api'
import type { DaySession, MyDay, MyWorkdayMonth, RequestPreview, RequestTypes, WorkdayDay } from '../../types/hr'
import { HrMyDays } from './my-days'
import { MyDaysSpec } from './portal.fixtures'
import { HrRequestForm } from './request-form'

vi.mock('../../lib/hr-api', async (original) => ({
  ...(await original<typeof import('../../lib/hr-api')>()),
  useMyCalendar: vi.fn(() => ({ data: { employee: true, holidays: [], half_saturdays: [], mine: [] }, loading: false, error: null, offline: false, reload: () => {} })),
  useMyDays: vi.fn(),
  useMyDay: vi.fn(),
  useMyWorkdays: vi.fn(() => ({ data: { employee: true, year: 2027, rows: [] }, loading: false, error: null, offline: false, reload: () => {} })),
  useRequestTypes: vi.fn(),
  useRequestPreview: vi.fn(),
}))

vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: vi.fn() }))

const run = vi.fn()
const answer = <T,>(data: T): Query<T> => ({ data, loading: false, error: null, offline: false, reload: () => {} })

const ZERO: WorkdayDay = { date: null, morning: 0, afternoon: 0, request_cong: 0, day_final: 0, late: false, early: false, forgot_out: false, wrong_location: false, no_credit: false, holiday: false }
const MONTH: MyWorkdayMonth = {
  ...MyDaysSpec,
  month: '2027-01',
  months: ['2027-01', '2026-12'],
  lark_total: null,
  confirm: null,
  totals: { ...MyDaysSpec.totals!, month: '2027-01', locked: false },
  days: [
    { ...ZERO, date: '2027-01-04', morning: 0.5, afternoon: 0.5, day_final: 1, short: false },
    { ...ZERO, date: '2027-01-05', morning: 0.25, afternoon: 0.5, day_final: 0.75, late: true, short: true },
    { ...ZERO, date: '2027-01-06', no_punch: true, short: true },
    { ...ZERO, date: '2027-01-07', leave: true, short: false },
  ],
}
const LATE: DaySession = {
  session: 'Sáng',
  cong: 0.25,
  full: 0.5,
  reasons: [{ code: 'late', at: '07:45', limit: '07:31' }],
  waiting: [],
  offers: [{ type: 'Đi trễ', session: 'Sáng', annual: true, leave_days: 0.25, day_final: 1 }],
}
const DAY: MyDay = {
  employee: true,
  date: '2027-01-05',
  closed: false,
  explained: true,
  final: 0.75,
  off: null,
  punches: [
    { time: '2027-01-05 07:45:10', way: 'IN', verdict: 'late' },
    { time: '2027-01-05 11:35:00', way: 'OUT', verdict: 'on_time' },
  ],
  sessions: [LATE],
  requests: [],
}

const Address = () => <output aria-label="address">{useLocation().search}</output>
const address = () => new URLSearchParams(screen.getByLabelText('address').textContent ?? '')

const open = (search = '?month=2027-01') =>
  render(
    <MemoryRouter initialEntries={[`/hr/my/cong${search}`]}>
      <Address />
      <Routes>
        <Route path="/hr/my/cong" element={<HrMyDays />} />
        <Route path="*" element={<h1>elsewhere</h1>} />
      </Routes>
    </MemoryRouter>,
  )
const dates = () => screen.getAllByRole('button', { name: /^\d{2}\/\d{2}\/2027/ })
const day = (over: Partial<MyDay>) => vi.mocked(api.useMyDay).mockReturnValue(answer<MyDay>({ ...DAY, ...over }))

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn()
  vi.mocked(ui.useMutation).mockReturnValue({ run, busy: false })
  vi.mocked(api.useMyDays).mockReturnValue(answer(MONTH))
  day({})
})
afterEach(cleanup)

describe('the days of a month', () => {
  it('says in words which days count less than they can and which had no punch', () => {
    open()
    const [full, late, empty, away] = dates().map((button) => button.getAttribute('aria-label'))
    expect(full).toBe('04/01/2027, Thứ Hai: 1 công')
    expect(late).toContain('Chưa đủ công')
    expect(late).toContain('Đi trễ')
    expect(empty).toContain('Chưa đủ công')
    expect(empty).toContain('Không có lần chấm công')
    expect(away).toContain('Nghỉ theo đơn')
    expect(away).not.toContain('Chưa đủ công')
  })

  it('shows as many days as the filter counts, and all of them again', () => {
    open()
    const filter = screen.getByRole('button', { name: 'Chưa đủ công (2)' })
    expect(filter.getAttribute('aria-pressed')).toBe('false')
    fireEvent.click(filter)
    expect(filter.getAttribute('aria-pressed')).toBe('true')
    expect(dates()).toHaveLength(2)
    expect(address().get('short')).toBe('1')
    fireEvent.click(filter)
    expect(dates()).toHaveLength(4)
  })

  it('says on a day that a request for it waits', () => {
    const mine = [{ from: '2027-01-05', to: '2027-01-05', type: 'Đi trễ', session: 'Sáng', state: 'waiting' as const }]
    vi.mocked(api.useMyCalendar).mockReturnValueOnce(answer({ employee: true, holidays: [], half_saturdays: [], mine }))
    open()
    expect(dates()[1]!.getAttribute('aria-label')).toContain('Đơn Đi trễ chờ duyệt')
    expect(dates()[0]!.getAttribute('aria-label')).not.toContain('Đơn')
  })

  it('shows the same days as a table, and keeps that in the address', () => {
    open()
    expect(screen.queryByRole('columnheader', { name: 'Ngày' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Xem dạng bảng' }))
    expect(screen.getByRole('columnheader', { name: 'Ngày' })).toBeTruthy()
    expect(address().get('view')).toBe('list')
  })

  it('has no filter in a month that is not marked, as a copy of Lark', () => {
    vi.mocked(api.useMyDays).mockReturnValue(answer(MyDaysSpec))
    open('?month=2026-11')
    expect(screen.queryByRole('button', { name: /Chưa đủ công/ })).toBeNull()
  })
})

describe('an opened day', () => {
  it('opens and closes from its date and keeps the day in the address', () => {
    open()
    const late = dates()[1]!
    expect(late.getAttribute('aria-expanded')).toBe('false')
    fireEvent.click(late)
    expect(late.getAttribute('aria-expanded')).toBe('true')
    expect(vi.mocked(api.useMyDay).mock.lastCall).toEqual(['2027-01-05'])
    expect(address().get('day')).toBe('2027-01-05')
    expect(address().get('month')).toBe('2027-01')
    fireEvent.click(late)
    expect(screen.queryByRole('region', { name: 'Sáng, 05/01/2027' })).toBeNull()
    expect(address().get('day')).toBeNull()
  })

  it('opens from a link that names only the day, in the month of that day', () => {
    open('?day=2027-01-05')
    expect(vi.mocked(api.useMyDays).mock.lastCall).toEqual(['2027-01'])
    expect(screen.getByRole('region', { name: 'Sáng, 05/01/2027' })).toBeTruthy()
    expect(Element.prototype.scrollIntoView).toHaveBeenCalled()
    fireEvent.click(dates()[1]!)
    expect([address().get('day'), address().get('month')]).toEqual([null, '2027-01'])
    expect(vi.mocked(api.useMyDays).mock.lastCall).toEqual(['2027-01'])
  })

  it('leaves the day behind when the period changes, and ignores a day that does not exist', () => {
    open('?month=2027-01&day=2027-01-05')
    fireEvent.change(screen.getByLabelText('Tháng'), { target: { value: '02' } })
    expect(address().get('day')).toBeNull()
    cleanup()
    vi.mocked(api.useMyDay).mockClear()
    open('?month=2027-01&day=2027-02-30')
    expect(api.useMyDay).not.toHaveBeenCalled()
  })

  it('tells the punches, the reason with its times, and links the request that repairs the session', () => {
    open('?day=2027-01-05')
    const punches = within(screen.getByRole('list', { name: 'Các lần chấm công' })).getAllByRole('listitem')
    expect(punches.map((punch) => punch.textContent)).toEqual(['07:45VàoĐi trễ', '11:35RaĐúng giờ'])
    const session = screen.getByRole('region', { name: 'Sáng, 05/01/2027' })
    expect(session.textContent).toContain('Sáng: 0,25 trên 0,5 công')
    expect(session.textContent).toContain('Vào lúc 07:45, giờ vào muộn nhất là 07:31.')
    expect(session.textContent).toContain('Ngày này sẽ được 1 công nếu đơn được duyệt, trừ 0,25 ngày phép năm.')
    const link = within(session).getByRole('link', { name: 'Gửi đơn Đi trễ' })
    const url = new URL(link.getAttribute('href')!, 'https://erp.test')
    expect(url.pathname).toBe('/hr/my/requests/new')
    expect(Object.fromEntries(url.searchParams)).toEqual({ type: 'Đi trễ', day: '2027-01-05', session: 'Sáng', annual: '1' })
  })

  it('names a waiting request instead of offering another', () => {
    day({ sessions: [{ ...LATE, waiting: ['Đi trễ'], offers: [] }], requests: [{ name: 'VHR-1', type: 'Đi trễ', session: 'Sáng', state: 'waiting' }] })
    open('?day=2027-01-05')
    expect(screen.getByText('Đã có đơn Đi trễ cho buổi này, đang chờ xử lý.')).toBeTruthy()
    expect(screen.queryByRole('link', { name: /Gửi đơn/ })).toBeNull()
    const [request] = within(screen.getByRole('list', { name: 'Đơn của ngày này' })).getAllByRole('listitem')
    expect(request?.textContent).toContain('Chờ duyệt')
    expect(within(request!).getByRole('link').getAttribute('href')).toBe('/hr/my/requests/VHR-1')
  })

  it('says that a locked month is closed and offers nothing', () => {
    day({ closed: true })
    open('?day=2027-01-05')
    expect(screen.getByText(/Tháng này đã chốt công/).textContent).toContain('Báo HR')
    expect(screen.queryByRole('link', { name: /Gửi đơn/ })).toBeNull()
    expect(screen.queryByText(/Không có loại đơn nào/)).toBeNull()
  })

  it('says so when no request would raise the session, and when the next run will change the day', () => {
    day({ final: 0.9, sessions: [{ ...LATE, offers: [] }] })
    open('?day=2027-01-05')
    expect(screen.getByText('Không có loại đơn nào làm tăng công của buổi này.')).toBeTruthy()
    expect(screen.getByText('Lần tính công tới sẽ ghi ngày này 0,9 công.')).toBeTruthy()
  })

  it.each([false, true])('explains a day before the cutover, says that Lark counts and offers nothing (locked: %s)', (closed) => {
    day({ lark: true, closed, sessions: [{ ...LATE, offers: [] }] })
    open('?day=2027-01-05')
    expect(screen.getByText('Vào lúc 07:45, giờ vào muộn nhất là 07:31.')).toBeTruthy()
    expect(screen.getByText(/đến hết tháng 12\/2026 tính theo Lark/)).toBeTruthy()
    expect(screen.queryByText(/đã chốt công/)).toBeNull()
    expect(screen.queryByText('Không có loại đơn nào làm tăng công của buổi này.')).toBeNull()
  })

  it('says so when a check-in of the month waits for HR', () => {
    day({ explained: false, review: true, final: null, sessions: [], punches: [] })
    open('?day=2027-01-05')
    expect(screen.getByText(/đang chờ HR xem lại/)).toBeTruthy()
  })

  it('shows what HR wrote on the day', () => {
    day({ note: 'Văn phòng đóng cửa buổi sáng.' })
    open('?day=2027-01-05')
    expect(screen.getByRole('heading', { name: 'Ghi chú của HR' })).toBeTruthy()
    expect(screen.getByText('Văn phòng đóng cửa buổi sáng.')).toBeTruthy()
  })

  it('has a sentence for a day off and for a day the engine cannot read', () => {
    day({ off: 'holiday', sessions: [], punches: [] })
    open('?day=2027-01-05')
    expect(screen.getByText('Ngày lễ, công lễ được tính riêng.')).toBeTruthy()
    cleanup()
    day({ explained: false, final: null, sessions: [], punches: [] })
    open('?day=2027-01-05')
    expect(screen.getByText(/ERP chưa giải thích được ngày này/)).toBeTruthy()
  })
})

describe('the request form opened from a day', () => {
  const type = (name: string, over: Partial<RequestTypes['types'][number]>) => ({ name, request_group: 'V. LIÊN QUAN', target_doctype: 'VET HR Request', may_use_annual_leave: 0, is_health: 0, is_overtime: 0, steps: ['Quản lý trực tiếp'], steps_with_annual_leave: null, at_one_time: false, max_days: null, part_day_cong: null, has_items: false, ...over }) as RequestTypes['types'][number]
  const TYPES: RequestTypes = {
    employee: 'HR-EMP-00001',
    employee_name: 'Nguyen Van Thu',
    manager_name: null,
    advance_kinds: [],
    design_items: [],
    types: [
      type('Đi trễ', { at_one_time: true, may_use_annual_leave: 1 }),
      type('Giải trình công', { at_one_time: true }),
      type('Nghỉ phép nửa ngày (0.5 ngày)', { target_doctype: 'Leave Application', may_use_annual_leave: 1, max_days: 0.5 }),
      type('Nghỉ phép (≤ 3 ngày)', { target_doctype: 'Leave Application', may_use_annual_leave: 1, max_days: 3 }),
    ],
  }
  const form = (query: Record<string, string>) =>
    render(
      <MemoryRouter initialEntries={[`/hr/my/requests/new?${new URLSearchParams(query)}`]}>
        <a href="/away">Rời đi</a>
        <HrRequestForm />
      </MemoryRouter>,
    )
  const value = (label: string) => (label === 'Buổi' ? screen.getByRole<HTMLSelectElement>('combobox', { name: label }) : (screen.getByLabelText(label) as HTMLInputElement)).value
  const chosen = () => screen.getByRole('group', { name: 'Loại đơn' }).textContent
  const annual = () => screen.getByRole<HTMLInputElement>('checkbox', { name: /phép năm/ }).checked

  beforeEach(() => {
    vi.mocked(api.useRequestTypes).mockReturnValue(answer(TYPES))
    vi.mocked(api.useRequestPreview).mockReturnValue(answer<RequestPreview | null>(null) as Query<RequestPreview>)
  })

  it('has the type, the day, the session and the annual leave of the offer, and sends them', () => {
    run.mockResolvedValue({ name: 'VHR-9' })
    form({ type: 'Đi trễ', day: '2027-01-05', session: 'Chiều', annual: '1' })
    expect(chosen()).toContain('Đi trễ')
    expect([value('Ngày'), value('Buổi'), annual()]).toEqual(['2027-01-05', 'Chiều', true])
    fireEvent.click(screen.getByRole('button', { name: 'Gửi đơn' }))
    expect(run).toHaveBeenLastCalledWith(expect.objectContaining({ request_type: 'Đi trễ', start_at: '2027-01-05 00:00:00', session: 'Chiều', uses_annual_leave: 1 }))
  })

  it('says what a late arrival with annual leave takes and that the punches still count', () => {
    vi.mocked(api.useRequestPreview).mockReturnValue(answer<RequestPreview>({ employee: true, cong: 0, leave_days: 0.25, leave_type: 'Phép năm' }))
    form({ type: 'Đi trễ', day: '2027-01-05', session: 'Chiều', annual: '1' })
    expect(screen.getByRole('status', { name: 'Xem trước' }).textContent).toBe(
      'Đơn này trừ 0,25 ngày phép năm để bù phần công bị trừ vì đi trễ. Buổi đó vẫn cần lần chấm vào và chấm ra hợp lệ.',
    )
  })

  it('fills in a leave, and an explanation of the whole day', () => {
    form({ type: 'Nghỉ phép nửa ngày (0.5 ngày)', day: '2027-01-05', session: 'Chiều', annual: '1' })
    expect([value('Từ ngày'), value('Đến ngày'), value('Buổi')]).toEqual(['2027-01-05', '2027-01-05', 'Chiều'])
    expect(chosen()).toContain('Nghỉ phép')
    cleanup()
    form({ type: 'Nghỉ phép (≤ 3 ngày)', day: '2027-01-05', session: 'Cả ngày', annual: '1' })
    expect([value('Từ ngày'), value('Đến ngày'), value('Buổi')]).toEqual(['2027-01-05', '2027-01-05', 'Cả ngày'])
    cleanup()
    form({ type: 'Giải trình công', day: '2027-01-05', session: 'Cả ngày' })
    expect([value('Ngày'), value('Buổi')]).toEqual(['2027-01-05', 'Cả ngày'])
  })

  it('ignores what it would not offer', () => {
    form({ type: 'Đi trễ', day: '2027-02-30', session: 'Cả ngày', annual: 'yes' })
    expect([value('Ngày'), value('Buổi'), annual()]).toEqual(['', 'Sáng', false])
    cleanup()
    form({ type: 'Giải trình công', day: '2027-01-05', session: 'Tối', annual: '1' })
    expect(value('Buổi')).toBe('')
    expect(screen.queryByRole('checkbox', { name: /phép năm/ })).toBeNull()
    cleanup()
    form({ type: 'Khác', day: '2027-01-05' })
    expect(screen.queryByRole('button', { name: 'Đổi loại đơn' })).toBeNull()
  })

  it('does not ask before leaving a form nobody typed in', () => {
    const ask = vi.spyOn(window, 'confirm').mockReturnValue(false)
    form({ type: 'Đi trễ', day: '2027-01-05', session: 'Sáng' })
    fireEvent.click(screen.getByRole('link', { name: 'Rời đi' }))
    expect(ask).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Ngày'), { target: { value: '2027-01-06' } })
    fireEvent.click(screen.getByRole('link', { name: 'Rời đi' }))
    expect(ask).toHaveBeenCalledOnce()
    ask.mockRestore()
  })
})
