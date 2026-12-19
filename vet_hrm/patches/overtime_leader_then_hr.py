import frappe

from vet_hrm.requests import rules


def execute():
	"""Give the existing overtime type its new chain: `install` only creates missing types.

	Only the old default (direct manager alone) is replaced, so a chain HR set by hand stays. Requests already sent
	keep the chain they were sent with.
	"""
	for kind in rules.REQUEST_TYPES:
		name = kind["request_type"]
		if (
			kind["is_overtime"]
			and frappe.db.get_value("VET Request Type", name, "approval_chain") == rules.QLTT
		):
			frappe.db.set_value("VET Request Type", name, "approval_chain", kind["approval_chain"])
