import type { BankFileCheck, PayrollSheet, PayrunMonth, SheetRow, StatutoryRow } from '../../types/payrun'

/** Fake data only: round numbers that are no one's pay. */
export const row = (over: Partial<SheetRow> = {}): SheetRow => ({
  slip: 'SAL-1',
  employee: 'HR-EMP-1',
  employee_name: 'Nguyen Van Mau',
  department: 'Phong Mau',
  docstatus: 0,
  paid_days: 26,
  insured: 1,
  dependants: 2,
  gross: 1000,
  deductions: 300,
  net: 700,
  previous_net: null,
  net_change: null,
  sums: { income: 1000, insurance: 100, tax: 100, other: 100, taxable: 800, employer: 50 },
  lines: [
    { abbr: 'LTC', label: 'Lương thời gian', amount: 1000, group: 'income' },
    { abbr: 'BHXH', label: 'BHXH', amount: 100, group: 'insurance' },
    { abbr: 'TNCN', label: 'Thuế TNCN', amount: 100, group: 'tax' },
    { abbr: 'TU', label: 'Tạm ứng', amount: 100, group: 'other' },
    { abbr: 'BHXH_DN', label: 'BHXH công ty', amount: 50, group: 'employer' },
  ],
  flags: [],
  ...over,
})

export const sheet = (rows: SheetRow[]): PayrollSheet => ({
  month: '2027-01',
  status: 'Slips drafted',
  rows,
  totals: {
    sums: { income: 3000, insurance: 300, tax: 300, other: 300, taxable: 2400, employer: 150 },
    gross: 3000,
    deductions: 900,
    net: 2100,
    slips: rows.length,
    flags: { new_joiner: 1, leaver: 0, raise: 0, no_bank: 2, no_misa_code: 0, net_changed: 0 },
  },
  missing: [],
})

const STATUSES = ['Draft', 'Công locked', 'Inputs ready', 'Slips drafted', 'Published', 'Confirmed', 'Paid', 'Closed']

export const month = (over: Partial<PayrunMonth> = {}): PayrunMonth => ({
  month: '2027-01',
  status: 'Confirmed',
  parallel: 0,
  company: 'Cong ty Mau',
  slips: 3,
  steps: STATUSES.map((status, index) => ({
    status,
    state: index < 5 ? 'done' : index === 5 ? 'current' : 'todo',
    blockers:
      index === 5
        ? [
            {
              code: 'slips_not_submitted',
              count: 2,
              rows: [
                { id: 'HR-EMP-1', name: 'Nguyen Van Mau' },
                { id: 'HR-EMP-2', name: 'Tran Thi Mau' },
              ],
            },
          ]
        : [],
  })),
  warnings: [],
  failed: null,
  milestones: [
    { key: 'workday_notice_on', date: '2027-01-03', step: 'Công locked', overdue: false },
    { key: 'payslip_notice_on', date: '2027-01-25', step: 'Published', overdue: false },
    { key: 'cutoff_on', date: '2027-01-28', step: 'Confirmed', overdue: true },
    { key: 'pay_on', date: null, step: 'Paid', overdue: false },
  ],
  can_run: true,
  actions: ['submit_slips', 'mark_paid', 'back_to_inputs'],
  can_download_bank_file: false,
  not_transferred: [],
  holds_cancelled: [],
  withheld: [],
  can_download_withheld_file: false,
  ...over,
})

/** A confirmed month whose slips are submitted, for a person who may have its payment file. */
export const payableMonth = (over: Partial<PayrunMonth> = {}): PayrunMonth => {
  const open = month()
  return { ...open, steps: open.steps.map((step) => ({ ...step, blockers: [] })), can_download_bank_file: true, ...over }
}

/** The check of a payment file with nothing to look at. */
export const bankFileCheck = (over: Partial<BankFileCheck> = {}): BankFileCheck => ({
  people: 42,
  with_slip: 42,
  total: 512000000,
  previous_total: 498000000,
  change: 14000000,
  change_percent: 10,
  blockers: [],
  warnings: [],
  ...over,
})

export const rules: StatutoryRow[] = [
  { area: 'pit', code: 'bracket_1', value: 0.05, unit: 'rate', region: null, from: '2026-07-01', through: null, source: 'Law A', upto: 10000000 },
  { area: 'insurance', code: 'BHXH', value: 0.08, unit: 'rate', region: null, from: '2026-01-01', through: '2026-12-31', source: 'Law B', side: 'employee' },
  { area: 'overtime', code: 'coefficient_weekday', value: 1.5, unit: 'multiple', region: null, from: null, through: null, source: 'Law C' },
]
