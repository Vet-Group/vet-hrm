import { LocateFixed, MapPin, MapPinCheck, MapPinOff, Wifi, type LucideIcon } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Button, cn } from '@vet/ui'
import { explainDayPath } from '../../lib/hr-api'
import { asksOncePerLoad, deviceOf, inBrowser, isInside, placeLine, type Fence, type Place, type PlaceLine } from '../../lib/place'

type Tone = 'good' | 'reading' | 'stuck'

const TONE: Record<Tone, string> = { good: 'bg-success-bg', reading: 'bg-selected', stuck: 'bg-warn-bg' }
const INK: Record<Tone, string> = { good: 'text-success', reading: 'text-fg-2', stuck: 'text-warn' }

const NETWORK_LINE: PlaceLine = { title: 'Đang ở mạng văn phòng', detail: 'Chấm được ngay, không cần đọc vị trí.' }

const ICON: Record<Place['state'], LucideIcon> = { reading: LocateFixed, ready: MapPin, failed: MapPin, blocked: MapPinOff, unavailable: MapPinOff }

/**
 * Where the device is against the office and, while that keeps the person from punching, what to do about it. It stands
 * under the punch button, so the button never moves as this grows. `reasonId` names the lines that explain a disabled button.
 */
export function PlacePanel({
  place,
  fence,
  network,
  day,
  reasonId,
  onRead,
}: {
  place: Place
  fence: Fence | undefined
  network: boolean
  day: string
  reasonId: string | undefined
  onRead: () => void
}) {
  const device = deviceOf(navigator.userAgent, navigator.maxTouchPoints)
  const [pressed, setPressed] = useState(false) // the button stays while its read runs, so it keeps the focus
  const line = network ? NETWORK_LINE : placeLine(place, fence, device)
  const good = network || isInside(place, fence)
  const tone: Tone = good ? 'good' : place.state === 'reading' ? 'reading' : 'stuck'
  const reading = tone === 'reading'
  const againText = place.state === 'blocked' && place.by === 'question' ? 'Hỏi lại quyền vị trí' : 'Đọc lại vị trí'
  const Icon = network ? Wifi : good ? MapPinCheck : ICON[place.state]
  return (
    <div className={cn('flex min-w-0 flex-col gap-3 rounded-control px-3 py-3 text-[13px] transition-colors duration-150 motion-reduce:transition-none', TONE[tone])}>
      <div className="flex items-center gap-3">
        <span aria-hidden className={cn('flex size-10 shrink-0 items-center justify-center rounded-pill bg-surface', INK[tone])}>
          <Icon key={tone} className={cn('size-5', reading ? 'animate-pulse motion-reduce:animate-none' : 'animate-fade-in')} />
        </span>
        <div id={reasonId} className="min-w-0 flex-1">
          <p role="status" className={cn('m-0 text-[14px] font-semibold', INK[tone])}>{line.title}</p>
          {line.detail ? <p className="m-0 tabular-nums text-fg-2">{line.detail}</p> : null}
        </div>
      </div>
      {line.steps && line.steps.length > 1 ? (
        <ol className="m-0 flex list-decimal flex-col gap-1.5 pl-5">
          {line.steps.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
      ) : line.steps ? (
        <p className="m-0">{line.steps[0]}</p>
      ) : null}
      {good || (reading && device !== 'lark' && !pressed) ? null : (
        <div className="flex flex-wrap gap-2">
          {device === 'lark' ? (
            <Button size="touch" asChild>
              <a href={inBrowser(window.location.href)} target="_blank" rel="noopener">Mở bằng trình duyệt</a>
            </Button>
          ) : null}
          {place.state === 'blocked' && asksOncePerLoad(navigator.userAgent) ? (
            <Button size="touch" asChild>
              <a href={window.location.pathname + window.location.search}>{againText}</a>
            </Button>
          ) : reading && !pressed ? null : (
            <Button
              size="touch"
              aria-disabled={reading || undefined}
              className={cn(reading && 'cursor-default opacity-50')}
              onClick={() => {
                if (reading) return
                setPressed(true)
                onRead()
              }}
            >
              {againText}
            </Button>
          )}
        </div>
      )}
      {tone === 'stuck' ? (
        <p className="m-0 text-fg-2">
          Đang ở văn phòng thì nối Wi-Fi văn phòng là chấm được ngay. Vẫn không chấm được thì{' '}
          <Link to={explainDayPath(day)} className="underline">
            nộp đơn Giải trình công cho hôm nay
          </Link>
          .
        </p>
      ) : null}
    </div>
  )
}
