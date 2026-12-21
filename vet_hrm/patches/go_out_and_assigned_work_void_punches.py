import frappe

TYPES = ("Ra ngoài trong giờ làm việc", "Làm việc theo phân công của cấp trên")


def execute():
	"""As in the Base (35.W1.1) a go-out and an assigned-work request pay their half day in place of the punches they
	cover: `install` only creates missing request types, so the existing ones take the flag here.

	Safe to run again: only a type that still has the old default (it voids nothing) is changed.
	"""
	for name in TYPES:
		if frappe.db.get_value("VET Request Type", name, "voids_punch") == 0:
			frappe.db.set_value("VET Request Type", name, "voids_punch", 1)
