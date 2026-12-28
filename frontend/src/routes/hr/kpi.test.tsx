// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as ui from '@vet/ui'
import type { Query } from '@vet/ui'
import * as kpi from '../../lib/kpi'
import { readLines, writeLines } from '../../lib/kpi'
import type { KpiLine, KpiPayment } from '../../types/kpi'
import { HrKpi } from './kpi'

vi.mock('../../lib/hr-api', async (original) => ({ ...(await original<typeof import('../../lib/hr-api')>()), useHrOps: vi.fn(() => true) }))
vi.mock('../../lib/kpi', async (original) => ({ ...(await original<typeof import('../../lib/kpi')>()), useKpiPayments: vi.fn(), useKpiPayment: vi.fn() }))
vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: vi.fn() }))

const answer = <T,>(data: T): Query<T> => ({ data, loading: false, error: null, offline: false, reload: () => {} })
const run = vi.fn()

const line = (over: Partial<KpiLine> = {}): KpiLine => ({ employee: 'T-01', employee_name: 'Nguyen Van A', kpi: 3000, tax: 300, net: 2700, flat: false, reason: '', state: '', paid_on: null, no_bank: false, ...over })
const payment = (over: Partial<KpiPayment> = {}): KpiPayment => ({
  name: 'KPI-2027-01-01', version: 'v7', month: '2027-01', pay_date: '2027-02-10', status: 'Draft', note: '', typed_by: ['Tran B'], approved_by: null, approve_block: 'typed', can_pay: true, can_correct: true, file: null,
  lines: [line(), line({ employee: 'T-02', employee_name: 'Le C', kpi: 5000, tax: 500, net: 4500 })],
  ...over,
})
const show = (data: KpiPayment | null, enabled = true, at = '/hr/kpi') => {
  vi.mocked(kpi.useKpiPayments).mockReturnValue(
    answer({ enabled, months: ['2027-01'], payments: data ? [{ name: data.name, month: data.month, pay_date: data.pay_date, status: data.status, people: data.lines.length }] : [] }),
  )
  if (data) vi.mocked(kpi.useKpiPayment).mockReturnValue(answer(data))
  render(
    <MemoryRouter initialEntries={[at]}>
      <HrKpi />
    </MemoryRouter>,
  )
}
const button = (name: string) => screen.queryByRole('button', { name })
const confirm = async (name: string) => {
  fireEvent.click(screen.getByRole('button', { name }))
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name }))
}

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }))
  run.mockReset()
  run.mockResolvedValue({ name: 'KPI-2027-01-01' })
  vi.mocked(ui.useMutation).mockReturnValue({ run, busy: false })
})
afterEach(cleanup)

describe('the typed lines', () => {
  it('reads a paste of a sheet and what a person types, and names the lines it cannot read', () => {
    expect(readLines('T-01\t1.500\tBù tháng trước\nT-02 2,500\n\nT-03 1.50\nT-04\nT-05 0')).toEqual({
      lines: [
        { employee: 'T-01', kpi: 1500, reason: 'Bù tháng trước' },
        { employee: 'T-02', kpi: 2500, reason: '' },
      ],
      bad: [4, 5, 6],
    })
  })

  it('gives the same lines back when a draft is edited again', () => {
    const lines = [{ employee: 'T-01', kpi: 1234567 - 1000000, reason: 'Trả thêm' }, { employee: 'T-02', kpi: 900, reason: '' }]
    expect(readLines(writeLines(lines))).toEqual({ lines, bad: [] })
  })
})

describe('Lương KPI', () => {
  it('says it is off and offers no step while the switch is off', () => {
    show(payment(), false)
    expect(screen.getByText(/Chưa bật trả lương KPI/)).toBeTruthy()
    expect(button('Lập đợt trả KPI')).toBeNull()
    expect(button('Gửi duyệt')).toBeNull()
  })

  it('keeps the month of the payroll tabs in the link of a payment', () => {
    show(payment(), true, '/hr/kpi?month=2026-10')
    const link = within(screen.getByRole('navigation', { name: 'Các đợt trả KPI' })).getByRole('link')
    expect(link.getAttribute('href')).toBe('/hr/kpi?month=2026-10&dot=KPI-2027-01-01')
  })

  it('saves the lines as typed and holds the button while one cannot be read', async () => {
    show(null)
    fireEvent.click(screen.getByRole('button', { name: 'Lập đợt trả KPI' }))
    const box = screen.getByLabelText('Nhân viên và KPI trước thuế')
    fireEvent.change(box, { target: { value: 'T-01 3.000\nT-02 x' } })
    expect(screen.getByRole('alert').textContent).toContain('Dòng 2')
    const save = screen.getByRole('button', { name: 'Tính thuế và lưu nháp' }) as HTMLButtonElement
    expect(save.disabled).toBe(true)
    fireEvent.change(box, { target: { value: 'T-01 3.000' } })
    fireEvent.change(screen.getByLabelText('Ngày trả'), { target: { value: '2027-02-10' } })
    fireEvent.click(save)
    await waitFor(() =>
      expect(run).toHaveBeenCalledWith({ month: '2027-01', pay_date: '2027-02-10', lines: JSON.stringify([{ employee: 'T-01', kpi: 3000, reason: '' }]), name: '' }),
    )
  })

  it('adds the lines up without those taken off', () => {
    show(payment({ status: 'Paid', lines: [line({ state: 'Paid', paid_on: '2027-02-10' }), line({ employee: 'T-02', state: 'Dropped' })] }))
    const table = screen.getByRole('table', { name: 'Nhân viên trong đợt' })
    const total = within(table).getAllByRole('row').at(-1)?.textContent ?? ''
    expect(total).toContain('1 người')
    expect(total).toContain('2.700')
    expect(within(table).getByText('Đã trả 10/02/2027')).toBeTruthy()
  })

  it('offers the approval only to somebody who did not type it and is not on it', async () => {
    show(payment({ status: 'Pending' }))
    expect(button('Duyệt')).toBeNull()
    expect(screen.getByText('Bạn đã nhập đợt này nên cần người khác duyệt.')).toBeTruthy()
    cleanup()
    show(payment({ status: 'Pending', approve_block: 'own' }))
    expect(button('Duyệt')).toBeNull()
    expect(screen.getByText('Đợt này có KPI của bạn nên cần người khác duyệt.')).toBeTruthy()
    cleanup()
    show(payment({ status: 'Pending', approve_block: 'no employee' }))
    expect(button('Duyệt')).toBeNull()
    expect(screen.getByText(/chưa gắn với hồ sơ nhân viên/)).toBeTruthy()
    cleanup()
    show(payment({ status: 'Pending', approve_block: '' }))
    await confirm('Duyệt')
    await waitFor(() => expect(run).toHaveBeenCalledWith({ name: 'KPI-2027-01-01', version: 'v7' }))
  })

  it('leaves the bank file to who may pay', () => {
    show(payment({ status: 'Approved', can_pay: false, can_correct: false }))
    expect(button('Tải file ngân hàng')).toBeNull()
    expect(button('Trả lại')).toBeNull()
    cleanup()
    // HR Manager: no file and no record, but still sends it back.
    show(payment({ status: 'Approved', can_pay: false }))
    expect(button('Tải file ngân hàng')).toBeNull()
    expect(button('Trả lại')).toBeTruthy()
    expect(screen.getByText('Kế toán tải file ngân hàng và ghi nhận đã chuyển.')).toBeTruthy()
    cleanup()
    show(payment({ status: 'Approved', can_pay: false, file: { id: 'f1', on: '2027-02-10 10:00:00', by: 'Tran B' }, lines: [line({ state: 'In file' })] }))
    expect(screen.getByText(/\(Tran B\), có 1 người\./)).toBeTruthy()
    expect(button('Chưa gửi, bỏ file')).toBeNull()
    cleanup()
    show(payment({ status: 'Approved' }))
    expect(button('Tải file ngân hàng')).toBeTruthy()
    expect(button('Bỏ người chưa trả')).toBeNull()
  })

  it('asks about the open file before anything else, and names it in the answer', async () => {
    show(payment({ status: 'Approved', file: { id: 'f1', on: '2027-02-10 10:00:00', by: 'Tran B' }, lines: [line({ state: 'In file' })] }))
    expect(button('Tải file ngân hàng')).toBeNull()
    await confirm('Chưa gửi, bỏ file')
    await waitFor(() => expect(run).toHaveBeenCalledWith({ name: 'KPI-2027-01-01', file: 'f1', sent: 0 }))
  })

  it('names whose bank account changed since the last pay, before the bank file', () => {
    show(payment({ status: 'Approved', lines: [line({ account_changed: { on: '2027-02-03 14:20:00', by: 'Tran B' } })] }))
    expect(screen.getByText(/\(T-01\): tài khoản đổi lúc .*03\/02\/2027.* \(Tran B\)/)).toBeTruthy()
    cleanup()
    show(payment({ status: 'Approved', file: { id: 'f1', on: '2027-02-10 10:00:00', by: 'Tran B' }, lines: [line({ state: 'In file', account_changed: { on: '2027-02-03 14:20:00', by: 'Tran B' } })] }))
    expect(screen.getByText('Tài khoản đổi từ lần trả trước')).toBeTruthy()
    expect(screen.queryByText(/còn tài khoản cũ/)).toBeNull()
    cleanup()
    show(payment({ status: 'Approved' }))
    expect(screen.queryByText('Tài khoản đổi từ lần trả trước')).toBeNull()
  })

  it('says that the file holds the old account when the change came after it, also to who may not pay', () => {
    const file = { id: 'f1', on: '2027-02-10 10:00:00.123456', by: 'Tran B' }
    const later = { on: '2027-02-10 10:00:05', by: 'Tran B' }
    const lines = [line({ state: 'In file', account_changed: later, no_bank: true }), line({ employee: 'T-02', employee_name: 'Le C', account_changed: later })]
    show(payment({ status: 'Approved', can_pay: false, file, lines }))
    expect(screen.getAllByText(/bản đã tải còn tài khoản cũ, nếu chưa gửi ngân hàng thì tải lại/).map((row) => row.textContent)).toEqual([expect.stringContaining('(T-01)')])
    expect(screen.queryByRole('button', { name: 'Đã chuyển khoản' })).toBeNull()
    expect(screen.getAllByText(/Thiếu tài khoản ngân hàng/).length).toBeGreaterThan(0)
  })

  it('gives the file for MISA of a paid payment only, to whoever reads it', () => {
    show(payment({ status: 'Paid', can_pay: false, can_correct: false, lines: [line({ state: '' })] }))
    expect(button('Tải file nhập MISA')).toBeTruthy()
    cleanup()
    show(payment({ status: 'Approved' }))
    expect(button('Tải file nhập MISA')).toBeNull()
  })

  it('takes only the people still to be paid off the payment', async () => {
    show(payment({ status: 'Approved', lines: [line({ state: 'Paid', paid_on: '2027-02-10' }), line({ employee: 'T-02', employee_name: 'Le C', no_bank: true })] }))
    expect((button('Tải file ngân hàng') as HTMLButtonElement).disabled).toBe(true)
    await confirm('Bỏ người chưa trả')
    await waitFor(() => expect(run).toHaveBeenCalledWith({ name: 'KPI-2027-01-01', employees: '["T-02"]' }))
  })
})
