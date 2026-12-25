import { useMemo, useState } from 'react'
import { Button, cn, formatDate, todayInVietnam } from '@vet/ui'
import { SUNDAY, daysOf, monthOf, moveMonth, weekdayName, weekdayOf } from '../../lib/calendar'
import { monthLabel, useMyCalendar } from '../../lib/hr-api'
import type { MyCalendar } from '../../types/hr'
import { MonthGrid, dayCell } from './month-grid'

const STATE = { waiting: 'chờ duyệt', posting: 'đã duyệt', approved: 'đã duyệt' } as const

interface Mark {
  /** The short word under the number. */
  word?: string
  /** What the word means, for the name of the button. */
  says?: string
  off: boolean
}

function marksOf(calendar: MyCalendar | null): Map<string, Mark> {
  const marks = new Map<string, Mark>()
  for (const date of calendar?.half_saturdays ?? []) marks.set(date, { word: 'Sáng', says: 'chỉ làm buổi sáng', off: false })
  for (const { date, label } of calendar?.holidays ?? []) marks.set(date, { word: 'Lễ', says: label, off: true })
  return marks
}

/**
 * The calendar beside the date fields of a request: it shows the Sundays, the public holidays, the half Saturdays and
 * the days the person already asked for, and a press picks a day. With `range` a second, later day ends the range; a
 * third starts over. The date fields stay the way to type a date, and the server checks every day again.
 */
export function DayPicker({ from, to, range, onPick }: { from: string; to: string; range: boolean; onPick: (from: string, to: string) => void }) {
  const [month, setMonth] = useState(() => monthOf(from) ?? todayInVietnam().slice(0, 7))
  // A date typed in the field brings its month into view.
  const [seen, setSeen] = useState(from)
  if (from !== seen) {
    setSeen(from)
    setMonth(monthOf(from) ?? month)
  }
  const days = daysOf(month)
  const [first, last] = [days[0] ?? '', days.at(-1) ?? '']
  const { data } = useMyCalendar(first, last)
  const marks = useMemo(() => marksOf(data), [data])
  const end = to || from
  const holidays = (data?.holidays ?? []).filter(({ date }) => date >= first && date <= last)

  function pick(date: string) {
    if (range && from && end === from && date > from) onPick(from, date)
    else onPick(date, '')
  }

  return (
    <section aria-label="Lịch chọn ngày" className="flex flex-col gap-2 rounded-card border border-line bg-surface p-3 mobile:p-2">
      <div className="flex items-center justify-between">
        <Button size="icon" variant="ghost" aria-label="Tháng trước" onClick={() => setMonth(moveMonth(month, -1))}>
          ‹
        </Button>
        <span aria-live="polite" className="text-[14px] font-medium">
          {monthLabel(month)}
        </span>
        <Button size="icon" variant="ghost" aria-label="Tháng sau" onClick={() => setMonth(moveMonth(month, 1))}>
          ›
        </Button>
      </div>
      <MonthGrid
        month={month}
        label={monthLabel(month)}
        day={(date) => {
          const mark = marks.get(date)
          const asked = (data?.mine ?? []).filter((row) => row.from <= date && date <= row.to)
          const off = mark?.off || weekdayOf(date) === SUNDAY
          const edge = from !== '' && (date === from || date === end)
          const within = from !== '' && from <= date && date <= end
          const says = [mark?.says, ...asked.map((row) => `đã có đơn ${row.type}, ${STATE[row.state]}`)].filter(Boolean)
          return (
            <button
              type="button"
              aria-pressed={within}
              aria-label={`${formatDate(date)}, ${weekdayName(date)}${says.map((text) => `, ${text}`).join('')}`}
              onClick={() => pick(date)}
              className={dayCell(cn('cursor-pointer transition-colors hover:bg-selected', off && 'text-muted', within && 'border-line-strong bg-selected text-fg', edge && 'bg-ink font-semibold text-on-ink hover:bg-ink-hover'))}
            >
              {Number(date.slice(8))}
              <span className={cn('text-[12px] font-normal', edge ? 'text-on-ink' : 'text-muted')}>{asked.length ? 'Đơn' : (mark?.word ?? '')}</span>
            </button>
          )
        }}
      />
      {holidays.length ? <p className="m-0 text-[12.5px] text-muted">{holidays.map(({ date, label }) => `${date.slice(8)}/${date.slice(5, 7)} ${label}`).join(' · ')}</p> : null}
    </section>
  )
}
