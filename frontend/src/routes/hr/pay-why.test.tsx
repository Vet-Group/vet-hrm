// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../lib/hr-api'
import type { IncomePayslip, PayWhyExplained, PayWhyStep } from '../../types/hr'
import { HrMyIncome } from './my-income'
import { netChange } from './pay-why'

vi.mock('../../lib/hr-api', async (original) => ({ ...(await original<typeof import('../../lib/hr-api')>()), useMyIncome: vi.fn() }))
vi.mock('@vet/ui', async (original) => ({ ...(await original<typeof import('@vet/ui')>()), useMutation: () => ({ run: vi.fn(), busy: false }) }))
afterEach(cleanup)

const HR = 'ERP chưa giải thích được khoản này. Hỏi HR nếu bạn cần chi tiết.'

const slip = (over: Partial<IncomePayslip>): IncomePayslip => ({
  month: '2027-01',
  from: '2027-01-01',
  to: '2027-01-31',
  payment_days: 21.5,
  gross: 0,
  deduction: 0,
  net: 0,
  earnings: [],
  deductions: [],
  memo: [],
  confirmed_on: null,
  can_confirm: false,
  can_complain: false,
  why: null,
  ...over,
})

/** The screen with these slips, newest first, and the explanation of the first one opened. */
function open(...slips: IncomePayslip[]) {
  vi.mocked(api.useMyIncome).mockReturnValue({ data: { employee: true, slips }, loading: false, error: null, offline: false, reload: () => {} })
  render(<MemoryRouter><HrMyIncome /></MemoryRouter>)
  const [first] = screen.getAllByText('Vì sao ra số này')
  const row = first?.closest('details')
  expect(row?.open).toBe(false)
  fireEvent.click(first as HTMLElement)
  expect(row?.open).toBe(true)
}

/** Every word and amount of an element, in reading order. */
const words = (element: Element) => [...element.querySelectorAll('p, span')].map((part) => part.textContent?.replaceAll('\u00a0', ' ')).join(' | ')
/** What each step of these facts says on the screen. */
function told(...why: PayWhyStep[]): string[] {
  open(slip({ why }))
  const list = screen.getByRole('list', { name: 'Cách tính từng khoản' })
  // No sentence and no label may break a line between a number and its unit.
  for (const part of list.querySelectorAll('p, span:first-child')) expect(part.textContent).not.toMatch(/\d (₫|công)/)
  const steps = [...list.children].map(words)
  cleanup()
  return steps
}

// The facts as `payslip_why.facts` gives them for made-up slips: a month of 22 workdays with 21.5 of them paid.
const DAYS: Extract<PayWhyExplained, { step: 'days' }> = { step: 'days', amount: 21.5, explained: true, standard: 22, month: 22, old: 0, full: false }
const WAGE: PayWhyStep = { step: 'wage', amount: 21_500_000, explained: true, monthly: 22_000_000, standard: 22, days: 21.5 }
const LUNCH: PayWhyStep = { step: 'lunch', amount: 1_075_000, explained: true, monthly: 1_100_000, standard: 22, days: 21.5 }
const INSURED: Extract<PayWhyExplained, { insured: true }> = {
  step: 'insurance',
  amount: 1_050_000,
  explained: true,
  insured: true,
  wage: 10_000_000,
  funds: [
    { fund: 'BHXH', wage: 10_000_000, rate: 0.08 },
    { fund: 'BHYT', wage: 10_000_000, rate: 0.015 },
    { fund: 'BHTN', wage: 10_000_000, rate: 0.01 },
  ],
}
const UNINSURED: Extract<PayWhyExplained, { insured: false }> = { step: 'insurance', amount: 0, explained: true, insured: false, reason: null, from_days: 14 }
const WITHHELD: Extract<PayWhyExplained, { step: 'withholding' }> = {
  step: 'withholding',
  amount: 800_000,
  explained: true,
  base: 8_000_000,
  overtime: 0,
  rate: 0.1,
  threshold: 5_000_000,
  reason: null,
}
const NOTHING_TAXABLE: PayWhyStep = {
  step: 'taxable',
  amount: 0,
  explained: true,
  less: [
    { code: 'lunch', amount: 1_075_000 },
    { code: 'self', amount: 15_500_000 },
    { code: 'dependants', amount: 12_400_000, count: 2 },
  ],
}

describe('how the figures of a payslip were reached', () => {
  it('tells each step of a slip taxed by brackets, from the workdays to the net pay', () => {
    expect(
      told(
        DAYS,
        WAGE,
        LUNCH,
        { step: 'line', amount: 500_000, explained: true, label: 'Tăng ca (miễn thuế)' },
        { step: 'line', amount: 15_550_000, explained: true, label: 'Thưởng khác' },
        { step: 'gross', amount: 38_625_000, explained: true },
        INSURED,
        {
          step: 'taxable',
          amount: 14_300_000,
          explained: true,
          less: [
            { code: 'overtime', amount: 500_000 },
            { code: 'lunch', amount: 1_075_000 },
            { code: 'insurance', amount: 1_050_000 },
            { code: 'self', amount: 15_500_000 },
            { code: 'dependants', amount: 6_200_000, count: 1 },
          ],
        },
        {
          step: 'tax',
          amount: 930_000,
          explained: true,
          brackets: [
            { part: 10_000_000, rate: 0.05, amount: 500_000 },
            { part: 4_300_000, rate: 0.1, amount: 430_000 },
          ],
        },
        { step: 'line', amount: 2_000_000, explained: true, label: 'Tạm ứng lương' },
        { step: 'net', amount: 34_645_000, explained: true, deducted: 3_980_000 },
      ),
    ).toEqual([
      'Công | 21,5 công | Tính 21,5 trên 22 công chuẩn.',
      'Lương theo công | 21.500.000 ₫ | 22.000.000 ₫ ÷ 22 công × 21,5 công.',
      'Phụ cấp ăn trưa | 1.075.000 ₫ | 1.100.000 ₫ ÷ 22 công × 21,5 công.',
      'Tăng ca (miễn thuế) | 500.000 ₫',
      'Thưởng khác | 15.550.000 ₫',
      'Tổng thu nhập | 38.625.000 ₫',
      'Bảo hiểm | 1.050.000 ₫ | Tính trên mức đóng 10.000.000 ₫: BHXH 8%, BHYT 1,5%, BHTN 1%.',
      'Thu nhập tính thuế | 14.300.000 ₫ | Chỉ để tính thuế, không trừ vào lương. Bằng tổng thu nhập trừ: | tăng ca miễn thuế | 500.000 ₫ | ăn trưa miễn thuế | 1.075.000 ₫ | bảo hiểm | 1.050.000 ₫ | giảm trừ bản thân | 15.500.000 ₫ | giảm trừ 1 người phụ thuộc | 6.200.000 ₫',
      'Thuế TNCN | 930.000 ₫ | 10.000.000 ₫ đầu × 5% | 500.000 ₫ | phần tiếp theo 4.300.000 ₫ × 10% | 430.000 ₫',
      'Tạm ứng lương | 2.000.000 ₫',
      'Thực nhận | 34.645.000 ₫ | Tổng thu nhập trừ tổng khấu trừ 3.980.000 ₫.',
    ])
  })

  it('tells the tax of one bracket in one line, and that nothing is left to tax', () => {
    expect(told({ step: 'tax', amount: 215_000, explained: true, brackets: [{ part: 4_300_000, rate: 0.05, amount: 215_000 }] })).toEqual([
      'Thuế TNCN | 215.000 ₫ | 4.300.000 ₫ × 5%.',
    ])
    const taxable = 'Thu nhập tính thuế | 0 ₫ | Chỉ để tính thuế, không trừ vào lương. Bằng tổng thu nhập trừ: | ăn trưa miễn thuế | 1.075.000 ₫ | giảm trừ bản thân | 15.500.000 ₫ | giảm trừ 2 người phụ thuộc | 12.400.000 ₫'
    expect(told(NOTHING_TAXABLE)).toEqual([`${taxable} | Không còn phần phải tính thuế, nên thuế bằng 0.`])
    // A tax taken all the same: the screen does not say it is 0.
    expect(told(NOTHING_TAXABLE, { step: 'tax', amount: 100_000, explained: false })).toEqual([taxable, `Thuế TNCN | 100.000 ₫ | ${HR}`])
  })

  it('tells the flat rate, or why nothing was withheld', () => {
    expect(told(WITHHELD)).toEqual(['Thuế TNCN | 800.000 ₫ | Khấu trừ 10% trên 8.000.000 ₫ vì chưa có hợp đồng lao động từ 3 tháng.'])
    expect(told({ ...WITHHELD, overtime: 400_000 })).toEqual([
      'Thuế TNCN | 800.000 ₫ | Khấu trừ 10% trên 8.000.000 ₫ (không gồm tăng ca miễn thuế) vì chưa có hợp đồng lao động từ 3 tháng.',
    ])
    expect(told({ ...WITHHELD, amount: 0, base: 4_000_000, reason: 'below' })).toEqual(['Thuế TNCN | 0 ₫ | Khoản trả 4.000.000 ₫ dưới 5.000.000 ₫ nên không khấu trừ.'])
    expect(told({ ...WITHHELD, amount: 0, overtime: 400_000, reason: 'commitment' }, { step: 'net', amount: 8_000_000, explained: true, deducted: 0 })).toEqual([
      'Thuế TNCN | 0 ₫ | Đã có cam kết nên không khấu trừ.',
      'Thực nhận | 8.000.000 ₫',
    ])
  })

  it('shows a figure changed by hand as it is stored, with no formula', () => {
    expect(told(DAYS, { step: 'wage', amount: 21_000_000, explained: false }, LUNCH)).toEqual([
      'Công | 21,5 công | Tính 21,5 trên 22 công chuẩn.',
      `Lương theo công | 21.000.000 ₫ | ${HR}`,
      'Phụ cấp ăn trưa | 1.075.000 ₫ | 1.100.000 ₫ ÷ 22 công × 21,5 công.',
    ])
  })

  it('says a month carries no insurance, and why only when the slip proves it', () => {
    expect(told(UNINSURED)).toEqual(['Bảo hiểm | 0 ₫ | Tháng này không đóng bảo hiểm.'])
    expect(told({ ...UNINSURED, reason: 'contract' })).toEqual(['Bảo hiểm | 0 ₫ | Tháng này không đóng bảo hiểm vì chưa có hợp đồng chính thức.'])
    expect(told({ ...UNINSURED, reason: 'days' })).toEqual(['Bảo hiểm | 0 ₫ | Tháng này không đóng bảo hiểm vì có từ 14 ngày làm việc trở lên không tính công.'])
  })

  it('names the ceiling of a fund the insured wage is above, and not a wage above every ceiling', () => {
    const capped = INSURED.funds.map((fund) => ({ ...fund, wage: fund.fund === 'BHTN' ? 106_200_000 : 50_600_000 }))
    expect(told({ ...INSURED, amount: 5_869_000, wage: null, funds: capped })).toEqual([
      'Bảo hiểm | 5.869.000 ₫ | BHXH 8%, BHYT 1,5% tính trên mức trần 50.600.000 ₫. BHTN 1% tính trên mức trần 106.200.000 ₫.',
    ])
    const funds = INSURED.funds.map((fund) => ({ ...fund, wage: fund.fund === 'BHTN' ? 60_000_000 : 50_600_000 }))
    expect(told({ ...INSURED, amount: 5_407_000, wage: 60_000_000, funds })).toEqual([
      'Bảo hiểm | 5.407.000 ₫ | Mức đóng 60.000.000 ₫. BHXH 8%, BHYT 1,5% tính trên mức trần 50.600.000 ₫. BHTN 1% tính trên mức đóng.',
    ])
  })

  it('splits a month with two salary rows into the days and the pay of each', () => {
    expect(
      told(
        { ...DAYS, old: 8 },
        { step: 'old_wage', amount: 7_200_000, explained: true, monthly: 19_800_000, standard: 22, days: 8 },
        { step: 'wage', amount: 13_500_000, explained: true, monthly: 22_000_000, standard: 22, days: 13.5 },
        { step: 'old_lunch', amount: 400_000, explained: true, monthly: 1_100_000, standard: 22, days: 8 },
        { step: 'lunch', amount: 675_000, explained: true, monthly: 1_100_000, standard: 22, days: 13.5 },
      ),
    ).toEqual([
      'Công | 21,5 công | Tính 21,5 trên 22 công chuẩn. 8 công theo mức lương cũ, 13,5 công theo mức lương mới.',
      'Lương theo công (mức lương cũ) | 7.200.000 ₫ | 19.800.000 ₫ ÷ 22 công × 8 công.',
      'Lương theo công | 13.500.000 ₫ | 22.000.000 ₫ ÷ 22 công × 13,5 công.',
      'Phụ cấp ăn trưa (mức lương cũ) | 400.000 ₫ | 1.100.000 ₫ ÷ 22 công × 8 công.',
      'Phụ cấp ăn trưa | 675.000 ₫ | 1.100.000 ₫ ÷ 22 công × 13,5 công.',
    ])
  })

  it('names both standards of a position with fewer workdays than the month', () => {
    expect(told({ ...DAYS, amount: 18, standard: 19.5 })).toEqual(['Công | 18 công | Tính 18 trên 19,5 công chuẩn theo vị trí. Công chuẩn của tháng là 22.'])
  })

  it('says when the pay does not follow the attendance', () => {
    expect(told({ ...DAYS, amount: 22, full: true })).toEqual(['Công | 22 công | Tính 22 trên 22 công chuẩn. Hưởng đủ công chuẩn, không theo chấm công.'])
  })

  it('shows on the slip the workdays the pay follows, and none when they are not known', () => {
    open(slip({ payment_days: 31, why: [DAYS] }))
    expect(screen.getByText('Công tính lương').nextElementSibling?.textContent).toBe('21,5 công')
    for (const why of [[{ ...LUNCH, step: 'old_lunch' as const }], null]) {
      cleanup()
      open(slip({ payment_days: 31, why }))
      expect(screen.queryByText('Công tính lương')).toBeNull()
    }
  })

  it('says so when ERP has no explanation of the slip', () => {
    open(slip({}))
    expect(screen.getByText('ERP chưa giải thích được phiếu này. Hỏi HR nếu bạn cần chi tiết.')).toBeTruthy()
    expect(screen.queryByRole('list')).toBeNull()
  })
})

describe('the net pay against the month before', () => {
  const january = slip({
    net: 23_950_000,
    earnings: [
      { label: 'Lương theo công', amount: 22_000_000 },
      { label: 'Phụ cấp ăn trưa', amount: 1_100_000 },
      { label: 'Tăng ca (miễn thuế)', amount: 300_000 },
      { label: 'Thưởng KPI', amount: 2_000_000 },
    ],
    deductions: [
      { label: 'Bảo hiểm', amount: 1_050_000 },
      { label: 'Thuế TNCN', amount: 400_000 },
    ],
  })
  const february = slip({
    month: '2027-02',
    from: '2027-02-01',
    to: '2027-02-28',
    net: 18_750_000,
    earnings: [
      { label: 'Lương theo công', amount: 21_000_000 },
      { label: 'Phụ cấp ăn trưa', amount: 1_050_000 },
      { label: 'Tăng ca (miễn thuế)', amount: 900_000 },
    ],
    deductions: [
      { label: 'Bảo hiểm', amount: 1_050_000 },
      { label: 'Thuế TNCN', amount: 150_000 },
      { label: 'Tạm ứng lương', amount: 3_000_000 },
    ],
  })
  const total = (change: ReturnType<typeof netChange>) => change?.lines.reduce((sum, line) => sum + line.amount, 0)

  it('names the three lines that moved it most and sums up the rest, above the steps', () => {
    open(february, january)
    const text = screen.getByText('So với tháng 01/2027: thực nhận giảm 5.200.000 ₫')
    expect([...text.nextElementSibling!.children].map(words)).toEqual([
      'Tạm ứng lương (trừ nhiều hơn) | -3.000.000 ₫',
      'Thưởng KPI | -2.000.000 ₫',
      'Lương theo công | -1.000.000 ₫',
      'Các khoản khác | +800.000 ₫',
    ])
  })

  it('adds up to the change of the net pay to the dong, with the slips of a month summed first', () => {
    const half = { ...february, net: 9_375_000, earnings: [{ label: 'Lương theo công', amount: 11_475_000.6 }], deductions: [{ label: 'Bảo hiểm', amount: 2_100_000.6 }] }
    const slips = [{ ...half, from: '2027-02-15' }, { ...half, to: '2027-02-14' }, january]
    const change = netChange(slips, '2027-02')
    expect(change).toMatchObject({ before: '2027-01', net: -5_200_000 })
    expect(change?.lines[0]).toEqual({ label: 'Bảo hiểm (trừ nhiều hơn)', amount: -3_150_002 })
    expect(total(change)).toBe(-5_200_000)
    open(...slips)
    expect(screen.getAllByText(/^So với/)).toHaveLength(1)
    // The other way round, a raise.
    const raise = netChange([{ ...january, month: '2028-01' }, { ...february, month: '2027-12' }], '2028-01')
    expect(raise).toMatchObject({ before: '2027-12', net: 5_200_000 })
    expect(raise?.lines[0]).toEqual({ label: 'Tạm ứng lương (trừ ít hơn)', amount: 3_000_000 })
    expect(total(raise)).toBe(5_200_000)
  })

  it('reads a raise within a month as one, in that month and in the next', () => {
    const pay = (month: string, net: number, ...earnings: [string, number][]) =>
      slip({ month, from: `${month}-01`, net, earnings: earnings.map(([label, amount]) => ({ label, amount })) })
    const slips = [
      pay('2027-03', 12_730_000, ['Lương theo công', 12_000_000], ['Phụ cấp ăn trưa', 730_000]),
      pay('2027-02', 11_730_000, ['Lương theo công', 6_000_000], ['Phụ cấp ăn trưa', 365_000], ['Lương theo công (mức lương cũ)', 5_000_000], ['Phụ cấp ăn trưa (mức lương cũ)', 365_000]),
      pay('2027-01', 10_730_000, ['Lương theo công', 10_000_000], ['Phụ cấp ăn trưa', 730_000]),
    ]
    for (const month of ['2027-02', '2027-03']) expect(netChange(slips, month)?.lines).toEqual([{ label: 'Lương theo công', amount: 1_000_000 }])
  })

  it('says nothing changed, and compares nothing when the month before is missing', () => {
    open({ ...january, month: '2027-02' }, january)
    expect(screen.getByText('So với tháng 01/2027: thực nhận không đổi').nextElementSibling).toBeNull()
    cleanup()
    open({ ...february, month: '2027-03' }, january)
    expect(screen.queryByText(/^So với/)).toBeNull()
  })
})
