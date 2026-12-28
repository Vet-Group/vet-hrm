/** The answers of `vet_hrm/attendance/board.py`: the attendance board of one month and the panel of one person. */

export type Chip = 'holiday' | 'late' | 'early' | 'missing' | 'wrong_location' | 'no_credit' | 'leave' | 'request'
export type DayReason = 'missing' | 'wrong_location'

export interface BoardTotals {
  punch_total: number
  request_total: number
  holiday_credit: number
  manual_extra: number
  /** HR's total when it replaces the days, else null. */
  override_total: number | null
  month_total: number
}

export interface BoardPerson {
  employee: string
  employee_name: string
  /** Null: none set, or the reader may not read employees. */
  department: string | null
  locked: boolean
  blocked: boolean
  /** A month of the Lark Base: its total only, no day rows. */
  from_base: boolean
  totals: BoardTotals
  /** Chips by day of the month ("4": [...]), only days that have any. */
  days: Record<string, Chip[]>
}

interface QueueBase {
  employee: string
  employee_name: string
}

/** What HR must look at: a day of a person, a person whose month holds unverified punches, a request still pending. */
export type QueueRow =
  | (QueueBase & { kind: 'day'; date: string; reasons: DayReason[] })
  | (QueueBase & { kind: 'blocked'; date: null; count: number })
  /** Past working days nobody punched or asked anything on: `count` of them, `date` the first. */
  | (QueueBase & { kind: 'absent'; date: string; count: number })
  | (QueueBase & { kind: 'pending'; date: string; request: string; request_type: string | null; start_at: string; end_at: string })

export interface AttendanceBoard {
  month: string
  people: BoardPerson[]
  queue: QueueRow[]
  locked: boolean
  locked_count: number
  standard_days: number
  /** HR Manager: HR's extra credit and the lock. */
  can_write: boolean
}

export interface PersonRequest {
  /** Null when the person's type is health data the reader may not see. */
  type: string | null
  session: string | null
  cong: number
  /** The day is before the joining date or after the relieving date: the request counts nothing. */
  outside_employment: boolean
}

export interface PersonDay {
  date: string
  morning: number
  afternoon: number
  punch_total: number
  request_cong: number
  day_final: number
  chips: Chip[]
  reasons: DayReason[]
  requests: PersonRequest[]
}

export interface PersonMonth {
  employee: string
  employee_name: string
  month: string
  locked: boolean
  from_base: boolean
  totals: BoardTotals & { day_total: number }
  override: boolean
  adjustment_reason: string | null
  days: PersonDay[]
}
