"""The attendance board on the test site: who may read and who may write, that its queue and totals count what its rows
show, that HR's edits keep their history and a locked month is read-only. Made-up people; each record is written as the
engine writes it (the calculation flag) and the requests of a person are stubbed."""

from datetime import date
from unittest.mock import patch

import frappe

from vet_hrm.attendance import board, workday
from vet_hrm.requests import api, rules
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.test_requests import BOARD, HR, REQUEST, REQUESTER, RequestsCase

MONTH = "2027-01"
# HR people who are not an Employee: a user who is one is narrowed by the User Permission of their own Employee.
MANAGER_USER = "board-manager@example.test"
HR_USER = "board-hr@example.test"


def day(number: int, **values) -> dict:
	return {"date": date(2027, 1, number), "day_cap": 1.0, **values}


class TestAttendanceBoard(RequestsCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		workday.install()
		fake.make_user(MANAGER_USER, "HR Manager")
		fake.make_user(HR_USER, "HR User")
		cls.late, cls.missing, cls.clean = cls.requester, cls.other, cls.hr
		fake.give_holiday_lists(2027)

	def setUp(self):
		super().setUp()
		self.by_date = {}
		stub = patch.object(
			board,
			"month_requests_of",
			lambda employees, month: {e: self.by_date[e] for e in employees if e in self.by_date},
		)
		stub.start()
		self.addCleanup(stub.stop)
		self.record(
			self.late,
			[day(4, late=1, day_final=0.5, punch_total=0.5, morning=0.5), day(5, early=1, day_final=0.5)],
			punch_total=1.0,
			day_total=1.0,
		)
		self.record(
			self.missing,
			[day(4, forgot_out=1), day(5, wrong_location=1), day(6, forgot_out=1, wrong_location=1)],
		)
		self.record(self.clean, [day(4, day_final=1.0, punch_total=1.0)], punch_total=1.0, day_total=1.0)

	def record(self, employee: str, days: list[dict], **values):
		doc = frappe.get_doc(
			{
				"doctype": workday.DOCTYPE,
				"employee": employee,
				"month": MONTH,
				"days": days,
				**dict.fromkeys(workday.TOTALS, 0.0),
				**values,
			}
		)
		doc.flags.workday_calculation = True
		return doc.insert(ignore_permissions=True)

	def as_user(self, user: str, method, *args, **kwargs):
		frappe.set_user(user)
		try:
			return method(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def test_the_queue_has_a_row_for_each_person_day_and_pending_request(self):
		pending = self.request(REQUESTER, start_at="2027-01-11 07:30:00", end_at="2027-01-11 11:30:00")
		frappe.db.set_value(pending.doctype, pending.name, "status", rules.PENDING)
		answer = self.as_user(HR_USER, board.board, MONTH)
		mine = {self.late, self.missing, self.clean}
		self.assertTrue(mine <= {p["employee"] for p in answer["people"]})
		queue = [row for row in answer["queue"] if row["employee"] in mine]
		self.assertEqual(
			[(row["kind"], row["date"]) for row in queue if row["employee"] == self.missing],
			[("day", "2027-01-04"), ("day", "2027-01-05"), ("day", "2027-01-06")],
		)
		self.assertEqual(
			[row["reasons"] for row in queue if row["kind"] == "day"],
			[["missing"], ["wrong_location"], ["missing", "wrong_location"]],
		)
		self.assertEqual([row["request"] for row in queue if row["kind"] == "pending"], [pending.name])
		self.assertEqual(len(queue), 4)

	def test_the_pending_requests_of_a_day_are_queued_by_name_whatever_their_hours(self):
		first, second = (
			self.request(
				REQUESTER, start_at=f"2027-01-{number} 07:30:00", end_at=f"2027-01-{number} 11:30:00"
			)
			for number in (11, 12)
		)
		for doc, hours in ((first, ("13:30:00", "17:30:00")), (second, ("07:30:00", "11:30:00"))):
			start, end = (f"2027-01-11 {hour}" for hour in hours)
			frappe.db.set_value(
				doc.doctype, doc.name, {"status": rules.PENDING, "start_at": start, "end_at": end}
			)
		queue = self.as_user(HR_USER, board.board, MONTH)["queue"]
		mine = [r["request"] for r in queue if r["kind"] == "pending" and r["employee"] == self.late]
		self.assertEqual(mine, [first.name, second.name])

	def test_each_person_has_their_department_for_who_may_read_employees(self):
		def departments(user: str) -> dict:
			people = self.as_user(user, board.board, MONTH)["people"]
			return {p["employee"]: p["department"] for p in people}

		expected = frappe.db.get_value("Employee", self.late, "department")
		self.assertTrue(expected)
		self.assertEqual(departments(HR_USER)[self.late], expected)
		self.assertIsNone(departments(BOARD)[self.late])

	def test_a_request_that_covers_a_missing_punch_takes_it_off_the_queue(self):
		self.by_date[self.missing] = [
			{
				"date": date(2027, 1, 4),
				"session": rules.FULL_DAY,
				"type": "Giải trình công",
				"uses_annual_leave": 0,
				"cong": 1,
			}
		]
		queue = self.as_user(HR_USER, board.board, MONTH)["queue"]
		self.assertEqual(
			[row["date"] for row in queue if row["kind"] == "day" and row["employee"] == self.missing],
			["2027-01-05", "2027-01-06"],
		)

	def ran_on(self, day_of_run: str) -> None:
		frappe.db.set_default(workday.RUN_DAY.format(MONTH), day_of_run, workday.MARKS)

	def absent(self, employee: str) -> list[tuple]:
		queue = self.as_user(HR_USER, board.board, MONTH)["queue"]
		counted = [
			row
			for row in board.queues_of([MONTH])[MONTH]
			if (row["kind"], row["employee"]) == ("absent", employee)
		]
		shown = [row for row in queue if (row["kind"], row["employee"]) == ("absent", employee)]
		self.assertEqual(counted, shown)
		return [(row["date"], row["count"]) for row in shown]

	def test_the_blank_working_days_of_a_person_are_one_item(self):
		self.assertEqual(self.absent(self.clean), [])  # no recompute has read the month
		self.ran_on("2027-01-09")
		# Friday the 1st to Friday the 8th, without Sunday the 3rd and the 4th, which has a row.
		self.assertEqual(self.absent(self.clean), [("2027-01-01", 6)])
		# A request approved after that recompute has no row yet: its day is not blank.
		self.by_date[self.clean] = [
			{
				"date": date(2027, 1, 1),
				"session": rules.FULL_DAY,
				"type": "Giải trình công",
				"uses_annual_leave": 0,
				"cong": 1,
			}
		]
		with patch.object(board, "requests_of_months", lambda employees, months: [self.by_date]):
			self.assertEqual(self.absent(self.clean), [("2027-01-02", 5)])

	def test_nobody_blocked_or_paid_the_full_standard_days_has_blank_days(self):
		self.ran_on("2027-01-09")
		name = frappe.db.get_value(workday.DOCTYPE, {"employee": self.late, "month": MONTH})
		frappe.db.set_value(workday.DOCTYPE, name, "blocked", 1)
		self.assertEqual(self.absent(self.late), [])
		with patch.object(workday, "full_cong", lambda employees, months: [{self.clean} for _ in months]):
			self.assertEqual(self.absent(self.clean), [])
			self.assertNotEqual(self.absent(self.missing), [])

	def test_a_request_outside_the_employment_dates_shows_no_credit_and_explains_nothing(self):
		def asked(number: int) -> dict:
			return {
				"date": date(2027, 1, number),
				"session": rules.FULL_DAY,
				"type": rules.SHORT_LEAVE,
				"uses_annual_leave": 1,
				"cong": 1,
			}

		self.by_date = {self.missing: [asked(4)], self.clean: [asked(4), asked(5)]}
		for dates in (
			{"date_of_joining": "2027-01-05"},
			{"date_of_joining": "2025-01-01", "relieving_date": "2027-01-03"},
		):
			for employee in (self.missing, self.clean):
				frappe.db.set_value("Employee", employee, dates)
			panel = self.as_user(HR_USER, board.person_month, self.missing, MONTH)
			[row] = panel["days"][0]["requests"]
			self.assertEqual((row["cong"], row["outside_employment"]), (0, True))
			self.assertEqual(panel["days"][0]["chips"], ["missing"])
			answer = self.as_user(HR_USER, board.board, MONTH)
			queue = [row for row in answer["queue"] if row["kind"] == "day"]
			self.assertEqual(
				[row["date"] for row in queue if row["employee"] == self.missing],
				["2027-01-04", "2027-01-05", "2027-01-06"],
			)
			# The request makes no exception of its own on a day without a missing punch.
			self.assertEqual([row for row in queue if row["employee"] == self.clean], [])
		# Inside the dates the same request explains the missing punch and keeps its credit.
		frappe.db.set_value("Employee", self.missing, "relieving_date", "2027-01-04")
		panel = self.as_user(HR_USER, board.person_month, self.missing, MONTH)
		[row] = panel["days"][0]["requests"]
		self.assertEqual((row["cong"], row["outside_employment"]), (1, False))
		self.assertEqual((panel["days"][0]["chips"], panel["days"][0]["reasons"]), (["missing", "leave"], []))

	def test_a_person_has_their_chips_and_totals(self):
		answer = self.as_user(HR_USER, board.board, MONTH)
		person = next(p for p in answer["people"] if p["employee"] == self.late)
		self.assertEqual(person["days"], {"4": ["late"], "5": ["early"]})
		self.assertEqual(person["totals"]["punch_total"], 1.0)
		self.assertIsNone(person["totals"]["override_total"])

	def test_the_viewer_reads_but_staff_do_not(self):
		for method, args in ((board.board, (MONTH,)), (board.person_month, (self.late, MONTH))):
			self.assertTrue(self.as_user(BOARD, method, *args))
			with self.assertRaises(frappe.PermissionError):
				self.as_user(REQUESTER, method, *args)

	def test_only_hr_manager_writes(self):
		for user in (HR_USER, BOARD, REQUESTER):
			with self.assertRaises(frappe.PermissionError):
				self.as_user(user, board.adjust, self.late, MONTH, 0.5, 0, 0, "Because")
			with self.assertRaises(frappe.PermissionError):
				self.as_user(user, board.lock_month, MONTH, "Because")
		self.assertTrue(self.as_user(HR_USER, board.board, MONTH)["can_write"] is False)
		self.assertTrue(self.as_user(MANAGER_USER, board.board, MONTH)["can_write"])

	def test_an_adjustment_needs_a_reason_and_keeps_its_history(self):
		with self.assertRaises(frappe.ValidationError):
			self.as_user(MANAGER_USER, board.adjust, self.late, MONTH, 0.5, 0, 0, "  ")
		answer = self.as_user(MANAGER_USER, board.adjust, self.late, MONTH, 0.5, 0, 0, "Forgot to punch")
		self.assertEqual(answer["month_total"], 1.5)
		name = frappe.db.get_value(workday.DOCTYPE, {"employee": self.late, "month": MONTH})
		self.assertTrue(frappe.db.exists("Version", {"ref_doctype": workday.DOCTYPE, "docname": name}))
		panel = self.as_user(HR_USER, board.person_month, self.late, MONTH)
		self.assertEqual(
			(panel["totals"]["manual_extra"], panel["adjustment_reason"]), (0.5, "Forgot to punch")
		)

	def test_an_override_replaces_the_total_and_stays_within_the_standard_days(self):
		self.as_user(MANAGER_USER, board.adjust, self.late, MONTH, 0, 1, 20, "Agreed with the manager")
		person = next(
			p for p in self.as_user(HR_USER, board.board, MONTH)["people"] if p["employee"] == self.late
		)
		self.assertEqual((person["totals"]["override_total"], person["totals"]["month_total"]), (20, 20))
		with self.assertRaises(frappe.ValidationError):
			self.as_user(MANAGER_USER, board.adjust, self.late, MONTH, 0, 1, 99, "Too many")

	def test_a_locked_month_is_read_only_and_asks_for_a_reason_to_open(self):
		with patch.object(workday, "assert_ready"), patch.object(workday, "_recompute"):
			with self.assertRaises(frappe.ValidationError):
				self.as_user(MANAGER_USER, board.lock_month, MONTH, " ")
			locked = self.as_user(MANAGER_USER, board.lock_month, MONTH, "Payroll closes")
		self.assertGreaterEqual(locked, 3)
		answer = self.as_user(HR_USER, board.board, MONTH)
		self.assertEqual((answer["locked"], answer["locked_count"]), (True, len(answer["people"])))
		with self.assertRaises(frappe.ValidationError):
			self.as_user(MANAGER_USER, board.adjust, self.late, MONTH, 0.5, 0, 0, "Too late")
		name = frappe.db.get_value(workday.DOCTYPE, {"employee": self.late, "month": MONTH})
		self.assertTrue(
			frappe.db.exists("Comment", {"reference_name": name, "content": ("like", "%Payroll closes%")})
		)
		with self.assertRaises(frappe.ValidationError):
			self.as_user(MANAGER_USER, workday.unlock, MONTH, " ")
		self.as_user(MANAGER_USER, workday.unlock, MONTH, "A request came late")
		self.assertFalse(self.as_user(HR_USER, board.board, MONTH)["locked"])

	def test_the_viewer_does_not_see_the_type_of_a_health_request(self):
		self.by_date[self.late] = [
			{
				"date": date(2027, 1, 4),
				"session": rules.FULL_DAY,
				"type": "Nghỉ Ốm đau (Bản thân)",
				"uses_annual_leave": 0,
				"cong": 1,
			}
		]
		seen = {user: self.as_user(user, board.person_month, self.late, MONTH) for user in (HR_USER, BOARD)}
		self.assertEqual(seen[HR_USER]["days"][0]["requests"][0]["type"], "Nghỉ Ốm đau (Bản thân)")
		self.assertIsNone(seen[BOARD]["days"][0]["requests"][0]["type"])

	def test_the_viewer_does_not_see_a_health_type_that_hr_added(self):
		kind = frappe.copy_doc(frappe.get_doc("VET Request Type", "Nghỉ khám sức khoẻ định kỳ"))
		kind.request_type = "Test health type of HR"
		kind.insert(ignore_permissions=True)
		self.by_date[self.late] = [
			{
				"date": date(2027, 1, 4),
				"session": rules.FULL_DAY,
				"type": kind.name,
				"uses_annual_leave": 0,
				"cong": 1,
			}
		]
		seen = {user: self.as_user(user, board.person_month, self.late, MONTH) for user in (HR_USER, BOARD)}
		self.assertEqual(seen[HR_USER]["days"][0]["requests"][0]["type"], kind.name)
		self.assertIsNone(seen[BOARD]["days"][0]["requests"][0]["type"])

	def test_the_viewer_reads_neither_the_type_nor_the_hours_of_a_private_request_that_waits(self):
		kind = "Nghỉ khám sức khoẻ định kỳ"
		name = self.request(
			REQUESTER, kind=kind, start_at="2027-01-11 07:30:00", end_at="2027-01-11 11:30:00"
		).name
		frappe.db.set_value(REQUEST, name, {"status": rules.PENDING, "waiting_on": rules.CEO})
		seen = {}
		for user in (HR_USER, BOARD):
			queue = self.as_user(user, board.board, MONTH)["queue"]
			[row] = [row for row in queue if row.get("request") == name]
			seen[user] = (row["request_type"], row["start_at"], row["end_at"])
		self.assertEqual(seen[HR_USER], (kind, "2027-01-11 07:30:00", "2027-01-11 11:30:00"))
		self.assertEqual(seen[BOARD], (None, "2027-01-11 00:00:00", "2027-01-11 23:59:59"))

	def test_the_viewer_does_not_read_the_reason_of_an_adjustment(self):
		self.as_user(MANAGER_USER, board.adjust, self.late, MONTH, 0.5, 0, 0, "Doctor's note")
		seen = {user: self.as_user(user, board.person_month, self.late, MONTH) for user in (HR_USER, BOARD)}
		self.assertEqual(seen[HR_USER]["adjustment_reason"], "Doctor's note")
		self.assertIsNone(seen[BOARD]["adjustment_reason"])
		# Not only this endpoint: the form and the lists of the doctype keep the field from the viewer as well.
		name = frappe.db.get_value(workday.DOCTYPE, {"employee": self.late, "month": MONTH})
		frappe.set_user(BOARD)
		try:
			doc = frappe.get_doc(workday.DOCTYPE, name)
			self.assertFalse(doc.has_permlevel_access_to("adjustment_reason"))
			self.assertTrue(doc.has_permlevel_access_to("manual_extra"))
		finally:
			frappe.set_user("Administrator")

	def test_a_month_copied_from_the_base_is_not_adjusted_here(self):
		name = frappe.db.get_value(workday.DOCTYPE, {"employee": self.late, "month": MONTH})
		frappe.db.set_value(workday.DOCTYPE, name, "lark", workday.LARK_COPY)
		with self.assertRaises(frappe.ValidationError):
			self.as_user(MANAGER_USER, board.adjust, self.late, MONTH, 0.5, 0, 0, "Because")

	def on_leave(self, employee: str) -> None:
		"""An approved half-day leave on the 4th, written as it is."""
		name = self.request(HR, employee=employee).name
		frappe.db.set_value(REQUEST, name, {"status": rules.APPROVED, "request_type": rules.SHORT_LEAVE})

	def test_the_queries_of_the_board_do_not_grow_with_the_people_who_asked(self):
		def queries() -> int:
			counted, run = [], frappe.db.sql

			def sql(*args, **kwargs):
				counted.append(1)
				return run(*args, **kwargs)

			frappe.clear_cache()
			self.as_user(HR_USER, board.board, MONTH)  # the caches of the DocTypes and the roles are full
			with patch.object(frappe.db, "sql", sql):
				self.as_user(HR_USER, board.board, MONTH)
			return len(counted)

		people = [fake.make_employee(f"Test Board {n}") for n in range(9)]
		for employee in people:
			self.record(employee, [day(4)])
		with patch.object(board, "month_requests_of", api.month_requests_of):
			self.on_leave(self.late)
			one = queries()
			for employee in people:
				self.on_leave(employee)
			ten = queries()
			rows = self.as_user(HR_USER, board.board, MONTH)["people"]
		print(f"queries of the board with 1 and 10 people who asked: {one} and {ten}")
		self.assertEqual(ten, one)
		ours = {self.late, self.missing, self.clean, *people}
		away = {row["employee"] for row in rows if "leave" in row["days"].get("4", [])} & ours
		self.assertEqual(away, {self.late, *people})

	def test_a_person_month_needs_an_employee(self):
		with self.assertRaises(frappe.ValidationError):
			self.as_user(HR_USER, board.person_month, "", MONTH)

	def test_the_board_reads_more_than_a_thousand_day_rows_without_a_cut(self):
		name = frappe.db.get_value(workday.DOCTYPE, {"employee": self.clean, "month": MONTH})
		for n in range(1100):
			frappe.get_doc(
				{
					**day(1 + n % 28, day_final=1.0),
					"doctype": board.DAY,
					"parent": name,
					"parenttype": workday.DOCTYPE,
					"parentfield": "days",
					"idx": 10 + n,
				}
			).db_insert()
		self.assertEqual(len(board._days_by_record([name])[name]), 1101)
		answer = self.as_user(HR_USER, board.person_month, self.clean, MONTH)
		self.assertEqual(len(answer["days"]), 1101)
