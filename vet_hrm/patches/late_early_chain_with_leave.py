import frappe

from vet_hrm.requests import rules


def execute():
	"""Give the late-arrival and early-leave types their longer chain for a request that takes annual leave: `install`
	only creates missing types. A chain HR already set stays; requests already sent keep the chain they were sent with."""
	for kind in rules.REQUEST_TYPES:
		name = kind["request_type"]
		if kind["chain_with_annual_leave"] and not frappe.db.get_value(
			"VET Request Type", name, "chain_with_annual_leave"
		):
			frappe.db.set_value(
				"VET Request Type", name, "chain_with_annual_leave", kind["chain_with_annual_leave"]
			)
