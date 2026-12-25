"""The report of a month on the test site: who reads it and what a reader outside HR is not told, the figures of a
department of its own against records made here and against the attendance board, what is not known, and that the reads
do not grow with the people. Made-up people; a workday record is written as the engine writes it (the calculation flag)."""

import json
from collections import Counter
from unittest.mock import patch

import frappe

from vet_hrm import hr_report
from vet_hrm import hr_report_rules as report
from vet_hrm.attendance import board, workday
from vet_hrm.requests import rules
from vet_hrm.tests import fake_requests as fake
from vet_hrm.tests.test_requests import BOARD, HR, REQUEST, REQUESTER, RequestsCase

# Begins on a Monday and has no holiday of the test list.
MONTH = "2027-03"
# HR people who are not an Employee: a user who is one is narrowed by the User Permission of their own Employee.
MANAGER_USER = "report-manager@example.test"
HR_USER = "report-hr@example.test"
PAYROLL_USER = "report-payroll@example.test"
SICK, OVERTIME = "Nghỉ Ốm đau (Bản thân)", "Tăng ca"
SUSPENDED = "Tạm hoãn Hợp đồng lao động"


class TestMonthReport(RequestsCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		workday.install()
		fake.make_user(MANAGER_USER, "HR Manager")
		fake.make_user(HR_USER, "HR User")
		fake.make_user(PAYROLL_USER, "VET Payroll Reader")
		cls.department = (
			frappe.get_doc(
				{"doctype": "Department", "department_name": "Phòng Báo Cáo Thử", "company": fake.COMPANY}
			)
			.insert(ignore_permissions=True)
			.name
		)
		cls.first, cls.second = (
			fake.make_employee(f"Test Report {letter}", department=cls.department) for letter in "AB"
		)

	def report(self, month: str = MONTH, user: str = HR_USER) -> dict:
		frappe.set_user(user)
		try:
			return hr_report.month_report(month)
		finally:
			frappe.set_user("Administrator")

	def row(self, month: str = MONTH) -> dict:
		"""The figures of the department of these tests."""
		return next(row for row in self.report(month)["departments"] if row["department"] == self.department)

	def record(self, employee: str, month: str = MONTH, days: dict | None = None, **values) -> None:
		"""A workday record; `days` holds the flags of each day by its number."""
		doc = frappe.get_doc(
			{
				"doctype": workday.DOCTYPE,
				"employee": employee,
				"month": month,
				"days": [
					{"date": f"{month}-{number:02}", "day_cap": 1.0, **flags}
					for number, flags in (days or {}).items()
				],
				**dict.fromkeys(workday.TOTALS, 0.0),
				**values,
			}
		)
		doc.flags.workday_calculation = True
		doc.insert(ignore_permissions=True)

	def asked(self, employee: str, kind: str, first: str, last: str | None = None, **values) -> None:
		"""An approved request of whole days, written as its approval leaves it."""
		name = self.request(HR, employee=employee).name
		frappe.db.set_value(
			REQUEST,
			name,
			{
				"request_type": kind,
				"is_health": frappe.db.get_value("VET Request Type", kind, "is_health"),
				"status": rules.APPROVED,
				"session": rules.FULL_DAY,
				"start_at": f"{first} 07:30:00",
				"end_at": f"{last or first} 16:30:00",
				**values,
			},
		)

	def overtime(self, employee: str, day: str) -> None:
		"""Two hours and a half."""
		self.asked(employee, OVERTIME, day, start_at=f"{day} 18:00:00", end_at=f"{day} 20:30:00")

	def test_hr_and_the_board_read_it_and_nobody_else(self):
		for user in (HR_USER, MANAGER_USER, BOARD):
			self.assertEqual(self.report(user=user)["months"][-1]["month"], MONTH)
		for user in (REQUESTER, PAYROLL_USER):
			with self.subTest(user), self.assertRaises(frappe.PermissionError):
				self.report(user=user)

	def test_an_empty_month_is_the_last_one_that_is_over(self):
		frappe.local.response_headers.clear()
		with patch.object(hr_report, "nowdate", return_value="2027-03-31"):
			last = self.report("")["months"]
			current = self.report("2027-03")["months"]
		self.assertEqual([row["month"] for row in last], report.window("2027-02"))
		self.assertEqual({row["running"] for row in last}, {False})
		self.assertEqual([row["running"] for row in current[-2:]], [False, True])  # its last day is still on
		self.assertEqual(frappe.local.response_headers["Cache-Control"], "private, no-store")

	def test_a_wrong_month_is_refused(self):
		for month in ("2027-13", "2027-3", "0001-01", "2027-03-01", "03/2027"):
			with self.subTest(month), self.assertRaises(frappe.ValidationError):
				self.report(month)

	def test_each_figure_of_a_department_is_that_of_its_records(self):
		flags = {1: {"late": 1}, 2: {"late": 1, "early": 1}, 3: {"forgot_out": 1}}
		self.record(self.first, days=flags, day_total=20.5)
		self.record(self.second, days={1: {}}, day_total=22)
		self.asked(self.first, rules.UNPAID_LEAVE, "2027-03-04", "2027-03-06")  # Thursday to Saturday
		self.asked(self.second, SICK, "2027-02-26", "2027-03-01")  # Friday to Monday
		self.overtime(self.first, "2027-03-09")
		fake.make_employee("Test Report C", department=self.department, date_of_joining="2027-03-15")
		left = fake.make_employee("Test Report D", department=self.department)
		frappe.db.set_value("Employee", left, {"relieving_date": "2027-03-31", "status": "Left"})
		self.assertEqual(
			self.row(),
			{
				"department": self.department,
				"people": 4,
				"joined": 1,
				"left": 1,
				"paid_days": 42.5,
				"late": 2,
				"early": 1,
				"forgot_out": 1,
				"leave_days": 3.5,
				"overtime_hours": 2.5,
			},
		)
		february = self.row("2027-02")
		self.assertEqual((february["people"], february["leave_days"]), (3, 1.5))
		self.assertEqual((february["paid_days"], february["late"]), (None, None))
		self.assertEqual(self.row("2027-04")["people"], 3)
		answer = self.report()
		for figure in report.FIGURES:
			total = sum(row[figure] or 0 for row in answer["departments"])
			self.assertAlmostEqual(answer["months"][-1][figure], total, 3, figure)

	def test_the_workdays_are_those_of_the_attendance_board(self):
		flags = {1: {"late": 1}, 2: {"late": 1, "early": 1}, 3: {"forgot_out": 1, "wrong_location": 1}}
		self.record(self.first, days=flags, day_total=20.5, holiday_credit=1)
		self.record(self.second, days={1: {"early": 1}}, day_total=22)
		frappe.set_user(HR_USER)
		shown = [p for p in board.board(MONTH)["people"] if p["employee"] in (self.first, self.second)]
		row = self.row()
		chips = Counter(chip for person in shown for day in person["days"].values() for chip in day)
		self.assertEqual(row["paid_days"], sum(person["totals"]["month_total"] for person in shown))
		self.assertEqual(
			(row["late"], row["early"], row["forgot_out"]), (chips["late"], chips["early"], chips["missing"])
		)

	def test_what_erp_does_not_hold_is_not_known_and_not_zero(self):
		self.record(self.first, "2026-05", lark=workday.LARK_COPY, lark_total=21)
		copied = self.row("2026-05")
		self.assertEqual((copied["paid_days"], copied["leave_days"], copied["overtime_hours"]), (21, 0, 0))
		self.assertEqual([copied[flag] for flag in report.FLAGS], [None] * 3)
		# A record that waits for HR has no total yet, and its zeros are no figures.
		self.record(self.first, "2026-06", blocked=1, unverified_checkins=2)
		self.assertIsNone(self.row("2026-06")["paid_days"])
		empty = self.report("2001-06")["months"][-1]
		self.assertEqual(
			[empty[figure] for figure in report.FIGURES if figure not in report.STAFF], [None] * 6
		)

	def test_a_record_without_a_day_row_has_no_late_day(self):
		self.record(self.first, days={1: {"late": 1}}, day_total=20)
		self.record(self.second)
		row = self.row()
		self.assertEqual((row["paid_days"], row["late"], row["early"]), (20, 1, 0))

	def test_one_record_that_waits_for_hr_leaves_its_department_unknown(self):
		self.record(self.first, days={1: {"late": 1}}, day_total=20)
		self.record(self.second, blocked=1, unverified_checkins=2)
		row = self.row()
		self.assertEqual((row["paid_days"], row["late"]), (None, None))

	def test_a_reader_outside_hr_is_not_told_how_many_private_requests_there_are(self):
		self.asked(self.first, SICK, "2027-03-01")
		self.asked(self.second, SICK, "2027-03-02", status=rules.PENDING)
		self.asked(self.first, rules.MOTHERS_LEAVE, "2027-03-03", status=rules.REJECTED)
		self.asked(self.second, rules.SHORT_LEAVE, "2027-03-04")
		self.asked(self.second, SICK, "2027-03-05", status=rules.CANCELLED)
		self.asked(self.first, SUSPENDED, "2027-03-08", status=rules.PENDING)

		def by_type(answer: dict) -> dict:
			return {
				row["request_type"]: (row["approved"], row["pending"], row["rejected"])
				for row in answer["requests"]
			}

		hr, viewer = self.report(), self.report(user=BOARD)
		self.assertEqual(
			by_type(hr),
			{
				SICK: (1, 1, 0),
				rules.MOTHERS_LEAVE: (0, 0, 1),
				rules.SHORT_LEAVE: (1, 0, 0),
				SUSPENDED: (0, 1, 0),
			},
		)
		self.assertEqual(by_type(viewer), {rules.SHORT_LEAVE: (1, 0, 0)})
		told = json.dumps(viewer, ensure_ascii=False)
		for kind in (SICK, rules.MOTHERS_LEAVE, SUSPENDED, "is_health"):
			self.assertNotIn(kind, told)
		self.assertEqual((viewer["months"], viewer["departments"]), (hr["months"], hr["departments"]))

	def test_the_personal_traits_and_the_contracts_are_for_hr_alone(self):
		hr, viewer = self.report()["structure"], self.report(user=BOARD)["structure"]
		self.assertNotIn(None, hr.values())
		unread = {trait for trait, lines in viewer.items() if lines is None}
		self.assertEqual(unread, {"age", "contract", "marital", "qualification"})
		self.assertEqual((viewer["gender"], viewer["seniority"]), (hr["gender"], hr["seniority"]))

	def test_the_staff_at_the_end_of_the_month_is_counted_by_trait(self):
		before = self.report()["structure"]
		employee = fake.make_employee(
			"Test Report Traits",
			gender="Male",
			date_of_birth="2002-03-31",
			date_of_joining="2026-03-31",
			marital_status="Single",
			education=[{"qualification": "Đại học"}, {"qualification": "Chứng chỉ khác"}],
		)
		for kind, start, end in (
			("Thử việc", "2026-03-31", "2026-05-31"),
			("Có thời hạn", "2026-06-01", "2027-05-31"),
			("Không thời hạn", "2027-04-01", None),
		):
			frappe.get_doc(
				{
					"doctype": "VET Employment Contract",
					"employee": employee,
					"contract_type": kind,
					"document_kind": "Hợp đồng lao động",
					"start_date": start,
					"end_date": end,
				}
			).insert(ignore_permissions=True)
		after = self.report()
		for trait, value in {
			"gender": "Male",
			"age": "25_34",
			"seniority": "1_3",
			"marital": "Single",
			"contract": "Có thời hạn",
			"qualification": "Đại học",
		}.items():
			then, now = (
				Counter({line["value"]: line["count"] for line in structure[trait]})
				for structure in (before, after["structure"])
			)
			self.assertEqual(now - then, {value: 1}, trait)
			self.assertEqual(now.total(), after["months"][-1]["people"], trait)

	def test_a_reader_who_is_an_employee_gets_the_whole_company_and_no_one_is_named(self):
		self.record(self.first, days={1: {"late": 1}}, day_total=1)
		answer = self.report(user=HR)
		self.assertEqual(answer, self.report())
		told = json.dumps(answer, ensure_ascii=False)
		for person in frappe.get_all("Employee", fields=["name", "employee_name"]):
			self.assertNotIn(person.name, told)
			self.assertNotIn(person.employee_name, told)

	def queries(self) -> int:
		self.report()  # fills the caches of roles and metadata
		with patch.object(frappe.db, "sql", wraps=frappe.db.sql) as sql:
			self.report()
		return sql.call_count

	def test_the_reads_do_not_grow_with_people_departments_or_months(self):
		def add(employee: str, month: str) -> None:
			self.record(employee, month, days={1: {"late": 1}}, day_total=1)
			self.asked(employee, rules.SHORT_LEAVE, f"{month}-02")
			self.overtime(employee, f"{month}-09")

		add(self.first, MONTH)
		one = self.queries()
		for number, month in enumerate(report.window(MONTH)):
			add(
				fake.make_employee(
					f"Test Report {number}", department=fake.department() if number % 2 else None
				),
				month,
			)
		many = self.queries()
		print(f"QUERIES of the report: {one} for 1 person in 1 month, {many} for 13 people in 12 months")
		self.assertEqual(one, many)
