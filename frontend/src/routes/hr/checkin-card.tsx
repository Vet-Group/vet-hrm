import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Box, Button, ErrorNotice, Notice, useMutation, type UiError } from '@vet/ui'
import { clockText, dayText, parseStamp, punchBlock, readPlace, type Place } from '../../lib/checkin'
import { PORTAL_METHOD } from '../../lib/hr-api'
import type { NoCreditWindow, PortalCheckin, PortalHome, PunchAnswer } from '../../types/hr'

/** A position read this recently is the one a punch sends; an older one is read again first. */
const FRESH_MS = 90_000

/** The press read the position again and could not use it. */
const NOT_PUNCHED = 'Vị trí vừa đọc lại chưa dùng được. Khi nút chấm công sáng lên, hãy bấm lại.'

const VERDICT_LABEL: Record<NonNullable<PunchAnswer['verdict']>, string> = {
  on_time: 'Đúng giờ',
  late: 'Đi trễ',
  early: 'Về sớm',
  no_credit: 'Lần chấm này không tính công',
  wrong_location: 'Sai vị trí',
}

const LOG_LABEL = { IN: 'Vào', OUT: 'Ra' } as const

/**
 * The server's clock, ticking from the stamp of the answer; it is remounted on every new answer, so it never drifts.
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
  const [elapsed, setElapsed] = useState(0)
  const asked = useRef(false)
  const refresh = useRef(onRefresh) // the timer must not restart when the parent hands a new function
  useEffect(() => {
    refresh.current = onRefresh
  })
  useEffect(() => {
    const started = performance.now()
    const timer = window.setInterval(() => {
      const passed = performance.now() - started
      setElapsed(passed)
      if (refreshAt && !asked.current && parseStamp(stamp).getTime() + passed >= parseStamp(refreshAt).getTime()) {
        asked.current = true
        refresh.current()
      }
    }, 1000)
    return () => window.clearInterval(timer)
  }, [stamp, refreshAt])
  return <>{children(new Date(parseStamp(stamp).getTime() + elapsed))}</>
}

/**
 * The check-in card: the server's time, one button for the next punch, where the device is against the office, and why
 * the button is disabled whenever it is. The position is read when the page opens or is shown again, and once more if it is
 * stale when the button is pressed; the time of the punch is the server's, and the server checks the office again.
 */
export function CheckinCard({ home, reload }: { home: PortalHome; reload: () => void }) {
  const checkin = home.checkin
  const fence = checkin?.fence
  const [place, setPlace] = useState<Place>({ state: 'reading' })
  const [answer, setAnswer] = useState<PunchAnswer | null>(null)
  const [error, setError] = useState<(UiError & { punch?: true }) | typeof NOT_PUNCHED | null>(null)
  const punch = useMutation<{ latitude?: number; longitude?: number }, PunchAnswer>(PORTAL_METHOD.punch)
  const consent = useMutation<{ version: string }, { given: boolean }>(PORTAL_METHOD.consent)
  const reads = useRef(0) // the newest read of the position wins, whichever answers last
  const ready = Boolean(checkin?.active && checkin.open && checkin.consent)
  const network = checkin?.office_network ?? false
  const [lat, lng, radius] = [fence?.lat, fence?.lng, fence?.radius_m]

  /** The newest read wins; an older one still counts while the card has no position, and a failed one takes none away. */
  const settle = (id: number, found: Place) =>
    setPlace((had) => (had.state !== 'ready' ? (id === reads.current || found.state === 'ready' ? found : had) : id === reads.current && found.state === 'ready' ? found : had))
  const inside = place.state === 'ready' && radius !== undefined && place.distance_m <= radius
  const askAgain = useRef(() => {})
  // Before the paint: a return to the page right after the button lights up must see the new position.
  useLayoutEffect(() => {
    askAgain.current = () => {
      if (!inside) reload()
    }
  })

  useEffect(() => {
    if (!ready || network) return
    const quietRead = () => {
      const id = ++reads.current
      void readPlace(lat === undefined || lng === undefined || radius === undefined ? undefined : { lat, lng, radius_m: radius }).then((found) => settle(id, found))
    }
    quietRead()
    // Coming back to the page: the person may have arrived, or joined the office network, since.
    const onShow = () => {
      if (document.visibilityState !== 'visible') return
      setPlace((had) => (had.state === 'ready' ? had : { state: 'reading' }))
      askAgain.current()
      quietRead()
    }
    document.addEventListener('visibilitychange', onShow)
    return () => document.removeEventListener('visibilitychange', onShow)
  }, [ready, network, lat, lng, radius])

  const read = async () => {
    const id = ++reads.current
    setPlace({ state: 'reading' })
    const found = await readPlace(fence)
    settle(id, found)
    return found
  }

  /** The button also asks the server: the person may have joined the office network without leaving the page. */
  const readAgain = () => {
    setError(null)
    reload()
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
  async function press(now: Date, at: number) {
    if (!checkin || punchBlock({ employee: home.employee, checkin, place, now, busy: punch.busy }) !== null) return
    const id = ++presses.current
    setError(null)
    setAnswer(null)
    try {
      let position = {}
      if (!network) {
        let spot = place
        if (spot.state !== 'ready' || at - spot.read_at > FRESH_MS) {
          spot = await read()
          if (id !== presses.current) return
        }
        if (spot.state !== 'ready' || (fence && spot.distance_m > fence.radius_m)) {
          setError(NOT_PUNCHED)
          return
        }
        position = { latitude: spot.lat, longitude: spot.lng }
      }
      setAnswer(await punch.run(position))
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
    <ServerClock key={home.now} stamp={home.now} refreshAt={checkin?.refresh_at} onRefresh={reload}>
      {(now) => {
        const block = punchBlock({ employee: home.employee, checkin, place, now, busy: punch.busy })
        return (
          <section aria-label="Chấm công" className="flex min-w-0 flex-col gap-3 rounded-card border border-line bg-surface px-4 py-4">
            <div className="flex flex-col items-center gap-0.5">
              <span className="text-[13px] text-muted">{dayText(now)}</span>
              <span role="timer" aria-label="Giờ máy chủ" className="text-[48px] font-semibold leading-none tabular-nums">
                {clockText(now)}
              </span>
            </div>
            {checkin && !checkin.consent && checkin.notice ? (
              <Box tone="info">
                <p className="m-0 mb-2">{checkin.notice.text}</p>
                <Button variant="primary" size="touch" disabled={consent.busy} onClick={() => void agree(checkin.notice?.version ?? '')}>
                  {consent.busy ? 'Đang ghi…' : 'Tôi đã đọc và đồng ý'}
                </Button>
              </Box>
            ) : null}
            {ready && checkin ? <PlaceRow checkin={checkin} place={place} onRead={readAgain} /> : null}
            {checkin?.no_credit ? <NoCreditNotice limits={checkin.no_credit} /> : null}
            <Button
              variant="primary"
              className="h-16 w-full text-[16px]"
              disabled={block !== null}
              aria-describedby={block ? 'punch-reason' : undefined}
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
          </section>
        )
      }}
    </ServerClock>
  )
}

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

function PlaceRow({ checkin, place, onRead }: { checkin: PortalCheckin; place: Place; onRead: () => Promise<unknown> }) {
  if (checkin.office_network) {
    return (
      <p className="m-0 text-[13.5px]">
        <span className="text-muted">Vị trí: </span>
        Đang ở mạng văn phòng, không cần đọc vị trí
      </p>
    )
  }
  const radius = checkin.fence?.radius_m
  let text = 'Đang đọc vị trí…'
  if (place.state === 'ready') {
    text =
      radius !== undefined && place.distance_m > radius
        ? `Ngoài phạm vi ${radius} m (cách khoảng ${place.distance_m} m)`
        : `Trong phạm vi ${radius ?? ''} m (cách khoảng ${place.distance_m} m)`
  } else if (place.state !== 'reading') text = 'Chưa đọc được vị trí'
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 text-[13.5px]">
      <span>
        <span className="text-muted">Vị trí: </span>
        {text}
      </span>
      <Button size="touch" onClick={() => void onRead()} disabled={place.state === 'reading'}>
        Đọc lại vị trí
      </Button>
    </div>
  )
}

function Feedback({ answer }: { answer: PunchAnswer }) {
  const verdict = answer.verdict ? VERDICT_LABEL[answer.verdict] : null
  const tone = !answer.location_ok || answer.verdict === 'late' || answer.verdict === 'early' || answer.verdict === 'no_credit' || answer.verdict === 'wrong_location' ? 'warn' : 'success'
  const parts = [answer.session ? `Buổi ${answer.session.toLowerCase()}` : null, verdict, answer.office_network ? 'Qua mạng văn phòng' : answer.location_ok ? `Vị trí hợp lệ (cách khoảng ${answer.distance_m} m)` : 'Vị trí không hợp lệ']
  return (
    <Notice tone={tone} title={`Đã chấm công ${LOG_LABEL[answer.log_type].toLowerCase()} lúc ${clockText(parseStamp(answer.time))}`}>
      {parts.filter(Boolean).join(' · ')}
    </Notice>
  )
}
