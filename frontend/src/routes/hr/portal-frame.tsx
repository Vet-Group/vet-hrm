import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react'
import { Link, Outlet, useLocation, useNavigationType } from 'react-router-dom'
import { cn } from '@vet/ui'
import { HR_PATH } from '../../lib/hr-api'

const TABS = [
  { label: 'Chấm công', to: HR_PATH.myHome },
  { label: 'Công của tôi', to: HR_PATH.myDays },
  { label: 'Đơn từ của tôi', to: HR_PATH.myRequests },
  { label: 'Phép năm', to: HR_PATH.myLeave },
  { label: 'Thu nhập', to: HR_PATH.myIncome },
] as const

/** The pages a direct manager opens from the cards of the first tab, which stays lit on them. */
const FROM_HOME: readonly string[] = [HR_PATH.toDecide, HR_PATH.myTeam]
const isCurrent = (to: string, pathname: string) => pathname === to || pathname.startsWith(`${to}/`) || (to === HR_PATH.myHome && FROM_HOME.includes(pathname))

const TAB =
  'inline-flex min-h-11 shrink-0 items-center border-b-2 border-transparent px-3 text-[13.5px] text-fg-2 no-underline hover:text-fg aria-[current=page]:border-fg aria-[current=page]:font-medium aria-[current=page]:text-fg'

const FADE = 28 // px of the strip that fades out where more tabs wait beyond the edge

/** A mask that fades the edge(s) of the strip that has more tabs beyond it. */
function fadeStyle(start: boolean, end: boolean): CSSProperties | undefined {
  if (!start && !end) return undefined
  const mask = `linear-gradient(to right, ${start ? `transparent 0, currentColor ${FADE}px` : 'currentColor 0'}, ${end ? `currentColor calc(100% - ${FADE}px), transparent 100%` : 'currentColor 100%'})`
  return { maskImage: mask, WebkitMaskImage: mask }
}

/**
 * The frame of the employee portal: the tabs of `/hr/my/*` over the screen of the route. Every screen inside is the
 * session user's own (the server reads the Employee of the account), so there is no one to pick. The strip shows on
 * a phone only, where the shell has no sidebar listing the same screens; it scrolls there: the active tab is brought
 * into view and an edge fades where more tabs wait. On the screen of a tab the phone hides the title from view, which the
 * active tab says just above it.
 */
export function PortalFrame() {
  const strip = useRef<HTMLElement>(null)
  const [fade, setFade] = useState({ start: false, end: false })
  const { pathname } = useLocation()
  const arrived = useNavigationType()

  useEffect(() => {
    const element = strip.current
    if (!element) return
    const measure = () =>
      setFade({ start: element.scrollLeft > 1, end: element.scrollLeft + element.clientWidth < element.scrollWidth - 1 })
    // The strip alone: scrollIntoView would also move the page, up to a strip that is above the view.
    const show = () => {
      const active = element.querySelector('[aria-current="page"]')?.getBoundingClientRect()
      const box = element.getBoundingClientRect()
      if (active) element.scrollLeft += active.left + active.width / 2 - (box.left + box.width / 2)
      measure()
      return element.scrollLeft
    }
    const shown = show()
    // The tabs get wider when their font comes after them, which would cut the active one at the edge. Not once the person
    // has moved the strip, nor for the fonts a screen asks for later.
    const again = () => {
      if (element.scrollLeft === shown) show()
    }
    const { fonts } = document as Partial<Document> // jsdom has none
    fonts?.addEventListener('loadingdone', again, { once: true })
    element.addEventListener('scroll', measure, { passive: true })
    window.addEventListener('resize', measure)
    return () => {
      fonts?.removeEventListener('loadingdone', again)
      element.removeEventListener('scroll', measure)
      window.removeEventListener('resize', measure)
    }
  }, [pathname])

  // On a phone, a screen opened by a link starts at its top, with the tabs in view; Back keeps the place the browser gives it.
  // In a layout effect, so a screen that goes to a place of its own (one day of the month) has the last word.
  const seen = useRef(pathname)
  useLayoutEffect(() => {
    if (seen.current === pathname) return // a filter in the address, not another screen
    seen.current = pathname
    if (arrived !== 'POP' && strip.current?.clientWidth) window.scrollTo(0, 0)
  }, [pathname, arrived])

  return (
    <div className={cn('flex min-w-0 flex-col gap-4', TABS.some((tab) => tab.to === pathname) && 'mobile:[&_h1]:sr-only')}>
      <nav
        ref={strip}
        aria-label="Cổng nhân viên"
        data-fade-start={fade.start}
        data-fade-end={fade.end}
        style={fadeStyle(fade.start, fade.end)}
        className="hidden gap-1 overflow-x-auto border-b border-divider mobile:flex"
      >
        {TABS.map((tab) => (
          <Link key={tab.to} to={tab.to} aria-current={isCurrent(tab.to, pathname) ? 'page' : undefined} className={TAB}>
            {tab.label}
          </Link>
        ))}
      </nav>
      <Outlet />
    </div>
  )
}
