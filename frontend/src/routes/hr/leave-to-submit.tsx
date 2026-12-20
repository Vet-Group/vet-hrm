import { useState } from 'react'
import { Button, ErrorNotice, Notice, PageHeader, QueryState, formatDate, formatNumber, useMutation, type UiError } from '@vet/ui'
import { REQUEST_METHOD, useLeaveToSubmit } from '../../lib/hr-api'
import type { LeaveToSubmit } from '../../types/hr'
import { RequestTabs } from './requests'
import { Empty, Panel } from './table'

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
      <QueryState query={query}>{(rows) => <LeaveList rows={rows} busy={submit.busy} onSubmit={post} />}</QueryState>
    </div>
  )
}

/** One row per leave: who and what on the left, when and the button on the right; on a phone they stack. */
function LeaveList({ rows, busy, onSubmit }: { rows: LeaveToSubmit[]; busy: boolean; onSubmit: (name: string) => void }) {
  if (!rows.length) return <Panel label="Phép chờ ghi sổ"><Empty>Không có phép chờ ghi sổ.</Empty></Panel>
  return (
    <Panel label="Phép chờ ghi sổ">
      <ul aria-label="Phép chờ ghi sổ" className="m-0 list-none p-0">
        {rows.map((row) => (
          <li
            key={row.name}
            className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-2 border-t border-divider px-4 py-3 first:border-t-0 mobile:grid-cols-1"
          >
            <span className="flex min-w-0 flex-col gap-0.5">
              <span className="text-[13.5px] font-medium">{row.employee_name}</span>
              <span className="text-[12.5px] text-muted">
                {row.request_type} · {formatDate(row.from_date)}
                {row.to_date === row.from_date ? '' : ` – ${formatDate(row.to_date)}`} · {formatNumber(row.days)} ngày
              </span>
            </span>
            <span>
              <Button size="touch" disabled={busy} onClick={() => onSubmit(row.name)}>
                Ghi sổ phép
              </Button>
            </span>
          </li>
        ))}
      </ul>
    </Panel>
  )
}
