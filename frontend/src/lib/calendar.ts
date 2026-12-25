/** The days of a month as a calendar draws them. Dates are `YYYY-MM-DD` text; UTC only counts days, no zone is meant. */

const two = (value: number): string => String(value).padStart(2, '0')
const utc = (date: string): Date => new Date(`${date}T00:00:00Z`)

export const WEEKDAYS = [
  { short: 'T2', name: 'Thứ Hai' },
  { short: 'T3', name: 'Thứ Ba' },
  { short: 'T4', name: 'Thứ Tư' },
  { short: 'T5', name: 'Thứ Năm' },
  { short: 'T6', name: 'Thứ Sáu' },
  { short: 'T7', name: 'Thứ Bảy' },
  { short: 'CN', name: 'Chủ nhật' },
] as const
export const SUNDAY = 6

/** 0 on a Monday, 6 on a Sunday. */
export const weekdayOf = (date: string): number => (utc(date).getUTCDay() + 6) % 7

export const weekdayName = (date: string): string => WEEKDAYS[weekdayOf(date)]?.name ?? ''

/** The month of a date being typed in a date field, or null while its year is not one of ours (`0002`, `20277`). */
export const monthOf = (date: string): string | null => (/^20\d\d-\d\d-\d\d$/.test(date) ? date.slice(0, 7) : null)

/** The month `by` months away from `month` (`YYYY-MM`). */
export function moveMonth(month: string, by: number): string {
  const count = Number(month.slice(0, 4)) * 12 + Number(month.slice(5, 7)) - 1 + by
  return `${Math.floor(count / 12)}-${two((count % 12) + 1)}`
}

export function daysOf(month: string): string[] {
  const last = new Date(Date.UTC(Number(month.slice(0, 4)), Number(month.slice(5, 7)), 0)).getUTCDate()
  return Array.from({ length: last }, (_, index) => `${month}-${two(index + 1)}`)
}

/** The weeks of a month from Monday to Sunday; null is a cell of the month before or after. */
export function weeksOf(month: string): (string | null)[][] {
  const days = daysOf(month)
  const cells: (string | null)[] = [...Array<null>(weekdayOf(`${month}-01`)).fill(null), ...days]
  while (cells.length % 7) cells.push(null)
  return Array.from({ length: cells.length / 7 }, (_, week) => cells.slice(week * 7, week * 7 + 7))
}
