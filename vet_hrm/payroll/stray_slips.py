"""Salary Slips that lie in a payroll month but were not made by its run: a copy made in Desk loses the month (`no_copy`), and
so does a slip of a Payroll Entry. The run would not see them, so a person could miss from the payment without a word."""

import frappe
from frappe import _

from vet_hrm.attendance import calendar
from vet_hrm.errors import VetHrmError
from vet_hrm.payroll import month as rules


def names(company: str, month: str) -> list[str]:
	"""The stray slips of a month. A slip's name holds the employee id."""
	start, end = calendar.month_bounds(month)
	slips = frappe.get_all(
		"Salary Slip",
		{"company": company, "end_date": ["between", [start, end]], "docstatus": ["<", 2]},
		["name", "custom_vn_payroll_month", "custom_vn_paid_via_lark"],
		order_by="name",
	)
	of_run = rules.month_slips(company, month)
	return [
		slip.name
		for slip in slips
		if slip.custom_vn_payroll_month != month
		or bool(slip.custom_vn_paid_via_lark) != bool(of_run["custom_vn_paid_via_lark"])
	]


def refuse(company: str, month: str) -> None:
	if stray := names(company, month):
		frappe.throw(
			_(
				"Salary slips {0} lie in {1} but were not made by its payroll steps, so they would be left out of the payment. Delete or cancel them; to correct a cancelled slip use Amend, not Duplicate. Then try again."
			).format(", ".join(stray), f"{month[5:]}/{month[:4]}"),
			VetHrmError,
		)
