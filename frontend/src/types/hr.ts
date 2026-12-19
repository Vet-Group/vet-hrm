/** What `vet_hrm/workspace.py` returns: only these fields, no pay, bank or personal data, no amount. */
export interface HrRequestRow {
  name: string
  employee_name: string
  /** null: a health request, whose type only the HR roles see. */
  request_type: string | null
  start_at: string | null
  end_at: string | null
  status: string
  /** Whole days a Pending request has waited since it was made; null for any other status. */
  waiting_days: number | null
  /** A Pending request that waited longer than the summary's `overdue_days`. */
  overdue: boolean
}

/** One approved absence: the type is null for a health leave the person may not see the type of. */
export interface AbsenceRow {
  name: string
  employee_name: string
  request_type: string | null
  start_at: string
  end_at: string
}

export interface Absences {
  today: AbsenceRow[]
  /** Starting tomorrow or in the next 7 days. */
  upcoming: AbsenceRow[]
}

/** One employee with a date coming up: no pay, bank or personal field, no birthday. */
export interface UpcomingRow {
  name: string
  employee_name: string
  department: string | null
  /** The date of the item (end of probation, end of contract, joining day). */
  date: string
  /** Days from today to `date`; negative for a joiner who started earlier this month. */
  days: number
}

export interface Upcoming {
  /** Probation that ends in the next 30 days and is not confirmed yet. */
  probation: UpcomingRow[]
  /** Contracts that end in the next 45 days. */
  contract: UpcomingRow[]
  /** Joined this month, or joining in the next 14 days. */
  joiners: UpcomingRow[]
}

export interface HrRequestSummary {
  by_status: Record<string, number>
  /** Pending requests by type; type null is the one bucket of every health type for a person who may not see them. */
  pending_by_type: { request_type: string | null; n: number }[]
  overdue_days: number
  pending_overdue: number
  oldest_pending_days: number | null
}

export interface PayrollMonthRow {
  name: string
  month: string
  status: string
}

export interface PayrollMonths {
  rows: PayrollMonthRow[]
  /** How many months are in each status. */
  by_status: Record<string, number>
}

export interface EmployeeRow {
  name: string
  employee_name: string
  department: string | null
  designation: string | null
  status: string
  date_of_joining: string | null
}

/** A count is null where the person may not read the DocType. */
export interface HrOverviewData {
  requests_pending: number | null
  advances_pending: number | null
  employees_active: number | null
  latest_payroll_month: Pick<PayrollMonthRow, 'name' | 'month' | 'status'> | null
}
