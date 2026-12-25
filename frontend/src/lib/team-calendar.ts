import type { TeamCalendar, TeamCalendarPerson } from '../types/hr'
import { SUNDAY, daysOf, weekdayName, weekdayOf } from './calendar'

export type Absence = TeamCalendarPerson['absences'][number]

export interface TeamDay {
  date: string
  /** Why nobody works that day, a Sunday or a public holiday; null on a working day. */
  off: { word: 'CN' | 'Lễ'; label: string } | null
  away: { name: string; absences: Absence[] }[]
}

/** What to show of a person's absences on a day: one of the whole day, else one of each half; an approved one before a pending one. */
export function absencesOn(absences: Absence[], day: string): Absence[] {
  const on = absences.filter(({ from, to }) => from <= day && day <= to).sort((a, b) => a.status.localeCompare(b.status))
  const whole = on.find(({ session }) => session === null)
  if (whole) return [whole]
  return (['Sáng', 'Chiều'] as const).flatMap((half) => on.find(({ session }) => session === half) ?? [])
}

export function teamDays({ month, holidays, people }: TeamCalendar): TeamDay[] {
  const named = new Map(holidays.map(({ date, label }) => [date, label]))
  return daysOf(month).map((date) => {
    const holiday = named.get(date)
    return {
      date,
      off: holiday !== undefined ? { word: 'Lễ', label: holiday } : weekdayOf(date) === SUNDAY ? { word: 'CN', label: weekdayName(date) } : null,
      away: people.flatMap((person) => {
        const absences = absencesOn(person.absences, date)
        return absences.length ? [{ name: person.employee_name, absences }] : []
      }),
    }
  })
}

/** The working days with the most people away; null while no two people are away on the same day. */
export function peakOf(days: TeamDay[]): { count: number; dates: string[] } | null {
  const working = days.filter(({ off }) => !off)
  const count = Math.max(0, ...working.map(({ away }) => away.length))
  return count < 2 ? null : { count, dates: working.filter(({ away }) => away.length === count).map(({ date }) => date) }
}
