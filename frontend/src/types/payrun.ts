/** The answers of `vet_hrm/payroll/payrun.py`: the stepper of a month, its sheet and the statutory rules. */

/** A row a problem opens: an employee, or the month itself. */
/** Who last changed a bank account since the last recorded pay, and when: never the account. */
export interface AccountChange {
  on: string
  by: string
}

export interface PayrunRow {
  id: string
  name: string
  /** Days of annual leave left, for `leaver_with_leave_left`. */
  days?: number
  account_changed?: AccountChange | null
}

/** Who is still to be paid. */
export interface UnpaidRow extends PayrunRow {
  reason: string
  /** HR withholds their pay, also when `reason` names something else: HR Manager releases the hold first. */
  withheld?: boolean
  /** The submitted leaver statement that holds their slip, for HR Manager and the payroll payer. */
  statement?: string | null
  /** A leaver statement recorded as paying them was cancelled since: they may have the money. */
  statement_cancelled?: boolean
}

/** A problem and the rows it opens: `count` is the number of `rows`. */
export interface PayrunProblem {
  code: string
  count: number
  rows: PayrunRow[]
}

export interface PayrunStep {
  status: string
  state: 'done' | 'current' | 'todo'
  /** Only the current step holds blockers. */
  blockers: PayrunProblem[]
}

export interface PayrunMilestone {
  key: 'workday_notice_on' | 'payslip_notice_on' | 'cutoff_on' | 'pay_on'
  date: string | null
  /** The status the date is due by. */
  step: string
  overdue: boolean
}

export interface PayrunMonth {
  month: string
  status: string
  parallel: number
  company: string
  /** Slips of the month, not cancelled: the rows of its sheet. */
  slips: number
  steps: PayrunStep[]
  warnings: PayrunProblem[]
  /** What a background step that failed wrote to the month's report, in the server's words. */
  failed: string | null
  milestones: PayrunMilestone[]
  /** Whether the person may start the steps and edit the dates (HR Manager). */
  can_run: boolean
  /** The steps of `vet_hrm.payroll.run` the person may start in this status: `mark_paid` for the payroll payer, the others for HR Manager. */
  actions: string[]
  /** Whether the month is confirmed, paid or closed and the person may make and record the payment (the payroll payer). HR Manager, `can_run`, still reads the check and who is left. */
  can_download_bank_file: boolean
  /** Who of a confirmed, paid or closed month is still to be paid; null for a paid month that did not record who was. */
  unpaid: UnpaidRow[] | null
  /** The bank file downloaded and not yet decided. `changed`: whose slip was cancelled or amended since. */
  file: { id: string; on: string; by: string; employees: string[]; changed: string[] } | null
}

/** The answer of `vet_hrm.payroll.run.bank_file_check`: people by name, never an account or the pay of one of them. */
export interface BankFileCheck {
  /** Who has a row in the file, of the `with_slip` people with a submitted slip, and their net pay in all. */
  people: number
  with_slip: number
  total: number
  /** The file of the month before by the same rules; null when there is none the reader may compare with. */
  previous_total: number | null
  change: number | null
  /** From how many percent a net pay that moved is listed. */
  change_percent: number
  /** Who has no row until HR fixes it. */
  blockers: PayrunProblem[]
  /** What stops nothing. A `shared_account` is one entry for each account, so the code can come more than once. */
  warnings: PayrunProblem[]
}

export type SheetGroup = 'income' | 'insurance' | 'tax' | 'other' | 'taxable' | 'employer'

export interface SheetLine {
  abbr: string
  label: string
  amount: number
  group: SheetGroup
}

export interface SheetRow {
  slip: string
  employee: string
  employee_name: string
  department: string | null
  /** 0 a draft, 1 submitted. */
  docstatus: number
  paid_days: number
  insured: number
  dependants: number
  gross: number
  deductions: number
  net: number
  /** The person's net pay in the submitted slips of the month before; null when there is none to compare. */
  previous_net: number | null
  net_change: number | null
  sums: Record<SheetGroup, number>
  lines: SheetLine[]
  flags: string[]
}

export interface PayrollSheet {
  month: string
  status: string
  rows: SheetRow[]
  totals: {
    sums: Record<SheetGroup, number>
    gross: number
    deductions: number
    net: number
    slips: number
    flags: Record<string, number>
  }
  /** Who had a submitted slip the month before, is still employed and has none in this month. */
  missing: PayrunRow[]
}

export interface StatutoryRow {
  area: 'pit' | 'insurance' | 'overtime' | 'policy'
  code: string
  value: number | string | null
  unit: 'vnd' | 'rate' | 'multiple' | 'hours' | 'text'
  region: number | null
  from: string | null
  through: string | null
  source: string
  /** A bracket's upper bound (null: the last bracket). */
  upto?: number | null
  side?: 'employee' | 'employer'
}
