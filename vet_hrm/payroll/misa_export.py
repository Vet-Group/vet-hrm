"""The MISA AMIS payroll sheet of one Payroll Entry: reads the submitted slips, builds the rows of `misa` and serves the
.xlsx. It reads pay, so it needs the same read right as the pay fields themselves (level `PAY` of `access_fields`)."""

import frappe
from frappe import _
from frappe.core.doctype.access_log.access_log import make_access_log

from vet_hrm.access_fields import PAY
from vet_hrm.errors import VetHrmError
from vet_hrm.payroll import misa

SLIP = "Salary Slip"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def require_pay_reader() -> None:
	"""The session user reads the pay level of a Salary Slip, or PermissionError."""
	if PAY not in frappe.get_meta(SLIP).get_permlevel_access("read", user=frappe.session.user):
		frappe.throw(_("No permission to read pay."), frappe.PermissionError)


def _lines(parent: str, parentfield: str) -> dict:
	return {
		row.abbr: row.amount
		for row in frappe.get_all(
			"Salary Detail",
			{"parent": parent, "parenttype": SLIP, "parentfield": parentfield},
			["abbr", "amount"],
		)
	}


def _insured_wage(slip) -> float | None:
	"""The insured wage of the salary row in force at the end of the slip's period, as `check_slip` finds the row."""
	return frappe.db.get_value(
		"Salary Structure Assignment",
		{
			"employee": slip.employee,
			"salary_structure": slip.salary_structure,
			"from_date": ("<=", slip.end_date),
			"docstatus": 1,
		},
		"custom_vn_si_base",
		order_by="from_date desc",
	)


def slips_of(payroll_entry: str) -> list[dict]:
	"""The inputs of `misa.row` for every submitted slip of `payroll_entry` the session user may read."""
	filters = {"payroll_entry": payroll_entry, "docstatus": 1}
	slips = frappe.get_list(
		SLIP,
		filters,
		["name", "employee", "salary_structure", "end_date", "total_deduction", "net_pay"],
		order_by="employee",
		limit_page_length=0,
	)
	# A user permission may hide some slips: never a sheet short of people.
	if len(slips) != frappe.db.count(SLIP, filters):
		frappe.throw(
			_("No permission to read every slip of {0}.").format(payroll_entry), frappe.PermissionError
		)
	employees = {
		e.name: e
		for e in frappe.get_all(
			"Employee",
			{"name": ["in", [s.employee for s in slips]]},
			["name", "custom_misa_code", "custom_vn_scale_title", "custom_vn_dependants"],
		)
	}
	return [
		{
			"employee": slip.employee,
			"misa_code": employees[slip.employee].custom_misa_code,
			"scale_title": employees[slip.employee].custom_vn_scale_title,
			"dependants": employees[slip.employee].custom_vn_dependants,
			"si_base": _insured_wage(slip),
			"end_date": slip.end_date,
			"earnings": _lines(slip.name, "earnings"),
			"deductions": _lines(slip.name, "deductions"),
			"total_deduction": slip.total_deduction,
			"net_pay": slip.net_pay,
		}
		for slip in slips
	]


def build(payroll_entry: str) -> tuple[list[dict], dict[str, list[str]]]:
	"""(the sheet rows, the problems) of `payroll_entry`: problems map a reason to the employee ids it hits, never a value.
	A slip with no insured wage is a problem that stops the file; one without a MISA code is a row with an empty code."""
	slips = slips_of(payroll_entry)
	problems = {
		"no_misa_code": misa.missing_codes(slips),
		"no_salary_assignment": sorted(s["employee"] for s in slips if s["si_base"] is None),
	}
	return [misa.row(slip) for slip in slips if slip["si_base"] is not None], {
		reason: ids for reason, ids in problems.items() if ids
	}


@frappe.whitelist(methods=["GET"])
def download(payroll_entry: str, allow_missing_code: int = 0) -> None:
	"""The MISA "Bảng lương cố định" sheet of a Payroll Entry as an .xlsx. Refused, with the employee ids, while a slip has no
	MISA code or no salary row, unless `allow_missing_code` is 1 (the code cells of those slips are then empty)."""
	require_pay_reader()
	frappe.has_permission("Payroll Entry", "read", payroll_entry, throw=True)
	rows, problems = build(payroll_entry)
	if not rows and not problems:
		raise VetHrmError(f"Payroll Entry {payroll_entry} has no submitted Salary Slip")
	if problems.get("no_salary_assignment") or (problems and not int(allow_missing_code)):
		raise VetHrmError(
			f"Payroll Entry {payroll_entry}: "
			+ "; ".join(f"{reason}: {', '.join(ids)}" for reason, ids in problems.items())
		)
	make_access_log(doctype="Payroll Entry", document=payroll_entry, file_type="xlsx", method="Export")
	frappe.local.response.update(
		type="download",
		filename=f"misa-payroll-{payroll_entry}.xlsx",
		filecontent=misa.workbook_bytes(rows),
		content_type=XLSX,
		display_content_as="attachment",
	)
	frappe.local.response_headers["Cache-Control"] = "private, no-store"
