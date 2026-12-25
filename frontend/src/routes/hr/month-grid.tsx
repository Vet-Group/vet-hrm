import type { ReactNode } from 'react'
import { cn, todayInVietnam } from '@vet/ui'
import { WEEKDAYS, weeksOf } from '../../lib/calendar'

/** The look of one day, a button or a plain cell: the number of the day over a short word. 44px to touch. */
export const dayCell = (over?: string): string =>
  cn('flex min-h-12 w-full min-w-0 flex-col items-center justify-center rounded-control border border-transparent px-0.5 py-1 text-[14px] leading-tight text-fg tabular-nums', over)

/** A month as a table of weeks, Monday first. `day` draws what stands in the cell of a date; today is outlined. */
export function MonthGrid({ month, label, day }: { month: string; label: string; day: (date: string) => ReactNode }) {
  const today = todayInVietnam()
  return (
    <table aria-label={label} className="w-full table-fixed border-separate border-spacing-0.5 mobile:border-spacing-x-0">
      <thead>
        <tr>
          {WEEKDAYS.map(({ short, name }) => (
            <th key={short} scope="col" abbr={name} className="pb-1 text-center text-[12px] font-medium text-muted">
              {short}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {weeksOf(month).map((week, index) => (
          <tr key={index}>
            {week.map((date, at) => (
              <td key={at} aria-current={date === today ? 'date' : undefined} className={cn('p-0 align-top', date === today && 'rounded-control outline outline-1 outline-line-strong')}>
                {date ? day(date) : null}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}
