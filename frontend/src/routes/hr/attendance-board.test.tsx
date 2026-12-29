// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { BrowserRouter, MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as ui from '@vet/ui'
import type { Query } from '@vet/ui'
import * as api from '../../lib/attendance-api'
import * as hr from '../../lib/hr-api'
import type { AttendanceBoard, BoardPerson, PersonMonth, QueueRow } from '../../types/attendance'
import { HrAttendanceBoard } from './attendance-board'

vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: vi.fn() }))
vi.mock('../../lib/attendance-api', async (original) => ({
  ...(await original<typeof import('../../lib/attendance-api')>()),
  useAttendanceBoard: vi.fn(),
  usePersonMonth: vi.fn(),
}))

vi.mock('../../lib/hr-api', async (original) => ({ ...(await original<typeof import('../../lib/hr-api')>()), useLeaveToSubmit: vi.fn() }))

const answer = <T,>(data: T): Query<T> => ({ data, loading: false, error: null, offline: false, reload: () => {} })
const MONTH = '2027-01'

const totals = { punch_total: 18, request_total: 2, holiday_credit: 1, manual_extra: 0, override_total: null, month_total: 21 }
const person = (employee: string, name: string, extra: Partial<BoardPerson> = {}): BoardPerson => ({
  employee,
  employee_name: name,
  department: null,
  locked: false,
  blocked: false,
  from_base: false,
  totals,
  days: { '4': ['late'], '5': ['missing', 'wrong_location'], '6': ['leave'] },
  ...extra,
})
const queue: QueueRow[] = [
  { kind: 'day', employee: 'HR-EMP-1', employee_name: 'Người A', date: '2027-01-05', reasons: ['missing', 'wrong_location'] },
  { kind: 'blocked', employee: 'HR-EMP-2', employee_name: 'Người B', date: null, count: 2 },
  { kind: 'pending', employee: 'HR-EMP-1', employee_name: 'Người A', date: '2027-01-11', request: 'HR-REQ-1', request_type: 'Giải trình công', start_at: '2027-01-11 07:30:00', end_at: '2027-01-11 11:30:00' },
]
const board = (extra: Partial<AttendanceBoard> = {}): AttendanceBoard => ({
  month: MONTH,
  people: [person('HR-EMP-1', 'Người A'), person('HR-EMP-2', 'Người B')],
  queue,
  locked: false,
  locked_count: 0,
  standard_days: 23.5,
  can_write: true,
  ...extra,
})
const panel = (extra: Partial<PersonMonth> = {}): PersonMonth => ({
  employee: 'HR-EMP-1',
  employee_name: 'Người A',
  month: MONTH,
  locked: false,
  from_base: false,
  totals: { ...totals, day_total: 20 },
  override: false,
  adjustment_reason: null,
  days: [
    { date: '2027-01-04', morning: 0.5, afternoon: 0.5, punch_total: 1, request_cong: 0, day_final: 1, chips: ['late'], reasons: [], requests: [] },
    { date: '2027-01-05', morning: 0, afternoon: 0, punch_total: 0, request_cong: 0, day_final: 0, chips: ['missing'], reasons: ['missing'], requests: [] },
  ],
  ...extra,
})

const run = vi.fn()
const page = (path = `/?month=${MONTH}`) => render(<MemoryRouter initialEntries={[path]}><HrAttendanceBoard /></MemoryRouter>)

/** One key as the browser gives it: the value set, then the event. */
const typeInto = (input: HTMLInputElement, value: string) => {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
}

beforeEach(() => {
  // Only the date is fixed, the timers stay real: the head of the grid names today, and the month of the rows comes.
  vi.setSystemTime('2026-12-20T09:00:00+07:00')
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }))
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  run.mockReset().mockResolvedValue(2)
  vi.mocked(ui.useMutation).mockReturnValue({ run, busy: false })
  vi.mocked(api.useAttendanceBoard).mockReturnValue(answer(board()))
  vi.mocked(api.usePersonMonth).mockReturnValue(answer(panel()))
  vi.mocked(hr.useLeaveToSubmit).mockReturnValue(answer([]))
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('the counts', () => {
  it('says as many people and open items as there are rows', () => {
    page()
    expect(screen.getByRole('heading', { name: 'Việc cần xử lý (3)' })).toBeTruthy()
    expect(within(screen.getByRole('region', { name: 'Danh sách việc cần xử lý' })).getAllByRole('listitem')).toHaveLength(3)
    expect(screen.getByRole('heading', { name: 'Công từng người (2)' })).toBeTruthy()
    expect(screen.queryByText(/Số người/)).toBeNull()
    expect(screen.getByText('Chưa khoá')).toBeTruthy()
    const grid = within(screen.getByRole('table'))
    expect(grid.getAllByRole('row')).toHaveLength(1 + 2)
    expect(within(screen.getByRole('list', { name: 'Công từng người' })).getAllByRole('listitem')).toHaveLength(2)
  })

  it('shows an empty queue and an empty month in words, without a zero row', () => {
    vi.mocked(api.useAttendanceBoard).mockReturnValue(answer(board({ people: [], queue: [] })))
    page()
    expect(screen.getByRole('heading', { name: 'Việc cần xử lý (0)' })).toBeTruthy()
    expect(screen.getByText('Không có việc cần xử lý.')).toBeTruthy()
    expect(screen.getByText('Chưa có bản ghi công của tháng 01/2027.')).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
  })
})

describe('the grid', () => {
  it('names the chips of a day in words for a screen reader', () => {
    page()
    const row = within(screen.getByRole('table')).getByRole('row', { name: /Người A/ })
    expect(within(row).getByLabelText('Đi trễ')).toBeTruthy()
    expect(within(row).getByLabelText('Thiếu lượt chấm, Sai vị trí')).toBeTruthy()
    expect(within(row).getByLabelText('Nghỉ phép')).toBeTruthy()
  })

  it('shows the most serious mark of a day and keeps the row of one line, with every word in the name of the cell', () => {
    page()
    const cell = within(screen.getByRole('row', { name: /Người A/ })).getByLabelText('Thiếu lượt chấm, Sai vị trí')
    expect(cell.textContent).toBe('Th')
    expect(cell.title).toBe('Thiếu lượt chấm, Sai vị trí')
    // the mark and the corner dot, then a cell with one mark and no dot
    expect(cell.querySelectorAll('[aria-hidden]')).toHaveLength(2)
    expect(within(screen.getByRole('row', { name: /Người A/ })).getByLabelText('Đi trễ').querySelectorAll('[aria-hidden]')).toHaveLength(1)
  })

  it('names a holiday once in the head and marks only who does not have it', () => {
    const people = [
      person('HR-EMP-1', 'Người A', { days: { '1': ['holiday'] } }),
      person('HR-EMP-2', 'Người B', { days: { '1': ['holiday', 'late'] } }),
      person('HR-EMP-3', 'Người C', { days: { '1': ['holiday'], '4': ['holiday'] } }),
      person('HR-EMP-4', 'Người D', { days: { '1': ['early'] } }),
      person('HR-EMP-5', 'Người E', { days: {} }),
      person('HR-EMP-6', 'Người F', { days: {}, from_base: true }),
    ]
    vi.mocked(api.useAttendanceBoard).mockReturnValue(answer(board({ people, queue: [] })))
    page()
    expect(screen.getByRole('columnheader', { name: 'Ngày 1, Thứ sáu, ngày lễ' }).textContent).toBe('1Lễ')
    const first = (name: string) => within(screen.getByRole('row', { name: new RegExp(name) })).getAllByRole('cell')[0]!
    expect(['Người A', 'Người B', 'Người C', 'Người D', 'Người E', 'Người F'].map((name) => first(name).getAttribute('aria-label'))).toEqual([
      null,
      'Đi trễ',
      null,
      'Về sớm, Không có ngày lễ',
      'Không có ngày lễ',
      null,
    ])
    // A holiday of one person's own list is no holiday of the company: it stays a mark in the row.
    expect(screen.getByRole('columnheader', { name: 'Ngày 4, Thứ hai' })).toBeTruthy()
    expect(within(screen.getByRole('row', { name: /Người C/ })).getByLabelText('Ngày lễ')).toBeTruthy()
  })

  it('names today in the head by the day in Vietnam, on a holiday too', () => {
    // 00:30 on 1 January in Vietnam is still 31 December in UTC.
    vi.setSystemTime('2027-01-01T00:30:00+07:00')
    vi.mocked(api.useAttendanceBoard).mockReturnValue(answer(board({ people: [person('HR-EMP-1', 'Người A', { days: { '1': ['holiday'] } })], queue: [] })))
    page()
    expect(screen.getByRole('columnheader', { name: 'Ngày 1, Thứ sáu, ngày lễ, hôm nay' }).getAttribute('aria-current')).toBe('date')
    expect(screen.getByRole('columnheader', { name: 'Ngày 2, Thứ bảy' }).getAttribute('aria-current')).toBeNull()
  })

  it('starts at today or the open day where the month is wider than its box, and stays there once the day is closed', () => {
    vi.setSystemTime('2027-01-20T09:00:00+07:00')
    let resized = () => {}
    vi.stubGlobal('ResizeObserver', class {
      constructor(private seen: () => void) {}
      observe() { (resized = this.seen)() }
      disconnect() {}
    })
    const wide = vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(500)
    const place = vi.spyOn(HTMLTableCellElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      return new DOMRect(160 + 24 * (Number(this.dataset.day) - 1), 0, 24, 40)
    })
    const grid = () => screen.getByRole('table').closest('.overflow-auto')!
    const scrolled = (path?: string) => {
      page(path)
      const { scrollLeft } = grid()
      cleanup()
      return scrollLeft
    }
    // The name ends at 160 and the total starts at 445, so the middle is 302.5; day 20 is at 616.
    expect(scrolled()).toBeCloseTo(616 + 12 - 302.5)
    expect(scrolled(`/?month=${MONTH}&open=HR-EMP-1&day=${MONTH}-31`)).toBeCloseTo(880 + 12 - 302.5)
    expect(scrolled(`/?month=${MONTH}&open=HR-EMP-1&day=${MONTH}-05`)).toBe(0)
    expect(scrolled('/?month=2026-12')).toBe(0)

    for (const path of [`/?month=${MONTH}`, `/?month=${MONTH}&open=HR-EMP-1&day=${MONTH}-05`]) {
      page(path)
      grid().scrollLeft = 40
      if (path.includes('day=')) fireEvent.click(within(screen.getByRole('complementary', { name: 'Người A' })).getByRole('button', { name: 'Đóng' }))
      fireEvent.click(within(screen.getByRole('table')).getByRole('button', { name: 'Người B' }))
      wide.mockReturnValue(485)
      resized()
      expect(grid().scrollLeft).toBe(40)
      wide.mockReturnValue(500)
      cleanup()
    }
    wide.mockRestore()
    place.mockRestore()
  })

  it('writes on a card only the parts that count, an override of 0 too', () => {
    const people = [person('HR-EMP-1', 'Người A'), person('HR-EMP-2', 'Người B', { totals: { ...totals, request_total: 0, manual_extra: 0.5, override_total: 0 } })]
    vi.mocked(api.useAttendanceBoard).mockReturnValue(answer(board({ people })))
    page()
    const cards = within(screen.getByRole('list', { name: 'Công từng người' }))
    expect(cards.getByText('Công chấm 18 · Công đơn 2 · Công lễ 1')).toBeTruthy()
    expect(cards.getByText('Công chấm 18 · Công lễ 1 · HR thêm 0,5 · Ghi đè 0')).toBeTruthy()
  })

  it('opens a person at the day of the cell, and the cells are no tab stops', () => {
    page()
    const row = screen.getByRole('row', { name: /Người A/ })
    expect(within(row).getAllByRole('button')).toHaveLength(1)
    expect(row.querySelectorAll('td [tabindex], td a, td button')).toHaveLength(0)
    fireEvent.click(within(row).getByLabelText('Thiếu lượt chấm, Sai vị trí').firstElementChild!)
    expect(api.usePersonMonth).toHaveBeenLastCalledWith('HR-EMP-1', MONTH)
    const days = within(screen.getByRole('list', { name: 'Công từng ngày' })).getAllByRole('listitem')
    expect(days.filter((item) => item.getAttribute('aria-current') === 'date').map((item) => item.textContent)).toEqual([expect.stringContaining('05/01/2027')])
  })

  it('opens a person without a day from the name', () => {
    page()
    fireEvent.click(within(screen.getByRole('table')).getByRole('button', { name: 'Người B' }))
    expect(api.usePersonMonth).toHaveBeenLastCalledWith('HR-EMP-2', MONTH)
    expect(document.querySelector('li[aria-current=date]')).toBeNull()
  })

  it('opens a person from the queue on the day that needs HR', () => {
    page()
    fireEvent.click(within(screen.getByRole('region', { name: 'Danh sách việc cần xử lý' })).getAllByRole('button', { name: 'Xem' })[0]!)
    expect(api.usePersonMonth).toHaveBeenLastCalledWith('HR-EMP-1', MONTH)
  })
})

describe('the filters', () => {
  const people = [
    person('HR-EMP-1', 'Nguyễn Thị Đào', { department: 'Kho' }),
    person('HR-EMP-2', 'Trần Dũng', { department: 'Thiết kế', days: { '4': ['late'] }, blocked: true }),
    person('HR-EMP-3', 'Lê Nguyên', { department: 'Kho', days: {} }),
  ]
  beforeEach(() => void vi.mocked(api.useAttendanceBoard).mockReturnValue(answer(board({ people, queue: queue.filter((row) => row.kind === 'blocked') }))))
  const names = () => within(screen.getByRole('table')).getAllByRole('rowheader').map((cell) => cell.querySelector('button')!.textContent)
  const cards = () => within(screen.getByRole('list', { name: 'Công từng người' })).getAllByRole('listitem')

  it('finds a name typed without its marks, in the grid and in the cards, and says how many of how many', () => {
    page()
    const search = screen.getByRole('searchbox', { name: 'Tìm theo tên' })
    fireEvent.change(search, { target: { value: 'nguyen' } })
    expect(names()).toEqual(['Nguyễn Thị Đào', 'Lê Nguyên'])
    expect(cards()).toHaveLength(2)
    expect(screen.getByRole('heading', { name: 'Công từng người (2 trong 3)' })).toBeTruthy()
    fireEvent.change(search, { target: { value: 'dao' } })
    expect(names()).toEqual(['Nguyễn Thị Đào'])
  })

  it('keeps every letter typed before the address follows', () => {
    window.history.replaceState(null, '', `/?month=${MONTH}`)
    render(<BrowserRouter><HrAttendanceBoard /></BrowserRouter>)
    const search = screen.getByRole<HTMLInputElement>('searchbox', { name: 'Tìm theo tên' })
    // Both keys in one act, so the second one comes while the address of the first is still pending.
    act(() => {
      typeInto(search, 'd')
      expect(search.value).toBe('d')
      typeInto(search, `${search.value}ũ`)
    })
    expect(search.value).toBe('dũ')
    expect(new URLSearchParams(window.location.search).get('q')).toBe('dũ')
    expect(names()).toEqual(['Trần Dũng'])
  })

  it('keeps a filter chosen beside an open panel when the panel closes', () => {
    page()
    fireEvent.click(within(screen.getByRole('table')).getByRole('button', { name: 'Trần Dũng' }))
    fireEvent.change(screen.getByRole('searchbox', { name: 'Tìm theo tên' }), { target: { value: 'dung' } })
    fireEvent.click(screen.getByRole('button', { name: 'Đóng' }))
    expect(screen.queryByRole('button', { name: 'Đóng' })).toBeNull()
    expect(names()).toEqual(['Trần Dũng'])
    expect(screen.getByRole<HTMLInputElement>('searchbox', { name: 'Tìm theo tên' }).value).toBe('dung')
  })

  it('keeps who is in the queue or has a danger mark, as many as the toggle says', () => {
    page()
    const toggle = screen.getByRole('button', { name: 'Chỉ người cần xem (2)' })
    fireEvent.click(toggle)
    expect(toggle.getAttribute('aria-pressed')).toBe('true')
    expect(names()).toEqual(['Nguyễn Thị Đào', 'Trần Dũng'])
    fireEvent.click(toggle)
    expect(names()).toHaveLength(3)
  })

  it('reads every filter from the address, the one the overview opens among them', () => {
    page(`/?month=${MONTH}&show=blocked`)
    expect(names()).toEqual(['Trần Dũng'])
    expect(screen.getByRole('button', { name: 'Chưa xác thực (1)' }).getAttribute('aria-pressed')).toBe('true')
    cleanup()
    page(`/?month=${MONTH}&department=Kho&q=le`)
    expect(names()).toEqual(['Lê Nguyên'])
    expect((screen.getByLabelText('Phòng ban') as HTMLSelectElement).value).toBe('Kho')
  })

  it('says so when nobody matches, and clears the filters', () => {
    page(`/?month=${MONTH}&q=khong-co`)
    expect(screen.getByText('Không có ai khớp bộ lọc.')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Xoá lọc' }))
    expect(names()).toHaveLength(3)
  })

  it('has no department filter where the reader may not see the departments', () => {
    vi.mocked(api.useAttendanceBoard).mockReturnValue(answer(board()))
    page()
    expect(screen.queryByLabelText('Phòng ban')).toBeNull()
  })
})

describe('the lock', () => {
  it('asks for a reason before it locks, then sends the month and the reason', async () => {
    vi.mocked(api.useAttendanceBoard).mockReturnValue(answer(board({ queue: queue.filter((row) => row.kind !== 'blocked') })))
    page()
    fireEvent.click(screen.getByRole('button', { name: 'Khoá tháng' }))
    const dialog = within(screen.getByRole('dialog'))
    expect(dialog.getByText('Còn 2 việc cần xử lý.')).toBeTruthy()
    fireEvent.click(dialog.getByRole('button', { name: 'Khoá tháng' }))
    expect(run).not.toHaveBeenCalled()
    expect(await dialog.findByText('Cần ghi lý do.')).toBeTruthy()
    fireEvent.change(dialog.getByLabelText('Lý do khoá'), { target: { value: 'Lương kỳ này chốt' } })
    fireEvent.click(dialog.getByRole('button', { name: 'Khoá tháng' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith({ month: MONTH, reason: 'Lương kỳ này chốt' }))
    expect(await screen.findByText('Đã khoá 2 bản ghi công của tháng 01/2027.')).toBeTruthy()
  })

  it('warns of the approved leaves of the month still to post, and still locks', async () => {
    vi.mocked(api.useAttendanceBoard).mockReturnValue(answer(board({ queue: [] })))
    const leave = (name: string, from_date: string, to_date: string) => ({ name, employee_name: 'Người A', request_type: 'Nghỉ phép', from_date, to_date, days: 1 })
    // One ends in the month, one starts in it, one is of the month after.
    vi.mocked(hr.useLeaveToSubmit).mockReturnValue(answer([leave('L1', '2026-12-31', '2027-01-02'), leave('L2', '2027-01-31', '2027-02-01'), leave('L3', '2027-02-02', '2027-02-02')]))
    page()
    fireEvent.click(screen.getByRole('button', { name: 'Khoá tháng' }))
    const dialog = within(screen.getByRole('dialog'))
    expect(dialog.getByText('Còn 2 đơn nghỉ đã duyệt trong tháng chờ ghi sổ.', { exact: false })).toBeTruthy()
    expect(dialog.getByRole('link', { name: 'Mở phép chờ ghi sổ' }).getAttribute('href')).toBe('/hr/requests/to-submit')
    fireEvent.change(dialog.getByLabelText('Lý do khoá'), { target: { value: 'Chốt' } })
    fireEvent.click(dialog.getByRole('button', { name: 'Khoá tháng' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith({ month: MONTH, reason: 'Chốt' }))
  })

  it('says one row for the blank days of a person, and opens their panel', () => {
    vi.mocked(api.useAttendanceBoard).mockReturnValue(answer(board({ queue: [{ kind: 'absent', employee: 'HR-EMP-1', employee_name: 'Người A', date: '2027-01-05', count: 3 }] })))
    page()
    const list = within(screen.getByRole('region', { name: 'Danh sách việc cần xử lý' }))
    expect(list.getByText('3 ngày làm việc chưa có lượt chấm hay đơn đã duyệt, sớm nhất 05/01/2027')).toBeTruthy()
    fireEvent.click(list.getByRole('button', { name: 'Xem' }))
    expect(screen.getByText('3 ngày làm việc chưa có lượt chấm hay đơn đã duyệt')).toBeTruthy()
  })

  it('cannot lock while a person has unverified punches, and says so next to the button', () => {
    page()
    expect((screen.getByRole('button', { name: 'Khoá tháng' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByText('Còn 1 người có lần chấm công chưa xác thực.')).toBeTruthy()
  })

  it('shows a locked month as locked and offers only to open it', () => {
    vi.mocked(api.useAttendanceBoard).mockReturnValue(answer(board({ locked: true, locked_count: 2, queue: [] })))
    page()
    expect(screen.getByText('Đã khoá')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Khoá tháng' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Mở khoá tháng' })).toBeTruthy()
  })

  it('offers to open a month locked in part, with the number still open', () => {
    vi.mocked(api.useAttendanceBoard).mockReturnValue(answer(board({ locked_count: 1, queue: [] })))
    page()
    expect(screen.getByText('Khoá 1/2')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Khoá tháng' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Mở khoá tháng' })).toBeTruthy()
    expect(screen.getByText('Còn 1 bản ghi chưa khoá: mở khoá rồi khoá lại.')).toBeTruthy()
  })

  it('gives a person who may only read no button to lock, unlock or edit', () => {
    vi.mocked(api.useAttendanceBoard).mockReturnValue(answer(board({ can_write: false })))
    page(`/?month=${MONTH}&open=HR-EMP-1`)
    expect(screen.queryByRole('button', { name: /khoá tháng/i })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Sửa công HR' })).toBeNull()
  })
})

describe('the panel of a person', () => {
  it('lists the days with their reasons and the totals on one line each', () => {
    page(`/?month=${MONTH}&open=HR-EMP-1&day=2027-01-05`)
    const side = within(screen.getByRole('complementary', { name: 'Người A' }))
    expect(side.getByText('Công chấm').nextElementSibling?.textContent).toBe('18')
    expect(side.queryByText(/HR thêm|Ghi đè/)).toBeNull()
    expect(side.getByText('Việc cần xử lý (1)')).toBeTruthy()
    const days = within(side.getByRole('list', { name: 'Công từng ngày' }))
    expect(days.getAllByRole('listitem')).toHaveLength(2)
    expect(days.getByText('Cần HR xem: Thiếu lượt chấm')).toBeTruthy()
    expect(days.getAllByRole('listitem')[1]?.getAttribute('aria-current')).toBe('date')
  })

  it('brings the chosen day into view, also in a browser whose scrolling answers with a promise, and closes again', () => {
    const scroll = vi.fn(() => Promise.resolve())
    Object.assign(Element.prototype, { scrollIntoView: scroll })
    try {
      page(`/?month=${MONTH}&open=HR-EMP-1&day=2027-01-05`)
      expect(scroll).toHaveBeenCalledWith({ block: 'nearest' })
      expect(() => cleanup()).not.toThrow()
    } finally {
      Reflect.deleteProperty(Element.prototype, 'scrollIntoView')
    }
  })

  it('says why a request outside the employment dates has no credit', () => {
    const requests = [
      { type: 'Giải trình công', session: 'Sáng', cong: 0, outside_employment: true },
      { type: 'Giải trình công', session: 'Chiều', cong: 0.5, outside_employment: false },
    ]
    vi.mocked(api.usePersonMonth).mockReturnValue(answer(panel({ days: [{ ...panel().days[0]!, requests }] })))
    page(`/?month=${MONTH}&open=HR-EMP-1`)
    expect(screen.getByText('Giải trình công · Sáng · 0 công (trước ngày vào làm hoặc sau ngày nghỉ việc)')).toBeTruthy()
    expect(screen.getByText('Giải trình công · Chiều · 0,5 công')).toBeTruthy()
  })

  it('does not offer to edit a locked person, nor a month of the Base', () => {
    vi.mocked(api.usePersonMonth).mockReturnValue(answer(panel({ locked: true })))
    page(`/?month=${MONTH}&open=HR-EMP-1`)
    expect(screen.queryByRole('button', { name: 'Sửa công HR' })).toBeNull()
    cleanup()
    vi.mocked(api.usePersonMonth).mockReturnValue(answer(panel({ from_base: true, days: [] })))
    page(`/?month=${MONTH}&open=HR-EMP-1`)
    expect(screen.queryByRole('button', { name: 'Sửa công HR' })).toBeNull()
    expect(screen.getByText('Tháng này chỉ có tổng công của Lark, không có từng ngày.')).toBeTruthy()
  })

  it('asks before an unsaved edit is left for another person, not for another day of the same one', () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    page(`/?month=${MONTH}&open=HR-EMP-1`)
    fireEvent.click(screen.getByRole('button', { name: 'Sửa công HR' }))
    fireEvent.change(screen.getByLabelText('Lý do'), { target: { value: 'Quên chấm' } })
    fireEvent.click(screen.getByRole('row', { name: /Người A/ }).querySelectorAll('td')[4]!)
    expect(confirm).not.toHaveBeenCalled()
    fireEvent.click(within(screen.getByRole('table')).getByRole('button', { name: 'Người B' }))
    expect(confirm).toHaveBeenCalledTimes(1)
    expect(screen.getByLabelText<HTMLInputElement>('Lý do').value).toBe('Quên chấm')
    confirm.mockRestore()
  })

  it('needs a reason and numbers inside the standard days to save HR\'s credit', async () => {
    run.mockResolvedValue({ month_total: 21.5 })
    page(`/?month=${MONTH}&open=HR-EMP-1`)
    fireEvent.click(screen.getByRole('button', { name: 'Sửa công HR' }))
    const form = within(screen.getByRole('region', { name: 'Sửa công HR' }))
    fireEvent.change(form.getByLabelText('HR thêm (công)'), { target: { value: '0.5' } })
    fireEvent.click(form.getByRole('button', { name: 'Lưu' }))
    expect(run).not.toHaveBeenCalled()
    expect(await form.findByText('Cần ghi lý do.')).toBeTruthy()
    fireEvent.change(form.getByLabelText('Ghi đè tổng công'), { target: { value: '30' } })
    fireEvent.change(form.getByLabelText('Lý do'), { target: { value: 'Quên chấm cả ngày' } })
    fireEvent.click(form.getByRole('button', { name: 'Lưu' }))
    expect(run).not.toHaveBeenCalled()
    expect(await form.findByText('Từ 0 đến 23,5 công.')).toBeTruthy()
    fireEvent.change(form.getByLabelText('Ghi đè tổng công'), { target: { value: '' } })
    fireEvent.click(form.getByRole('button', { name: 'Lưu' }))
    await waitFor(() =>
      expect(run).toHaveBeenCalledWith({ employee: 'HR-EMP-1', month: MONTH, manual_extra: 0.5, override: 0, override_total: 0, reason: 'Quên chấm cả ngày' }),
    )
  })
})
