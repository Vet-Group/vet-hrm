"""The monthly payroll run on a made-up company and made-up people: the steps in order, the inputs it makes, the slips it
drafts and submits through the month's Payroll Entry, the refusals, and that nothing it stores or says holds an amount.
Overtime and advance records are stubbed with made-up lists; their own tests cover how they are filed and approved."""

import io
import json
import random
from datetime import date
from unittest.mock import patch

import frappe
from erpnext.accounts.utils import FiscalYearError, get_fiscal_year
from frappe.tests import IntegrationTestCase
from openpyxl import load_workbook

from vet_hrm import vn_payroll
from vet_hrm.access_fields import PAYER
from vet_hrm.attendance import calendar, workday
from vet_hrm.errors import VetHrmError
from vet_hrm.patches import payroll_structure
from vet_hrm.payroll import bank_file, misa_export, overtime, run
from vet_hrm.payroll import month as rules
from vet_hrm.setup import SALARY_COMPONENTS
from vet_hrm.tests import fake_payroll as fake
from vet_hrm.tests import fake_run
from vet_hrm.tests.fake_requests import ensure_role, make_user
from vet_hrm.tests.test_payroll_structure import END, START
from vet_hrm.tests.test_workday import ensure_checkin_fields

COMPANY = "VET HRM Run Test Company"  # its own company: the structure tests leave committed people in theirs
HOLIDAYS = "VET HRM Run Test 2027"  # not the structure tests' list: they make the company assignment with it
MONTH = "2027-01"
OFFICIAL, PART_TIME = "VET HRM Run Test Official", "VET HRM Run Test Part-time"
TC, TCVG, TU = "Tang ca", "Tang ca vuot gioi han", "Tam ung luong"
JOB = "vet_hrm.payroll.run.draft_slips_job"
_enqueue = frappe.enqueue


def employment_type(name: str, stage: str) -> None:
	if not frappe.db.exists("Employment Type", name):
		frappe.get_doc(
			{"doctype": "Employment Type", "employee_type_name": name, "custom_vn_stage_code": stage}
		).insert(ignore_permissions=True)


def ensure_company() -> None:
	"""A made-up company with the fiscal year and holidays of January 2027, committed once: too heavy per test."""
	for gender in ("Male", "Female"):
		if not frappe.db.exists("Gender", gender):
			frappe.get_doc({"doctype": "Gender", "gender": gender}).insert(ignore_permissions=True)
	if not frappe.db.exists("Company", COMPANY):
		frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": COMPANY,
				"abbr": "VHRN",
				"default_currency": "VND",
				"country": "Vietnam",
				"chart_of_accounts": "Standard",
			}
		).insert(ignore_permissions=True)
	try:
		get_fiscal_year(START, company=COMPANY)
	except FiscalYearError:
		frappe.get_doc(
			{
				"doctype": "Fiscal Year",
				"year": "VET HRM Run Test 2027",
				"year_start_date": START,
				"year_end_date": date(2027, 12, 31),
			}
		).insert(ignore_permissions=True)
	if not frappe.db.exists("Holiday List", HOLIDAYS):
		frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": HOLIDAYS,
				"from_date": START,
				"to_date": date(2027, 12, 31),
				"holidays": [{"holiday_date": START, "description": "Tết Dương lịch"}],
			}
		).insert(ignore_permissions=True)
	if not frappe.db.exists("Holiday List Assignment", {"assigned_to": COMPANY, "docstatus": 1}):
		frappe.get_doc(
			{
				"doctype": "Holiday List Assignment",
				"applicable_for": "Company",
				"assigned_to": COMPANY,
				"holiday_list": HOLIDAYS,
				"from_date": START,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- a test fixture shared by the classes


class TestPayrollRun(IntegrationTestCase):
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
		# An earlier test class can leave a component with the flags and formula it tried (its install commits them).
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
		cls.structures = dict(
			zip(
				vn_payroll.STRUCTURES,
				payroll_structure.make_structures(COMPANY, START, region=vn_payroll.PAYROLL_REGION),
				strict=True,
			)
		)
		company = frappe.get_doc("Company", COMPANY)
		cls.payable = company.default_payroll_payable_account
		frappe.db.set_value("Account", cls.payable, "account_type", "Payable")
		expense = frappe.db.get_value(
			"Account", {"account_name": "Salary", "company": COMPANY, "is_group": 0}
		)
		parent = frappe.db.get_value(
			"Account",
			{"company": COMPANY, "root_type": "Liability", "is_group": 1, "account_name": "Duties and Taxes"},
		)
		withheld = frappe.db.get_value(
			"Account", {"account_name": "VET HRM Run Test Deductions", "company": COMPANY}
		)
		withheld = withheld or (
			frappe.get_doc(
				{
					"doctype": "Account",
					"account_name": "VET HRM Run Test Deductions",
					"parent_account": parent,
					"company": COMPANY,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)
		for name, _abbr, kind, extra in SALARY_COMPONENTS:
			if extra.get("do_not_include_in_accounts"):
				continue
			component = frappe.get_doc("Salary Component", name)
			component.set("accounts", [])
			component.append(
				"accounts", {"company": COMPANY, "account": expense if kind == "Earning" else withheld}
			)
			component.save(ignore_permissions=True)
		employment_type(OFFICIAL, "CT")
		employment_type(PART_TIME, "PT")

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("payroll_run_test")
		self.addCleanup(frappe.db.rollback, save_point="payroll_run_test")
		self.rng = random.Random(7)
		self.queued = []
		self.entries, self.advances = {}, []
		stubs = (
			patch.object(workday, "assert_trusted_ingress"),
			patch.object(workday, "_month_requests", lambda employee, month: []),
			patch.object(workday, "_holidays", lambda employee, start, end: [START]),
			patch.object(workday, "get_system_timezone", lambda: workday.TIMEZONE),
			patch.object(run.requests_api, "month_overtime", self._overtime),
			patch.object(run.requests_api, "month_advance_amounts", lambda month: self.advances),
			patch.object(frappe, "enqueue", self._enqueue),
		)
		for stub in stubs:
			stub.start()
			self.addCleanup(stub.stop)
		self.official = self._person(1, OFFICIAL, "progressive")
		self.part_time = self._person(2, PART_TIME, "flat10")

	def _overtime(self, employee: str, month: str) -> list:
		return self.entries.get(employee, []) if month == MONTH else []

	def _enqueue(self, method, **kwargs):
		if method != JOB:
			return _enqueue(method, **kwargs)
		self.queued.append(kwargs)
		return run.draft_slips_job(month=kwargs["month"])

	def _person(self, number: int, kind: str, regime: str) -> frappe._dict:
		employee = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": f"Run Test {number:02d}",
				"employee_number": f"VHRT-{number:03d}",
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
				"from_date": START,
				"custom_vn_full_cong": 1,
				**ssa,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		return frappe._dict(employee=employee.name, base=ssa["base"], regime=regime)

	def _month(self, month: str = MONTH):
		return frappe.get_doc({"doctype": run.DOCTYPE, "month": month, "company": COMPANY}).insert()

	def _status(self) -> str:
		return frappe.db.get_value(run.DOCTYPE, MONTH, "status")

	def _go(self, through: str) -> None:
		"""Run the steps up to the one that leaves the month in status `through`."""
		steps = (
			(rules.LOCKED, run.lock_workdays),
			(rules.INPUTS, run.prepare_inputs),
			(rules.DRAFTED, run.draft_slips),
			(rules.PUBLISHED, run.publish),
			(rules.CONFIRMED, run.confirm),
		)
		for status, step in steps:
			step(MONTH)
			if status == through:
				return
		raise AssertionError(through)

	def _slip(self, person) -> frappe.model.document.Document:
		entry = frappe.db.get_value(run.DOCTYPE, MONTH, "payroll_entry")
		return frappe.get_doc("Salary Slip", {"payroll_entry": entry, "employee": person.employee})

	def _rows(self, person) -> dict[str, float]:
		return {
			row.salary_component: row.amount
			for row in frappe.get_all(
				"Additional Salary",
				{
					"employee": person.employee,
					"ref_doctype": run.DOCTYPE,
					"ref_docname": MONTH,
					"docstatus": 1,
				},
				["salary_component", "amount"],
			)
		}

	def _plan(self) -> None:
		"""Overtime of 45 hours for the official employee (5 above the legal month) and a salary advance for the other."""
		self.entries[self.official.employee] = fake_run.overtime_entries(self.rng, 45)
		self.advances.append(
			frappe._dict(employee=self.part_time.employee, kind="Ứng lương", amount=fake.amount(self.rng))
		)

	# ------------------------------------------------------------ the run

	def test_a_month_runs_from_the_workdays_to_closed(self):
		self._plan()
		doc = self._month()
		self.assertEqual(doc.status, rules.DRAFT)

		run.lock_workdays(MONTH)
		self.assertEqual(self._status(), rules.LOCKED)
		self.assertEqual(frappe.db.get_value(run.DOCTYPE, MONTH, "month_days"), calendar.standard_days(MONTH))
		self.assertFalse(frappe.db.count("VET Monthly Workday", {"month": MONTH, "locked": 0}))

		run.prepare_inputs(MONTH)
		month_days = calendar.standard_days(MONTH)
		within, over = overtime.overtime_pay(
			self.entries[self.official.employee], self.official.base, month_days
		)
		self.assertEqual(self._rows(self.official), {TC: within, TCVG: over})
		self.assertEqual(self._rows(self.part_time), {TU: self.advances[0].amount})

		run.draft_slips(MONTH)
		self.assertEqual(self._status(), rules.DRAFTED)
		self.assertEqual(self.queued[0]["job_id"], f"vet_hrm:payroll_month:{MONTH}:slips")
		self.assertTrue(self.queued[0]["deduplicate"])
		entry = frappe.db.get_value(run.DOCTYPE, MONTH, "payroll_entry")
		self.assertEqual(frappe.db.get_value("Payroll Entry", entry, "docstatus"), 1)
		self.assertEqual(frappe.db.count("Salary Slip", {"payroll_entry": entry, "docstatus": 0}), 2)
		slip = self._slip(self.official)
		self.assertEqual(
			(slip.custom_vn_payroll_region, slip.custom_vn_payroll_month, slip.custom_vn_insured),
			(vn_payroll.PAYROLL_REGION, MONTH, 1),
		)
		self.assertEqual(slip.custom_vn_paid_days, slip.custom_vn_standard_days)
		self.assertEqual(
			{row.salary_component: row.amount for row in slip.earnings if row.salary_component in (TC, TCVG)},
			{TC: within, TCVG: over},
		)
		self.assertEqual(
			self._slip(self.part_time).custom_vn_standard_days,
			vn_payroll.standard_days(month_days, "PT"),
		)

		run.publish(MONTH)
		run.confirm(MONTH)
		self.assertEqual(self._status(), rules.CONFIRMED)
		with self.assertRaises(frappe.ValidationError):
			run.mark_paid(MONTH)  # nothing is submitted yet

		counts = run.submit_slips(MONTH)
		self.assertEqual(counts, {"draft": 0, "submitted": 2})
		self.assertEqual(len(misa_export.slips_of(entry)), 2)
		run.mark_paid(MONTH)
		run.close(MONTH)
		self.assertEqual(self._status(), rules.CLOSED)
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc(run.DOCTYPE, MONTH).save()

	def test_the_inputs_are_replaced_not_added_on_a_second_run(self):
		self._plan()
		self._month()
		run.lock_workdays(MONTH)
		run.prepare_inputs(MONTH)
		before = self._rows(self.official), self._rows(self.part_time)
		self.entries[self.official.employee] = fake_run.overtime_entries(self.rng, 10)
		run.prepare_inputs(MONTH)
		self.assertEqual(self._rows(self.part_time), before[1])
		self.assertEqual(set(self._rows(self.official)), {TC})  # 10 hours fit the legal limit

	def test_hr_rows_of_the_components_the_run_owns_block_the_inputs(self):
		self._month()
		run.lock_workdays(MONTH)
		frappe.get_doc(
			{
				"doctype": "Additional Salary",
				"employee": self.official.employee,
				"salary_component": TC,
				"company": COMPANY,
				"currency": "VND",
				"payroll_date": END,
				"amount": fake.amount(self.rng),
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		with self.assertRaises(VetHrmError) as caught:
			run.prepare_inputs(MONTH)
		self.assertIn(self.official.employee, str(caught.exception))
		self.assertEqual(self._status(), rules.LOCKED)

	def test_going_back_discards_the_draft_slips_and_needs_a_reason(self):
		self._plan()
		self._month()
		self._go(rules.DRAFTED)
		entry = frappe.db.get_value(run.DOCTYPE, MONTH, "payroll_entry")
		with self.assertRaises(frappe.ValidationError):
			run.back_to_inputs(MONTH, " ")
		self.assertEqual(run.back_to_inputs(MONTH, "A made-up input changed."), {"discarded": 2})
		self.assertEqual(self._status(), rules.INPUTS)
		self.assertFalse(frappe.db.count("Salary Slip", {"payroll_entry": entry}))
		run.draft_slips(MONTH)  # the same entry takes the new slips
		self.assertEqual(frappe.db.get_value(run.DOCTYPE, MONTH, "payroll_entry"), entry)
		self.assertEqual(frappe.db.count("Salary Slip", {"payroll_entry": entry, "docstatus": 0}), 2)

	def test_a_change_of_structure_inside_the_month_is_left_to_hr(self):
		other = "flat10" if self.official.regime == "progressive" else "progressive"
		frappe.get_doc(
			{
				"doctype": "Salary Structure Assignment",
				"employee": self.official.employee,
				"salary_structure": self.structures[other],
				"company": COMPANY,
				"currency": "VND",
				"from_date": date(2027, 1, 15),
				"base": self.official.base,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		self._month()
		self._go(rules.DRAFTED)
		report = json.loads(frappe.db.get_value(run.DOCTYPE, MONTH, "report"))
		self.assertEqual(report["problems"], {"mid_month_structure_change": [self.official.employee]})
		self.assertEqual(report["slips"], {"draft": 1, "submitted": 0})

	def test_a_submitted_slip_cannot_go_back(self):
		self._month()
		self._go(rules.CONFIRMED)
		run.submit_slips(MONTH)
		with self.assertRaises(VetHrmError):
			run.back_to_inputs(MONTH, "Too late.")
		self.assertEqual(self._status(), rules.CONFIRMED)

	def test_steps_run_only_in_their_status(self):
		self._month()
		for step in (
			run.prepare_inputs,
			run.draft_slips,
			run.publish,
			run.confirm,
			run.submit_slips,
			run.close,
		):
			with self.subTest(step=step.__name__), self.assertRaises(frappe.ValidationError):
				step(MONTH)
		self.assertEqual(self._status(), rules.DRAFT)

	def test_a_month_without_a_reviewed_policy_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self._month("2027-04")
		self._month()
		with patch.object(vn_payroll, "VERIFIED_POLICIES", ()):
			with self.assertRaises(frappe.ValidationError) as caught:
				run.lock_workdays(MONTH)
		self.assertIn("cannot run", str(caught.exception))
		self.assertEqual(self._status(), rules.DRAFT)

	def test_only_an_hr_manager_runs_a_step(self):
		self._month()
		reader = make_user("payroll-run-reader@example.test", ensure_role("HR User"))
		frappe.set_user(reader)
		self.addCleanup(frappe.set_user, "Administrator")
		with self.assertRaises(frappe.PermissionError):
			run.lock_workdays(MONTH)
		frappe.set_user("Administrator")
		self.assertEqual(self._status(), rules.DRAFT)

	def test_a_form_cannot_set_what_only_a_step_writes(self):
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc(
				{"doctype": run.DOCTYPE, "month": MONTH, "company": COMPANY, "payroll_entry": "Another entry"}
			).insert()
		doc = self._month()
		doc.status, doc.report = rules.CLOSED, "{}"
		doc.flags.payroll_run = True  # anything but the run's own token
		with self.assertRaises(frappe.ValidationError):
			doc.save()
		self.assertEqual(self._status(), rules.DRAFT)

	def _bank_records(self) -> dict[str, dict]:
		"""A fake bank record per employee; returns employee -> bank, account, holder as the sheet must show them."""
		expected = {}
		for person in (self.official, self.part_time):
			record = fake_run.bank(self.rng, person.employee)
			if not frappe.db.exists("Bank", record["bank"]):
				frappe.get_doc({"doctype": "Bank", "bank_name": record["bank"]}).insert(
					ignore_permissions=True
				)
			frappe.get_doc(
				{
					"doctype": "VET Employee Bank",
					"employee": person.employee,
					"bank": record["bank"],
					"bank_account_no": record["account"],
					"account_holder": record["holder"],
				}
			).insert(ignore_permissions=True)
			expected[person.employee] = record
		return expected

	def _download(self, user: str):
		frappe.set_user(user)
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.local.response.clear()
		frappe.local.response_headers.clear()
		run.download_bank_file(MONTH)
		frappe.set_user("Administrator")
		sheet = load_workbook(io.BytesIO(frappe.local.response["filecontent"])).active
		return list(sheet.iter_rows(values_only=True))

	def test_the_bank_file_has_one_row_per_paid_slip_and_is_logged(self):
		self._plan()
		self._month()
		self._go(rules.CONFIRMED)
		expected = self._bank_records()
		with self.assertRaises(frappe.ValidationError):
			run.download_bank_file(MONTH)  # slips still draft: nothing to pay yet
		run.submit_slips(MONTH)
		logs = frappe.db.count("Access Log", {"reference_document": MONTH})
		reader = make_user("payroll-run-hr@example.test", ensure_role("HR Manager"))
		rows = self._download(reader)
		self.assertEqual(frappe.db.count("Access Log", {"reference_document": MONTH}), logs + 1)
		self.assertEqual(rows[0], bank_file.COLUMNS)
		net = {
			slip.employee: slip.net_pay
			for slip in frappe.get_all(
				"Salary Slip",
				{"payroll_entry": frappe.db.get_value(run.DOCTYPE, MONTH, "payroll_entry")},
				["employee", "net_pay"],
			)
		}
		self.assertEqual(
			rows[1:],
			[
				(
					employee,
					expected[employee]["bank"],
					expected[employee]["account"],
					expected[employee]["holder"],
					net[employee],
				)
				for employee in sorted(expected)
			],
		)
		# The payer reads the bank record at level 9 (the access rules of the bank DocType), and nobody else does.
		payer = make_user("payroll-run-payer@example.test", ensure_role(PAYER))
		self.assertEqual(len(self._download(payer)), 3)
		other = make_user("payroll-run-other@example.test", ensure_role("HR User"))
		frappe.set_user(other)
		self.addCleanup(frappe.set_user, "Administrator")
		with self.assertRaises(frappe.PermissionError):
			run.download_bank_file(MONTH)

	def test_an_employee_without_a_bank_record_blocks_the_file_unless_allowed(self):
		self._month()
		self._go(rules.CONFIRMED)
		run.submit_slips(MONTH)
		with self.assertRaises(VetHrmError) as caught:
			run.download_bank_file(MONTH)
		self.assertIn(self.official.employee, str(caught.exception))
		with self.assertRaises(VetHrmError) as nothing:
			run.download_bank_file(MONTH, allow_missing=1)
		self.assertIn("nothing to transfer", str(nothing.exception))

	def test_the_report_and_the_errors_hold_no_amount(self):
		self._plan()
		self._month()
		self._go(rules.DRAFTED)
		report = json.loads(frappe.db.get_value(run.DOCTYPE, MONTH, "report"))
		self.assertEqual(set(report), {"slips", "problems"})
		self.assertEqual(report["slips"], {"draft": 2, "submitted": 0})
		saved = frappe.db.get_value(run.DOCTYPE, MONTH, ["report", "payroll_entry", "status"])
		self.assertNotIn(str(self.advances[0].amount), " ".join(map(str, saved)))
		self.assertNotIn(str(self.official.base), " ".join(map(str, saved)))
