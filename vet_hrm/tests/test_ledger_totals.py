"""The monthly payroll totals method on made-up closed Lark months: only the ledger roles read it, a refused caller gets
a PermissionError before any pay is read, a read writes one Access Log row, and the answer holds no employee name or id.
The totals of Salary Slips (2027 on) are tested with the payroll run, in `test_payroll_run`."""

import json
import random
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from vet_hrm import access
from vet_hrm import access_fields as A
from vet_hrm.errors import VetHrmError
from vet_hrm.payroll import ledger_totals
from vet_hrm.payroll import ledger_totals_rules as R
from vet_hrm.setup import SALARY_COMPONENTS
from vet_hrm.tests import fake_payroll as fake
from vet_hrm.tests.test_access import make_user, raw_insert
from vet_hrm.tests.test_lark_import import COMPANY, ensure_company

MONTH = "2026-11"
REPORT = "Payroll monthly totals"
CALLER, READER, HR, ADMIN, NOBODY = (
	"ledger-totals-caller@example.com",
	"ledger-totals-reader@example.com",
	"ledger-totals-hr@example.com",
	"ledger-totals-admin@example.com",
	"ledger-totals-none@example.com",
)


def employee(name: str) -> str:
	return raw_insert(
		{
			"doctype": "Employee",
			"first_name": name,
			"employee_name": name,
			"gender": "Male",
			"date_of_birth": "1990-01-01",
			"date_of_joining": "2025-01-01",
			"company": COMPANY,
			"status": "Active",
		}
	)


class TestLedgerTotals(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()

	def setUp(self):
		frappe.db.savepoint("ledger_totals_test")
		self.addCleanup(self.undo)
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.db.set_global(access.MARKER, nowdate())
		rng = random.Random(3)
		self.names = ("Ledger Alpha", "Ledger Beta")
		self.employees = [employee(name) for name in self.names]
		self.gross = [fake.amount(rng) for _ in self.employees]
		for person, gross in zip(self.employees, self.gross, strict=True):
			raw_insert(
				{
					"doctype": A.PAYSLIP,
					"employee": person,
					"month": f"{MONTH}-01",
					"lark_legacy_key": f"payslip:ledger-{person}/{MONTH}",
					"lines": [
						{"source": R.TOTAL_PAY[0], "line": R.TOTAL_PAY[1], "value": gross},
						# A split month's parts are not read.
						{"source": "39.5#1", "line": "4F_TL-Tổng lương 1 (chưa thưởng)", "value": gross},
					],
				}
			)
		for role in ledger_totals.ROLES:
			if not frappe.db.exists("Role", role):
				frappe.get_doc({"doctype": "Role", "role_name": role}).insert(ignore_permissions=True)
		for user, role in (
			(CALLER, ledger_totals.ROLES[0]),
			(READER, ledger_totals.ROLES[1]),
			(HR, "HR Manager"),
			(ADMIN, "System Manager"),
			(NOBODY, "Employee"),
		):
			make_user(user, role)

	@staticmethod
	def undo():
		try:
			frappe.db.rollback(save_point="ledger_totals_test")
		except Exception:
			frappe.db.rollback()

	def test_every_salary_component_has_a_ledger_group_or_is_a_memo_line(self):
		self.assertEqual(
			{abbr for _name, abbr, _kind, _extra in SALARY_COMPONENTS}, set(R.SLIP_GROUP_OF) | R.SLIP_MEMO
		)

	def test_the_method_is_whitelisted_for_get_and_found_by_its_dotted_path(self):
		allowed = set(frappe.allowed_http_methods_for_whitelisted_func[ledger_totals.monthly_totals])
		self.assertIn("GET", allowed)
		self.assertFalse(allowed & {"POST", "PUT", "DELETE"})
		self.assertEqual(
			frappe.get_attr("vet_hrm.payroll.ledger_totals.monthly_totals"), ledger_totals.monthly_totals
		)

	def test_everyone_else_is_refused_before_any_pay_is_read(self):
		for user in (HR, ADMIN, NOBODY):
			frappe.set_user(user)
			with self.assertRaises(frappe.PermissionError):
				ledger_totals.monthly_totals(MONTH)

	def test_a_caller_with_a_ledger_role_gets_the_totals_and_one_access_log_row(self):
		frappe.set_user(READER)
		self.assertEqual(set(ledger_totals.monthly_totals(MONTH)), {"rows", "missing"})
		frappe.set_user(CALLER)
		logs = frappe.db.count("Access Log", {"report_name": REPORT})
		result = ledger_totals.monthly_totals(MONTH, MONTH)
		gross = [row for row in result["rows"] if row["line_group"] == R.GROSS]
		self.assertEqual({row["month"] for row in gross}, {MONTH})
		self.assertEqual(sum(row["rows"] for row in gross), 2)
		self.assertEqual(sum(row["amount"] for row in gross), sum(self.gross))
		self.assertEqual(frappe.db.count("Access Log", {"report_name": REPORT}), logs + 1)

	def test_the_answer_holds_no_employee_name_or_id(self):
		frappe.set_user(CALLER)
		text = json.dumps(ledger_totals.monthly_totals(MONTH), default=str)
		for needle in (*self.names, *self.employees):
			self.assertNotIn(needle, text)

	def test_a_bad_month_is_refused_with_a_validation_error(self):
		frappe.set_user(CALLER)
		for month, through in (("2026-3", None), ("2025-12", None), ("2026-04", "2026-03")):
			with self.assertRaises(frappe.ValidationError):
				ledger_totals.monthly_totals(month, through)

	def test_a_failure_inside_the_totals_leaves_no_amount_in_the_error_log(self):
		frappe.set_user(CALLER)
		title = "ledger totals leak test"
		with patch.object(R, "amounts", side_effect=ValueError(f"refused {self.gross[0]}")):
			try:
				ledger_totals.monthly_totals(MONTH)
			except VetHrmError as error:
				self.assertNotIn(str(self.gross[0]), str(error))
				self.assertIsNone(error.__cause__)
				frappe.log_error(title=title)  # what Frappe does with an exception that leaves a request
			else:
				self.fail("the failure was swallowed")
		logged = " ".join(
			row.error or "" for row in frappe.get_all("Error Log", {"method": title}, ["error"])
		)
		self.assertIn("VetHrmError", logged)
		self.assertEqual([str(gross) for gross in self.gross if str(gross) in logged], [])
		self.assertEqual([needle for needle in (*self.names, *self.employees) if needle in logged], [])
