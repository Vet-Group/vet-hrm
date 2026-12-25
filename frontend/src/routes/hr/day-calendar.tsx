import { useEffect, useMemo, useRef, type ReactNode } from 'react'
import { cn, formatDate, formatNumber } from '@vet/ui'
import { SUNDAY, daysOf, weekdayName, weekdayOf } from '../../lib/calendar'
import { useMyCalendar } from '../../lib/hr-api'
import type { WorkdayDay } from '../../types/hr'
import { DayDetail } from './day-detail'
import { dayFlags } from './day-table'
import { MonthGrid, dayCell } from './month-grid'

/**
 * The days of a month as a calendar: the công of each day under its number, a mark on a day that counts less than it can,
 * the holidays and the days a request still covers. `total` and the day that is opened stand beside the calendar; on a
 * phone they are over it and under it.
 */
export function DayCalendar({ month, days, label, open, onOpen, total }: { month: string; days: WorkdayDay[]; label: string; open: string | null; onOpen: (date: string | null) => void; total: ReactNode }) {
  const all = daysOf(month)
  const { data } = useMyCalendar(all[0] ?? '', all.at(-1) ?? '')
  const rows = useMemo(() => new Map(days.map((day) => [day.date, day])), [days])
  const holidays = useMemo(() => new Map((data?.holidays ?? []).map(({ date, label: name }) => [date, name])), [data])
  const row = open ? rows.get(open) : undefined
  const detail = useRef<HTMLElement>(null)
  // On a phone the day opens under the calendar, out of view; beside it, this moves nothing.
  useEffect(() => {
    if (row?.date) detail.current?.scrollIntoView?.({ block: 'nearest' })
  }, [row?.date])
  return (
    <div className="grid grid-cols-[minmax(0,460px)_minmax(0,1fr)] grid-rows-[auto_1fr] items-start gap-4 mobile:grid-cols-1">
      <div className="col-start-2 min-w-0 mobile:col-start-1">{total}</div>
      <div className="col-start-1 row-span-2 row-start-1 rounded-card mobile:row-span-1 mobile:row-start-2 border border-line bg-surface p-3 mobile:p-2">
        <MonthGrid
          month={month}
          label={label}
          day={(date) => {
            const day = rows.get(date)
            const holiday = holidays.get(date) ?? (day?.holiday ? 'Ngày lễ' : undefined)
            const number = Number(date.slice(8))
            const asked = data?.mine.find((request) => request.from <= date && date <= request.to)
            const waiting = asked?.state === 'waiting'
            if (!day) {
              return (
                <span className={dayCell('text-muted')} title={holiday ?? (asked ? `Đơn ${asked.type}` : undefined)}>
                  {number}
                  <span className="text-[12px]">{holiday ? 'Lễ' : asked && weekdayOf(date) !== SUNDAY ? 'Đơn' : ''}</span>
                </span>
              )
            }
            const flags = dayFlags(day)
            const says = [...(day.uncounted ? [] : [`${formatNumber(day.day_final)} công`]), ...(day.short ? ['Chưa đủ công'] : []), ...flags, ...(asked ? [`Đơn ${asked.type}${waiting ? ' chờ duyệt' : ''}`] : [])]
            const opened = date === open
            return (
              <button
                type="button"
                aria-expanded={opened}
                aria-label={`${formatDate(date)}, ${weekdayName(date)}: ${says.join(' · ')}`}
                title={says.join(' · ')}
                onClick={() => onOpen(opened ? null : date)}
                className={dayCell(cn('relative cursor-pointer transition-colors hover:bg-selected', day.short && 'bg-warn-bg text-warn', opened && 'border-ink'))}
              >
                {number}
                <span className={cn('text-[12px]', !day.short && 'text-muted')}>{day.uncounted ? '…' : holiday && !day.day_final ? 'Lễ' : formatNumber(day.day_final)}</span>
                {/* A full dot: a short day nobody asked about. A ring: a request for the day waits. */}
                {waiting || day.short ? <span aria-hidden className={cn('absolute right-1 top-1 rounded-pill', waiting ? 'size-2 border-2 border-warn-dot' : 'size-1.5 bg-warn-dot')} /> : null}
              </button>
            )
          }}
        />
      </div>
      {row?.date ? (
        <section ref={detail} key={row.date} aria-label={`Ngày ${formatDate(row.date)}`} className="col-start-2 flex min-w-0 mobile:scroll-mb-20 animate-fade-in flex-col gap-3 rounded-card mobile:col-start-1 border border-line bg-surface px-4 py-3">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4">
            <h2 className="m-0 text-[14px] font-medium">{`${weekdayName(row.date)}, ${formatDate(row.date)}`}</h2>
            <span className="text-[14px] font-medium tabular-nums">{row.uncounted ? 'Chưa tính công' : `${formatNumber(row.day_final)} công`}</span>
          </div>
          {dayFlags(row).length ? <p className="m-0 text-[12.5px] text-muted">{dayFlags(row).join(' · ')}</p> : null}
          <DayDetail date={row.date} counted={row.uncounted ? null : row.day_final} />
        </section>
      ) : null}
    </div>
  )
}
