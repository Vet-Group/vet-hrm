"""The MISA AMIS payroll sheet of one payroll month: reads the submitted slips, builds the rows of `misa` and serves the
.xlsx. It reads pay, so it needs the same read right as the pay fields themselves (level `PAY` of `access_fields`)."""

from collections import defaultdict

import frappe
from frappe import _
from frappe.core.doctype.access_log.access_log import make_access_log

from vet_hrm import vn_payroll
from vet_hrm.access_fields import PAY
from vet_hrm.errors import VetHrmError, without_values
from vet_hrm.payroll import misa, stray_slips
from vet_hrm.payroll import month as rules

SLIP = "Salary Slip"
# `run.DOCTYPE`; `run` imports this module.
DOCTYPE = "VET Payroll Month"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def require_pay_reader() -> None:
	"""The session user reads the pay level of every DocType the sheet takes pay from, or PermissionError."""
	for doctype in (SLIP, "Salary Structure Assignment"):
		if PAY not in frappe.get_meta(doctype).get_permlevel_access("read", user=frappe.session.user):
			frappe.throw(_("No permission to read pay."), frappe.PermissionError)


def _lines(slips: list) -> dict:
	"""(slip, table) -> {abbr: amount}, the amounts of one abbreviation added up (a repeated component keeps all of it)."""
	lines = defaultdict(lambda: defaultdict(float))
	for row in frappe.get_all(
		"Salary Detail",
		{
			"parent": ["in", [s.name for s in slips]],
			"parenttype": SLIP,
			"parentfield": ["in", ["earnings", "deductions"]],
		},
		["parent", "parentfield", "abbr", "amount"],
	):
		if not row.abbr:
			raise VetHrmError(f"Salary Slip {row.parent}: a {row.parentfield} row has no abbreviation")
		lines[row.parent, row.parentfield][row.abbr] += row.amount or 0
	return lines


def _insured_wages(slips: list, joined: dict) -> dict:
	"""slip -> the insured wage of the salary row in force at the start of its pay (the latest row of its structure starting
	on or before the later of the period start and the joining date, as `check_slip` finds it); None without one."""
	rows = frappe.get_all(
		"Salary Structure Assignment",
		{"employee": ["in", [s.employee for s in slips]], "docstatus": 1},
		["employee", "salary_structure", "from_date", "custom_vn_si_base"],
		order_by="from_date desc",
	)
	return {
		slip.name: next(
			(
				row.custom_vn_si_base
				for row in rows
				if (row.employee, row.salary_structure) == (slip.employee, slip.salary_structure)
				and row.from_date <= max(slip.start_date, joined[slip.employee])
			),
			None,
		)
		for slip in slips
	}


def slips_of(month: str) -> list[dict]:
	"""The inputs of `misa.row` for every submitted slip of payroll `month` the session user may read."""
	company = frappe.db.get_value(DOCTYPE, month, "company")
	of_month = rules.month_slips(company, month)
	stray_slips.refuse(company, month)
	filters = {**of_month, "docstatus": 1}
	slips = frappe.get_list(
		SLIP,
		filters,
		[
			"name",
			"employee",
			"salary_structure",
			"start_date",
			"end_date",
			"gross_pay",
			"total_deduction",
			"net_pay",
			"custom_vn_dependants",
		],
		order_by="employee",
		limit_page_length=0,
	)
	# A user permission may hide some slips: never a sheet short of people.
	if len(slips) != frappe.db.count(SLIP, filters):
		frappe.throw(_("No permission to read every slip of {0}.").format(month), frappe.PermissionError)
	if drafts := frappe.db.count(SLIP, {**of_month, "docstatus": 0}):
		frappe.throw(
			_("{0} slips of {1} are not submitted yet. Submit them, then export the file.").format(
				drafts, month
			),
			VetHrmError,
		)
	if not slips:
		return []
	employees = {
		e.name: e
		for e in frappe.get_all(
			"Employee",
			{"name": ["in", [s.employee for s in slips]]},
			["name", "date_of_joining", "custom_misa_code", "custom_vn_scale_title"],
		)
	}
	lines = _lines(slips)
	wages = _insured_wages(slips, {e.name: e.date_of_joining for e in employees.values()})
	progressive = vn_payroll.STRUCTURES["progressive"][0] + " "
	return [
		{
			"employee": slip.employee,
			"misa_code": employees[slip.employee].custom_misa_code,
			"scale_title": employees[slip.employee].custom_vn_scale_title,
			"dependants": slip.custom_vn_dependants,
			"si_base": wages[slip.name],
			"end_date": slip.end_date,
			"progressive": (slip.salary_structure or "").startswith(progressive),
			"earnings": dict(lines[slip.name, "earnings"]),
			"deductions": dict(lines[slip.name, "deductions"]),
			"gross_pay": slip.gross_pay,
			"total_deduction": slip.total_deduction,
			"net_pay": slip.net_pay,
		}
		for slip in slips
	]


# Problems that stop the file whatever the caller passes: the sheet would be wrong, not just incomplete.
BLOCKING = ("no_salary_assignment", "total_differs_from_gross_pay", "taxable_income_differs")


def build(month: str) -> tuple[list[dict], dict[str, list[str]]]:
	"""(the sheet rows, the problems) of payroll `month`: problems map a reason to the employee ids it hits, never a value.
	A slip with no salary row, whose lines do not add up to its gross pay or whose taxable income no longer fits the
	slip's dependants is a blocking problem; one without a MISA code is a row with an empty code."""
	slips = slips_of(month)
	problems = {
		"no_misa_code": misa.missing_codes(slips),
		"no_salary_assignment": sorted(s["employee"] for s in slips if s["si_base"] is None),
		"total_differs_from_gross_pay": sorted(
			s["employee"] for s in slips if abs(sum(s["earnings"].values()) - s["gross_pay"]) > misa.TOLERANCE
		),
		"taxable_income_differs": sorted(s["employee"] for s in slips if not misa.taxable_income_matches(s)),
	}
	return [misa.row(slip) for slip in slips if slip["si_base"] is not None], {
		reason: ids for reason, ids in problems.items() if ids
	}


def _workbook(month: str, allow_missing_code: bool) -> bytes:
	"""The file of `download`, with its Access Log row: no pay is read outside this function."""
	rows, problems = build(month)
	if not rows and not problems:
		raise VetHrmError(f"{DOCTYPE} {month} has no submitted Salary Slip")
	overridden = bool(problems) and allow_missing_code and not set(BLOCKING) & set(problems)
	if problems and not overridden:
		raise VetHrmError(
			f"{DOCTYPE} {month}: "
			+ "; ".join(f"{reason}: {', '.join(ids)}" for reason, ids in problems.items())
		)
	content = misa.workbook_bytes(rows)
	make_access_log(
		doctype=DOCTYPE,
		document=month,
		file_type="xlsx",
		method="Export, missing codes allowed" if overridden else "Export",
	)
	return content


@frappe.whitelist(methods=["GET"])
def download(month: str, allow_missing_code: int = 0) -> None:
	"""The MISA "Bảng lương cố định" sheet of a payroll month from 2027 as an .xlsx. Refused, with the employee ids, while a slip has
	no MISA code, no salary row, lines that do not add up or a taxable income that no longer fits, unless
	`allow_missing_code` is 1 (the code cells of those slips are then empty; the others always refuse). GET because a plain link must download it: it only reads pay,
	and writes one Access Log row."""
	require_pay_reader()
	frappe.has_permission(DOCTYPE, "read", month, throw=True)
	if rules.is_past(month):
		raise VetHrmError(f"{DOCTYPE} {month}: a month of 2026 has no MISA export")
	allow = bool(int(allow_missing_code))
	content = without_values(lambda: _workbook(month, allow), "the MISA file", DOCTYPE, month)
	frappe.local.response.update(
		type="download",
		filename=f"misa-payroll-{month}.xlsx",
		filecontent=content,
		content_type=XLSX,
		display_content_as="attachment",
	)
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
