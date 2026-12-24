import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { Badge, PageHeader, QueryState, formatDate, formatNumber } from '@vet/ui'
import { HR_PATH, PAYROLL_STATUS_LABEL, deskForm, deskList, monthLabel, statusLabel, useHrAbsences, useHrOverview, useHrRequestSummary, useHrUpcoming, waitedLabel } from '../../lib/hr-api'
import type { AbsenceRow, HrRequestSummary, Upcoming, UpcomingRow } from '../../types/hr'
import { Empty, Panel } from './table'

const CARD = 'flex min-w-0 flex-col gap-1 rounded-card border border-line bg-surface p-4 text-fg no-underline hover:bg-selected'

/** "Tổng quan": what waits for HR, one card each, and a click on a card opens the list it counts. */
export function HrOverview() {
  const query = useHrOverview()
  const summary = useHrRequestSummary()
  const absences = useHrAbsences()
  const upcoming = useHrUpcoming()
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader title="Tổng quan" />
      <QueryState query={query}>
        {(data) => (
          <div className="grid grid-cols-4 gap-4 mid:grid-cols-2 mobile:grid-cols-1">
            <Link to={`${HR_PATH.requests}?status=Pending`} className={CARD}>
              <Figure label="Đơn từ chờ duyệt" value={count(data.requests_pending)} note={summary.data ? <Aging summary={summary.data} /> : undefined} />
            </Link>
            {/* The advances have no screen of their own here: the Desk list is the one that opens them. */}
            <a href={deskList('vet-salary-advance', { status: 'Pending' })} className={CARD}>
              <Figure label="Ứng lương chờ duyệt" value={count(data.advances_pending)} />
            </a>
            <Link to={HR_PATH.payroll} className={CARD}>
              <Figure
                label="Tháng lương mới nhất"
                value={data.latest_payroll_month ? monthLabel(data.latest_payroll_month.month) : '—'}
                note={data.latest_payroll_month ? statusLabel(PAYROLL_STATUS_LABEL, data.latest_payroll_month.status) : undefined}
              />
            </Link>
            <Link to={HR_PATH.employees} className={CARD}>
              <Figure label="Nhân viên đang làm" value={count(data.employees_active)} />
            </Link>
          </div>
        )}
      </QueryState>
      <div className="grid grid-cols-2 gap-4 mid:grid-cols-1">
        <Panel label="Vắng mặt">
          <QueryState query={absences}>
            {({ today, upcoming }) => (
              <>
                <AbsenceGroup title="Vắng hôm nay" rows={today} empty="Hôm nay không ai vắng." />
                <AbsenceGroup title="7 ngày tới" rows={upcoming} empty="Không có ai nghỉ trong 7 ngày tới." />
              </>
            )}
          </QueryState>
        </Panel>
        <Panel label="Chờ duyệt theo loại">
          <QueryState query={summary}>
            {({ pending_by_type }) => (
              <>
                <GroupTitle>Chờ duyệt theo loại</GroupTitle>
                {pending_by_type.length ? (
                  <ul className="m-0 flex list-none flex-col p-0 text-[13.5px]">
                    {pending_by_type.map(({ request_type, n }) => (
                      <li key={request_type ?? 'private'} className="flex justify-between gap-3 border-t border-divider px-4 py-2">
                        <span>{request_type ?? 'Đơn riêng tư'}</span>
                        <span className="font-medium">{formatNumber(n)}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <Empty>Không có đơn nào chờ duyệt.</Empty>
                )}
              </>
            )}
          </QueryState>
        </Panel>
      </div>
      <Panel label="Hạn sắp tới">
        <QueryState query={upcoming}>{(data) => <UpcomingGroups data={data} />}</QueryState>
      </Panel>
    </div>
  )
}

/** How long the oldest pending request has waited, and how many are past the limit. */
function Aging({ summary }: { summary: HrRequestSummary }) {
  if (summary.oldest_pending_days === null) return null
  return (
    <>
      Cũ nhất chờ {waitedLabel(summary.oldest_pending_days).toLowerCase()}{' '}
      {summary.pending_overdue ? <Badge tone="attention">{`${summary.pending_overdue} đơn quá ${summary.overdue_days} ngày`}</Badge> : null}
    </>
  )
}

const GroupTitle = ({ children }: { children: string }) => <h2 className="m-0 px-4 pt-3 pb-1 text-[12.5px] font-medium text-muted">{children}</h2>

/** "19/12" for a day, "19/12 – 21/12" for a stretch of days. */
const dates = (row: AbsenceRow): string => {
  const start = formatDate(row.start_at).slice(0, 5)
  const end = formatDate(row.end_at).slice(0, 5)
  return start === end ? start : `${start} – ${end}`
}

function AbsenceGroup({ title, rows, empty }: { title: string; rows: AbsenceRow[]; empty: string }) {
  return (
    <>
      <GroupTitle>{title}</GroupTitle>
      {rows.length ? (
        <ul aria-label={title} className="m-0 flex list-none flex-col p-0 text-[13.5px]">
          {rows.map((row) => (
            <li key={row.name} className="flex flex-wrap justify-between gap-x-3 border-t border-divider px-4 py-2">
              <span className="font-medium">{row.employee_name}</span>
              <span className="text-muted">{`${row.request_type ?? 'Đơn riêng tư'} · ${dates(row)}`}</span>
            </li>
          ))}
        </ul>
      ) : (
        <Empty>{empty}</Empty>
      )}
    </>
  )
}

/** "hôm nay", "còn 12 ngày"; once passed "đã hết 10 ngày" where the group has a word for it (a joiner is simply in). */
const daysLabel = (days: number, past?: string): string => (days === 0 ? 'hôm nay' : days > 0 ? `còn ${days} ngày` : past ? `${past} ${-days} ngày` : '')

const UPCOMING_GROUPS: { key: Exclude<keyof Upcoming, 'holiday_year'>; title: string; note?: string; past?: string }[] = [
  { key: 'left_active', title: 'Đã qua ngày nghỉ việc, hồ sơ vẫn đang làm', past: 'quá' },
  { key: 'probation', title: 'Hết thử việc' },
  { key: 'contract', title: 'Hết hợp đồng', past: 'đã hết' },
  { key: 'joiners', title: 'Người mới', note: 'sắp vào' },
]

/** The year without a holiday list and the groups of "Hạn sắp tới" that have rows, or one line when there is none. */
function UpcomingGroups({ data }: { data: Upcoming }) {
  const groups = UPCOMING_GROUPS.flatMap((group) => {
    const rows = data[group.key]
    return rows?.length ? [{ ...group, rows }] : []
  })
  const unread = data.contract ? null : <Empty>Hết hợp đồng: bạn không có quyền xem hợp đồng.</Empty>
  if (!groups.length && !data.holiday_year) return unread ?? <Empty>Không có hạn nào trong 45 ngày tới.</Empty>
  return (
    <>
      {data.holiday_year ? (
        <>
          <GroupTitle>Lịch nghỉ lễ</GroupTitle>
          <ul aria-label="Lịch nghỉ lễ" className="m-0 flex list-none flex-col p-0 text-[13.5px]">
            <li className="border-t border-divider px-4 py-2">
              <a href="/desk/holiday-list-assignment" className="font-medium text-fg underline-offset-2 hover:underline">
                {`Chưa gán lịch nghỉ lễ năm ${data.holiday_year}`}
              </a>
            </li>
          </ul>
        </>
      ) : null}
      {groups.map(({ key, title, note, past, rows }) => (
        <div key={key}>
          <GroupTitle>{title}</GroupTitle>
          <ul aria-label={title} className="m-0 flex list-none flex-col p-0 text-[13.5px]">
            {rows.map((row) => (
              <UpcomingItem key={row.name} row={row} note={row.days && row.days > 0 ? note : undefined} past={past} />
            ))}
          </ul>
        </div>
      ))}
      {unread}
    </>
  )
}

function UpcomingItem({ row, note, past }: { row: UpcomingRow; note?: string; past?: string }) {
  const when = row.date === null || row.days === null ? 'thiếu ngày kết thúc' : [formatDate(row.date), note, daysLabel(row.days, past)].filter(Boolean).join(' · ')
  return (
    <li className="flex flex-wrap justify-between gap-x-3 border-t border-divider px-4 py-2">
      <span>
        <a href={deskForm('employee', row.name)} className="font-medium text-fg underline-offset-2 hover:underline">
          {row.employee_name}
        </a>
        {row.department ? <span className="text-muted">{` · ${row.department}`}</span> : null}
      </span>
      <span className="text-muted">{when}</span>
    </li>
  )
}

/** A count, or a dash where the person may not read what is counted. */
const count = (value: number | null): string => (value === null ? '—' : formatNumber(value))

function Figure({ label, value, note }: { label: string; value: string; note?: ReactNode }) {
  return (
    <>
      <span className="text-[12.5px] font-medium text-muted">{label}</span>{' '}
      <span className="text-[28px] font-semibold leading-tight">{value}</span>{' '}
      {note ? <span className="text-[13px] text-muted">{note}</span> : null}
    </>
  )
}
