"""A renamed Employee: Frappe moves every link to the new code, and these records, whose own name holds the code, follow."""

import frappe
from frappe.model.rename_doc import rename_doc

# DocType -> its name, as its `autoname` builds it.
NAMED = {
	"VET Employee Bank": "{employee}",
	"VET Checkin Consent": "{employee}",
	"VET Monthly Workday": "{employee}-{month}",
}


def employee_renamed(doc, method, old, new, merge) -> None:
	"""`after_rename` of an Employee, another app's record: the records follow in a job of their own."""
	frappe.enqueue(
		"vet_hrm.employee_rename.rename_records",
		queue="resolve",
		enqueue_after_commit=True,
		employee=new,
	)


def rename_records(employee: str) -> None:
	"""Give the records of `employee` the name a new one would get, and the employee their code as number. After a merge the
	record that has that name keeps it, and the other one keeps its own. Safe to run again after a failure."""
	if not frappe.db.exists("Employee", employee):
		return  # renamed again since: the job of that rename does it
	if frappe.db.get_single_value("HR Settings", "emp_created_by") == "Employee Number":
		frappe.db.set_value("Employee", employee, "employee_number", employee)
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
