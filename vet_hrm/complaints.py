"""What HR does to close a payslip complaint (`confirm.my_file_complaint`, an Employee Grievance)."""

import frappe
from frappe import _

from vet_hrm import confirm


@frappe.whitelist(methods=["POST"])
def unlink_gone_slip(grievance: str) -> bool:
	"""HR, from the Desk form of a complaint (`public/js/employee_grievance.js`): drop the link to a payslip since
	deleted or cancelled, as Frappe refuses to save a complaint that names one, and going back to the inputs deletes the
	drafts. The subject keeps the month and a comment the slip. True when the link was dropped."""
	frappe.only_for(("HR Manager", "HR User"))
	# The role alone does not tell: a User Permission may keep this complaint from them.
	frappe.has_permission(confirm.GRIEVANCE, "write", grievance, throw=True)
	row = frappe.db.get_value(
		confirm.GRIEVANCE,
		grievance,
		["docstatus", "associated_document_type", "associated_document"],
		as_dict=True,
		for_update=True,
	)
	if (
		not row
		or row.docstatus
		or row.associated_document_type != confirm.SLIP
		or not row.associated_document
	):
		return False
	if frappe.db.get_value(confirm.SLIP, row.associated_document, "docstatus") in (0, 1):
		return False
	frappe.db.set_value(confirm.GRIEVANCE, grievance, "associated_document", None)
	note = _("Payslip {0} was deleted or cancelled, so its link was removed.").format(row.associated_document)
	frappe.get_doc(confirm.GRIEVANCE, grievance).add_comment("Info", note)
	return True
