import type { HrMonthReport, ReportFigures } from '../../types/hr-report'

// Made-up numbers of a company that does not exist. The departments add up to the month, and each trait to its staff.

const figures = (
  people: number,
  joined: number,
  left: number,
  paid_days: number | null,
  [late, early, forgot_out]: [number, number, number] | [null, null, null],
  leave_days: number | null,
  overtime_hours: number | null,
): ReportFigures => ({ people, joined, left, paid_days, late, early, forgot_out, leave_days, overtime_hours })

/** A month brought over from Lark: its total of workdays without the single days. */
const NO_DAYS: [null, null, null] = [null, null, null]

/** November 2026, read by HR in December. ERP holds nothing of December 2025, and totals alone up to August 2026. */
export const report: HrMonthReport = {
  months: [
    { month: '2025-12', running: false, ...figures(34, 1, 0, null, NO_DAYS, null, null) },
    { month: '2026-01', running: false, ...figures(35, 1, 0, 868, NO_DAYS, 14, 20) },
    { month: '2026-02', running: false, ...figures(35, 0, 0, 612.5, NO_DAYS, 31.5, 8) },
    { month: '2026-03', running: false, ...figures(37, 3, 1, 930, NO_DAYS, 12, 35.5) },
    { month: '2026-04', running: false, ...figures(37, 1, 1, 905.5, NO_DAYS, 18, 30) },
    { month: '2026-05', running: false, ...figures(38, 1, 0, 921, NO_DAYS, 16.5, 28) },
    { month: '2026-06', running: false, ...figures(38, 0, 0, 944, NO_DAYS, 19, 24) },
    { month: '2026-07', running: false, ...figures(37, 0, 1, 962.5, NO_DAYS, 24, 26.5) },
    { month: '2026-08', running: false, ...figures(38, 2, 1, 955, NO_DAYS, 27.5, 33) },
    { month: '2026-09', running: false, ...figures(40, 2, 0, 978, [31, 6, 15], 17, 41) },
    { month: '2026-10', running: false, ...figures(39, 1, 2, 1012.5, [24, 9, 14], 22, 52) },
    { month: '2026-11', running: false, ...figures(40, 2, 1, 1004.5, [27, 7, 12], 22, 58.5) },
  ],
  departments: [
    { department: 'Chăm sóc khách hàng', ...figures(6, 0, 0, 150, [4, 1, 2], 3, 0) },
    { department: 'Thiết kế', ...figures(10, 1, 0, 244.5, [9, 2, 3], 6.5, 12.5) },
    { department: 'Vận hành', ...figures(8, 0, 1, 205, [3, 0, 1], 4, 6) },
    { department: 'Xưởng in', ...figures(15, 1, 0, 381, [11, 4, 5], 8.5, 40) },
    { department: null, ...figures(1, 0, 0, 24, [0, 0, 1], 0, 0) },
  ],
  requests: [
    { request_type: 'Giải trình công', approved: 14, pending: 2, rejected: 1 },
    { request_type: 'Nghỉ phép (≤ 3 ngày)', approved: 11, pending: 1, rejected: 0 },
    { request_type: 'Tăng ca', approved: 9, pending: 0, rejected: 2 },
    { request_type: 'Đi trễ', approved: 6, pending: 0, rejected: 0 },
    { request_type: 'Nghỉ Ốm đau (Bản thân)', approved: 3, pending: 0, rejected: 0 },
    { request_type: 'Nghỉ việc riêng không hưởng lương', approved: 1, pending: 0, rejected: 1 },
  ],
  structure: {
    gender: [
      { value: 'Female', count: 22 },
      { value: 'Male', count: 18 },
    ],
    age: [
      { value: 'under_25', count: 9 },
      { value: '25_34', count: 19 },
      { value: '35_44', count: 8 },
      { value: 'from_45', count: 3 },
      { value: null, count: 1 },
    ],
    seniority: [
      { value: 'under_1', count: 12 },
      { value: '1_3', count: 15 },
      { value: '3_5', count: 9 },
      { value: 'from_5', count: 4 },
    ],
    contract: [
      { value: 'Có thời hạn', count: 21 },
      { value: 'Không thời hạn', count: 11 },
      { value: 'Thử việc', count: 3 },
      { value: 'Dịch vụ', count: 2 },
      { value: null, count: 3 },
    ],
    marital: [
      { value: 'Single', count: 21 },
      { value: 'Married', count: 16 },
      { value: 'Divorced', count: 1 },
      { value: null, count: 2 },
    ],
    qualification: [
      { value: 'Đại học', count: 17 },
      { value: 'Cao đẳng', count: 9 },
      { value: 'Trung cấp', count: 5 },
      { value: 'THPT', count: 4 },
      { value: null, count: 5 },
    ],
  },
}

/** The same month for the board and the viewers: the private requests in one line, no personal field. */
export const outsideHr: HrMonthReport = {
  ...report,
  requests: report.requests.map((row) => (row.request_type === 'Nghỉ Ốm đau (Bản thân)' ? { ...row, request_type: null } : row)),
  structure: { ...report.structure, age: null, contract: null, marital: null, qualification: null },
}

/** December 2026 while it still runs. */
export const running: HrMonthReport = {
  ...report,
  months: [...report.months.slice(1), { month: '2026-12', running: true, ...figures(40, 0, 0, 483.5, [14, 4, 6], 8.5, 24.5) }],
  departments: [
    { department: 'Chăm sóc khách hàng', ...figures(6, 0, 0, 72, [2, 0, 1], 1, 0) },
    { department: 'Thiết kế', ...figures(10, 0, 0, 118.5, [5, 1, 2], 2.5, 4) },
    { department: 'Vận hành', ...figures(8, 0, 0, 95, [1, 1, 0], 1, 2.5) },
    { department: 'Xưởng in', ...figures(15, 0, 0, 186, [6, 2, 3], 4, 18) },
    { department: null, ...figures(1, 0, 0, 12, [0, 0, 0], 0, 0) },
  ],
}
