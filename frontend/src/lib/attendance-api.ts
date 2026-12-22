import { todayInVietnam, useQuery, type Query } from '@vet/ui'
import type { AttendanceBoard, Chip, DayReason, PersonMonth, QueueRow } from '../types/attendance'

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
  no_credit: { letter: 'K', label: 'Không tính công', box: 'bg-neutral-bg text-neutral' },
  leave: { letter: 'P', label: 'Nghỉ phép', box: 'bg-info-bg text-info' },
  holiday: { letter: 'L', label: 'Ngày lễ', box: 'bg-neutral-bg text-neutral' },
  request: { letter: 'Đ', label: 'Công đơn', box: 'bg-success-bg text-success' },
}
export const CHIP_ORDER: Chip[] = ['late', 'early', 'missing', 'wrong_location', 'no_credit', 'leave', 'holiday', 'request']

export const REASON_LABEL: Record<DayReason, string> = {
  missing: CHIP.missing.label,
  wrong_location: CHIP.wrong_location.label,
}

export const QUEUE_KIND_LABEL: Record<Exclude<QueueRow['kind'], 'day'>, string> = {
  blocked: 'Chấm công chưa xác thực',
  pending: 'Đơn chờ duyệt',
}

const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/

/** The month the board opens on: the one in the address, else this month. */
export const askedMonth = (value: string | null): string => (value && MONTH.test(value) ? value : todayInVietnam().slice(0, 7))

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
