"""A day the company closes without pay, on a real site: a weekly off of the Holiday List on another day than a Sunday. Every
reader takes it as a day off, the pay does not take it as a holiday."""

from datetime import date, datetime

import frappe

from vet_hrm import portal, reminders
from vet_hrm.attendance import days_off, engine, presence, workday
from vet_hrm.requests import api, rules, team_calendar
from vet_hrm.requests.guards import work_saturdays
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.test_request_approvals import ApprovalCase
from vet_hrm.tests.test_requests import REQUEST, REQUESTER

SATURDAY, SUNDAY, MONDAY = date(2027, 1, 2), date(2027, 1, 3), date(2027, 1, 4)
NEW_YEAR, TUESDAY = date(2027, 1, 1), date(2027, 1, 5)
MONTH = "2027-01"


class TestDaysOff(ApprovalCase):
	def close(self) -> None:
		self.holiday(str(SATURDAY), weekly_off=1)
		self.holiday(str(SUNDAY), weekly_off=1)

	def test_the_closed_day_is_a_day_off_and_a_sunday_is_not_listed(self):
		self.close()
		self.holiday(str(TUESDAY))
		off = {NEW_YEAR, SATURDAY, TUESDAY}
		self.assertEqual(api._holidays(self.requester, "2027-01-01", "2027-01-31"), off)
		self.assertEqual(set(workday._holidays(self.requester, "2027-01-01", "2027-01-31")), off)
		calendar = portal._calendar(self.requester, date(2027, 1, 1), date(2027, 1, 10))
		self.assertEqual(
			[row["date"] for row in calendar["holidays"]], ["2027-01-01", "2027-01-02", "2027-01-05"]
		)
		self.assertEqual(calendar["holidays"][1]["label"], "Test holiday")
		self.assertEqual(calendar["half_saturdays"], ["2027-01-09"])
		of_team = team_calendar._holidays({fake.COMPANY}, date(2027, 1, 1), date(2027, 1, 10))
		self.assertEqual({row["date"] for row in of_team}, off)
		self.assertEqual(
			presence._holiday_names({self.requester: fake.COMPANY}, SATURDAY),
			{self.requester: "Test holiday"},
		)
		self.assertEqual(presence._holiday_names({self.requester: fake.COMPANY}, SUNDAY), {})

	def test_nobody_is_asked_to_punch_on_it_nor_told_on_monday_that_its_punches_are_missing(self):
		morning = datetime(2027, 1, 2, 7, 15)
		self.assertTrue(reminders.day_of(self.requester, morning))
		self.assertEqual(reminders.gap_before(self.requester, MONDAY)[0], SATURDAY)
		self.close()
		self.assertEqual(reminders.day_of(self.requester, morning), [])
		self.assertIsNone(portal._shift(self.requester, SATURDAY))
		self.assertIsNone(reminders.gap_before(self.requester, MONDAY))

	def test_it_is_not_paid_and_its_overtime_is_that_of_a_working_day(self):
		self.close()
		self.holiday(str(TUESDAY))
		inputs = workday.month_inputs(self.requester, MONTH, None, None)
		self.assertEqual(inputs["unpaid_holidays"], {SATURDAY})
		month = engine.compute(**inputs, settings=workday.settings())
		self.assertEqual(
			{d.date: d.holiday_credit for d in month.days}, {NEW_YEAR: 1.0, SATURDAY: 0.0, TUESDAY: 1.0}
		)
		self.assertEqual(
			[api._day_type(self.requester, day) for day in (SATURDAY, SUNDAY, TUESDAY)],
			[rules.WORK_DAY, rules.SUNDAY_DAY, rules.HOLIDAY_DAY],
		)

	def credit(self) -> dict:
		return {row["date"]: row["cong"] for row in api.month_requests(self.requester, MONTH)}

	def posted(self, start: date, end: date, **values):
		leave, _name = self.approved_leave(from_date=str(start), to_date=str(end), **values)
		frappe.db.set_value("Leave Application", leave.name, {"status": "Approved", "docstatus": 1})
		return leave

	def test_a_leave_of_just_that_day_granted_before_still_counts(self):
		half = {"half_day": 1, "half_day_date": str(SATURDAY), "custom_session": rules.MORNING}
		self.posted(SATURDAY, SATURDAY, **half)
		self.assertEqual(self.credit(), {SATURDAY: 0.5})
		self.close()
		self.assertEqual(self.credit(), {SATURDAY: 0.5})
		inputs = workday.month_inputs(self.requester, MONTH, None, None)
		self.assertEqual(engine.compute(**inputs, settings=workday.settings()).day_total, 0.5)

	def test_a_longer_leave_granted_before_keeps_every_day_it_took(self):
		self.holiday(str(SUNDAY), weekly_off=1)
		self.posted(SATURDAY, TUESDAY)
		before = self.credit()
		self.assertEqual(set(before), {SATURDAY, MONDAY, TUESDAY})
		self.holiday(str(SATURDAY), weekly_off=1)
		self.assertEqual(self.credit(), before)
		self.holiday(str(MONDAY), weekly_off=1)
		self.assertEqual(self.credit(), before)

	def test_a_leave_filed_after_goes_over_the_day(self):
		self.close()
		self.assertEqual(self.posted(SATURDAY, TUESDAY).total_leave_days, 2)
		self.assertEqual(self.credit(), {MONDAY: 1.0, TUESDAY: 1.0})

	def test_my_day_names_it_and_promises_no_holiday_pay(self):
		self.close()
		self.holiday(str(TUESDAY))
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(REQUESTER)
		closed, holiday = portal.my_day(str(SATURDAY)), portal.my_day(str(TUESDAY))
		self.assertEqual((closed["off"], closed["note"], closed["final"]), (None, "Test holiday", 0.0))
		self.assertEqual((holiday["off"], holiday["note"]), ("holiday", None))

	def test_a_weekly_off_of_2026_stays_what_it_was(self):
		rows = [frappe._dict(holiday_date=day, weekly_off=1) for day in ("2026-12-30", "2027-01-06")]
		self.assertEqual(set(days_off._by_date(rows)), {date(2027, 1, 6)})

	def test_a_new_leave_takes_no_day_for_it(self):
		self.close()
		self.assertEqual(
			work_saturdays(self.requester, rules.ANNUAL_LEAVE, "2027-01-01", "2027-01-10"), [date(2027, 1, 9)]
		)
		name = self.request(
			kind=rules.BUSINESS_TRIP,
			session=rules.FULL_DAY,
			start_at="2027-01-02 00:00:00",
			end_at="2027-01-04 23:59:59",
		).name
		frappe.db.set_value(REQUEST, name, "status", rules.APPROVED)
		credit = {row["date"]: row["cong"] for row in api.month_requests(self.requester, MONTH)}
		self.assertFalse(credit.get(SATURDAY))
		self.assertTrue(credit[MONDAY])
