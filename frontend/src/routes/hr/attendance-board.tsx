import { useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { Badge, Button, Field, Notice, PageHeader, QueryState, ReasonDialog, Select, formatDate, useMutation } from '@vet/ui'
import { ATTENDANCE_METHOD, QUEUE_KIND_LABEL, REASON_LABEL, askedMonth, monthOptions, useAttendanceBoard } from '../../lib/attendance-api'
import { monthInText, monthLabel, requestPath, spanText } from '../../lib/hr-api'
import type { AttendanceBoard, QueueRow } from '../../types/attendance'
import { BoardCards, BoardGrid, Legend } from './attendance-grid'
import { PersonPanel } from './attendance-panel'
import { LEAVE_QUESTION } from './leave-guard'
import { Empty, Panel } from './table'

const QUEUE_TONE = { blocked: 'danger', pending: 'info' } as const

/** "Bảng công": every person's month as a grid of days, what HR must look at, and the lock of the month. */
export function HrAttendanceBoard() {
  const [params, setParams] = useSearchParams()
  const month = askedMonth(params.get('month'))
  const open = params.get('open')
  const day = params.get('day')
  const query = useAttendanceBoard(month)
  const [dialog, setDialog] = useState<'lock' | 'unlock' | null>(null)
  const [done, setDone] = useState<string | null>(null)

  // An unsaved edit of a person's workdays: asked before the panel moves off it.
  const unsaved = useRef(false)
  const navigate = useNavigate()
  const opened = (useLocation().state as { panel?: boolean } | null)?.panel === true

  const change = (next: Record<string, string | null>) => {
    if (unsaved.current && !window.confirm(LEAVE_QUESTION)) return
    unsaved.current = false
    setDone(null)
    // Closing a panel this screen opened goes back to the board's own history entry.
    if (next.open === null && !('month' in next) && opened) return void navigate(-1)
    setParams(
      (previous) => {
        const merged = new URLSearchParams(previous)
        for (const [key, value] of Object.entries(next)) {
          if (value === null) merged.delete(key)
          else merged.set(key, value)
        }
        return merged
      },
      // A panel is a history entry of its own, so the Back button closes it.
      { replace: !(next.open && !open), state: next.open && !open ? { panel: true } : opened ? { panel: true } : null },
    )
  }

  return (
    <div className="flex min-w-0 items-start gap-4">
      <div className="flex min-w-0 flex-1 flex-col gap-4">
        <PageHeader title="Bảng công" />
        <Field label="Tháng" className="max-w-[240px]">
          <Select value={month} onChange={(event) => change({ month: event.target.value, open: null, day: null })}>
            {monthOptions(month).map((value) => (
              <option key={value} value={value}>
                {monthLabel(value)}
              </option>
            ))}
          </Select>
        </Field>
        {done ? <Notice tone="success" title={done} /> : null}
        <QueryState query={query}>
          {(board) => (
            <>
              <Month board={board} onLock={() => setDialog('lock')} onUnlock={() => setDialog('unlock')} />
              <Queue board={board} onOpen={(employee, date) => change({ open: employee, day: date })} />
              <section aria-label={`Bảng công ${monthInText(month)}`} className="flex min-w-0 flex-col gap-3">
                <h2 className="m-0 text-[15px] font-semibold">{`Công từng người (${board.people.length})`}</h2>
                {board.people.length ? (
                  <>
                    <Legend />
                    <Panel label={`Lưới công ${monthInText(month)}`}>
                      <BoardGrid month={month} people={board.people} open={open} onOpen={(employee) => change({ open: employee, day: null })} />
                    </Panel>
                    <BoardCards people={board.people} open={open} onOpen={(employee) => change({ open: employee, day: null })} />
                  </>
                ) : (
                  <Panel label="Công từng người">
                    <Empty>{`Chưa có bản ghi công của ${monthInText(month)}.`}</Empty>
                  </Panel>
                )}
              </section>
              <LockDialogs
                month={month}
                board={board}
                dialog={dialog}
                onClose={() => setDialog(null)}
                onDone={(message) => {
                  setDone(message)
                  setDialog(null)
                  query.reload()
                }}
              />
            </>
          )}
        </QueryState>
      </div>
      <PersonPanel
        key={`${open}-${query.data?.locked_count}`}
        employee={open}
        month={month}
        day={day}
        queue={query.data?.queue ?? []}
        canWrite={query.data?.can_write ?? false}
        standardDays={query.data?.standard_days ?? 0}
        onClose={() => change({ open: null, day: null })}
        onChanged={query.reload}
        onDirty={(dirty) => {
          unsaved.current = dirty
        }}
      />
    </div>
  )
}

/** The state of the month and the one button that changes it, with the reason next to it when it cannot be pressed. */
function Month({ board, onLock, onUnlock }: { board: AttendanceBoard; onLock: () => void; onUnlock: () => void }) {
  const blocked = board.queue.filter((row) => row.kind === 'blocked').length
  const partly = board.locked_count > 0 && !board.locked
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
      <ul aria-label="Tóm tắt" className="m-0 flex list-none flex-wrap items-center gap-x-5 gap-y-1 p-0 text-[13.5px]">
        <li>{`Số người: ${board.people.length}`}</li>
        <li>{`Việc cần xử lý: ${board.queue.length}`}</li>
        <li>
          <Badge tone={board.locked ? 'neutral' : 'info'}>{board.locked ? 'Đã khoá' : partly ? `Khoá ${board.locked_count}/${board.people.length}` : 'Chưa khoá'}</Badge>
        </li>
      </ul>
      {board.can_write && board.people.length ? (
        board.locked || partly ? (
          <span className="flex flex-wrap items-center gap-2">
            <Button size="touch" onClick={onUnlock}>
              Mở khoá tháng
            </Button>
            {partly ? <span className="text-[13px] text-danger-strong">{`Còn ${board.people.length - board.locked_count} bản ghi chưa khoá: mở khoá rồi khoá lại.`}</span> : null}
          </span>
        ) : (
          <span className="flex flex-wrap items-center gap-2">
            <Button variant="primary" size="touch" disabled={blocked > 0} onClick={onLock}>
              Khoá tháng
            </Button>
            {blocked > 0 ? <span className="text-[13px] text-danger-strong">{`Còn ${blocked} người có lần chấm công chưa xác thực.`}</span> : null}
          </span>
        )
      ) : null}
    </div>
  )
}

function LockDialogs({
  month,
  board,
  dialog,
  onClose,
  onDone,
}: {
  month: string
  board: AttendanceBoard
  dialog: 'lock' | 'unlock' | null
  onClose: () => void
  onDone: (message: string) => void
}) {
  const lock = useMutation<{ month: string; reason: string }, number>(ATTENDANCE_METHOD.lock)
  const unlock = useMutation<{ month: string; reason: string }, number>(ATTENDANCE_METHOD.unlock)
  return (
    <>
      <ReasonDialog
        open={dialog === 'lock'}
        title={`Khoá công ${monthInText(month)}`}
        description={board.queue.length ? `Còn ${board.queue.length} việc cần xử lý.` : 'Không còn việc cần xử lý.'}
        reasonLabel="Lý do khoá"
        confirmLabel="Khoá tháng"
        run={async (reason) => `Đã khoá ${await lock.run({ month, reason })} bản ghi công của ${monthInText(month)}.`}
        onClose={onClose}
        onDone={onDone}
      />
      <ReasonDialog
        open={dialog === 'unlock'}
        title={`Mở khoá công ${monthInText(month)}`}
        description={`${board.locked_count} bản ghi đang khoá.`}
        reasonLabel="Lý do mở khoá"
        confirmLabel="Mở khoá tháng"
        run={async (reason) => `Đã mở khoá ${await unlock.run({ month, reason })} bản ghi công của ${monthInText(month)}.`}
        onClose={onClose}
        onDone={onDone}
      />
    </>
  )
}

/** The people-days and requests HR must look at: as many rows as the count in its heading. */
function Queue({ board, onOpen }: { board: AttendanceBoard; onOpen: (employee: string, date: string | null) => void }) {
  return (
    <section aria-label="Việc cần xử lý" className="flex min-w-0 flex-col gap-2">
      <h2 className="m-0 text-[15px] font-semibold">{`Việc cần xử lý (${board.queue.length})`}</h2>
      <Panel label="Danh sách việc cần xử lý">
        {board.queue.length ? (
          <ul className="m-0 max-h-[320px] list-none overflow-y-auto p-0">
            {board.queue.map((row, index) => (
              <li
                key={`${row.kind}-${row.employee}-${row.date ?? index}-${row.kind === 'pending' ? row.request : ''}`}
                className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 border-t border-divider px-4 py-2 first:border-t-0"
              >
                <span className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
                  <span className="font-medium">{row.employee_name}</span>
                  <Reasons row={row} />
                  <span className="text-[13px] text-muted">{detail(row)}</span>
                </span>
                {row.kind === 'pending' ? (
                  <Button size="touch" asChild>
                    <Link to={requestPath(row.request, false)}>Mở đơn</Link>
                  </Button>
                ) : (
                  <Button size="touch" onClick={() => onOpen(row.employee, row.date)}>
                    Xem
                  </Button>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <Empty>Không có việc cần xử lý.</Empty>
        )}
      </Panel>
    </section>
  )
}

/** Why a row is in the queue, in the words of the chips: one badge per reason. */
function Reasons({ row }: { row: QueueRow }) {
  if (row.kind === 'day')
    return (
      <>
        {row.reasons.map((reason) => (
          <Badge key={reason} tone="danger">
            {REASON_LABEL[reason]}
          </Badge>
        ))}
      </>
    )
  return <Badge tone={QUEUE_TONE[row.kind]}>{QUEUE_KIND_LABEL[row.kind]}</Badge>
}

function detail(row: QueueRow): string {
  if (row.kind === 'day') return formatDate(row.date)
  if (row.kind === 'pending') return `${row.request_type ?? 'Đơn riêng tư'} · ${spanText(row.start_at, row.end_at)}`
  return `${row.count} lần`
}
