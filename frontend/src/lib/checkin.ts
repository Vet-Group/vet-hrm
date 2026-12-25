import { formatNumber } from '@vet/ui'
import type { DayShift, PortalCheckin, PortalPunch, PunchAnswer } from '../types/hr'

/** Where the device is, as the card knows it: being read, read (with the distance to the office), or why it is not. */
export type Place =
  | { state: 'reading' }
  | { state: 'ready'; lat: number; lng: number; distance_m: number; read_at: number }  // read_at: `performance.now()` of the read
  | { state: 'denied' | 'unavailable' | 'failed' }

const EARTH_RADIUS_M = 6_371_000
const radians = (degrees: number): number => (degrees * Math.PI) / 180

/** The distance in metres between two positions (haversine): what the card shows; the server measures again on a punch. */
export function distanceMeters(a: { lat: number; lng: number }, b: { lat: number; lng: number }): number {
  const dLat = radians(b.lat - a.lat)
  const dLng = radians(b.lng - a.lng)
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(radians(a.lat)) * Math.cos(radians(b.lat)) * Math.sin(dLng / 2) ** 2
  return Math.round(2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h))))
}

const STAMP = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})/

/** A server stamp `YYYY-MM-DD HH:MM:SS` (the site's time) as a Date whose local parts read the same, in any browser zone. */
export function parseStamp(stamp: string): Date {
  const parts = STAMP.exec(stamp)
  if (!parts) return new Date(Number.NaN)
  const [year = 0, month = 1, day = 1, hour = 0, minute = 0, second = 0] = parts.slice(1).map(Number)
  return new Date(year, month - 1, day, hour, minute, second)
}

const two = (value: number): string => String(value).padStart(2, '0')

export const clockText = (moment: Date): string => `${two(moment.getHours())}:${two(moment.getMinutes())}:${two(moment.getSeconds())}`

const WEEKDAY = ['Chủ nhật', 'Thứ Hai', 'Thứ Ba', 'Thứ Tư', 'Thứ Năm', 'Thứ Sáu', 'Thứ Bảy']

/** "Thứ Hai, 21/12/2026". */
export const dayText = (moment: Date): string =>
  `${WEEKDAY[moment.getDay()]}, ${two(moment.getDate())}/${two(moment.getMonth() + 1)}/${moment.getFullYear()}`

const NO_PLACE = {
  denied: 'Trình duyệt đang chặn vị trí. Cho phép vị trí cho trang này, hoặc nối mạng của văn phòng nếu đang ở đó, rồi bấm Đọc lại vị trí.',
  unavailable: 'Thiết bị hoặc trình duyệt này không đọc được vị trí, nên không chấm công được bằng vị trí. Nếu đang ở văn phòng, hãy nối mạng của văn phòng rồi bấm Đọc lại vị trí. Không nối được thì hãy chấm công bằng điện thoại khi ở văn phòng.',
  failed: 'Không đọc được vị trí. Nếu đang ở văn phòng, hãy nối mạng của văn phòng rồi bấm Đọc lại vị trí. Vẫn không được thì hãy chấm công bằng điện thoại ở chỗ thoáng.',
} as const

/**
 * Why the punch button is disabled, in words, or null when it may be pressed. The first reason that holds wins, in the
 * order a person can act on them: the account, whether punching is open, the agreement, a punch in progress, a punch
 * a moment ago, then where the device is. The server decides again on every punch.
 */
export function punchBlock({
  employee,
  checkin,
  place,
  now,
  busy,
}: {
  employee: boolean
  checkin: PortalCheckin | undefined
  place: Place
  now: Date
  busy: boolean
}): string | null {
  if (!employee || !checkin) return 'Tài khoản của bạn chưa gắn với hồ sơ nhân viên đang làm. Báo HR để gắn tài khoản.'
  if (checkin.past_last_day) return 'Đã qua ngày làm việc cuối, không chấm công được nữa.'
  if (!checkin.active) return 'Hồ sơ nhân viên của bạn không ở trạng thái đang làm, nên không chấm công được. Báo HR.'
  if (!checkin.open) return 'Chấm công chưa mở. Báo HR để mở chấm công.'
  if (!checkin.consent) return 'Bạn cần đồng ý thông báo về vị trí trước khi chấm công.'
  if (busy) return 'Đang chấm công…'
  const last = checkin.punches.at(-1)
  if (last) {
    const wait = checkin.gap_seconds - (now.getTime() - parseStamp(last.time).getTime()) / 1000
    if (wait > 0) return `Bạn vừa chấm công lúc ${clockText(parseStamp(last.time))}. Chờ ${Math.ceil(wait)} giây để chấm lại.`
  }
  if (checkin.office_network) return null
  if (place.state === 'reading') return 'Đang đọc vị trí của thiết bị… Nếu đang ở văn phòng, nối Wi-Fi của văn phòng sẽ nhanh hơn.'
  if (place.state !== 'ready') return NO_PLACE[place.state]
  const radius = checkin.fence?.radius_m
  if (radius !== undefined && place.distance_m > radius) {
    return `Bạn đang ở ngoài phạm vi ${formatNumber(radius)} m của nơi chấm công (cách khoảng ${formatNumber(place.distance_m)} m). Nếu đang ở văn phòng, hãy nối mạng của văn phòng rồi bấm Đọc lại vị trí. Đang ở văn phòng mà vẫn báo sai thì hãy chấm công bằng điện thoại ở chỗ thoáng.`
  }
  return null
}

/** The quick measure may be one the device already made this recently. */
const CACHED_MS = 30_000

/**
 * Reads the position once: first a quick measure (Wi-Fi and cell towers, about a second), which is enough when it puts
 * the device inside the radius with an error no larger than the radius. Otherwise a new GPS measure decides, slow inside
 * a building; a quick one that sure is used when GPS fails. One after the other: a browser may answer two waiting
 * measures with the same rough position.
 */
export async function readPlace(fence: { lat: number; lng: number; radius_m: number } | undefined): Promise<Place> {
  const geolocation = typeof navigator === 'undefined' ? undefined : navigator.geolocation
  if (!geolocation) return { state: 'unavailable' }
  const measure = (options: PositionOptions) =>
    new Promise<{ place: Place; sure: boolean }>((resolve) => {
      geolocation.getCurrentPosition(
        ({ coords }) => {
          const here = { lat: coords.latitude, lng: coords.longitude }
          const place: Place = { state: 'ready', ...here, distance_m: fence ? distanceMeters(here, fence) : 0, read_at: performance.now() }
          resolve({ place, sure: fence !== undefined && coords.accuracy <= fence.radius_m })
        },
        (failure) => resolve({ place: { state: failure.code === failure.PERMISSION_DENIED ? 'denied' : 'failed' }, sure: false }),
        options,
      )
    })
  const quick = await measure({ enableHighAccuracy: false, timeout: 4_000, maximumAge: CACHED_MS })
  if (quick.place.state === 'denied') return quick.place
  if (quick.sure && fence && quick.place.state === 'ready' && quick.place.distance_m <= fence.radius_m) return quick.place
  const precise = await measure({ enableHighAccuracy: true, timeout: 15_000, maximumAge: 0 })
  return precise.place.state !== 'ready' && quick.sure ? quick.place : precise.place
}

export const VERDICT_LABEL: Record<NonNullable<PunchAnswer['verdict']>, string> = {
  on_time: 'Đúng giờ',
  late: 'Đi trễ',
  early: 'Về sớm',
  no_credit: 'Lần chấm này không tính công',
  wrong_location: 'Sai vị trí',
}

export const LOG_LABEL = { IN: 'Vào', OUT: 'Ra' } as const

const minutesOf = (clock: string): number => Number(clock.slice(0, 2)) * 60 + Number(clock.slice(3, 5))
const minuteOfDay = (moment: Date): number => moment.getHours() * 60 + moment.getMinutes()

/** "2 giờ 05 phút", "40 phút". */
export const spanOfMinutes = (minutes: number): string =>
  minutes < 60 ? `${minutes} phút` : `${Math.floor(minutes / 60)} giờ${minutes % 60 ? ` ${two(minutes % 60)} phút` : ''}`

/** How the working day stands at `now`, in a few words: before it, the lunch break, what is left of it, or over. */
export function dayStanding(now: Date, shift: DayShift): string {
  const at = minuteOfDay(now)
  const { morning, afternoon } = shift
  const end = (afternoon ?? morning).end
  if (at < minutesOf(morning.start)) return `Giờ làm bắt đầu lúc ${morning.start}`
  if (at >= minutesOf(end)) return `Đã hết giờ làm (${end})`
  if (afternoon && at >= minutesOf(morning.end) && at < minutesOf(afternoon.start)) return `Nghỉ trưa đến ${afternoon.start}`
  return `Còn ${spanOfMinutes(minutesOf(end) - at)} đến ${end}`
}

export interface DayTrack {
  /** The sessions, the part of them that has passed, and the punches, as percentages of the line. */
  sessions: { from: number; width: number; passed: number }[]
  punches: { at: number; way: 'IN' | 'OUT' }[]
}

/** The day as a line: half an hour before the first hour of work to half an hour after the last, or as far as the punches go. */
export function dayTrack(now: Date, shift: DayShift, punches: PortalPunch[]): DayTrack {
  const sessions = [shift.morning, shift.afternoon].flatMap((session) => (session ? [{ start: minutesOf(session.start), end: minutesOf(session.end) }] : []))
  const punched = punches.map((punch) => ({ minute: minuteOfDay(parseStamp(punch.time)), way: punch.log_type }))
  const minutes = punched.map(({ minute }) => minute)
  const first = Math.min((sessions[0]?.start ?? 0) - 30, ...minutes)
  const last = Math.max((sessions.at(-1)?.end ?? 0) + 30, ...minutes)
  const at = (minute: number): number => Math.min(100, Math.max(0, ((minute - first) / (last - first)) * 100))
  const here = minuteOfDay(now)
  return {
    sessions: sessions.map(({ start, end }) => ({ from: at(start), width: at(end) - at(start), passed: Math.min(1, Math.max(0, (here - start) / (end - start))) })),
    punches: punched.map(({ minute, way }) => ({ at: at(minute), way })),
  }
}
