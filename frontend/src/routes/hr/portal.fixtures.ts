import type { MyLeave, MyWorkdayMonth } from '../../types/hr'

// Made-up figures: no day or balance of a real person.
export const MyDaysSpec: MyWorkdayMonth = {
  employee: true,
  found: true,
  month: '2026-11',
  months: ['2026-11', '2026-10'],
  lark_total: 21,
  confirm: { confirmed_on: null, can_confirm: false, can_complain: false },
  totals: { month: '2026-11', month_total: 21.5, day_total: 20, punch_total: 20, holiday_credit: 1.5, locked: true, blocked: false, unverified_checkins: 0 },
  days: [
    { date: '2026-11-02', morning: 0.5, afternoon: 0.5, request_cong: 0, day_final: 1, late: false, early: false, forgot_out: false, wrong_location: false, no_credit: false, holiday: false },
    { date: '2026-11-03', morning: 0.4, afternoon: 0.5, request_cong: 0.5, day_final: 1, late: true, early: false, forgot_out: false, wrong_location: false, no_credit: false, holiday: false },
  ],
}

export const MyLeaveSpec: MyLeave = {
  employee: true,
  year: 2027,
  years: [2027],
  others: [{ leave_type: 'Nghỉ bù', total: 3, taken: 1, pending: 0.5, remaining: 2 }],
  balance: { from: '2027-01-01', to: '2027-12-31', opening: 7, carried: 5, carry_until: '2027-03-31', carry_expired: false, seniority: 2, accrued: 3, adjusted: 0, expired: 0, used: 2, pending: 0.5, left: 4.5 },
  ledger: [
    { from: '2027-01-12', to: '2027-01-12', days: -1, kind: 'leave' },
    { from: '2027-01-01', to: '2027-12-31', days: 7, kind: 'allocation' },
  ],
}
