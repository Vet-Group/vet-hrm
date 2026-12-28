import type { AppSpaceData, SpaceScreenData } from '@vet/ui'

// `@vet/ui`'s SpaceScreenData has none of these yet: the shell reads them from the raw session JSON (erp#1612).
// `group` is the heading of the menu a screen stands under (shown from six lines up);
// `under` makes a screen a tab of another one, not a line of the menu; `keeps` names what the address keeps from tab to tab.
type Screen = SpaceScreenData & { phoneTab?: { icon: string }; group?: string; under?: string; keeps?: string[] }

const MINE = 'Của tôi'
const STAFF = 'Quản lý nhân sự'

/**
 * The data of the HR space (ADR-14), written by `npm run build` to `vet_hrm/public/workspace/space.json` and read by
 * `vet_erp.vet_workspace.app_spaces`, which adds `app`. The sidebar shows a screen to a person who has any of its
 * `features`; the server decides again on every request (`vet_hrm/workspace.py` and `vet_hrm/requests/self_service.py`,
 * through the permission rules of vet_hrm). The screens are the routes of `space.tsx`. No Ctrl+K reader.
 *
 * This file has no import but types: Node runs it as it is (`scripts/emit-space.mjs`).
 */
export const SPACE = {
  id: 'hr',
  label: 'Nhân sự',
  icon: 'users',
  order: 30,
  sub: [
    // A person's own entries first, then HR's.
    { id: 'hr-my-home', label: 'Chấm công', path: '/hr/my/home', features: ['hr.self'], phoneTab: { icon: 'clock' }, group: MINE },
    { id: 'hr-my-days', label: 'Công của tôi', path: '/hr/my/cong', features: ['hr.self'], group: MINE },
    { id: 'hr-my-requests', label: 'Đơn từ của tôi', path: '/hr/my/requests', features: ['hr.self'], group: MINE },
    { id: 'hr-my-leave', label: 'Phép năm', path: '/hr/my/leave', features: ['hr.self'], group: MINE },
    { id: 'hr-my-income', label: 'Thu nhập', path: '/hr/my/thu-nhap', features: ['hr.self'], group: MINE },
    { id: 'hr-overview', label: 'Tổng quan', path: '/hr/overview', features: ['hr.page'], group: STAFF },
    { id: 'hr-requests', label: 'Đơn từ', path: '/hr/requests', features: ['hr.page'], group: STAFF },
    { id: 'hr-leave-to-submit', label: 'Phép chờ ghi sổ', path: '/hr/requests/to-submit', features: ['hr.ops'], group: STAFF, under: 'hr-requests' },
    // Not `hr.page`: the board and the viewers are refused. A direct manager opens the same screen from the home of the portal.
    { id: 'hr-team-calendar', label: 'Lịch nghỉ', path: '/hr/team-calendar', features: ['hr.ops'], group: STAFF, under: 'hr-requests' },
    { id: 'hr-attendance', label: 'Bảng công', path: '/hr/attendance', features: ['hr.page'], group: STAFF },
    // The pay screens: `hr.pay` opens them to the accounting payroll readers; `hr.page` keeps them for HR and the board until erp declares the key.
    { id: 'hr-payroll', label: 'Kỳ lương', path: '/hr/payroll', features: ['hr.pay', 'hr.page'], keeps: ['month'], group: STAFF },
    { id: 'hr-pay-sheet', label: 'Bảng lương', path: '/hr/pay-sheet', features: ['hr.pay', 'hr.page'], group: STAFF, under: 'hr-payroll' },
    // Not `hr.pay`: the server refuses HR User and the board here, and lets in the payer, who opens no other pay screen.
    { id: 'hr-kpi', label: 'Lương KPI', path: '/hr/kpi', features: ['hr.kpi'], group: STAFF, under: 'hr-payroll' },
    { id: 'hr-pay-rules', label: 'Thuế và bảo hiểm luật định', path: '/hr/pay-rules', features: ['hr.pay', 'hr.page'], group: STAFF, under: 'hr-payroll' },
    { id: 'hr-employees', label: 'Nhân viên', path: '/hr/employees', features: ['hr.page'], group: STAFF },
    { id: 'hr-report', label: 'Báo cáo', path: '/hr/report', features: ['hr.page'], group: STAFF },
    { id: 'hr-settings', label: 'Cài đặt', path: '/hr/settings', features: ['hr.ops'], group: STAFF },
  ],
} satisfies Omit<AppSpaceData, 'app' | 'sub'> & { sub: Screen[] }
