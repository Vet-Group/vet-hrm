import frappe

from vet_hrm.requests import rules

KINDS = ("Nghỉ việc", "Tạm hoãn Hợp đồng lao động")


def execute():
	"""The Base lets a suspension of the labour contract and a resignation use annual leave (37.2); `install` only
	creates missing types, so the two existing ones get the flag here."""
	wanted = {kind["request_type"] for kind in rules.REQUEST_TYPES if kind["may_use_annual_leave"]}
	for name in KINDS:
		if name in wanted and frappe.db.exists("VET Request Type", name):
			frappe.db.set_value("VET Request Type", name, "may_use_annual_leave", 1)
