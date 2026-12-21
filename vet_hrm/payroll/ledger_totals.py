"""Monthly payroll totals of 2026 for the ledger: one read-only method that vet-accounting calls by its dotted path,
`vet_hrm.payroll.ledger_totals.monthly_totals`, to book payroll as one aggregate journal per month.

Only the roles of `ROLES` read it (checked before any pay is read, then one Access Log row per call). The answer holds
totals per month, department and line group and counts, never an employee name or id and never a per-person amount; the
rules of the groups are in `payroll.ledger_totals_rules`. A department with one payslip shows that person's figure: the
caller decides what to book for it.
"""

import frappe
from frappe.core.doctype.access_log.access_log import make_access_log
from vet_erp.contract.payroll import ROLE as LEDGER_ROLE

from vet_hrm import access_fields as A
from vet_hrm.attendance import calendar
from vet_hrm.errors import VetHrmError, safe_error
from vet_hrm.payroll import ledger_totals_rules as R

# The ledger role of vet_erp and the payroll reader; the Administrator passes `only_for` too. System Manager is not in the
# list on purpose: the app keeps it away from pay. A role that does not exist on a site never matches.
ROLES = (LEDGER_ROLE, "VET Payroll Reader")


@frappe.whitelist(methods=["GET"])
def monthly_totals(month: str, through: str | None = None) -> dict:
	"""The payroll totals of `month` (`YYYY-MM`, 2026) to `through` (inclusive) from the closed Lark months, as
	{"rows": [{month, department, line_group, amount, rows, computed, provisional}], "missing": [{month, department,
	employees}]}. The amounts are whole VND (see `payroll.ledger_totals_rules`); the department is the employee's current
	one, not the one of the month, and "" for an employee without one. `employer_insurance` is computed by ERP from the
	dated rates and the insurance salary of the slip, `pit_base` is the Base's tax and provisional; `missing` counts the
	payslips with employee insurance but no insurance salary, which have no employer insurance in the rows."""
	frappe.only_for(ROLES)
	try:
		wanted = R.months(month, through)
	except ValueError:
		raise VetHrmError(
			"month and through are months of 2026 written YYYY-MM, through not before month"
		) from None
	try:
		result = _totals(wanted)
	except Exception as error:
		# The pay lines are only in the frames of `_totals`: the traceback of this error, logged with its locals, never reaches them.
		raise safe_error(error, A.PAYSLIP) from None
	make_access_log(
		doctype=A.PAYSLIP,
		method="Payroll monthly totals",
		report_name="Payroll monthly totals",
		filters={"month": month, "through": through},
	)
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
	return result


def _totals(months: list[str]) -> dict:
	"""The totals of the payslips of `months`; the only frames that hold their pay lines."""
	slips = []
	for name in months:
		slips += _month(name)
	return R.totals(slips)


def _month(month: str) -> list[tuple[str, str, dict[tuple[str, str], float]]]:
	"""(month, department, lines by (source, column)) of every payslip of `month`. Read without the permission rules of
	the DocTypes: the caller passed `only_for` and gets totals only."""
	start = calendar.month_bounds(month)[0]
	payslips = frappe.get_all(A.PAYSLIP, {"month": start}, ["name", "employee"])
	departments = dict(
		frappe.get_all(
			"Employee",
			{"name": ["in", [p.employee for p in payslips] or [""]]},
			["name", "department"],
			as_list=True,
		)
	)
	lines: dict[str, dict[tuple[str, str], float]] = {p.name: {} for p in payslips}
	columns = R.COLUMNS
	for row in frappe.get_all(
		A.PAYSLIP_LINE,
		{
			"parenttype": A.PAYSLIP,
			"parent": ["in", list(lines) or [""]],
			"source": ["in", sorted({source for source, _ in columns})],
			"line": ["in", sorted({column for _, column in columns})],
		},
		["parent", "source", "line", "value"],
	):
		if (row.source, row.line) in columns:
			lines[row.parent][row.source, row.line] = row.value
	return [(month, departments.get(p.employee) or "", lines[p.name]) for p in payslips]
