"""The masters of requests, written at install and by the patch `requests_setup`: the Leave Types of hrms with their
flags, the request types of the Base catalogue (`VET Request Type`) and the custom fields of Leave Application.

Safe to run again: a missing Leave Type or request type is created and a Leave Type gets its flags; a request type HR
edited since is left as it is. No amount anywhere.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from vet_hrm.requests import rules

LEAVE_APPLICATION_FIELDS = {
	"Leave Application": [
		{
			"fieldname": "custom_request_type",
			"label": "Loại đơn từ",
			"fieldtype": "Link",
			"options": "VET Request Type",
			"insert_after": "leave_type",
		},
		{
			"fieldname": "custom_session",
			"label": "Buổi nghỉ nửa ngày",
			"fieldtype": "Select",
			"options": f"\n{rules.MORNING}\n{rules.AFTERNOON}",
			"depends_on": "eval:doc.half_day",
			"insert_after": "half_day_date",
		},
	]
}


def install() -> None:
	for name, flags in rules.LEAVE_TYPES.items():
		if not frappe.db.exists("Leave Type", name):
			frappe.get_doc({"doctype": "Leave Type", "leave_type_name": name, **flags}).insert(
				ignore_permissions=True
			)
			continue
		doc = frappe.get_doc("Leave Type", name)
		if any(doc.get(field) != value for field, value in flags.items()):
			doc.update(flags)
			doc.save(ignore_permissions=True)
	for kind in rules.REQUEST_TYPES:
		if not frappe.db.exists("VET Request Type", kind["request_type"]):
			frappe.get_doc({"doctype": "VET Request Type", **kind}).insert(ignore_permissions=True)
	create_custom_fields(LEAVE_APPLICATION_FIELDS, update=True)
