"""Monthly payroll totals for the ledger: one read-only method that vet-accounting calls by its dotted path,
`vet_hrm.payroll.ledger_totals.monthly_totals`, to book payroll as one aggregate journal per month. The pay of 2026 is
already in the books through the Lark expense lines, so only a month from 2027 on is to be booked from it.

Only the roles of `ROLES` read it (checked before any pay is read, then one Access Log row per call). The answer holds
totals per month, department and line group and counts, never an employee name or id and never a per-person amount; the
rules of the groups are in `payroll.ledger_totals_rules`. A department with one payslip shows that person's figure: the
caller decides what to book for it.
"""

import frappe
from frappe import _
from frappe.core.doctype.access_log.access_log import make_access_log
from vet_erp.contract.payroll import ROLE as LEDGER_ROLE

from vet_hrm import access_fields as A
from vet_hrm.attendance import calendar
from vet_hrm.errors import VetHrmError, safe_error
from vet_hrm.payroll import kpi_rules, stray_slips
from vet_hrm.payroll import ledger_totals_rules as R
from vet_hrm.payroll import month as payroll_month

# The ledger role of vet_erp and the payroll reader; the Administrator passes `only_for` too. System Manager is not in the
# list on purpose: the app keeps it away from pay. A role that does not exist on a site never matches.
ROLES = (LEDGER_ROLE, "VET Payroll Reader")


@frappe.whitelist(methods=["GET"])
def monthly_totals(month: str, through: str | None = None) -> dict:
	"""The payroll totals of `month` (`YYYY-MM`) to `through` (inclusive, same year), as {"rows": [{month, department,
	line_group, amount, rows, computed, provisional}], "missing": [{month, department, employees}]}. The amounts are whole
	VND (see `payroll.ledger_totals_rules`); the department is "" for a payslip without one; `missing` counts the payslips
	with employee insurance and no employer insurance in the rows.

	2026, from the closed Lark months: the department is the employee's current one; `employer_insurance` is computed from
	the dated rates and the insurance salary of the payslip; `pit_base` is the Base's tax and provisional.

	From 2027, from the submitted Salary Slips of a confirmed, paid or closed payroll month: the department is the one on
	the slip; every amount is a line of a slip, the employer's union levy apart as `union_levy`; `pit_base` is the tax
	withheld; the rows of `employee_insurance` and `employer_insurance`, and
	only these from 2027 on, also have `components`, {component abbreviation: amount}: their amount by fund. A month whose
	figures may still change, or that does not add up, is refused, never partly answered."""
	frappe.only_for(ROLES)
	try:
		wanted = R.months(month, through)
	except ValueError:
		raise VetHrmError(
			"month and through are months of one year from 2026 on written YYYY-MM, through not before month"
		) from None
	try:
		result = _totals(wanted)
	except VetHrmError as error:
		# A refusal names no value; a new error keeps the frames with the pay lines out of its traceback.
		raise VetHrmError(str(error)) from None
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


@frappe.whitelist(methods=["GET"])
def kpi_totals(month: str) -> dict:
	"""The totals of the KPI payments (`payroll.kpi`) of the KPI month `month`, for a journal of their own beside the one of
	the salary: {"payments": [{payment, pay_date, rows: [{department, line_group, amount, rows}]}], "open": count}. Only a
	finished payment is given, so its figures no longer change; `open` counts the approved ones still being paid. The groups
	are `bonus` (the KPI before tax), `pit_base` (the tax withheld) and `net_pay`: the first is the sum of the other two."""
	frappe.only_for(ROLES)
	try:
		calendar.month_bounds(month)
	except ValueError:
		raise VetHrmError("month is written YYYY-MM") from None
	try:
		result = _kpi_totals(month)
	except Exception as error:
		raise safe_error(error, A.KPI) from None
	make_access_log(
		doctype=A.KPI, method="KPI payment totals", report_name="KPI payment totals", filters={"month": month}
	)
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
	return result


def _kpi_totals(month: str) -> dict:
	found = frappe.get_all(
		A.KPI,
		{"month": month, "status": ["in", kpi_rules.DECIDED]},
		["name", "pay_date", "status"],
		order_by="name asc",
	)
	done = [row for row in found if row.status == kpi_rules.PAID]
	totals: dict[str, dict[tuple[str, str], list[int]]] = {row.name: {} for row in done}
	for line in frappe.get_all(
		A.KPI_LINE,
		{"parenttype": A.KPI, "parent": ["in", list(totals) or [""]], "state": kpi_rules.SENT},
		["parent", "department", "kpi", "tax", "net"],
	):
		for group, amount in ((R.BONUS, line.kpi), (R.PIT, line.tax), (R.NET, line.net)):
			total = totals[line.parent].setdefault((line.department or "", group), [0, 0])
			total[0] += amount
			total[1] += 1
	return {
		"payments": [
			{
				"payment": row.name,
				"pay_date": str(row.pay_date),
				"rows": [
					{"department": department, "line_group": group, "amount": amount, "rows": count}
					for (department, group), (amount, count) in sorted(totals[row.name].items())
				],
			}
			for row in done
		],
		"open": len(found) - len(done),
	}


def _totals(months: list[str]) -> dict:
	"""The totals of the payslips of `months` (of one year); only this frame and those under it hold their pay lines."""
	past = months[0].startswith(R.YEAR)
	slips = []
	for name in months:
		slips += _month(name) if past else _slip_month(name)
	return R.totals(slips) if past else R.slip_totals(slips)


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
			"source": ["in", sorted({source for source, _column in columns})],
			"line": ["in", sorted({column for _source, column in columns})],
		},
		["parent", "source", "line", "value"],
	):
		if (row.source, row.line) in columns:
			lines[row.parent][row.source, row.line] = row.value
	return [(month, departments.get(p.employee) or "", lines[p.name]) for p in payslips]


def _slip_month(month: str) -> list[tuple[str, str, dict[str, int], list[tuple[str, float]]]]:
	"""(month, department, amounts by group, lines) of every submitted Salary Slip of the payroll month `month`, 2027 on. Read
	like `_month`. No message names a slip: its name holds the Employee id."""
	shown = f"{month[5:]}/{month[:4]}"
	run = frappe.db.get_value("VET Payroll Month", month, ["company", "status"], as_dict=True)
	slips = (
		frappe.get_all(
			"Salary Slip",
			payroll_month.month_slips(run.company, month),
			["name", "employee", "docstatus", "department", "currency", "net_pay"],
		)
		if run
		else []
	)
	cancelled = {slip.employee for slip in slips if slip.docstatus == 2}
	slips = [slip for slip in slips if slip.docstatus < 2]
	if any(not slip.docstatus for slip in slips):
		raise VetHrmError(
			_("Payroll of {0} still has draft salary slips. Submit or delete them, then try again.").format(
				shown
			)
		)
	if not slips:
		raise VetHrmError(_("Payroll of {0} has no submitted salary slip.").format(shown))
	# A slip cancelled to be corrected: without its replacement the totals would miss a person.
	if cancelled - {slip.employee for slip in slips}:
		raise VetHrmError(
			_(
				"Payroll of {0} has a cancelled salary slip without a replacement. Ask HR to amend or delete it, then try again."
			).format(shown)
		)
	# A slip submitted in Desk before HR confirmed the month is not a final figure.
	if run.status not in (payroll_month.CONFIRMED, payroll_month.PAID, payroll_month.CLOSED):
		raise VetHrmError(
			_("Payroll of {0} is not confirmed, paid or closed. Ask HR to finish its payroll steps.").format(
				shown
			)
		)
	if stray_slips.names(run.company, month):
		raise VetHrmError(
			_(
				"Payroll of {0} has salary slips its payroll steps did not make. Ask HR to delete or cancel them, then try again."
			).format(shown)
		)
	if any(slip.currency != "VND" for slip in slips):
		raise VetHrmError(_("Payroll of {0} has salary slips in another currency than VND.").format(shown))
	lines: dict[str, list[tuple[str, float]]] = {slip.name: [] for slip in slips}
	for row in frappe.get_all(
		"Salary Detail",
		{
			"parenttype": "Salary Slip",
			"parentfield": ["in", ["earnings", "deductions"]],
			"parent": ["in", list(lines)],
		},
		["parent", "abbr", "amount"],
	):
		lines[row.parent].append((row.abbr, row.amount))
	try:
		return [
			(
				month,
				slip.department or "",
				R.slip_amounts(lines[slip.name], slip.net_pay),
				lines[slip.name],
			)
			for slip in slips
		]
	except ValueError as error:
		reason, abbr = error.args
		message = {
			"unmapped": _("Salary component {1} has an amount in {0} but belongs to no ledger group."),
			"fraction": _("Salary component {1} has an amount in {0} that is not in whole dong."),
			"unbalanced": _("A salary slip of {0} does not add up to its net pay, so no total is given."),
		}[reason]
		raise VetHrmError(message.format(shown, abbr)) from None
