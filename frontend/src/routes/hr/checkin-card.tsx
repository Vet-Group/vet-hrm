import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Box, Button, Notice, cn, useMutation, type UiError } from '@vet/ui'
import { LOG_LABEL, VERDICT_LABEL, clockText, dayStanding, dayText, dayTrack, parseStamp, punchBlock, stepsStanding } from '../../lib/checkin'
import { PORTAL_METHOD } from '../../lib/hr-api'
import { isInside, positionPermission, readPlace, type Place } from '../../lib/place'
import type { DayShift, DayStep, NoCreditWindow, PortalHome, PortalPunch, PunchAnswer } from '../../types/hr'
import { DaySteps } from './day-steps'
import { ErrorNotice } from './error-notice'
import { MissedPunches } from './missed-punches'
import { PlacePanel } from './place-panel'
import { ReminderRow } from './reminder-row'

/** A position read this recently is the one a punch sends; an older one is read again first. */
const FRESH_MS = 90_000
/** Outside or unread, the position is read again this often while the page is shown: the button lights up on arrival. */
const RETRY_MS = 60_000
/** When a press began to read the position: a card that finds one was left, hidden or closed before that press punched. */
const OPEN_PRESS = 'vet_hrm.open_press'
const OPEN_PRESS_MS = 600_000 // an older one is no news any more
const openPress = (change?: 'set' | 'clear'): boolean => {
  try {
    if (change === 'set') sessionStorage.setItem(OPEN_PRESS, String(Date.now()))
    if (change === 'clear') sessionStorage.removeItem(OPEN_PRESS)
    return Date.now() - Number(sessionStorage.getItem(OPEN_PRESS) ?? 0) < OPEN_PRESS_MS
  } catch {
    return false // a browser that keeps nothing: only the notice after leaving is lost
  }
}
/** A press whose read took longer than this (the browser's question stood open) sends nothing: the person may have moved on. */
const LATE_MS = 30_000

/** The press read the position again and could not use it. */
const NOT_PUNCHED = 'Vị trí vừa đọc lại chưa dùng được. Khi nút chấm công sáng lên, hãy bấm lại.'

/**
 * The server's clock, ticking from the stamp of the answer; every new answer starts it again, so it never drifts. It is
 * not remounted for that: the card under it keeps the focus and what a screen reader follows.
 * When it reaches `refreshAt` (the way of the punch changes, or the day does) it asks for a new answer, once.
 */
function ServerClock({
  stamp,
  refreshAt,
  onRefresh,
  children,
}: {
  stamp: string
  refreshAt: string | undefined
  onRefresh: () => void
  children: (now: Date) => ReactNode
}) {
  const [ticked, setTicked] = useState({ stamp, elapsed: 0 })
  const asked = useRef(false)
  const refresh = useRef(onRefresh) // the timer must not restart when the parent hands a new function
  useEffect(() => {
    refresh.current = onRefresh
  })
  useEffect(() => {
    const started = performance.now()
    asked.current = false
    const timer = window.setInterval(() => {
      const passed = performance.now() - started
      setTicked({ stamp, elapsed: passed })
      if (refreshAt && !asked.current && parseStamp(stamp).getTime() + passed >= parseStamp(refreshAt).getTime()) {
        asked.current = true
        refresh.current()
      }
    }, 1000)
    return () => window.clearInterval(timer)
  }, [stamp, refreshAt])
  return <>{children(new Date(parseStamp(stamp).getTime() + (ticked.stamp === stamp ? ticked.elapsed : 0)))}</>
}

/**
 * The check-in card: the server's time, one button for the next punch, where the device is against the office, and why
 * the button is disabled whenever it is. The position is read when the page opens or is shown again, and once more if it is
 * stale when the button is pressed. Until it is inside the office it is read again now and then, and as soon as the person
 * allows it. The time of the punch is the server's, and the server checks the office again.
 */
export function CheckinCard({ home, reload }: { home: PortalHome; reload: () => void }) {
  const checkin = home.checkin
  const fence = checkin?.fence
  const [place, setPlace] = useState<Place>({ state: 'reading' })
  const [answer, setAnswer] = useState<PunchAnswer | null>(null)
  const [error, setError] = useState<(UiError & { punch?: true }) | typeof NOT_PUNCHED | null>(() => (openPress() ? NOT_PUNCHED : null))
  const punch = useMutation<{ latitude?: number; longitude?: number }, PunchAnswer>(PORTAL_METHOD.punch)
  const consent = useMutation<{ version: string }, { given: boolean }>(PORTAL_METHOD.consent)
  const reads = useRef(0) // the newest read of the position wins, whichever answers last
  const ready = Boolean(checkin?.active && checkin.open && checkin.consent)
  const network = checkin?.office_network ?? false
  const steps = checkin?.steps ?? []
  /** Today still asks for a punch; once it does not, a further one stays possible and is no longer the call of the card. */
  const waits = steps.some((step) => step.state === 'now' || step.state === 'next')
  const [lat, lng, radius] = [fence?.lat, fence?.lng, fence?.radius_m]

  /** The newest read wins; an older one still counts while the card has no position, and a failed one takes none away. */
  const settle = (id: number, found: Place | undefined) =>
    found && setPlace((had) => (had.state !== 'ready' ? (id === reads.current || found.state === 'ready' ? found : had) : id === reads.current && found.state === 'ready' ? found : had))
  const inside = isInside(place, fence)
  const hearing = (id: number) => (heard: Place) => setPlace((had) => (id === reads.current && had.state === 'reading' ? heard : had))
  const askAgain = useRef(() => {})
  const quietly = useRef(() => {})
  const reading = useRef(new AbortController()) // stops the reads under way: the person left, hid the page or joined the office network
  // Before the paint: a return to the page right after the button lights up must see the new position.
  useLayoutEffect(() => {
    askAgain.current = () => {
      if (!inside) reload()
    }
  })

  useEffect(() => {
    if (!ready || network) return
    reading.current = new AbortController()
    const quietRead = () => {
      if (document.visibilityState === 'hidden') return // `onShow` reads
      const id = ++reads.current
      void readPlace(lat === undefined || lng === undefined || radius === undefined ? undefined : { lat, lng, radius_m: radius }, { signal: reading.current.signal, onProgress: hearing(id) }).then((found) => settle(id, found))
    }
    quietRead()
    quietly.current = quietRead
    // The person allowed the position in the browser's own menu, without leaving the page.
    let permission: PermissionStatus | undefined
    let left = false
    const onPermission = () => {
      if (permission?.state !== 'granted') return
      setPlace((had) => (had.state === 'ready' ? had : { state: 'reading' }))
      quietRead()
    }
    void positionPermission().then((found) => {
      if (left) return
      permission = found
      permission?.addEventListener('change', onPermission)
    })
    // Coming back to the page: the person may have arrived, or joined the office network, since.
    const onShow = () => {
      if (document.visibilityState === 'hidden') {
        reading.current.abort()
        reading.current = new AbortController()
        return
      }
      setPlace((had) => (had.state === 'ready' ? had : { state: 'reading' }))
      askAgain.current()
      quietRead()
    }
    document.addEventListener('visibilitychange', onShow)
    return () => {
      left = true
      reading.current.abort()
      permission?.removeEventListener('change', onPermission)
      document.removeEventListener('visibilitychange', onShow)
    }
  }, [ready, network, lat, lng, radius])

  const waiting = ready && !network && !inside && (place.state === 'ready' || place.state === 'failed')
  useEffect(() => {
    if (!waiting) return
    const timer = window.setInterval(() => quietly.current(), RETRY_MS)
    return () => window.clearInterval(timer)
  }, [waiting])

  const read = async () => {
    const id = ++reads.current
    setPlace({ state: 'reading' })
    const found = await readPlace(fence, { signal: reading.current.signal, onProgress: hearing(id) })
    settle(id, found)
    return found
  }

  /** The button also asks the server: the person may have joined the office network without leaving the page. */
  const readAgain = () => {
    setError(null)
    reload()
    reading.current.abort() // one read at a time, however often it is pressed
    reading.current = new AbortController()
    return read()
  }

  async function agree(version: string) {
    setError(null)
    try {
      await consent.run({ version })
      reload()
    } catch (failure) {
      setError(failure as UiError)
    }
  }

  /** The latest press wins: the button may light up again while an earlier press still reads the position. */
  const presses = useRef(0)
  useEffect(() => {
    const seen = () => {
      if (document.visibilityState !== 'hidden') openPress('clear')
    }
    seen()
    document.addEventListener('visibilitychange', seen)
    return () => {
      document.removeEventListener('visibilitychange', seen)
      presses.current += 1 // left: nobody can be told here, so the open press stays for the next card
    }
  }, [])
  async function press(now: Date, at: number) {
    if (!checkin || punchBlock({ employee: home.employee, checkin, now, busy: punch.busy }) !== null || !(network || inside)) return
    const id = ++presses.current
    openPress('clear') // an earlier press ends here, whatever became of it
    setError(null)
    setAnswer(null)
    try {
      let position = {}
      if (!network) {
        let spot: Place | undefined = place
        if (spot.state !== 'ready' || at - spot.read_at > FRESH_MS) {
          openPress('set')
          spot = await read()
          if (id !== presses.current) return
          if (document.visibilityState !== 'hidden') openPress('clear') // hidden: nobody sees the notice below yet
        }
        // Without an answer the page was hidden or left meanwhile: that press is told too, or it would pass for a punch.
        if (spot?.state !== 'ready' || !isInside(spot, fence) || spot.read_at - at > LATE_MS) {
          setError(NOT_PUNCHED)
          return
        }
        position = { latitude: spot.lat, longitude: spot.lng }
      }
      setAnswer(await punch.run(position))
      navigator.vibrate?.(30) // a phone in the hand: felt before it is read
      reload()
    } catch (failure) {
      const refused = failure as UiError
      setError({ ...refused, punch: true })
      // The server refused: show the punches it has, and whether the device left the office network. When it is down or
      // out of reach the reload would fail too and replace the card.
      const down = refused.kind === 'offline' || refused.status >= 500
      if (!down && refused.kind !== 'session') reload()
    }
  }

  return (
    <ServerClock stamp={home.now} refreshAt={checkin?.refresh_at} onRefresh={reload}>
      {(now) => {
        const block = punchBlock({ employee: home.employee, checkin, now, busy: punch.busy })
        const away = !(network || inside)
        return (
          <section aria-label="Chấm công" className="flex min-w-0 flex-col gap-3 rounded-card border border-line bg-surface px-4 py-4">
            <div className="flex flex-col items-center gap-0.5">
              <span className="text-[13px] text-muted">{dayText(now)}</span>
              <span role="timer" aria-label="Giờ máy chủ" className="text-[48px] font-semibold leading-none tabular-nums">
                {clockText(now)}
              </span>
            </div>
            {steps.length ? (
              <div className="flex flex-col gap-3">
                <p className="m-0 text-balance text-center text-sm">{stepsStanding(steps, now)}</p>
                <DaySteps steps={steps} />
              </div>
            ) : checkin?.shift ? (
              <DayLine now={now} shift={checkin.shift} punches={checkin.punches} />
            ) : null}
            {checkin && !checkin.consent && checkin.notice ? (
              <Box tone="info">
                <p className="m-0 mb-2">{checkin.notice.text}</p>
                <Button variant="primary" size="touch" disabled={consent.busy} onClick={() => void agree(checkin.notice?.version ?? '')}>
                  {consent.busy ? 'Đang ghi…' : 'Tôi đã đọc và đồng ý'}
                </Button>
              </Box>
            ) : null}
            {checkin?.no_credit ? <NoCreditNotice limits={checkin.no_credit} /> : <MissedPunches today day={home.now.slice(0, 10)} slots={lacking(steps)} />}
            <Button
              variant={steps.length && !waits ? 'secondary' : 'primary'}
              className="h-16 w-full text-[16px] transition-[color,background-color,border-color,scale] duration-150 active:scale-[0.98] active:border-accent-hover active:bg-accent-hover motion-reduce:active:scale-100"
              loading={punch.busy}
              disabled={block !== null || away}
              aria-describedby={block || away ? 'punch-reason' : undefined}
              onClick={(event) => void press(now, event.timeStamp)}
            >
              {checkin?.way === 'OUT' ? 'Chấm công ra' : 'Chấm công vào'}
            </Button>
            {block ? (
              <p id="punch-reason" className="m-0 text-center text-[13px] text-fg-2">
                {block}
              </p>
            ) : null}
            {error === NOT_PUNCHED ? (
              <Notice tone="danger" title="Chưa chấm công">{NOT_PUNCHED}</Notice>
            ) : error?.punch && error.kind !== 'session' ? (
              <PunchFailure error={error} />
            ) : error ? (
              <ErrorNotice error={error} />
            ) : null}
            {answer ? <Feedback answer={answer} /> : null}
            {ready ? (
              <PlacePanel
                place={place}
                fence={fence}
                network={network}
                day={home.now.slice(0, 10)}
                reasonId={away && !block ? 'punch-reason' : undefined}
                onRead={() => void readAgain()}
              />
            ) : null}
            {ready && checkin?.reminders ? <ReminderRow quiet={checkin.reminders.quiet} waiting={waits} reload={reload} /> : null}
          </section>
        )
      }}
    </ServerClock>
  )
}

/** The punches of the day that are not there and can not be made any more. */
const lacking = (steps: DayStep[]) => steps.filter((step) => step.state === 'missed' || step.state === 'lost').map((step) => step.slot)

/** Not the shared notice: that one says nothing was saved, and an earlier press or one whose answer was lost may be. */
function PunchFailure({ error }: { error: UiError }) {
  return (
    <Notice tone="danger" title={error.title}>
      {error.detail}
      <span className="mt-1 block" data-http-status={error.status || undefined}>
        Xem mục Lượt chấm hôm nay, tải lại trang nếu cần. Chưa có lượt vừa bấm thì hãy bấm lại.
      </span>
    </Notice>
  )
}

/** Said before the punch, whenever the server's time is past the last arrival of a session and before its check-out window. */
function NoCreditNotice({ limits }: { limits: NoCreditWindow }) {
  return (
    <Notice tone="warn" title={`Buổi ${limits.session.toLowerCase()} này không còn được tính công`}>
      Đã quá {limits.last_in}, hạn chấm công vào của buổi. Lần chấm công lúc này vẫn được ghi lại nhưng buổi này không có công, kể cả khi đã có đơn đi
      trễ. Từ {limits.out_from} lần chấm được tính là chấm công ra. Nếu bạn đã làm việc, hãy nộp đơn Giải trình công.
    </Notice>
  )
}

/** The day as a line: the hours of work, how much of them has passed, and a mark for each punch. The words above it say
 *  how the day stands, and the list of today's punches has their times, so the line itself is decoration. */
function DayLine({ now, shift, punches }: { now: Date; shift: DayShift; punches: PortalPunch[] }) {
  const track = dayTrack(now, shift, punches)
  return (
    <div className="flex flex-col gap-2">
      <p className="m-0 text-center text-[13.5px]">{dayStanding(now, shift)}</p>
      <div aria-hidden className="relative h-3">
        {track.sessions.map((session) => (
          <span key={session.from} className="absolute top-1 h-1 overflow-hidden rounded-pill bg-line" style={{ left: `${session.from}%`, width: `${session.width}%` }}>
            <span className="block h-full origin-left bg-series-1" style={{ transform: `scaleX(${session.passed})` }} />
          </span>
        ))}
        {track.punches.map((punch, index) => (
          <span
            key={index}
            className={cn('absolute top-0 size-3 -translate-x-1/2 rounded-pill border-2 border-ink', punch.way === 'IN' ? 'bg-ink' : 'bg-surface')}
            style={{ left: `${punch.at}%` }}
          />
        ))}
      </div>
    </div>
  )
}

function Feedback({ answer }: { answer: PunchAnswer }) {
  const verdict = answer.verdict ? VERDICT_LABEL[answer.verdict] : null
  const tone = !answer.location_ok || answer.verdict === 'late' || answer.verdict === 'early' || answer.verdict === 'no_credit' || answer.verdict === 'wrong_location' ? 'warn' : 'success'
  const parts = [answer.session ? `Buổi ${answer.session.toLowerCase()}` : null, verdict, answer.office_network ? 'Qua mạng văn phòng' : answer.location_ok ? `Vị trí hợp lệ` : 'Vị trí không hợp lệ']
  const title = `Đã chấm công ${LOG_LABEL[answer.log_type].toLowerCase()} lúc ${clockText(parseStamp(answer.time))}`
  const detail = parts.filter(Boolean).join(' · ')
  if (tone === 'warn')
    return (
      <Notice tone="warn" className="animate-fade-in" title={title}>
        {detail}
      </Notice>
    )
  return (
    <div role="status" className="flex animate-fade-in items-center gap-3 rounded-control bg-success-bg px-3 py-3 text-[13px] motion-reduce:animate-none">
      <DrawnCheck />
      <div className="min-w-0 flex-1">
        <p className="m-0 text-[14px] font-semibold text-success">{title}</p>
        <p className="m-0 tabular-nums text-fg-2">{detail}</p>
      </div>
    </div>
  )
}

const DRAW = 'block transition-transform delay-75 duration-250 ease-out motion-reduce:transition-none'

/** A check mark that appears from its left end to its right: a window slides over it while the mark stays where it is. */
function DrawnCheck() {
  return (
    <span aria-hidden className="flex size-10 shrink-0 items-center justify-center rounded-pill bg-surface text-success">
      <span className={cn(DRAW, 'overflow-hidden starting:-translate-x-full')}>
        <svg viewBox="0 0 24 24" className={cn(DRAW, 'size-6 starting:translate-x-full')}>
          <path d="m5 12.5 4.5 4.5L19 7.5" fill="none" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </span>
    </span>
  )
}
