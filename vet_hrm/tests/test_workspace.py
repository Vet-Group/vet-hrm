"""The overview of the HR space on a real site: "Hạn sắp tới" (`vet_hrm.workspace.upcoming`), which contract of a person
counts, who left while the profile is still active, whose family deduction ends and who reads it; and "Việc hôm nay"
(`vet_hrm.workspace.today`), whose counts are the rows of the screens they open. Made-up people only; each test is rolled
back to a savepoint. The windows are in `tests/test_workspace.py`."""

import json
from datetime import date
from unittest.mock import patch

import frappe
from frappe.utils import add_days, add_months, get_last_day, getdate, now_datetime, nowdate

from vet_hrm import checkin, leave_month, workspace
from vet_hrm.attendance import board, workday
from vet_hrm.payroll import payrun
from vet_hrm.requests import approval, rules
from vet_hrm.setup import DEPENDANT_TABLE
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.test_requests import BOARD, RequestsCase

# An HR user with no Employee of their own: no User Permission narrows what they read.
HR_READER = "req-upcoming-hr@example.test"
FIXED, OPEN_ENDED = "Có thời hạn", "Không thời hạn"
LABOUR, ADDENDUM = "Hợp đồng lao động", "Phụ lục hợp đồng"


class TestUpcoming(RequestsCase):
	def setUp(self):
		super().setUp()
		fake.make_user(HR_READER, "HR User")

	def upcoming(self) -> dict:
		frappe.set_user(HR_READER)
		try:
			return workspace.upcoming()
		finally:
			frappe.set_user("Administrator")

	def days(self, group: str) -> dict:
		"""employee -> days of the made-up people of this test in `group`."""
		people = {self.requester, self.other, self.manager, self.hr}
		return {row["name"]: row["days"] for row in self.upcoming()[group] if row["name"] in people}

	def contract(self, employee: str, start: int, end: int | None, kind=FIXED, document=LABOUR) -> None:
		"""A contract that starts and ends `start` and `end` days from today."""
		frappe.get_doc(
			{
				"doctype": "VET Employment Contract",
				"employee": employee,
				"contract_type": kind,
				"document_kind": document,
				"start_date": add_days(nowdate(), start),
				"end_date": None if end is None else add_days(nowdate(), end),
			}
		).insert(ignore_permissions=True)

	def test_the_newest_contract_of_each_person_tells_when_it_ends(self):
		self.contract(self.requester, -700, -345)
		self.contract(self.requester, -345, 20)
		self.contract(self.requester, -5, None, "Thay đổi mức đóng BHXH", ADDENDUM)  # hides nothing
		self.contract(self.other, -375, -10)  # ended, and nothing follows it
		self.contract(self.manager, -375, -10)
		self.contract(self.manager, -9, None, OPEN_ENDED)
		self.assertEqual(self.days("contract"), {self.requester: 20, self.other: -10})
		row = next(row for row in self.upcoming()["contract"] if row["name"] == self.requester)
		self.assertEqual(set(row), {"name", "employee_name", "department", "date", "days"})
		self.assertEqual(getdate(row["date"]), getdate(add_days(nowdate(), 20)))
		frappe.db.set_value("Employee", self.other, "status", "Left")
		self.assertEqual(self.days("contract"), {self.requester: 20})

	def test_a_fixed_term_contract_can_be_saved_without_an_end_date_and_is_listed(self):
		self.contract(self.requester, -345, None)
		self.assertEqual(self.days("contract"), {self.requester: None})

	def test_who_works_without_a_contract_is_listed_until_one_is_entered(self):
		people = {self.requester, self.other, self.manager, self.hr}
		for employee in people:
			frappe.db.set_value("Employee", employee, "date_of_joining", add_days(nowdate(), -30))
		self.contract(self.other, -30, None, OPEN_ENDED)
		self.contract(self.manager, -30, None, OPEN_ENDED, ADDENDUM)  # no contract by itself
		frappe.db.set_value("Employee", self.hr, "date_of_joining", add_days(nowdate(), 1))
		self.assertEqual(self.days("no_contract"), {self.requester: -30, self.manager: -30})
		self.contract(self.requester, -30, 30, "Thử việc")
		self.assertEqual(self.days("no_contract"), {self.manager: -30})

	def test_the_board_which_may_not_read_contracts_gets_none_and_no_error(self):
		self.contract(self.requester, -345, 20)
		self.assertFalse(frappe.has_permission("VET Employment Contract", "read", user=BOARD))
		frappe.set_user(BOARD)
		try:
			self.assertIsNone(workspace._contract_ends(getdate()))
		finally:
			frappe.set_user("Administrator")

	def test_someone_past_the_last_working_day_with_an_active_profile_is_listed(self):
		for employee, days in ((self.requester, -1), (self.other, 0), (self.manager, 1), (self.hr, -40)):
			frappe.db.set_value("Employee", employee, "relieving_date", add_days(nowdate(), days))
		frappe.db.set_value("Employee", self.hr, "status", "Left")
		self.assertEqual(self.days("left_active"), {self.requester: -1})
		self.assertEqual(frappe.db.get_value("Employee", self.requester, "status"), "Active")

	def test_the_year_without_a_holiday_list_is_read_from_the_lists_in_force(self):
		# Only the made-up company: another company of the bench may have no list at all.
		others = frappe.get_all(
			"Employee", {"company": ["!=", fake.COMPANY], "status": "Active"}, pluck="name"
		)
		for name in others:
			frappe.db.set_value("Employee", name, "status", "Inactive")
		self.assertIsNone(workspace._holiday_year(getdate("2027-11-30")))
		self.assertEqual(workspace._holiday_year(getdate("2027-12-01")), 2028)
		self.assertEqual(workspace._holiday_year(getdate("2028-01-05")), 2028)

	def test_the_board_alone_gets_none_for_every_part_it_may_not_read(self):
		self.contract(self.requester, -345, 20)
		self.dependant(self.requester, 0)
		self.assertFalse(frappe.has_permission("Employee", "read", user=BOARD))
		frappe.set_user(BOARD)
		parts = (
			"probation",
			"contract",
			"no_contract",
			"left_active",
			"leave_check",
			"dependants",
			"joiners",
		)
		self.assertEqual(workspace.upcoming(), {**dict.fromkeys(parts), "no_account": []})

	def test_whose_annual_leave_the_last_night_left_to_hr_is_listed_once_with_the_reason(self):
		left = {"year_closed": [self.other], "more_than_earned": [self.requester, self.other], "errors": []}
		frappe.db.set_default(leave_month.CHECK, json.dumps(left), leave_month.MARKS)
		# a rollback keeps what was cached
		self.addCleanup(leave_month.clear_defaults_cache, leave_month.MARKS)
		frappe.db.set_value("Employee", self.requester, "status", "Left")
		adjustment = {
			"doctype": "Leave Adjustment",
			"name": "CHECK-1",
			"employee": self.other,
			"docstatus": 1,
		}
		frappe.get_doc(adjustment | {"leave_type": rules.ANNUAL_LEAVE}).db_insert()
		rows = self.upcoming()["leave_check"]
		self.assertEqual(
			[(row["name"], row["reason"], row["adjusted"]) for row in rows],
			[(self.other, "year_closed", True), (self.requester, "more_than_earned", False)],
		)
		self.assertEqual(
			set(rows[0]), {"name", "employee_name", "department", "date", "days", "reason", "adjusted"}
		)
		frappe.set_user(HR_READER)
		self.addCleanup(frappe.set_user, "Administrator")
		[entry] = [row for row in workspace.today()["work"] if row["key"] == "leave_check"]
		self.assertEqual((entry["count"], entry["urgent"]), (2, False))

	def dependant(self, employee: str, months: int, count: int = 1, **values) -> None:
		"""`count` dependants of a person whose deduction ends on the last day of the month `months` from this one."""
		doc = frappe.get_doc("Employee", employee)
		for number in range(count):
			doc.append(
				DEPENDANT_TABLE,
				{
					"full_name": f"Made-up Child {number}",
					"relation": "Con",
					"registered_from": "2026-01-01",
					"registered_to": get_last_day(add_months(nowdate(), months)),
					**values,
				},
			)
		doc.flags.ignore_mandatory = True
		doc.save(ignore_permissions=True)

	def test_who_loses_a_family_deduction_this_month_or_the_next_is_listed_without_the_dependant(self):
		self.dependant(self.requester, 0, count=2)
		self.dependant(self.other, 1)
		self.dependant(self.manager, 2)  # later
		self.dependant(self.hr, 0)
		frappe.db.set_value("Employee", self.hr, "status", "Left")
		mine = {self.requester, self.other, self.manager, self.hr}
		rows = [row for row in self.upcoming()["dependants"] if row["name"] in mine]
		self.assertEqual(
			[(row["name"], row["count"], getdate(row["date"])) for row in rows],
			[
				(self.requester, 2, get_last_day(nowdate())),
				(self.other, 1, get_last_day(add_months(nowdate(), 1))),
			],
		)
		self.assertEqual(set(rows[0]), {"name", "employee_name", "department", "date", "days", "count"})


class TestToday(RequestsCase):
	"""Each count of "Việc hôm nay" is the number of rows of the screen it opens."""

	def setUp(self):
		super().setUp()
		fake.make_user(HR_READER, "HR User")

	def as_hr(self, method, *args, **kwargs):
		frappe.set_user(HR_READER)
		try:
			return method(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def work(self) -> dict:
		answer = self.as_hr(workspace.today)
		self.assertEqual(answer["failed"], [])
		return {(row["key"], row.get("month")): row for row in answer["work"]}

	def workday(self, employee: str, month: str, **values) -> None:
		doc = frappe.get_doc(
			{
				"doctype": workday.DOCTYPE,
				"employee": employee,
				"month": month,
				**dict.fromkeys(workday.TOTALS, 0.0),
				**values,
			}
		)
		doc.flags.workday_calculation = True
		doc.insert(ignore_permissions=True)

	def pending(self, days_ago: int) -> str:
		doc = self.request()
		frappe.db.set_value(
			doc.doctype,
			doc.name,
			{"status": rules.PENDING, "creation": add_days(now_datetime(), -days_ago)},
			update_modified=False,
		)
		return doc.name

	def filed(self, first: str, last: str, status: str, session: str = rules.MORNING) -> None:
		doc = self.request()
		values = {"status": status, "session": session}
		values |= {"start_at": f"{first} 07:30:00", "end_at": f"{last} 11:30:00"}
		frappe.db.set_value(doc.doctype, doc.name, values, update_modified=False)

	def test_the_requests_are_the_rows_of_the_pending_list(self):
		self.pending(0)
		self.pending(5)
		entry = self.work()["requests", None]
		listed = self.as_hr(workspace.request_list, status=rules.PENDING, limit=200, pages=5)
		self.assertEqual(entry["count"], len(listed))
		self.assertEqual(entry["overdue"], sum(row["overdue"] for row in listed))
		self.assertEqual(entry["oldest_days"], listed[0]["waiting_days"])
		self.assertTrue(entry["urgent"])

	def test_the_blocked_people_are_those_of_the_board_of_each_open_month(self):
		self.workday(self.requester, "2027-01", blocked=1, unverified_checkins=2)
		self.workday(self.other, "2027-01", blocked=1, unverified_checkins=1)
		self.workday(self.manager, "2027-01")
		self.workday(self.requester, "2027-02", blocked=1, unverified_checkins=1)
		work = self.work()
		for month in ("2027-01", "2027-02"):
			people = self.as_hr(board.board, month)["people"]
			self.assertEqual(work["attendance", month]["count"], sum(p["blocked"] for p in people))
		self.assertGreaterEqual(work["attendance", "2027-01"]["count"], 2)

	def test_the_queue_of_each_open_month_is_the_one_its_board_shows(self):
		def day(month: int, number: int, **flags) -> dict:
			return {"date": date(2027, month, number), "day_cap": 1.0, **flags}

		def in_order(queue: list[dict]) -> list[dict]:
			return sorted(queue, key=lambda row: (row["kind"], row["employee"], row["date"] or ""))

		self.workday(
			self.requester,
			"2027-02",
			days=[day(2, 1, forgot_out=1), day(2, 2, forgot_out=1), day(2, 3, wrong_location=1)],
		)
		self.workday(self.other, "2027-02", blocked=1, days=[day(2, 1, late=1)])
		self.workday(self.manager, "2027-02", days=[day(2, 4, wrong_location=1)])  # locked below
		frappe.db.set_value(workday.DOCTYPE, {"employee": self.manager, "month": "2027-02"}, "locked", 1)
		self.workday(self.requester, "2027-03", blocked=1)
		self.workday(self.requester, "2027-04", days=[day(4, 1, wrong_location=1)])
		frappe.db.set_value(workday.DOCTYPE, {"month": "2027-04"}, "locked", 1)
		self.filed("2027-02-01", "2027-02-01", rules.APPROVED, rules.FULL_DAY)  # explains that missed punch
		self.filed("2027-02-26", "2027-03-02", rules.PENDING)  # touches both months

		months = ["2027-02", "2027-03"]
		together = self.as_hr(board.queues_of, months)
		for month in months:
			shown = self.as_hr(board.board, month)["queue"]
			self.assertEqual(in_order(together[month]), in_order(shown))
			self.assertEqual(in_order(self.as_hr(board.queues_of, [month])[month]), in_order(shown))
		self.assertEqual(
			[row["kind"] for row in in_order(together["2027-02"])],
			["blocked", "day", "day", "day", "pending"],
		)
		work = self.work()
		entry = work["board_queue", "2027-02"]
		self.assertEqual((entry["count"], entry["unverified"]), (5, 1))
		# Unverified punches and a pending request alone have their own entries.
		self.assertNotIn(("board_queue", "2027-03"), work)
		self.assertNotIn(("board_queue", "2027-04"), work)

	def test_closed_check_in_is_urgent_work_and_goes_once_it_is_open(self):
		for opened, expected in ((False, 1), (True, 0)):
			with self.subTest(opened), patch("vet_hrm.portal._is_open", return_value=opened):
				entry = self.work().get(("checkin_closed", None), {"count": 0, "urgent": True})
				self.assertEqual((entry["count"], entry["urgent"]), (expected, True))

	def test_an_office_network_nobody_punched_through_today_is_work_from_ten_people_on(self):
		punch = lambda number, by_network=0: frappe._dict(  # noqa: E731
			{"employee": f"MAU-{number}", checkin.BY_NETWORK: by_network}
		)
		ten = [punch(number) for number in range(10)]
		for listed, punches, expected in (
			(["8.8.8.8"], [*ten, punch(0)], 10),
			(["8.8.8.8"], [*ten[1:], punch(1)], None),
			(["8.8.8.8"], [*ten, punch(10, 1)], None),
			(None, ten, None),
		):
			with (
				self.subTest(listed=listed, punches=len(punches)),
				patch.dict(frappe.local.conf, {checkin.NETWORKS: listed}),
				patch("vet_hrm.workspace.frappe.get_all", return_value=punches) as read,
			):
				work = workspace._office_network_work(date(2027, 1, 4))
				self.assertEqual(work[0]["count"] if work else None, expected)
				self.assertEqual(read.call_count, int(listed is not None))
				if listed:
					self.assertEqual(
						read.call_args.kwargs["filters"],
						{"time": [">=", date(2027, 1, 4)], "custom_vet_source": "self"},
					)
		# The question itself, on the real table.
		with patch.dict(frappe.local.conf, {checkin.NETWORKS: ["8.8.8.8"]}):
			self.assertEqual(workspace._office_network_work(date(2099, 1, 1)), [])

	def test_the_complaints_hr_has_not_closed_are_counted(self):
		before = self.work().get(("complaints", None), {}).get("count", 0)
		for status in ("Open", "Investigated", "Invalid"):
			doc = frappe.get_doc(
				{
					"doctype": "Employee Grievance",
					"raised_by": self.requester,
					"date": nowdate(),
					"subject": "Workday 2027-01",
					"description": "Made up",
				}
			)
			doc.flags.ignore_links = doc.flags.ignore_mandatory = True
			doc.insert(ignore_permissions=True)
			frappe.db.set_value(doc.doctype, doc.name, "status", status)
		entry = self.work()["complaints", None]
		self.assertEqual(entry, {"key": "complaints", "count": before + 2, "urgent": False})

	def test_the_queries_do_not_grow_with_the_open_months(self):
		def missed(number: int) -> None:
			# The last recompute read the month up to the 2nd: that day, with no row, is blank for both.
			frappe.db.set_default(
				workday.RUN_DAY.format(f"2027-{number:02d}"), f"2027-{number:02d}-03", workday.MARKS
			)
			for employee in (self.requester, self.other):
				day = {"date": date(2027, number, 1), "day_cap": 1.0, "forgot_out": 1}
				self.workday(employee, f"2027-{number:02d}", days=[day])
			self.filed(f"2027-{number:02d}-01", f"2027-{number:02d}-01", rules.APPROVED)

		def counted() -> tuple[int, int]:
			frappe.clear_cache()
			return self.queries(), self.queries()

		missed(2)
		one = counted()
		missed(3)
		two = counted()
		print(
			f"queries of today with missed punches, from empty caches and after that: {one} with 1 open month, "
			f"{two} with 2"
		)
		work = self.work()
		for month in ("2027-02", "2027-03"):
			self.assertEqual(work["board_queue", month]["count"], 4)  # a missed punch and a blank day each
		self.assertLessEqual(two[0], one[0])
		self.assertLessEqual(two[1], one[1])

	def test_the_dates_are_the_rows_of_the_panel_beside_them(self):
		frappe.db.set_value("Employee", self.other, "relieving_date", add_days(nowdate(), -3))
		frappe.db.set_value("Employee", self.requester, "scheduled_confirmation_date", add_days(nowdate(), 4))
		work, dates = self.work(), self.as_hr(workspace.upcoming)
		for key in ("left_active", "probation", "no_contract"):
			self.assertEqual(work[key, None]["count"], len(dates[key]))
		self.assertGreaterEqual(work["left_active", None]["days"], 3)

	def test_the_leave_to_post_is_the_list_of_its_screen(self):
		rows = [{"name": "L-1", "from_date": getdate("2027-01-04"), "to_date": getdate("2027-01-05")}]
		with patch.object(approval, "leave_awaiting_submit", lambda: rows):
			entry = self.work()["leave_to_submit", None]
		self.assertEqual((entry["count"], entry["from_date"]), (1, rows[0]["from_date"]))

	def pay_month(self, month: str, status: str, people: list[str]) -> None:
		"""A payroll month with a draft slip of each person, written as rows: no pay is computed."""
		frappe.get_doc(
			{
				"doctype": "VET Payroll Month",
				"name": month,
				"month": month,
				"company": fake.COMPANY,
				"status": status,
			}
		).db_insert()
		for employee in people:
			frappe.get_doc(
				{
					"doctype": "Salary Slip",
					"name": f"TODAY-{month}-{employee}",
					"employee": employee,
					"employee_name": employee,
					"company": fake.COMPANY,
					"custom_vn_payroll_month": month,
					"custom_vn_paid_via_lark": 0,
				}
			).db_insert()

	def test_the_gaps_of_the_pay_are_the_flags_of_the_pay_sheet(self):
		people = [self.requester, self.other, self.manager]
		frappe.db.set_value("Employee", self.requester, "custom_misa_code", "TODAY-1")
		frappe.get_doc(
			{"doctype": "VET Employee Bank", "name": "TODAY-BANK", "employee": self.other}
		).db_insert()
		self.pay_month("2098-01", "Confirmed", people)
		work, flags = self.work(), payrun._sheet("2098-01")["totals"]["flags"]
		self.assertEqual((flags["no_bank"], flags["no_misa_code"]), (2, 2))
		for key in ("no_bank", "no_misa_code"):
			self.assertEqual(work[key, "2098-01"]["count"], flags[key])
		self.assertTrue(work["no_bank", "2098-01"]["urgent"])
		# Paid: the account holds nothing up any more, the MISA file still needs the code.
		frappe.db.set_value("VET Payroll Month", "2098-01", "status", "Paid")
		self.assertEqual({key for key, month in self.work() if month == "2098-01"}, {"no_misa_code"})

	def test_the_board_is_told_of_the_requests_at_its_step_alone(self):
		name = self.pending(0)
		self.workday(self.requester, "2027-01", blocked=1)
		frappe.set_user(BOARD)
		before = sum(row["count"] for row in workspace.today()["work"])
		frappe.db.set_value("VET HR Request", name, "waiting_on", rules.CEO)
		answer = workspace.today()
		self.assertEqual([row["key"] for row in answer["work"]], ["requests"])
		self.assertEqual(answer["work"][0]["count"], before + 1)
		self.assertEqual(answer["failed"], [])

	def queries(self) -> int:
		counted, run = [], frappe.db.sql

		def sql(*args, **kwargs):
			counted.append(1)
			return run(*args, **kwargs)

		with patch.object(frappe.db, "sql", sql):
			self.as_hr(workspace.today)
		return len(counted)

	def test_the_queries_do_not_grow_with_the_people(self):
		def fill(people: list[str], month: str) -> None:
			for employee in people:
				self.workday(employee, month, blocked=1)
				frappe.db.set_value("Employee", employee, "relieving_date", add_days(nowdate(), -3))
			self.pending(5)

		fill([self.requester], "2027-01")
		self.pay_month("2098-01", "Slips drafted", [self.requester])
		# Both from empty caches, so a read of each person's record would show; a new employee empties some of them anyway.
		frappe.clear_cache()
		few = self.queries()
		more = [fake.make_employee(f"Test Today {n}") for n in range(8)]
		fill([*more, self.other], "2027-01")
		self.pay_month("2098-02", "Slips drafted", [self.requester, self.other, *more])
		frappe.clear_cache()
		many, warm = self.queries(), self.queries()
		print(
			f"queries of today: {few} with 1 person and {many} with 10 from empty caches, {warm} after that"
		)
		self.assertLessEqual(many, few)
		# One read per kind of work, the open complaints included, two for who has no manager (the people, then who of them is
		# the board) and two for whether check-in is open.
		self.assertLessEqual(warm, 30)
