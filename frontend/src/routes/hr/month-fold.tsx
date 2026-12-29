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
 * the payslip under it says that, unless the month has several). `open` is how it starts; what the person opened stays open
 * after a successful refresh only.
 */
export function MonthFold({
  month,
  open,
  net,
  kpi = 0,
  several = false,
  state,
  children,
}: {
  month: string
  open: boolean
  /** Null: no figure, which is not 0. */
  net: number | null
  /** KPI paid apart from the salary, written beside the net pay and never added to it. */
  kpi?: number
  /** More than one payslip: none of them says the net pay of the month, so it stays while the month is open. */
  several?: boolean
  /** Inside the heading, so inline content only. */
  state?: ReactNode
  children: ReactNode
}) {
  const [start] = useState(open)
  return (
    <section aria-label={monthLabel(month)} className="min-w-0 border-t border-divider first:border-t-0">
      <details open={start} className="group/month">
        <summary className="flex min-h-12 cursor-pointer list-none items-center gap-x-3 px-4 py-2 hover:bg-selected focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring [&::-webkit-details-marker]:hidden">
          <Chevron className="group-open/month:rotate-90" />
          {/* a summary takes a heading as its own child, not inside a span */}
          <h2 className="m-0 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-0.5 text-[14px] font-medium">
            <span className="whitespace-nowrap">{monthLabel(month)}</span>
            {state}
          </h2>
          <span className={cn('ml-auto flex shrink-0 flex-col items-end tabular-nums', !several && 'group-open/month:hidden')}>
            <strong className="text-[14px] font-semibold">{net === null ? '—' : formatVnd(net)}</strong>
            {kpi ? <span className="text-[12.5px] text-muted group-open/month:hidden">{`KPI ${formatVnd(kpi)}`}</span> : null}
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
