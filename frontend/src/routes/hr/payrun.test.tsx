// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as ui from '@vet/ui'
import type { Query } from '@vet/ui'
import * as api from '../../lib/hr-api'
import * as payrun from '../../lib/payrun'
import type { BankFileCheck, PayrunMonth } from '../../types/payrun'
import { bankFileCheck, month, payableMonth, row, rules, sheet } from './payrun.fixtures'
import { HrPayroll } from './payroll'
import { HrPayrollRules } from './payroll-rules'
import { HrPayrollSheet } from './payroll-sheet'

vi.mock('../../lib/hr-api', async (original) => ({
  ...(await original<typeof import('../../lib/hr-api')>()),
  usePayrollMonths: vi.fn(),
  useHrOps: vi.fn(() => true),
  useHrPage: vi.fn(() => true),
}))
vi.mock('../../lib/payrun', async (original) => ({
  ...(await original<typeof import('../../lib/payrun')>()),
  usePayrunMonth: vi.fn(),
  usePayrollSheet: vi.fn(),
  useStatutoryRules: vi.fn(),
  useBankFileCheck: vi.fn(),
}))
vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: vi.fn() }))

const answer = <T,>(data: T): Query<T> => ({ data, loading: false, error: null, offline: false, reload: () => {} })
const page = (element: React.ReactNode, path = '/') => render(<MemoryRouter initialEntries={[path]}>{element}</MemoryRouter>)
const run = vi.fn()
const phone = (matches: boolean) =>
  vi.stubGlobal('matchMedia', () => ({ matches, addEventListener: () => {}, removeEventListener: () => {} }))

beforeEach(() => {
  phone(false)
  vi.mocked(api.useHrPage).mockReturnValue(true)
  run.mockReset()
  run.mockResolvedValue({})
  vi.mocked(ui.useMutation).mockReturnValue({ run, busy: false })
  vi.mocked(api.usePayrollMonths).mockReturnValue(
    answer({ rows: [{ name: '2027-01', month: '2027-01', status: 'Confirmed' }], by_status: { Confirmed: 1 } }),
  )
})
afterEach(cleanup)

describe('Kỳ lương', () => {
  it('shows the eight steps with the open one marked, and a blocker with the rows its count is made of', () => {
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month()))
    page(<HrPayroll />)
    expect(vi.mocked(payrun.usePayrunMonth)).toHaveBeenLastCalledWith('2027-01')
    const steps = within(screen.getByRole('list', { name: 'Các bước kỳ lương' })).getAllByRole('listitem')
    expect(steps).toHaveLength(8)
    expect(steps.filter((step) => step.getAttribute('aria-current') === 'step')).toHaveLength(1)
    const blocker = screen.getByText(/Phiếu lương chưa chốt/).closest('details') as HTMLElement
    expect(within(blocker).getByText('2')).toBeTruthy()
    expect(within(blocker).getAllByRole('listitem')).toHaveLength(2)
  })

  it('links the people without a bank account to the pay sheet, still as a warning that stops no step', () => {
    const people = [{ id: 'HR-EMP-1', name: 'Người A' }]
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ warnings: [{ code: 'no_bank_account', count: 1, rows: people }] })))
    page(<HrPayroll />)
    expect(screen.getByText(/Thiếu tài khoản ngân hàng/).parentElement!.textContent).toContain('1')
    expect(screen.getByRole('link', { name: 'Xem trong Bảng lương' }).getAttribute('href')).toBe('/hr/pay-sheet?month=2027-01&flag=no_bank')
    expect(screen.queryByText('Người A')).toBeNull()
    expect((screen.getByRole('button', { name: 'Chốt phiếu lương' }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('links the blocked workdays to the board of the month, and keeps the names for who may not open the board', () => {
    const people = [{ id: 'HR-EMP-1', name: 'Người A' }]
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ warnings: [{ code: 'workday_blocked', count: 1, rows: people }] })))
    page(<HrPayroll />)
    expect(screen.getByRole('link', { name: 'Xem trong Bảng công' }).getAttribute('href')).toBe('/hr/attendance?month=2027-01')
    expect(screen.queryByText(/Người A/)).toBeNull()
    cleanup()
    vi.mocked(api.useHrPage).mockReturnValue(false)
    page(<HrPayroll />)
    expect(screen.queryByRole('link', { name: 'Xem trong Bảng công' })).toBeNull()
    expect(screen.getByText(/Người A/)).toBeTruthy()
  })

  it('names the company that has no holiday list for the month, in words', () => {
    const steps = month().steps.map((step) =>
      step.state === 'current' ? { ...step, blockers: [{ code: 'holiday_list_missing', count: 1, rows: [{ id: 'VET Test', name: 'VET Test' }] }] } : step,
    )
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ steps })))
    page(<HrPayroll />)
    const blocked = within(screen.getByRole('region', { name: 'Việc chặn bước này' }))
    expect(blocked.getByText(/Chưa gán lịch nghỉ lễ cho tháng/)).toBeTruthy()
    expect(blocked.getByText('VET Test')).toBeTruthy()
  })

  it('names who leaves with annual leave left and the days, as a warning that stops no step', () => {
    const rows = [{ id: 'HR-EMP-1', name: 'Nguyen Van Mau', days: 3.5 }]
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ warnings: [{ code: 'leaver_with_leave_left', count: 1, rows }] })))
    page(<HrPayroll />)
    const warning = within(screen.getByText(/Nghỉ việc trong tháng, còn phép năm chưa nghỉ/).closest('details') as HTMLElement)
    expect(warning.getByText('Nguyen Van Mau (HR-EMP-1): còn 3,5 ngày')).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Chốt phiếu lương' }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('offers the steps the server allows, and runs one with the month', async () => {
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month()))
    page(<HrPayroll />)
    fireEvent.click(screen.getByRole('button', { name: 'Chốt phiếu lương' }))
    const question = within(screen.getByRole('dialog', { name: 'Chốt phiếu lương: tháng 01/2027?' }))
    expect(question.getByText('Tháng 01/2027 · 3 phiếu lương')).toBeTruthy()
    expect(run).not.toHaveBeenCalled()
    fireEvent.click(question.getByRole('button', { name: 'Chốt phiếu lương' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith({ month: '2027-01' }))
    expect(screen.queryByRole('button', { name: 'Khoá công' })).toBeNull()
    expect(screen.getByRole('link', { name: 'Bảng lương: 3 phiếu' }).getAttribute('href')).toBe('/hr/pay-sheet?month=2027-01')
  })

  it('says a queued step runs in the background, and shows the failure a background step left', async () => {
    run.mockResolvedValue({ queued: 1 })
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ status: 'Inputs ready', actions: ['draft_slips'], failed: 'A slip could not be made.' })))
    page(<HrPayroll />)
    expect(screen.getByText('A slip could not be made.')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Lập phiếu lương' }))
    await waitFor(() => expect(screen.getByText('Đã chạy: Lập phiếu lương, đang chạy nền')).toBeTruthy())
  })

  it('asks before each step that cannot be taken back, and closing the question runs nothing', () => {
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ actions: ['publish', 'mark_paid', 'close'] })))
    page(<HrPayroll />)
    for (const name of ['Công bố phiếu lương', 'Đánh dấu đã trả lương', 'Đóng tháng']) {
      fireEvent.click(screen.getByRole('button', { name }))
      const question = within(screen.getByRole('dialog', { name: `${name}: tháng 01/2027?` }))
      expect(question.getByRole('button', { name })).toBeTruthy()
      fireEvent.click(question.getAllByRole('button', { name: 'Đóng' })[0]!)
      expect(screen.queryByRole('dialog')).toBeNull()
    }
    expect(run).not.toHaveBeenCalled()
  })

  it('names who was not transferred when a month is marked as paid and sends them, reading again when refused', async () => {
    const reload = vi.fn()
    const data = month({
      actions: ['mark_paid'],
      not_transferred: [{ id: 'HR-EMP-4', name: 'Hoa Thi Mau' }],
      holds_cancelled: [{ id: 'HR-EMP-5', name: 'Mai Van Mau' }],
    })
    vi.mocked(payrun.usePayrunMonth).mockReturnValue({ ...answer(data), reload })
    run.mockRejectedValueOnce({ kind: 'server', status: 417, title: 'Mau', detail: null })
    page(<HrPayroll />)
    fireEvent.click(screen.getByRole('button', { name: 'Đánh dấu đã trả lương' }))
    const question = within(screen.getByRole('dialog', { name: 'Đánh dấu đã trả lương: tháng 01/2027?' }))
    expect(question.getByText(/ghi những người này vào danh sách còn phải trả/)).toBeTruthy()
    expect(question.getByText(/đã huỷ\. Kiểm tra đã chuyển khoản/)).toBeTruthy()
    expect(question.getAllByRole('listitem').map((item) => item.textContent)).toEqual(['Hoa Thi Mau (HR-EMP-4)', 'Mai Van Mau (HR-EMP-5)'])
    fireEvent.click(question.getByRole('button', { name: 'Đánh dấu đã trả lương' }))
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1))
    expect(run).toHaveBeenCalledWith({ month: '2027-01', not_transferred: '["HR-EMP-4"]', cancelled_checked: '["HR-EMP-5"]' })
  })

  it('says that a month is not over before its workdays are locked, and asks nothing once it is', () => {
    expect(payrun.runConsequence('lock_workdays', '2027-01', '2027-01-26')).toMatch(/^Tháng này chưa hết\./)
    expect(payrun.runConsequence('lock_workdays', '2027-02', '2027-01-26')).toMatch(/^Tháng này chưa hết\./)
    expect(payrun.runConsequence('lock_workdays', '2027-01', '2027-02-01')).toBeUndefined()
    expect(payrun.runConsequence('close', '2027-01', '2027-02-01')).toBeTruthy()
    const next = payrun.newMonthOptions()[13]!
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ month: next, actions: ['lock_workdays'] })))
    page(<HrPayroll />)
    fireEvent.click(screen.getByRole('button', { name: 'Khoá công' }))
    const question = within(screen.getByRole('dialog', { name: /^Khoá công: / }))
    expect(question.getByText(/^Tháng này chưa hết\./)).toBeTruthy()
    expect(run).not.toHaveBeenCalled()
  })

  it('chooses a new month from a list in words and sends it as the server writes months', async () => {
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ actions: [] })))
    page(<HrPayroll />)
    const value = payrun.newMonthOptions('2027-01-15')
    expect([value[0], value[12], value[24]]).toEqual(['2026-01', '2027-01', '2028-01'])
    const select = screen.getByLabelText('Tháng mới') as HTMLSelectElement
    const chosen = select.options[13]!
    expect(chosen.textContent).toMatch(/^Tháng \d\d\/\d{4}$/)
    fireEvent.change(select, { target: { value: chosen.value } })
    fireEvent.click(screen.getByRole('button', { name: 'Tạo tháng' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith({ month: chosen.value }))
  })

  it('puts the open step and its buttons before the other steps on a phone', () => {
    phone(true)
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month()))
    page(<HrPayroll />)
    const button = screen.getByRole('button', { name: 'Chốt phiếu lương' })
    const steps = screen.getByRole('list', { name: 'Các bước kỳ lương' })
    expect(button.compareDocumentPosition(steps) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.getByText(/^Bước \d\/8: /)).toBeTruthy()
  })

  it('offers no step to a person who may not run them', () => {
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ actions: [] })))
    page(<HrPayroll />)
    expect(screen.queryByRole('button', { name: 'Chốt phiếu lương' })).toBeNull()
  })

  it('shows the four dates, marks a late one, and saves the edited ones', async () => {
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month()))
    page(<HrPayroll />)
    expect(screen.getByText('Quá hạn, bước Đã xác nhận')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Trả lương'), { target: { value: '2027-02-05' } })
    fireEvent.click(screen.getByRole('button', { name: 'Lưu ngày mốc' }))
    await waitFor(() =>
      expect(run).toHaveBeenCalledWith({
        month: '2027-01',
        workday_notice_on: '2027-01-03',
        payslip_notice_on: '2027-01-25',
        cutoff_on: '2027-01-28',
        pay_on: '2027-02-05',
      }),
    )
  })

  it('shows the dates as text to a person who may not edit them', () => {
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ actions: [], can_run: false })))
    page(<HrPayroll />)
    expect(screen.queryByLabelText('Trả lương')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Lưu ngày mốc' })).toBeNull()
    expect(screen.queryByRole('form', { name: 'Tạo tháng lương' })).toBeNull()
  })
})

describe('Tệp chuyển khoản lương', () => {
  const fileUrl = (...leftOut: string[]) =>
    `/api/method/vet_hrm.payroll.run.download_bank_file?month=2027-01&left_out=${encodeURIComponent(JSON.stringify(leftOut))}`
  const mau = { id: 'HR-EMP-1', name: 'Nguyen Van Mau' }
  const thi = { id: 'HR-EMP-2', name: 'Tran Thi Mau' }
  const le = { id: 'HR-EMP-3', name: 'Le Van Mau' }
  const hoa = { id: 'HR-EMP-4', name: 'Hoa Thi Mau' }
  const mai = { id: 'HR-EMP-5', name: 'Mai Van Mau' }
  const panel = () => within(screen.getByRole('region', { name: 'Tệp chuyển khoản lương' }))
  const names = (reason: string) =>
    within(panel().getByText(`${reason}:`).closest('details') as HTMLElement)
      .getAllByRole('listitem')
      .map((item) => item.textContent)
  const refetch = vi.fn(() => Promise.resolve(null))
  const open = (check: Partial<BankFileCheck> = {}, over: Partial<PayrunMonth> = {}) => {
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(payableMonth(over)))
    vi.mocked(payrun.useBankFileCheck).mockReturnValue({ ...answer(bankFileCheck(check)), refetch })
    page(<HrPayroll />)
  }
  const download = () => panel().getByRole('button', { name: 'Tải tệp chuyển khoản' }) as HTMLButtonElement
  const file = () => new Response('xlsx', { headers: { 'Content-Disposition': 'attachment; filename=bank-transfer-2027-01.xlsx' } })
  const refusal = (message: string) =>
    new Response(JSON.stringify({ exc_type: 'VetHrmError', _server_messages: JSON.stringify([JSON.stringify({ message })]) }), { status: 417 })
  const fetched = vi.fn<typeof fetch>()
  let saved: string[][]
  beforeEach(() => {
    vi.mocked(payrun.useBankFileCheck).mockReset()
    refetch.mockClear()
    fetched.mockReset()
    fetched.mockImplementation(() => Promise.resolve(file()))
    vi.stubGlobal('fetch', fetched)
    // jsdom has no object URLs and follows no link.
    URL.createObjectURL = vi.fn(() => 'blob:mau')
    URL.revokeObjectURL = vi.fn()
    saved = []
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      saved.push([this.href, this.download])
    })
  })
  afterEach(() => vi.restoreAllMocks())

  it('says who is in the file and how much beside the month before, then saves one file under the name of the server', async () => {
    open()
    expect(
      panel().getByText(
        'Tệp có 42/42 người có phiếu lương, tổng 512.000.000 ₫. Tháng trước 498.000.000 ₫ (tính theo hồ sơ hôm nay), tăng 14.000.000 ₫.',
      ),
    ).toBeTruthy()
    expect(panel().getByText('Không có điểm nào cần xem lại.')).toBeTruthy()
    expect(panel().queryByRole('region')).toBeNull()
    fireEvent.click(download())
    expect(download().disabled).toBe(true)
    fireEvent.click(download())
    await waitFor(() => expect(download().disabled).toBe(false))
    expect(fetched.mock.calls).toEqual([[fileUrl(), { credentials: 'same-origin' }]])
    expect(saved).toEqual([['blob:mau', 'bank-transfer-2027-01.xlsx']])
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:mau')
    expect(refetch).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['the server refuses the file', () => Promise.resolve(refusal('Nhân viên HR-EMP-3 không có trong tệp.')), 'Nhân viên HR-EMP-3 không có trong tệp.'],
    ['the server cannot be reached', () => Promise.reject(new TypeError('Failed to fetch')), 'Không có kết nối tới máy chủ'],
  ])('says why there is no file when %s, and reads the check again', async (_when, answered, said) => {
    fetched.mockImplementationOnce(answered)
    open()
    fireEvent.click(download())
    expect((await panel().findByRole('alert')).textContent).toContain(said)
    await waitFor(() => expect(download().disabled).toBe(false))
    expect(saved).toEqual([])
    expect(refetch).toHaveBeenCalledTimes(1)
    fireEvent.click(download())
    await waitFor(() => expect(saved).toHaveLength(1))
    expect(panel().queryByRole('alert')).toBeNull()
  })

  it.each([
    [{ people: 40, with_slip: 42 }, 'Tệp có 40/42 người có phiếu lương, tổng 512.000.000 ₫.'],
    [{ previous_total: 512000000, change: 0 }, 'Tháng trước 512.000.000 ₫ (tính theo hồ sơ hôm nay), không đổi.'],
    [{ previous_total: 520000000, change: -8000000 }, 'Tháng trước 520.000.000 ₫ (tính theo hồ sơ hôm nay), giảm 8.000.000 ₫.'],
    [{ previous_total: null, change: null }, 'Không có số tháng trước để so.'],
  ])('compares the total with the month before: %o', (check, said) => {
    open(check)
    expect(panel().getByText(said, { exact: false })).toBeTruthy()
  })

  it('lists what only deserves a look with the names, each shared account apart, and still gives the file', () => {
    const logged = vi.spyOn(console, 'error')
    open({
      change_percent: 12,
      warnings: [
        { code: 'shared_account', count: 2, rows: [mau, thi] },
        { code: 'shared_account', count: 2, rows: [le, hoa] },
        { code: 'net_changed', count: 1, rows: [le] },
      ],
    })
    const look = within(panel().getByRole('region', { name: 'Nên xem lại' }))
    const shared = look.getAllByText('Dùng chung một số tài khoản:').map((text) => text.closest('details')!.textContent)
    expect(shared).toHaveLength(2)
    expect(shared[0]).toMatch(/HR-EMP-1.*HR-EMP-2/)
    expect(shared[1]).toMatch(/HR-EMP-3.*HR-EMP-4/)
    expect(look.getAllByRole('group')).toHaveLength(3)
    expect(names('Thực lĩnh đổi từ 12% trở lên so với tháng trước')).toEqual(['Le Van Mau (HR-EMP-3)'])
    expect(logged).not.toHaveBeenCalled() // two entries of one key
    expect(download().disabled).toBe(false)
    expect(panel().queryByText('Không có điểm nào cần xem lại.')).toBeNull()
    expect(panel().queryByRole('region', { name: 'Không có trong tệp' })).toBeNull()
  })

  it('leaves people out only after a question that names them, and counts them once on the page', async () => {
    open(
      {
        blockers: [
          { code: 'no_bank', count: 2, rows: [mau, thi] },
          { code: 'no_net_pay', count: 1, rows: [le] },
        ],
        warnings: [
          { code: 'no_slip', count: 2, rows: [mai, hoa] },
          { code: 'withheld', count: 1, rows: [hoa] },
        ],
      },
      {
        warnings: [
          { code: 'no_bank_account', count: 2, rows: [mau, thi] },
          { code: 'no_net_pay', count: 1, rows: [le] },
          { code: 'withheld', count: 1, rows: [hoa] },
        ],
      },
    )
    expect(within(panel().getByRole('region', { name: 'Không có trong tệp' })).getAllByRole('group')).toHaveLength(4)
    expect(panel().queryByRole('region', { name: 'Nên xem lại' })).toBeNull()
    expect(names('Thiếu tài khoản ngân hàng')).toEqual(['Nguyen Van Mau (HR-EMP-1)', 'Tran Thi Mau (HR-EMP-2)'])
    expect(names('Đang giữ lương')).toEqual(['Hoa Thi Mau (HR-EMP-4)'])
    expect(screen.getAllByText(/Thiếu tài khoản ngân hàng|Thực lĩnh bằng 0|Đang giữ lương/)).toHaveLength(3)
    expect(panel().queryByRole('button', { name: 'Tải tệp chuyển khoản' })).toBeNull()

    const ask = () => {
      fireEvent.click(panel().getByRole('button', { name: 'Tải tệp, bỏ qua 5 người' }))
      return within(screen.getByRole('dialog', { name: 'Tải tệp, bỏ qua 5 người: tháng 01/2027?' }))
    }
    fireEvent.click(ask().getAllByRole('button', { name: 'Đóng' })[0]!)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(fetched).not.toHaveBeenCalled()

    const question = ask()
    expect(question.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Nguyen Van Mau (HR-EMP-1)',
      'Tran Thi Mau (HR-EMP-2)',
      'Le Van Mau (HR-EMP-3)',
      'Mai Van Mau (HR-EMP-5)',
      'Hoa Thi Mau (HR-EMP-4)',
      'Hoa Thi Mau (HR-EMP-4)',
    ])
    fireEvent.click(question.getByRole('button', { name: 'Tải tệp, bỏ qua 5 người' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    await waitFor(() => expect(saved).toHaveLength(1))
    expect(fetched.mock.calls.map(([url]) => url)).toEqual([fileUrl('HR-EMP-1', 'HR-EMP-2', 'HR-EMP-3', 'HR-EMP-5', 'HR-EMP-4')])
    await waitFor(() => expect(refetch).toHaveBeenCalledTimes(1))
  })

  it('names who is held back or away the whole month without a question when nobody is to fix, and tells the server who was named', async () => {
    open({
      warnings: [
        { code: 'on_leave', count: 1, rows: [le] },
        { code: 'withheld', count: 1, rows: [hoa] },
      ],
    })
    expect(names('Nghỉ trọn tháng theo đơn đã duyệt, không có lương để chuyển')).toEqual(['Le Van Mau (HR-EMP-3)'])
    expect(names('Đang giữ lương')).toEqual(['Hoa Thi Mau (HR-EMP-4)'])
    expect(within(panel().getByRole('region', { name: 'Không có trong tệp' })).getAllByRole('group')).toHaveLength(2)
    expect(panel().queryByRole('region', { name: 'Nên xem lại' })).toBeNull()
    fireEvent.click(download())
    await waitFor(() => expect(saved).toHaveLength(1))
    expect(fetched.mock.calls.map(([url]) => url)).toEqual([fileUrl('HR-EMP-3', 'HR-EMP-4')])
  })

  it('names people whose withheld pay had a file of its own as left out of the file of the month', async () => {
    open({ warnings: [{ code: 'released', count: 1, rows: [hoa] }] })
    expect(names('Lương đang giữ đã chuyển bằng tệp riêng')).toEqual(['Hoa Thi Mau (HR-EMP-4)'])
    fireEvent.click(download())
    await waitFor(() => expect(saved).toHaveLength(1))
    expect(fetched.mock.calls.map(([url]) => url)).toEqual([fileUrl('HR-EMP-4')])
  })

  const held = () => within(screen.getByRole('region', { name: 'Lương đang giữ' }))
  const heldMonth: Partial<PayrunMonth> = {
    status: 'Paid',
    actions: ['close'],
    withheld: [le, hoa],
    can_download_withheld_file: true,
    warnings: [{ code: 'withheld', count: 2, rows: [le, hoa] }],
  }

  it('downloads the file of the chosen withheld people, then marks them after a question with the day', async () => {
    vi.stubGlobal('csrf_token', 'token-mau')
    open({}, heldMonth)
    expect(held().getByText('Còn 2 người chưa nhận lương của tháng 01/2027.')).toBeTruthy()
    // Counted once on a page whose file panel is not ready.
    cleanup()
    open({}, { ...heldMonth, can_download_bank_file: false })
    expect(screen.queryByText(/Đang giữ lương, không có trong tệp/)).toBeNull()
    const file = held().getByRole('button', { name: 'Tải tệp lương đang giữ' }) as HTMLButtonElement
    const mark = held().getByRole('button', { name: 'Đánh dấu đã chuyển' }) as HTMLButtonElement
    expect([file.disabled, mark.disabled]).toEqual([true, true])
    expect(held().getByText('Chưa chọn ai. Tích vào tên để dùng nút bên dưới.')).toBeTruthy()
    fireEvent.click(held().getByRole('checkbox', { name: /Hoa Thi Mau/ }))
    expect(held().queryByText(/^Chưa chọn ai/)).toBeNull()
    fireEvent.click(file)
    await waitFor(() => expect(saved).toHaveLength(1))
    // A POST with the token of the page: whose pay was held is in no URL.
    const [url, sent] = fetched.mock.calls[0]!
    expect(url).toBe('/api/method/vet_hrm.payroll.run.download_withheld_bank_file')
    expect([sent!.method, sent!.headers]).toEqual(['POST', { 'X-Frappe-CSRF-Token': 'token-mau' }])
    expect(Object.fromEntries(sent!.body as URLSearchParams)).toEqual({ month: '2027-01', employees: '["HR-EMP-4"]' })
    fireEvent.click(mark)
    const question = within(screen.getByRole('dialog', { name: 'Đánh dấu đã chuyển: tháng 01/2027?' }))
    expect(question.getAllByRole('listitem').map((item) => item.textContent)).toEqual(['Hoa Thi Mau (HR-EMP-4)'])
    expect(run).not.toHaveBeenCalled()
    fireEvent.change(question.getByLabelText('Ngày chuyển khoản'), { target: { value: '2027-02-05' } })
    fireEvent.click(question.getByRole('button', { name: 'Đánh dấu đã chuyển' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith({ month: '2027-01', employees: '["HR-EMP-4"]', paid_on: '2027-02-05' }))
    expect(held().getByText('Đã đánh dấu đã chuyển lương đang giữ cho 1 người')).toBeTruthy()
  })

  it('names a withheld person once on a paid month, and still sends them as left out of the file of the month', async () => {
    open({ warnings: [{ code: 'withheld', count: 2, rows: [le, hoa] }] }, heldMonth)
    expect(screen.getAllByText(/Hoa Thi Mau/)).toHaveLength(1)
    expect(panel().queryByText('Đang giữ lương:')).toBeNull()
    fireEvent.click(download())
    await waitFor(() => expect(saved).toHaveLength(1))
    expect(fetched.mock.calls.map(([url]) => url)).toEqual([fileUrl('HR-EMP-3', 'HR-EMP-4')])
  })

  it('offers the file but not the mark to who only pays, and nothing while nobody is withheld', () => {
    open({}, { ...heldMonth, can_run: false, actions: [] })
    expect(held().getByRole('button', { name: 'Tải tệp lương đang giữ' })).toBeTruthy()
    expect(held().queryByRole('button', { name: 'Đánh dấu đã chuyển' })).toBeNull()
    cleanup()
    open({}, { ...heldMonth, withheld: [], warnings: [] })
    expect(screen.queryByRole('region', { name: 'Lương đang giữ' })).toBeNull()
  })

  it('offers no file while nobody can be paid', () => {
    open({ people: 0, total: 0, change: -498000000, blockers: [{ code: 'no_bank', count: 1, rows: [mau] }] })
    expect(panel().getByText('Chưa có ai để chuyển khoản nên chưa có tệp.')).toBeTruthy()
    expect(panel().getAllByRole('button').map((button) => button.textContent)).toEqual(['Kiểm tra lại'])
    expect(panel().queryByRole('link')).toBeNull()
  })

  it('reads the check again when asked, busy until the answer, and says when', async () => {
    let arrive = () => {}
    refetch.mockImplementationOnce(() => new Promise<null>((resolve) => (arrive = () => resolve(null))))
    open()
    const again = panel().getByRole('button', { name: 'Kiểm tra lại' }) as HTMLButtonElement
    fireEvent.click(again)
    expect(refetch).toHaveBeenCalledTimes(1)
    expect(again.disabled).toBe(true)
    expect(panel().getByRole('status').textContent).toBe('')
    arrive()
    await waitFor(() => expect(again.disabled).toBe(false))
    expect(panel().getByRole('status').textContent).toMatch(/^Kiểm tra lúc \d\d:\d\d$/)
  })

  it('says what the account lacks when the server refuses the check, and offers no file', () => {
    const error = { kind: 'permission' as const, status: 403, title: 'Bạn không có quyền thực hiện việc này', detail: null }
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(payableMonth()))
    vi.mocked(payrun.useBankFileCheck).mockReturnValue({ ...answer<BankFileCheck>(bankFileCheck()), data: null, error })
    page(<HrPayroll />)
    expect(panel().getByText(/còn thiếu quyền: đọc tài khoản ngân hàng/)).toBeTruthy()
    expect(panel().queryByRole('button', { name: /Tải tệp/ })).toBeNull()
  })

  it('has no file and asks for no check until the slips are submitted', () => {
    const people = [{ code: 'no_bank_account', count: 1, rows: [mau] }]
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ can_download_bank_file: true, warnings: people })))
    page(<HrPayroll />)
    expect(panel().getByText('Chưa có tệp. Tệp có sau bước “Chốt phiếu lương”.')).toBeTruthy()
    expect(screen.getByText(/Thiếu tài khoản ngân hàng/)).toBeTruthy()
    expect(payrun.useBankFileCheck).not.toHaveBeenCalled()
  })

  it('shows nothing to a person who may not have the file, and asks the server nothing for them', () => {
    open({}, { can_download_bank_file: false, can_run: false, actions: [] })
    expect(screen.getByRole('list', { name: 'Các bước kỳ lương' })).toBeTruthy()
    expect(screen.queryByRole('region', { name: 'Tệp chuyển khoản lương' })).toBeNull()
    expect(payrun.useBankFileCheck).not.toHaveBeenCalled()
  })
})

describe('Bảng lương', () => {
  it('lists the slips with the sums of their groups, the totals and the flags', () => {
    vi.mocked(payrun.usePayrollSheet).mockReturnValue(answer(sheet([row({ flags: ['no_bank'] }), row({ slip: 'SAL-2', employee: 'HR-EMP-2', employee_name: 'Tran Thi Mau' })])))
    page(<HrPayrollSheet />)
    const table = screen.getByRole('table', { name: 'Bảng lương' })
    expect(within(table).getByText('Nguyen Van Mau')).toBeTruthy()
    expect(within(table).getByText('Thiếu tài khoản ngân hàng')).toBeTruthy()
    expect(within(table).getByText('Cộng: 2 phiếu')).toBeTruthy()
  })

  it('adds up only the slips it lists when a flag filters the table', () => {
    vi.mocked(payrun.usePayrollSheet).mockReturnValue(answer(sheet([row({ flags: ['no_bank'] }), row({ slip: 'SAL-2', employee: 'HR-EMP-2', employee_name: 'Tran Thi Mau' })])))
    page(<HrPayrollSheet />)
    fireEvent.click(screen.getByRole('button', { name: /Thiếu tài khoản ngân hàng/ }))
    expect(within(screen.getByRole('table', { name: 'Bảng lương' })).getByText('Cộng: 1 phiếu')).toBeTruthy()
  })

  it('shows the lines of a slip under their groups when its name is opened', () => {
    vi.mocked(payrun.usePayrollSheet).mockReturnValue(answer(sheet([row()])))
    page(<HrPayrollSheet />)
    fireEvent.click(screen.getByRole('button', { name: 'Nguyen Van Mau' }))
    expect(screen.getByRole('region', { name: 'Bảo hiểm' })).toBeTruthy()
    expect(screen.getByText('Công ty đóng (không cộng vào tổng)')).toBeTruthy()
  })

  it('filters to the slips of a flag, and a chip count is the rows it opens', () => {
    const rows = [row({ flags: ['no_bank'] }), row({ slip: 'SAL-2', employee: 'HR-EMP-2', employee_name: 'Tran Thi Mau', flags: ['no_bank'] }), row({ slip: 'SAL-3', employee: 'HR-EMP-3', employee_name: 'Le Van Mau' })]
    vi.mocked(payrun.usePayrollSheet).mockReturnValue(answer(sheet(rows)))
    page(<HrPayrollSheet />)
    const chip = screen.getByRole('button', { name: /Thiếu tài khoản ngân hàng/ })
    expect(chip.textContent).toContain('2')
    fireEvent.click(chip)
    const table = screen.getByRole('table', { name: 'Bảng lương' })
    expect(within(table).queryByText('Le Van Mau')).toBeNull()
    expect(within(table).getByText('Tran Thi Mau')).toBeTruthy()
  })

  const compared = () => [
    row({ net: 11200000, previous_net: 10000000, net_change: 1200000, flags: ['net_changed'] }),
    row({ slip: 'SAL-2', employee: 'HR-EMP-2', employee_name: 'Tran Thi Mau', previous_net: 800, net_change: -100 }),
    row({ slip: 'SAL-3', employee: 'HR-EMP-3', employee_name: 'Le Van Mau', previous_net: 700, net_change: 0 }),
    row({ slip: 'SAL-4', employee: 'HR-EMP-4', employee_name: 'Pham Thi Mau' }),
  ]

  it.each([false, true])('says how each net pay moved, and the amount of the month before beside its lines (phone: %s)', (small) => {
    phone(small)
    vi.mocked(payrun.usePayrollSheet).mockReturnValue(answer(sheet(compared())))
    page(<HrPayrollSheet />)
    expect(screen.getByText('Tăng 1.200.000 ₫')).toBeTruthy()
    expect(screen.getByText('Giảm 100 ₫')).toBeTruthy()
    expect(screen.getByText('Không đổi')).toBeTruthy()
    expect(screen.getAllByText(/^(Tăng \d|Giảm|Không đổi)/)).toHaveLength(3)
    if (!small) fireEvent.click(screen.getByRole('button', { name: 'Nguyen Van Mau' }))
    expect(screen.getByText('Thực lĩnh tháng trước: 10.000.000 ₫')).toBeTruthy()
  })

  it('filters to the slips whose net pay moved a lot', () => {
    vi.mocked(payrun.usePayrollSheet).mockReturnValue(answer(sheet(compared())))
    page(<HrPayrollSheet />)
    fireEvent.click(screen.getByRole('button', { name: /Thực lĩnh đổi nhiều/ }))
    const table = screen.getByRole('table', { name: 'Bảng lương' })
    expect(within(table).getByText('Cộng: 1 phiếu')).toBeTruthy()
    expect(within(table).getByText('Nguyen Van Mau')).toBeTruthy()
  })

  it('lists who had a slip the month before and has none now, each a link to the profile for who may open it', () => {
    const missing = [{ id: 'HR-EMP-9', name: 'Hoang Van Mau' }]
    vi.mocked(payrun.usePayrollSheet).mockReturnValue(answer({ ...sheet([row()]), missing }))
    page(<HrPayrollSheet />)
    const list = within(screen.getByRole('region', { name: 'Có phiếu tháng trước, tháng này chưa có' }))
    expect(list.getAllByRole('listitem')).toHaveLength(1)
    expect(list.getByRole('link', { name: 'Hoang Van Mau (HR-EMP-9)' }).getAttribute('href')).toBe(api.deskForm('employee', 'HR-EMP-9'))
    cleanup()
    vi.mocked(api.useHrPage).mockReturnValue(false)
    page(<HrPayrollSheet />)
    expect(screen.queryByRole('link', { name: /Hoang Van Mau/ })).toBeNull()
    expect(screen.getByText('Hoang Van Mau (HR-EMP-9)')).toBeTruthy()
    cleanup()
    vi.mocked(payrun.usePayrollSheet).mockReturnValue(answer(sheet([row()])))
    page(<HrPayrollSheet />)
    expect(screen.queryByRole('region', { name: 'Có phiếu tháng trước, tháng này chưa có' })).toBeNull()
  })
})

describe('an empty pay sheet', () => {
  it('says when slips appear and links to the pay period', () => {
    vi.mocked(payrun.usePayrollSheet).mockReturnValue(answer(sheet([])))
    page(<HrPayrollSheet />)
    expect(screen.getByText(/Chưa có phiếu lương của tháng 01\/2027\. Phiếu có sau bước “Lập phiếu lương”/)).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Mở kỳ lương' }).getAttribute('href')).toBe('/hr/payroll?month=2027-01')
  })
})

describe('Bảng lương on a phone', () => {
  it('shows a card per slip with its net pay, and the total line', () => {
    phone(true)
    vi.mocked(payrun.usePayrollSheet).mockReturnValue(answer(sheet([row(), row({ slip: 'SAL-2', employee: 'HR-EMP-2', employee_name: 'Tran Thi Mau' })])))
    page(<HrPayrollSheet />)
    expect(screen.queryByRole('table')).toBeNull()
    expect(within(screen.getByRole('region', { name: 'Bảng lương' })).getAllByRole('listitem')).toHaveLength(2)
    expect(screen.getByText(/Cộng: 2 phiếu/)).toBeTruthy()
  })
})

describe('Thuế và bảo hiểm luật định', () => {
  it('shows each area with its dates and legal source', () => {
    vi.mocked(payrun.useStatutoryRules).mockReturnValue(answer(rules))
    page(<HrPayrollRules />)
    expect(within(screen.getByRole('table', { name: 'Thuế thu nhập cá nhân' })).getByText('Law A')).toBeTruthy()
    expect(within(screen.getByRole('table', { name: 'Bảo hiểm' })).getByText('Law B')).toBeTruthy()
    expect(within(screen.getByRole('table', { name: 'Làm thêm giờ' })).getByText('Law C')).toBeTruthy()
    expect(screen.queryByRole('table', { name: 'Giai đoạn chạy lương' })).toBeNull()
  })

  it('lists the rows on a phone, each with its value, dates and legal source', () => {
    phone(true)
    vi.mocked(payrun.useStatutoryRules).mockReturnValue(answer(rules))
    page(<HrPayrollRules />)
    expect(screen.queryByRole('table')).toBeNull()
    const row = within(screen.getByRole('list', { name: 'Thuế thu nhập cá nhân' })).getByRole('listitem')
    for (const text of ['5%', /10\.000\.000/, /01\/07\/2026 – nay/, /Law A/]) expect(within(row).getByText(text)).toBeTruthy()
  })

  it('says the codes of the server in words', () => {
    const base = { region: null, from: null, through: null, source: 'Law' }
    vi.mocked(payrun.useStatutoryRules).mockReturnValue(
      answer([
        { ...base, area: 'pit' as const, code: 'exempt_overtime', value: 'TC', unit: 'text' as const },
        { ...base, area: 'insurance' as const, code: 'KPCD_DN', value: 0.02, unit: 'rate' as const, side: 'employer' as const },
        { ...base, area: 'overtime' as const, code: 'coefficient_CN', value: 2, unit: 'multiple' as const },
      ]),
    )
    page(<HrPayrollRules />)
    for (const text of ['Tăng ca, làm đêm trong giới hạn luật', 'Kinh phí công đoàn (công ty)', 'Hệ số làm thêm: Chủ nhật']) expect(screen.getByText(text)).toBeTruthy()
  })

  it('shows an unknown amount as unverified, not as zero', () => {
    vi.mocked(payrun.useStatutoryRules).mockReturnValue(answer([{ area: 'pit' as const, code: 'lunch_exempt', value: null, unit: 'vnd' as const, region: null, from: '2026-01-01', through: '2026-06-30', source: 'Law A' }]))
    page(<HrPayrollRules />)
    expect(screen.getByText('Chưa xác minh')).toBeTruthy()
  })
})
