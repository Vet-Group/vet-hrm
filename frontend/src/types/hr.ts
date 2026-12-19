/** What `vet_hrm/workspace.py` returns: only these fields, no pay, bank or personal data, no amount. */
export interface HrRequestRow {
  name: string
  employee_name: string
  /** null: a health request, whose type only the HR roles see. */
  request_type: string | null
  start_at: string | null
  end_at: string | null
  status: string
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
