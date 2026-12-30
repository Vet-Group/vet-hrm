import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { Badge, Button, Field, Input, Notice, PageHeader, QueryState, ReasonDialog, ReasonField, Select, cn, formatDate, formatNumber, useMutation, type UiError } from '@vet/ui'
import { ATTENDANCE_METHOD, QUEUE_KIND_LABEL, REASON_LABEL, askedMonth, blankDaysText, filterBoard, monthOptions, useAttendanceBoard, type BoardFilter } from '../../lib/attendance-api'
import { HR_PATH, monthInText, monthLabel, requestPath, spanText, useLeaveToSubmit } from '../../lib/hr-api'
import type { AttendanceBoard, QueueRow } from '../../types/attendance'
import { BoardCards, BoardGrid, Legend } from './attendance-grid'
import { PersonPanel } from './attendance-panel'
import { ConfirmDialog } from './confirm-dialog'
import { LEAVE_QUESTION } from './leave-guard'
import { FILTER_WIDTH, ListFilters, SEARCH_WIDTH } from './list-filters'
import { Empty, Panel, SCREEN } from './table'

const QUEUE_TONE = { blocked: 'danger', absent: 'danger', pending: 'info' } as const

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
    // Another day of the same person keeps the panel, and the edit in it.
    if ('month' in next || next.open !== open) {
      if (unsaved.current && !window.confirm(LEAVE_QUESTION)) return
      unsaved.current = false
    }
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
      <div className={cn(SCREEN, 'flex-1')}>
        <PageHeader title="Bảng công" />
        <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
          <Field label="Tháng" className="w-[200px] mobile:w-full">
            <Select value={month} onChange={(event) => change({ month: event.target.value, open: null, day: null })}>
              {monthOptions(month).map((value) => (
                <option key={value} value={value}>
                  {monthLabel(value)}
                </option>
              ))}
            </Select>
          </Field>
          {query.data && !query.error ? <Month board={query.data} onLock={() => setDialog('lock')} onUnlock={() => setDialog('unlock')} /> : null}
        </div>
        {done ? <Notice tone="success" title={done} /> : null}
        <QueryState query={query}>
          {(board) => (
            <>
              <Queue board={board} onOpen={(employee, date) => change({ open: employee, day: date })} />
              <People month={month} board={board} open={open} day={day} onOpen={(employee, date) => change({ open: employee, day: date })} />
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

/** Everyone's month under the filters of the address: the grid, and cards on a phone. */
function People({ month, board, open, day, onOpen }: { month: string; board: AttendanceBoard; open: string | null; day: string | null; onOpen: (employee: string, day: string | null) => void }) {
  const [params, setParams] = useSearchParams()
  const name = params.get('q') ?? ''
  // The box keeps its own text: the router writes the address in a transition, too late for fast typing.
  const [typed, setTyped] = useState(name)
  const sent = useRef(name)
  useEffect(() => {
    if (name === sent.current) return
    sent.current = name
    setTyped(name)
  }, [name])
  const department = params.get('department') ?? ''
  const asked = params.get('show')
  const show: BoardFilter['show'] = asked === 'attention' || asked === 'blocked' ? asked : null
  const found = useMemo(() => filterBoard(board, { name, department, show }), [board, name, department, show])
  const departments = useMemo(() => [...new Set(board.people.flatMap((person) => person.department ?? []))].sort((a, b) => a.localeCompare(b, 'vi')), [board])
  // The open panel stays. Its history entry loses `panel`, so closing it no longer goes back to the older filters.
  const set = (next: Record<string, string | null>) =>
    setParams(
      (previous) => {
        const merged = new URLSearchParams(previous)
        for (const [key, value] of Object.entries(next)) {
          if (value) merged.set(key, value)
          else merged.delete(key)
        }
        return merged
      },
      { replace: true },
    )
  const all = board.people.length
  if (!all)
    return (
      <Panel label="Công từng người">
        <Empty>{`Chưa có bản ghi công của ${monthInText(month)}.`}</Empty>
      </Panel>
    )
  const shown = found.people.length
  return (
    <section aria-label={`Bảng công ${monthInText(month)}`} className="flex min-w-0 flex-col gap-3">
      <h2 className="m-0 text-[15px] font-semibold" aria-live="polite">{`Công từng người (${shown === all ? all : `${shown} trong ${all}`})`}</h2>
      <ListFilters
        active={Number(department !== '') + Number(show !== null)}
        search={
          <Field label="Tìm theo tên" className={SEARCH_WIDTH}>
            <Input
              type="search"
              value={typed}
              maxLength={80}
              onChange={(event) => {
                sent.current = event.target.value
                setTyped(event.target.value)
                set({ q: event.target.value })
              }}
            />
          </Field>
        }
      >
        {departments.length ? (
          <Field label="Phòng ban" className={FILTER_WIDTH}>
            <Select value={department} onChange={(event) => set({ department: event.target.value })}>
              <option value="">Tất cả</option>
              {/* One the address names and this month does not have: shown, so it can be taken off. */}
              {(department && !departments.includes(department) ? [department, ...departments] : departments).map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </Select>
          </Field>
        ) : null}
        <Toggle label="Chỉ người cần xem" n={found.attention} active={show === 'attention'} onClick={() => set({ show: show === 'attention' ? null : 'attention' })} />
        {found.blocked || show === 'blocked' ? (
          <Toggle label="Chưa xác thực" n={found.blocked} active={show === 'blocked'} onClick={() => set({ show: show === 'blocked' ? null : 'blocked' })} />
        ) : null}
      </ListFilters>
      {shown ? (
        <>
          <Legend />
          <div className="min-w-0 mobile:hidden">
            <Panel label={`Lưới công ${monthInText(month)}`}>
              <BoardGrid month={month} people={found.people} everyone={board.people} open={open} day={day} onOpen={onOpen} />
            </Panel>
          </div>
          <BoardCards people={found.people} open={open} onOpen={(employee) => onOpen(employee, null)} />
        </>
      ) : (
        <Panel label="Công từng người">
          <Empty>Không có ai khớp bộ lọc.</Empty>
          <div className="px-4 pb-4">
            <Button size="touch" onClick={() => set({ q: null, department: null, show: null })}>
              Xoá lọc
            </Button>
          </div>
        </Panel>
      )}
    </section>
  )
}

/** A filter that is on or off, with how many people it leaves. */
function Toggle({ label, n, active, onClick }: { label: string; n: number; active: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className="inline-flex min-h-9 items-center rounded-pill border border-line bg-surface px-3 text-[13px] text-fg hover:bg-selected aria-pressed:border-fg aria-pressed:bg-selected aria-pressed:font-medium mobile:min-h-11"
    >
      {`${label} (${formatNumber(n)})`}
    </button>
  )
}

/** The state of the month and the one button that changes it, with the reason next to it when it cannot be pressed. */
function Month({ board, onLock, onUnlock }: { board: AttendanceBoard; onLock: () => void; onUnlock: () => void }) {
  const blocked = board.queue.filter((row) => row.kind === 'blocked').length
  const partly = board.locked_count > 0 && !board.locked
  return (
    <div className="flex min-h-9 flex-wrap items-center gap-x-3 gap-y-2">
      <Badge tone={board.locked ? 'neutral' : 'info'}>{board.locked ? 'Đã khoá' : partly ? `Khoá ${board.locked_count}/${board.people.length}` : 'Chưa khoá'}</Badge>
      {board.can_write && board.people.length ? (
        board.locked || partly ? (
          <>
            <Button size="touch" onClick={onUnlock}>
              Mở khoá tháng
            </Button>
            {partly ? <span className="text-[13px] text-danger-strong">{`Còn ${board.people.length - board.locked_count} bản ghi chưa khoá: mở khoá rồi khoá lại.`}</span> : null}
          </>
        ) : (
          <>
            <Button variant="primary" size="touch" disabled={blocked > 0} onClick={onLock}>
              Khoá tháng
            </Button>
            {blocked > 0 ? <span className="text-[13px] text-danger-strong">{`Còn ${blocked} người có lần chấm công chưa xác thực.`}</span> : null}
          </>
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
  const unlock = useMutation<{ month: string; reason: string }, number>(ATTENDANCE_METHOD.unlock)
  return (
    <>
      {dialog === 'lock' ? <LockDialog month={month} queued={board.queue.length} onClose={onClose} onDone={onDone} /> : null}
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

/** The lock of the month, with the approved leaves of it HR has still to post: a warning, never a block. */
function LockDialog({ month, queued, onClose, onDone }: { month: string; queued: number; onClose: () => void; onDone: (message: string) => void }) {
  const lock = useMutation<{ month: string; reason: string }, number>(ATTENDANCE_METHOD.lock)
  const leaves = useLeaveToSubmit()
  const [reason, setReason] = useState('')
  const [tried, setTried] = useState(false)
  const [error, setError] = useState<UiError | null>(null)
  const unposted = leaves.data?.filter((leave) => leave.from_date <= `${month}-31` && leave.to_date >= `${month}-01`).length

  async function confirm() {
    setTried(true)
    if (!reason.trim()) return document.querySelector<HTMLElement>('[role="dialog"] textarea')?.focus()
    setError(null)
    try {
      onDone(`Đã khoá ${await lock.run({ month, reason: reason.trim() })} bản ghi công của ${monthInText(month)}.`)
    } catch (failure) {
      setError(failure as UiError)
    }
  }

  return (
    <ConfirmDialog open title={`Khoá công ${monthInText(month)}`} confirmLabel="Khoá tháng" busy={lock.busy} error={error} onConfirm={() => void confirm()} onClose={onClose}>
      <div role="status" className="flex flex-col gap-2">
        <p className="m-0">{queued ? `Còn ${queued} việc cần xử lý.` : 'Không còn việc cần xử lý.'}</p>
        {unposted || leaves.error ? (
          <p className="m-0 text-danger-strong">
            {unposted ? `Còn ${unposted} đơn nghỉ đã duyệt trong tháng chờ ghi sổ. ` : 'Chưa đọc được đơn nghỉ chờ ghi sổ. '}
            <Link to={HR_PATH.leaveToSubmit} className="underline underline-offset-2">
              Mở phép chờ ghi sổ
            </Link>
          </p>
        ) : unposted === undefined ? (
          <p className="m-0 text-muted">Đang xem đơn nghỉ chờ ghi sổ…</p>
        ) : null}
      </div>
      <ReasonField value={reason} onChange={setReason} label="Lý do khoá" error={tried && !reason.trim() ? 'Cần ghi lý do.' : undefined} />
    </ConfirmDialog>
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
                  <span className="min-w-40 font-medium mobile:min-w-0">{row.employee_name}</span>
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
  if (row.kind === 'absent') return `${blankDaysText(row.count)}, sớm nhất ${formatDate(row.date)}`
  return `${row.count} lần`
}
