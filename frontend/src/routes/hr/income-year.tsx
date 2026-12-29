import { useState } from 'react'
import { SERIES_FILL, cn, formatVnd, share } from '@vet/ui'
import { monthInText, monthLabel } from '../../lib/hr-api'

/** What a month brought: the net pay of its payslips (null: a payslip without that figure, which is not 0) and the KPI paid apart. */
export interface MonthPay {
  month: string
  salary: number | null
  kpi: number
}

const MONTHS = ['01', '02', '03', '04', '05', '06', '07', '08', '09', '10', '11', '12']
const total = ({ salary, kpi }: MonthPay): number => (salary ?? 0) + kpi

function payText({ salary, kpi }: MonthPay): string {
  const paid = salary === null ? 'chưa có số' : formatVnd(salary)
  if (!kpi) return paid
  return `lương ${paid} + KPI ${formatVnd(kpi)}${salary === null ? '' : ` = ${formatVnd(salary + kpi)}`}`
}

/**
 * The year on top of its payslips: the total and a column for each month, the KPI paid apart stacked in its own colour.
 * `ColumnChart` of `@vet/ui` has one series and tells its values to a mouse only. Here the columns are radio buttons, so
 * a tap, the arrow keys and a screen reader each get the value of a month.
 */
export function IncomeYear({ year, months }: { year: string; months: MonthPay[] }) {
  const [picked, setPicked] = useState<string | null>(null)
  const [over, setOver] = useState<string | null>(null)
  // The last thing done wins: an arrow key pressed while the mouse rests on another column.
  const pick = (month: string) => {
    setPicked(month)
    setOver(null)
  }
  const shown = months.find(({ month }) => month === (over ?? picked))
  const salary = months.reduce((sum, month) => sum + (month.salary ?? 0), 0)
  const kpi = months.reduce((sum, month) => sum + month.kpi, 0)
  const max = Math.max(...months.map(total))
  const missing = months.filter((month) => month.salary === null).map(({ month }) => monthInText(month))
  return (
    <section aria-label={`Thu nhập năm ${year}`} className="flex min-w-0 flex-col gap-3 rounded-card border border-line bg-surface px-4 py-4">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
        <p className="m-0 flex flex-col gap-0.5">
          <span className="text-[13px] text-muted">{`Tổng thực nhận theo phiếu lương năm ${year} (${months.length} tháng)`}</span>
          <strong className="text-[26px] font-semibold leading-tight tabular-nums">{formatVnd(salary + kpi)}</strong>
        </p>
        {kpi ? (
          <dl className="m-0 flex flex-wrap gap-x-5 gap-y-1 text-[13px]">
            <Part label="Lương" value={salary} fill={SERIES_FILL[1]} />
            <Part label="KPI trả riêng" value={kpi} fill={SERIES_FILL[3]} />
          </dl>
        ) : null}
      </div>
      {missing.length ? <p className="m-0 text-[13px] text-warn">{`Chưa gồm lương ${missing.join(', ')}: phiếu chưa có số thực nhận.`}</p> : null}
      <p className={cn('m-0 text-[13px] tabular-nums', kpi ? 'mobile:min-h-10' : '', shown ? 'text-fg' : 'text-muted')}>
        {shown ? `${monthLabel(shown.month)}: ${payText(shown)}` : 'Chọn một cột để xem số của tháng đó.'}
      </p>
      <fieldset className="m-0 flex min-w-0 border-0 p-0">
        <legend className="sr-only">{`Thực nhận từng tháng năm ${year}`}</legend>
        {MONTHS.map((number) => {
          const pay = months.find(({ month }) => month === `${year}-${number}`)
          const on = pay !== undefined && pay === shown
          const tick = <span aria-hidden className={cn('py-1 text-center text-[12px] tabular-nums', on ? 'font-medium text-fg' : 'text-muted')}>{Number(number)}</span>
          if (!pay)
            return (
              <span key={number} className="flex flex-1 flex-col">
                <span className="h-28 border-b border-line" />
                {tick}
              </span>
            )
          return (
            <label
              key={number}
              onPointerEnter={(event) => event.pointerType === 'mouse' && setOver(pay.month)}
              onPointerLeave={() => setOver(null)}
              className={cn(
                'relative flex flex-1 cursor-pointer flex-col rounded-[4px] has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-ring',
                on && 'bg-selected',
              )}
            >
              <input
                type="radio"
                name={`income-${year}`}
                className="sr-only"
                aria-label={`${monthLabel(pay.month)}: ${payText(pay)}`}
                checked={picked === pay.month}
                onChange={() => pick(pay.month)}
                onFocus={() => pick(pay.month)}
              />
              <span aria-hidden className="flex h-28 flex-col items-center justify-end gap-0.5 border-b border-line px-[3px]">
                {pay.kpi > 0 ? <span className={cn('w-full max-w-7 rounded-t-[4px]', SERIES_FILL[3])} style={{ height: share(pay.kpi, max) }} /> : null}
                {(pay.salary ?? 0) > 0 ? (
                  <span className={cn('w-full max-w-7', !pay.kpi && 'rounded-t-[4px]', SERIES_FILL[1])} style={{ height: share(pay.salary ?? 0, max) }} />
                ) : null}
              </span>
              {tick}
            </label>
          )
        })}
      </fieldset>
    </section>
  )
}

function Part({ label, value, fill }: { label: string; value: number; fill: string }) {
  return (
    <div className="flex items-center gap-1.5">
      <dt className="flex items-center gap-1.5 text-fg-2">
        <span aria-hidden className={cn('size-2.5 rounded-[3px]', fill)} />
        {label}
      </dt>
      <dd className="m-0 font-medium tabular-nums">{formatVnd(value)}</dd>
    </div>
  )
}
