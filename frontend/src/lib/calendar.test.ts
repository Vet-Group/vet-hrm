import { describe, expect, it } from 'vitest'
import { daysOf, moveMonth, weekdayName, weeksOf } from './calendar'

describe('the days of a month', () => {
  it('starts the week on Monday and fills whole weeks', () => {
    const weeks = weeksOf('2027-01') // the 1st is a Friday, the 31st a Sunday
    expect(weeks).toHaveLength(5)
    expect(weeks[0]).toEqual([null, null, null, null, '2027-01-01', '2027-01-02', '2027-01-03'])
    expect(weeks[4]?.at(-1)).toBe('2027-01-31')
    expect(weeksOf('2027-02')).toHaveLength(4) // exactly four weeks
    expect(weekdayName('2027-01-03')).toBe('Chủ nhật')
  })

  it('moves over the year both ways and knows a leap February', () => {
    expect([moveMonth('2026-12', 1), moveMonth('2027-01', -1), moveMonth('2027-01', -13)]).toEqual(['2027-01', '2026-12', '2025-12'])
    expect(daysOf('2028-02')).toHaveLength(29)
  })
})
