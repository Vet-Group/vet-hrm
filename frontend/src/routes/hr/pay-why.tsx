import type { ReactNode } from 'react'
import { addDays, formatNumber, formatVnd } from '@vet/ui'
import { monthInText } from '../../lib/hr-api'
import type { IncomePayslip, PayWhyExplained, PayWhyStep } from '../../types/hr'
import { Fold, Row } from './my-2026-pay'

/** The workdays the pay of a slip follows, not the payment days hrms counts; nothing when they are not known. */
export function PaidDays({ slip }: { slip: IncomePayslip }) {
  const days = slip.why?.find((step) => step.step === 'days')
  return days ? <Row label="Công tính lương" value={`${formatNumber(days.amount)} công`} /> : null
}

/** "Vì sao ra số này" of one slip: the change since the month before (`netChange`), then how each figure was reached. */
export function PayWhy({ slip, change }: { slip: IncomePayslip; change: NetChange | null }) {
  return (
    <Fold title="Vì sao ra số này">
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
    </Fold>
  )
}

// How the lines of the older salary row end, here and in `vet_hrm/payslip_labels.py`.
const OLD_PAY = ' (mức lương cũ)'

const TITLE: Record<Exclude<PayWhyStep['step'], 'line'>, string> = {
  days: 'Công',
  old_wage: `Lương theo công${OLD_PAY}`,
  wage: 'Lương theo công',
  old_lunch: `Phụ cấp ăn trưa${OLD_PAY}`,
  lunch: 'Phụ cấp ăn trưa',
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
      {step.explained ? <How step={step} next={next} /> : <Note>ERP chưa giải thích được khoản này. Hỏi HR nếu bạn cần chi tiết.</Note>}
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
          <Note>Chỉ để tính thuế, không trừ vào lương. Bằng tổng thu nhập trừ:</Note>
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

function daysText({ amount, standard, month, old, full }: Extract<PayWhyExplained, { step: 'days' }>): string {
  const paid = `Tính ${formatNumber(amount)} trên ${workdays(standard)} chuẩn`
  const text = `${standard === month ? `${paid}.` : `${paid} theo vị trí. Công chuẩn của tháng là ${formatNumber(month)}.`}${full ? ' Hưởng đủ công chuẩn, không theo chấm công.' : ''}`
  return old ? `${text} ${workdays(old)} theo mức lương cũ, ${workdays(amount - old)} theo mức lương mới.` : text
}

function insuredText({ wage, funds }: Extract<PayWhyExplained, { insured: true }>): string {
  const takenOn = (base: number) =>
    funds
      .filter((fund) => fund.wage === base)
      .map(({ fund, rate }) => `${fund} ${percent(rate)}`)
      .join(', ')
  const bases = [...new Set(funds.map((fund) => fund.wage))]
  const each = bases.map((base) => `${takenOn(base)} tính trên ${base === wage ? 'mức đóng' : `mức trần ${money(base)}`}.`).join(' ')
  if (wage === null) return each
  return bases.every((base) => base === wage) ? `Tính trên mức đóng ${money(wage)}: ${takenOn(wage)}.` : `Mức đóng ${money(wage)}. ${each}`
}

function uninsuredText({ reason, from_days }: Extract<PayWhyExplained, { insured: false }>): string {
  if (reason === 'contract') return 'Tháng này không đóng bảo hiểm vì chưa có hợp đồng chính thức.'
  if (reason === 'days') return `Tháng này không đóng bảo hiểm vì có từ ${from_days} ngày làm việc trở lên không tính công.`
  return 'Tháng này không đóng bảo hiểm.'
}

function withheldText({ base, overtime, rate, threshold, reason }: Extract<PayWhyExplained, { step: 'withholding' }>): string {
  if (reason === 'commitment') return 'Đã có cam kết nên không khấu trừ.'
  const paid = `${money(base)}${overtime ? ' (không gồm tăng ca miễn thuế)' : ''}`
  if (reason === 'below') return `Khoản trả ${paid} dưới ${money(threshold)} nên không khấu trừ.`
  return `Khấu trừ ${percent(rate)} trên ${paid} vì chưa có hợp đồng lao động từ 3 tháng.`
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
 *  month before. A deduction counts for what it takes from the net pay, so one that grew is a minus. The two parts of a
 *  salary changed within a month are one line: apart, a raise would read as a cut of the wage. */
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
    for (const { label, amount } of slip.earnings) add(label.replace(OLD_PAY, ''), sign * Math.round(amount), false)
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
    <ul role="list" className="m-0 flex list-none flex-col gap-0.5 p-0 pl-3 text-[13px] text-fg-2">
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
