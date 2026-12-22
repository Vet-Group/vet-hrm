import { Link, useSearchParams } from 'react-router-dom'
import { Badge, PageHeader, QueryState, formatDate, formatNumber } from '@vet/ui'
import { HR_PATH, monthLabel, useMyDirectLeaves, useMyWorkdays } from '../../lib/hr-api'
import type { My2026Leave, MyDirectLeaves, MyWorkdays, WorkdayMonth } from '../../types/hr'
import { MyPayslips2026 } from './my-2026-pay'
import { Empty, Panel } from './table'

const TABS = [
  { id: 'luong', label: 'Lương' },
  { id: 'cong', label: 'Công' },
  { id: 'don', label: 'Đơn từ và phép' },
] as const
type TabId = (typeof TABS)[number]['id']

const TAB =
  'inline-flex min-h-11 items-center border-b-2 border-transparent px-3 text-[13.5px] text-fg-2 no-underline hover:text-fg aria-[current=page]:border-fg aria-[current=page]:font-medium aria-[current=page]:text-fg'

/** The question every empty state answers: why nothing shows, and who to tell. */
const ASK_HR = 'Nếu bạn nghĩ dữ liệu bị thiếu, báo HR kèm tháng cần kiểm tra.'

/** "Dữ liệu 2026 của tôi": the person's own pay, workdays by month and leave posted without a request, in three tabs. */
export function HrMy2026() {
  const [params] = useSearchParams()
  const tab: TabId = TABS.find((entry) => entry.id === params.get('tab'))?.id ?? 'luong'
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <PageHeader title="Lịch sử 2026" />
      <p className="m-0 max-w-[60ch] text-[13.5px] text-fg-2">Chỉ hiện dữ liệu của riêng bạn trong năm 2026.</p>
      <nav aria-label="Mục dữ liệu" className="flex gap-1 border-b border-divider">
        {TABS.map((entry) => (
          <Link key={entry.id} to={`${HR_PATH.my2026}?tab=${entry.id}`} replace aria-current={entry.id === tab ? 'page' : undefined} className={TAB}>
            {entry.label}
          </Link>
        ))}
      </nav>
      {tab === 'luong' ? <MyPayslips2026 /> : tab === 'cong' ? <WorkdaysTab /> : <RequestsTab />}
    </div>
  )
}

function NoEmployee() {
  return <Empty>Tài khoản của bạn chưa gắn với hồ sơ nhân viên. Báo HR để gắn tài khoản trước khi xem dữ liệu.</Empty>
}

// ---------------------------------------------------------------- workdays

function WorkdaysTab() {
  const query = useMyWorkdays()
  return <QueryState query={query}>{(data) => <WorkdayList data={data} />}</QueryState>
}

function WorkdayList({ data }: { data: MyWorkdays }) {
  if (!data.employee)
    return (
      <Panel label="Công 2026">
        <NoEmployee />
      </Panel>
    )
  if (!data.rows.length)
    return (
      <Panel label="Công 2026">
        <Empty>{`ERP chưa có dữ liệu công 2026 của bạn. ${ASK_HR}`}</Empty>
      </Panel>
    )
  return (
    <ul aria-label="Công theo tháng" className="m-0 flex list-none flex-col gap-3 p-0">
      {data.rows.map((row) => (
        <WorkdayMonthItem key={row.month} row={row} />
      ))}
    </ul>
  )
}

const congText = (value: number): string => `${formatNumber(value)} công`

function WorkdayMonthItem({ row }: { row: WorkdayMonth }) {
  return (
    <li className="min-w-0 rounded-card border border-line bg-surface">
      <div className="flex flex-col gap-2 px-4 py-3">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <h2 className="m-0 text-[14px] font-medium">{monthLabel(row.month)}</h2>
          <strong className="text-[16px] font-semibold tabular-nums">{congText(row.month_total)}</strong>
        </div>
        <p className="m-0 text-[12.5px] text-muted">
          {`Công chấm ${formatNumber(row.punch_total)} · Công theo ngày ${formatNumber(row.day_total)} · Công lễ ${formatNumber(row.holiday_credit)}`}
        </p>
        {row.locked ? (
          <span className="self-start">
            <Badge tone="neutral">Đã chốt</Badge>
          </span>
        ) : null}
        {row.blocked ? (
          <p className="m-0 text-[13px] text-warn">
            {`Tháng này đang chờ vì còn ${row.unverified_checkins} lần chấm công chưa xác thực. Báo HR để xác thực.`}
          </p>
        ) : null}
        <Link to={`${HR_PATH.myDays}?month=${row.month}`} className="inline-flex min-h-11 items-center self-start text-[13.5px] text-fg underline underline-offset-2">
          Xem từng ngày
        </Link>
      </div>
    </li>
  )
}

// ---------------------------------------------------------------- requests and leave

function RequestsTab() {
  const query = useMyDirectLeaves()
  return <QueryState query={query}>{(data) => <DirectLeaves data={data} />}</QueryState>
}

const LEAVE_STATUS_LABEL: Record<string, string> = {
  Open: 'Chờ duyệt',
  Approved: 'Đã duyệt',
  Rejected: 'Từ chối',
  Cancelled: 'Đã huỷ',
}
const LEAVE_TONE = { Open: 'warn', Approved: 'success', Rejected: 'danger', Cancelled: 'neutral' } as const

const LINK = 'inline-flex min-h-11 items-center text-[13.5px] text-fg underline underline-offset-2'

function DirectLeaves({ data }: { data: MyDirectLeaves }) {
  if (!data.employee)
    return (
      <Panel label="Đơn từ và phép 2026">
        <NoEmployee />
      </Panel>
    )
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <div className="flex flex-wrap gap-x-5">
        <Link to={`${HR_PATH.myRequests}?year=${data.year}`} className={LINK}>
          Xem đơn từ năm 2026
        </Link>
        <Link to={HR_PATH.myLeave} className={LINK}>
          Xem phép còn lại
        </Link>
      </div>
      <h2 className="m-0 text-[14px] font-medium">Nghỉ phép ghi thẳng sổ</h2>
      <Panel label="Nghỉ phép ghi thẳng sổ">
        {data.leaves.length ? (
          <ul aria-label="Nghỉ phép ghi thẳng sổ" className="m-0 list-none p-0">
            {data.leaves.map((leave, index) => (
              <LeaveItem key={`${leave.leave_type}-${leave.from_date}-${index}`} leave={leave} />
            ))}
          </ul>
        ) : (
          <Empty>Năm 2026 không có ngày nghỉ nào ghi thẳng sổ mà không qua đơn.</Empty>
        )}
      </Panel>
    </div>
  )
}

function LeaveItem({ leave }: { leave: My2026Leave }) {
  const from = leave.from_date ? formatDate(leave.from_date) : '—'
  const to = leave.to_date && leave.to_date !== leave.from_date ? ` – ${formatDate(leave.to_date)}` : ''
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1.5 border-t border-divider px-4 py-3 first:border-t-0 mobile:grid-cols-1 mobile:items-start">
      <span className="flex min-w-0 flex-col gap-0.5">
        <span className="text-[13.5px] font-medium [overflow-wrap:anywhere]">{leave.leave_type}</span>
        <span className="text-[12.5px] text-muted">{`${from}${to} · ${formatNumber(leave.days)} ngày${leave.half_day ? ' (nửa ngày)' : ''}`}</span>
      </span>
      <Badge className="justify-self-start" tone={LEAVE_TONE[leave.status as keyof typeof LEAVE_TONE] ?? 'neutral'}>{LEAVE_STATUS_LABEL[leave.status] ?? leave.status}</Badge>
    </li>
  )
}
