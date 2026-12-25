/** The answer of `vet_hrm/hr_report.py`: numbers of the company and of its departments, never of one person. */

export type ReportFigure = 'people' | 'joined' | 'left' | 'paid_days' | 'late' | 'early' | 'forgot_out' | 'leave_days' | 'overtime_hours'

/** Null is not known, which is not 0. */
export type ReportFigures = Record<ReportFigure, number | null>

export interface ReportMonth extends ReportFigures {
  month: string
  /** The month is not over yet. */
  running: boolean
}

export interface ReportDepartment extends ReportFigures {
  /** Null: the people without one. */
  department: string | null
}

export interface ReportRequests {
  /** Null: the private types together, for a reader outside HR. */
  request_type: string | null
  approved: number
  pending: number
  rejected: number
}

export type ReportTrait = 'gender' | 'age' | 'seniority' | 'contract' | 'marital' | 'qualification'

/** How many people have a value; null is an empty field. */
export interface ReportCount {
  value: string | null
  count: number
}

export interface HrMonthReport {
  /** The month asked for comes last, after the 11 before it. */
  months: ReportMonth[]
  departments: ReportDepartment[]
  /** The requests that start in the month asked for. */
  requests: ReportRequests[]
  /** The people employed at the end of that month; a trait is null for a reader who may not see it. */
  structure: Record<ReportTrait, ReportCount[] | null>
}
