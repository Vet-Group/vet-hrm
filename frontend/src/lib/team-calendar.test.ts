import { describe, expect, it } from 'vitest'
import type { TeamCalendar } from '../types/hr'
import { absencesOn, peakOf, teamDays, type Absence } from './team-calendar'

const absence = (from: string, to: string, extra: Partial<Absence> = {}): Absence => ({ from: `2027-01-${from}`, to: `2027-01-${to}`, session: null, status: 'Approved', ...extra })
const calendar = (people: Record<string, Absence[]>, extra: Partial<TeamCalendar> = {}): TeamCalendar => ({
  month: '2027-01',
  first_month: null,
  last_month: null,
  everyone: false,
  departments: null,
  size: Object.keys(people).length,
  more: false,
  holidays: [{ date: '2027-01-01', label: 'Tết Dương lịch' }],
  people: Object.entries(people).map(([employee_name, absences]) => ({ employee_name, absences })),
  ...extra,
})

describe('the absences of a day', () => {
  it('are one for the whole day, the approved one first, else one of each half', () => {
    const [waiting, morning, afternoon] = [absence('04', '05', { status: 'Pending' }), absence('05', '05', { session: 'Sáng' }), absence('05', '05', { session: 'Chiều', status: 'Pending' })]
    expect(absencesOn([waiting, absence('05', '06')], '2027-01-05')).toEqual([absence('05', '06')])
    expect(absencesOn([waiting, morning], '2027-01-05')).toEqual([waiting])
    expect(absencesOn([afternoon, morning], '2027-01-05')).toEqual([morning, afternoon])
    expect(absencesOn([morning], '2027-01-06')).toEqual([])
  })
})

describe('the days of a month', () => {
  it('name the holidays and Sundays and who is away', () => {
    const days = teamDays(calendar({ An: [absence('02', '04')], Bình: [] }))
    expect(days).toHaveLength(31)
    expect(days.filter(({ off }) => off).map(({ date, off }) => `${date.slice(8)} ${off!.word}`)).toEqual(['01 Lễ', '03 CN', '10 CN', '17 CN', '24 CN', '31 CN'])
    expect(days.filter(({ away }) => away.length).map(({ date, away }) => [date.slice(8), away.map(({ name }) => name)])).toEqual([['02', ['An']], ['03', ['An']], ['04', ['An']]])
  })

  it('keep two people of one name apart', () => {
    const twins = calendar({})
    twins.people = [1, 2].map(() => ({ employee_name: 'An', absences: [absence('05', '05')] }))
    expect(teamDays(twins)[4]!.away).toHaveLength(2)
  })
})

describe('the peak', () => {
  it('is the working days with the most people, a half day counted as one', () => {
    // The Sunday between has three people away and nobody at work.
    const people = { An: [absence('02', '04')], Bình: [absence('03', '05', { status: 'Pending' })], Chi: [absence('03', '03'), absence('05', '05', { session: 'Sáng' })] }
    expect(peakOf(teamDays(calendar(people)))).toEqual({ count: 2, dates: ['2027-01-04', '2027-01-05'] })
  })

  it('is none while no two people are away together', () => {
    expect(peakOf(teamDays(calendar({ An: [absence('04', '04')], Bình: [absence('05', '05')] })))).toBeNull()
    expect(peakOf(teamDays(calendar({ An: [] })))).toBeNull()
  })
})
