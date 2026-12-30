import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import {
  ActionToast,
  Button,
  ChangeBlock,
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  FieldRow,
  Notice,
  PageHeader,
  QueryState,
  ReasonField,
  formatNumber,
  todayInVietnam,
  formatServerDayTime,
  useMutation,
  type ChangeField,
  type Mutation,
  type Toast,
  type UiError,
} from '@vet/ui'
import { HR_PATH, PRIVATE_LABEL, REQUEST_METHOD, deskForm, itemsText, requestPath, spanText, useHrPage, useRequestDetail } from '../../lib/hr-api'
import type { RequestDecision, RequestDetail, RequestQueue } from '../../types/hr'
import { ErrorNotice } from './error-notice'
import { useLeaveGuard } from './leave-guard'
import { RequestTimeline } from './request-timeline'
import { Panel, RequestStatus } from './table'
import { TeamStrip } from './team-strip'

const TOAST_MS = 6000
/** The buttons of a request reached from another one do nothing for this long: a double click (up to 900 ms in Windows) decides one request, not two. */
const SAME_GESTURE_MS = 1000
/** They look it too, and keep the focus, which `disabled` would drop. */
const WAITING = 'aria-disabled:cursor-not-allowed aria-disabled:opacity-50'

/** What the address carries: the list it was opened from (its path and query string), and whether the page before was another request. */
interface PageState {
  path?: string
  list?: string
  moved?: boolean
}

/**
 * One request: what it asks, where it waits, what happened. Its requester withdraws it while it is open; the decider
 * of the step it waits on approves or rejects it (the decision box, reached from My Work and the bell) and goes on to the
 * next one that waits on them; HR cancels it. The server answers what the reader may do (`can_*`) and checks again on
 * every action.
 */
export function HrRequestDetail() {
  const { name = '' } = useParams()
  // Above the page of one request: the confirmation of a decision stays while the next request opens.
  const [toast, setToast] = useState<Toast | null>(null)
  useEffect(() => {
    if (!toast) return
    const timer = setTimeout(() => setToast(null), TOAST_MS)
    return () => clearTimeout(timer)
  }, [toast])
  const close = () => setToast(null)
  return (
    <>
      {/* A new request starts with nothing done and no reason typed. */}
      <RequestPage key={name} name={name} onToast={(text) => setToast((last) => (text ? { id: (last?.id ?? 0) + 1, text } : null))} />
      {/* The close button stays beside a short message: a second row would cover the buttons of the next request on a phone. */}
      <div className="[&_p]:basis-auto">
        <ActionToast toast={toast} onNext={close} onClose={close} />
      </div>
    </>
  )
}

/** Where a decider goes after a decision: their own work, as the request may no longer be theirs to read. */
const AFTER_DECISION = '/my-work'

function RequestPage({ name, onToast }: { name: string; onToast: (text: string | null) => void }) {
  const query = useRequestDetail(name)
  const [done, setDone] = useState<string | null>(null)
  const [decided, setDecided] = useState<RequestDecision | null>(null)
  const decide = useMutation<DecideArgs, RequestDecision>(REQUEST_METHOD.decide)
  const state = useLocation().state as PageState | null
  const list = state?.list
  // Without the path: the list the person may open.
  const lists = useHrPage() ? HR_PATH.requests : HR_PATH.toDecide
  const moved = Boolean(state?.moved)
  const navigate = useNavigate()
  const top = useRef<HTMLDivElement>(null)
  const settled = Boolean(query.data ?? query.error)
  useEffect(() => {
    if (!moved || !settled) return
    // The button that was pressed is gone: the keyboard and the view go on from the head of this request, once it can be read.
    top.current?.focus({ preventScroll: true })
    top.current?.scrollIntoView?.({ block: 'start' })
  }, [moved, settled])
  const here = useRef(false)
  useEffect(() => {
    here.current = true
    return () => {
      here.current = false
    }
  }, [])

  function onDecided(answer: RequestDecision) {
    const { message, next } = answer
    // Someone who left while it was sent stays where they went.
    if (!here.current) return onToast(message)
    onToast(next ? message : null)
    if (next) void navigate(requestPath(next, false), { replace: true, state: { ...state, moved: true } satisfies PageState })
    else setDecided(answer)
  }

  if (decided) {
    // No reload: a decider reads a request only while it waits on them, so the server refuses it now.
    return (
      <div className="flex min-w-0 max-w-[720px] flex-col gap-4">
        <PageHeader title={name} />
        <Notice tone="success" title={decided.message}>
          {decided.next === null ? 'Không thấy đơn nào khác đang chờ bạn duyệt.' : null}
        </Notice>
        <div className="flex flex-wrap gap-2">
          {list === undefined ? null : (
            <Button variant="primary" size="touch" asChild>
              <Link to={`${state?.path ?? lists}${list}`}>Về danh sách đơn</Link>
            </Button>
          )}
          <Button size="touch" asChild>
            <Link to={AFTER_DECISION}>Về Việc của tôi</Link>
          </Button>
        </div>
      </div>
    )
  }
  return (
    <div
      ref={top}
      tabIndex={-1}
      role="region"
      aria-label={query.data ? `${query.data.label ?? PRIVATE_LABEL} · ${query.data.employee_name}` : name}
      className="flex min-w-0 max-w-[720px] scroll-mt-24 flex-col gap-4 outline-none"
    >
      {query.data ? null : <PageHeader title={name} />}
      <QueryState query={query}>
        {(doc) => (
          <>
            <PageHeader title={doc.label ?? PRIVATE_LABEL} subtitle={`${doc.name} · ${doc.employee_name}`} actions={doc.queue && doc.queue.total > 1 ? <Pager queue={doc.queue} locked={decide.busy} state={{ ...state, moved: true }} /> : undefined} />
            {done ? <Notice tone="success" title={done} /> : null}
            <DecisionBox
              doc={doc}
              moved={moved}
              decide={decide}
              onDecided={onDecided}
              onDone={(message) => {
                setDone(message)
                query.reload()
              }}
            />
            <RequestTimeline doc={doc} />
          </>
        )}
      </QueryState>
    </div>
  )
}

/** The place of the request among those that wait on the reader, with the way to the one before and the one after. Locked while a decision is sent. */
function Pager({ queue, locked, state }: { queue: RequestQueue; locked: boolean; state: PageState }) {
  return (
    <nav aria-label="Đơn chờ bạn duyệt" className="flex items-center gap-2">
      <PagerLink to={locked ? null : queue.previous} label="Đơn trước" state={state}>
        <Chevron d="M10 3 5 8l5 5" />
      </PagerLink>
      <span className="text-[13.5px] text-fg-2">
        <span aria-hidden>{`${formatNumber(queue.position)} / ${formatNumber(queue.total)}`}</span>
        <span className="sr-only">{`Đơn ${queue.position} trong ${queue.total} đơn chờ bạn duyệt`}</span>
      </span>
      <PagerLink to={locked ? null : queue.next} label="Đơn sau" state={state}>
        <Chevron d="m6 3 5 5-5 5" />
      </PagerLink>
    </nav>
  )
}

function PagerLink({ to, label, state, children }: { to: string | null; label: string; state: PageState; children: ReactNode }) {
  if (!to)
    return (
      <Button size="icon" aria-label={label} disabled>
        {children}
      </Button>
    )
  return (
    <Button size="icon" asChild>
      <Link to={requestPath(to, false)} replace state={state} aria-label={label}>
        {children}
      </Link>
    </Button>
  )
}

const Chevron = ({ d }: { d: string }) => (
  <svg aria-hidden viewBox="0 0 16 16" className="size-4" fill="none" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
    <path d={d} />
  </svg>
)

/** Of a leave over two years: what each year is asked and has left. */
const yearsText = (years: NonNullable<NonNullable<RequestDetail['annual_leave']>['years']>): string =>
  years
    .map(({ year, asked, balance }) => `Năm ${year}: xin ${formatNumber(asked)} ngày, ${balance === null ? 'chưa có phép' : `còn ${formatNumber(balance)} ngày`}.`)
    .join(' ')

/** The closed year a request takes days of, with those days: its balance may hold days that the next year has too. */
const closedYear = (leave: RequestDetail['annual_leave']) => leave?.years?.find((year) => year.closed)

/** The days asked and left, for who decides. More than is left, or what cannot be compared, is said by the warning below. */
const annualText = (leave: RequestDetail['annual_leave']): string => {
  if (!leave || leave.over || leave.balance === null || closedYear(leave)) return 'Dùng phép năm'
  return leave.years ? yearsText(leave.years) : `Xin ${formatNumber(leave.asked)} ngày, còn ${formatNumber(leave.balance)} ngày`
}

/** Why the days asked and left of a request need a look before the decision; nothing when they fit. */
function AnnualNotice({ doc }: { doc: RequestDetail }) {
  const leave = doc.annual_leave
  if (!leave) return null
  const { asked, balance, years } = leave
  const each = years ? `${yearsText(years)} ` : ''
  if (balance === null) {
    // A year opens once December's salary is paid, usually within January: until then HR has nothing to do about it.
    const missing = years?.find((year) => year.balance === null)?.year ?? Number(doc.start?.slice(0, 4))
    const why =
      `${missing}-01` >= todayInVietnam().slice(0, 7)
        ? `Phép năm ${missing} mở sau khi trả xong lương tháng 12/${missing - 1}, nên chưa đối chiếu được. Bạn vẫn duyệt được.`
        : 'Phép được cộng tự động theo tháng sau khi có hợp đồng chính thức, nên hiện chưa có số để đối chiếu. Bạn vẫn duyệt được.'
    return (
      <Notice tone="warn" title={`Đơn xin ${formatNumber(asked)} ngày phép năm, nhưng người này chưa có phép năm ${missing}`}>
        {`${each}${why}`}
      </Notice>
    )
  }
  const closed = closedYear(leave)
  if (closed) {
    return (
      <Notice tone="warn" title={`Đơn xin ${formatNumber(closed.asked)} ngày của phép năm ${closed.year} đã đóng`}>
        {`Phép năm ${closed.year + 1} đã mở nên không duyệt được đơn này nữa. Từ chối đơn; HR nhờ người quản trị trừ ${formatNumber(closed.asked)} ngày này vào phép năm ${closed.year + 1}.`}
      </Notice>
    )
  }
  if (!leave.over) return null
  // A quarter day is a late arrival or an early leave, which is approved all the same; a leave takes half a day at least.
  const what = asked > 0.25 ? 'Không duyệt được đơn này: từ chối để người nộp gửi lại, phần vượt sẽ tự tính nghỉ không lương.' : 'Bạn vẫn duyệt được.'
  return (
    <Notice tone="warn" title={years && years.length > 1 ? `Vượt phép năm: xin ${formatNumber(asked)} ngày qua hai năm` : `Vượt phép: còn ${formatNumber(balance)}, xin ${formatNumber(asked)}`}>
      {`${years ? each : 'Đơn dùng nhiều ngày phép năm hơn số còn lại. '}${what}`}
    </Notice>
  )
}

/** What the request asks. Its type and its person are the heading of the page. */
function asked(doc: RequestDetail): ChangeField[] {
  const fields: ChangeField[] = []
  if (doc.is_advance) {
    fields.push({ field: 'start', label: 'Ngày ứng', value: spanText(doc.start, null), state: 'unknown-before' })
    return fields
  }
  fields.push({ field: 'span', label: 'Thời gian', value: spanText(doc.start, doc.end, doc.session), state: 'unknown-before' })
  if (doc.overtime) {
    const { day, night } = doc.overtime
    fields.push({ field: 'overtime', label: 'Tăng ca', value: `${formatNumber(day)} phút ngày · ${formatNumber(night)} phút đêm`, state: 'unknown-before' })
  }
  if (doc.items?.length) fields.push({ field: 'items', label: 'Hạng mục', value: itemsText(doc.items), state: 'unknown-before' })
  if (doc.uses_annual_leave) fields.push({ field: 'annual', label: 'Phép năm', value: annualText(doc.annual_leave), state: 'unknown-before' })
  return fields
}

/** Whether the history names who decided last and when. A request carried from Lark may not. */
const decisionInHistory = (doc: RequestDetail): boolean =>
  doc.history.some((event) => (event.action === 'approved' || event.action === 'rejected') && event.by === doc.decided_by && Boolean(event.at))

type DecideArgs = { name: string; action: string; note?: string }

interface ActionProps {
  doc: RequestDetail
  decide: Mutation<DecideArgs, RequestDecision>
  /** Reached from another request, so perhaps with the click that decided it. */
  moved: boolean
  onDecided: (answer: RequestDecision) => void
  onDone: (message: string) => void
}

function DecisionBox(props: ActionProps) {
  const { doc } = props
  return (
    <Panel label={`Đơn ${doc.name}`}>
      <div className="flex flex-col gap-3 p-3">
        <div>
          {/* The timeline below names the step it waits on; a request without steps says it here. */}
          <RequestStatus status={doc.status} {...(doc.steps?.some((step) => step.state === 'current') ? {} : { waitingOn: doc.waiting_on, approver: doc.approver_name })} />
        </div>
        {doc.workday_tonight ? <Notice tone="info" title="Công sẽ cập nhật sau lượt tính đêm nay" /> : null}
        <ChangeBlock title="Đơn" fields={asked(doc)} />
        <AnnualNotice doc={doc} />
        {doc.reason ? (
          <FieldRow as="section" aria-label="Lý do" label="Lý do" tone="info" valueClassName="whitespace-pre-line">
            {doc.reason}
          </FieldRow>
        ) : null}
        {doc.decided_by && !decisionInHistory(doc) ? (
          <FieldRow label="Người duyệt">
            {doc.decided_by}
            {doc.decided_on ? <span className="text-muted"> · {formatServerDayTime(doc.decided_on)}</span> : null}
          </FieldRow>
        ) : null}
        {doc.status === 'Rejected' && doc.decision_note ? (
          <FieldRow as="section" aria-label="Lý do từ chối" label="Lý do từ chối" tone="warn" valueClassName="whitespace-pre-line">
            {doc.decision_note}
          </FieldRow>
        ) : null}
        {doc.team && doc.start ? <TeamStrip team={doc.team} from={doc.start.slice(0, 10)} to={(doc.end ?? doc.start).slice(0, 10)} /> : null}
        <Actions {...props} />
        <AfterApproval doc={doc} />
      </div>
    </Panel>
  )
}

/** How an approved request is still changed, where no button here does it: its owner asks HR, and HR cancels a submitted
 *  leave in the Desk first. */
function AfterApproval({ doc }: { doc: RequestDetail }) {
  if (doc.leave_submitted && doc.leave_application && doc.status !== 'Cancelled')
    return (
      <div className="flex flex-col items-start gap-2">
        <p className="m-0 text-[13px] text-muted">Đơn nghỉ đã ghi sổ nên chưa huỷ được ở đây. Huỷ đơn nghỉ trong Desk trước, rồi quay lại huỷ đơn này.</p>
        <Button size="touch" asChild>
          <a href={deskForm('leave-application', doc.leave_application)}>Mở đơn nghỉ trong Desk</a>
        </Button>
      </div>
    )
  if (!doc.mine || doc.status !== 'Approved' || doc.can_cancel || doc.is_advance || (doc.end ?? '').slice(0, 10) < todayInVietnam()) return null
  return <p className="m-0 text-[13px] text-muted">Muốn đổi hoặc huỷ đơn đã duyệt? Báo HR để HR huỷ, rồi gửi đơn mới.</p>
}

/** The note and the buttons: decide, withdraw, cancel, or open an advance in the Desk where its deciders read it. */
function Actions({ doc, moved, decide, onDecided, onDone }: ActionProps) {
  const cancel = useMutation<{ doctype: string; name: string }, string>(REQUEST_METHOD.cancel)
  const [rejecting, setRejecting] = useState(false)
  const [note, setNote] = useState('')
  const [noteError, setNoteError] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<'withdraw' | 'cancel' | null>(null)
  const [error, setError] = useState<UiError | null>(null)
  const [ready, setReady] = useState(!moved)
  const busy = decide.busy || cancel.busy
  useLeaveGuard(rejecting && note.trim() !== '')

  useEffect(() => {
    if (ready) return
    const timer = setTimeout(() => setReady(true), SAME_GESTURE_MS)
    return () => clearTimeout(timer)
  }, [ready])

  async function run(action: () => Promise<void>) {
    setError(null)
    try {
      await action()
      setRejecting(false)
      setConfirm(null)
      setNote('')
    } catch (failure) {
      setError(failure as UiError)
    }
  }

  function approve() {
    if (ready) void run(async () => onDecided(await decide.run({ name: doc.name, action: 'approve' })))
  }

  function reject() {
    if (!note.trim()) return setNoteError('Nhập lý do từ chối.')
    setNoteError(null)
    void run(async () => onDecided(await decide.run({ name: doc.name, action: 'reject', note: note.trim() })))
  }

  const hasAction = doc.can_decide || doc.decide_in_desk || doc.can_withdraw || doc.can_cancel
  if (!hasAction) return null
  return (
    <div className="flex flex-col gap-3 border-t border-divider pt-3">
      {rejecting ? <ReasonField label="Lý do từ chối" value={note} onChange={setNote} error={noteError} /> : null}
      {error ? <ErrorNotice error={error} /> : null}
      <div className="flex flex-wrap gap-2">
        {doc.can_decide && !rejecting ? (
          <>
            <Button variant="primary" size="touch" className={WAITING} disabled={busy} aria-disabled={!ready || undefined} onClick={approve}>
              Duyệt đơn
            </Button>
            <Button variant="danger" size="touch" className={WAITING} disabled={busy} aria-disabled={!ready || undefined} onClick={() => ready && setRejecting(true)}>
              Từ chối đơn
            </Button>
            {doc.can_cancel ? (
              <DropdownMenu modal={false}>
                <DropdownMenuTrigger asChild>
                  <Button size="touch" disabled={busy}>
                    Thêm
                    <Chevron d="m3 6 5 5 5-5" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start">
                  <DropdownMenuItem className="text-danger-strong" onSelect={() => setConfirm('cancel')}>
                    Huỷ đơn
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            ) : null}
          </>
        ) : null}
        {rejecting ? (
          <>
            <Button variant="danger" size="touch" disabled={busy} onClick={reject}>
              Xác nhận từ chối
            </Button>
            <Button size="touch" disabled={busy} onClick={() => setRejecting(false)}>
              Thôi
            </Button>
          </>
        ) : null}
        {doc.decide_in_desk ? (
          <Button variant="primary" size="touch" asChild>
            <a href={deskForm('vet-salary-advance', doc.name)}>Mở trong Desk để duyệt</a>
          </Button>
        ) : null}
        {doc.can_withdraw && !rejecting ? (
          <Button variant="danger" size="touch" disabled={busy} onClick={() => setConfirm('withdraw')}>
            Rút đơn
          </Button>
        ) : null}
        {doc.can_cancel && !doc.can_decide ? (
          <Button variant="danger" size="touch" disabled={busy} onClick={() => setConfirm('cancel')}>
            Huỷ đơn
          </Button>
        ) : null}
      </div>
      <Dialog open={confirm !== null} onOpenChange={(open) => (open ? undefined : setConfirm(null))}>
        <DialogContent title={confirm === 'withdraw' ? 'Rút đơn này?' : 'Huỷ đơn này?'}>
          <DialogBody>
            <p className="m-0 text-[13.5px]">{confirm === 'withdraw' ? 'Đơn không còn chờ duyệt nữa.' : 'Đơn chuyển sang Đã huỷ.'}</p>
            {error ? <ErrorNotice error={error} /> : null}
          </DialogBody>
          <DialogFooter>
            <Button size="touch" onClick={() => setConfirm(null)}>
              Thôi
            </Button>
            <Button
              variant="danger"
              size="touch"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  await cancel.run({ doctype: doc.doctype, name: doc.name })
                  onDone(confirm === 'withdraw' ? 'Đã rút đơn.' : 'Đã huỷ đơn.')
                })
              }
            >
              {confirm === 'withdraw' ? 'Rút đơn' : 'Huỷ đơn'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
