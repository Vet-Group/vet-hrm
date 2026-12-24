"""The 2026 parallel run on a made-up company and made-up people: slips submitted with no Payroll Entry and nothing posted
(no Journal Entry, GL Entry, Payment Entry, ToDo, notification or e-mail row), each on the structure of its own rule
period, a month run again replaced, the comparison with the Base's month holding no amount, the refusals, and `clear`.
The company keeps its books in USD: the slips of 2026 keep that currency, also after the patch that puts VND on 2027.
Overtime and advance records are stubbed with made-up lists, as in the run's own tests."""

import io
import json
import random
from contextlib import redirect_stdout
from datetime import date
from unittest.mock import patch

import frappe
from erpnext.accounts.utils import FiscalYearError, get_fiscal_year
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate

from vet_hrm import access, vn_payroll
from vet_hrm import access_fields as A
from vet_hrm.attendance import calendar, workday
from vet_hrm.patches import payroll_structure, payroll_vnd_currency
from vet_hrm.payroll import month as rules
from vet_hrm.payroll import overtime, parallel, rehearsal, run
from vet_hrm.payroll import rehearsal_rules as R
from vet_hrm.setup import SALARY_COMPONENTS
from vet_hrm.tests import fake_payroll as fake
from vet_hrm.tests import fake_run
from vet_hrm.tests.fake_requests import ensure_role, make_user
from vet_hrm.tests.test_access import raw_insert
from vet_hrm.tests.test_payroll_run import employment_type
from vet_hrm.tests.test_workday import ensure_checkin_fields

COMPANY, ABBR = "VET HRM Parallel Test Company", "VHPL"
HOLIDAYS = "VET HRM Parallel Test 2026"
FIRST, SECOND = "2026-03", "2026-08"  # one month of each rule period
OFFICIAL, PART_TIME = "VET HRM Parallel Test Official", "VET HRM Parallel Test Part-time"
TC, TCVG, TU = "Tang ca", "Tang ca vuot gioi han", "Tam ung luong"
# Everything a ledger, a staff member or a mailbox would show of a payroll: the run adds no row to any of them.
UNTOUCHED = (
	"Journal Entry",
	"GL Entry",
	"Payment Entry",
	"Payroll Entry",
	"ToDo",
	"Notification Log",
	"Email Queue",
)
_enqueue = frappe.enqueue


def ensure_company() -> None:
	"""A made-up company with the fiscal year and holidays of 2026, committed once: too heavy per test."""
	for gender in ("Male", "Female"):
		if not frappe.db.exists("Gender", gender):
			frappe.get_doc({"doctype": "Gender", "gender": gender}).insert(ignore_permissions=True)
	if not frappe.db.exists("Company", COMPANY):
		frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": COMPANY,
				"abbr": ABBR,
				"default_currency": "USD",
				"country": "Vietnam",
				"chart_of_accounts": "Standard",
			}
		).insert(ignore_permissions=True)
	try:
		get_fiscal_year(date(2026, 1, 1), company=COMPANY)
	except FiscalYearError:
		frappe.get_doc(
			{
				"doctype": "Fiscal Year",
				"year": "VET HRM Parallel Test 2026",
				"year_start_date": date(2026, 1, 1),
				"year_end_date": date(2026, 12, 31),
			}
		).insert(ignore_permissions=True)
	if not frappe.db.exists("Holiday List", HOLIDAYS):
		frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": HOLIDAYS,
				"from_date": date(2026, 1, 1),
				"to_date": date(2026, 12, 31),
				"holidays": [{"holiday_date": date(2026, 1, 1), "description": "Tết Dương lịch"}],
			}
		).insert(ignore_permissions=True)
	if not frappe.db.exists("Holiday List Assignment", {"assigned_to": COMPANY, "docstatus": 1}):
		frappe.get_doc(
			{
				"doctype": "Holiday List Assignment",
				"applicable_for": "Company",
				"assigned_to": COMPANY,
				"holiday_list": HOLIDAYS,
				"from_date": date(2026, 1, 1),
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- a test fixture shared by the classes


class TestPayrollParallel(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()
		ensure_checkin_fields()
		workday.install()
		cls.scope_patch = patch.dict(frappe.conf, {"vet_hrm_payroll_companies": [COMPANY]})
		cls.scope_patch.start()
		cls.addClassCleanup(cls.scope_patch.stop)
		frappe.db.set_single_value("Payroll Settings", "email_salary_slip_to_employee", 0)
		formulas = vn_payroll.common_formulas(vn_payroll.latest())
		for name, abbr, _kind, _extra in SALARY_COMPONENTS:
			frappe.db.set_value(
				"Salary Component",
				name,
				{
					"depends_on_payment_days": 0,
					"amount_based_on_formula": int(abbr in formulas),
					"formula": formulas.get(abbr, ""),
				},
			)
		frappe.clear_cache(doctype="Salary Component")
		# The structures the salary rows point at, as the pay import makes them: those of the first verified period.
		cls.structures = dict(
			zip(
				vn_payroll.STRUCTURES,
				payroll_structure.make_structures(
					COMPANY, date(2027, 1, 1), region=vn_payroll.PAYROLL_REGION
				),
				strict=True,
			)
		)
		employment_type(OFFICIAL, "CT")
		employment_type(PART_TIME, "PT")
		# A dry-run rolls the whole transaction back: what the tests build on must be committed.
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- a test fixture shared by the tests of the class

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("payroll_parallel_test")
		self.addCleanup(self.undo)
		frappe.db.set_global(access.MARKER, nowdate())
		self.rng = random.Random(9)
		self.entries, self.advances = {}, []
		employees = workday._employees
		stubs = (
			# Not the people other test classes left in companies without a holiday list: a list for them would stay, as
			# this class commits.
			patch.object(
				workday, "_employees", lambda *month: [e for e in employees(*month) if e.company == COMPANY]
			),
			patch.object(workday, "assert_trusted_ingress"),
			patch.object(workday, "_month_requests", lambda employee, month: []),
			patch.object(workday, "_holidays", lambda employee, start, end: []),
			patch.object(workday, "get_system_timezone", lambda: workday.TIMEZONE),
			patch.object(run.requests_api, "month_overtime", self._overtime),
			patch.object(run.requests_api, "month_advance_amounts", lambda month: self.advances),
		)
		for stub in stubs:
			stub.start()
			self.addCleanup(stub.stop)
		self.official = self._person(1, OFFICIAL, "progressive")
		self.part_time = self._person(2, PART_TIME, "flat10")

	@staticmethod
	def undo():
		"""Back to the state of setUp; a dry-run rolled back took the savepoint with it."""
		try:
			frappe.db.rollback(save_point="payroll_parallel_test")
		except Exception:
			frappe.db.rollback()

	def _overtime(self, employee: str, month: str) -> list:
		return self.entries.get(employee, []) if month == FIRST else []

	def _person(self, number: int, kind: str, regime: str) -> frappe._dict:
		employee = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": f"Parallel Test {number:02d}",
				"employee_number": f"VHPL-{number:03d}",
				"gender": "Female",
				"date_of_birth": date(1990, 1, 1),
				"date_of_joining": date(2026, 1, 5),
				"company": COMPANY,
				"status": "Active",
				"employment_type": kind,
			}
		).insert(ignore_permissions=True)
		ssa = fake.assignment(self.rng)
		frappe.get_doc(
			{
				"doctype": "Salary Structure Assignment",
				"employee": employee.name,
				"salary_structure": self.structures[regime],
				"company": COMPANY,
				"currency": "VND",
				"from_date": date(2026, 1, 5),
				"custom_vn_full_cong": 1,
				**ssa,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		return frappe._dict(employee=employee.name, base=ssa["base"], regime=regime, values=ssa)

	def _run(self, *months: str, **kwargs) -> tuple[dict, str]:
		out = io.StringIO()
		with redirect_stdout(out):
			report = parallel.run(list(months), confirm=frappe.local.site, **kwargs)
		return report, out.getvalue()

	def _slips(self, month: str, **filters) -> list:
		return frappe.get_all(
			"Salary Slip",
			{"custom_vn_payroll_month": month, "company": COMPANY, **filters},
			["name", "employee", "docstatus", "salary_structure", "payroll_entry", "custom_vn_paid_via_lark"],
			order_by="employee",
		)

	def _counts(self) -> dict:
		return {doctype: frappe.db.count(doctype) for doctype in UNTOUCHED}

	# ------------------------------------------------------------ the slips

	def test_the_slips_are_submitted_with_no_entry_and_nothing_is_posted(self):
		self.entries[self.official.employee] = fake_run.overtime_entries(self.rng, 10)
		self.advances.append(
			frappe._dict(employee=self.part_time.employee, kind="Ứng lương", amount=fake.amount(self.rng))
		)
		before = self._counts()
		report, _printed = self._run(FIRST, SECOND, apply=1)
		self.assertEqual(self._counts(), before)
		for month in (FIRST, SECOND):
			doc = frappe.get_doc(run.DOCTYPE, month)
			self.assertEqual((doc.status, doc.parallel, doc.payroll_entry), (rules.LARK_CLOSED, 1, None))
			self.assertEqual(report["months"][month]["slips"], {"draft": 0, "submitted": 2})
			slips = self._slips(month)
			self.assertEqual(len(slips), 2)
			for slip in slips:
				self.assertEqual(
					(slip.docstatus, slip.payroll_entry, slip.custom_vn_paid_via_lark), (1, None, 1)
				)
		# Each month is computed on the structure of its own rule period, not on the one the salary rows point at.
		for month, regime in ((FIRST, "progressive"), (SECOND, "progressive")):
			slip = next(s for s in self._slips(month) if s.employee == self.official.employee)
			end = calendar.month_bounds(month)[1]
			self.assertEqual(slip.salary_structure, vn_payroll.structure_name(regime, end, ABBR, 2))
			self.assertNotEqual(slip.salary_structure, self.structures[regime])
		self.assertNotEqual(
			*(next(iter(self._slips(m))).salary_structure for m in (FIRST, SECOND)),
		)
		# The inputs of the month are in the slip: ERP's overtime and the advance.
		official = frappe.get_doc(
			"Salary Slip", next(s for s in self._slips(FIRST) if s.employee == self.official.employee).name
		)
		self.assertIn(TC, {row.salary_component for row in official.earnings})
		part_time = frappe.get_doc(
			"Salary Slip", next(s for s in self._slips(FIRST) if s.employee == self.part_time.employee).name
		)
		self.assertIn(TU, {row.salary_component for row in part_time.deductions})

	def test_overtime_after_the_relieving_day_is_paid_as_the_base_paid_it(self):
		end = calendar.month_bounds(FIRST)[1]
		self.entries[self.official.employee] = [(end, 60, 0, "NT")]
		frappe.db.set_value(
			"Employee", self.official.employee, "relieving_date", frappe.utils.add_days(end, -5)
		)
		frappe.clear_document_cache("Employee", self.official.employee)
		self._run(FIRST, apply=1)
		slip = next(s for s in self._slips(FIRST) if s.employee == self.official.employee)
		earnings = frappe.get_doc("Salary Slip", slip.name).earnings
		self.assertIn(TC, {row.salary_component for row in earnings})

	def test_the_yearly_overtime_limit_counts_every_earlier_minute_and_no_missing_slip_is_listed(self):
		employee = self.official.employee
		entries = {
			FIRST: [(date(2026, 3, 10), overtime.YEAR_LIMIT_MINUTES, 0, "NT")],
			SECOND: [(date(2026, 8, 4), 60, 0, "NT")],
		}
		frappe.db.set_value("Employee", employee, "date_of_joining", date(2026, 4, 1))
		frappe.clear_document_cache("Employee", employee)
		with (
			patch.object(
				run.requests_api,
				"month_overtime",
				lambda who, asked: entries.get(asked, []) if who == employee else [],
			),
			patch.object(run.requests_api, "month_overtime_employees") as listed,
		):
			self._run(SECOND, apply=1)
		listed.assert_not_called()
		slip = next(s for s in self._slips(SECOND) if s.employee == employee)
		components = {row.salary_component for row in frappe.get_doc("Salary Slip", slip.name).earnings}
		self.assertIn(TCVG, components)
		self.assertNotIn(TC, components)

	def test_the_amounts_follow_the_caps_of_the_rule_period_of_the_month(self):
		"""An insurance salary above the January to June cap but at the July cap: March is capped at the first, August at
		the second (hrms must evaluate the formulas of the period's structure, not those of the row's own)."""
		first, second = (policy["caps"][2]["BHXH"] for policy in vn_payroll.PAST_POLICIES)
		rate = vn_payroll.PAST_POLICIES[0]["rates"]["BHXH"]
		self.assertLess(first, second)
		frappe.db.set_value(
			"Salary Structure Assignment",
			{"employee": self.official.employee},
			{"custom_vn_si_base": second, "base": second},
		)
		frappe.clear_document_cache("Salary Structure Assignment", self.official.employee)
		self._run(FIRST, SECOND, apply=1)
		for month, cap in ((FIRST, first), (SECOND, second)):
			slip = next(s for s in self._slips(month) if s.employee == self.official.employee)
			rows = frappe.get_doc("Salary Slip", slip.name).deductions
			insurance = next(row.amount for row in rows if row.abbr == "BHXH")
			self.assertGreater(insurance, 0)
			self.assertLessEqual(insurance, rate * cap + 1)
		march = frappe.get_doc(
			"Salary Slip", next(s for s in self._slips(FIRST) if s.employee == self.official.employee).name
		)
		self.assertLess(
			next(row.amount for row in march.deductions if row.abbr == "BHXH"),
			rate * second,
		)

	def test_a_copied_month_gives_no_part_a_count_of_zero_days(self):
		"""A month copied from the Base holds the total and no day rows: an employee paid in two parts (a second salary
		row inside the month) gets no slip and is listed; the others are made from the total."""
		for person in (self.official, self.part_time):
			raw_insert(
				{
					"doctype": "VET Monthly Workday",
					"employee": person.employee,
					"month": FIRST,
					"locked": 1,
					"month_total": calendar.standard_days(FIRST),
				}
			)
		frappe.get_doc(
			{
				"doctype": "Salary Structure Assignment",
				"employee": self.official.employee,
				"salary_structure": self.structures[self.official.regime],
				"company": COMPANY,
				"currency": "VND",
				"from_date": date(2026, 3, 16),
				"custom_vn_full_cong": 1,
				**fake.assignment(self.rng),
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		report, _printed = self._run(FIRST, apply=1)
		self.assertEqual(
			report["months"][FIRST]["problems"], {"mid_month_salary_row": [self.official.employee]}
		)
		self.assertEqual([s.employee for s in self._slips(FIRST)], [self.part_time.employee])
		self.assertEqual(report["months"][FIRST]["slips"], {"draft": 0, "submitted": 1})

	def test_a_month_run_again_replaces_only_its_own_slips(self):
		self._run(FIRST, apply=1)
		first = {s.name for s in self._slips(FIRST)}
		before = self._counts()
		self._run(FIRST, apply=1)
		self.assertEqual(self._counts(), before)
		self.assertEqual({s.name for s in self._slips(FIRST, docstatus=2)}, first)
		self.assertEqual(len(self._slips(FIRST, docstatus=1)), 2)
		self.assertEqual(frappe.db.get_value(run.DOCTYPE, FIRST, "status"), rules.LARK_CLOSED)

	def test_a_dry_run_keeps_nothing(self):
		report, _printed = self._run(FIRST)
		self.assertEqual(report["mode"], "dry-run")
		self.assertEqual(report["months"][FIRST]["slips"], {"draft": 0, "submitted": 2})
		self.assertFalse(frappe.db.exists(run.DOCTYPE, FIRST))
		self.assertFalse(self._slips(FIRST))

	def test_hrms_still_has_the_methods_the_run_replaces_on_a_slip(self):
		from hrms.payroll.doctype.salary_slip.salary_slip import SalarySlip

		for name in ("check_sal_struct", "set_salary_structure_assignment", "_get_ssa_doc"):
			self.assertTrue(callable(getattr(SalarySlip, name)), name)

	def _stored(self) -> tuple:
		"""Everything stored of the slips, their lines and the structures other than 2027's."""
		slips = frappe.get_all("Salary Slip", {"company": COMPANY}, ["*"], order_by="name")
		lines = frappe.get_all(
			"Salary Detail",
			{"parenttype": "Salary Slip", "parent": ["in", [s.name for s in slips] or [""]]},
			["*"],
			order_by="name",
		)
		others = frappe.get_all(
			"Salary Structure",
			{"company": COMPANY, "name": ["not in", list(self.structures.values())]},
			["name", "currency", "modified"],
			order_by="name",
		)
		return slips, lines, others

	def test_the_vnd_patch_leaves_2026_as_it_was_and_december_on_the_old_branch(self):
		# The site as before the release: the structures of 2027 and the salary rows on them carry the company's USD.
		structures = {"name": ["in", list(self.structures.values())]}
		rows = {"salary_structure": structures["name"]}
		frappe.db.set_value("Salary Structure", structures, "currency", "USD")
		frappe.db.set_value("Salary Structure Assignment", rows, "currency", "USD")
		self._run(SECOND, apply=1)
		before = self._stored()
		self.assertEqual(len(before[0]), 2)
		self.assertEqual({structure.currency for structure in before[2]}, {"USD"})
		for _ in range(2):
			out = io.StringIO()
			with redirect_stdout(out):
				payroll_vnd_currency.execute()
		self.assertIn("on 0 salary structures and 0 salary structure assignments", out.getvalue())
		self.assertEqual(self._stored(), before)
		for doctype, where in (("Salary Structure", structures), ("Salary Structure Assignment", rows)):
			self.assertEqual(set(frappe.get_all(doctype, where, pluck="currency")), {"VND"}, doctype)
		untouched = self._counts()
		report, _printed = self._run("2026-12", apply=1)
		self.assertEqual(report["months"]["2026-12"]["slips"], {"draft": 0, "submitted": 2})
		self.assertEqual(self._counts(), untouched)
		december = frappe.get_all(
			"Salary Slip",
			{"company": COMPANY, "custom_vn_payroll_month": "2026-12"},
			["currency", "custom_vn_paid_via_lark", "payroll_entry"],
		)
		self.assertEqual(
			{(s.currency, s.custom_vn_paid_via_lark, s.payroll_entry or None) for s in december},
			{("USD", 1, None)},
		)

	# ------------------------------------------------------------ the comparison with the Base

	def test_the_comparison_names_lines_and_employees_never_an_amount(self):
		start = calendar.month_bounds(FIRST)[0]
		cells = {column: fake.amount(self.rng) for column in R.EARNINGS.values()}
		cells |= {R.WORKDAYS: calendar.standard_days(FIRST), R.GROSS: sum(cells.values())}
		for person in (self.official, self.part_time):
			raw_insert(
				{
					"doctype": A.PAYSLIP,
					"employee": person.employee,
					"month": start,
					"lark_legacy_key": f"payslip:parallel-{person.employee}/{FIRST}",
					"lines": [
						{"source": source, "line": line, "value": value}
						for (source, line), value in cells.items()
					],
				}
			)
		report, printed = self._run(FIRST, apply=1)
		lark = report["months"][FIRST]["lark"]
		self.assertEqual((lark["slips"], lark["lark_payslips"], lark["compared"]), (2, 2, 2))
		self.assertEqual(lark["differing"], 2)  # made-up figures never agree
		self.assertTrue(
			all(
				set(ids) <= {self.official.employee, self.part_time.employee}
				for ids in lark["lines"].values()
			)
		)
		self.assertEqual(json.loads(frappe.db.get_value(run.DOCTYPE, FIRST, "report"))["lark"], lark)
		said = printed + json.dumps(report)
		amounts = {str(round(v)) for v in (*cells.values(), *self.official["values"].values()) if v >= 1000}
		self.assertEqual([amount for amount in amounts if amount in said], [])

	def test_a_lark_payslip_without_a_slip_is_listed(self):
		stranger = raw_insert(
			{
				"doctype": "Employee",
				"first_name": "Parallel Stranger",
				"employee_name": "Parallel Stranger",
				"gender": "Male",
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2025-01-01",
				"company": COMPANY,
				"status": "Active",
			}
		)
		raw_insert(
			{
				"doctype": A.PAYSLIP,
				"employee": stranger,
				"month": calendar.month_bounds(FIRST)[0],
				"lark_legacy_key": f"payslip:parallel-{stranger}/{FIRST}",
			}
		)
		report, _printed = self._run(FIRST)
		lark = report["months"][FIRST]["lark"]
		self.assertEqual(lark["skipped"], {parallel.NO_ERP_SLIP: [stranger]})
		self.assertEqual(sorted(lark["erp_only"]), sorted([self.official.employee, self.part_time.employee]))

	# ------------------------------------------------------------ the walls

	def test_only_the_parallel_run_makes_a_month_or_a_slip_of_2026(self):
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc({"doctype": run.DOCTYPE, "month": FIRST, "company": COMPANY}).insert()
		with vn_payroll.past_policies():
			frappe.get_doc({"doctype": run.DOCTYPE, "month": FIRST, "company": COMPANY}).insert()
		with self.assertRaises(frappe.ValidationError):
			run.lock_workdays(FIRST)  # a step of a month of 2026 outside the parallel run
		start, end = calendar.month_bounds(FIRST)
		slip = frappe.get_doc(
			{
				"doctype": "Salary Slip",
				"employee": self.official.employee,
				"company": COMPANY,
				"currency": "VND",
				"exchange_rate": 1,
				"payroll_frequency": "Monthly",
				"start_date": start,
				"end_date": end,
				"posting_date": end,
			}
		)
		for flagged in (0, 1):
			slip.custom_vn_paid_via_lark = flagged
			with self.subTest(flagged=flagged), self.assertRaises(frappe.ValidationError):
				slip.insert()
		self.assertFalse(frappe.db.count("Salary Slip", {"employee": self.official.employee}))

	def test_a_slip_of_2027_cannot_carry_the_flag(self):
		slip = frappe.get_doc(
			{
				"doctype": "Salary Slip",
				"employee": self.official.employee,
				"company": COMPANY,
				"salary_structure": self.structures["progressive"],
				"currency": "VND",
				"exchange_rate": 1,
				"payroll_frequency": "Monthly",
				"start_date": date(2027, 1, 1),
				"end_date": date(2027, 1, 31),
				"posting_date": date(2027, 1, 31),
				"custom_vn_paid_via_lark": 1,
			}
		)
		with self.assertRaises(frappe.ValidationError):
			slip.insert()

	def test_staff_cannot_read_the_slips(self):
		self._run(FIRST, apply=1)
		name = self._slips(FIRST)[0].name
		reader = make_user("payroll-parallel-staff@example.test", ensure_role("Employee"))
		self.assertFalse(frappe.has_permission("Salary Slip", "read", name, user=reader))

	def test_refusals(self):
		with self.assertRaisesRegex(frappe.ValidationError, "months of 2026"):
			parallel.run(["2027-01"], confirm=frappe.local.site)
		with self.assertRaisesRegex(frappe.ValidationError, "confirm must be the site name"):
			parallel.run([FIRST])
		frappe.db.set_global(access.MARKER, "")
		with self.assertRaisesRegex(frappe.ValidationError, "access inventory is not clean today"):
			parallel.run([FIRST], apply=1, confirm=frappe.local.site)
		frappe.db.set_global(access.MARKER, nowdate())
		with patch.object(frappe, "in_test", False):
			report, _printed = self._run(FIRST)  # a dry-run lists what an apply lacks
			self.assertEqual(report["apply_problems"], [f"site config {parallel.FLAG} is not set"])
			with self.assertRaisesRegex(frappe.ValidationError, parallel.FLAG):
				parallel.run([FIRST], apply=1, confirm=frappe.local.site)

	# ------------------------------------------------------------ the rehearsal it replaces

	def test_clear_waits_for_the_slips_of_every_month_the_rehearsal_covers(self):
		start = calendar.month_bounds(FIRST)[0]
		raw_insert(
			{
				"doctype": A.PAYSLIP,
				"employee": self.official.employee,
				"month": start,
				"lark_legacy_key": f"payslip:parallel-clear/{FIRST}",
				"lines": [
					{"source": R.WORKDAYS[0], "line": R.WORKDAYS[1], "value": calendar.standard_days(FIRST)}
				],
			}
		)
		with redirect_stdout(io.StringIO()):
			rehearsal.run([FIRST], apply=1, confirm=frappe.local.site)
			self.assertTrue(frappe.db.count(A.REHEARSAL))
			with self.assertRaisesRegex(frappe.ValidationError, FIRST):
				parallel.clear_rehearsal(confirm=frappe.local.site)
			self.assertTrue(frappe.db.count(A.REHEARSAL))
			self._run(FIRST, apply=1)
			with self.assertRaisesRegex(frappe.ValidationError, "confirm must be the site name"):
				parallel.clear_rehearsal()
			parallel.clear_rehearsal(confirm=frappe.local.site)
		self.assertFalse(frappe.db.count(A.REHEARSAL))
