"""The monthly payroll run on a made-up company and made-up people: the steps in order, the inputs it makes, the slips it
drafts and submits in VND with nothing in the ledger, the refusals, and that nothing it stores or says holds an amount.
The company keeps its books in USD and has no payable account and no component account.
Overtime and advance records are stubbed with made-up lists; their own tests cover how they are filed and approved."""

import io
import json
import random
import re
import sys
import traceback
from collections import defaultdict
from contextlib import contextmanager
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

import frappe
import frappe.client
from erpnext.accounts.utils import FiscalYearError, get_fiscal_year
from frappe.desk.form.load import getdoc
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, add_months, add_to_date
from frappe.utils.error import get_error_metadata
from hrms.payroll.doctype.payroll_entry.payroll_entry import submit_salary_slips_for_employees
from openpyxl import load_workbook

from vet_hrm import access, guards, notices, vn_payroll, workspace
from vet_hrm.access_fields import BANK, PAYER
from vet_hrm.attendance import calendar, workday
from vet_hrm.errors import PayrollCurrencyError, VetHrmError
from vet_hrm.patches import payroll_structure
from vet_hrm.payroll import (
	account_changes,
	bank_file,
	dependants_run,
	design_overtime,
	ledger_totals,
	misa_export,
	overtime,
	payrun,
	run,
	sheet,
	split,
)
from vet_hrm.payroll import ledger_totals_rules as R
from vet_hrm.payroll import month as rules
from vet_hrm.requests.rules import (
	ANNUAL_LEAVE,
	BUSINESS_TRIP,
	DESIGN_OVERTIME,
	MATERNITY,
	MOTHERS_LEAVE,
)
from vet_hrm.setup import SALARY_COMPONENTS
from vet_hrm.tests import fake_payroll as fake
from vet_hrm.tests import fake_run
from vet_hrm.tests.fake_requests import ensure_role, give_holiday_lists, make_user
from vet_hrm.tests.test_access import raw_insert
from vet_hrm.tests.test_payroll_structure import END, START
from vet_hrm.tests.test_workday import ensure_checkin_fields

COMPANY = "VET HRM Run Test Company"  # its own company: the structure tests leave committed people in theirs
HOLIDAYS = "VET HRM Run Test 2027"  # not the structure tests' list: they make the company assignment with it
MONTH = "2027-01"
PAID_ON = "2027-02-05"
OFFICIAL, PART_TIME = "VET HRM Run Test Official", "VET HRM Run Test Part-time"
TC, TCVG, TU = "Tang ca", "Tang ca vuot gioi han", "Tam ung luong"
OLD_SALARY, OLD_LUNCH, DESIGN = "Luong theo cong LS cu", "Phu cap an trua LS cu", "Tang ca thiet ke"
SUNDAY_TRIP = "Cong tac chu nhat"
JOB = "vet_hrm.payroll.run.draft_slips_job"
RATE, PRICE = "VET Designer OT Rate", "VET Designer OT Price"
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
				"default_currency": "USD",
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
		give_holiday_lists(2027)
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
		# Nothing of the ledger is set up for pay: no payable account here, no component account for this company.
		frappe.db.set_value("Company", COMPANY, "default_payroll_payable_account", None)
		employment_type(OFFICIAL, "CT")
		employment_type(PART_TIME, "PT")

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("payroll_run_test")
		self.addCleanup(frappe.db.rollback, save_point="payroll_run_test")
		self.rng = random.Random(7)
		self.queued = []
		self.entries, self.advances, self.design = {}, [], []
		stubs = (
			patch.object(workday, "assert_trusted_ingress"),
			patch.object(workday, "_month_requests", lambda employee, month: []),
			patch.object(workday, "_holidays", lambda employee, start, end: [START]),
			patch.object(workday, "get_system_timezone", lambda: workday.TIMEZONE),
			patch.object(run.requests_api, "month_overtime", self._overtime),
			patch.object(
				run.requests_api,
				"month_overtime_employees",
				lambda month: set(self.entries) if month == MONTH else set(),
			),
			patch.object(run.requests_api, "month_advance_amounts", lambda month: self.advances),
			patch.object(run.requests_api, "month_design_overtime", lambda month: self.design),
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
		return frappe._dict(employee=employee.name, base=ssa["base"], regime=regime, ssa=ssa)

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

	def _filters(self, **more) -> dict:
		return {**rules.month_slips(COMPANY, MONTH), **more}

	def _slip(self, person) -> frappe.model.document.Document:
		return frappe.get_doc("Salary Slip", self._filters(employee=person.employee))

	def _ledger(self) -> dict:
		return {
			doctype: frappe.db.count(doctype)
			for doctype in ("Payroll Entry", "Journal Entry", "GL Entry", "Payment Entry")
		}

	def _counts(self) -> dict:
		return run._slip_counts(frappe.get_doc(run.DOCTYPE, MONTH))

	def _assert_figures(self, person) -> None:
		"""Salary, insurance and tax lines of the slip equal the pure rules on its own VND values."""
		slip = self._slip(person)
		fields = (
			"custom_vn_month_days",
			"custom_vn_standard_days",
			"custom_vn_paid_days",
			"custom_vn_insured",
			"custom_vn_dependants",
		)
		values = person.ssa | {field: slip.get(field) for field in fields}
		additional = {row.abbr: row.amount for row in slip.earnings if row.abbr not in vn_payroll.EARNINGS}
		expected = vn_payroll.evaluate(
			person.regime, END, values, additional, region=vn_payroll.PAYROLL_REGION
		)
		amounts = {row.abbr: row.amount for row in [*slip.earnings, *slip.deductions]}
		self.assertEqual({abbr: amounts.get(abbr, 0) for abbr in expected}, expected)

	def _rows(self, person, month: str = MONTH) -> dict[str, float]:
		return {
			row.salary_component: row.amount
			for row in frappe.get_all(
				"Additional Salary",
				{
					"employee": person.employee,
					"ref_doctype": run.DOCTYPE,
					"ref_docname": month,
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

		ledger = self._ledger()
		run.draft_slips(MONTH)
		self.assertEqual(self._status(), rules.DRAFTED)
		self.assertEqual(self.queued[0]["job_id"], f"vet_hrm:payroll_month:{MONTH}:slips")
		self.assertTrue(self.queued[0]["deduplicate"])
		self.assertFalse(frappe.db.get_value(run.DOCTYPE, MONTH, "payroll_entry"))
		self.assertEqual(self._counts(), {"draft": 2, "submitted": 0})
		inputs = {"company": COMPANY, "ref_docname": MONTH, "docstatus": 1}
		self.assertEqual(set(frappe.get_all("Additional Salary", inputs, pluck="currency")), {"VND"})
		for person in (self.official, self.part_time):
			self._slip(person).save()  # saving a draft again keeps the currency and the figures
			self.assertEqual(self._slip(person).currency, "VND")
			self._assert_figures(person)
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
		submitted = frappe.get_all(
			"Salary Slip", self._filters(), ["currency", "payroll_entry", "journal_entry"]
		)
		self.assertEqual(
			[(s.currency, s.payroll_entry or None, s.journal_entry or None) for s in submitted],
			[("VND", None, None)] * 2,
		)
		self.assertEqual(self._ledger(), ledger)
		self.assertEqual(len(misa_export.slips_of(MONTH)), 2)
		run.mark_paid(MONTH)
		run.close(MONTH)
		self.assertEqual(self._status(), rules.CLOSED)
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc(run.DOCTYPE, MONTH).save()

	def test_a_slip_counts_the_dependants_of_its_month_not_the_count_of_the_base(self):
		employee = frappe.get_doc("Employee", self.official.employee)
		employee.custom_vn_dependants = 5
		employee.append("custom_vn_dependant_details", {"full_name": "Run Test A", "registered_from": START})
		employee.append(
			"custom_vn_dependant_details", {"full_name": "Run Test B", "registered_from": date(2027, 2, 1)}
		)
		employee.save(ignore_permissions=True)
		self._month()
		self._go(rules.DRAFTED)
		self.assertEqual(self._slip(self.official).custom_vn_dependants, 1)
		self.assertEqual(self._slip(self.part_time).custom_vn_dependants, 0)
		counts = lambda month: dependants_run.slip_counts([self.official.employee], month)  # noqa: E731
		self.assertEqual(
			(counts("2026-12"), counts("2027-02")), ({self.official.employee: 0}, {self.official.employee: 2})
		)

	def test_a_slip_made_by_hand_must_carry_the_dated_count_of_an_employee_with_rows(self):
		employee = frappe.get_doc("Employee", self.official.employee)
		employee.append("custom_vn_dependant_details", {"full_name": "Run Test C", "registered_from": START})
		employee.save(ignore_permissions=True)
		slip = frappe._dict(
			docstatus=0,
			employee=employee.name,
			start_date=START,
			company=COMPANY,
			custom_vn_dependants=0,
			get_doc_before_save=lambda: None,
		)
		with self.assertRaises(frappe.ValidationError) as caught:
			dependants_run.refuse_wrong_dependants(slip)
		self.assertIn("must be 1", str(caught.exception))
		slip.custom_vn_dependants = 1
		dependants_run.refuse_wrong_dependants(slip)

	def test_an_employee_without_rows_needs_no_dependants_and_a_slip_without_a_start_is_refused(self):
		slip = frappe._dict(
			docstatus=0,
			employee=self.part_time.employee,
			start_date=START,
			company=COMPANY,
			custom_vn_dependants=9,
			get_doc_before_save=lambda: None,
		)
		with self.assertRaises(frappe.ValidationError) as caught:
			dependants_run.refuse_wrong_dependants(slip)
		self.assertIn("must be 0", str(caught.exception))
		slip.custom_vn_dependants = 0
		dependants_run.refuse_wrong_dependants(slip)
		for missing in ("employee", "start_date"):
			with self.assertRaises(frappe.ValidationError):
				dependants_run.refuse_wrong_dependants(frappe._dict({**slip, missing: None}))

	def test_a_slip_is_checked_as_it_is_submitted_and_its_number_does_not_change_in_that_call(self):
		employee = frappe.get_doc("Employee", self.official.employee)
		employee.append("custom_vn_dependant_details", {"full_name": "Run Test D", "registered_from": START})
		employee.save(ignore_permissions=True)
		draft = frappe._dict(custom_vn_dependants=1)
		submitting = frappe._dict(
			docstatus=1,
			employee=employee.name,
			start_date=START,
			company=COMPANY,
			custom_vn_dependants=1,
			get_doc_before_save=lambda: draft,
		)
		dependants_run.refuse_wrong_dependants(submitting)
		# The wrong number at submit, even when the stored draft already carried it.
		submitting.custom_vn_dependants = 9
		draft.custom_vn_dependants = 9
		with self.assertRaises(frappe.ValidationError) as caught:
			dependants_run.refuse_wrong_dependants(submitting)
		self.assertIn("must be 1", str(caught.exception))
		# The right number, but changed in the call that submits.
		submitting.custom_vn_dependants = 1
		with self.assertRaises(frappe.ValidationError) as caught:
			dependants_run.refuse_wrong_dependants(submitting)
		self.assertIn("cannot change", str(caught.exception))
		# A cancelled slip is not saved through `validate`.
		dependants_run.refuse_wrong_dependants(frappe._dict({**submitting, "docstatus": 2}))

	def test_the_conversion_turns_the_base_count_into_rows_once(self):
		employee = frappe.get_doc("Employee", self.part_time.employee)
		employee.custom_vn_dependants = 2
		employee.save(ignore_permissions=True)
		rows = {"parent": employee.name, "parenttype": "Employee"}
		dry = dependants_run.convert()
		self.assertEqual(frappe.db.count("VET Employee Dependant", rows), 0)
		self.assertEqual(dry["month"], "2026-01")
		done = dependants_run.convert(apply=1)
		self.assertEqual(frappe.db.count("VET Employee Dependant", rows), 2)
		self.assertEqual((done["rows_added"], done["rows_to_add"]), (dry["rows_to_add"], 0))
		self.assertEqual(dependants_run.slip_counts([employee.name], MONTH), {employee.name: 2})
		again = dependants_run.convert(apply=1)
		self.assertEqual((again["rows_added"], again["read_back_total"]), (0, done["read_back_total"]))
		self.assertEqual(frappe.db.count("VET Employee Dependant", rows), 2)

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
		self.assertEqual(frappe.get_message_log()[-1]["message"], str(caught.exception))
		self.assertIn(self.official.employee, str(caught.exception))
		self.assertEqual(self._status(), rules.LOCKED)

	def test_going_back_discards_the_draft_slips_and_needs_a_reason(self):
		self._plan()
		self._month()
		self._go(rules.DRAFTED)
		with self.assertRaises(frappe.ValidationError):
			run.back_to_inputs(MONTH, " ")
		self.assertEqual(run.back_to_inputs(MONTH, "A made-up input changed."), {"discarded": 2})
		self.assertEqual(self._status(), rules.INPUTS)
		self.assertFalse(frappe.db.count("Salary Slip", self._filters()))
		run.draft_slips(MONTH)
		self.assertEqual(self._counts(), {"draft": 2, "submitted": 0})

	def _listed(self, code: str) -> list[str]:
		"""Who the month page names under `code`, as a blocker or as a warning."""
		got = payrun.month_steps(MONTH)
		found = [*got["warnings"], *(b for step in got["steps"] for b in step["blockers"])]
		return [row["id"] for problem in found if problem["code"] == code for row in problem["rows"]]

	def _type_problems(self) -> dict[str, list[str]]:
		"""Who the month page names for their employment type: against the salary row, and changed after the month."""
		return {
			code: found
			for code in ("type_against_salary_row", "type_changed_after_month")
			if (found := self._listed(code))
		}

	def _type_saved(self, person, kind: str, on: str) -> None:
		"""HR saves the employee form with another employment type at `on`: the form history keeps who and when."""
		own = {"ref_doctype": "Employee", "docname": person.employee}
		before = frappe.get_all("Version", own, pluck="name")
		doc = frappe.get_doc("Employee", person.employee)
		doc.employment_type = kind
		doc.save(ignore_permissions=True, ignore_version=False)
		(version,) = frappe.get_all("Version", own | {"name": ["not in", before or [""]]}, pluck="name")
		frappe.db.set_value("Version", version, "creation", on, update_modified=False)

	def test_a_type_that_does_not_fit_the_salary_row_is_named_before_the_slips_go_out(self):
		employment_type("Run Test Intern", "TTS")
		intern = self._person(3, "Run Test Intern", "flat10")
		self._raise_on(self.official, date(2027, 1, 20))
		frappe.db.set_value("Employee", self.part_time.employee, "relieving_date", date(2027, 1, 22))
		self._month()
		run.lock_workdays(MONTH)
		# Official staff with a raise, a part-timer who left and an intern, all on full-day credit: nothing to say.
		self.assertEqual(self._type_problems(), {})
		# Each on the other's type, the salary rows as they are.
		frappe.db.set_value("Employee", self.official.employee, "employment_type", PART_TIME)
		frappe.db.set_value("Employee", intern.employee, "employment_type", OFFICIAL)
		both = {"type_against_salary_row": sorted([self.official.employee, intern.employee])}
		self.assertEqual(self._type_problems(), both)
		# A month of 2026 is what Lark paid: its rows are not compared with the types of today.
		_staff, past = run._staff(frappe._dict(month=MONTH, company=COMPANY, parallel=1))
		self.assertNotIn("type_against_salary_row", past)
		run.prepare_inputs(MONTH)
		self.assertEqual(self._type_problems(), both)
		run.draft_slips(MONTH)
		self.assertEqual(self._type_problems(), both)
		self.assertEqual(self._counts(), {"draft": 3, "submitted": 0})  # told, never stopped

	def test_somebody_made_official_inside_the_month_on_a_new_row_is_not_named(self):
		self._raise_on(frappe._dict(self.part_time, regime="progressive"), date(2027, 1, 20))
		self._type_saved(self.part_time, OFFICIAL, "2027-01-20 09:00:00")
		self._month()
		run.lock_workdays(MONTH)
		self.assertEqual(self._type_problems(), {})

	def test_a_type_changed_after_the_month_is_named_from_the_form_history(self):
		employment_type("Run Test Intern", "TTS")
		employment_type("Run Test Trainee", "TTS")
		intern = self._person(3, "Run Test Intern", "flat10")
		renewed = self._person(4, "Run Test Intern", "flat10")
		blank = self._person(5, PART_TIME, "flat10")
		frappe.db.set_value("Employee", blank.employee, "employment_type", None)
		self._month()
		run.lock_workdays(MONTH)
		self._type_saved(renewed, "Run Test Trainee", "2027-02-01 09:00:00")  # the same stage: paid the same
		self._type_saved(blank, PART_TIME, "2027-02-01 09:00:00")  # a missing type filled in
		self._type_saved(self.part_time, OFFICIAL, "2027-01-31 23:00:00")  # inside the month
		self._type_saved(self.part_time, PART_TIME, "2027-01-31 23:30:00")
		self.assertEqual(self._type_problems(), {})

		# Both types are paid on the 10 % row, with other standard days: only the history tells.
		self._type_saved(intern, PART_TIME, "2027-02-01 00:00:00")
		self.assertEqual(self._type_problems(), {"type_changed_after_month": [intern.employee]})
		# Changed once more: the type of the last day of the month is still the one compared with.
		self._type_saved(intern, "Run Test Trainee", "2027-02-02 09:00:00")
		self.assertEqual(self._type_problems(), {})
		self._type_saved(intern, PART_TIME, "2027-02-03 09:00:00")
		run.prepare_inputs(MONTH)
		run.draft_slips(MONTH)
		self.assertEqual(self._type_problems(), {"type_changed_after_month": [intern.employee]})
		self.assertEqual(self._counts(), {"draft": 5, "submitted": 0})

	def test_workdays_corrected_after_the_draft_are_named_and_stop_the_submit(self):
		official = {"employee": self.official.employee}
		frappe.db.set_value("Salary Structure Assignment", official, "custom_vn_full_cong", 0)
		self._month()
		run.lock_workdays(MONTH)
		record = official | {"month": MONTH}
		frappe.db.set_value(run.WORKDAY, record, "month_total", 20)
		for step in (run.prepare_inputs, run.draft_slips):
			step(MONTH)
		# A position changed since the draft, with the workdays untouched, is not a correction of the workdays.
		frappe.db.set_value("Employee", self.official.employee, "employment_type", PART_TIME)
		self.assertEqual(self._listed("workday_changed"), [])
		frappe.db.set_value("Employee", self.official.employee, "employment_type", OFFICIAL)

		workday.unlock(MONTH, "A made-up punch was missing.")
		everyone = sorted((self.official.employee, self.part_time.employee))
		self.assertEqual(self._listed("workday_changed"), everyone)
		frappe.db.set_value(run.WORKDAY, record, "month_total", 21)
		frappe.db.set_value(run.WORKDAY, {"month": MONTH}, "locked", 1)
		self.assertEqual(self._listed("workday_changed"), [self.official.employee])

		run.publish(MONTH)
		run.confirm(MONTH)
		self.assertEqual(self._listed("workday_changed"), [self.official.employee])
		with self.assertRaises(VetHrmError) as caught:
			run.submit_slips(MONTH)
		self.assertEqual(frappe.get_message_log()[-1]["message"], str(caught.exception))
		self.assertIn(self.official.employee, str(caught.exception))
		self.assertNotIn(self.part_time.employee, str(caught.exception))
		self.assertEqual(self._counts(), {"draft": 2, "submitted": 0})

		run.back_to_inputs(MONTH, "The workdays were corrected.")
		for step in (run.draft_slips, run.publish, run.confirm):
			step(MONTH)
		self.assertEqual(self._listed("workday_changed"), [])
		self.assertEqual(run.submit_slips(MONTH), {"draft": 0, "submitted": 2})

	def test_the_lock_is_warned_of_leave_not_submitted_and_requests_still_waiting(self):
		self._month()
		leave = raw_insert(
			{
				"doctype": "Leave Application",
				"employee": self.official.employee,
				"company": COMPANY,
				"from_date": START,
				"to_date": START,
			}
		)
		raw_insert(
			{
				"doctype": "VET HR Request",
				"employee": self.part_time.employee,
				"request_type": "Giải trình công",
				"status": "Pending",
				"start_at": f"{START} 08:00:00",
				"end_at": f"{START} 17:00:00",
			}
		)
		rows = [{"name": leave, "from_date": START, "to_date": START}]
		with patch.object(payrun.approval, "leave_awaiting_submit", lambda: rows):
			self.assertEqual(self._listed("leave_not_submitted"), [self.official.employee])
			self.assertEqual(self._listed("requests_waiting"), [self.part_time.employee])
		# A leave of another month is not this month's.
		later = [{"name": leave, "from_date": date(2027, 3, 1), "to_date": date(2027, 3, 1)}]
		with patch.object(payrun.approval, "leave_awaiting_submit", lambda: later):
			self.assertEqual(self._listed("leave_not_submitted"), [])
		# The payroll readers may not read HR's lists, and see the page all the same.
		self._as("payroll-run-waiting-reader@example.test", "VET Payroll Reader")
		self.assertEqual(self._listed("requests_waiting"), [])

	def test_the_mark_of_the_inputs_does_not_tell_who_took_the_same_advance(self):
		self._month()
		amount = fake.amount(self.rng)
		for person in (self.official, self.part_time):
			self.advances.append(frappe._dict(employee=person.employee, kind="Ứng lương", amount=amount))
		digests = run._paid_requests(MONTH)["advance"]
		self.assertEqual(len(digests), 2)
		self.assertEqual(len(set(digests.values())), 2)

	def test_what_is_approved_or_withdrawn_after_the_inputs_is_listed_until_they_run_again(self):
		self._month()
		self._go(rules.INPUTS)
		codes = (
			"overtime_after_inputs",
			"design_overtime_after_inputs",
			"sunday_trip_after_inputs",
			"advance_after_inputs",
		)

		def approved(employee, kind, day, **more) -> str:
			return raw_insert(
				{
					"doctype": "VET HR Request",
					"employee": employee,
					"request_type": kind,
					"status": "Approved",
					"start_at": f"{day} 18:00:00",
					"end_at": f"{day} 20:00:00",
					# Saved before the inputs ran and committed after their read: no time of the record tells.
					"creation": "2000-01-01 00:00:00",
					"modified": "2000-01-01 00:00:00",
					**more,
				}
			)

		self.assertEqual([self._listed(code) for code in codes], [[], [], [], []])
		official, part_time = [self.official.employee], [self.part_time.employee]
		overtime = approved(self.official.employee, "Tăng ca", "2027-01-05")
		design = approved(self.official.employee, DESIGN_OVERTIME, "2027-01-06")
		trip = approved(self.official.employee, BUSINESS_TRIP, "2027-01-10", sunday_cong=1)
		advance = frappe._dict(
			employee=self.part_time.employee, kind="Ứng lương", amount=fake.amount(self.rng)
		)
		self.advances.append(advance)
		self.assertEqual([self._listed(code) for code in codes], [official, official, official, part_time])
		run.draft_slips(MONTH)
		self.assertEqual(self._listed("overtime_after_inputs"), official)
		run.back_to_inputs(MONTH, "A made-up input changed.")
		run.prepare_inputs(MONTH)
		self.assertEqual([self._listed(code) for code in codes], [[], [], [], []])

		# As long, but at night: other pay.
		hours = {"start_at": "2027-01-05 22:00:00", "end_at": "2027-01-06 00:00:00"}
		frappe.db.set_value("VET HR Request", overtime, hours)
		self.assertEqual(self._listed("overtime_after_inputs"), official)

		# A trip without Sunday credit pays nothing, so it is not listed.
		approved(self.part_time.employee, BUSINESS_TRIP, "2027-01-17")
		for name in (overtime, design):
			frappe.db.set_value("VET HR Request", name, "status", "Cancelled")
		frappe.db.set_value("VET HR Request", trip, "sunday_cong", 0)
		self.advances.clear()
		self.assertEqual([self._listed(code) for code in codes], [official, official, official, part_time])
		run.prepare_inputs(MONTH)
		self.assertEqual([self._listed(code) for code in codes], [[], [], [], []])

	def _drafted_by_days(self, through: str = rules.DRAFTED) -> dict:
		"""A month whose official is paid by the days of their record (20); returns that record's filters."""
		official = {"employee": self.official.employee}
		frappe.db.set_value("Salary Structure Assignment", official, "custom_vn_full_cong", 0)
		self._month()
		run.lock_workdays(MONTH)
		record = official | {"month": MONTH}
		frappe.db.set_value(run.WORKDAY, record, "month_total", 20)
		steps = (run.prepare_inputs, run.draft_slips, run.publish, run.confirm)
		for step in steps if through == rules.CONFIRMED else steps[:2]:
			step(MONTH)
		return record

	def test_a_relock_without_a_correction_leaves_the_drafts_alone(self):
		self._month()
		self._go(rules.DRAFTED)
		where = {"month": MONTH}
		saved = frappe.get_all(run.WORKDAY, where, pluck="modified", order_by="name")
		workday.unlock(MONTH, "A made-up check.")
		workday.lock(MONTH)
		self.assertEqual(frappe.get_all(run.WORKDAY, where, pluck="modified", order_by="name"), saved)
		self.assertEqual(self._listed("workday_changed"), [])

	def test_a_person_out_of_the_run_is_named_only_once_their_workdays_change(self):
		record = self._drafted_by_days()
		# Without a salary row the run does not return them any more.
		frappe.db.set_value(
			"Salary Structure Assignment", {"employee": self.official.employee}, "docstatus", 2
		)
		self.assertEqual(self._listed("workday_changed"), [])
		frappe.db.set_value(run.WORKDAY, record, "month_total", 21)
		self.assertEqual(self._listed("workday_changed"), [self.official.employee])

	def test_a_correction_saved_while_the_slips_are_drafted_is_caught(self):
		record = self._drafted_by_days()
		# Not what the drafting read, though saved before the slip was made.
		before = add_to_date(self._slip(self.official).creation, seconds=-1)
		frappe.db.set_value(
			run.WORKDAY, record, {"month_total": 21, "modified": before}, update_modified=False
		)
		self.assertEqual(self._listed("workday_changed"), [self.official.employee])

	def test_an_amended_draft_is_compared_and_the_submit_says_what_works(self):
		record = self._drafted_by_days(rules.CONFIRMED)
		run.submit_slips(MONTH)
		slip = self._slip(self.official)
		slip.cancel()
		# Corrected before the amendment is made, which copies the old days.
		frappe.db.set_value(run.WORKDAY, record, "month_total", 21)
		self._amendment(slip).insert(ignore_permissions=True)
		self.assertEqual(self._listed("workday_changed"), [self.official.employee])
		self.assertIn("Cancel the submitted slips", self._refused(run.submit_slips, MONTH))
		# And that is what works.
		self._slip(self.part_time).cancel()
		run.back_to_inputs(MONTH, "The workdays were corrected.")
		for step in (run.draft_slips, run.publish, run.confirm):
			step(MONTH)
		self.assertEqual(run.submit_slips(MONTH), {"draft": 0, "submitted": 2})

	def test_an_amended_draft_whose_workdays_were_not_corrected_is_submitted(self):
		self._drafted_by_days(rules.CONFIRMED)
		run.submit_slips(MONTH)
		slip = self._slip(self.official)
		slip.cancel()
		self._amendment(slip).insert(ignore_permissions=True)
		# The days drafting would write now are others, as after a change of position from the next month on.
		other = {field: 1 for field in run.WORKDAY_FIELDS}
		with patch.object(run, "_slip_fields", return_value=other):
			self.assertEqual(self._listed("workday_changed"), [])
			self.assertEqual(run.submit_slips(MONTH), {"draft": 0, "submitted": 2})

	def test_a_refusal_of_the_month_page_keeps_no_frame_that_read_pay(self):
		self._month()

		def refuse(doc):
			raise VetHrmError("A made-up refusal.")

		frames = []
		with patch.object(payrun, "_blockers", refuse):
			try:
				payrun.month_steps(MONTH)
			except VetHrmError as error:
				frames = [frame.name for frame in traceback.extract_tb(error.__traceback__)]
		self.assertIn("month_steps", frames)
		self.assertNotIn("refuse", frames)

	def test_going_back_forgets_the_payslip_notices_so_a_republished_slip_is_told_again(self):
		self._month()
		self._go(rules.PUBLISHED)
		claims = [notices.payslip_claim(MONTH, kind) for kind in ("published", "day5", "day6", "all")]
		self.addCleanup(notices.forget_payslip_notices, MONTH)  # Redis, which the rollback does not reach
		for claim in claims:
			notices._claim(claim, 60)
		run.back_to_inputs(MONTH, "A made-up input changed.")
		self.assertEqual([notices._claim(claim, 60) for claim in claims], [True] * 4)

	def test_a_slip_amended_after_the_payment_is_named_to_who_pays(self):
		self._submitted_month()
		self._download("Administrator")
		self._mark_paid()
		self.assertEqual(self._listed("slip_after_transfer"), [])
		slip = self._slip(self.part_time)
		slip.cancel()
		self._amendment(slip).insert(ignore_permissions=True).submit()
		self.assertEqual(self._listed("slip_after_transfer"), [self.part_time.employee])
		self._as("payroll-run-raised-reader@example.test", "VET Payroll Reader")
		self.assertEqual(self._listed("slip_after_transfer"), [])

	def test_a_slip_amended_between_the_file_and_the_payment_is_named(self):
		self._submitted_month()
		self._download("Administrator")
		slip = self._slip(self.part_time)
		slip.cancel()
		self._amendment(slip).insert(ignore_permissions=True).submit()
		self._mark_paid()  # the bank got the figures of the file
		self.assertEqual(self._listed("slip_after_transfer"), [self.part_time.employee])

	def test_a_transfer_of_some_from_the_file_and_some_not_keeps_the_time_of_the_file(self):
		self._submitted_month()
		self._mark_paid()  # no file: nobody is recorded
		self._file_for(self.official)
		slip = self._slip(self.official)
		slip.cancel()
		self._amendment(slip).insert(ignore_permissions=True).submit()
		self._record(self.official, self.part_time)
		self.assertEqual(self._listed("slip_after_transfer"), [self.official.employee])

	def test_a_slip_amended_after_the_day_of_a_transfer_recorded_later_is_named(self):
		self._submitted_month()
		self._mark_paid()
		self._record(self.official, self.part_time)
		# HR typed an earlier day of payment, and recorded it after the slip was amended.
		frappe.db.set_value("Salary Slip", self._filters(), "creation", "2000-01-01", update_modified=False)
		payments = json.loads(frappe.db.get_value(run.DOCTYPE, MONTH, "payment_record"))
		for transfer in payments["transfers"]:
			transfer.update(paid_on="2000-01-02", on="2099-01-01 00:00:00.000000")
		frappe.db.set_value(run.DOCTYPE, MONTH, "payment_record", json.dumps(payments))
		slip = self._slip(self.part_time)
		slip.cancel()
		self._amendment(slip).insert(ignore_permissions=True).submit()
		self.assertEqual(self._listed("slip_after_transfer"), [self.part_time.employee])

	def _problems(self) -> dict:
		return json.loads(frappe.db.get_value(run.DOCTYPE, MONTH, "report"))["problems"]

	def test_the_problems_of_the_inputs_stay_listed_until_the_inputs_run_again(self):
		trips = [{"employee": "HR-EMP-00000", "day": date(2027, 1, 10), "cong": 1}]
		listed = {"sunday_trip_without_slip": ["HR-EMP-00000"]}
		self._month()
		with patch.object(run.requests_api, "month_sunday_trips", lambda month: trips):
			self._go(rules.DRAFTED)
		self.assertEqual(self._problems(), listed)
		run.back_to_inputs(MONTH, "A made-up input changed.")
		self.assertEqual(self._problems(), listed)
		run.prepare_inputs(MONTH)
		self.assertEqual(self._problems(), {})

	def test_the_problems_of_the_inputs_stay_listed_on_a_paid_month(self):
		trips = [{"employee": "HR-EMP-00000", "day": date(2027, 1, 10), "cong": 1}]
		self._month()
		with patch.object(run.requests_api, "month_sunday_trips", lambda month: trips):
			self._go(rules.CONFIRMED)
		run.submit_slips(MONTH)
		run.mark_paid(MONTH)
		self.assertEqual(self._problems(), {"sunday_trip_without_slip": ["HR-EMP-00000"]})

	def test_a_failed_draft_keeps_the_latest_problems_of_the_inputs(self):
		self._month()
		self._go(rules.INPUTS)
		listed = {"sunday_trip_without_slip": ["HR-EMP-00000"]}

		def fail(doc):
			# The inputs ran again in another session while the job was working.
			frappe.db.set_value(run.DOCTYPE, MONTH, "report", json.dumps({"rows": {}, "problems": listed}))
			raise VetHrmError("Made up.")

		with (
			patch.object(run, "_draft", fail),
			patch.object(frappe.db, "rollback"),
			patch.object(frappe.db, "commit"),
			self.assertRaises(VetHrmError),
		):
			run.draft_slips_job(month=MONTH)
		report = json.loads(frappe.db.get_value(run.DOCTYPE, MONTH, "report"))
		self.assertEqual((report["failed"], report["problems"]), ("Made up.", listed))

	def test_the_rows_of_someone_relieved_before_the_month_stop_the_draft_step(self):
		employee = self.official.employee
		self.entries[employee] = [(date(2027, 1, 5), 60, 0, "NT")]
		self._month()
		self._go(rules.INPUTS)
		frappe.db.set_value("Employee", employee, "relieving_date", date(2026, 12, 31))
		frappe.clear_document_cache("Employee", employee)
		with self.assertRaises(VetHrmError) as caught:
			run._draft(frappe.get_doc(run.DOCTYPE, MONTH))
		self.assertEqual(frappe.get_message_log()[-1]["message"], str(caught.exception))
		self.assertIn(employee, str(caught.exception))
		run.prepare_inputs(MONTH)
		self.assertFalse(self._rows(self.official))

	def test_a_relieving_date_entered_after_the_inputs_stops_the_draft_step(self):
		employee = self.official.employee
		self.entries[employee] = [(date(2027, 1, 25), 60, 0, "NT")]
		self._month()
		self._go(rules.INPUTS)
		frappe.db.set_value("Employee", employee, "relieving_date", date(2027, 1, 17))
		frappe.clear_document_cache("Employee", employee)
		doc = frappe.get_doc(run.DOCTYPE, MONTH)
		with self.assertRaises(VetHrmError) as caught:
			run._draft(doc)
		self.assertEqual(frappe.get_message_log()[-1]["message"], str(caught.exception))
		self.assertIn(employee, str(caught.exception))
		run.prepare_inputs(MONTH)
		self.assertNotIn(TC, self._rows(self.official))
		run.draft_slips(MONTH)
		self.assertEqual(self._counts(), {"draft": 2, "submitted": 0})
		self.assertEqual(self._problems()["request_outside_employment"], [employee])

	def _raise_on(self, person, day: date) -> frappe._dict:
		"""A made-up raise of `person` from `day`, on the same structure; returns the row it replaces and the new one."""
		old = frappe.get_all(
			"Salary Structure Assignment",
			{"employee": person.employee, "docstatus": 1},
			["base", "custom_vn_lunch", "custom_vn_si_base"],
		)[0]
		ssa = fake.assignment(self.rng)
		ssa["base"] = old.base + fake.amount(self.rng)
		ssa["custom_vn_si_base"] = min(ssa["custom_vn_si_base"], ssa["base"])
		frappe.get_doc(
			{
				"doctype": "Salary Structure Assignment",
				"employee": person.employee,
				"salary_structure": self.structures[person.regime],
				"company": COMPANY,
				"currency": "VND",
				"from_date": day,
				"custom_vn_full_cong": 1,
				**ssa,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		return frappe._dict(old=old, new=ssa)

	def _credit_of_working_days(self):
		"""A day credit of 1 for every day of the month but Sundays, as the workday records of the people would hold."""
		days = {day: 1 for day in (date(2027, 1, n) for n in range(1, 32)) if day.weekday() != 6}
		return patch.object(run, "_day_finals", lambda names: {name: days for name in names}), days

	def test_a_raise_inside_the_month_is_paid_in_parts_on_the_two_rows(self):
		rows = self._raise_on(self.official, date(2027, 1, 20))
		own = {"employee": self.official.employee}
		frappe.db.set_value("Salary Structure Assignment", own, "custom_vn_full_cong", 0)
		stub, days = self._credit_of_working_days()
		self._month()
		run.lock_workdays(MONTH)
		frappe.db.set_value(run.WORKDAY, own | {"month": MONTH}, "month_total", sum(days.values()))
		with stub:
			run.prepare_inputs(MONTH)
			run.draft_slips(MONTH)
		self._assert_paid_in_parts(rows, split.days_in(days, date(2027, 1, 20), date(2027, 1, 31)))

	def test_a_raise_of_full_day_credit_staff_counts_from_its_day_without_a_punch(self):
		rows = self._raise_on(self.official, date(2027, 1, 20))
		self._month()
		self._go(rules.DRAFTED)
		since = (date(2027, 1, n) for n in range(20, 32))
		self._assert_paid_in_parts(rows, sum(map(calendar.standard_credit, since)))

	def test_the_calendar_days_of_a_raise_end_with_the_employment(self):
		self._raise_on(self.official, date(2027, 1, 20))
		frappe.db.set_value("Employee", self.official.employee, "relieving_date", date(2027, 1, 22))
		self._month()
		self._go(rules.LOCKED)
		staff, _problems = run._staff(frappe.get_doc(run.DOCTYPE, MONTH))
		person = next(person for person in staff if person.employee == self.official.employee)
		self.assertEqual(person.paid.new, 3)

	def _assert_paid_in_parts(self, rows, new_days: float):
		report = json.loads(frappe.db.get_value(run.DOCTYPE, MONTH, "report"))
		self.assertEqual(report["problems"], {})
		self.assertEqual(report["slips"], {"draft": 2, "submitted": 0})
		month_days = calendar.standard_days(MONTH)
		standard = vn_payroll.standard_days(month_days, "CT")
		slip = self._slip(self.official)
		# The slip is the new row's, from the day of the raise; the days before it are earnings of the run.
		self.assertEqual(slip.start_date, date(2027, 1, 20))
		self.assertEqual(slip.custom_vn_paid_days, new_days)
		self.assertEqual(slip.custom_vn_insured, 1)  # a raise does not drop the insurance of the month
		old_salary, old_lunch = split.old_amounts([(rows.old, standard - new_days)], standard, month_days)
		paid = self._rows(self.official)
		self.assertEqual(paid[OLD_SALARY], old_salary)
		self.assertEqual(paid.get(OLD_LUNCH, 0), old_lunch)
		# Whoever had no raise is paid as before.
		self.assertNotIn(OLD_SALARY, self._rows(self.part_time))

	def test_the_days_of_a_split_month_hold_the_holidays_as_they_were_locked(self):
		employee = self.official.employee

		def holiday() -> float:
			record = frappe.db.get_value(run.WORKDAY, {"employee": employee, "month": MONTH})
			return run._day_finals([record])[record][START]

		workday.recompute(MONTH)
		self.assertEqual(holiday(), 1.0)
		frappe.db.set_value("Employee", employee, workday.WORK_STATUS, workday.ON_MATERNITY)
		self.assertEqual(holiday(), 1.0)  # the record, not the profile of today
		workday.recompute(MONTH)
		self.assertEqual(holiday(), 0)

	def test_staff_without_a_stage_code_are_named_for_hr(self):
		employee = self.official.employee
		frappe.db.set_value("Employee", employee, "employment_type", None)
		self._month()
		self._go(rules.DRAFTED)
		report = json.loads(frappe.db.get_value(run.DOCTYPE, MONTH, "report"))
		self.assertEqual(report["problems"].get("no_employment_stage"), [employee])
		self.assertEqual(self._slip(self.official).custom_vn_insured, 0)

	def test_a_raise_without_day_rows_gets_no_slip(self):
		self._raise_on(self.official, date(2027, 1, 20))
		self._month()
		with patch.object(run, "_day_finals", lambda names: {name: {} for name in names}):
			self._go(rules.DRAFTED)
		report = json.loads(frappe.db.get_value(run.DOCTYPE, MONTH, "report"))
		self.assertEqual(report["problems"], {"mid_month_without_day_rows": [self.official.employee]})
		self.assertEqual(report["slips"], {"draft": 1, "submitted": 0})

	def test_overtime_is_paid_on_the_row_of_each_overtime_day(self):
		rows = self._raise_on(self.official, date(2027, 1, 20))
		stub, _days = self._credit_of_working_days()
		self.entries[self.official.employee] = [
			(date(2027, 1, 5), 120, 0, "NT"),
			(date(2027, 1, 25), 120, 0, "NT"),
		]
		self._month()
		with stub:
			self._go(rules.INPUTS)
		month_days = calendar.standard_days(MONTH)
		expected = overtime.half_up(
			sum(
				overtime.entry_pay(120, 0, "NT", overtime.hourly_wage(base, month_days))
				for base in (rows.old.base, rows.new["base"])
			)
		)
		self.assertEqual(self._rows(self.official)[TC], expected)

	def test_a_sunday_business_trip_is_paid_in_money_as_the_sunday_trip_line(self):
		trips = [{"employee": self.official.employee, "day": date(2027, 1, 10), "cong": 1}]
		self._month()
		with patch.object(run.requests_api, "month_sunday_trips", lambda month: trips):
			self._go(rules.INPUTS)
		month_days = calendar.standard_days(MONTH)
		expected = overtime.sunday_trip_pay(
			[(date(2027, 1, 10), 1)], lambda day: self.official.base, month_days
		)
		self.assertEqual(self._rows(self.official)[SUNDAY_TRIP], expected)

	def test_requests_dated_outside_the_employment_dates_are_listed_and_not_paid(self):
		self._design_item("VET HRM Run Test Item C", fake.amount(self.rng))
		employee = self.official.employee
		asked = [("NT", [("VET HRM Run Test Item C", 2)])]
		month_days = calendar.standard_days(MONTH)
		first, last = date(2027, 1, 7), date(2027, 1, 17)  # a Sunday, for the trip on the last day
		self.entries[employee] = [
			(day, 60, 0, "NT") for day in (add_days(first, -1), first, last, add_days(last, 1))
		]
		trips = [{"employee": employee, "day": day, "cong": 1} for day in (last, add_days(last, 7))]
		self.design = [
			{"employee": employee, "day": day, "day_type": "NT", "items": asked[0][1]}
			for day in (last, add_days(last, 1))
		]
		frappe.db.set_value("Employee", employee, {"date_of_joining": first, "relieving_date": last})
		frappe.clear_document_cache("Employee", employee)
		self._month()
		with patch.object(run.requests_api, "month_sunday_trips", lambda month: trips):
			self._go(rules.INPUTS)
		rows = self._rows(self.official)
		hourly = overtime.hourly_wage(self.official.base, month_days)
		self.assertEqual(rows[TC], overtime.half_up(2 * overtime.entry_pay(60, 0, "NT", hourly)))
		self.assertEqual(
			rows[SUNDAY_TRIP],
			overtime.sunday_trip_pay([(last, 1)], lambda day: self.official.base, month_days),
		)
		prices = {row.item: row.unit_price for row in frappe.get_all(PRICE, fields=["item", "unit_price"])}
		self.assertEqual(rows[DESIGN], design_overtime.month_pay(asked, prices))
		report = json.loads(frappe.db.get_value(run.DOCTYPE, MONTH, "report"))
		self.assertEqual(report["problems"]["request_outside_employment"], [employee])

	def test_a_sunday_trip_of_someone_without_a_slip_is_a_problem(self):
		trips = [{"employee": "HR-EMP-00000", "day": date(2027, 1, 10), "cong": 1}]
		self._month()
		with patch.object(run.requests_api, "month_sunday_trips", lambda month: trips):
			self._go(rules.INPUTS)
		report = json.loads(frappe.db.get_value(run.DOCTYPE, MONTH, "report"))
		self.assertEqual(report["problems"], {"sunday_trip_without_slip": ["HR-EMP-00000"]})

	def test_overtime_of_someone_without_a_slip_is_a_problem(self):
		self.entries["HR-EMP-00000"] = [(date(2027, 1, 5), 60, 0, "NT")]
		self._month()
		self._go(rules.DRAFTED)
		self.assertEqual(self._problems(), {"overtime_without_slip": ["HR-EMP-00000"]})

	def test_the_yearly_overtime_limit_counts_only_the_minutes_of_the_employment_dates(self):
		employee = self.official.employee
		month = "2027-02"
		# January holds a whole year's limit dated before the joining day, and all of it but one hour dated after.
		entries = {
			MONTH: [
				(date(2027, 1, 8), overtime.YEAR_LIMIT_MINUTES, 0, "NT"),
				(date(2027, 1, 20), overtime.YEAR_LIMIT_MINUTES - 60, 0, "NT"),
			],
			month: [(date(2027, 2, 1), 120, 0, "NT")],
		}
		frappe.db.set_value("Employee", employee, "date_of_joining", date(2027, 1, 18))
		frappe.clear_document_cache("Employee", employee)
		self._month(month)
		with patch.object(
			run.requests_api,
			"month_overtime",
			lambda who, asked: entries.get(asked, []) if who == employee else [],
		):
			run.lock_workdays(month)
			report = run.prepare_inputs(month)
		within, over = overtime.overtime_pay(
			entries[month],
			self.official.base,
			calendar.standard_days(month),
			overtime.YEAR_LIMIT_MINUTES - 60,
		)
		rows = self._rows(self.official, month)
		self.assertEqual((rows.get(TC), rows.get(TCVG)), (within, over))
		# An earlier month's date does not list the person on this month.
		self.assertEqual(report["problems"], {})

	def test_the_yearly_overtime_limit_counts_the_paid_months_before_a_rehire(self):
		employee = self.official.employee
		month = "2027-02"
		entries = {
			MONTH: [(date(2027, 1, 20), overtime.YEAR_LIMIT_MINUTES - 60, 0, "NT")],
			month: [(date(2027, 2, 2), 120, 0, "NT")],
		}
		with patch.object(
			run.requests_api,
			"month_overtime",
			lambda who, asked: entries.get(asked, []) if who == employee else [],
		):
			self._month()
			self._go(rules.CONFIRMED)
			run.submit_slips(MONTH)
			frappe.db.set_value("Employee", employee, "date_of_joining", date(2027, 2, 1))
			frappe.clear_document_cache("Employee", employee)
			self._month(month)
			run.lock_workdays(month)
			run.prepare_inputs(month)
		expected = overtime.overtime_pay(
			entries[month],
			self.official.base,
			calendar.standard_days(month),
			overtime.YEAR_LIMIT_MINUTES - 60,
		)
		rows = self._rows(self.official, month)
		self.assertEqual((rows.get(TC), rows.get(TCVG)), expected)

	def test_hr_forces_the_insurance_on_or_off_for_a_month_with_a_reason(self):
		self._month()
		doc = frappe.get_doc(run.DOCTYPE, MONTH)
		doc.append("insurance_overrides", {"employee": self.official.employee, "mode": rules.INSURANCE_ON})
		with self.assertRaises(frappe.ValidationError):  # no reason
			doc.save()
		doc = frappe.get_doc(run.DOCTYPE, MONTH)
		doc.append(
			"insurance_overrides",
			{"employee": self.official.employee, "mode": rules.INSURANCE_OFF, "reason": "Made-up reason."},
		)
		# A part-time employee carries no insurance by the rules: HR forces it on.
		doc.append(
			"insurance_overrides",
			{"employee": self.part_time.employee, "mode": rules.INSURANCE_ON, "reason": "Made-up reason."},
		)
		doc.save()
		row = frappe.get_doc(run.DOCTYPE, MONTH).insurance_overrides[0]
		self.assertEqual((row.set_by, bool(row.set_on)), (frappe.session.user, True))
		self._go(rules.DRAFTED)
		self.assertEqual(self._slip(self.official).custom_vn_insured, 0)
		self.assertEqual(self._slip(self.part_time).custom_vn_insured, 1)
		# Once the slips are drafted the month is not changed under them.
		doc = frappe.get_doc(run.DOCTYPE, MONTH)
		doc.insurance_overrides[0].mode = rules.INSURANCE_ON
		with self.assertRaises(frappe.ValidationError):
			doc.save()

	def test_one_override_a_month_for_an_employee(self):
		self._month()
		doc = frappe.get_doc(run.DOCTYPE, MONTH)
		for mode in (rules.INSURANCE_ON, rules.INSURANCE_OFF):
			doc.append(
				"insurance_overrides",
				{"employee": self.official.employee, "mode": mode, "reason": "Made up."},
			)
		with self.assertRaises(frappe.ValidationError):
			doc.save()

	def _design_item(self, name: str, price: int | None) -> None:
		if frappe.db.exists(RATE, name):
			frappe.db.set_value(RATE, name, "disabled", 0)
		else:
			frappe.get_doc({"doctype": RATE, "item": name}).insert(ignore_permissions=True)
		if frappe.db.exists(PRICE, name):
			frappe.db.set_value(PRICE, name, "unit_price", price or 0)
		else:
			frappe.get_doc({"doctype": PRICE, "item": name, "unit_price": price or 0}).insert(
				ignore_permissions=True
			)

	def test_approved_designer_overtime_is_paid_as_the_taxable_bonus_line(self):
		self._design_item("VET HRM Run Test Item A", fake.amount(self.rng))
		prices = {row.item: row.unit_price for row in frappe.get_all(PRICE, fields=["item", "unit_price"])}
		asked = [("NT", [("VET HRM Run Test Item A", 3)]), ("CN", [("VET HRM Run Test Item A", 1)])]
		self.design = [
			{
				"employee": self.official.employee,
				"day": date(2027, 1, 5 + n),
				"day_type": kind,
				"items": items,
			}
			for n, (kind, items) in enumerate(asked)
		]
		self._month()
		self._go(rules.INPUTS)
		self.assertEqual(self._rows(self.official)[DESIGN], design_overtime.month_pay(asked, prices))

	def test_designer_overtime_without_a_unit_price_is_a_problem_not_a_zero(self):
		self._design_item("VET HRM Run Test Item B", None)
		self.design = [
			{
				"employee": self.official.employee,
				"day": date(2027, 1, 5),
				"day_type": "NT",
				"items": [("VET HRM Run Test Item B", 1)],
			}
		]
		self._month()
		self._go(rules.INPUTS)
		report = json.loads(frappe.db.get_value(run.DOCTYPE, MONTH, "report"))
		self.assertEqual(report["problems"], {"design_overtime_without_price": [self.official.employee]})
		self.assertNotIn(DESIGN, self._rows(self.official))

	def test_the_ledger_totals_are_those_of_the_submitted_slips_of_a_confirmed_month(self):
		def refused(text: str) -> str:
			with self.assertRaisesRegex(VetHrmError, text) as refusal:
				ledger_totals.monthly_totals(MONTH)
			return str(refusal.exception)

		self._plan()
		self._month()
		self._go(rules.DRAFTED)
		refused("still has draft salary slips")
		run.publish(MONTH)
		run.confirm(MONTH)
		run.submit_slips(MONTH)
		slips = [self._slip(person) for person in (self.official, self.part_time)]
		# The department of the slip counts, not the one the employee has now.
		frappe.db.set_value("Salary Slip", slips[0].name, "department", "Ledger - TEST")

		result = ledger_totals.monthly_totals(MONTH)
		totals, departments = defaultdict(int), set()
		for row in result["rows"]:
			totals[row["line_group"]] += row["amount"]
			departments.add(row["department"])
			if row["line_group"] in R.SPLIT:
				self.assertEqual(sum(row["components"].values()), row["amount"])
		self.assertEqual(departments, {"Ledger - TEST", slips[1].department or ""})
		self.assertEqual(result["missing"], [])
		self.assertEqual(totals[R.NET], sum(slip.net_pay for slip in slips))
		self.assertEqual(totals[R.GROSS] + totals[R.BONUS], sum(slip.gross_pay for slip in slips))
		self.assertEqual(
			sum(totals[group] for group in (R.EMPLOYEE_INSURANCE, R.PIT, R.ADVANCE, R.OTHER_DEDUCTION)),
			sum(slip.total_deduction for slip in slips),
		)
		self.assertEqual(totals[R.ADVANCE], self.advances[0].amount)
		self.assertEqual(
			totals[R.EMPLOYER_INSURANCE] + totals[R.UNION],
			sum(
				row.amount
				for slip in slips
				for row in slip.deductions
				if row.abbr in vn_payroll.EMPLOYER_MEMO
			),
		)

		frappe.db.set_value(run.DOCTYPE, MONTH, "status", rules.PUBLISHED)
		refused("is not confirmed, paid or closed")
		frappe.db.set_value(run.DOCTYPE, MONTH, "status", rules.PAID)
		self.assertEqual(ledger_totals.monthly_totals(MONTH), result)
		frappe.db.set_value(run.DOCTYPE, MONTH, "status", rules.CLOSED)
		self.assertEqual(ledger_totals.monthly_totals(MONTH), result)

		first = slips[0]
		line = next(row for row in first.earnings if row.amount)
		for doctype, name, field, value, text in (
			("Salary Slip", first.name, "docstatus", 2, "has a cancelled salary slip without a replacement"),
			("Salary Slip", first.name, "currency", "USD", "in another currency than VND"),
			("Salary Slip", first.name, "net_pay", first.net_pay + 1, "does not add up to its net pay"),
			("Salary Slip", first.name, "net_pay", first.net_pay + 0.5, "not in whole dong"),
			("Salary Detail", line.name, "abbr", "NOGROUP", "belongs to no ledger group"),
		):
			with self.subTest(field=field, value=value):
				before = frappe.db.get_value(doctype, name, field)
				frappe.db.set_value(doctype, name, field, value)
				message = refused(text)
				self.assertNotIn(first.name, message)
				self.assertNotIn(self.official.employee, message)
				frappe.db.set_value(doctype, name, field, before)
		self.assertEqual(ledger_totals.monthly_totals(MONTH), result)
		frappe.db.set_value("Salary Slip", slips[0].name, "custom_vn_payroll_month", None)
		frappe.clear_messages()
		message = refused("its payroll steps did not make") + frappe.as_json(frappe.get_message_log())
		self.assertNotIn(slips[0].name, message)
		self.assertNotIn(self.official.employee, message)

	def test_the_ledger_totals_of_a_month_without_slips_are_refused(self):
		with self.assertRaisesRegex(VetHrmError, "has no submitted salary slip"):
			ledger_totals.monthly_totals(MONTH)

	def test_a_submitted_slip_cannot_go_back(self):
		self._month()
		self._go(rules.CONFIRMED)
		run.submit_slips(MONTH)
		with self.assertRaises(VetHrmError):
			run.back_to_inputs(MONTH, "Too late.")
		self.assertEqual(self._status(), rules.CONFIRMED)

	def test_more_than_30_slips_are_submitted_in_the_request(self):
		for number in range(3, 34):
			self._person(number, OFFICIAL, "progressive")
		self._month()
		self._go(rules.CONFIRMED)
		ledger = self._ledger()
		self.assertEqual(run.submit_slips(MONTH), {"draft": 0, "submitted": 33})
		self.assertEqual(self._ledger(), ledger)

	def test_one_refused_slip_leaves_every_slip_a_draft(self):
		self._month()
		self._go(rules.CONFIRMED)
		# The second slip submitted is refused: a dependant count its employee does not have.
		last = max(self.official.employee, self.part_time.employee)
		frappe.db.set_value("Salary Slip", self._filters(employee=last), "custom_vn_dependants", 9)
		self.assertIn(last, self._refused(run.submit_slips, MONTH))
		self.assertEqual(self._counts(), {"draft": 2, "submitted": 0})

	def test_a_slip_whose_amounts_changed_since_the_draft_stops_every_submit(self):
		self._month()
		self._go(rules.CONFIRMED)
		last = max((self.official, self.part_time), key=lambda person: person.employee)
		net_pay = self._slip(last).net_pay
		frappe.get_doc(
			{
				"doctype": "Additional Salary",
				"employee": last.employee,
				"salary_component": TC,
				"company": COMPANY,
				"currency": "VND",
				"payroll_date": END,
				"amount": fake.amount(self.rng),
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		with self.assertRaises(VetHrmError) as caught:
			run.submit_slips(MONTH)
		self.assertEqual(frappe.get_message_log()[-1]["message"], str(caught.exception))
		self.assertIn(last.employee, str(caught.exception))
		self.assertIn("draft the slips again", str(caught.exception))
		self.assertEqual(self._counts(), {"draft": 2, "submitted": 0})
		self.assertEqual(self._slip(last).net_pay, net_pay)

	def test_an_input_cancelled_since_the_draft_stops_every_submit(self):
		self._month()
		self._go(rules.INPUTS)
		extra = frappe.get_doc(
			{
				"doctype": "Additional Salary",
				"employee": self.part_time.employee,
				"salary_component": TC,
				"company": COMPANY,
				"currency": "VND",
				"payroll_date": END,
				"amount": fake.amount(self.rng),
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		for step in (run.draft_slips, run.publish, run.confirm):
			step(MONTH)
		slip = self._slip(self.part_time)
		self.assertIn(extra.name, [row.additional_salary for row in [*slip.earnings, *slip.deductions]])
		extra.cancel()
		with self.assertRaises(VetHrmError) as caught:
			run.submit_slips(MONTH)
		self.assertEqual(frappe.get_message_log()[-1]["message"], str(caught.exception))
		self.assertIn(self.part_time.employee, str(caught.exception))
		self.assertIn("draft the slips again", str(caught.exception))
		self.assertEqual(self._counts(), {"draft": 2, "submitted": 0})

	def test_a_negative_net_pay_stops_every_submit(self):
		self._month()
		self._go(rules.CONFIRMED)
		frappe.db.set_value("Salary Slip", self._filters(employee=self.part_time.employee), "net_pay", -1)
		with self.assertRaises(VetHrmError) as caught:
			run.submit_slips(MONTH)
		self.assertEqual(frappe.get_message_log()[-1]["message"], str(caught.exception))
		self.assertIn(self.part_time.employee, str(caught.exception))
		self.assertEqual(self._counts(), {"draft": 2, "submitted": 0})

	def test_a_structure_that_is_not_in_vnd_gets_no_slip(self):
		self._month()
		self._go(rules.INPUTS)
		name = self.structures["flat10"]
		frappe.db.set_value("Salary Structure", name, "currency", "USD")
		with self.assertRaises(VetHrmError) as caught:
			run._draft(frappe.get_doc(run.DOCTYPE, MONTH))
		self.assertEqual(frappe.get_message_log()[-1]["message"], str(caught.exception))
		self.assertIn(name, str(caught.exception))
		self.assertFalse(frappe.db.count("Salary Slip", self._filters()))

	def test_a_slip_of_a_payroll_entry_is_never_submitted(self):
		"""Not even in VND with a real rate: hrms would post the accrual entry, and accounting posts its own total."""
		payable = frappe.db.get_value(
			"Account", {"account_name": "Payroll Payable", "company": COMPANY, "is_group": 0}
		)
		frappe.db.set_value("Account", payable, "account_type", "Payable")
		self._month()
		self._go(rules.CONFIRMED)
		entry = frappe.get_doc(
			{
				"doctype": "Payroll Entry",
				"company": COMPANY,
				"posting_date": END,
				"payroll_frequency": "Monthly",
				"start_date": START,
				"end_date": END,
				"payroll_payable_account": payable,
				"cost_center": frappe.db.get_value("Company", COMPANY, "cost_center"),
				"currency": "VND",
				"exchange_rate": 0.00004,
			}
		).insert(ignore_permissions=True)
		entry.submit()
		ledger = self._ledger()
		for name in frappe.get_all("Salary Slip", self._filters(), pluck="name"):
			frappe.db.set_value("Salary Slip", name, "payroll_entry", entry.name)
		slip = self._slip(self.official)
		with self.assertRaises(VetHrmError) as caught:
			run.submit_slips(MONTH)
		self.assertEqual(frappe.get_message_log()[-1]["message"], str(caught.exception))
		self.assertIn(PayrollCurrencyError.__name__, str(caught.exception))
		with self.assertRaises(PayrollCurrencyError):
			slip.run_method("before_submit")
		# the Desk button with more than 30 slips: hrms runs this job on an entry it has marked Queued
		entry.db_set("status", "Queued")
		submit_salary_slips_for_employees(entry, entry.get_sal_slip_list(ss_status=0), publish_progress=False)
		self.assertEqual(frappe.db.get_value("Payroll Entry", entry.name, "status"), "Failed")
		self.assertEqual(self._counts(), {"draft": 2, "submitted": 0})
		self.assertEqual(self._ledger(), ledger)
		guard = guards.refuse_dong_posted_as_company_currency
		guard(frappe._dict(payroll_entry=None, company=COMPANY))  # a slip of the run
		with patch.dict(frappe.conf, {"vet_hrm_payroll_companies": []}):
			with self.assertRaises(PayrollCurrencyError):
				guard(slip)  # a VET structure is refused even when the company list is lost
			slip.salary_structure = "Another structure"
			guard(slip)  # a company outside payroll scope is hrms's own

	def test_a_slip_the_run_did_not_make_stops_the_draft_step(self):
		self._month()
		self._go(rules.DRAFTED)
		name = self._slip(self.official).name
		frappe.db.set_value("Salary Slip", name, "custom_vn_payroll_month", None)
		with self.assertRaises(VetHrmError) as caught:
			run._draft(frappe.get_doc(run.DOCTYPE, MONTH))
		self.assertEqual(frappe.get_message_log()[-1]["message"], str(caught.exception))
		self.assertIn(name, str(caught.exception))

	def test_a_duplicate_of_a_cancelled_slip_stops_the_payment_and_an_amended_one_does_not(self):
		self._month()
		self._go(rules.CONFIRMED)
		run.submit_slips(MONTH)
		slip = self._slip(self.official)
		slip.cancel()
		copy = frappe.copy_doc(slip, ignore_no_copy=False)  # as Desk's Duplicate
		copy.docstatus = 0  # Desk does this; copy_doc keeps it inside a test
		copy.insert(ignore_permissions=True)
		self.assertFalse(copy.custom_vn_payroll_month)
		for step in (run.submit_slips, run.mark_paid, misa_export.slips_of):
			with self.subTest(step=step.__name__), self.assertRaises(VetHrmError) as caught:
				step(MONTH)
			self.assertIn(copy.name, str(caught.exception))
			self.assertIn(copy.name, frappe.get_message_log()[-1]["message"])  # what the screen shows
		with self.assertRaises(VetHrmError):
			run.bank_rows(frappe.get_doc(run.DOCTYPE, MONTH))
		copy.delete(ignore_permissions=True)

		amended = frappe.copy_doc(slip)
		amended.docstatus = 0
		amended.amended_from = slip.name
		amended.custom_vn_payroll_month = MONTH  # Desk's Amend keeps the fields a copy drops
		amended.insert(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			misa_export.slips_of(MONTH)  # still a draft: the sheet would be short of a person
		self.assertEqual(run.submit_slips(MONTH), {"draft": 0, "submitted": 2})
		self.assertEqual(run.mark_paid(MONTH), {"draft": 0, "submitted": 2})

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
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc(
				{"doctype": run.DOCTYPE, "month": MONTH, "company": COMPANY, "payment_record": "{}"}
			).insert()
		doc = self._month()
		doc.status, doc.report = rules.CLOSED, "{}"
		doc.flags.payroll_run = True  # anything but the run's own token
		with self.assertRaises(frappe.ValidationError):
			doc.save()
		self.assertEqual(self._status(), rules.DRAFT)

	def _bank_records(self, *more) -> dict[str, dict]:
		"""A fake bank record per employee; returns employee -> bank, account, holder as the sheet must show them."""
		expected = {}
		for person in (self.official, self.part_time, *more):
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

	def _download(self, user: str, *left_out: str):
		frappe.set_user(user)
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.local.response.clear()
		frappe.local.response_headers.clear()
		replaces = (self._file() or {}).get("id", "")
		run.download_bank_file(MONTH, left_out=json.dumps(left_out), replaces=replaces)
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
		reader = make_user("payroll-run-file@example.test", ensure_role(PAYER))
		rows = self._download(reader)
		self.assertEqual(frappe.db.count("Access Log", {"reference_document": MONTH}), logs + 1)
		self.assertEqual(rows[0], bank_file.COLUMNS)
		net = {
			slip.employee: slip.net_pay
			for slip in frappe.get_all("Salary Slip", self._filters(), ["employee", "net_pay"])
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

	def test_an_employee_without_a_bank_record_blocks_the_file_unless_named(self):
		self._month()
		self._go(rules.CONFIRMED)
		run.submit_slips(MONTH)
		with self.assertRaises(VetHrmError) as caught:
			run.download_bank_file(MONTH)
		self.assertEqual(frappe.get_message_log()[-1]["message"], str(caught.exception))
		self.assertIn(self.official.employee, str(caught.exception))
		# What the screen shows.
		self.assertEqual(frappe.get_message_log()[-1]["message"], str(caught.exception))
		with self.assertRaises(VetHrmError) as nothing:
			self._download("Administrator", self.official.employee, self.part_time.employee)
		self.assertIn("nothing to transfer", str(nothing.exception))

	def test_the_file_leaves_out_exactly_the_people_the_check_named(self):
		self._month()
		self._go(rules.CONFIRMED)
		official, part_time = self.official.employee, self.part_time.employee
		account = self._bank_records()[official]["account"]
		run.submit_slips(MONTH)
		frappe.db.set_value("VET Employee Bank", official, "bank_account_no", "")
		self.assertEqual(self._check()[1]["no_bank"], [official])
		# Before the download the named one gets an account and somebody else loses theirs.
		frappe.db.set_value("VET Employee Bank", official, "bank_account_no", account)
		frappe.db.set_value("VET Employee Bank", part_time, "bank_account_no", "")
		with self.assertRaises(VetHrmError) as caught:
			self._download("Administrator", official)
		self.assertRegex(str(caught.exception), rf"{part_time} have no row .*{official} are on the list")
		exports = {"reference_document": MONTH, "method": ["like", "Export bank file, with people left out%"]}
		self.assertEqual(frappe.db.count("Access Log", exports), 0)

		got, found = self._check()
		rows = self._download("Administrator", *found["no_bank"])[1:]
		self.assertEqual([row[0] for row in rows], [official])
		self.assertEqual((got["people"], got["total"]), (len(rows), sum(row[4] for row in rows)))
		self.assertEqual(got["with_slip"], 2)
		self.assertEqual(frappe.db.count("Access Log", exports), 1)

	def _withhold(self, person) -> None:
		"""HR withholds the pay of the person from the 10th: the cycle fits no calendar month, so hrms itself would hold
		nothing."""
		start = add_days(calendar.month_bounds(MONTH)[0], 9)
		end = add_days(add_months(start, 1), -1)
		frappe.get_doc(
			{
				"doctype": "Salary Withholding",
				"employee": person.employee,
				"company": COMPANY,
				"posting_date": end,
				"from_date": start,
				"to_date": end,
				"number_of_withholding_cycles": 1,
				"cycles": [{"from_date": start, "to_date": end}],
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)

	def test_a_withheld_pay_is_listed_and_never_in_the_bank_file(self):
		self._month()
		self._go(rules.CONFIRMED)
		self._bank_records()
		run.submit_slips(MONTH)
		self._withhold(self.part_time)
		with self.assertRaises(VetHrmError) as unnamed:
			self._download("Administrator")
		self.assertIn(f"{self.part_time.employee} have no row", str(unnamed.exception))
		transfer = self._download("Administrator", self.part_time.employee)
		self.assertEqual([row[0] for row in transfer[1:]], [self.official.employee])
		sheets = load_workbook(io.BytesIO(frappe.local.response["filecontent"]))
		self.assertEqual(
			list(sheets[bank_file.WITHHELD_SHEET].iter_rows(min_row=2, values_only=True)),
			[(self.part_time.employee,)],
		)
		rows, problems = run.bank_rows(frappe.get_doc(run.DOCTYPE, MONTH))
		self.assertEqual([row[bank_file.COLUMNS[0]] for row in rows], [self.official.employee])
		self.assertEqual(problems, {"withheld": [self.part_time.employee]})
		self._mark_paid()
		self.assertEqual(self._unpaid(), {self.part_time.employee: "withheld"})

	def test_a_pay_released_after_the_list_was_read_is_not_paid_unseen(self):
		self._month()
		self._go(rules.CONFIRMED)
		self._bank_records()
		run.submit_slips(MONTH)
		self._withhold(self.part_time)
		self.assertEqual(self._check()[1]["withheld"], [self.part_time.employee])
		frappe.db.set_value("Salary Withholding Cycle", {"docstatus": 1}, "is_salary_released", 1)
		with self.assertRaises(VetHrmError) as released:
			self._download("Administrator", self.part_time.employee)
		self.assertIn(f"{self.part_time.employee} are on the list", str(released.exception))
		self.assertEqual(len(self._download("Administrator")), 3)

	def _hold(self, person, first: date | None = None, cycles: int = 1) -> str:
		"""HR withholds the pay of the person for `cycles` monthly cycles from `first` (the month itself by default)."""
		first = first or calendar.month_bounds(MONTH)[0]
		end = add_days(add_months(first, cycles), -1)
		held = frappe.get_doc(
			{
				"doctype": "Salary Withholding",
				"employee": person.employee,
				"company": COMPANY,
				"posting_date": end,
				"from_date": first,
				"to_date": end,
				"number_of_withholding_cycles": cycles,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		return held.name

	def _submitted_month(self) -> dict[str, dict]:
		"""A confirmed month with its slips submitted; returns the bank records."""
		self._month()
		self._go(rules.CONFIRMED)
		records = self._bank_records()
		run.submit_slips(MONTH)
		return records

	def _record_text(self) -> str:
		return frappe.db.get_value(run.DOCTYPE, MONTH, "payment_record") or ""

	def _payments(self) -> dict:
		return json.loads(self._record_text() or "{}")

	def _file(self) -> dict | None:
		return self._payments().get("file")

	def _paid_to(self) -> list[tuple]:
		"""(employees, the day, who recorded it) of each transfer the month keeps."""
		return [(t["employees"], t["paid_on"], t["by"]) for t in self._payments()["transfers"]]

	def _unpaid(self) -> dict[str, str]:
		"""Who the screen lists as still to be paid, with the reason."""
		return {row["id"]: row["reason"] for row in payrun.month_steps(MONTH)["unpaid"]}

	def _maybe_paid(self) -> list[str]:
		"""Who the screen marks as recorded by a statement that was cancelled since."""
		return [row["id"] for row in payrun.month_steps(MONTH)["unpaid"] if row["statement_cancelled"]]

	def _mark_paid(self, sent: int | None = 1) -> dict:
		opened = self._file()
		# The bench's own day may be before the month: the transfer is recorded as of this day.
		with patch.object(run, "nowdate", lambda: PAID_ON):
			return run.mark_paid(MONTH, opened["id"] if opened else "", sent if opened else None)

	def _paid(self, *held) -> dict[str, str]:
		"""A paid month whose file was sent without the pay HR withholds of the `held` people; returns employee ->
		their Salary Withholding."""
		self._submitted_month()
		holds = {person.employee: self._hold(person) for person in held}
		if len(held) < 2:
			self._download("Administrator", *holds)
		self._mark_paid()
		return holds

	def _cancel(self, withholding: str) -> None:
		frappe.get_doc("Salary Withholding", withholding).cancel()

	def _file_for(self, *people, replaces: str | None = None, not_paid: tuple = ()) -> list[str]:
		"""The file of a paid or closed month for the chosen people; returns who it pays. An open file is replaced, as
		not sent to the bank, unless `replaces` is given."""
		if replaces is None:
			replaces = (self._file() or {}).get("id", "")
		frappe.local.response.clear()
		run.download_bank_file(
			MONTH,
			employees=json.dumps([person.employee for person in people]),
			replaces=replaces,
			not_paid=json.dumps(not_paid),
		)
		sheet = load_workbook(io.BytesIO(frappe.local.response["filecontent"])).active
		return [row[0] for row in list(sheet.iter_rows(values_only=True))[1:]]

	def _record(self, *people, paid_on: str = PAID_ON, not_paid: tuple = ()) -> dict:
		with patch.object(run, "nowdate", lambda: PAID_ON):
			return run.record_transfer(
				MONTH, json.dumps([person.employee for person in people]), paid_on, json.dumps(not_paid)
			)

	def _by_statement(self, *people, paid_on: str = PAID_ON, statements: list | None = None) -> dict:
		"""As the page does it: with the submitted statements of these people, unless others are given."""
		if statements is None:
			held = run._on_statements(frappe.get_doc(run.DOCTYPE, MONTH))
			rows = [row for person in people for row in held.get(person.employee, [])]
			statements = sorted({row["name"] for row in rows if row["docstatus"]})
		with patch.object(run, "nowdate", lambda: PAID_ON):
			return run.record_statement_payment(
				MONTH, json.dumps([person.employee for person in people]), paid_on, json.dumps(statements)
			)

	def _refused(self, call, *args, **kwargs) -> str:
		"""The call is refused, and the text reaches the page: it shows what is in the message log and nothing else."""
		frappe.clear_messages()
		with self.assertRaises(VetHrmError) as caught:
			call(*args, **kwargs)
		self.assertEqual(frappe.get_message_log()[-1]["message"], str(caught.exception))
		return str(caught.exception)

	def _assert_listed_and_payable_once(self, person, reason: str = "") -> None:
		self.assertEqual(self._unpaid(), {person.employee: reason})
		self.assertEqual(self._file_for(person), [person.employee])
		self.assertEqual(self._record(person), {"recorded": 1})
		self.assertEqual(self._unpaid(), {})
		for again in (self._file_for, self._record):
			self.assertIn(f"{person.employee} have no pay", self._refused(again, person))

	def test_a_sent_file_records_who_was_paid_and_nobody_stays_listed(self):
		self._submitted_month()
		everybody = sorted((self.official.employee, self.part_time.employee))
		self.assertEqual(self._unpaid(), {one: "" for one in everybody})
		payer = make_user("payroll-sent-payer@example.test", ensure_role(PAYER))
		self._download(payer)  # the payer's file, marked by Administrator
		self.assertEqual(frappe.local.response["filename"], f"bank-transfer-{MONTH}.xlsx")
		opened = self._file()
		self.assertEqual((opened["employees"], opened["by"]), (everybody, payer))
		steps = payrun.month_steps(MONTH)
		self.assertEqual((steps["file"]["id"], steps["file"]["changed"]), (opened["id"], []))
		self._mark_paid()
		self.assertEqual(self._paid_to(), [(everybody, PAID_ON, "Administrator")])
		self.assertIsNone(self._file())
		self.assertEqual((self._unpaid(), payrun.month_steps(MONTH)["file"]), ({}, None))

	def test_an_open_file_is_replaced_only_by_who_says_it_was_not_sent(self):
		self._submitted_month()
		self._download("Administrator")
		first = self._file()["id"]
		for replaces in ("", "0000000000"):
			told = self._refused(run.download_bank_file, MONTH, replaces=replaces)
			self.assertIn("is not decided yet", told)
		self.assertEqual(self._file()["id"], first)
		run.download_bank_file(MONTH, replaces=first)
		second = self._file()["id"]
		self.assertNotEqual(second, first)
		# A page read before the replacement, or before any file, cannot mark the month.
		for stale in ("", first):
			told = self._refused(run.mark_paid, MONTH, stale, 1)
			self.assertIn("changed since this page was read", told)
		self.assertIn("was sent to the bank", self._refused(run.mark_paid, MONTH, second))
		self.assertEqual(self._status(), rules.CONFIRMED)
		self.assertNotIn("transfers", self._payments())

	def test_a_file_that_was_not_sent_records_nobody(self):
		self._submitted_month()
		self._download("Administrator")
		self._mark_paid(sent=0)
		self.assertEqual((self._paid_to(), self._file()), ([], None))
		self.assertEqual(sorted(self._unpaid()), sorted((self.official.employee, self.part_time.employee)))

	def test_a_month_marked_without_a_file_lists_everyone_until_hr_records_them(self):
		self._submitted_month()
		self._mark_paid()
		self.assertEqual(self._paid_to(), [])
		both = sorted((self.official.employee, self.part_time.employee))
		self.assertEqual(sorted(self._file_for(self.official, self.part_time)), both)
		self.assertEqual(frappe.local.response["filename"], f"bank-transfer-{MONTH}-remaining.xlsx")
		self._record(self.official)
		# The rest of the file is still not decided.
		self.assertEqual(self._file()["employees"], [self.part_time.employee])
		self.assertIn("not decided yet", self._refused(self._file_for, self.part_time, replaces=""))
		self._assert_listed_and_payable_once(self.part_time)

	def test_a_hold_made_after_the_file_is_listed_when_that_file_is_not_sent(self):
		self._submitted_month()
		self._download("Administrator")
		self._hold(self.part_time)
		self._download("Administrator", self.part_time.employee)
		self._mark_paid()
		self._assert_listed_and_payable_once(self.part_time, "withheld")

	def test_a_hold_made_after_a_sent_file_leaves_the_person_recorded_as_paid(self):
		self._submitted_month()
		self._download("Administrator")
		withholding = self._hold(self.part_time)
		self._mark_paid()
		self.assertEqual(self._unpaid(), {})
		self.assertEqual(frappe.db.get_value("Salary Withholding", withholding, "status"), "Released")

	def test_a_hold_made_and_cancelled_around_an_old_page_leaves_the_person_listed(self):
		self._submitted_month()
		old = payrun.month_steps(MONTH)["file"]  # the page, read with no hold and no file
		withholding = self._hold(self.part_time)
		self._download("Administrator", self.part_time.employee)
		self._cancel(withholding)
		self.assertIsNone(old)
		self.assertIn("changed since this page", self._refused(run.mark_paid, MONTH, ""))
		self._mark_paid()
		self._assert_listed_and_payable_once(self.part_time)

	def test_a_hold_cancelled_and_deleted_leaves_the_person_listed(self):
		self._submitted_month()
		withholding = self._hold(self.part_time)
		self._download("Administrator", self.part_time.employee)
		self._cancel(withholding)
		frappe.delete_doc("Salary Withholding", withholding, ignore_permissions=True)
		self._mark_paid()
		self._assert_listed_and_payable_once(self.part_time)

	def test_a_hold_cancelled_after_the_month_was_paid_leaves_the_person_listed(self):
		held = self.part_time.employee
		self._cancel(self._paid(self.part_time)[held])
		# The hold is gone but the slip may still say "Withheld", which a Full and Final Statement would pay.
		frappe.db.set_value("Salary Slip", self._slip(self.part_time).name, "status", "Withheld")
		self._assert_listed_and_payable_once(self.part_time)
		self.assertEqual(self._slip(self.part_time).status, "Submitted")

	def test_somebody_without_a_bank_record_is_listed_and_gets_a_file_of_their_own(self):
		self._submitted_month()
		record = frappe.get_doc("VET Employee Bank", self.part_time.employee)
		record.delete(ignore_permissions=True)
		self._download("Administrator", self.part_time.employee)
		self._mark_paid()
		self.assertEqual(self._unpaid(), {self.part_time.employee: "no_bank"})
		self.assertIn("would have no row", self._refused(self._file_for, self.part_time))
		frappe.copy_doc(record).insert(ignore_permissions=True)
		self._assert_listed_and_payable_once(self.part_time)

	def test_a_slip_cancelled_when_the_month_is_marked_is_listed_until_its_amendment_is_paid(self):
		self._submitted_month()
		slip = self._slip(self.part_time)
		slip.cancel()
		self._download("Administrator", self.part_time.employee)
		self._mark_paid()
		self.assertEqual(self._unpaid(), {self.part_time.employee: "slip_not_submitted"})
		amended = self._amendment(slip)
		for draft in (False, True):
			if draft:
				amended.insert(ignore_permissions=True)
			with self.subTest(draft=draft):
				# A draft in the month stops every file; the record asks for the person's own submitted slip.
				why = "not submitted yet" if draft else "no submitted salary slip"
				self.assertIn(why, self._refused(self._file_for, self.part_time))
				self.assertIn("no submitted salary slip", self._refused(self._record, self.part_time))
		amended.submit()
		self._assert_listed_and_payable_once(self.part_time)

	def test_the_only_draft_slip_of_a_confirmed_month_is_kept_until_the_month_goes_back(self):
		self._month()
		self._go(rules.CONFIRMED)
		name = self._slip(self.part_time).name
		told = self._refused(frappe.delete_doc, "Salary Slip", name, ignore_permissions=True)
		self.assertIn(name, told)
		self.assertEqual(run.back_to_inputs(MONTH, "A made-up input changed."), {"discarded": 2})
		self.assertEqual(self._counts(), {"draft": 0, "submitted": 0})

	def test_a_slip_amended_after_the_file_is_flagged_and_not_offered_again(self):
		self._submitted_month()
		self._download("Administrator")
		slip = self._slip(self.part_time)
		slip.cancel()
		self._amendment(slip).insert(ignore_permissions=True).submit()
		self.assertEqual(payrun.month_steps(MONTH)["file"]["changed"], [self.part_time.employee])
		self._mark_paid()
		self.assertEqual(self._unpaid(), {})
		self.assertIn("have no pay", self._refused(self._record, self.part_time))

	def test_an_open_file_survives_the_way_back_to_the_inputs(self):
		self._submitted_month()
		self._download("Administrator")
		opened = self._file()
		for person in (self.official, self.part_time):
			self._slip(person).cancel()
		run.back_to_inputs(MONTH, "A made-up input changed.")
		self.assertEqual(self._file(), opened)
		run.draft_slips(MONTH)
		self.assertEqual(self._file(), opened)
		for step in (run.publish, run.confirm, run.submit_slips):
			step(MONTH)
		self.assertEqual(payrun.month_steps(MONTH)["file"]["changed"], opened["employees"])
		self.assertIn("not decided yet", self._refused(run.download_bank_file, MONTH))

	def test_a_month_closed_with_an_open_file_still_records_it(self):
		self._paid(self.part_time)
		self._file_for(self.part_time)
		opened = self._file()
		run.close(MONTH)
		self.assertEqual(self._file(), opened)
		self.assertIn("not decided yet", self._refused(self._file_for, self.part_time, replaces=""))
		self.assertEqual(self._record(self.part_time), {"recorded": 1})
		self.assertEqual((self._unpaid(), self._file()), ({}, None))
		self.assertEqual(self._status(), rules.CLOSED)

	def test_a_pay_of_zero_is_not_listed_and_a_paid_month_without_a_record_offers_nobody(self):
		self._submitted_month()
		frappe.db.set_value("Salary Slip", self._slip(self.part_time).name, "net_pay", 0)
		self.assertEqual(list(self._unpaid()), [self.official.employee])
		# A month marked as paid before transfers were recorded.
		frappe.db.set_value(run.DOCTYPE, MONTH, {"status": rules.PAID, "payment_record": None})
		steps = payrun.month_steps(MONTH)
		self.assertEqual((steps["unpaid"], steps["can_download_bank_file"]), (None, True))
		for refused in (self._file_for, self._record):
			self.assertIn("before ERP recorded who was paid", self._refused(refused, self.official))

	def _delete_slip(self, name: str, **kwargs) -> None:
		frappe.delete_doc("Salary Slip", name, ignore_permissions=True, **kwargs)

	def test_a_cancelled_slip_is_deleted_to_say_there_is_no_pay_of_the_month(self):
		self._submitted_month()
		self._download("Administrator")
		slip = self._slip(self.part_time)
		slip.cancel()
		with self.assertRaisesRegex(VetHrmError, "cancelled salary slip without a replacement"):
			ledger_totals.monthly_totals(MONTH)
		self.assertEqual(payrun.month_steps(MONTH)["file"]["changed"], [self.part_time.employee])
		# The file may be at the bank with them in it.
		self.assertIn("Amend the slip", self._refused(self._delete_slip, slip.name))
		# It was not: the file that takes its place leaves them out.
		self._download("Administrator", self.part_time.employee)
		self._delete_slip(slip.name)
		self.assertTrue(ledger_totals.monthly_totals(MONTH))
		self.assertEqual(list(self._unpaid()), [self.official.employee])

	def test_marking_paid_without_the_file_lets_a_cancelled_slip_be_deleted(self):
		self._submitted_month()
		self._download("Administrator")
		slip = self._slip(self.part_time)
		slip.cancel()
		told = self._refused(self._delete_slip, slip.name)
		self.assertIn("Amend the slip", told)
		self.assertIn("in a confirmed month when you mark it as paid", told)
		self._mark_paid(sent=0)
		self._delete_slip(slip.name)
		self.assertEqual(list(self._unpaid()), [self.official.employee])

	def test_somebody_recorded_as_paid_keeps_their_only_slip(self):
		self._submitted_month()
		self._download("Administrator")
		self._mark_paid()
		slip = self._slip(self.part_time)
		slip.cancel()
		self.assertIn("was paid for this month", self._refused(self._delete_slip, slip.name))
		self._amendment(slip).insert(ignore_permissions=True).submit()
		# Another slip of theirs is in the month now (`force`: the amendment links the cancelled one).
		self._delete_slip(slip.name, force=True)
		self.assertTrue(ledger_totals.monthly_totals(MONTH))

	def test_a_file_of_a_paid_month_keeps_the_slip_until_another_replaces_it(self):
		self._submitted_month()
		self._download("Administrator")
		self._mark_paid(sent=0)
		self._file_for(self.part_time)
		slip = self._slip(self.part_time)
		slip.cancel()
		self.assertIn("Amend the slip", self._refused(self._delete_slip, slip.name))
		self._file_for(self.official)
		self._delete_slip(slip.name)
		self.assertEqual(list(self._unpaid()), [self.official.employee])

	def test_a_file_of_a_paid_month_that_was_not_sent_is_dropped_without_another(self):
		self._paid(self.part_time)
		self._file_for(self.part_time)
		opened, paid = self._file()["id"], self._paid_to()
		slip = self._slip(self.part_time)
		slip.cancel()
		self.assertIn("Amend the slip", self._refused(self._delete_slip, slip.name))
		for stale in ("", "0000000000"):
			self.assertIn("changed since this page", self._refused(run.file_not_sent, MONTH, stale))
		for number, role in enumerate(("HR Manager", "HR User")):
			self._as(f"payroll-not-sent-{number}@example.test", role)
			with self.assertRaises(frappe.PermissionError):
				run.file_not_sent(MONTH, opened)
		frappe.set_user("Administrator")
		self.assertEqual(self._file()["id"], opened)
		run.close(MONTH)
		run.file_not_sent(MONTH, opened)
		self.assertEqual((self._file(), self._paid_to()), (None, paid))
		self.assertEqual(self._unpaid(), {self.part_time.employee: "withheld"})
		said = {"reference_doctype": run.DOCTYPE, "reference_name": MONTH, "content": ["like", "%not sent%"]}
		self.assertEqual(frappe.db.count("Comment", said), 1)
		self._delete_slip(slip.name)
		self.assertEqual(self._unpaid(), {})

	def test_only_a_paid_or_closed_month_drops_a_file_on_its_own(self):
		self._submitted_month()
		self._download("Administrator")
		with self.assertRaises(frappe.ValidationError):
			run.file_not_sent(MONTH, self._file()["id"])
		self.assertTrue(self._file())

	def test_withheld_pay_waits_until_hr_lifts_the_hold_or_the_payer_is_also_hr_manager(self):
		hold = self._paid(self.part_time)[self.part_time.employee]
		self._as("payroll-payer-held@example.test", PAYER)
		for call in (self._file_for, self._record):
			self.assertIn("release the salary hold", self._refused(call, self.part_time))
		self.assertEqual((self._file(), self._paid_to()[1:]), (None, []))
		self._as("payroll-both-held@example.test", "HR Manager", PAYER)
		self.assertEqual(self._file_for(self.part_time), [self.part_time.employee])
		frappe.set_user("Administrator")
		self._cancel(hold)
		self._as("payroll-payer-lifted@example.test", PAYER)
		self.assertEqual(self._file_for(self.part_time), [self.part_time.employee])
		self.assertEqual(self._record(self.part_time), {"recorded": 1})

	def test_pay_held_before_the_slips_waits_until_hr_manager_releases_the_hold(self):
		self._month()
		self._go(rules.INPUTS)
		held = self._hold(self.part_time)
		for step in (run.draft_slips, run.publish, run.confirm):
			step(MONTH)
		self._bank_records()
		run.submit_slips(MONTH)
		self.assertEqual(self._slip(self.part_time).status, "Withheld")
		# Why the step exists: the submitted slip links the hold, so nobody can cancel it.
		frappe.db.savepoint("held")
		with self.assertRaises(frappe.LinkExistsError):
			self._cancel(held)
		frappe.db.rollback(save_point="held")
		self._download("Administrator", self.part_time.employee)
		self._mark_paid()
		ids = json.dumps([self.part_time.employee])
		self._as("payroll-held-payer@example.test", PAYER)
		for call in (self._file_for, self._record, self._by_statement):
			with self.subTest(call=call.__name__):
				self.assertIn("release the salary hold", self._refused(call, self.part_time))
		with self.assertRaises(frappe.PermissionError):
			run.release_hold(MONTH, ids)
		self._as("payroll-held-hr@example.test", "HR Manager")
		paid = self._paid_to()
		self.assertEqual(run.release_hold(MONTH, ids), {"released": 1})
		self.assertEqual((self._paid_to(), self._file()), (paid, None))  # no transfer is recorded
		self.assertEqual(self._slip(self.part_time).status, "Submitted")
		self.assertEqual(frappe.db.get_value("Salary Withholding", held, "status"), "Released")
		self.assertIn("on hold", self._refused(run.release_hold, MONTH, ids))
		# Who is named on the Salary Withholding, which is HR's, and only counted on the month.
		said = {"content": ["like", "%salary hold%"]}
		self.assertEqual(frappe.db.count("Comment", {**said, "reference_name": held}), 1)
		note = frappe.db.get_value("Comment", {**said, "reference_name": MONTH}, "content")
		self.assertIn("1 employees", note)
		self.assertNotIn(self.part_time.employee, note)
		self._as("payroll-held-payer-after@example.test", PAYER)
		self.assertEqual(self._file_for(self.part_time), [self.part_time.employee])
		self.assertEqual(self._record(self.part_time), {"recorded": 1})
		self.assertEqual(payrun.month_steps(MONTH)["unpaid"], [])

	def test_a_hold_released_before_the_slips_are_submitted_leaves_the_month_payable(self):
		self._month()
		self._go(rules.INPUTS)
		held = self._hold(self.part_time)
		for step in (run.draft_slips, run.publish, run.confirm):
			step(MONTH)
		self._bank_records()
		self._as("payroll-early-hr@example.test", "HR Manager")
		self.assertEqual(run.release_hold(MONTH, json.dumps([self.part_time.employee])), {"released": 1})
		run.submit_slips(MONTH)
		self.assertEqual(self._slip(self.part_time).status, "Submitted")
		self.assertEqual(frappe.db.get_value("Salary Withholding", held, "status"), "Released")
		self._as("payroll-early-payer@example.test", PAYER)
		self.assertNotIn("withheld", [row["reason"] for row in payrun.month_steps(MONTH)["unpaid"]])
		self._download(frappe.session.user)

	def test_a_hold_made_after_the_file_stops_the_payer_marking_it_paid(self):
		self._submitted_month()
		self._download("Administrator")
		self._hold(self.part_time)
		self._as("payroll-late-payer@example.test", PAYER)
		self.assertIn("release the salary hold", self._refused(self._mark_paid))
		self.assertEqual(frappe.db.get_value(run.DOCTYPE, MONTH, "status"), rules.CONFIRMED)
		self.assertTrue(self._file())
		row = next(r for r in payrun.month_steps(MONTH)["unpaid"] if r["id"] == self.part_time.employee)
		self.assertEqual((row["reason"], row["withheld"]), ("withheld", True))
		self._as("payroll-late-hr@example.test", "HR Manager")
		run.release_hold(MONTH, json.dumps([self.part_time.employee]))
		self._as("payroll-late-payer-after@example.test", PAYER)
		self._mark_paid()
		self.assertEqual(payrun.month_steps(MONTH)["unpaid"], [])

	def test_a_hold_that_covers_another_month_is_not_released_and_does_not_stop_the_mark(self):
		self._submitted_month()
		self._download("Administrator")
		held = self._hold(self.part_time, first=add_days(calendar.month_bounds(MONTH)[0], 9))
		self._as("payroll-wider-hr@example.test", "HR Manager")
		ids = json.dumps([self.part_time.employee])
		self.assertIn("also covers days outside", self._refused(run.release_hold, MONTH, ids))
		self._as("payroll-wider-payer@example.test", PAYER)
		self.assertEqual(self._mark_paid()["wider"], [self.part_time.employee])
		self.assertNotEqual(frappe.db.get_value("Salary Withholding", held, "status"), "Released")

	def test_the_ids_a_request_names_are_in_no_error_log(self):
		self._paid(self.part_time)
		ids = json.dumps([self.part_time.employee])
		request = SimpleNamespace(method="POST", path="/api/method/made-up", referrer=None)
		for call, inside, form in (
			(lambda: run.release_hold(MONTH, ids), (run, "_withheld"), {"employees": ids}),
			(
				lambda: run.download_bank_file(MONTH, employees=ids),
				(bank_file, "workbook_bytes"),
				{"employees": ids, "left_out": ids, "not_paid": ids},
			),
			(
				lambda: run.record_transfer(MONTH, ids, PAID_ON),
				(run, "_record"),
				{"employees": ids, "not_paid": ids},
			),
			(
				lambda: run.record_statement_payment(MONTH, ids, PAID_ON, "[]"),
				(run, "_check_payable"),
				{"employees": ids},
			),
		):
			with (
				patch.object(frappe.local, "request", request, create=True),
				patch.object(frappe.local, "form_dict", frappe._dict(month=MONTH, **form)),
				patch.object(run, "nowdate", lambda: PAID_ON),
				patch.object(*inside, side_effect=ValueError),
			):
				with self.assertRaises((ValueError, VetHrmError)):
					call()
				logged = get_error_metadata()  # what Frappe writes into an Error Log
			with self.subTest(inside=inside[1]):
				self.assertIn(MONTH, logged)
				self.assertNotIn(self.part_time.employee, logged)

	def test_marking_as_paid_keeps_the_transfers_already_recorded(self):
		self._submitted_month()
		earlier = {"employees": [self.official.employee], "paid_on": PAID_ON, "by": "Administrator"}
		frappe.db.set_value(run.DOCTYPE, MONTH, "payment_record", json.dumps({"transfers": [earlier]}))
		self._mark_paid()
		self.assertEqual(self._paid_to(), [([self.official.employee], PAID_ON, "Administrator")])

	def test_a_person_with_two_rows_is_once_in_the_file(self):
		self._submitted_month()
		with patch.object(run, "_bank_workbook", lambda *args: (b"made-up", ["B", "A", "B"])):
			run.download_bank_file(MONTH)
		self.assertEqual(self._file()["employees"], ["A", "B"])

	def test_the_payment_record_is_read_by_hr_manager_and_the_payer_only(self):
		self._paid(self.part_time)
		ids = (self.official.employee, self.part_time.employee)
		self.assertIn(self.official.employee, self._record_text())
		rules_of = access.current_rules(run.DOCTYPE)
		self.assertEqual(
			{(role, rights) for role, level, rights in rules_of if level == BANK},
			# Frappe turns export on in a rule it adds; only level 0 is asked for it.
			{("HR Manager", frozenset(("read",))), (PAYER, frozenset(("read", "export")))},
		)
		# The payer reads the month to open the pay screen, and nothing more.
		self.assertIn((PAYER, 0, frozenset(("read",))), rules_of)
		match = {"payment_record": ["like", f"%{self.official.employee}%"]}
		for number, role in enumerate(("HR User", "VET HR Viewer", "VET Payroll Reader")):
			self._as(f"payroll-record-{number}@example.test", role)
			with self.subTest(role=role):
				seen = [frappe.client.get(run.DOCTYPE, MONTH)]
				for read in (
					lambda: frappe.client.get_value(run.DOCTYPE, "payment_record", {"name": MONTH}),
					lambda: frappe.client.get_list(run.DOCTYPE, fields=["name", "payment_record"]),
				):
					try:
						seen.append(read())
					except frappe.PermissionError:
						pass
				frappe.local.response.clear()
				getdoc(run.DOCTYPE, MONTH)
				seen.append(frappe.local.response)
				text = str(seen)
				self.assertIn(MONTH, text)  # the month itself is theirs to read
				self.assertIsNone(seen[0].get("payment_record"))  # Frappe keeps the key, without the value
				for employee in ids:
					self.assertNotIn(employee, text)
				# Nor by asking which month holds an id.
				with self.assertRaises(frappe.PermissionError):
					frappe.client.get_list(run.DOCTYPE, filters=match)
		for number, role in enumerate(("HR Manager", PAYER)):
			self._as(f"payroll-record-bank-{number}@example.test", role)
			self.assertIn(self.official.employee, frappe.client.get(run.DOCTYPE, MONTH)["payment_record"])

	def test_the_payment_record_survives_the_steps_and_no_form_writes_it(self):
		self._submitted_month()
		self._download("Administrator")
		opened = self._record_text()
		self._as("payroll-record-steps@example.test", "HR Manager")
		# A save by a user, who is held to the levels, and the steps, which are not.
		payrun.set_milestones(MONTH, pay_on="2027-02-05")
		self.assertEqual(self._record_text(), opened)
		# A form of HR Manager, who only reads the level, changes nothing; anybody else is refused.
		frappe.client.set_value(run.DOCTYPE, MONTH, "payment_record", "{}")
		self.assertEqual(self._record_text(), opened)
		frappe.set_user("Administrator")
		with self.assertRaisesRegex(frappe.ValidationError, "only through the payroll steps"):
			frappe.client.set_value(run.DOCTYPE, MONTH, "payment_record", "{}")
		self._mark_paid()
		paid = self._record_text()
		run.close(MONTH)
		self.assertEqual(self._record_text(), paid)

	def test_a_hold_into_another_month_made_after_a_sent_file_stays_and_nothing_pays_again(self):
		self._submitted_month()
		self._download("Administrator")
		first = calendar.month_bounds(MONTH)[0]
		withholding = self._hold(self.part_time, first=add_days(first, 9))
		self.assertEqual(self._mark_paid()["wider"], [self.part_time.employee])
		self.assertEqual(self._unpaid(), {})
		held = frappe.get_doc("Salary Withholding", withholding)
		self.assertEqual((held.status, [c.is_salary_released for c in held.cycles]), ("Withheld", [0]))
		slip = self._slip(self.part_time)
		self.assertEqual((slip.status, slip.salary_withholding), ("Submitted", None))
		self.assertIn("have no pay", self._refused(self._record, self.part_time))
		# hrms takes slips that say "Withheld" into a leaver's statement: not this one.
		end = calendar.month_bounds(MONTH)[1]
		frappe.db.set_value("Employee", self.part_time.employee, "relieving_date", end)
		statement = frappe.get_doc(
			{
				"doctype": "Full and Final Statement",
				"employee": self.part_time.employee,
				"company": COMPANY,
				"transaction_date": end,
			}
		).insert(ignore_permissions=True)
		self.assertNotIn(slip.name, [row.reference_document for row in statement.payables])
		self._cancel(withholding)  # no slip links it, so HR can lift it

	def test_no_employee_of_a_payment_is_in_the_history_the_access_log_or_a_url(self):
		held = self.part_time.employee
		save = frappe.model.document.Document._save

		def versioned(doc, ignore_permissions=None, ignore_version=None):
			return save(doc, ignore_permissions, False)

		with patch.object(frappe.model.document.Document, "_save", versioned):
			self._paid(self.part_time)
			self._file_for(self.part_time)
			self._record(self.part_time)
		month = {"ref_doctype": run.DOCTYPE, "docname": MONTH}
		versions = frappe.get_all("Version", month, pluck="data")
		self.assertTrue(versions)  # the moves of the status are there
		log = {"source_doctype": run.DOCTYPE, "source_name": MONTH}
		kept = [str(row) for row in frappe.get_all("VET Restricted History", log, ["*"])]
		logged = frappe.get_all("Access Log", {"reference_document": MONTH}, ["*"])
		self.assertTrue(logged)
		for text in (*versions, *kept, *map(str, logged)):
			self.assertNotIn(held, text)
			self.assertNotIn(self.official.employee, text)
		for method in (
			run.download_bank_file,
			run.record_transfer,
			run.record_statement_payment,
			run.mark_paid,
			run.file_not_sent,
			run.release_hold,
		):
			self.assertEqual(list(frappe.allowed_http_methods_for_whitelisted_func[method]), ["POST"])

	def test_the_payment_of_the_people_still_to_be_paid_is_kept_for_its_roles(self):
		# Lifted: a payer who is not HR Manager pays nothing that is held.
		self._cancel(self._paid(self.part_time)[self.part_time.employee])
		for number, role in enumerate(("Employee", "HR User", "VET HR Viewer", "System Manager")):
			self._as(f"payroll-unpaid-denied-{number}@example.test", role)
			for denied in (self._file_for, self._record):
				with self.assertRaises(frappe.PermissionError):
					denied(self.part_time)
		self._as("payroll-unpaid-reader@example.test", "VET Payroll Reader")
		steps = payrun.month_steps(MONTH)
		self.assertEqual((steps["unpaid"], steps["file"]), ([], None))
		# HR neither downloads nor records; the payer does both.
		self._as("payroll-unpaid-manager@example.test", "HR Manager")
		for denied in (self._file_for, self._record):
			with self.assertRaises(frappe.PermissionError):
				denied(self.part_time)
		self.assertEqual(
			[row["id"] for row in payrun.month_steps(MONTH)["unpaid"]], [self.part_time.employee]
		)
		frappe.set_user(make_user("payroll-unpaid-payer@example.test", "VET Payroll Reader", PAYER))
		self.assertEqual(self._file_for(self.part_time), [self.part_time.employee])
		payer = self._file()["by"]
		frappe.set_user("Administrator")
		self.assertEqual(payer, "payroll-unpaid-payer@example.test")
		self.assertEqual(self._record(self.part_time), {"recorded": 1})

	def test_the_payment_of_a_withheld_pay_releases_the_hold_once(self):
		self._month()
		self._go(rules.INPUTS)
		held = self._hold(self.part_time)  # before the draft: hrms marks the slip itself as withheld
		for step in (run.draft_slips, run.publish, run.confirm):
			step(MONTH)
		records = self._bank_records()
		run.submit_slips(MONTH)
		self.assertEqual(self._slip(self.part_time).status, "Withheld")
		self._download("Administrator", self.part_time.employee)
		self._mark_paid()
		self._file_for(self.part_time)
		row = list(load_workbook(io.BytesIO(frappe.local.response["filecontent"])).active.values)[1]
		self.assertEqual(
			(row[2], row[4]),
			(records[self.part_time.employee]["account"], self._slip(self.part_time).net_pay),
		)
		self._record(self.part_time)
		withholding = frappe.get_doc("Salary Withholding", held)
		self.assertEqual(withholding.status, "Released")
		self.assertEqual([cycle.is_salary_released for cycle in withholding.cycles], [1])
		self.assertEqual(self._slip(self.part_time).status, "Submitted")
		comment = {"reference_doctype": "Salary Withholding", "reference_name": held, "comment_type": "Info"}
		# Readers of the hold must not learn from it who was paid, when, and by whom.
		self.assertEqual(frappe.get_all("Comment", comment), [])
		self.assertEqual(self._paid_to()[-1], ([self.part_time.employee], PAID_ON, "Administrator"))

	def test_only_a_paid_or_closed_month_takes_a_transfer_and_bad_requests_are_refused(self):
		self._submitted_month()
		with self.assertRaises(frappe.ValidationError):
			self._record(self.part_time)
		self._mark_paid()
		self.assertIn("at least one", self._refused(self._record))
		self.assertIn("at least one", self._refused(self._file_for))
		first = calendar.month_bounds(MONTH)[0]
		for bad in (
			"",
			"0000-00-00",
			"5",
			"99999-01-01",
			str(add_days(first, -1)),
			str(add_days(PAID_ON, 1)),
		):
			with self.subTest(paid_on=bad):
				self.assertIn("day of the transfer", self._refused(self._record, self.part_time, paid_on=bad))
		for bad in ("x", "{}", "null", "5", '"HR-EMP"', "[1]", "[null]", '[["a"]]'):
			for call in (
				lambda text: run.download_bank_file(MONTH, employees=text),
				lambda text: run.download_bank_file(MONTH, left_out=text),
				lambda text: run.record_transfer(MONTH, text, PAID_ON),
				lambda text: run.record_statement_payment(MONTH, text, PAID_ON, "[]"),
			):
				with self.subTest(employees=bad):
					self.assertIn("list of their ids", self._refused(call, bad))
		self.assertEqual(self._paid_to(), [])

	def test_a_slip_a_full_and_final_statement_holds_is_not_paid_a_second_time(self):
		self._month()
		self._go(rules.INPUTS)
		self._hold(self.part_time)  # before the draft: hrms takes such a slip into a leaver's statement
		for step in (run.draft_slips, run.publish, run.confirm):
			step(MONTH)
		self._bank_records()
		run.submit_slips(MONTH)
		self._download("Administrator", self.part_time.employee)
		self._mark_paid()
		end = calendar.month_bounds(MONTH)[1]
		frappe.db.set_value("Employee", self.part_time.employee, "relieving_date", end)
		statement = frappe.get_doc(
			{
				"doctype": "Full and Final Statement",
				"employee": self.part_time.employee,
				"company": COMPANY,
				"transaction_date": end,
			}
		).insert(ignore_permissions=True)
		slip = self._slip(self.part_time).name
		self.assertIn(slip, [row.reference_document for row in statement.payables])
		for refused in (self._file_for, self._record):
			self.assertIn(
				f"Full and Final Statement {statement.name}", self._refused(refused, self.part_time)
			)
		submitted = ("Full and Final Statement", statement.name, "docstatus")
		frappe.db.set_value(*submitted, 1, update_modified=False)
		self.assertIn("so the statement pays it", self._refused(self._file_for, self.part_time))
		self.assertIn("Take the slip out of it", self._refused(self._record, self.part_time))
		frappe.db.set_value(*submitted, 0, update_modified=False)
		statement.discard()
		self._assert_listed_and_payable_once(self.part_time, "withheld")

	def _statement(self, person) -> frappe.model.document.Document:
		"""A draft Full and Final Statement with the salary slip of the person, whose pay nobody withholds."""
		end = calendar.month_bounds(MONTH)[1]
		frappe.db.set_value("Employee", person.employee, "relieving_date", end)
		slip = self._slip(person)
		row = {
			"component": "Salary Slip",
			"reference_document_type": "Salary Slip",
			"reference_document": slip.name,
			"amount": slip.net_pay,
			"paid_via_salary_slip": 1,
			"status": "Settled",
		}
		return frappe.get_doc(
			{
				"doctype": "Full and Final Statement",
				"employee": person.employee,
				"company": COMPANY,
				"transaction_date": end,
				"payables": [row],
			}
		).insert(ignore_permissions=True)

	def test_a_slip_on_a_leavers_statement_is_in_no_file_and_is_not_marked_as_paid(self):
		official, leaver = self.official.employee, self.part_time.employee
		self._submitted_month()
		self._download("Administrator")  # made before the statement, with the leaver in it
		statement = self._statement(self.part_time)
		for docstatus in (0, 1):
			frappe.db.set_value(
				statement.doctype, statement.name, "docstatus", docstatus, update_modified=False
			)
			with self.subTest(docstatus=docstatus):
				self.assertEqual(self._unpaid(), {official: "", leaver: "in_statement"})
				got, found = self._check()
				self.assertEqual((found["in_statement"], got["people"]), ([leaver], 1))
				# The bank has paid them: the statement must not, so it is corrected first.
				told = self._refused(self._mark_paid)
				self.assertIn(f"Full and Final Statement {statement.name} holds a salary slip", told)
				self.assertEqual(self._status(), rules.CONFIRMED)
		self.assertIn(f"{leaver} have no row", self._refused(self._download, "Administrator"))
		rows = self._download("Administrator", leaver)[1:]
		self.assertEqual([row[0] for row in rows], [official])
		self._mark_paid()
		self.assertEqual(self._paid_to(), [([official], PAID_ON, "Administrator")])
		self.assertEqual(self._unpaid(), {leaver: "in_statement"})
		self.assertIn("so the statement pays it", self._refused(self._file_for, self.part_time))
		# To be recorded, the money has gone out: the statement is what is wrong.
		self.assertIn("Take the slip out of it", self._refused(self._record, self.part_time))
		frappe.db.set_value(statement.doctype, statement.name, "docstatus", 2, update_modified=False)
		self._assert_listed_and_payable_once(self.part_time)

	def test_a_file_that_was_not_sent_is_marked_whatever_a_statement_holds(self):
		self._submitted_month()
		self._download("Administrator")
		self._statement(self.part_time)
		self._mark_paid(sent=0)
		self.assertEqual(
			self._unpaid(), {self.official.employee: "", self.part_time.employee: "in_statement"}
		)

	def test_a_statement_hrms_calls_paid_does_not_say_that_the_slip_was_paid(self):
		"""Any journal entry that names the statement makes it "Paid", and the entry hrms itself drafts has no debit for a
		salary slip of it: so the person stays listed."""
		self._submitted_month()
		statement = self._statement(self.part_time)
		self._download("Administrator", self.part_time.employee)
		self._mark_paid()
		entry = statement.create_journal_entry()
		self.assertGreater(statement.total_payable_amount, 0)
		self.assertEqual(
			[row.debit_in_account_currency for row in entry.accounts if row.debit_in_account_currency], []
		)
		paid = {"docstatus": 1, "status": "Paid"}
		frappe.db.set_value(statement.doctype, statement.name, paid, update_modified=False)
		self.assertEqual(self._unpaid(), {self.part_time.employee: "in_statement"})

	def _submit_statement(self, statement):
		for row in (*statement.payables, *statement.receivables):
			row.status = "Settled"
		statement.save(ignore_permissions=True)
		statement.submit()
		return statement

	def test_pay_that_a_submitted_statement_paid_is_recorded_once_and_is_in_no_file(self):
		self._month()
		self._go(rules.INPUTS)
		held = self._hold(
			self.part_time
		)  # before the draft: hrms takes such a slip into a leaver's statement
		for step in (run.draft_slips, run.publish, run.confirm):
			step(MONTH)
		self._bank_records()
		run.submit_slips(MONTH)
		self._download("Administrator", self.part_time.employee)
		self._mark_paid()
		statement = self._submit_statement(self._statement(self.part_time))
		run.close(MONTH)
		self.assertEqual(self._unpaid(), {self.part_time.employee: "in_statement"})
		self.assertEqual(self._by_statement(self.part_time), {"recorded": 1})
		self.assertEqual(self._unpaid(), {})
		self.assertEqual(self._paid_to()[-1], ([self.part_time.employee], PAID_ON, "Administrator"))
		self.assertEqual(self._payments()["transfers"][-1]["statement"], statement.name)
		for again in (self._by_statement, self._record, self._file_for):
			self.assertIn("have no pay", self._refused(again, self.part_time))
		# As after a transfer: no other statement of hrms takes the slip.
		self.assertEqual(self._slip(self.part_time).status, "Submitted")
		self.assertEqual(frappe.db.get_value("Salary Withholding", held, "status"), "Released")

	def test_only_a_slip_on_one_submitted_statement_is_recorded_as_paid_by_it(self):
		self._submitted_month()
		statement = self._statement(self.part_time)
		with self.assertRaises(frappe.ValidationError):
			self._by_statement(self.part_time)  # the month is not paid yet
		self._mark_paid()
		recorded = self._record_text()
		name = (statement.doctype, statement.name, "docstatus")
		for docstatus in (0, 2):  # a draft, a cancelled one
			frappe.db.set_value(*name, docstatus, update_modified=False)
			with self.subTest(docstatus=docstatus):
				self.assertIn("not on exactly one", self._refused(self._by_statement, self.part_time))
		frappe.db.set_value(*name, 1, update_modified=False)
		told = self._refused(self._by_statement, self.part_time, self.official)
		self.assertIn(f"of employees {self.official.employee} is not on exactly one", told)
		for bad in ("", str(add_days(calendar.month_bounds(MONTH)[0], -1)), str(add_days(PAID_ON, 1))):
			with self.subTest(paid_on=bad):
				told = self._refused(self._by_statement, self.part_time, paid_on=bad)
				self.assertIn("day of the transfer", told)
		for number, role in enumerate(("HR Manager", "HR User", "VET Payroll Reader", "System Manager")):
			self._as(f"payroll-statement-denied-{number}@example.test", role)
			with self.subTest(role=role), self.assertRaises(frappe.PermissionError):
				self._by_statement(self.part_time)
		frappe.set_user("Administrator")
		other = self._statement(self.part_time)  # a second one would pay the slip again
		self.assertIn("not on exactly one", self._refused(self._by_statement, self.part_time))
		other.discard()
		self.assertEqual(self._record_text(), recorded)
		self._record(self.official)
		self.assertIn("have no pay", self._refused(self._by_statement, self.official))
		self._as("payroll-statement-payer@example.test", PAYER)
		self.assertEqual(self._by_statement(self.part_time), {"recorded": 1})

	def test_a_statement_that_does_not_pay_the_net_pay_of_the_slip_is_not_recorded(self):
		self._submitted_month()
		self._mark_paid()
		statement = self._submit_statement(self._statement(self.part_time))
		row = next(r for r in statement.payables if r.reference_document)
		for odd in ({"parentfield": "receivables"}, {"amount": 0}, {"amount": row.amount + 1}):
			frappe.db.set_value(row.doctype, row.name, odd, update_modified=False)
			with self.subTest(odd=odd):
				told = self._refused(self._by_statement, self.part_time)
				self.assertIn(f"{self.part_time.employee} does not pay their salary slip", told)
				for figure in (row.amount, row.amount + 1):
					self.assertNotIn(str(int(figure)), told)
			right = {"parentfield": "payables", "amount": row.amount}
			frappe.db.set_value(row.doctype, row.name, right, update_modified=False)
		self.assertIn("changed since", self._refused(self._by_statement, self.part_time, statements=["X"]))
		self.assertEqual(self._paid_to(), [])
		self.assertEqual(self._by_statement(self.part_time), {"recorded": 1})

	def test_one_statement_that_holds_both_slips_of_a_merged_person_is_named_and_recorded(self):
		self._submitted_month()
		self._mark_paid()
		# One bank record a person: two would stop the merge.
		frappe.delete_doc("VET Employee Bank", self.official.employee, ignore_permissions=True)
		self._rename(self.official.employee, self.part_time.employee, merge=True)
		statement = self._statement(self.part_time)
		first = next(row for row in statement.payables if row.reference_document)
		other = frappe.get_doc("Salary Slip", self._filters(name=["!=", first.reference_document]))
		row = {"reference_document": other.name, "amount": other.net_pay, "paid_via_salary_slip": 1}
		statement.append(
			"payables", {"component": "Salary Slip", "reference_document_type": "Salary Slip", **row}
		)
		self._submit_statement(statement)
		(listed,) = payrun.month_steps(MONTH)["unpaid"]
		self.assertEqual((listed["reason"], listed["statement"]), ("in_statement", statement.name))
		self.assertEqual(
			self._by_statement(self.part_time, statements=[listed["statement"]]), {"recorded": 1}
		)
		self.assertEqual(self._unpaid(), {})

	def test_an_undecided_file_with_the_person_is_decided_before_the_statement_is_recorded(self):
		self._submitted_month()
		self._mark_paid()
		self._file_for(self.part_time)
		self._submit_statement(self._statement(self.part_time))
		self.assertIn("not decided yet", self._refused(self._by_statement, self.part_time))
		run.file_not_sent(MONTH, self._file()["id"])
		self._file_for(self.official)  # a file without them does not matter, and stays
		self.assertEqual(self._by_statement(self.part_time), {"recorded": 1})
		self.assertEqual(self._file()["employees"], [self.official.employee])

	def test_a_statement_cancelled_after_it_was_recorded_lists_the_person_again(self):
		self._submitted_month()
		self._mark_paid()
		self._record(self.official)
		statement = self._submit_statement(self._statement(self.part_time))
		self._by_statement(self.part_time)
		statement.cancel()
		leaver = self.part_time.employee
		self.assertEqual((self._unpaid(), self._maybe_paid()), ({leaver: ""}, [leaver]))
		amended = frappe.copy_doc(statement)
		amended.update({"docstatus": 0, "amended_from": statement.name})
		amended.insert(ignore_permissions=True)
		# Both facts: the money may have gone out, and the new statement holds the slip.
		self.assertEqual((self._unpaid(), self._maybe_paid()), ({leaver: "in_statement"}, [leaver]))
		self._submit_statement(amended)
		self.assertEqual(payrun.month_steps(MONTH)["unpaid"][0]["statement"], amended.name)
		self.assertEqual(self._maybe_paid(), [leaver])
		self._by_statement(self.part_time)
		self.assertEqual(self._unpaid(), {})

	def test_who_a_cancelled_statement_may_have_paid_is_paid_by_the_payer_who_confirms_it(self):
		leaver = self.part_time.employee
		self._paid(self.part_time)
		statement = self._submit_statement(self._statement(self.part_time))
		payer = make_user("payroll-undone-payer@example.test", "VET Payroll Reader", PAYER)
		frappe.set_user(payer)
		row = payrun.month_steps(MONTH)["unpaid"][0]
		self.assertEqual((row["reason"], row["statement"]), ("in_statement", statement.name))
		frappe.set_user("Administrator")
		self._by_statement(self.part_time)
		statement.cancel()
		frappe.set_user(payer)
		for refused in (self._file_for, self._record):
			self.assertIn("confirm that they were not paid", self._refused(refused, self.part_time))
		self.assertIsNone(self._file())
		self.assertEqual(self._file_for(self.part_time, not_paid=(leaver,)), [leaver])
		self.assertEqual(self._record(self.part_time, not_paid=(leaver,)), {"recorded": 1})
		self.assertTrue(
			frappe.db.exists(
				"Comment",
				{
					"reference_doctype": "VET Payroll Month",
					"reference_name": MONTH,
					"content": ["like", "%had not paid 1 employees%"],
				},
			)
		)
		self.assertEqual((self._unpaid(), self._maybe_paid()), ({}, []))

	def _rename(self, old: str, new: str, merge: bool = False) -> None:
		"""A real rename of an Employee; what it queued then runs as a worker would after the commit."""
		self._run_jobs(self._rename_only(old, new, merge))

	def _rename_only(self, old: str, new: str, merge: bool = False) -> list[tuple]:
		"""The rename as it is until a worker takes the jobs it queued, which are returned."""
		queued = []
		with patch.object(frappe, "enqueue", lambda method, **kwargs: queued.append((str(method), kwargs))):
			frappe.rename_doc("Employee", old, new, merge=merge, rebuild_search=False, show_alert=False)
		return queued

	def _run_jobs(self, queued: list[tuple]) -> None:
		for method, kwargs in queued:
			if method.startswith("vet_hrm.payroll."):
				self.assertTrue(kwargs.pop("enqueue_after_commit"))
				kwargs.pop("queue")
				frappe.get_attr(method)(**kwargs)

	def test_the_payment_record_follows_a_renamed_employee(self):
		self._paid(self.part_time)
		self._file_for(self.part_time)
		self._rename(self.official.employee, "VHRT-NEW-1")
		self._rename(self.part_time.employee, "VHRT-NEW-2")
		self.assertEqual(self._paid_to(), [(["VHRT-NEW-1"], PAID_ON, "Administrator")])
		self.assertEqual(self._unpaid(), {"VHRT-NEW-2": "withheld"})
		file = payrun.month_steps(MONTH)["file"]
		self.assertEqual((file["employees"], file["changed"]), (["VHRT-NEW-2"], []))
		self.part_time.employee = "VHRT-NEW-2"
		self.assertEqual(self._record(self.part_time), {"recorded": 1})
		self.assertEqual((self._unpaid(), self._file()), ({}, None))

	def test_nobody_is_paid_while_the_payment_record_waits_for_a_renamed_employee(self):
		self._paid(self.part_time)
		jobs = self._rename_only(self.official.employee, "VHRT-NEW-1")
		renamed = frappe._dict(self.official, employee="VHRT-NEW-1")
		recorded = self._record_text()
		# The screen lists them again until the job has run: nothing can be paid on that.
		for person in (renamed, self.part_time):
			for refused in (self._file_for, self._record, self._by_statement):
				with self.subTest(person=person.employee, step=refused.__name__):
					told = self._refused(refused, person)
					self.assertIn(self.official.employee, told)
					self.assertIn("do not follow yet", told)
		self.assertEqual(self._record_text(), recorded)
		self._run_jobs(jobs)
		self.assertIn("VHRT-NEW-1 have no pay", self._refused(self._record, renamed))
		self.assertEqual(self._record(self.part_time), {"recorded": 1})

	def test_a_month_is_not_marked_as_paid_while_its_file_waits_for_a_renamed_employee(self):
		self._submitted_month()
		self._download("Administrator")
		jobs = self._rename_only(self.official.employee, "VHRT-NEW-1")
		for sent in (0, 1):
			self.assertIn("do not follow yet", self._refused(self._mark_paid, sent))
		self.assertIn("do not follow yet", self._refused(self._download, "Administrator"))
		self.assertEqual(self._status(), rules.CONFIRMED)
		self._run_jobs(jobs)
		self._mark_paid()
		self.assertEqual(self._paid_to()[0][0], sorted(("VHRT-NEW-1", self.part_time.employee)))

	def test_a_file_is_not_made_from_a_slip_read_before_a_rename(self):
		"""A request that began before the rename still reads the slip and the bank record under the old id, which is no
		longer an employee."""
		self._submitted_month()
		frappe.db.set_value("Salary Slip", self._slip(self.official).name, "employee", "VHRT-OLD-1")
		frappe.db.set_value("VET Employee Bank", self.official.employee, "employee", "VHRT-OLD-1")
		told = self._refused(self._download, "Administrator", self.official.employee)
		self.assertIn("The id of employee VHRT-OLD-1 was changed", told)
		self.assertIsNone(self._file())

	def test_the_first_file_of_a_month_made_during_a_rename_is_followed_too(self):
		self._month()
		jobs = self._rename_only(self.official.employee, "VHRT-NEW-1")
		first = json.dumps({"file": {"id": "made-up", "employees": [self.official.employee]}})
		get_doc = frappe.get_doc

		def after_the_download(*args, **kwargs):
			"""The job gets the row of the month when the download that held it has committed."""
			if kwargs.get("for_update"):
				frappe.db.set_value(run.DOCTYPE, MONTH, "payment_record", first)
			return get_doc(*args, **kwargs)

		with patch.object(frappe, "get_doc", after_the_download):
			self._run_jobs(jobs)
		self.assertEqual(self._payments(), {"file": {"id": "made-up", "employees": ["VHRT-NEW-1"]}})

	def _merge_notes(self) -> list[str]:
		"""The notes on the month that ask to look at the second slip of a merged employee."""
		note = {
			"reference_doctype": run.DOCTYPE,
			"reference_name": MONTH,
			"content": ["like", "%were merged%"],
		}
		return frappe.get_all("Comment", note, pluck="content")

	def _paid_with_a_twin(self, *left_out):
		"""A paid month with a slip for a twin of the official employee; the sent file leaves out `left_out`."""
		twin = self._person(3, OFFICIAL, "progressive")
		self._month()
		self._go(rules.CONFIRMED)
		self._bank_records(twin)
		run.submit_slips(MONTH)
		for person in left_out or ():
			frappe.db.set_value(
				"VET Employee Bank", {"employee": person(twin).employee}, "bank_account_no", ""
			)
		self._download("Administrator", *(person(twin).employee for person in left_out))
		self._mark_paid()
		# One bank record an employee: the merge would put two on one id.
		frappe.delete_doc("VET Employee Bank", twin.employee, ignore_permissions=True)
		return twin

	def test_a_merge_that_hides_an_unpaid_slip_is_noted_on_the_month(self):
		twin = self._paid_with_a_twin(lambda twin: twin)
		self.assertEqual(list(self._unpaid()), [twin.employee])
		self._rename(twin.employee, self.official.employee, merge=True)
		self.assertEqual(self._unpaid(), {})  # the record is by person: nobody would look for that slip
		(note,) = self._merge_notes()
		self.assertIn(twin.employee, note)
		self.assertIn(self.official.employee, note)
		self.assertIn("by hand", note)

	def test_the_same_note_is_left_when_the_paid_one_is_merged_away(self):
		twin = self._paid_with_a_twin(lambda twin: self.official)
		self._rename(twin.employee, self.official.employee, merge=True)
		self.assertEqual(self._unpaid(), {})
		self.assertEqual(len(self._merge_notes()), 1)

	def test_the_note_is_the_same_when_both_slips_were_paid_and_a_plain_rename_leaves_none(self):
		# Everybody who reads the month reads the note, so it must not tell who was paid.
		twin = self._paid_with_a_twin()
		self._rename(self.part_time.employee, "VHRT-NEW-2")
		self.assertEqual(self._merge_notes(), [])
		self._rename(twin.employee, self.official.employee, merge=True)
		self.assertEqual(self._paid_to()[0][0], sorted((self.official.employee, "VHRT-NEW-2")))
		(note,) = self._merge_notes()
		self.assertNotIn("only one", note)

	def test_two_employees_merged_are_once_in_each_payment(self):
		kept, twin = self.official.employee, self._person(3, OFFICIAL, "progressive").employee
		self._month()
		people = {"employees": sorted((kept, twin)), "by": "Administrator", "on": "2027-02-05 09:00:00"}
		record = {"transfers": [people | {"paid_on": PAID_ON}], "file": people | {"id": "made-up"}}
		frappe.db.set_value(run.DOCTYPE, MONTH, "payment_record", json.dumps(record))
		self._rename(twin, kept, merge=True)
		expected = people | {"employees": [kept]}
		self.assertEqual(
			self._payments(),
			{"transfers": [expected | {"paid_on": PAID_ON}], "file": expected | {"id": "made-up"}},
		)

	def _amendment(self, slip):
		"""The amended draft of a cancelled slip, not inserted yet."""
		amended = frappe.copy_doc(slip)
		amended.docstatus = 0
		amended.amended_from = slip.name
		amended.custom_vn_payroll_month = MONTH  # Desk's Amend keeps the fields a copy drops
		return amended

	def test_a_hold_of_several_months_releases_the_paid_month_only(self):
		self._submitted_month()
		withholding = self._hold(self.part_time, cycles=2)
		self._mark_paid()
		self._record(self.part_time)
		held = frappe.get_doc("Salary Withholding", withholding)
		self.assertEqual([cycle.is_salary_released for cycle in held.cycles], [1, 0])
		self.assertEqual(held.status, "Withheld")

	def test_a_cycle_that_reaches_into_another_month_is_cancelled_before_the_payment(self):
		self._submitted_month()
		withholding = self._hold(self.part_time, first=add_days(calendar.month_bounds(MONTH)[0], 9))
		self._download("Administrator", self.part_time.employee)
		self._mark_paid()
		for refused in (self._file_for, self._record):
			self.assertIn("also covers days outside", self._refused(refused, self.part_time))
		self.assertEqual(
			frappe.get_all("Salary Withholding Cycle", {"docstatus": 1}, pluck="is_salary_released"), [0]
		)
		self._cancel(withholding)
		self._assert_listed_and_payable_once(self.part_time)

	def _check(self) -> tuple[dict, dict[str, list[str]]]:
		"""The check before the bank file, and the employee ids of each reason in it."""
		got = run.bank_file_check(MONTH)
		found = {}
		for problem in [*got["blockers"], *got["warnings"]]:
			self.assertEqual(problem["count"], len(problem["rows"]))
			extra = {"account_changed"} if problem["code"] == "account_changed" else set()
			self.assertTrue(all(set(row) == {"id", "name"} | extra for row in problem["rows"]))
			found[problem["code"]] = [row["id"] for row in problem["rows"]]
		return got, found

	def _change_account(self, person) -> str:
		"""HR types another account of the person; returns the new number."""
		doc = frappe.get_doc("VET Employee Bank", person.employee)
		doc.bank_account_no = f"{doc.bank_account_no}7"
		doc.save(ignore_version=False)  # Frappe keeps no history in a test unless asked
		return doc.bank_account_no

	@contextmanager
	def _bank_locks(self):
		"""Whether each read of bank records by `frappe.db.get_values` was a locking one."""
		read, locks = frappe.db.get_values, []

		def spy(doctype, *args, **kwargs):
			if doctype == run.BANK_DOCTYPE:
				locks.append(bool(kwargs.get("for_update")))
			return read(doctype, *args, **kwargs)

		with patch.object(frappe.db, "get_values", spy):
			yield locks

	def test_a_bank_file_holds_the_accounts_it_reads_and_the_check_holds_none(self):
		self._submitted_month()
		with self._bank_locks() as locks:
			self._check()
			self.assertNotIn(True, locks)
			self._download("Administrator")
			self.assertIn(True, locks)

	def _recreate_account(self, person) -> None:
		record = frappe.get_doc("VET Employee Bank", person.employee)
		frappe.delete_doc("VET Employee Bank", person.employee)
		frappe.copy_doc(record).insert()

	def test_the_time_of_a_bank_file_is_before_its_accounts_are_read(self):
		self._submitted_month()
		read = run._bank_transfers

		def changed_meanwhile(slips, for_file=False):
			self.assertTrue(for_file)
			self._change_account(self.official)
			return read(slips, for_file)

		with patch.object(run, "_bank_transfers", changed_meanwhile):
			self._download("Administrator")
		self._mark_paid()
		self.assertEqual(
			set(account_changes.since_last_pay([self.official.employee])), {self.official.employee}
		)

	def test_a_bank_account_changed_since_the_last_pay_is_named_before_the_file(self):
		self._submitted_month()
		official, part_time = self.official.employee, self.part_time.employee
		both = [official, part_time]
		self.assertNotIn("account_changed", self._check()[1])
		# Never paid here yet: every change on record counts, a first account does not.
		number = self._change_account(self.official)
		got, found = self._check()
		self.assertEqual(found["account_changed"], [official])
		(row,) = next(p["rows"] for p in got["warnings"] if p["code"] == "account_changed")
		self.assertEqual(row["account_changed"]["by"], frappe.utils.get_fullname("Administrator"))
		self.assertNotIn(number, frappe.as_json(got))
		# Deleted and typed anew before the first pay: a change too.
		self._recreate_account(self.part_time)
		self.assertEqual(self._check()[1]["account_changed"], sorted(both))
		self._download("Administrator")
		# The file holds the account as it was: a change between it and the mark is news for the next one.
		self._change_account(self.part_time)
		self._mark_paid()
		self.assertEqual(set(account_changes.since_last_pay(both)), {part_time})
		# A record made anew is a change too.
		self._recreate_account(self.official)
		self.assertEqual(set(account_changes.since_last_pay(both)), {official, part_time})

	def test_the_last_pay_of_any_month_and_the_last_change_count(self):
		self._submitted_month()
		employee = self.official.employee
		self._change_account(self.official)
		changed = frappe.utils.get_datetime(account_changes.since_last_pay([employee])[employee]["on"])
		before, after = (str(frappe.utils.add_to_date(changed, hours=hours)) for hours in (-1, 1))

		def transfer(at: str, **more) -> dict:
			return {"paid_on": at[:10], "by": "x", "on": at, "as_of": at, "employees": [employee], **more}

		def named(*transfers) -> set:
			with patch.object(account_changes.frappe, "get_all", self._with_records(*transfers)):
				return set(account_changes.since_last_pay([employee]))

		self.assertEqual(named([transfer(before)]), {employee})
		# The later of two months, whichever is read first; a leaver statement is not a pay of ERP.
		self.assertEqual(named([transfer(before)], [transfer(after)]), set())
		self.assertEqual(named([transfer(after)], [transfer(before)]), set())
		self.assertEqual(named([transfer(before)], [transfer(after, statement="FNF-1")]), {employee})
		# Two people changed it: the last one is named.
		hr = make_user("account-hr@example.test", "HR Manager")
		with self.set_user(hr):
			self._change_account(self.official)
		self.assertEqual(
			account_changes.since_last_pay([employee])[employee]["by"], frappe.utils.get_fullname(hr)
		)

	def _with_records(self, *months):
		"""`frappe.get_all` with these payment records in place of the months'."""
		read = frappe.get_all

		def get_all(doctype, *args, **kwargs):
			if doctype == run.DOCTYPE:
				return [json.dumps({"transfers": transfers}) for transfers in months]
			return read(doctype, *args, **kwargs)

		return get_all

	def test_the_account_that_a_merge_brings_to_a_paid_person_is_named(self):
		self._submitted_month()
		official, part_time = self.official.employee, self.part_time.employee
		self._download("Administrator")
		self._mark_paid()
		self.assertEqual(account_changes.since_last_pay([part_time]), {})
		# What Frappe does with the record of the merged one: the same name and creation, another employee.
		frappe.delete_doc("VET Employee Bank", part_time)
		frappe.db.set_value("VET Employee Bank", official, "employee", part_time, update_modified=False)
		self.assertEqual(set(account_changes.since_last_pay([part_time])), {part_time})

	def test_a_transfer_recorded_late_hides_no_change_made_after_the_money_went(self):
		self._paid(self.part_time)
		employee = self.part_time.employee
		self._change_account(self.part_time)
		changed = frappe.utils.getdate(account_changes.since_last_pay([employee])[employee]["on"])
		entry = {
			"paid_on": str(frappe.utils.add_days(changed, -1)),
			"by": "x",
			"on": frappe.utils.now(),
			"employees": [employee],
		}
		record = json.dumps({"transfers": [entry]})
		frappe.db.set_value(run.DOCTYPE, MONTH, "payment_record", record)
		self.assertEqual(set(account_changes.since_last_pay([employee])), {employee})
		entry["paid_on"] = str(frappe.utils.add_days(changed, 1))
		frappe.db.set_value(run.DOCTYPE, MONTH, "payment_record", json.dumps({"transfers": [entry]}))
		self.assertEqual(account_changes.since_last_pay([employee]), {})

	def test_who_is_still_to_be_paid_is_listed_with_the_change_of_their_account(self):
		self._paid(self.part_time)
		self.assertIsNone(payrun.month_steps(MONTH)["unpaid"][0]["account_changed"])
		self._change_account(self.part_time)
		(row,) = payrun.month_steps(MONTH)["unpaid"]
		self.assertEqual(row["id"], self.part_time.employee)
		self.assertEqual(set(row["account_changed"]), {"on", "by"})

	def test_the_check_before_the_bank_file_names_people_and_holds_no_account_and_nobodys_pay(self):
		gone = self._person(3, OFFICIAL, "progressive")
		self._month()
		self._go(rules.PUBLISHED)
		frappe.delete_doc("Salary Slip", self._slip(gone).name, force=True)
		run.confirm(MONTH)
		records = self._bank_records(gone)
		run.submit_slips(MONTH)
		official, part_time = self.official.employee, self.part_time.employee
		# The same account, typed in two ways and at a bank of another name.
		account = records[official]["account"]
		typed = f"{account[:4]} {account[4:8]}.{account[8:]}"
		frappe.db.set_value("VET Employee Bank", part_time, "bank_account_no", typed)
		net = {person.employee: self._slip(person).net_pay for person in (self.official, self.part_time)}
		self._slip_before(self.official, net[official] * 2)
		self._slip_before(gone, 1000)

		got, found = self._check()
		self.assertEqual(
			found,
			{
				"shared_account": sorted((official, part_time)),
				"net_changed": [official],
				"first_pay": [part_time],
				"no_slip": [gone.employee],
				"unconfirmed": sorted((official, part_time)),
			},
		)
		self.assertEqual((got["blockers"], got["people"], got["with_slip"]), ([], 2, 2))
		self.assertEqual(got["total"], sum(net.values()))
		self.assertEqual(got["previous_total"], net[official] * 2 + 1000)
		self.assertEqual(got["change"], got["total"] - got["previous_total"])
		self.assertEqual(got["change_percent"], sheet.NET_CHANGE_PERCENT)
		names = {row["id"]: row["name"] for problem in got["warnings"] for row in problem["rows"]}
		self.assertEqual(names[gone.employee], "Run Test 03")
		text = frappe.as_json(got)
		for value in (typed, *(value for record in records.values() for value in record.values())):
			self.assertNotIn(value, text)
		self.assertFalse({str(int(amount)) for amount in net.values()} & set(re.findall(r"\d+", text)))

		with patch.object(bank_file, "shared_accounts", return_value=[[official], [part_time]]):
			shared = [p for p in run.bank_file_check(MONTH)["warnings"] if p["code"] == "shared_account"]
		self.assertEqual(
			[[row["id"] for row in problem["rows"]] for problem in shared], [[official], [part_time]]
		)

		def flagged() -> list[str]:
			return [
				row["employee"] for row in payrun.sheet_of(MONTH)["rows"] if "net_changed" in row["flags"]
			]

		self.assertEqual(flagged(), [official])
		# What the pay sheet explains is a change on neither screen.
		frappe.db.set_value("Employee", official, "date_of_joining", START)
		self.assertEqual((flagged(), self._check()[1].get("net_changed")), ([], None))

	def test_the_check_names_a_cancelled_slip_and_a_slip_without_pay(self):
		cancelled = self._person(3, OFFICIAL, "progressive")
		self._month()
		self._go(rules.CONFIRMED)
		self._bank_records(cancelled)
		run.submit_slips(MONTH)
		self.assertNotIn("no_slip", self._check()[1])
		self._slip(cancelled).cancel()
		with self.assertRaises(VetHrmError) as unseen:
			self._download("Administrator")
		self.assertIn(f"{cancelled.employee} have no row", str(unseen.exception))
		frappe.db.set_value("Salary Slip", self._slip(self.part_time).name, "net_pay", 0)
		got, found = self._check()
		self.assertEqual(found["no_slip"], [cancelled.employee])
		self.assertEqual(found["no_net_pay"], [self.part_time.employee])
		self.assertEqual((got["people"], got["with_slip"]), (1, 2))
		rows = self._download("Administrator", *found["no_slip"], *found["no_net_pay"])[1:]
		self.assertEqual([row[0] for row in rows], [self.official.employee])

	def test_a_month_without_pay_is_to_look_at_unless_one_leave_covers_it(self):
		"""Told with the drafts, while the inputs can still be corrected, and by the check before the bank file."""
		mother, unseen = (self._person(number, OFFICIAL, "progressive") for number in (3, 4))
		nothing = {"custom_vn_full_cong": 0, "custom_vn_childcare": 0, "custom_vn_responsibility": 0}
		for person in (mother, unseen):
			frappe.db.set_value("Salary Structure Assignment", {"employee": person.employee}, nothing)
		# Joined after the paid holiday, and not one punch reached ERP.
		frappe.db.set_value("Employee", unseen.employee, "date_of_joining", date(2027, 1, 4))
		leave = frappe.get_doc(
			{
				"doctype": "Leave Application",
				"employee": mother.employee,
				"leave_type": MATERNITY,
				"custom_request_type": MOTHERS_LEAVE,
				"from_date": date(2026, 12, 15),
				"to_date": calendar.month_bounds(MONTH)[1],
				"status": "Approved",
				"docstatus": 1,
			}
		)
		leave.name = frappe.generate_hash(length=10)
		leave.db_insert()  # the approval chain is not what this test is about
		self._month()
		self._go(rules.DRAFTED)
		self.assertEqual([self._slip(person).net_pay for person in (mother, unseen)], [0, 0])
		self.assertEqual(self._problems(), {"no_net_pay": [unseen.employee]})
		run.publish(MONTH)
		run.confirm(MONTH)
		self._bank_records(mother, unseen)
		run.submit_slips(MONTH)
		got, found = self._check()
		self.assertEqual([problem["code"] for problem in got["blockers"]], ["no_net_pay"])
		self.assertEqual((found["no_net_pay"], found["on_leave"]), ([unseen.employee], [mother.employee]))
		with self.assertRaises(VetHrmError) as unnamed:
			self._download("Administrator", unseen.employee)
		self.assertIn(f"{mother.employee} have no row", str(unnamed.exception))
		rows = self._download("Administrator", mother.employee, unseen.employee)[1:]
		self.assertEqual({row[0] for row in rows}, {self.official.employee, self.part_time.employee})
		# The month ends on a Sunday: a leave that ends the day before covers every working day of it.
		frappe.db.set_value("Leave Application", leave.name, "to_date", date(2027, 1, 30))
		self.assertEqual(self._check()[1]["on_leave"], [mother.employee])
		# A working day short at either end, a leave the company pays or one that is not in force explains no slip of zero.
		for change in (
			{"to_date": date(2027, 1, 29)},
			{"from_date": date(2027, 1, 2)},
			{"leave_type": ANNUAL_LEAVE},
			{"status": "Rejected"},
			{"docstatus": 0},
		):
			frappe.db.set_value("Leave Application", leave.name, change)
			self.assertEqual(self._check()[1]["no_net_pay"], sorted((mother.employee, unseen.employee)))
			frappe.db.set_value(
				"Leave Application", leave.name, {field: leave.get(field) for field in change}
			)

	def test_the_check_names_who_the_run_could_make_no_slip_for(self):
		unpaid = self._person(3, OFFICIAL, "progressive").employee
		frappe.db.delete("Salary Structure Assignment", {"employee": unpaid})
		self._month()
		self._go(rules.CONFIRMED)
		self._bank_records()
		run.submit_slips(MONTH)
		self.assertEqual(self._check()[1]["no_slip"], [unpaid])
		# No slip can put them in the file, so naming them changes nothing in it.
		self.assertEqual(len(self._download("Administrator", unpaid)), 3)

	def test_the_check_names_who_has_no_row_in_the_bank_file_and_why(self):
		self._month()
		self._go(rules.CONFIRMED)
		self._bank_records()
		run.submit_slips(MONTH)
		frappe.db.set_value("VET Employee Bank", self.official.employee, "bank_account_no", " ")
		self._withhold(self.part_time)
		got, found = self._check()
		self.assertEqual([problem["code"] for problem in got["blockers"]], ["no_bank"])
		self.assertEqual(found["no_bank"], [self.official.employee])
		self.assertEqual(found["withheld"], [self.part_time.employee])
		self.assertEqual((got["people"], got["total"]), (0, 0))
		self.assertEqual((got["previous_total"], got["change"]), (None, None))  # no slips the month before

	def test_the_check_is_read_by_who_may_have_the_bank_file_and_each_read_is_logged(self):
		self._month()
		self._go(rules.CONFIRMED)
		self._bank_records()
		run.submit_slips(MONTH)
		denied = ("Employee", "HR User", "VET HR Viewer", "VET Payroll Reader", "System Manager")
		for number, role in enumerate(denied):
			self._as(f"payroll-bank-check-denied-{number}@example.test", role)
			with self.assertRaises(frappe.PermissionError):
				run.bank_file_check(MONTH)
			frappe.set_user("Administrator")
		reads = {"reference_document": MONTH, "method": ["like", "Bank file check%2026-12"]}
		self.assertEqual(frappe.db.count("Access Log", reads), 0)
		for number, role in enumerate(("HR Manager", PAYER)):
			self._as(f"payroll-bank-check-reader-{number}@example.test", role)
			frappe.local.response_headers.clear()
			self.assertEqual(run.bank_file_check(MONTH)["people"], 2)
			self.assertEqual(frappe.local.response_headers["Cache-Control"], "private, no-store")
			frappe.set_user("Administrator")
		self.assertEqual(frappe.db.count("Access Log", reads), 2)

	def test_who_pays_without_being_hr_compares_only_with_a_month_that_had_a_file(self):
		self._month()
		self._go(rules.CONFIRMED)
		self._bank_records()
		run.submit_slips(MONTH)
		self._slip_before(self.official, 1000)
		before = {"doctype": run.DOCTYPE, "name": "2026-12", "month": "2026-12", "company": COMPANY}
		frappe.get_doc({**before, "status": rules.LARK_CLOSED}).db_insert()
		for number, (role, status, total) in enumerate(
			(
				("HR Manager", rules.LARK_CLOSED, 1000),
				(PAYER, rules.LARK_CLOSED, None),
				(PAYER, rules.CLOSED, 1000),
			)
		):
			frappe.db.set_value(run.DOCTYPE, "2026-12", "status", status)
			self._as(f"payroll-bank-compare-{number}@example.test", role)
			self.assertEqual(run.bank_file_check(MONTH)["previous_total"], total)
			frappe.set_user("Administrator")

	def test_the_check_refuses_what_the_bank_file_refuses_and_logs_no_refused_read(self):
		self._month()
		self._go(rules.PUBLISHED)
		logs = frappe.db.count("Access Log", {"reference_document": MONTH})

		def refused(error=frappe.ValidationError):
			for read in (run.bank_file_check, run.download_bank_file):
				frappe.clear_messages()
				with self.subTest(read=read.__name__), self.assertRaises(error):
					read(MONTH)
				self.assertTrue(frappe.get_message_log(), "the reader is not told why")

		refused()  # not confirmed
		run.confirm(MONTH)
		self._bank_records()
		refused()  # the slips are drafts
		run.submit_slips(MONTH)
		with patch.object(vn_payroll, "VERIFIED_POLICIES", ()):
			refused()
		with patch("frappe.model.meta.Meta.get_permlevel_access", return_value=[]):
			refused(frappe.PermissionError)
		self.assertEqual(frappe.db.count("Access Log", {"reference_document": MONTH}), logs)
		self.assertEqual(run.bank_file_check(MONTH)["people"], 2)

	def _assert_a_failure_tells_no_secret(self, read, inside, title: str) -> None:
		"""`read` fails in the function `inside` (a patch) with a message that quotes `self.secrets`: neither what is
		logged nor what is raised holds one. The secrets are on `self`: a traceback prints the locals of this frame too."""
		logged = []

		def log_error(**row):
			logged.append((row, sys.exc_info()[1]))  # the error tracker takes the error being handled

		with (
			patch.dict(frappe.local.conf, {"developer_mode": 1}),  # only then does a traceback hold locals
			patch.object(*inside, side_effect=ValueError(" ".join(self.secrets))),
			patch.object(frappe, "log_error", log_error),
		):
			try:
				read(MONTH)
			except VetHrmError as error:
				self.assertEqual(str(error), f"ValueError on {run.DOCTYPE} {MONTH}")
				self.assertEqual((error.__cause__, error.__context__), (None, None))
				# What Frappe logs for an error that leaves a request, before vet_erp cleans the row.
				left = frappe.get_traceback(with_context=True)
			else:
				self.fail("the failure was swallowed")
		# Deferred: a row written now would go with the rollback of the read.
		self.assertEqual(logged, [({"title": title, "message": "ValueError", "defer_insert": True}, None)])
		self.assertIn("VetHrmError", left)
		self.assertIn(f"month = {MONTH!r}", left)  # a local of the read: they are printed
		self.assertEqual([secret for secret in self.secrets if secret in left], [])

	def test_a_failure_inside_the_check_leaves_no_account_and_no_pay_in_the_error_log(self):
		self._month()
		self._go(rules.CONFIRMED)
		self.secrets = [self._bank_records()[self.official.employee]["account"]]
		run.submit_slips(MONTH)
		self.secrets.append(str(int(self._slip(self.official).net_pay)))
		self._assert_a_failure_tells_no_secret(
			run.bank_file_check, (bank_file, "summary"), f"ValueError in the bank file check of {MONTH}"
		)
		# Whether the rows or the workbook fails, the frames hold the accounts and the pay.
		for inside in ("transfers", "workbook_bytes"):
			with self.subTest(inside=inside):
				self._assert_a_failure_tells_no_secret(
					run.download_bank_file, (bank_file, inside), f"ValueError in the bank file of {MONTH}"
				)
		# And when keeping the file in the payment record fails.
		self._assert_a_failure_tells_no_secret(
			run.download_bank_file, (run, "_keep"), f"ValueError in the bank file of {MONTH}"
		)
		# The file of chosen people of a paid month as well.
		self._mark_paid(sent=0)
		chosen = json.dumps([self.part_time.employee])
		self.secrets += [
			frappe.db.get_value("VET Employee Bank", self.part_time.employee, "bank_account_no"),
			str(int(self._slip(self.part_time).net_pay)),
		]
		self._assert_a_failure_tells_no_secret(
			lambda month: run.download_bank_file(month, employees=chosen),
			(bank_file, "workbook_bytes"),
			f"ValueError in the bank file of {MONTH}",
		)

	def test_a_refusal_of_the_bank_file_leaves_no_account_and_no_pay_in_a_traceback(self):
		self._month()
		self._go(rules.CONFIRMED)
		self.secrets = [self._bank_records()[self.official.employee]["account"]]
		frappe.db.set_value("VET Employee Bank", self.part_time.employee, "bank_account_no", "")
		run.submit_slips(MONTH)
		self.secrets.append(str(int(self._slip(self.official).net_pay)))
		with (
			patch.dict(frappe.local.conf, {"developer_mode": 1}),  # only then does a traceback hold locals
			patch.object(frappe, "log_error") as log,
		):
			try:
				run.download_bank_file(MONTH)
			except VetHrmError as error:
				self.assertIn(self.part_time.employee, str(error))
				left = frappe.get_traceback(with_context=True)
			else:
				self.fail("the file was made without one of the people")
		log.assert_not_called()
		self.assertIn(f"month = {MONTH!r}", left)
		self.assertEqual([secret for secret in self.secrets if secret in left], [])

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

	# ------------------------------------------------------------ the pay-run screens

	def _as(self, email: str, *roles: str):
		frappe.set_user(make_user(email, *roles))
		self.addCleanup(frappe.set_user, "Administrator")

	def test_the_stepper_shows_the_open_step_and_a_count_is_the_rows_it_opens(self):
		self._month()
		got = payrun.month_steps(MONTH)
		self.assertEqual((got["status"], got["actions"], got["slips"]), (rules.DRAFT, ["lock_workdays"], 0))
		self.assertTrue(got["can_run"])
		self.assertEqual([step["state"] for step in got["steps"]][:3], ["current", "todo", "todo"])
		self._go(rules.CONFIRMED)
		got = payrun.month_steps(MONTH)
		blockers = {b["code"]: b for step in got["steps"] for b in step["blockers"]}
		self.assertEqual(set(blockers), {"slips_not_submitted"})
		self.assertEqual({w["code"] for w in got["warnings"]}, {"no_bank_account"})
		everyone = {self.official.employee, self.part_time.employee}
		self.assertEqual({row["id"] for row in blockers["slips_not_submitted"]["rows"]}, everyone)
		for problem in [*blockers.values(), *got["warnings"]]:
			self.assertEqual(problem["count"], len(problem["rows"]))
		self.assertEqual(got["slips"], 2)
		run.submit_slips(MONTH)
		after = payrun.month_steps(MONTH)
		self.assertEqual([b for step in after["steps"] for b in step["blockers"]], [])
		self.assertEqual({w["code"] for w in after["warnings"]}, {"no_bank_account"})

	def test_only_hr_is_told_whose_profile_says_maternity_leave(self):
		self._month()
		frappe.db.set_value("Employee", self.official.employee, workday.WORK_STATUS, workday.ON_MATERNITY)

		def told() -> list:
			return [
				w for w in payrun.month_steps(MONTH)["warnings"] if w["code"] == "maternity_without_leave"
			]

		self._as("payroll-run-maternity-hr@example.test", "HR User")
		self.assertEqual([row["id"] for row in told()[0]["rows"]], [self.official.employee])
		for number, role in enumerate(("VET HR Viewer", "VET Payroll Reader")):
			self._as(f"payroll-run-maternity-{number}@example.test", role)
			self.assertEqual(told(), [])

	def _holiday_blockers(self) -> dict:
		steps = payrun.month_steps(MONTH)["steps"]
		found = {b["code"]: b["rows"] for step in steps for b in step["blockers"]}
		return {code: rows for code, rows in found.items() if "holiday" in code}

	def test_a_month_outside_the_holiday_list_in_force_is_blocked(self):
		self._month()
		self.assertEqual(self._holiday_blockers(), {})
		# hrms keeps a list in force after its last day: the month then has no holiday, and nothing says so.
		frappe.db.set_value(
			"Holiday List", HOLIDAYS, {"from_date": date(2026, 1, 1), "to_date": date(2026, 12, 31)}
		)
		company = [{"id": COMPANY, "name": COMPANY}]
		self.assertEqual(self._holiday_blockers(), {"holiday_list_missing": company})
		# By the dates of the list, not by the holidays in it.
		frappe.db.set_value("Holiday List", HOLIDAYS, "to_date", date(2027, 1, 30))
		self.assertEqual(self._holiday_blockers(), {"holiday_list_missing": company})
		with self.assertRaisesRegex(frappe.ValidationError, COMPANY):
			run.lock_workdays(MONTH)
		self.assertEqual(self._status(), rules.DRAFT)
		frappe.db.set_value("Holiday List", HOLIDAYS, "to_date", date(2027, 1, 31))
		self.assertEqual(self._holiday_blockers(), {})
		# The steps after the lock run whatever becomes of the list, so none of them is shown as blocked by it.
		self._go(rules.LOCKED)
		frappe.db.set_value("Holiday List", HOLIDAYS, "to_date", date(2027, 1, 30))
		self.assertEqual(self._holiday_blockers(), {})
		run.prepare_inputs(MONTH)
		self.assertEqual(self._holiday_blockers(), {})

	def test_an_employee_whose_own_holiday_list_has_ended_blocks_the_month_by_name(self):
		self._month()
		old = frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": "VET HRM Run Test Own 2026",
				"from_date": date(2026, 1, 1),
				"to_date": date(2026, 12, 31),
				"holidays": [{"holiday_date": date(2026, 1, 1), "description": "Tết Dương lịch"}],
			}
		).insert(ignore_permissions=True)
		frappe.get_doc(
			{
				"doctype": "Holiday List Assignment",
				"applicable_for": "Employee",
				"assigned_to": self.official.employee,
				"holiday_list": old.name,
				"from_date": date(2026, 1, 1),
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		blockers = self._holiday_blockers()
		self.assertEqual(set(blockers), {"employee_holiday_list_missing"})
		self.assertEqual(
			[row["id"] for row in blockers["employee_holiday_list_missing"]], [self.official.employee]
		)
		with self.assertRaisesRegex(frappe.ValidationError, self.official.employee):
			run.lock_workdays(MONTH)

	def test_hr_is_told_who_leaves_in_the_month_with_annual_leave_left_and_how_many_days(self):
		leaver, later, without = (self._person(number, OFFICIAL, "progressive") for number in (3, 4, 5))
		for person, days in ((self.official, 9), (leaver, 3.5), (later, 4)):
			frappe.get_doc(
				{
					"doctype": "Leave Allocation",
					"employee": person.employee,
					"leave_type": ANNUAL_LEAVE,
					"from_date": START,
					"to_date": date(2027, 12, 31),
					"new_leaves_allocated": days,
					"docstatus": 1,
				}
			).insert(ignore_permissions=True)
		for person, day in ((leaver, END), (later, date(2027, 2, 1)), (without, date(2027, 1, 20))):
			frappe.db.set_value("Employee", person.employee, "relieving_date", day)
		self._month()

		def told() -> list:
			got = payrun.month_steps(MONTH)
			self.assertNotIn(
				"leaver_with_leave_left", [b["code"] for s in got["steps"] for b in s["blockers"]]
			)
			return [w for w in got["warnings"] if w["code"] == "leaver_with_leave_left"]

		self._as("payroll-run-leaver-hr@example.test", "HR User")
		rows = [{"id": leaver.employee, "name": "Run Test 03", "days": 3.5}]
		self.assertEqual(told(), [{"code": "leaver_with_leave_left", "count": 1, "rows": rows}])
		# A leave balance is HR's to read, not the other readers' of pay.
		for number, role in enumerate(("VET HR Viewer", "VET Payroll Reader")):
			self._as(f"payroll-run-leaver-{number}@example.test", role)
			self.assertEqual(told(), [])
		# HR who may not read the leaver still gets the steps, without the leaver.
		frappe.set_user("Administrator")
		limited = make_user("payroll-run-leaver-limited@example.test", "HR User")
		frappe.get_doc(
			{
				"doctype": "User Permission",
				"user": limited,
				"allow": "Employee",
				"for_value": self.official.employee,
			}
		).insert(ignore_permissions=True)
		frappe.set_user(limited)
		self.assertEqual(told(), [])
		# Nothing in ERP says what the pay of a paid month covered: the days are not asked for a second time.
		frappe.set_user("Administrator")
		self.assertEqual(len(told()), 1)
		frappe.db.set_value(run.DOCTYPE, MONTH, "status", rules.PAID)
		self.assertEqual(told(), [])

	def test_the_stepper_is_read_by_the_hr_roles_and_started_by_the_hr_manager_only(self):
		self._month()
		self._as("payroll-run-steps-hr@example.test", "HR User")
		hr_user = payrun.month_steps(MONTH)
		self.assertEqual((hr_user["actions"], hr_user["can_run"]), ([], False))
		self._as("payroll-run-steps-staff@example.test", "Employee")
		with self.assertRaises(frappe.PermissionError):
			payrun.month_steps(MONTH)

	def test_the_stepper_says_whether_the_reader_may_have_the_bank_file_of_a_confirmed_month(self):
		self._month()
		self._go(rules.PUBLISHED)
		self.assertFalse(payrun.month_steps(MONTH)["can_download_bank_file"])
		run.confirm(MONTH)
		self.assertTrue(payrun.month_steps(MONTH)["can_download_bank_file"])
		reader = make_user("payroll-run-steps-reader@example.test", "VET Payroll Reader")
		payer = make_user("payroll-run-steps-payer@example.test", "VET Payroll Reader", PAYER)
		self.addCleanup(frappe.set_user, "Administrator")
		for user, may in ((reader, False), (payer, True)):
			frappe.set_user(user)
			got = payrun.month_steps(MONTH)
			self.assertEqual((got["can_run"], got["can_download_bank_file"]), (False, may))

	def test_the_stepper_offers_the_mark_only_once_no_slip_is_a_draft(self):
		self._month()
		self._go(rules.CONFIRMED)
		self._as("payroll-mark-payer@example.test", ensure_role(PAYER))
		self.assertEqual(payrun.month_steps(MONTH)["actions"], [])
		frappe.set_user("Administrator")
		# HR is offered no step the server would refuse: nothing is left to submit, and no month goes back from there.
		self.assertIn("submit_slips", payrun.month_steps(MONTH)["actions"])
		self.assertIn("back_to_inputs", payrun.month_steps(MONTH)["actions"])
		run.submit_slips(MONTH)
		self.assertEqual(payrun.month_steps(MONTH)["actions"], ["mark_paid"])

	def test_hr_manager_is_refused_every_step_that_pays_and_still_reads_what_is_left(self):
		self._submitted_month()
		self._as("payroll-pays-manager@example.test", "HR Manager")
		for call, args in (
			(run.download_bank_file, (MONTH,)),
			(run.mark_paid, (MONTH,)),
			(run.record_transfer, (MONTH, "[]", PAID_ON)),
			(run.record_statement_payment, (MONTH, "[]", PAID_ON, "[]")),
			(run.file_not_sent, (MONTH, "")),
		):
			with self.subTest(call.__name__), self.assertRaises(frappe.PermissionError):
				call(*args)
		self.assertEqual(run.bank_file_check(MONTH)["people"], 2)
		got = payrun.month_steps(MONTH)
		self.assertEqual(
			(got["can_run"], got["actions"], got["can_download_bank_file"], len(got["unpaid"])),
			(True, [], False, 2),
		)

	def test_a_payer_without_an_hr_role_pays_a_month_and_runs_no_other_step(self):
		self._submitted_month()
		self._as("payroll-pays-payer@example.test", ensure_role(PAYER))
		payer = frappe.session.user
		got = payrun.month_steps(MONTH)
		self.assertEqual(
			(got["can_run"], got["actions"], got["can_download_bank_file"]), (False, ["mark_paid"], True)
		)
		self.assertIn(MONTH, [row["month"] for row in workspace.payroll_list()["rows"]])
		self.assertEqual(len(payrun.sheet_of(MONTH)["rows"]), 2)
		self.assertTrue(payrun.statutory_rules())
		for call, args in (
			(run.lock_workdays, (MONTH,)),
			(run.prepare_inputs, (MONTH,)),
			(run.draft_slips, (MONTH,)),
			(run.publish, (MONTH,)),
			(run.confirm, (MONTH,)),
			(run.submit_slips, (MONTH,)),
			(run.back_to_inputs, (MONTH, "made up")),
			(run.close, (MONTH,)),
			(payrun.set_milestones, (MONTH,)),
			(payrun.create_month, (MONTH,)),
		):
			with self.subTest(call.__name__), self.assertRaises(frappe.PermissionError):
				call(*args)
		self.assertEqual(len(self._download(payer)), 3)
		frappe.set_user(payer)
		self._mark_paid()
		self.assertEqual(payrun.month_steps(MONTH)["unpaid"], [])

	def test_the_milestone_dates_are_set_by_the_hr_manager_and_a_late_one_is_marked(self):
		self._month()
		dates = {
			"workday_notice_on": "2027-01-03",
			"payslip_notice_on": "2027-01-25",
			"cutoff_on": "2027-01-28",
			"pay_on": "2027-02-05",
		}
		self.assertEqual(payrun.set_milestones(MONTH, **dates), dates)
		with patch.object(payrun, "nowdate", lambda: "2027-01-10"):
			late = {m["key"]: m["overdue"] for m in payrun.month_steps(MONTH)["milestones"]}
		self.assertEqual(
			late, {"workday_notice_on": True, "payslip_notice_on": False, "cutoff_on": False, "pay_on": False}
		)
		self.assertEqual(payrun.set_milestones(MONTH)["pay_on"], None)
		self._as("payroll-run-milestones-hr@example.test", "HR User")
		with self.assertRaises(frappe.PermissionError):
			payrun.set_milestones(MONTH, pay_on="2027-02-05")

	def test_a_month_is_made_for_the_one_company_payroll_runs_for_and_a_month_without_a_policy_is_refused(
		self,
	):
		self.assertEqual(payrun.create_month("2027-02"), {"month": "2027-02"})
		self.assertEqual(
			frappe.db.get_value(run.DOCTYPE, "2027-02", ["company", "status"]), (COMPANY, rules.DRAFT)
		)
		with self.assertRaises(frappe.ValidationError):
			payrun.create_month("2027-04")

	def test_the_sheet_is_for_the_pay_roles_only_and_each_read_is_logged(self):
		self._plan()
		self._month()
		self._go(rules.DRAFTED)
		for number, role in enumerate(("Employee", "System Manager")):
			self._as(f"payroll-sheet-denied-{number}@example.test", role)
			with self.assertRaises(frappe.PermissionError):
				payrun.sheet_of(MONTH)
		frappe.set_user("Administrator")
		logs = frappe.db.count("Access Log", {"reference_document": MONTH})
		for number, role in enumerate(("HR User", "VET HR Viewer", "VET Payroll Reader")):
			self._as(f"payroll-sheet-reader-{number}@example.test", role)
			got = payrun.sheet_of(MONTH)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.count("Access Log", {"reference_document": MONTH}), logs + 3)
		self.assertEqual(len(got["rows"]), 2)
		self.assertTrue(all(tuple(row) == sheet.ROW_FIELDS for row in got["rows"]))
		self.assertTrue(all(tuple(line) == sheet.LINE_FIELDS for row in got["rows"] for line in row["lines"]))
		slips = frappe.get_all("Salary Slip", self._filters(), ["net_pay"])
		self.assertEqual(got["totals"]["net"], sum(slip.net_pay for slip in slips))
		self.assertEqual(got["totals"]["flags"][sheet.NO_BANK], 2)  # neither person has a bank record here

	def _slip_before(self, person, net: float, docstatus: int = 1, month: str = "2026-12") -> None:
		"""A slip of the month before with a made-up net pay, written straight to the table: only its net and its last
		day are read."""
		frappe.get_doc(
			{
				"doctype": "Salary Slip",
				"name": frappe.generate_hash(length=12),
				"employee": person.employee,
				"docstatus": docstatus,
				"end_date": calendar.month_bounds(month)[1],
				"net_pay": net,
				**rules.month_slips(COMPANY, month),
			}
		).db_insert()

	def test_the_sheet_compares_the_net_pay_with_the_submitted_slips_of_the_month_before(self):
		self._plan()
		self._month()
		self._go(rules.DRAFTED)
		net = {p.employee: self._slip(p).net_pay for p in (self.official, self.part_time)}
		self._slip_before(self.official, net[self.official.employee] - 400)
		self._slip_before(self.official, 300)  # a second slip of the same person: added to the first
		self._slip_before(self.official, 9000, docstatus=0)
		self._slip_before(self.official, 9000, docstatus=2)
		self._slip_before(self.official, 9000, month="2026-11")
		self._slip_before(self.part_time, net[self.part_time.employee] * 2)
		got = payrun.sheet_of(MONTH)
		rows = {row["employee"]: row for row in got["rows"]}
		steady, moved = rows[self.official.employee], rows[self.part_time.employee]
		self.assertEqual((steady["previous_net"], steady["net_change"]), (steady["net"] - 100, 100))
		self.assertNotIn(sheet.NET_CHANGED, steady["flags"])
		self.assertEqual((moved["previous_net"], moved["net_change"]), (moved["net"] * 2, -moved["net"]))
		self.assertIn(sheet.NET_CHANGED, moved["flags"])
		self.assertEqual(got["totals"]["flags"][sheet.NET_CHANGED], 1)
		self.assertEqual(got["missing"], [])

	def test_the_sheet_lists_who_had_a_slip_the_month_before_and_has_none_now(self):
		forgotten, leaver, left = (self._person(n, OFFICIAL, "progressive") for n in (3, 4, 5))
		self._month()
		self._go(rules.DRAFTED)
		gone = [forgotten, leaver, left]
		for slip in frappe.get_all(
			"Salary Slip", self._filters(employee=["in", [p.employee for p in gone]]), pluck="name"
		):
			frappe.delete_doc("Salary Slip", slip, force=True)
		for person in (self.official, *gone):
			self._slip_before(person, 1000)
		frappe.db.set_value("Employee", leaver.employee, "relieving_date", date(2027, 1, 15))
		frappe.db.set_value("Employee", left.employee, "status", "Left")
		self.assertEqual(
			payrun.sheet_of(MONTH)["missing"], [{"id": forgotten.employee, "name": "Run Test 03"}]
		)

	def test_nothing_is_compared_without_submitted_slips_before_and_nobody_is_missing_before_the_slips(self):
		self._month()
		self._slip_before(self.official, 1000)
		self.assertEqual(payrun.sheet_of(MONTH)["missing"], [])  # no slip of this month is made yet
		frappe.db.delete("Salary Slip", {**rules.month_slips(COMPANY, "2026-12")})
		self._slip_before(self.official, 1000, docstatus=0)
		self._go(rules.DRAFTED)
		got = payrun.sheet_of(MONTH)
		self.assertEqual({(row["previous_net"], row["net_change"]) for row in got["rows"]}, {(None, None)})
		self.assertEqual((got["totals"]["flags"][sheet.NET_CHANGED], got["missing"]), (0, []))

	def test_the_figures_of_the_month_before_are_read_by_the_pay_roles_only(self):
		self._month()
		self._go(rules.DRAFTED)
		self._slip_before(self.official, 97531)
		denied = ("Employee", "System Manager", ledger_totals.LEDGER_ROLE)
		for number, role in enumerate(denied):
			self._as(f"payroll-compare-denied-{number}@example.test", role)
			with self.assertRaises(frappe.PermissionError):
				payrun.sheet_of(MONTH)
		for number, role in enumerate(("HR User", "VET HR Viewer", "VET Payroll Reader", PAYER)):
			self._as(f"payroll-compare-reader-{number}@example.test", role)
			rows = {row["employee"]: row for row in payrun.sheet_of(MONTH)["rows"]}
			self.assertEqual(rows[self.official.employee]["previous_net"], 97531)
			# The stepper, which holds no amount, holds none of the month before either.
			steps = frappe.as_json(payrun.month_steps(MONTH))
			for word in ("97531", "previous_net", "net_change"):
				self.assertNotIn(word, steps)
		# Who audits the month before finds these reads too.
		read = {"reference_document": MONTH, "method": ["like", "%2026-12%"]}
		self.assertEqual(frappe.db.count("Access Log", read), 4)

	def test_a_failure_inside_the_pay_sheet_leaves_no_pay_in_the_error_log(self):
		self._month()
		self._go(rules.DRAFTED)
		self.secrets = [str(int(self._slip(self.official).net_pay))]
		self._assert_a_failure_tells_no_secret(
			payrun.sheet_of, (sheet, "totals"), f"ValueError in the payroll sheet of {MONTH}"
		)

	def test_every_salary_component_falls_in_a_group_of_the_sheet(self):
		for _name, abbr, kind, extra in SALARY_COMPONENTS:
			group = sheet.group_of("earnings" if kind == "Earning" else "deductions", abbr)
			self.assertIn(group, (*sheet.GROUPS, *sheet.MEMO_GROUPS), abbr)
			self.assertEqual(group in sheet.MEMO_GROUPS, bool(extra.get("do_not_include_in_total")), abbr)

	def test_a_month_without_slips_has_an_empty_sheet_not_the_slips_of_others(self):
		self._plan()
		self._month()
		self._go(rules.DRAFTED)
		payrun.create_month("2027-02")
		got = payrun.sheet_of("2027-02")
		self.assertEqual((got["rows"], got["totals"]["slips"]), ([], 0))
		self.assertEqual(payrun.month_steps("2027-02")["slips"], 0)
		self.assertEqual(len(payrun.sheet_of(MONTH)["rows"]), 2)

	def test_the_ledger_role_reads_totals_only_and_no_per_person_screen(self):
		self._plan()
		self._month()
		self._go(rules.DRAFTED)
		self._as("payroll-ledger-role@example.test", ledger_totals.LEDGER_ROLE)
		for call in (
			lambda: payrun.sheet_of(MONTH),
			lambda: payrun.month_steps(MONTH),
			payrun.statutory_rules,
		):
			with self.assertRaises(frappe.PermissionError):
				call()

	def test_the_payroll_reader_and_the_board_read_the_stepper_and_the_sheet_but_start_nothing(self):
		self._plan()
		self._month()
		self._go(rules.DRAFTED)
		for number, role in enumerate(("VET Payroll Reader", "VET HR Viewer")):
			self._as(f"payroll-pay-reader-{number}@example.test", role)
			got = payrun.month_steps(MONTH)
			self.assertEqual((got["status"], got["actions"], got["can_run"]), (rules.DRAFTED, [], False))
			self.assertTrue(payrun.statutory_rules())
			self.assertEqual(len(payrun.sheet_of(MONTH)["rows"]), 2)
			with self.assertRaises(frappe.PermissionError):
				payrun.set_milestones(MONTH, pay_on="2027-02-05")

	def test_the_milestone_dates_must_follow_the_calendar_order(self):
		self._month()
		with self.assertRaises(frappe.ValidationError):
			payrun.set_milestones(MONTH, workday_notice_on="2027-01-06", payslip_notice_on="2027-01-05")
		self.assertEqual(
			payrun.set_milestones(MONTH, payslip_notice_on="2027-01-05")["payslip_notice_on"], "2027-01-05"
		)
