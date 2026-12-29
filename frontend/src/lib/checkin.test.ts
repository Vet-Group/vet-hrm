import { describe, expect, it } from 'vitest'
import type { DayShift, PortalCheckin } from '../types/hr'
import { clockText, dayStanding, dayText, dayTrack, distanceMeters, parseStamp, punchBlock } from './checkin'

const FENCE = { lat: 1, lng: 100, radius_m: 200 }
const NOW = parseStamp('2027-01-04 09:30:00')
const checkin = (over: Partial<PortalCheckin> = {}): PortalCheckin => ({ active: true, past_last_day: false, open: true, way: 'IN', no_credit: null, refresh_at: '2027-01-04 11:00:00', consent: true, punches: [], gap_seconds: 60, fence: FENCE, ...over })
const block = (over: { employee?: boolean; checkin?: PortalCheckin; busy?: boolean } = {}) =>
  punchBlock({ employee: true, checkin: checkin(), now: NOW, busy: false, ...over })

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
  ])('says so for %s', (_name, over, words) => {
    expect(block(over)).toContain(words)
  })

  it('lets a punch through again once the minute has passed', () => {
    const old = checkin({ punches: [{ time: '2027-01-04 09:28:00', log_type: 'IN', location_ok: true }] })
    expect(block({ checkin: old })).toBeNull()
  })

  it('names the account first, so a person without one is never told to agree or move', () => {
    expect(block({ employee: false, checkin: checkin({ consent: false }) })).toContain('chưa gắn với hồ sơ nhân viên')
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
