import { useState } from 'react'
import { Link, useLocation, useParams } from 'react-router-dom'
import {
  Button,
  ChangeBlock,
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  ErrorNotice,
  FieldRow,
  Notice,
  PageHeader,
  QueryState,
  ReasonField,
  formatNumber,
  formatServerDayTime,
  useMutation,
  type ChangeField,
  type UiError,
} from '@vet/ui'
import { HR_PATH, PRIVATE_LABEL, REQUEST_METHOD, deskForm, itemsText, spanText, stepLabel, useRequestDetail } from '../../lib/hr-api'
import type { RequestDetail, RequestEvent } from '../../types/hr'
import { Panel, RequestStatus } from './table'

const ACTION_LABEL: Record<RequestEvent['action'], string> = {
  created: 'Tạo đơn',
  sent: 'Gửi duyệt',
  approved: 'Duyệt',
  rejected: 'Từ chối',
  cancelled: 'Huỷ',
}

const HEADING = 'm-0 px-4 pt-3 text-[12px] font-semibold uppercase tracking-[0.06em] text-muted'

const STEP_STATE = { done: 'Đã duyệt', current: 'Đang chờ', next: 'Chưa tới' } as const

/**
 * One request: what it asks, where it waits, what happened. Its requester withdraws it while it is open; the decider
 * of the step it waits on approves or rejects it (the decision box, reached from My Work and the bell); HR cancels it.
 * The server answers what the reader may do (`can_*`) and checks again on every action.
 */
export function HrRequestDetail() {
  const { name = '' } = useParams()
  // A new request starts with nothing done and no reason typed.
  return <RequestPage key={name} name={name} />
}

/** Where a decider goes after a decision: their own work, as the request may no longer be theirs to read. */
const AFTER_DECISION = '/my-work'

function RequestPage({ name }: { name: string }) {
  const query = useRequestDetail(name)
  const [done, setDone] = useState<string | null>(null)
  const [decided, setDecided] = useState<string | null>(null)
  // The query string of "Đơn từ" when the request was opened from that list.
  const list = (useLocation().state as { list?: string } | null)?.list
  if (decided) {
    // No reload: a decider reads a request only while it waits on them, so the server refuses it now.
    return (
      <div className="flex min-w-0 max-w-[720px] flex-col gap-4">
        <PageHeader title={name} />
        <Notice tone="success" title={decided} />
        <div className="flex flex-wrap gap-2">
          {list === undefined ? null : (
            <Button variant="primary" size="touch" asChild>
              <Link to={`${HR_PATH.requests}${list}`}>Về danh sách đơn</Link>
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
    <div className="flex min-w-0 max-w-[720px] flex-col gap-4">
      <QueryState query={query}>
        {(doc) => (
          <>
            <PageHeader title={doc.label ?? PRIVATE_LABEL} subtitle={`${doc.name} · ${doc.employee_name}`} />
            {done ? <Notice tone="success" title={done} /> : null}
            <DecisionBox
              doc={doc}
              onDone={(message, isDecision) => {
                if (isDecision) return setDecided(message)
                setDone(message)
                query.reload()
              }}
            />
            <Steps doc={doc} />
            <History events={doc.history} shownNote={doc.status === 'Rejected' ? doc.decision_note : null} />
          </>
        )}
      </QueryState>
    </div>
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
  if (doc.uses_annual_leave) fields.push({ field: 'annual', label: 'Phép năm', value: 'Dùng phép năm', state: 'unknown-before' })
  return fields
}

/** Whether the history names who decided last and when. A request carried from Lark may not. */
const decisionInHistory = (doc: RequestDetail): boolean =>
  doc.history.some((event) => (event.action === 'approved' || event.action === 'rejected') && event.by === doc.decided_by && Boolean(event.at))

function DecisionBox({ doc, onDone }: { doc: RequestDetail; onDone: (message: string, isDecision: boolean) => void }) {
  return (
    <Panel label={`Đơn ${doc.name}`}>
      <div className="flex flex-col gap-3 p-3">
        <div>
          {/* The steps below name the step it waits on; a request without them says it here. */}
          <RequestStatus status={doc.status} {...(doc.steps?.some((step) => step.state === 'current') ? {} : { waitingOn: doc.waiting_on, approver: doc.approver_name })} />
        </div>
        {doc.workday_tonight ? <Notice tone="info" title="Công sẽ cập nhật sau lượt tính đêm nay" /> : null}
        <ChangeBlock title="Đơn" fields={asked(doc)} />
        {doc.over_balance ? (
          doc.over_balance.balance === null ? (
            <Notice tone="warn" title={`Đơn xin ${formatNumber(doc.over_balance.asked)} ngày phép năm, nhưng ERP chưa mở phép năm của người này`}>
              Chưa đối chiếu được số phép còn lại. Báo HR mở phép năm; bạn vẫn duyệt được.
            </Notice>
          ) : (
            <Notice tone="warn" title={`Vượt phép: còn ${formatNumber(doc.over_balance.balance)}, xin ${formatNumber(doc.over_balance.asked)}`}>
              Đơn dùng nhiều ngày phép năm hơn số còn lại. Bạn vẫn duyệt được.
            </Notice>
          )
        ) : null}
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
        <Actions doc={doc} onDone={onDone} />
      </div>
    </Panel>
  )
}

/** The note and the buttons: decide, withdraw, cancel, or open an advance in the Desk where its deciders read it. */
function Actions({ doc, onDone }: { doc: RequestDetail; onDone: (message: string, isDecision: boolean) => void }) {
  const decide = useMutation<{ name: string; action: string; note?: string }, { status: string; message: string }>(REQUEST_METHOD.decide)
  const cancel = useMutation<{ doctype: string; name: string }, string>(REQUEST_METHOD.cancel)
  const [rejecting, setRejecting] = useState(false)
  const [note, setNote] = useState('')
  const [noteError, setNoteError] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<'withdraw' | 'cancel' | null>(null)
  const [error, setError] = useState<UiError | null>(null)
  const busy = decide.busy || cancel.busy

  async function run(action: () => Promise<string>, isDecision = false) {
    setError(null)
    try {
      onDone(await action(), isDecision)
      setRejecting(false)
      setConfirm(null)
      setNote('')
    } catch (failure) {
      setError(failure as UiError)
    }
  }

  function reject() {
    if (!note.trim()) return setNoteError('Nhập lý do từ chối.')
    setNoteError(null)
    void run(async () => (await decide.run({ name: doc.name, action: 'reject', note: note.trim() })).message, true)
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
            <Button variant="primary" size="touch" disabled={busy} onClick={() => void run(async () => (await decide.run({ name: doc.name, action: 'approve' })).message, true)}>
              Duyệt đơn
            </Button>
            <Button variant="danger" size="touch" disabled={busy} onClick={() => setRejecting(true)}>
              Từ chối đơn
            </Button>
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
        {doc.can_cancel && !rejecting ? (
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
                  return confirm === 'withdraw' ? 'Đã rút đơn.' : 'Đã huỷ đơn.'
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

function Steps({ doc }: { doc: RequestDetail }) {
  if (!doc.steps?.length) return null
  return (
    <Panel label="Các bước duyệt">
      <h2 className={HEADING}>Các bước duyệt</h2>
      <ol className="m-0 flex list-none flex-col gap-1 p-2">
        {doc.steps.map(({ step, state }, index) => (
          <li key={step}>
            <FieldRow label={`Bước ${index + 1}`}>
              {stepLabel(step)}
              {state === 'current' && doc.approver_name ? ` (${doc.approver_name})` : ''}
              <span className="text-muted"> · {doc.status === 'Pending' || state === 'done' ? STEP_STATE[state] : '—'}</span>
            </FieldRow>
          </li>
        ))}
      </ol>
    </Panel>
  )
}

/** `shownNote` is the reject reason the decision box above already shows: its event does not repeat it. */
function History({ events, shownNote }: { events: RequestEvent[]; shownNote: string | null }) {
  return (
    <Panel label="Lịch sử">
      <h2 className={HEADING}>Lịch sử</h2>
      <ol className="m-0 flex list-none flex-col p-0">
        {events.map((event, index) => (
          <li key={index} className="flex flex-wrap gap-x-2 px-4 py-2 text-[13.5px]">
            <span className="font-medium">
              {ACTION_LABEL[event.action]}
              {event.step ? ` · ${stepLabel(event.step)}` : ''}
            </span>
            {event.by ? <span>{event.by}</span> : null}
            {event.at ? <span className="text-muted">{formatServerDayTime(event.at)}</span> : null}
            {event.note && !(event.action === 'rejected' && event.note === shownNote) ? <span className="basis-full text-fg-2 [overflow-wrap:anywhere]">{event.note}</span> : null}
          </li>
        ))}
      </ol>
    </Panel>
  )
}
