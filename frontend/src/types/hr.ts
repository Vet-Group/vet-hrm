/** What `vet_hrm/workspace.py` returns: only these fields, no pay, bank or personal data, no amount. */
export interface HrRequestRow {
  name: string
  employee_name: string
  /** null: a health request, whose type only the HR roles see. */
  request_type: string | null
  start_at: string | null
  end_at: string | null
  /** The half of the day; null for whole days. */
  session: string | null
  status: string
  /** Whole days a Pending request has waited since it was made; null for any other status. */
  waiting_days: number | null
  /** A Pending request that waited longer than the summary's `overdue_days`. */
  overdue: boolean
  /** The person may approve it now, together with others, without opening it. */
  can_bulk: boolean
  /** Of a row with `can_bulk` only, for the question before the approval. */
  uses_annual_leave?: boolean
  reason?: string | null
  /** Designer overtime only. */
  items?: DesignItem[]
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

/** One person of a group of "Chấm công hôm nay"; the department is null for who may not read employees. */
export interface PresencePerson {
  employee: string
  employee_name: string
  department: string | null
}

/** The figures of a working day (`vet_hrm/attendance/presence.py`). */
export interface PresenceOpen {
  now: string
  state: 'open'
  /** Who has to punch today: `punched`, `waiting` (not late yet) and the rows of `missing`. */
  expected: number
  punched: number
  waiting: number
  /** On leave, or with an approved request, for the whole day, and no punch today; not in `expected`. */
  away: number
  /** "07:30" while the day has not started. */
  starts_at: string | null
  /** After the time allowed, without an approved request; `no_credit`: so late that the session earns nothing. */
  late: (PresencePerson & { time: string; no_credit: boolean })[]
  /** Punched, but the first punch is not an arrival of the session the person starts with. */
  no_in: (PresencePerson & { time: string })[]
  missing: (PresencePerson & { late_request: boolean; uncounted_punch: boolean })[]
}

/** Who is at work today, or why there is nothing to count. */
export type Presence = PresenceOpen | { now: string; state: 'sunday' | 'holiday' | 'closed'; holiday: string | null }

/** One employee with a date coming up: no pay, bank or personal field, no birthday. */
export interface UpcomingRow {
  name: string
  employee_name: string
  department: string | null
  /** The date of the item (end of probation, end of contract, last working day, joining day); null: a fixed-term or trial contract without its end date. */
  date: string | null
  /** Days from today to `date`; negative once it has passed. */
  days: number | null
  /** Family deductions only: how many dependants of the person end on `date`. */
  count?: number
  /** Annual leave to check only: why the last night left the person to HR, and whether a Leave Adjustment of this year exists. */
  reason?: 'errors' | 'year_closed' | 'open_again' | 'added_by_hand' | 'more_than_earned' | 'short_by_hr'
  adjusted?: boolean
  /** For HR Manager, on `joiners` and `no_account`: no account is linked yet. */
  no_account?: boolean
}

/** What the preview of linking an account shows (`vet_hrm.identity.link_options`). */
export interface LinkOptions {
  employee: {
    employee: string
    employee_number: string
    employee_name: string
    department: string
    date_of_joining: string
    company_email: string
  }
  /** The account of an e-mail of the profile; null when HR cannot link it, and `problem` says why. */
  account: { user: string; full_name: string; matched: 'company' | 'personal' } | null
  problem: string | null
}

/** The groups of "Hạn sắp tới"; null: the person may not read that part. */
export interface Upcoming {
  /** Probation that ends in the next 30 days and is not confirmed yet. */
  probation: UpcomingRow[] | null
  /** The newest contract of a person, when it ends in the next 45 days, ended in the last 30 or lacks its end date. */
  contract: UpcomingRow[] | null
  /** Who works already without any contract on file; `date` is the joining day. */
  no_contract: UpcomingRow[] | null
  /** Who joined before this month and still has no account; `date` is the joining day. Empty for all but HR Manager. */
  no_account: UpcomingRow[] | null
  /** Past the last working day while the profile is still active. */
  left_active: UpcomingRow[] | null
  /** Whose annual leave the last nightly run left to HR; without a date. */
  leave_check: UpcomingRow[] | null
  /** Family deductions that end this month or the next: one row per person and day, nothing of the dependant. */
  dependants: UpcomingRow[] | null
  /** Joined this month, or joining in the next 14 days. */
  joiners: UpcomingRow[] | null
}

/** One piece of work that waits (`vet_hrm.workspace.today`), with the count of the screen or panel it opens. */
export type TodayWork = { count: number; urgent: boolean } & (
  | { key: 'requests'; overdue: number; overdue_days: number; oldest_days: number }
  /** People with unverified punches in an open month. */
  | { key: 'attendance'; month: string }
  /** The queue of an open month's attendance board; `unverified` of its rows are the people of `attendance`. */
  | { key: 'board_queue'; month: string; unverified: number }
  /** `days`: past the last working day, of who has waited longest. */
  | { key: 'left_active'; days: number }
  | { key: 'no_contract' | 'leave_check' | 'no_manager' }
  /** `days`: to the next one that ends; null when all have ended or lack the date. */
  | { key: 'contract'; ended: number; no_end: number; days: number | null }
  | { key: 'probation'; days: number }
  | { key: 'no_bank' | 'no_misa_code'; month: string }
  | { key: 'holiday_list'; year: number }
  | { key: 'leave_to_submit'; from_date: string }
  /** Nobody can punch in: the office's registration or the switch of HR Settings is off. */
  /** `office_network`: people punched in today and none of them through the office network. */
  | { key: 'complaints' | 'advances' | 'checkin_closed' | 'office_network' }
)

export interface HrToday {
  /** The urgent ones first. */
  work: TodayWork[]
  /** The parts the server could not read: what they hold is missing from `work`. */
  failed: string[]
}

/** What came of approving several requests at once: each name asked for, and one sentence for them all. */
export interface RequestsApproval {
  /** `reason`: why it was not approved, null when it was. */
  results: { name: string; approved: boolean; reason: string | null }[]
  message: string
}

/** `self_service.waiting_on_me`: the requests the person may decide now, oldest first. */
export interface RequestsToDecide {
  rows: HrRequestRow[]
  /** There are more than the rows. */
  more: boolean
}

/** What "Đơn từ" is narrowed to; an empty text is no filter. */
export interface HrRequestFilter {
  status: string
  type: string
  department: string
  /** A text in the employee's name. */
  name: string
}

/** The choices of the filters: health types for HR only, departments of the requests the reader may read. */
export interface HrRequestFilters {
  types: string[]
  departments: string[]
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

/** `total`: how many match; `rows` holds the first of them (null: the reader may not count). */
export interface EmployeeList {
  rows: EmployeeRow[]
  total: number | null
}

export interface EmployeeRow {
  name: string
  employee_name: string
  department: string | null
  designation: string | null
  status: string
  date_of_joining: string | null
  manager_name: string | null
}

/** A person who may be named as direct manager (`vet_hrm/managers.py`). */
export interface ManagerCandidate {
  name: string
  employee_name: string
  department: string | null
  /** Without an account of ERP nobody can decide a request. */
  has_account: boolean
}

/** `vet_hrm.managers.manager_options`: an empty `manager` is none. */
export interface ManagerOptions {
  manager: string
  manager_name: string
  /** Who gets the requests instead of the manager, by the leave approver on the profile; empty: nobody. */
  other_approver: string
  people: ManagerCandidate[]
}

/** One person's history (`vet_hrm.staff_history.employee_history`), newest first. */
export interface EmployeeHistory {
  employee: string
  employee_name: string
  positions: PositionRow[]
  /** null: the reader may not read pay, whether or not there is any. */
  pay: PayRow[] | null
  /** The last day a change of position is made in the Lark Base; null after it. */
  positions_lark_until: string | null
  /** The same for a change of pay; null too when `pay` is. */
  pay_lark_until: string | null
}

export interface PositionRow {
  from_date: string | null
  to_date: string | null
  department: string | null
  designation: string | null
  branch: string | null
  /** Starts after today. */
  upcoming: boolean
}

export type PayField =
  | 'base'
  | 'custom_vn_si_base'
  | 'custom_vn_lunch'
  | 'custom_vn_childcare'
  | 'custom_vn_housing'
  | 'custom_vn_other_allowance'
  | 'custom_vn_responsibility'

/** One submitted Salary Structure Assignment. */
export type PayRow = { name: string; from_date: string; to_date: string | null; upcoming: boolean } & Record<PayField, number | null>

/** One row of "Đơn từ của tôi" (`vet_hrm.requests.self_service.my_requests`): a request or an advance, never an amount. */
export interface MyRequestRow {
  doctype: 'VET HR Request' | 'VET Salary Advance'
  name: string
  /** The request type, or the kind of an advance. */
  label: string
  session: string | null
  start: string | null
  end: string | null
  status: string
  /** The step a pending request waits on ("Quản lý trực tiếp", "HCNS", "CEO"); null for an advance. */
  waiting_on: string | null
  /** The direct manager the first step waits on, when one is named. */
  approver_name: string | null
  /** The step a pending request waits on, of how many; null when it waits on none. */
  progress?: { step: number; steps: number } | null
  creation: string
}

export interface MyRequests {
  /** false: the login is not bound to an Employee, so there is nothing to list or file. */
  employee: boolean
  rows: MyRequestRow[]
}

export interface RequestType {
  name: string
  request_group: string
  target_doctype: 'VET HR Request' | 'Leave Application'
  may_use_annual_leave: 0 | 1
  is_health: 0 | 1
  is_overtime: 0 | 1
  steps: string[]
  /** The steps when the request takes annual leave, where they differ (a late arrival or an early leave adds HR). */
  steps_with_annual_leave: string[] | null
  /** A late arrival or an early leave: one day and one session (morning or afternoon). */
  at_one_time: boolean
  /** The most leave days the type takes, where it has a limit (0.5: one day, one session). */
  max_days: number | null
  /** The công of a type that counts less than a full day per request: one day of it names its session. Else null. */
  part_day_cong: number | null
  /** Designer overtime: the request lists items and quantities. */
  has_items: boolean
}

export interface RequestTypes {
  employee: string
  employee_name: string
  /** The direct manager of the first step; null: HR decides it. */
  manager_name: string | null
  types: RequestType[]
  advance_kinds: string[]
  /** The names of the items designer overtime may list (no price). */
  design_items: string[]
  /** The types this employee filed last, newest first: the short cuts over the list. */
  recent?: string[]
  /** The types the company files most, the most filed first (no health type). */
  common?: string[]
}

export interface DesignItem {
  item: string
  quantity: number
}

export interface RequestStep {
  step: string
  state: 'done' | 'current' | 'next'
}

export interface RequestEvent {
  action: 'created' | 'sent' | 'approved' | 'rejected' | 'cancelled'
  step?: string | null
  by: string | null
  at: string | null
  note?: string | null
}

/** Where a request stands among those that wait on the reader, oldest first. */
export interface RequestQueue {
  position: number
  total: number
  previous: string | null
  next: string | null
}

/** One absence of a colleague in the weeks around a request: never its type, its reason or its name. The days are cut to the days shown. */
export interface TeamAbsence {
  employee_name: string
  from: string
  to: string
  /** The half of the day, only for an absence of one day that is no Saturday: there it would tell a paid leave from a sick one. */
  session: 'Sáng' | 'Chiều' | null
  status: 'Pending' | 'Approved'
}

/** Who else of the requester's team is away in the weeks around an absence. */
export interface RequestTeam {
  /** The days shown: the weeks around the request, 14 days at most. */
  from: string
  to: string
  /** The people of the team, the requester among them. */
  size: number
  /** There are more absences than `away` lists. */
  more: boolean
  away: TeamAbsence[]
}

/** A month of who is away (`team_calendar.month_absences`): HR's view of everyone or a department, or a direct manager's team. */
export interface TeamCalendar {
  month: string
  /** The months the reader may open; null for HR, who may open any. */
  first_month: string | null
  last_month: string | null
  /** HR without a department: `people` lists only those with an absence. */
  everyone: boolean
  /** What HR may choose; null for a direct manager. */
  departments: string[] | null
  /** The active people of the view, listed or not. */
  size: number
  /** There are more people or absences than `people` lists. */
  more: boolean
  holidays: { date: string; label: string }[]
  people: TeamCalendarPerson[]
}

export interface TeamCalendarPerson {
  employee_name: string
  absences: Omit<TeamAbsence, 'employee_name'>[]
}

/** The answer to a decision (`decide`). */
export interface RequestDecision {
  status: string
  message: string
  /** The next request the person may decide; null: none was found. */
  next?: string | null
}

/** One request or advance for a reader of it (`request_detail`). */
export interface RequestDetail {
  doctype: 'VET HR Request' | 'VET Salary Advance'
  name: string
  /** null: a health type the reader may not know. */
  label: string | null
  employee: string | null
  employee_name: string
  status: string
  history: RequestEvent[]
  mine: boolean
  can_decide: boolean
  /** An advance waits on the reader: it is decided in the Desk, where its amount is. */
  decide_in_desk: boolean
  can_withdraw: boolean
  can_cancel: boolean
  decision_note: string | null
  start: string | null
  is_advance?: boolean
  is_health?: boolean
  group?: string | null
  session?: string | null
  end?: string | null
  uses_annual_leave?: boolean
  reason?: string | null
  waiting_on?: string | null
  approver_name?: string | null
  decided_by?: string | null
  decided_on?: string | null
  steps?: RequestStep[]
  /** Approved today: its công reaches the board with tonight's recompute. */
  workday_tonight?: boolean
  leave_application?: string | null
  /** HR only: that leave is submitted, so it is cancelled in the Desk before its approval can be. */
  leave_submitted?: boolean
  /** Minutes of an overtime request, by day and night. */
  overtime?: { day: number; night: number } | null
  /** Designer overtime only. */
  items?: DesignItem[] | null
  /** For who decides it, and HR: the annual leave left (the balance the portal shows; null: not opened yet), the days a pending request asks, and whether they are more. A leave over two years (or of another year than its start only), and a request of a closed year, also have the figures of each year: over when either is short. A closed year is one whose days may be in the next one too: its balance is not to be compared. */
  annual_leave?: { balance: number | null; asked: number; over: boolean; years?: { year: number; balance: number | null; asked: number; closed?: boolean }[] } | null
  /** Both for who may decide the request now, else null. */
  queue?: RequestQueue | null
  team?: RequestTeam | null
}

/** An approved leave HR has still to post to the ledger (`leave_to_submit`). */
export interface LeaveToSubmit {
  name: string
  employee_name: string
  request_type: string
  from_date: string
  to_date: string
  days: number
}

/** A person's 2026 history (`vet_hrm/self_2026.py`): a person's own HR data of 2026. `employee` false: no Employee behind the login. */
export interface WorkdayMonth {
  month: string
  month_total: number
  day_total: number
  punch_total: number
  holiday_credit: number
  locked: boolean
  blocked: boolean
  unverified_checkins: number
}

export interface MyWorkdays {
  employee: boolean
  year: number
  rows: WorkdayMonth[]
}

export interface WorkdayDay {
  date: string | null
  morning: number
  afternoon: number
  request_cong: number
  day_final: number
  late: boolean
  early: boolean
  forgot_out: boolean
  wrong_location: boolean
  no_credit: boolean
  holiday: boolean
  /** The rest is set on the working days of a month ERP computes. The day counts less than it can. */
  short?: boolean
  /** An approved absence without a workday is on the day. */
  leave?: boolean
  /** A working day with no punch and no request: ERP stores no row for it. */
  no_punch?: boolean
  /** Its first punch or request came after the last run, so the 0 is not a result yet. */
  uncounted?: boolean
}

export interface WorkdayMonthDetail {
  employee: boolean
  found: boolean
  month: string
  totals: WorkdayMonth | null
  days: WorkdayDay[]
}

export interface LeaveBalance {
  leave_type: string
  total: number
  taken: number
  pending: number
  remaining: number
}

export interface My2026Leave {
  leave_type: string
  from_date: string | null
  to_date: string | null
  days: number
  half_day: boolean
  status: string
}

/** The leave of 2026 posted without a request. */
export interface MyDirectLeaves {
  employee: boolean
  year: number
  leaves: My2026Leave[]
}

/** How a payslip line is shown: money, days of work, a yes/no flag, or a plain number. */
export type PayslipUnit = 'vnd' | 'day' | 'flag' | 'number'

export interface PayslipLine {
  label: string
  unit: PayslipUnit
  value: number
}

export interface LarkPayslip {
  /** The take-home pay of the month; null when the payslip has no such line. */
  paid: number | null
  sections: { title: string; lines: PayslipLine[] }[]
}

export interface ErpPayslip {
  month: string
  from: string
  to: string
  payment_days: number
  gross: number
  deduction: number
  net: number
  earnings: { label: string; amount: number }[]
  deductions: { label: string; amount: number }[]
  /** Lines shown on the slip but out of its totals (the employer's share, the taxable income). */
  memo: { label: string; amount: number }[]
}

export interface PayslipMonth {
  month: string
  lark: LarkPayslip | null
  erp: ErpPayslip[]
}

export interface MyPayslips {
  employee: boolean
  year: number
  /** false: the site has no slips of ERP's trial computation yet. */
  erp_ready: boolean
  months: PayslipMonth[]
}

// ---------------------------------------------------------------- the employee portal (`vet_hrm/portal.py`)

export interface PortalPunch {
  time: string
  log_type: 'IN' | 'OUT'
  location_ok: boolean
  office_network?: boolean
}

/** Where a punch earns its session nothing (the Base matrix): after the last arrival and before the check-out window. */
export interface NoCreditWindow {
  /** The session the window belongs to: Sáng or Chiều. */
  session: string
  /** The last time to arrive, `HH:MM`. */
  last_in: string
  /** From this time a punch is a check-out, `HH:MM`. */
  out_from: string
}

/** The working hours of a session, `HH:MM`. */
export interface SessionHours {
  start: string
  end: string
}

export interface DayShift {
  morning: SessionHours
  /** null on a half Saturday. */
  afternoon: SessionHours | null
}

export type DaySlot = 'morning_in' | 'morning_out' | 'afternoon_in' | 'afternoon_out'

/** One punch today asks for, and how it stands at the time of the answer (`vet_hrm/attendance/day_plan.py`). */
export interface DayStep {
  slot: DaySlot
  session: string
  way: 'IN' | 'OUT'
  /** When it is due and the last minute a punch counts for it, "HH:MM". */
  at: string
  until: string
  state: 'done' | 'late' | 'early' | 'lost' | 'missed' | 'now' | 'next' | 'off'
  /** The punch that stands for it. */
  time: string | null
}

export interface PortalCheckin {
  /** false: the Employee is not Active (suspended, inactive) or past the last working day, so the button stays disabled. */
  active: boolean
  /** The profile is still Active, but the last working day has passed. */
  past_last_day: boolean
  open: boolean
  /** The way the next punch is recorded as, as the server's engine reads it at this moment. */
  way: 'IN' | 'OUT'
  /** Set while the server's time is inside a no-credit window: a punch now earns the session nothing. */
  no_credit: NoCreditWindow | null
  /** The working hours of today; null on a Sunday, a public holiday or without a rule in force. */
  shift?: DayShift | null
  /** When the way, the window or the day changes (server time): the card asks again then. */
  refresh_at: string
  consent: boolean
  punches: PortalPunch[]
  /** Seconds before the same person may punch again. */
  gap_seconds: number
  /** The notice to agree to; only while the person has not agreed. */
  notice?: { version: string; text: string }
  /** The office the position is checked against; only once the person agreed and punching is open. */
  fence?: { lat: number; lng: number; radius_m: number }
  /** The request came from the office's own network: a punch needs no position. */
  office_network?: boolean
  /** The punches today asks for; none on a day off, before check-in opens, or for who need not punch. */
  steps?: DayStep[]
  /** The punches the last working day lacks, while no request explains them. */
  gap?: { day: string; slots: DaySlot[] } | null
  /** Set while HR reminds of forgotten punches: whether the person turned it off for today. */
  reminders?: { quiet: boolean } | null
}

export interface PortalHome {
  employee: boolean
  /** The server's clock when the answer was made, `YYYY-MM-DD HH:MM:SS` in the site's time zone. */
  now: string
  /** The requests that wait on the person; 0 for HR, who decides them in "Đơn từ". */
  to_decide?: number
  checkin?: PortalCheckin
  cards?: {
    /** `total` null: the month has no record yet. */
    workdays: { month: string; total: number | null }
    leave_left: number | null
    requests_waiting: number
    payslip: { count: number; latest: string | null }
    /** The people a direct manager's calendar shows; 0 for anyone else. */
    team?: number
  }
}

export interface PunchAnswer {
  time: string
  log_type: 'IN' | 'OUT'
  session: string | null
  verdict: 'on_time' | 'late' | 'early' | 'no_credit' | 'wrong_location' | null
  location_ok: boolean
  distance_m: number
  office_network?: boolean
}

/** What a calendar marks between two days for the session user (`my_calendar`). */
export interface MyCalendar {
  employee: boolean
  holidays: { date: string; label: string }[]
  /** Saturdays worked in the morning only. */
  half_saturdays: string[]
  /** Own requests that wait or are approved; "posting": approved, HR has still to post the leave. */
  mine: { from: string; to: string; type: string; session: string | null; state: 'waiting' | 'posting' | 'approved' }[]
}

/** What the person may do with a workday month or a payslip: confirm it, or complain before confirming. */
export interface ConfirmState {
  confirmed_on: string | null
  can_confirm: boolean
  can_complain: boolean
}

/** A step of a payslip whose numbers give the amount stored on the slip (`vet_hrm/payslip_why.py`). */
export type PayWhyExplained = { amount: number; explained: true } & (
  /** The days paid, left out when they are not known; `old`: those on the salary row before a change within the month;
   *  `full`: the standard days whatever the attendance says. */
  | { step: 'days'; standard: number; month: number; old: number; full: boolean }
  | { step: 'old_wage' | 'wage' | 'old_lunch' | 'lunch'; monthly: number; standard: number; days: number }
  /** An earning or a deduction shown as it stands. */
  | { step: 'line'; label: string }
  | { step: 'gross' }
  /** `funds[].wage`: the insured `wage` up to the cap of the fund; `wage` null: above every cap. */
  | { step: 'insurance'; insured: true; wage: number | null; funds: { fund: string; wage: number; rate: number }[] }
  /** `reason` null: the slip does not prove one. */
  | { step: 'insurance'; insured: false; reason: 'contract' | 'days' | null; from_days: number }
  | {
      step: 'taxable'
      less: ({ code: 'overtime' | 'lunch' | 'insurance' | 'self'; amount: number } | { code: 'dependants'; amount: number; count: number })[]
    }
  /** Left out when nothing is taxable and no tax was taken. */
  | { step: 'tax'; brackets: { part: number; rate: number; amount: number }[] }
  | { step: 'withholding'; base: number; overtime: number; rate: number; threshold: number; reason: 'below' | 'commitment' | null }
  | { step: 'net'; deducted: number }
)

/** One step of "Vì sao ra số này"; without `explained` it carries the stored amount alone. */
export type PayWhyStep = PayWhyExplained | { step: Exclude<PayWhyExplained['step'], 'days' | 'line'>; amount: number; explained: false }

/** A published payslip of 2027 on, with its groups of lines and `ConfirmState`. */
export interface IncomePayslip extends ErpPayslip, ConfirmState {
  /** How each figure was reached, in the order to read it; null when ERP cannot tell. */
  why?: PayWhyStep[] | null
}

export interface MyIncome {
  employee: boolean
  slips: IncomePayslip[]
  /** KPI paid apart from the salary, newest first; absent until the server sends it. */
  kpi?: PaidKpi[]
}

export interface PaidKpi {
  month: string
  paid_on: string
  kpi: number
  tax: number
  net: number
}

export interface MyWorkdayMonth extends WorkdayMonthDetail {
  /** Null while ERP has no record of the month. */
  confirm: ConfirmState | null
  months: string[]
  /** The Base's own total of a month of 2026 beside ERP's; null where there is none. */
  lark_total: number | null
}

/** Why a session is short; `at` and `limit` are times of the day, as the rule in force that day has them. */
export interface DayReason {
  code: 'no_punch' | 'wrong_location' | 'not_counted' | 'window' | 'late' | 'early' | 'no_in' | 'no_out' | 'without_leave' | 'replaced'
  at?: string
  limit?: string
  out_from?: string
  type?: string
}

/** A request that would raise the day, with what the day would count once it is approved. */
export interface DayOffer {
  type: string
  session: string
  annual: boolean
  leave_days: number
  day_final: number
}

export interface DaySession {
  session: string
  cong: number
  full: number
  reasons: DayReason[]
  /** The types of the requests on their way that cover the session: nothing is offered beside them. */
  waiting: string[]
  offers: DayOffer[]
}

export type DayVerdict = NonNullable<PunchAnswer['verdict']> | 'extra' | 'not_counted' | 'no_effect'

/** One own day, explained from today's data (`portal.my_day`). */
export interface MyDay {
  employee: boolean
  date: string
  /** The month is locked: nothing can be filed for it any more. */
  closed: boolean
  /** false: the engine has nothing to say of the day. */
  explained: boolean
  /** It has nothing to say because HR has to review a check-in of the month. */
  review?: boolean
  /** A day before the cutover: Lark's credit is the one paid, so no request is offered. */
  lark?: boolean
  /** What HR wrote on the day for everyone. */
  note?: string | null
  final: number | null
  off: 'sunday' | 'holiday' | 'not_employed' | null
  punches: { time: string; way: 'IN' | 'OUT'; verdict: DayVerdict }[]
  sessions: DaySession[]
  requests: { name: string | null; type: string; session: string | null; state: 'waiting' | 'posting' | 'approved' }[]
}

export interface MyLeaveBalance {
  from: string
  to: string
  opening: number
  carried: number
  carry_until: string
  carry_expired: boolean
  seniority: number
  accrued: number
  /** Days the adjustment rows of the ledger add (+) or take (-). */
  adjusted: number
  expired: number
  used: number
  pending: number
  left: number | null
}

export interface MyLeaveEntry {
  from: string
  to: string
  days: number
  kind: 'allocation' | 'carry' | 'leave' | 'expired' | 'closed' | 'used' | 'adjustment'
}

export interface MyLeave {
  employee: boolean
  year: number
  /** The years with an annual allocation, and the one shown. */
  years: number[]
  balance: MyLeaveBalance | null
  ledger: MyLeaveEntry[]
  /** The other leave types allocated then. */
  others: LeaveBalance[]
}

/** One of the leaves a leave is filed in when it asks more annual leave than is left. */
export interface LeavePart {
  annual: boolean
  from: string
  to: string
  /** The day it takes half of, with the `session` of that half. */
  half: string | null
  session: string | null
  days: number
}

export interface RequestPreview {
  parts?: LeavePart[]
  employee: boolean
  cong?: number
  leave_days?: number
  leave_type?: string
  /** How many days of the request are before the joining date or after the relieving date: they add no workday. */
  outside_days?: number
  /** The type the request would be stored as: the one choice of annual leave becomes the type its days ask for. */
  request_type?: string | null
  /** Why filing would refuse it, in the server's words, and the field to say it beside. */
  refusal?: { message: string; field: 'dates' | 'session' | 'annual' } | null
  /** The annual leave of each year the request takes days from; empty for a type that takes none. */
  annual_years?: AnnualYear[]
}

export interface AnnualYear {
  year: number
  /** The days the request asks of it. */
  asked: number
  /** The year is not opened for anybody yet: there is no balance to tell, and leave is filed all the same. */
  opening: boolean
  /** Null while it is opening, or when the person has none. */
  left: number | null
  pending: number
}
