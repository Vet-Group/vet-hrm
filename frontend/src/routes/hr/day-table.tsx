import { useEffect, useRef } from 'react'
import { formatDate, formatNumber } from '@vet/ui'
import type { WorkdayDay } from '../../types/hr'
import { DayDetail } from './day-detail'
import { TABLE, TH } from './table'

/** A cell beside the 44 px button of its row. */
const CELL = 'px-4 py-0.5 mobile:px-2'

const DAY_FLAG_LABEL: [keyof WorkdayDay, string][] = [
  ['holiday', 'Ngày lễ'],
  ['late', 'Đi trễ'],
  ['early', 'Về sớm'],
  ['forgot_out', 'Quên chấm ra'],
  ['wrong_location', 'Sai vị trí'],
  ['no_credit', 'Có buổi không tính công'],
  ['no_punch', 'Không có lần chấm công'],
  ['uncounted', 'Chưa tính công'],
  ['leave', 'Nghỉ theo đơn'],
]

/** What is said of a day besides its công. */
export function dayFlags(day: WorkdayDay): string[] {
  const flags = DAY_FLAG_LABEL.filter(([key]) => day[key]).map(([, label]) => label)
  return day.request_cong > 0 ? [...flags, 'Có công đơn'] : flags
}

/** The day rows of a month: the points of each session, the credit of requests, and what is said of the day under its
 *  date. A date is a button that opens the day under its row; `open` is the one opened. */
export function DayRows({ days, label, open, onOpen }: { days: WorkdayDay[]; label: string; open: string | null; onOpen: (date: string | null) => void }) {
  const num = `${TH} mobile:px-2 text-right`
  return (
    <table aria-label={label} className={TABLE}>
      <thead>
        <tr>
          <th className={`${TH} mobile:px-2`}>Ngày</th>
          <th className={num}>Sáng</th>
          <th className={num}>Chiều</th>
          <th className={`${num} whitespace-nowrap`}>Đơn từ</th>
          <th className={num}>Tính</th>
        </tr>
      </thead>
      <tbody>
        {days.map((day) => (
          <DayRow key={day.date ?? ''} day={day} open={day.date !== null && day.date === open} onOpen={onOpen} />
        ))}
      </tbody>
    </table>
  )
}

function DayRow({ day, open, onOpen }: { day: WorkdayDay; open: boolean; onOpen: (date: string | null) => void }) {
  const flags = dayFlags(day)
  const row = useRef<HTMLTableRowElement>(null)
  // A link to one day (`?day=`) opens the month at that day, clear of the shell's sticky header.
  const linked = useRef(open)
  useEffect(() => {
    if (linked.current) row.current?.scrollIntoView?.({ block: 'center' })
  }, [])
  const num = `${CELL} text-right tabular-nums`
  return (
    <>
      <tr ref={row} className="border-t border-divider">
        <td className={CELL}>
          <button type="button" aria-expanded={open} onClick={() => onOpen(open ? null : day.date)} className="flex min-h-11 w-full flex-col py-1 items-start justify-center text-left text-fg">
            <span className="underline underline-offset-2">{day.date ? formatDate(day.date) : '—'}</span>
            {day.short ? <span className="text-[12.5px] font-medium text-warn">Chưa đủ công</span> : null}
            {flags.length ? <span className="text-[12.5px] text-muted">{flags.join(' · ')}</span> : null}
          </button>
        </td>
        <td className={num}>{formatNumber(day.morning)}</td>
        <td className={num}>{formatNumber(day.afternoon)}</td>
        <td className={num}>{formatNumber(day.request_cong)}</td>
        <td className={`${num} font-medium`}>{formatNumber(day.day_final)}</td>
      </tr>
      {open && day.date ? (
        <tr>
          <td colSpan={5} className="px-4 pb-4 pt-1 mobile:px-2">
            <DayDetail date={day.date} counted={day.uncounted ? null : day.day_final} />
          </td>
        </tr>
      ) : null}
    </>
  )
}
