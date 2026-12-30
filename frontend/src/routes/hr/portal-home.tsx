import { Link } from 'react-router-dom'
import { PageHeader, QueryState, cn, formatNumber } from '@vet/ui'
import { clockText, parseStamp } from '../../lib/checkin'
import { HR_PATH, LEAVE_NOT_OPENED, monthLabel, useMyHome } from '../../lib/hr-api'
import type { PortalHome } from '../../types/hr'
import { CheckinCard } from './checkin-card'
import { MissedPunches } from './missed-punches'
import { Empty, Panel } from './table'

/** "Chấm công": the check-in card, today's punches beside it (under it on a phone) and four summary cards, one more
 *  for a direct manager and one for whoever has requests to decide, each count the rows of the screen it opens. */
export function HrPortalHome() {
  const query = useMyHome()
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div className="mobile:sr-only">
        <PageHeader title="Chấm công" />
      </div>
      <QueryState query={query}>
        {(home) =>
          home.employee ? (
            <Home home={home} reload={query.reload} />
          ) : (
            // An account without an employee, or a left one: the card stays, its button disabled with the reason.
            <>
              <CheckinCard home={home} reload={query.reload} />
              <Cards home={home} />
            </>
          )
        }
      </QueryState>
    </div>
  )
}

function Home({ home, reload }: { home: PortalHome; reload: () => void }) {
  const punches = home.checkin?.punches ?? []
  const gap = home.checkin?.gap
  return (
    <>
      <div className="grid grid-cols-[minmax(0,440px)_minmax(0,1fr)] items-start gap-4 mobile:grid-cols-1">
        <CheckinCard home={home} reload={reload} />
        <section aria-label="Lượt chấm hôm nay" className="flex min-w-0 flex-col gap-2">
          {gap ? <MissedPunches day={gap.day} slots={gap.slots} /> : null}
          <h2 className="m-0 text-[14px] font-medium">{`Lượt chấm hôm nay (${punches.length})`}</h2>
          <Panel label="Lượt chấm hôm nay">
            {punches.length ? (
              <ul aria-label="Lượt chấm hôm nay" className="m-0 list-none p-0">
                {punches.map((punch) => (
                  <li key={punch.time} className="flex flex-wrap items-baseline justify-between gap-x-4 border-t border-divider px-4 py-3 first:border-t-0">
                    <span className="text-[13.5px] font-medium tabular-nums">{clockText(parseStamp(punch.time))}</span>
                    <span className="text-[12.5px] text-muted">{`${punch.log_type === 'IN' ? 'Vào' : 'Ra'} · ${punch.office_network ? 'Qua mạng văn phòng' : punch.location_ok ? 'Vị trí hợp lệ' : 'Vị trí không hợp lệ'}`}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <Empty>Hôm nay bạn chưa chấm công lần nào.</Empty>
            )}
          </Panel>
        </section>
      </div>
      <Cards home={home} />
    </>
  )
}

function Cards({ home }: { home: PortalHome }) {
  const cards = home.cards
  const toDecide = home.to_decide ? [{ label: 'Chờ bạn duyệt', value: formatNumber(home.to_decide), note: 'đơn', to: { pathname: HR_PATH.toDecide } }] : []
  const items = [...toDecide, ...(cards ? ownCards(cards) : [])]
  if (!items.length) return null
  return (
    <ul aria-label="Tóm tắt" className={cn('m-0 grid list-none gap-3 p-0 mobile:grid-cols-2', COLUMNS[items.length] ?? 'grid-cols-4')}>
      {items.map((item) => (
        <li key={item.label} className="min-w-0 mobile:last:odd:col-span-2">
          <Link
            to={item.to}
            className="flex min-h-11 flex-col gap-0.5 rounded-card border border-line bg-surface px-3 py-3 text-fg no-underline hover:bg-selected"
          >
            <span className="text-[12.5px] text-muted">{item.label}</span>
            <span className="text-[20px] font-semibold tabular-nums">{item.value}</span>
            <span className="text-[12.5px] text-muted">{item.note}</span>
          </Link>
        </li>
      ))}
    </ul>
  )
}

/** The cards on one row, six of them on two. */
const COLUMNS: Record<number, string> = { 5: 'grid-cols-5', 6: 'grid-cols-3' }

function ownCards(cards: NonNullable<PortalHome['cards']>) {
  return [
    {
      label: 'Công tháng này',
      value: cards.workdays.total === null ? '—' : formatNumber(cards.workdays.total),
      note: `công · ${monthLabel(cards.workdays.month)}`,
      to: { pathname: HR_PATH.myDays, search: `?month=${cards.workdays.month}` },
    },
    { label: 'Phép năm còn', value: cards.leave_left === null ? '—' : formatNumber(cards.leave_left), note: cards.leave_left === null ? LEAVE_NOT_OPENED : 'ngày', to: { pathname: HR_PATH.myLeave } },
    { label: 'Đơn đang chờ', value: formatNumber(cards.requests_waiting), note: 'đơn', to: { pathname: HR_PATH.myRequests, search: '?status=Pending' } },
    {
      label: 'Phiếu lương',
      value: cards.payslip.latest ? cards.payslip.latest.split('-').reverse().join('/') : '—',
      note: cards.payslip.latest ? 'tháng mới nhất' : 'chưa có phiếu',
      to: { pathname: HR_PATH.myIncome },
    },
    ...(cards.team ? [{ label: 'Lịch nghỉ của nhóm', value: formatNumber(cards.team), note: 'người', to: { pathname: HR_PATH.myTeam } }] : []),
  ]
}
