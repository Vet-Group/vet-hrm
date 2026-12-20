import { useState } from 'react'
import { Button, ErrorNotice, Notice, PageHeader, QueryState, formatDate, formatNumber, useMutation, type UiError } from '@vet/ui'
import { REQUEST_METHOD, useLeaveToSubmit } from '../../lib/hr-api'
import type { LeaveToSubmit } from '../../types/hr'
import { RequestTabs } from './requests'
import { Empty, Panel, TABLE, TD, TH } from './table'

/** "Phép chờ ghi sổ": approved leave HR posts to the ledger, one row at a time, oldest first. */
export function HrLeaveToSubmit() {
  const query = useLeaveToSubmit()
  const submit = useMutation<{ name: string }, { name: string; message: string }>(REQUEST_METHOD.submitLeave)
  const [done, setDone] = useState<string | null>(null)
  const [error, setError] = useState<UiError | null>(null)

  async function post(name: string) {
    setError(null)
    try {
      setDone((await submit.run({ name })).message)
      query.reload()
    } catch (failure) {
      setError(failure as UiError)
    }
  }

  return (
    <div className="flex min-w-0 flex-col gap-5">
      <PageHeader title="Đơn từ" />
      <RequestTabs />
      {done ? <Notice tone="success" title={done} /> : null}
      {error ? <ErrorNotice error={error} /> : null}
      <QueryState query={query}>{(rows) => <LeaveTable rows={rows} busy={submit.busy} onSubmit={post} />}</QueryState>
    </div>
  )
}

function LeaveTable({ rows, busy, onSubmit }: { rows: LeaveToSubmit[]; busy: boolean; onSubmit: (name: string) => void }) {
  if (!rows.length) return <Panel label="Phép chờ ghi sổ"><Empty>Không có phép chờ ghi sổ.</Empty></Panel>
  return (
    <Panel label="Phép chờ ghi sổ">
      <table aria-label="Phép chờ ghi sổ" className={TABLE}>
        <thead>
          <tr>
            <th className={TH}>Nhân viên</th>
            <th className={TH}>Loại đơn</th>
            <th className={TH}>Từ</th>
            <th className={TH}>Đến</th>
            <th className={TH}>Số ngày</th>
            <th className={TH}>
              <span className="sr-only">Thao tác</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.name} className="border-t border-divider">
              <td className={TD}>{row.employee_name}</td>
              <td className={TD}>{row.request_type}</td>
              <td className={TD}>{formatDate(row.from_date)}</td>
              <td className={TD}>{formatDate(row.to_date)}</td>
              <td className={`${TD} tabular-nums`}>{formatNumber(row.days)}</td>
              <td className={`${TD} text-right`}>
                <Button size="sm" disabled={busy} onClick={() => onSubmit(row.name)}>
                  Ghi sổ phép
                </Button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  )
}
