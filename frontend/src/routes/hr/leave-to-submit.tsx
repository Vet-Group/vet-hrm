import { useState } from 'react'
import { Button, Notice, PageHeader, QueryState, formatDate, formatNumber, useMutation, type UiError } from '@vet/ui'
import { REQUEST_METHOD, useLeaveToSubmit } from '../../lib/hr-api'
import type { LeaveToSubmit } from '../../types/hr'
import { ConfirmDialog } from './confirm-dialog'
import { ErrorNotice } from './error-notice'
import { RequestTabs } from './requests'
import { Empty, Panel } from './table'

/** "Phép chờ ghi sổ": approved leave HR posts to the ledger, one row at a time, oldest first. */
export function HrLeaveToSubmit() {
  const query = useLeaveToSubmit()
  const submit = useMutation<{ name: string }, { name: string; message: string }>(REQUEST_METHOD.submitLeave)
  const [done, setDone] = useState<string | null>(null)
  const [error, setError] = useState<UiError | null>(null)
  const [asking, setAsking] = useState<LeaveToSubmit | null>(null)

  async function post(name: string) {
    setError(null)
    try {
      setDone((await submit.run({ name })).message)
      setAsking(null)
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
      {error && !asking ? <ErrorNotice error={error} /> : null}
      <QueryState query={query}>
        {(rows) => (
          <LeaveList
            rows={rows}
            busy={submit.busy}
            onSubmit={(row) => {
              setError(null)
              setAsking(row)
            }}
          />
        )}
      </QueryState>
      <ConfirmDialog
        open={asking !== null}
        title="Ghi sổ phép này?"
        confirmLabel="Ghi sổ phép"
        busy={submit.busy}
        error={error}
        onConfirm={() => asking && void post(asking.name)}
        onClose={() => setAsking(null)}
      >
        {asking ? <p className="m-0 font-medium">{`${asking.employee_name} · ${what(asking)}`}</p> : null}
        <p className="m-0">Số ngày này được trừ vào sổ phép.</p>
      </ConfirmDialog>
    </div>
  )
}

/** "Nghỉ phép · 05/01/2027 – 07/01/2027 · 3 ngày". */
const what = (row: LeaveToSubmit): string =>
  `${row.request_type} · ${formatDate(row.from_date)}${row.to_date === row.from_date ? '' : ` – ${formatDate(row.to_date)}`} · ${formatNumber(row.days)} ngày`

/** One row per leave: who and what on the left, when and the button on the right; on a phone they stack. */
function LeaveList({ rows, busy, onSubmit }: { rows: LeaveToSubmit[]; busy: boolean; onSubmit: (row: LeaveToSubmit) => void }) {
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
              <span className="text-[12.5px] text-muted">{what(row)}</span>
            </span>
            <span>
              <Button size="touch" disabled={busy} onClick={() => onSubmit(row)}>
                Ghi sổ phép
              </Button>
            </span>
          </li>
        ))}
      </ul>
    </Panel>
  )
}
