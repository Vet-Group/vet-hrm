import { todayInVietnam, useQuery, type Query } from '@vet/ui'
import type { AttendanceBoard, BoardPerson, Chip, DayReason, PersonMonth, QueueRow } from '../types/attendance'

const BOARD = 'vet_hrm.attendance.board'

/** Server methods of the attendance board (`vet_hrm/attendance/board.py`, `workday.py`). */
export const ATTENDANCE_METHOD = {
  board: `${BOARD}.board`,
  person: `${BOARD}.person_month`,
  adjust: `${BOARD}.adjust`,
  lock: `${BOARD}.lock_month`,
  unlock: 'vet_hrm.attendance.workday.unlock',
} as const

export const ATTENDANCE_PATH = '/hr/attendance'

export const useAttendanceBoard = (month: string): Query<AttendanceBoard> => useQuery(ATTENDANCE_METHOD.board, { month })

export const usePersonMonth = (employee: string | null, month: string): Query<PersonMonth> =>
  useQuery(ATTENDANCE_METHOD.person, { employee: employee ?? '', month }, employee !== null)

/** The chips of a day: the letter in the grid, the words everywhere, the tone of the badge. */
export const CHIP: Record<Chip, { letter: string; label: string; box: string }> = {
  late: { letter: 'T', label: 'Đi trễ', box: 'bg-warn-bg text-warn' },
  early: { letter: 'S', label: 'Về sớm', box: 'bg-warn-bg text-warn' },
  missing: { letter: 'Th', label: 'Thiếu lượt chấm', box: 'bg-danger-bg text-danger-strong' },
  wrong_location: { letter: 'V', label: 'Sai vị trí', box: 'bg-danger-bg text-danger-strong' },
  no_credit: { letter: 'K', label: 'Có buổi không tính công', box: 'bg-neutral-bg text-neutral' },
  leave: { letter: 'P', label: 'Nghỉ phép', box: 'bg-info-bg text-info' },
  holiday: { letter: 'L', label: 'Ngày lễ', box: 'bg-neutral-bg text-neutral' },
  request: { letter: 'Đ', label: 'Công đơn', box: 'bg-success-bg text-success' },
}
/** The most serious first: the mark a cell shows when a day has several. */
export const CHIP_ORDER: Chip[] = ['missing', 'wrong_location', 'no_credit', 'late', 'early', 'leave', 'request', 'holiday']

/** The days that are a holiday of the company: more than half of the people have it (a joiner or another holiday list may not). */
export function holidaysOf(people: BoardPerson[]): Set<number> {
  const counted = people.filter((person) => !person.from_base)
  const having = new Map<number, number>()
  for (const { days } of counted) for (const [day, chips] of Object.entries(days)) if (chips.includes('holiday')) having.set(Number(day), (having.get(Number(day)) ?? 0) + 1)
  return new Set([...having].filter(([, n]) => n * 2 > counted.length).map(([day]) => day))
}

/** Text to compare: without marks, so "nguyen" finds "Nguyễn" and "dung" finds "Dũng" and "Đung". */
export const plain = (text: string): string => text.normalize('NFD').replace(/\p{M}/gu, '').replace(/đ/gi, 'd').toLowerCase()

/** What the board shows: everyone, who HR must look at, or whose unverified punches keep the month open. */
export type BoardShow = 'attention' | 'blocked' | null
export interface BoardFilter {
  name: string
  department: string
  show: BoardShow
}

/** The people of a board that match the filters, and how many the two toggles would leave of those the others match. */
export function filterBoard({ people, queue }: AttendanceBoard, { name, department, show }: BoardFilter): { people: BoardPerson[]; attention: number; blocked: number } {
  const wanted = plain(name.trim())
  const queued = new Set(queue.map((row) => row.employee))
  const danger = ({ days }: BoardPerson) => Object.values(days).some((chips) => chips.includes('missing') || chips.includes('wrong_location'))
  const matching = people.filter((person) => plain(person.employee_name).includes(wanted) && (!department || person.department === department))
  const attention = matching.filter((person) => queued.has(person.employee) || danger(person))
  const blocked = matching.filter((person) => person.blocked)
  return { people: show === 'attention' ? attention : show === 'blocked' ? blocked : matching, attention: attention.length, blocked: blocked.length }
}

export const REASON_LABEL: Record<DayReason, string> = {
  missing: CHIP.missing.label,
  wrong_location: CHIP.wrong_location.label,
}

export const QUEUE_KIND_LABEL: Record<Exclude<QueueRow['kind'], 'day'>, string> = {
  blocked: 'Chấm công chưa xác thực',
  absent: 'Ngày trống công',
  pending: 'Đơn chờ duyệt',
}

export const blankDaysText = (count: number): string => `${count} ngày làm việc chưa có lượt chấm hay đơn đã duyệt`

const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/

/** The month a screen opens on: the one in the address, else `other`, which is this month unless the screen names one. */
export const askedMonth = (value: string | null, other = todayInVietnam().slice(0, 7)): string => (value && MONTH.test(value) ? value : other)

/** The year and the month number of "2027-01". */
const yearAndMonth = (month: string): [number, number] => [Number(month.slice(0, 4)), Number(month.slice(5, 7))]

/** This month and the twelve before it, newest first, plus the month on screen when it is older. */
export function monthOptions(current: string): string[] {
  const [year, month] = yearAndMonth(todayInVietnam().slice(0, 7))
  const months = Array.from({ length: 13 }, (_, back) => {
    const at = year * 12 + (month - 1) - back
    return `${Math.floor(at / 12)}-${String((at % 12) + 1).padStart(2, '0')}`
  })
  return months.includes(current) ? months : [current, ...months].sort().reverse()
}

/** The days of a month: the number, and the weekday (0 Sunday) the column header names. */
export function daysOf(month: string): { day: number; weekday: number }[] {
  const [year, number] = yearAndMonth(month)
  const length = new Date(Date.UTC(year, number, 0)).getUTCDate()
  return Array.from({ length }, (_, index) => ({ day: index + 1, weekday: new Date(Date.UTC(year, number - 1, index + 1)).getUTCDay() }))
}

export const WEEKDAY = ['Chủ nhật', 'Thứ hai', 'Thứ ba', 'Thứ tư', 'Thứ năm', 'Thứ sáu', 'Thứ bảy']
