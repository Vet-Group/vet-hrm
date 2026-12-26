"""The payroll structure on a made-up company and made-up people: fields, components, settings and structures; slips
equal the pure rules of `vn_payroll`; a Payroll Entry over more than 30 people (the queued path of hrms) whose slips
lack the slip fields, and whose slips are never submitted."""

import random
from datetime import date
from unittest.mock import patch

import frappe
from erpnext.accounts.utils import FiscalYearError, get_fiscal_year
from frappe.handler import run_doc_method
from frappe.tests import IntegrationTestCase
from hrms.payroll.doctype.payroll_entry import payroll_entry as hrms_payroll_entry

from vet_hrm import vn_payroll
from vet_hrm.patches import payroll_structure
from vet_hrm.payroll.fields import CUSTOM_FIELDS, PAY
from vet_hrm.setup import SALARY_COMPONENTS
from vet_hrm.tests import fake_payroll as fake
from vet_hrm.tests.fake_requests import make_user

COMPANY = "VET HRM Payroll Test Company"
START, END = date(2027, 1, 1), date(2027, 1, 31)
HOLIDAYS = "VET HRM Payroll Test 2027"
PEOPLE = 32  # hrms queues the slips of a Payroll Entry over 30 people
DRAFTED = 8  # slips that get the slip fields, as the payroll run sets them


def ensure_company() -> None:
	"""A made-up company with its fiscal year and holidays for January 2027, committed once: too heavy per test."""
	for gender in ("Male", "Female"):
		if not frappe.db.exists("Gender", gender):
			frappe.get_doc({"doctype": "Gender", "gender": gender}).insert(ignore_permissions=True)
	if not frappe.db.exists("Company", COMPANY):
		frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": COMPANY,
				"abbr": "VHPT",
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
				"year": "VET HRM Payroll Test 2027",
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


QUEUED = (
	hrms_payroll_entry.create_salary_slips_for_employees,
	hrms_payroll_entry.submit_salary_slips_for_employees,
)
_enqueue = frappe.enqueue


def run_now(method, **kwargs):
	"""The two queued jobs of a Payroll Entry run at once, so its queued path runs inside the test."""
	if method not in QUEUED:
		return _enqueue(method, **kwargs)
	run_now.calls.append(method)
	kwargs.pop("timeout", None)
	return method(**kwargs)


class TestPayrollStructure(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_company()
		cls.scope_patch = patch.dict(frappe.conf, {"vet_hrm_payroll_companies": [COMPANY]})
		cls.scope_patch.start()
		cls.addClassCleanup(cls.scope_patch.stop)
		cls.policy_patch = patch.object(vn_payroll, "VERIFIED_POLICIES", fake.policies())
		cls.policy_patch.start()
		cls.addClassCleanup(cls.policy_patch.stop)
		# The tests run on region I; the real default region stays in the field after the tests.
		cls.region_default = frappe.db.get_value(
			"Custom Field", "Salary Slip-custom_vn_payroll_region", "default"
		)
		cls.addClassCleanup(cls._restore_region, cls.region_default)
		frappe.db.set_value("Custom Field", "Salary Slip-custom_vn_payroll_region", "default", "1")
		frappe.clear_cache(doctype="Salary Slip")
		frappe.db.set_single_value("Payroll Settings", "email_salary_slip_to_employee", 0)
		cls.company = frappe.get_doc("Company", COMPANY)
		cls.structures = dict(
			zip(
				vn_payroll.STRUCTURES,
				payroll_structure.make_structures(COMPANY, START, region=1),
				strict=True,
			)
		)
		cls.payable = cls.company.default_payroll_payable_account
		frappe.db.set_value("Account", cls.payable, "account_type", "Payable")

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("payroll_structure_test")
		self.addCleanup(frappe.db.rollback, save_point="payroll_structure_test")

	@staticmethod
	def _restore_region(value):
		frappe.db.set_value("Custom Field", "Salary Slip-custom_vn_payroll_region", "default", value)
		frappe.clear_cache(doctype="Salary Slip")
		assert frappe.get_meta("Salary Slip").get_field("custom_vn_payroll_region").default == value

	def test_fields_components_and_settings(self):
		for doctype, defs in CUSTOM_FIELDS.items():
			meta = frappe.get_meta(doctype)
			for df in defs:
				field = meta.get_field(df["fieldname"])
				self.assertEqual(field.fieldtype, df["fieldtype"], (doctype, df["fieldname"]))
				if df["fieldtype"] == "Currency":
					self.assertEqual((field.permlevel, field.in_list_view), (PAY, 0), df["fieldname"])
		self.assertEqual(self.region_default, str(vn_payroll.PAYROLL_REGION))
		formulas = vn_payroll.common_formulas(vn_payroll.latest())
		for name, abbr, _kind, extra in SALARY_COMPONENTS:
			component = frappe.get_doc("Salary Component", name)
			self.assertEqual(component.salary_component_abbr, abbr)
			self.assertEqual(component.depends_on_payment_days, 0, name)
			self.assertEqual(component.formula or "", formulas.get(abbr, ""), name)
			self.assertEqual(
				component.do_not_include_in_accounts, extra.get("do_not_include_in_accounts", 0), name
			)
		settings = frappe.get_single("Payroll Settings")
		self.assertEqual(settings.payroll_based_on, "Leave")
		self.assertEqual(settings.include_holidays_in_total_working_days, 0)
		self.assertEqual(settings.process_payroll_accounting_entry_based_on_employee, 0)

	def test_component_formulas_and_flags_survive_repeated_setup(self):
		from vet_hrm.setup import install

		original = frappe.db.get_value(
			"Salary Component", "Luong theo cong", ["formula", "depends_on_payment_days"], as_dict=True
		)
		self.addCleanup(frappe.db.set_value, "Salary Component", "Luong theo cong", original)
		self.addCleanup(frappe.clear_cache, doctype="Salary Component")
		frappe.db.set_value(
			"Salary Component", "Luong theo cong", {"formula": "base", "depends_on_payment_days": 1}
		)
		# Saving a changed Custom Field makes `updatedb` commit (its ALTER TABLE does too), which would drop the test's
		# savepoint and keep its writes. The rollback does not clear the meta cache, so clear it again.
		self.addCleanup(frappe.clear_cache, doctype="Salary Slip")
		with patch.object(frappe.db, "updatedb"):
			for setup in (payroll_structure.execute, install):
				setup()
				self.assertEqual(
					tuple(
						frappe.db.get_value(
							"Salary Component", "Luong theo cong", ["formula", "depends_on_payment_days"]
						)
					),
					("base", 1),
				)

	def test_structure_creation_refuses_incompatible_hr_flags_without_rewriting(self):
		name = "Luong theo cong"
		original = frappe.db.get_value("Salary Component", name, "depends_on_payment_days")
		self.addCleanup(frappe.db.set_value, "Salary Component", name, "depends_on_payment_days", original)
		frappe.db.set_value("Salary Component", name, "depends_on_payment_days", 1)
		with self.assertRaises(frappe.ValidationError):
			payroll_structure.make_structures(COMPANY, START, region=1)
		self.assertEqual(frappe.db.get_value("Salary Component", name, "depends_on_payment_days"), 1)

	def test_structure_semantics_cannot_be_changed_without_review(self):
		from copy import deepcopy

		baseline = frappe.get_doc("Salary Structure", self.structures["progressive"]).as_dict()
		for mutation in ("condition", "identity", "company", "order", "table"):
			with self.subTest(mutation=mutation):
				changed = deepcopy(baseline)
				if mutation == "condition":
					changed.earnings[0].condition = "0"
				elif mutation == "identity":
					changed.earnings[0].salary_component = "Other component"
				elif mutation == "company":
					changed.company = "Other company"
				elif mutation == "order":
					changed.deductions.reverse()
				else:
					changed.deductions.insert(0, changed.earnings.pop(0))
				with self.assertRaises(vn_payroll.UnverifiedPayrollPolicy):
					payroll_structure.check_structure(changed, END, 1, COMPANY)

	def test_statutory_additional_salary_override_is_refused(self):
		person = self._person(40, random.Random(40))
		self._additional(person, "BHXH NLD", fake.amount(random.Random(41)))
		slip = frappe.get_doc(
			{
				"doctype": "Salary Slip",
				"employee": person.employee,
				"company": COMPANY,
				"salary_structure": self.structures[person.regime],
				"currency": "VND",
				"exchange_rate": 1,
				"payroll_frequency": "Monthly",
				"start_date": START,
				"end_date": END,
				"posting_date": END,
				"custom_vn_payroll_region": 1,
				"custom_vn_insured": 0,
				"custom_vn_month_days": 24,
				"custom_vn_standard_days": 24,
				"custom_vn_paid_days": 24,
			}
		)
		# An uninsured slip must have zero SI, even if Additional Salary replaced it after formula evaluation.
		with self.assertRaises(frappe.ValidationError):
			slip.insert()

	def test_regions_have_distinct_structures_and_stale_formulas_are_refused(self):
		day = date(2026, 12, 31)
		first = payroll_structure.make_structures(COMPANY, day, region=1)
		second = payroll_structure.make_structures(COMPANY, day, region=2)
		self.assertFalse(set(first) & set(second))
		old = frappe.get_doc("Salary Structure", first[0])
		payroll_structure.check_structure(old, day, 1)
		with self.assertRaises(vn_payroll.UnverifiedPayrollPolicy):
			payroll_structure.check_structure(old, day, 2)
		with self.assertRaises(vn_payroll.UnverifiedPayrollPolicy):
			payroll_structure.check_structure(old, END, 1)

	def test_structure_creation_requires_a_verified_policy_before_any_write(self):
		before = frappe.db.count("Salary Structure")
		with patch.object(vn_payroll, "VERIFIED_POLICIES", ()):
			with self.assertRaises(frappe.ValidationError):
				payroll_structure.make_structures(COMPANY, START, region=1)
		self.assertEqual(frappe.db.count("Salary Structure"), before)
		# A region outside the four needs explicit review.
		with self.assertRaises(frappe.ValidationError):
			payroll_structure.make_structures(COMPANY, region=5)

	def test_a_refusal_is_a_validation_message_not_a_server_error(self):
		with patch.object(vn_payroll, "VERIFIED_POLICIES", ()):
			with self.assertRaises(frappe.ValidationError) as caught:
				payroll_structure.make_structures(COMPANY, START, region=1)
		self.assertNotIsInstance(caught.exception, vn_payroll.UnverifiedPayrollPolicy)
		self.assertIn("not verified", str(caught.exception))

	def test_pit_components_are_real_deductions_on_a_new_site(self):
		for abbr in payroll_structure.PIT_COMPONENTS:
			name = next(n for n, a, _kind, _extra in SALARY_COMPONENTS if a == abbr)
			flags = ["do_not_include_in_total", "do_not_include_in_accounts", "is_income_tax_component"]
			self.assertEqual(
				[frappe.db.get_value("Salary Component", name, f) for f in flags], [0, 0, 1], abbr
			)

	def test_pit_memo_lines_become_deductions_only_while_the_formula_is_the_shipped_one(self):
		shipped = {}
		for abbr in payroll_structure.PIT_COMPONENTS:
			name = next(n for n, a, _kind, _extra in SALARY_COMPONENTS if a == abbr)
			shipped[name] = vn_payroll.common_formulas(vn_payroll.latest())[abbr]
		fields = [
			"formula",
			"do_not_include_in_total",
			"do_not_include_in_accounts",
			"is_income_tax_component",
		]
		original = {
			name: frappe.db.get_value("Salary Component", name, fields, as_dict=True) for name in shipped
		}
		for name in original:
			self.addCleanup(frappe.db.set_value, "Salary Component", name, original[name])
		self.addCleanup(frappe.clear_cache, doctype="Salary Component")
		first, second = shipped
		for name, formula in shipped.items():
			frappe.db.set_value(
				"Salary Component",
				name,
				{"formula": formula, "do_not_include_in_total": 1, "do_not_include_in_accounts": 1},
			)
		frappe.db.set_value("Salary Component", second, "formula", "gross_pay * 0.1")  # HR's own change
		payroll_structure.sync_components()
		memo = ["do_not_include_in_total", "do_not_include_in_accounts", "is_income_tax_component"]
		self.assertEqual([frappe.db.get_value("Salary Component", first, f) for f in memo], [0, 0, 1])
		self.assertEqual([frappe.db.get_value("Salary Component", second, f) for f in memo[:2]], [1, 1])

	def test_company_scope_survives_renamed_structures_and_components(self):
		# Same formula, all display names changed: the old name-based guard returned before checking policy.
		doc = frappe.get_doc(
			{
				"doctype": "Salary Slip",
				"company": COMPANY,
				"salary_structure": "Copied monthly pay",
				"start_date": START,
				"end_date": END,
				"custom_vn_payroll_region": 1,
				"earnings": [
					{
						"salary_component": "Renamed monthly pay",
						"formula": "base * custom_vn_paid_days / custom_vn_standard_days",
					}
				],
			}
		)
		with patch.object(vn_payroll, "VERIFIED_POLICIES", ()):
			with self.assertRaises(frappe.ValidationError):
				payroll_structure.refuse_unverified_payroll(doc)
			doc.company = "Unrelated test company"
			payroll_structure.refuse_unverified_payroll(doc)

	def test_structure_creation_requires_server_owned_company_enrollment(self):
		with patch.dict(frappe.conf, {"vet_hrm_payroll_companies": []}):
			with self.assertRaises(frappe.ValidationError):
				payroll_structure.make_structures(COMPANY, START, region=1)

	def test_stored_structure_cannot_bypass_the_policy_guard(self):
		person = self._person(0, random.Random(10))
		slip = frappe.get_doc(
			{
				"doctype": "Salary Slip",
				"employee": person.employee,
				"company": COMPANY,
				"salary_structure": self.structures[person.regime],
				"currency": "VND",
				"exchange_rate": 1,
				"payroll_frequency": "Monthly",
				"start_date": START,
				"end_date": END,
				"posting_date": END,
				"custom_vn_payroll_region": 1,
				**person.days,
			}
		)
		before = frappe.db.count("Salary Slip")
		with patch.object(vn_payroll, "VERIFIED_POLICIES", ()):
			with self.assertRaises(frappe.ValidationError):
				slip.insert()
		self.assertEqual(frappe.db.count("Salary Slip"), before)
		slip.custom_vn_payroll_region = 0
		with self.assertRaises(frappe.ValidationError):
			slip.insert()
		slip.custom_vn_payroll_region = 1
		slip.insert()
		with patch.object(vn_payroll, "VERIFIED_POLICIES", ()):
			with self.assertRaises(frappe.ValidationError):
				slip.save()
			slip.reload()
			with self.assertRaises(frappe.ValidationError):
				slip.submit()
		self.assertEqual(frappe.db.get_value("Salary Slip", slip.name, "docstatus"), 0)

	def test_structures_are_made_once_with_the_period_formulas(self):
		self.assertEqual(
			payroll_structure.make_structures(COMPANY, START, region=1), list(self.structures.values())
		)
		formulas = vn_payroll.formulas(START, region=1)
		for regime, name in self.structures.items():
			doc = frappe.get_doc("Salary Structure", name)
			self.assertEqual((doc.docstatus, doc.company), (1, COMPANY))
			self.assertEqual([r.abbr for r in doc.earnings], list(vn_payroll.EARNINGS))
			self.assertEqual([r.abbr for r in doc.deductions], list(vn_payroll.STRUCTURES[regime][1]))
			for r in doc.earnings + doc.deductions:
				self.assertEqual((r.formula, r.depends_on_payment_days), (formulas[r.abbr], 0), r.abbr)
				memo = r.abbr in ("TNTT", *vn_payroll.EMPLOYER_MEMO)
				self.assertEqual(
					(r.do_not_include_in_total, r.do_not_include_in_accounts), (memo, memo), r.abbr
				)

	def test_a_payroll_entry_over_30_people(self):
		rng = random.Random(2027)
		people = [self._person(i, rng) for i in range(PEOPLE)]
		entry = frappe.new_doc("Payroll Entry")
		entry.update(
			{
				"company": COMPANY,
				"start_date": START,
				"end_date": END,
				"posting_date": END,
				"payroll_frequency": "Monthly",
				"payroll_payable_account": self.payable,
				"cost_center": self.company.cost_center,
				"currency": "VND",
				"exchange_rate": 1,
			}
		)
		entry.fill_employee_details()
		entry.insert()
		self.assertEqual(len(entry.employees), PEOPLE)

		# hrms makes every slip without the slip fields, queued: each guarded line gives 0, none fails. (It refuses to
		# submit an entry whose people already have a slip of the month, so slips cannot be drafted before.)
		run_now.calls = []
		with patch("frappe.enqueue", run_now):
			entry.submit()
		self.assertEqual(run_now.calls, [QUEUED[0]])
		entry.reload()
		self.assertEqual((entry.status, entry.error_message or ""), ("Submitted", ""))
		made = {
			s.employee: s.name
			for s in frappe.get_all("Salary Slip", {"payroll_entry": entry.name}, ["employee", "name"])
		}
		self.assertEqual(set(made), {p.employee for p in people})
		self.assertFalse(
			frappe.get_all(
				"Salary Detail", {"parent": ["in", list(made.values())], "abbr": "LTC", "amount": ["!=", 0]}
			)
		)

		# The payroll run then sets the slip fields on a draft and saves it: the lines equal the pure rules.
		pit_withheld = 0
		for person in people[:DRAFTED]:
			# The slip carries the number of the dated rows (`dependants_run.refuse_wrong_dependants`): Payroll Entry
			# made it with none, the rows come now.
			employee = frappe.get_doc("Employee", person.employee)
			for n in range(person.dependants):
				employee.append(
					"custom_vn_dependant_details",
					{"full_name": f"Payroll Test Dependant {n}", "registered_from": date(2026, 1, 1)},
				)
			employee.save(ignore_permissions=True)
			slip = frappe.get_doc("Salary Slip", made[person.employee])
			slip.update(
				{
					**person.days,
					"custom_vn_insured": person.insured,
					"custom_vn_dependants": person.dependants,
				}
			)
			slip.save()
			expected = (
				vn_payroll.evaluate(
					person.regime,
					END,
					person.ssa
					| person.days
					| {"custom_vn_insured": person.insured, "custom_vn_dependants": person.dependants},
					person.earnings,
					region=1,
				)
				| person.earnings
				| person.deductions
			)
			lines = {d.abbr: d.amount for d in slip.earnings + slip.deductions}
			self.assertEqual(lines, {k: v for k, v in expected.items() if v}, person.employee)
			# PIT is withheld on the slip: it is in the total deduction and reduces net pay.
			withheld = sum(d.amount for d in slip.deductions if not d.do_not_include_in_total)
			pit = lines.get("TNCN", 0) + lines.get("TNCN10", 0)
			self.assertEqual(slip.total_deduction, withheld, person.employee)
			self.assertEqual(slip.net_pay, slip.gross_pay - withheld, person.employee)
			self.assertGreaterEqual(withheld, pit, person.employee)
			pit_withheld += pit
		self.assertGreater(
			pit_withheld, 0
		)  # some drafted slip withholds PIT, so the net-pay checks above cover it

		with patch("frappe.enqueue", run_now):
			entry.submit_salary_slips()
		self.assertEqual(run_now.calls, list(QUEUED))
		entry.reload()
		self.assertEqual(entry.status, "Failed")
		self.assertFalse(frappe.db.exists("Salary Slip", {"payroll_entry": entry.name, "docstatus": 1}))
		self.assertFalse(
			frappe.get_all(
				"Salary Slip", {"payroll_entry": entry.name, "journal_entry": ["is", "set"]}, pluck="name"
			)
		)

	def test_get_employees_tells_only_hr_manager_whose_pay_is_held_back(self):
		"""The call of the Get Employees button on an entry nobody saved: hrms ticks the people there and sends them back."""
		rng = random.Random(2028)
		held, other = (self._person(i, rng).employee for i in (0, 2))
		frappe.get_doc(
			{
				"doctype": "Salary Withholding",
				"employee": held,
				"company": COMPANY,
				"posting_date": END,
				"from_date": START,
				"to_date": END,
				"number_of_withholding_cycles": 1,
				"cycles": [{"from_date": START, "to_date": END}],
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		# As the browser sends it: the defaults of the form, a name and the mark of an unsaved document.
		entry = frappe.new_doc("Payroll Entry").as_dict() | {
			"name": "new-payroll-entry-1",
			"__islocal": 1,
			"company": COMPANY,
			"start_date": START,
			"end_date": END,
			"posting_date": END,
			"payroll_frequency": "Monthly",
			"payroll_payable_account": self.payable,
			"currency": "VND",
			"exchange_rate": 1,
		}
		self.addCleanup(frappe.set_user, "Administrator")
		# HR User reads 0 for everyone; a slip finds the withholding itself, not through this tick.
		for role, ticks in (("HR Manager", {held: 1, other: 0}), ("HR User", {held: 0, other: 0})):
			frappe.set_user(make_user(f"payroll-get-employees-{frappe.scrub(role)}@example.test", role))
			with (
				patch.object(frappe.local, "request", frappe._dict(method="POST"), create=True),
				patch.object(frappe.local, "response", frappe._dict(docs=[])),
			):
				run_doc_method("fill_employee_details", docs=frappe.as_json(entry))
				rows = frappe.parse_json(frappe.as_json(frappe.response.docs[-1]))["employees"]
			got = {row["employee"]: row.get("is_salary_withheld") for row in rows}
			self.assertEqual({name: got[name] for name in ticks}, ticks, role)
			frappe.set_user("Administrator")

	def _person(self, i: int, rng: random.Random) -> frappe._dict:
		regime = "flat10" if i % 4 == 3 else "progressive"
		dependants = rng.randrange(0, 3)
		employee = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": f"Payroll Test {i:02d}",
				# Unique per call: people an earlier run committed are still on a reused site, and a site naming
				# Employees by their number would make a second VHPT-000 a duplicate.
				"employee_number": f"VHPT-{i:03d}-{frappe.generate_hash(length=6)}",
				"gender": "Female" if i % 2 else "Male",
				"date_of_birth": date(1990, 1, 1),
				"date_of_joining": date(2026, 1, 5),
				"company": COMPANY,
				"status": "Active",
				"custom_vn_dependants": dependants,
			}
		).insert(ignore_permissions=True)
		ssa = fake.assignment(rng)
		frappe.get_doc(
			{
				"doctype": "Salary Structure Assignment",
				"employee": employee.name,
				"salary_structure": self.structures[regime],
				"company": COMPANY,
				"currency": "VND",
				"from_date": START,
				**ssa,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		days = fake.days(rng)
		if i == 1:  # the one with a salary advance works the whole month
			days["custom_vn_paid_days"] = days["custom_vn_standard_days"]
		paid, standard = days["custom_vn_paid_days"], days["custom_vn_standard_days"]
		person = frappe._dict(
			employee=employee.name,
			regime=regime,
			dependants=dependants,
			ssa=ssa,
			days=days,
			insured=int(vn_payroll.insured(regime == "progressive", paid, standard)),
			earnings={},
			deductions={},
		)
		if i < DRAFTED:
			if i % 2 == 0:
				person.earnings["TC"] = self._additional(person, "Tang ca", fake.amount(rng))
			if i % 3 == 0:
				person.earnings["TCTK"] = self._additional(person, "Tang ca thiet ke", fake.amount(rng))
			if i == 1:
				person.deductions["TU"] = self._additional(person, "Tam ung luong", fake.amount(rng))
		return person

	def _additional(self, person: frappe._dict, component: str, amount: int) -> int:
		frappe.get_doc(
			{
				"doctype": "Additional Salary",
				"employee": person.employee,
				"salary_component": component,
				"company": COMPANY,
				"currency": "VND",
				"payroll_date": date(2027, 1, 15),
				"amount": amount,
				"overwrite_salary_structure_amount": 1,
				"docstatus": 1,
			}
		).insert(ignore_permissions=True)
		return amount
