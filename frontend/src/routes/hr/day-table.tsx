import { formatDate, formatNumber } from '@vet/ui'
import type { WorkdayDay } from '../../types/hr'
import { TABLE, TD, TH } from './table'

const DAY_FLAG_LABEL: [keyof WorkdayDay, string][] = [
  ['holiday', 'Ngày lễ'],
  ['late', 'Đi trễ'],
  ['early', 'Về sớm'],
  ['forgot_out', 'Quên chấm ra'],
  ['wrong_location', 'Sai vị trí'],
  ['no_credit', 'Không tính công'],
]

/** The day rows of a month: the points of each session, the credit of requests, and a line of flags under the date. */
export function DayRows({ days, label }: { days: WorkdayDay[]; label: string }) {
  return (
    <div className="overflow-x-auto">
      <table aria-label={label} className={TABLE}>
        <thead>
          <tr>
            <th className={TH}>Ngày</th>
            <th className={`${TH} text-right`}>Sáng</th>
            <th className={`${TH} text-right`}>Chiều</th>
            <th className={`${TH} text-right`}>Đơn từ</th>
            <th className={`${TH} text-right`}>Tính</th>
          </tr>
        </thead>
        <tbody>
          {days.map((day) => (
            <DayRow key={day.date ?? ''} day={day} />
          ))}
        </tbody>
      </table>
    </div>
  )
}

function DayRow({ day }: { day: WorkdayDay }) {
  const flags = DAY_FLAG_LABEL.filter(([key]) => day[key]).map(([, label]) => label)
  if (day.request_cong > 0) flags.push('Có công đơn')
  const num = `${TD} text-right tabular-nums`
  return (
    <tr className="border-t border-divider">
      <td className={TD}>
        {day.date ? formatDate(day.date) : '—'}
        {flags.length ? <span className="block text-[12.5px] text-muted">{flags.join(' · ')}</span> : null}
      </td>
      <td className={num}>{formatNumber(day.morning)}</td>
      <td className={num}>{formatNumber(day.afternoon)}</td>
      <td className={num}>{formatNumber(day.request_cong)}</td>
      <td className={`${num} font-medium`}>{formatNumber(day.day_final)}</td>
    </tr>
  )
}
