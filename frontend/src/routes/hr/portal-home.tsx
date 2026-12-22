import { Link } from 'react-router-dom'
import { PageHeader, QueryState, formatNumber } from '@vet/ui'
import { clockText, parseStamp } from '../../lib/checkin'
import { HR_PATH, LEAVE_NOT_OPENED, monthLabel, useMyHome } from '../../lib/hr-api'
import type { PortalHome } from '../../types/hr'
import { CheckinCard } from './checkin-card'
import { Empty, Panel } from './table'

/** "Chấm công": the check-in card, today's punches and five summary cards, each count the rows of the screen it opens. */
export function HrPortalHome() {
  const query = useMyHome()
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <PageHeader title="Chấm công" />
      <QueryState query={query}>
        {(home) =>
          home.employee ? (
            <Home home={home} reload={query.reload} />
          ) : (
            // An account without an employee, or a left one: the card stays, its button disabled with the reason.
            <CheckinCard home={home} reload={query.reload} />
          )
        }
      </QueryState>
    </div>
  )
}

function Home({ home, reload }: { home: PortalHome; reload: () => void }) {
  const punches = home.checkin?.punches ?? []
  return (
    <>
      <CheckinCard home={home} reload={reload} />
      <Cards home={home} />
      <section id="punches-today" aria-label="Lượt chấm hôm nay" className="flex min-w-0 flex-col gap-2">
        <h2 className="m-0 text-[14px] font-medium">{`Lượt chấm hôm nay (${punches.length})`}</h2>
        <Panel label="Lượt chấm hôm nay">
          {punches.length ? (
            <ul aria-label="Lượt chấm hôm nay" className="m-0 list-none p-0">
              {punches.map((punch) => (
                <li key={punch.time} className="flex flex-wrap items-baseline justify-between gap-x-4 border-t border-divider px-4 py-3 first:border-t-0">
                  <span className="text-[13.5px] font-medium tabular-nums">{clockText(parseStamp(punch.time))}</span>
                  <span className="text-[12.5px] text-muted">{`${punch.log_type === 'IN' ? 'Vào' : 'Ra'} · ${punch.location_ok ? 'Vị trí hợp lệ' : 'Vị trí không hợp lệ'}`}</span>
                </li>
              ))}
            </ul>
          ) : (
            <Empty>Hôm nay bạn chưa chấm công lần nào.</Empty>
          )}
        </Panel>
      </section>
    </>
  )
}

function Cards({ home }: { home: PortalHome }) {
  const cards = home.cards
  if (!cards) return null
  const items = [
    { label: 'Lượt chấm hôm nay', value: formatNumber(cards.punches), note: 'lượt', to: { pathname: HR_PATH.myHome, hash: '#punches-today' } },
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
      value: formatNumber(cards.payslip.count),
      note: cards.payslip.latest ? `mới nhất: ${monthLabel(cards.payslip.latest)}` : 'chưa có phiếu',
      // Payslips of the ERP payroll (2027 on) open the income screen; until there is one, the 2026 history.
      to: cards.payslip.erp ? { pathname: HR_PATH.myIncome } : { pathname: HR_PATH.my2026, search: '?tab=luong' },
    },
  ]
  return (
    <ul aria-label="Tóm tắt" className="m-0 grid list-none grid-cols-5 gap-3 p-0 mobile:grid-cols-2">
      {items.map((item) => (
        <li key={item.label} className="min-w-0">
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
