import { useEffect, useEffectEvent, useState } from 'react'
import { formatDate, formatNumber, formatServerDayTime, hasFeature, todayInVietnam, useBoot, useQuery, type Query } from '@vet/ui'
import type {
  LinkOptions,
  ManagerOptions,
  Absences,
  DayOffer,
  EmployeeHistory,
  EmployeeList,
  HrRequestFilter,
  HrRequestFilters,
  HrRequestRow,
  HrRequestSummary,
  HrToday,
  LeaveToSubmit,
  MyCalendar,
  MyIncome,
  MyDirectLeaves,
  MyLeave,
  MyPayslips,
  MyRequests,
  MyDay,
  MyWorkdayMonth,
  MyWorkdays,
  PayrollMonths,
  PortalHome,
  Presence,
  RequestPreview,
  RequestDetail,
  RequestTypes,
  RequestsToDecide,
  TeamCalendar,
  Upcoming,
} from '../types/hr'

/** The feature key of the HR screens (HR roles and the board). */
export const HR_FEATURE = 'hr.page'
/** The feature key of a person's own screens: every role that files or decides a request. */
export const HR_SELF_FEATURE = 'hr.self'
/** The feature key of HR's actions: file on behalf, post leave, the masters in the Desk. */
export const HR_OPS_FEATURE = 'hr.ops'
/** The pay screens (Kỳ lương, Bảng lương, the statutory rules): HR, the board and accounting (payroll readers and the payer). */
export const HR_PAY_FEATURE = 'hr.pay'
/** The KPI pay screen: HR Manager, the payer and the accounting payroll readers, as `payroll/kpi.py` lets in. */
export const HR_KPI_FEATURE = 'hr.kpi'

const API = 'vet_hrm.workspace'

/** Server methods of the space (`vet_hrm/workspace.py`). */
export const HR_METHOD = {
  today: `${API}.today`,
  requests: `${API}.request_list`,
  requestSummary: `${API}.request_summary`,
  requestFilters: `${API}.request_filters`,
  absences: `${API}.absences`,
  presence: 'vet_hrm.attendance.presence.today',
  upcoming: `${API}.upcoming`,
  payroll: `${API}.payroll_list`,
  employees: `${API}.employee_list`,
  employeeHistory: 'vet_hrm.staff_history.employee_history',
} as const

/** Linking an account to a joiner (`vet_hrm/identity.py`): HR Manager only. */
export const LINK_METHOD = {
  options: 'vet_hrm.identity.link_options',
  link: 'vet_hrm.identity.link_account',
} as const

/** The direct manager of a person (`vet_hrm/managers.py`): HR's roles only. */
export const MANAGER_METHOD = {
  options: 'vet_hrm.managers.manager_options',
  set: 'vet_hrm.managers.set_manager',
} as const

const SELF = 'vet_hrm.requests.self_service'
const APPROVAL = 'vet_hrm.requests.approval'

/** Server methods of the request screens (`vet_hrm/requests/self_service.py`, `approval.py`). */
export const REQUEST_METHOD = {
  mine: `${SELF}.my_requests`,
  types: `${SELF}.request_types`,
  detail: `${SELF}.request_detail`,
  file: `${SELF}.file_request`,
  fileAdvance: `${SELF}.file_advance`,
  decide: `${SELF}.decide`,
  approveMany: `${SELF}.approve_many`,
  waitingOnMe: `${SELF}.waiting_on_me`,
  leaveToSubmit: `${SELF}.leave_to_submit`,
  submitLeave: `${SELF}.submit_leave`,
  cancel: `${APPROVAL}.cancel`,
} as const

/** Who is away in a month (`vet_hrm/requests/team_calendar.py`): for HR and the direct managers, refused to anyone else. */
export const TEAM_CALENDAR_METHOD = 'vet_hrm.requests.team_calendar.month_absences'

const SELF_2026 = 'vet_hrm.self_2026'

/** Server methods of a person's 2026 history (`vet_hrm/self_2026.py`): each reads the session user's own Employee only. */
export const SELF_2026_METHOD = {
  workdays: `${SELF_2026}.workdays`,
  directLeaves: `${SELF_2026}.direct_leaves`,
  payslips: `${SELF_2026}.payslips`,
} as const

const PORTAL = 'vet_hrm.portal'

/** Server methods of the employee portal (`vet_hrm/portal.py`): each is for the session user's own Employee. */
export const PORTAL_METHOD = {
  home: `${PORTAL}.my_home`,
  punch: `${PORTAL}.my_punch`,
  reminders: `${PORTAL}.my_reminders`,
  workday: `${PORTAL}.my_workday`,
  day: `${PORTAL}.my_day`,
  leave: `${PORTAL}.my_leave`,
  calendar: `${PORTAL}.my_calendar`,
  preview: `${PORTAL}.my_request_preview`,
  consent: 'vet_hrm.checkin.give_consent',
} as const

const CONFIRM = 'vet_hrm.confirm'

/** Server methods of the confirmation of a month and of a payslip (`vet_hrm/confirm.py`): each is for the session user's own Employee. */
export const CONFIRM_METHOD = {
  payslips: `${CONFIRM}.my_payslips`,
  confirmWorkday: `${CONFIRM}.my_confirm_workday`,
  confirmPayslip: `${CONFIRM}.my_confirm_payslip`,
  complaint: `${CONFIRM}.my_file_complaint`,
} as const

/** The short text where the annual leave of the year is not opened in ERP yet: a dash in place of the number, never 0. */
export const LEAVE_NOT_OPENED = 'Chưa có · tự cộng theo tháng'

export const HR_PATH = {
  overview: '/hr/overview',
  requests: '/hr/requests',
  teamCalendar: '/hr/team-calendar',
  payroll: '/hr/payroll',
  employees: '/hr/employees',
  myHome: '/hr/my/home',
  myDays: '/hr/my/cong',
  myLeave: '/hr/my/leave',
  myRequests: '/hr/my/requests',
  myIncome: '/hr/my/thu-nhap',
  myTeam: '/hr/my/team',
  toDecide: '/hr/my/duyet',
  newRequest: '/hr/my/requests/new',
  fileOnBehalf: '/hr/requests/new',
  leaveToSubmit: '/hr/requests/to-submit',
  settings: '/hr/settings',
} as const

/** The request form with a leave on annual leave chosen (`SHORT_LEAVE` of `vet_hrm/requests/rules.py`); the person may still change the type. */
export const newLeavePath = `${HR_PATH.newRequest}?${new URLSearchParams({ type: 'Nghỉ phép (≤ 3 ngày)' })}`

/** The request form opened on what a day needs: its type, day, session and whether it takes annual leave. */
export const dayRequestPath = (day: string, { type, session, annual }: Pick<DayOffer, 'type' | 'session' | 'annual'>): string =>
  `${HR_PATH.newRequest}?${new URLSearchParams({ type, day, session, ...(annual ? { annual: '1' } : {}) })}`

/** The request form opened on an explanation of a day (`EXPLANATION` of `vet_hrm/requests/rules.py`): the person could not punch in. */
export const explainDayPath = (day: string): string => `${HR_PATH.newRequest}?${new URLSearchParams({ type: 'Giải trình công', day })}`

/** The page of one request: the requester's own, or the page its deciders and HR open. */
export const requestPath = (name: string, mine: boolean): string => `/hr/${mine ? 'my/' : ''}requests/${encodeURIComponent(name)}`

/** A record in the Desk, which the Workspace does not replace: its form, or a list of a DocType. */
export const deskForm = (doctype: 'vet-hr-request' | 'vet-salary-advance' | 'vet-payroll-month' | 'employee' | 'leave-application' | 'salary-structure-assignment', name: string): string =>
  `/desk/${doctype}/${encodeURIComponent(name)}`
/** A new salary row of an employee in the Desk: its form takes the fields of the address. */
export const newPayRow = (employee: string): string => `/desk/salary-structure-assignment/new?${new URLSearchParams({ employee }).toString()}`
/** A new Employee Transfer in the Desk: hrms' own document that changes the position and writes the history row. */
export const newTransfer = (employee: string): string => `/desk/employee-transfer/new?${new URLSearchParams({ employee }).toString()}`
export const deskList = (doctype: 'vet-salary-advance' | 'employee-grievance', filters: Record<string, string>): string =>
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
  'Closed by Lark': 'Đã đóng qua Lark',
}

export const EMPLOYEE_STATUS_LABEL: Record<string, string> = {
  Active: 'Đang làm',
  Inactive: 'Không hoạt động',
  Suspended: 'Tạm đình chỉ',
  Left: 'Đã nghỉ',
}

/** The label of a status, or the status itself when the screen does not know it. */
export const statusLabel = (labels: Record<string, string>, status: string): string => labels[status] ?? status

export const useHrToday = (): Query<HrToday> => useQuery(HR_METHOD.today, undefined)

/** The rows a page of "Đơn từ" adds. */
export const REQUEST_PAGE = 50

/** The filters beside the status, as `request_list` and `request_summary` take them. */
const narrowed = ({ type, department, name }: HrRequestFilter) => ({
  ...(type ? { request_type: type } : {}),
  ...(department ? { department } : {}),
  ...(name ? { search: name } : {}),
})

export const useHrRequests = (filter: HrRequestFilter, pages: number): Query<HrRequestRow[]> =>
  useQuery(HR_METHOD.requests, { ...(filter.status ? { status: filter.status } : {}), ...narrowed(filter), limit: REQUEST_PAGE, pages }, true, { keepPrevious: true })

/** The counts of the requests under the filters beside the status. */
export const useHrRequestSummary = (filter: HrRequestFilter): Query<HrRequestSummary> =>
  useQuery(HR_METHOD.requestSummary, narrowed(filter), true, { keepPrevious: true })

export const useRequestsToDecide = (): Query<RequestsToDecide> => useQuery(REQUEST_METHOD.waitingOnMe, undefined)

export const useHrRequestFilters = (): Query<HrRequestFilters> => useQuery(HR_METHOD.requestFilters, undefined)

export const useHrAbsences = (): Query<Absences> => useQuery(HR_METHOD.absences, undefined)

/** Who is at work today, read again each minute while the page is on screen; coming back to it reads it too (SWR). */
export function useHrPresence(): Query<Presence> {
  const query = useQuery<Presence>(HR_METHOD.presence, undefined)
  const again = useEffectEvent(() => {
    if (document.visibilityState !== 'hidden') query.reload()
  })
  useEffect(() => {
    const timer = setInterval(() => again(), 60_000)
    return () => clearInterval(timer)
  }, [])
  return query
}

export const useHrUpcoming = (): Query<Upcoming> => useQuery(HR_METHOD.upcoming, undefined)
export const useLinkOptions = (employee: string): Query<LinkOptions> => useQuery(LINK_METHOD.options, { employee })

/** "Dưới 1 ngày", "4 ngày": how long a pending request has waited. */
export const waitedLabel = (days: number): string => (days < 1 ? 'Dưới 1 ngày' : `${days} ngày`)

export const usePayrollMonths = (): Query<PayrollMonths> => useQuery(HR_METHOD.payroll, undefined)

export const useHrEmployees = (status: string, search: string, noManager = false): Query<EmployeeList> =>
  useQuery(HR_METHOD.employees, { status, ...(search ? { search } : {}), ...(noManager ? { no_manager: 1 } : {}) }, true, { keepPrevious: true })

export const useManagerOptions = (employee: string): Query<ManagerOptions> => useQuery(MANAGER_METHOD.options, { employee })

export const useEmployeeHistory = (employee: string | null): Query<EmployeeHistory> =>
  useQuery(HR_METHOD.employeeHistory, { employee: employee ?? '' }, employee !== null)

/** Whether the person works HR's actions (`hr.ops`): file on behalf, post leave, the Desk masters. */
export const useHrOps = (): boolean => hasFeature(useBoot().data, HR_OPS_FEATURE)

/** Whether the person opens HR's own screens (`hr.page`), the attendance board among them. */
export const useHrPage = (): boolean => hasFeature(useBoot().data, HR_FEATURE)

/** All the person's own requests; `status` picks one status on the server. */
export const useMyRequests = (status: string | null = null): Query<MyRequests> =>
  useQuery(REQUEST_METHOD.mine, status ? { status } : undefined)

export const useMyWorkdays = (year: string): Query<MyWorkdays> => useQuery(SELF_2026_METHOD.workdays, { year })

export const useMyDirectLeaves = (): Query<MyDirectLeaves> => useQuery(SELF_2026_METHOD.directLeaves, undefined)

export const useMyHome = (): Query<PortalHome> => useQuery(PORTAL_METHOD.home, undefined)

export const useMyDays = (month: string | null): Query<MyWorkdayMonth> =>
  useQuery(PORTAL_METHOD.workday, month ? { month } : undefined, true, { keepPrevious: true })

export const useMyDay = (date: string): Query<MyDay> => useQuery(PORTAL_METHOD.day, { date })

export const useMyLeave = (year: string | null): Query<MyLeave> =>
  useQuery(PORTAL_METHOD.leave, year ? { year } : undefined, true, { keepPrevious: true })

/** The holidays, half Saturdays and own requests between two days (at most 92). */
export const useMyCalendar = (from: string, to: string): Query<MyCalendar> => useQuery(PORTAL_METHOD.calendar, { from_date: from, to_date: to })

/** How long the values of a request stand still before the server is asked about them. */
const PREVIEW_DELAY_MS = 300

/** A year still being typed (0002, 0202) is no date to ask about: requests are for this year and the ones beside it. */
const nearThisYear = (at: unknown): boolean => Math.abs(Number(String(at).slice(0, 4)) - Number(todayInVietnam().slice(0, 4))) <= 1

/** What a request would count, asked once its dates are chosen (`params` null: nothing to ask yet). Until the server
 *  answers for these very values the query is `loading`, with the answer before them. */
export function useRequestPreview(params: Record<string, unknown> | null): Query<RequestPreview> {
  const wanted = params && nearThisYear(params.start_at) && nearThisYear(params.end_at) ? JSON.stringify(params) : null
  const [asked, setAsked] = useState<string | null>(null)
  useEffect(() => {
    const timer = setTimeout(() => setAsked(wanted), PREVIEW_DELAY_MS)
    return () => clearTimeout(timer)
  }, [wanted])
  const query = useQuery<RequestPreview>(PORTAL_METHOD.preview, asked ? (JSON.parse(asked) as Record<string, unknown>) : undefined, asked !== null, { keepPrevious: true })
  return wanted ? { ...query, loading: query.loading || asked !== wanted } : { ...query, data: null, loading: false }
}

export const useMyIncome = (): Query<MyIncome> => useQuery(CONFIRM_METHOD.payslips, undefined)

export const useMyPayslips = (): Query<MyPayslips> => useQuery(SELF_2026_METHOD.payslips, undefined)

/** "Tháng 03/2026" from "2026-03". */
export const monthLabel = (month: string): string => `Tháng ${month.slice(5, 7)}/${month.slice(0, 4)}`

/** The same month inside a sentence: "tháng 03/2026". */
export const monthInText = (month: string): string => monthLabel(month).toLowerCase()

export const useRequestTypes = (employee: string | null, enabled = true): Query<RequestTypes> =>
  useQuery(REQUEST_METHOD.types, employee ? { employee } : undefined, enabled)

export const useRequestDetail = (name: string): Query<RequestDetail> => useQuery(REQUEST_METHOD.detail, { name })

export const useTeamCalendar = (month: string, department: string): Query<TeamCalendar> =>
  useQuery(TEAM_CALENDAR_METHOD, { month, ...(department ? { department } : {}) }, true, { keepPrevious: true })

export const useLeaveToSubmit = (): Query<LeaveToSubmit[]> => useQuery(REQUEST_METHOD.leaveToSubmit, undefined)

/** The steps of an approval chain as people say them. */
export const STEP_LABEL: Record<string, string> = {
  'Quản lý trực tiếp': 'Quản lý trực tiếp',
  HCNS: 'HR',
  CEO: 'Ban giám đốc',
}

export const stepLabel = (step: string): string => STEP_LABEL[step] ?? step

/** "Chờ Quản lý trực tiếp (Tên)", "Chờ HR": where a pending request waits. */
export const waitingLabel = (step: string | null | undefined, approver: string | null | undefined): string =>
  step ? `Chờ ${stepLabel(step)}${approver ? ` (${approver})` : ''}` : statusLabel(REQUEST_STATUS_LABEL, 'Pending')

/** The label of a request whose type the reader may not know. */
export const PRIVATE_LABEL = 'Đơn riêng tư'

const WHOLE_DAY = /^(\d{4}-\d{2}-\d{2})( 00:00:00(\.0+)?)?$/
const END_OF_DAY = /^(\d{4}-\d{2}-\d{2}) 23:59:59(\.\d+)?$/

/** "Banner × 2, Mockup × 1": the items of a designer overtime request. */
export const itemsText = (items: { item: string; quantity: number }[]): string => items.map((row) => `${row.item} × ${formatNumber(row.quantity)}`).join(', ')

/**
 * When a request runs, in Vietnam time: days alone for whole days ("05/01/2027", "05/01/2027 – 07/01/2027"), else
 * the times ("04/01/2027 07:30 – 11:30", or one time when both are the same, as in a half day copied from Lark),
 * and the session after a dot.
 */
export function spanText(start: string | null | undefined, end: string | null | undefined, session?: string | null): string {
  if (!start) return '—'
  const tail = session ? ` · ${session}` : ''
  const startDay = WHOLE_DAY.exec(start)?.[1]
  const endDay = end ? (END_OF_DAY.exec(end)?.[1] ?? WHOLE_DAY.exec(end)?.[1]) : startDay
  if (startDay && endDay) return `${formatDate(startDay)}${endDay === startDay ? '' : ` – ${formatDate(endDay)}`}${tail}`
  const from = formatServerDayTime(start)
  const to = end ? formatServerDayTime(end) : from
  if (to === from) return `${from}${tail}`
  const sameDay = from.slice(0, 10) === to.slice(0, 10)
  return `${from} – ${sameDay ? to.slice(11) : to}${tail}`
}
