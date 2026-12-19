import { useQuery, type Query } from '@vet/ui'
import type { Absences, EmployeeRow, HrOverviewData, HrRequestRow, HrRequestSummary, PayrollMonths, Upcoming } from '../types/hr'

/** The feature key of every screen of the space. */
export const HR_FEATURE = 'hr.page'

const API = 'vet_hrm.workspace'

/** Server methods of the space (`vet_hrm/workspace.py`). */
export const HR_METHOD = {
  overview: `${API}.overview`,
  requests: `${API}.request_list`,
  requestSummary: `${API}.request_summary`,
  absences: `${API}.absences`,
  upcoming: `${API}.upcoming`,
  payroll: `${API}.payroll_list`,
  employees: `${API}.employee_list`,
} as const

export const HR_PATH = {
  overview: '/hr/overview',
  requests: '/hr/requests',
  payroll: '/hr/payroll',
  employees: '/hr/employees',
} as const

/** A record in the Desk, which the Workspace does not replace: its form, or a list of a DocType. */
export const deskForm = (doctype: 'vet-hr-request' | 'vet-payroll-month' | 'employee', name: string): string =>
  `/desk/${doctype}/${encodeURIComponent(name)}`
export const deskList = (doctype: 'vet-salary-advance', filters: Record<string, string>): string =>
  `/desk/${doctype}?${new URLSearchParams(filters).toString()}`

export const REQUEST_STATUS_LABEL: Record<string, string> = {
  Draft: 'Nháp',
  Pending: 'Chờ duyệt',
  Approved: 'Đã duyệt',
  Rejected: 'Từ chối',
  Cancelled: 'Đã huỷ',
}

export const PAYROLL_STATUS_LABEL: Record<string, string> = {
  Draft: 'Nháp',
  'Công locked': 'Đã chốt công',
  'Inputs ready': 'Đủ dữ liệu',
  'Slips drafted': 'Đã lập phiếu nháp',
  Published: 'Đã công bố',
  Confirmed: 'Đã xác nhận',
  Paid: 'Đã trả',
  Closed: 'Đã đóng',
}

export const EMPLOYEE_STATUS_LABEL: Record<string, string> = {
  Active: 'Đang làm',
  Inactive: 'Không hoạt động',
  Suspended: 'Tạm đình chỉ',
  Left: 'Đã nghỉ',
}

/** The label of a status, or the status itself when the screen does not know it. */
export const statusLabel = (labels: Record<string, string>, status: string): string => labels[status] ?? status

export const useHrOverview = (): Query<HrOverviewData> => useQuery(HR_METHOD.overview, undefined)

export const useHrRequests = (status: string): Query<HrRequestRow[]> =>
  useQuery(HR_METHOD.requests, status ? { status } : undefined, true, { keepPrevious: true })

export const useHrRequestSummary = (): Query<HrRequestSummary> => useQuery(HR_METHOD.requestSummary, undefined)

export const useHrAbsences = (): Query<Absences> => useQuery(HR_METHOD.absences, undefined)

export const useHrUpcoming = (): Query<Upcoming> => useQuery(HR_METHOD.upcoming, undefined)

/** "Dưới 1 ngày", "4 ngày": how long a pending request has waited. */
export const waitedLabel = (days: number): string => (days < 1 ? 'Dưới 1 ngày' : `${days} ngày`)

export const usePayrollMonths = (): Query<PayrollMonths> => useQuery(HR_METHOD.payroll, undefined)

export const useHrEmployees = (status: string, search: string): Query<EmployeeRow[]> =>
  useQuery(HR_METHOD.employees, { status, ...(search ? { search } : {}) }, true, { keepPrevious: true })
