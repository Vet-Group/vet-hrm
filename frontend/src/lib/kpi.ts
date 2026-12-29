import { formatNumber, useQuery, type Query } from '@vet/ui'
import type { KpiPayment, KpiPayments, KpiStatus } from '../types/kpi'

const KPI = 'vet_hrm.payroll.kpi'
export const KPI_METHOD = {
  list: `${KPI}.payments`,
  read: `${KPI}.payment`,
  save: `${KPI}.save_payment`,
  send: `${KPI}.send_payment`,
  approve: `${KPI}.approve_payment`,
  sendBack: `${KPI}.send_back`,
  cancel: `${KPI}.cancel_payment`,
  decideFile: `${KPI}.decide_file`,
  drop: `${KPI}.drop_lines`,
} as const
export const KPI_FILE_URL = `/api/method/${KPI}.download_file`
export const KPI_MISA_URL = `/api/method/${KPI}.download_misa`
export const KPI_PATH = '/hr/kpi'

export const KPI_STATUS: Record<KpiStatus, { label: string; tone: 'neutral' | 'warn' | 'info' | 'success' }> = {
  Draft: { label: 'Đang nhập', tone: 'neutral' },
  Pending: { label: 'Chờ duyệt', tone: 'warn' },
  Approved: { label: 'Chờ trả', tone: 'info' },
  Paid: { label: 'Đã trả', tone: 'success' },
  Cancelled: { label: 'Đã huỷ', tone: 'neutral' },
}

export const useKpiPayments = (): Query<KpiPayments> => useQuery(KPI_METHOD.list, undefined)
export const useKpiPayment = (name: string | null): Query<KpiPayment> => useQuery(KPI_METHOD.read, { name: name ?? '' }, name !== null)

export interface TypedLine {
  employee: string
  kpi: number
  reason: string
}

/** Whole dong, plain or with the thousands apart as Vietnamese or English writes them; anything else is not an amount. */
const AMOUNT = /^(\d+|\d{1,3}(\.\d{3})+|\d{1,3}(,\d{3})+)$/

/** The lines pasted from a sheet or typed: employee id, KPI, then why. `bad` holds the numbers of the lines that cannot be read. */
export function readLines(text: string): { lines: TypedLine[]; bad: number[] } {
  const lines: TypedLine[] = []
  const bad: number[] = []
  text.split(/\r?\n/).forEach((raw, index) => {
    const line = raw.trim()
    if (!line) return
    const [employee = '', amount = '', ...reason] = line.includes('\t') ? line.split('\t').map((part) => part.trim()) : line.split(/\s+/)
    if (!employee || !AMOUNT.test(amount) || Number(amount.replace(/[.,]/g, '')) <= 0) bad.push(index + 1)
    else lines.push({ employee, kpi: Number(amount.replace(/[.,]/g, '')), reason: reason.join(' ').trim() })
  })
  return { lines, bad }
}

/** The same lines as text, to be edited again. */
export const writeLines = (lines: TypedLine[]): string =>
  lines.map((line) => [line.employee, formatNumber(line.kpi), ...(line.reason ? [line.reason] : [])].join('\t')).join('\n')
