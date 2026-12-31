"""A renamed Employee: Frappe moves every link to the new code. What holds the code in another way follows here: the records
named after the employee, and the hash of each approved leave."""

import frappe
from frappe.model.rename_doc import rename_doc

from vet_hrm.attendance.workday import serialize_month_write
from vet_hrm.requests.guards import leave_fingerprint

# DocType -> its name, as its `autoname` builds it.
NAMED = {
	"VET Employee Bank": "{employee}",
	"VET Checkin Consent": "{employee}",
	"VET Monthly Workday": "{employee}-{month}",
}


def employee_renamed(doc, method, old, new, merge) -> None:
	"""`after_rename` of an Employee, another app's record: the rest follows in a job of its own."""
	frappe.enqueue(
		"vet_hrm.employee_rename.follow",
		queue="resolve",
		enqueue_after_commit=True,
		employee=new,
		old=old,
	)


def follow(employee: str, old: str) -> None:
	"""`old` is `employee` now. Safe to run again after a failure.

	shortcut: an employee renamed again before this has run keeps the hashes of the first code, so a leave approved and
	not posted yet is asked for again; keep the codes in between if that ever happens."""
	if not frappe.db.exists("Employee", employee):
		return  # renamed again since: the job of that rename does it
	if frappe.db.get_single_value("HR Settings", "emp_created_by") == "Employee Number":
		frappe.db.set_value("Employee", employee, "employee_number", employee)
	_rename_records(employee)
	_keep_approvals(employee, old)


def _rename_records(employee: str) -> None:
	"""Give the records of `employee` the name a new one would get. A month two merged employees both have keeps the record
	that has that name, and the other one keeps its own."""
	serialize_month_write()  # a recompute that read the old name must not save under it
	for doctype, form in NAMED.items():
		fields = ["name", "employee", *(["month"] if "{month}" in form else [])]
		for row in frappe.get_all(doctype, {"employee": employee}, fields):
			name = form.format(**row)
			if row.name != name and not frappe.db.exists(doctype, name):
				rename_doc(
					doctype,
					row.name,
					name,
					force=True,
					ignore_permissions=True,
					show_alert=False,
					rebuild_search=False,
				)


def _keep_approvals(employee: str, old: str) -> None:
	"""The hash of an approved leave names the employee. It is written again only where it was true under the old code: a
	leave edited since its approval still needs a new one."""
	requests = frappe.get_all(
		"VET HR Request",
		{"employee": employee, "leave_fingerprint": ["is", "set"], "leave_application": ["is", "set"]},
		["name", "leave_application", "leave_fingerprint"],
	)
	for request in requests:
		if not frappe.db.exists("Leave Application", request.leave_application):
			continue
		leave = frappe.get_doc("Leave Application", request.leave_application)
		leave.employee = old
		if leave_fingerprint(leave) == request.leave_fingerprint:
			leave.employee = employee
			frappe.db.set_value(
				"VET HR Request",
				request.name,
				"leave_fingerprint",
				leave_fingerprint(leave),
				update_modified=False,
			)
