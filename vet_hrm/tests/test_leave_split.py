"""Annual leave never goes below zero: a leave beyond the days left is filed in parts, and neither its approval nor its
posting takes more than is left. Made-up people only. January 2027: the 4th is a Monday, the year is opened here."""

import frappe
from frappe.utils import add_days, flt, getdate
from hrms.hr.doctype.leave_application.leave_application import get_leave_balance_on

from vet_hrm import leave_ledger, leave_opening, portal
from vet_hrm.requests import api, approval, rules
from vet_hrm.requests import self_service as screens
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.test_request_screens import HR_POSTER, ScreensCase
from vet_hrm.tests.test_requests import BOARD, HR, MANAGER, REQUEST, REQUESTER

MONDAY, TUESDAY, WEDNESDAY = "2027-01-04", "2027-01-05", "2027-01-06"


class TestLeaveSplit(ScreensCase):
	def setUp(self):
		super().setUp()
		leave_ledger.set_opened(self.requester, 2027)
		self.official("2020-01-01")
		holidays = frappe.get_doc("Holiday List", fake.HOLIDAY_LIST)
		for week in range(52):  # hrms takes a Sunday for a workday unless the list names it
			holidays.append(
				"holidays", {"holiday_date": add_days("2027-01-03", 7 * week), "description": "Sunday"}
			)
		holidays.save(ignore_permissions=True)

	def official(self, day: str | None) -> None:
		frappe.db.set_value("Employee", self.requester, "final_confirmation_date", day)

	def allocate(self, days: float) -> None:
		fake.open_annual_leave(self.requester, days)

	def ask(self, first: str, last: str, session: str = rules.FULL_DAY, annual: int = 1) -> list[str]:
		return self.as_user(
			REQUESTER,
			screens.file_request,
			rules.ANNUAL_CHOICE,
			f"{first} 00:00:00",
			f"{last} 23:59:59",
			session,
			annual,
			"family",
		)["names"]

	def leaves(self, names: list[str]) -> list[tuple]:
		"""(Leave Type, first day, last day, session of its half day) of each request."""
		rows = []
		for name in names:
			leave = frappe.get_doc(
				"Leave Application", frappe.db.get_value(REQUEST, name, "leave_application")
			)
			half = leave.custom_session if leave.half_day else None
			rows.append((leave.leave_type, str(leave.from_date), str(leave.to_date), half))
		return rows

	def post(self, name: str) -> None:
		fake.make_user(HR_POSTER, "HR User")
		leave = frappe.db.get_value(REQUEST, name, "leave_application")
		self.as_user(HR_POSTER, screens.submit_leave, leave)

	def balance(self) -> float:
		return flt(get_leave_balance_on(self.requester, rules.ANNUAL_LEAVE, "2027-12-31"))

	def refused(self, method, *args) -> None:
		frappe.db.savepoint("refused")
		with self.assertRaisesRegex(frappe.ValidationError, "còn .* ngày, đơn này cần"):
			method(*args)
		frappe.db.rollback(save_point="refused")
		frappe.clear_messages()

	def test_two_days_with_half_a_day_left_take_half_a_day_and_the_rest_is_unpaid(self):
		self.allocate(0.5)
		seen = self.as_user(
			REQUESTER,
			portal.my_request_preview,
			rules.ANNUAL_CHOICE,
			f"{MONDAY} 00:00:00",
			f"{TUESDAY} 23:59:59",
			rules.FULL_DAY,
			1,
		)
		self.assertIsNone(seen["refusal"])
		self.assertEqual((seen["cong"], seen["leave_days"]), (0.5, 0.5))
		self.assertEqual(
			[(part["annual"], part["days"]) for part in seen["parts"]], [(True, 0.5), (False, 1.5)]
		)

		names = self.ask(MONDAY, TUESDAY)
		self.assertEqual(
			self.leaves(names),
			[
				(rules.ANNUAL_LEAVE, MONDAY, MONDAY, rules.MORNING),
				(rules.UNPAID, MONDAY, TUESDAY, rules.AFTERNOON),
			],
		)
		kinds = {frappe.db.get_value(REQUEST, name, "request_type") for name in names}
		self.assertEqual(kinds, {rules.SHORT_LEAVE})  # the type, and so the chain, of the whole leave
		for name in names:
			self.as_user(MANAGER, approval.approve, REQUEST, name)
			self.post(name)
		self.assertEqual(self.balance(), 0.0)
		rows = api.month_requests(self.requester, "2027-01")
		self.assertEqual(
			sorted(
				(str(row["date"]), row["session"], bool(row["uses_annual_leave"]), row["cong"])
				for row in rows
			),
			sorted(
				[
					(MONDAY, rules.MORNING, True, 0.5),
					(MONDAY, rules.AFTERNOON, False, 0.0),
					(TUESDAY, rules.FULL_DAY, False, 0.0),
				]
			),
		)

	def test_a_leave_within_the_balance_is_filed_whole(self):
		self.allocate(2)
		self.assertEqual(
			self.leaves(self.ask(MONDAY, TUESDAY)), [(rules.ANNUAL_LEAVE, MONDAY, TUESDAY, None)]
		)

	def test_what_waits_for_a_decision_is_not_given_twice(self):
		self.allocate(1)
		self.ask(MONDAY, MONDAY)
		self.assertEqual(self.leaves(self.ask(TUESDAY, TUESDAY)), [(rules.UNPAID, TUESDAY, TUESDAY, None)])

	def test_a_saturday_inside_takes_half_a_day(self):
		self.allocate(2)
		self.assertEqual(  # Friday, half a Saturday, and the morning of Monday
			self.leaves(self.ask("2027-01-08", "2027-01-11")),
			[
				(rules.ANNUAL_LEAVE, "2027-01-08", "2027-01-11", rules.MORNING),
				(rules.UNPAID, "2027-01-11", "2027-01-11", rules.AFTERNOON),
			],
		)

	def test_an_approval_beyond_what_is_left_now_is_refused(self):
		self.allocate(2)
		[name] = self.ask(MONDAY, TUESDAY)
		leave_ledger._insert(
			self.requester, "VETHRM:MAN:test", -1, getdate("2027-01-01"), getdate("2027-01-01")
		)
		self.refused(self.as_user, MANAGER, approval.approve, REQUEST, name)
		self.assertEqual(frappe.db.get_value(REQUEST, name, "status"), rules.PENDING)

	def test_a_posting_beyond_what_is_left_now_is_refused(self):
		self.allocate(2)
		[name] = self.ask(MONDAY, TUESDAY)
		self.as_user(MANAGER, approval.approve, REQUEST, name)
		leave_ledger._insert(
			self.requester, "VETHRM:MAN:test", -1, getdate("2027-01-01"), getdate("2027-01-01")
		)
		self.refused(self.post, name)

	def test_a_quarter_day_taken_meanwhile_gives_way_to_the_approved_leave(self):
		self.allocate(1)
		[name] = self.ask(MONDAY, MONDAY)
		self.as_user(MANAGER, approval.approve, REQUEST, name)
		leave_ledger._insert(self.requester, "VETHRM:LATE:gone", -0.25, getdate(TUESDAY), getdate(TUESDAY))
		self.post(name)
		self.assertEqual(self.balance(), 0.0)

	def test_a_balance_that_is_not_known_cuts_nothing_and_holds_the_posting(self):
		[name] = self.ask(MONDAY, TUESDAY)
		self.assertEqual(self.leaves([name]), [(rules.ANNUAL_LEAVE, MONDAY, TUESDAY, None)])
		self.as_user(MANAGER, approval.approve, REQUEST, name)
		frappe.db.savepoint("held")
		with self.assertRaises(frappe.ValidationError):
			self.post(name)
		frappe.db.rollback(save_point="held")
		self.allocate(2)
		self.post(name)
		self.assertEqual(self.balance(), 0.0)

	def test_a_saturday_alone_with_nothing_left_is_half_a_day_without_pay(self):
		self.allocate(0.25)  # less than half a day
		names = self.ask("2027-01-09", "2027-01-09")
		self.assertEqual(self.leaves(names), [(rules.UNPAID, "2027-01-09", "2027-01-09", rules.MORNING)])
		self.assertEqual(frappe.db.get_value(REQUEST, names[0], "request_type"), rules.HALF_DAY_LEAVE)

	def test_an_unpaid_run_with_a_saturday_keeps_the_type_of_the_whole_leave(self):
		"""Half a Thursday and Friday to Monday are three workdays: hrms counts the Saturday without pay whole."""
		self.allocate(0.25)  # less than half a day
		self.ask("2027-01-07", "2027-01-07", rules.AFTERNOON)
		[name] = self.ask("2027-01-08", "2027-01-11")
		self.assertEqual(frappe.db.get_value(REQUEST, name, "request_type"), rules.SHORT_LEAVE)

	def test_the_half_saturdays_of_a_later_leave_are_not_missing_from_the_days_left(self):
		self.allocate(9)
		# Friday to the Monday after the next: eight workdays, of which hrms counts the second Saturday whole
		[later] = self.ask("2027-06-04", "2027-06-14")
		for user in (MANAGER, HR, BOARD):
			self.as_user(user, approval.approve, REQUEST, later)
		self.post(later)
		self.assertEqual(screens.annual_left(self.requester, day="2027-05-10"), 1.0)
		self.assertEqual(
			self.leaves(self.ask("2027-05-10", "2027-05-10")),
			[(rules.ANNUAL_LEAVE, "2027-05-10", "2027-05-10", None)],
		)

	def test_two_leaves_approved_before_the_opening_do_not_hold_each_other(self):
		"""Three days for four: the one asked for first is posted, the other is over."""
		first, second = self.ask(MONDAY, TUESDAY)[0], self.ask("2027-01-12", "2027-01-13")[0]
		for name in (first, second):
			self.as_user(MANAGER, approval.approve, REQUEST, name)
		self.allocate(3)
		self.refused(self.post, second)
		self.post(first)
		self.refused(self.post, second)
		self.assertEqual(self.balance(), 1.0)

	def test_a_draft_nobody_asked_approval_for_keeps_no_day(self):
		self.allocate(1)
		[name] = self.ask(MONDAY, MONDAY)
		frappe.db.set_value(REQUEST, name, "status", rules.DRAFT)
		self.assertEqual(
			self.leaves(self.ask(TUESDAY, TUESDAY)), [(rules.ANNUAL_LEAVE, TUESDAY, TUESDAY, None)]
		)

	def test_a_leave_of_the_trial_period_approved_before_the_opening_is_not_posted(self):
		"""Filed as annual leave while the year was not opened: nothing is left for it once it is."""
		[name] = self.ask(MONDAY, MONDAY)
		self.as_user(MANAGER, approval.approve, REQUEST, name)
		self.official(None)
		self.refused(self.post, name)

	def test_the_days_before_the_official_contract_are_unpaid(self):
		self.official(None)  # still on trial
		self.assertEqual(self.leaves(self.ask(MONDAY, MONDAY)), [(rules.UNPAID, MONDAY, MONDAY, None)])
		self.official(WEDNESDAY)
		doc = {"from_date": WEDNESDAY, "to_date": "2027-12-31", "new_leaves_allocated": 1, "docstatus": 1}
		allocation = {
			"doctype": "Leave Allocation",
			"employee": self.requester,
			"leave_type": rules.ANNUAL_LEAVE,
		}
		frappe.get_doc(allocation | doc).insert(ignore_permissions=True)
		self.assertEqual(
			self.leaves(self.ask(TUESDAY, WEDNESDAY)),
			[(rules.UNPAID, TUESDAY, TUESDAY, None), (rules.ANNUAL_LEAVE, WEDNESDAY, WEDNESDAY, None)],
		)

	def carry(self) -> None:
		"""As the opening does it: two carried days until 31 March and one new day."""
		kind = frappe.get_doc("Leave Type", rules.ANNUAL_LEAVE)
		kind.update(leave_opening._leave_type_changes(2027)).save(ignore_permissions=True)
		row = {"employee": self.requester, "from_date": "2027-01-01", "to_date": "2027-12-31"}
		leave_opening._create(row | {"seniority": 1, "carry": 2}, None, "made up")

	def test_a_leave_over_the_day_the_carried_days_expire_takes_each_from_its_side(self):
		self.carry()
		# Tuesday 30 March to Friday 2 April: two carried days, the new one, and a day nobody has
		names = self.ask("2027-03-30", "2027-04-02")
		self.assertEqual(
			self.leaves(names),
			[
				(rules.ANNUAL_LEAVE, "2027-03-30", "2027-03-31", None),
				(rules.ANNUAL_LEAVE, "2027-04-01", "2027-04-01", None),
				(rules.UNPAID, "2027-04-02", "2027-04-02", None),
			],
		)

	def test_the_approval_reads_the_balance_after_the_carried_days_expired_too(self):
		"""Three days fit the balance of the first day, but two of them fall after 31 March, where one day is left."""
		[name] = self.ask("2027-03-31", "2027-04-02")  # no balance yet, so it is filed whole
		self.carry()
		self.refused(self.as_user, MANAGER, approval.approve, REQUEST, name)
		self.assertEqual(frappe.db.get_value(REQUEST, name, "status"), rules.PENDING)

	def test_a_leave_before_the_carried_days_expire_leaves_the_new_day_for_after(self):
		self.carry()
		march, june = self.ask("2027-03-29", "2027-03-30"), self.ask("2027-06-10", "2027-06-10")
		self.assertEqual(self.leaves(june), [(rules.ANNUAL_LEAVE, "2027-06-10", "2027-06-10", None)])
		for name in (*march, *june):
			self.as_user(MANAGER, approval.approve, REQUEST, name)
		# a late arrival of May gives way to the leave of June
		day = getdate("2027-05-05")
		leave_ledger._insert(self.requester, "VETHRM:LATE:gone", -0.25, day, day)
		for name in (*march, *june):
			self.post(name)
		self.assertEqual(self.balance(), 0.0)
		self.assertEqual(
			self.leaves(self.ask("2027-06-11", "2027-06-11")),
			[(rules.UNPAID, "2027-06-11", "2027-06-11", None)],
		)
