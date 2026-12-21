import { describe, expect, it } from 'vitest'
import type { PortalCheckin } from '../types/hr'
import { clockText, dayText, distanceMeters, nextLogType, parseStamp, punchBlock, type Place } from './checkin'

const FENCE = { lat: 1, lng: 100, radius_m: 200 }
const NOW = parseStamp('2027-01-04 09:30:00')
const checkin = (over: Partial<PortalCheckin> = {}): PortalCheckin => ({ open: true, consent: true, punches: [], gap_seconds: 60, fence: FENCE, ...over })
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

describe('the way of the next punch', () => {
  it('is in first, then out, then in again', () => {
    const at = (log_type: 'IN' | 'OUT') => ({ time: '2027-01-04 07:30:00', log_type, location_ok: true })
    expect(nextLogType([])).toBe('IN')
    expect(nextLogType([at('IN')])).toBe('OUT')
    expect(nextLogType([at('IN'), at('OUT')])).toBe('IN')
  })
})

describe('why the punch button is disabled', () => {
  it('is never, for an employee at the office who agreed', () => {
    expect(block()).toBeNull()
  })

  it.each([
    ['an account without an employee', { employee: false }, 'chưa gắn với hồ sơ nhân viên'],
    ['no check-in data', { checkin: undefined }, 'chưa gắn với hồ sơ nhân viên'],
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

  it('lets a punch through again once the minute has passed', () => {
    const old = checkin({ punches: [{ time: '2027-01-04 09:28:00', log_type: 'IN', location_ok: true }] })
    expect(block({ checkin: old })).toBeNull()
  })

  it('names the account first, so a person without one is never told to agree or move', () => {
    expect(block({ employee: false, checkin: checkin({ consent: false }), place: { state: 'denied' } })).toContain('chưa gắn với hồ sơ nhân viên')
  })
})
