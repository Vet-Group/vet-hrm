import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { Button, cn } from '@vet/ui'

/**
 * The filters of a list on one line. On a phone only `search` stays in view and the others fold behind a button that says
 * how many are on, so the first rows show on the first screen. One tree for both widths: a turned phone keeps what is typed.
 */
export function ListFilters({ search, active, children }: { search: ReactNode; active: number; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  const block = useId()
  return (
    <div className="flex flex-wrap items-end gap-3">
      <div className="contents mobile:flex mobile:w-full mobile:items-end mobile:gap-2">
        {search}
        <Button size="touch" className={cn('hidden shrink-0 mobile:inline-flex', active > 0 && 'border-fg')} aria-expanded={open} aria-controls={block} onClick={() => setOpen(!open)}>
          {active ? `Bộ lọc (${active})` : 'Bộ lọc'}
        </Button>
      </div>
      <div id={block} className={cn('contents', open ? 'mobile:flex mobile:w-full mobile:flex-col mobile:gap-3 mobile:rounded-card mobile:border mobile:border-line mobile:bg-surface mobile:p-3' : 'mobile:hidden')}>
        {children}
      </div>
    </div>
  )
}

/** The width of the search box and of the other filters in `ListFilters`. */
export const SEARCH_WIDTH = 'w-[220px] mobile:w-auto mobile:min-w-0 mobile:flex-1'
export const FILTER_WIDTH = 'w-[220px] mobile:w-full'

/** A row of chips; on a phone one line that scrolls to the chip in force, again when that one or its place changes (the counts come later). */
export function ChipRow({ label, children }: { label: string; children: ReactNode }) {
  const row = useRef<HTMLElement>(null)
  const place = useRef<number | null>(null)
  useEffect(() => {
    const [nav, chip] = [row.current, row.current?.querySelector<HTMLElement>('[aria-current="page"], [aria-pressed="true"]')]
    if (!nav || !chip || chip.offsetLeft === place.current) return
    place.current = chip.offsetLeft
    // Only sideways: `scrollIntoView` could move the page too.
    nav.scrollLeft = chip.offsetLeft - nav.offsetLeft - 16
  })
  return (
    <nav ref={row} aria-label={label} className="flex flex-wrap gap-2 mobile:-mx-4 mobile:-my-1 mobile:flex-nowrap mobile:overflow-x-auto mobile:px-4 mobile:py-1 mobile:[scrollbar-width:none] mobile:[&>*]:shrink-0 mobile:[&>*]:whitespace-nowrap">
      {children}
    </nav>
  )
}
