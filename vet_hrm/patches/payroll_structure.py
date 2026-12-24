"""Create payroll fields and missing components at install or the one-time patch, preserving existing configuration.

Structure creation is explicit and refuses an unverified period or region. A submitted structure is never changed;
new reviewed rules need a new structure and assignment, not an automatic rewrite of HR's formulas.
"""

import functools

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import cint, flt, getdate
from hrms.payroll.utils import get_component_eval_context
from vet_erp.contract.guards import save_guard

from vet_hrm import vn_payroll
from vet_hrm.payroll.fields import CUSTOM_FIELDS
from vet_hrm.setup import SALARY_COMPONENTS

# The month's days come from the slip fields, never from hrms payment days; holidays stay out of hrms working days so
# its hourly rate (overtime) follows Decree 145/2020 Article 55.
PAYROLL_SETTINGS = {"payroll_based_on": "Leave", "include_holidays_in_total_working_days": 0}
# The PIT components: withheld on the slip from January 2027. An earlier definition made them memo lines.
PIT_COMPONENTS = ("TNCN", "TNCN10")
MEMO_FLAGS = ("do_not_include_in_total", "do_not_include_in_accounts")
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
			if abbr in PIT_COMPONENTS:
				_make_pit_a_deduction(name, formulas[abbr])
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


def _legacy_formula(formula: str) -> str:
	"""A formula as the first install wrote it, with Python `round` instead of `floor(x + 0.5)`."""
	return formula.replace("floor(", "round(").replace(" + 0.5)", ")")


def _make_pit_a_deduction(name: str, formula: str) -> None:
	"""PIT is withheld on the slip (accounting decision): turn a memo line into a real deduction, in the totals and the
	ledger, while it is still exactly the shipped definition (HR's own formula stays, and payroll refuses it)."""
	stored = frappe.db.get_value("Salary Component", name, [*MEMO_FLAGS, "formula"], as_dict=True)
	if not stored or not any(stored[flag] for flag in MEMO_FLAGS):
		return
	if stored.formula not in (formula, _legacy_formula(formula)):
		frappe.logger("vet_hrm").info(f"{name} stays a memo line: its formula is not the shipped one")
		return
	frappe.db.set_value(
		"Salary Component", name, {**dict.fromkeys(MEMO_FLAGS, 0), "is_income_tax_component": 1}
	)
	frappe.logger("vet_hrm").info(f"{name} made a real deduction")


def _as_validation_message(function):
	"""`vn_payroll` stays Frappe-free, so a refusal becomes a validation message here, not a server error."""

	@functools.wraps(function)
	def wrapper(*args, **kwargs):
		try:
			return function(*args, **kwargs)
		except vn_payroll.UnverifiedPayrollPolicy as refusal:
			frappe.throw(str(refusal), title="Payroll not verified")

	return wrapper


@_as_validation_message
def make_structures(company: str, day=None, region: int = vn_payroll.PAYROLL_REGION) -> list[str]:
	"""The structures of both regimes for the rule period of `day` (default: the latest), submitted; an existing one
	is left as it is. In VND, and for a period of 2026 in the company's currency. Returns their names."""
	if company not in covered_companies():
		raise vn_payroll.UnverifiedPayrollPolicy("Company is not enrolled in reviewed payroll scope.")
	day = getdate(day) if day else vn_payroll.latest()
	formulas = vn_payroll.formulas(day, region)
	abbr, currency = frappe.db.get_value("Company", company, ["abbr", "default_currency"])
	if not vn_payroll.is_past(day):
		currency = "VND"
	components = {a: (name, extra) for name, a, _kind, extra in SALARY_COMPONENTS}
	for component_abbr in formulas:
		component_name = components[component_abbr][0]
		flags = frappe.db.get_value(
			"Salary Component",
			component_name,
			["depends_on_payment_days", "variable_based_on_taxable_salary", "statistical_component"],
		)
		if flags is None or any(flags):
			raise vn_payroll.UnverifiedPayrollPolicy(
				"Existing component flags are incompatible with reviewed payroll."
			)

	def row(a: str) -> dict:
		name, extra = components[a]
		flags = {k: v for k, v in _owned(a, extra, formulas).items() if k != "description"}
		return {"salary_component": name, "abbr": a, **flags}

	names = []
	for regime, (_label, deductions) in vn_payroll.STRUCTURES.items():
		name = vn_payroll.structure_name(regime, day, abbr, region)
		names.append(name)
		if frappe.db.exists("Salary Structure", name):
			check_structure(frappe.get_doc("Salary Structure", name), day, region, company)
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


def covered_companies() -> tuple[str, ...]:
	"""Server-owned site configuration, not editable slip or structure labels."""
	companies = frappe.conf.get("vet_hrm_payroll_companies", [])
	if not isinstance(companies, list) or any(
		not isinstance(company, str) or not company for company in companies
	):
		raise vn_payroll.UnverifiedPayrollPolicy("Payroll company scope requires server configuration.")
	return tuple(companies)


@save_guard
def refuse_unverified_payroll(doc, method=None):
	"""Stored structure formulas cannot bypass the reviewed period/region gate on a VET slip."""
	_refuse_unverified_payroll(doc)


@_as_validation_message
def _refuse_unverified_payroll(doc):
	structure = doc.get("salary_structure") or ""
	components = {
		row.get("salary_component") for row in (doc.get("earnings") or []) + (doc.get("deductions") or [])
	}
	if (
		doc.get("company") not in covered_companies()
		and not structure.startswith(("VET Chinh thuc ", "VET Khong HD 10% "))
		and not components.intersection(name for name, _abbr, _kind, _extra in SALARY_COMPONENTS)
	):
		return
	if not doc.get("start_date") or not doc.get("end_date"):
		raise vn_payroll.UnverifiedPayrollPolicy("Payroll period is required.")
	start, end = getdate(doc.start_date), getdate(doc.end_date)
	region = doc.get("custom_vn_payroll_region")
	# A slip of 2026 is the parallel run's (paid through Lark, nothing posted) and no other slip is.
	paid_via_lark = bool(cint(doc.get("custom_vn_paid_via_lark")))
	if (
		vn_payroll.is_past(start) != paid_via_lark
		or vn_payroll.is_past(end) != vn_payroll.is_past(start)
		or (paid_via_lark and doc.get("payroll_entry"))
	):
		raise vn_payroll.UnverifiedPayrollPolicy("A slip of 2026 comes only from the parallel run.")
	policy = vn_payroll.require_policy(start, region)
	if end < start or end > policy["through"]:
		raise vn_payroll.UnverifiedPayrollPolicy("Payroll period crosses a policy boundary.")
	vn_payroll.require_policy(end, region)
	stored = frappe.get_doc("Salary Structure", structure)
	regime = check_structure(stored, end, region, doc.company)
	check_slip(doc, regime, end, region)


def check_structure(structure, day, region, company=None):
	"""Validate the entire ordered calculation recipe, not names or editable approval flags."""
	if company is not None and structure.get("company") != company:
		raise vn_payroll.UnverifiedPayrollPolicy("Salary structure company does not match payroll scope.")
	earnings = structure.get("earnings") or []
	deductions = structure.get("deductions") or []
	if tuple(row.get("abbr") for row in earnings) != vn_payroll.EARNINGS:
		raise vn_payroll.UnverifiedPayrollPolicy("Salary structure earnings require policy review.")
	regime = next(
		(
			key
			for key, (_label, codes) in vn_payroll.STRUCTURES.items()
			if tuple(row.get("abbr") for row in deductions) == codes
		),
		None,
	)
	if regime is None or structure.get("employer_contributions") or structure.get("employee_benefits"):
		raise vn_payroll.UnverifiedPayrollPolicy("Salary structure deductions require policy review.")
	expected = vn_payroll.formulas(day, region)
	definitions = {abbr: (name, kind, extra) for name, abbr, kind, extra in SALARY_COMPONENTS}
	for row in earnings + deductions:
		abbr = row.get("abbr")
		name, _kind, extra = definitions[abbr]
		memo = bool(extra.get("do_not_include_in_total"))
		if (
			row.get("salary_component") != name
			or row.get("condition")
			or row.get("formula") != expected[abbr]
			or not row.get("amount_based_on_formula")
			or any(row.get(flag) for flag in BLOCKED_FLAGS)
			or bool(row.get("do_not_include_in_total")) != memo
			or bool(row.get("do_not_include_in_accounts")) != memo
		):
			raise vn_payroll.UnverifiedPayrollPolicy(
				"Stored salary formula does not match the reviewed policy."
			)
	check_components(earnings + deductions)
	return regime


# Not is_tax_applicable: hrms sets it on every earning and it feeds only slab tax, blocked by the variable flag.
BLOCKED_FLAGS = (
	"depends_on_payment_days",
	"variable_based_on_taxable_salary",
	"statistical_component",
	"accrual_component",
	"is_flexible_benefit",
)


def check_components(rows):
	"""One read of live metadata: HRMS can overlay component flags onto stored rows."""
	definitions = {name: (abbr, kind, extra) for name, abbr, kind, extra in SALARY_COMPONENTS}
	names = {row.get("salary_component") for row in rows}
	if not names <= definitions.keys():
		raise vn_payroll.UnverifiedPayrollPolicy("Payroll component identity requires review.")
	metadata = frappe.get_all(
		"Salary Component",
		filters={"name": ["in", list(names)]},
		fields=[
			"name",
			"salary_component_abbr",
			"type",
			"condition",
			*BLOCKED_FLAGS,
			"do_not_include_in_total",
			"do_not_include_in_accounts",
		],
	)
	if len(metadata) != len(names):
		raise vn_payroll.UnverifiedPayrollPolicy("Payroll component metadata is missing.")
	for component in metadata:
		abbr, kind, extra = definitions[component.name]
		if (
			component.salary_component_abbr != abbr
			or component.type != kind
			or component.condition
			or any(component.get(flag) for flag in BLOCKED_FLAGS)
			or bool(component.do_not_include_in_total) != bool(extra.get("do_not_include_in_total"))
			or bool(component.do_not_include_in_accounts) != bool(extra.get("do_not_include_in_accounts"))
		):
			raise vn_payroll.UnverifiedPayrollPolicy("Existing component metadata requires payroll review.")


def check_slip(doc, regime, day, region):
	"""Validate post-evaluation statutory lines, including Additional Salary overwrites.

	Approved earning/advance/clawback components remain allowed. A statutory adjustment needs a reviewed policy;
	it cannot silently replace insurance or tax after the structure was checked. One row per component: hrms
	evaluates formulas against only the last row of a repeated component, which would under-tax the rest.
	"""
	rows = (doc.get("earnings") or []) + (doc.get("deductions") or [])
	check_components(rows)
	definitions = {name: (abbr, kind, extra) for name, abbr, kind, extra in SALARY_COMPONENTS}
	seen = set()
	for table, kind in (("earnings", "Earning"), ("deductions", "Deduction")):
		for row in doc.get(table) or []:
			abbr, expected_kind, extra = definitions[row.salary_component]
			if (
				row.abbr != abbr
				or abbr in seen
				or expected_kind != kind
				or any(row.get(flag) for flag in BLOCKED_FLAGS)
				or bool(row.do_not_include_in_total) != bool(extra.get("do_not_include_in_total"))
				or bool(row.do_not_include_in_accounts) != bool(extra.get("do_not_include_in_accounts"))
			):
				raise vn_payroll.UnverifiedPayrollPolicy("Saved payroll line requires policy review.")
			seen.add(abbr)
	# The salary rows point at the structure of the first verified period: a slip of 2026 uses the row in force.
	ssa = frappe.db.get_value(
		"Salary Structure Assignment",
		{
			"employee": doc.employee,
			**(
				{"company": doc.company}
				if cint(doc.get("custom_vn_paid_via_lark"))
				else {"salary_structure": doc.salary_structure}
			),
			"from_date": ("<=", doc.actual_start_date or doc.start_date),
			"docstatus": 1,
		},
		"*",
		order_by="from_date desc",
		as_dict=True,
	)
	if not ssa or ssa.company != doc.company:
		raise vn_payroll.UnverifiedPayrollPolicy("Salary assignment does not match payroll scope.")
	# Same context hrms builds for the deductions pass: assignment, employee, slip, then final line amounts.
	values = get_component_eval_context(doc.employee, ssa)
	values.update(doc.as_dict())
	amounts = {row.abbr: row.amount for row in rows}
	values.update(amounts)
	expected = vn_payroll.statutory_amounts(regime, day, values, region)
	digits = frappe.get_precision("Salary Detail", "amount")
	if any(flt(amounts.get(abbr), digits) != flt(amount, digits) for abbr, amount in expected.items()):
		raise vn_payroll.UnverifiedPayrollPolicy(
			"Statutory payroll amounts do not match the reviewed policy."
		)
