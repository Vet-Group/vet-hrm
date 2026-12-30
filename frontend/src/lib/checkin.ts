import type { DayShift, DaySlot, DayStep, PortalCheckin, PortalPunch, PunchAnswer } from '../types/hr'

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

/**
 * Why the punch button is disabled, in words, or null when it may be pressed. The first reason that holds wins, in the
 * order a person can act on them: the account, whether punching is open, the agreement, a punch in progress, a punch
 * a moment ago. Where the device is comes after these (`placeLine`). The server decides again on every punch.
 */
export function punchBlock({
  employee,
  checkin,
  now,
  busy,
}: {
  employee: boolean
  checkin: PortalCheckin | undefined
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
  return null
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

const SLOT_TEXT: Record<DaySlot, string> = {
  morning_in: 'vào ca sáng',
  morning_out: 'ra ca sáng',
  afternoon_in: 'vào ca chiều',
  afternoon_out: 'ra ca chiều',
}

export const slotText = (slot: DaySlot): string => SLOT_TEXT[slot]

/** The day in one line, by its punches: the one to make now, or the next one, or that there is none left. */
export function stepsStanding(steps: DayStep[], at: Date): string {
  const now = steps.find((step) => step.state === 'now')
  if (now?.way === 'IN')
    return minuteOfDay(at) < minutesOf(now.at) ? `Chấm ${slotText(now.slot)} trước ${now.at}` : `Đã quá ${now.at}, chấm ${slotText(now.slot)} chậm nhất ${now.until}`
  if (now) return `Đến giờ chấm ${slotText(now.slot)}`
  const next = steps.find((step) => step.state === 'next')
  if (next) return `Lượt tiếp theo: ${slotText(next.slot)}, ${next.at}`
  if (steps.every((step) => step.state === 'off')) return 'Hôm nay bạn có đơn, không cần chấm công'
  return steps.some((step) => step.state === 'missed' || step.state === 'lost') ? 'Hôm nay không còn lượt chấm nào' : 'Hôm nay bạn đã chấm đủ'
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
