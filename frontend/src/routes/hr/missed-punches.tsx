import { Link } from 'react-router-dom'
import { Notice } from '@vet/ui'
import { dayText, slotText } from '../../lib/checkin'
import { HR_PATH, dayRequestPath } from '../../lib/hr-api'
import type { DaySlot } from '../../types/hr'

const LINK = 'inline-flex min-h-11 items-center font-medium text-accent-text underline underline-offset-2'

/** The punches a day lacks, with the two requests that settle it, each opened on that day and on the half that lacks them. */
export function MissedPunches({ day, today = false, slots }: { day: string; today?: boolean; slots: DaySlot[] }) {
  if (!slots.length) return null
  const mornings = slots.filter((slot) => slot.startsWith('morning')).length
  const session = mornings === slots.length ? 'Sáng' : mornings ? 'Cả ngày' : 'Chiều'
  const [year = 0, month = 1, date = 1] = day.split('-').map(Number)
  return (
    <Notice tone="warn" title={today ? 'Hôm nay còn thiếu lượt chấm công' : `${dayText(new Date(year, month - 1, date))} còn thiếu lượt chấm công`}>
      {`Chưa được tính: ${slots.map(slotText).join(', ')}. Nếu bạn đã đi làm, hãy gửi đơn Giải trình công. Nếu bạn nghỉ, hãy gửi đơn xin nghỉ.`}
      <span className="mt-1 flex flex-wrap gap-x-5">
        <Link className={LINK} to={dayRequestPath(day, { type: 'Giải trình công', session, annual: false })}>
          Gửi Giải trình công
        </Link>
        <Link className={LINK} to={HR_PATH.newRequest}>
          Gửi đơn xin nghỉ
        </Link>
      </span>
    </Notice>
  )
}
