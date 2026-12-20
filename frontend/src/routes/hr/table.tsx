import type { ReactNode } from 'react'
import { Badge, type Tone } from '@vet/ui'
import { REQUEST_STATUS_LABEL, statusLabel, waitingLabel } from '../../lib/hr-api'

/** The look of the lists of the space: the tables of the accounting screens of the shell. */
export const TH = 'px-4 py-2 text-left text-[12.5px] font-medium text-muted'
export const TD = 'px-4 py-2.5 align-top'
export const TABLE = 'w-full border-collapse text-[13.5px]'

export const Empty = ({ children }: { children: string }) => <p className="m-0 px-4 py-4 text-[13.5px] text-muted">{children}</p>

/** A block of a page: a thin line on the surface, as the shell's card. */
export const Panel = ({ label, children }: { label: string; children: ReactNode }) => (
  <section aria-label={label} className="min-w-0 overflow-x-auto rounded-card border border-line bg-surface">
    {children}
  </section>
)

export const StatusBadge = ({ label, tone }: { label: string; tone: Tone }) => <Badge tone={tone}>{label}</Badge>

export const REQUEST_TONE = { Draft: 'neutral', Pending: 'warn', Approved: 'success', Rejected: 'danger', Cancelled: 'neutral' } as const

/** The status of a request in words: where a pending one waits ("Chờ HR"), else "Đã duyệt", "Từ chối"... */
export function RequestStatus({ status, waitingOn, approver }: { status: string; waitingOn?: string | null; approver?: string | null }) {
  const label = status === 'Pending' ? waitingLabel(waitingOn, approver) : statusLabel(REQUEST_STATUS_LABEL, status)
  return <StatusBadge label={label} tone={REQUEST_TONE[status as keyof typeof REQUEST_TONE] ?? 'neutral'} />
}
