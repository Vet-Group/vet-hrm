import { Link, useSearchParams } from 'react-router-dom'
import { Badge, PageHeader, QueryState, formatNumber, formatServerDatetime } from '@vet/ui'
import { REQUEST_STATUS_LABEL, deskForm, statusLabel, useHrRequestSummary, useHrRequests, waitedLabel } from '../../lib/hr-api'
import type { HrRequestRow, HrRequestSummary } from '../../types/hr'
import { Empty, Panel, StatusBadge, TABLE, TD, TH } from './table'

const TONE = { Draft: 'neutral', Pending: 'warn', Approved: 'success', Rejected: 'danger', Cancelled: 'neutral' } as const

const CHIP = 'inline-flex items-center gap-1.5 rounded-pill border border-line px-3 py-1 text-[13px] text-fg no-underline hover:bg-selected'

/** "Đơn từ": the latest requests, newest first, one status at a time. A row opens the request in the Desk. */
export function HrRequests() {
  // The status is in the address: the overview links here with ?status=Pending.
  const [params] = useSearchParams()
  const status = params.get('status') ?? ''
  const query = useHrRequests(status)
  const summary = useHrRequestSummary().data
  const counts = summary?.by_status
  const total = counts ? (status ? (counts[status] ?? 0) : Object.values(counts).reduce((sum, n) => sum + n, 0)) : null
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader title="Đơn từ" />
      <StatusChips status={status} counts={counts} />
      <QueryState query={query}>{(rows) => <RequestTable rows={rows} total={total} />}</QueryState>
    </div>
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

function RequestTable({ rows, total }: { rows: HrRequestRow[]; total: number | null }) {
  if (!rows.length) return <Panel label="Đơn từ"><Empty>Không có đơn nào.</Empty></Panel>
  return (
    <Panel label="Đơn từ">
      <table aria-label="Đơn từ" className={TABLE}>
        <thead>
          <tr>
            <th className={TH}>Nhân viên</th>
            <th className={TH}>Loại đơn</th>
            <th className={TH}>Từ</th>
            <th className={TH}>Đến</th>
            <th className={TH}>Trạng thái</th>
            <th className={TH}>Đã chờ</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.name} className="border-t border-divider">
              <td className={TD}>
                <a href={deskForm('vet-hr-request', row.name)} className="font-medium text-fg underline-offset-2 hover:underline">
                  {row.employee_name}
                </a>
              </td>
              <td className={TD}>{row.request_type ?? 'Đơn riêng tư'}</td>
              <td className={TD}>{row.start_at ? formatServerDatetime(row.start_at) : '—'}</td>
              <td className={TD}>{row.end_at ? formatServerDatetime(row.end_at) : '—'}</td>
              <td className={TD}>
                <StatusBadge label={statusLabel(REQUEST_STATUS_LABEL, row.status)} tone={TONE[row.status as keyof typeof TONE] ?? 'neutral'} />
              </td>
              <td className={TD}>
                {row.waiting_days === null ? (
                  '—'
                ) : (
                  <span className="inline-flex flex-wrap items-center gap-1.5">
                    {waitedLabel(row.waiting_days)}
                    {row.overdue ? <Badge tone="attention">Quá hạn</Badge> : null}
                  </span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {total !== null && total > rows.length ? <Empty>{`Hiện ${formatNumber(rows.length)} đơn mới nhất trong ${formatNumber(total)} đơn.`}</Empty> : null}
    </Panel>
  )
}
