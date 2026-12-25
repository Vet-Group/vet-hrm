import type { MouseEvent } from 'react'
import { Link, NavLink, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { Badge, Button, MOBILE_QUERY, PageHeader, QueryState, cn, formatNumber, onPlainClick, useMediaQuery } from '@vet/ui'
import { HR_PATH, REQUEST_PAGE, REQUEST_STATUS_LABEL, itemsText, requestPath, spanText, statusLabel, useHrOps, useHrRequestSummary, useHrRequests, waitedLabel } from '../../lib/hr-api'
import type { HrRequestRow, HrRequestSummary } from '../../types/hr'
import { PersonAvatar } from './person'
import { Empty, Panel, REQUEST_TONE, StatusBadge, TABLE, TD, TH } from './table'

const CELL = cn(TD, 'align-middle')
const CHIP = 'inline-flex items-center gap-1.5 rounded-pill border border-line px-3 py-1 text-[13px] text-fg no-underline hover:bg-selected mobile:min-h-11'

/** "Đơn từ": the requests of one status at a time, a page more on asking; pending ones oldest first. A row opens the request's page (the decision box). */
export function HrRequests() {
  // The status is in the address: the overview links here with ?status=Pending.
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? ''
  // How many pages are shown is in the address too, so the way back from a request shows the same list.
  const pages = Math.max(1, Math.floor(Number(params.get('pages'))) || 1)
  const query = useHrRequests(status, pages)
  const more = () =>
    setParams(
      (previous) => {
        const merged = new URLSearchParams(previous)
        merged.set('pages', String(pages + 1))
        return merged
      },
      { replace: true },
    )
  const hrOps = useHrOps()
  const summary = useHrRequestSummary().data
  const counts = summary?.by_status
  const total = counts ? (status ? (counts[status] ?? 0) : Object.values(counts).reduce((sum, n) => sum + n, 0)) : null
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader
        title="Đơn từ"
        actions={
          hrOps ? (
            <Button size="touch" asChild>
              <Link to={HR_PATH.fileOnBehalf}>Tạo đơn thay</Link>
            </Button>
          ) : undefined
        }
      />
      <RequestTabs />
      <StatusChips status={status} counts={counts} />
      <QueryState query={query}>
        {(rows) => <RequestList rows={rows} total={total} status={status} more={more} loading={query.loading} />}
      </QueryState>
    </div>
  )
}

const TAB = 'inline-flex items-end border-b-2 border-transparent px-1 pb-2 mobile:min-h-11 text-[13.5px] text-fg-2 no-underline hover:text-fg aria-[current=page]:border-fg aria-[current=page]:font-medium aria-[current=page]:text-fg'

/** HR's two lists of requests: all of them, and the approved leave still to post. The board sees no tabs. */
export function RequestTabs() {
  if (!useHrOps()) return null
  return (
    <nav aria-label="Danh sách" className="flex gap-4 border-b border-divider">
      <NavLink end to={HR_PATH.requests} className={TAB}>
        Tất cả đơn
      </NavLink>
      <NavLink to={HR_PATH.leaveToSubmit} className={TAB}>
        Phép chờ ghi sổ
      </NavLink>
    </nav>
  )
}

/** One chip per status with how many requests it holds; the chip of the address's status is the current one. */
function StatusChips({ status, counts }: { status: string; counts: HrRequestSummary['by_status'] | undefined }) {
  const all = counts ? formatNumber(Object.values(counts).reduce((sum, n) => sum + n, 0)) : null
  const chips = [{ value: '', label: 'Tất cả', n: all }, ...Object.entries(REQUEST_STATUS_LABEL).map(([value, label]) => ({ value, label, n: counts ? formatNumber(counts[value] ?? 0) : null }))]
  return (
    <nav aria-label="Trạng thái" className="flex flex-wrap gap-2">
      {chips.map(({ value, label, n }) => (
        <Link
          key={value}
          to={value ? `?status=${value}` : '?'}
          replace
          aria-current={value === status ? 'page' : undefined}
          className={`${CHIP} aria-[current=page]:border-fg aria-[current=page]:bg-selected aria-[current=page]:font-medium`}
        >
          {label}
          {n === null ? null : <span className="text-muted">{n}</span>}
        </Link>
      ))}
    </nav>
  )
}

function RequestList({ rows, total, status, more, loading }: { rows: HrRequestRow[]; total: number | null; status: string; more: () => void; loading: boolean }) {
  const phone = useMediaQuery(MOBILE_QUERY)
  // The list this request was opened from, so its page can lead back here after a decision.
  const { search } = useLocation()
  const back = { list: search }
  const navigate = useNavigate()
  // The name is the one link of a row; a pointer may press anywhere on it. A text being selected and a click with a key
  // held (a new tab, from the name) stay what they are.
  const openRow = (name: string) => (event: MouseEvent) => {
    if (window.getSelection()?.toString()) return
    onPlainClick(() => void navigate(requestPath(name, false), { state: back }))(event)
  }
  if (!rows.length)
    return (
      <Panel label="Đơn từ">
        <Empty>{status ? 'Không có đơn nào ở trạng thái này.' : 'Chưa có đơn nào.'}</Empty>
        {status ? (
          <div className="px-4 pb-4">
            <Button size="touch" asChild>
              <Link to="?" replace>
                Xoá lọc
              </Link>
            </Button>
          </div>
        ) : null}
      </Panel>
    )
  // Without the counts, a full page means there may be more.
  const hasMore = total === null ? rows.length % REQUEST_PAGE === 0 : total > rows.length
  return (
    <>
      {phone ? (
        <ul aria-label="Đơn từ" className="m-0 flex list-none flex-col gap-3 p-0">
          {rows.map((row) => (
            <li key={row.name}>
              <Link to={requestPath(row.name, false)} state={back} className="flex flex-col gap-1 rounded-card border border-line bg-surface p-3 text-fg no-underline">
                <span className="flex flex-wrap items-center justify-between gap-2">
                  <span className="flex min-w-0 items-center gap-2 font-medium">
                    <PersonAvatar name={row.employee_name} />
                    {row.employee_name}
                  </span>
                  {status ? null : <RequestBadge row={row} />}
                </span>
                <span className="text-[13.5px]">{row.request_type ?? 'Đơn riêng tư'}</span>
                {row.items ? <span className="text-[12.5px] text-muted [overflow-wrap:anywhere]">{itemsText(row.items)}</span> : null}
                <span className="text-[12.5px] text-muted">{spanText(row.start_at, row.end_at)}</span>
                {row.waiting_days === null ? null : (
                  <span className="text-[12.5px] text-muted">
                    <Waited label={`Đã chờ ${waitedLabel(row.waiting_days).toLowerCase()}`} overdue={row.overdue} />
                  </span>
                )}
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        <Panel label="Đơn từ">
          <table aria-label="Đơn từ" className={TABLE}>
            <thead>
              <tr>
                <th className={TH}>Nhân viên</th>
                <th className={TH}>Loại đơn</th>
                <th className={TH}>Thời gian</th>
                {status ? null : <th className={TH}>Trạng thái</th>}
                <th className={TH}>Đã chờ</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.name} onClick={openRow(row.name)} className="cursor-pointer border-t border-divider hover:bg-selected">
                  <td className={CELL}>
                    <span className="flex items-center gap-2.5">
                      <PersonAvatar name={row.employee_name} />
                      <Link to={requestPath(row.name, false)} state={back} className="font-medium text-fg underline-offset-2 hover:underline">
                        {row.employee_name}
                      </Link>
                    </span>
                  </td>
                  <td className={CELL}>
                    {row.request_type ?? 'Đơn riêng tư'}
                    {row.items ? <div className="text-[12.5px] text-muted [overflow-wrap:anywhere]">{itemsText(row.items)}</div> : null}
                  </td>
                  <td className={CELL}>{spanText(row.start_at, row.end_at)}</td>
                  {status ? null : (
                    <td className={CELL}>
                      <RequestBadge row={row} />
                    </td>
                  )}
                  <td className={CELL}>{row.waiting_days === null ? '—' : <Waited label={waitedLabel(row.waiting_days)} overdue={row.overdue} />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      )}
      {hasMore ? (
        <div className="flex flex-wrap items-center gap-3">
          <Button size="touch" disabled={loading} onClick={more}>
            {loading ? 'Đang tải…' : 'Tải thêm'}
          </Button>
          {total === null ? null : <span className="text-[13.5px] text-muted">{`Hiện ${formatNumber(rows.length)} trong ${formatNumber(total)} đơn.`}</span>}
        </div>
      ) : null}
    </>
  )
}

const RequestBadge = ({ row }: { row: HrRequestRow }) => (
  <StatusBadge label={statusLabel(REQUEST_STATUS_LABEL, row.status)} tone={REQUEST_TONE[row.status as keyof typeof REQUEST_TONE] ?? 'neutral'} />
)

const Waited = ({ label, overdue }: { label: string; overdue: boolean }) => (
  <span className="inline-flex flex-wrap items-center gap-1.5">
    {label}
    {overdue ? <Badge tone="warn">Quá hạn</Badge> : null}
  </span>
)
