import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DayShift, PortalCheckin } from '../types/hr'
import { clockText, dayStanding, dayText, dayTrack, distanceMeters, parseStamp, punchBlock, readPlace, type Place } from './checkin'

const FENCE = { lat: 1, lng: 100, radius_m: 200 }
const NOW = parseStamp('2027-01-04 09:30:00')
const checkin = (over: Partial<PortalCheckin> = {}): PortalCheckin => ({ active: true, past_last_day: false, open: true, way: 'IN', no_credit: null, refresh_at: '2027-01-04 11:00:00', consent: true, punches: [], gap_seconds: 60, fence: FENCE, ...over })
const inside: Place = { state: 'ready', lat: 1.0003, lng: 100, distance_m: 33, read_at: 0 }
const block = (over: { employee?: boolean; checkin?: PortalCheckin; place?: Place; busy?: boolean } = {}) =>
  punchBlock({ employee: true, checkin: checkin(), place: inside, now: NOW, busy: false, ...over })

describe('the server clock', () => {
  it('reads a stamp as its own parts, in any browser zone, and writes them back', () => {
    expect(clockText(parseStamp('2027-01-04 09:05:07'))).toBe('09:05:07')
    expect(dayText(parseStamp('2027-01-04 09:05:07'))).toBe('Thứ Hai, 04/01/2027')
    expect(dayText(parseStamp('2027-01-03 23:59:59'))).toBe('Chủ nhật, 03/01/2027')
    expect(Number.isNaN(parseStamp('not a time').getTime())).toBe(true)
  })
})

describe('the distance to the office', () => {
  it('is zero on the spot and about 33 m for 0.0003 degrees of latitude', () => {
    expect(distanceMeters(FENCE, FENCE)).toBe(0)
    expect(distanceMeters({ lat: 1.0003, lng: 100 }, FENCE)).toBeGreaterThan(30)
    expect(distanceMeters({ lat: 1.0003, lng: 100 }, FENCE)).toBeLessThan(36)
    expect(distanceMeters({ lat: 1.01, lng: 100 }, FENCE)).toBeGreaterThan(1000)
  })
})

describe('why the punch button is disabled', () => {
  it('is never, for an employee at the office who agreed', () => {
    expect(block()).toBeNull()
  })

  it.each([
    ['an account without an employee', { employee: false }, 'chưa gắn với hồ sơ nhân viên'],
    ['no check-in data', { checkin: undefined }, 'chưa gắn với hồ sơ nhân viên'],
    ['an employee who is not active', { checkin: checkin({ active: false }) }, 'không ở trạng thái đang làm'],
    ['an employee past the last working day', { checkin: checkin({ active: false, past_last_day: true }) }, 'Đã qua ngày làm việc cuối, không chấm công được nữa.'],
    ['punching not open', { checkin: checkin({ open: false }) }, 'Chấm công chưa mở'],
    ['no agreement to the notice', { checkin: checkin({ consent: false }) }, 'đồng ý thông báo về vị trí'],
    ['a punch in progress', { busy: true }, 'Đang chấm công'],
    ['a punch a moment ago', { checkin: checkin({ punches: [{ time: '2027-01-04 09:29:30', log_type: 'IN', location_ok: true }] }) }, 'Chờ 30 giây'],
    ['a position being read', { place: { state: 'reading' } as Place }, 'Đang đọc vị trí'],
    ['a position the browser refuses', { place: { state: 'denied' } as Place }, 'hoặc nối mạng của văn phòng'],
    ['a device without positions', { place: { state: 'unavailable' } as Place }, 'Không nối được thì hãy chấm công bằng điện thoại khi ở văn phòng'],
    ['a position that failed', { place: { state: 'failed' } as Place }, 'hãy chấm công bằng điện thoại ở chỗ thoáng'],
    ['a position outside the office', { place: { ...inside, distance_m: 1100 } as Place }, 'ngoài phạm vi 200 m của nơi chấm công (cách khoảng 1.100 m)'],
  ])('says so for %s', (_name, over, words) => {
    expect(block(over)).toContain(words)
  })

  it('asks for no position on the office network, and still for everything else', () => {
    const office = checkin({ office_network: true })
    expect(block({ checkin: office, place: { state: 'denied' } })).toBeNull()
    expect(block({ checkin: { ...office, consent: false }, place: { state: 'denied' } })).toContain('đồng ý thông báo')
    expect(block({ checkin: { ...office, open: false } })).toContain('Chấm công chưa mở')
  })

  it('sends a person at an office computer to the phone', () => {
    expect(block({ place: { ...inside, distance_m: 5882 } as Place })).toContain('Đang ở văn phòng mà vẫn báo sai thì hãy chấm công bằng điện thoại ở chỗ thoáng')
  })

  it('lets a punch through again once the minute has passed', () => {
    const old = checkin({ punches: [{ time: '2027-01-04 09:28:00', log_type: 'IN', location_ok: true }] })
    expect(block({ checkin: old })).toBeNull()
  })

  it('names the account first, so a person without one is never told to agree or move', () => {
    expect(block({ employee: false, checkin: checkin({ consent: false }), place: { state: 'denied' } })).toContain('chưa gắn với hồ sơ nhân viên')
  })
})

describe('reading the position', () => {
  afterEach(() => vi.unstubAllGlobals())
  type Said = { latitude: number; accuracy: number } | { code: number }
  /** What the device says to the quick measure and then to GPS; answers the place and the options of every measure. */
  const read = async (...said: Said[]) => {
    const asked: PositionOptions[] = []
    const getCurrentPosition = (ok: (found: unknown) => void, fail: (failure: unknown) => void, options: PositionOptions) => {
      const next = said[asked.length]
      asked.push(options)
      if (!next) throw new Error('one measure too many')
      if ('code' in next) fail({ code: next.code, PERMISSION_DENIED: 1 })
      else ok({ coords: { longitude: 100, ...next } })
    }
    vi.stubGlobal('navigator', { geolocation: { getCurrentPosition } })
    return { place: await readPlace(FENCE), asked }
  }
  const TIMEOUT = { code: 3 }

  it('takes a quick measure inside the radius without asking GPS', async () => {
    const { place, asked } = await read({ latitude: 1.0003, accuracy: 40 })
    expect(place).toMatchObject({ state: 'ready', distance_m: 33 })
    expect(asked).toEqual([{ enableHighAccuracy: false, timeout: 4_000, maximumAge: 30_000 }])
  })

  it.each([
    ['too rough', { latitude: 1.0003, accuracy: 900 }],
    ['outside, perhaps measured before the person arrived', { latitude: 1.01, accuracy: 40 }],
    ['missing', TIMEOUT],
  ])('asks GPS for a new measure when the quick one is %s', async (_why, quick) => {
    const { place, asked } = await read(quick, { latitude: 1.0004, accuracy: 10 })
    expect(place).toMatchObject({ state: 'ready', lat: 1.0004 })
    expect(asked[1]).toEqual({ enableHighAccuracy: true, timeout: 15_000, maximumAge: 0 })
  })

  it('never lets a rough quick measure stand in for a GPS that failed', async () => {
    expect((await read({ latitude: 1.0003, accuracy: 900 }, TIMEOUT)).place).toEqual({ state: 'failed' })
  })

  it('says how far away the device is when only the quick measure knows', async () => {
    expect((await read({ latitude: 1.01, accuracy: 40 }, TIMEOUT)).place).toMatchObject({ state: 'ready', lat: 1.01 })
  })

  it('says at once that the browser blocks the position', async () => {
    const { place, asked } = await read({ code: 1 })
    expect(place).toEqual({ state: 'denied' })
    expect(asked).toHaveLength(1)
  })
})

describe('how the day stands', () => {
  const SHIFT: DayShift = { morning: { start: '07:30', end: '11:30' }, afternoon: { start: '13:00', end: '16:30' } }
  const at = (time: string) => parseStamp(`2027-01-04 ${time}:00`)

  it.each([
    ['07:00', 'Giờ làm bắt đầu lúc 07:30'],
    ['07:30', 'Còn 9 giờ đến 16:30'],
    ['11:30', 'Nghỉ trưa đến 13:00'],
    ['14:12', 'Còn 2 giờ 18 phút đến 16:30'],
    ['15:50', 'Còn 40 phút đến 16:30'],
    ['16:30', 'Đã hết giờ làm (16:30)'],
  ])('at %s says "%s"', (time, text) => {
    expect(dayStanding(at(time), SHIFT)).toBe(text)
  })

  it('ends a half Saturday at the end of the morning', () => {
    expect(dayStanding(at('11:00'), { ...SHIFT, afternoon: null })).toBe('Còn 30 phút đến 11:30')
    expect(dayStanding(at('12:00'), { ...SHIFT, afternoon: null })).toBe('Đã hết giờ làm (11:30)')
  })

  it('draws every punch inside the line, however early or late', () => {
    const punch = (time: string, log_type: 'IN' | 'OUT') => ({ time: `2027-01-04 ${time}:00`, log_type, location_ok: true })
    const track = dayTrack(at('13:00'), SHIFT, [punch('05:00', 'IN'), punch('21:00', 'OUT')])
    expect(track.punches).toEqual([{ at: 0, way: 'IN' }, { at: 100, way: 'OUT' }])
    expect(track.sessions.map((session) => session.passed)).toEqual([1, 0])
    expect(track.sessions.every(({ from, width }) => from >= 0 && from + width <= 100)).toBe(true)
  })
})
