"""The old annual leave that expires on 31 March and is paid out in the March payroll (Base 26.A1): per employee, what
is left of the days carried into the year once the leave taken in the carry's period is counted, as hrms itself works
the expiry out. Days only, never an amount: HR types the days and the unit price in the payroll. The rows stay right
after 31 March, because the expiry entry of hrms does not change the carried entry they read."""

import frappe
from frappe.utils import cint, flt, getdate, nowdate
from hrms.hr.doctype.leave_application.leave_application import get_leaves_for_period

from vet_hrm import leave_ledger
from vet_hrm import notice_rules as N
from vet_hrm.requests.rules import ANNUAL_LEAVE

LEDGER = "Leave Ledger Entry"


def rows(year: int | None = None) -> list[dict]:
	"""The employees (not those who left) with carried annual leave to pay out in `year` (this year by default), most
	days first: Employee id, name, department and the days; sorted by name within the same days."""
	year = cint(year) or getdate(nowdate()).year
	carried = frappe.get_all(
		LEDGER,
		filters={
			"leave_type": ANNUAL_LEAVE,
			"transaction_type": "Leave Allocation",
			"is_carry_forward": 1,
			"is_expired": 0,
			"docstatus": 1,
			"to_date": ["between", [f"{year}-01-01", f"{year}-12-31"]],
		},
		fields=["employee", "leaves", "from_date", "to_date"],
	)
	staff = {
		row.name: row
		for row in frappe.get_all(
			"Employee",
			filters={"name": ["in", [entry.employee for entry in carried] or [""]], "status": ["!=", "Left"]},
			fields=["name", "employee_name", "department"],
		)
	}
	paid = []
	for entry in carried:
		if entry.employee not in staff:
			continue
		# The leave taken in the window, less the half days the Base gives back for its Saturdays (hrms deducts them
		# whole): `leave_ledger` keeps those as rows of the allocation's first day, which hrms does not count as taken.
		taken = get_leaves_for_period(entry.employee, ANNUAL_LEAVE, entry.from_date, entry.to_date)
		days = N.payout_days(
			flt(entry.leaves), taken + leave_ledger.window_giveback(entry.employee, entry.from_date)
		)
		if days > 0:
			person = staff[entry.employee]
			paid.append(
				{
					"employee": person.name,
					"employee_name": person.employee_name,
					"department": person.department,
					"carried": flt(entry.leaves),
					"days": days,
				}
			)
	return sorted(paid, key=lambda row: (-row["days"], row["employee_name"] or ""))
