import { formatNumber, useQuery, type Query } from '@vet/ui'
import type { HrMonthReport, ReportFigure, ReportTrait } from '../types/hr-report'

export const useHrReport = (month: string): Query<HrMonthReport> =>
  useQuery('vet_hrm.hr_report.month_report', { month }, true, { keepPrevious: true })

/** The figures in the order of the tables; the flags in the words of the day rows. */
export const FIGURE_LABEL: Record<ReportFigure, string> = {
  people: 'Nhân sự',
  joined: 'Vào làm',
  left: 'Nghỉ việc',
  paid_days: 'Ngày công',
  late: 'Đi trễ',
  early: 'Về sớm',
  forgot_out: 'Quên chấm ra',
  leave_days: 'Ngày nghỉ',
  overtime_hours: 'Giờ tăng ca',
}
export const FIGURES = Object.keys(FIGURE_LABEL) as ReportFigure[]

export const TRAIT_LABEL: Record<ReportTrait, string> = {
  gender: 'Giới tính',
  age: 'Độ tuổi',
  seniority: 'Thâm niên',
  contract: 'Loại hợp đồng',
  marital: 'Tình trạng hôn nhân',
  qualification: 'Trình độ',
}
export const TRAITS = Object.keys(TRAIT_LABEL) as ReportTrait[]

/** The coded values of the traits; the types of contract and the qualifications are stored in words. */
const VALUE_LABEL: Record<string, string> = {
  Male: 'Nam',
  Female: 'Nữ',
  Other: 'Khác',
  under_25: 'Dưới 25',
  '25_34': '25–34',
  '35_44': '35–44',
  from_45: 'Từ 45',
  under_1: 'Dưới 1 năm',
  '1_3': '1–3 năm',
  '3_5': '3–5 năm',
  from_5: 'Từ 5 năm',
  Single: 'Độc thân',
  Married: 'Đã kết hôn',
  Divorced: 'Đã ly hôn',
  Widowed: 'Goá',
}
export function valueLabel(trait: ReportTrait, value: string | null): string {
  // A contract that ran out is on record, so its line does not say that nobody wrote one.
  if (value === null) return trait === 'contract' ? 'Không có hợp đồng còn hạn' : 'Chưa ghi'
  return VALUE_LABEL[value] ?? value
}

/** A figure as every part of the screen writes it. Overtime adds up minutes, so its hours are cut to one decimal. */
export const figureText = (figure: ReportFigure, value: number | null): string =>
  value === null ? '—' : formatNumber(figure === 'overtime_hours' ? Math.round(value * 10) / 10 : value)

/** "Tăng 3", "Giảm 1,5", "Không đổi"; null when one of the two months is not known. */
export function changeText(now: number | null, before: number | null): string | null {
  if (now === null || before === null) return null
  const size = formatNumber(Math.abs(now - before))
  return size === '0' ? 'Không đổi' : `${now > before ? 'Tăng' : 'Giảm'} ${size}`
}
