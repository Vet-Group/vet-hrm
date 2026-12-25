import { useEffect, useRef, useState } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { BULK_BAR_ROOM, BulkBar, Button, Notice, formatNumber, useMutation, type UiError } from '@vet/ui'
import { PRIVATE_LABEL, REQUEST_METHOD, requestPath, spanText } from '../../lib/hr-api'
import type { HrRequestRow, RequestsApproval } from '../../types/hr'
import { ConfirmDialog } from './confirm-dialog'

/** The most requests approved at once (`BULK_LIMIT` of `vet_hrm/requests/rules.py`). */
export const BULK_LIMIT = 20

/**
 * What came of approving several: the answer, null when none came and the requests may or may not be approved, and the
 * rows it was asked for (they may be gone from the list by now).
 */
export interface BulkOutcome {
  answer: RequestsApproval | null
  rows: HrRequestRow[]
}

/** "Nguyen Van A · Đi trễ · 05/01/2027 · Sáng". */
export const rowText = (row: HrRequestRow): string => `${row.employee_name} · ${row.request_type ?? PRIVATE_LABEL} · ${spanText(row.start_at, row.end_at, row.session)}`

/** "Dùng phép năm · Lý do: …": what else the page of the request tells who decides it; '' when there is nothing. */
const moreText = (row: HrRequestRow): string => [row.uses_annual_leave ? 'Dùng phép năm' : '', row.reason ? `Lý do: ${row.reason}` : ''].filter(Boolean).join(' · ')

/** Whether a failure leaves open what the server did: no answer came, or the proxy gave up on it. */
const isUnknown = ({ kind, status }: UiError): boolean => kind === 'offline' || [502, 503, 504].includes(status ?? 0)

/** The rows of a list that are ticked: only ones the server marks, so a row decided meanwhile falls out by itself. */
export function usePicked(rows: HrRequestRow[]) {
  const [names, setNames] = useState<ReadonlySet<string>>(new Set())
  const offered = rows.filter((row) => row.can_bulk)
  const chosen = offered.filter((row) => names.has(row.name))
  const most = offered.slice(0, BULK_LIMIT)
  return {
    offered,
    chosen,
    full: chosen.length >= BULK_LIMIT,
    all: chosen.length === 0 ? false : chosen.length >= most.length ? true : ('indeterminate' as const),
    has: (name: string) => names.has(name),
    toggle: (name: string) => setNames(new Set(names.has(name) ? [...names].filter((other) => other !== name) : [...names, name])),
    toggleAll: () => setNames(new Set(chosen.length >= most.length ? [] : most.map((row) => row.name))),
    clear: () => setNames(new Set()),
  }
}

/** The bar of the ticked requests: how many, and one button that approves them after a question. */
export function ApproveBar({ rows, onClear, onDone }: { rows: HrRequestRow[]; onClear: () => void; onDone: (outcome: BulkOutcome) => void }) {
  const approve = useMutation<{ names: string[] }, RequestsApproval>(REQUEST_METHOD.approveMany)
  const [asking, setAsking] = useState(false)
  const [error, setError] = useState<UiError | null>(null)
  const label = `Duyệt ${formatNumber(rows.length)} đơn`

  async function confirm() {
    setError(null)
    let answer: RequestsApproval | null = null
    try {
      answer = await approve.run({ names: rows.map((row) => row.name) })
    } catch (failure) {
      if (!isUnknown(failure as UiError)) return setError(failure as UiError)
    }
    setAsking(false)
    onDone({ answer, rows })
  }

  if (!rows.length) return null
  return (
    <>
      <div aria-hidden className={BULK_BAR_ROOM} />
      <div className="sticky bottom-3 z-10 mobile:static">
        <BulkBar selected={rows.length} total={rows.length} allMatching={false} onSelectAllMatching={() => {}} onClear={onClear}>
          {rows.length >= BULK_LIMIT ? <span className="text-[13px] text-muted">{`Tối đa ${BULK_LIMIT} đơn một lần`}</span> : null}
          <Button
            variant="primary"
            size="touch"
            onClick={() => {
              setError(null)
              setAsking(true)
            }}
          >
            {label}
          </Button>
        </BulkBar>
      </div>
      <ConfirmDialog open={asking} title={`${label}?`} confirmLabel={label} busy={approve.busy} error={error} onConfirm={() => void confirm()} onClose={() => setAsking(false)}>
        {/* A long list scrolls on a phone: a full-height box would put its confirm button where the bar's was just tapped. */}
        <ul aria-label="Đơn sẽ duyệt" className="m-0 flex list-none flex-col gap-1.5 overflow-y-auto p-0 text-[13.5px] mobile:max-h-[40dvh]">
          {rows.map((row) => (
            <li key={row.name} className="flex flex-col [overflow-wrap:anywhere]">
              <span>{rowText(row)}</span>
              {moreText(row) ? <span className="text-[12.5px] text-muted">{moreText(row)}</span> : null}
            </li>
          ))}
        </ul>
      </ConfirmDialog>
    </>
  )
}

/** What was approved, and for each reason the requests that were not, to open one by one. */
export function BulkResult({ outcome }: { outcome: BulkOutcome }) {
  const box = useRef<HTMLDivElement>(null)
  // The button that was pressed is gone with the bar: the focus goes to what came of it.
  useEffect(() => box.current?.focus(), [outcome])
  const { pathname, search } = useLocation()
  const refused = new Map<string, HrRequestRow[]>()
  for (const { name, reason } of outcome.answer?.results ?? []) {
    const row = reason ? outcome.rows.find((asked) => asked.name === name) : undefined
    if (reason && row) refused.set(reason, [...(refused.get(reason) ?? []), row])
  }
  return (
    <div ref={box} tabIndex={-1} className="outline-none">
      <Notice tone={refused.size || !outcome.answer ? 'warn' : 'success'} title={outcome.answer?.message ?? 'Chưa rõ kết quả duyệt, hãy xem lại danh sách.'}>
        {refused.size ? (
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {[...refused].map(([reason, rows]) => (
              <li key={reason}>
                {`${reason} `}
                {rows.map((row, index) => (
                  <span key={row.name}>
                    {index ? ', ' : ''}
                    <Link to={requestPath(row.name, false)} state={{ path: pathname, list: search }} className="text-inherit underline mobile:inline-flex mobile:min-h-11 mobile:items-center">
                      {rowText(row)}
                    </Link>
                  </span>
                ))}
              </li>
            ))}
          </ul>
        ) : null}
      </Notice>
    </div>
  )
}
