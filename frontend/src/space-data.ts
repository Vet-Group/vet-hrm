import type { AppSpaceData } from '@vet/ui'

/**
 * The data of the HR space (ADR-14), written by `npm run build` to `vet_hrm/public/workspace/space.json` and read by
 * `vet_erp.vet_workspace.app_spaces`, which adds `app`. The sidebar shows a screen to a person who has any of its
 * `features`; the server decides again on every request (`vet_hrm/workspace.py`, through the permission rules of
 * vet_hrm). The screens are the routes of `space.tsx`. No Ctrl+K reader: the screens are four lists.
 *
 * This file has no import but types: Node runs it as it is (`scripts/emit-space.mjs`).
 */
export const SPACE = {
  id: 'hr',
  label: 'Nhân sự',
  icon: 'users',
  order: 30,
  sub: [
    { id: 'hr-overview', label: 'Tổng quan', path: '/hr/overview', features: ['hr.page'] },
    { id: 'hr-requests', label: 'Đơn từ', path: '/hr/requests', features: ['hr.page'] },
    { id: 'hr-payroll', label: 'Tháng lương', path: '/hr/payroll', features: ['hr.page'] },
    { id: 'hr-employees', label: 'Nhân viên', path: '/hr/employees', features: ['hr.page'] },
  ],
} satisfies Omit<AppSpaceData, 'app'>
