"""Create payroll fields and missing components at install or the one-time patch, preserving existing configuration.

Structure creation is explicit and refuses an unverified period or region. A submitted structure is never changed;
new reviewed rules need a new structure and assignment, not an automatic rewrite of HR's formulas.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import getdate
from vet_erp.contract.guards import save_guard

from vet_hrm import vn_payroll
from vet_hrm.payroll.fields import CUSTOM_FIELDS
from vet_hrm.setup import SALARY_COMPONENTS

# The month's days come from the slip fields, never from hrms payment days; holidays stay out of hrms working days so
# its hourly rate (overtime) follows Decree 145/2020 Article 55.
PAYROLL_SETTINGS = {"payroll_based_on": "Leave", "include_holidays_in_total_working_days": 0}
# Defaults for new components and structure rows only; never overwrite an existing component.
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


def _owned(abbr: str, extra: dict, formulas: dict) -> dict:
	values = {**_OWNED, **extra}
	if abbr in formulas:
		values |= {"amount_based_on_formula": 1, "formula": formulas[abbr]}
	return values


def sync_components() -> None:
	"""Create missing components only, without installing unverified insurance formulas."""
	formulas = vn_payroll.common_formulas(vn_payroll.latest())
	for name, abbr, kind, extra in SALARY_COMPONENTS:
		values = _owned(abbr, extra, formulas)
		if frappe.db.exists("Salary Component", name):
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


def make_structures(company: str, day=None, region: int | None = None) -> list[str]:
	"""The structures of both regimes for the rule period of `day` (default: the latest), submitted; an existing one
	is left as it is. Returns their names."""
	day = getdate(day) if day else vn_payroll.latest()
	formulas = vn_payroll.formulas(day, region)
	abbr, currency = frappe.db.get_value("Company", company, ["abbr", "default_currency"])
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


@save_guard
def refuse_unverified_payroll(doc, method=None):
	"""Stored structure formulas cannot bypass the reviewed period/region gate on a VET slip."""
	structure = doc.get("salary_structure") or ""
	components = {
		row.get("salary_component") for row in (doc.get("earnings") or []) + (doc.get("deductions") or [])
	}
	if not structure.startswith(("VET Chinh thuc ", "VET Khong HD 10% ")) and not components.intersection(
		name for name, _abbr, _kind, _extra in SALARY_COMPONENTS
	):
		return
	if not doc.get("start_date") or not doc.get("end_date"):
		raise vn_payroll.UnverifiedPayrollPolicy("Payroll period is required.")
	start, end = getdate(doc.start_date), getdate(doc.end_date)
	region = doc.get("custom_vn_payroll_region")
	policy = vn_payroll.require_policy(start, region)
	if end < start or end > policy["through"]:
		raise vn_payroll.UnverifiedPayrollPolicy("Payroll period crosses a policy boundary.")
	vn_payroll.require_policy(end, region)
