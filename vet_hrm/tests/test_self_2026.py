"""The own-data methods of 2026 (`vet_hrm.self_2026`) on the made-up people of `fake_requests`: a person reads their own
workdays, requests and payslips and nobody else's, through every method; HR keeps its own access to the records; staff
still have no read right on the pay DocTypes; and no amount of another person leaks into an answer. Each test is rolled
back to a savepoint."""

import frappe

from vet_hrm import payslip_labels, setup
from vet_hrm import self_2026 as mine
from vet_hrm.attendance import workday
from vet_hrm.tests.fake_pay import fake_amount
from vet_hrm.tests.test_requests import BOARD, HR, OTHER, REQUESTER, RequestsCase

MONTH = "2026-03"
A_TOTAL, B_TOTAL = 21.5, 16.875  # made-up workdays, told apart in a text search


class TestSelf2026(RequestsCase):
	def setUp(self):
		super().setUp()
		workday.install()
		self.a_paid, self.b_paid = fake_amount(), fake_amount()
		for employee, total, paid in (
			(self.requester, A_TOTAL, self.a_paid),
			(self.other, B_TOTAL, self.b_paid),
		):
			self.workday(employee, total)
			self.payslip(employee, paid)
		self.a_request = self.request(
			REQUESTER, start_at="2026-03-04 07:30:00", end_at="2026-03-04 11:30:00"
		).name
		self.b_request = self.request(
			OTHER, start_at="2026-03-05 07:30:00", end_at="2026-03-05 11:30:00"
		).name

	def workday(self, employee: str, total: float) -> None:
		doc = frappe.get_doc(
			{
				"doctype": mine.WORKDAY,
				"employee": employee,
				"month": MONTH,
				"day_total": total,
				"punch_total": total,
				"holiday_credit": 0,
				"days": [{"date": "2026-03-02", "morning": 0.5, "afternoon": 0.5, "day_final": 1}],
			}
		)
		doc.flags.workday_calculation = True
		doc.insert(ignore_permissions=True)

	def payslip(self, employee: str, paid: int) -> None:
		frappe.get_doc(
			{
				"doctype": mine.LARK_PAYSLIP,
				"employee": employee,
				"month": f"{MONTH}-01",
				"lark_legacy_key": f"self-2026-test-{employee}",
				"lines": [{"source": "41", "line": "4F_THỰC NHẬN 3 (final)", "value": paid}],
			}
		).insert(ignore_permissions=True)

	def as_user(self, user: str, method, *args, **kwargs):
		frappe.set_user(user)
		try:
			return method(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def logged(self, employee: str) -> int:
		return frappe.db.count("Access Log", {"reference_document": employee})

	def text(self, answer) -> str:
		return frappe.as_json(answer)

	def test_a_person_reads_only_their_own_workdays(self):
		rows = self.as_user(REQUESTER, mine.workdays)["rows"]
		self.assertEqual([(row["month"], row["day_total"]) for row in rows], [(MONTH, A_TOTAL)])
		self.assertTrue(rows[0]["has_days"])
		self.assertNotIn(str(B_TOTAL), self.text(self.as_user(REQUESTER, mine.workdays)))
		detail = self.as_user(REQUESTER, mine.workday_month, MONTH)
		self.assertEqual((detail["found"], detail["totals"]["day_total"]), (True, A_TOTAL))
		self.assertEqual([day["date"] for day in detail["days"]], ["2026-03-02"])
		other = self.as_user(OTHER, mine.workday_month, MONTH)
		self.assertEqual(other["totals"]["day_total"], B_TOTAL)
		self.assertNotIn(str(A_TOTAL), self.text(other))

	def test_a_month_without_a_record_is_not_found_and_a_month_outside_2026_is_refused(self):
		self.assertFalse(self.as_user(REQUESTER, mine.workday_month, "2026-04")["found"])
		with self.assertRaises(frappe.ValidationError):
			self.as_user(REQUESTER, mine.workday_month, "2027-01")

	def test_a_person_reads_only_their_own_requests(self):
		mine_only = self.as_user(REQUESTER, mine.requests_and_leave)
		self.assertEqual([row["name"] for row in mine_only["requests"]], [self.a_request])
		self.assertNotIn(self.b_request, self.text(mine_only))
		self.assertEqual(
			[row["name"] for row in self.as_user(OTHER, mine.requests_and_leave)["requests"]],
			[self.b_request],
		)

	def test_a_person_reads_only_their_own_payslips_and_no_other_amount_leaks(self):
		answer = self.as_user(REQUESTER, mine.payslips)
		self.assertEqual([row["month"] for row in answer["months"]], [MONTH])
		self.assertEqual(answer["months"][0]["lark"]["paid"], float(self.a_paid))
		text = self.text(answer)
		self.assertNotIn(str(self.b_paid), text)
		self.assertEqual(self.as_user(OTHER, mine.payslips)["months"][0]["lark"]["paid"], float(self.b_paid))
		self.assertNotIn(str(self.a_paid), self.text(self.as_user(OTHER, mine.payslips)))

	def test_the_erp_side_is_ready_only_where_the_field_of_the_parallel_run_exists(self):
		ready = frappe.get_meta(mine.SALARY_SLIP).has_field(mine.PAID_VIA_LARK)
		answer = self.as_user(REQUESTER, mine.payslips)
		self.assertEqual(answer["erp_ready"], ready)
		self.assertEqual(answer["months"][0]["erp"], [])

	def test_no_method_takes_an_employee(self):
		for method in (mine.workdays, mine.requests_and_leave, mine.payslips):
			with self.assertRaises(TypeError):
				self.as_user(REQUESTER, method, employee=self.other)
		with self.assertRaises(TypeError):
			self.as_user(REQUESTER, mine.workday_month, MONTH, employee=self.other)

	def test_a_login_without_an_employee_reads_nothing(self):
		for method in (mine.workdays, mine.requests_and_leave, mine.payslips):
			answer = self.as_user(BOARD, method)
			self.assertFalse(answer["employee"])
		self.assertFalse(self.as_user(BOARD, mine.workday_month, MONTH)["employee"])

	def test_a_payslip_read_is_logged_once_and_a_read_with_nothing_is_not(self):
		before = self.logged(self.requester)
		self.as_user(REQUESTER, mine.payslips)
		self.assertEqual(self.logged(self.requester), before + 1)
		before = self.logged(self.hr)
		self.assertEqual(self.as_user(HR, mine.payslips)["months"], [])  # HR's own Employee has no payslip
		self.assertEqual(self.logged(self.hr), before)

	def test_every_salary_component_has_a_readable_label(self):
		self.assertEqual(
			[row[0] for row in setup.SALARY_COMPONENTS if row[0] not in payslip_labels.COMPONENTS], []
		)
		self.assertEqual(set(payslip_labels.COMPONENTS) - {row[0] for row in setup.SALARY_COMPONENTS}, set())

	def test_hr_keeps_its_own_access_and_staff_gain_none(self):
		self.assertTrue(frappe.has_permission(mine.LARK_PAYSLIP, "read", user=HR))
		self.assertTrue(frappe.has_permission(mine.WORKDAY, "read", user=HR))
		self.assertEqual(workday.query_conditions(HR), "")
		for employee in (self.requester, self.other):
			doc = frappe.get_doc(mine.WORKDAY, f"{employee}-{MONTH}")
			self.assertTrue(workday.has_permission(doc, "read", HR))
		self.assertFalse(frappe.has_permission(mine.LARK_PAYSLIP, "read", user=REQUESTER))
		self.assertFalse(frappe.has_permission(mine.SALARY_SLIP, "read", user=REQUESTER))
		# The new methods answer HR as a person too: HR's own data, never everyone's.
		self.assertEqual(self.as_user(HR, mine.workdays)["rows"], [])
