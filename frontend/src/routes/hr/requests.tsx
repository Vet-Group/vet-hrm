import { useSearchParams } from 'react-router-dom'
import { Field, PageHeader, QueryState, Select, formatServerDatetime } from '@vet/ui'
import { REQUEST_STATUS_LABEL, deskForm, statusLabel, useHrRequests } from '../../lib/hr-api'
import type { HrRequestRow } from '../../types/hr'
import { Empty, Panel, StatusBadge, TABLE, TD, TH } from './table'

const TONE = { Draft: 'neutral', Pending: 'warn', Approved: 'success', Rejected: 'danger', Cancelled: 'neutral' } as const

/** "Đơn từ": the latest requests, newest first, one status at a time. A row opens the request in the Desk. */
export function HrRequests() {
  // The status is in the address: the overview links here with ?status=Pending.
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? ''
  const query = useHrRequests(status)
  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader
        title="Đơn từ"
        actions={
          <Field label="Trạng thái">
            <Select value={status} onChange={(event) => setParams(event.target.value ? { status: event.target.value } : {}, { replace: true })}>
              <option value="">Tất cả</option>
              {Object.entries(REQUEST_STATUS_LABEL).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
          </Field>
        }
      />
      <QueryState query={query}>{(rows) => <RequestTable rows={rows} />}</QueryState>
    </div>
  )
}

function RequestTable({ rows }: { rows: HrRequestRow[] }) {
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
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  )
}
