// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Query } from '@vet/ui'
import * as api from '../../lib/hr-api'
import type { Absences, EmployeeRow, HrRequestFilter, HrRequestRow, HrRequestSummary, HrToday, Presence, PresenceOpen, TodayWork, Upcoming, UpcomingRow } from '../../types/hr'
import { HrEmployees } from './employees'
import { HrOverview } from './overview'
import { HrRequests } from './requests'

vi.mock('../../lib/hr-api', async (original) => ({
  ...(await original<typeof import('../../lib/hr-api')>()),
  useHrToday: vi.fn(),
  useHrRequestSummary: vi.fn(),
  useHrAbsences: vi.fn(),
  useHrPresence: vi.fn(() => answer({ now: '2027-01-03 09:00:00', state: 'sunday' as const, holiday: null })),
  useHrUpcoming: vi.fn(),
  useHrRequests: vi.fn(),
  useHrRequestFilters: vi.fn(),
  useHrEmployees: vi.fn(),
  useEmployeeHistory: vi.fn(() => ({ data: undefined, loading: false, error: null, offline: false, reload: () => {} })),
  useHrOps: vi.fn(() => false),
}))

const run = vi.hoisted(() => vi.fn())
vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: () => ({ run, busy: false }) }))

const phone = (matches: boolean) =>
  vi.stubGlobal('matchMedia', () => ({ matches, addEventListener: () => {}, removeEventListener: () => {} }))
beforeEach(() => phone(false))
afterEach(cleanup)

const answer = <T,>(data: T): Query<T> => ({ data, loading: false, error: null, offline: false, reload: () => {} })

const page = (element: React.ReactNode, path = '/') => render(<MemoryRouter initialEntries={[path]}>{element}</MemoryRouter>)

const summary: HrRequestSummary = {
  by_status: { Draft: 1, Pending: 7, Approved: 30, Rejected: 2, Cancelled: 0 },
  pending_by_type: [
    { request_type: 'Tăng ca', n: 4 },
    { request_type: null, n: 3 },
  ],
  overdue_days: 3,
  pending_overdue: 2,
  oldest_pending_days: 6,
}
const noAbsences: Absences = { today: [], upcoming: [] }
const noUpcoming: Upcoming = { probation: [], contract: [], no_contract: [], no_account: [], left_active: [], leave_check: [], dependants: [], joiners: [] }
const noWork: HrToday = { work: [], failed: [] }

describe('the overview, the work of today', () => {
  beforeEach(() => {
    vi.mocked(api.useHrAbsences).mockReturnValue(answer(noAbsences))
    vi.mocked(api.useHrUpcoming).mockReturnValue(answer(noUpcoming))
  })
  const show = (work: TodayWork[], failed: string[] = []) => {
    vi.mocked(api.useHrToday).mockReturnValue(answer<HrToday>({ work, failed }))
    page(<HrOverview />)
    return within(screen.getByRole('region', { name: 'Việc hôm nay' }))
  }

  it('says that check-in is closed and who can open it, with nothing to press', () => {
    const panel = show([{ key: 'checkin_closed', count: 1, urgent: true }])
    expect(panel.getByRole('list', { name: 'Việc hôm nay' }).textContent).toMatch(/Chấm công đang đóng.*Gấp.*báo quản trị viên/)
    expect(panel.queryByRole('link')).toBeNull()
  })

  it('tells HR when nobody punched in through the office network, with the number who punched in', () => {
    const panel = show([{ key: 'office_network', count: 14, urgent: false }])
    expect(panel.getByRole('list', { name: 'Việc hôm nay' }).textContent).toMatch(/14.*Người đã chấm công, không ai qua mạng văn phòng.*Báo IT/i)
  })

  it('has a row for each piece of work, in the order of the server, and the whole row opens where it is done', () => {
    const panel = show([
      { key: 'requests', count: 7, urgent: true, overdue: 2, overdue_days: 3, oldest_days: 6 },
      { key: 'attendance', count: 2, urgent: true, month: '2026-11' },
      { key: 'left_active', count: 1, urgent: true, days: 12 },
      { key: 'contract', count: 4, urgent: true, ended: 1, no_end: 1, days: 20 },
      { key: 'no_contract', count: 2, urgent: false },
      { key: 'leave_check', count: 1, urgent: false },
      { key: 'no_manager', count: 13, urgent: false },
      { key: 'probation', count: 1, urgent: false, days: 5 },
      { key: 'no_bank', count: 3, urgent: false, month: '2026-11' },
      { key: 'no_misa_code', count: 2, urgent: false, month: '2026-11' },
      { key: 'holiday_list', count: 1, urgent: false, year: 2027 },
      { key: 'leave_to_submit', count: 2, urgent: false, from_date: '2026-12-10' },
      { key: 'complaints', count: 2, urgent: false },
      { key: 'advances', count: 1, urgent: false },
    ])
    expect(panel.getAllByRole('link').map((link) => [link.textContent?.replace(/\s+/g, ' ').trim(), link.getAttribute('href')])).toEqual([
      ['7 Đơn chờ duyệt Gấp 2 đơn quá 3 ngày · cũ nhất chờ 6 ngày→', '/hr/requests?status=Pending'],
      ['2 Người có chấm công chưa xác thực Gấp Tháng 11/2026 chưa khoá công được→', '/hr/attendance?month=2026-11&show=blocked'],
      ['1 Đã qua ngày nghỉ việc, hồ sơ vẫn đang làm Gấp Lâu nhất quá 12 ngày→', '#han-left_active'],
      ['4 Hết hợp đồng Gấp 1 đã hết · 1 thiếu ngày kết thúc · gần nhất còn 20 ngày→', '#han-contract'],
      ['2 Đang làm nhưng chưa có hợp đồng →', '#han-no_contract'],
      ['1 Phép năm cần xem lại →', '#han-leave_check'],
      ['13 Chưa có quản lý trực tiếp →', '/hr/employees?manager=none'],
      ['1 Hết thử việc Gần nhất còn 5 ngày→', '#han-probation'],
      ['3 Thiếu tài khoản ngân hàng Bảng lương tháng 11/2026→', '/hr/pay-sheet?month=2026-11&flag=no_bank'],
      ['2 Thiếu mã MISA Bảng lương tháng 11/2026→', '/hr/pay-sheet?month=2026-11&flag=no_misa_code'],
      ['1 Chưa gán lịch nghỉ lễ năm 2027 →', '/desk/holiday-list-assignment'],
      ['2 Phép chờ ghi sổ Sớm nhất nghỉ từ 10/12/2026→', '/hr/requests/to-submit'],
      ['2 Khiếu nại chờ xử lý →', '/desk/employee-grievance?status=%5B%22in%22%2C%5B%22Open%22%2C%22Investigated%22%5D%5D'],
      ['1 Ứng lương chờ duyệt →', '/desk/vet-salary-advance?status=Pending'],
    ])
  })

  it("opens a month's attendance board for its queue, and says how many of it are the unverified people", () => {
    const panel = show([
      { key: 'board_queue', count: 44, urgent: true, month: '2026-11', unverified: 2 },
      { key: 'board_queue', count: 5, urgent: false, month: '2026-12', unverified: 0 },
    ])
    expect(panel.getAllByRole('link').map((link) => [link.textContent?.replace(/\s+/g, ' ').trim(), link.getAttribute('href')])).toEqual([
      ['44 Việc bảng công cần xử lý Gấp Tháng 11/2026 · gồm 2 người chưa xác thực→', '/hr/attendance?month=2026-11'],
      ['5 Việc bảng công cần xử lý Tháng 12/2026→', '/hr/attendance?month=2026-12'],
    ])
  })

  it('says how long the oldest request waited when none is late, with no badge', () => {
    const panel = show([{ key: 'requests', count: 1, urgent: false, overdue: 0, overdue_days: 3, oldest_days: 0 }])
    expect(panel.getByText('Cũ nhất chờ dưới 1 ngày')).toBeTruthy()
    expect(panel.queryByText('Gấp')).toBeNull()
  })

  it('jumps to the group of the dates it counts', () => {
    vi.mocked(api.useHrUpcoming).mockReturnValue(
      answer<Upcoming>({ ...noUpcoming, probation: [{ name: 'HR-EMP-1', employee_name: 'Nguyen Van A', department: null, date: '2026-12-24', days: 5 }] }),
    )
    const link = show([{ key: 'probation', count: 1, urgent: false, days: 5 }]).getByRole('link')
    const group = document.getElementById(link.getAttribute('href')!.slice(1))!
    expect(within(group).getAllByRole('listitem')).toHaveLength(1)
  })

  it('says calmly that nothing waits', () => {
    expect(show([]).getByText('Hôm nay không còn việc nào chờ.')).toBeTruthy()
  })

  it('names the parts that could not be read, and does not say that nothing waits', () => {
    const panel = show([], ['pay', 'attendance'])
    expect(panel.getByRole('alert').textContent).toContain('Chưa đọc được: bảng lương, bảng công.')
    expect(panel.getByRole('button', { name: 'Thử lại' })).toBeTruthy()
    expect(panel.queryByText('Hôm nay không còn việc nào chờ.')).toBeNull()
  })
})

describe('the overview, who is away', () => {
  beforeEach(() => {
    vi.mocked(api.useHrToday).mockReturnValue(answer(noWork))
    vi.mocked(api.useHrUpcoming).mockReturnValue(answer(noUpcoming))
  })

  const away = (name: string, request_type: string | null, start_at: string, end_at: string) => ({ name, employee_name: name, request_type, start_at, end_at })

  it('lists who is away today and in the next 7 days with dd/mm dates', () => {
    vi.mocked(api.useHrAbsences).mockReturnValue(
      answer<Absences>({
        today: [away('Nguyen Van A', 'Nghỉ phép (≤ 3 ngày)', '2026-12-19 08:00:00', '2026-12-19 17:00:00'), away('Tran Thi B', null, '2026-12-18 08:00:00', '2026-12-22 17:00:00')],
        upcoming: [away('Le Van C', 'Nghỉ việc riêng có hưởng lương', '2026-12-24 08:00:00', '2026-12-25 17:00:00')],
      }),
    )
    page(<HrOverview />)
    const today = within(screen.getByRole('list', { name: 'Vắng hôm nay' })).getAllByRole('listitem')
    expect(today.map((item) => item.textContent)).toEqual(['Nguyen Van ANghỉ phép (≤ 3 ngày) · 19/12', 'Tran Thi BĐơn riêng tư · 18/12 – 22/12'])
    expect(within(screen.getByRole('list', { name: '7 ngày tới' })).getByText('Nghỉ việc riêng có hưởng lương · 24/12 – 25/12')).toBeTruthy()
  })

  it('says so when nobody is away', () => {
    vi.mocked(api.useHrAbsences).mockReturnValue(answer(noAbsences))
    page(<HrOverview />)
    expect(screen.getByText('Hôm nay không ai vắng.')).toBeTruthy()
    expect(screen.getByText('Không có ai nghỉ trong 7 ngày tới.')).toBeTruthy()
  })
})

describe('the overview, who is at work today', () => {
  beforeEach(() => {
    vi.mocked(api.useHrToday).mockReturnValue(answer(noWork))
    vi.mocked(api.useHrAbsences).mockReturnValue(answer(noAbsences))
    vi.mocked(api.useHrUpcoming).mockReturnValue(answer(noUpcoming))
  })
  afterEach(() => void vi.mocked(api.useHrPresence).mockReset())
  const show = (query: Query<Presence>) => {
    vi.mocked(api.useHrPresence).mockReturnValue(query)
    page(<HrOverview />)
    return within(screen.getByRole('region', { name: 'Chấm công hôm nay' }))
  }
  const person = (n: number) => ({ employee: `E${n}`, employee_name: `Nguyen Van ${n}`, department: 'Kho' })
  const open = (more: Partial<PresenceOpen>): Query<Presence> =>
    answer<Presence>({ now: '2027-01-04 07:45:10', state: 'open', expected: 10, punched: 10, waiting: 0, away: 0, starts_at: null, late: [], no_in: [], missing: [], ...more })
  const items = (panel: ReturnType<typeof show>, name: string) => within(panel.getByRole('list', { name })).getAllByRole('listitem').map((item) => item.textContent)

  it('says each figure in words, once, and names who is missing or late with the time', () => {
    const panel = show(
      open({
        punched: 6,
        waiting: 1,
        away: 2,
        late: [{ ...person(1), time: '07:36', no_credit: false }, { ...person(2), time: '08:12', no_credit: true }],
        no_in: [{ ...person(3), time: '11:31' }],
        missing: [{ ...person(4), late_request: true, uncounted_punch: false }, { ...person(5), late_request: false, uncounted_punch: true }, { ...person(6), late_request: false, uncounted_punch: false }],
      }),
    )
    expect(panel.getByText('Cập nhật lúc 07:45')).toBeTruthy()
    expect(panel.getByText('6/10')).toBeTruthy()
    expect(items(panel, 'Chấm công hôm nay')).toEqual(['Đã vào 4', 'Vào trễ 2', 'Chưa chấm 3', 'Chưa đến giờ 1', 'Nghỉ hoặc có đơn cả ngày 2Xem “Vắng hôm nay”'])
    expect(items(panel, 'Chưa chấm công')).toEqual(['Nguyen Van 4Kho · có đơn đi trễ', 'Nguyen Van 5Kho · có lần chấm không được tính', 'Nguyen Van 6Kho'])
    expect(items(panel, 'Vào trễ')).toEqual(['Nguyen Van 1Kho · 07:36', 'Nguyen Van 2Kho · 08:12 · buổi này không tính công'])
    expect(items(panel, 'Chưa có giờ vào')).toEqual(['Nguyen Van 3Kho · chấm lần đầu 11:31'])
    const target = panel.getByRole('link').getAttribute('href')!.slice(1)
    expect(within(document.getElementById(target)!).getByText('Vắng hôm nay')).toBeTruthy()
  })

  it('shows the first names of a long group and the rest in place', () => {
    const panel = show(open({ expected: 30, missing: Array.from({ length: 20 }, (_, n) => ({ ...person(n), late_request: false, uncounted_punch: false })) }))
    expect(items(panel, 'Chưa chấm công')).toHaveLength(6)
    fireEvent.click(panel.getByRole('button', { name: 'Xem tất cả: Chưa chấm công' }))
    expect(items(panel, 'Chưa chấm công')).toHaveLength(20)
    fireEvent.click(panel.getByRole('button', { name: 'Thu gọn: Chưa chấm công' }))
    expect(items(panel, 'Chưa chấm công')).toHaveLength(6)
  })

  it('calls nobody missing before the day starts, and says when it does', () => {
    const panel = show(open({ punched: 3, waiting: 7, starts_at: '07:30' }))
    expect(panel.getByText('· vào ca lúc 07:30', { exact: false })).toBeTruthy()
    expect(items(panel, 'Chấm công hôm nay')).toEqual(['Đã vào 3', 'Chưa đến giờ 7'])
    expect(panel.queryByRole('list', { name: 'Chưa chấm công' })).toBeNull()
  })

  it('shows no ratio when nobody has to punch', () => {
    const panel = show(open({ expected: 0, punched: 0, away: 3 }))
    expect(panel.queryByText('0/0')).toBeNull()
    expect(items(panel, 'Chấm công hôm nay')).toEqual(['Nghỉ hoặc có đơn cả ngày 3Xem “Vắng hôm nay”'])
  })

  it.each([
    ['sunday', null, 'Hôm nay là Chủ nhật, không ai phải chấm công.'],
    ['holiday', 'Tết Dương lịch', 'Hôm nay nghỉ lễ (Tết Dương lịch), không ai phải chấm công.'],
    ['closed', null, 'Hôm nay chưa có số liệu.'],
  ] as const)('says why there is nothing to count: %s', (state, holiday, text) => {
    const panel = show(answer<Presence>({ now: '2027-01-01 09:00:00', state, holiday }))
    expect(panel.getByText(text)).toBeTruthy()
    expect(panel.queryByRole('list')).toBeNull()
  })

  it('keeps the page and says so on a server without the method, and offers a retry on any other failure', () => {
    const failed = (detail: string): Query<Presence> => ({ data: null, loading: false, offline: false, reload: () => {}, error: { kind: 'server', status: 417, title: 'Máy chủ báo lỗi', detail } })
    const panel = show(failed(`Failed to get method for command ${api.HR_METHOD.presence}`))
    expect(panel.getByText(/Máy chủ chưa có phần này/)).toBeTruthy()
    expect(panel.queryByRole('button')).toBeNull()
    expect(screen.getByRole('region', { name: 'Việc hôm nay' })).toBeTruthy()
    cleanup()
    expect(show(failed('Lock wait timeout')).getByRole('button', { name: 'Thử lại' })).toBeTruthy()
  })
})

describe('the overview, upcoming dates', () => {
  const due = (name: string, date: string, days: number) => ({ name: `HR-EMP-${name}`, employee_name: name, department: 'Kho - VET', date, days })

  beforeEach(() => {
    vi.mocked(api.useHrToday).mockReturnValue(answer(noWork))
    vi.mocked(api.useHrAbsences).mockReturnValue(answer(noAbsences))
  })

  it('lists the dates with a link to the employee, dd/mm/yyyy and the days left, and hides empty groups', () => {
    vi.mocked(api.useHrUpcoming).mockReturnValue(
      answer<Upcoming>({
        probation: [due('Nguyen Van A', '2026-12-19', 0), due('Tran Thi B', '2027-01-10', 22)],
        contract: [],
        no_contract: [],
        no_account: [],
        left_active: [],
        leave_check: [],
        dependants: [],
        joiners: [due('Le Van C', '2026-12-01', -18), due('Pham Thi D', '2026-12-28', 9)],
      }),
    )
    page(<HrOverview />)
    const panel = screen.getByRole('region', { name: 'Hạn sắp tới' })
    expect(within(panel).queryByRole('list', { name: 'Hết hợp đồng' })).toBeNull()
    expect(within(within(panel).getByRole('list', { name: 'Hết thử việc' })).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Nguyen Van A · Kho - VET19/12/2026 · hôm nay',
      'Tran Thi B · Kho - VET10/01/2027 · còn 22 ngày',
    ])
    expect(within(within(panel).getByRole('list', { name: 'Người mới' })).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Le Van C · Kho - VET01/12/2026',
      'Pham Thi D · Kho - VET28/12/2026 · sắp vào · còn 9 ngày',
    ])
    expect(within(panel).getByRole('link', { name: 'Nguyen Van A' }).getAttribute('href')).toBe('/desk/employee/HR-EMP-Nguyen%20Van%20A')
  })

  it('says in words that a contract has ended or a last working day has passed', () => {
    vi.mocked(api.useHrUpcoming).mockReturnValue(
      answer<Upcoming>({
        ...noUpcoming,
        contract: [due('Nguyen Van A', '2026-12-09', -10), due('Tran Thi B', '2027-01-08', 20)],
        no_contract: [due('Pham Thi D', '2026-11-19', -30)],
        left_active: [due('Le Van C', '2026-12-18', -1)],
      }),
    )
    page(<HrOverview />)
    const panel = within(screen.getByRole('region', { name: 'Hạn sắp tới' }))
    const items = (name: string) => within(panel.getByRole('list', { name })).getAllByRole('listitem').map((item) => item.textContent)
    expect(items('Hết hợp đồng')).toEqual(['Nguyen Van A · Kho - VET09/12/2026 · đã hết 10 ngày', 'Tran Thi B · Kho - VET08/01/2027 · còn 20 ngày'])
    expect(items('Đã qua ngày nghỉ việc, hồ sơ vẫn đang làm')).toEqual(['Le Van C · Kho - VET18/12/2026 · quá 1 ngày'])
    expect(items('Đang làm nhưng chưa có hợp đồng')).toEqual(['Pham Thi D · Kho - VET19/11/2026 · đã vào làm 30 ngày'])
  })

  it('says why the annual leave of a person is left to HR, and that an adjustment exists already', () => {
    const left = (name: string, reason: UpcomingRow['reason'], adjusted: boolean) => ({ ...due(name, '', 0), date: null, days: null, reason, adjusted })
    vi.mocked(api.useHrUpcoming).mockReturnValue(
      answer<Upcoming>({ ...noUpcoming, leave_check: [left('Nguyen Van A', 'year_closed', true), left('Tran Thi B', 'open_again', false)] }),
    )
    page(<HrOverview />)
    const list = within(screen.getByRole('region', { name: 'Hạn sắp tới' })).getByRole('list', { name: 'Phép năm cần xem lại' })
    expect(within(list).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Nguyen Van A · Kho - VETphép năm trước còn thiếu ngày: lập phiếu điều chỉnh trên phép năm nay · năm nay đã có phiếu điều chỉnh phép',
      'Tran Thi B · Kho - VETphép năm trước chưa chuyển sang năm nay: báo kỹ thuật chạy lại bước mở phép năm',
    ])
  })

  it('says that a fixed-term contract lacks its end date', () => {
    const noEnd = { ...due('Nguyen Van A', '', 0), date: null, days: null }
    vi.mocked(api.useHrUpcoming).mockReturnValue(answer<Upcoming>({ ...noUpcoming, contract: [noEnd] }))
    page(<HrOverview />)
    const list = within(screen.getByRole('region', { name: 'Hạn sắp tới' })).getByRole('list', { name: 'Hết hợp đồng' })
    expect(within(list).getByRole('listitem').textContent).toBe('Nguyen Van A · Kho - VETthiếu ngày kết thúc')
  })

  it('names the part the person may not see, and does not say that nothing is due', () => {
    for (const others of [{}, { left_active: [due('Le Van C', '2026-12-18', -1)] }]) {
      vi.mocked(api.useHrUpcoming).mockReturnValue(answer<Upcoming>({ ...noUpcoming, ...others, contract: null }))
      page(<HrOverview />)
      const panel = within(screen.getByRole('region', { name: 'Hạn sắp tới' }))
      expect(panel.getByText('Bạn không có quyền xem: Hết hợp đồng.')).toBeTruthy()
      expect(panel.queryByText('Không có hạn nào trong 45 ngày tới.')).toBeNull()
      cleanup()
    }
  })

  it('says in one sentence that the person may read none of the dates', () => {
    vi.mocked(api.useHrUpcoming).mockReturnValue(answer<Upcoming>({ probation: null, contract: null, no_contract: null, no_account: [], left_active: null, leave_check: null, dependants: null, joiners: null }))
    page(<HrOverview />)
    expect(screen.getByRole('region', { name: 'Hạn sắp tới' }).textContent).toBe('Hạn sắp tớiBạn không có quyền xem hồ sơ nhân viên.')
  })

  it('keeps the name of each part while it could not be read', () => {
    const failed = { ...answer(null), data: null, error: { kind: 'server' as const, status: 500, title: 'Lỗi máy chủ.', detail: null } }
    vi.mocked(api.useHrUpcoming).mockReturnValue(failed)
    vi.mocked(api.useHrAbsences).mockReturnValue(failed)
    page(<HrOverview />)
    expect(screen.getByRole('heading', { name: 'Hạn sắp tới' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Vắng mặt' })).toBeTruthy()
  })

  it('says whose family deductions end and how many, on each day they do', () => {
    const ends = (date: string, days: number, count: number) => ({ ...due('Nguyen Van A', date, days), count })
    vi.mocked(api.useHrUpcoming).mockReturnValue(answer<Upcoming>({ ...noUpcoming, dependants: [ends('2026-12-31', 12, 2), ends('2027-01-31', 43, 1)] }))
    page(<HrOverview />)
    const list = within(screen.getByRole('region', { name: 'Hạn sắp tới' })).getByRole('list', { name: 'Hết giảm trừ người phụ thuộc' })
    expect(within(list).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Nguyen Van A · Kho - VET2 người · 31/12/2026 · còn 12 ngày',
      'Nguyen Van A · Kho - VET31/01/2027 · còn 43 ngày',
    ])
  })

  it('says so when no date is coming up', () => {
    vi.mocked(api.useHrUpcoming).mockReturnValue(answer(noUpcoming))
    page(<HrOverview />)
    expect(within(screen.getByRole('region', { name: 'Hạn sắp tới' })).getByText('Không có hạn nào trong 45 ngày tới.')).toBeTruthy()
  })
})

describe('the requests', () => {
  const first: HrRequestRow = { name: 'VHR-00001', employee_name: 'Nguyen Van Thu', request_type: 'Nghỉ phép', start_at: '2026-12-21 08:00:00', end_at: '2026-12-21 17:00:00', session: null, status: 'Pending', waiting_days: 4, overdue: true, can_bulk: false }
  const rows: HrRequestRow[] = [first]
  const pending: HrRequestFilter = { status: 'Pending', type: '', department: '', name: '' }

  beforeEach(() => {
    vi.mocked(api.useHrRequestSummary).mockReturnValue(answer(summary))
    vi.mocked(api.useHrRequestFilters).mockReturnValue(answer({ types: ['Nghỉ phép', 'Tăng ca'], departments: ['Kho - V', 'Thiết kế - V'] }))
  })

  it('lists a request with a link to its page and reads the status of the address', () => {
    vi.mocked(api.useHrRequests).mockReturnValue(answer(rows))
    page(<HrRequests />, '/hr/requests?status=Pending')
    expect(api.useHrRequests).toHaveBeenLastCalledWith(pending, 1)
    const table = screen.getByRole('table', { name: 'Đơn từ' })
    expect(within(table).getByRole('link', { name: 'Nguyen Van Thu' }).getAttribute('href')).toBe('/hr/requests/VHR-00001')
    // The chip above names the status of them all; only the list of every status says it on each row.
    expect(within(table).queryByText('Chờ duyệt')).toBeNull()
    cleanup()
    page(<HrRequests />)
    expect(within(screen.getByRole('table', { name: 'Đơn từ' })).getByText('Chờ duyệt')).toBeTruthy()
  })

  it('opens a request from anywhere on its row, but not on a selected text or a click with a key held', () => {
    const Address = () => <output>{useLocation().pathname}</output>
    vi.mocked(api.useHrRequests).mockReturnValue(answer(rows))
    page(
      <>
        <Address />
        <HrRequests />
      </>,
      '/hr/requests',
    )
    const cell = within(screen.getByRole('table', { name: 'Đơn từ' })).getByText('Nghỉ phép')
    const path = () => document.querySelector('output')?.textContent
    fireEvent.click(cell, { ctrlKey: true })
    expect(path()).toBe('/hr/requests')
    const selection = vi.spyOn(window, 'getSelection').mockReturnValue({ toString: () => 'phép' } as Selection)
    fireEvent.click(cell)
    expect(path()).toBe('/hr/requests')
    selection.mockRestore()
    fireEvent.click(cell)
    expect(path()).toBe('/hr/requests/VHR-00001')
  })

  it('shows how long a pending request waited, with a badge past the limit', () => {
    vi.mocked(api.useHrRequests).mockReturnValue(
      answer<HrRequestRow[]>([...rows, { ...first, name: 'VHR-00003', waiting_days: 1, overdue: false }, { ...first, name: 'VHR-00004', waiting_days: 0, overdue: false }, { ...first, name: 'VHR-00005', status: 'Approved', waiting_days: null, overdue: false }]),
    )
    page(<HrRequests />)
    const body = within(screen.getByRole('table', { name: 'Đơn từ' }))
    expect(body.getByText('4 ngày')).toBeTruthy()
    expect(body.getAllByText('Quá hạn')).toHaveLength(1)
    expect(body.getByText('1 ngày')).toBeTruthy()
    expect(body.getByText('Dưới 1 ngày')).toBeTruthy()
  })

  it('has no waiting column where no request waits', () => {
    vi.mocked(api.useHrRequests).mockReturnValue(answer<HrRequestRow[]>([{ ...first, status: 'Approved', waiting_days: null, overdue: false }]))
    page(<HrRequests />)
    expect(screen.queryByRole('columnheader', { name: 'Đã chờ' })).toBeNull()
    cleanup()
    vi.mocked(api.useHrRequests).mockReturnValue(answer(rows))
    page(<HrRequests />)
    expect(screen.getByRole('columnheader', { name: 'Đã chờ' })).toBeTruthy()
  })

  it('has a chip for every status with its count, the one of the address is current and links keep the status in the address', () => {
    vi.mocked(api.useHrRequests).mockReturnValue(answer(rows))
    page(<HrRequests />, '/hr/requests?status=Pending')
    const chips = within(screen.getByRole('navigation', { name: 'Trạng thái' })).getAllByRole('link')
    expect(chips.map((chip) => chip.textContent)).toEqual(['Tất cả40', 'Nháp1', 'Chờ duyệt7', 'Đã duyệt30', 'Từ chối2', 'Đã huỷ0'])
    expect(chips.filter((chip) => chip.getAttribute('aria-current') === 'page').map((chip) => chip.textContent)).toEqual(['Chờ duyệt7'])
    expect(chips[3]?.getAttribute('href')).toBe('/hr/requests?status=Approved')
    expect(chips[0]?.getAttribute('href')).toBe('/hr/requests')
  })

  it('asks for a page more when the chip counts more than is listed, and keeps the pages in the address', () => {
    vi.mocked(api.useHrRequests).mockReturnValue(answer(rows))
    page(<HrRequests />, '/hr/requests?status=Pending')
    expect(screen.getByText('Hiện 1 trong 7 đơn.')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Tải thêm' }))
    expect(api.useHrRequests).toHaveBeenLastCalledWith(pending, 2)
  })

  it('hides the type of a health request it is not allowed to see', () => {
    vi.mocked(api.useHrRequests).mockReturnValue(answer<HrRequestRow[]>([{ name: 'VHR-00002', employee_name: 'Nguyen Van Thu', request_type: null, start_at: null, end_at: null, session: null, status: 'Pending', waiting_days: 0, overdue: false, can_bulk: false }]))
    page(<HrRequests />)
    expect(within(screen.getByRole('table', { name: 'Đơn từ' })).getByText('Đơn riêng tư')).toBeTruthy()
  })

  it('writes a whole-day leave as its days, with no midnight time', () => {
    vi.mocked(api.useHrRequests).mockReturnValue(answer<HrRequestRow[]>([{ ...first, start_at: '2027-01-05 00:00:00', end_at: '2027-01-05 23:59:59' }]))
    page(<HrRequests />)
    const table = within(screen.getByRole('table', { name: 'Đơn từ' }))
    expect(table.getByText('05/01/2027')).toBeTruthy()
    expect(table.queryByText(/00:00|23:59/)).toBeNull()
  })

  it('shows cards on a phone', () => {
    phone(true)
    vi.mocked(api.useHrRequests).mockReturnValue(answer(rows))
    page(<HrRequests />)
    expect(screen.queryByRole('table')).toBeNull()
    expect(within(screen.getByRole('list', { name: 'Đơn từ' })).getByRole('link').getAttribute('href')).toBe('/hr/requests/VHR-00001')
    cleanup()
    vi.mocked(api.useHrRequests).mockReturnValue(answer([{ ...first, waiting_days: 0, overdue: false }]))
    page(<HrRequests />)
    expect(screen.getByText('Đã chờ dưới 1 ngày')).toBeTruthy()
  })

  describe('its filters', () => {
    it('fold behind a button with the number that is on, the name search always beside it', () => {
      vi.mocked(api.useHrRequests).mockReturnValue(answer(rows))
      page(<HrRequests />, '/hr/requests?status=Pending&type=Tăng ca&q=Thu')
      const button = screen.getByRole('button', { name: 'Bộ lọc (1)' })
      const block = document.getElementById(button.getAttribute('aria-controls')!)!
      expect(button.getAttribute('aria-expanded')).toBe('false')
      expect(block.className).toContain('mobile:hidden')
      expect(block.contains(screen.getByRole('combobox', { name: 'Loại đơn' }))).toBe(true)
      expect(block.contains(screen.getByRole('searchbox', { name: 'Tìm theo tên' }))).toBe(false)
      fireEvent.click(button)
      expect(button.getAttribute('aria-expanded')).toBe('true')
      expect(block.className).not.toContain('mobile:hidden')
    })

    const Address = () => <code>{useLocation().search}</code>
    const show = (path: string) => {
      vi.mocked(api.useHrRequests).mockReturnValue(answer(rows))
      page(
        <>
          <Address />
          <HrRequests />
        </>,
        path,
      )
    }
    const asked = () => Object.fromEntries(new URLSearchParams(document.querySelector('code')?.textContent ?? ''))

    it('narrows the list and its counts by type and department, from the first page, and the status chips keep them', () => {
      show('/hr/requests?status=Pending&pages=3')
      fireEvent.change(screen.getByRole('combobox', { name: 'Loại đơn' }), { target: { value: 'Tăng ca' } })
      fireEvent.change(screen.getByRole('combobox', { name: 'Phòng ban' }), { target: { value: 'Kho - V' } })
      expect(asked()).toEqual({ status: 'Pending', type: 'Tăng ca', department: 'Kho - V' })
      const filter = { ...pending, type: 'Tăng ca', department: 'Kho - V' }
      expect(api.useHrRequests).toHaveBeenLastCalledWith(filter, 1)
      expect(api.useHrRequestSummary).toHaveBeenLastCalledWith(filter)
      expect(screen.getByRole('status').textContent).toBe('7 đơn khớp bộ lọc')
      fireEvent.click(screen.getByRole('link', { name: /Đã duyệt/ }))
      expect(asked()).toEqual({ status: 'Approved', type: 'Tăng ca', department: 'Kho - V' })
      fireEvent.change(screen.getByRole('combobox', { name: 'Loại đơn' }), { target: { value: '' } })
      expect(asked()).toEqual({ status: 'Approved', department: 'Kho - V' })
    })

    it('asks for a name once the typing pauses, and keeps a filter chosen in between', () => {
      vi.useFakeTimers()
      try {
        show('/hr/requests')
        const box = screen.getByRole<HTMLInputElement>('searchbox', { name: 'Tìm theo tên' })
        for (const text of ['T', 'Th', 'Thu ']) {
          fireEvent.change(box, { target: { value: text } })
          act(() => vi.advanceTimersByTime(200))
        }
        expect(asked()).toEqual({})
        fireEvent.change(screen.getByRole('combobox', { name: 'Phòng ban' }), { target: { value: 'Kho - V' } })
        act(() => vi.advanceTimersByTime(100))
        expect(asked()).toEqual({ department: 'Kho - V', q: 'Thu' })
        expect(box.value).toBe('Thu ')
      } finally {
        vi.useRealTimers()
      }
    })

    it('shows a type of the address it does not know, so it can be taken off', () => {
      show('/hr/requests?type=Nghỉ gì đó')
      expect(screen.getByRole<HTMLSelectElement>('combobox', { name: 'Loại đơn' }).value).toBe('Nghỉ gì đó')
    })

    it('says that nothing matches, and takes the filters off but not the status', () => {
      vi.mocked(api.useHrRequests).mockReturnValue(answer([]))
      page(<HrRequests />, '/hr/requests?status=Pending&type=Tăng ca&department=Kho - V&q=Thu')
      expect(screen.getByText('Không có đơn nào khớp bộ lọc.')).toBeTruthy()
      expect(screen.getByRole('link', { name: 'Xoá lọc' }).getAttribute('href')).toBe('/hr/requests?status=Pending')
      fireEvent.click(screen.getByRole('link', { name: 'Xoá lọc' }))
      expect(screen.getByRole<HTMLInputElement>('searchbox', { name: 'Tìm theo tên' }).value).toBe('')
      expect(screen.getByText('Không có đơn nào ở trạng thái này.')).toBeTruthy()
    })
  })

  describe('approving several', () => {
    const late = (n: number, can_bulk = true): HrRequestRow => ({ ...first, name: `VHR-1000${n}`, employee_name: `Nguyen Van ${n}`, request_type: 'Đi trễ', start_at: `2027-01-0${n} 00:00:00`, end_at: `2027-01-0${n} 00:00:00`, can_bulk })
    const reload = vi.fn()
    const show = (listed: HrRequestRow[], path = '/hr/requests?status=Pending') => {
      vi.mocked(api.useHrRequests).mockReturnValue({ ...answer(listed), reload })
      page(<HrRequests />, path)
    }
    const boxes = () => screen.queryAllByRole('checkbox', { name: /^Chọn đơn/ })
    beforeEach(() => {
      run.mockReset()
      reload.mockReset()
    })

    it('offers a tick only on the rows the server marks, and only in the list of the pending ones', () => {
      show([late(1), late(2, false)])
      expect(boxes().map((box) => box.getAttribute('aria-label'))).toEqual(['Chọn đơn: Nguyen Van 1 · Đi trễ · 01/01/2027'])
      expect(screen.queryByRole('region', { name: 'Thao tác hàng loạt' })).toBeNull()
      cleanup()
      show([late(1)], '/hr/requests')
      expect(screen.queryAllByRole('checkbox')).toHaveLength(0)
      cleanup()
      show([late(2, false)])
      expect(screen.queryAllByRole('checkbox')).toHaveLength(0)
    })

    it('asks once, approves the ticked ones, reads the list again and says which were not approved and why', async () => {
      run.mockResolvedValue({
        results: [
          { name: 'VHR-10001', approved: true, reason: null },
          { name: 'VHR-10002', approved: false, reason: 'Vượt phép năm còn lại.' },
        ],
        message: 'Đã duyệt 1 đơn. 1 đơn chưa duyệt được.',
      })
      show([late(1), late(2), late(3)])
      fireEvent.click(boxes()[0]!)
      fireEvent.click(boxes()[1]!)
      const bar = within(screen.getByRole('region', { name: 'Thao tác hàng loạt' }))
      expect(bar.getByText('Đã chọn 2 dòng')).toBeTruthy()
      fireEvent.click(bar.getByRole('button', { name: 'Duyệt 2 đơn' }))
      expect(run).not.toHaveBeenCalled()
      const dialog = within(screen.getByRole('dialog', { name: 'Duyệt 2 đơn?' }))
      expect(dialog.getAllByRole('listitem').map((item) => item.textContent)).toEqual(['Nguyen Van 1 · Đi trễ · 01/01/2027', 'Nguyen Van 2 · Đi trễ · 02/01/2027'])
      fireEvent.click(dialog.getByRole('button', { name: 'Duyệt 2 đơn' }))
      const result = await screen.findByRole('alert')
      expect(run).toHaveBeenCalledExactlyOnceWith({ names: ['VHR-10001', 'VHR-10002'] })
      expect(result.textContent).toContain('Đã duyệt 1 đơn. 1 đơn chưa duyệt được.')
      expect(within(result).getAllByRole('link').map((link) => [link.textContent, link.getAttribute('href')])).toEqual([['Nguyen Van 2 · Đi trễ · 02/01/2027', '/hr/requests/VHR-10002']])
      expect(result.textContent).toContain('Vượt phép năm còn lại.')
      expect(result.parentElement).toBe(document.activeElement)
      expect(reload).toHaveBeenCalledTimes(1)
      expect(screen.queryByRole('dialog')).toBeNull()
      expect(screen.queryByRole('region', { name: 'Thao tác hàng loạt' })).toBeNull()
      // Another list starts without the result of this one, which does not come back with the first list.
      fireEvent.click(screen.getByRole('link', { name: /Đã duyệt/ }))
      expect(screen.queryByRole('alert')).toBeNull()
      const pending = screen.getByRole('link', { name: /Chờ duyệt/ })
      pending.focus()
      fireEvent.click(pending)
      expect(boxes()).toHaveLength(3)
      expect(screen.queryByRole('alert')).toBeNull()
      expect(document.activeElement).toBe(pending)
    })

    it('tells in the question what the page of the request tells: the half of the day, annual leave and the reason', () => {
      const row = { ...late(1), session: 'Sáng', uses_annual_leave: true, reason: 'Kẹt xe' }
      show([row, { ...late(2), uses_annual_leave: false, reason: null }])
      expect(screen.getByText('01/01/2027 · Sáng')).toBeTruthy()
      expect(screen.queryByText(/Kẹt xe|phép năm/)).toBeNull()
      fireEvent.click(screen.getByRole('checkbox', { name: 'Chọn tất cả' }))
      fireEvent.click(screen.getByRole('button', { name: 'Duyệt 2 đơn' }))
      const [told, plain] = within(screen.getByRole('dialog')).getAllByRole('listitem')
      expect(within(told!).getByText('Nguyen Van 1 · Đi trễ · 01/01/2027 · Sáng')).toBeTruthy()
      expect(within(told!).getByText('Dùng phép năm · Lý do: Kẹt xe')).toBeTruthy()
      expect(plain!.textContent).toBe('Nguyen Van 2 · Đi trễ · 02/01/2027')
    })

    it.each([
      ['the connection is lost', { kind: 'offline', status: 0, title: 'Không có kết nối tới máy chủ', detail: null }],
      ['the gateway stops waiting', { kind: 'server', status: 504, title: 'Máy chủ báo lỗi', detail: null }],
    ])('reads the list again and says that the outcome is not known when %s', async (_, failure) => {
      run.mockRejectedValue(failure)
      show([late(1)])
      fireEvent.click(boxes()[0]!)
      fireEvent.click(screen.getByRole('button', { name: 'Duyệt 1 đơn' }))
      fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Duyệt 1 đơn' }))
      const said = await screen.findByText('Chưa rõ kết quả duyệt, hãy xem lại danh sách.')
      expect(said.closest('[tabindex="-1"]')).toBe(document.activeElement)
      expect(reload).toHaveBeenCalledTimes(1)
      expect(screen.queryByRole('dialog')).toBeNull()
    })

    it('keeps a failure in the question, with the rows still ticked', async () => {
      run.mockRejectedValue({ kind: 'server', title: 'Lỗi máy chủ', message: 'Thử lại sau.' })
      show([late(1)])
      fireEvent.click(boxes()[0]!)
      fireEvent.click(screen.getByRole('button', { name: 'Duyệt 1 đơn' }))
      const dialog = within(screen.getByRole('dialog'))
      fireEvent.click(dialog.getByRole('button', { name: 'Duyệt 1 đơn' }))
      expect(await dialog.findByRole('alert')).toBeTruthy()
      expect(reload).not.toHaveBeenCalled()
      // The page behind the window is hidden from the roles.
      expect(document.querySelector('td [role=checkbox]')?.getAttribute('aria-checked')).toBe('true')
    })

    it('ticks all of them, at most twenty, and another filter starts with none', () => {
      const many = Array.from({ length: 60 }, (_, n) => ({ ...late(1), name: `VHR-2${n}` }))
      show(many)
      const all = () => screen.getByRole('checkbox', { name: 'Chọn tất cả' })
      fireEvent.click(boxes()[0]!)
      expect(all().getAttribute('aria-checked')).toBe('mixed')
      fireEvent.click(all())
      expect(screen.getByText('Đã chọn 20 dòng')).toBeTruthy()
      expect(screen.getByText('Tối đa 20 đơn một lần')).toBeTruthy()
      expect(boxes()[25]?.hasAttribute('disabled')).toBe(true)
      expect(boxes()[0]?.hasAttribute('disabled')).toBe(false)
      fireEvent.click(all())
      expect(screen.queryByText(/Đã chọn/)).toBeNull()
      fireEvent.click(boxes()[0]!)
      fireEvent.change(screen.getByRole('combobox', { name: 'Phòng ban' }), { target: { value: 'Kho - V' } })
      expect(screen.queryByText(/Đã chọn/)).toBeNull()
    })

    it('keeps the rows and the ticks while a page more is on its way', () => {
      vi.mocked(api.useHrRequests).mockImplementation((_, pages) => ({ ...answer([late(1), late(2)]), loading: pages > 1 }))
      page(<HrRequests />, '/hr/requests?status=Pending')
      fireEvent.click(boxes()[0]!)
      fireEvent.click(screen.getByRole('button', { name: 'Tải thêm' }))
      expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Đang tải…' }).disabled).toBe(true)
      expect(screen.getByRole('button', { name: 'Duyệt 1 đơn' })).toBeTruthy()
    })

    it('has the box beside the link of the card on a phone, and one for all of them', () => {
      phone(true)
      show([late(1), late(2, false)])
      expect(screen.getByRole('link', { name: /Nguyen Van 1/ }).contains(boxes()[0]!)).toBe(false)
      fireEvent.click(screen.getByRole('checkbox', { name: 'Chọn tất cả' }))
      expect(screen.getByRole('button', { name: 'Duyệt 1 đơn' })).toBeTruthy()
    })
  })

  it('says so when there is no request', () => {
    vi.mocked(api.useHrRequests).mockReturnValue(answer([]))
    page(<HrRequests />)
    expect(screen.getByText('Chưa có đơn nào.')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Tải thêm' })).toBeNull()
  })
})

describe('the employees', () => {
  it('lists an employee, starting with the working ones', () => {
    const rows: EmployeeRow[] = [
      { name: 'HR-EMP-00001', employee_name: 'Tran Thi Mau', department: 'Phòng Mẫu', designation: null, status: 'Active', date_of_joining: '2024-03-01', manager_name: 'Le Van Quan Ly' },
    ]
    vi.mocked(api.useHrEmployees).mockReturnValue(answer({ rows, total: 1 }))
    page(<HrEmployees />)
    expect(api.useHrEmployees).toHaveBeenLastCalledWith('Active', '', false)
    const table = screen.getByRole('table', { name: 'Nhân viên' })
    expect(within(table).getByRole('button', { name: 'Tran Thi Mau' })).toBeTruthy()
    expect(within(table).getByText('01/03/2024')).toBeTruthy()
    expect(within(table).getByText('Le Van Quan Ly')).toBeTruthy()
    expect(within(table).queryByText('Đang làm')).toBeNull()
    expect(screen.getByRole('status').textContent).toBe('1 người')
    fireEvent.change(screen.getByLabelText('Quản lý trực tiếp'), { target: { value: 'none' } })
    expect(api.useHrEmployees).toHaveBeenLastCalledWith('Active', '', true)
  })

  it('says who works and who left only in the list of everyone, on a phone too', () => {
    const one = { department: null, designation: null, date_of_joining: null, manager_name: null }
    const rows: EmployeeRow[] = [
      { ...one, name: 'HR-EMP-00001', employee_name: 'Tran Thi Mau', status: 'Active' },
      { ...one, name: 'HR-EMP-00002', employee_name: 'Le Van Mau', status: 'Left' },
    ]
    vi.mocked(api.useHrEmployees).mockReturnValue(answer({ rows, total: 60 }))
    page(<HrEmployees />, '/hr/employees?status=')
    const table = within(screen.getByRole('table', { name: 'Nhân viên' }))
    expect([table.getByText('Đang làm'), table.getByText('Đã nghỉ')]).toHaveLength(2)
    expect(screen.getByRole('status').textContent).toMatch(/^Hiện 2 trong 60 người\./)
    cleanup()
    phone(true)
    page(<HrEmployees />, '/hr/employees?status=')
    expect(within(screen.getByRole('list', { name: 'Nhân viên' })).getByText('Đã nghỉ')).toBeTruthy()
    cleanup()
    page(<HrEmployees />)
    expect(within(screen.getByRole('list', { name: 'Nhân viên' })).queryByText('Đã nghỉ')).toBeNull()
  })

  it('counts on the filter button what narrows the list, not the name or the working ones it starts with', () => {
    vi.mocked(api.useHrEmployees).mockReturnValue(answer({ rows: [], total: 0 }))
    page(<HrEmployees />, '/hr/employees?q=Mau')
    expect(screen.getByRole('button', { name: 'Bộ lọc' })).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Trạng thái'), { target: { value: 'Left' } })
    fireEvent.change(screen.getByLabelText('Quản lý trực tiếp'), { target: { value: 'none' } })
    expect(screen.getByRole('button', { name: 'Bộ lọc (2)' })).toBeTruthy()
  })

  it('offers a new employee only to who does the HR work', () => {
    vi.mocked(api.useHrEmployees).mockReturnValue(answer({ rows: [], total: 0 }))
    page(<HrEmployees />)
    expect(screen.queryByRole('link')).toBeNull()
    cleanup()
    vi.mocked(api.useHrOps).mockReturnValue(true)
    page(<HrEmployees />)
    expect(screen.getByRole('link', { name: 'Thêm nhân viên trong Desk' }).getAttribute('href')).toBe('/desk/employee/new')
    vi.mocked(api.useHrOps).mockReturnValue(false)
  })

  it('reads the filters of the address, says how many of how many, and clears them', () => {
    vi.mocked(api.useHrEmployees).mockReturnValue(answer({ rows: [], total: 0 }))
    page(<HrEmployees />, '/hr/employees?status=Left&q=Mau')
    expect(api.useHrEmployees).toHaveBeenLastCalledWith('Left', 'Mau', false)
    fireEvent.click(screen.getByRole('button', { name: 'Xoá lọc' }))
    expect((screen.getByLabelText('Trạng thái') as HTMLSelectElement).value).toBe('Active')
    expect((screen.getByLabelText('Tìm theo tên') as HTMLInputElement).value).toBe('')
  })
})
