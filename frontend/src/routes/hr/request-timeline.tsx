import { cn, formatServerDayTime } from '@vet/ui'
import { stepLabel } from '../../lib/hr-api'
import type { RequestDetail, RequestEvent } from '../../types/hr'
import { Panel } from './table'

const ACTION_LABEL: Record<RequestEvent['action'], string> = {
  created: 'Tạo đơn',
  sent: 'Gửi duyệt',
  approved: 'Duyệt',
  rejected: 'Từ chối',
  cancelled: 'Huỷ',
}

const DOT = {
  neutral: 'bg-line-strong',
  approved: 'bg-success-dot',
  rejected: 'bg-critical-dot',
  current: 'size-3.5 border-[3px] border-warn-dot bg-surface',
  next: 'border border-line-control bg-surface',
} as const

interface Line {
  dot: keyof typeof DOT
  title: string
  /** After the title: who, or what a step still waits for. */
  detail?: string | null
  at?: string | null
  note?: string | null
}

/** Filing and sending are one act when the same person did both in the same minute, as the form always does. */
function foldSent(events: RequestEvent[]): (Omit<RequestEvent, 'action'> & { title: string; action: RequestEvent['action'] })[] {
  const [created, sent, ...rest] = events
  const titled = (event: RequestEvent) => ({ ...event, title: `${ACTION_LABEL[event.action]}${event.step ? ` · ${stepLabel(event.step)}` : ''}` })
  const one = created?.action === 'created' && sent?.action === 'sent' && created.at && created.by === sent.by && created.at.slice(0, 16) === sent.at?.slice(0, 16)
  return one ? [{ ...created, title: 'Gửi đơn' }, ...rest.map(titled)] : events.map(titled)
}

/** What happened, then the step it waits on, then the steps to come. */
function linesOf(doc: RequestDetail): Line[] {
  // The reject reason the decision box already shows is not repeated.
  const shownNote = doc.status === 'Rejected' ? doc.decision_note : null
  const lines: Line[] = foldSent(doc.history).map((event) => ({
    dot: event.action === 'approved' || event.action === 'rejected' ? event.action : 'neutral',
    title: event.title,
    detail: event.by,
    at: event.at,
    note: event.action === 'rejected' && event.note === shownNote ? null : (event.note ?? null),
  }))
  const named = new Set(doc.history.map((event) => event.step).filter(Boolean))
  const open = doc.status === 'Pending' || doc.status === 'Draft'
  for (const { step, state } of doc.steps ?? []) {
    if (state === 'current')
      lines.push({
        dot: 'current',
        title: `Đang chờ ${stepLabel(step)}`,
        detail: doc.approver_name ?? null,
        // Only HR may cancel another's request, and only HR can give it to another manager. Not for who decides it.
        note: doc.approver_name && doc.can_cancel && !doc.can_decide ? 'Người duyệt vắng? Đổi "Người phê duyệt nghỉ phép" trên hồ sơ nhân viên, đơn sẽ chuyển theo.' : null,
      })
    // A request carried over from Lark may have a step decided that its history does not name.
    else if (named.has(step)) continue
    else if (state === 'done') lines.push({ dot: 'approved', title: `Duyệt · ${stepLabel(step)}` })
    else lines.push({ dot: 'next', title: stepLabel(step), detail: open ? 'Chưa tới' : named.size ? 'Không tới bước này' : null })
  }
  return lines
}

export function RequestTimeline({ doc }: { doc: RequestDetail }) {
  const lines = linesOf(doc)
  return (
    <Panel label="Tiến trình">
      <h2 className="m-0 px-4 pt-3 text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">Tiến trình</h2>
      <ol className="m-0 flex list-none flex-col px-4 pb-3 pt-2">
        {lines.map(({ dot, title, detail, at, note }, index) => (
          <li key={index} aria-current={dot === 'current' ? 'step' : undefined} className="relative grid grid-cols-[16px_minmax(0,1fr)] gap-x-2.5 pb-3 text-[13.5px] last:pb-0">
            {index === lines.length - 1 ? null : <span aria-hidden className="absolute -bottom-1 left-[7.5px] top-2.5 w-px bg-line" />}
            <span aria-hidden className="relative grid h-5 place-items-center">
              <span className={cn('size-2.5 rounded-full', DOT[dot])} />
            </span>
            <span className={cn('flex min-w-0 flex-wrap gap-x-2', dot === 'next' && 'text-muted')}>
              <span className={dot === 'next' ? undefined : dot === 'current' ? 'font-semibold' : 'font-medium'}>{title}</span>
              {detail ? <span>{detail}</span> : null}
              {at ? <span className="text-muted">{formatServerDayTime(at)}</span> : null}
              {note ? <span className="basis-full whitespace-pre-line text-fg-2 [overflow-wrap:anywhere]">{note}</span> : null}
            </span>
          </li>
        ))}
      </ol>
    </Panel>
  )
}
