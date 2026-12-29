import { formatPercent, formatServerDayTime, formatVnd, todayInVietnam, useQuery, type Query } from '@vet/ui'
import type { AccountChange, BankFileCheck, PayrollSheet, PayrunMonth, PayrunProblem, SheetRow, StatutoryRow } from '../types/payrun'

const API = 'vet_hrm.payroll.payrun'
const RUN = 'vet_hrm.payroll.run'

/** Server methods of the pay-run screens (`vet_hrm/payroll/payrun.py`) and the steps of the run they start. */
export const PAYRUN_METHOD = {
  steps: `${API}.month_steps`,
  setMilestones: `${API}.set_milestones`,
  createMonth: `${API}.create_month`,
  sheet: `${API}.sheet_of`,
  rules: `${API}.statutory_rules`,
  bankFileCheck: `${RUN}.bank_file_check`,
  recordTransfer: `${RUN}.record_transfer`,
  recordStatementPayment: `${RUN}.record_statement_payment`,
  fileNotSent: `${RUN}.file_not_sent`,
  releaseHold: `${RUN}.release_hold`,
} as const

export const PAYRUN_PATH = {
  months: '/hr/payroll',
  sheet: '/hr/pay-sheet',
  rules: '/hr/pay-rules',
} as const

export const usePayrunMonth = (month: string | null): Query<PayrunMonth> =>
  useQuery(PAYRUN_METHOD.steps, month ? { month } : undefined, month !== null)

export const usePayrollSheet = (month: string | null): Query<PayrollSheet> =>
  useQuery(PAYRUN_METHOD.sheet, month ? { month } : undefined, month !== null)

export const useStatutoryRules = (): Query<StatutoryRow[]> => useQuery(PAYRUN_METHOD.rules, undefined)

export const useBankFileCheck = (month: string): Query<BankFileCheck> => useQuery(PAYRUN_METHOD.bankFileCheck, { month })

/** The payment file: a POST, so whose pay it names or leaves out is in no URL. */
export const BANK_FILE_URL = `/api/method/${RUN}.download_bank_file`

/** A step of the run (`vet_hrm.payroll.run`): the method, the label of its button, and whether it asks for a reason. */
export const RUN_ACTION: Record<string, { method: string; label: string; reason?: true }> = {
  lock_workdays: { method: `${RUN}.lock_workdays`, label: 'Khoá công' },
  prepare_inputs: { method: `${RUN}.prepare_inputs`, label: 'Chuẩn bị đầu vào' },
  draft_slips: { method: `${RUN}.draft_slips`, label: 'Lập phiếu lương' },
  publish: { method: `${RUN}.publish`, label: 'Công bố phiếu lương' },
  confirm: { method: `${RUN}.confirm`, label: 'Xác nhận kỳ lương' },
  submit_slips: { method: `${RUN}.submit_slips`, label: 'Chốt phiếu lương' },
  mark_paid: { method: `${RUN}.mark_paid`, label: 'Đánh dấu đã trả lương' },
  close: { method: `${RUN}.close`, label: 'Đóng tháng' },
  back_to_inputs: { method: `${RUN}.back_to_inputs`, label: 'Quay lại đầu vào', reason: true },
}

/** The steps that cannot be taken back as they were: what each does, asked before it runs. The others just run. */
const RUN_CONSEQUENCE: Record<string, string> = {
  publish: 'Nhân viên xem được phiếu lương của mình, xác nhận hoặc khiếu nại. Thông báo được gửi nếu HR đã bật.',
  submit_slips: 'Phiếu lương được chốt, sau đó không quay lại bước đầu vào được nữa. Bước này không ghi sổ kế toán: kế toán ghi một bút toán tổng mỗi tháng.',
  mark_paid: 'Tháng chuyển sang Đã trả, không hoàn tác được. ERP không tự chuyển tiền: chỉ ghi những gì đã chuyển.',
  close: 'Tháng chuyển sang Đã đóng. Không có bước mở lại.',
}

/** What to say before a step runs, if anything. A month that is not over may be locked (a rehearsal), and one with requests still open, but never silently. */
export function runConsequence(action: string, month: string, today: string = todayInVietnam(), warnings: PayrunProblem[] = []): string | undefined {
  if (action !== 'lock_workdays') return RUN_CONSEQUENCE[action]
  const said: string[] = []
  if (month >= today.slice(0, 7)) said.push('Tháng này chưa hết. Công khoá theo số liệu lúc bấm: lượt chấm công và đơn từ sau đó không được tính vào lương.')
  if (warnings.some(({ code }) => code === 'leave_not_submitted' || code === 'requests_waiting')) {
    said.push('Còn đơn chờ duyệt hoặc phép đã duyệt chưa ghi sổ (xem mục Cần xem lại). Khoá bây giờ thì bảng công chưa tính phần công của các đơn đó.')
  }
  return said.join(' ') || undefined
}

/** The months "Tạo tháng" offers: the twelve before this one, this one and the twelve after. */
export function newMonthOptions(today: string = todayInVietnam()): string[] {
  const now = Number(today.slice(0, 4)) * 12 + Number(today.slice(5, 7)) - 1
  return Array.from({ length: 25 }, (_, index) => {
    const at = now - 12 + index
    return `${Math.floor(at / 12)}-${String((at % 12) + 1).padStart(2, '0')}`
  })
}

/** What a problem is, in words (a code the screen does not know is shown as it is). */
export const PROBLEM_LABEL: Record<string, string> = {
  policy_unverified: 'Tháng chưa có chính sách đã duyệt',
  holiday_list_missing: 'Chưa gán lịch nghỉ lễ cho tháng, ngày lễ sẽ không được tính công',
  employee_holiday_list_missing: 'Lịch nghỉ lễ riêng của nhân viên không phủ hết tháng',
  workday_blocked: 'Bảng công bị chặn vì chấm công chưa xác minh',
  inputs_entered_outside_the_run: 'Đầu vào nhập ngoài kỳ lương, cần huỷ trước',
  maternity_without_leave: 'Hồ sơ ghi nghỉ thai sản nhưng chưa có đơn, công lễ đang tính 0',
  workday_not_locked: 'Chưa có bảng công đã khoá',
  workday_changed: 'Công đã mở khoá hoặc đã sửa sau khi lập phiếu: khoá công rồi quay lại đầu vào để lập lại phiếu (đã chốt phiếu thì huỷ các phiếu đã chốt trước)',
  leave_not_submitted: 'Phép đã duyệt nhưng HR chưa ghi sổ, chưa tính vào công',
  requests_waiting: 'Đơn của tháng còn chờ duyệt',
  overtime_after_inputs: 'Tăng ca được duyệt, huỷ hoặc sửa sau khi chuẩn bị đầu vào, lương chưa theo: chuẩn bị đầu vào lại (đã lập phiếu thì quay lại đầu vào trước)',
  design_overtime_after_inputs: 'Tăng ca thiết kế được duyệt, huỷ hoặc sửa sau khi chuẩn bị đầu vào, lương chưa theo: chuẩn bị đầu vào lại (đã lập phiếu thì quay lại đầu vào trước)',
  sunday_trip_after_inputs: 'Công tác Chủ nhật được duyệt, huỷ hoặc sửa sau khi chuẩn bị đầu vào, lương chưa theo: chuẩn bị đầu vào lại (đã lập phiếu thì quay lại đầu vào trước)',
  advance_after_inputs: 'Tạm ứng được duyệt, huỷ hoặc sửa sau khi chuẩn bị đầu vào, số trừ lương chưa theo: chuẩn bị đầu vào lại (đã lập phiếu thì quay lại đầu vào trước)',
  slip_after_transfer: 'Phiếu lương lập sau lần chuyển khoản đã ghi: đối chiếu và chuyển phần chênh lệch nếu có',
  withheld: 'Đang giữ lương, không có trong tệp chuyển khoản',
  no_draft_slips: 'Chưa có phiếu lương nháp',
  slips_not_submitted: 'Phiếu lương chưa chốt',
  no_bank_account: 'Thiếu tài khoản ngân hàng',
  no_salary_assignment: 'Không có dòng lương, không có phiếu',
  no_employment_stage: 'Loại hợp đồng trống hoặc chưa gắn giai đoạn: phiếu không đóng bảo hiểm, trừ khi HR đã chọn có đóng',
  type_against_salary_row: 'Loại hợp đồng không khớp dòng lương của tháng (chính thức trên bảng khấu trừ 10%, hoặc ngược lại): kiểm tra trước khi phát hành phiếu',
  type_changed_after_month: 'Loại hợp đồng đổi sau ngày cuối tháng, phiếu tính theo loại hiện tại: kiểm tra bảo hiểm, thuế và công chuẩn',
  mid_month_structure_change: 'Đổi cấu trúc lương giữa tháng',
  mid_month_salary_row: 'Có thêm dòng lương giữa tháng',
  mid_month_without_day_rows: 'Đổi dòng lương nhưng không có công từng ngày',
  new_salary_row_without_paid_days: 'Dòng lương mới chưa có công',
  additional_salary_before_new_row: 'Khoản thêm đề ngày trước dòng lương mới',
  negative_net_pay: 'Thực nhận âm',
  no_net_pay: 'Thực nhận bằng 0 nhưng không có đơn nghỉ trọn tháng',
  advance_without_slip: 'Ứng lương của người không có phiếu',
  overtime_without_slip: 'Tăng ca của người không có phiếu',
  sunday_trip_without_slip: 'Công tác Chủ nhật của người không có phiếu',
  design_overtime_without_slip: 'Tăng ca thiết kế của người không có phiếu',
  design_overtime_without_price: 'Tăng ca thiết kế chưa có đơn giá, chưa trả',
  request_outside_employment: 'Tăng ca hoặc công tác Chủ nhật trước ngày vào làm hoặc sau ngày nghỉ việc, chưa trả',
  leaver_with_leave_left: 'Nghỉ việc trong tháng, còn phép năm chưa nghỉ',
  joiner_without_day_rows: 'Người mới vào chưa có công từng ngày',
}

/** Why somebody is still to be paid, as known now; `unpaid` of the month carries the code. */
export const UNPAID_LABEL: Record<string, string> = {
  in_statement: 'Có trong bảng quyết toán nghỉ việc',
  withheld: 'Đang giữ lương',
  slip_not_submitted: 'Phiếu lương chưa chốt',
  no_bank: 'Chưa có tài khoản ngân hàng',
  '': 'Chưa chuyển',
}

/** Why the payer cannot tick a person yet: HR acts first. */
export const WAITS_FOR_HR: Record<string, string> = {
  withheld: 'chờ HR bỏ lệnh giữ lương',
  slip_not_submitted: 'chờ HR chốt phiếu',
}

/** What `bank_file_check` found, in words; `{percent}` is the server's. */
const BANK_FILE_LABEL: Record<string, string> = {
  no_bank: 'Thiếu tài khoản ngân hàng',
  duplicate_bank: 'Có hai tài khoản, cần chọn một',
  no_net_pay: 'Thực nhận bằng 0 nhưng không có đơn nghỉ trọn tháng',
  on_leave: 'Nghỉ trọn tháng theo đơn đã duyệt, không có lương để chuyển',
  account_changed: 'Tài khoản đổi từ lần trả trước',
  shared_account: 'Dùng chung một số tài khoản',
  odd_account: 'Số tài khoản có ký tự lạ',
  net_changed: 'Thực nhận đổi từ {percent} trở lên so với tháng trước',
  first_pay: 'Nhận lương lần đầu, hoặc tháng trước không có phiếu lương',
  no_slip: 'Làm việc trong tháng nhưng chưa có phiếu đã chốt',
  unconfirmed: 'Chưa xác nhận phiếu lương',
  withheld: 'Đang giữ lương',
  in_statement: 'Phiếu lương nằm trong bảng quyết toán nghỉ việc',
}

/** `filedOn`: when the undecided file that pays this person was made. A later change is not in it. Both are server times of one format. */
export const accountChangeText = ({ on, by }: AccountChange, filedOn?: string | null): string =>
  `tài khoản đổi lúc ${formatServerDayTime(on)} (${by})${filedOn && on > filedOn ? ', sau khi tải: bản đã tải còn tài khoản cũ, nếu chưa gửi ngân hàng thì tải lại' : ''}`

/** When the undecided salary file that pays this person was made, or null. */
export const fileTimeOf = (file: PayrunMonth['file'], employee: string): string | null => (file?.employees.includes(employee) ? file.on : null)

export const bankFileLabel = (code: string, percent: number): string =>
  (BANK_FILE_LABEL[code] ?? code).replace('{percent}', formatPercent(percent))

// Nothing is to fix before the file for these, but they have no row in it either.
const withoutRow = ({ code }: PayrunProblem) => ['no_slip', 'on_leave', 'withheld', 'in_statement'].includes(code)

/** Everybody the payment file leaves out. */
export const notInFile = (check: BankFileCheck): PayrunProblem[] => [...check.blockers, ...check.warnings.filter(withoutRow)]

/** What only deserves a look; somebody in it may have no row either. */
export const toLookAt = (check: BankFileCheck): PayrunProblem[] => check.warnings.filter((problem) => !withoutRow(problem))

/** The ids of the people in some problems, each once. */
export const peopleIn = (problems: PayrunProblem[]): string[] => [...new Set(problems.flatMap((problem) => problem.rows.map((row) => row.id)))]

export const MILESTONE_LABEL: Record<string, string> = {
  workday_notice_on: 'Gửi phiếu công',
  payslip_notice_on: 'Gửi phiếu lương',
  cutoff_on: 'Chốt',
  pay_on: 'Trả lương',
}

export const FLAG_LABEL: Record<string, string> = {
  new_joiner: 'Người mới',
  leaver: 'Nghỉ việc',
  raise: 'Tăng lương',
  no_bank: 'Thiếu tài khoản ngân hàng',
  no_misa_code: 'Thiếu mã MISA',
  net_changed: 'Thực nhận đổi nhiều',
}

/** How the net pay of a person moved from the month before, in words; null when that month has no slip to compare. */
export function netChangeText({ net_change: change }: Pick<SheetRow, 'net_change'>): string | null {
  if (change === null) return null
  return change === 0 ? 'Không đổi' : `${change > 0 ? 'Tăng' : 'Giảm'} ${formatVnd(Math.abs(change))}`
}

export const GROUP_LABEL: Record<string, string> = {
  income: 'Thu nhập',
  insurance: 'Bảo hiểm',
  tax: 'Thuế TNCN',
  other: 'Khấu trừ khác',
  taxable: 'Thu nhập tính thuế',
  employer: 'Công ty đóng',
}

export const AREA_LABEL: Record<string, string> = {
  pit: 'Thuế thu nhập cá nhân',
  insurance: 'Bảo hiểm',
  overtime: 'Làm thêm giờ',
  policy: 'Giai đoạn chạy lương',
}

/** The day types of overtime (`payroll/overtime.py`). */
const DAY_TYPE: Record<string, string> = { NT: 'ngày thường', CN: 'Chủ nhật', NL: 'ngày lễ' }

const CODE_LABEL: Record<string, string> = {
  BHXH_DN: 'BHXH',
  BHTNLD_DN: 'Bảo hiểm tai nạn lao động, bệnh nghề nghiệp',
  BHYT_DN: 'BHYT',
  BHTN_DN: 'BHTN',
  KPCD_DN: 'Kinh phí công đoàn',
  TC: 'Tăng ca, làm đêm trong giới hạn luật',
  self_deduction: 'Giảm trừ bản thân',
  dependant_deduction: 'Giảm trừ mỗi người phụ thuộc',
  lunch_exempt: 'Ăn trưa miễn thuế',
  withholding_rate: 'Khấu trừ tại nguồn',
  withholding_from: 'Khấu trừ tại nguồn từ mức',
  exempt_overtime: 'Khoản miễn thuế',
  base_salary: 'Lương cơ sở',
  regional_minimum: 'Lương tối thiểu vùng',
  night_premium: 'Phụ cấp làm đêm',
  night_overtime_premium: 'Phụ cấp làm thêm ban đêm',
  month_limit: 'Giới hạn giờ làm thêm theo tháng',
  year_limit: 'Giới hạn giờ làm thêm theo năm',
  verified: 'Đã duyệt cho chạy lương thật',
  past: 'Chạy song song 2026',
}

/** A statutory row in words; a code the screen does not know is shown as it is. */
export function ruleLabel(code: string, region: number | null, side?: string): string {
  const bracket = /^bracket_(\d+)$/.exec(code)
  const cap = /^cap_(.+)$/.exec(code)
  const coefficient = /^coefficient_(.+)$/.exec(code)
  const base = bracket
    ? `Bậc thuế ${bracket[1]}`
    : cap
      ? `Trần đóng ${cap[1]}`
      : coefficient
        ? `Hệ số làm thêm: ${DAY_TYPE[coefficient[1] ?? ''] ?? coefficient[1]}`
        : (CODE_LABEL[code] ?? code)
  const who = side === 'employer' ? ' (công ty)' : side === 'employee' ? ' (người lao động)' : ''
  return `${base}${who}${region ? `, vùng ${region}` : ''}`
}
