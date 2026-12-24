"""Requests in My Work: an open ToDo for each person the current step of a request waits on, exactly those
`approval.waits_on` names, so the list, the bell and the request page never disagree. Every write of a request's
status goes through `approval._save`, which calls `sync` after it: the ToDo follow the request at once.

An advance gets one too; its deciders open it from the request page into the Desk, where its amount is.
"""

import frappe

from vet_hrm import notices
from vet_hrm.requests import approval
from vet_hrm.requests import rules as R


def _waiting(doc) -> set[str]:
	if doc.status != R.PENDING:
		return set()
	return {user for user in approval.deciders(doc) if approval.may_decide(doc, user)}


def sync(doc) -> None:
	"""Open a ToDo for each person `doc` now waits on and close the others, as documents (the request's `_assign`
	follows). A new ToDo is also told on the phone, when HR turned that on."""
	if doc.doctype not in (approval.REQUEST, approval.ADVANCE):
		return
	want = _waiting(doc)
	for row in frappe.get_all(
		"ToDo",
		filters={"reference_type": doc.doctype, "reference_name": doc.name, "status": "Open"},
		fields=["name", "allocated_to"],
	):
		if row.allocated_to in want:
			want.discard(row.allocated_to)
			continue
		todo = frappe.get_doc("ToDo", row.name)
		todo.status = "Closed"
		todo.save(ignore_permissions=True)
	# The request's name and the requester only: no type (a health type is HR's to know) and nothing they wrote.
	what = "đơn" if doc.doctype == approval.REQUEST else "đề nghị tạm ứng"
	text = f"Duyệt {what} {doc.name} của {doc.employee_name or doc.employee}"
	for user in sorted(want):
		todo = frappe.get_doc(
			{
				"doctype": "ToDo",
				"allocated_to": user,
				"assigned_by": "Administrator",
				"reference_type": doc.doctype,
				"reference_name": doc.name,
				"description": text,
				"priority": "Medium",
				"status": "Open",
			}
		)
		todo.insert(ignore_permissions=True)
		# Frappe lets a ToDo's owner change it: the person whose action opened it must not edit the next approver's work.
		frappe.db.set_value("ToDo", todo.name, "owner", "Administrator", update_modified=False)
		notices.waiting(user, doc.name)
