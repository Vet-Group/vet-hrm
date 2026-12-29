import { useState, type ReactNode } from 'react'
import { cn, formatVnd } from '@vet/ui'
import { monthLabel } from '../../lib/hr-api'

export function Chevron({ className }: { className: string }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 16 16" width="16" height="16" className={cn('shrink-0 transition-transform motion-reduce:transition-none', className)}>
      <path d="M6 3.5 10.5 8 6 12.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

/**
 * One month of "Thu nhập" as a row that opens in place: the month, its state and, while it is closed, its net pay (open,
 * the payslip under it says that). `open` is how it starts; from then on the person decides, also after a reload.
 */
export function MonthFold({
  month,
  open,
  net,
  kpi = 0,
  state,
  children,
}: {
  month: string
  open: boolean
  /** Null: no figure, which is not 0. */
  net: number | null
  /** KPI paid apart from the salary, written beside the net pay and never added to it. */
  kpi?: number
  state?: ReactNode
  children: ReactNode
}) {
  const [start] = useState(open)
  return (
    <section aria-label={monthLabel(month)} className="min-w-0 border-t border-divider first:border-t-0">
      <details open={start} className="group/month">
        <summary className="flex min-h-12 cursor-pointer list-none items-center gap-x-3 px-4 py-2 hover:bg-selected focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring [&::-webkit-details-marker]:hidden">
          <Chevron className="group-open/month:rotate-90" />
          <span className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-0.5">
            <h2 className="m-0 whitespace-nowrap text-[14px] font-medium">{monthLabel(month)}</h2>
            {state}
          </span>
          <span className="ml-auto flex shrink-0 flex-col items-end tabular-nums group-open/month:hidden">
            <strong className="text-[14px] font-semibold">{net === null ? '—' : formatVnd(net)}</strong>
            {kpi ? <span className="text-[12.5px] text-muted">{`KPI ${formatVnd(kpi)}`}</span> : null}
          </span>
        </summary>
        <div className="flex min-w-0 flex-col gap-3 px-4 pb-4 pt-1">{children}</div>
      </details>
    </section>
  )
}

/** The months of a year in one card. */
export function MonthList({ children }: { children: ReactNode }) {
  return <div className="min-w-0 overflow-hidden rounded-card border border-line bg-surface">{children}</div>
}
