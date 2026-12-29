import type { ReactNode } from 'react'
import { PageHeader } from '@vet/ui'

/**
 * The top of a portal screen: its title, then the filter and the button side by side. On a phone the active tab says the
 * title just above, so only the filter and the button take room, in one row; one of them alone takes all of it.
 */
export function PortalHead({ title, filter, action }: { title: string; filter?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3">
      <div className="min-w-0 mobile:sr-only [&>div]:mb-0">
        <PageHeader title={title} />
      </div>
      {filter || action ? (
        <div className="flex min-w-0 items-end gap-2 mobile:w-full mobile:[&>:only-child]:flex-1">
          {filter}
          {action}
        </div>
      ) : null}
    </div>
  )
}
