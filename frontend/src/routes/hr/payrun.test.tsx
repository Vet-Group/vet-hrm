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
  vi.mocked(payrun.useBankFileCheck).mockReturnValue(answer(bankFileCheck()))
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

  it('asks whether the bank file was sent when a month is marked as paid, and names who stays to be paid and why', async () => {
    const reload = vi.fn()
    const data = month({
      actions: ['mark_paid'],
      file: { id: 'mau-1', on: '2027-02-01 09:00:00.000000', by: 'mau@example.test', employees: ['HR-EMP-1', 'HR-EMP-2'], changed: ['HR-EMP-2'] },
      unpaid: [
        { id: 'HR-EMP-1', name: 'Nguyen Van Mau', reason: '' },
        { id: 'HR-EMP-2', name: 'Tran Thi Mau', reason: '' },
        { id: 'HR-EMP-4', name: 'Hoa Thi Mau', reason: 'withheld' },
        { id: 'HR-EMP-5', name: 'Mai Van Mau', reason: 'no_bank' },
      ],
    })
    vi.mocked(payrun.usePayrunMonth).mockReturnValue({ ...answer(data), reload })
    run.mockRejectedValueOnce({ kind: 'server', status: 417, title: 'Mau', detail: null })
    page(<HrPayroll />)
    fireEvent.click(screen.getByRole('button', { name: 'Đánh dấu đã trả lương' }))
    const question = within(screen.getByRole('dialog', { name: 'Đánh dấu đã trả lương: tháng 01/2027?' }))
    const mark = () => question.getByRole('button', { name: 'Đánh dấu đã trả lương' }) as HTMLButtonElement
    const listed = () => question.getAllByRole('listitem').map((item) => item.textContent)
    expect(mark().disabled).toBe(true)
    expect(question.getByText(/Phiếu lương đã đổi sau khi tải tệp/)).toBeTruthy()
    fireEvent.click(question.getByRole('radio', { name: 'Đã gửi tệp này cho ngân hàng' }))
    expect(question.getByText('Còn phải trả sau khi đánh dấu: 2 người.')).toBeTruthy()
    expect(listed()).toEqual(['Tran Thi Mau (HR-EMP-2)', 'Hoa Thi Mau (HR-EMP-4)', 'Mai Van Mau (HR-EMP-5)'])
    expect(question.getByText('Chưa có tài khoản ngân hàng')).toBeTruthy()
    fireEvent.click(question.getByRole('radio', { name: 'Chưa gửi, không ghi ai đã được trả' }))
    expect(question.getByText('Còn phải trả sau khi đánh dấu: 4 người.')).toBeTruthy()
    fireEvent.click(mark())
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1))
    expect(run).toHaveBeenCalledWith({ month: '2027-01', file: 'mau-1', sent: 0 })
  })

  it('marks a month with no bank file as paid and says that nobody is recorded', async () => {
    const data = month({ actions: ['mark_paid'], unpaid: [{ id: 'HR-EMP-1', name: 'Nguyen Van Mau', reason: '' }] })
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(data))
    page(<HrPayroll />)
    fireEvent.click(screen.getByRole('button', { name: 'Đánh dấu đã trả lương' }))
    const question = within(screen.getByRole('dialog', { name: 'Đánh dấu đã trả lương: tháng 01/2027?' }))
    expect(question.getByText('Chưa tải tệp chuyển khoản nào nên chưa ghi ai đã được trả.')).toBeTruthy()
    expect(question.queryByRole('radio')).toBeNull()
    fireEvent.click(question.getByRole('button', { name: 'Đánh dấu đã trả lương' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith({ month: '2027-01' }))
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

  it('asks before the lock while leave is not submitted or requests still wait, also once the month is over', () => {
    const warnings = [{ code: 'requests_waiting', count: 1, rows: [{ id: 'HR-EMP-00001', name: 'Nhân viên A' }] }]
    expect(payrun.runConsequence('lock_workdays', '2027-01', '2027-02-01', warnings)).toMatch(/^Còn đơn chờ duyệt/)
    expect(payrun.runConsequence('lock_workdays', '2027-01', '2027-02-01', [{ ...warnings[0]!, code: 'leave_not_submitted' }])).toBeTruthy()
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ month: '2020-01', status: 'Draft', actions: ['lock_workdays'], warnings })))
    page(<HrPayroll />)
    expect(screen.getByText(/Đơn của tháng còn chờ duyệt/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Khoá công' }))
    expect(within(screen.getByRole('dialog', { name: /^Khoá công: / })).getByText(/^Còn đơn chờ duyệt/)).toBeTruthy()
    expect(run).not.toHaveBeenCalled()
  })

  it.each([
    ['Published', true],
    ['Confirmed', true],
    ['Slips drafted', false],
  ])('going back to the inputs from %s says whether published slips and confirmations are removed: %s', (status, removed) => {
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ status, actions: ['back_to_inputs'] })))
    page(<HrPayroll />)
    fireEvent.click(screen.getByRole('button', { name: 'Quay lại đầu vào' }))
    const question = within(screen.getByRole('dialog', { name: /^Quay lại đầu vào: / }))
    expect(question.queryByText(/các xác nhận của nhân viên bị xoá/) !== null).toBe(removed)
  })

  it('says in words what was decided too late, what no longer matches and what was paid before its slip', () => {
    const rows = [{ id: 'HR-EMP-00001', name: 'Nhân viên A' }]
    const codes = [
      'workday_changed',
      'leave_not_submitted',
      'requests_waiting',
      'overtime_after_inputs',
      'design_overtime_after_inputs',
      'sunday_trip_after_inputs',
      'advance_after_inputs',
      'slip_after_transfer',
      'type_against_salary_row',
      'type_changed_after_month',
    ]
    expect(codes.filter((code) => !payrun.PROBLEM_LABEL[code])).toEqual([])
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ warnings: [{ code: 'slip_after_transfer', count: 1, rows }] })))
    page(<HrPayroll />)
    expect(screen.getByText(/Phiếu lương lập sau lần chuyển khoản đã ghi/)).toBeTruthy()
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
    expect((await screen.findByText(`Đã tạo ${api.monthInText(chosen.value)}`)).closest('[role=status]')).toBeTruthy()
  })

  it('names the open step on a phone, its buttons right under it and the other steps folded', () => {
    phone(true)
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month()))
    page(<HrPayroll />)
    const button = screen.getByRole('button', { name: 'Chốt phiếu lương' })
    const open = screen.getByText(/^Bước \d\/8: /).closest('details') as HTMLDetailsElement
    expect(open.open).toBe(false)
    expect(within(open).getAllByRole('listitem', { hidden: true })).toHaveLength(8)
    expect(button.compareDocumentPosition(open) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy()
    expect(button.compareDocumentPosition(screen.getByText('Ngày mốc')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it.each([
    ['Kỳ lương', <HrPayroll key="run" />],
    ['Bảng lương', <HrPayrollSheet key="sheet" />],
  ])('%s picks its month from one list that says where each stands, also from a month ERP does not have', (_, element) => {
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month()))
    vi.mocked(payrun.usePayrollSheet).mockReturnValue(answer(sheet([row()])))
    vi.mocked(api.usePayrollMonths).mockReturnValue(
      answer({
        rows: [
          { name: '2027-02', month: '2027-02', status: 'Draft' },
          { name: '2027-01', month: '2027-01', status: 'Confirmed' },
        ],
        by_status: { Draft: 1, Confirmed: 1 },
      }),
    )
    page(element, '/?month=2025-12&flag=no_bank')
    const pick = screen.getByRole<HTMLSelectElement>('combobox', { name: 'Tháng' })
    expect([...pick.options].map((option) => option.textContent)).toEqual(['Tháng 12/2025', 'Tháng 02/2027 · Nháp', 'Tháng 01/2027 · Đã xác nhận'])
    fireEvent.change(pick, { target: { value: '2027-01' } })
    expect(pick.value).toBe('2027-01')
    expect([...pick.options]).toHaveLength(2)
  })

  it('writes the day of each date in the Vietnamese order under its box, whatever the browser shows in it', () => {
    vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month()))
    page(<HrPayroll />)
    fireEvent.change(screen.getByLabelText('Trả lương'), { target: { value: '2027-02-05' } })
    expect(screen.getByText('Thứ Sáu, 05/02/2027')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Trả lương'), { target: { value: '' } })
    expect(screen.queryByText('Thứ Sáu, 05/02/2027')).toBeNull()
    fireEvent.change(screen.getByLabelText('Trả lương'), { target: { value: '0202-02-05' } })
    expect(screen.queryByText(/05\/02\/0?202/)).toBeNull()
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
  const again = (view: ReturnType<typeof page>) =>
    view.rerender(
      <MemoryRouter initialEntries={['/']}>
        <HrPayroll />
      </MemoryRouter>,
    )
  const bodies = () => fetched.mock.calls.map(([, sent]) => Object.fromEntries(sent!.body as URLSearchParams))
  /** What the file of the month was asked with, when these people are left out. */
  const asked = (...leftOut: string[]) => ({ month: '2027-01', left_out: JSON.stringify(leftOut), replaces: '' })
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
    expect(fetched.mock.calls.map(([url]) => url)).toEqual([payrun.BANK_FILE_URL])
    expect(bodies()).toEqual([asked()])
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
    expect(names('Thực nhận đổi từ 12% trở lên so với tháng trước')).toEqual(['Le Van Mau (HR-EMP-3)'])
    expect(logged).not.toHaveBeenCalled() // two entries of one key
    expect(download().disabled).toBe(false)
    expect(panel().queryByText('Không có điểm nào cần xem lại.')).toBeNull()
    expect(panel().queryByRole('region', { name: 'Không có trong tệp' })).toBeNull()
  })

  it('shows who changed whose bank account, open before the file is taken', () => {
    const change = { on: '2027-02-03 14:20:00', by: 'Hanh Thi Mau' }
    open({ warnings: [{ code: 'account_changed', count: 1, rows: [{ ...mau, account_changed: change }] }] })
    const row = panel().getByText(/tài khoản đổi lúc .*03\/02\/2027.* \(Hanh Thi Mau\)/)
    expect(row.closest('details')!.open).toBe(true)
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
    expect(screen.getAllByText(/Thiếu tài khoản ngân hàng|Thực nhận bằng 0|Đang giữ lương/)).toHaveLength(3)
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
    expect(bodies()).toEqual([asked('HR-EMP-1', 'HR-EMP-2', 'HR-EMP-3', 'HR-EMP-5', 'HR-EMP-4')])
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
    expect(bodies()).toEqual([asked('HR-EMP-3', 'HR-EMP-4')])
  })

  const still = () => within(screen.getByRole('region', { name: 'Còn phải trả' }))
  const paidMonth: Partial<PayrunMonth> = {
    status: 'Paid',
    actions: ['close'],
    unpaid: [
      { ...le, reason: 'no_bank' },
      { ...hoa, reason: 'withheld', withheld: true },
    ],
  }
  it('shows HR Manager the check of a confirmed month and that accounting pays it, without the file or the mark', () => {
    open({}, { can_download_bank_file: false, actions: ['submit_slips', 'back_to_inputs'] })
    expect(screen.getByRole('region', { name: 'Tệp chuyển khoản lương' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Tải tệp chuyển khoản' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Đánh dấu đã trả lương' })).toBeNull()
    expect(screen.getByText('Kế toán chuyển lương và đánh dấu đã trả.')).toBeTruthy()
    cleanup()
    open({}, { can_run: false, actions: ['mark_paid'] })
    expect(download()).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Đánh dấu đã trả lương' })).toBeTruthy()
    expect(screen.queryByText('Kế toán chuyển lương và đánh dấu đã trả.')).toBeNull()
  })

  it('keeps the payer from ticking who HR must act on first', () => {
    const unpaid = [
      { ...le, reason: 'slip_not_submitted' },
      { ...hoa, reason: 'in_statement', withheld: true },
      { id: 'HR-EMP-9', name: 'Mau Van Thu', reason: 'no_bank' },
    ]
    open({}, { ...paidMonth, can_run: false, actions: [], unpaid })
    const boxes = still().getAllByRole('checkbox') as HTMLButtonElement[]
    expect(boxes.map((box) => box.disabled)).toEqual([true, true, false])
    expect(still().getByText(/chờ HR chốt phiếu$/)).toBeTruthy()
    expect(still().getByText(/chờ HR bỏ lệnh giữ lương$/)).toBeTruthy()
    expect(still().queryByRole('button', { name: 'Bỏ lệnh giữ lương' })).toBeNull()
  })

  it('lets HR Manager lift a hold after a question, and says nothing about accounting while one waits', async () => {
    const release = 'vet_hrm.payroll.run.release_hold'
    vi.mocked(ui.useMutation).mockImplementation((method) => ({ run: method === release ? run : vi.fn(), busy: false }))
    open({}, { ...paidMonth, can_download_bank_file: false })
    expect(still().queryByText('Kế toán chuyển lương cho những người này.')).toBeNull()
    fireEvent.click(still().getByRole('button', { name: 'Bỏ lệnh giữ lương' }))
    expect(run).not.toHaveBeenCalled()
    const question = within(screen.getByRole('dialog', { name: `Bỏ lệnh giữ lương: ${hoa.name}?` }))
    fireEvent.click(question.getByRole('button', { name: 'Bỏ lệnh giữ lương' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith({ month: '2027-01', employees: '["HR-EMP-4"]' }))
  })

  it('offers HR Manager the release on a confirmed month, before it is marked as paid', () => {
    const unpaid = [{ ...hoa, reason: 'withheld', withheld: true }, { ...le, reason: '' }]
    open({}, { can_download_bank_file: false, actions: ['submit_slips'], unpaid })
    const held = within(screen.getByRole('region', { name: 'Đang giữ lương' }))
    expect(held.getAllByRole('listitem')).toHaveLength(1)
    expect(held.getByRole('button', { name: 'Bỏ lệnh giữ lương' })).toBeTruthy()
    cleanup()
    open({}, { can_run: false, actions: ['mark_paid'], unpaid })
    expect(screen.queryByRole('region', { name: 'Đang giữ lương' })).toBeNull()
  })

  const openFile = { id: 'mau-1', on: '2027-02-01 09:00:00.000000', by: 'mau@example.test', employees: ['HR-EMP-3'], changed: [] }
  it('says that a downloaded file holds the old account when the change came after it, only of who is in the file', () => {
    const later = { on: '2027-02-01 09:00:01', by: 'Hanh Thi Mau' }
    const old = /bản đã tải còn tài khoản cũ, nếu chưa gửi ngân hàng thì tải lại/
    const check = { warnings: [{ code: 'account_changed', count: 2, rows: [le, hoa].map((row) => ({ ...row, account_changed: later })) }] }
    open(check, { file: openFile })
    expect(panel().getAllByText(old).map((row) => row.textContent)).toEqual([expect.stringContaining('(HR-EMP-3)')])
    cleanup()
    open(check, { file: { ...openFile, on: '2027-02-01 09:00:02.000000' } })
    expect(panel().queryByText(old)).toBeNull()
    cleanup()
    const unpaid = [le, hoa].map((row) => ({ ...row, reason: '' as const, account_changed: later }))
    open({}, { ...paidMonth, unpaid, file: openFile })
    expect(still().getAllByText(old).map((row) => row.textContent)).toEqual([expect.stringContaining('(HR-EMP-3)')])
  })

  it('makes the file of the chosen people who are still to be paid, then records them after a question with the day', async () => {
    vi.stubGlobal('csrf_token', 'token-mau')
    open({}, paidMonth)
    expect(screen.queryByRole('region', { name: 'Tệp chuyển khoản lương' })).toBeNull()
    expect(payrun.useBankFileCheck).not.toHaveBeenCalled()
    expect(still().getByText('Còn 2 người chưa nhận lương của tháng 01/2027.')).toBeTruthy()
    const make = still().getByRole('button', { name: 'Tải tệp cho người đã chọn' }) as HTMLButtonElement
    const mark = still().getByRole('button', { name: 'Đánh dấu đã chuyển' }) as HTMLButtonElement
    expect([make.disabled, mark.disabled]).toEqual([true, true])
    fireEvent.click(still().getByRole('checkbox', { name: 'Hoa Thi Mau (HR-EMP-4) · Đang giữ lương' }))
    fireEvent.click(make)
    await waitFor(() => expect(saved).toHaveLength(1))
    // A POST with the token of the page: whose pay it is stands in no URL.
    const [url, sent] = fetched.mock.calls[0]!
    expect(url).toBe(payrun.BANK_FILE_URL)
    expect([sent!.method, sent!.headers]).toEqual(['POST', { 'X-Frappe-CSRF-Token': 'token-mau' }])
    expect(bodies()).toEqual([{ month: '2027-01', employees: '["HR-EMP-4"]', replaces: '', not_paid: '[]' }])
    fireEvent.click(mark)
    const question = within(screen.getByRole('dialog', { name: 'Đánh dấu đã chuyển: tháng 01/2027?' }))
    expect(question.getAllByRole('listitem').map((item) => item.textContent)).toEqual(['Hoa Thi Mau (HR-EMP-4)'])
    expect(run).not.toHaveBeenCalled()
    fireEvent.change(question.getByLabelText('Ngày chuyển khoản'), { target: { value: '2027-02-05' } })
    fireEvent.click(question.getByRole('button', { name: 'Đánh dấu đã chuyển' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith({ month: '2027-01', employees: '["HR-EMP-4"]', paid_on: '2027-02-05', not_paid: '[]' }))
    expect(still().getByText('Đã ghi đã chuyển lương cho 1 người')).toBeTruthy()
  })

  it('asks that an undecided file was not sent before it makes another one', async () => {
    open({}, { ...paidMonth, file: openFile })
    expect(still().getByText(/cho 1 người, chưa ghi nhận\.$/)).toBeTruthy()
    fireEvent.click(still().getByRole('checkbox', { name: /Hoa Thi Mau/ }))
    fireEvent.click(still().getByRole('button', { name: 'Tải tệp cho người đã chọn' }))
    const question = within(screen.getByRole('dialog', { name: 'Tải tệp cho người đã chọn: tháng 01/2027?' }))
    expect(question.getByText(/đã gửi ngân hàng chưa\?/)).toBeTruthy()
    expect(fetched).not.toHaveBeenCalled()
    fireEvent.click(question.getByRole('button', { name: 'Chưa gửi, tải tệp mới' }))
    await waitFor(() => expect(saved).toHaveLength(1))
    expect(bodies()).toEqual([{ month: '2027-01', employees: '["HR-EMP-4"]', replaces: 'mau-1', not_paid: '[]' }])
  })

  it('says after a question that the file of a paid month was not sent, also when nobody is left to pay', async () => {
    open({}, { ...paidMonth, unpaid: [], file: openFile })
    expect(still().getByText(/cho 1 người, chưa ghi nhận\.$/)).toBeTruthy()
    fireEvent.click(still().getByRole('button', { name: 'Tệp chưa gửi' }))
    const question = within(screen.getByRole('dialog', { name: 'Tệp chưa gửi: tháng 01/2027?' }))
    expect(question.getByText(/đã gửi ngân hàng chưa\?/)).toBeTruthy()
    expect(run).not.toHaveBeenCalled()
    fireEvent.click(question.getByRole('button', { name: 'Ghi là chưa gửi' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith({ month: '2027-01', file: 'mau-1' }))
    expect(ui.useMutation).toHaveBeenCalledWith('vet_hrm.payroll.run.file_not_sent')
    expect(await still().findByText('Đã ghi tệp chưa gửi ngân hàng')).toBeTruthy()
    expect(screen.queryByRole('dialog')).toBeNull()
    cleanup()
    open({}, { ...paidMonth, can_download_bank_file: false, file: openFile })
    expect(still().queryByRole('button', { name: 'Tệp chưa gửi' })).toBeNull()
  })

  it('names who is on a leaver statement, in the file check and among the people still to be paid', async () => {
    open({ warnings: [{ code: 'in_statement', count: 1, rows: [hoa] }] })
    expect(names('Phiếu lương nằm trong bảng quyết toán nghỉ việc')).toEqual(['Hoa Thi Mau (HR-EMP-4)'])
    fireEvent.click(download())
    await waitFor(() => expect(bodies()).toEqual([asked('HR-EMP-4')]))
    cleanup()
    open({}, { ...paidMonth, unpaid: [{ ...hoa, reason: 'in_statement' }] })
    expect(still().getByRole('checkbox', { name: 'Hoa Thi Mau (HR-EMP-4) · Có trong bảng quyết toán nghỉ việc' })).toBeTruthy()
  })

  it('records after a question that a leaver statement paid the chosen people, only when all of them are on one', async () => {
    // Only the step of the statement answers here: a transfer recorded in its place would not be seen.
    const statement = 'vet_hrm.payroll.run.record_statement_payment'
    vi.mocked(ui.useMutation).mockImplementation((method) => ({ run: method === statement ? run : vi.fn(), busy: false }))
    const paidByStatement = () => still().queryByRole('button', { name: 'Đã trả qua quyết toán' }) as HTMLButtonElement | null
    open({}, paidMonth)
    expect(paidByStatement()).toBeNull()
    cleanup()
    const unpaid = [{ ...hoa, reason: 'in_statement', statement: 'HR-FNF-2', statement_cancelled: true }, { id: 'HR-EMP-3', name: 'Mau Van Thu', reason: 'withheld' }]
    open({}, { ...paidMonth, can_download_bank_file: false, unpaid })
    expect(paidByStatement()).toBeNull()
    cleanup()
    open({}, { ...paidMonth, unpaid })
    expect(paidByStatement()!.disabled).toBe(true)
    fireEvent.click(still().getByRole('checkbox', { name: /Hoa Thi Mau/ }))
    fireEvent.click(still().getByRole('checkbox', { name: /Mau Van Thu/ }))
    expect(paidByStatement()!.disabled).toBe(true)
    fireEvent.click(still().getByRole('checkbox', { name: /Mau Van Thu/ }))
    fireEvent.click(paidByStatement()!)
    const question = within(screen.getByRole('dialog', { name: 'Đã trả qua quyết toán: tháng 01/2027?' }))
    expect(question.getAllByRole('listitem').map((item) => item.textContent)).toEqual(['HR-FNF-2: Hoa Thi Mau (HR-EMP-4)'])
    fireEvent.change(question.getByLabelText('Ngày chuyển khoản'), { target: { value: '2027-02-05' } })
    // Refused: the dialog stays open and says why.
    run.mockRejectedValueOnce({ kind: 'server', status: 417, title: 'Số tiền khác thực nhận', detail: null })
    fireEvent.click(question.getByRole('button', { name: 'Đã trả qua quyết toán' }))
    expect(await question.findByText('Số tiền khác thực nhận')).toBeTruthy()
    fireEvent.click(question.getByRole('button', { name: 'Đã trả qua quyết toán' }))
    await waitFor(() => expect(run).toHaveBeenCalledTimes(2))
    expect(run).toHaveBeenLastCalledWith({ month: '2027-01', employees: '["HR-EMP-4"]', paid_on: '2027-02-05', statements: '["HR-FNF-2"]' })
    expect(await still().findByText('Đã ghi trả lương qua bảng quyết toán cho 1 người')).toBeTruthy()
  })

  it('asks before it pays who a cancelled statement was recorded as paying', async () => {
    open({}, { ...paidMonth, unpaid: [{ ...hoa, reason: 'in_statement', statement_cancelled: true }] })
    const both = 'Hoa Thi Mau (HR-EMP-4) · Có trong bảng quyết toán nghỉ việc · Bảng quyết toán đã ghi trả bị huỷ, kiểm tra tiền đã chuyển chưa'
    fireEvent.click(still().getByRole('checkbox', { name: both }))
    fireEvent.click(still().getByRole('button', { name: 'Tải tệp cho người đã chọn' }))
    const file = within(screen.getByRole('dialog', { name: 'Tải tệp cho người đã chọn: tháng 01/2027?' }))
    expect(file.getByText(/có thể họ đã nhận tiền/)).toBeTruthy()
    expect(fetched).not.toHaveBeenCalled()
    fireEvent.click(file.getByRole('button', { name: 'Tải tệp cho người đã chọn' }))
    await waitFor(() => expect(bodies()).toEqual([{ month: '2027-01', employees: '["HR-EMP-4"]', replaces: '', not_paid: '["HR-EMP-4"]' }]))
    fireEvent.click(still().getByRole('button', { name: 'Đánh dấu đã chuyển' }))
    const mark = within(screen.getByRole('dialog', { name: 'Đánh dấu đã chuyển: tháng 01/2027?' }))
    expect(mark.getByText(/có thể họ đã nhận tiền/)).toBeTruthy()
    expect(mark.getByText(/ghi trả qua bảng mới/)).toBeTruthy()
    fireEvent.click(mark.getByRole('button', { name: 'Đánh dấu đã chuyển' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith(expect.objectContaining({ not_paid: '["HR-EMP-4"]' })))
  })

  it('drops the answer about a file when another file takes its place, and names a hold left open', async () => {
    const file = (id: string) => ({ id, on: '2027-02-01 09:00:00.000000', by: 'mau@example.test', employees: [mau.id], changed: [] })
    const read = (id: string) => vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(month({ actions: ['mark_paid'], file: file(id), unpaid: [{ ...mau, reason: '' }] })))
    run.mockResolvedValue({ wider: [mau.id] })
    read('mau-1')
    const view = page(<HrPayroll />)
    fireEvent.click(screen.getByRole('button', { name: 'Đánh dấu đã trả lương' }))
    const question = within(screen.getByRole('dialog', { name: 'Đánh dấu đã trả lương: tháng 01/2027?' }))
    const mark = () => question.getByRole('button', { name: 'Đánh dấu đã trả lương' }) as HTMLButtonElement
    const sent = () => question.getByRole('radio', { name: 'Đã gửi tệp này cho ngân hàng' }) as HTMLInputElement
    fireEvent.click(sent())
    expect(mark().disabled).toBe(false)
    read('mau-2')
    again(view)
    expect([sent().checked, mark().disabled]).toEqual([false, true])
    fireEvent.click(sent())
    fireEvent.click(mark())
    await waitFor(() => expect(run).toHaveBeenCalledWith({ month: '2027-01', file: 'mau-2', sent: 1 }))
    expect(await screen.findByText(/^Khoản giữ lương của Nguyen Van Mau vẫn còn mở/)).toBeTruthy()
  })

  it('closes the question about a file when another file takes its place, so only the file it names is replaced', async () => {
    const read = (id: string) => vi.mocked(payrun.usePayrunMonth).mockReturnValue(answer(payableMonth({ ...paidMonth, file: { ...openFile, id } })))
    read('mau-1')
    vi.mocked(payrun.useBankFileCheck).mockReturnValue({ ...answer(bankFileCheck({})), refetch })
    const view = page(<HrPayroll />)
    const ask = () => {
      fireEvent.click(still().getByRole('button', { name: 'Tải tệp cho người đã chọn' }))
    }
    fireEvent.click(still().getByRole('checkbox', { name: /Hoa Thi Mau/ }))
    ask()
    expect(screen.getByRole('dialog', { name: 'Tải tệp cho người đã chọn: tháng 01/2027?' })).toBeTruthy()
    read('mau-2')
    again(view)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(fetched).not.toHaveBeenCalled()
    ask()
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Chưa gửi, tải tệp mới' }))
    await waitFor(() => expect(saved).toHaveLength(1))
    expect(bodies()).toEqual([{ month: '2027-01', employees: '["HR-EMP-4"]', replaces: 'mau-2', not_paid: '[]' }])
  })

  it('warns on a paid month about slips changed since the file, even when nobody is left to pay', () => {
    open({}, { ...paidMonth, unpaid: [], file: { ...openFile, changed: ['HR-EMP-4'] } })
    expect(still().getByText(/Phiếu lương đã đổi sau khi tải tệp/)).toBeTruthy()
    expect(still().getByRole('listitem').textContent).toBe('HR-EMP-4')
  })

  it('offers the file and the record to who only pays, nothing when nobody is left, and nobody for a month without a record', () => {
    open({}, { ...paidMonth, can_run: false, actions: [] })
    expect(still().getByRole('button', { name: 'Tải tệp cho người đã chọn' })).toBeTruthy()
    expect(still().getByRole('button', { name: 'Đánh dấu đã chuyển' })).toBeTruthy()
    cleanup()
    // HR Manager who does not pay: who is left and why, and whose job it is, without a control of the payment.
    open({}, { ...paidMonth, can_download_bank_file: false, file: openFile, unpaid: [{ ...le, reason: 'no_bank' }, { ...hoa, reason: '' }] })
    expect(still().getByText('Kế toán chuyển lương cho những người này.')).toBeTruthy()
    expect(still().getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      expect.stringContaining('HR-EMP-3'),
      expect.stringContaining('HR-EMP-4'),
    ])
    expect(still().queryByRole('button')).toBeNull()
    expect(still().queryByRole('checkbox')).toBeNull()
    cleanup()
    open({}, { ...paidMonth, unpaid: [] })
    expect(screen.queryByRole('region', { name: 'Còn phải trả' })).toBeNull()
    cleanup()
    open({}, { ...paidMonth, status: 'Closed', actions: [], unpaid: null })
    expect(still().getByText(/nên không liệt kê ai\.$/)).toBeTruthy()
    expect(still().queryByRole('button')).toBeNull()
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
  it('shows the failure of the month list with a retry, and that there is no month yet, instead of loading for ever', () => {
    const reload = vi.fn()
    // what a query that is not asked answers
    vi.mocked(payrun.usePayrollSheet).mockReturnValue({ data: null, loading: false, error: null, offline: false, reload: () => {} })
    vi.mocked(api.usePayrollMonths).mockReturnValue({ data: null, loading: false, error: { kind: 'server', status: 500, title: 'Lỗi máy chủ.', detail: null }, offline: false, reload })
    page(<HrPayrollSheet />)
    expect(screen.getByText('Lỗi máy chủ.')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Thử lại' }))
    expect(reload).toHaveBeenCalled()
    cleanup()
    vi.mocked(api.usePayrollMonths).mockReturnValue(answer({ rows: [], by_status: {} }))
    page(<HrPayrollSheet />)
    expect(screen.getByText('Chưa có tháng lương nào.')).toBeTruthy()
    expect(screen.queryByRole('status')).toBeNull()
  })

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
    expect(screen.getByText('Thực nhận tháng trước: 10.000.000 ₫')).toBeTruthy()
  })

  it('filters to the slips whose net pay moved a lot', () => {
    vi.mocked(payrun.usePayrollSheet).mockReturnValue(answer(sheet(compared())))
    page(<HrPayrollSheet />)
    fireEvent.click(screen.getByRole('button', { name: /Thực nhận đổi nhiều/ }))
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
