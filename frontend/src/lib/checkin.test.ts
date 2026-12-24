import { afterEach, describe, expect, it, vi } from 'vitest'
import type { PortalCheckin } from '../types/hr'
import { clockText, dayText, distanceMeters, parseStamp, punchBlock, readPlace, type Place } from './checkin'

const FENCE = { lat: 1, lng: 100, radius_m: 200 }
const NOW = parseStamp('2027-01-04 09:30:00')
const checkin = (over: Partial<PortalCheckin> = {}): PortalCheckin => ({ active: true, open: true, way: 'IN', no_credit: null, refresh_at: '2027-01-04 11:00:00', consent: true, punches: [], gap_seconds: 60, fence: FENCE, ...over })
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
    ['punching not open', { checkin: checkin({ open: false }) }, 'Chấm công chưa mở'],
    ['no agreement to the notice', { checkin: checkin({ consent: false }) }, 'đồng ý thông báo về vị trí'],
    ['a punch in progress', { busy: true }, 'Đang chấm công'],
    ['a punch a moment ago', { checkin: checkin({ punches: [{ time: '2027-01-04 09:29:30', log_type: 'IN', location_ok: true }] }) }, 'Chờ 30 giây'],
    ['a position being read', { place: { state: 'reading' } as Place }, 'Đang đọc vị trí'],
    ['a position the browser refuses', { place: { state: 'denied' } as Place }, 'đang chặn vị trí'],
    ['a device without positions', { place: { state: 'unavailable' } as Place }, 'không đọc được vị trí'],
    ['a position that failed', { place: { state: 'failed' } as Place }, 'Không đọc được vị trí'],
    ['a position outside the office', { place: { ...inside, distance_m: 1100 } as Place }, 'ngoài phạm vi 200 m'],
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
    expect(block({ place: { ...inside, distance_m: 5882 } as Place })).toContain('hãy chấm công bằng điện thoại')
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
  type Ok = (found: { coords: { latitude: number; longitude: number; accuracy: number } }) => void
  type Fail = (failure: { code: number; PERMISSION_DENIED: number }) => void
  /** Starts a read; answers the callbacks of its quick and its precise measure, and what the read has resolved to so far. */
  const start = () => {
    const asked: Record<'quick' | 'precise', { ok: Ok; fail: Fail } | undefined> = { quick: undefined, precise: undefined }
    const getCurrentPosition = (ok: Ok, fail: Fail, options: PositionOptions) => {
      asked[options.enableHighAccuracy ? 'precise' : 'quick'] = { ok, fail }
    }
    vi.stubGlobal('navigator', { geolocation: { getCurrentPosition } })
    let got: Place | undefined
    void readPlace(FENCE).then((place) => (got = place))
    const say = (which: 'quick' | 'precise', latitude: number, accuracy: number) => asked[which]?.ok({ coords: { latitude, longitude: 100, accuracy } })
    const refuse = (which: 'quick' | 'precise', code: number) => asked[which]?.fail({ code, PERMISSION_DENIED: 1 })
    const result = async () => {
      await new Promise((done) => setTimeout(done))
      return got
    }
    return { say, refuse, result }
  }

  it('takes a quick measure inside the radius without waiting for GPS', async () => {
    const read = start()
    read.say('quick', 1.0003, 40)
    expect(await read.result()).toMatchObject({ state: 'ready', distance_m: 33 })
  })

  it.each([
    ['too rough', 1.0003, 900],
    ['outside', 1.01, 40],
  ])('waits for GPS when the quick measure is %s', async (_why, latitude, accuracy) => {
    const read = start()
    read.say('quick', latitude, accuracy)
    expect(await read.result()).toBeUndefined()
    read.say('precise', 1.0004, 10)
    expect(await read.result()).toMatchObject({ state: 'ready', lat: 1.0004 })
  })

  it('never lets a rough quick measure stand in for a GPS that failed', async () => {
    const read = start()
    read.say('quick', 1.0003, 900)
    read.refuse('precise', 3)
    expect(await read.result()).toEqual({ state: 'failed' })
  })

  it('says how far away the device is when only the quick measure knows', async () => {
    const read = start()
    read.refuse('precise', 3)
    read.say('quick', 1.01, 40)
    expect(await read.result()).toMatchObject({ state: 'ready', lat: 1.01 })
  })

  it('says at once that the browser blocks the position', async () => {
    const read = start()
    read.refuse('quick', 1)
    expect(await read.result()).toEqual({ state: 'denied' })
  })
})
