// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as ui from '@vet/ui'
import type { Query } from '@vet/ui'
import * as api from '../../lib/attendance-api'
import type { AttendanceBoard, BoardPerson, PersonMonth, QueueRow } from '../../types/attendance'
import { HrAttendanceBoard } from './attendance-board'

vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: vi.fn() }))
vi.mock('../../lib/attendance-api', async (original) => ({
  ...(await original<typeof import('../../lib/attendance-api')>()),
  useAttendanceBoard: vi.fn(),
  usePersonMonth: vi.fn(),
}))

const answer = <T,>(data: T): Query<T> => ({ data, loading: false, error: null, offline: false, reload: () => {} })
const MONTH = '2027-01'

const totals = { punch_total: 18, request_total: 2, holiday_credit: 1, manual_extra: 0, override_total: null, month_total: 21 }
const person = (employee: string, name: string, extra: Partial<BoardPerson> = {}): BoardPerson => ({
  employee,
  employee_name: name,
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

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }))
  run.mockReset().mockResolvedValue(2)
  vi.mocked(ui.useMutation).mockReturnValue({ run, busy: false })
  vi.mocked(api.useAttendanceBoard).mockReturnValue(answer(board()))
  vi.mocked(api.usePersonMonth).mockReturnValue(answer(panel()))
})
afterEach(() => {
  cleanup()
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

  it('opens a person from the queue on the day that needs HR', () => {
    page()
    fireEvent.click(within(screen.getByRole('region', { name: 'Danh sách việc cần xử lý' })).getAllByRole('button', { name: 'Xem' })[0]!)
    expect(api.usePersonMonth).toHaveBeenLastCalledWith('HR-EMP-1', MONTH)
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
    expect(side.getByText('Việc cần xử lý (1)')).toBeTruthy()
    const days = within(side.getByRole('list', { name: 'Công từng ngày' }))
    expect(days.getAllByRole('listitem')).toHaveLength(2)
    expect(days.getByText('Cần HR xem: Thiếu lượt chấm')).toBeTruthy()
    expect(days.getAllByRole('listitem')[1]?.getAttribute('aria-current')).toBe('date')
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
