import { useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Badge, PageHeader, QueryState, formatDate, formatNumber } from '@vet/ui'
import { HR_PATH, monthLabel, requestPath, spanText, useMyRequestsAndLeave, useMyWorkdayMonth, useMyWorkdays } from '../../lib/hr-api'
import type { LeaveBalance, My2026Leave, MyRequestsAndLeave, MyWorkdays, WorkdayDay, WorkdayMonth } from '../../types/hr'
import { MyPayslips2026 } from './my-2026-pay'
import { Empty, Panel, RequestStatus, TABLE, TD, TH } from './table'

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

/** "Dữ liệu 2026 của tôi": the person's own pay, workdays, requests and leave of 2026, in three tabs. */
export function HrMy2026() {
  const [params] = useSearchParams()
  const tab: TabId = TABS.find((entry) => entry.id === params.get('tab'))?.id ?? 'luong'
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <PageHeader title="Dữ liệu 2026 của tôi" />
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
  const [open, setOpen] = useState(false)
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
        {row.has_days ? (
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
            className="min-h-11 self-start rounded-card border border-line px-3 text-[13.5px] hover:bg-selected"
          >
            {open ? 'Ẩn chi tiết từng ngày' : 'Xem từng ngày'}
          </button>
        ) : (
          <p className="m-0 text-[12.5px] text-muted">Tháng này chỉ có tổng công, không có chi tiết từng ngày.</p>
        )}
      </div>
      {open ? <DayTable month={row.month} /> : null}
    </li>
  )
}

function DayTable({ month }: { month: string }) {
  const query = useMyWorkdayMonth(month, true)
  return (
    <div className="border-t border-divider">
      <QueryState query={query} rows={3}>
        {(data) =>
          data.days.length ? (
            <div className="overflow-x-auto">
              <table aria-label={`Công từng ngày ${monthLabel(month)}`} className={TABLE}>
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
                  {data.days.map((day) => (
                    <DayRow key={day.date ?? ''} day={day} />
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty>{`Không có chi tiết từng ngày của ${monthLabel(month)}. ${ASK_HR}`}</Empty>
          )
        }
      </QueryState>
    </div>
  )
}

const DAY_FLAG_LABEL: [keyof WorkdayDay, string][] = [
  ['holiday', 'Ngày lễ'],
  ['late', 'Đi trễ'],
  ['early', 'Về sớm'],
  ['forgot_out', 'Quên OUT'],
  ['wrong_location', 'Sai vị trí'],
  ['no_credit', 'Không tính công'],
]

function DayRow({ day }: { day: WorkdayDay }) {
  const flags = DAY_FLAG_LABEL.filter(([key]) => day[key]).map(([, label]) => label)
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

// ---------------------------------------------------------------- requests and leave

function RequestsTab() {
  const query = useMyRequestsAndLeave()
  return <QueryState query={query}>{(data) => <RequestsAndLeave data={data} />}</QueryState>
}

const LEAVE_STATUS_LABEL: Record<string, string> = {
  Open: 'Chờ duyệt',
  Approved: 'Đã duyệt',
  Rejected: 'Từ chối',
  Cancelled: 'Đã huỷ',
}
const LEAVE_TONE = { Open: 'warn', Approved: 'success', Rejected: 'danger', Cancelled: 'neutral' } as const

function RequestsAndLeave({ data }: { data: MyRequestsAndLeave }) {
  if (!data.employee)
    return (
      <Panel label="Đơn từ và phép 2026">
        <NoEmployee />
      </Panel>
    )
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <Section title="Phép còn lại">
        {data.balances.length ? (
          <ul aria-label="Phép còn lại" className="m-0 list-none p-0">
            {data.balances.map((balance) => (
              <Balance key={balance.leave_type} balance={balance} />
            ))}
          </ul>
        ) : (
          <Empty>{`ERP chưa có số phép 2026 của bạn. ${ASK_HR}`}</Empty>
        )}
      </Section>
      <Section title="Đơn từ 2026">
        {data.requests.length ? (
          <ul aria-label="Đơn từ 2026" className="m-0 list-none p-0">
            {data.requests.map((row) => (
              <li key={row.name} className="border-t border-divider first:border-t-0">
                <Link
                  to={requestPath(row.name, true)}
                  className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1.5 px-4 py-3 text-fg no-underline hover:bg-selected mobile:grid-cols-1 mobile:items-start"
                >
                  <span className="flex min-w-0 flex-col gap-0.5">
                    <span className="text-[13.5px] font-medium [overflow-wrap:anywhere]">{row.label}</span>
                    <span className="text-[12.5px] text-muted">{spanText(row.start, row.end, row.session)}</span>
                  </span>
                  <span className="justify-self-start">
                    <RequestStatus status={row.status} waitingOn={row.waiting_on} />
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <Empty>{`Bạn chưa có đơn từ nào trong năm 2026. ${ASK_HR}`}</Empty>
        )}
      </Section>
      {data.leaves.length ? (
        <Section title="Nghỉ phép ghi thẳng sổ">
          <ul aria-label="Nghỉ phép ghi thẳng sổ" className="m-0 list-none p-0">
            {data.leaves.map((leave, index) => (
              <LeaveItem key={`${leave.leave_type}-${leave.from_date}-${index}`} leave={leave} />
            ))}
          </ul>
        </Section>
      ) : null}
    </div>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex min-w-0 flex-col gap-2">
      <h2 className="m-0 text-[14px] font-medium">{title}</h2>
      <Panel label={title}>{children}</Panel>
    </section>
  )
}

function Balance({ balance }: { balance: LeaveBalance }) {
  return (
    <li className="flex flex-col gap-0.5 border-t border-divider px-4 py-3 first:border-t-0">
      <span className="flex flex-wrap items-baseline justify-between gap-x-4 text-[13.5px]">
        <span className="font-medium">{balance.leave_type}</span>
        <span className="tabular-nums">{`Còn ${formatNumber(balance.remaining)} / ${formatNumber(balance.total)} ngày`}</span>
      </span>
      <span className="text-[12.5px] text-muted">{`Đã dùng ${formatNumber(balance.taken)} ngày · Chờ duyệt ${formatNumber(balance.pending)} ngày`}</span>
    </li>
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
      <Badge tone={LEAVE_TONE[leave.status as keyof typeof LEAVE_TONE] ?? 'neutral'}>{LEAVE_STATUS_LABEL[leave.status] ?? leave.status}</Badge>
    </li>
  )
}
