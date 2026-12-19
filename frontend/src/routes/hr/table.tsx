import type { ReactNode } from 'react'
import { Badge, type Tone } from '@vet/ui'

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
