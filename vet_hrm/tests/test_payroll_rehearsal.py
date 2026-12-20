"""The payroll rehearsal on made-up people and made-up closed Lark months: a dry-run keeps nothing, an apply writes one
record per employee and month with its amounts at the pay level, a month run again is replaced, the output holds no
amount, nothing of real payroll is written, the summary report counts, and `clear` removes every record."""

import io
import json
import random
from contextlib import redirect_stdout
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from vet_hrm import access, vn_payroll
from vet_hrm import access_fields as A
from vet_hrm.attendance import calendar
from vet_hrm.payroll import rehearsal
from vet_hrm.payroll import rehearsal_rules as R
from vet_hrm.tests import fake_payroll as fake
from vet_hrm.tests.test_access import raw_insert
from vet_hrm.tests.test_lark_import import COMPANY, ensure_company
from vet_hrm.vet_hrm.report.vet_payroll_rehearsal_summary import vet_payroll_rehearsal_summary as summary

MONTH = "2026-03"
# Real payroll and what employees see: the rehearsal adds no row to any of them.
UNTOUCHED = (
	"Salary Slip",
	"Additional Salary",
	"Payroll Entry",
	"GL Entry",
	"VET Payroll Month",
	"ToDo",
	"Notification Log",
)


def employee() -> str:
	return raw_insert(
		{
			"doctype": "Employee",
			"first_name": "Rehearsal Test",
			"employee_name": "Rehearsal Test",
			"gender": "Male",
			"date_of_birth": "1990-01-01",
			"date_of_joining": "2025-01-01",
			"company": COMPANY,
			"status": "Active",
		}
	)


class TestPayrollRehearsal(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()

	def setUp(self):
		frappe.db.savepoint("rehearsal_test")
		self.addCleanup(self.undo)
		frappe.db.set_global(access.MARKER, nowdate())
		rng = random.Random(11)
		start, _end = calendar.month_bounds(MONTH)
		self.paid, self.unassigned = employee(), employee()
		ssa = {**fake.assignment(rng), "custom_vn_full_cong": 0}
		raw_insert(
			{
				"doctype": "Salary Structure Assignment",
				"employee": self.paid,
				"company": COMPANY,
				"salary_structure": f"{vn_payroll.STRUCTURES['progressive'][0]} 2027-01 R2 - VHLT",
				"from_date": "2026-01-01",
				"docstatus": 1,
				**ssa,
			}
		)
		cells = {column: fake.amount(rng) for column in R.EARNINGS.values()}
		cells |= {R.WORKDAYS: calendar.standard_days(MONTH), R.GROSS: sum(cells.values()) + fake.amount(rng)}
		self.amounts = {str(round(v)) for v in (*ssa.values(), *cells.values()) if v >= 1000}
		for person in (self.paid, self.unassigned):
			raw_insert(
				{
					"doctype": A.PAYSLIP,
					"employee": person,
					"month": start,
					"lark_legacy_key": f"payslip:rehearsal-{person}/{MONTH}",
					"lines": [
						{"source": source, "line": line, "value": value}
						for (source, line), value in cells.items()
					],
				}
			)

	@staticmethod
	def undo():
		"""Back to the state of setUp; a dry-run rolled back took the savepoint with it."""
		try:
			frappe.db.rollback(save_point="rehearsal_test")
		except Exception:
			frappe.db.rollback()

	def run_quietly(self, **kwargs) -> tuple[dict, str]:
		out = io.StringIO()
		with redirect_stdout(out):
			report = rehearsal.run([MONTH], confirm=frappe.local.site, **kwargs)
		return report, out.getvalue()

	def record(self, person: str):
		return frappe.get_doc(A.REHEARSAL, {"employee": person})

	def test_a_dry_run_keeps_nothing(self):
		report, _ = self.run_quietly()
		self.assertEqual(report["mode"], "dry-run")
		self.assertGreaterEqual(report["months"][MONTH]["compared"], 1)
		self.assertEqual(frappe.db.count(A.REHEARSAL), 0)

	def test_an_apply_writes_one_record_per_lark_month_and_nothing_of_real_payroll(self):
		before = {doctype: frappe.db.count(doctype) for doctype in UNTOUCHED}
		report, printed = self.run_quietly(apply=1)
		self.run_quietly(apply=1)  # again: the month's records are replaced
		self.assertEqual({doctype: frappe.db.count(doctype) for doctype in UNTOUCHED}, before)
		self.assertEqual(frappe.db.count(A.REHEARSAL, {"employee": ["in", [self.paid, self.unassigned]]}), 2)
		paid = self.record(self.paid)
		self.assertEqual((paid.status, paid.skip_reason), (rehearsal.COMPARED, None))
		self.assertEqual(paid.differing_lines, sum(line.differs for line in paid.lines))
		self.assertIn(R.NET_LINE, [line.line for line in paid.lines])
		skipped = self.record(self.unassigned)
		self.assertEqual(
			(skipped.status, skipped.skip_reason, skipped.lines),
			(rehearsal.SKIPPED, "no_salary_assignment", []),
		)
		# Counts and line names only: no amount of the month in what the run returns or prints.
		said = json.dumps(report) + printed
		self.assertEqual([amount for amount in self.amounts if amount in said], [])

	def test_the_rehearsal_is_read_like_a_closed_month(self):
		self.assertEqual(access.current_rules(A.REHEARSAL), access.current_rules(A.PAYSLIP))
		self.assertEqual(frappe.get_meta(A.REHEARSAL).track_views, 1)
		line = frappe.get_meta(A.REHEARSAL_LINE)
		self.assertEqual({line.get_field(f).permlevel for f in A.FIELDS[A.REHEARSAL_LINE][A.PAY]}, {A.PAY})

	def test_the_summary_counts_the_month(self):
		self.run_quietly(apply=1)
		_columns, rows = summary.execute()
		month = next(row for row in rows if row["line"] == summary.ALL and str(row["month"]) == f"{MONTH}-01")
		self.assertGreaterEqual(month["compared"], 1)
		self.assertGreaterEqual(month["skipped"], 1)

	def test_clear_removes_every_record_and_needs_the_site(self):
		self.run_quietly(apply=1)
		with self.assertRaisesRegex(frappe.ValidationError, "confirm must be the site name"):
			rehearsal.clear()
		with redirect_stdout(io.StringIO()):
			rehearsal.clear(confirm=frappe.local.site)
		self.assertEqual(frappe.db.count(A.REHEARSAL), 0)
		self.assertEqual(frappe.db.count(A.REHEARSAL_LINE), 0)

	def test_refusals(self):
		with self.assertRaisesRegex(frappe.ValidationError, "months of 2026"):
			rehearsal.run(["2027-01"], confirm=frappe.local.site)
		with self.assertRaisesRegex(frappe.ValidationError, "confirm must be the site name"):
			rehearsal.run([MONTH])
		frappe.db.set_global(access.MARKER, "")
		with self.assertRaisesRegex(frappe.ValidationError, "access inventory is not clean today"):
			rehearsal.run([MONTH], apply=1, confirm=frappe.local.site)
		frappe.db.set_global(access.MARKER, nowdate())
		with patch.object(frappe, "in_test", False):
			report, _ = self.run_quietly()  # a dry-run lists what an apply lacks
			self.assertEqual(report["apply_problems"], [f"site config {rehearsal.FLAG} is not set"])
			for call in (
				lambda: rehearsal.run([MONTH], apply=1, confirm=frappe.local.site),
				lambda: rehearsal.clear(confirm=frappe.local.site),
			):
				with self.assertRaisesRegex(frappe.ValidationError, rehearsal.FLAG):
					call()
