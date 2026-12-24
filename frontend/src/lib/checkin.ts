import type { PortalCheckin } from '../types/hr'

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
  denied: 'Trình duyệt đang chặn vị trí. Cho phép vị trí cho trang này, rồi bấm Đọc lại vị trí.',
  unavailable: 'Thiết bị hoặc trình duyệt này không đọc được vị trí, nên không chấm công được.',
  failed: 'Không đọc được vị trí. Nếu đang ở văn phòng, hãy nối Wi-Fi của văn phòng rồi tải lại trang; hoặc ra chỗ thoáng và bấm Đọc lại vị trí.',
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
  if (place.state === 'reading') return 'Đang đọc vị trí của thiết bị…'
  if (place.state !== 'ready') return NO_PLACE[place.state]
  const radius = checkin.fence?.radius_m
  if (radius !== undefined && place.distance_m > radius) {
    return `Bạn đang ở ngoài phạm vi ${radius} m của nơi chấm công (cách khoảng ${place.distance_m} m). Nếu bạn đang ở văn phòng và dùng máy tính, hãy chấm công bằng điện thoại vì máy tính thường đọc sai vị trí.`
  }
  return null
}

/** A position the device measured this recently is taken as it is, instead of a new measure. */
const CACHED_MS = 30_000

/**
 * Reads the position once. Two measures start together: the quick one (Wi-Fi and cell towers, about a second) and the
 * precise one (GPS, slow inside a building). The quick one is enough when it puts the device inside the radius with an
 * error no larger than the radius; otherwise the precise one decides, and a quick one that sure is used when GPS fails.
 */
export function readPlace(fence: { lat: number; lng: number; radius_m: number } | undefined): Promise<Place> {
  const geolocation = typeof navigator === 'undefined' ? undefined : navigator.geolocation
  if (!geolocation) return Promise.resolve({ state: 'unavailable' })
  const measure = (enableHighAccuracy: boolean, timeout: number) =>
    new Promise<{ place: Place; sure: boolean }>((resolve) => {
      geolocation.getCurrentPosition(
        ({ coords }) => {
          const here = { lat: coords.latitude, lng: coords.longitude }
          const place: Place = { state: 'ready', ...here, distance_m: fence ? distanceMeters(here, fence) : 0, read_at: performance.now() }
          resolve({ place, sure: fence !== undefined && coords.accuracy <= fence.radius_m })
        },
        (failure) => resolve({ place: { state: failure.code === failure.PERMISSION_DENIED ? 'denied' : 'failed' }, sure: false }),
        { enableHighAccuracy, timeout, maximumAge: CACHED_MS },
      )
    })
  const quick = measure(false, 10_000)
  const precise = measure(true, 15_000)
  return new Promise((resolve) => {
    void quick.then(({ place, sure }) => {
      if (place.state === 'denied' || (place.state === 'ready' && sure && fence && place.distance_m <= fence.radius_m)) resolve(place)
    })
    void precise.then(async (found) => {
      if (found.place.state === 'ready') return resolve(found.place)
      const other = await quick
      resolve(other.sure ? other.place : found.place)
    })
  })
}
