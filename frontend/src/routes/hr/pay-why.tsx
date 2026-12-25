import type { ReactNode } from 'react'
import { addDays, formatNumber, formatVnd } from '@vet/ui'
import { monthInText } from '../../lib/hr-api'
import type { IncomePayslip, PayWhyExplained, PayWhyStep } from '../../types/hr'

// As the folded lines of the slip in `my-2026-pay`: the two rows stand under each other and open the same way.
const SUMMARY =
  'flex min-h-11 cursor-pointer list-none items-center gap-2 rounded-card border border-line px-3 text-fg-2 hover:bg-selected focus-visible:outline-2 focus-visible:outline-ring [&::-webkit-details-marker]:hidden'

function Chevron() {
  return (
    <svg aria-hidden="true" viewBox="0 0 16 16" width="16" height="16" className="shrink-0 transition-transform group-open:rotate-90">
      <path d="M6 3.5 10.5 8 6 12.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

/** "Vì sao ra số này" of one slip: the change since the month before (`netChange`), then how each figure was reached. */
export function PayWhy({ slip, change }: { slip: IncomePayslip; change: NetChange | null }) {
  return (
    <details className="group text-[13.5px]">
      <summary className={SUMMARY}>
        <Chevron />
        Vì sao ra số này
      </summary>
      <div className="mt-2 flex flex-col gap-3">
        {change ? <Compared {...change} /> : null}
        {slip.why ? (
          // Safari does not read a list without markers as a list unless it has the role.
          <ol role="list" aria-label="Cách tính từng khoản" className="m-0 flex list-none flex-col p-0">
            {slip.why.map((step, index, steps) => (
              <Step key={`${step.step}-${index}`} step={step} next={steps[index + 1]?.step} />
            ))}
          </ol>
        ) : (
          <p className="m-0">ERP chưa giải thích được phiếu này. Hỏi HR nếu bạn cần chi tiết.</p>
        )}
      </div>
    </details>
  )
}

const TITLE: Record<Exclude<PayWhyStep['step'], 'line'>, string> = {
  days: 'Công',
  old_wage: 'Lương theo công (mức lương cũ)',
  wage: 'Lương theo công',
  old_lunch: 'Ăn trưa (mức lương cũ)',
  lunch: 'Ăn trưa',
  gross: 'Tổng thu nhập',
  insurance: 'Bảo hiểm',
  taxable: 'Thu nhập tính thuế',
  tax: 'Thuế TNCN',
  withholding: 'Thuế TNCN',
  net: 'Thực nhận',
}

function Step({ step, next }: { step: PayWhyStep; next?: PayWhyStep['step'] }) {
  return (
    <li className="flex flex-col gap-1 border-t border-divider py-2 first:border-t-0">
      <Line
        label={step.step === 'line' ? step.label : TITLE[step.step]}
        value={step.step === 'days' ? `${formatNumber(step.amount)} công` : formatVnd(step.amount)}
        strong={step.step === 'gross' || step.step === 'net'}
      />
      {step.explained ? <How step={step} next={next} /> : <Note>Khoản này có điều chỉnh riêng, hỏi HR nếu bạn cần chi tiết.</Note>}
    </li>
  )
}

// The no-break space keeps a number and its unit on one line of a sentence.
const money = (amount: number): string => formatVnd(amount).replace(' ', '\u00a0')
const workdays = (days: number): string => `${formatNumber(days)}\u00a0công`
const percent = (rate: number): string => `${formatNumber(rate * 100)}%`

const LESS = {
  overtime: 'tăng ca miễn thuế',
  lunch: 'ăn trưa miễn thuế',
  insurance: 'bảo hiểm',
  self: 'giảm trừ bản thân',
}

/** What a step says under its title; nothing for a sum and for a line shown as it stands. `next`: the step after it. */
function How({ step, next }: { step: PayWhyExplained; next?: PayWhyStep['step'] }) {
  switch (step.step) {
    case 'days':
      return <Note>{daysText(step)}</Note>
    case 'old_wage':
    case 'wage':
    case 'old_lunch':
    case 'lunch':
      return <Note>{`${money(step.monthly)} ÷ ${workdays(step.standard)} × ${workdays(step.days)}.`}</Note>
    case 'insurance':
      return <Note>{step.insured ? insuredText(step) : uninsuredText(step)}</Note>
    case 'taxable':
      return (
        <>
          <Note>Tổng thu nhập trừ:</Note>
          <Lines
            lines={step.less.map((item) => ({
              label: item.code === 'dependants' ? `giảm trừ ${item.count} người phụ thuộc` : LESS[item.code],
              amount: item.amount,
            }))}
          />
          {next === 'tax' ? null : <Note>Không còn phần phải tính thuế, nên thuế bằng 0.</Note>}
        </>
      )
    case 'tax': {
      const [only, ...others] = step.brackets
      if (only && !others.length) return <Note>{`${money(only.part)} × ${percent(only.rate)}.`}</Note>
      return (
        <Lines
          lines={step.brackets.map(({ part, rate, amount }, index) => ({
            label: `${index ? `phần tiếp theo ${money(part)}` : `${money(part)} đầu`} × ${percent(rate)}`,
            amount,
          }))}
        />
      )
    }
    case 'withholding':
      return <Note>{withheldText(step)}</Note>
    case 'net':
      return step.deducted ? <Note>{`Tổng thu nhập trừ tổng khấu trừ ${money(step.deducted)}.`}</Note> : null
    case 'gross':
    case 'line':
      return null
  }
}

function daysText({ amount, standard, month, old }: Extract<PayWhyExplained, { step: 'days' }>): string {
  const paid = `Tính ${formatNumber(amount)} trên ${workdays(standard)} chuẩn`
  const text = standard === month ? `${paid}.` : `${paid} theo vị trí. Công chuẩn của tháng là ${formatNumber(month)}.`
  return old ? `${text} ${workdays(old)} theo mức lương cũ, ${workdays(amount - old)} theo mức lương mới.` : text
}

function insuredText({ wage, funds }: Extract<PayWhyExplained, { insured: true }>): string {
  const takenOn = (base: number) =>
    funds
      .filter((fund) => fund.wage === base)
      .map(({ fund, rate }) => `${fund} ${percent(rate)}`)
      .join(', ')
  const bases = [...new Set(funds.map((fund) => fund.wage))]
  if (bases.every((base) => base === wage)) return `Tính trên mức đóng ${money(wage)}: ${takenOn(wage)}.`
  const each = bases.map((base) => `${takenOn(base)} tính trên ${base === wage ? 'mức đóng' : `mức trần ${money(base)}`}.`)
  return `Mức đóng ${money(wage)}. ${each.join(' ')}`
}

function uninsuredText({ reason, from_days }: Extract<PayWhyExplained, { insured: false }>): string {
  if (reason === 'contract') return 'Tháng này không đóng bảo hiểm vì chưa có hợp đồng chính thức.'
  if (reason === 'days') return `Tháng này không đóng bảo hiểm vì có từ ${from_days} ngày làm việc trở lên không hưởng lương.`
  return 'Tháng này không đóng bảo hiểm.'
}

function withheldText({ base, overtime, rate, threshold, reason }: Extract<PayWhyExplained, { step: 'withholding' }>): string {
  if (reason === 'commitment') return 'Đã có cam kết nên không khấu trừ.'
  const text = reason === 'below' ? `Khoản trả dưới ${money(threshold)} nên không khấu trừ.` : `Khấu trừ ${percent(rate)} vì chưa có hợp đồng từ 3 tháng.`
  return overtime ? `${text} Tính trên ${money(base)}, không gồm tăng ca miễn thuế.` : text
}

// ---------------------------------------------------------------- the month before

export interface NetChange {
  /** The month before, `YYYY-MM`. */
  before: string
  net: number
  /** What moved the net pay most, then the rest: together they are `net`. */
  lines: Amount[]
}

const MOST = 3

/** How the net pay of `month` differs from the month before, from the slips' own amounts; null when `slips` has none of the
 *  month before. A deduction counts for what it takes from the net pay, so one that grew is a minus. */
export function netChange(slips: IncomePayslip[], month: string): NetChange | null {
  const before = addDays(`${month}-01`, -1).slice(0, 7)
  if (!slips.some((slip) => slip.month === before)) return null
  let net = 0
  const moved = new Map<string, Amount & { taken: boolean }>()
  for (const slip of slips) {
    const sign = slip.month === month ? 1 : slip.month === before ? -1 : 0
    const add = (label: string, amount: number, taken: boolean) => {
      const key = `${taken} ${label}`
      moved.set(key, { label, taken, amount: (moved.get(key)?.amount ?? 0) + amount })
    }
    net += sign * Math.round(slip.net)
    for (const { label, amount } of slip.earnings) add(label, sign * Math.round(amount), false)
    for (const { label, amount } of slip.deductions) add(label, -sign * Math.round(amount), true)
  }
  const most = [...moved.values()]
    .filter((line) => line.amount)
    .sort((a, b) => Math.abs(b.amount) - Math.abs(a.amount))
    .slice(0, MOST)
  const rest = most.reduce((left, line) => left - line.amount, net)
  return {
    before,
    net,
    lines: [
      ...most.map(({ label, amount, taken }) => ({ label: taken ? `${label} (trừ ${amount < 0 ? 'nhiều' : 'ít'} hơn)` : label, amount })),
      ...(rest ? [{ label: 'Các khoản khác', amount: rest }] : []),
    ],
  }
}

function Compared({ before, net, lines }: NetChange) {
  return (
    <div className="flex flex-col gap-1">
      <p className="m-0">{`So với ${monthInText(before)}: thực nhận ${net ? `${net > 0 ? 'tăng' : 'giảm'} ${money(Math.abs(net))}` : 'không đổi'}`}</p>
      {lines.length ? <Lines lines={lines} signed /> : null}
    </div>
  )
}

// ---------------------------------------------------------------- the pieces

interface Amount {
  label: string
  amount: number
}

function Lines({ lines, signed = false }: { lines: Amount[]; signed?: boolean }) {
  return (
    <ul className="m-0 flex list-none flex-col gap-0.5 p-0 pl-3 text-[13px] text-fg-2">
      {lines.map(({ label, amount }) => (
        <li key={label}>
          <Line label={label} value={`${signed && amount > 0 ? '+' : ''}${formatVnd(amount)}`} />
        </li>
      ))}
    </ul>
  )
}

function Line({ label, value, strong = false }: { label: string; value: string; strong?: boolean }) {
  return (
    <div className={`flex items-baseline justify-between gap-4 ${strong ? 'font-semibold' : ''}`}>
      <span className="min-w-0 [overflow-wrap:anywhere]">{label}</span>
      <span className="shrink-0 whitespace-nowrap text-right tabular-nums">{value}</span>
    </div>
  )
}

function Note({ children }: { children: ReactNode }) {
  return <p className="m-0 text-[13px] text-fg-2">{children}</p>
}
