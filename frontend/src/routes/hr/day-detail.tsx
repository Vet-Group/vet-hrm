import { Link } from 'react-router-dom'
import { Button, QueryState, formatDate, formatNumber } from '@vet/ui'
import { LOG_LABEL, VERDICT_LABEL } from '../../lib/checkin'
import { dayRequestPath, requestPath, useMyDay } from '../../lib/hr-api'
import type { DayReason, DaySession, DayVerdict, MyDay, WorkdayDay } from '../../types/hr'
import { StatusBadge } from './table'

const PUNCH_LABEL: Record<DayVerdict, string> = {
  ...VERDICT_LABEL,
  extra: 'Chấm thêm, không đổi công',
  not_counted: 'Được ghi là không tính công',
  no_effect: 'Không tính công chấm',
}

const OFF_TEXT: Record<NonNullable<MyDay['off']>, string> = {
  sunday: 'Chủ nhật không phải ngày làm việc.',
  holiday: 'Ngày lễ, công lễ được tính riêng.',
  not_employed: 'Ngày này nằm ngoài thời gian làm việc trong hồ sơ của bạn.',
}

const REQUEST_STATE = {
  waiting: { label: 'Chờ duyệt', tone: 'warn' },
  posting: { label: 'Đã duyệt, chờ HR ghi phép', tone: 'warn' },
  approved: { label: 'Đã duyệt', tone: 'success' },
} as const

function reasonText({ code, at, limit, out_from, type }: DayReason): string {
  switch (code) {
    case 'no_punch':
      return 'Không có lần chấm công.'
    case 'wrong_location':
      return `Lần chấm lúc ${at} ở ngoài văn phòng nên chưa được tính.`
    case 'not_counted':
      return `Lần chấm lúc ${at} được ghi là không tính công.`
    case 'window':
      return `Chấm lúc ${at}. Buổi này chấm vào muộn nhất ${limit}, từ ${out_from} mới là chấm ra.`
    case 'late':
      return `Vào lúc ${at}, giờ vào muộn nhất là ${limit}.`
    case 'early':
      return `Ra lúc ${at}, giờ ra sớm nhất là ${limit}.`
    case 'no_in':
      return 'Không có lần chấm vào.'
    case 'no_out':
      return 'Không có lần chấm ra.'
    case 'without_leave':
      return `Đơn ${type} đã duyệt không dùng phép năm nên chưa bù đủ công.`
    case 'replaced':
      return `Đơn ${type} đã duyệt được tính thay cho giờ chấm công.`
  }
}

/** Where the công of a day comes from when the engine has nothing to say of it. */
function unexplainedText(why: MyDay['why'], row: WorkdayDay): string {
  switch (why) {
    case 'lark':
      return `Số công ngày này được chép từ Lark: sáng ${formatNumber(row.morning)}, chiều ${formatNumber(row.afternoon)}, đơn từ ${formatNumber(row.request_cong)}. Nếu thấy chưa đúng, bạn báo HR.`
    case 'review':
      return 'Tháng này có lần chấm công đang chờ HR xem lại nên ERP chưa tính được công.'
    default:
      return 'ERP chưa tính được công cho ngày này. Bạn báo HR để kiểm tra.'
  }
}

/** One day of "Công của tôi" opened under its row: HR's note, its punches, why a session is short with the request that
 *  repairs it, and its requests. `row` is what the month shows of the day, from the last run. */
export function DayDetail({ date, row }: { date: string; row: WorkdayDay }) {
  const query = useMyDay(date)
  return <QueryState query={query}>{(day) => <Explained day={day} row={row} />}</QueryState>
}

const HEADING = 'm-0 text-[13px] font-medium'
const LINE = 'm-0 text-[13px]'

function Explained({ day, row }: { day: MyDay; row: WorkdayDay }) {
  const counted = row.uncounted ? null : row.day_final
  const missing = day.sessions.length > 0
  return (
    <div className="flex min-w-0 flex-col gap-4">
      {day.note ? <p className={`${LINE} whitespace-pre-line break-words font-medium`}>{day.note}</p> : null}
      {day.explained ? null : <p className={LINE}>{unexplainedText(day.why, row)}</p>}
      {day.off ? <p className={LINE}>{OFF_TEXT[day.off]}</p> : null}
      {day.closed && missing ? <p className={LINE}>Tháng này đã chốt công nên không gửi đơn được nữa. Báo HR nếu bạn thấy số công chưa đúng.</p> : null}
      {!day.closed && day.final !== null && day.final !== counted ? (
        <p className={LINE}>{`Lần tính công tới sẽ ghi ngày này ${formatNumber(day.final)} công.`}</p>
      ) : null}
      {day.sessions.map((session) => (
        <ShortSession key={session.session} date={day.date} session={session} closed={day.closed} />
      ))}
      {day.punches.length ? (
        <section className="flex flex-col gap-1">
          <h3 className={HEADING}>Các lần chấm công</h3>
          <ul aria-label="Các lần chấm công" className="m-0 flex list-none flex-col gap-1 p-0 text-[13px]">
            {day.punches.map((punch, index) => (
              <li key={`${punch.time}-${index}`} className="grid grid-cols-[3rem_2rem_minmax(0,1fr)] gap-x-2">
                <span className="tabular-nums">{punch.time.slice(11, 16)}</span>
                <span>{LOG_LABEL[punch.way]}</span>
                <span className="text-muted">{PUNCH_LABEL[punch.verdict]}</span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {day.requests.length ? (
        <section className="flex flex-col gap-1">
          <h3 className={HEADING}>Đơn của ngày này</h3>
          <ul aria-label="Đơn của ngày này" className="m-0 flex list-none flex-col p-0 text-[13px]">
            {day.requests.map((request, index) => (
              <li key={request.name ?? `${request.type}-${index}`} className="flex min-h-11 flex-wrap items-center gap-x-3 gap-y-1">
                {request.name ? (
                  <Link to={requestPath(request.name, true)} className="inline-flex min-h-11 items-center text-fg underline underline-offset-2">
                    {request.type}
                  </Link>
                ) : (
                  <span>{request.type}</span>
                )}
                {request.session ? <span className="text-muted">{request.session}</span> : null}
                <StatusBadge {...REQUEST_STATE[request.state]} />
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  )
}

function ShortSession({ date, session, closed }: { date: string; session: DaySession; closed: boolean }) {
  return (
    <section aria-label={`${session.session}, ${formatDate(date)}`} className="flex flex-col gap-1">
      <h3 className={HEADING}>{`${session.session}: ${formatNumber(session.cong)} trên ${formatNumber(session.full)} công`}</h3>
      {session.reasons.map((reason) => (
        <p key={reason.code} className={LINE}>
          {reasonText(reason)}
        </p>
      ))}
      {session.waiting.length ? <p className={LINE}>{`Đã có đơn ${session.waiting.join(', ')} cho buổi này, đang chờ xử lý.`}</p> : null}
      {closed || session.waiting.length ? null : session.offers.length ? (
        <ul aria-label={`Đơn có thể gửi cho ${session.session}`} className="m-0 mt-1 flex list-none flex-col gap-3 p-0">
          {session.offers.map((offer) => (
            <li key={offer.type} className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <Button size="touch" asChild>
                <Link to={dayRequestPath(date, offer)}>{`Gửi đơn ${offer.type}`}</Link>
              </Button>
              <span className="text-[13px] text-muted">
                {`Ngày này sẽ được ${formatNumber(offer.day_final)} công nếu đơn được duyệt${offer.leave_days ? `, trừ ${formatNumber(offer.leave_days)} ngày phép năm` : ''}.`}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className={LINE}>Không có loại đơn nào làm tăng công của buổi này.</p>
      )}
    </section>
  )
}
