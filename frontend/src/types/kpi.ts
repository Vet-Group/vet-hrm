import type { AccountChange } from './payrun'

/** The KPI payments of `vet_hrm.payroll.kpi`. */
export type KpiStatus = 'Draft' | 'Pending' | 'Approved' | 'Paid' | 'Cancelled'

export interface KpiPayments {
  enabled: boolean
  /** The months a payment can be made for: their salary is paid. */
  months: string[]
  payments: { name: string; month: string; pay_date: string; status: KpiStatus; people: number }[]
}

export interface KpiLine {
  employee: string
  employee_name: string
  kpi: number
  tax: number
  net: number
  /** Taxed at 10% per payment, not on the schedule. */
  flat: boolean
  reason: string
  /** '' is still to be paid. */
  state: '' | 'In file' | 'Paid' | 'Dropped'
  paid_on: string | null
  no_bank: boolean
  /** For who reads the bank level, of an approved payment. */
  account_changed?: AccountChange | null
}

export interface KpiPayment {
  name: string
  /** Of this content: the approval names it, so that nothing else is approved. */
  version: string
  month: string
  pay_date: string
  status: KpiStatus
  note: string
  typed_by: string[]
  approved_by: string | null
  /** Why the reader may not approve it, empty when they may. */
  approve_block: '' | 'typed' | 'own' | 'no employee'
  can_pay: boolean
  /** May take the unpaid off an approved payment (HR Manager, the payroll payer); the screen offers them "send back" too,
   *  which the server lets every KPI role do. */
  can_correct: boolean
  file: { id: string; on: string; by: string } | null
  lines: KpiLine[]
}
