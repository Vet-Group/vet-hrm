import frappe

from vet_hrm.requests import rules


def execute():
	"""Give the existing overtime type its new chain: `install` only creates missing types.

	Requests already sent keep the chain they were sent with.
	"""
	for kind in rules.REQUEST_TYPES:
		if kind["is_overtime"] and frappe.db.exists("VET Request Type", kind["request_type"]):
			frappe.db.set_value(
				"VET Request Type", kind["request_type"], "approval_chain", kind["approval_chain"]
			)
