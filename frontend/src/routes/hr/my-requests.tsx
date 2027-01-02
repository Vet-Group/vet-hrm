import { Link, useSearchParams } from 'react-router-dom'
import { Badge, Button, QueryState, formatNumber } from '@vet/ui'
import { HR_PATH, REQUEST_STATUS_LABEL, monthInText, requestPath, spanText, statusLabel, useMyDirectLeaves, useMyRequests } from '../../lib/hr-api'
import type { My2026Leave, MyRequestRow, MyRequests } from '../../types/hr'
import { PeriodFilter, periodOf, withPeriod } from './period-filter'
import { PortalHead } from './portal-head'
import { Empty, Panel, RequestStatus } from './table'

/** "Đơn từ của tôi": the person's own requests and advances, newest first, of one year or month when one is chosen; and
 *  the leave posted without a request, among them. */
export function HrMyRequests() {
  // The summary card of the portal opens this list on one status (`?status=Pending`), picked on the server.
  const [params, setParams] = useSearchParams()
  const status = params.get('status')
  const { year, month } = periodOf(params)
  const setPeriod = (nextYear: string, nextMonth: string) => setParams((previous) => withPeriod(previous, nextYear, nextMonth), { replace: true })
  const query = useMyRequests(status)
  // Leave Lark posted straight to the ledger has no request to open; it is history of the person all the same.
  const direct = useMyDirectLeaves()
  // The button and the filter stand while the list loads, so the list does not move down when it comes.
  const mayFile = query.data?.employee ?? true
  const all = query.data ? itemsOf(query.data, status ? [] : (direct.data?.leaves ?? [])) : []
  const years = all.map((item) => item.on.slice(0, 4)).filter(Boolean)
  return (
    <div className="flex min-w-0 flex-col gap-4 mobile:gap-3">
      <PortalHead
        title="Đơn từ của tôi"
        filter={mayFile && (!query.data || years.length || year) ? <PeriodFilter year={year} month={month} years={years} allYears onChange={setPeriod} /> : null}
        action={
          mayFile ? (
            <Button data-add variant="lead" size="touch" asChild>
              <Link to={HR_PATH.newRequest}>Tạo đơn</Link>
            </Button>
          ) : null
        }
      />
      <QueryState query={query}>{(data) => <MyList data={data} all={all} direct={direct} status={status} year={year} month={month} />}</QueryState>
    </div>
  )
}

type Item = { on: string; request: MyRequestRow } | { on: string; leave: My2026Leave }

/** 1 for a request that waits for a decision: those stay on top whatever day they are for. */
const waits = (item: Item): number => ('request' in item && item.request.status === 'Pending' ? 1 : 0)

/** The requests and the leave without one in one list, a request on the day it starts. */
const itemsOf = (data: MyRequests, leaves: My2026Leave[]): Item[] =>
  [
    ...data.rows.map((request) => ({ on: request.start ?? request.creation, request })),
    ...leaves.map((leave) => ({ on: leave.from_date ?? '', leave })),
  ].sort((a, b) => waits(b) - waits(a) || b.on.localeCompare(a.on))

/** `all` is every year of them. The status filter is one of requests, so it leaves the direct leave out. */
function MyList({
  data,
  all,
  direct,
  status,
  year,
  month,
}: {
  data: MyRequests
  all: Item[]
  direct: ReturnType<typeof useMyDirectLeaves>
  status: string | null
  year: string | null
  month: string | null
}) {
  if (!data.employee) return <Panel label="Đơn từ của tôi"><Empty>Tài khoản của bạn chưa gắn với hồ sơ nhân viên.</Empty></Panel>
  const rows = all.filter((item) => item.on.startsWith(month ?? year ?? ''))
  return (
    <>
      {status ? (
        <p className="m-0 flex flex-wrap items-center gap-x-3 text-sm text-fg-2">
          {`Đang xem: ${statusLabel(REQUEST_STATUS_LABEL, status)} (${rows.length} đơn)`}
          <Link to={HR_PATH.myRequests} className="inline-flex min-h-11 items-center text-fg underline underline-offset-2">
            Xem tất cả
          </Link>
        </p>
      ) : null}
      {direct.error && !status ? <p className="m-0 text-sm text-warn">Chưa tải được các ngày nghỉ ghi thẳng sổ phép. Tải lại trang để thử lại.</p> : null}
      <Panel label="Đơn từ của tôi">
        {rows.length ? (
          <ul aria-label="Đơn từ của tôi" className="m-0 list-none p-0">
            {rows.map((item, index) =>
              'request' in item ? <MyRow key={item.request.name} row={item.request} /> : <DirectRow key={`${item.on}-${index}`} leave={item.leave} />,
            )}
          </ul>
        ) : (
          <Empty>{direct.loading && !status ? 'Đang tải…' : status ? 'Không có đơn nào ở trạng thái này.' : month ? `Không có đơn nào trong ${monthInText(month)}.` : year ? `Không có đơn nào trong năm ${year}.` : 'Chưa có đơn nào.'}</Empty>
        )}
      </Panel>
    </>
  )
}

/** One request: its type and when on the left, its status on the right, with how far a pending one got; on a phone the status goes under. */
function MyRow({ row }: { row: MyRequestRow }) {
  return (
    <li className="border-t border-divider first:border-t-0">
      <Link
        to={requestPath(row.name, true)}
        className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1.5 px-4 py-3 text-heading no-underline hover:bg-selected mobile:grid-cols-1 mobile:items-start"
      >
        <span className="flex min-w-0 flex-col gap-0.5">
          <span className="text-sm font-medium [overflow-wrap:anywhere]">{row.label}</span>
          <span className="text-sm text-secondary">{spanText(row.start, row.end, row.session)}</span>
        </span>
        <span className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-1">
          {row.progress && row.progress.steps > 1 ? <span className="text-sm text-muted">{`Bước ${row.progress.step}/${row.progress.steps}`}<span className="mobile:sr-only"> · </span></span> : null}
          <RequestStatus status={row.status} waitingOn={row.waiting_on} approver={row.approver_name} />
        </span>
      </Link>
    </li>
  )
}

const LEAVE_STATUS_LABEL: Record<string, string> = { Open: 'Chờ duyệt', Approved: 'Đã duyệt', Rejected: 'Từ chối', Cancelled: 'Đã huỷ' }
const LEAVE_TONE = { Open: 'warn', Approved: 'success', Rejected: 'danger', Cancelled: 'neutral' } as const

/** Leave that has no request behind it: the same row, with nothing to open. */
function DirectRow({ leave }: { leave: My2026Leave }) {
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1.5 border-t border-divider px-4 py-3 first:border-t-0 mobile:grid-cols-1 mobile:items-start">
      <span className="flex min-w-0 flex-col gap-0.5">
        <span className="text-sm font-medium [overflow-wrap:anywhere]">{leave.leave_type}</span>
        <span className="text-sm text-muted">
          {`${spanText(leave.from_date, leave.to_date)} · ${formatNumber(leave.days)} ngày${leave.half_day ? ' (nửa ngày)' : ''} · ghi thẳng sổ phép, không có đơn`}
        </span>
      </span>
      <Badge className="justify-self-start" tone={LEAVE_TONE[leave.status as keyof typeof LEAVE_TONE] ?? 'neutral'}>{LEAVE_STATUS_LABEL[leave.status] ?? leave.status}</Badge>
    </li>
  )
}
