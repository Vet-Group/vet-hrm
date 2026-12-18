"""The payroll structure: the custom fields of `payroll.fields`, the salary components of `setup.SALARY_COMPONENTS`
with the formulas of `vn_payroll`, the Payroll Settings the formulas rely on, and the two salary structures of the
latest rule period for every company with an active employee.

Run by the app's install and once as a patch. For a company whose first employee comes later, run
`bench --site <site> execute vet_hrm.patches.payroll_structure.make_structures --args '["<company>"]'`.
A submitted structure is never changed: a new rule period gets new structures, and new Salary Structure Assignments
from its start date.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from vet_hrm import vn_payroll
from vet_hrm.payroll.fields import CUSTOM_FIELDS
from vet_hrm.setup import SALARY_COMPONENTS

# The month's days come from the slip fields, never from hrms payment days; holidays stay out of hrms working days so
# its hourly rate (overtime) follows Decree 145/2020 Article 55.
PAYROLL_SETTINGS = {"payroll_based_on": "Leave", "include_holidays_in_total_working_days": 0}
# Fields of a component the payroll rules own; reset on every run of this patch.
_OWNED = {
	"depends_on_payment_days": 0,
	"amount_based_on_formula": 0,
	"formula": "",
	"do_not_include_in_total": 0,
	"do_not_include_in_accounts": 0,
	"is_income_tax_component": 0,
}


def execute():
	create_custom_fields(CUSTOM_FIELDS, update=True)
	sync_components()
	for field, value in PAYROLL_SETTINGS.items():
		frappe.db.set_single_value("Payroll Settings", field, value)
	for company in frappe.get_all("Employee", {"status": "Active"}, pluck="company", distinct=True):
		if company:
			make_structures(company)


def _owned(abbr: str, extra: dict, formulas: dict) -> dict:
	values = {**_OWNED, **extra}
	if abbr in formulas:
		values |= {"amount_based_on_formula": 1, "formula": formulas[abbr]}
	return values


def sync_components() -> None:
	"""Create the missing components; put the owned fields of ours back (the formula of the latest rule period)."""
	formulas = vn_payroll.formulas(vn_payroll.latest())
	for name, abbr, kind, extra in SALARY_COMPONENTS:
		values = _owned(abbr, extra, formulas)
		if frappe.db.exists("Salary Component", name):
			doc = frappe.get_doc("Salary Component", name)
			changed = {k: v for k, v in values.items() if (doc.get(k) or "") != (v or "")}
			if changed:
				doc.update(changed)
				doc.save(ignore_permissions=True)
			continue
		if frappe.db.exists("Salary Component", {"salary_component_abbr": abbr}):
			# HR already uses this abbreviation for another component: leave theirs, the formulas need a rename.
			frappe.log_error(f"vet_hrm: abbreviation {abbr} is taken, {name} not created", "vet_hrm setup")
			continue
		frappe.get_doc(
			{
				"doctype": "Salary Component",
				"salary_component": name,
				"salary_component_abbr": abbr,
				"type": kind,
				**values,
			}
		).insert(ignore_permissions=True)


def make_structures(company: str, day=None) -> list[str]:
	"""The structures of both regimes for the rule period of `day` (default: the latest), submitted; an existing one
	is left as it is. Returns their names."""
	day = day or vn_payroll.latest()
	abbr, currency = frappe.db.get_value("Company", company, ["abbr", "default_currency"])
	formulas = vn_payroll.formulas(day)
	components = {a: (name, extra) for name, a, _kind, extra in SALARY_COMPONENTS}

	def row(a: str) -> dict:
		name, extra = components[a]
		flags = {k: v for k, v in _owned(a, extra, formulas).items() if k != "description"}
		return {"salary_component": name, "abbr": a, **flags}

	names = []
	for regime, (_label, deductions) in vn_payroll.STRUCTURES.items():
		name = vn_payroll.structure_name(regime, day, abbr)
		names.append(name)
		if frappe.db.exists("Salary Structure", name):
			continue
		doc = frappe.get_doc(
			{
				"doctype": "Salary Structure",
				"name": name,
				"company": company,
				"currency": currency,
				"payroll_frequency": "Monthly",
				"is_active": "Yes",
				"earnings": [row(a) for a in vn_payroll.EARNINGS],
				"deductions": [row(a) for a in deductions],
			}
		)
		doc.insert(ignore_permissions=True)
		doc.submit()
	return names
